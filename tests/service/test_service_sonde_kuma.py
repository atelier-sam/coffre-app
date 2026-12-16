"""La sonde de Kuma (deploy/sonde-kuma), jouée par le VRAI bash et le VRAI curl contre une doublure
de docker (outils/faux_docker.py) et un Kuma de banc (faux_kuma.py).

Ce que ces bancs tiennent :
  · la santé du conteneur devient up / down, avec un message qui dit POURQUOI (santé, échecs de
    suite, état du conteneur, révision) ;
  · le jeton n'est dans AUCUN argument de curl (une doublure de curl journalise ses arguments puis
    passe la main au vrai), ni dans aucune sortie — même quand Kuma répète l'URL reçue ;
  · sans jeton lisible, RIEN ne part (78) ; Kuma qui refuse ou dort : 75 ;
  · les réglages qui feraient partir le jeton ailleurs (un « @ », un chemin) sont refusés (64) ;
  · le mode `synchroniseur` pousse l'état de `deploy/synchroniseur --verifier` : up si dormant ou à
    jour, down avec sa ligne d'état pour tout autre code ou s'il se tait (le VRAI synchroniseur joue
    sur un faux hôte ; la sonde ne fait que LIRE — l'hôte est intact après).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from banc_service import RACINE
from banc_synchroniseur import SYNC as SYNCHRONISEUR, Hote, Jeu
from faux_kuma import FauxKuma

SONDE = RACINE / "deploy" / "sonde-kuma"
FAUX_DOCKER = Path(__file__).resolve().parent / "outils" / "faux_docker.py"
JETON = "jetonServiceDeBanc0123456789"
REVISION = "8c1aac1a63fa9f06fc73f0ef4ca947d430cc4d10"


class Banc:
    def __init__(self, tmp: Path):
        self.tmp = tmp
        self.bin = tmp / "bin"
        self.bin.mkdir()
        (self.bin / "docker").write_text('#!/bin/sh\nexec "%s" "%s" "$@"\n' % (sys.executable, FAUX_DOCKER))
        (self.bin / "docker").chmod(0o755)
        vrai_curl = shutil.which("curl")
        assert vrai_curl, "le banc de la sonde exige curl"
        self.argv_curl = tmp / "curl-argv.jsonl"
        # Une doublure de curl qui JOURNALISE ses arguments puis passe la main au vrai (l'entrée
        # standard, qui porte l'URL et le jeton, lui est transmise telle quelle par exec).
        (self.bin / "curl").write_text(
            '#!/bin/bash\n"%s" -c \'import json,sys; print(json.dumps(sys.argv[1:]))\' "$@" >> "%s"\nexec "%s" "$@"\n'
            % (sys.executable, self.argv_curl, vrai_curl))
        (self.bin / "curl").chmod(0o755)
        self.jetons = tmp / "jetons"
        self.jetons.mkdir()
        self.etat = tmp / "etat.json"
        self.journal = tmp / "docker.jsonl"
        self.conteneur()

    def conteneur(self, **c):
        base = {"image": "sha256:" + "0" * 64, "config_image": "coffre:" + REVISION, "revision": REVISION,
                "running": True}
        base.update(c)
        self.etat.write_text(json.dumps({"racine": str(self.tmp), "conteneurs": {"coffre": base} if c.get("present", True) else {},
                                         "images": {}, "scenario": {}}))

    def jeton(self, contenu=JETON + "\n", moniteur="service"):
        f = self.jetons / ("kuma-%s.jeton" % moniteur)
        f.write_text(contenu)
        f.chmod(0o600)

    def sonder(self, *args, kuma="http://127.0.0.1:9", **sup):
        coreutils = os.path.dirname(shutil.which("timeout") or "/usr/bin/timeout")
        assert os.path.exists(os.path.join(coreutils, "timeout")), "le banc de la sonde exige `timeout` (coreutils)"
        env = {k: v for k, v in os.environ.items() if not k.startswith(("COFFRE_", "FAUX_"))}
        env.update({"PATH": "%s:/usr/bin:/bin:/usr/sbin:/sbin:%s" % (self.bin, coreutils),
                    "COFFRE_KUMA": kuma, "COFFRE_KUMA_JETONS": str(self.jetons), "COFFRE_KUMA_DELAI": "5",
                    "FAUX_DOCKER_ETAT": str(self.etat), "FAUX_DOCKER_JOURNAL": str(self.journal)})
        env.update(sup)
        return subprocess.run(["/bin/bash", str(SONDE), *args], capture_output=True, text=True, env=env, timeout=60)

    def arguments_de_curl(self):
        if not self.argv_curl.exists():
            return []
        return [json.loads(l) for l in self.argv_curl.read_text().splitlines()]


@pytest.fixture
def banc(tmp_path):
    return Banc(tmp_path)


@pytest.fixture(scope="module")
def jeu(tmp_path_factory):
    return Jeu(tmp_path_factory.mktemp("cles-sonde-synchroniseur"))


@pytest.fixture
def hote(tmp_path_factory, jeu):
    """Un faux hôte pour le VRAI synchroniseur (hors du dossier du banc de la sonde)."""
    return Hote(tmp_path_factory.mktemp("hote-sonde"), jeu)


def sortie(r):
    return r.stdout + r.stderr


def sans_jeton_nulle_part(banc, r):
    assert JETON not in sortie(r), "le jeton est sorti sur la console"
    appels = banc.arguments_de_curl()
    assert appels, "contrôle positif : curl a bien été appelé (sa doublure a journalisé)"
    assert not any(JETON in a for appel in appels for a in appel), "le jeton est dans les ARGUMENTS de curl : %s" % appels


# ── le service ────────────────────────────────────────────────────────────────────────────────
def test_sain_pousse_up_et_se_tait(banc):
    banc.jeton()
    with FauxKuma([JETON]) as k:
        r = banc.sonder("service", kuma=k.origine)
    assert r.returncode == 0, sortie(r)
    assert k.requetes == [{"methode": "GET", "jeton": JETON,
                           "params": {"status": "up", "msg": "sain · révision %s" % REVISION[:12]}}]
    assert r.stdout == "" and r.stderr == "", "silencieuse quand tout va bien"
    sans_jeton_nulle_part(banc, r)


@pytest.mark.parametrize("etat, attendu", [
    ({"sante": "unhealthy", "echecs": 3}, "en marche, santé « unhealthy » (3 échec(s) de suite) · révision 8c1aac1a63fa"),
    ({"sante": "starting"}, "en marche, santé « starting » (0 échec(s) de suite)"),
    ({"sans_sante": True}, "en marche, santé « aucune »"),
    ({"running": False, "statut": "exited"}, "conteneur « exited » · révision 8c1aac1a63fa"),
    ({"running": False, "statut": "restarting"}, "conteneur « restarting »"),
    ({"present": False}, "conteneur « coffre » introuvable"),
])
def test_tout_ce_qui_n_est_pas_sain_pousse_down(banc, etat, attendu):
    banc.conteneur(**etat)
    banc.jeton()
    with FauxKuma([JETON]) as k:
        r = banc.sonder("service", kuma=k.origine)
    assert r.returncode == 0, sortie(r)
    assert [q["params"]["status"] for q in k.requetes] == ["down"]
    assert k.requetes[0]["params"]["msg"].startswith(attendu), k.requetes[0]["params"]["msg"]
    assert "service down : " + attendu in r.stdout, "le journal du cron dit l'anormal"


def test_docker_qui_ne_repond_plus_est_dit(banc):
    # `exec` : le processus que `timeout` tue est celui qui tient la sortie (un `sleep` enfant
    # garderait le tube ouvert, et la substitution de commande l'attendrait).
    (banc.bin / "docker").write_text("#!/bin/sh\nexec sleep 30\n")
    banc.jeton()
    with FauxKuma([JETON]) as k:
        r = banc.sonder("service", kuma=k.origine, COFFRE_SONDE_DELAI_DOCKER="1")
    assert r.returncode == 0, sortie(r)
    assert k.requetes[0]["params"]["status"] == "down"
    assert k.requetes[0]["params"]["msg"].startswith("docker ne répond pas en 1 s")


# ── le jeton ──────────────────────────────────────────────────────────────────────────────────
def test_sans_jeton_rien_ne_part(banc):
    with FauxKuma([JETON]) as k:
        r = banc.sonder("service", kuma=k.origine)
    assert r.returncode == 78, sortie(r)
    assert k.requetes == [] and banc.arguments_de_curl() == [], "RIEN n'est parti"
    assert "non configuré" in r.stdout


@pytest.mark.parametrize("contenu", ['jeton" avec guillemet', "court", "", "a" * 200, "jeton\\echappe"])
def test_jeton_abime_rien_ne_part(banc, contenu):
    banc.jeton(contenu + "\n")
    with FauxKuma([JETON]) as k:
        r = banc.sonder("service", kuma=k.origine)
    assert r.returncode == 78 and k.requetes == [], sortie(r)
    assert "illisible" in r.stdout


@pytest.mark.parametrize("droits", [0o644, 0o640, 0o604])
def test_jeton_lisible_par_d_autres_refuse(banc, droits):
    banc.jeton()
    (banc.jetons / "kuma-service.jeton").chmod(droits)
    with FauxKuma([JETON]) as k:
        r = banc.sonder("service", kuma=k.origine)
    assert r.returncode == 78 and k.requetes == [], sortie(r)
    assert "lisible par d'autres" in r.stdout


def test_jeton_avec_fin_de_ligne_windows(banc):
    banc.jeton(JETON + "\r\n")
    with FauxKuma([JETON]) as k:
        r = banc.sonder("service", kuma=k.origine)
    assert r.returncode == 0 and [q["jeton"] for q in k.requetes] == [JETON], sortie(r)


def test_kuma_qui_refuse_75_et_masque_ce_qu_il_repete(banc):
    banc.jeton()
    with FauxKuma(["un-autre-jeton-inconnu"], bavard=True) as k:
        r = banc.sonder("service", kuma=k.origine)
    assert r.returncode == 75, sortie(r)
    assert len(k.requetes) == 1 and k.requetes[0]["jeton"] == JETON, "contrôle positif : Kuma a REÇU le jeton"
    assert "HTTP 404" in r.stdout and "/api/push/•••" in r.stdout, "la réponse répétée est MASQUÉE, pas tue"
    sans_jeton_nulle_part(banc, r)


def test_kuma_injoignable_75(banc):
    banc.jeton()
    r = banc.sonder("service")  # port 9 : rien n'y écoute
    assert r.returncode == 75, sortie(r)
    assert "curl 7" in r.stdout
    sans_jeton_nulle_part(banc, r)


# ── la sauvegarde ─────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("code, statut, msg", [
    ("0", "up", "paquet : {\"tete\": null}"),
    ("1", "down", "code 1 · gc refusé"),
    ("75", "down", "code 75 · conteneur absent"),
])
def test_sauvegarde(banc, code, statut, msg):
    banc.jeton(moniteur="sauvegarde")
    texte = msg.split(" · ", 1)[-1]
    with FauxKuma([JETON]) as k:
        r = banc.sonder("sauvegarde", code, texte, kuma=k.origine)
    assert r.returncode == 0, sortie(r)
    assert k.requetes == [{"methode": "GET", "jeton": JETON, "params": {"status": statut, "msg": msg}}]
    assert not banc.journal.exists(), "la sauvegarde n'interroge pas docker : c'est le crochet qui dit l'issue"


# ── le synchroniseur ──────────────────────────────────────────────────────────────────────────
JETON_SYNC = "jetonSynchroniseurDeBanc0123"


def faux_synchroniseur(banc, code, texte="état du faux synchroniseur", avant=""):
    """Un synchroniseur de banc : écrit `texte` puis une seconde ligne, sort avec `code`."""
    f = banc.tmp / "faux-synchroniseur.py"
    f.write_text("%simport sys\nprint(%r)\nprint('seconde ligne : jamais dans le message')\nsys.exit(%d)\n" % (avant, texte, code))
    return {"COFFRE_SYNCHRONISEUR": str(f), "COFFRE_SYNC_PYTHON": sys.executable}


def sonder_sync(banc, sup, **kw):
    banc.jeton(JETON_SYNC + "\n", moniteur="synchroniseur")
    with FauxKuma([JETON_SYNC]) as k:
        r = banc.sonder("synchroniseur", kuma=k.origine, **sup, **kw)
    return r, k


def test_synchroniseur_a_jour_pousse_up_et_se_tait(banc):
    r, k = sonder_sync(banc, faux_synchroniseur(banc, 0, "à jour · 2 appareil(s)"))
    assert r.returncode == 0, sortie(r)
    assert k.requetes == [{"methode": "GET", "jeton": JETON_SYNC, "params": {"status": "up", "msg": "à jour · 2 appareil(s)"}}]
    assert r.stdout == "" and r.stderr == "", "silencieuse quand tout va bien"


@pytest.mark.parametrize("code", [3, 4, 5, 6, 7, 8, 10, 64, 1])
def test_synchroniseur_tout_code_non_nul_pousse_down_avec_la_ligne_d_etat(banc, code):
    r, k = sonder_sync(banc, faux_synchroniseur(banc, code, "dérive · 1 différence"))
    assert r.returncode == 0, sortie(r)
    assert [q["params"]["status"] for q in k.requetes] == ["down"]
    assert k.requetes[0]["params"]["msg"] == "code %d · dérive · 1 différence" % code, "la 2e ligne n'est pas envoyée"
    assert "synchroniseur down : code %d" % code in r.stdout, "le journal du cron dit l'anormal"


def test_synchroniseur_sans_aucune_sortie_est_dit(banc):
    f = banc.tmp / "muet.py"
    f.write_text("import sys\nsys.exit(5)\n")
    r, k = sonder_sync(banc, {"COFFRE_SYNCHRONISEUR": str(f), "COFFRE_SYNC_PYTHON": sys.executable})
    assert k.requetes[0]["params"] == {"status": "down", "msg": "code 5 · aucune sortie"}, sortie(r)


def test_synchroniseur_qui_ne_repond_plus_est_dit(banc):
    sup = faux_synchroniseur(banc, 0, avant="import time\ntime.sleep(30)\n")
    r, k = sonder_sync(banc, sup, COFFRE_SYNC_DELAI="1")
    assert r.returncode == 0, sortie(r)
    assert k.requetes[0]["params"] == {"status": "down", "msg": "le synchroniseur ne répond pas en 1 s"}


def test_synchroniseur_introuvable_est_dit_down(banc):
    r, k = sonder_sync(banc, {"COFFRE_SYNCHRONISEUR": str(banc.tmp / "absent"), "COFFRE_SYNC_PYTHON": sys.executable})
    assert r.returncode == 0, sortie(r)
    assert k.requetes[0]["params"]["status"] == "down" and "introuvable" in k.requetes[0]["params"]["msg"]


def test_synchroniseur_sans_jeton_rien_ne_part(banc):
    with FauxKuma([JETON_SYNC]) as k:
        r = banc.sonder("synchroniseur", kuma=k.origine, **faux_synchroniseur(banc, 0))
    assert r.returncode == 78, sortie(r)
    assert k.requetes == [] and banc.arguments_de_curl() == [], "RIEN n'est parti"
    assert "kuma-synchroniseur.jeton" in r.stdout and "non configuré" in r.stdout


def test_synchroniseur_jeton_dans_aucun_argument_ni_aucune_sortie(banc):
    banc.jeton(JETON_SYNC + "\n", moniteur="synchroniseur")
    with FauxKuma(["un-autre-jeton-inconnu"], bavard=True) as k:
        r = banc.sonder("synchroniseur", kuma=k.origine, **faux_synchroniseur(banc, 0))
    assert r.returncode == 75, sortie(r)
    assert JETON_SYNC not in sortie(r)
    appels = banc.arguments_de_curl()
    assert appels and not any(JETON_SYNC in a for appel in appels for a in appel)


def test_synchroniseur_vrai_script_dormant_pousse_up(banc, hote):
    r, k = sonder_sync(banc, vrai_synchroniseur(hote))
    assert r.returncode == 0, sortie(r)
    assert k.requetes[0]["params"] == {"status": "up", "msg": "dormant · aucun registre"}


def test_synchroniseur_vrai_script_migration_en_attente_puis_a_jour(banc, hote):
    hote.poser_cles(hote.cles_avant_migration())
    hote.poser_appareils(b'{"appareils":{"mac-mini":{"actif":true},"portable":{"actif":true}}}')
    hote.etat_standard()
    sup = vrai_synchroniseur(hote)
    avant = hote.photo()
    r, k = sonder_sync(banc, sup)
    assert k.requetes[0]["params"]["status"] == "down", sortie(r)
    assert k.requetes[0]["params"]["msg"].startswith("code 8 · migration en attente"), k.requetes[0]["params"]
    assert hote.photo() == avant, "la sonde ne fait que LIRE : l'hôte est intact, à l'octet et à la date"
    assert hote.lancer("--migrer").returncode == 0
    r, k = sonder_sync(banc, sup)
    assert k.requetes[0]["params"]["status"] == "up" and k.requetes[0]["params"]["msg"].startswith("à jour"), sortie(r)


def vrai_synchroniseur(hote):
    """Le VRAI deploy/synchroniseur, sur le faux hôte : ses réglages de banc, rien d'autre."""
    sup = {k: v for k, v in hote.env().items() if k.startswith("COFFRE_SYNC_")}
    sup.update({"COFFRE_SYNCHRONISEUR": str(SYNCHRONISEUR), "COFFRE_SYNC_PYTHON": sys.executable})
    return sup


# ── l'usage et les réglages ───────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("args, sup", [
    ((), {}),
    (("inconnu",), {}),
    (("synchroniseur", "de-trop"), {}),
    (("synchroniseur",), {"COFFRE_SYNC_DELAI": "0"}),
    (("synchroniseur",), {"COFFRE_SYNC_DELAI": "soixante"}),
    (("service", "de-trop"), {}),
    (("sauvegarde", "x", "message"), {}),
    (("sauvegarde", "0"), {}),
    (("service",), {"COFFRE_KUMA": "http://evil.example@127.0.0.1:3001"}),
    (("service",), {"COFFRE_KUMA": "http://127.0.0.1:3001/api/push/autre"}),
    (("service",), {"COFFRE_KUMA": "file:///etc/passwd"}),
    (("service",), {"COFFRE_KUMA_DELAI": "0"}),
    (("service",), {"COFFRE_SONDE_DELAI_DOCKER": "vingt"}),
])
def test_usage_et_reglages_refuses_64(banc, args, sup):
    sup = dict(sup)
    banc.jeton()
    with FauxKuma([JETON]) as k:
        r = banc.sonder(*args, **{"kuma": sup.pop("COFFRE_KUMA", k.origine)}, **sup)
    assert r.returncode == 64, sortie(r)
    assert k.requetes == [] and banc.arguments_de_curl() == []


def test_bash_accepte_la_syntaxe():
    assert subprocess.run(["/bin/bash", "-n", str(SONDE)]).returncode == 0
