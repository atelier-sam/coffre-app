"""BANCS SEULEMENT — charge cli/installer comme module et lui donne une source locale « publiée ».

    /usr/bin/python3 -I cli/tests/lanceur_installer.py --source-de-banc <dépôt> <arguments de l'installateur>

L'installateur n'a AUCUN réglage de source : ni option, ni variable d'environnement (re-revue Codex
du 2026-09-28 — une variable de banc laissait passer une autre source à qui la posait). Ce lanceur
remplace SOURCE_PUBLIEE dans SON chargement du fichier, puis appelle le même `main`. Il vit sous
cli/tests/, que l'installateur exclut du paquet : il n'est jamais installé.
"""
import importlib.machinery
import importlib.util
import os
import sys

INSTALLER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "installer")


def principal(argv):
    if len(argv) < 2 or argv[0] != "--source-de-banc":
        sys.stderr.write("usage : lanceur_installer.py --source-de-banc <dépôt> <arguments de l'installateur>\n")
        return 64
    chargeur = importlib.machinery.SourceFileLoader("installateur_de_banc", INSTALLER)
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(chargeur.name, chargeur))
    chargeur.exec_module(module)
    module.SOURCE_PUBLIEE = argv[1]
    try:
        return module.main(argv[2:])
    except module.Refus as e:  # même sortie que l'installateur lancé seul
        sys.stderr.write("installer : %s\n" % e)
        return 2


if __name__ == "__main__":
    sys.exit(principal(sys.argv[1:]))
