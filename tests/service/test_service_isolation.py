"""La garde de l'isolation des bancs : aucun banc ne peut atteindre le serveur ni le vrai coffre.

Le service n'a AUCUN chemin par défaut : une variable absente est une erreur (jamais un repli
vers un vrai chemin). Le conftest retire toute COFFRE_* héritée. Ce banc le prouve — et sa
mutation (retirer le retrait du conftest, lancer avec COFFRE_DEPOT=/mnt/cache/…) le fait rougir.
"""
from __future__ import annotations

import os
import subprocess
import sys

import pytest

from banc_service import RACINE
from coffre_service import config


def test_aucune_variable_coffre_heritee():
    herite = sorted(k for k in os.environ if k.startswith("COFFRE_"))
    assert herite == [], "variables COFFRE_* héritées du shell visibles par les bancs : %s" % herite


def test_aucun_chemin_par_defaut():
    for nom in config.VARIABLES:
        env = {k: "/tmp/x" for k in config.VARIABLES if k != nom}
        with pytest.raises(config.ConfigurationAbsente, match=nom):
            config.depuis_environnement(env)


def test_le_code_du_service_ne_nomme_aucun_chemin_de_production():
    """Les chemins de l'hôte ne vivent QUE dans deploy/ (compose, portier, déployeur)."""
    fautifs = []
    for f in sorted((RACINE / "service").rglob("*.py")):
        texte = f.read_text(encoding="utf-8")
        # Disques et réseau d'un hôte, dossiers d'un compte, fichier de secrets d'un ancien outil : rien de tout ça ici.
        for interdit in ("/mnt/", "192.168.", "/boot/config", "/Users/", "/home/", ".sops"):
            if interdit in texte:
                fautifs.append("%s : %s" % (f.relative_to(RACINE), interdit))
    assert len(list((RACINE / "service").rglob("*.py"))) >= 10, "balayage vide : le code n'a pas été lu"
    assert fautifs == [], fautifs


def test_une_commande_sans_environnement_refuse(tmp_path):
    env = {k: v for k, v in os.environ.items() if not k.startswith("COFFRE_")}
    env["PYTHONPATH"] = str(RACINE / "service")
    for args in (["servir"], ["sonde"], ["verifier"], ["gc"], ["bundle", str(tmp_path / "b")]):
        r = subprocess.run([sys.executable, "-m", "coffre_service", *args], env=env, capture_output=True, timeout=60)
        assert r.returncode == 2 and b"n'est pas pos" in r.stderr, (args, r.stderr.decode())
