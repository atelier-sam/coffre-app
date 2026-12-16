"""État de l'appareil : fraîcheur du clone, alarmes, écritures acquittées pas encore vues.

`etat.json` (0600, dossier 0700) est réécrit ATOMIQUEMENT (fichier temporaire + renommage) sous un
`flock` : plusieurs `coffre` peuvent tourner à la fois (launchd, Dashboard, sessions). Le même
verrou protège le clone pendant un fetch, ce qui rend sûr le nettoyage des verrous git périmés.

Une alarme est un ÉTAT, pas une ligne de journal (mémoire « un instrument qui observe sans
conséquence n'est pas une garde ») : `recul` et `epingle` refusent les écritures tant qu'elles
tiennent ; toutes sont répétées sur stderr à chaque commande et rapportées par `diagnostic`.
"""
from __future__ import annotations

import contextlib
import errno
import fcntl
import json
import os
import tempfile
import time
from typing import Callable, Dict, Iterator, Optional

from .config import Config

# `recul-transition` et `bifurcation` : la chaîne d'autorités présentée par le dépôt n'est plus celle que l'appareil a
# adoptée (FORMAT § 11.5). Comme `recul` et `epingle`, elles refusent les écritures et ne se lèvent que d'elles-mêmes.
ALARMES_BLOQUANTES = ("recul", "epingle", "recul-transition", "bifurcation")


def _defaut() -> Dict:
    return {
        "format": 1,
        "dernier_fetch_reussi": 0.0,
        "derniere_tentative_fetch": 0.0,
        "derniere_erreur_fetch": "",
        "a_rafraichir": False,
        "alarmes": {},
        "en_attente": {},
    }


def maintenant_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def assurer_dossier(chemin: str) -> None:
    os.makedirs(chemin, mode=0o700, exist_ok=True)
    try:
        os.chmod(chemin, 0o700)
    except PermissionError:
        pass


def ecrire_atomique(chemin: str, contenu: bytes, mode: int = 0o600) -> None:
    dossier = os.path.dirname(chemin) or "."
    assurer_dossier(dossier)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=dossier)
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "wb") as f:
            f.write(contenu)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, chemin)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)
        raise


class Etat:
    def __init__(self, config: Config) -> None:
        self.config = config
        self.fichier = config.chemin_etat("etat.json")
        self.fichier_verrou = config.chemin_etat("verrou")
        self.journal_alarmes = config.chemin_etat("alarmes.log")

    def lire(self) -> Dict:
        try:
            with open(self.fichier, "rb") as f:
                d = json.loads(f.read().decode("utf-8"))
        except FileNotFoundError:
            return _defaut()
        except (ValueError, OSError):
            # Un état illisible ne doit pas figer la CLI : on repart d'un état vide, ce qui
            # FORCE un fetch (dernier fetch = jamais) plutôt que de le supprimer.
            return _defaut()
        base = _defaut()
        base.update(d if isinstance(d, dict) else {})
        return base

    @contextlib.contextmanager
    def verrou(self, borne: Optional[float] = None) -> Iterator[bool]:
        """Verrou exclusif de l'appareil. Rend False si `borne` secondes n'ont pas suffi."""
        assurer_dossier(self.config.etat)
        fd = os.open(self.fichier_verrou, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fin = None if borne is None else time.monotonic() + borne
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError as e:
                    if e.errno not in (errno.EWOULDBLOCK, errno.EAGAIN):
                        raise
                    if fin is not None and time.monotonic() >= fin:
                        yield False
                        return
                    time.sleep(0.02)
            try:
                yield True
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)

    def modifier(self, fn: Callable[[Dict], None], verrou_tenu: bool = False) -> Dict:
        """Lit, applique `fn`, réécrit atomiquement — sous le verrou (sauf s'il est déjà tenu)."""
        if verrou_tenu:
            d = self.lire()
            fn(d)
            ecrire_atomique(self.fichier, json.dumps(d, sort_keys=True, indent=1).encode("utf-8"))
            return d
        with self.verrou() as _:
            return self.modifier(fn, verrou_tenu=True)

    # ── alarmes ────────────────────────────────────────────────────────────────────────────

    def lever(self, d: Dict, type_: str, detail: str) -> None:
        """À appeler DANS `modifier` : l'alarme devient un état, et une ligne de journal."""
        if type_ not in d["alarmes"]:
            d["alarmes"][type_] = {"detail": detail, "depuis": maintenant_iso()}
        else:
            d["alarmes"][type_]["detail"] = detail
        self._journaliser("LEVEE %s %s" % (type_, detail))

    def lever_seule(self, type_: str, detail: str) -> None:
        self.modifier(lambda d: self.lever(d, type_, detail))

    def baisser(self, d: Dict, type_: str) -> None:
        if d["alarmes"].pop(type_, None) is not None:
            self._journaliser("BAISSEE %s" % type_)

    def _journaliser(self, ligne: str) -> None:
        try:
            assurer_dossier(self.config.etat)
            fd = os.open(self.journal_alarmes, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            with os.fdopen(fd, "a", encoding="utf-8") as f:
                f.write("%s %s\n" % (maintenant_iso(), ligne))
        except OSError:
            pass

    def dernieres_lignes(self, n: int = 10) -> list:
        try:
            with open(self.journal_alarmes, encoding="utf-8") as f:
                return f.read().splitlines()[-n:]
        except OSError:
            return []
