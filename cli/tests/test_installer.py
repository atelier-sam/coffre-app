"""Installateur (R10) : commit PUBLIÉ seulement, paquet complet avec manifeste, lien atomique.

Joué dans un HOME JETABLE (jamais le vrai ~/.local/bin), avec une source « publiée » fabriquée
depuis les fichiers de l'arbre courant (pas depuis son `.git` : le banc marche aussi dans un
instantané `git archive`). L'installateur n'a AUCUN réglage de source : les bancs le chargent par
tests/lanceur_installer.py, qui remplace la source publiée dans SON chargement du fichier et n'est
jamais installé. Le vrai installateur, lancé seul, refuse toute option de source (banc ci-dessous).
"""
import ast
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest

from tests.outillage import GIT, RACINE_DEPOT

INSTALLER = os.path.join(RACINE_DEPOT, "cli", "installer")
LANCEUR = os.path.join(RACINE_DEPOT, "cli", "tests", "lanceur_installer.py")
ENV_GIT = {"PATH": "/usr/bin:/bin", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_AUTHOR_NAME": "banc", "GIT_AUTHOR_EMAIL": "banc@x", "GIT_COMMITTER_NAME": "banc",
           "GIT_COMMITTER_EMAIL": "banc@x"}


def git(*args, cwd=None):
    return subprocess.run([GIT] + list(args), cwd=cwd, env=ENV_GIT, capture_output=True, check=True).stdout.decode().strip()


class Installateur(unittest.TestCase):
    def setUp(self):
        self.racine = tempfile.mkdtemp(prefix="coffre-installation-banc-")
        self.home = os.path.join(self.racine, "home")
        os.makedirs(self.home)
        travail = self.travail = os.path.join(self.racine, "travail")
        for rel in ("cli", "lib/identite", "service/coffre_service"):
            shutil.copytree(os.path.join(RACINE_DEPOT, rel), os.path.join(travail, rel),
                            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        git("init", "-q", "-b", "main", cwd=travail)
        git("add", "-A", cwd=travail)
        git("commit", "-qm", "publie", cwd=travail)
        self.publie = git("rev-parse", "HEAD", cwd=travail)
        with open(os.path.join(travail, "cli", "coffre_cli", "codes.py"), "a") as f:
            f.write("\n# commit jamais publié\n")
        git("checkout", "-qb", "brouillon", cwd=travail)
        git("commit", "-qam", "non publie", cwd=travail)
        self.non_publie = git("rev-parse", "HEAD", cwd=travail)
        self.source = os.path.join(self.racine, "source.git")
        git("clone", "-q", "--bare", travail, self.source)

    def tearDown(self):
        for base, dossiers, fichiers in os.walk(self.racine):
            for d in dossiers:
                os.chmod(os.path.join(base, d), 0o755)
        shutil.rmtree(self.racine, ignore_errors=True)

    def installer(self, *args, reel=False, env_sup=None):
        """Par défaut, le LANCEUR de banc : `--source X` des appels devient sa source de banc. Avec
        `reel=True`, le vrai fichier cli/installer, arguments tels quels."""
        env = {"HOME": self.home, "PATH": "/usr/bin:/bin", **(env_sup or {})}
        args = list(args)
        if reel:
            return subprocess.run([INSTALLER] + args, capture_output=True, timeout=600, env=env)
        source = self.source
        if "--source" in args:
            i = args.index("--source")
            source = args[i + 1]
            del args[i:i + 2]
        return subprocess.run(["/usr/bin/python3", "-I", LANCEUR, "--source-de-banc", source] + args,
                              capture_output=True, timeout=600, env=env)

    def paquet(self, sha):
        return os.path.join(self.home, ".local", "share", "coffre", sha)

    def test_installe_un_commit_publie(self):
        r = self.installer("--commit", self.publie, "--source", self.source)
        self.assertEqual(r.returncode, 0, r.stderr.decode())
        lien = os.path.join(self.home, ".local", "bin", "coffre")
        self.assertTrue(os.path.islink(lien))
        self.assertEqual(os.readlink(lien), os.path.join(self.paquet(self.publie), "cli", "coffre"))
        with open(os.path.join(self.paquet(self.publie), "MANIFESTE.json")) as f:
            m = json.load(f)
        self.assertEqual(m["commit"], self.publie)
        self.assertIn("cli/coffre", m["fichiers"])
        self.assertIn("lib/identite/coffre_identite/__init__.py", m["fichiers"])
        self.assertIn("service/coffre_service/metier.py", m["fichiers"], "le moteur du mode « seul »")
        self.assertFalse([f for f in m["fichiers"] if "/tests/" in f], "les bancs ne s'installent pas")
        self.assertFalse(os.access(os.path.join(self.paquet(self.publie), "cli", "coffre_cli", "codes.py"), os.W_OK))
        r = subprocess.run([lien, "help"], capture_output=True, env={"HOME": self.home, "PATH": "/usr/bin:/bin"})
        self.assertEqual(r.returncode, 0)
        r = subprocess.run([lien, "diagnostic", "--json", "--hors-ligne"], capture_output=True,
                           env={"HOME": self.home, "PATH": "/usr/bin:/bin", "COFFRE_SSH": "/usr/bin/false"})
        self.assertEqual(json.loads(r.stdout)["manifeste"]["etat"], "conforme")

    def test_commit_non_publie_refuse(self):
        r = self.installer("--commit", self.non_publie, "--source", self.source)
        self.assertEqual(r.returncode, 2)
        self.assertIn("publi", r.stderr.decode())
        self.assertFalse(os.path.exists(os.path.join(self.home, ".local", "bin", "coffre")))

    def test_l_installateur_n_a_aucun_reglage_de_source(self):
        """Le VRAI installateur, lancé seul : `--source` et `--branche` sont des arguments inconnus,
        même avec l'ancienne variable de banc posée (re-revue Codex du 28/09), rien n'est installé
        et la valeur reçue n'est jamais répétée (une URL peut porter un jeton). Contrôle positif :
        la même source passe par le lanceur de banc."""
        sentinelle = "SENTINELLE-SOURCE-7f3a"
        source = os.path.join(self.racine, sentinelle + ".git")
        shutil.copytree(self.source, source)
        for args, env in ((("--source", source), None), (("--branche", "brouillon"), None),
                          (("--source", source), {"COFFRE_INSTALLER_BANC": "1"})):
            r = self.installer("--commit", self.publie, *args, reel=True, env_sup=env)
            self.assertEqual(r.returncode, 2, "le vrai installateur doit refuser %s" % (args,))
            self.assertIn("argument inconnu", r.stderr.decode())
            self.assertNotIn(sentinelle, r.stderr.decode() + r.stdout.decode())
        self.assertFalse(os.path.lexists(os.path.join(self.home, ".local", "bin", "coffre")))
        self.assertFalse(os.path.exists(self.paquet(self.publie)))
        r = self.installer("--commit", self.publie, "--source", source)
        self.assertEqual(r.returncode, 0, "contrôle positif : par le lanceur, la même source passe — %s" % r.stderr.decode())

    def test_l_installateur_ne_lit_que_home(self):
        """Aucune variable d'environnement ne peut changer ce que l'installateur installe : il ne
        lit que HOME. Lu dans l'ARBRE (os.environ[...], os.environ.get, os.getenv), pas dans le
        texte : un commentaire qui nomme une variable n'est pas une lecture."""
        with open(INSTALLER, encoding="utf-8") as f:
            arbre = ast.parse(f.read())
        lues = set()
        for n in ast.walk(arbre):
            if isinstance(n, ast.Subscript) and ast.unparse(n.value) == "os.environ":
                lues.add(ast.unparse(n.slice))
            if isinstance(n, ast.Call) and ast.unparse(n.func) in ("os.environ.get", "os.getenv"):
                lues.add(ast.unparse(n.args[0]) if n.args else "?")
        self.assertIn("'HOME'", lues, "contrôle positif : le balayage voit la lecture de HOME")
        self.assertEqual(lues, {"'HOME'"}, "l'installateur lit d'autres variables que HOME : %s" % lues)

    def test_source_synchronisee_refusee(self):
        # chemins donnés en dur : le banc ne dépend pas de l'endroit où vit l'arbre (instantané)
        for source in ("/Volumes/Externe/projets/source-synchronisee", os.path.join(self.home, "Brain", "x")):
            r = self.installer("--commit", self.publie, "--source", source)
            self.assertEqual(r.returncode, 2, source)
            self.assertIn("synchronisé", r.stderr.decode())

    def test_paquet_altere_detecte_et_jamais_rebascule(self):
        self.assertEqual(self.installer("--commit", self.publie, "--source", self.source).returncode, 0)
        fichier = os.path.join(self.paquet(self.publie), "cli", "coffre_cli", "codes.py")
        os.chmod(os.path.dirname(fichier), 0o755)
        os.chmod(fichier, 0o644)
        with open(fichier, "a") as f:
            f.write("# altéré\n")
        r = subprocess.run([os.path.join(self.home, ".local", "bin", "coffre"), "diagnostic", "--json", "--hors-ligne"],
                           capture_output=True, env={"HOME": self.home, "PATH": "/usr/bin:/bin",
                                                     "COFFRE_SSH": "/usr/bin/false"})
        manifeste = json.loads(r.stdout)["manifeste"]
        self.assertEqual(manifeste["etat"], "1 écart(s)")
        self.assertIn("modifié : cli/coffre_cli/codes.py", manifeste["ecarts"])
        r = self.installer("--activer", self.publie)
        self.assertEqual(r.returncode, 2)
        self.assertIn("NON conforme", r.stderr.decode())

    def test_manifeste_chrome_repointe(self):
        chemin = os.path.join(self.home, "Library", "Application Support", "Google", "Chrome", "NativeMessagingHosts",
                              "com.atelier.coffre.json")
        os.makedirs(os.path.dirname(chemin))
        with open(chemin, "w") as f:
            json.dump({"name": "com.atelier.coffre", "path": "/Users/x/Brain/.tools/scripts/coffre-native-host",
                       "type": "stdio", "allowed_origins": ["chrome-extension://abc/"]}, f)
        r = self.installer("--commit", self.publie, "--source", self.source, "--chrome")
        self.assertEqual(r.returncode, 0, r.stderr.decode())
        with open(chemin) as f:
            m = json.load(f)
        self.assertEqual(m["path"], os.path.join(self.paquet(self.publie), "cli", "coffre-native-host"))
        self.assertEqual(m["allowed_origins"], ["chrome-extension://abc/"])

    # ── installer SANS basculer, et revenir à l'ancienne CLI ─────────────────────────────────

    def _ancienne_cli(self):
        """L'état MESURÉ du Mac de l'utilisateur : ~/.local/bin/coffre est un lien vers un script HORS
        paquet (l'ancienne CLI, dans un dossier de scripts synchronisé)."""
        script = os.path.join(self.home, "Brain", ".tools", "scripts", "coffre")
        os.makedirs(os.path.dirname(script))
        with open(script, "w") as f:
            f.write("#!/bin/sh\necho ancienne-cli\n")
        os.chmod(script, 0o755)
        lien = os.path.join(self.home, ".local", "bin", "coffre")
        os.makedirs(os.path.dirname(lien))
        os.symlink(script, lien)
        return script, lien

    def _executer(self, lien):
        return subprocess.run([lien], capture_output=True, env={"HOME": self.home, "PATH": "/usr/bin:/bin"}).stdout

    def test_sans_basculer_laisse_le_lien_hors_paquet_intact(self):
        script, lien = self._ancienne_cli()
        avant = os.lstat(lien)
        chrome = os.path.join(self.home, "Library", "Application Support", "Google", "Chrome", "NativeMessagingHosts",
                              "com.atelier.coffre.json")
        os.makedirs(os.path.dirname(chrome))
        with open(chrome, "w") as f:
            f.write('{"path": "/ancien/hote"}')
        r = self.installer("--commit", self.publie, "--source", self.source, "--sans-basculer")
        self.assertEqual(r.returncode, 0, r.stderr.decode())
        self.assertEqual(os.readlink(lien), script, "le lien de l'ANCIENNE CLI doit rester intact")
        self.assertEqual((os.lstat(lien).st_ino, os.lstat(lien).st_mtime), (avant.st_ino, avant.st_mtime),
                         "le lien a été recréé")
        self.assertEqual(self._executer(lien), b"ancienne-cli\n")
        with open(chrome) as f:
            self.assertEqual(f.read(), '{"path": "/ancien/hote"}', "le manifeste Chrome a été touché")
        paquet = self.paquet(self.publie)
        self.assertIn(paquet.encode(), r.stdout)
        self.assertIn(("%s/cli/coffre cles initialiser" % paquet).encode(), r.stdout)
        r = subprocess.run([os.path.join(paquet, "cli", "coffre"), "help"], capture_output=True,
                           env={"HOME": self.home, "PATH": "/usr/bin:/bin"})
        self.assertEqual(r.returncode, 0, "le paquet installé sans bascule doit servir la cérémonie")
        with open(os.path.join(self.home, ".local", "share", "coffre", "installations.log")) as f:
            self.assertIn("installe-sans-basculer paquet=%s lien-intact=%s" % (paquet, script), f.read())

    def test_sans_basculer_refuse_chrome_et_activer(self):
        for args in (("--commit", self.publie, "--source", self.source, "--sans-basculer", "--chrome"),
                     ("--activer", self.publie, "--sans-basculer")):
            r = self.installer(*args)
            self.assertEqual(r.returncode, 2, args)
            self.assertIn("incompatible", r.stderr.decode())

    # Le geste écrit `mv -fh` (BSD : remplace le lien sans le suivre) parce qu'il se joue sur le Mac, seul hôte de la
    # CLI installée. GNU mv n'a pas -h : sur le banc Linux le geste ne peut pas tourner, le test se joue sur le Mac.
    @unittest.skipUnless(os.uname().sysname == "Darwin", "geste macOS (mv -fh BSD) : joué sur le Mac")
    def test_retour_a_l_ancienne_cli_par_le_geste_du_journal(self):
        """Après une bascule, le journal porte le geste EXACT de retour ; joué tel quel, il
        rétablit le lien hors paquet (l'aide dit le même geste)."""
        script, lien = self._ancienne_cli()
        self.assertEqual(self.installer("--commit", self.publie, "--source", self.source).returncode, 0)
        self.assertNotEqual(self._executer(lien), b"ancienne-cli\n", "la bascule n'a pas eu lieu : le banc ne prouve rien")
        with open(os.path.join(self.home, ".local", "share", "coffre", "installations.log")) as f:
            derniere = f.read().splitlines()[-1]
        self.assertIn("precedent=%s" % script, derniere)
        geste = derniere.split(" retour=", 1)[1]
        r = subprocess.run(["/bin/sh", "-c", geste], capture_output=True, env={"HOME": self.home, "PATH": "/usr/bin:/bin"})
        self.assertEqual(r.returncode, 0, r.stderr.decode())
        self.assertEqual(os.readlink(lien), script, "le geste du journal doit rétablir le lien hors paquet")
        self.assertEqual(self._executer(lien), b"ancienne-cli\n")
        self.assertFalse(os.path.lexists(lien + ".retour"))
        aide = self.installer("--help").stdout.decode()
        self.assertIn("ln -s '<précédent>' ~/.local/bin/coffre.retour && mv -fh ~/.local/bin/coffre.retour "
                      "~/.local/bin/coffre", aide)

    def test_coffre_mcp_suit_le_paquet(self):
        """Le lien ~/.local/bin/coffre-mcp pointe vers le MÊME paquet que `coffre`, exécutable, et sa fumée passe."""
        r = self.installer("--commit", self.publie, "--source", self.source)
        self.assertEqual(r.returncode, 0, r.stderr.decode())
        lien = os.path.join(self.home, ".local", "bin", "coffre-mcp")
        self.assertTrue(os.path.islink(lien))
        self.assertEqual(os.readlink(lien), os.path.join(self.paquet(self.publie), "cli", "coffre-mcp"))
        self.assertTrue(os.access(lien, os.X_OK), "coffre-mcp doit être exécutable dans le paquet en lecture seule")
        r = subprocess.run([lien, "--aide"], capture_output=True, stdin=subprocess.DEVNULL,
                           env={"HOME": self.home, "PATH": "/usr/bin:/bin"})
        self.assertEqual(r.returncode, 0, r.stderr.decode())
        self.assertIn(b"usage : coffre-mcp", r.stdout)
        with open(os.path.join(self.home, ".local", "share", "coffre", "installations.log")) as f:
            lignes = f.read().splitlines()
        self.assertIn("mcp actif=%s precedent=None" % self.paquet(self.publie), lignes[-2])
        self.assertTrue(lignes[-1].split(" ", 1)[1].startswith("actif="),
                        "la ligne de `coffre` (et son geste de retour) doit rester la dernière")

    def test_paquet_sans_coffre_mcp_laisse_le_lien_mcp_intact(self):
        """Un paquet d'avant P7 (sans cli/coffre-mcp) bascule `coffre` mais ne touche PAS au lien coffre-mcp."""
        self.assertEqual(self.installer("--commit", self.publie, "--source", self.source).returncode, 0)
        git("checkout", "-q", "main", cwd=self.travail)
        git("rm", "-q", "cli/coffre-mcp", cwd=self.travail)
        git("commit", "-qm", "publie sans mcp", cwd=self.travail)
        sans_mcp = git("rev-parse", "HEAD", cwd=self.travail)
        git("push", "-q", self.source, "main", cwd=self.travail)
        r = self.installer("--commit", sans_mcp, "--source", self.source)
        self.assertEqual(r.returncode, 0, r.stderr.decode())
        self.assertEqual(os.readlink(os.path.join(self.home, ".local", "bin", "coffre")),
                         os.path.join(self.paquet(sans_mcp), "cli", "coffre"), "la bascule de `coffre` n'a pas eu lieu")
        self.assertEqual(os.readlink(os.path.join(self.home, ".local", "bin", "coffre-mcp")),
                         os.path.join(self.paquet(self.publie), "cli", "coffre-mcp"))
        with open(os.path.join(self.home, ".local", "share", "coffre", "installations.log")) as f:
            self.assertIn("mcp absent-du-paquet=%s" % self.paquet(sans_mcp), f.read())

    def test_fumee_de_coffre_mcp_en_echec_ne_bascule_rien(self):
        """Contrôle positif de la fumée : un coffre-mcp cassé dans un commit publié ⇒ AUCUN lien basculé."""
        git("checkout", "-q", "main", cwd=self.travail)
        with open(os.path.join(self.travail, "cli", "coffre_mcp", "principal.py"), "a") as f:
            f.write("\nraise SystemExit(3)\n")
        git("commit", "-qam", "mcp casse", cwd=self.travail)
        casse = git("rev-parse", "HEAD", cwd=self.travail)
        git("push", "-q", self.source, "main", cwd=self.travail)
        r = self.installer("--commit", casse, "--source", self.source)
        self.assertEqual(r.returncode, 2, r.stderr.decode())
        self.assertIn("coffre-mcp", r.stderr.decode())
        for nom in ("coffre", "coffre-mcp"):
            self.assertFalse(os.path.lexists(os.path.join(self.home, ".local", "bin", nom)), nom)

    def test_fumee_de_portes_et_de_fondation_en_echec_ne_bascule_rien(self):
        """P7b-8 : `coffre help` n'importe ni `portes` ni `fondation` ; un paquet où l'un est cassé ne doit PAS être activé
        (il n'échouerait que le jour où un appareil sans enclave lit le perso). Contrôle positif : le paquet sain passe
        (`test_installe_un_commit_publie`), et chacun des deux modules est visé séparément."""
        for module in ("portes", "fondation"):
            with self.subTest(module=module):
                git("checkout", "-q", "main", cwd=self.travail)
                with open(os.path.join(self.travail, "cli", "coffre_cli", module + ".py"), "a") as f:
                    f.write("\nraise SystemExit(3)\n")
                git("commit", "-qam", "%s casse" % module, cwd=self.travail)
                casse = git("rev-parse", "HEAD", cwd=self.travail)
                git("push", "-q", "-f", self.source, "main", cwd=self.travail)
                r = self.installer("--commit", casse, "--source", self.source)
                self.assertEqual(r.returncode, 2, r.stderr.decode())
                self.assertIn(module, r.stderr.decode())
                for nom in ("coffre", "coffre-mcp"):
                    self.assertFalse(os.path.lexists(os.path.join(self.home, ".local", "bin", nom)), nom)
                git("reset", "-q", "--hard", self.publie, cwd=self.travail)

    def test_fumee_d_un_module_charge_a_la_demande_en_echec_ne_bascule_rien(self):
        """R19 : la fumée ne visait que `portes` et `fondation`. Un module que `principal` charge à la demande (ici `secours`,
        `approbation`, `diagnostic`) et qui est cassé passait `coffre help` et n'échouait que le jour de la commande. Le
        refus nomme le module. Contrôle positif : le paquet sain s'installe (`test_installe_un_commit_publie`)."""
        for module in ("secours", "approbation", "diagnostic"):
            with self.subTest(module=module):
                git("checkout", "-q", "main", cwd=self.travail)
                with open(os.path.join(self.travail, "cli", "coffre_cli", module + ".py"), "a") as f:
                    f.write("\nraise SystemExit(3)\n")
                git("commit", "-qam", "%s casse" % module, cwd=self.travail)
                casse = git("rev-parse", "HEAD", cwd=self.travail)
                git("push", "-q", "-f", self.source, "main", cwd=self.travail)
                r = self.installer("--commit", casse, "--source", self.source)
                self.assertEqual(r.returncode, 2, r.stderr.decode())
                m = re.search(r"fumée des modules (.*) en échec", r.stderr.decode())
                self.assertIsNotNone(m, r.stderr.decode())
                self.assertIn(module, m.group(1).split(", "), "le refus nomme le module cassé")
                for nom in ("coffre", "coffre-mcp"):
                    self.assertFalse(os.path.lexists(os.path.join(self.home, ".local", "bin", nom)), nom)
                git("reset", "-q", "--hard", self.publie, cwd=self.travail)

    def test_un_paquet_d_avant_p7b_sans_portes_ni_fondation_s_installe(self):
        """Le retour arrière vers un paquet d'avant P7b reste possible : un fichier absent n'est pas un fichier cassé.
        (R19 : la fumée importe désormais TOUS les modules du paquet ; un paquet d'avant P7b est COHÉRENT — `session` n'y
        important pas `portes` —, ce que le banc reproduit en retirant l'import avec les deux fichiers.)"""
        git("checkout", "-q", "main", cwd=self.travail)
        for module in ("portes", "fondation", "mise_en_service"):  # le troisième, plus jeune, importe `fondation`
            os.unlink(os.path.join(self.travail, "cli", "coffre_cli", module + ".py"))
        session = os.path.join(self.travail, "cli", "coffre_cli", "session.py")
        with open(session, encoding="utf-8") as f:
            source = f.read()
        self.assertIn("from . import portes\n", source)
        with open(session, "w", encoding="utf-8") as f:
            f.write(source.replace("from . import portes\n", "", 1))
        git("commit", "-qam", "sans portes", cwd=self.travail)
        ancien = git("rev-parse", "HEAD", cwd=self.travail)
        git("push", "-q", "-f", self.source, "main", cwd=self.travail)
        r = self.installer("--commit", ancien, "--source", self.source)
        self.assertEqual(r.returncode, 0, r.stderr.decode())
        self.assertEqual(os.readlink(os.path.join(self.home, ".local", "bin", "coffre")),
                         os.path.join(self.paquet(ancien), "cli", "coffre"))

    # ── R4 : l'installateur pose `<état>/admin.json`, que le PAQUET valide ────────────────────────────────

    def _reglages(self, contenu, mode=0o600, nom="reglages-admin.json"):
        chemin = os.path.join(self.racine, nom)
        if os.path.lexists(chemin):
            os.unlink(chemin)
        with open(chemin, "w") as f:
            json.dump(contenu, f)
        os.chmod(chemin, mode)
        return chemin

    def _admin_pose(self):
        return os.path.join(self.home, "Library", "Application Support", "Coffre", "admin.json")

    def test_reglages_admin_poses_en_mode_600_avant_la_bascule(self):
        contenu = {"format": 1, "admin_demandes": "/usr/bin/ssh hote file", "admin_publier": "/usr/bin/ssh hote publier"}
        source = self._reglages(contenu)
        r = self.installer("--commit", self.publie, "--reglages-admin", source, "--source", self.source)
        self.assertEqual(r.returncode, 0, r.stderr.decode())
        with open(self._admin_pose()) as f:
            self.assertEqual(json.load(f), contenu)
        self.assertEqual(os.stat(self._admin_pose()).st_mode & 0o777, 0o600)
        self.assertTrue(os.path.islink(os.path.join(self.home, ".local", "bin", "coffre")), "contrôle positif : lien basculé")

    def test_reglages_admin_refuses_ne_posent_rien_et_ne_basculent_rien(self):
        cas = {
            # un fichier par cas : ils partageaient un seul chemin, donc les trois premiers rejouaient le dernier (« commande vide »)
            "mode 644": self._reglages({"format": 1, "admin_demandes": "ssh h"}, mode=0o644, nom="a.json"),
            "cle inconnue": self._reglages({"format": 1, "admin_demandes": "ssh h", "commande_libre": "rm -rf /"}, nom="b.json"),
            "commande vide": self._reglages({"format": 1, "admin_publier": "  "}, nom="c.json"),
        }
        cas["absent"] = os.path.join(self.racine, "n-existe-pas.json")
        for nom, source in cas.items():
            with self.subTest(cas=nom):
                r = self.installer("--commit", self.publie, "--reglages-admin", source, "--source", self.source)
                self.assertEqual(r.returncode, 2, r.stderr.decode())
                self.assertIn("réglages d'administration", r.stderr.decode())
                self.assertFalse(os.path.lexists(self._admin_pose()), "rien n'est posé")
                self.assertFalse(os.path.lexists(os.path.join(self.home, ".local", "bin", "coffre")), "rien n'est basculé")

    def test_reglages_admin_remplacent_le_precedent_sans_laisser_de_temporaire(self):
        source = self._reglages({"format": 1, "admin_demandes": "ssh un"})
        self.assertEqual(self.installer("--commit", self.publie, "--reglages-admin", source, "--source", self.source).returncode, 0)
        source = self._reglages({"format": 1, "admin_demandes": "ssh deux"})
        r = self.installer("--activer", self.publie, "--reglages-admin", source)
        self.assertEqual(r.returncode, 0, r.stderr.decode())
        with open(self._admin_pose()) as f:
            self.assertEqual(json.load(f)["admin_demandes"], "ssh deux")
        self.assertEqual(os.listdir(os.path.dirname(self._admin_pose())), ["admin.json"])

    def _installateur_en_memoire(self):
        """Le fichier `cli/installer` chargé comme module (comme le fait le lanceur de banc), HOME = le home jetable."""
        import importlib.machinery
        import importlib.util
        chargeur = importlib.machinery.SourceFileLoader("installateur_en_memoire", INSTALLER)
        module = importlib.util.module_from_spec(importlib.util.spec_from_loader(chargeur.name, chargeur))
        chargeur.exec_module(module)
        ancien = os.environ.get("HOME")
        os.environ["HOME"] = self.home
        self.addCleanup(lambda: os.environ.__setitem__("HOME", ancien) if ancien is not None else os.environ.pop("HOME", None))
        return module

    def _permuter_apres_la_premiere_validation(self, module, source, nouveau_contenu):
        """Le fichier source est REMPLACÉ au moment le plus défavorable : juste après que le paquet l'a validé (le premier
        appel du validateur), avant que l'installateur n'en tire ce qu'il pose."""
        reel, appels = module.valider_reglages_admin, []

        def valider(paquet, chemin):
            reel(paquet, chemin)  # un refus du paquet se propage comme d'habitude
            if not appels:
                os.unlink(source)
                with open(source, "w") as f:
                    f.write(nouveau_contenu)
                os.chmod(source, 0o600)
            appels.append(chemin)

        module.valider_reglages_admin = valider
        return appels

    def test_reglages_admin_valides_puis_permutes_ne_posent_que_ce_qui_a_ete_valide(self):
        """N2 — l'installateur validait `source`, la ROUVRAIT, puis écrivait : un fichier remplacé entre les deux (même après
        une validation réussie) était posé tel quel, et la validation d'après arrivait quand `admin.json` était déjà en
        place. Il lit UNE fois, valide CETTE copie, la pose par renommage ; ce qui est posé est ce qui a été validé."""
        module = self._installateur_en_memoire()
        valide = {"format": 1, "admin_demandes": "/usr/bin/ssh hote file"}
        autre_valide = json.dumps({"format": 1, "admin_publier": "/usr/bin/ssh hote autre"})
        invalide = json.dumps({"format": 1, "commande_libre": "rm -rf /"})
        for nom, nouveau in (("remplacé par un autre fichier valide", autre_valide), ("remplacé par un fichier refusé", invalide)):
            with self.subTest(cas=nom):
                source = self._reglages(valide)
                module = self._installateur_en_memoire()  # un validateur neuf à chaque cas
                self._permuter_apres_la_premiere_validation(module, source, nouveau)
                module.poser_reglages_admin(RACINE_DEPOT, source)
                with open(self._admin_pose()) as f:
                    self.assertEqual(json.load(f), valide, "ce qui est posé est la copie VALIDÉE, jamais le fichier d'après")
                self.assertEqual(os.stat(self._admin_pose()).st_mode & 0o777, 0o600)
                self.assertEqual(os.listdir(os.path.dirname(self._admin_pose())), ["admin.json"], "aucun temporaire")
                os.unlink(self._admin_pose())

    def test_reglages_admin_refuses_ne_laissent_ni_fichier_pose_ni_temporaire(self):
        """N2, l'autre face : un contenu que le paquet refuse n'a JAMAIS été posé (avant, la validation de contrôle arrivait
        après le renommage et laissait le fichier refusé en place)."""
        module = self._installateur_en_memoire()
        source = self._reglages({"format": 1, "commande_libre": "rm -rf /"})
        with self.assertRaises(module.Refus):
            module.poser_reglages_admin(RACINE_DEPOT, source)
        etat = os.path.dirname(self._admin_pose())
        self.assertEqual(os.listdir(etat) if os.path.isdir(etat) else [], [], "ni admin.json, ni temporaire")

    def test_reinstallation_idempotente(self):
        for _ in range(2):
            r = self.installer("--commit", self.publie, "--source", self.source)
            self.assertEqual(r.returncode, 0, r.stderr.decode())


if __name__ == "__main__":
    unittest.main()
