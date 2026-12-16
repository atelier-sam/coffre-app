"""Validation des arguments d'un outil CONTRE le schéma qu'on publie : un seul texte fait foi.

Un schéma annoncé (`inputSchema`) et une validation écrite à côté dériveraient l'un de l'autre ; ici la validation est
PILOTÉE par le schéma publié. Sous-ensemble de JSON Schema, celui dont les outils ont besoin : objet à propriétés,
`required`, `additionalProperties: false`, types `string` / `boolean` / `integer`, `minLength` / `maxLength`,
`minimum` / `maximum`.

Aucun message ne répète une VALEUR : un argument refusé peut être un secret passé au mauvais endroit (le client se
trompe de champ), et un refus qui le répéterait finirait dans un journal. Les messages ne citent que des NOMS pris du
schéma (jamais ceux du client) et des bornes.
"""
from __future__ import annotations

from typing import Any, Dict, Optional


def _est_type(valeur: Any, type_: str) -> bool:
    if type_ == "string":
        return isinstance(valeur, str)
    if type_ == "boolean":
        return isinstance(valeur, bool)
    if type_ == "integer":
        return isinstance(valeur, int) and not isinstance(valeur, bool)  # `True` est un int en Python
    return False


def erreur_arguments(schema: Dict[str, Any], arguments: Any) -> Optional[str]:
    """None si `arguments` respecte `schema`, sinon une phrase (sans valeur) qui dit quoi corriger."""
    if not isinstance(arguments, dict):
        return "les arguments doivent être un objet JSON"
    proprietes: Dict[str, Dict[str, Any]] = schema.get("properties", {})
    inconnus = [k for k in arguments if k not in proprietes]
    if inconnus and schema.get("additionalProperties") is False:
        admis = ", ".join("« %s »" % k for k in proprietes) or "aucun"
        return "argument(s) non reconnu(s) (%d) : seuls %s sont admis" % (len(inconnus), admis)
    for nom in schema.get("required", []):
        if nom not in arguments:
            return "argument « %s » manquant" % nom
    for nom, valeur in arguments.items():
        regle = proprietes[nom]
        if not _est_type(valeur, regle["type"]):
            return "argument « %s » : type %s attendu" % (nom, regle["type"])
        if isinstance(valeur, str):
            bas, haut = regle.get("minLength", 0), regle.get("maxLength")
            if len(valeur) < bas or (haut is not None and len(valeur) > haut):
                return "argument « %s » : longueur hors bornes (%d à %s caractères)" % (
                    nom, bas, haut if haut is not None else "∞")
        if isinstance(valeur, int) and not isinstance(valeur, bool):
            bas, haut = regle.get("minimum"), regle.get("maximum")
            if (bas is not None and valeur < bas) or (haut is not None and valeur > haut):
                return "argument « %s » : hors bornes (%s à %s)" % (nom, bas, haut)
    return None
