"""Bancs du service (agent A) : isolation d'abord.

Aucun banc ne doit pouvoir atteindre le serveur ni le vrai coffre (leçon d'un autre projet du
2026-09-27 : un défaut qui désigne la prod fait écrire dans le réel chaque banc qui l'oublie).
D'où, pour CHAQUE banc et sans condition :
  · toute variable COFFRE_* héritée du shell est RETIRÉE (le service n'a aucun défaut : une
    variable absente est une erreur, jamais un repli vers un vrai chemin) ;
  · les coffres de banc vivent sous tmp_path ; les sockets sous un dossier COURT de /tmp
    (sun_path : 104 octets sur macOS) ;
  · `COFFRE_PORTIER_RACINE` n'est posée que par les bancs du portier, vers leur tmp.
La garde de cette isolation est test_service_isolation.py (mutée : retirer une ligne d'ici la
fait rougir).
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

ICI = Path(__file__).resolve().parent
RACINE = ICI.parents[1]
for chemin in (str(RACINE / "service"), str(ICI)):
    if chemin not in sys.path:
        sys.path.insert(0, chemin)

import banc_service  # noqa: E402


@pytest.fixture(autouse=True)
def _isolation(monkeypatch):
    for nom in list(os.environ):
        if nom.startswith("COFFRE_"):
            monkeypatch.delenv(nom)
    yield


@pytest.fixture
def coffre(tmp_path):
    return banc_service.creer_coffre(tmp_path / "coffre")


@pytest.fixture
def coffre_vide(tmp_path):
    """Dépôt initialisé, SANS clés ni destinataires (avant la cérémonie)."""
    return banc_service.creer_coffre(tmp_path / "coffre-vide", cles=False)


@pytest.fixture
def client(coffre):
    from fastapi.testclient import TestClient

    from coffre_service.api import creer_app
    with TestClient(creer_app(coffre.chemins), base_url="http://coffre", raise_server_exceptions=False,
                    headers={"X-Coffre-Appareil": "mac-mini"}) as c:
        yield c


@pytest.fixture
def dossier_court():
    """Un dossier sous /tmp au chemin COURT, pour les sockets Unix (104 octets sur macOS)."""
    d = tempfile.mkdtemp(prefix="cof-", dir="/tmp")
    yield Path(d)
    shutil.rmtree(d, ignore_errors=True)
