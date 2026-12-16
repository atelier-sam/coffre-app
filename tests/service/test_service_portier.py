"""Le portier (API § 1) : la seule porte du Mac. Joué par le VRAI bash, contre le VRAI service sur
son socket, et contre un VRAI client git passé par une doublure de ssh.

Contrôle positif d'abord, dans chaque famille : une commande ADMISE passe — sinon « tout rend 77 »
serait vert sur tous les refus. Puis les refus (77, rien sur stdout), le relais (une ligne JSON),
l'en-tête d'appareil imposé, la borne de l'entrée standard, et les deux pannes du relais (75 : rien
n'est parti ; 76 : la réponse s'est perdue après l'envoi).
"""
from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from banc_service import RACINE, corps_put, creer_coffre, entree_pour, environnement, ident, sha1_blob
from coffre_service.git import GIT, Git

PORTIER = RACINE / "deploy" / "portier"
ID1 = ident(1)


def portier(racine, appareil, commande, entree=b"", args=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("COFFRE_", "SSH_"))}
    env["COFFRE_PORTIER_RACINE"] = str(racine)
    if commande is not None:
        env["SSH_ORIGINAL_COMMAND"] = commande
    return subprocess.run(["/bin/bash", str(PORTIER), *(args if args is not None else [appareil])], input=entree,
                          capture_output=True, env=env, timeout=120)


@pytest.fixture
def coffre_servi(dossier_court):
    """Un coffre de banc à chemin COURT (le socket y vit), et son VRAI serveur."""
    c = creer_coffre(dossier_court / "coffre")
    c.poser_appareils({"mac-mini": {"actif": True}, "iphone": {"actif": True}, "ancien-mac": {"actif": False}})
    env = environnement(c)
    p = subprocess.Popen([sys.executable, "-m", "coffre_service", "servir"], env=env,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    fin = time.time() + 60
    while subprocess.run([sys.executable, "-m", "coffre_service", "sonde"], env=env).returncode != 0:
        assert p.poll() is None and time.time() < fin, "serveur de banc indisponible"
        time.sleep(0.2)
    yield c
    p.send_signal(signal.SIGTERM)
    try:
        p.wait(timeout=30)
    except subprocess.TimeoutExpired:
        p.kill()


def une_ligne_json(r):
    lignes = r.stdout.decode().split("\n")
    assert len(lignes) == 2 and lignes[1] == "", "UNE ligne sur stdout : %r" % r.stdout[:300]
    return json.loads(lignes[0])


# ── le relais ─────────────────────────────────────────────────────────────────────────────────
def test_relais_une_ligne_json(coffre_servi):
    r = portier(coffre_servi.racine, "mac-mini", "api GET /v1/etat")
    assert r.returncode == 0, r.stderr.decode()
    assert une_ligne_json(r) == {"statut": 200, "corps": {"tete": coffre_servi.tete(),
                                                           "compte": {"perso": 0, "infra": 0, "serveur": 0}}}


def test_ecritures_par_le_portier(coffre_servi):
    c = coffre_servi
    f = entree_pour("infra")
    r = portier(c.racine, "mac-mini", "api PUT /v1/entrees/infra/%s" % ID1, json.dumps(corps_put(c, "infra", f)).encode())
    assert une_ligne_json(r) == {"statut": 201, "corps": {"version": sha1_blob(f), "commit": c.tete()}}
    r = portier(c.racine, "mac-mini", "api PUT /v1/entrees/infra/%s" % ID1, json.dumps(corps_put(c, "infra")).encode())
    assert r.returncode == 0 and une_ligne_json(r)["statut"] == 409, "un refus du service est un relais ABOUTI : 0"
    r = portier(c.racine, "mac-mini", "api DELETE /v1/entrees/infra/%s" % ID1,
                json.dumps({"version_attendue": sha1_blob(f)}).encode())
    assert une_ligne_json(r) == {"statut": 200, "corps": {"commit": c.tete()}}
    ops = [{"op": "put", "magasin": "perso", "id": ident(n), **corps_put(c, "perso")} for n in (2, 3)]
    r = portier(c.racine, "mac-mini", "api POST /v1/lots", json.dumps({"operations": ops}).encode())
    assert une_ligne_json(r)["statut"] == 200
    r = portier(c.racine, "mac-mini", "api GET /v1/journal?depuis=2000-01-01T00:00:00Z")
    assert une_ligne_json(r)["statut"] == 200 and len(une_ligne_json(r)["corps"]["evenements"]) >= 5


def test_l_appareil_est_celui_du_portier(coffre_servi):
    """Le client ne choisit pas son appareil : c'est l'argument posé par authorized_keys."""
    c = coffre_servi
    r = portier(c.racine, "iphone", "api PUT /v1/entrees/infra/%s" % ID1, json.dumps(corps_put(c, "infra")).encode())
    assert une_ligne_json(r)["statut"] == 201
    assert c.log("-1", "--format=%an") == "iphone\n"
    # un « en-tête » glissé dans le corps n'est qu'une clé inconnue : refusée par le service
    corps = {**corps_put(c, "infra"), "X-Coffre-Appareil": "mac-mini"}
    r = portier(c.racine, "iphone", "api PUT /v1/entrees/infra/%s" % ident(2), json.dumps(corps).encode())
    assert une_ligne_json(r) == {"statut": 400, "corps": {"erreur": "requete_invalide"}}
    r = portier(c.racine, "ancien-mac", "api GET /v1/etat")
    assert r.returncode == 0 and une_ligne_json(r) == {"statut": 403, "corps": {"erreur": "appareil_refuse"}}


def test_entree_standard_bornee_a_16_mio(coffre_servi):
    c = coffre_servi
    gros = b'{"operations": [' + b" " * (16 * 1024 * 1024) + b"]}"
    r = portier(c.racine, "mac-mini", "api POST /v1/lots", gros)
    assert r.returncode == 0
    assert une_ligne_json(r) == {"statut": 400, "corps": {"erreur": "lot_invalide", "detail": "trop_grand"}}
    r = portier(c.racine, "mac-mini", "api GET /v1/etat", b"n'importe quoi" * 1000)
    assert une_ligne_json(r)["statut"] == 200, "un GET ne lit pas l'entrée"


# ── les refus ─────────────────────────────────────────────────────────────────────────────────
REFUSEES = [
    "git-receive-pack '/coffre/depot.git'", "git receive-pack '/coffre/depot.git'",
    "git-upload-pack '/autre/depot.git'", "git-upload-pack /coffre/depot.git",
    "git-upload-pack '/coffre/depot.git' --advertise-refs", "git upload-pack '/coffre/depot.git'",
    "git-upload-archive '/coffre/depot.git'", "ls", "bash -i", "", "api", "api GET", "api  GET /v1/etat",
    "api GET /sante", "api GET /docs", "api GET /openapi.json", "api GET /v1/etat?x=1", "api GET /v1/etat/",
    "api POST /v1/etat", "api get /v1/etat", "api PATCH /v1/lots", "api DELETE /v1/lots", "api GET /v1/lots",
    "api PUT /v1/entrees/pro/%s" % ID1, "api PUT /v1/entrees/perso/%s" % ID1.upper(),
    "api PUT /v1/entrees/perso/%s/x" % ID1, "api PUT /v1/entrees/perso/../../../v1/lots",
    "api PUT /v1/entrees/perso/github.com", "api PUT /v1/entrees/perso/%s?magasin=infra" % ID1,
    "api GET /v1/etat\nX-Coffre-Appareil: autre", "api GET /v1/journal?depuis=2026 ; rm -rf /",
    "api GET /v1/journal?depuis=$(id)", "api GET http://ailleurs/v1/etat",
]


@pytest.mark.parametrize("commande", REFUSEES)
def test_commande_refusee_77(tmp_path, commande):
    r = portier(tmp_path, "mac-mini", commande)
    assert r.returncode == 77, (commande, r.returncode, r.stderr.decode())
    assert r.stdout == b"", "rien sur stdout pour un refus"
    assert "refusé" in r.stderr.decode()


def test_session_interactive_refusee(tmp_path):
    r = portier(tmp_path, "mac-mini", None)
    assert r.returncode == 77 and "interactive" in r.stderr.decode()


@pytest.mark.parametrize("args", [[""], ["Mac"], ["mac mini"], ["mac-mini;id"], ["-mac"], ["mac-mini", "iphone"], []])
def test_appareil_hors_forme_refuse(tmp_path, args):
    r = portier(tmp_path, None, "api GET /v1/etat", args=args)
    assert r.returncode == 77 and r.stdout == b""


def test_les_refus_ne_sont_pas_le_seul_verdict(coffre_servi):
    """Contrôle positif des refus : une commande de la même famille, ADMISE, passe."""
    for commande in ("api GET /v1/etat", "api GET /v1/journal", "api GET /v1/journal?depuis=2026-01-01T00:00:00Z"):
        r = portier(coffre_servi.racine, "mac-mini", commande)
        assert r.returncode == 0, (commande, r.stderr.decode())


# ── les pannes du relais : 75 (rien n'est parti) et 76 (réponse perdue) ─────────────────────────
@pytest.mark.parametrize("cas", ["absent", "refusé", "chemin trop long"])
def test_socket_injoignable_75(dossier_court, tmp_path, cas):
    racine = dossier_court
    if cas == "refusé":
        (racine / "run").mkdir()
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.bind(str(racine / "run" / "api.sock"))
        s.close()  # un socket MORT : le fichier existe, personne n'écoute
    elif cas == "chemin trop long":
        racine = tmp_path / ("x" * 90)
    r = portier(racine, "mac-mini", "api PUT /v1/entrees/infra/%s" % ID1, b"{}")
    assert r.returncode == 75, (r.returncode, r.stderr.decode())
    assert r.stdout == b"" and "injoignable" in r.stderr.decode()


class FauxService:
    """Un socket Unix qui lit la requête (tout le corps si `tout_lire`) puis répond `reponse`
    (ou ferme sans rien dire)."""

    def __init__(self, chemin: Path, reponse, tout_lire=False):
        self.s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.s.bind(str(chemin))
        self.s.listen(4)
        self.reponse = reponse
        self.tout_lire = tout_lire
        self.recu = b""
        threading.Thread(target=self._servir, daemon=True).start()

    def _servir(self):
        conn, _ = self.s.accept()
        conn.settimeout(20)
        try:
            while b"\r\n\r\n" not in self.recu:
                self.recu += conn.recv(65536)
            if self.tout_lire:
                entetes, _, corps = self.recu.partition(b"\r\n\r\n")
                longueur = int(next(l.split(b":")[1] for l in entetes.split(b"\r\n")
                                    if l.lower().startswith(b"content-length:")))
                while len(self.recu) - len(entetes) - 4 < longueur:
                    self.recu += conn.recv(1 << 20)
            if self.reponse is not None:
                conn.sendall(self.reponse)
        finally:
            conn.close()

    @property
    def corps(self):
        return self.recu.partition(b"\r\n\r\n")[2]


def test_le_portier_ne_relaie_jamais_plus_de_16_mio_plus_un(dossier_court):
    """La borne est celle du PORTIER (le service a la sienne) : ce qui atteint le socket ne
    dépasse jamais 16 Mio + 1 octet, quelle que soit l'entrée."""
    (dossier_court / "run").mkdir()
    faux = FauxService(dossier_court / "run" / "api.sock",
                       b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\n{}", tout_lire=True)
    r = portier(dossier_court, "mac-mini", "api POST /v1/lots", b"x" * (20 * 1024 * 1024))
    assert r.returncode == 0, r.stderr.decode()
    assert len(faux.corps) == 16 * 1024 * 1024 + 1, len(faux.corps)


def test_reponse_perdue_apres_envoi_76(dossier_court):
    (dossier_court / "run").mkdir()
    faux = FauxService(dossier_court / "run" / "api.sock", None)
    r = portier(dossier_court, "mac-mini", "api GET /v1/etat")
    assert r.returncode == 76, (r.returncode, r.stderr.decode())
    assert r.stdout == b"" and "relire" in r.stderr.decode()
    assert b"GET /v1/etat" in faux.recu, "contrôle positif : la requête était bien PARTIE"


def test_corps_non_json_rend_corps_null(dossier_court):
    (dossier_court / "run").mkdir()
    FauxService(dossier_court / "run" / "api.sock",
                b"HTTP/1.1 500 Internal Server Error\r\nContent-Length: 21\r\nConnection: close\r\n\r\nInternal Server Error")
    r = portier(dossier_court, "mac-mini", "api GET /v1/etat")
    assert r.returncode == 0
    assert une_ligne_json(r) == {"statut": 500, "corps": None}


def test_l_en_tete_part_du_portier(dossier_court):
    (dossier_court / "run").mkdir()
    faux = FauxService(dossier_court / "run" / "api.sock",
                       b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\n{}")
    r = portier(dossier_court, "iphone", "api GET /v1/etat")
    assert une_ligne_json(r) == {"statut": 200, "corps": {}}
    entetes = [l for l in faux.recu.split(b"\r\n") if l.lower().startswith(b"x-coffre-appareil")]
    assert entetes == [b"X-Coffre-Appareil: iphone"], entetes


# ── git : un vrai client, par une doublure de ssh ─────────────────────────────────────────────
@pytest.fixture
def faux_ssh(tmp_path):
    """GIT_SSH_COMMAND : `faux-ssh [options] <hôte> <commande>` → le portier, comme sshd le ferait
    avec `command=` (la commande demandée devient SSH_ORIGINAL_COMMAND)."""
    s = tmp_path / "faux-ssh"
    s.write_text('#!/bin/bash\nfor dernier; do :; done\nexport SSH_ORIGINAL_COMMAND="$dernier"\n'
                 'exec /bin/bash %s mac-mini\n' % PORTIER)
    s.chmod(0o755)
    return s


def git_client(faux_ssh, racine, *args, cwd=None):
    env = {"PATH": "/usr/bin:/bin", "HOME": str(racine), "GIT_SSH_COMMAND": str(faux_ssh),
           "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null", "COFFRE_PORTIER_RACINE": str(racine),
           "GIT_AUTHOR_NAME": "x", "GIT_AUTHOR_EMAIL": "x@x", "GIT_COMMITTER_NAME": "x", "GIT_COMMITTER_EMAIL": "x@x"}
    return subprocess.run([GIT, *args], capture_output=True, env=env, cwd=cwd, timeout=120)


def test_git_clone_fetch_par_le_portier_et_push_refuse(coffre, tmp_path, faux_ssh):
    clone = tmp_path / "clone.git"
    r = git_client(faux_ssh, coffre.racine, "clone", "--bare", "--quiet", "root@serveur:/coffre/depot.git", str(clone))
    assert r.returncode == 0, r.stderr.decode()
    assert Git(clone).texte(["rev-parse", "refs/heads/main"]) == coffre.tete()
    # le fetch d'API § 3 : sans « + »
    r = git_client(faux_ssh, coffre.racine, "--git-dir", str(clone), "fetch", "--quiet",
                   "root@serveur:/coffre/depot.git", "refs/heads/main:refs/remotes/coffre/main")
    assert r.returncode == 0, r.stderr.decode()
    # un push passe par git-receive-pack : refusé, la branche du coffre n'a pas bougé
    avant = coffre.tete()
    arbre = Git(clone).texte(["rev-parse", "refs/heads/main^{tree}"])
    commit = subprocess.run([GIT, "--git-dir", str(clone), "commit-tree", arbre,
                             "-p", avant, "-m", "intrus"], capture_output=True, text=True,
                            env={"PATH": "/usr/bin:/bin", "GIT_AUTHOR_NAME": "x", "GIT_AUTHOR_EMAIL": "x@x",
                                 "GIT_COMMITTER_NAME": "x", "GIT_COMMITTER_EMAIL": "x@x"}).stdout.strip()
    r = git_client(faux_ssh, coffre.racine, "--git-dir", str(clone), "push", "root@serveur:/coffre/depot.git",
                   "%s:refs/heads/main" % commit)
    assert r.returncode != 0
    assert "receive-pack" in r.stderr.decode()
    assert coffre.tete() == avant


def faux_ssh_de(tmp_path, appareil):
    s = tmp_path / ("faux-ssh-" + appareil)
    s.write_text('#!/bin/bash\nfor dernier; do :; done\nexport SSH_ORIGINAL_COMMAND="$dernier"\n'
                 'exec /bin/bash %s %s\n' % (PORTIER, appareil))
    s.chmod(0o755)
    return s


@pytest.mark.parametrize("appareil", ["ancien-mac", "inconnu"])
def test_un_appareil_retire_ou_inconnu_ne_lit_plus_le_depot(coffre, tmp_path, appareil):
    """upload-pack ne passe pas par le service : c'est le portier qui retire la lecture d'un
    appareil « actif »: false (ancien-mac) ou absent de appareils.json (revue Codex du 28/09).
    Contrôle positif : mac-mini, actif, clone (test_git_clone_fetch_par_le_portier…)."""
    r = git_client(faux_ssh_de(tmp_path, appareil), coffre.racine, "clone", "--bare", "--quiet",
                   "root@serveur:/coffre/depot.git", str(tmp_path / "x.git"))
    assert r.returncode != 0
    assert "inactif, inconnu ou sans capacité lire:* : lecture du dépôt refusée" in r.stderr.decode()
    assert not (tmp_path / "x.git" / "refs" / "heads" / "main").exists()


@pytest.mark.parametrize("contenu", ["{", '{"appareils": {"mac-mini": {"actif": "true"}}}', '{"appareils": []}', ""])
def test_appareils_illisible_ou_faux_refuse_la_lecture(coffre, tmp_path, contenu):
    (coffre.racine / "config" / "appareils.json").write_text(contenu)
    r = portier(coffre.racine, "mac-mini", "git-upload-pack '/coffre/depot.git'")
    assert r.returncode == 77 and r.stdout == b"", r.stderr.decode()
    assert "inactif, inconnu ou sans capacité lire:*" in r.stderr.decode()


# ── Format 2 (API § 7.1) : la lecture du dépôt est la capacité `lire:*` ────────────────────────────────
UPLOAD = "git-upload-pack '/coffre/depot.git'"


def _sert_le_depot(r) -> bool:
    """Le portier a lancé upload-pack : l'annonce des références (octet NUL, capacités) est sur stdout.
    Le code de sortie ne dit rien ici : sans client au bout de l'entrée, upload-pack se ferme en erreur
    après l'annonce (« the remote end hung up »). Un refus du portier, lui, n'écrit RIEN sur stdout."""
    return r.returncode != 77 and b"refs/heads/main" in r.stdout


def _config_brute(coffre, objet) -> None:
    (coffre.racine / "config" / "appareils.json").write_text(json.dumps(objet))


def test_format_2_un_appareil_avec_une_capacite_lire_lit_le_depot(coffre):
    """Contrôle positif du format 2 : sans lui, « tout refus » serait vert sur les cas qui suivent."""
    coffre.poser_appareils_v2({"mac-mini": {"actif": True, "capacites": ["lire:infra"]}})
    assert _sert_le_depot(portier(coffre.racine, "mac-mini", UPLOAD))


@pytest.mark.parametrize("capacite", ["lire:infra", "lire:perso", "lire:serveur"])
def test_format_2_chaque_magasin_en_lecture_suffit(coffre, capacite):
    coffre.poser_appareils_v2({"mac-mini": {"actif": True, "capacites": [capacite]}})
    assert _sert_le_depot(portier(coffre.racine, "mac-mini", UPLOAD))


@pytest.mark.parametrize("fiche", [
    {"actif": True},                                                   # capacité absente = aucune
    {"actif": True, "capacites": []},
    {"actif": True, "capacites": ["ecrire:infra", "journal", "autoriser"]},  # écrire n'est pas lire
    {"actif": True, "capacites": ["lire:tout"]},                       # hors du jeu fermé
    {"actif": True, "capacites": ["lire:*"]},                          # le joker n'existe pas
    {"actif": False, "capacites": ["lire:infra", "lire:perso", "lire:serveur"]},   # retiré
    {"capacites": ["lire:infra"]},                                     # « actif » absent = inactif
    {"actif": "true", "capacites": ["lire:infra"]},                    # pas un booléen
    {"actif": True, "capacites": "lire:infra"},                        # pas une liste
])
def test_format_2_sans_capacite_lire_valide_la_lecture_est_refusee(coffre, fiche):
    coffre.poser_appareils_v2({"mac-mini": fiche})
    r = portier(coffre.racine, "mac-mini", UPLOAD)
    assert r.returncode == 77 and r.stdout == b"", r.stderr.decode()
    assert "sans capacité lire:*" in r.stderr.decode()


def test_format_2_un_fichier_non_derive_par_le_synchroniseur_est_refuse(coffre):
    """Seul le synchroniseur écrit le format 2 : un fichier posé à la main ne vaut pas accord."""
    coffre.poser_appareils_v2({"mac-mini": {"actif": True, "capacites": ["lire:infra"]}}, genere_par="main")
    assert portier(coffre.racine, "mac-mini", UPLOAD).returncode == 77


@pytest.mark.parametrize("objet", [
    {"format": 2, "appareils": {"mac-mini": {"actif": True, "capacites": ["lire:infra"]}}},   # genere_par absent
    {"format": 3, "genere_par": "synchroniseur",
     "appareils": {"mac-mini": {"actif": True, "capacites": ["lire:infra"]}}},                # format inconnu
    {"format": "2", "genere_par": "synchroniseur",
     "appareils": {"mac-mini": {"actif": True, "capacites": ["lire:infra"]}}},                # pas un entier
    {"format": True, "genere_par": "synchroniseur",
     "appareils": {"mac-mini": {"actif": True, "capacites": ["lire:infra"]}}},                # un booléen n'est pas 2
    {"format": 1, "genere_par": "synchroniseur",
     "appareils": {"mac-mini": {"actif": True, "capacites": ["lire:infra"]}}},                # « format » présent mais 1
])
def test_format_2_forme_inconnue_ou_incomplete_refusee(coffre, objet):
    _config_brute(coffre, objet)
    assert portier(coffre.racine, "mac-mini", UPLOAD).returncode == 77


def test_format_1_inchange_un_appareil_actif_a_toutes_les_capacites(coffre):
    """Le fichier d'avant (sans « format ») garde sa règle : actif suffit, même sans « capacites »."""
    coffre.poser_appareils({"mac-mini": {"actif": True}})
    assert _sert_le_depot(portier(coffre.racine, "mac-mini", UPLOAD))


def test_format_2_la_capacite_d_un_autre_appareil_ne_se_transmet_pas(coffre):
    coffre.poser_appareils_v2({"mac-mini": {"actif": True, "capacites": ["lire:infra"]},
                               "portable": {"actif": True, "capacites": []}})
    assert _sert_le_depot(portier(coffre.racine, "mac-mini", UPLOAD))
    assert portier(coffre.racine, "portable", UPLOAD).returncode == 77


def test_la_garde_d_appareil_ne_touche_pas_l_api(coffre_servi):
    """Pour l'API, le service reste le juge (403 relayé, code 0 du portier) : le portier ne double
    pas sa règle, il couvre ce que le service ne voit pas."""
    r = portier(coffre_servi.racine, "ancien-mac", "api GET /v1/etat")
    assert r.returncode == 0 and une_ligne_json(r) == {"statut": 403, "corps": {"erreur": "appareil_refuse"}}


def test_git_clone_d_un_autre_chemin_refuse(coffre, tmp_path, faux_ssh):
    r = git_client(faux_ssh, coffre.racine, "clone", "--bare", "root@serveur:/etc/depot.git", str(tmp_path / "x.git"))
    assert r.returncode != 0 and "chemin de dépôt non admis" in r.stderr.decode()


def test_upload_pack_lance_avec_safe_directory():
    """Le refus « dubious ownership » (dépôt de l'uid 20611, lu par root) ne se reproduit pas sans
    root ; le déployeur l'éprouve sur l'hôte réel. Ici : la ligne exécutée le porte, pour CE dépôt."""
    texte = PORTIER.read_text()
    lignes = [l for l in texte.splitlines() if "upload-pack" in l and "git -c" in l and not l.lstrip().startswith("#")]
    assert lignes == ['    git -c safe.directory="$DEPOT" -c core.hooksPath=/dev/null upload-pack --strict --timeout=120 "$DEPOT"']
