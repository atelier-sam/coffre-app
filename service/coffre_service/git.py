"""git en sous-processus — le VRAI git, durci (R7, API § 2 « Écriture »).

Pourquoi le vrai git plutôt que dulwich ou pygit2 : même comportement que partout où le dépôt
est lu (le `upload-pack` de l'hôte, le clone du Mac, le secours), zéro réimplémentation du
format des objets, des réfs ou des paquets.

Durcissement, à CHAQUE appel :
  · environnement MINIMAL reconstruit de zéro (rien n'est hérité du processus : ni HOME, ni
    GIT_*, ni un éventuel GIT_DIR ou GIT_INDEX_FILE d'appelant) ;
  · aucune configuration système ni globale (GIT_CONFIG_NOSYSTEM, GIT_CONFIG_GLOBAL=/dev/null) ;
  · `-c core.hooksPath=/dev/null` : AUCUN crochet (update-ref lance `reference-transaction`) ;
  · `-c core.fsync=committed` : objets et réfs rendus durables avant d'être acquittés ;
  · `-c gc.auto=0 -c maintenance.auto=false` : aucun ramasse-miettes spontané — `gc` ne tourne
    que par `coffre-service gc`, sous le verrou ;
  · délai borné : un git qui ne rend pas la main est tué et l'écriture échoue (un blocage ne
    rend aucun verdict ; un échec, si).
Aucune entrée de l'appelant n'entre dans la ligne de commande sans avoir été validée par une
forme fermée (empreintes de 40 hex, chemins du magasin) ; les contenus passent par l'entrée
standard ou des fichiers.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Mapping, Optional, Sequence


def _trouver_git() -> str:
    """Le binaire git. `COFFRE_GIT` s'il est posé (un chemin d'OUTIL, pas une donnée) ; sinon celui
    du PATH. Sur macOS, `/usr/bin/git` n'est qu'un relais vers xcrun, qui double le coût de chaque
    appel (~80 ms contre ~35 mesurés le 2026-09-27) : le vrai binaire est résolu une fois."""
    explicite = os.environ.get("COFFRE_GIT")
    if explicite:
        return explicite
    trouve = shutil.which("git") or "/usr/bin/git"
    if sys.platform == "darwin" and os.path.realpath(trouve) == "/usr/bin/git":
        try:
            r = subprocess.run(["/usr/bin/xcrun", "--find", "git"], capture_output=True, text=True, timeout=30)
            if r.returncode == 0 and os.path.isfile(r.stdout.strip()):
                return r.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            pass
    return trouve


GIT = _trouver_git()
ZERO = "0" * 40
OPTIONS_DURCIES = (
    "-c", "core.hooksPath=/dev/null",
    "-c", "core.fsync=committed",
    "-c", "gc.auto=0",
    "-c", "maintenance.auto=false",
    "-c", "commit.gpgSign=false",
)


class ErreurGit(RuntimeError):
    def __init__(self, sous_commande: str, code: int, erreur: str):
        super().__init__("git %s a rendu %s : %s" % (sous_commande, code, erreur))
        self.sous_commande = sous_commande
        self.code = code
        self.erreur = erreur


def environnement(depot: Path, supplement: Optional[Mapping[str, str]] = None) -> dict:
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": "/nonexistent",
        "LC_ALL": "C",
        "LANG": "C",
        "TZ": "UTC",
        "TMPDIR": tempfile.gettempdir(),
        "GIT_DIR": str(depot),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_ATTR_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_NO_REPLACE_OBJECTS": "1",
    }
    if supplement:
        env.update(supplement)
    return env


class Git:
    """Un exécuteur git lié à UN dépôt nu. Les bancs l'enveloppent (panne, crash, écrivain
    concurrent) en remplaçant `executer` : c'est le seul point de passage vers git."""

    def __init__(self, depot: Path, delai: float = 120.0):
        self.depot = Path(depot)
        self.delai = delai

    def executer(self, arguments: Sequence[str], entree: Optional[bytes] = None,
                 env: Optional[Mapping[str, str]] = None, delai: Optional[float] = None) -> subprocess.CompletedProcess:
        return subprocess.run(
            [GIT, *OPTIONS_DURCIES, *arguments],
            input=entree if entree is not None else b"",
            capture_output=True,
            env=environnement(self.depot, env),
            timeout=self.delai if delai is None else delai,
            cwd="/",
        )

    def sortie(self, arguments: Sequence[str], entree: Optional[bytes] = None,
               env: Optional[Mapping[str, str]] = None, delai: Optional[float] = None) -> bytes:
        """Exécute et rend la sortie standard ; lève ErreurGit sur un code non nul ou un délai."""
        try:
            r = self.executer(arguments, entree=entree, env=env, delai=delai)
        except subprocess.TimeoutExpired:
            raise ErreurGit(arguments[0], -1, "délai dépassé") from None
        if r.returncode != 0:
            raise ErreurGit(arguments[0], r.returncode, r.stderr.decode("utf-8", "replace")[-400:].strip())
        return r.stdout

    def texte(self, arguments: Sequence[str], **kw) -> str:
        return self.sortie(arguments, **kw).decode("ascii").strip()
