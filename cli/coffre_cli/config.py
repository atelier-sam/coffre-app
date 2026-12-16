"""Configuration de la CLI : chemins, binaires, hôte, bornes.

Tout se règle par une variable `COFFRE_*`, SAUF les cinq commandes d'ADMINISTRATION (publier les clés, appliquer le
registre, lire la file des demandes, joindre le guichet d'enrôlement, joindre l'hôte en root pour la mise en service),
qui ont une seconde source : le fichier
`<état>/admin.json` (voir `lire_reglages_admin`). Pourquoi cette exception (revue AVAL R4) : Coffre.app lance la CLI avec
HOME, PATH et LANG et RIEN d'autre (SESSION § 3) ; une variable posée dans un terminal n'y arrive donc jamais, et en
production l'écran Appareils ne chargeait pas la file ni ne publiait une approbation. Un fichier de plus est une surface
de plus à protéger : schéma FERMÉ, propriété de l'utilisateur, mode 600, jamais suivi par un lien ; l'environnement garde
la PRIORITÉ (une variable posée, même vide, ferme la lecture du fichier pour sa clé).

⚠ Plusieurs valeurs PAR DÉFAUT désignent le RÉEL (le HOME de l'utilisateur, sa clé ssh, le serveur). C'est
voulu en production, et c'est exactement ce qui fait fuir un banc qui oublie de les poser
(mémoire « un défaut qui désigne la prod fait fuir chaque banc qui l'oublie »). La liste
`VARIABLES_A_DEFAUT_REEL` ci-dessous est donc lue par la garde des bancs
(`tests/test_garde_banc.py`) : un banc qui n'en pose pas une seule rougit au lieu de toucher
le réel.
"""
from __future__ import annotations

import errno
import json
import os
import re
import shlex
import stat
from dataclasses import dataclass
from typing import Callable, Dict, List, Mapping, Optional, Tuple

from . import attribution, modes
from .codes import USAGE, ErreurCoffre

# Le fichier des réglages d'administration, dans le dossier d'état (HOME seul le désigne : c'est tout ce que Coffre.app
# passe à la CLI). Clé du fichier → variable d'environnement qui la supplante.
NOM_REGLAGES_ADMIN = "admin.json"
REGLAGES_ADMIN = (
    ("admin_publier", "COFFRE_ADMIN_PUBLIER"),
    ("admin_synchroniseur", "COFFRE_ADMIN_SYNCHRONISEUR"),
    ("admin_demandes", "COFFRE_ADMIN_DEMANDES"),
    ("enrolement", "COFFRE_ENROLEMENT"),
    # Le préfixe ssh root de l'hôte (`/usr/bin/ssh -o BatchMode=yes root@…`), sans commande : la mise en service y ajoute
    # `python3 -I - <verbe>` (hote_distant.py). Posé par `coffre mise-en-service admin`, comme les trois autres.
    ("admin_hote", "COFFRE_ADMIN_HOTE"),
)
REGLAGES_ADMIN_TAILLE_MAX = 8192
REGLAGE_ADMIN_LONGUEUR_MAX = 1024
_CONTROLE = re.compile(r"[\x00-\x1f\x7f]")

# Variables dont le défaut vise une ressource RÉELLE (données de l'utilisateur, réseau, clé).
VARIABLES_A_DEFAUT_REEL = (
    "COFFRE_ETAT",
    "COFFRE_SSH",
    "COFFRE_SSH_CLE",
    "COFFRE_SSH_CONTROLE",
    "COFFRE_HOTE",
    "COFFRE_PBCOPY",
    "COFFRE_CHROME_BASE",
    "COFFRE_CHROME_CLE_CMD",
    # Son défaut est le VRAI Have I Been Pwned (réseau public) : un banc qui l'oublierait
    # interrogerait le vrai service. La garde des bancs (test_garde_banc) l'exige donc dans le
    # monde jetable, et l'outillage le fait pointer vers un serveur local (jamais le vrai HIBP).
    "COFFRE_HIBP_BASE",
)


@dataclass(frozen=True)
class Config:
    etat: str
    depot: str
    epingles: str
    cle_infra: str
    identite_enclave: str
    ssh: str
    ssh_cle: str
    ssh_controle: str
    hote: str
    depot_distant: str
    age: str
    age_keygen: str
    git: str
    pbcopy: str
    ps: str
    borne_fetch: float
    borne_fetch_ecriture: float
    borne_api: float
    borne_ecriture: float
    borne_lot: float
    borne_age: float
    borne_session: float
    intervalle_fetch: float
    hibp_base: str
    borne_hibp: float
    auteur: str
    admin_publier: Optional[str]
    # Commandes EXTERNES (une ligne, découpée par shlex, jamais passée à un shell) : comme `admin_publier`, la CLI ne
    # sait pas où vit l'hôte, elle sait ce qu'elle lui dit. Chacune est désignée par une variable, jamais devinée.
    admin_synchroniseur: Optional[str] = None  # COFFRE_ADMIN_SYNCHRONISEUR : applique le registre signé (hôte)
    admin_demandes: Optional[str] = None  # COFFRE_ADMIN_DEMANDES : écrit la file des demandes d'accès (JSON)
    enrolement: Optional[str] = None  # COFFRE_ENROLEMENT : préfixe ssh du guichet ; `autorites` ou `deposer` s'y ajoute
    admin_hote: Optional[str] = None  # COFFRE_ADMIN_HOTE : préfixe ssh root de l'hôte (mise en service, hote_distant.py)
    # Pourquoi le fichier `admin.json` a été REFUSÉ (None : absent ou valide). Un fichier défectueux ne bloque PAS les
    # commandes qui n'administrent rien (lire un secret) : il vide les quatre réglages et la commande d'administration
    # qui en a besoin le dit (`reglage_manquant`), au lieu de « non configuré ».
    reglages_admin_refus: Optional[str] = None
    # OÙ VIT LE COFFRE (modes.py) : « seul », « client », ou None si rien ne le dit (`mode_refus` : fichier refusé, pourquoi).
    mode: Optional[str] = None
    mode_refus: Optional[str] = None
    # QUI est le propriétaire du coffre sur cet appareil (attribution.proprietaire) : `auteur` en est la signature.
    # None seulement pour une Config fabriquée à la main (bancs) : `proprio` retombe alors sur `auteur` seul.
    proprietaire: Optional[attribution.Proprietaire] = None

    @property
    def proprio(self) -> attribution.Proprietaire:
        return self.proprietaire or attribution.proprietaire(self.auteur, self.etat, compte=(None, ()))

    def chemin_etat(self, nom: str) -> str:
        return os.path.join(self.etat, nom)

    @property
    def cle_archive(self) -> str:
        """L'identité d'infra d'AVANT la bascule, gardée à côté de la courante. Le rechiffrement n'ouvre à la clé neuve que
        les valeurs COURANTES : les anciennes versions (historique, journal) restent chiffrées pour celle-ci seule. La
        supprimer rendrait l'historique d'avant la bascule illisible ici sans la clé de coffre perso."""
        return os.path.join(os.path.dirname(self.cle_infra) or ".", "cle-infra.ancienne.txt")

    def reglage_manquant(self, variable: str) -> str:
        """Le message d'un réglage d'administration absent : « non configuré » ou, si le fichier a été refusé, POURQUOI."""
        if self.reglages_admin_refus:
            return "%s non configuré : %s" % (variable, self.reglages_admin_refus)
        return "%s non configuré (variable d'environnement ou %s)" % (variable, self.chemin_etat(NOM_REGLAGES_ADMIN))


def _refus_reglages(chemin: str, raison: str) -> ErreurCoffre:
    return ErreurCoffre(USAGE, "réglages d'administration %s refusés : %s" % (chemin, raison))


def _sans_doublon(paires: List[Tuple[str, object]]) -> Dict[str, object]:
    d: Dict[str, object] = {}
    for k, v in paires:
        if k in d:  # json.loads garderait la DERNIÈRE en silence : deux lectures possibles d'un même fichier
            raise ValueError("clé en double")
        d[k] = v
    return d


def lire_fichier_prive(chemin: str, taille_max: int, refus: Callable[[str], ErreurCoffre]) -> Optional[bytes]:
    """Les octets d'un réglage PRIVÉ (admin.json, serveur.json), None s'il n'existe pas : fichier ordinaire ouvert sans suivre
    de lien, propriété de l'utilisateur, mode 600. Tout écart lève `refus(raison)`."""
    try:
        fd = os.open(chemin, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    except OSError as e:
        raison = "lien symbolique refusé" if e.errno == errno.ELOOP else "illisible (%s)" % os.strerror(e.errno or 0)
        raise refus(raison) from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise refus("fichier ordinaire attendu")
        if st.st_uid != os.geteuid():
            raise refus("le fichier doit appartenir à l'utilisateur qui lance la CLI")
        if stat.S_IMODE(st.st_mode) != 0o600:
            raise refus("mode %o : 600 exigé (chmod 600)" % stat.S_IMODE(st.st_mode))
        if st.st_size > taille_max:
            raise refus("plus de %d octets" % taille_max)
        return os.read(fd, taille_max + 1)
    except OSError:
        raise refus("illisible") from None
    finally:
        os.close(fd)


def lire_reglages_admin(chemin: str) -> Dict[str, str]:
    """Les réglages d'administration du fichier `chemin`, ou `{}` s'il n'existe pas. Tout défaut est un refus (code 2).

    Ces réglages sont des COMMANDES que la CLI lancera (ssh vers l'hôte, qui porte les clés du coffre) : la source ne se
    devine pas, elle se prouve. Donc, dans cet ordre :
    - ni lien symbolique (`O_NOFOLLOW` : un lien posé par un autre processus ne redirige pas la lecture) ni fichier
      spécial ; les contrôles suivants portent sur le descripteur OUVERT (`fstat`), pas sur un chemin qui peut changer ;
    - propriété de l'utilisateur qui lance la CLI, mode EXACTEMENT 600 (un fichier lisible ou modifiable par d'autres
      comptes n'est pas une source de confiance) ;
    - ≤ 8 Kio ; JSON `{"format":1, <clés connues>}` à clés FERMÉES : une clé inconnue est refusée, JAMAIS exécutée ni
      ignorée (elle ne serait qu'une commande de plus qu'un jour on lirait) ; pas de clé en double ;
    - chaque valeur : une ligne de texte découpable par `shlex` (jamais passée à un shell), non vide, ≤ 1 024 caractères.
    Aucun refus ne cite une valeur ni une clé : ce pourrait être un secret mal rangé."""
    donnees = lire_fichier_prive(chemin, REGLAGES_ADMIN_TAILLE_MAX, lambda raison: _refus_reglages(chemin, raison))
    if donnees is None:
        return {}
    try:
        d = json.loads(donnees.decode("utf-8"), object_pairs_hook=_sans_doublon)
    except (ValueError, RecursionError):  # UnicodeDecodeError et JSONDecodeError en sont, et la clé en double
        # RecursionError (N3) : 8 Kio de `[` tiennent sous la borne de taille et font déborder le décodeur ; ce n'est ni un
        # ValueError ni un ErreurCoffre, il traversait `_reglages_admin` et cassait jusqu'aux lectures ordinaires.
        raise _refus_reglages(chemin, "JSON illisible (ou clé en double, ou trop imbriqué)") from None
    connues = {cle for cle, _ in REGLAGES_ADMIN}
    if not isinstance(d, dict) or type(d.get("format")) is not int or d.get("format") != 1:
        raise _refus_reglages(chemin, "objet JSON {\"format\":1, …} attendu")
    if not set(d) - {"format"} <= connues:
        raise _refus_reglages(chemin, "clés connues seulement : %s" % ", ".join(sorted(connues)))
    reglages: Dict[str, str] = {}
    for cle in connues & set(d):
        v = d[cle]
        if not isinstance(v, str) or not 0 < len(v.strip()) <= REGLAGE_ADMIN_LONGUEUR_MAX or _CONTROLE.search(v):
            raise _refus_reglages(chemin, "chaque commande est une ligne de texte de 1 à %d caractères"
                                  % REGLAGE_ADMIN_LONGUEUR_MAX)
        try:
            if not shlex.split(v):
                raise ValueError
        except ValueError:
            raise _refus_reglages(chemin, "une commande n'est pas découpable (guillemets non fermés ?)") from None
        reglages[cle] = v
    return reglages


def _reel(env: Mapping[str, str], nom: str, defaut: str) -> str:
    v = env.get(nom)
    return v if v else defaut


def _nombre(env: Mapping[str, str], nom: str, defaut: float) -> float:
    v = env.get(nom)
    if not v:
        return defaut
    try:
        n = float(v)
    except ValueError:
        raise ErreurCoffre(USAGE, "%s : nombre attendu" % nom) from None
    if not 0 < n < 3600:
        raise ErreurCoffre(USAGE, "%s : hors bornes (0, 3600)" % nom)
    return n


def outils_embarques(ici: str = os.path.dirname(os.path.abspath(__file__))) -> Optional[str]:
    """Le dossier des outils de chiffrement livrés avec Coffre.app (`Contents/Helpers`) : celui de l'app qui porte CETTE
    commande, sinon celui de l'app installée. Un Mac neuf n'a pas Homebrew, et sur ce Mac une seule version d'age doit
    chiffrer et déchiffrer (l'enclave lit ce que l'app a écrit)."""
    for paquet in (os.path.normpath(os.path.join(ici, "..", "..", "..", "..")), "/Applications/Coffre.app/Contents"):
        d = os.path.join(paquet, "Helpers")
        if os.path.basename(paquet) == "Contents" and all(os.access(os.path.join(d, b), os.X_OK) for b in ("age", "age-keygen")):
            return d
    return None


def charger(env: Optional[Mapping[str, str]] = None) -> Config:
    env = os.environ if env is None else env
    maison = env.get("HOME") or os.path.expanduser("~")
    etat = _reel(env, "COFFRE_ETAT", attribution.etat_par_defaut(env))
    ou = modes.lire(env, etat)
    # La signature du propriétaire : `COFFRE_AUTEUR`, sinon `<état>/proprietaire.json`, sinon le compte (attribution.py).
    proprio = attribution.proprietaire(env.get("COFFRE_AUTEUR") or None, etat)
    reglages, refus = _reglages_admin(env, os.path.join(etat, NOM_REGLAGES_ADMIN))
    outils = outils_embarques() or "/opt/homebrew/bin"
    return Config(
        etat=etat,
        depot=_reel(env, "COFFRE_DEPOT", os.path.join(etat, "depot.git")),
        epingles=_reel(env, "COFFRE_EPINGLES", os.path.join(etat, "epingles.json")),
        cle_infra=_reel(env, "COFFRE_CLE_INFRA", os.path.join(etat, "cle-infra.txt")),
        identite_enclave=_reel(env, "COFFRE_IDENTITE_ENCLAVE", os.path.join(etat, "enclave.identite")),
        ssh=_reel(env, "COFFRE_SSH", "/usr/bin/ssh"),
        ssh_cle=_reel(env, "COFFRE_SSH_CLE", os.path.join(maison, ".ssh", "coffre-mac-mini")),
        ssh_controle=_reel(env, "COFFRE_SSH_CONTROLE", os.path.join(maison, ".ssh")),
        hote=ou.hote,
        depot_distant=_reel(env, "COFFRE_DEPOT_DISTANT", "/coffre/depot.git"),
        age=_reel(env, "COFFRE_AGE", os.path.join(outils, "age")),
        age_keygen=_reel(env, "COFFRE_AGE_KEYGEN", os.path.join(outils, "age-keygen")),
        git=_reel(env, "COFFRE_GIT", "/usr/bin/git"),
        pbcopy=_reel(env, "COFFRE_PBCOPY", "/usr/bin/pbcopy"),
        ps=_reel(env, "COFFRE_PS", "/bin/ps"),
        borne_fetch=_nombre(env, "COFFRE_BORNE_FETCH", 2.0),
        borne_fetch_ecriture=_nombre(env, "COFFRE_BORNE_FETCH_ECRITURE", 10.0),
        borne_api=_nombre(env, "COFFRE_BORNE_API", 20.0),
        # Une écriture écrit plusieurs objets git, chacun attendu sur le disque : sous charge, 20 s ne suffisaient pas (vécu
        # le 15/12 : écriture faite, « issue inconnue » rendue à l'agent).
        borne_ecriture=_nombre(env, "COFFRE_BORNE_API", 75.0),
        # un lot (≤ 1 000 opérations, 16 Mio) : le portier laisse 300 s au service
        borne_lot=_nombre(env, "COFFRE_BORNE_LOT", 320.0),
        borne_age=_nombre(env, "COFFRE_BORNE_AGE", 30.0),
        # le matériau de session (docs/SESSION.md § 2.2) : Coffre.app l'écrit puis ferme son bout
        # avant même que la CLI démarre ; au-delà, un bout d'écriture jamais fermé bloquerait
        # la commande pour toujours.
        borne_session=_nombre(env, "COFFRE_BORNE_SESSION", 10.0),
        intervalle_fetch=_nombre(env, "COFFRE_INTERVALLE_FETCH", 30.0),
        # `sante-fuites` : l'origine de Have I Been Pwned (range API k-anonymat) et le délai d'un
        # appel. Le défaut est le VRAI HIBP — cf. VARIABLES_A_DEFAUT_REEL (jamais atteint en banc).
        hibp_base=_reel(env, "COFFRE_HIBP_BASE", "https://api.pwnedpasswords.com"),
        borne_hibp=_nombre(env, "COFFRE_BORNE_HIBP", 10.0),
        auteur=proprio.auteur,
        proprietaire=proprio,
        admin_publier=reglages.get("admin_publier"),
        admin_synchroniseur=reglages.get("admin_synchroniseur"),
        admin_demandes=reglages.get("admin_demandes"),
        enrolement=reglages.get("enrolement"),
        admin_hote=reglages.get("admin_hote"),
        reglages_admin_refus=refus,
        mode=ou.mode,
        mode_refus=ou.refus,
    )


def _reglages_admin(env: Mapping[str, str], chemin: str) -> Tuple[Dict[str, str], Optional[str]]:
    """Les réglages d'administration (`REGLAGES_ADMIN`) : l'ENVIRONNEMENT d'abord (une variable posée, même vide, est la réponse :
    vide = « désactivé », ce que fait le serveur MCP pour ne jamais hériter de l'administration), le fichier ensuite
    pour les clés dont la variable est ABSENTE. Le fichier n'est même pas ouvert quand toutes les variables sont posées.
    Fichier défectueux : aucun réglage venu de lui, et la raison dans `reglages_admin_refus` (jamais une exception ici :
    lire un secret ne dépend pas d'un fichier d'administration)."""
    reglages: Dict[str, str] = {}
    a_lire = [cle for cle, var in REGLAGES_ADMIN if var not in env]
    for cle, var in REGLAGES_ADMIN:
        if var in env and env[var]:
            reglages[cle] = env[var]
    if not a_lire:
        return reglages, None
    try:
        du_fichier = lire_reglages_admin(chemin)
    except ErreurCoffre as e:
        return reglages, e.message
    for cle in a_lire:
        if cle in du_fichier:
            reglages[cle] = du_fichier[cle]
    return reglages, None


def resume(config: Config) -> Dict[str, str]:
    """Ce que `coffre diagnostic` montre de la configuration (des chemins, jamais une clé)."""
    return {
        "etat": config.etat,
        "depot": config.depot,
        "epingles": config.epingles,
        "cle_infra": config.cle_infra,
        "identite_enclave": config.identite_enclave,
        "ssh": config.ssh,
        "ssh_cle": config.ssh_cle,
        "mode": config.mode or "aucun",
        "hote": config.hote,
        "age": config.age,
        "git": config.git,
    }
