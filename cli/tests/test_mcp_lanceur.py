"""Le lancement BORNÉ de la CLI (`coffre_mcp/lanceur.py`) face à de VRAIS sous-processus (des scripts sh jetables).

Garanties jugées : délai dur (SIGTERM puis SIGKILL, au groupe du sous-processus — un petit-enfant ne survit pas), plafond de
sortie (jamais une sortie tronquée présentée comme complète), entrée standard écrite sans bloquer, environnement CONSTRUIT
(liste positive), argv sans shell, et un serveur arrêté par SIGTERM ne laisse pas d'orphelin.
"""
import json
import os
import shutil
import signal
import subprocess
import tempfile
import time
import unittest

from tests.mcp_outillage import RACINE_CLI  # noqa: I001 — pose les chemins de lib

from coffre_mcp import lanceur

LANCEUR_MCP = os.path.join(RACINE_CLI, "coffre-mcp")


class Base(unittest.TestCase):
    def setUp(self):
        self.dossier = tempfile.mkdtemp(prefix="coffre-lanceur-")
        self.addCleanup(shutil.rmtree, self.dossier, True)

    def script(self, corps, nom="faux"):
        chemin = os.path.join(self.dossier, nom)
        with open(chemin, "w") as f:
            f.write("#!/bin/sh\n" + corps)
        os.chmod(chemin, 0o755)
        return chemin

    def vivant(self, pid):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        return True

    def attendre_mort(self, pid, delai=10.0):
        fin = time.monotonic() + delai
        while time.monotonic() < fin:
            if not self.vivant(pid):
                return True
            time.sleep(0.05)
        return False

    def lire_pid(self, nom):
        fin = time.monotonic() + 10
        chemin = os.path.join(self.dossier, nom)
        while time.monotonic() < fin:
            if os.path.exists(chemin):
                with open(chemin) as f:
                    texte = f.read().strip()
                if texte:
                    return int(texte)
            time.sleep(0.02)
        self.fail("pid %s jamais écrit" % nom)


class TestLancer(Base):
    def test_sortie_code_et_erreur(self):
        r = lanceur.lancer([self.script("echo sortie; echo erreur >&2; exit 7")], borne=20)
        self.assertEqual((r.code, r.sortie, r.erreur, r.ok), (7, b"sortie\n", b"erreur\n", False))
        self.assertEqual(lanceur.lancer([self.script("echo ok")], borne=20).ok, True)

    def test_argv_sans_shell(self):
        piege = os.path.join(self.dossier, "piege")
        r = lanceur.lancer([self.script('printf "%s|" "$@"'), "a b", "; touch " + piege, "$(touch %s)" % piege, "`id`", "-x"], borne=20)
        self.assertEqual(r.sortie, ("a b|; touch %s|$(touch %s)|`id`|-x|" % (piege, piege)).encode())
        self.assertFalse(os.path.exists(piege), "aucun shell n'a interprété l'argv")

    def test_entree_standard_livree_telle_quelle(self):
        valeur = "é🔑\n\x00fin".encode("utf-8")
        r = lanceur.lancer([self.script("cat")], entree=valeur, borne=20)
        self.assertEqual(r.sortie, valeur)

    def test_grande_entree_sans_blocage_meme_si_le_fils_ne_lit_pas(self):
        gros = b"A" * (4 * 1024 * 1024)
        debut = time.monotonic()
        r = lanceur.lancer([self.script("exit 3")], entree=gros, borne=20)
        self.assertEqual(r.code, 3)
        self.assertLess(time.monotonic() - debut, 10)
        r = lanceur.lancer([self.script("cat > /dev/null; echo lu")], entree=gros, borne=30)
        self.assertEqual(r.sortie, b"lu\n")

    def test_sans_entree_stdin_est_ferme(self):
        r = lanceur.lancer([self.script("cat; echo fin")], borne=20)
        self.assertEqual(r.sortie, b"fin\n", "le fils ne reste pas pendu à une entrée que personne n'écrira")

    def test_delai_tue_le_fils_et_le_petit_enfant(self):
        script = self.script("echo $$ > %s/fils.pid\nsleep 300 &\necho $! > %s/petit.pid\nwait\n" % (self.dossier, self.dossier))
        debut = time.monotonic()
        r = lanceur.lancer([script], borne=1.0, env={"PATH": "/usr/bin:/bin"})
        self.assertTrue(r.delai)
        self.assertFalse(r.ok)
        self.assertLess(time.monotonic() - debut, 8, "borne 1 s + grâce, pas 300 s")
        for nom in ("fils.pid", "petit.pid"):
            pid = self.lire_pid(nom)
            self.assertTrue(self.attendre_mort(pid), "%s (pid %d) survit au délai" % (nom, pid))

    def test_un_fils_qui_ignore_sigterm_est_tue_par_sigkill(self):
        script = self.script('trap "" TERM\necho $$ > %s/fils.pid\nwhile true; do sleep 0.1; done\n' % self.dossier)
        debut = time.monotonic()
        r = lanceur.lancer([script], borne=0.5, env={"PATH": "/usr/bin:/bin"})
        self.assertTrue(r.delai)
        self.assertLess(time.monotonic() - debut, 8)
        self.assertTrue(self.attendre_mort(self.lire_pid("fils.pid")))

    def test_plafond_de_sortie_tue_le_fils_et_ne_rend_jamais_une_sortie_complete(self):
        script = self.script("echo $$ > %s/fils.pid\nyes AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA\n" % self.dossier)
        debut = time.monotonic()
        r = lanceur.lancer([script], borne=60, sortie_max=100_000, env={"PATH": "/usr/bin:/bin"})
        self.assertTrue(r.trop_grand)
        self.assertFalse(r.ok)
        self.assertLessEqual(len(r.sortie), 100_000)
        self.assertLess(time.monotonic() - debut, 15, "tué au plafond, pas à la borne de 60 s")
        self.assertTrue(self.attendre_mort(self.lire_pid("fils.pid")))

    def test_sortie_juste_au_plafond_n_est_pas_trop_grande(self):
        r = lanceur.lancer([self.script("head -c 1000 /dev/zero | tr '\\0' 'a'")], borne=20, sortie_max=1000)
        self.assertEqual((len(r.sortie), r.trop_grand, r.ok), (1000, False, True))

    def test_plafond_de_stderr_sans_blocage(self):
        r = lanceur.lancer([self.script("head -c 3000000 /dev/zero >&2; echo ok")], borne=30)
        self.assertEqual(r.sortie, b"ok\n")
        self.assertLessEqual(len(r.erreur), lanceur.ERREUR_MAX)
        self.assertTrue(r.ok, "stderr trop bavard : on le borne, on n'en fait pas une erreur")

    def test_binaire_absent_ou_non_executable(self):
        self.assertTrue(lanceur.lancer([os.path.join(self.dossier, "absent")], borne=5).absent)
        chemin = os.path.join(self.dossier, "sans-droit")
        with open(chemin, "w") as f:
            f.write("#!/bin/sh\necho x\n")
        r = lanceur.lancer([chemin], borne=5)
        self.assertTrue(r.absent)
        self.assertFalse(r.ok)

    def test_signal_rend_un_code_negatif(self):
        r = lanceur.lancer([self.script("kill -9 $$")], borne=10)
        self.assertEqual(r.code, -9)
        self.assertFalse(r.ok)

    def test_groupe_a_part_le_serveur_n_est_jamais_dans_le_groupe_du_fils(self):
        r = lanceur.lancer([self.script("exec /usr/bin/python3 -I -c 'import os; print(os.getpgrp(), os.getsid(0))'")],
                           borne=20, env={"PATH": "/usr/bin:/bin"})
        pgid, sid = r.sortie.decode().split()
        self.assertNotEqual(int(pgid), os.getpgrp())
        self.assertNotEqual(int(sid), os.getsid(0))


class TestEnvironnement(Base):
    def test_liste_positive_rien_d_autre_ne_passe(self):
        parent = {"PATH": "/opt/x:/usr/bin", "HOME": "/home/alice", "LANG": "fr_FR.UTF-8", "SENTINELLE_JETON": "valeur-secrete",
                  "AWS_SECRET_ACCESS_KEY": "x", "SSH_AUTH_SOCK": "/tmp/agent", "COFFRE_ETAT": "/etat", "COFFRE_DEPOT": "/depot",
                  "COFFRE_SSH_CLE": "/cle", "COFFRE_AUTEUR": "alice@mac", "COFFRE_ADMIN_DEMANDES": "/bin/demandes file",
                  "COFFRE_INCONNU_FUTUR": "x"}
        env = lanceur.environnement(parent)
        self.assertEqual(env["PATH"], "/opt/x:/usr/bin")
        self.assertEqual(env["HOME"], "/home/alice")
        self.assertEqual(env["LANG"], "C")
        for nom in ("COFFRE_ETAT", "COFFRE_DEPOT", "COFFRE_SSH_CLE", "COFFRE_AUTEUR", "COFFRE_ADMIN_DEMANDES"):
            self.assertEqual(env[nom], parent[nom], nom)
        for nom in ("SENTINELLE_JETON", "AWS_SECRET_ACCESS_KEY", "SSH_AUTH_SOCK", "COFFRE_INCONNU_FUTUR"):
            self.assertNotIn(nom, env)

    def test_les_variables_refusees_ne_passent_jamais_et_le_presse_papier_reste_coupe(self):
        parent = {"COFFRE_" + n: "x" for n in ("IDENTITE_ENCLAVE", "BORNE_SESSION", "PBCOPY", "CLIP", "TRACE", "ADMIN_PUBLIER",
                                              "ENROLEMENT", "ADMIN_SYNCHRONISEUR", "DEPOSER_SSH")}
        parent["COFFRE_NO_CLIP"] = "0"
        env = lanceur.environnement(parent)
        for nom in lanceur.ENV_REFUSEES:
            if nom == "COFFRE_NO_CLIP":
                continue
            if nom in lanceur.ENV_ADMIN_FERMEES:
                # Revue AVAL R4 : posée VIDE (jamais absente), car la CLI lit `<état>/admin.json` pour une variable absente.
                self.assertEqual(env.get(nom), "", nom)
            else:
                self.assertNotIn(nom, env, nom)
        self.assertEqual(env["COFFRE_NO_CLIP"], "1", "un serveur ne copie JAMAIS une valeur dans le presse-papier")

    def test_les_commandes_d_administration_sont_fermees_meme_sans_variable_chez_le_parent(self):
        """R4 : le fichier `admin.json` rend ces trois réglages lisibles à la CLI sans variable ; un agent qui lance la CLI
        par ce serveur n'en hérite JAMAIS (variable posée vide = « désactivé », elle gagne sur le fichier)."""
        self.assertEqual(set(lanceur.ENV_ADMIN_FERMEES), {"COFFRE_ADMIN_PUBLIER", "COFFRE_ADMIN_SYNCHRONISEUR", "COFFRE_ENROLEMENT",
                                                         "COFFRE_ADMIN_HOTE"})
        env = lanceur.environnement({"PATH": "/usr/bin:/bin"})
        for nom in lanceur.ENV_ADMIN_FERMEES:
            self.assertEqual(env.get(nom), "", nom)
        self.assertNotIn("COFFRE_ADMIN_DEMANDES", env, "la lecture de la file reste ouverte au fichier : ce n'est pas une écriture")

    def test_chaque_variable_a_defaut_reel_est_decidee(self):
        """Une variable dont le défaut vise le RÉEL (config.VARIABLES_A_DEFAUT_REEL) est soit transmise (les commandes pilotées
        en ont besoin pour viser le bon coffre), soit refusée (elles ne l'emploient pas) : jamais un oubli, qui ferait viser
        au sous-processus un défaut de production sans que personne l'ait voulu."""
        from coffre_cli import config
        for nom in config.VARIABLES_A_DEFAUT_REEL:
            with self.subTest(nom=nom):
                transmise, refusee = nom in lanceur.ENV_TRANSMISES, nom in lanceur.ENV_REFUSEES
                self.assertTrue(transmise != refusee, "%s : à décider (transmise OU refusée)" % nom)
        for nom in ("COFFRE_ETAT", "COFFRE_SSH", "COFFRE_SSH_CLE", "COFFRE_SSH_CONTROLE", "COFFRE_HOTE"):
            self.assertIn(nom, lanceur.ENV_TRANSMISES, "sans lui le sous-processus viserait le coffre RÉEL de la machine")
        self.assertEqual(set(lanceur.ENV_TRANSMISES) & set(lanceur.ENV_REFUSEES), set())

    def test_sans_home_ni_path_pas_d_invention_de_home(self):
        env = lanceur.environnement({})
        self.assertNotIn("HOME", env)
        self.assertEqual(env["PATH"], "/usr/bin:/bin")

    def test_le_fils_voit_exactement_cet_environnement(self):
        env = lanceur.environnement({"PATH": "/usr/bin:/bin", "HOME": self.dossier, "SENTINELLE_JETON": "v", "COFFRE_ETAT": "/e"})
        r = lanceur.lancer([self.script("/usr/bin/env")], borne=10, env=env)
        vu = dict(l.split("=", 1) for l in r.sortie.decode().splitlines() if "=" in l)
        for bruit in ("PWD", "SHLVL", "_", "OLDPWD", "__CF_USER_TEXT_ENCODING"):  # ajoutés par sh / le système lui-même
            vu.pop(bruit, None)
        self.assertEqual(vu, env)


class TestSigtermDuServeur(Base):
    def test_un_serveur_arrete_en_plein_appel_ne_laisse_pas_d_orphelin(self):
        coffre = self.script(
            'if [ "$1" = appareils ]; then\n'
            "  echo '{\"adopte\":true,\"nom\":\"portable\",\"actif\":true,\"capacites\":[\"lire:infra\"]}'\n"
            "  exit 0\nfi\n"
            "echo $$ > " + self.dossier + "/fils.pid\nsleep 300 &\necho $! > " + self.dossier + "/petit.pid\nwait\n", "coffre")
        p = subprocess.Popen([LANCEUR_MCP, "--coffre", coffre], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, env={"PATH": "/usr/bin:/bin", "HOME": self.dossier})
        try:
            for message in ({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
                            {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "coffre_services", "arguments": {}}}):
                p.stdin.write(json.dumps(message).encode() + b"\n")
            p.stdin.flush()
            fils, petit = self.lire_pid("fils.pid"), self.lire_pid("petit.pid")
            p.send_signal(signal.SIGTERM)
            p.wait(timeout=15)
            self.assertEqual(p.returncode, 143)
            self.assertTrue(self.attendre_mort(fils), "la CLI en cours est arrêtée avec le serveur")
            self.assertTrue(self.attendre_mort(petit), "et son petit-enfant aussi")
        finally:
            if p.poll() is None:
                p.kill()
                p.wait()
            for flux in (p.stdin, p.stdout, p.stderr):
                flux.close()


if __name__ == "__main__":
    unittest.main()
