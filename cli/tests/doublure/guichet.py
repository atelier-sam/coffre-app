#!/usr/bin/python3
"""Doublure du GUICHET d'enrôlement et de la FILE des demandes (docs/API.md § 7.4), pour les bancs de la CLI.

    guichet.py <dossier> autorites    ← écrit `<dossier>/autorites.json` sur la sortie standard
    guichet.py <dossier> deposer      ← lit UNE ligne JSON {"demande_b64","signature"} sur l'entrée standard
    guichet.py <dossier> file         ← la file de l'approbateur : {"demandes":[{id,depuis_s,origine,demande_b64,signature}]}

Le vrai guichet (deploy/enrolement) est celui de la phase P4 : ici, seulement le CONTRAT que la CLI consomme.
Un fichier `<dossier>/refus` fait refuser tout dépôt (code 3, motif sur stderr) ; `<dossier>/depuis` (un entier)
fixe l'âge, en secondes, que la file attribue à chaque demande.
"""
import hashlib
import json
import os
import sys

TAILLE_LIGNE = 8 * 1024


def main() -> int:
    dossier, verbe = sys.argv[1], sys.argv[2]
    if verbe == "autorites":
        with open(os.path.join(dossier, "autorites.json"), "rb") as f:
            sys.stdout.buffer.write(f.read())
        return 0
    if verbe == "deposer":
        if os.path.exists(os.path.join(dossier, "refus")):
            sys.stderr.write("guichet: dépôt refusé (banc)\n")
            return 3
        ligne = sys.stdin.buffer.readline(TAILLE_LIGNE + 1)
        if not ligne.endswith(b"\n") or len(ligne) > TAILLE_LIGNE:
            sys.stderr.write("guichet: une ligne JSON attendue\n")
            return 2
        json.loads(ligne.decode("utf-8"))
        with open(os.path.join(dossier, "depots.jsonl"), "ab") as f:
            f.write(ligne)
        return 0
    if verbe == "file":
        try:
            with open(os.path.join(dossier, "depuis")) as f:
                depuis = int(f.read().strip())
        except (OSError, ValueError):
            depuis = 0
        demandes = []
        try:
            with open(os.path.join(dossier, "depots.jsonl"), "rb") as f:
                lignes = f.read().splitlines()
        except OSError:
            lignes = []
        for ligne in lignes:
            d = json.loads(ligne)
            demandes.append({"id": hashlib.sha256(ligne).hexdigest()[:16], "depuis_s": depuis, "origine": "192.0.2.7",
                             "demande_b64": d["demande_b64"], "signature": d["signature"]})
        sys.stdout.write(json.dumps({"demandes": demandes}) + "\n")
        return 0
    sys.stderr.write("guichet: verbe inconnu\n")
    return 2


if __name__ == "__main__":
    sys.exit(main())
