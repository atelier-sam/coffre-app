"""Les gestes d'administration, en ligne de commande DANS le conteneur (jamais par l'API) :

  initialiser <dépôt>          dépôt NU vide, SHA-1, réfs « files », branche main, réglages durcis
  verifier                     le dépôt en service est-il un dépôt du coffre sain ? (lecture seule)
  ecrire-cles --appareil <nom> les fichiers de clés et de destinataires (cérémonie), JSON sur stdin
  bundle <chemin>              paquet git complet sous verrou, vérifié, posé par renommage (R9)
  gc                           ramasse-miettes sous verrou, puis fsck complet

POURQUOI `ecrire-cles` LIT DU JSON ET PAS UNE ARCHIVE TAR : une archive porte des chemins, des
types (liens, dossiers, périphériques) et des droits choisis par qui la fabrique ; il faudrait
les refuser un à un. Un objet JSON dont les chemins appartiennent à un ensemble FERMÉ (les cinq
chemins de FORMAT § 1, plus ceux de FORMAT § 11 : autorités, registre, transitions et leurs
signatures) ne peut pas en porter d'autre : l'état « un fichier inattendu entre dans le dépôt »
est impossible par forme.

    {"fichiers": {"<chemin>": {"contenu_b64": "<base64>", "version_attendue": "absent"|"<sha>"}, …}}

Chaque fichier porte sa `version_attendue` (comparaison-échange, comme l'API) : une cérémonie ne
remplace jamais en aveugle une clé que quelqu'un d'autre a changée. Refus aussi (cohérence après
le lot, états rendus impossibles plutôt que vérifiés plus tard) : un `.age-recipients` illisible
ou d'une forme non admise ; un `cles/*.age` qui n'est pas un fichier age v1 ; un dépôt qui, après
le lot, n'aurait pas ses CINQ fichiers de clés V1 (toujours présents, quoi qu'il arrive aux
fichiers d'autorité) ; un `cles/secret.age` dont les stanzas ne correspondent
pas au `infra/.age-recipients` résultant (FORMAT § 2 : « chiffré pour les destinataires
d'infra ») ; un changement de `infra/.age-recipients` sans `cles/secret.age` rechiffré dans le
même lot. Même règle pour le jumeau de `secret.age` côté perso, `cles/site.age` (P7b, FORMAT § 12) :
présent seulement quand la cérémonie l'a posé (jamais exigé, jamais retiré), ses stanzas suivent
`perso/.age-recipients`, et un changement de cette liste l'exige ré-enveloppé dans le même lot.
L'auteur du commit est un appareil ACTIF (FORMAT § 8), jamais un nom libre.

FICHIERS D'AUTORITÉ (FORMAT § 11, API § 7.3). Le service ne VÉRIFIE aucune signature (c'est le
rôle des appareils et du synchroniseur, par `ssh-keygen -Y verify`) ; il garde les FORMES :
  · `cles/autorites.json` ≤ 4 Kio, `cles/registre.json` ≤ 64 Kio, `cles/transitions/<n>.json`
    ≤ 16 Kio, chacun un objet JSON ; une signature `.sig` ≤ 16 Kio, enveloppe SSHSIG armée ;
  · un registre (ou une transition) et sa signature vont PAR PAIRE, dans le MÊME lot : une
    signature porte sur les octets de son fichier, l'un ne change jamais sans l'autre ;
  · une transition s'écrit UNE fois (`version_attendue` = « absent ») : l'historique ne se réécrit pas.
"""
from __future__ import annotations

import base64
import binascii
import json
import os
from collections import Counter
from pathlib import Path
from typing import Dict, List, Optional

from . import MAGASINS
from . import age
from . import journal as jl
from .appareils import appareil_admis
from .config import Chemins
from .depot import (CHEMIN_AUTORITES, CHEMIN_CLE_SECRET, CHEMIN_CLE_SITE, CHEMIN_REGISTRE, CHEMIN_REGISTRE_SIG,
                    CHEMINS_ADMIN, CHEMINS_V1, REF, RX_SHA, Depot, chemin_destinataires, est_chemin_admin,
                    est_transition)
from .git import ErreurGit, Git
from .verrou import verrou_exclusif

REGLAGES = (
    ("coffre.format", "1"),
    ("core.fsync", "committed"),
    ("gc.auto", "0"),
    ("gc.autoDetach", "false"),
    ("maintenance.auto", "false"),
    ("core.logAllRefUpdates", "false"),
    ("core.hooksPath", "/dev/null"),
    ("receive.denyNonFastForwards", "true"),
    ("receive.denyDeletes", "true"),
)


class ErreurAdmin(RuntimeError):
    """Un geste d'administration refusé ; `code` = le code de sortie de la commande."""

    def __init__(self, message: str, code: int = 1):
        super().__init__(message)
        self.code = code


# ── initialiser / verifier ─────────────────────────────────────────────────────────────────────
def verifier_depot(chemin: Path, proprietaire: Optional[int] = None) -> List[str]:
    """Les écarts entre `chemin` et un dépôt du coffre sain. Vide = sain. Lecture seule."""
    chemin = Path(chemin)
    if not chemin.is_dir():
        return ["dépôt introuvable : %s" % chemin]
    ecarts: List[str] = []
    uid = os.geteuid() if proprietaire is None else proprietaire
    if os.stat(chemin).st_uid != uid:
        ecarts.append("le dépôt appartient à l'uid %d, pas à %d (le service n'écrit que chez lui)"
                      % (os.stat(chemin).st_uid, uid))
        return ecarts  # git refuserait tout (« dubious ownership ») : inutile d'aller plus loin
    git = Git(chemin)

    def lire(arguments: List[str]) -> Optional[str]:
        r = git.executer(arguments)
        return r.stdout.decode("utf-8", "replace").strip() if r.returncode == 0 else None

    if lire(["rev-parse", "--is-bare-repository"]) != "true":
        return ecarts + ["pas un dépôt git NU"]
    if lire(["rev-parse", "--show-object-format"]) != "sha1":
        ecarts.append("format d'objets différent de sha1 (API : empreintes de 40 hex)")
    if lire(["rev-parse", "--show-ref-format"]) != "files":
        ecarts.append("format de réfs différent de « files »")
    if lire(["symbolic-ref", "HEAD"]) != REF:
        ecarts.append("HEAD ne désigne pas %s" % REF)
    for cle, valeur in REGLAGES:
        lu = lire(["config", "--local", "--get", cle])
        if lu != valeur:
            ecarts.append("réglage %s = %r au lieu de %r" % (cle, lu, valeur))
    crochets = chemin / "hooks"
    if crochets.exists() and any(crochets.iterdir()):
        ecarts.append("un dossier hooks/ non vide")
    try:
        Depot(chemin).etat()
    except Exception as e:  # noqa: BLE001 — dit, jamais tu
        ecarts.append("état de la branche illisible ou invalide : %s" % e)
    return ecarts


def initialiser(chemin: Path) -> str:
    chemin = Path(chemin)
    if chemin.exists():
        if not chemin.is_dir():
            raise ErreurAdmin("%s existe et n'est pas un dossier" % chemin)
        if any(chemin.iterdir()):
            ecarts = verifier_depot(chemin)
            if not ecarts:
                return "déjà initialisé : %s (rien n'a été touché)" % chemin
            raise ErreurAdmin("%s n'est pas vide et n'est pas un dépôt du coffre sain — refus d'y toucher :\n  %s"
                              % (chemin, "\n  ".join(ecarts)))
    else:
        chemin.mkdir(mode=0o700)
    os.chmod(chemin, 0o700)
    git = Git(chemin)
    git.sortie(["init", "--bare", "--quiet", "--template=", "--object-format=sha1", "--ref-format=files",
                "--initial-branch=main", str(chemin)])
    for cle, valeur in REGLAGES:
        git.sortie(["config", "--local", cle, valeur])
    os.close(os.open(str(chemin / "coffre.lock"), os.O_RDWR | os.O_CREAT, 0o600))
    ecarts = verifier_depot(chemin)
    if ecarts:
        raise ErreurAdmin("initialisation incomplète :\n  %s" % "\n  ".join(ecarts), code=3)
    return "initialisé : %s" % chemin


# ── ecrire-cles ────────────────────────────────────────────────────────────────────────────────
def _decoder(contenu_b64: object) -> bytes:
    if not isinstance(contenu_b64, str):
        raise ErreurAdmin("contenu_b64 : une chaîne base64 attendue", 2)
    try:
        brut = base64.b64decode(contenu_b64.encode("ascii"), validate=True)
    except (UnicodeEncodeError, binascii.Error, ValueError):
        raise ErreurAdmin("contenu_b64 : base64 standard attendu", 2) from None
    if base64.b64encode(brut).decode("ascii") != contenu_b64:
        raise ErreurAdmin("contenu_b64 : base64 non canonique", 2)
    if len(brut) > age.TAILLE_MAX:
        raise ErreurAdmin("fichier de plus de %d octets" % age.TAILLE_MAX, 2)
    return brut


# FORMAT § 11 : bornes de taille des fichiers d'autorité (la signature : 16 Kio, comme côté CLI).
TAILLE_AUTORITES = 4 * 1024
TAILLE_REGISTRE = 64 * 1024
TAILLE_TRANSITION = 16 * 1024
TAILLE_SIGNATURE = 16 * 1024
_DEBUT_SIGNATURE = b"-----BEGIN SSH SIGNATURE-----\n"
_FIN_SIGNATURE = b"-----END SSH SIGNATURE-----\n"


def _verifier_autorite(chemin: str, contenu: bytes) -> None:
    """La FORME d'un fichier d'autorité (jamais sa signature : le service n'en vérifie aucune)."""
    if chemin.endswith(".sig"):
        if len(contenu) > TAILLE_SIGNATURE:
            raise ErreurAdmin("%s : plus de %d Kio" % (chemin, TAILLE_SIGNATURE // 1024), 2)
        if not (contenu.startswith(_DEBUT_SIGNATURE) and contenu.endswith(_FIN_SIGNATURE) and contenu.isascii()):
            raise ErreurAdmin("%s : enveloppe SSHSIG armée attendue" % chemin, 2)
        return
    borne = TAILLE_AUTORITES if chemin == CHEMIN_AUTORITES else TAILLE_REGISTRE if chemin == CHEMIN_REGISTRE \
        else TAILLE_TRANSITION
    if len(contenu) > borne:
        raise ErreurAdmin("%s : plus de %d Kio" % (chemin, borne // 1024), 2)
    try:
        objet = json.loads(contenu.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise ErreurAdmin("%s : JSON illisible" % chemin, 2) from None
    if not isinstance(objet, dict):
        raise ErreurAdmin("%s : un objet JSON attendu" % chemin, 2)


def _partenaire_signature(chemin: str) -> Optional[str]:
    """Le fichier qui va PAR PAIRE avec `chemin` (registre ou transition ↔ sa signature), sinon None."""
    if chemin.endswith(".sig"):
        return chemin[:-4]
    if chemin == CHEMIN_REGISTRE or est_transition(chemin):
        return chemin + ".sig"
    return None


def _action_du_chemin(chemin: str) -> str:
    """L'action de journal d'un fichier écrit par `ecrire-cles` : cles (V1) · registre · transition."""
    if est_transition(chemin):
        return "transition"
    return "registre" if chemin in (CHEMIN_AUTORITES, CHEMIN_REGISTRE, CHEMIN_REGISTRE_SIG) else "cles"


def ecrire_cles(chemins: Chemins, appareil: str, entree: bytes, horloge=jl.maintenant) -> Dict[str, object]:
    if not appareil_admis(appareil, chemins.appareils):
        raise ErreurAdmin("appareil « %s » absent ou inactif dans appareils.json : l'auteur d'un commit est un "
                          "appareil actif (FORMAT § 8)" % appareil[:40], 2)
    try:
        d = json.loads(entree.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise ErreurAdmin("entrée : JSON illisible", 2) from None
    if not isinstance(d, dict) or set(d) != {"fichiers"} or not isinstance(d["fichiers"], dict) or not d["fichiers"]:
        raise ErreurAdmin("entrée : {\"fichiers\": {<chemin>: {contenu_b64, version_attendue}}} attendu", 2)
    demandes: Dict[str, tuple] = {}
    for chemin, fiche in d["fichiers"].items():
        if not est_chemin_admin(chemin):
            raise ErreurAdmin("chemin non admis : seuls %s, et cles/transitions/<n>.json[.sig]"
                              % ", ".join(CHEMINS_ADMIN), 2)
        if not isinstance(fiche, dict) or set(fiche) != {"contenu_b64", "version_attendue"}:
            raise ErreurAdmin("%s : {contenu_b64, version_attendue} attendu" % chemin, 2)
        v = fiche["version_attendue"]
        if not (isinstance(v, str) and (v == "absent" or RX_SHA.fullmatch(v))):
            raise ErreurAdmin("%s : version_attendue = « absent » ou 40 hex" % chemin, 2)
        if est_transition(chemin) and v != "absent":
            raise ErreurAdmin("%s : une transition s'écrit UNE fois (version_attendue = « absent »)" % chemin, 2)
        contenu = _decoder(fiche["contenu_b64"])
        try:
            if chemin.endswith(".age-recipients"):
                age.lire_destinataires(contenu)
            elif chemin.endswith(".age"):
                age.verifier_fichier(contenu, None)
            else:
                _verifier_autorite(chemin, contenu)
        except (age.DestinatairesInvalides, age.AgeInvalide) as e:
            raise ErreurAdmin("%s : %s" % (chemin, e.detail), 2) from None
        demandes[chemin] = (contenu, v)

    depot = Depot(chemins.depot, chemins.attente_verrou)
    journal = jl.Journal(chemins.journal)
    with depot.transaction() as tx:
        etat = tx.etat
        for chemin, (_, v) in demandes.items():
            actuelle = etat.version(chemin) or "absent"
            if actuelle != v:
                raise ErreurAdmin("%s : version actuelle %s, attendue %s — rien n'est écrit" % (chemin, actuelle, v), 1)
        avant = dict(etat.fichiers)
        contenus = {}
        for chemin, (contenu, _) in demandes.items():
            contenus[chemin] = contenu

        def contenu_apres(chemin: str) -> Optional[bytes]:
            if chemin in contenus:
                return contenus[chemin]
            sha = avant.get(chemin)
            return depot.blob(sha) if sha else None

        manquants = [c for c in CHEMINS_V1 if contenu_apres(c) is None]
        if manquants:
            raise ErreurAdmin("après ce lot il manquerait : %s — le coffre ne se tient qu'avec ses cinq fichiers "
                              "de clés V1" % ", ".join(manquants), 1)
        # Une signature porte sur les OCTETS de son fichier (FORMAT § 11.1) : l'un ne change jamais sans l'autre.
        orphelins = [c for c in demandes if _partenaire_signature(c) and _partenaire_signature(c) not in demandes]
        if orphelins:
            raise ErreurAdmin("fichier d'autorité sans son partenaire dans le MÊME lot : %s — un registre et une "
                              "transition vont PAR PAIRE avec leur .sig" % ", ".join(orphelins), 1)
        infra = chemin_destinataires("infra")
        if infra in demandes and avant.get(infra) is not None and CHEMIN_CLE_SECRET not in demandes:
            raise ErreurAdmin("infra/.age-recipients change sans cles/secret.age rechiffré dans le même lot", 1)
        try:
            age.verifier_fichier(contenu_apres(CHEMIN_CLE_SECRET), Counter(age.lire_destinataires(contenu_apres(infra))))
        except age.AgeInvalide as e:
            raise ErreurAdmin("cles/secret.age ne correspond pas à infra/.age-recipients : %s" % e.detail, 1) from None
        # `cles/site.age` (P7b, FORMAT § 12) : jumeau de `secret.age` pour le magasin perso. PRÉSENCE CONDITIONNELLE
        # (un dépôt d'avant la cérémonie n'en a pas) ; une fois posé il suit la liste perso comme `secret.age` suit la
        # liste infra. Il n'y a aucune voie pour le retirer : ce lot ne peut qu'écrire, et l'API ne touche que des entrées.
        if contenu_apres(CHEMIN_CLE_SITE) is not None:
            perso = chemin_destinataires("perso")
            if perso in demandes and avant.get(perso) is not None and CHEMIN_CLE_SITE not in demandes:
                raise ErreurAdmin("perso/.age-recipients change sans cles/site.age rechiffré dans le même lot", 1)
            try:
                age.verifier_fichier(contenu_apres(CHEMIN_CLE_SITE),
                                     Counter(age.lire_destinataires(contenu_apres(perso))))
            except age.AgeInvalide as e:
                raise ErreurAdmin("cles/site.age ne correspond pas à perso/.age-recipients : %s" % e.detail, 1) from None
        n = len(demandes)
        t = horloge()
        res = tx.appliquer(contenus, "coffre/v1 cles %d fichier%s" % (n, "s" if n > 1 else ""), appareil,
                           int(t.timestamp()))
        evenements = []
        for chemin in demandes:
            magasin = chemin.split("/")[0] if chemin.split("/")[0] in MAGASINS else None
            evenements.append(jl.evenement(t, appareil, _action_du_chemin(chemin), magasin, None, res.blobs[chemin], res.commit,
                                           "inchange" if res.inchange else "ok"))
        journal.ecrire_sans_echouer(evenements)
    return {"commit": res.commit, "versions": {c: res.blobs[c] for c in demandes}}


# ── bundle / gc ────────────────────────────────────────────────────────────────────────────────
def bundle(depot_chemin: Path, sortie: Path, attente: float = 300.0) -> Dict[str, object]:
    """Paquet COHÉRENT pour borgmatic (R9) : pris sous le verrou (aucun commit ne peut tomber
    pendant), vérifié (`git bundle verify` et la tête qu'il porte), puis posé par RENOMMAGE —
    un paquet raté ne remplace jamais le précédent. Dépôt vide : rien à empaqueter, code 0."""
    depot = Depot(depot_chemin)
    sortie = Path(sortie)
    if not sortie.is_absolute():
        raise ErreurAdmin("chemin du paquet : absolu attendu", 2)
    if not sortie.parent.is_dir():
        raise ErreurAdmin("dossier du paquet introuvable : %s" % sortie.parent, 2)
    with verrou_exclusif(depot.chemin, attente):
        # Un paquet provisoire d'un `bundle` TUÉ (délai du crochet, arrêt du conteneur) : sous le
        # verrou, aucun autre n'est en cours — il est périmé par construction.
        for reste in sortie.parent.glob(".%s.en-cours-*" % sortie.name):
            reste.unlink()
        tete = depot.tete()
        if tete is None:
            return {"paquet": None, "tete": None, "octets": 0, "note": "dépôt vide : aucun paquet"}
        provisoire = sortie.parent / (".%s.en-cours-%d" % (sortie.name, os.getpid()))
        try:
            depot.git.sortie(["bundle", "create", "--quiet", str(provisoire), "--all"], delai=600)
            depot.git.sortie(["bundle", "verify", "--quiet", str(provisoire)], delai=600)
            tetes = depot.git.sortie(["bundle", "list-heads", str(provisoire)]).decode("ascii").split("\n")
            if "%s %s" % (tete, REF) not in tetes:
                raise ErreurAdmin("le paquet ne porte pas %s à %s" % (REF, tete), 3)
            fd = os.open(str(provisoire), os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
            os.replace(provisoire, sortie)
            fd = os.open(str(sortie.parent), os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        finally:
            if provisoire.exists():
                provisoire.unlink()
    return {"paquet": str(sortie), "tete": tete, "octets": sortie.stat().st_size}


def gc(depot_chemin: Path, attente: float = 600.0) -> Dict[str, str]:
    """`git gc` SOUS le verrou (aucun écrivain ne peut perdre un objet pas encore référencé),
    puis `git fsck --full --strict` : le ramasse-miettes n'est pas cru sur parole.
    `--force` : sous `flock`, un `gc.pid` restant d'un conteneur précédent est périmé par
    construction (il porterait le nom d'hôte d'un conteneur disparu et bloquerait gc 12 h)."""
    depot = Depot(depot_chemin)
    with verrou_exclusif(depot.chemin, attente):
        depot._retirer_verrous_perimes()
        depot.git.sortie(["gc", "--quiet", "--force"], delai=1800)
        try:
            depot.git.sortie(["fsck", "--full", "--strict", "--no-dangling", "--no-progress"], delai=1800)
        except ErreurGit as e:
            raise ErreurAdmin("fsck après gc : %s" % e.erreur[-300:], 3) from None
    return {"gc": "ok", "fsck": "ok"}
