"""Garde des bancs : AUCUN banc ne peut toucher le réel (HOME de l'utilisateur, clone réel, serveur).

Mémoire « un défaut qui désigne la prod fait fuir chaque banc qui l'oublie » : un banc qui oublie
une variable est vert ET écrit dans le réel. D'où : l'environnement de l'outillage pose TOUTES
les variables dont le défaut désigne le réel, et chacune pointe DANS le monde jetable du banc.
"""
import json
import os
import unittest

from coffre_cli import config
from tests import outillage
from tests.outillage import BancCoffre, Monde, seulement_en_mode_reel

REEL = ("/Users/", "192.168.", "/usr/bin/ssh", "/usr/bin/pbcopy")  # 192.168. : toute adresse d'un réseau domestique


class EnvironnementDesBancs(unittest.TestCase):
    """Sans monde construit : la garde doit rougir SUR SON ASSERTION, pas parce que la cérémonie
    du modèle aurait échoué faute de doublure."""

    def test_l_environnement_pose_chaque_variable_a_defaut_reel(self):
        import tempfile
        racine = tempfile.mkdtemp(prefix="coffre-garde-")
        try:
            m = Monde(racine)
            env = m.env()
            self.assertTrue(config.VARIABLES_A_DEFAUT_REEL, "liste vide : la garde ne garderait rien")
            for nom in config.VARIABLES_A_DEFAUT_REEL:
                self.assertIn(nom, env, "%s non posée par l'outillage : son défaut vise le réel" % nom)
                self.assertFalse(any(env[nom].startswith(r) for r in REEL), "%s vise le réel : %s" % (nom, env[nom]))
            self.assertTrue(env["HOME"].startswith(racine))
        finally:
            import shutil
            shutil.rmtree(racine, ignore_errors=True)


class GardeDesBancs(BancCoffre):

    def test_la_configuration_effective_ne_vise_que_le_monde(self):
        """Ce que la CLI a RÉELLEMENT retenu (pas ce qu'on croit lui avoir passé)."""
        r = self.m.coffre("diagnostic", "--json", "--hors-ligne")
        c = json.loads(r.sortie)["configuration"]
        self.assertEqual(len(c), len(config.resume(config.charger({"HOME": "/x"}))))
        for cle, valeur in c.items():
            if cle == "mode":
                self.assertEqual(valeur, "client")
                continue
            if cle in ("age", "git"):
                continue  # binaires locaux (cales qui journalisent, dans le monde elles aussi)
            self.assertTrue(valeur.startswith(self.m.racine) or valeur == "root@doublure.invalid",
                            "%s vise hors du monde : %s" % (cle, valeur))
        for binaire in ("age", "git"):
            self.assertTrue(c[binaire].startswith(self.m.racine))

    def test_le_mode_demande_est_le_mode_joue(self):
        """Une suite « réelle » qui retomberait en silence sur la doublure serait verte pour
        rien : le mode DEMANDÉ (la variable) doit être le mode JOUÉ (le monde et son service)."""
        demande = os.environ.get("COFFRE_BANCS_SERVICE_REEL") == "1"
        self.assertEqual(outillage.MODE_REEL, demande, "le mode demandé n'est pas le mode joué")
        with open(os.path.join(self.m.bin, "ssh")) as f:
            cale = f.read()
        if demande:
            self.assertIn("faux_sshd.py", cale, "mode réel : le faux ssh doit exécuter le VRAI portier")
            self.assertTrue(self.m.sante(), "mode réel : le VRAI service doit répondre sur le socket du monde")
            self.assertCode(self.m.ajouter("nord", "k", "v"), 0)
            self.assertIn("coffre/v1 ecrire infra/", self.m.serveur_git("log", "-1", "--format=%s"))
            # Le JOURNAL du service n'existe que chez le réel (la doublure n'en tient pas) : il
            # porte l'écriture qu'on vient de faire, au nom de l'appareil posé par le portier.
            evenements = []
            for base, _, fichiers in os.walk(os.path.join(self.m.serveur, "journal")):
                for nom in fichiers:
                    with open(os.path.join(base, nom)) as f:
                        evenements += [json.loads(l) for l in f if l.strip()]
            self.assertIn(("mac-mini", "ecrire", "infra", "ok"),
                          [(e["appareil"], e["action"], e["magasin"], e["statut"]) for e in evenements],
                          "mode réel : l'écriture doit figurer au journal du VRAI service")
        else:
            self.assertIn("faux_ssh.py", cale)
            self.assertIsNone(self.m.processus_service)

    @seulement_en_mode_reel("aucun portier ni service réel à garder")
    def test_mode_reel_ne_vise_que_le_monde(self):
        """En mode réel : la racine du portier (dont le DÉFAUT vise /mnt/cache/appdata/coffre, la
        production) et chaque chemin du service vivent dans les dossiers jetables du banc."""
        with open(outillage.PORTIER) as f:
            self.assertIn('RACINE="${COFFRE_PORTIER_RACINE:-/mnt/cache/appdata/coffre}"', f.read(),
                          "contrôle positif : le défaut du portier désigne bien la production")
        with open(self.m.config_sshd) as f:
            conf = json.load(f)
        self.assertEqual(conf["racine_portier"], self.m.serveur)
        self.assertTrue(self.m.serveur.startswith("/tmp/cofb-"), self.m.serveur)
        for cle in ("COFFRE_DEPOT", "COFFRE_SOCKET", "COFFRE_CONFIG", "COFFRE_JOURNAL"):
            self.assertTrue(self.m.env_service()[cle].startswith(self.m.serveur + "/"), cle)
        self.assertTrue(self.m.env_service()["HOME"].startswith(self.m.racine))
        with open(self.m.publieur_reel) as f:
            publieur = f.read()
        self.assertIn("COFFRE_DEPOT=%s/depot.git" % self.m.serveur, publieur)
        self.assertNotIn("/mnt/", publieur)
        self.assertEqual(self.m.env()["COFFRE_HOTE"], "root@doublure.invalid")

    def test_remote_et_age_du_contrat(self):
        """Le portier réel n'admet QUE `git-upload-pack '/coffre/depot.git'` : le remote d'un
        client DOIT finir par `:/coffre/depot.git`. Et le chiffrement passe par `age` (Go) :
        `rage` ajoute une stanza de « graisse » que le service refuserait."""
        from coffre_cli.gitoutil import Git
        self.assertEqual(Git(config.charger({"HOME": "/x", "COFFRE_HOTE": "root@h.exemple"})).url_distante(), "root@h.exemple:/coffre/depot.git")
        self.assertCode(self.m.ajouter("nord", "k", "v"), 0)
        self.assertIn("git-upload-pack '/coffre/depot.git'", self.m.argv_ssh())
        import subprocess
        version = subprocess.run([config.charger({"HOME": "/x"}).age, "--version"], capture_output=True).stdout.decode()
        self.assertRegex(version.strip(), r"^v1\.\d+\.\d+", "le binaire age par défaut doit être l'implémentation Go")

    def test_contrôle_positif_un_environnement_sans_outillage_vise_le_reel(self):
        """La garde doit POUVOIR rougir : sans l'outillage, les défauts désignent bien le réel."""
        brut = config.charger({"HOME": "/Users/alice"})
        self.assertEqual((brut.mode, brut.hote), (None, ""), "aucun défaut ne désigne un hôte (modes.py)")
        self.assertEqual(brut.ssh, "/usr/bin/ssh")
        self.assertTrue(brut.etat.startswith("/Users/alice/Library/Application Support/Coffre"))
        self.assertIsInstance(Monde(self.m.racine).env(), dict)
        self.assertTrue(os.path.isdir(self.m.home))


class ServiceQuiNeDemarrePas(unittest.TestCase):
    """Un `setUp` qui lève n'appelle jamais `tearDown` : un service de banc qui ne démarre pas
    laissait son monde (racine + /tmp/cofb-…) sur le disque — vécu le 2026-09-28 à 01:15."""

    @seulement_en_mode_reel("seul le service réel peut ne pas démarrer")
    def test_un_service_qui_ne_demarre_pas_ne_laisse_aucun_monde(self):
        from unittest import mock
        outillage.modele()  # construit AVANT la panne : c'est la copie qui doit échouer
        crees, origine = [], outillage.tempfile.mkdtemp

        def mkdtemp(*a, **k):
            chemin = origine(*a, **k)
            crees.append(chemin)
            return chemin

        with mock.patch.object(outillage.tempfile, "mkdtemp", mkdtemp), \
                mock.patch.object(outillage, "PYTHON_SERVICE", "/usr/bin/false"):
            with self.assertRaisesRegex(RuntimeError, "service réel de banc indisponible"):
                outillage.nouveau_monde()
        self.assertEqual(len(crees), 2, "la racine du monde et celle du service : %s" % crees)
        self.assertEqual([c for c in crees if os.path.exists(c)], [], "monde laissé sur le disque")


if __name__ == "__main__":
    unittest.main()
