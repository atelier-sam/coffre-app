"""QUI est le propriétaire du coffre (attribution.proprietaire) : les noms qu'un écrivain déclaré ne peut pas prendre.

Rien n'est écrit en dur dans le code : les noms réservés sont l'union du compte du système (identifiant, mots du nom
complet, débuts du prénom), du fichier `<état>/proprietaire.json` et de la signature effective. Ce que ces bancs tiennent :
- la configuration type d'un propriétaire installé (compte « Alice Martin », fichier qui déclare sa signature habituelle
  `al@mac-mini` et son surnom « al ») refuse tout ce qui se lirait « par lui », et accepte les autres noms ;
- SANS fichier, le compte suffit à refuser le prénom et ses diminutifs : la garde ne tombe pas faute de réglage ;
- l'environnement (COFFRE_AUTEUR) AJOUTE un nom, il n'en retire aucun : un agent qui pose sa propre variable ne libère
  pas le nom du propriétaire ;
- un fichier défectueux est un refus d'écrire, jamais un fichier ignoré ; root n'apporte aucun nom.
Le compte est INJECTÉ : le banc ne dépend pas du compte qui le joue.
"""
import json
import os
import tempfile
import unittest
from unittest import mock

from tests.outillage import BancCoffre  # noqa: F401,I001 — EN PREMIER : pose le chemin de lib/identite

from coffre_cli import attribution
from coffre_cli.codes import USAGE, ErreurCoffre

COMPTE = ("alicemartin", ("alice", "martin"))
SE_LISENT_COMME_ELLE = ("al", "Al", "AL", "al@mac-mini", "al@autre", " al", "(al)", "al (agent)", "al.agent", "al_x", "al/x",
                        "alice", "Alice Martin", "Alicé", "ali", "alic", "martin", "Martin/agent", "alicemartin", "toi",
                        "moi", "me", "Propriétaire", "owner")
AUTRES = ("alba-sync", "malice", "x/al", "claude/halo", "codex/projet", "mart", "marti", "aline", "meta/agent", "moine",
          "tois", "agent-mcp/halo")


class Base(unittest.TestCase):
    def setUp(self):
        self._dossier = tempfile.TemporaryDirectory()
        self.etat = self._dossier.name

    def tearDown(self):
        self._dossier.cleanup()

    def poser(self, contenu, mode=0o600):
        chemin = os.path.join(self.etat, attribution.NOM_FICHIER_PROPRIETAIRE)
        with open(chemin, "w") as f:
            f.write(contenu if isinstance(contenu, str) else json.dumps(contenu))
        os.chmod(chemin, mode)
        return chemin


class Reservation(Base):
    def test_un_proprietaire_installe_refuse_ce_qui_se_lit_comme_lui_et_accepte_le_reste(self):
        self.poser({"format": 1, "auteur": "al@mac-mini", "noms": ["al", "alice"]})
        p = attribution.proprietaire(None, self.etat, compte=COMPTE)
        self.assertEqual(p.auteur, "al@mac-mini", "sans COFFRE_AUTEUR, la signature est celle du fichier")
        for nom in SE_LISENT_COMME_ELLE:
            with self.subTest(nom=nom):
                self.assertTrue(p.ressemble(nom))
                with self.assertRaises(ErreurCoffre) as c:
                    attribution.declaree(nom, "un motif réel", p)
                self.assertEqual(c.exception.code, USAGE)
                self.assertIn("l'identité du propriétaire se prouve", c.exception.message)
        for nom in AUTRES:
            with self.subTest(nom=nom):
                self.assertFalse(p.ressemble(nom))
                self.assertEqual(attribution.declaree(nom, "un motif réel", p).auteur, nom.strip())

    def test_sans_fichier_le_compte_suffit_a_garder_le_prenom_et_ses_diminutifs(self):
        p = attribution.proprietaire(None, self.etat, compte=COMPTE)
        self.assertEqual(p.auteur, attribution.AUTEUR_DE_REPLI,
                         "sans variable ni fichier : la même signature sur tous les appareils, pas le compte")
        for nom in ("alice", "ali", "alic", "Alice Martin", "martin", "alicemartin", "toi"):
            with self.subTest(nom=nom):
                self.assertTrue(p.ressemble(nom))
        # Un surnom qui n'est pas un début du prénom ne se devine pas : c'est le rôle du fichier.
        self.assertFalse(p.ressemble("al"))
        # Le nom de famille n'a pas de diminutif : un agent « mart… » n'est pas refusé pour autant.
        self.assertFalse(p.ressemble("mart/agent"))

    def test_l_environnement_ajoute_un_nom_mais_n_en_retire_aucun(self):
        self.poser({"format": 1, "auteur": "al@mac-mini", "noms": ["al"]})
        for auteur_env in ("agent/x", "claude@ailleurs", "x"):
            with self.subTest(auteur_env=auteur_env):
                p = attribution.proprietaire(auteur_env, self.etat, compte=COMPTE)
                self.assertEqual(p.auteur, auteur_env, "la signature effective suit COFFRE_AUTEUR, comme avant")
                for nom in ("al", "al@mac-mini", "alice", "ali", auteur_env):
                    self.assertTrue(p.ressemble(nom), nom)
        p = attribution.proprietaire("bob@mac", self.etat, compte=COMPTE)
        self.assertTrue(p.ressemble("bob"), "la partie avant @ de la signature effective est réservée aussi")

    def test_un_nom_du_fichier_se_lit_comme_une_tete_d_auteur(self):
        """Plié, sans ponctuation en bordure : « (Zoé) » réserve « zoe », que l'auteur l'écrive avec ou sans accent."""
        self.poser({"format": 1, "noms": ["  (Zoé) ", "!!!"]})
        p = attribution.proprietaire(None, self.etat, compte=(None, ()))
        for nom in ("zoe", "Zoé", "ZOE (agent)", "zoe/x"):
            self.assertTrue(p.ressemble(nom), nom)
        self.assertFalse(p.ressemble("zoey"))
        self.assertNotIn("", p.noms, "un nom sans lettre ni chiffre ne réserve rien (et surtout pas tout)")

    def test_ni_variable_ni_fichier_ni_compte(self):
        p = attribution.proprietaire(None, self.etat, compte=(None, ()))
        self.assertEqual(p.auteur, attribution.AUTEUR_DE_REPLI)
        self.assertTrue(p.ressemble("proprietaire"))
        self.assertFalse(p.ressemble("claude/halo"))

    def test_root_n_apporte_aucun_nom(self):
        with mock.patch.object(attribution.os, "getuid", return_value=0):
            self.assertEqual(attribution.compte_du_systeme(), (None, ()))

    def test_un_compte_de_service_sans_nom_complet_n_apporte_aucun_nom(self):
        """Un compte de conteneur (`banc`, sans nom complet) réserverait « banc » et refuserait le client MCP « banc »."""
        import pwd
        faux = mock.Mock(pw_name="banc", pw_gecos="")
        with mock.patch.object(attribution.os, "getuid", return_value=20612), \
                mock.patch.object(pwd, "getpwuid", return_value=faux):
            self.assertEqual(attribution.compte_du_systeme(), (None, ()))
        personne = mock.Mock(pw_name="alicemartin", pw_gecos="Alice Martin,,,")
        with mock.patch.object(attribution.os, "getuid", return_value=501), \
                mock.patch.object(pwd, "getpwuid", return_value=personne):
            self.assertEqual(attribution.compte_du_systeme(), ("alicemartin", ("alice", "martin")),
                             "contrôle positif : le compte d'une personne apporte son identifiant et son nom")


class FichierDefectueux(Base):
    def test_tout_defaut_est_un_refus_d_ecrire_jamais_un_oubli(self):
        cas = [({"format": 1, "noms": ["al"]}, 0o644, "600"), ("{pas du json", 0o600, "JSON"),
               ({"format": 2}, 0o600, "format"), ({"format": 1, "inconnu": "x"}, 0o600, "clés connues"),
               ({"format": 1, "noms": "al"}, 0o600, "noms"), ({"format": 1, "noms": ["a\nb"]}, 0o600, "noms"),
               ({"format": 1, "noms": ["x"] * 33}, 0o600, "noms"), ({"format": 1, "auteur": ""}, 0o600, "auteur"),
               ({"format": 1, "auteur": 5}, 0o600, "auteur")]
        for contenu, mode, raison in cas:
            with self.subTest(contenu=str(contenu)[:40], mode=oct(mode)):
                self.poser(contenu, mode)
                p = attribution.proprietaire(None, self.etat, compte=COMPTE)
                self.assertIsNotNone(p.refus)
                self.assertIn(raison, p.refus)
                with self.assertRaises(ErreurCoffre) as c:
                    attribution.declaree("claude/halo", "un motif réel", p)
                self.assertIn(attribution.NOM_FICHIER_PROPRIETAIRE, c.exception.message)
                # Le compte garde ses noms même quand le fichier est refusé.
                self.assertTrue(p.ressemble("alice"))

    def test_controle_positif_le_meme_fichier_en_mode_600_passe(self):
        self.poser({"format": 1, "noms": ["al"]})
        p = attribution.proprietaire(None, self.etat, compte=COMPTE)
        self.assertIsNone(p.refus)
        self.assertEqual(attribution.declaree("claude/halo", "un motif réel", p).auteur, "claude/halo")

    def test_un_lien_n_est_pas_suivi(self):
        cible = os.path.join(self.etat, "ailleurs.json")
        with open(cible, "w") as f:
            json.dump({"format": 1, "noms": ["al"]}, f)
        os.chmod(cible, 0o600)
        os.symlink(cible, os.path.join(self.etat, attribution.NOM_FICHIER_PROPRIETAIRE))
        p = attribution.proprietaire(None, self.etat, compte=COMPTE)
        self.assertIn("lien", p.refus or "")


if __name__ == "__main__":
    unittest.main()
