"""R17 : le délai du serveur MCP arrête AUSSI les groupes que la CLI met à part.

Le MCP lance la CLI dans un groupe à elle et, à l'échéance, signale CE groupe (SIGTERM, puis SIGKILL une seconde plus tard).
La CLI, elle, lance `git`, `ssh`, `age` chacun dans une NOUVELLE session (`processus.lancer`) : un autre groupe, que ce
signal n'atteint pas. Avant le correctif, un `git fetch` suspendu survivait à son appelant, tenait ses verrous, et
l'appel suivant s'y heurtait. Ici : une « CLI » minimale (un script python qui n'appelle que `processus.lancer`) lance un
faux binaire qui dort ; le lanceur MCP la tue à l'échéance ; le faux binaire doit mourir avec elle.
"""
import os
import signal
import subprocess
import sys
import tempfile
import time
import shutil
import unittest

from tests.mcp_outillage import RACINE_CLI  # noqa: I001 — pose les chemins de lib

from coffre_mcp import lanceur

ENV = {"PATH": "/usr/bin:/bin"}


class Base(unittest.TestCase):
    def setUp(self):
        self.dossier = tempfile.mkdtemp(prefix="coffre-cascade-")
        self.addCleanup(shutil.rmtree, self.dossier, True)

    def ecrire(self, nom, texte, mode=0o755):
        chemin = os.path.join(self.dossier, nom)
        with open(chemin, "w") as f:
            f.write(texte)
        os.chmod(chemin, mode)
        return chemin

    def cli_factice(self, corps_du_binaire):
        """Une « CLI » qui lance UN binaire par `processus.lancer` (un sh jetable) et rend son code sur stdout."""
        binaire = self.ecrire("binaire", "#!/bin/sh\n" + corps_du_binaire)
        return self.ecrire("cli.py", (
            "import sys\nsys.path.insert(0, %r)\nfrom coffre_cli import processus\n"
            "r = processus.lancer([%r], borne=300)\nprint(r.code)\n") % (RACINE_CLI, binaire), mode=0o644)

    def lire_pid(self, nom, delai=10.0):
        chemin = os.path.join(self.dossier, nom)
        fin = time.monotonic() + delai
        while time.monotonic() < fin:
            if os.path.exists(chemin):
                with open(chemin) as f:
                    texte = f.read().strip()
                if texte:
                    pid = int(texte)
                    self.addCleanup(self._tuer_le_groupe, pid)  # filet : JAMAIS un orphelin laissé par un test qui échoue
                    return pid
            time.sleep(0.02)
        self.fail("pid %s jamais écrit" % nom)

    @staticmethod
    def _tuer_le_groupe(pid):
        try:
            os.killpg(pid, signal.SIGKILL)  # le pid noté est celui du chef de SON groupe (start_new_session)
        except (ProcessLookupError, PermissionError):
            pass

    @staticmethod
    def vivant(pid):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        return True

    def attendre_mort(self, pid, delai=8.0):
        fin = time.monotonic() + delai
        while time.monotonic() < fin:
            if not self.vivant(pid):
                return True
            time.sleep(0.05)
        return False


class TestDelaiDuServeur(Base):
    def test_le_delai_du_serveur_arrete_le_binaire_que_la_cli_a_mis_dans_son_groupe(self):
        cli = self.cli_factice("echo $$ > %s/fils.pid\nsleep 300 &\necho $! > %s/petit.pid\nwait\n"
                               % (self.dossier, self.dossier))
        debut = time.monotonic()
        r = lanceur.lancer([sys.executable, cli], borne=1.5, env=ENV)
        self.assertTrue(r.delai, "le délai du serveur est bien tombé")
        self.assertLess(time.monotonic() - debut, 8)
        fils, petit = self.lire_pid("fils.pid"), self.lire_pid("petit.pid")
        self.assertTrue(self.attendre_mort(fils), "le binaire de la CLI (pid %d) survit au délai du serveur" % fils)
        self.assertTrue(self.attendre_mort(petit), "le petit-enfant du binaire (pid %d) aussi" % petit)

    def test_un_binaire_qui_ignore_sigterm_est_tue_par_sigkill(self):
        cli = self.cli_factice('trap "" TERM\necho $$ > %s/fils.pid\nwhile true; do sleep 0.1; done\n' % self.dossier)
        r = lanceur.lancer([sys.executable, cli], borne=1.5, env=ENV)
        self.assertTrue(r.delai)
        self.assertTrue(self.attendre_mort(self.lire_pid("fils.pid")), "SIGKILL après la grâce, comme pour le groupe de la CLI")

    def test_sans_delai_la_cli_va_au_bout_et_rien_n_est_touche(self):
        """Contrôle positif : le gestionnaire ne change rien au cours normal (code du binaire rendu, aucun délai)."""
        cli = self.cli_factice("exit 7\n")
        r = lanceur.lancer([sys.executable, cli], borne=20, env=ENV)
        self.assertFalse(r.delai)
        self.assertEqual((r.code, r.sortie.decode().strip()), (0, "7"))


class TestSigtermDeLaCli(Base):
    def test_un_sigterm_a_la_cli_arrete_ses_groupes_puis_la_fait_mourir_de_ce_signal(self):
        cli = self.cli_factice("echo $$ > %s/fils.pid\nsleep 300 &\necho $! > %s/petit.pid\nwait\n"
                               % (self.dossier, self.dossier))
        p = subprocess.Popen([sys.executable, cli], stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=ENV,
                             start_new_session=True)
        try:
            fils, petit = self.lire_pid("fils.pid"), self.lire_pid("petit.pid")
            p.send_signal(signal.SIGTERM)
            p.wait(timeout=10)
            self.assertEqual(p.returncode, -signal.SIGTERM, "la CLI meurt de SIGTERM, pas d'un code de sortie inventé")
            self.assertTrue(self.attendre_mort(fils), "son binaire est arrêté avant qu'elle ne meure")
            self.assertTrue(self.attendre_mort(petit))
        finally:
            if p.poll() is None:
                p.kill()
                p.wait()
            p.stdout.close()
            p.stderr.close()


if __name__ == "__main__":
    unittest.main()
