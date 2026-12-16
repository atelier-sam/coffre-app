"""coffre-mcp : le serveur MCP PAR APPAREIL du coffre (docs/MCP.md, API.md § 7.7).

Un agent sans terminal (une plateforme d'agents) ou Claude Code parle MCP sur l'entrée et la sortie standard du
processus ; ce paquet ne fait QUE traduire : chaque outil est UNE invocation de la CLI `coffre` (sous-processus, par
son lanceur épinglé), jamais un import de ses modules — à UNE exception, `coffre_cli.attribution` (la grammaire d'une
signature, que la CLI et ce serveur doivent juger à l'identique : signature.py). Ce que le service et le portier refusent le reste (API § 7.2) :
ce serveur n'est PAS une barrière — il n'annonce que les outils que l'appareil a le droit d'employer, et n'élargit
jamais rien.

Bibliothèque standard seule, compatible avec le Python 3.9 du Mac (`/usr/bin/python3`).
"""
from __future__ import annotations

import os
import re

NOM_SERVEUR = "coffre"


def revision() -> str:
    """La révision du paquet : l'installateur (cli/installer) pose chaque paquet sous le nom du commit publié ; hors de
    là (dépôt de travail, conteneur), « dev ». Jamais un appel à git : un serveur MCP ne lance que la CLI."""
    paquet = os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
    nom = os.path.basename(paquet)
    return nom[:12] if re.fullmatch(r"[0-9a-f]{40}", nom) else "dev"
