"""Enrôlement côté CLI : `coffre demandes` (l'approbateur lit la file) et `coffre demander-acces` (l'appareil neuf).

Ce que la CLI sait de l'hôte tient en TROIS commandes externes, désignées par la configuration, jamais devinées
(docs/API.md § 7.4) : la file des demandes (`COFFRE_ADMIN_DEMANDES`, lue par l'approbateur) et le guichet
d'enrôlement (`COFFRE_ENROLEMENT`, préfixe ssh auquel s'ajoute `autorites` ou `deposer`). Le guichet est ce que le
modèle de menace dit compromis : il ne prouve RIEN. Tout ce qu'il rend est jugé ici :

- les autorités qu'il présente doivent donner l'ancre saisie (obtenue hors bande, FORMAT § 11.6) : sinon rien n'est
  déposé ;
- une demande de la file est vérifiée (forme fermée, preuve de possession `coffre-demande` par la clé qu'elle
  propose) et affichée avec son code de comparaison, calculé avec les autorités ÉPINGLÉES de l'approbateur : un
  écart d'autorités fait un écart de code. Une demande n'est jamais une approbation.

Les clés de l'appareil neuf sont fabriquées dans un dossier temporaire privé et ne rejoignent leur emplacement
définitif qu'une fois la demande DÉPOSÉE : un dépôt refusé ne laisse aucune clé orpheline qui bloquerait le retour.
"""
from __future__ import annotations

import base64
import contextlib
import errno
import fcntl
import json
import os
import re
import shlex
import shutil
import sys
import tempfile
from dataclasses import dataclass
from typing import Dict, Iterator, List, Optional, Sequence

from . import ancre as ancre_mod
from . import epingles as epingles_mod
from . import processus
from . import registre as R
from . import signatures
from .codes import CONFLIT, INTEGRITE, USAGE, ErreurCoffre
from .contexte import Contexte, avertir
from .etat import assurer_dossier, ecrire_atomique, maintenant_iso

TAILLE_FILE = 256 * 1024
MAX_DEMANDES = 20  # la borne de l'hôte (API § 7.4) : une file plus longue n'est pas lue
RX_ID = re.compile(r"[0-9a-f]{8,64}")
RX_ORIGINE = re.compile(r"[0-9A-Za-z:.%_-]{1,64}")
# Ce que la demande dit vouloir quand `--capacites` n'est pas donné : le jeu complet que l'approbation accorde de toute
# façon. La demande reste une déclaration, jamais une limite (l'approbation ne la lit que pour l'afficher).
CAPACITES_PAR_DEFAUT = R.CAPACITES_APPROBATION
EXPIRATION_S = 15 * 60


@dataclass(frozen=True)
class DemandeEnAttente:
    id: str
    depuis_s: int
    origine: str
    demande: Optional[R.Demande]
    code: Optional[str]
    motif: Optional[str]  # None : preuve de possession vérifiée, forme fermée, nom libre

    @property
    def valide(self) -> bool:
        return self.motif is None

    def vers_json(self) -> Dict:
        d = self.demande
        return {"id": self.id, "depuis_s": self.depuis_s, "origine": self.origine, "valide": self.valide,
                "motif": self.motif, "nom": d.nom if d else None,
                "capacites_demandees": list(d.capacites) if d else None, "code": self.code}


def _commande(config, config_valeur: Optional[str], variable: str) -> List[str]:
    if not config_valeur:
        raise ErreurCoffre(USAGE, "%s : cette commande ne sait pas joindre l'hôte" % config.reglage_manquant(variable))
    return shlex.split(config_valeur)


def _autorites_epinglees(ctx: Contexte) -> bytes:
    pins = ctx.pins()
    if pins.format != epingles_mod.FORMAT_COURANT:
        raise ErreurCoffre(USAGE, "aucune chaîne adoptée sur cet appareil : « coffre appareils adopter --ancre … » d'abord")
    return ctx.git.lire(pins.blobs[epingles_mod.CHEMIN_AUTORITES])


MOTIF_AGE_PRIS = "cette identité age est déjà portée par « %s » (appareil actif ou révoqué du registre)"


def _juger(brut: object, autorites: bytes, deja: Sequence[str], ages_pris: Optional[Dict[str, str]] = None) -> DemandeEnAttente:
    if not isinstance(brut, dict):
        raise R.refus("file des demandes : objet attendu")
    R.cles_fermees(brut, ("id", "depuis_s", "origine", "demande_b64", "signature"), (), "file des demandes")
    id_, depuis, origine = brut["id"], brut["depuis_s"], brut["origine"]
    if not isinstance(id_, str) or not RX_ID.fullmatch(id_):
        raise R.refus("file des demandes : identifiant hors de la forme fermée")
    R.entier_minimum(depuis, 0, "file des demandes.depuis_s")
    if not isinstance(origine, str) or not RX_ORIGINE.fullmatch(origine):
        raise R.refus("file des demandes : origine hors de la forme fermée")
    try:
        octets = base64.b64decode(brut["demande_b64"], validate=True) if isinstance(brut["demande_b64"], str) else b""
        signature = brut["signature"].encode("ascii") if isinstance(brut["signature"], str) else b""
        demande = R.analyser_demande(octets)
        signatures.verifier(octets, signature, demande.ssh, "coffre-demande", nom=demande.nom)
        if demande.nom in deja:
            return DemandeEnAttente(id_, depuis, origine, demande, None, "ce nom est déjà inscrit au registre")
        if ages_pris and demande.age in ages_pris:  # R5 : une identité age = un appareil (fiches révoquées comprises)
            return DemandeEnAttente(id_, depuis, origine, demande, None, MOTIF_AGE_PRIS % ages_pris[demande.age])
        if depuis > EXPIRATION_S:
            return DemandeEnAttente(id_, depuis, origine, demande, None, "demande expirée (plus de 15 minutes)")
        code = ancre_mod.code(demande.ssh, demande.age, demande.nonce, autorites)
        return DemandeEnAttente(id_, depuis, origine, demande, code, None)
    except signatures.VerificateurAbsent:
        raise  # un vérificateur absent n'est pas une demande invalide : tout s'arrête (code 10)
    except (ErreurCoffre, ValueError, UnicodeEncodeError) as e:
        return DemandeEnAttente(id_, depuis, origine, None, None,
                                getattr(e, "message", "demande illisible")[:120])


def lire_demandes(ctx: Contexte) -> List[DemandeEnAttente]:
    """La file des demandes, chacune jugée. La commande de l'hôte rend `{"demandes":[…]}` sur sa sortie standard."""
    autorites = _autorites_epinglees(ctx)
    r = processus.lancer(_commande(ctx.config, ctx.config.admin_demandes, "COFFRE_ADMIN_DEMANDES"),
                         borne=ctx.config.borne_api)
    if not r.ok:
        raise ErreurCoffre(USAGE, "la file des demandes n'a pas répondu (code %d)" % r.code)
    return juger_file(ctx, r.sortie, autorites)


def juger_file(ctx: Contexte, sortie: bytes, autorites: Optional[bytes] = None) -> List[DemandeEnAttente]:
    """La sortie BRUTE de la file de l'hôte, jugée demande par demande. Séparée de la lecture : la mise en service la
    reçoit avec les autres faits de l'hôte, en un seul aller-retour ssh (`mise_en_service.etat`)."""
    autorites = autorites if autorites is not None else _autorites_epinglees(ctx)
    registre = R.analyser_registre(ctx.git.lire(ctx.pins().blobs[epingles_mod.CHEMIN_REGISTRE]))
    d = R.lire_json_ferme(sortie, TAILLE_FILE, "file des demandes")
    R.cles_fermees(d, ("demandes",), (), "file des demandes")
    if not isinstance(d["demandes"], list) or len(d["demandes"]) > MAX_DEMANDES:
        raise R.refus("file des demandes : liste de %d demandes au plus" % MAX_DEMANDES)
    deja = list(registre.appareils)  # un appareil révoqué reste inscrit : son nom ne se réutilise pas
    ages_pris = {a.age: nom for nom, a in sorted(registre.appareils.items(), reverse=True)}  # un doublon ancien : le premier nom
    return [_juger(b, autorites, deja, ages_pris) for b in d["demandes"]]


def choisir(demandes: Sequence[DemandeEnAttente], reference: str) -> DemandeEnAttente:
    """Par identifiant (ou préfixe non ambigu), ou par nom. Une demande invalide se désigne, elle ne s'approuve pas."""
    trouvees = [x for x in demandes if x.id.startswith(reference) or (x.demande and x.demande.nom == reference)]
    if len(trouvees) != 1:
        raise ErreurCoffre(USAGE, "demande %s : %s" % ("introuvable" if not trouvees else "ambiguë",
                                                       "« coffre demandes » donne la file"))
    return trouvees[0]


def demandes(ctx: Contexte, en_json: bool) -> int:
    liste = lire_demandes(ctx)
    if en_json:
        sys.stdout.write(json.dumps({"demandes": [x.vers_json() for x in liste]}, ensure_ascii=False) + "\n")
        return 0
    if not liste:
        sys.stdout.write("aucune demande en attente\n")
        return 0
    sys.stdout.write("%-10s %-16s %-26s %-11s %-7s %s\n" % ("id", "nom", "capacités demandées", "code", "depuis", "origine"))
    for x in liste:
        if x.valide:
            sys.stdout.write("%-10s %-16s %-26s %-11s %-7s %s\n" % (
                x.id[:8], x.demande.nom, " ".join(x.demande.capacites) or "-", ancre_mod.grouper(x.code),
                "%d s" % x.depuis_s, x.origine))
        else:
            sys.stdout.write("%-10s INVALIDE : %s\n" % (x.id[:8], x.motif))
    return 0


# ── l'appareil neuf ────────────────────────────────────────────────────────────────────────────────


def _guichet(ctx: Contexte, verbe: str, entree: Optional[bytes] = None) -> processus.Resultat:
    argv = _commande(ctx.config, ctx.config.enrolement, "COFFRE_ENROLEMENT") + [verbe]
    return processus.lancer(argv, entree=entree, borne=ctx.config.borne_api)


def _valider_ancre(ancre: str) -> str:
    n = ancre_mod.normaliser(ancre)
    if len(n) != ancre_mod.LONGUEUR_ANCRE or any(c not in ancre_mod.ALPHABET for c in n):
        raise ErreurCoffre(USAGE, "--ancre : %d caractères (0-9 A-Z sans I L O U), lue dans Coffre.app, jamais fournie par "
                                  "le guichet" % ancre_mod.LONGUEUR_ANCRE)
    return n


def _valider_capacites(capacites: Sequence[str]) -> Sequence[str]:
    if not capacites or len(set(capacites)) != len(capacites) or not set(capacites) <= set(R.CAPACITES):
        raise ErreurCoffre(USAGE, "--capacites : une liste, sans doublon, parmi %s" % ", ".join(R.CAPACITES))
    return sorted(capacites)


def _fabriquer_cles(ctx: Contexte, dossier: str, nom: str) -> Dict[str, str]:
    """Une clé ssh ed25519 et une clé age, dans `dossier` (privé). Rend leurs parties publiques."""
    prive = os.path.join(dossier, "ssh")
    r = processus.lancer([signatures.localiser(None), "-q", "-t", "ed25519", "-N", "", "-C", "coffre-" + nom, "-f", prive],
                         borne=30, env={"PATH": "/usr/bin:/bin", "HOME": dossier})
    if not r.ok or not os.path.isfile(prive + ".pub"):
        raise ErreurCoffre(USAGE, "ssh-keygen n'a pas fabriqué la clé de l'appareil (code %d)" % r.code)
    with open(prive + ".pub", encoding="ascii") as f:
        morceaux = f.read().split()
    age_prive, age_public = ctx.age.generer_cle()
    age_fichier = os.path.join(dossier, "age")
    fd = os.open(age_fichier, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="ascii") as f:
        f.write("# created: %s\n# public key: %s\n%s\n" % (maintenant_iso(), age_public, age_prive))
    return {"ssh": "%s %s" % (morceaux[0], morceaux[1]), "age": age_public}


def demander_acces(ctx: Contexte, nom: str, ancre: str, capacites: Sequence[str]) -> int:
    """Tout est validé AVANT la moindre clé et le moindre octet envoyé ; l'ancre est jugée avant tout dépôt."""
    if not signatures.RX_NOM.fullmatch(nom or "") or nom in R.NOMS_RESERVES:
        raise ErreurCoffre(USAGE, "nom d'appareil : [a-z][a-z0-9-]{1,31}, hors des noms réservés")
    capacites = _valider_capacites(capacites)
    ancre = _valider_ancre(ancre)
    # R14 : deux enrôlements concurrents passaient tous deux le « existe déjà » puis se renommaient l'un sur l'autre — la clé
    # ssh de l'un avec la clé age de l'autre, et une demande déposée dont l'appareil ne tient plus les clés. UN à la fois.
    with _verrou_enrolement(ctx):
        return _demander_acces_sous_verrou(ctx, nom, ancre, capacites)


FICHIER_VERROU = "enrolement.lock"


@contextlib.contextmanager
def _verrou_enrolement(ctx: Contexte) -> Iterator[None]:
    """Verrou exclusif LOCAL, sans attente : un second enrôlement est REFUSÉ (il ne patiente pas derrière un guichet
    qui peut tarder, et il ne reprend pas ce que le premier a posé). Le verrou tombe avec le processus."""
    assurer_dossier(ctx.config.etat)
    fd = os.open(ctx.config.chemin_etat(FICHIER_VERROU), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            if e.errno not in (errno.EWOULDBLOCK, errno.EAGAIN):
                raise
            raise ErreurCoffre(CONFLIT, "un autre enrôlement est en cours sur cet appareil : rien n'est déposé, "
                                        "relancer quand il aura fini") from None
        try:
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _demander_acces_sous_verrou(ctx: Contexte, nom: str, ancre: str, capacites: Sequence[str]) -> int:
    ssh_final, age_final = ctx.config.ssh_cle, ctx.config.cle_infra
    for chemin in (ssh_final, age_final, ssh_final + ".pub"):
        if os.path.exists(chemin):
            raise ErreurCoffre(USAGE, "%s existe déjà : refus de l'écraser (cet appareil a déjà une identité)" % chemin)
    # 1. Les autorités, par le guichet, contre l'ancre. Sans correspondance : rien n'est fabriqué, rien n'est déposé.
    r = _guichet(ctx, "autorites")
    if not r.ok or not r.sortie or len(r.sortie) > R.TAILLE_AUTORITES:
        raise ErreurCoffre(USAGE, "le guichet n'a pas rendu les autorités (code %d) : rien n'est déposé" % r.code)
    autorites = r.sortie
    R.analyser_autorites(autorites)
    if not ancre_mod.egales(ancre_mod.ancre(autorites), ancre):
        raise ErreurCoffre(INTEGRITE, "les autorités présentées par le guichet ne correspondent pas à l'ancre : "
                                      "rien n'est déposé")
    # 2. Les clés, dans un dossier privé ; la demande, signée par la clé qu'elle propose.
    assurer_dossier(ctx.config.etat)
    temporaire = tempfile.mkdtemp(prefix="demande-", dir=ctx.config.etat)
    try:
        cles = _fabriquer_cles(ctx, temporaire, nom)
        nonce = os.urandom(16).hex()
        octets = R.octets_demande(nom, cles["ssh"], cles["age"], capacites, nonce)
        signature = signatures.signer(octets, os.path.join(temporaire, "ssh"), "coffre-demande")
        code = ancre_mod.code(cles["ssh"], cles["age"], nonce, autorites)
        corps = json.dumps({"demande_b64": base64.b64encode(octets).decode("ascii"),
                            "signature": signature.decode("ascii")}, separators=(",", ":"))
        # 3. Le dépôt. Un refus laisse le dossier temporaire se défaire : aucune clé orpheline.
        r = _guichet(ctx, "deposer", entree=(corps + "\n").encode("ascii"))
        if not r.ok:
            raise ErreurCoffre(USAGE, "le guichet a refusé la demande (code %d) : %s" % (
                r.code, (r.erreur.decode("utf-8", "replace").strip().splitlines() or ["sans motif"])[-1][:120]))
        # 4. Déposée : les clés prennent leur place (la clé privée ssh d'abord : sans elle, rien ne se joue).
        assurer_dossier(os.path.dirname(ssh_final) or ".")
        assurer_dossier(os.path.dirname(age_final) or ".")
        os.rename(os.path.join(temporaire, "ssh"), ssh_final)
        os.rename(os.path.join(temporaire, "ssh.pub"), ssh_final + ".pub")
        os.rename(os.path.join(temporaire, "age"), age_final)
    finally:
        shutil.rmtree(temporaire, ignore_errors=True)
    ecrire_atomique(ctx.config.chemin_etat("demande-acces.json"), (json.dumps(
        {"nom": nom, "ssh": cles["ssh"], "age": cles["age"], "capacites_demandees": list(capacites), "nonce": nonce,
         "code": code, "deposee": maintenant_iso()}, indent=1) + "\n").encode("utf-8"))
    sys.stdout.write("demande déposée : %s (%s)\n" % (nom, " ".join(capacites)))
    sys.stdout.write("code de comparaison : %s\n" % ancre_mod.grouper(code))
    sys.stdout.write("à comparer avec celui que Coffre.app affiche (la demande expire dans 15 minutes)\n")
    avertir("après approbation : coffre appareils adopter --ancre <ancre>")
    return 0


def main_demandes(argv: List[str]) -> int:
    from .principal import _options
    opts, _ = _options(argv, (), ("--json",))
    return demandes(Contexte(), "--json" in opts)


def main_demander_acces(argv: List[str]) -> int:
    from .principal import _options
    opts, pos = _options(argv, ("--ancre", "--capacites"), (), positionnels_max=1)
    if len(pos) != 1 or "--ancre" not in opts:
        raise ErreurCoffre(USAGE, "usage : coffre demander-acces <nom> --ancre <ancre> [--capacites a,b]  (l'ancre vient "
                                  "de Coffre.app ; sans elle, rien n'est déposé)")
    caps = opts["--capacites"].split(",") if "--capacites" in opts else list(CAPACITES_PAR_DEFAUT)
    return demander_acces(Contexte(), pos[0], opts["--ancre"], caps)
