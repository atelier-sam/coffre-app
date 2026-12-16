"""`coffre executer` : lancer un programme AVEC ses clés, sans que l'agent qui le lance les voie.

Pourquoi : un agent qui écrit `X=$(coffre svc champ) programme` tient la valeur dans son shell, et un `env`, un `set -x` ou un
message d'erreur la met dans son transcript. Ici la CLI pose elle-même les valeurs (variables d'environnement du SEUL
programme lancé, ou son entrée standard) et masque la sortie : une valeur recrachée telle quelle devient `<masqué>`.

Ce que ça ne fait pas : empêcher un programme malveillant de transformer la valeur (base64) ou de l'envoyer ailleurs. Le
masque protège des accidents, pas d'un adversaire. L'environnement d'un processus se lit aussi par les autres programmes du
même utilisateur : `--stdin` l'évite, quand le programme sait lire son entrée."""
from __future__ import annotations

import os
import re
import signal
import subprocess
import sys
import threading
import time
from typing import BinaryIO, Dict, List, Optional, Sequence, Tuple

from .codes import ABSENT, USAGE, ErreurCoffre

USAGE_EXECUTER = "usage : coffre executer [--stdin <service>/<champ>] [NOM=<service>/<champ> …] -- <programme> [arguments]"
RX_VARIABLE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# Elles changent ce qui s'exécute (chargeur, interpréteur) : une clé n'a rien à y faire, et une faute de frappe y coûte cher.
VARIABLES_REFUSEES = re.compile(r"(LD_|DYLD_).*|PATH|HOME|SHELL|IFS|BASH_ENV|ENV|PYTHONPATH|NODE_OPTIONS")
MASQUE = "<masqué>".encode("utf-8")
MASQUABLE_MIN = 6  # en dessous (« true », « 5432 »), masquer abîmerait la sortie sans protéger un secret


class Masque:
    """Remplace les valeurs dans un flux d'octets, morceau par morceau. N'est retenu d'un morceau que la fin qui pourrait
    être le DÉBUT d'une valeur : une sortie ordinaire n'attend pas."""

    def __init__(self, valeurs: Sequence[bytes]) -> None:
        # Une valeur de plusieurs lignes (une clé PEM) se masque aussi ligne par ligne : c'est ainsi qu'un outil la montre.
        morceaux = {m for v in valeurs for m in [v] + v.splitlines() if len(m.strip()) >= MASQUABLE_MIN}
        self.valeurs = sorted(morceaux, key=len, reverse=True)  # la plus longue d'abord : l'une peut contenir l'autre
        self.motif = re.compile(b"|".join(re.escape(v) for v in self.valeurs)) if self.valeurs else None
        self.reste = b""

    def passer(self, octets: bytes, fin: bool = False) -> bytes:
        if self.motif is None:
            return octets
        tampon = self.reste + octets
        garde = 0 if fin else self._debut_possible(tampon)
        # Une valeur entière peut finir dans la partie retenue : on ne coupe jamais au milieu d'une correspondance.
        coupe = len(tampon) - garde
        for m in self.motif.finditer(tampon):
            if m.start() < coupe < m.end():
                coupe = m.start()
        self.reste = tampon[coupe:]
        return self.motif.sub(MASQUE, tampon[:coupe])

    def _debut_possible(self, t: bytes) -> int:
        for n in range(min(len(t), max(len(v) for v in self.valeurs) - 1), 0, -1):
            fin = t[-n:]
            if any(len(v) > n and v.startswith(fin) for v in self.valeurs):
                return n
        return 0


def _reference(texte: str) -> Tuple[str, str]:
    from . import commandes
    service, barre, champ = texte.partition("/")
    if not barre or not service or not champ:
        raise ErreurCoffre(USAGE, USAGE_EXECUTER)  # sans répéter l'argument : ce pourrait être une valeur
    return commandes._canon(service, champ)


def analyser(args: List[str]) -> Tuple[Dict[str, Tuple[str, str]], Optional[Tuple[str, str]], List[str]]:
    if "--" not in args or not args[args.index("--") + 1:]:
        raise ErreurCoffre(USAGE, USAGE_EXECUTER)
    i = args.index("--")
    avant, commande = args[:i], args[i + 1:]
    entree: Optional[Tuple[str, str]] = None
    if "--stdin" in avant:
        j = avant.index("--stdin")
        if j + 1 >= len(avant):
            raise ErreurCoffre(USAGE, USAGE_EXECUTER)
        entree = _reference(avant[j + 1])
        del avant[j:j + 2]
    variables: Dict[str, Tuple[str, str]] = {}
    for a in avant:
        nom, egal, ref = a.partition("=")
        if not egal or not RX_VARIABLE.fullmatch(nom):
            raise ErreurCoffre(USAGE, USAGE_EXECUTER)
        if VARIABLES_REFUSEES.fullmatch(nom) or nom in variables:
            raise ErreurCoffre(USAGE, "coffre executer : variable réservée ou donnée deux fois (%s)" % nom)
        variables[nom] = _reference(ref)
    if not variables and entree is None:
        raise ErreurCoffre(USAGE, USAGE_EXECUTER)
    return variables, entree, commande


def _relayer(source: BinaryIO, cible: BinaryIO, masque: Masque) -> None:
    ouvert = True
    while True:
        bloc = os.read(source.fileno(), 65536)
        texte = masque.passer(bloc, fin=not bloc)
        if texte and ouvert:
            try:
                cible.write(texte)
                cible.flush()
            except (BrokenPipeError, ValueError):
                # Le lecteur est parti (`| head`) : on vide quand même le tube, le programme ne bloque pas ; et la sortie
                # devient muette, sinon Python se plaint en la fermant.
                ouvert = False
                os.dup2(os.open(os.devnull, os.O_WRONLY), cible.fileno())
        if not bloc:
            return


def main(args: List[str]) -> int:
    from . import double_facteur, lectures
    from .contexte import Contexte, avertir
    from .depot import Lecteur

    variables, entree, commande = analyser(args)
    ctx = Contexte()
    ctx.preparer_lecture()
    lecteur = Lecteur(ctx)
    lues: Dict[Tuple[str, str], Tuple[str, str, str]] = {}
    # TOUT se lit avant de lancer : un programme ne part jamais avec la moitié de ses clés.
    for ref in list(variables.values()) + ([entree] if entree else []):
        if ref in lues:
            continue
        id_, _, champs = lecteur.trouver_secret(*ref)
        if champs is None:
            avertir("%s.%s absent : rien n'a été lancé" % ref)
            return ABSENT
        valeur, geste = champs["valeur"].rstrip("\r\n"), "lecture"
        if double_facteur.est_graine(valeur, ref[1]):  # d'une graine, le programme reçoit le CODE
            g = double_facteur.analyser(valeur)
            if g.reste(time.time()) < double_facteur.RESTE_MIN:
                time.sleep(g.reste(time.time()) + 0.1)
            valeur, geste = g.code(time.time()), "code"
        if "\0" in valeur:
            raise ErreurCoffre(USAGE, "coffre executer : %s.%s contient un octet nul, il ne tient pas dans une variable" % ref)
        lues[ref] = (valeur, id_, geste)

    env = dict(os.environ, **{nom: lues[ref][0] for nom, ref in variables.items()})
    secrets = [v.encode("utf-8") for v, _, _ in lues.values()]
    try:
        p = subprocess.Popen(commande, env=env, stdin=subprocess.PIPE if entree else None, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE)
    except OSError as e:
        avertir("programme impossible à lancer : %s" % (e.strerror or "erreur système"))
        return 127 if isinstance(e, FileNotFoundError) else 126
    for s in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(s, lambda n, _f: p.send_signal(n))
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # Ctrl-C atteint déjà le programme (même groupe) ; on attend sa fin
    fils = [threading.Thread(target=_relayer, args=(p.stdout, sys.stdout.buffer, Masque(secrets)), daemon=True),
            threading.Thread(target=_relayer, args=(p.stderr, sys.stderr.buffer, Masque(secrets)), daemon=True)]
    for f in fils:
        f.start()
    if entree and p.stdin:
        try:
            p.stdin.write(lues[entree][0].encode("utf-8") + b"\n")
            p.stdin.close()
        except BrokenPipeError:
            pass
    for _, id_, geste in lues.values():
        lectures.noter(ctx, id_, geste)
    code = p.wait()
    for f in fils:
        f.join(timeout=5)  # un petit-fils en arrière-plan peut garder le tube ouvert : on ne l'attend pas sans fin
    return 128 - code if code < 0 else code
