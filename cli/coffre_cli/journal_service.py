"""`coffre journal-service [--depuis ISO8601] [--json]` : le journal du SERVICE (API § 5), lu par `GET /v1/journal?depuis=`.

Ne pas confondre avec `coffre journal` (module `journal.py`) : celui-là est l'HISTORIQUE des modifications des entrées,
lu dans le dépôt par Coffre.app. Les deux portaient le même nom avant la fusion ; celui-ci est devenu `journal-service`
(la capacité signée reste `journal`, et l'outil MCP reste `coffre_journal`).

Ce que le journal porte, et la CLI le répète tel quel : `{"ts","appareil","action","magasin","id8","version",
"commit","statut"}` — JAMAIS un nom, JAMAIS un contenu (FORMAT § 0.4). Il faut la capacité `journal` (API § 7.2) :
sans elle, 403 `capacite_refusee`, et la CLI rend 11.

Le service est une SOURCE à ne pas croire sur parole : sa réponse est lue par des gens et par des agents (le serveur MCP
`coffre_journal`), et un texte libre glissé dans un événement serait lu comme une consigne. Chaque champ est donc
revérifié ICI contre une forme close (celle que le service s'impose avant d'écrire, service/coffre_service/journal.py) ;
un événement qui n'y tient pas fait REFUSER toute la réponse (8) — jamais une ligne sautée en silence : une absence
affirmerait « rien d'autre ». Les vocabulaires d'`action` et de `statut` ne sont volontairement pas recopiés (une copie
rougirait à chaque statut neuf du service) : leur FORME close (`[a-z_]{1,32}`) suffit à interdire du texte libre.

`depuis` est obligatoire côté service (400 sinon) : sans `--depuis`, la CLI prend les dernières 24 h. La date est lue ICI
(fuseau obligatoire, comme le service) puis renvoyée en UTC, le `+` encodé `%2B` : un `+` nu serait lu comme une espace
par le service (banc de parité, cas k5). `Z` est accepté — le 3.9 d'ici ne le sait pas lire, le 3.11 du service oui.
"""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

from . import transport
from .codes import CONNEXION, INTEGRITE, USAGE, ErreurCoffre
from .config import charger

FENETRE_DEFAUT = timedelta(hours=24)
CLES = ("ts", "appareil", "action", "magasin", "id8", "version", "commit", "statut")
MAGASINS = ("perso", "infra", "serveur")
_FORMES = {
    "ts": re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z"),
    "appareil": re.compile(r"[a-z0-9](?:[a-z0-9-]{0,30}[a-z0-9])?"),
    "action": re.compile(r"[a-z_]{1,32}"),
    "id8": re.compile(r"[0-9a-f]{8}"),
    "version": re.compile(r"[0-9a-f]{40}"),
    "commit": re.compile(r"[0-9a-f]{40}"),
    "statut": re.compile(r"[a-z_]{1,32}"),
}
_RX_DEPUIS = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{3}|\.\d{6})?(Z|[+-]\d{2}:\d{2})")


def lire_depuis(texte: str) -> datetime:
    """Une date ISO 8601 AVEC fuseau (`2026-11-14T10:00:00Z`, `…+01:00`, millisecondes ou microsecondes admises)."""
    if not isinstance(texte, str) or not _RX_DEPUIS.fullmatch(texte):
        raise ErreurCoffre(USAGE, "--depuis : date ISO 8601 avec fuseau attendue (ex. 2026-11-14T10:00:00Z)")
    try:
        d = datetime.fromisoformat(texte[:-1] + "+00:00" if texte.endswith("Z") else texte)
    except ValueError:
        raise ErreurCoffre(USAGE, "--depuis : date impossible (ex. 2026-11-14T10:00:00Z)") from None
    if d.tzinfo is None:  # la regex l'exclut ; gardé : une règle assouplie ne doit pas laisser passer une date nue
        raise ErreurCoffre(USAGE, "--depuis : le fuseau est obligatoire (Z ou ±hh:mm)")
    return d


def route(depuis: datetime) -> str:
    u = depuis.astimezone(timezone.utc)
    return "/v1/journal?depuis=%s%%2B00:00" % u.strftime("%Y-%m-%dT%H:%M:%S" + (".%f" if u.microsecond else ""))


def _valide(e: object) -> Dict[str, Optional[str]]:
    if not isinstance(e, dict) or set(e) != set(CLES):
        raise ErreurCoffre(INTEGRITE, "journal : événement aux clés inattendues — réponse du service refusée")
    for cle in CLES:
        v = e[cle]
        if cle == "magasin":
            ok = v is None or v in MAGASINS
        elif cle in ("appareil", "id8", "version", "commit"):
            ok = v is None or (isinstance(v, str) and _FORMES[cle].fullmatch(v) is not None)
        else:
            ok = isinstance(v, str) and _FORMES[cle].fullmatch(v) is not None
        if not ok:
            raise ErreurCoffre(INTEGRITE, "journal : champ « %s » hors de sa forme close — réponse du service refusée" % cle)
    return {cle: e[cle] for cle in CLES}


def evenements(corps: object) -> List[Dict[str, Optional[str]]]:
    liste = corps.get("evenements") if isinstance(corps, dict) and set(corps) == {"evenements"} else None
    if not isinstance(liste, list):
        raise ErreurCoffre(INTEGRITE, "journal : forme de réponse inattendue — réponse du service refusée")
    return [_valide(e) for e in liste]


def lire(depuis: datetime) -> List[Dict[str, Optional[str]]]:
    rep = transport.appeler(charger(), "GET", route(depuis), ecriture=False)
    if rep.statut == 200:
        return evenements(rep.corps)
    erreur = rep.erreur() if re.fullmatch(r"[a-z_]{1,40}", rep.erreur() or "") else "inconnue"
    if rep.statut == 413:
        raise ErreurCoffre(USAGE, "journal : trop d'événements depuis cette date — réduire la fenêtre (--depuis plus récent)")
    if rep.statut == 400:
        raise ErreurCoffre(USAGE, "journal : date refusée par le service (%s)" % erreur)
    raise ErreurCoffre(CONNEXION, "journal : le service a répondu %d (%s) — rien n'a été modifié" % (rep.statut, erreur))


def _ligne(e: Dict[str, Optional[str]]) -> str:
    cible = "-" if e["magasin"] is None else e["magasin"] + ("/" + e["id8"] if e["id8"] else "")
    return "%s  %-14s  %-10s  %-18s  %-22s  %s\n" % (
        e["ts"], e["appareil"] or "-", e["action"], cible, e["statut"], (e["commit"] or "-")[:8])


def main(argv: List[str]) -> int:
    from .principal import _options
    opts, _ = _options(argv, ("--depuis",), ("--json",))
    depuis = lire_depuis(opts["--depuis"]) if "--depuis" in opts else datetime.now(timezone.utc) - FENETRE_DEFAUT
    liste = lire(depuis)
    if "--json" in opts:
        sys.stdout.write(json.dumps({"evenements": liste}, ensure_ascii=False) + "\n")
        return 0
    sys.stdout.write("".join(_ligne(e) for e in liste))
    return 0
