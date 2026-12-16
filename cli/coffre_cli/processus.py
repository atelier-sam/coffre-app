"""Sous-processus BORNÉS : SIGTERM à l'échéance, SIGKILL une seconde plus tard, au GROUPE entier.

Pourquoi le groupe : `git fetch` lance `ssh`, qui tient les tuyaux. Tuer git seul laisserait ssh
vivant et `communicate()` attendrait sa fin — la borne ne bornerait rien (mémoire « un banc qui
bloque ne rend aucun verdict »). Pourquoi SIGTERM d'abord : git tué net laisse des verrous
`*.lock` ; SIGTERM lui laisse la chance de les retirer (R6).

Aucune valeur secrète ne passe JAMAIS dans `argv` : elles vont par l'entrée standard ou par un
descripteur hérité (`pass_fds`). Les bancs journalisent l'argv de chaque binaire pour le prouver.
"""
from __future__ import annotations

import os
import signal
import subprocess
import threading
import time
from dataclasses import dataclass
from typing import Dict, Mapping, Optional, Sequence

GRACE_SIGTERM = 1.0
# Arrêt sur SIGTERM de la CLI elle-même (R17) : le serveur MCP envoie SIGTERM au groupe de la CLI, puis SIGKILL une seconde
# plus tard. Chaque sous-processus ci-dessous est dans une NOUVELLE session (donc un autre groupe) : ce signal ne l'atteint
# pas. La CLI les arrête elle-même, en moins que cette seconde, puis meurt de ce même signal.
GRACE_ARRET_CLI = 0.3

# Les groupes de sous-processus VIVANTS de cette CLI (pid du chef = pgid). Un dictionnaire : ajout et retrait sont
# atomiques sous le GIL, et le gestionnaire de signal tourne dans le fil principal, sans verrou qu'il pourrait attendre.
_VIVANTS: Dict[int, "subprocess.Popen[bytes]"] = {}
_gestionnaire_pose = False


@dataclass
class Resultat:
    code: int  # code de sortie ; négatif si tué par un signal
    sortie: bytes
    erreur: bytes
    borne_atteinte: bool

    @property
    def ok(self) -> bool:
        return self.code == 0 and not self.borne_atteinte


def _signaler_groupe(pgid: int, sig: int) -> None:
    try:
        os.killpg(pgid, sig)
    except (ProcessLookupError, PermissionError):
        pass


def arreter_les_groupes_vivants() -> None:
    """SIGTERM à tous les groupes de sous-processus de cette CLI, une courte grâce, puis SIGKILL (R17)."""
    groupes = list(_VIVANTS)
    for pgid in groupes:
        _signaler_groupe(pgid, signal.SIGTERM)
    if groupes:
        time.sleep(GRACE_ARRET_CLI)
    for pgid in groupes:
        _signaler_groupe(pgid, signal.SIGKILL)


def _sur_sigterm(signum: int, _cadre) -> None:
    arreter_les_groupes_vivants()
    signal.signal(signum, signal.SIG_DFL)  # puis la mort que l'appelant attend : par ce signal, pas par un code de sortie
    os.kill(os.getpid(), signum)


def _poser_le_gestionnaire() -> None:
    """Une fois, dans le fil principal, et seulement si SIGTERM garde sa disposition par défaut : un programme qui a posé
    son propre gestionnaire (un banc, un serveur qui importerait ce module) n'est pas dépossédé."""
    global _gestionnaire_pose
    if _gestionnaire_pose or threading.current_thread() is not threading.main_thread():
        return
    try:
        if signal.getsignal(signal.SIGTERM) is signal.SIG_DFL:
            signal.signal(signal.SIGTERM, _sur_sigterm)
        _gestionnaire_pose = True
    except (ValueError, OSError):  # interpréteur sans signaux : on s'en passe, la borne reste
        pass


def lancer(
    argv: Sequence[str],
    entree: Optional[bytes] = None,
    borne: Optional[float] = None,
    env: Optional[Mapping[str, str]] = None,
    pass_fds: Sequence[int] = (),
    cwd: Optional[str] = None,
) -> Resultat:
    try:
        p = subprocess.Popen(
            list(argv),
            stdin=subprocess.PIPE if entree is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=dict(env) if env is not None else None,
            cwd=cwd,
            pass_fds=tuple(pass_fds),
            close_fds=True,
            start_new_session=True,
        )
    except OSError as e:
        # Binaire absent ou non exécutable : même forme qu'un échec, jamais une trace Python.
        return Resultat(127, b"", ("%s : %s" % (argv[0], e.strerror)).encode(), False)
    _VIVANTS[p.pid] = p
    _poser_le_gestionnaire()
    try:
        sortie, erreur = p.communicate(input=entree, timeout=borne)
        return Resultat(p.returncode, sortie or b"", erreur or b"", False)
    except subprocess.TimeoutExpired:
        _signaler_groupe(p.pid, signal.SIGTERM)
        fin = time.monotonic() + GRACE_SIGTERM
        while time.monotonic() < fin and p.poll() is None:
            time.sleep(0.02)
        # SIGKILL au groupe MÊME si le chef est mort : un petit-enfant qui ignore SIGTERM
        # tiendrait encore les tuyaux et bloquerait communicate().
        _signaler_groupe(p.pid, signal.SIGKILL)
        sortie, erreur = p.communicate()
        return Resultat(p.returncode if p.returncode is not None else -9, sortie or b"", erreur or b"", True)
    except BaseException:  # Ctrl-C, SystemExit : ce sous-processus ne survit pas à la CLI qui l'a lancé
        _signaler_groupe(p.pid, signal.SIGTERM)
        time.sleep(GRACE_ARRET_CLI)
        _signaler_groupe(p.pid, signal.SIGKILL)
        raise
    finally:
        _VIVANTS.pop(p.pid, None)
