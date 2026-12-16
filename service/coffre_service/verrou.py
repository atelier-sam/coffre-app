"""Le verrou d'écriture : `flock` exclusif sur `depot.git/coffre.lock` (R7).

Pourquoi `flock` plutôt qu'un fichier de verrou applicatif (créé/effacé) ou un `asyncio.Lock` :
  · un fichier-verrou « créé puis effacé » SURVIT au processus qui meurt en le tenant — c'est
    exactement l'`index.lock` périmé qui bloque toutes les écritures jusqu'à une intervention à
    la main (R7) ; le verrou `flock` est tenu par le NOYAU sur la description de fichier ouverte :
    un processus tué le relâche, sans rien à réparer ;
  · `asyncio.Lock` ne protège qu'UN processus ; `flock` sérialise aussi `coffre-service gc`,
    `bundle` et `ecrire-cles`, lancés par `docker exec` dans des processus distincts ;
  · deux `open()` distincts dans le MÊME processus donnent deux descriptions indépendantes :
    `flock` sérialise donc aussi les fils du service (chaque écriture ouvre son descripteur).

L'attente est BORNÉE (défaut 30 s, COFFRE_VERROU_ATTENTE) : un verrou qui ne vient pas rend une
erreur explicite (`VerrouIndisponible` ⇒ 500), jamais une requête pendue.
"""
from __future__ import annotations

import fcntl
import os
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

NOM = "coffre.lock"


class VerrouIndisponible(RuntimeError):
    pass


@contextmanager
def verrou_exclusif(depot: Path, attente: float) -> Iterator[None]:
    chemin = Path(depot) / NOM
    fd = os.open(str(chemin), os.O_RDWR | os.O_CREAT | getattr(os, "O_CLOEXEC", 0), 0o600)
    try:
        echeance = time.monotonic() + attente
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= echeance:
                    raise VerrouIndisponible("verrou d'écriture indisponible après %.0f s" % attente) from None
                # Un pas COURT : le verrou change de main en quelques ms au plus, et un pas long
                # (on l'a eu à 250 ms) fait perdre plus de temps à attendre qu'à écrire.
                time.sleep(0.01)
        try:
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)
