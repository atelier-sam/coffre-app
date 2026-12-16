"""Transport vers le service (API.md § 1) : `/usr/bin/ssh … <hôte> api <MÉTHODE> <route>`.

Le corps JSON part par l'ENTRÉE STANDARD (jamais en argument : il porte des fichiers age, et
demain des noms) ; la réponse est UNE ligne JSON `{"statut", "corps"}` sur la sortie standard.

Ce que les codes du portier et de ssh permettent d'affirmer (R17, API.md § 1 du 2026-09-27) :
- 75 : le socket du service est injoignable, curl n'a pu se connecter ⇒ RIEN n'a été envoyé (3) ;
- 76 : la requête est PARTIE et la réponse manque ⇒ issue INCONNUE (5), JAMAIS 3 ;
- 77 : commande refusée ⇒ appareil refusé (7) ;
- 255, borne atteinte, réponse illisible : la session a PU servir. Pour une écriture, dont la
  session a été prouvée juste avant par un fetch, c'est une issue INCONNUE (5) ; pour une
  lecture de l'état, rien n'a été écrit (3).
Corps d'erreur du service : seul `erreur` est lu (`age_invalide` porte aussi `detail`).
Un 403 est un 7 (appareil refusé), SAUF `capacite_refusee` : l'appareil est actif, c'est sa fiche qui
n'accorde pas l'opération ⇒ 11, avec le nom de la capacité si elle a la forme fermée attendue.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from . import modes, processus
from .codes import CAPACITE_REFUSEE, CONNEXION, INCONNUE, REFUSE, USAGE, ErreurCoffre
from .config import Config

TAILLE_MAX_CORPS = 16 * 1024 * 1024

# Un socket unix : `sun_path` fait 104 octets sur macOS, NUL compris. ssh crée le socket de multiplexage sous un nom
# temporaire (`<ControlPath>.` + 16 caractères aléatoires) avant de le renommer : ces 17 octets comptent dans la limite.
LIMITE_SOCKET_UNIX = 104
SUFFIXE_TEMPORAIRE_SSH = 17


def _identite_de_la_cle(config: Config) -> str:
    """Le texte qui désigne l'IDENTITÉ ssh de cet appareil : type et blob de sa clé publique (le `.pub` voisin de la clé
    privée, commentaire ignoré).

    Sans clé publique lisible (clé encore à poser, `.pub` perdu), le chemin de la clé privée : deux chemins distincts ne
    partagent toujours pas de socket. Jamais le contenu de la clé PRIVÉE : elle ne se lit pas pour un nom de socket."""
    try:
        with open(config.ssh_cle + ".pub", "r", encoding="ascii") as f:
            champs = f.read().split()
        if len(champs) >= 2:
            return " ".join(champs[:2])
    except (OSError, UnicodeDecodeError):
        pass
    return "chemin:" + os.path.abspath(config.ssh_cle)


def chemin_de_controle(config: Config) -> str:
    """Le `ControlPath` : un nom COURT (`cm-` + 16 hexadécimaux, 19 octets) qui désigne l'hôte ET l'identité ensemble.

    R18 : le socket de multiplexage d'ssh est UNE session authentifiée. Par hôte seul, deux identités locales (deux clés
    `COFFRE_SSH_CLE`, deux appareils sur le même compte) se serviraient de la connexion de la première venue : la seconde
    écrirait sous l'identité de l'autre. N6 : deux empreintes de 10 hexadécimaux (nom de 31 octets) faisaient dépasser la
    limite d'un socket unix à des `COFFRE_SSH_CONTROLE` qui tenaient avant ; UNE empreinte de l'hôte et de la clé liés
    rend le nom plus court qu'avant R18, sans que l'un puisse changer sans l'autre. Le chemin COMPLET est contrôlé."""
    nom = "cm-" + hashlib.sha256((config.hote + "\0" + _identite_de_la_cle(config)).encode()).hexdigest()[:16]
    chemin = os.path.join(config.ssh_controle, nom)
    if len(os.fsencode(chemin)) + SUFFIXE_TEMPORAIRE_SSH >= LIMITE_SOCKET_UNIX:
        permis = LIMITE_SOCKET_UNIX - 1 - SUFFIXE_TEMPORAIRE_SSH - len(nom) - 1
        raise ErreurCoffre(USAGE, "COFFRE_SSH_CONTROLE trop long : le socket de multiplexage ssh doit tenir en %d octets "
                                  "(suffixe temporaire de ssh compris), soit un dossier de %d octets au plus (ici %d) : "
                                  "rien n'a été envoyé" % (LIMITE_SOCKET_UNIX - 1, permis, len(os.fsencode(config.ssh_controle))))
    return chemin


def options_ssh(config: Config) -> List[str]:
    controle = chemin_de_controle(config)
    return [config.ssh, "-i", config.ssh_cle, "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes",
            "-o", "ControlMaster=auto", "-o", "ControlPersist=60", "-o", "ControlPath=" + controle]


@dataclass
class Reponse:
    statut: int
    corps: Any

    def erreur(self) -> str:
        return self.corps.get("erreur", "") if isinstance(self.corps, dict) else ""


def appeler(config: Config, methode: str, route: str, corps: Optional[Dict] = None,
            ecriture: bool = True, borne: Optional[float] = None) -> Reponse:
    entree = json.dumps(corps, separators=(",", ":")).encode("utf-8") if corps is not None else b""
    if len(entree) > TAILLE_MAX_CORPS:
        raise ErreurCoffre(2, "corps de requête trop grand (> 16 Mio) : rien n'a été envoyé")
    modes.exiger(config)
    argv = (modes.argv_local(config, "api", methode, route) if config.mode == "seul"
            else options_ssh(config) + [config.hote, "api", methode, route])
    env = {"PATH": "/usr/bin:/bin", "HOME": os.environ.get("HOME", config.etat), "LANG": "C", "LC_ALL": "C"}
    if os.environ.get("SSH_AUTH_SOCK"):
        env["SSH_AUTH_SOCK"] = os.environ["SSH_AUTH_SOCK"]
    borne = borne if borne is not None else config.borne_api
    r = processus.lancer(argv, entree=entree, borne=borne, env=env)
    inconnu = INCONNUE if ecriture else CONNEXION
    if r.borne_atteinte:
        raise ErreurCoffre(inconnu, "pas de réponse du service en %gs (%s)" % (
            borne, "issue inconnue : relire" if ecriture else "rien n'a été écrit"))
    if r.code == 75:
        raise ErreurCoffre(CONNEXION, "socket du service injoignable : rien n'a été relayé")
    if r.code == 76:  # toujours l'issue inconnue, lecture ou écriture : la requête est partie
        raise ErreurCoffre(INCONNUE, "la requête est partie, la réponse manque (portier 76) : issue inconnue, relire")
    if r.code == 77:
        raise ErreurCoffre(REFUSE, "commande refusée par le portier (appareil ou route)")
    if r.code != 0:
        raise ErreurCoffre(inconnu, "transport en échec (code %d)%s" % (
            r.code, " : issue inconnue, relire" if ecriture else ""))
    lignes = [l for l in r.sortie.decode("utf-8", "replace").splitlines() if l.strip()]
    try:
        if len(lignes) != 1:
            raise ValueError("une ligne attendue")
        d = json.loads(lignes[0])
        statut = d["statut"]
        if not isinstance(statut, int):
            raise ValueError("statut")
        rep = Reponse(statut, d.get("corps"))
    except (ValueError, KeyError, TypeError):
        raise ErreurCoffre(inconnu, "réponse illisible du service%s" % (
            " : issue inconnue, relire" if ecriture else "")) from None
    if rep.statut == 403:
        if rep.erreur() == "capacite_refusee":
            raise ErreurCoffre(CAPACITE_REFUSEE, "capacité refusée par le service%s : l'appareil est actif mais sa fiche "
                                                 "ne l'accorde pas — rien n'a été écrit" % _capacite_dite(rep.corps))
        raise ErreurCoffre(REFUSE, "appareil refusé par le service (403)")
    return rep


# La forme d'une capacité (API § 7.2) : `lire:<magasin>`, `ecrire:<magasin>`, `journal`, `autoriser`… Le message ne
# répète que ce qui a cette forme FERMÉE : la réponse du service est une donnée, pas un texte à afficher tel quel.
RX_CAPACITE = re.compile(r"[a-z][a-z0-9-]{0,30}(:[a-z][a-z0-9-]{0,30})?")


def _capacite_dite(corps: Any) -> str:
    capacite = corps.get("capacite") if isinstance(corps, dict) else None
    if isinstance(capacite, str) and RX_CAPACITE.fullmatch(capacite):
        return " (« %s »)" % capacite
    return ""
