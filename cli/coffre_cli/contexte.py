"""Le contexte d'UNE invocation : configuration, clone, état, clés, et UN commit résolu.

Tout ce qu'une commande lit l'est au même commit (API.md § 3 : « UNE résolution de
`refs/remotes/coffre/main` par appel ») : une commande qui lit deux valeurs ne peut pas les
prendre à deux moments différents du dépôt.
"""
from __future__ import annotations

import base64
import json
import os
import re
import sys
import time
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

sys.dont_write_bytecode = True

import coffre_identite as ci  # noqa: E402

from . import avance  # noqa: E402
from . import epingles as epingles_mod  # noqa: E402
from . import processus  # noqa: E402
from .ageoutil import Age, lire_destinataires  # noqa: E402
from .codes import CONNEXION, INTEGRITE, REFUSE, USAGE, ErreurCoffre  # noqa: E402
from .config import Config, charger  # noqa: E402
from .etat import ALARMES_BLOQUANTES, Etat  # noqa: E402
from .gitoutil import Git, empreinte_blob, est_un_refus_memorise  # noqa: E402

FRAICHEUR_MAX = 24 * 3600
# Une identité X25519 d'age : Bech32 majuscule, 32 octets ⇒ 58 caractères après le séparateur.
CLE_AGE = re.compile(r"AGE-SECRET-KEY-1[02-9AC-HJ-NP-Z]{58}")


def avertir(message: str) -> None:
    sys.stderr.write("coffre : %s\n" % message)
    sys.stderr.flush()


@dataclass
class ClesFamille:
    """k_id et k_sceau d'une famille (`secret` : k_secret ; `site`/`note` : k_site)."""

    k_id: bytes
    k_sceau: bytes


@dataclass
class ClesPerso:
    famille: ClesFamille
    identite: str  # la clé de coffre perso (AGE-SECRET-KEY-1…) — en mémoire SEULEMENT


def valider_clair_perso(d: object, code: int, source: str) -> Tuple[str, bytes]:
    """(clé de coffre perso, k_site) d'un clair de `cles/perso.age` (FORMAT § 2).

    UNE règle pour les deux chemins qui portent ce clair : celui que l'enclave vient de déballer
    (défaut ⇒ 8) et le matériau de session (SESSION § 1, qui en est la copie : défaut ⇒ 2). Deux
    règles jumelles divergeraient, et la session accepterait ce que l'enclave refuse. Aucun
    message ne cite une valeur."""
    if not isinstance(d, dict):
        raise ErreurCoffre(code, "%s : objet JSON attendu" % source)
    ident, fmt = d.get("cle_coffre_perso"), d.get("format")
    # `type(...) is int` : `true == 1` en Python, et un `1.0` n'est pas le format 1.
    if type(fmt) is not int or fmt != 1 or not isinstance(ident, str) or not CLE_AGE.fullmatch(ident):
        raise ErreurCoffre(code, "%s : format inconnu" % source)
    return ident, _k_site_de(d.get("k_site"), code, source)


def _k_site_de(k64: object, code: int, source: str) -> bytes:
    """Les 32 octets de `k_site` d'un clair, en base64 CANONIQUE : deux textes base64 pour les mêmes 32 octets feraient
    deux matériaux « différents » d'une même clé. UNE règle pour `cles/perso.age`, le matériau de session et
    `cles/site.age` : trois règles jumelles divergeraient, et une porte accepterait ce qu'une autre refuse."""
    try:
        k = base64.b64decode(k64, validate=True) if isinstance(k64, str) else b""
    except ValueError:
        k = b""
    if len(k) != 32 or base64.b64encode(k).decode("ascii") != k64:
        raise ErreurCoffre(code, "%s : k_site invalide" % source)
    return k


def valider_clair_site(d: object, code: int, source: str) -> bytes:
    """`k_site` d'un clair de `cles/site.age` (FORMAT § 12.1) : `{"format":1,"k_site":"<base64 de 32 octets>"}`, clés
    FERMÉES (une clé en plus serait de la donnée que ce fichier ne promet pas). Aucun message ne cite une valeur."""
    if not isinstance(d, dict) or set(d) != {"format", "k_site"}:
        raise ErreurCoffre(code, "%s : clés attendues exactement format, k_site" % source)
    fmt = d["format"]
    # `type(...) is int` : `true == 1` en Python, et un `1.0` n'est pas le format 1.
    if type(fmt) is not int or fmt != 1:
        raise ErreurCoffre(code, "%s : format inconnu" % source)
    return _k_site_de(d["k_site"], code, source)


def cles_perso_de(identite: str, k_site: bytes) -> ClesPerso:
    """LA construction des clés perso, quelle que soit la porte (enclave ou session)."""
    return ClesPerso(ClesFamille(*ci.deriver(k_site)), identite)


# La session perso du PROCESSUS (docs/SESSION.md § 2.2). Une invocation de la CLI = un processus,
# et la session y arrive par un descripteur HÉRITÉ, lu une fois au démarrage (`principal`) : c'est
# un fait du processus, pas d'un objet. Tout `Contexte` construit ensuite la porte — y compris ceux
# que `deposer`, `reconcile` ou `ceremonie` construisent eux-mêmes — sans qu'aucun appelant ait à
# la transmettre (un appelant oublié retomberait EN SILENCE sur l'enclave, donc sur une invite).
_SESSION: Optional[ClesPerso] = None

# Le PÉRIMÈTRE de magasins secrets de ce processus (`coffre --magasin infra|serveur <commande>`, revue AVAL R2) : None =
# tous (infra et serveur), sinon la liste fermée à laquelle la commande se tient. Posé par `principal`, comme la session,
# avant toute commande : le serveur MCP restreint à `ecrire:infra` ne doit pas pouvoir toucher une entrée `serveur` parce
# que l'appareil, lui, a `ecrire:serveur`. Il ne FERME que : jamais il n'ajoute un magasin à ce que l'appareil peut.
MAGASINS_PERIMETRABLES = ("infra", "serveur")
_PERIMETRE: Optional[Tuple[str, ...]] = None


def installer_session(cles: ClesPerso) -> None:
    global _SESSION
    _SESSION = cles


def installer_perimetre(magasins: Optional[Tuple[str, ...]]) -> None:
    global _PERIMETRE
    if magasins is not None and (not magasins or not set(magasins) <= set(MAGASINS_PERIMETRABLES)):
        raise ErreurCoffre(USAGE, "--magasin : infra ou serveur")
    _PERIMETRE = magasins


def magasins_secrets() -> Tuple[str, ...]:
    """Les magasins secrets que CE processus peut chercher, lire et écrire (le périmètre, sinon les deux)."""
    return _PERIMETRE if _PERIMETRE is not None else MAGASINS_PERIMETRABLES


class Contexte:
    def __init__(self, config: Optional[Config] = None) -> None:
        self.config = config or charger()
        self.etat = Etat(self.config)
        self.git = Git(self.config)
        self.age = Age(self.config)
        self._pins: Optional[epingles_mod.Pins] = None
        self._secret: Optional[ClesFamille] = None
        self._perso: Optional[ClesPerso] = None
        # La porte qui a SERVI les clés perso de ce processus ("session", "enclave" ou "appareil"), None tant qu'aucune
        # n'a servi. Seules la session et l'enclave prouvent l'utilisateur ; la porte appareil ne prouve que « cet appareil »
        # (revue AVAL R1) : `attribution.resoudre` s'en sert, jamais d'une déduction de l'appelant.
        self.porte_perso: Optional[str] = None
        self._session: Optional[ClesPerso] = _SESSION
        self.commit: Optional[str] = None
        self._alarmes_dites = False
        self.verrou_occupe = False
        self.fetch_refuse = False  # le dernier fetch de CE processus a été refusé par le portier

    # ── épingles et destinataires ──────────────────────────────────────────────────────────

    def pins(self) -> epingles_mod.Pins:
        """Les épingles de cette commande (format, empreintes, dernière transition adoptée), lues UNE fois."""
        if self._pins is None:
            self._pins = epingles_mod.charger_pins(self.config.epingles)
        return self._pins

    def epingles(self) -> Dict[str, str]:
        """Les empreintes épinglées : cinq en format 1, sept en format 2, huit en format 3."""
        return self.pins().blobs

    def invalider_epingles(self) -> None:
        """À appeler quand le fichier d'épingles vient d'être réécrit (avance de chaîne, adoption)."""
        self._pins = None

    def chemins_epingles(self) -> Tuple[str, ...]:
        return tuple(self.epingles())

    def ecarts_a(self, tete: str) -> Tuple[List[str], Dict[str, str]]:
        """(chemins épinglés qui diffèrent à `tete`, empreintes de tête de tous les chemins de clés V3)."""
        a_la_tete = self.git.arbre(tete, list(epingles_mod.CHEMINS_V3))
        return epingles_mod.ecarts(self.epingles(), a_la_tete), a_la_tete

    def explication_ecarts(self, ecarts: List[str], a_la_tete: Dict[str, str]) -> str:
        """Le motif d'un écart d'épingle. Un appareil de format 1 devant un dépôt qui porte une chaîne d'autorités
        n'est pas victime d'une altération : il n'a pas migré (message dit, au lieu d'une erreur d'intégrité brute)."""
        if self.pins().format == 1 and a_la_tete.get(epingles_mod.CHEMIN_REGISTRE):
            return ("appareil non migré : le dépôt est passé aux appareils et capacités (%s) ; mettre la CLI à jour si "
                    "elle est ancienne, puis « coffre appareils adopter --ancre <ancre> » (ancre lue dans Coffre.app)"
                    % ", ".join(ecarts))
        return "clés ou destinataires changés à la tête : %s" % ", ".join(ecarts)

    def epingle(self, chemin: str) -> str:
        """L'empreinte ÉPINGLÉE d'un des cinq fichiers de clés — la seule source : la lecture de
        ce fichier, l'épingle écrite dans un matériau de session et celle qu'on lui compare."""
        return self.epingles()[chemin]

    def fichier_epingle(self, chemin: str) -> bytes:
        """Un des cinq fichiers de clés, lu PAR SON EMPREINTE épinglée (jamais au chemin)."""
        return self.git.lire(self.epingle(chemin))

    def destinataires(self, magasin: str) -> Tuple[List[str], str]:
        chemin = epingles_mod.recipients_de(magasin)
        sha = self.epingles()[chemin]
        texte = self.git.lire(sha).decode("utf-8", "replace")
        return lire_destinataires(texte), sha

    # ── clés ───────────────────────────────────────────────────────────────────────────────

    def cles_secret(self) -> ClesFamille:
        """k_secret : `cles/secret.age` (épinglé) par la clé fichier infra — ou, si la clé de
        coffre perso est déjà déballée dans cette commande, par elle (elle est destinataire
        d'infra) : c'est ce qui permet `rechiffrer infra` après la perte de la clé fichier."""
        if self._secret is None:
            k = _cle_32(self.clair_secret_age(), "k_secret", "cles/secret.age")
            self._secret = ClesFamille(*ci.deriver(k))
        return self._secret

    def clair_secret_age(self) -> bytes:
        """Le clair de `cles/secret.age` (épinglé), pour le RÉ-ENVELOPPER vers de nouveaux destinataires d'infra
        (une approbation ou une révocation). Il reste en mémoire de la commande : ni disque, ni argument, ni affichage."""
        blob = self.fichier_epingle("cles/secret.age")
        try:
            return self.age.dechiffrer_fichier(blob, self.config.cle_infra)
        except ErreurCoffre:
            if self._perso is None:
                raise
            return self.age.dechiffrer_memoire(blob, self._perso.identite)

    def clair_site_age(self) -> bytes:
        """Le clair de `cles/site.age` (épinglé), pour le RÉ-ENVELOPPER vers la nouvelle liste perso (approbation ou
        révocation : le fichier SUIT la liste, FORMAT § 12). Jumeau de `clair_secret_age`, pour le magasin perso :
        la clé fichier de l'appareil d'abord (elle est destinataire de perso si l'appareil a `lire:perso`), sinon la
        clé de coffre perso, que la porte de la commande donne (session, enclave : UNE invite). Un appareil qui n'a ni
        l'une ni l'autre ne peut pas approuver : l'erreur de la porte est rendue telle quelle. Le clair est VÉRIFIÉ
        (forme fermée de § 12.1) avant d'être rendu ; il reste en mémoire de la commande, jamais écrit ni affiché."""
        blob = self.fichier_epingle(epingles_mod.CHEMIN_SITE)
        try:
            clair = self.age.dechiffrer_fichier(blob, self.config.cle_infra)
        except ErreurCoffre:
            perso = self._perso or self.cles_perso("approbation : cles/site.age à ré-envelopper")
            clair = self.age.dechiffrer_memoire(blob, perso.identite)
        try:
            valider_clair_site(json.loads(clair.decode("utf-8")), INTEGRITE, "cles/site.age")
        except ValueError:
            raise ErreurCoffre(INTEGRITE, "cles/site.age : clair illisible") from None
        return clair

    def a_une_session(self) -> bool:
        """Le processus a reçu la session de Coffre.app (`--cles-perso-fd`) : l'écrivain est l'utilisateur
        (attribution.py)."""
        return self._session is not None

    def porte_previsible(self) -> str:
        """La porte que `cles_perso` prendra, SANS l'ouvrir (donc sans invite) : le choix est fait ICI, une seule fois,
        pour que le refus précoce d'une écriture et la porte réellement prise ne puissent pas diverger."""
        if self._session is not None:
            return "session"
        if os.path.exists(self.config.identite_enclave):
            return "enclave"
        return "appareil"

    def cles_perso(self, objet: str) -> ClesPerso:
        """Les clés perso de cette commande, UNE fois, par TROIS portes essayées dans cet ordre, SANS repli de l'une sur
        l'autre (docs/SESSION.md inv. 4 et 5, `portes.py`) :

        1. la session si le processus en a reçu une (SESSION § 2.2, aucune invite) ;
        2. l'enclave si son fichier d'identité EXISTE (UNE invite par commande) ;
        3. l'appareil, sinon : `cles/site.age` ouvert par la clé fichier de l'appareil (FORMAT § 12).

        Dit sur stderr QUOI et QUI le demande, AVANT l'invite (R18)."""
        if self._perso is None:
            porte = self.porte_previsible()
            if porte == "session":
                # Jamais de repli sur l'enclave : une session qui échoue plus loin (clé qui ne
                # déchiffre pas, sceau faux) rend son code, elle n'est pas « réessayée » derrière
                # le dos de l'appelant (SESSION, invariant 5).
                avertir("lecture perso par session : %s, par %s" % (objet, processus_parent(self.config)))
                self._perso = self._session
            elif porte == "enclave":
                # Ce qui choisit la porte est l'EXISTENCE du fichier, pas le succès du déballage : une enclave qui
                # existe et échoue (mot de passe refusé, clé matérielle absente) rend son échec. Un repli sur la
                # porte appareil ferait d'un refus fort un passage par la porte faible.
                _, ident, k = self.deballer_perso(objet)
                self._perso = cles_perso_de(ident, k)
            else:
                from . import portes  # ici et non en tête : `portes` importe ce module
                self._perso = portes.porte_appareil(self, objet)
            self.porte_perso = porte
        return self._perso

    def deballer_perso(self, objet: str) -> Tuple[str, str, bytes]:
        """(épingle, clé de coffre perso, k_site) : `cles/perso.age` lu PAR SON ÉPINGLE, déballé
        par l'identité de l'enclave — l'invite macOS. Dit QUOI et QUI, AVANT l'invite (R18).
        L'épingle rendue est celle du blob déballé : un matériau de session ne peut pas en porter
        une autre."""
        avertir("lecture perso demandée : %s, par %s" % (objet, processus_parent(self.config)))
        epingle = self.epingle("cles/perso.age")
        clair = self.age.dechiffrer_fichier(self.git.lire(epingle), self.config.identite_enclave, borne=300)
        try:
            d = json.loads(clair.decode("utf-8"))
        except ValueError:
            raise ErreurCoffre(INTEGRITE, "cles/perso.age : clair illisible") from None
        ident, k = valider_clair_perso(d, INTEGRITE, "cles/perso.age")
        return epingle, ident, k

    # ── synchronisation ────────────────────────────────────────────────────────────────────

    def synchroniser(self, force: bool, borne: float) -> bool:
        """Fetch borné (ou non, si l'intervalle n'est pas écoulé). Rend True si un fetch a réussi.

        Sous le verrou de l'appareil : si un autre `coffre` fetche déjà, on n'attend pas plus
        que la borne — on lit l'état local."""
        with self.etat.verrou(borne=borne) as tenu:
            if not tenu:
                self.verrou_occupe = True
                return False
            d = self.etat.lire()
            maintenant = time.time()
            if (not force and not d["a_rafraichir"]
                    and maintenant - float(d["derniere_tentative_fetch"]) < self.config.intervalle_fetch
                    and self.git.resoudre() is not None):
                return False
            self.git.initialiser()
            self.git.nettoyer_verrous()
            res = self.git.fetch(borne)
            self.fetch_refuse = res.refuse
            tete = self.git.resoudre()
            ecarts, explication = [], ""
            progres = avance.Resultat()
            if tete is not None and self._epingles_disponibles():
                # La chaîne d'abord : des épingles de format 2 n'avancent que par des transitions vérifiées, et
                # l'écart se mesure ENSUITE contre les épingles avancées (jamais contre celles d'avant).
                try:
                    progres = avance.tenter(self, tete)
                except ErreurCoffre as e:  # dépôt illisible, ssh-keygen absent… : rien n'avance, l'écart parlera
                    progres.messages.append("chaîne d'autorités non avancée (code %d) : %s" % (e.code, e.message))
                for m in progres.messages:
                    avertir(m)
                ecarts, a_la_tete = self.ecarts_a(tete)
                explication = self.explication_ecarts(ecarts, a_la_tete) if ecarts else ""
            attente_confirmee = []
            perdues = []
            for chemin, e in d["en_attente"].items():
                if tete and self.git.est_ancetre(e["commit"], tete):
                    attente_confirmee.append(chemin)
                elif res.ok:
                    perdues.append(chemin)

            def appliquer(d: Dict) -> None:
                d["derniere_tentative_fetch"] = maintenant
                if res.ok:
                    d["dernier_fetch_reussi"] = maintenant
                    d["derniere_erreur_fetch"] = ""
                    d["a_rafraichir"] = False
                    self.etat.baisser(d, "recul")
                elif res.recul:
                    d["derniere_erreur_fetch"] = res.message
                    self.etat.lever(d, "recul", "le serveur a reculé : état local gardé, écritures refusées")
                elif res.refuse or not est_un_refus_memorise(d.get("derniere_erreur_fetch")):
                    d["derniere_erreur_fetch"] = res.message
                # sinon (R9b) : un refus déjà mémorisé que ce simple échec réseau ne démentit pas reste dit tel quel
                for c in attente_confirmee:
                    d["en_attente"].pop(c, None)
                if perdues:
                    self.etat.lever(d, "ecriture_perdue", "%d écriture(s) acquittée(s) absente(s) de la tête "
                                    "du serveur" % len(perdues))
                if tete is not None and self._epingles_disponibles():
                    for type_, detail in progres.alarmes:
                        self.etat.lever(d, type_, detail)
                    for type_ in progres.a_baisser:
                        self.etat.baisser(d, type_)
                    if ecarts:
                        self.etat.lever(d, "epingle", explication)
                    else:
                        self.etat.baisser(d, "epingle")

            self.etat.modifier(appliquer, verrou_tenu=True)
            return res.ok

    def _epingles_disponibles(self) -> bool:
        try:
            self.epingles()
            return True
        except ErreurCoffre:
            return False

    def preparer_lecture(self) -> str:
        """Fetch si l'intervalle est écoulé ou si une écriture l'exige, puis UN commit."""
        self.synchroniser(force=False, borne=self.config.borne_fetch)
        commit = self.git.resoudre()
        self._dire_alarmes_et_fraicheur()
        if commit is None:
            if self.fetch_refuse:
                raise ErreurCoffre(REFUSE, "appareil refusé par le portier : clone vide, rien ne peut être lu")
            raise ErreurCoffre(CONNEXION, "clone vide : aucun fetch n'a encore réussi")
        self.commit = commit
        return commit

    def preparer_ecriture(self) -> str:
        """Fetch FORCÉ qui doit réussir (sinon 3 : rien n'est parti), puis épingles vérifiées."""
        self.epingles()
        ok = self.synchroniser(force=True, borne=self.config.borne_fetch_ecriture)
        d = self.etat.lire()
        self._dire_alarmes_et_fraicheur()
        for a in ALARMES_BLOQUANTES:
            if a in d["alarmes"]:
                quoi = "épingle" if a == "epingle" else a
                raise ErreurCoffre(INTEGRITE, "écriture refusée : alarme « %s » (%s)" % (quoi, d["alarmes"][a]["detail"]))
        if not ok:
            if self.verrou_occupe:
                raise ErreurCoffre(CONNEXION, "verrou de l'appareil occupé (un autre « coffre » fetche) : "
                                              "rien n'a été envoyé, relancer")
            if self.fetch_refuse:
                raise ErreurCoffre(REFUSE, "appareil refusé par le portier (inactif, inconnu ou sans capacité de lecture) : "
                                           "rien n'a été envoyé — « coffre diagnostic »")
            raise ErreurCoffre(CONNEXION, "service injoignable (%s) : rien n'a été envoyé"
                               % (d.get("derniere_erreur_fetch") or "fetch impossible"))
        commit = self.git.resoudre()
        if commit is None:
            raise ErreurCoffre(CONNEXION, "tête introuvable après fetch : rien n'a été envoyé")
        ecarts, a_la_tete = self.ecarts_a(commit)
        if ecarts:
            explication = self.explication_ecarts(ecarts, a_la_tete)
            self.etat.lever_seule("epingle", explication)
            raise ErreurCoffre(INTEGRITE, "écriture refusée : %s" % (
                explication if explication.startswith("appareil non migré")
                else "%s diffère de l'épingle" % ", ".join(ecarts)))
        self.commit = commit
        return commit

    def _dire_alarmes_et_fraicheur(self) -> None:
        if self._alarmes_dites:
            return
        self._alarmes_dites = True
        d = self.etat.lire()
        for type_, a in sorted(d["alarmes"].items()):
            avertir("ALARME %s : %s (depuis %s) — voir « coffre diagnostic »" % (type_, a.get("detail"), a.get("depuis")))
        dernier = float(d.get("dernier_fetch_reussi") or 0)
        if dernier and time.time() - dernier > FRAICHEUR_MAX:
            avertir("avertissement : dernier fetch réussi il y a %d h — valeurs possiblement périmées"
                    % ((time.time() - dernier) // 3600))

    # ── écritures acquittées pas encore vues (lire ses propres écritures, R16) ───────────────

    def en_attente(self, chemin: str) -> Optional[Dict]:
        """L'écriture acquittée pour `chemin`, si le commit lu ne la contient pas encore ET que
        ce commit est celui sur lequel elle a été posée (sinon elle est caduque ou perdue)."""
        e = self.etat.lire()["en_attente"].get(chemin)
        if not e or self.commit is None:
            return None
        if e.get("base") != self.commit:
            return None
        if self.git.est_ancetre(e["commit"], self.commit):
            return None
        return e

    def noter_en_attente(self, versions: Dict[str, Optional[str]], commit: str, base: str) -> None:
        def f(d: Dict) -> None:
            for chemin, version in versions.items():
                d["en_attente"][chemin] = {"version": version, "commit": commit, "base": base,
                                           "depuis": time.time()}
            d["a_rafraichir"] = True
        self.etat.modifier(f)


def _cle_32(clair: bytes, nom: str, fichier: str) -> bytes:
    try:
        d = json.loads(clair.decode("utf-8"))
        k = base64.b64decode(d[nom], validate=True)
    except (ValueError, KeyError, TypeError):
        raise ErreurCoffre(INTEGRITE, "%s : clair illisible" % fichier) from None
    if d.get("format") != 1 or len(k) != 32:
        raise ErreurCoffre(INTEGRITE, "%s : %s invalide" % (fichier, nom))
    return k


def processus_parent(config: Config) -> str:
    ppid = os.getppid()
    r = processus.lancer([config.ps, "-o", "comm=", "-p", str(ppid)], borne=5,
                         env={"PATH": "/usr/bin:/bin", "LANG": "C"})
    nom = os.path.basename(r.sortie.decode("utf-8", "replace").strip()) if r.ok else ""
    return "%s (pid %d)" % (nom or "processus inconnu", ppid)


PROGRAMMES_AGENTS = ("claude", "codex", "hermes")


def lieu_de_l_ecrivain(config: Config) -> Dict[str, object]:
    """D'OÙ écrit un agent : son dossier de travail, et la session d'agent qui l'a lancé (le premier
    ancêtre dont le programme est un agent connu). Scellé dans la version écrite (attribution.py) pour
    que Coffre.app retrouve la session et permette à l'utilisateur de lui écrire. Un `ps` unique, parcouru en mémoire ; aucun échec ne bloque l'écriture."""
    lieu: Dict[str, object] = {}
    try:
        lieu["cwd"] = os.getcwd()
    except OSError:
        pass  # dossier courant supprimé (FileNotFoundError) ou illisible : « aucun échec ne bloque l'écriture » (R20)
    for pid, nom in ancetres(config):
        if nom.lower() in PROGRAMMES_AGENTS:
            lieu["session_pid"] = pid
            lieu["programme"] = nom
            break
    return lieu


def ancetres(config: Config) -> List[Tuple[int, str]]:
    """(pid, programme) de la chaîne des processus qui ont lancé celui-ci, du plus proche au plus lointain."""
    r = processus.lancer([config.ps, "-A", "-o", "pid=,ppid=,comm="], borne=5,
                         env={"PATH": "/usr/bin:/bin", "LANG": "C"})
    table: Dict[int, Tuple[int, str]] = {}
    for ligne in r.sortie.decode("utf-8", "replace").splitlines() if r.ok else ():
        morceaux = ligne.split(None, 2)
        if len(morceaux) == 3 and morceaux[0].isdigit() and morceaux[1].isdigit():
            table[int(morceaux[0])] = (int(morceaux[1]), os.path.basename(morceaux[2].strip()))
    sortie: List[Tuple[int, str]] = []
    pid = os.getppid()
    while pid > 1 and pid in table and len(sortie) < 16:
        parent, nom = table[pid]
        sortie.append((pid, nom))
        pid = parent
    return sortie


def verifier_empreinte_ecrite(contenu: bytes, rendue: str) -> bool:
    return empreinte_blob(contenu) == rendue
