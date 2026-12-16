"""Régénère tests/service/fixtures/ avec le VRAI binaire `age` (Go) — pas avec le fabricant
synthétique des bancs : ces fichiers sont le témoin que la grammaire lue par le service est
celle qu'age écrit réellement.

    python3.11 tests/service/outils/generer_fixtures.py        # écrit fixtures/ et PROVENANCE

Clés JETABLES, créées pour l'occasion et aussitôt oubliées : seuls les destinataires PUBLICS et
les fichiers chiffrés sont gardés (le service ne déchiffre jamais rien, les bancs non plus).
Le destinataire `age1tag1…` est un point P-256 tiré au hasard (bibliothèque `cryptography`),
encodé en Bech32 sous la partie humaine `age1tag` : age ≥ 1.3 chiffre pour lui SANS greffon.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

ICI = Path(__file__).resolve().parent
RACINE = ICI.parents[2]
sys.path.insert(0, str(RACINE / "service"))
from coffre_service import bech32  # noqa: E402

SORTIE = ICI.parent / "fixtures"


def x25519() -> str:
    with tempfile.TemporaryDirectory() as t:
        subprocess.run(["age-keygen", "-o", os.path.join(t, "k")], check=True, capture_output=True)
        for l in Path(t, "k").read_text().splitlines():
            if l.startswith("# public key: "):
                return l.split(": ", 1)[1]
    raise SystemExit("age-keygen : clé publique introuvable")


def p256tag() -> str:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    point = ec.generate_private_key(ec.SECP256R1()).public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.CompressedPoint)
    return bech32.encoder("age1tag", point)


def chiffrer(destinataires, clair: bytes, armure=False) -> bytes:
    args = ["age"] + (["-a"] if armure else [])
    for r in destinataires:
        args += ["-r", r]
    return subprocess.run(args, input=clair, capture_output=True, check=True).stdout


def main() -> None:
    SORTIE.mkdir(exist_ok=True)
    version = subprocess.run(["age", "--version"], capture_output=True, text=True, check=True).stdout.strip()
    a, b = x25519(), x25519()
    t = p256tag()
    clair = b"clair de banc\n" + b"0" * 242  # 256 octets, comme un clair bourre (FORMAT 5)
    fichiers = {
        "x25519-1.age": chiffrer([a], clair),
        "x25519-2.age": chiffrer([a, b], clair),
        "tag-x25519.age": chiffrer([t, a], clair),
        "x25519-1-armure.age": chiffrer([a], clair, armure=True),
        "x25519-1-70k.age": chiffrer([a], os.urandom(70 * 1024)),
    }
    for nom, contenu in fichiers.items():
        (SORTIE / nom).write_bytes(contenu)
    (SORTIE / "destinataires.txt").write_text("a %s\nb %s\ntag %s\n" % (a, b, t))
    (SORTIE / "PROVENANCE").write_text(
        "Fichiers chiffrés par le binaire age réel (%s), clés jetables oubliées ;\n"
        "régénérés par tests/service/outils/generer_fixtures.py. Destinataires publics : destinataires.txt\n"
        "(a, b : X25519 d'age-keygen ; tag : point P-256 aléatoire, Bech32 « age1tag »).\n" % version)
    print("écrit :", ", ".join(sorted(fichiers)), "—", version)


if __name__ == "__main__":
    main()
