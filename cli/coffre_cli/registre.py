"""Autorités, registre, transitions : lecture STRICTE et fabrication des octets (FORMAT § 11).

Aucune entrée-sortie ici, aucune signature : ce module sait seulement dire « ces octets ont-ils la forme
fermée du format » et fabriquer des octets qui l'ont. La vérification des signatures et de la chaîne est
`transitions.py` ; la décision de les croire est `epingles.adopter` et `contexte.synchroniser`.

Toute lecture est FERMÉE : clés connues seulement, types exacts (`true` n'est pas 1), aucun doublon de clé
JSON, aucun NaN, taille bornée AVANT l'analyse. Un refus est un code 8 (INTEGRITE) qui nomme le défaut sans
jamais recopier une valeur du fichier : ce que le dépôt présente vient du serveur, que le modèle de menace
dit compromis.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

from . import signatures
from .ancre import RX_AGE, RX_NONCE
from .codes import INTEGRITE, USAGE, ErreurCoffre
from .epingles import CHEMIN_AUTORITES, CHEMIN_REGISTRE, CHEMIN_SITE, CHEMINS_V1

MAGASINS = ("perso", "infra", "serveur")
CAPACITES = ("autoriser", "ecrire:infra", "ecrire:perso", "ecrire:serveur", "journal", "lire:infra", "lire:perso",
             "lire:serveur")
# Le jeu COMPLET qu'une approbation accorde (tout appareil approuvé a tout, le coffre perso compris : il n'y a qu'un
# seul coffre). C'est toutes les capacités SAUF `autoriser` : devenir autorité se décide à part, par la cérémonie
# (une autorité signe des transitions ; ce n'est pas un droit de lecture ou d'écriture). Parité inter-langages : le banc
# de `Capacites.accordees` (Coffre.app) lit CE tuple dans ce fichier : il reste donc UN littéral, sur des lignes qui
# ne portent que des chaînes (le banc Python vérifie qu'il vaut `CAPACITES` moins `autoriser`).
CAPACITES_APPROBATION = ("ecrire:infra", "ecrire:perso", "ecrire:serveur", "journal", "lire:infra", "lire:perso",
                         "lire:serveur")
TYPES_TRANSITION = ("ajout", "revocation", "rotation", "remplacer-autorite", "reprise")
# Un type de transition qui AJOUTE de la confiance : jamais dans la portée d'une autorité limitée (le secours).
TYPES_QUI_AJOUTENT = ("ajout", "rotation")
NOMS_RESERVES = ("enrolement", "synchroniseur", "service", "secours", "autorite", "coffre", "root", "admin")
APPAREIL_PROTEGE = "mac-mini"  # la ligne que le synchroniseur ne retire jamais (I2.3) ; `--garde` côté hôte

TAILLE_AUTORITES = 4 * 1024
TAILLE_REGISTRE = 64 * 1024
TAILLE_TRANSITION = 16 * 1024
MAX_APPAREILS = 32

RX_SHA1 = re.compile(r"[0-9a-f]{40}")
RX_SHA256 = re.compile(r"[0-9a-f]{64}")

CHEMIN_SIG_REGISTRE = "cles/registre.json.sig"
DOSSIER_TRANSITIONS = "cles/transitions/"


def sha256_hex(octets: bytes) -> str:
    return hashlib.sha256(bytes(octets)).hexdigest()


def chemin_transition(n: int) -> str:
    return "%s%d.json" % (DOSSIER_TRANSITIONS, n)


def refus(message: str) -> ErreurCoffre:
    return ErreurCoffre(INTEGRITE, message)


# ── lecture JSON fermée ────────────────────────────────────────────────────────────────────────────


def _paires(paires):
    d = {}
    for k, v in paires:
        if k in d:
            raise ValueError("clé en double")
        d[k] = v
    return d


def _constante(_nom):
    raise ValueError("constante JSON refusée")


def _lire_json(octets: bytes, borne: int, nom: str) -> Dict:
    if not isinstance(octets, (bytes, bytearray)):
        raise refus("%s : octets attendus" % nom)
    if not octets or len(octets) > borne:
        raise refus("%s : taille hors de [1, %d] octets" % (nom, borne))
    try:
        d = json.loads(bytes(octets).decode("utf-8"), object_pairs_hook=_paires, parse_constant=_constante)
    except (ValueError, UnicodeDecodeError, RecursionError):
        raise refus("%s : JSON illisible (UTF-8 strict, sans clé en double)" % nom) from None
    if not isinstance(d, dict):
        raise refus("%s : objet JSON attendu" % nom)
    return d


def _cles_fermees(d: Dict, exactes: Sequence[str], facultatives: Sequence[str], nom: str) -> None:
    if not set(exactes) <= set(d) or not set(d) <= set(exactes) | set(facultatives):
        raise refus("%s : clés fermées non respectées" % nom)


def _entier(v: object, minimum: int, nom: str) -> int:
    if type(v) is not int or v < minimum:  # `type is int` : `true == 1` en Python
        raise refus("%s : entier ≥ %d attendu" % (nom, minimum))
    return v


# Les lecteurs fermés servent aussi aux autres entrées que la CLI reçoit d'un tiers (la file des demandes d'accès,
# la réponse de l'autorité qui signe) : une seule discipline de lecture, pas une deuxième à côté.
lire_json_ferme, cles_fermees, entier_minimum = _lire_json, _cles_fermees, _entier


def _cle_ssh(v: object, nom: str) -> str:
    if not isinstance(v, str) or not signatures.RX_CLE_PUBLIQUE.fullmatch(v):
        raise refus("%s : clé publique OpenSSH attendue (ed25519 ou ecdsa-sha2-nistp256)" % nom)
    try:
        signatures.decomposer_cle_publique(v)
    except ErreurCoffre:
        raise refus("%s : clé publique mal formée" % nom) from None
    return v


def _nom(v: object, nom: str) -> str:
    if not isinstance(v, str) or not signatures.RX_NOM.fullmatch(v):
        raise refus("%s : nom hors de la forme [a-z][a-z0-9-]{1,31}" % nom)
    return v


# ── autorités ──────────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Autorite:
    nom: str
    cle: str
    portee: object  # "*" ou tuple de types de transition

    def peut_signer(self, type_: str) -> bool:
        return self.portee == "*" or type_ in self.portee

    @property
    def espace(self) -> str:
        """Espace de noms de SSHSIG d'une transition qu'elle signe (FORMAT § 11.1)."""
        return "coffre-transition" if self.portee == "*" else "coffre-secours"


@dataclass(frozen=True)
class Autorites:
    octets: bytes
    liste: Tuple[Autorite, ...]

    def par_nom(self, nom: str) -> Optional[Autorite]:
        return next((a for a in self.liste if a.nom == nom), None)

    def candidates(self, type_: str) -> List[Autorite]:
        return [a for a in self.liste if a.peut_signer(type_)]


def analyser_autorites(octets: bytes) -> Autorites:
    d = _lire_json(octets, TAILLE_AUTORITES, "autorités")
    _cles_fermees(d, ("format", "autorites"), (), "autorités")
    if _entier(d["format"], 1, "autorités.format") != 1 or not isinstance(d["autorites"], list) or not d["autorites"]:
        raise refus("autorités : format 1 et liste NON VIDE attendus")
    vues, liste = set(), []
    for brut in d["autorites"]:
        if not isinstance(brut, dict):
            raise refus("autorités : objet attendu")
        _cles_fermees(brut, ("nom", "cle", "portee"), (), "autorité")
        nom = _nom(brut["nom"], "autorité.nom")
        if nom in vues:
            raise refus("autorités : nom en double")
        vues.add(nom)
        portee = brut["portee"]
        if portee != "*":
            if (not isinstance(portee, list) or not portee or any(not isinstance(t, str) for t in portee)
                    or portee != sorted(set(portee)) or not set(portee) <= set(TYPES_TRANSITION)):
                raise refus("autorités : portée « * » ou tableau trié, sans doublon, de types de transition")
            if set(portee) & set(TYPES_QUI_AJOUTENT):
                raise refus("autorités : une portée limitée ne peut ni ajouter un appareil ni un destinataire (C1)")
            portee = tuple(portee)
        liste.append(Autorite(nom, _cle_ssh(brut["cle"], "autorité.cle"), portee))
    return Autorites(bytes(octets), tuple(liste))


# ── registre ───────────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Appareil:
    nom: str
    ssh: str
    age: str
    capacites: Tuple[str, ...]
    actif: bool


@dataclass(frozen=True)
class Registre:
    octets: bytes
    version: int
    precedent: Optional[str]
    appareils: Dict[str, Appareil]

    def actifs(self) -> List[Appareil]:
        return [a for a in self.appareils.values() if a.actif]


def analyser_registre(octets: bytes) -> Registre:
    d = _lire_json(octets, TAILLE_REGISTRE, "registre")
    _cles_fermees(d, ("format", "version", "precedent", "appareils"), (), "registre")
    if _entier(d["format"], 1, "registre.format") != 1:
        raise refus("registre : format 1 attendu")
    version = _entier(d["version"], 1, "registre.version")
    precedent = d["precedent"]
    if (version == 1) != (precedent is None) or (precedent is not None and (
            not isinstance(precedent, str) or not RX_SHA256.fullmatch(precedent))):
        raise refus("registre : `precedent` est null pour la version 1 et un SHA-256 sinon")
    brut = d["appareils"]
    if not isinstance(brut, dict) or len(brut) > MAX_APPAREILS:
        raise refus("registre : objet d'au plus %d appareils attendu" % MAX_APPAREILS)
    appareils, ssh_vues = {}, set()
    for nom, a in brut.items():
        _nom(nom, "registre.appareil")
        if nom in NOMS_RESERVES:
            raise refus("registre : nom réservé")
        if not isinstance(a, dict):
            raise refus("registre : objet d'appareil attendu")
        _cles_fermees(a, ("ssh", "age", "capacites", "actif"), (), "appareil")
        ssh = _cle_ssh(a["ssh"], "appareil.ssh")
        if ssh in ssh_vues:
            raise refus("registre : une même clé ssh pour deux appareils")
        ssh_vues.add(ssh)
        age = a["age"]
        if not isinstance(age, str) or not RX_AGE.fullmatch(age):
            raise refus("registre : destinataire age (X25519) attendu")
        caps = a["capacites"]
        if (not isinstance(caps, list) or any(not isinstance(c, str) for c in caps) or caps != sorted(set(caps))
                or not set(caps) <= set(CAPACITES)):
            raise refus("registre : capacités = tableau trié, sans doublon, de l'ensemble fermé")
        if type(a["actif"]) is not bool:
            raise refus("registre : `actif` est un booléen")
        appareils[nom] = Appareil(nom, ssh, age, tuple(caps), a["actif"])
    return Registre(bytes(octets), version, precedent, appareils)


def fiche_portant_l_age(registre: Registre, age: str) -> Optional[str]:
    """Le NOM de la fiche — active OU révoquée — qui porte déjà cette identité age, ou None (revue AVAL R5).

    Le registre impose l'unicité de la clé ssh, pas celle de l'identité age, et `listes_attendues` déduplique les
    destinataires : deux appareils qui partageraient une identité n'apparaîtraient qu'une fois dans les listes, et
    révoquer l'un laisserait l'identité (donc l'accès) dans la liste de l'autre. La règle porte donc sur les NOUVELLES
    approbations (`approbation.preparer_approbation`, `enrolement._juger`) et JAMAIS sur `analyser_registre` : un registre
    qui porte déjà un doublon (un ancien appareil, copie de la clé du Mac, PLAN § 9.7) doit rester lisible."""
    for nom in sorted(registre.appareils):
        if registre.appareils[nom].age == age:
            return nom
    return None


def _canon(objet: object) -> bytes:
    return (json.dumps(objet, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n").encode("ascii")


def octets_registre(version: int, precedent: Optional[str], appareils: Dict[str, Appareil]) -> bytes:
    """Les octets d'un registre, relus par `analyser_registre` avant d'être rendus (jamais un format faux)."""
    octets = _canon({"format": 1, "version": version, "precedent": precedent,
                     "appareils": {n: {"ssh": a.ssh, "age": a.age, "capacites": sorted(set(a.capacites)),
                                       "actif": a.actif} for n, a in sorted(appareils.items())}})
    analyser_registre(octets)
    return octets


def octets_autorites(autorites: Sequence[Autorite]) -> bytes:
    octets = _canon({"format": 1, "autorites": [
        {"nom": a.nom, "cle": a.cle, "portee": a.portee if a.portee == "*" else list(a.portee)} for a in autorites]})
    analyser_autorites(octets)
    return octets


def listes_attendues(registre: Registre, cle_perso: str) -> Dict[str, bytes]:
    """Les listes de destinataires que le registre PROMET (I9) : les `age` des appareils actifs `lire:<m>`, triés,
    puis la clé de coffre perso (publique). Un format canonique, une ligne par destinataire."""
    sortie = {}
    for m in MAGASINS:
        ages = sorted({a.age for a in registre.actifs() if "lire:%s" % m in a.capacites} - {cle_perso})
        sortie[m] = ("\n".join(ages + [cle_perso]) + "\n").encode("ascii")
    return sortie


# ── demande d'accès (FORMAT § 11.7) ────────────────────────────────────────────────────────────────


TAILLE_DEMANDE = 4 * 1024


@dataclass(frozen=True)
class Demande:
    octets: bytes
    nom: str
    ssh: str
    age: str
    capacites: Tuple[str, ...]
    nonce: str


def analyser_demande(octets: bytes) -> Demande:
    """La demande d'accès d'un appareil, forme fermée. Elle ne vaut JAMAIS approbation : une signature de preuve de
    possession (`coffre-demande`, par la clé `ssh` proposée) la complète, et l'approbation est une transition."""
    d = _lire_json(octets, TAILLE_DEMANDE, "demande")
    _cles_fermees(d, ("format", "nom", "ssh", "age", "capacites_demandees", "nonce"), (), "demande")
    if _entier(d["format"], 1, "demande.format") != 1:
        raise refus("demande : format 1 attendu")
    nom = _nom(d["nom"], "demande.nom")
    if nom in NOMS_RESERVES:
        raise refus("demande : nom réservé")
    ssh = _cle_ssh(d["ssh"], "demande.ssh")
    if not isinstance(d["age"], str) or not RX_AGE.fullmatch(d["age"]):
        raise refus("demande : destinataire age (X25519) attendu")
    caps = d["capacites_demandees"]
    if (not isinstance(caps, list) or any(not isinstance(c, str) for c in caps) or caps != sorted(set(caps))
            or not set(caps) <= set(CAPACITES)):
        raise refus("demande : capacités = tableau trié, sans doublon, de l'ensemble fermé")
    if not isinstance(d["nonce"], str) or not RX_NONCE.fullmatch(d["nonce"]):
        raise refus("demande : nonce de 32 hexadécimaux minuscules")
    return Demande(bytes(octets), nom, ssh, d["age"], tuple(caps), d["nonce"])


def octets_demande(nom: str, ssh: str, age: str, capacites: Sequence[str], nonce: str) -> bytes:
    octets = _canon({"format": 1, "nom": nom, "ssh": ssh, "age": age,
                     "capacites_demandees": sorted(set(capacites)), "nonce": nonce})
    analyser_demande(octets)
    return octets


# ── transitions ────────────────────────────────────────────────────────────────────────────────────


FORMATS_TRANSITION = (1, 2)
FORMAT_TRANSITION = 2  # celui qu'on ÉCRIT ; le 1 reste lisible pour les jeux de test (`site` y vaut toujours null)


@dataclass(frozen=True)
class EtatCles:
    """Les empreintes de blob git de l'état des clés : les 5 fichiers V1, les autorités, le registre, `site.age`.

    `site` est `None` avant la fondation et dans toute transition de format 1 (qui n'a pas cette clé)."""

    blobs: Dict[str, str]
    autorites: Optional[str]
    registre: Optional[str]
    site: Optional[str] = None

    def vers_json(self, format_: int = FORMAT_TRANSITION) -> Dict:
        d = {"blobs": dict(self.blobs), "autorites": self.autorites, "registre": self.registre}
        if format_ >= 2:
            d["site"] = self.site
        return d


@dataclass(frozen=True)
class Transition:
    octets: bytes
    n: int
    type: str
    precedent: Optional[str]
    avant: EtatCles
    apres: EtatCles
    rechiffrement: Dict[str, str]
    autorites_octets: Optional[bytes]
    format: int = FORMAT_TRANSITION

    @property
    def empreinte(self) -> str:
        return sha256_hex(self.octets)


def _etat(v: object, nom: str, format_: int = FORMAT_TRANSITION) -> EtatCles:
    if not isinstance(v, dict):
        raise refus("transition : %s doit être un objet" % nom)
    # Forme FERMÉE par format : un lecteur de format 1 refuse la clé `site` d'une transition de format 2, un lecteur
    # de format 2 refuse son absence ; aucun ne lit de travers.
    cles = ("blobs", "autorites", "registre") + (("site",) if format_ >= 2 else ())
    _cles_fermees(v, cles, (), "transition." + nom)
    blobs = v["blobs"]
    if not isinstance(blobs, dict) or set(blobs) != set(CHEMINS_V1) or any(
            not isinstance(s, str) or not RX_SHA1.fullmatch(s) for s in blobs.values()):
        raise refus("transition : %s.blobs = les cinq fichiers de clés V1, empreintes de 40 hexadécimaux" % nom)
    for c in cles[1:]:
        if v[c] is not None and (not isinstance(v[c], str) or not RX_SHA1.fullmatch(v[c])):
            raise refus("transition : %s.%s = null ou une empreinte" % (nom, c))
    return EtatCles(dict(blobs), v["autorites"], v["registre"], v.get("site"))


def analyser_transition(octets: bytes) -> Transition:
    d = _lire_json(octets, TAILLE_TRANSITION, "transition")
    _cles_fermees(d, ("format", "n", "type", "precedent", "avant", "apres", "rechiffrement"), ("autorites_b64",),
                  "transition")
    format_ = _entier(d["format"], 1, "transition.format")
    if format_ not in FORMATS_TRANSITION:
        raise refus("transition : format 1 ou 2 attendu")
    n = _entier(d["n"], 1, "transition.n")
    if d["type"] not in TYPES_TRANSITION:
        raise refus("transition : type inconnu")
    precedent = d["precedent"]
    if (n == 1) != (precedent is None) or (precedent is not None and (
            not isinstance(precedent, str) or not RX_SHA256.fullmatch(precedent))):
        raise refus("transition : `precedent` est null pour n = 1 et un SHA-256 sinon")
    avant, apres = _etat(d["avant"], "avant", format_), _etat(d["apres"], "apres", format_)
    rech = d["rechiffrement"]
    if not isinstance(rech, dict) or not set(rech) <= set(MAGASINS):
        raise refus("transition : `rechiffrement` = {magasin: empreinte} avec perso, infra ou serveur")
    for m, sha in rech.items():
        if not isinstance(sha, str) or not RX_SHA1.fullmatch(sha) or sha != apres.blobs["%s/.age-recipients" % m]:
            raise refus("transition : `rechiffrement` désigne une liste qui n'est pas celle de l'état APRÈS")
    autorites = None
    if "autorites_b64" in d:
        try:
            autorites = base64.b64decode(d["autorites_b64"], validate=True) if isinstance(d["autorites_b64"], str) else b""
        except ValueError:
            autorites = b""
        if not autorites or len(autorites) > TAILLE_AUTORITES:
            raise refus("transition : `autorites_b64` illisible ou trop grand")
    if (avant.autorites != apres.autorites) != (autorites is not None):
        raise refus("transition : les autorités changent si et seulement si elle porte `autorites_b64`")
    return Transition(bytes(octets), n, d["type"], precedent, avant, apres, dict(rech), autorites, format_)


def octets_transition(n: int, type_: str, precedent: Optional[str], avant: EtatCles, apres: EtatCles,
                      rechiffrement: Dict[str, str], autorites: Optional[bytes] = None,
                      format_: int = FORMAT_TRANSITION) -> bytes:
    d = {"format": format_, "n": n, "type": type_, "precedent": precedent, "avant": avant.vers_json(format_),
         "apres": apres.vers_json(format_), "rechiffrement": dict(sorted(rechiffrement.items()))}
    if autorites is not None:
        d["autorites_b64"] = base64.b64encode(autorites).decode("ascii")
    octets = _canon(d)
    analyser_transition(octets)
    return octets


# ── cohérence (I9) et gardes ───────────────────────────────────────────────────────────────────────


def coherence(registre: Registre, listes: Dict[str, List[str]]) -> str:
    """I9 : `destinataires(m) = {age des appareils actifs ayant lire:m} ∪ {clé de coffre perso}` (FORMAT § 11.6).

    Rend la clé de coffre perso (publique) déduite : le SEUL destinataire de `perso` qui n'est pas l'age d'un
    appareil actif `lire:perso`. Lève INTEGRITE sur tout écart, sans citer de clé. Aucune liste n'a de doublon.
    """
    for m in MAGASINS:
        if m not in listes or len(listes[m]) != len(set(listes[m])) or not listes[m]:
            raise refus("cohérence : la liste de destinataires de %s est absente, vide ou en double" % m)
    actifs = registre.actifs()
    ages_perso = {a.age for a in actifs if "lire:perso" in a.capacites}
    perso = set(listes["perso"])
    reste = perso - ages_perso
    if len(reste) != 1 or not ages_perso <= perso:
        raise refus("cohérence : perso doit contenir la clé de coffre perso ET les appareils lire:perso, rien d'autre")
    (cle_perso,) = reste
    for m in ("infra", "serveur"):
        attendu = {a.age for a in actifs if "lire:%s" % m in a.capacites} | {cle_perso}
        if set(listes[m]) != attendu:
            raise refus("cohérence : les destinataires de %s ne sont pas ceux du registre" % m)
    return cle_perso


def gardes(apres: Registre, autorites: Autorites, avant: Optional[Registre], type_: str,
           protege: str = APPAREIL_PROTEGE) -> None:
    """Refus AVANT toute signature d'un registre qui couperait l'accès (revue I7, PLAN P3) : l'appelant (CLI) les
    joue sur ce qu'il va faire signer ; le synchroniseur de l'hôte en rejoue l'équivalent avant d'écrire."""
    if not autorites.liste:
        raise ErreurCoffre(USAGE, "garde : la liste des autorités ne peut jamais être vide")
    # La garde PRÉCISE avant la générale : le mac-mini est souvent le seul à tenir perso, et la générale masquait
    # alors la vraie raison (et le chemin de sortie, la reprise).
    if type_ != "reprise" and avant is not None and avant.appareils.get(protege) is not None \
            and avant.appareils[protege].actif and not (apres.appareils.get(protege) and apres.appareils[protege].actif):
        raise ErreurCoffre(USAGE, "garde : « %s » ne se révoque pas hors de la reprise (« coffre secours reprendre »)" % protege)
    if not any("lire:perso" in a.capacites and "ecrire:perso" in a.capacites for a in apres.actifs()):
        raise ErreurCoffre(USAGE, "garde : au moins un appareil actif doit garder lire:perso ET ecrire:perso")
    # Le serveur se lit par le cache d'infra (k_secret, `cles/secret.age`) : `lire:serveur` sans `lire:infra` serait
    # une capacité que l'appareil ne pourrait jamais exercer (FORMAT § 12).
    if any("lire:serveur" in a.capacites and "lire:infra" not in a.capacites for a in apres.actifs()):
        raise ErreurCoffre(USAGE, "garde : lire:serveur exige lire:infra (le serveur se lit par le cache d'infra)")
