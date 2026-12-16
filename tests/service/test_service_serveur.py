"""Le VRAI serveur : `coffre-service servir` (uvicorn, 1 worker) sur un socket Unix — droits du
socket, réponses par curl --unix-socket (le chemin même du portier), arrêt propre, et refus de
démarrer sur un état faux (un service qui démarre sur un dépôt faux a l'air sain sans marcher)."""
from __future__ import annotations

import json
import os
import signal
import stat
import subprocess
import sys
import time

import pytest

from banc_service import corps_put, environnement, ident


def demarrer(coffre, dossier_socket, **surcharges):
    env = environnement(coffre)
    env["COFFRE_SOCKET"] = str(dossier_socket / "api.sock")
    env.update(surcharges)
    return subprocess.Popen([sys.executable, "-m", "coffre_service", "servir"], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE), env


def attendre_la_sonde(env, p, delai=60):
    fin = time.time() + delai
    while time.time() < fin:
        if p.poll() is not None:
            raise AssertionError("le serveur s'est arrêté : %s" % p.stderr.read().decode()[-800:])
        r = subprocess.run([sys.executable, "-m", "coffre_service", "sonde"], env=env, capture_output=True)
        if r.returncode == 0:
            return
        time.sleep(0.2)
    raise AssertionError("sonde jamais verte en %d s" % delai)


def curl(socket, methode, route, corps=None, appareil="mac-mini"):
    args = ["curl", "-sS", "--unix-socket", str(socket), "-X", methode, "-o", "-", "-w", "\n%{http_code}",
            "http://coffre" + route]
    if appareil:
        args += ["-H", "X-Coffre-Appareil: " + appareil]
    if corps is not None:
        args += ["-H", "Content-Type: application/json", "--data-binary", "@-"]
    r = subprocess.run(args, input=json.dumps(corps).encode() if corps is not None else None,
                       capture_output=True, timeout=60)
    assert r.returncode == 0, r.stderr.decode()
    texte, _, code = r.stdout.decode().rpartition("\n")
    return int(code), json.loads(texte)


@pytest.fixture
def serveur(coffre, dossier_court):
    p, env = demarrer(coffre, dossier_court)
    try:
        attendre_la_sonde(env, p)
        yield p, dossier_court / "api.sock"
    finally:
        if p.poll() is None:
            p.send_signal(signal.SIGTERM)
            try:
                p.wait(timeout=30)
            except subprocess.TimeoutExpired:
                p.kill()


def test_socket_0600_dans_un_dossier_0700(serveur, dossier_court):
    _, sock = serveur
    assert stat.S_ISSOCK(os.stat(sock).st_mode)
    assert oct(os.stat(sock).st_mode & 0o777) == "0o600", "uvicorn --uds le poserait en 0666"
    assert oct(os.stat(dossier_court).st_mode & 0o777) == "0o700"
    assert os.stat(sock).st_uid == os.geteuid()


def test_routes_par_le_socket(serveur, coffre):
    _, sock = serveur
    assert curl(sock, "GET", "/sante", appareil=None) == (200, {"ok": True})
    assert curl(sock, "GET", "/v1/etat", appareil=None) == (403, {"erreur": "appareil_refuse"})
    code, corps = curl(sock, "PUT", "/v1/entrees/infra/%s" % ident(1), corps_put(coffre, "infra"))
    assert code == 201 and corps["commit"] == coffre.tete()
    assert curl(sock, "GET", "/v1/etat")[1]["compte"]["infra"] == 1


def test_arret_propre_sur_sigterm(serveur):
    """`docker stop` envoie SIGTERM (relayé par l'init) : uvicorn finit les requêtes en cours puis
    REPREND le signal (depuis 0.29, il le relève après l'arrêt propre) — d'où -15. Le socket peut
    rester : il est remplacé au démarrage suivant (banc suivant), et un socket mort rend au portier
    le même « injoignable » qu'un socket absent."""
    p, sock = serveur
    p.send_signal(signal.SIGTERM)
    assert p.wait(timeout=30) in (0, -signal.SIGTERM)
    assert b"Finished server process" in p.stderr.read()


def test_socket_perime_remplace(coffre, dossier_court):
    import socket as s
    vieux = s.socket(s.AF_UNIX, s.SOCK_STREAM)
    vieux.bind(str(dossier_court / "api.sock"))
    vieux.close()
    p, env = demarrer(coffre, dossier_court)
    try:
        attendre_la_sonde(env, p)
    finally:
        p.send_signal(signal.SIGTERM)
        p.wait(timeout=30)


@pytest.mark.parametrize("abimer, motif", [
    (lambda c, d, env: env.pop("COFFRE_JOURNAL"), b"COFFRE_JOURNAL"),
    (lambda c, d, env: env.update(COFFRE_DEPOT=str(c.racine / "absent.git")), b"introuvable"),
    (lambda c, d, env: (c.chemins.config / "appareils.json").write_text("{"), b"appareils.json"),
    (lambda c, d, env: (d / "api.sock").write_text("pas un socket"), b"pas un socket"),
    (lambda c, d, env: env.update(COFFRE_DEPOT="relatif/depot.git"), b"absolu"),
])
def test_refus_de_demarrer_sur_un_etat_faux(coffre, dossier_court, abimer, motif):
    env = environnement(coffre)
    env["COFFRE_SOCKET"] = str(dossier_court / "api.sock")
    abimer(coffre, dossier_court, env)
    r = subprocess.run([sys.executable, "-m", "coffre_service", "servir"], env=env, capture_output=True, timeout=60)
    assert r.returncode in (1, 2), r.stderr.decode()
    assert motif in r.stderr, r.stderr.decode()


def test_sonde_rouge_sans_serveur(coffre, dossier_court):
    env = environnement(coffre)
    env["COFFRE_SOCKET"] = str(dossier_court / "api.sock")
    assert subprocess.run([sys.executable, "-m", "coffre_service", "sonde"], env=env).returncode == 1
