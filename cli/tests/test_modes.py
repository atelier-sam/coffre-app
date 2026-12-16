"""OÙ VIT LE COFFRE (modes.py) et le mode « seul » de bout en bout, sur le VRAI moteur : aucun serveur, aucun ssh, aucune
doublure. L'environnement n'a AUCUNE variable d'hôte, comme un Mac neuf."""
import concurrent.futures
import json
import os
import shutil
import stat
import subprocess
import tempfile
import unittest

from tests.outillage import AGE, AGE_KEYGEN, CLI, GIT  # noqa: I001 : EN PREMIER, pose le chemin de lib/identite

PYTHON = "/usr/bin/python3"
AGENT = ("--auteur", "claude/essai", "--motif", "essai du mode seul")


class MacNeuf(unittest.TestCase):
    def setUp(self):
        self.maison = os.path.realpath(tempfile.mkdtemp(prefix="coffre-seul-"))
        self.addCleanup(shutil.rmtree, self.maison, ignore_errors=True)
        self.etat = os.path.join(self.maison, "etat")
        # Un « ssh » qui dénonce tout appel : en mode seul, rien ne sort de la machine.
        self.appels = os.path.join(self.maison, "ssh-appele")
        faux = os.path.join(self.maison, "ssh")
        with open(faux, "w") as f:
            f.write("#!/bin/sh\necho \"$@\" >> '%s'\nexit 255\n" % self.appels)
        os.chmod(faux, 0o755)
        self.env = {"HOME": self.maison, "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "COFFRE_ETAT": self.etat, "COFFRE_SSH": faux,
                    "COFFRE_SSH_CONTROLE": self.maison, "COFFRE_AGE": AGE, "COFFRE_AGE_KEYGEN": AGE_KEYGEN, "COFFRE_GIT": GIT,
                    "COFFRE_PBCOPY": "/usr/bin/false", "COFFRE_HIBP_BASE": "http://127.0.0.1:1"}

    def coffre(self, *args, entree=b"", code=0):
        r = subprocess.run([PYTHON, "-I", CLI, *args], input=entree, capture_output=True, env=self.env, timeout=180)
        if code is not None:
            self.assertEqual(r.returncode, code, "%s\n%s" % (r.stdout.decode(), r.stderr.decode()))
        return r

    def cle(self, nom):
        chemin = os.path.join(self.maison, nom)
        subprocess.run([AGE_KEYGEN, "-o", chemin], check=True, capture_output=True)
        os.chmod(chemin, 0o600)
        return subprocess.run([AGE_KEYGEN, "-y", chemin], check=True, capture_output=True, text=True).stdout.strip()

    def fonder(self):
        self.coffre("mode", "seul")
        self.coffre("cles", "initialiser", "--enclave", self.cle("enclave"), "--papier", self.cle("papier"), "--publier")

    def serveur_json(self, contenu, mode=0o600):
        os.makedirs(self.etat, mode=0o700, exist_ok=True)
        chemin = os.path.join(self.etat, "serveur.json")
        with open(chemin, "w") as f:
            f.write(contenu if isinstance(contenu, str) else json.dumps(contenu))
        os.chmod(chemin, mode)

    # ── sans configuration ────────────────────────────────────────────────────────────────
    def test_un_mac_neuf_n_appelle_personne(self):
        r = self.coffre("services", code=None)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("aucun coffre configuré", r.stderr.decode())
        self.assertFalse(os.path.exists(self.appels))

    def test_un_fichier_douteux_est_refuse_jamais_devine(self):
        for contenu, droits in (({"format": 1, "mode": "client", "hote": "-oProxyCommand=x"}, 0o600), ({"format": 1, "mode": "seul"}, 0o644),
                                ({"format": 1, "mode": "seul", "hote": "a"}, 0o600), ("[" * 4000, 0o600), ("", 0o600)):
            self.serveur_json(contenu, droits)
            r = self.coffre("services", code=None)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("refusé", r.stderr.decode())
        self.assertFalse(os.path.exists(self.appels))

    def test_client_passe_par_ssh_vers_l_hote_ecrit(self):
        self.coffre("mode", "client", "coffre@serveur.exemple")
        self.assertEqual(json.loads(self.coffre("mode", "--json").stdout), {"mode": "client", "hote": "coffre@serveur.exemple"})
        self.coffre("services", code=None)
        with open(self.appels) as f:
            self.assertIn("coffre@serveur.exemple", f.read())

    # ── seul ──────────────────────────────────────────────────────────────────────────────
    def test_seul_ecrit_lit_change_et_supprime(self):
        self.fonder()
        self.coffre("add", "meteo", "cle_api", "--from-stdin", *AGENT, entree=b"valeur-un")
        self.assertEqual(self.coffre("meteo", "cle_api").stdout.strip(), b"valeur-un")
        self.coffre("add", "meteo", "cle_api", "--force", "--from-stdin", *AGENT, entree=b"valeur-deux")
        self.assertEqual(self.coffre("meteo", "cle_api").stdout.strip(), b"valeur-deux")
        self.assertIn("meteo", self.coffre("services").stdout.decode())
        # Rien de lisible sur le disque, ni dans le dépôt ni dans le journal.
        for racine, _, noms in os.walk(os.path.join(self.etat, "serveur")):
            for nom in noms:
                with open(os.path.join(racine, nom), "rb") as f:
                    self.assertNotIn(b"valeur-deux", f.read())
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(self.etat, "serveur")).st_mode), 0o700)
        self.assertFalse(os.path.exists(self.appels), "le mode seul n'appelle jamais ssh")

    def test_cle_papier_neuve_et_creation_refusee_sur_un_coffre_existant(self):
        d = json.loads(self.coffre("cles", "papier").stdout)
        self.assertRegex(d["cle"], r"\AAGE-SECRET-KEY-1[0-9A-Z]{58}\Z")
        self.assertTrue(d["destinataire"].startswith("age1"))
        self.assertEqual(os.listdir(self.etat) if os.path.isdir(self.etat) else [], [], "rien d'écrit sur le disque")
        self.coffre("cles", "creer", "--papier", "pas-une-cle", code=2)
        self.fonder()
        r = self.coffre("cles", "creer", "--papier", d["destinataire"], code=2)
        self.assertIn("déjà un coffre", r.stderr.decode())

    def test_seul_des_ecritures_simultanees_arrivent_toutes(self):
        self.fonder()
        with concurrent.futures.ThreadPoolExecutor(6) as ex:
            rs = list(ex.map(lambda i: self.coffre("add", "lot", "champ_%d" % i, "--from-stdin", *AGENT, entree=b"v%d" % i, code=None), range(6)))
        self.assertEqual([r.returncode for r in rs], [0] * 6, [r.stderr.decode()[-300:] for r in rs])
        for i in range(6):
            self.assertEqual(self.coffre("lot", "champ_%d" % i).stdout.strip(), b"v%d" % i)

    def test_un_coffre_existant_ne_change_pas_de_mode_en_silence(self):
        self.fonder()
        r = self.coffre("mode", "client", "coffre@serveur.exemple", code=2)
        self.assertIn("a déjà un coffre", r.stderr.decode())
        self.assertEqual(json.loads(self.coffre("mode", "--json").stdout)["mode"], "seul")
        self.coffre("mode", "seul")  # idempotent : le dépôt reste
        self.assertIsNotNone(self.coffre("services"))

    def test_le_portier_local_refuse_ce_que_refuse_celui_du_serveur(self):
        self.fonder()
        portier = os.path.join(os.path.dirname(CLI), "coffre_cli", "portier_local.py")
        for geste in (["api", "POST", "/v1/etat"], ["api", "PUT", "/v1/entrees/infra/../x"], ["api", "GET", "/v1/journal?depuis=a b"],
                      ["git-receive-pack"], []):
            r = subprocess.run([PYTHON, "-I", portier, os.path.join(self.etat, "serveur"), *geste], input=b"", capture_output=True, timeout=60)
            self.assertEqual(r.returncode, 77, geste)
        r = subprocess.run([PYTHON, "-I", portier, os.path.join(self.maison, "absent"), "api", "GET", "/v1/etat"], capture_output=True, timeout=60)
        self.assertEqual(r.returncode, 75)


if __name__ == "__main__":
    unittest.main()
