"""La commande `coffre-service` (l'image l'installe dans /usr/local/bin).

    coffre-service servir                      le service, sur le socket COFFRE_SOCKET (1 worker)
    coffre-service sonde                       GET /sante par le socket : 0 si {"ok": true}, sinon 1
    coffre-service verifier                    le dépôt COFFRE_DEPOT est-il sain ? (JSON ; 0 / 1)
    coffre-service initialiser <dépôt>         dépôt nu vide (idempotent sur un dépôt du coffre sain)
    coffre-service ecrire-cles --appareil <n>  clés et destinataires, JSON sur l'entrée standard
    coffre-service bundle <chemin>             paquet git vérifié (borgmatic)
    coffre-service gc                          ramasse-miettes sous verrou, puis fsck

Codes : 0 succès · 1 refusé (état, comparaison-échange, dépôt malsain) · 2 usage ou entrée
illisible · 3 panne (git, verrou, écriture impossible). Les sorties utiles sont du JSON d'UNE
ligne sur stdout ; les messages vont sur stderr.

`servir` refuse de tourner en root, refuse un dépôt qui n'est pas un dépôt du coffre sain, et
une configuration d'appareils illisible : un service qui démarre sur un état faux a l'air sain
(sa sonde répond) sans que rien ne marche. Mieux vaut un conteneur qui redémarre en boucle —
la santé du déploiement le voit et revient en arrière.
"""
from __future__ import annotations

import http.client
import json
import os
import socket
import stat
import sys
from pathlib import Path
from typing import List

from . import admin
from .appareils import ConfigurationAppareils, charger
from .config import ConfigurationAbsente, attente_verrou, depot_depuis_environnement, depuis_environnement
from .git import ErreurGit
from .verrou import VerrouIndisponible


def _sortir(objet: dict) -> None:
    sys.stdout.write(json.dumps(objet, separators=(",", ":"), ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _erreur(message: str, code: int) -> int:
    print("coffre-service: %s" % message, file=sys.stderr, flush=True)
    return code


class _ConnexionUnix(http.client.HTTPConnection):
    def __init__(self, chemin: str, delai: float):
        super().__init__("coffre", timeout=delai)
        self._chemin = chemin

    def connect(self) -> None:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(self.timeout)
        s.connect(self._chemin)
        self.sock = s


def sonde(chemin_socket: str, delai: float = 5.0) -> bool:
    try:
        c = _ConnexionUnix(chemin_socket, delai)
        c.request("GET", "/sante")
        r = c.getresponse()
        corps = r.read()
        c.close()
    except OSError:
        return False
    try:
        return r.status == 200 and json.loads(corps) == {"ok": True}
    except ValueError:
        return False


def _ouvrir_socket(chemin: Path) -> socket.socket:
    """Le socket, créé ICI avec ses droits exacts (0600, propriétaire = le service) : uvicorn,
    avec `--uds`, le passerait en 0666. Joignable par root (le portier) et par le service seuls."""
    dossier = chemin.parent
    if not dossier.is_dir():
        raise ConfigurationAbsente("dossier du socket introuvable : %s" % dossier)
    if os.stat(dossier).st_uid != os.geteuid():
        raise ConfigurationAbsente("le dossier du socket %s n'appartient pas au service" % dossier)
    os.chmod(dossier, 0o700)
    if os.path.lexists(chemin):
        if not stat.S_ISSOCK(os.lstat(chemin).st_mode):
            raise ConfigurationAbsente("%s existe et n'est pas un socket : refus de l'écraser" % chemin)
        os.unlink(chemin)
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.bind(str(chemin))
    os.chmod(chemin, 0o600)
    s.listen(64)
    return s


def servir() -> int:
    if os.geteuid() == 0:
        return _erreur("refus de servir en root : le service tourne sous son propre utilisateur", 1)
    os.umask(0o077)
    try:
        chemins = depuis_environnement()
    except ConfigurationAbsente as e:
        return _erreur(str(e), 2)
    ecarts = admin.verifier_depot(chemins.depot)
    if ecarts:
        return _erreur("dépôt refusé :\n  " + "\n  ".join(ecarts), 1)
    try:
        charger(chemins.appareils)
    except ConfigurationAppareils as e:
        return _erreur(str(e), 1)
    if not (chemins.journal.is_dir() and os.access(chemins.journal, os.W_OK | os.X_OK)):
        return _erreur("dossier du journal absent ou non inscriptible : %s" % chemins.journal, 1)
    try:
        s = _ouvrir_socket(chemins.socket)
    except (ConfigurationAbsente, OSError) as e:
        return _erreur("socket impossible : %s" % e, 1)
    inode = os.stat(chemins.socket).st_ino

    import uvicorn  # importé ici : les autres commandes n'en ont pas besoin

    from .api import creer_app

    config = uvicorn.Config(creer_app(chemins), lifespan="off", access_log=False, server_header=False,
                            date_header=False, proxy_headers=False, timeout_graceful_shutdown=20,
                            log_level="info")
    try:
        uvicorn.Server(config).run(sockets=[s])
    finally:
        # Atteint seulement si uvicorn REND la main : sur SIGTERM, il termine proprement puis
        # relève le signal (uvicorn ≥ 0.29) et le processus s'arrête là. Le socket resté est
        # remplacé au démarrage suivant (`_ouvrir_socket`) ; mort, il répond comme absent.
        try:
            if os.stat(chemins.socket).st_ino == inode:
                os.unlink(chemins.socket)
        except OSError:
            pass
    return 0


def main(argv: List[str]) -> int:
    if not argv:
        print(__doc__, file=sys.stderr)
        return 2
    commande, reste = argv[0], argv[1:]
    try:
        if commande == "servir" and not reste:
            return servir()
        if commande == "sonde" and not reste:
            try:
                return 0 if sonde(str(depuis_environnement().socket)) else 1
            except ConfigurationAbsente as e:
                return _erreur(str(e), 2)
        if commande == "verifier" and not reste:
            ecarts = admin.verifier_depot(depot_depuis_environnement())
            _sortir({"sain": not ecarts, "ecarts": ecarts})
            return 0 if not ecarts else 1
        if commande == "initialiser" and len(reste) == 1:
            os.umask(0o077)
            print(admin.initialiser(Path(reste[0])), file=sys.stderr)
            return 0
        if commande == "ecrire-cles" and len(reste) == 2 and reste[0] == "--appareil":
            os.umask(0o077)
            _sortir(admin.ecrire_cles(depuis_environnement(), reste[1], sys.stdin.buffer.read(admin.age.TAILLE_MAX * 8)))
            return 0
        if commande == "bundle" and len(reste) == 1:
            os.umask(0o077)
            _sortir(admin.bundle(depot_depuis_environnement(), Path(reste[0]), attente=max(attente_verrou(), 300.0)))
            return 0
        if commande == "gc" and not reste:
            os.umask(0o077)
            _sortir(admin.gc(depot_depuis_environnement(), attente=max(attente_verrou(), 600.0)))
            return 0
    except admin.ErreurAdmin as e:
        return _erreur(str(e), e.code)
    except ConfigurationAbsente as e:
        return _erreur(str(e), 2)
    except (ErreurGit, VerrouIndisponible) as e:
        return _erreur(str(e), 3)
    return _erreur("usage : coffre-service servir|sonde|verifier|initialiser <dépôt>|"
                   "ecrire-cles --appareil <nom>|bundle <chemin>|gc", 2)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
