"""Construire le clair d'une NOUVELLE version à partir d'une version vérifiée.

Une nouvelle version reprend l'identité et les champs libres de la précédente ; elle porte SA
date d'écriture, SON auteur et le `precedent` exact. `precedent_id` n'est jamais recopié : il ne
vaut que pour la version qui clôt un déplacement.
"""
from __future__ import annotations

import json
import time
from typing import Dict, Optional


def maintenant() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def reprendre(champs: Dict) -> Dict:
    t = champs["type"]
    e: Dict = {"type": t, "valeur": champs.get("valeur", "")}
    if t == "secret":
        e.update(service=champs["service"], champ=champs["champ"])
    elif t == "site":
        e.update(site=champs["site"], login=champs.get("login", ""), url=list(champs.get("url") or []))
        if champs.get("login-original"):
            e["login-original"] = champs["login-original"]
    else:
        e["nom"] = champs["nom"]
        if champs.get("nom-original"):
            e["nom-original"] = champs["nom-original"]
    if champs.get("note"):
        e["note"] = champs["note"]
    if champs.get("modifie"):
        e["modifie"] = champs["modifie"]
        e["modifie-provenance"] = champs.get("modifie-provenance") or "coffre"
    return e


def version(entree: Dict, auteur: str, precedent: str, valeur_saisie: bool = False,
            motif: Optional[str] = None, precedent_id: Optional[str] = None,
            lieu: Optional[Dict] = None) -> Dict:
    e = dict(entree)
    e.pop("precedent_id", None)
    e.pop("motif", None)  # le motif et le lieu sont ceux de CETTE écriture, jamais hérités
    e.pop("lieu", None)
    if lieu:
        e["lieu"] = json.dumps(lieu, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    date = maintenant()
    e["ecrit"] = date
    e["auteur"] = auteur
    e["precedent"] = precedent
    if valeur_saisie:
        e["modifie"] = date
        e["modifie-provenance"] = "saisie"
    if motif:
        e["motif"] = motif
    if precedent_id:
        e["precedent_id"] = precedent_id
    return e
