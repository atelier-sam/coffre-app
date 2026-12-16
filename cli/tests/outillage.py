"""Outillage des bancs de la CLI : un MONDE jetable par banc, rien de réel.

Un monde = un dossier temporaire qui porte : un HOME vide, le dossier d'état de la CLI, le dépôt
« serveur » (nu), des clés de TEST (une identité X25519 joue l'enclave, une autre la clé papier),
et des cales qui journalisent l'argv de chaque appel à `age`, `age-keygen`, `git` et `pbcopy`
avant d'exécuter le vrai binaire.

DEUX MODES, choisis par la variable `COFFRE_BANCS_SERVICE_REEL` (lue une fois, à l'import) :

- DOUBLURE (défaut) : le dépôt est servi par la doublure d'API.md (doublure/service.py) derrière
  un faux ssh qui joue aussi le portier et sait injecter des pannes (scénarios) ;
- SERVICE RÉEL (`COFFRE_BANCS_SERVICE_REEL=1`) : le dépôt est créé par le VRAI
  `coffre-service initialiser`, servi par le VRAI `coffre-service servir` (python3.11 — ou
  `COFFRE_BANCS_PYTHON_SERVICE` —, PYTHONPATH=service) sur un socket COURT sous /tmp (sun_path :
  104 octets sur macOS), et atteint par le VRAI `deploy/portier` (bash, curl --unix-socket) derrière
  un faux ssh qui ne fait QUE ce que fait sshd (doublure/faux_sshd.py). Les clés sont publiées
  par le VRAI `coffre-service ecrire-cles --appareil mac-mini`. Un service par monde, lancé par un
  GARDIEN qui l'arrête si le processus de banc meurt : aucun service orphelin. Les bancs qui
  injectent des pannes par scénario, ou qui n'ont de sens que face à la doublure, sont SAUTÉS
  avec leur raison (`sauter_en_mode_reel`) ; ceux qui n'ont de sens que face au réel le sont en
  mode doublure (`seulement_en_mode_reel`).

La garde `test_garde_banc` vérifie que l'environnement construit ici pose TOUTES les variables
dont le défaut désigne le réel (config.VARIABLES_A_DEFAUT_REEL), et qu'en mode réel la racine du
portier (dont le défaut vise /mnt/cache/appdata/coffre) et les chemins du service restent dans le
monde jetable : un banc ne peut pas oublier le serveur, il rougit.
"""
from __future__ import annotations

import atexit
import base64
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence

ICI = os.path.dirname(os.path.abspath(__file__))
RACINE_CLI = os.path.dirname(ICI)
RACINE_DEPOT = os.path.dirname(RACINE_CLI)
CLI = os.path.join(RACINE_CLI, "coffre")
LANCEUR_ESPION = os.path.join(ICI, "lanceur_espion.py")
DOUBLURE = os.path.join(ICI, "doublure")
LIB = os.path.join(RACINE_DEPOT, "lib", "identite")
for _p in (RACINE_CLI, LIB, DOUBLURE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import coffre_identite as ci  # noqa: E402

AGE = "/opt/homebrew/bin/age"
AGE_KEYGEN = "/opt/homebrew/bin/age-keygen"
GIT = "/usr/bin/git"
PYTHON = "/usr/bin/python3"

# ── mode SERVICE RÉEL ─────────────────────────────────────────────────────────────────────────
MODE_REEL = os.environ.get("COFFRE_BANCS_SERVICE_REEL") == "1"
PYTHON_SERVICE = os.environ.get("COFFRE_BANCS_PYTHON_SERVICE") or shutil.which("python3.11") or "python3.11"
SERVICE = os.path.join(RACINE_DEPOT, "service")
PORTIER = os.path.join(RACINE_DEPOT, "deploy", "portier")
GARDIEN = os.path.join(DOUBLURE, "gardien")
FICHIER_SERVEUR = "serveur-reel.chemin"  # dans le monde : la racine COURTE du portier (/tmp/cofb-…)
# Le dossier du socket de multiplexage ssh : COURT (revue AVAL-2 N6 : la CLI refuse un chemin de socket qui dépasserait la
# limite unix, et la racine d'un monde, sous $TMPDIR de macOS, fait ~75 octets). Le faux ssh n'ouvre aucun socket : il n'est
# jamais créé.
CONTROLE_DE_BANC = "/tmp/coffre-banc-ssh"
APPAREIL = "mac-mini"


_DEPENDANCES_SERVICE: Optional[str] = None


def dependances_service() -> str:
    """Le dossier où l'interpréteur du service trouve fastapi et uvicorn (un site-packages : du
    CODE, jamais une donnée). Résolu une fois avec l'environnement du banc : le HOME du service
    est celui du monde, et un site-packages « utilisateur » dépend du HOME."""
    global _DEPENDANCES_SERVICE
    if _DEPENDANCES_SERVICE is None:
        r = subprocess.run([PYTHON_SERVICE, "-c", "import os, uvicorn, fastapi\n"
                            "print(os.pathsep.join(sorted({os.path.dirname(os.path.dirname(m.__file__)) for m in (uvicorn, fastapi)})))"],
                           capture_output=True, timeout=120)
        if r.returncode != 0:
            raise RuntimeError("mode réel : %s ne trouve pas fastapi/uvicorn (%s)" % (PYTHON_SERVICE, r.stderr.decode()[-300:]))
        _DEPENDANCES_SERVICE = r.stdout.decode().strip()
    return _DEPENDANCES_SERVICE


def sauter_en_mode_reel(raison: str):
    """Banc qui injecte une panne par scénario du faux ssh, ou n'a de sens que face à la doublure."""
    return unittest.skipIf(MODE_REEL, "mode service réel : " + raison)


def seulement_en_mode_reel(raison: str):
    return unittest.skipUnless(MODE_REEL, "mode doublure : " + raison)


_SERVICES_VIVANTS: List["Monde"] = []


@atexit.register
def _arreter_services_restants() -> None:
    for m in list(_SERVICES_VIVANTS):
        m.arreter_service()


@dataclass
class Res:
    code: int
    sortie: bytes
    erreur: str

    @property
    def texte(self) -> str:
        return self.sortie.decode("utf-8", "replace")


def _cale(chemin: str, journal: str, reel: str, nom: str) -> None:
    with open(chemin, "w") as f:
        f.write("#!/bin/sh\n"
                "{ printf '%%s' '%s'; for a in \"$@\"; do printf ' %%s' \"$a\"; done; printf '\\n'; } >> '%s'\n"
                "exec '%s' \"$@\"\n" % (nom, journal, reel))
    os.chmod(chemin, 0o755)


def _lire(chemin: str) -> str:
    if not os.path.exists(chemin):
        return ""
    with open(chemin, encoding="utf-8", errors="replace") as f:
        return f.read()


def generer_cle() -> (str, str):
    r = subprocess.run([AGE_KEYGEN], capture_output=True, check=True)
    prive = [l for l in r.stdout.decode().splitlines() if l.startswith("AGE-SECRET-KEY-1")][0]
    public = [l for l in r.stdout.decode().splitlines() if l.startswith("# public key: ")][0][14:]
    return prive, public


class Monde:
    def __init__(self, racine: str, serveur: Optional[str] = None) -> None:
        self.racine = racine
        self.home = os.path.join(racine, "home")
        self.tmp = os.path.join(racine, "tmp")
        self.etat = os.path.join(racine, "etat")
        self.bin = os.path.join(racine, "bin")
        self.cles = os.path.join(racine, "cles")
        self.depot_serveur = os.path.join(racine, "serveur", "depot.git")
        self.config_doublure = os.path.join(racine, "doublure.json")
        self.scenario_fichier = os.path.join(racine, "scenario.json")
        self.journal_argv = os.path.join(racine, "argv-ssh.log")
        self.journal_bin = os.path.join(racine, "argv-bin.log")
        self.presse_papier = os.path.join(racine, "presse-papier")
        self.enclave = os.path.join(self.cles, "enclave.txt")
        self.papier = os.path.join(self.cles, "papier.txt")
        self.config_sshd = os.path.join(racine, "sshd.json")
        self.publieur_reel = os.path.join(self.bin, "publier-cles-reel")
        self.journal_service = os.path.join(racine, "service.log")
        self.processus_service: Optional[subprocess.Popen] = None
        self.serveur: Optional[str] = None  # mode réel : racine du portier (depot.git, run/, config/, journal/)
        if MODE_REEL:
            self.serveur = serveur or (_lire(os.path.join(racine, FICHIER_SERVEUR)).strip() or None)
            if self.serveur:
                self.depot_serveur = os.path.join(self.serveur, "depot.git")

    # ── mode réel : le service, son socket, son environnement ──────────────────────────────

    @property
    def socket_service(self) -> str:
        return os.path.join(self.serveur or "", "run", "api.sock")

    def env_service(self) -> Dict[str, str]:
        """Ce que l'image pose pour `coffre-service` — des chemins du MONDE, jamais un défaut."""
        return {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": os.path.join(self.racine, "home-distant"),
                "LANG": "C.UTF-8", "PYTHONPATH": SERVICE + os.pathsep + dependances_service(),
                "PYTHONDONTWRITEBYTECODE": "1",
                "COFFRE_DEPOT": self.depot_serveur, "COFFRE_SOCKET": self.socket_service,
                "COFFRE_CONFIG": os.path.join(self.serveur, "config"),
                "COFFRE_JOURNAL": os.path.join(self.serveur, "journal"), "COFFRE_VERROU_ATTENTE": "20"}

    def admin_service(self, *args: str, entree: Optional[bytes] = None) -> subprocess.CompletedProcess:
        return subprocess.run([PYTHON_SERVICE, "-m", "coffre_service"] + list(args), input=entree, capture_output=True,
                              env=self.env_service(), timeout=300)

    def poser_appareils(self, actifs: Sequence[str]) -> None:
        with open(os.path.join(self.serveur, "config", "appareils.json"), "w") as f:
            json.dump({"appareils": {APPAREIL: {"actif": APPAREIL in actifs}}}, f)

    def poser_appareils_v2(self, capacites: Sequence[str], actif: bool = True) -> None:
        """Un `appareils.json` de FORMAT 2 (API § 7.1), tel que le synchroniseur le dérive : l'appareil du banc
        n'a QUE ces capacités. Mode réel seulement : la doublure du service ne connaît que le format 1."""
        assert MODE_REEL, "le format 2 est lu par le vrai service et le vrai portier, pas par la doublure"
        with open(os.path.join(self.serveur, "config", "appareils.json"), "w") as f:
            json.dump({"format": 2, "genere_par": "synchroniseur", "registre": "0" * 64,
                       "appareils": {APPAREIL: {"actif": actif, "capacites": sorted(set(capacites))}}}, f)

    def sante(self) -> bool:
        """`GET /sante` sur le socket du service (ce que fait `coffre-service sonde`)."""
        reponse = b""
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(5)
                s.connect(self.socket_service)
                s.sendall(b"GET /sante HTTP/1.1\r\nHost: coffre\r\nConnection: close\r\n\r\n")
                while True:
                    morceau = s.recv(4096)
                    if not morceau:
                        break
                    reponse += morceau
        except OSError:
            return False
        return reponse.startswith(b"HTTP/1.1 200") and reponse.endswith(b'{"ok":true}')

    def demarrer_service(self) -> None:
        if not MODE_REEL or self.processus_service is not None:
            return
        journal = open(self.journal_service, "ab")
        self.processus_service = subprocess.Popen(
            [GARDIEN, str(os.getpid()), PYTHON_SERVICE, "-m", "coffre_service", "servir"],
            env=self.env_service(), stdout=journal, stderr=journal, start_new_session=True)
        journal.close()
        _SERVICES_VIVANTS.append(self)
        fin = time.monotonic() + 120
        while not self.sante():
            if self.processus_service.poll() is not None or time.monotonic() > fin:
                self.arreter_service()
                raise RuntimeError("service réel de banc indisponible : %s" % _lire(self.journal_service)[-1500:])
            time.sleep(0.1)

    def arreter_service(self) -> None:
        p, self.processus_service = self.processus_service, None
        if p is None:
            return
        if self in _SERVICES_VIVANTS:
            _SERVICES_VIVANTS.remove(self)
        try:
            p.terminate()  # SIGTERM au gardien ⇒ SIGTERM au service, qui finit proprement
            p.wait(timeout=30)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except OSError:
                pass
            p.wait(timeout=10)

    def fermer(self) -> None:
        self.arreter_service()
        shutil.rmtree(self.racine, ignore_errors=True)
        if self.serveur:
            shutil.rmtree(self.serveur, ignore_errors=True)

    def publier_cles(self, fichiers: Dict[str, bytes]) -> None:
        """Pose des fichiers de clés par l'opération d'ADMINISTRATION — la VRAIE en mode réel
        (`coffre-service ecrire-cles`), la doublure sinon — avec la version actuelle de chacun."""
        d = self.depot_serveur_obj()
        entree = {"fichiers": {c: {"contenu_b64": base64.b64encode(b).decode(), "version_attendue": d.blob(d.tete(), c) or "absent"}
                               for c, b in fichiers.items()}}
        if MODE_REEL:
            r = self.admin_service("ecrire-cles", "--appareil", APPAREIL, entree=json.dumps(entree).encode())
            if r.returncode != 0:
                raise RuntimeError("ecrire-cles refusé : %s" % r.stderr.decode())
        else:
            import service
            with open(self.config_doublure) as f:
                actifs = json.load(f)["appareils_actifs"]
            service.publier_cles(d, json.dumps(entree).encode(), APPAREIL, actifs)

    # ── construction ───────────────────────────────────────────────────────────────────────

    def preparer(self) -> None:
        for d in (self.home, self.tmp, self.bin, self.cles, os.path.join(self.racine, "ssh"),
                  os.path.join(self.racine, "home-distant")):
            os.makedirs(d, exist_ok=True)
        if MODE_REEL:
            self._preparer_serveur_reel()
        else:
            os.makedirs(os.path.dirname(self.depot_serveur), exist_ok=True)
            if not os.path.exists(os.path.join(self.depot_serveur, "HEAD")):
                subprocess.run([GIT, "init", "--quiet", "--bare", "-b", "main", self.depot_serveur], check=True,
                               env={"PATH": "/usr/bin:/bin", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"})
        for chemin in (self.enclave, self.papier):
            if not os.path.exists(chemin):
                prive, public = generer_cle()
                with open(chemin, "w") as f:
                    f.write("# public key: %s\n%s\n" % (public, prive))
                os.chmod(chemin, 0o600)
        self.ecrire_cales()

    def _preparer_serveur_reel(self) -> None:
        """Le dépôt du VRAI `coffre-service initialiser`, sous une racine COURTE (le socket y vit)."""
        if not self.serveur:
            self.serveur = tempfile.mkdtemp(prefix="cofb-", dir="/tmp")
            with open(os.path.join(self.racine, FICHIER_SERVEUR), "w") as f:
                f.write(self.serveur)
            self.depot_serveur = os.path.join(self.serveur, "depot.git")
        if not os.path.exists(os.path.join(self.depot_serveur, "HEAD")):
            r = self.admin_service("initialiser", self.depot_serveur)
            if r.returncode != 0:
                raise RuntimeError("coffre-service initialiser : %s" % r.stderr.decode())
            # SEUL écart avec la production, repris de tests/service/banc_service.py : sur macOS,
            # `core.fsync` devient F_FULLFSYNC (~100 ms par objet). Les bancs éprouvent l'ordre
            # des gestes, pas une coupure de courant.
            subprocess.run([GIT, "--git-dir=" + self.depot_serveur, "config", "--local", "core.fsyncMethod",
                            "writeout-only"], check=True, env={"PATH": "/usr/bin:/bin"})
        for d in ("run", "config", "journal"):
            os.makedirs(os.path.join(self.serveur, d), mode=0o700, exist_ok=True)

    def ecrire_cales(self, actifs: Sequence[str] = (APPAREIL,)) -> None:
        with open(self.config_doublure, "w") as f:
            json.dump({"depot": self.depot_serveur, "appareil": APPAREIL, "appareils_actifs": list(actifs),
                       "journal_argv": self.journal_argv, "scenario": self.scenario_fichier, "git": GIT,
                       "depot_distant": "/coffre/depot.git"}, f)
        ssh = (os.path.join(DOUBLURE, "faux_ssh.py"), self.config_doublure)
        if MODE_REEL:
            self.poser_appareils(actifs)
            with open(self.config_sshd, "w") as f:
                json.dump({"racine_portier": self.serveur, "portier": PORTIER, "appareil": APPAREIL,
                           "journal_argv": self.journal_argv,
                           "home_distant": os.path.join(self.racine, "home-distant")}, f)
            ssh = (os.path.join(DOUBLURE, "faux_sshd.py"), self.config_sshd)
            with open(self.publieur_reel, "w") as f:  # ce que `docker exec -i coffre …` ferait
                f.write("#!/bin/sh\nexec /usr/bin/env -i %s %s -m coffre_service ecrire-cles --appareil %s\n" % (
                    " ".join("'%s=%s'" % kv for kv in sorted(self.env_service().items())), PYTHON_SERVICE, APPAREIL))
            os.chmod(self.publieur_reel, 0o755)
        with open(os.path.join(self.bin, "ssh"), "w") as f:
            f.write("#!/bin/sh\nexec %s '%s' '%s' \"$@\"\n" % ((PYTHON,) + ssh))
        os.chmod(os.path.join(self.bin, "ssh"), 0o755)
        _cale(os.path.join(self.bin, "age"), self.journal_bin, AGE, "age")
        _cale(os.path.join(self.bin, "age-keygen"), self.journal_bin, AGE_KEYGEN, "age-keygen")
        _cale(os.path.join(self.bin, "git"), self.journal_bin, GIT, "git")
        with open(os.path.join(self.bin, "pbcopy"), "w") as f:
            f.write("#!/bin/sh\n{ printf 'pbcopy'; for a in \"$@\"; do printf ' %%s' \"$a\"; done; printf '\\n'; } >> '%s'\n"
                    "cat > '%s'\n" % (self.journal_bin, self.presse_papier))
        os.chmod(os.path.join(self.bin, "pbcopy"), 0o755)

    def public(self, chemin: str) -> str:
        with open(chemin) as f:
            return [l for l in f.read().splitlines() if l.startswith("# public key: ")][0][14:]

    def prive(self, chemin: str) -> str:
        with open(chemin) as f:
            return [l for l in f.read().splitlines() if l.startswith("AGE-SECRET-KEY-1")][0]

    def env(self, **extra: str) -> Dict[str, str]:
        e = {
            "HOME": self.home,
            "TMPDIR": self.tmp + "/",
            "PATH": "/usr/bin:/bin",
            "LANG": "en_US.UTF-8",
            "COFFRE_ETAT": self.etat,
            "COFFRE_SSH": os.path.join(self.bin, "ssh"),
            "COFFRE_SSH_CLE": os.path.join(self.racine, "ssh", "cle-de-banc"),
            "COFFRE_SSH_CONTROLE": CONTROLE_DE_BANC,
            "COFFRE_HOTE": "root@doublure.invalid",
            "COFFRE_PBCOPY": os.path.join(self.bin, "pbcopy"),
            "COFFRE_AGE": os.path.join(self.bin, "age"),
            "COFFRE_AGE_KEYGEN": os.path.join(self.bin, "age-keygen"),
            "COFFRE_GIT": os.path.join(self.bin, "git"),
            "COFFRE_IDENTITE_ENCLAVE": self.enclave,
            "COFFRE_ADMIN_PUBLIER": (self.publieur_reel if MODE_REEL else
                                     "%s %s %s" % (PYTHON, os.path.join(DOUBLURE, "publier_cles.py"), self.config_doublure)),
            "COFFRE_AUTEUR": "alice@banc",
            "COFFRE_NO_CLIP": "1",
            "COFFRE_CHROME_BASE": os.path.join(self.racine, "chrome"),
            "COFFRE_CHROME_CLE_CMD": "/bin/echo cle-chrome-de-banc",
            # Le VRAI Have I Been Pwned n'est JAMAIS appelé par un banc : par défaut on vise un port
            # fermé (connexion refusée ⇒ PanneReseau). Les bancs de `sante-fuites` surchargent cette
            # variable vers LEUR serveur local, jamais le vrai HIBP.
            "COFFRE_HIBP_BASE": "http://127.0.0.1:1",
            # Bornes GÉNÉREUSES par défaut : la machine des bancs peut être très chargée, et un
            # banc dont le verdict dépend de la charge est un tirage. Les bancs de borne posent
            # des bornes courtes face à un faux ssh qui ne répond JAMAIS (le verdict ne dépend
            # alors plus de la charge).
            "COFFRE_BORNE_FETCH": "60",
            "COFFRE_BORNE_FETCH_ECRITURE": "60",
            "COFFRE_BORNE_API": "60",
            "COFFRE_BORNE_LOT": "120",
            "COFFRE_BORNE_AGE": "60",
        }
        e.update(extra)
        # `None` RETIRE la variable (R4 : le banc de l'app lance la CLI SANS les réglages d'administration du monde).
        return {k: v for k, v in e.items() if v is not None}

    # ── appels ─────────────────────────────────────────────────────────────────────────────

    def coffre(self, *args: str, entree: Optional[bytes] = None, borne: float = 600, **env: str) -> Res:
        r = subprocess.run([CLI] + list(args), input=entree if entree is not None else b"",
                           capture_output=True, env=self.env(**env), timeout=borne)
        return Res(r.returncode, r.stdout, r.stderr.decode("utf-8", "replace"))

    def coffre_fds(self, *args: str, fds: Sequence[int] = (), entree: Optional[bytes] = None, borne: float = 600,
                   espion: Optional[str] = None, **env: str) -> Res:
        """`coffre` avec des descripteurs HÉRITÉS (même numéro dans le processus lancé), et, si
        `espion` désigne un journal, derrière l'espion de `processus.lancer` (lanceur_espion.py)."""
        tete = [CLI] if espion is None else [PYTHON, "-I", LANCEUR_ESPION, "--journal", espion]
        r = subprocess.run(tete + list(args), input=entree if entree is not None else b"", capture_output=True,
                           env=self.env(**env), timeout=borne, pass_fds=tuple(fds))
        return Res(r.returncode, r.stdout, r.stderr.decode("utf-8", "replace"))

    def ouvrir_session(self, espion: Optional[str] = None, **env: str):
        """`coffre session ouvrir --vers-fd N` sur un TUBE : (résultat, octets lus sur le tube)."""
        lecture, ecriture = os.pipe()
        try:
            r = self.coffre_fds("session", "ouvrir", "--vers-fd", str(ecriture), fds=(ecriture,), espion=espion, **env)
        finally:
            os.close(ecriture)
        try:
            return r, lire_jusqu_a_la_fin(lecture)
        finally:
            os.close(lecture)

    def par_session(self, materiau: bytes, *args: str, entree: Optional[bytes] = None,
                    espion: Optional[str] = None, **env: str) -> Res:
        """`coffre --cles-perso-fd N <args>` : le matériau écrit sur un tube, bout d'écriture FERMÉ
        (ce que fait Coffre.app), bout de lecture hérité."""
        lecture, ecriture = os.pipe()
        try:
            try:
                os.write(ecriture, materiau)  # ≤ 16 Kio : le tampon d'un tube vide le prend d'un coup
            finally:
                os.close(ecriture)
            return self.coffre_fds("--cles-perso-fd", str(lecture), *args, fds=(lecture,), entree=entree,
                                   espion=espion, **env)
        finally:
            os.close(lecture)

    def epingle(self, chemin: str = "cles/perso.age") -> str:
        with open(os.path.join(self.etat, "epingles.json")) as f:
            return json.load(f)["blobs"][chemin]

    def epingler(self, blobs: Dict[str, str]) -> None:
        """Déplace des épingles de l'appareil (ce que fait une cérémonie de rotation)."""
        chemin = os.path.join(self.etat, "epingles.json")
        with open(chemin) as f:
            d = json.load(f)
        d["blobs"].update(blobs)
        with open(chemin, "w") as f:
            json.dump(d, f, indent=1)

    def tourner_cles_perso(self, nouvelle_cle: bool) -> Dict[str, str]:
        """Rotation de `cles/perso.age` : publiée par l'opération d'administration, épinglée,
        reçue par le clone. `nouvelle_cle=False` : la MÊME clé rechiffrée (nouveau blob, que
        l'enclave déballe encore) ; `True` : une autre clé de coffre perso et ses destinataires.
        Rend les nouvelles épingles."""
        from coffre_cli.gitoutil import empreinte_blob
        clair = self.cles_perso_en_clair()
        fichiers: Dict[str, bytes] = {}
        if nouvelle_cle:
            ancienne = clair["cle_coffre_perso"]
            prive, public = generer_cle()
            clair["cle_coffre_perso"] = prive
            fichiers["perso/.age-recipients"] = (public + "\n").encode()
            site = self._site_age_en_clair(ancienne)
            if site is not None:
                # FORMAT § 12 : `cles/site.age` suit la liste perso comme `secret.age` suit l'infra — le service refuse un lot
                # qui change la liste sans lui (P7b). Même `k_site`, chiffré pour la NOUVELLE liste.
                fichiers["cles/site.age"] = subprocess.run([AGE, "-e", "-r", public], input=site, capture_output=True,
                                                           check=True).stdout
        fichiers["cles/perso.age"] = subprocess.run(
            [AGE, "-e", "-r", self.public(self.enclave), "-r", self.public(self.papier)],
            input=json.dumps(clair).encode(), capture_output=True, check=True).stdout
        self.publier_cles(fichiers)
        blobs = {c: empreinte_blob(b) for c, b in fichiers.items()}
        self.epingler(blobs)
        r = self.coffre("services", COFFRE_INTERVALLE_FETCH="0.001")
        if r.code != 0 or self.blob_serveur("cles/perso.age") != blobs["cles/perso.age"]:
            raise RuntimeError("rotation de banc non reçue : %s" % r.erreur)
        return blobs

    def ajouter(self, service: str, champ: str, valeur: str, force: bool = False,
                qui: Sequence[str] = ("--par-moi",), **env: str) -> Res:
        # `qui` : l'attribution (attribution.py). Par défaut l'utilisateur, prouvé par l'enclave du banc (une
        # identité fichier) ; un test d'agent passe ("--auteur", …, "--motif", …).
        args = ["add", service, champ, "--from-stdin", *qui] + (["--force"] if force else [])
        return self.coffre(*args, entree=valeur.encode("utf-8"), **env)

    def scenario(self, **files: List) -> None:
        if MODE_REEL:
            raise AssertionError("scénario de panne en mode service réel : ce banc doit être sauté (sauter_en_mode_reel)")
        with open(self.scenario_fichier, "w") as f:
            json.dump(files, f)

    def argv_ssh(self) -> str:
        return _lire(self.journal_argv)

    def argv_bin(self) -> str:
        return _lire(self.journal_bin)

    def serveur_git(self, *args: str) -> str:
        r = subprocess.run([GIT, "--git-dir=" + self.depot_serveur] + list(args), capture_output=True,
                           env={"PATH": "/usr/bin:/bin", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"})
        if r.returncode != 0:
            raise RuntimeError(r.stderr.decode())
        return r.stdout.decode()

    def _site_age_en_clair(self, cle_perso: str) -> Optional[bytes]:
        """Le clair de `cles/site.age` (chiffré pour la liste perso : la clé de coffre perso l'ouvre), ou None dans un monde
        d'avant P7b qui n'en a pas. La clé passe par un fichier d'une seconde (age ne lit une identité que dans un fichier)."""
        blob = subprocess.run([GIT, "--git-dir=" + self.depot_serveur, "show", "main:cles/site.age"], capture_output=True)
        if blob.returncode != 0:
            return None
        fd, chemin = tempfile.mkstemp(prefix="cle-perso-", dir=self.tmp)
        try:
            with os.fdopen(fd, "w") as f:
                f.write(cle_perso + "\n")
            return subprocess.run([AGE, "-d", "-i", chemin], input=blob.stdout, capture_output=True, check=True).stdout
        finally:
            os.unlink(chemin)

    def cles_perso_en_clair(self) -> Dict:
        """Ce que `cles/perso.age` contient — lu avec la clé PAPIER, côté banc (pour chercher
        ensuite ces octets sur le disque : ils ne doivent y être nulle part)."""
        blob = subprocess.run([GIT, "--git-dir=" + self.depot_serveur, "show", "main:cles/perso.age"],
                              capture_output=True, check=True).stdout
        r = subprocess.run([AGE, "-d", "-i", self.papier], input=blob, capture_output=True, check=True)
        return json.loads(r.stdout)

    def fichiers_contenant(self, aiguilles: Sequence[bytes], exclure: Sequence[str] = ()) -> List[str]:
        """Les fichiers du monde — et, en mode réel, de la racine du service — qui contiennent une
        des aiguilles (chemins relatifs ; `serveur:` pour ceux du service)."""
        trouves = []
        racines = [(self.racine, "")] + ([(self.serveur, "serveur:")] if self.serveur else [])
        for racine, prefixe in racines:
            for base, _, fichiers in os.walk(racine):
                for f in fichiers:
                    p = os.path.join(base, f)
                    if any(p.startswith(x) for x in exclure):
                        continue
                    try:
                        with open(p, "rb") as h:
                            contenu = h.read()
                    except OSError:
                        continue
                    if any(a in contenu for a in aiguilles if a):
                        trouves.append(prefixe + os.path.relpath(p, racine))
        return trouves

    # ── accès en processus (préparations rapides) ──────────────────────────────────────────

    def contexte(self, **env: str):
        from coffre_cli.config import charger
        from coffre_cli.contexte import Contexte
        return Contexte(charger(self.env(**env)))

    def id_secret(self, service: str, champ: str) -> str:
        ctx = self.contexte()
        return ci.identifiant(ctx.cles_secret().k_id, "secret", ci.canon_secret(service, champ))

    def op_secret(self, service: str, champ: str, valeur: str, magasin: str = "infra",
                  auteur: str = "autre@banc", apres: Optional[str] = None):
        """Une opération PUT valide (scellée, chiffrée pour les destinataires épinglés), posée
        sur l'état ACTUEL du serveur — pour simuler un autre appareil ou préparer vite."""
        from coffre_cli import chaine, entrees
        from coffre_cli.ecriture import construire_put
        ctx = self.contexte()
        ctx.preparer_ecriture()
        id_ = ci.identifiant(ctx.cles_secret().k_id, "secret", ci.canon_secret(service, champ))
        chemin = ci.chemin(magasin, id_)
        actuel = ctx.git.blob(ctx.commit, chemin)
        prec = chaine.precedent_pour_ecriture(ctx.git, ctx.commit, chemin)
        if apres is not None:  # posée APRÈS une version pas encore au serveur (course à deux)
            actuel, prec = apres, apres
        s, c = ci.canon_secret(service, champ).split("|", 1)
        e = entrees.version({"type": "secret", "service": s, "champ": c, "valeur": valeur}, auteur, prec,
                            valeur_saisie=True)
        return construire_put(ctx, magasin, id_, e, ctx.cles_secret(), actuel or "absent")

    def poser_secrets(self, valeurs: Dict) -> None:
        """Plusieurs secrets en UN lot (préparation rapide, par la vraie écriture)."""
        from coffre_cli import chaine, entrees
        from coffre_cli.ecriture import construire_put, envoyer
        ctx = self.contexte()
        ctx.preparer_ecriture()
        fam = ctx.cles_secret()
        ops = []
        for (service, champ), valeur in valeurs.items():
            s, c = ci.canon_secret(service, champ).split("|", 1)
            id_ = ci.identifiant(fam.k_id, "secret", s + "|" + c)
            prec = chaine.precedent_pour_ecriture(ctx.git, ctx.commit, ci.chemin("infra", id_))
            e = entrees.version({"type": "secret", "service": s, "champ": c, "valeur": valeur}, "alice@banc", prec,
                                valeur_saisie=True)
            actuel = ctx.git.blob(ctx.commit, ci.chemin("infra", id_))
            ops.append(construire_put(ctx, "infra", id_, e, fam, actuel or "absent"))
        rep = envoyer(ctx, ops)
        if rep.statut not in (200, 201):
            raise RuntimeError("préparation refusée : %d %s" % (rep.statut, rep.corps))
        ctx.synchroniser(force=True, borne=60)

    def envoyer(self, ops) -> int:
        """Envoie des opérations préparées puis fait recevoir le résultat au clone (fetch forcé)."""
        from coffre_cli.ecriture import envoyer
        ctx = self.contexte()
        rep = envoyer(ctx, list(ops))
        ctx.synchroniser(force=True, borne=60)
        return rep.statut

    def depot_serveur_obj(self):
        import service
        return service.Depot(self.depot_serveur, GIT)

    def commit_serveur(self, changements: Dict, message: str = "coffre/v1 forge") -> str:
        """Commit DIRECT sur le dépôt « serveur », sans passer par le service : ce qu'un serveur
        compromis peut faire."""
        d = self.depot_serveur_obj()
        commit, _ = d.ecrire_commit(changements, message, "attaquant", d.tete())
        return commit

    def blob_serveur(self, chemin: str) -> Optional[str]:
        d = self.depot_serveur_obj()
        return d.blob(d.tete(), chemin)


_MODELE: Optional[Monde] = None


def modele() -> Monde:
    """Un monde après cérémonie (clés tirées, publiées, épinglées, clone fetché), une fois par
    processus ; chaque banc en reçoit une COPIE. En mode réel, la cérémonie passe par le VRAI
    `ecrire-cles` et le VRAI portier (aucun service n'est nécessaire : upload-pack ne l'appelle pas)."""
    global _MODELE
    if _MODELE is None:
        m = Monde(tempfile.mkdtemp(prefix="coffre-modele-"))
        atexit.register(m.fermer)  # AVANT preparer : un `initialiser` en échec ne laisse rien derrière lui
        m.preparer()
        r = m.coffre("cles", "initialiser", "--enclave", m.public(m.enclave), "--papier", m.public(m.papier),
                     "--publier", "--verifier-enclave")
        if r.code != 0:
            raise RuntimeError("cérémonie du modèle en échec : %s" % r.erreur)
        _MODELE = m
    return _MODELE


def nouveau_monde(demarrer: bool = True) -> Monde:
    """Une COPIE du modèle ; en mode réel, avec sa propre racine de service et son service lancé."""
    source = modele()
    racine = tempfile.mkdtemp(prefix="coffre-banc-")
    shutil.rmtree(racine)
    shutil.copytree(source.racine, racine, symlinks=True)
    serveur = None
    if MODE_REEL:
        serveur = tempfile.mkdtemp(prefix="cofb-", dir="/tmp")
        shutil.rmtree(serveur)
        shutil.copytree(source.serveur, serveur, symlinks=True)
        with open(os.path.join(racine, FICHIER_SERVEUR), "w") as f:
            f.write(serveur)
    m = Monde(racine, serveur)
    for journal in (m.journal_argv, m.journal_bin, m.journal_service):
        if os.path.exists(journal):
            os.unlink(journal)
    m.ecrire_cales()
    if demarrer:
        try:
            m.demarrer_service()
        except BaseException:
            # Un setUp qui lève n'appelle jamais tearDown : sans ceci, un service qui ne démarre
            # pas laissait son monde sur le disque (vécu : racine + /tmp/cofb-… restées, 01:15).
            m.fermer()
            raise
    return m


class BancCoffre(unittest.TestCase):
    """Chaque test reçoit `self.m`, un monde neuf (et son service, en mode réel), détruit à la fin."""

    def setUp(self) -> None:
        self.m = nouveau_monde()

    def tearDown(self) -> None:
        self.m.fermer()

    def assertCode(self, r: Res, code: int, msg: str = "") -> None:
        self.assertEqual(r.code, code, "%s — code %d, stderr : %s" % (msg, r.code, r.erreur[-800:]))


def b64(s: str) -> str:
    return base64.b64encode(s.encode()).decode()


def lire_jusqu_a_la_fin(fd: int) -> bytes:
    morceaux = []
    while True:
        m = os.read(fd, 65536)
        if not m:
            return b"".join(morceaux)
        morceaux.append(m)


def materiau(epingle: str, cle: str, k_site: str, **autres) -> bytes:
    """Un matériau de session (SESSION § 1) — clés dans l'ordre du contrat, puis `autres`."""
    d = {"format": 1, "epingle": epingle, "cle_coffre_perso": cle, "k_site": k_site}
    d.update(autres)
    return (json.dumps(d, separators=(",", ":")) + "\n").encode()

