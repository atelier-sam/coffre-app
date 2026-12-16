"""Le clone du Mac ne se fige JAMAIS en silence (R6) et les lectures marchent hors ligne.

« Hors ligne » = paquets PERDUS : un faux ssh qui ne répond jamais (et, variante, ignore SIGTERM),
pas un port fermé qui refuse en quelques millisecondes et n'exercerait jamais la borne.
"""
import json
import os
import time
import unittest

from tests.outillage import BancCoffre, sauter_en_mode_reel


def lire_etat(m):
    with open(os.path.join(m.etat, "etat.json")) as f:
        return json.load(f)


def ecrire_etat(m, **champs):
    d = lire_etat(m)
    d.update(champs)
    with open(os.path.join(m.etat, "etat.json"), "w") as f:
        json.dump(d, f)


class HorsLigne(BancCoffre):
    def setUp(self):
        super().setUp()
        self.m.poser_secrets({("nord", "k"): "locale"})

    def _lecture_bornee(self, etape):
        self.m.scenario(**{"upload-pack": [etape]})
        ecrire_etat(self.m, derniere_tentative_fetch=0)  # l'intervalle est écoulé : un fetch sera tenté
        t = time.monotonic()
        r = self.m.coffre("nord", "k", COFFRE_BORNE_FETCH="2", borne=180)  # un gel rougit, il ne pend pas
        duree = time.monotonic() - t
        self.assertCode(r, 0)
        self.assertEqual(r.sortie, b"locale\n")
        self.assertIn('"genre": "upload-pack"', self.m.argv_ssh(), "aucun fetch tenté : la borne n'a rien éprouvé")
        self.assertIn("borné", lire_etat(self.m)["derniere_erreur_fetch"])
        self.assertLess(duree, 40)
        return r

    @sauter_en_mode_reel("panne injectée par scénario : paquets perdus pendant le fetch")
    def test_paquets_perdus_lecture_locale_dans_la_borne(self):
        r = self._lecture_bornee({"type": "muet"})
        self.assertEqual(r.erreur, "", "un fetch raté de moins de 24 h ne doit rien dire sur stderr")

    @sauter_en_mode_reel("panne injectée par scénario : paquets perdus pendant le fetch")
    def test_paquets_perdus_sigterm_ignore_puis_sigkill(self):
        self._lecture_bornee({"type": "muet_sigterm"})

    def test_intervalle_de_fetch(self):
        self.assertCode(self.m.coffre("nord", "k"), 0)
        n = self.m.argv_ssh().count('"genre": "upload-pack"')
        self.assertCode(self.m.coffre("nord", "k"), 0)
        self.assertEqual(self.m.argv_ssh().count('"genre": "upload-pack"'), n,
                         "un second fetch dans l'intervalle de 30 s")

    @sauter_en_mode_reel("panne injectée par scénario : ssh injoignable")
    def test_fraicheur_plus_de_24h_avertit_sur_stderr(self):
        self.m.scenario(**{"upload-pack": ["injoignable"]})
        ecrire_etat(self.m, derniere_tentative_fetch=0, dernier_fetch_reussi=time.time() - 2 * 86400)
        r = self.m.coffre("nord", "k")
        self.assertCode(r, 0)
        self.assertEqual(r.sortie, b"locale\n")
        self.assertIn("48 h", r.erreur)

    @sauter_en_mode_reel("panne injectée par scénario : ssh injoignable")
    def test_clone_absent_et_service_injoignable_rend_3(self):
        import shutil
        shutil.rmtree(os.path.join(self.m.etat, "depot.git"))
        self.m.scenario(**{"upload-pack": ["injoignable"]})
        r = self.m.coffre("nord", "k")
        self.assertCode(r, 3)
        self.assertEqual(r.sortie, b"")


class CloneFige(BancCoffre):
    def setUp(self):
        super().setUp()
        self.m.poser_secrets({("nord", "k"): "v1"})

    def _verrou(self, age):
        chemin = os.path.join(self.m.etat, "depot.git", "refs", "remotes", "coffre", "main.lock")
        with open(chemin, "w") as f:
            f.write("0" * 40 + "\n")
        t = time.time() - age
        os.utime(chemin, (t, t))
        return chemin

    def _ecriture_d_un_autre_appareil(self):
        """Le serveur avance SANS que le clone le sache : seul un fetch qui met à jour la
        référence (donc qui passe le verrou) rend la nouvelle valeur."""
        from coffre_cli.ecriture import envoyer
        op = self.m.op_secret("nord", "k", "v2")
        self.assertIn(envoyer(self.m.contexte(), [op]).statut, (200, 201))
        ecrire_etat(self.m, derniere_tentative_fetch=0)

    def test_verrou_perime_nettoye(self):
        self._ecriture_d_un_autre_appareil()
        verrou = self._verrou(120)
        r = self.m.coffre("nord", "k")
        self.assertCode(r, 0)
        self.assertEqual(r.sortie, b"v2\n", "le verrou périmé a bloqué le fetch")
        self.assertFalse(os.path.exists(verrou), "verrou périmé laissé en place")

    def test_verrou_recent_respecte(self):
        self._ecriture_d_un_autre_appareil()
        verrou = self._verrou(5)
        r = self.m.coffre("nord", "k")
        self.assertCode(r, 0)
        self.assertEqual(r.sortie, b"v1\n", "lecture locale attendue (fetch bloqué par un verrou vivant)")
        self.assertTrue(os.path.exists(verrou), "un verrou récent (git peut tourner) ne se retire pas")

    @sauter_en_mode_reel("refus « dubious ownership » injecté par scénario (le portier réel pose safe.directory)")
    def test_proprietaire_refuse_signale_sans_bloquer(self):
        self.m.scenario(**{"upload-pack": ["proprietaire"]})
        ecrire_etat(self.m, derniere_tentative_fetch=0)
        r = self.m.coffre("nord", "k")
        self.assertCode(r, 0)
        self.assertIn("dubious ownership", lire_etat(self.m)["derniere_erreur_fetch"])
        r = self.m.coffre("diagnostic", "--hors-ligne")
        self.assertIn("dubious ownership", r.texte)

    def test_recul_du_serveur_alarme_etat_local_garde_ecritures_refusees(self):
        ancien = self.m.serveur_git("rev-parse", "main").strip()
        self.assertCode(self.m.ajouter("nord", "k", "v2", force=True), 0)
        self.m.serveur_git("update-ref", "refs/heads/main", ancien)  # restauration d'une sauvegarde
        ecrire_etat(self.m, derniere_tentative_fetch=0)
        r = self.m.coffre("nord", "k")
        self.assertCode(r, 0)
        self.assertEqual(r.sortie, b"v2\n", "le clone a reculé avec le serveur")
        self.assertIn("ALARME recul", r.erreur)
        r = self.m.ajouter("nord", "k", "v3", force=True)
        self.assertCode(r, 8)
        self.assertIn("recul", r.erreur)
        r = self.m.coffre("diagnostic", "--accepter-recul")
        self.assertIn("recul accepté", r.texte)
        self.assertNotIn("recul", lire_etat(self.m)["alarmes"])
        self.assertEqual(self.m.coffre("nord", "k").sortie, b"v1\n")

    def test_epingles_absentes_rend_8(self):
        os.unlink(os.path.join(self.m.etat, "epingles.json"))
        r = self.m.coffre("nord", "k")
        self.assertCode(r, 8)
        self.assertEqual(r.sortie, b"")


class Diagnostic(BancCoffre):
    def test_diagnostic_rapporte_sans_valeur(self):
        self.m.poser_secrets({("nord", "k"): "VALEUR-DIAG-3e1"})
        r = self.m.coffre("diagnostic", "--json")
        self.assertCode(r, 0)
        d = json.loads(r.sortie)
        self.assertTrue(d["clone"]["existe"])
        self.assertEqual(len(d["clone"]["tete"]), 40)
        self.assertTrue(all(v["egal"] for v in d["epingles"].values()))
        self.assertEqual(d["alarmes"], {})
        self.assertIn("python3", d["interpreteur"])
        self.assertNotIn(b"VALEUR-DIAG-3e1", r.sortie)

    @sauter_en_mode_reel("panne injectée par scénario : ssh injoignable")
    def test_diagnostic_rend_3_si_le_fetch_echoue(self):
        self.m.scenario(**{"upload-pack": ["injoignable"]})
        self.assertCode(self.m.coffre("diagnostic"), 3)


if __name__ == "__main__":
    unittest.main()
