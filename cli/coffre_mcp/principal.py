"""Le point d'entrée : `coffre-mcp [--capacites a,b] [--coffre CHEMIN]`, un serveur MCP sur stdin/stdout.

`--capacites` : ce que le lancement dit de l'appareil AVANT l'adoption de la chaîne d'autorités (défaut `lire:infra`) ;
APRÈS l'adoption, le registre vérifié commande et l'option ne peut que RESTREINDRE (capacites.py).
`--coffre` : la CLI pilotée (défaut : le `coffre` voisin de ce paquet).

Code de sortie : 0 à la fin de l'entrée ; 2 pour une option refusée (message sur stderr, rien sur stdout).
"""
from __future__ import annotations

import argparse
import os
import signal
import sys
from typing import Any, FrozenSet, Mapping, Optional, Sequence

from . import capacites as cap
from . import lanceur, revision
from .outils import Catalogue, Moteur
from .protocole import Serveur, stdio_binaire

USAGE = 2


class _Analyseur(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # argparse sortirait avec son propre texte ; on fixe le code et la forme
        raise _OptionRefusee(message)


class _OptionRefusee(Exception):
    pass


def coffre_voisin() -> str:
    """cli/coffre, voisin du paquet `coffre_mcp` (le lanceur épinglé de la CLI)."""
    return os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "coffre")


def lire_capacites(texte: str) -> FrozenSet[str]:
    """`a,b` → {a, b}. Un nom hors du jeu fermé refuse le lancement : une faute de frappe ne doit pas ressembler à « aucune »
    (ni, pire, être ignorée en laissant croire que la restriction est posée)."""
    noms = [n.strip() for n in texte.split(",") if n.strip()]
    inconnus = [n for n in noms if n not in cap.CAPACITES]
    if inconnus:
        raise _OptionRefusee("capacité inconnue dans --capacites (admises : %s)" % ", ".join(sorted(cap.CAPACITES)))
    return frozenset(noms)


def analyser(argv: Sequence[str]) -> argparse.Namespace:
    a = _Analyseur(prog="coffre-mcp", add_help=False, allow_abbrev=False)
    a.add_argument("--capacites", default=None)
    a.add_argument("--coffre", default=None)
    a.add_argument("--aide", "-h", "--help", action="store_true")
    return a.parse_args(list(argv))


AIDE = ("usage : coffre-mcp [--capacites a,b] [--coffre CHEMIN]\n"
        "  serveur MCP (stdio) du coffre pour CET appareil ; docs/MCP.md\n"
        "  --capacites  capacités posées au lancement, avant adoption de la chaîne (défaut lire:infra) ;\n"
        "               après adoption le registre vérifié commande et l'option ne fait que restreindre\n"
        "  --coffre     la CLI pilotée (défaut : le « coffre » voisin)\n")


def construire(args: argparse.Namespace, environ: Mapping[str, str], entree: Any, sortie: Any, erreur: Any) -> Serveur:
    explicites = lire_capacites(args.capacites) if args.capacites is not None else None
    coffre = args.coffre if args.coffre is not None else coffre_voisin()
    env = lanceur.environnement(environ)
    moteur = Moteur(coffre=coffre, env=env)
    capacites = cap.Capacites(cap.lire_par_la_cli(coffre, env), explicites)
    return Serveur(Catalogue(moteur), capacites, entree, sortie, erreur, revision())


def main(argv: Optional[Sequence[str]] = None, environ: Optional[Mapping[str, str]] = None, entree: Any = None,
         sortie: Any = None, erreur: Any = None) -> int:
    erreur = erreur if erreur is not None else sys.stderr
    try:
        args = analyser(sys.argv[1:] if argv is None else argv)
        if args.aide:
            sys.stdout.write(AIDE)  # le serveur n'est pas lancé : stdout n'est pas encore un canal de protocole
            return 0
        flux_entree, flux_sortie = (entree, sortie) if entree is not None and sortie is not None else stdio_binaire()
        serveur = construire(args, os.environ if environ is None else environ, flux_entree, flux_sortie, erreur)
    except _OptionRefusee as e:
        erreur.write("coffre-mcp : %s\n" % e)
        return USAGE
    if entree is None:
        # SIGTERM → SystemExit : le lanceur arrête alors le sous-processus en cours (groupe à lui) au lieu de l'orpheliner,
        # ce qui compte pour une écriture (`coffre add --from-stdin` ne doit pas finir sur une valeur à moitié reçue).
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    try:
        return serveur.boucle()
    except BrokenPipeError:  # le client a fermé sa lecture : on s'arrête, sans trace
        return 0
    except KeyboardInterrupt:
        return 130
