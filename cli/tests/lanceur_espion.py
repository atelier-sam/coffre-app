"""BANCS SEULEMENT — lance la CLI avec un ESPION sur `processus.lancer`.

    /usr/bin/python3 -I cli/tests/lanceur_espion.py --journal <fichier> <arguments de coffre>

Tout sous-processus de la CLI passe par `processus.lancer` (git, age, age-keygen, ssh, ps,
pbcopy). Pour chacun, le journal reçoit une ligne JSON : l'argv, l'environnement que le processus
REÇOIT (hérité compris), et l'empreinte sha256 de son entrée standard — jamais l'entrée elle-même :
elle porte la clé perso quand `age-keygen -y` dérive un destinataire, et des clairs. L'empreinte
suffit au banc pour prouver le CANAL (la clé est passée par l'entrée standard) sans l'écrire.

Il vit sous cli/tests/, que l'installateur exclut du paquet : il n'est jamais installé.
"""
import hashlib
import json
import os
import sys

sys.dont_write_bytecode = True
_ICI = os.path.dirname(os.path.realpath(__file__))
_CLI = os.path.dirname(_ICI)
sys.path[:0] = [_CLI, os.path.join(os.path.dirname(_CLI), "lib", "identite")]

from coffre_cli import principal, processus  # noqa: E402


def espionner(journal):
    vrai = processus.lancer

    def lancer(argv, entree=None, borne=None, env=None, pass_fds=(), cwd=None):
        ligne = {"argv": list(argv), "env": dict(env) if env is not None else dict(os.environ),
                 "entree_sha256": hashlib.sha256(entree).hexdigest() if entree is not None else None}
        with open(journal, "a", encoding="utf-8") as f:
            f.write(json.dumps(ligne) + "\n")
        return vrai(argv, entree=entree, borne=borne, env=env, pass_fds=pass_fds, cwd=cwd)

    processus.lancer = lancer


def principal_(argv):
    if len(argv) < 2 or argv[0] != "--journal":
        sys.stderr.write("usage : lanceur_espion.py --journal <fichier> <arguments de coffre>\n")
        return 64
    espionner(argv[1])
    return principal.main(argv[2:])


if __name__ == "__main__":
    sys.exit(principal_(sys.argv[1:]))
