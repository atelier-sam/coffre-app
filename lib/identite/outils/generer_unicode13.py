"""Génère coffre_identite/_unicode13.py : les points de code ATTRIBUÉS en Unicode 13.0.

À exécuter avec /usr/bin/python3 (3.9.6, unicodedata 13.0.0) — le script refuse tout autre version.
Pourquoi une table figée : FORMAT.md § 4.2 refuse tout point de code non attribué en Unicode 13.0,
pour que Python (13.0 ici, 14.0 en 3.11) et Swift (ICU récent) calculent le même identifiant.
"""
import sys, unicodedata
assert unicodedata.unidata_version == "13.0.0", "lancer avec /usr/bin/python3 (Unicode 13.0.0)"
plages, debut = [], None
for cp in range(0x110000):
    attribue = unicodedata.category(chr(cp)) != "Cn"
    if attribue and debut is None:
        debut = cp
    elif not attribue and debut is not None:
        plages.append((debut, cp - 1)); debut = None
if debut is not None:
    plages.append((debut, 0x10FFFF))
lignes = ["# Généré par outils/generer_unicode13.py sous Unicode 13.0.0 — ne pas éditer à la main.",
          "PLAGES = ("] + ["    (0x%04X, 0x%04X)," % p for p in plages] + [")", ""]
open(sys.argv[1], "w", encoding="utf-8").write("\n".join(lignes))
print(len(plages), "plages")
