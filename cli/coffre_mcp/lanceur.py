"""Le lancement BORNÉ de la CLI `coffre` : délai, plafond de sortie, environnement minimal.

Pourquoi ne pas réutiliser `coffre_cli.processus` : le serveur MCP n'importe aucun module de la CLI, hors la grammaire d'une
signature (`coffre_cli.attribution`, voir signature.py) — c'est une couche qui la pilote par son interface, le
sous-processus ; la CLI reste seule à connaître le coffre —, et ce
lanceur-ci a une garantie de plus dont un serveur a besoin : un PLAFOND DE SORTIE. `processus.lancer` accumule la sortie
sans limite (`communicate`) ; un sous-processus qui déborde ferait grossir la mémoire d'un serveur qui tourne des jours.

Ce que ce module garantit à chaque lancement :
- l'argv est une LISTE (jamais un shell) ; une valeur secrète n'y figure JAMAIS : elle passe par `entree`, l'entrée
  standard du sous-processus (écrite par un fil à part : un tube plein ne bloque pas le serveur) ;
- un délai dur : SIGTERM puis SIGKILL, au GROUPE du sous-processus — celui que CE module a créé (`start_new_session`),
  jamais un pid désigné par nom : `git fetch` lance `ssh`, qui tient les tuyaux ;
- un plafond de sortie (stdout 1 Mio, stderr 64 Kio) : au-delà de stdout, le sous-processus est tué et le résultat dit
  `trop_grand` — jamais une sortie TRONQUÉE présentée comme complète ;
- un environnement construit, pas hérité (`environnement`) : PATH, HOME et la configuration `COFFRE_*` utile. Même
  esprit que `app/Sources/CoffreNoyau/LanceurCLI.swift`, qui ne passe que HOME, PATH et LANG.
"""
from __future__ import annotations

import os
import signal
import subprocess
import threading
import time
from dataclasses import dataclass
from typing import Dict, Mapping, Optional, Sequence

SORTIE_MAX = 1024 * 1024
ERREUR_MAX = 64 * 1024
BORNE_LECTURE = 30.0
BORNE_ECRITURE = 120.0
GRACE_SIGTERM = 1.0
ATTENTE_TUYAUX = 2.0  # après la mort du sous-processus, le temps laissé aux fils de lecture pour voir la fin des tuyaux

# La configuration `COFFRE_*` que les commandes pilotées lisent (services, <svc>, <svc> <champ>, add, demandes,
# appareils moi, journal-service, et pour le perso site-find, reveal --target perso, site-add) : config.charger() de la
# CLI, moins ce qu'aucun de ces outils n'emploie. `COFFRE_CLE_INFRA` est aussi la clé de la PORTE APPAREIL du perso
# (FORMAT § 12) : un appareil sans enclave ouvre `cles/site.age` par elle. LISTE POSITIVE : une variable
# nouvelle de la CLI n'est PAS transmise tant qu'on ne l'a pas décidé — `tests/test_mcp_lanceur.py` rougit sur toute
# variable de config.py absente des deux listes, pour que ce choix soit fait à la main.
ENV_TRANSMISES = (
    "COFFRE_ETAT", "COFFRE_DEPOT", "COFFRE_EPINGLES", "COFFRE_CLE_INFRA", "COFFRE_SSH", "COFFRE_SSH_CLE",
    "COFFRE_SSH_CONTROLE", "COFFRE_HOTE", "COFFRE_DEPOT_DISTANT", "COFFRE_AGE", "COFFRE_AGE_KEYGEN", "COFFRE_GIT",
    "COFFRE_PS", "COFFRE_BORNE_FETCH", "COFFRE_BORNE_FETCH_ECRITURE", "COFFRE_BORNE_API", "COFFRE_BORNE_LOT",
    "COFFRE_BORNE_AGE", "COFFRE_INTERVALLE_FETCH", "COFFRE_AUTEUR",
    "COFFRE_ADMIN_DEMANDES",  # `coffre demandes` : la commande de l'hôte qui rend la file (lecture seule)
)
# Ce qu'un agent n'a aucune raison de pouvoir poser, et pourquoi.
ENV_REFUSEES = (
    "COFFRE_IDENTITE_ENCLAVE",  # la clé de l'enclave : un agent ne choisit pas la porte du perso (la CLI la choisit seule)
    "COFFRE_BORNE_SESSION",  # la session perso : réservée à Coffre.app
    "COFFRE_PBCOPY", "COFFRE_CLIP", "COFFRE_NO_CLIP",  # le presse-papier : un serveur n'y copie JAMAIS une valeur
    "COFFRE_TRACE",  # rend les traces Python brutes, qui peuvent citer une variable
    "COFFRE_ADMIN_PUBLIER", "COFFRE_ADMIN_SYNCHRONISEUR", "COFFRE_ENROLEMENT",  # l'administration : ni approbation ni cérémonie
    "COFFRE_ADMIN_HOTE",  # ssh ROOT de l'hôte (mise en service) : jamais à portée d'un agent
    "COFFRE_HIBP_BASE", "COFFRE_BORNE_HIBP", "COFFRE_CHROME_BASE", "COFFRE_CHROME_CLE_CMD",  # sante-fuites, reconcile
    # la mise en service (administration de l'hôte) et le suivi d'un rechiffrement, lu par Coffre.app
    "COFFRE_MES_CLES", "COFFRE_MES_CLES_VUES", "COFFRE_MES_RACINE", "COFFRE_MES_SYNCHRONISEUR", "COFFRE_MES_FILE",
    "COFFRE_MES_BUNDLE", "COFFRE_MES_SSH_KEYGEN", "COFFRE_MES_ATTENTE_VERROU", "COFFRE_PROGRESSION",
    "COFFRE_DEPOSER_SSH", "COFFRE_DEPOSER_BORNE",  # `deposer`
)


# Les réglages d'administration que la CLI lit AUSSI dans `<état>/admin.json` (config.py, revue AVAL R4). Une variable
# posée, même VIDE, ferme la lecture du fichier pour sa clé : sans cela, le fichier que Coffre.app rend utile ferait
# hériter au sous-processus d'un agent la commande qui publie les clés ou applique le registre sur l'hôte. Les deux
# autres (`COFFRE_ADMIN_DEMANDES`, transmise ci-dessus quand elle est posée) restent lisibles : c'est une lecture.
ENV_ADMIN_FERMEES = ("COFFRE_ADMIN_PUBLIER", "COFFRE_ADMIN_SYNCHRONISEUR", "COFFRE_ENROLEMENT", "COFFRE_ADMIN_HOTE")


def environnement(parent: Mapping[str, str]) -> Dict[str, str]:
    env = {"PATH": parent.get("PATH") or "/usr/bin:/bin", "LANG": "C", "COFFRE_NO_CLIP": "1"}
    if parent.get("HOME"):  # sans HOME, la CLI retombe sur `~` : on ne l'invente pas
        env["HOME"] = parent["HOME"]
    for nom in ENV_TRANSMISES:
        if parent.get(nom):
            env[nom] = parent[nom]
    for nom in ENV_ADMIN_FERMEES:
        env[nom] = ""
    return env


@dataclass
class Resultat:
    code: Optional[int]  # code de sortie ; négatif si tué par un signal ; None si le sous-processus n'a pas démarré
    sortie: bytes
    erreur: bytes
    delai: bool = False  # la borne est tombée : le sous-processus a été tué
    trop_grand: bool = False  # stdout a dépassé son plafond : le sous-processus a été tué
    absent: bool = False  # binaire introuvable ou non exécutable

    @property
    def ok(self) -> bool:
        return self.code == 0 and not (self.delai or self.trop_grand or self.absent)


def _signaler(pgid: int, sig: int) -> None:
    try:
        os.killpg(pgid, sig)
    except (ProcessLookupError, PermissionError):
        pass


def _arreter(p: "subprocess.Popen[bytes]") -> None:
    """SIGTERM au groupe, une seconde de grâce, puis SIGKILL — au groupe que CE module a créé."""
    _signaler(p.pid, signal.SIGTERM)
    fin = time.monotonic() + GRACE_SIGTERM
    while time.monotonic() < fin and p.poll() is None:
        time.sleep(0.02)
    _signaler(p.pid, signal.SIGKILL)  # même si le chef est mort : un petit-enfant tiendrait encore les tuyaux


def lancer(argv: Sequence[str], entree: Optional[bytes] = None, borne: float = BORNE_LECTURE,
           env: Optional[Mapping[str, str]] = None, sortie_max: int = SORTIE_MAX) -> Resultat:
    try:
        p = subprocess.Popen(list(argv), stdin=subprocess.PIPE if entree is not None else subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             env=dict(env) if env is not None else None, close_fds=True, start_new_session=True)
    except OSError:
        return Resultat(None, b"", b"", absent=True)
    try:
        return _surveiller(p, entree, borne, sortie_max)
    except BaseException:  # SIGTERM du serveur (SystemExit), Ctrl-C : le sous-processus de CE lancement s'arrête avec nous,
        _arreter(p)  # quel que soit l'instant de l'interruption (même entre le fork et la première attente)
        raise


def _surveiller(p: "subprocess.Popen[bytes]", entree: Optional[bytes], borne: float, sortie_max: int) -> Resultat:
    sortie, erreur = bytearray(), bytearray()
    deborde = threading.Event()

    def lire(flux, tampon: bytearray, plafond: int, signaler: bool) -> None:
        try:
            while True:
                morceau = flux.read1(65536)
                if not morceau:
                    return
                place = plafond - len(tampon)
                if place > 0:
                    tampon += morceau[:place]
                if len(morceau) > place and signaler:
                    deborde.set()  # on continue de VIDER le tuyau jusqu'à la mort du sous-processus, sans rien garder
        except (OSError, ValueError):
            return

    def ecrire() -> None:
        try:
            p.stdin.write(entree)
        except (BrokenPipeError, OSError, ValueError):
            pass  # le sous-processus est mort ou n'a pas lu : son code de sortie le dira
        finally:
            try:
                p.stdin.close()
            except (BrokenPipeError, OSError, ValueError):
                pass

    fils = [threading.Thread(target=lire, args=(p.stdout, sortie, sortie_max, True), daemon=True),
            threading.Thread(target=lire, args=(p.stderr, erreur, ERREUR_MAX, False), daemon=True)]
    if entree is not None:
        fils.append(threading.Thread(target=ecrire, daemon=True))
    for f in fils:
        f.start()
    echeance = time.monotonic() + borne
    delai = False
    while p.poll() is None:
        if deborde.is_set():
            _arreter(p)
            break
        restant = echeance - time.monotonic()
        if restant <= 0:
            delai = True
            _arreter(p)
            break
        try:
            p.wait(timeout=min(0.05, restant))
        except subprocess.TimeoutExpired:
            pass
    p.wait()
    fin = time.monotonic() + ATTENTE_TUYAUX
    for f in fils:
        f.join(max(0.0, fin - time.monotonic()))
    if any(f.is_alive() for f in fils):  # un descendant tient encore un tuyau : il est dans NOTRE groupe, on l'arrête
        _signaler(p.pid, signal.SIGKILL)
        for f in fils:
            f.join(1.0)
    for flux in (p.stdout, p.stderr):
        try:
            flux.close()
        except (OSError, ValueError):
            pass
    return Resultat(p.returncode, bytes(sortie), bytes(erreur), delai=delai, trop_grand=deborde.is_set())
