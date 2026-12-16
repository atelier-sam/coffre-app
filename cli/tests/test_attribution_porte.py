"""Revue AVAL R1 et R20 : la porte APPAREIL n'écrit JAMAIS au nom de l'utilisateur.

Contexte : depuis la chaîne d'autorités, un appareil approuvé SANS enclave lit et écrit le perso par `cles/site.age`
(porte appareil, FORMAT § 12). La règle du 27/11 (« obligatoire d'avoir un nom et un motif, sauf quand c'est moi ») ne
tenait qu'à la porte : la porte appareil rendait une clé perso, donc `attribution.resoudre` y voyait « l'utilisateur ». Ce que ces
bancs prouvent, chacun par le CAS :
- sans session ni enclave, une écriture sans `--auteur` ET `--motif` est refusée (2) AVANT toute lecture, sur CHAQUE chemin
  (`site-add`, `set --target perso`, `add --par-moi`, `rechiffrer`) ; `--par-moi` n'y prouve rien ;
- le contrôle positif : la même écriture déclarée passe, et ce qui est scellé est le nom DÉCLARÉ, jamais la signature du propriétaire ;
- la session ne vaut preuve de l'utilisateur que si sa clé est la clé de COFFRE perso, pas celle d'un appareil du registre ;
- R20 : un dossier courant supprimé ne fait pas planter une écriture déclarée (le lieu perd son `cwd`, rien d'autre).
"""
import json
import os
import shutil
import tempfile
import types
import unittest

from tests.outillage import materiau  # EN PREMIER : pose le chemin de lib/identite

from coffre_cli.codes import INTEGRITE, USAGE
from tests.test_portes import AVERTISSEMENT_APPAREIL, Base

AGENT = ("--auteur", "claude/essai", "--motif", "essai de la porte appareil")


class PorteAppareilSansProprietaire(Base):
    def setUp(self):
        super().setUp()
        self.fonder()
        self.ecrire_au_mac("https://ex.fr/a", "alice", b"mdp-1")

    def sans(self, *args, entree=b"", **env):
        return self.m.coffre(*args, entree=entree, COFFRE_INTERVALLE_FETCH="0.001", **self.sans_enclave(**env))

    def journal(self):
        r = self.m.coffre("journal", COFFRE_INTERVALLE_FETCH="0.001")
        self.assertCode(r, 0, "journal")
        return json.loads(r.sortie)

    def nombre_de_comptes(self):
        r, comptes = self.comptes()
        self.assertCode(r, 0)
        return len(comptes)

    def test_site_add_par_la_porte_appareil_sans_attribution_est_refuse_et_n_ecrit_rien(self):
        avant = self.journal()
        r = self.sans("site-add", "--url", "https://autre.fr", "--user", "alice", "--pass-stdin", entree=b"mdp-2")
        self.assertCode(r, USAGE, "porte appareil sans --auteur/--motif")
        self.assertIn("--auteur", r.erreur)
        self.assertNotIn(AVERTISSEMENT_APPAREIL, r.erreur, "refusé AVANT d'ouvrir la porte appareil")
        self.assertEqual(self.journal(), avant, "rien n'a été écrit")
        # Contrôle positif : déclarée, la même écriture passe et porte le nom DÉCLARÉ, pas celui de l'utilisateur.
        r = self.sans("site-add", "--url", "https://autre.fr", "--user", "alice", "--pass-stdin", *AGENT, entree=b"mdp-2")
        self.assertCode(r, 0, "contrôle positif : écriture déclarée par la porte appareil")
        e = self.journal()[0]
        self.assertEqual((e["auteur"], e["par_moi"], e["motif"]), ("claude/essai", False, "essai de la porte appareil"))
        self.assertNotIn("alice@", json.dumps(e), "jamais l'identité du propriétaire")

    def test_set_perso_par_la_porte_appareil_sans_attribution_est_refuse(self):
        i = json.loads(self.sans("logins", "--target", "perso").sortie)[0]["id"]
        r = self.sans("set", "--target", "perso", "--id", i, "--field", "password", "--value-stdin", entree=b"nouveau")
        self.assertCode(r, USAGE, "set perso sans attribution par la porte appareil")
        self.assertEqual(self.sans("reveal", "--target", "perso", "--id", i).sortie, b"mdp-1\n", "rien n'a été modifié")
        r = self.sans("set", "--target", "perso", "--id", i, "--field", "password", "--value-stdin", *AGENT, entree=b"nouveau")
        self.assertCode(r, 0, "contrôle positif : déclaré")

    def test_par_moi_ne_prouve_rien_par_la_porte_appareil(self):
        """`add --par-moi` ouvrait la porte appareil et signait « l'utilisateur » ; `set --par-moi` de même."""
        r = self.sans("add", "api", "token", "--from-stdin", "--par-moi", entree=b"V1")
        self.assertCode(r, USAGE, "add --par-moi sans enclave")
        i = json.loads(self.sans("logins", "--target", "perso").sortie)[0]["id"]
        r = self.sans("set", "--target", "perso", "--id", i, "--field", "password", "--value-stdin", "--par-moi",
                      entree=b"nouveau")
        self.assertCode(r, USAGE, "set --par-moi sans enclave")
        r = self.sans("add", "api", "token", "--from-stdin", *AGENT, entree=b"V1")
        self.assertCode(r, 0, "contrôle positif : add déclaré")

    def test_rechiffrer_par_la_porte_appareil_exige_l_attribution(self):
        avant = self.journal()
        r = self.sans("rechiffrer", "perso", "--tout")
        self.assertCode(r, USAGE, "rechiffrer sans attribution par la porte appareil")
        self.assertEqual(self.journal(), avant, "rien n'a été rechiffré")
        r = self.sans("rechiffrer", "perso", "--tout", *AGENT)
        self.assertCode(r, 0, "contrôle positif : rechiffrer déclaré")
        h = json.loads(self.sans("history", "--target", "perso", "--id",
                                 json.loads(self.sans("logins", "--target", "perso").sortie)[0]["id"]).sortie)
        self.assertEqual((h[0]["auteur"], h[0]["par_moi"]), ("claude/essai", False), "la version rechiffrée porte l'agent")

    def test_delete_perso_exige_l_attribution_par_la_porte_appareil(self):
        """R8 : `delete` n'avait ni auteur ni motif (incohérent avec add/set). Refus AVANT toute lecture, entrée intacte ;
        déclaré, la suppression passe et DIT par qui et pourquoi (le commit, lui, porte l'appareil : FORMAT § 8)."""
        i = json.loads(self.sans("logins", "--target", "perso").sortie)[0]["id"]
        r = self.sans("delete", "--target", "perso", "--id", i)
        self.assertCode(r, USAGE, "delete perso sans attribution par la porte appareil")
        self.assertIn("--auteur", r.erreur)
        self.assertEqual(self.nombre_de_comptes(), 1, "rien n'a été supprimé")
        r = self.sans("delete", "--target", "perso", "--id", i, "--par-moi")
        self.assertCode(r, USAGE, "--par-moi ne prouve rien par la porte appareil")
        self.assertEqual(self.nombre_de_comptes(), 1)
        r = self.sans("delete", "--target", "perso", "--id", i, *AGENT)
        self.assertCode(r, 0, "contrôle positif : suppression déclarée")
        self.assertIn("claude/essai", r.erreur)
        self.assertIn("essai de la porte appareil", r.erreur)
        self.assertEqual(self.nombre_de_comptes(), 0)

    def test_delete_pro_exige_l_attribution_ou_la_preuve_du_proprietaire(self):
        m = self.m
        m.poser_secrets({("nord", "k"): "v"})
        i = m.id_secret("nord", "k")
        r = m.coffre("delete", "--target", "pro", "--id", i, COFFRE_INTERVALLE_FETCH="0.001")
        self.assertCode(r, USAGE, "delete pro sans attribution ni --par-moi")
        self.assertEqual(m.coffre("nord", "k", COFFRE_INTERVALLE_FETCH="0.001").sortie, b"v\n", "rien n'a été supprimé")
        r = m.coffre("delete", "--target", "pro", "--id", i, "--auteur", "alice", "--motif", "je me fais passer pour le propriétaire",
                     COFFRE_INTERVALLE_FETCH="0.001")
        self.assertCode(r, USAGE, "un nom qui se lit « le propriétaire » (alice@banc) se prouve, il ne se déclare pas")
        r = m.coffre("delete", "--target", "pro", "--id", i, *AGENT, COFFRE_INTERVALLE_FETCH="0.001")
        self.assertCode(r, 0, "contrôle positif : suppression déclarée")
        self.assertIn("claude/essai", r.erreur)
        self.assertCode(m.coffre("nord", "k", COFFRE_INTERVALLE_FETCH="0.001"), 1)

    def test_l_enclave_garde_le_proprietaire_sans_attribution(self):
        """Contrôle positif de la règle : la porte ENCLAVE prouve toujours l'utilisateur (invite), rien n'est exigé de lui."""
        r = self.m.coffre("site-add", "--url", "https://autre.fr", "--user", "alice", "--pass-stdin", entree=b"mdp-2",
                          COFFRE_INTERVALLE_FETCH="0.001")
        self.assertCode(r, 0)
        e = self.journal()[0]
        self.assertTrue(e["par_moi"], "le propriétaire, prouvé par l'enclave")


class SessionLieeALaCleDeCoffre(Base):
    """La session de Coffre.app vaut preuve de l'utilisateur : sa clé est la clé de COFFRE perso. `perso/.age-recipients` porte
    aussi les clés des appareils `lire:perso` (I9) ; une clé d'appareil n'a pas à ouvrir une session."""

    def setUp(self):
        super().setUp()
        self.fonder()
        self.ecrire_au_mac("https://ex.fr/a", "alice", b"mdp-1")
        self.clair = self.m.cles_perso_en_clair()

    def materiau(self, cle):
        return materiau(self.m.epingle(), cle, self.clair["k_site"])

    def test_la_cle_d_un_appareil_n_ouvre_pas_une_session(self):
        appareil = self.m.prive(os.path.join(self.m.etat, "cle-infra.txt"))
        r = self.m.par_session(self.materiau(appareil), "site-add", "--url", "https://faux.fr", "--user", "x",
                               "--pass-stdin", entree=b"p", COFFRE_INTERVALLE_FETCH="0.001")
        self.assertCode(r, INTEGRITE, "une clé d'appareil ne vaut pas la clé de coffre perso")
        self.assertIn("appareil", r.erreur)
        self.assertEqual(r.sortie, b"")
        r, comptes = self.comptes()
        self.assertEqual([c["url"] for c in comptes], ["https://ex.fr/a"], "rien n'a été écrit")

    def test_la_cle_de_coffre_perso_ouvre_toujours_la_session(self):
        r = self.m.par_session(self.materiau(self.clair["cle_coffre_perso"]), "site-add", "--url", "https://vrai.fr",
                               "--user", "x", "--pass-stdin", entree=b"p", COFFRE_INTERVALLE_FETCH="0.001")
        self.assertCode(r, 0, "contrôle positif : la vraie clé de coffre perso")


class DossierCourantSupprime(unittest.TestCase):
    """R20 : `lieu_de_l_ecrivain` ne doit jamais bloquer l'écriture (sa propre docstring)."""

    def setUp(self):
        self.ancien = os.getcwd()
        self.racine = tempfile.mkdtemp(prefix="coffre-cwd-banc-")
        self.config = types.SimpleNamespace(ps="/bin/ps")

    def tearDown(self):
        os.chdir(self.ancien)
        shutil.rmtree(self.racine, ignore_errors=True)

    def test_le_cwd_supprime_ne_fait_pas_planter_et_n_est_pas_dans_le_lieu(self):
        from coffre_cli.contexte import lieu_de_l_ecrivain
        os.chdir(self.racine)
        self.assertEqual(lieu_de_l_ecrivain(self.config)["cwd"], os.path.realpath(self.racine),
                         "contrôle positif : le dossier courant existe")
        os.rmdir(self.racine)  # le dossier courant du processus n'existe plus
        lieu = lieu_de_l_ecrivain(self.config)
        self.assertNotIn("cwd", lieu)


if __name__ == "__main__":
    unittest.main()
