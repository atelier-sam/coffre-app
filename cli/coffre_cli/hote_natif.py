"""Hôte de messagerie natif Chrome → coffre (repris de `coffre-native-host`, R2 et R10).

Protocole inchangé : un message = longueur uint32 (ordre natif) + JSON ; mode « un coup » (lit un
message, répond, sort). Actions : `ping`, `open-dashboard`, `search`, `save` (défaut).

Ce qui est COUPÉ jusqu'à la phase 4 (R2) :
- la cible `pro` : elle rangeait une connexion de SITE parmi les secrets de machine, lisible sans
  Touch ID, et un second compte sur le même domaine écrasait le premier ;
- les mots de passe dans `search` : la recherche rend des métadonnées, jamais un mot de passe.
La cible `perso` passe par la même écriture que `coffre site-add` (identité exacte, puis
alias ; Touch ID), en processus : aucune valeur ne passe par un argument ni par un fichier.

Sortie standard = le canal du protocole : RIEN d'autre n'y est écrit (les messages vont sur
stderr, que Chrome journalise). Journal : métadonnées de routage seulement, jamais un secret.
"""
from __future__ import annotations

import json
import os
import struct
import subprocess
import sys
import time
from typing import Dict, Optional

LONGUEUR_MAX = 1_000_000
# L'app qu'ouvre `open-dashboard` et dont `ping` dit la présence : Coffre.app, comme l'hôte Swift (HoteNatif.swift), qui
# a remplacé celui-ci dans le manifeste de Chrome.
DASHBOARD_APP = "/Applications/Coffre.app"


def _journal() -> str:
    return os.path.join(os.path.expanduser("~"), "Library", "Logs", "Coffre", "coffre-host.log")


def log(message: str) -> None:
    try:
        os.makedirs(os.path.dirname(_journal()), exist_ok=True)
        with open(_journal(), "a") as f:
            f.write("[%s] %s\n" % (time.strftime("%Y-%m-%dT%H:%M:%S"), message))
    except OSError:
        pass


def lire_message(flux) -> Optional[Dict]:
    brut = flux.read(4)
    if len(brut) < 4:
        return None
    longueur = struct.unpack("=I", brut)[0]
    if longueur <= 0 or longueur > LONGUEUR_MAX:
        return None
    try:
        d = json.loads(flux.read(longueur).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    return d if isinstance(d, dict) else None


def envoyer_message(flux, obj: Dict) -> None:
    donnees = json.dumps(obj).encode("utf-8")
    flux.write(struct.pack("=I", len(donnees)))
    flux.write(donnees)
    flux.flush()


def traiter(msg: Dict) -> Dict:
    action = msg.get("action")
    if action == "ping":
        return {"ok": True, "dashboard": os.path.isdir(DASHBOARD_APP)}
    if action == "open-dashboard":
        return _ouvrir_dashboard()
    if action == "search":
        return _chercher(msg)
    return _enregistrer(msg)


def _ouvrir_dashboard() -> Dict:
    try:
        subprocess.run(["/usr/bin/open", "-a", DASHBOARD_APP], timeout=10)
        log("open-dashboard")
        return {"ok": True}
    except (OSError, subprocess.SubprocessError) as e:
        return {"ok": False, "error": "ouverture dashboard: %s" % type(e).__name__}


def _refus_pro() -> Dict:
    return {"ok": False, "error": "cible « pro » coupée jusqu'à la phase 4 : une connexion de site va dans le "
                                  "coffre perso (profil Chrome à régler sur « perso »)"}


def _chercher(msg: Dict) -> Dict:
    from .codes import ErreurCoffre
    from .commandes import recherche_perso
    from .contexte import Contexte
    cible = msg.get("target")
    requete = (msg.get("query") or "").strip()
    if cible == "pro":
        return _refus_pro()
    if cible != "perso":
        return {"ok": False, "error": "cible inconnue (perso)"}
    if len(requete) < 2:
        return {"ok": False, "error": "requête trop courte (≥2 caractères)"}
    try:
        resultats = recherche_perso(Contexte(), requete)
    except ErreurCoffre as e:
        return {"ok": False, "error": e.message}
    log("search target=perso q_len=%d n=%d" % (len(requete), len(resultats)))
    return {"ok": True, "results": resultats}


def _enregistrer(msg: Dict) -> Dict:
    from .codes import ErreurCoffre
    from .commandes import ajouter_site
    from .contexte import Contexte
    cible = msg.get("target")
    url = (msg.get("url") or "").strip()
    identifiant = msg.get("username") or ""
    mot_de_passe = msg.get("password") or ""
    note = (msg.get("note") or "").strip()
    if not url or not mot_de_passe:
        return {"ok": False, "error": "URL ou mot de passe manquant"}
    if cible == "pro":
        log("save target=pro refusée (R2)")
        return _refus_pro()
    if cible != "perso":
        return {"ok": False, "error": "cible inconnue (perso)"}
    try:
        r = ajouter_site(Contexte(), url, identifiant, mot_de_passe, note)
    except ErreurCoffre as e:
        log("save target=perso code=%d" % e.code)
        return {"ok": False, "error": e.message}
    log("save target=perso cree=%s" % r.get("cree"))
    return {"ok": True, "message": "Ajouté au coffre perso" if r.get("cree") else "Mis à jour dans le coffre perso"}


def main() -> int:
    msg = lire_message(sys.stdin.buffer)
    if msg is None:
        return 0
    try:
        reponse = traiter(msg)
    except Exception as e:  # noqa: BLE001 — une trace ne sort jamais vers l'extension
        log("exception=%s" % type(e).__name__)
        reponse = {"ok": False, "error": "erreur interne de l'hôte"}
    envoyer_message(sys.stdout.buffer, reponse)
    return 0
