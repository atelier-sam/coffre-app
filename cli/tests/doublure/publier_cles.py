#!/usr/bin/python3
"""Doublure de l'opération d'ADMINISTRATION qui pose les fichiers de clés (cérémonie).

    publier_cles.py <configuration.json>   ← {"fichiers": {chemin: {contenu_b64, version_attendue}}} sur stdin

Même entrée, mêmes refus, mêmes codes de sortie que `coffre-service ecrire-cles --appareil <n>`
du service réel (2 : entrée refusée, 1 : état refusé, 3 : git ; message sur stderr) : c'est
cette commande que `COFFRE_ADMIN_PUBLIER` désignera (par ex. `ssh root@10.0.0.5 docker exec -i
coffre coffre-service ecrire-cles --appareil mac-mini`).
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import service  # noqa: E402


def main():
    with open(sys.argv[1]) as f:
        config = json.load(f)
    depot = service.Depot(config["depot"], config.get("git", "/usr/bin/git"))
    try:
        r = service.publier_cles(depot, sys.stdin.buffer.read(service.TAILLE_MAX * 8), config["appareil"],
                                 config["appareils_actifs"])
    except service.RefusAdmin as e:  # codes de coffre-service : 2 entrée refusée, 1 état refusé
        sys.stderr.write("coffre-service: %s\n" % e)
        sys.exit(e.code)
    except service.ErreurGit as e:
        sys.stderr.write("coffre-service: %s\n" % e)
        sys.exit(3)
    sys.stdout.write(json.dumps(r) + "\n")


if __name__ == "__main__":
    main()
