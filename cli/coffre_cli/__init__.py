"""coffre_cli — la commande `coffre` du Mac (docs/API.md, docs/FORMAT.md).

Python ≥ 3.9 (interpréteur épinglé : /usr/bin/python3), bibliothèque standard, `lib/identite`
(canon, identifiant, sceau), binaires `age` et `git`, `/usr/bin/ssh`. Rien d'autre ne passe par
le réseau. Aucune valeur secrète en argument de sous-processus.
"""
import os
import sys

sys.dont_write_bytecode = True

RACINE_CLI = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RACINE_PAQUET = os.path.dirname(RACINE_CLI)
