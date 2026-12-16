"""Chemins du service, lus dans l'environnement — et AUCUN n'a de valeur par défaut.

Pourquoi : une variable dont le défaut désigne une vraie ressource fait écrire dans le réel
chaque banc qui l'oublie (cas vécu sur un autre projet : 3 980 commits de test dans le dépôt de notes de
l'utilisateur, parce qu'un chemin valait `~/notes` par défaut). Ici, une variable absente est
une ERREUR dite en clair au démarrage. L'image (deploy/Dockerfile) pose les chemins du
conteneur ; chaque banc pose les siens.

    COFFRE_DEPOT      le dépôt NU (conteneur : /coffre/depot.git)
    COFFRE_SOCKET     le socket Unix servi (conteneur : /coffre/run/api.sock)
    COFFRE_CONFIG     le dossier de configuration, lu seulement (appareils.json)
    COFFRE_JOURNAL    le dossier du journal (AAAA-MM.jsonl)
Réglage (sans danger, donc avec défaut) :
    COFFRE_VERROU_ATTENTE   secondes d'attente du verrou d'écriture (30)
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Optional

VARIABLES = ("COFFRE_DEPOT", "COFFRE_SOCKET", "COFFRE_CONFIG", "COFFRE_JOURNAL")


class ConfigurationAbsente(RuntimeError):
    pass


@dataclass(frozen=True)
class Chemins:
    depot: Path
    socket: Path
    config: Path
    journal: Path
    attente_verrou: float = 30.0

    @property
    def appareils(self) -> Path:
        return self.config / "appareils.json"


def _exiger(env: Mapping[str, str], nom: str) -> Path:
    valeur = env.get(nom, "")
    if not valeur:
        raise ConfigurationAbsente(
            "%s n'est pas posée : le service n'a AUCUN chemin par défaut (l'image les pose ; "
            "un banc pose les siens)" % nom)
    chemin = Path(valeur)
    if not chemin.is_absolute():
        raise ConfigurationAbsente("%s doit être un chemin absolu (lu : « %s »)" % (nom, valeur))
    return chemin


def attente_verrou(env: Optional[Mapping[str, str]] = None) -> float:
    env = os.environ if env is None else env
    brut = env.get("COFFRE_VERROU_ATTENTE", "30")
    try:
        v = float(brut)
    except ValueError:
        raise ConfigurationAbsente("COFFRE_VERROU_ATTENTE : un nombre de secondes (lu : « %s »)" % brut) from None
    if not 0 < v <= 3600:
        raise ConfigurationAbsente("COFFRE_VERROU_ATTENTE hors de ]0, 3600] (lu : %s)" % brut)
    return v


def depuis_environnement(env: Optional[Mapping[str, str]] = None) -> Chemins:
    env = os.environ if env is None else env
    return Chemins(
        depot=_exiger(env, "COFFRE_DEPOT"),
        socket=_exiger(env, "COFFRE_SOCKET"),
        config=_exiger(env, "COFFRE_CONFIG"),
        journal=_exiger(env, "COFFRE_JOURNAL"),
        attente_verrou=attente_verrou(env),
    )


def depot_depuis_environnement(env: Optional[Mapping[str, str]] = None) -> Path:
    """Pour les commandes qui n'ont besoin QUE du dépôt (bundle, gc)."""
    return _exiger(os.environ if env is None else env, "COFFRE_DEPOT")
