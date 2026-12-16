"""OÙ VIT LE COFFRE : `serveur.json`, dans le dossier d'état, et la commande `coffre mode`.

Un seul moteur (`coffre_service`), un seul format de dépôt, un seul protocole (une ligne `api <MÉTHODE> <route>`, une ligne
JSON en réponse). Le mode dit seulement par où passe cette ligne :

- `seul` : le moteur tourne ici, lancé par la commande (`portier_local.py`) sur `<état>/serveur/`. Aucun démon, aucun port ;
- `client` : la ligne part par ssh vers une machine qui sert le coffre, dont le portier la reçoit.

AUCUN DÉFAUT. Une adresse devinée ferait appeler par un Mac neuf la machine de quelqu'un d'autre ; sans `serveur.json` ni
`COFFRE_HOTE`, toute commande qui a besoin du coffre répond « aucun coffre configuré ».

Ce que `seul` ne protège PAS : le dépôt appartient à l'utilisateur, donc un programme lancé sous son compte peut l'effacer
ou l'abîmer sans passer par le moteur. Les valeurs restent chiffrées. Chez un client, le portier du serveur l'empêche."""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from typing import List, Mapping, Optional

from .codes import USAGE, ErreurCoffre

NOM = "serveur.json"
DOSSIER = "serveur"
TAILLE_MAX = 4096
APPAREIL_LOCAL = "ce-mac"
# `[compte@]hôte` ou un alias de ~/.ssh/config. Jamais un tiret en tête : ssh y lirait une option.
RX_HOTE = re.compile(r"([A-Za-z0-9_][A-Za-z0-9_.-]{0,63}@)?[A-Za-z0-9][A-Za-z0-9.:-]{0,252}")


@dataclass(frozen=True)
class Emplacement:
    mode: Optional[str]  # « seul », « client », ou None : rien n'est configuré (ou le fichier est refusé, cf. `refus`)
    hote: str = ""
    refus: Optional[str] = None


def lire(env: Mapping[str, str], etat: str) -> Emplacement:
    """L'environnement d'abord (`COFFRE_HOTE` : un appareil réglé par son lanceur), le fichier ensuite. Un fichier
    défectueux ne lève rien ICI : lire un secret déjà en cache ne dépend pas de l'emplacement du coffre."""
    from .config import lire_fichier_prive

    if env.get("COFFRE_HOTE"):
        return Emplacement("client", env["COFFRE_HOTE"])
    chemin = os.path.join(etat, NOM)
    try:
        octets = lire_fichier_prive(chemin, TAILLE_MAX, lambda raison: ErreurCoffre(USAGE, "%s refusé : %s" % (chemin, raison)))
    except ErreurCoffre as e:
        return Emplacement(None, refus=e.message)
    if octets is None:
        return Emplacement(None)
    try:
        d = json.loads(octets.decode("utf-8"))
        if d == {"format": 1, "mode": "seul"}:
            return Emplacement("seul")
        if (isinstance(d, dict) and set(d) == {"format", "mode", "hote"} and d["format"] == 1 and d["mode"] == "client"
                and isinstance(d["hote"], str) and RX_HOTE.fullmatch(d["hote"])):
            return Emplacement("client", d["hote"])
    except (ValueError, RecursionError):
        pass
    return Emplacement(None, refus="%s refusé : contenu inattendu" % chemin)


def exiger(config) -> None:
    """Refuse, avant tout appel, quand rien ne dit où vit le coffre."""
    if config.mode is None:
        raise ErreurCoffre(USAGE, config.mode_refus or "aucun coffre configuré : « coffre mode seul » (sur ce Mac) ou "
                                                       "« coffre mode client <compte@hôte> » (sur un serveur)")


def racine_locale(config) -> str:
    return config.chemin_etat(DOSSIER)


def argv_local(config, *suite: str) -> List[str]:
    """Le moteur, dans SON processus : mêmes codes de sortie et même ligne de réponse que le portier d'un serveur."""
    import sys

    return [sys.executable, "-I", os.path.join(os.path.dirname(os.path.abspath(__file__)), "portier_local.py"),
            racine_locale(config), *suite]


def creer_local(config) -> None:
    """Le moteur et son dépôt vide sous `<état>/serveur/`, puis `serveur.json` : ce Mac devient son propre serveur."""
    from . import processus
    from .etat import ecrire_atomique

    r = processus.lancer(argv_local(config, "initialiser"), borne=60)
    if not r.ok:
        raise ErreurCoffre(USAGE, "création du coffre local en échec (code %d) : %s"
                           % (r.code, r.erreur.decode("utf-8", "replace").strip()[:300]))
    ecrire_atomique(config.chemin_etat(NOM), json.dumps({"format": 1, "mode": "seul"}, separators=(",", ":")).encode("utf-8"))


def main(reste: List[str]) -> int:
    from .config import charger
    from .etat import ecrire_atomique

    config = charger()
    if not reste or reste == ["--json"]:
        if config.mode_refus:
            raise ErreurCoffre(USAGE, config.mode_refus)
        if reste:
            print(json.dumps({"mode": config.mode, "hote": config.hote or None}, separators=(",", ":")))
        else:
            print({"seul": "seul : le coffre vit sur ce Mac", "client": "client de %s" % config.hote}.get(
                config.mode or "", "aucun coffre configuré"))
        return 0
    if reste == ["seul"]:
        voulu, contenu = "seul", {"format": 1, "mode": "seul"}
    elif len(reste) == 2 and reste[0] == "client" and RX_HOTE.fullmatch(reste[1]):
        voulu, contenu = "client", {"format": 1, "mode": "client", "hote": reste[1]}
    else:
        raise ErreurCoffre(USAGE, "usage : coffre mode [--json] | seul | client <compte@hôte>")
    if config.mode_refus:
        raise ErreurCoffre(USAGE, config.mode_refus)
    if config.mode == voulu and (voulu == "seul" or config.hote == contenu["hote"]):
        print("déjà en mode %s" % voulu)
    elif config.mode is not None or os.path.exists(config.epingles):
        # Les entrées ne suivraient pas : le coffre paraîtrait vide, et deux dépôts pourraient recevoir des écritures.
        if not (config.mode is None and voulu == "client"):
            raise ErreurCoffre(USAGE, "ce Mac a déjà un coffre : changer de mode demande de transporter le dépôt, "
                                      "ce que cette commande ne fait pas encore. Rien n'a été changé")
    if voulu == "seul":
        creer_local(config)
    else:
        ecrire_atomique(config.chemin_etat(NOM), json.dumps(contenu, separators=(",", ":")).encode("utf-8"))
    print("mode %s" % voulu)
    return 0
