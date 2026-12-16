"""Contrat de lecture `coffre <service> <champ>` tenu À L'OCTET (API.md § 4, R17, R21).

stdout = la valeur privée de TOUTES ses fins de ligne finales, puis exactement un `\\n` ; rien
d'autre sur stdout ; stderr VIDE sur une lecture nominale ; 1 si absent ; 2 si le nom est hors du
jeu canonique ; aucune interaction ; jamais `perso` par cette forme.
"""
import json
import os
import unittest

from tests.outillage import BancCoffre, ci, sauter_en_mode_reel


class ContratALOctet(BancCoffre):
    CAS = {
        ("octet", "simple"): ("s3cret", b"s3cret\n"),
        ("octet", "fin_ligne"): ("s3cret\n", b"s3cret\n"),
        ("octet", "fins_mixtes"): ("abc\r\n\n", b"abc\n"),
        ("octet", "multi"): ("a\nb", b"a\nb\n"),
        ("octet", "env_entier"): ("A=1\nB='x y'\n# c\n", b"A=1\nB='x y'\n# c\n"),
        ("octet", "vide"): ("", b"\n"),
        ("octet", "entier_devenu_texte"): ("5432", b"5432\n"),
        ("octet", "unicode"): ("é🔑 ", "é🔑 \n".encode("utf-8")),
        ("octet", "espaces_bords"): ("  x  ", b"  x  \n"),
        ("octet", "cr_interne"): ("a\rb", b"a\rb\n"),
    }

    def test_chaque_forme_a_l_octet_et_stderr_vide(self):
        self.m.poser_secrets({k: v for k, (v, _) in self.CAS.items()})
        for (service, champ), (_, attendu) in self.CAS.items():
            r = self.m.coffre(service, champ)
            self.assertCode(r, 0, champ)
            self.assertEqual(r.sortie, attendu, champ)
            self.assertEqual(r.erreur, "", "stderr doit rester vide sur une lecture nominale (%s)" % champ)
            self.assertEqual(r.sortie, ci.sortie_lecture(self.CAS[(service, champ)][0]))

    def test_absent_rend_1_et_rien_sur_stdout(self):
        self.m.poser_secrets({("nord", "postgres_password"): "x"})
        for args in (("nord", "inexistant"), ("service_inexistant", "champ")):
            r = self.m.coffre(*args)
            self.assertCode(r, 1, str(args))
            self.assertEqual(r.sortie, b"")

    def test_une_lecture_se_releve_sans_nom_ni_valeur(self):
        """Le relevé (`coffre lectures`) dit quelle entrée et quand, par son identifiant opaque seulement."""
        self.m.poser_secrets({("nord", "postgres_password"): "valeur-relevee"})
        self.assertCode(self.m.coffre("nord", "postgres_password"), 0)
        self.assertCode(self.m.coffre("nord", "inexistant"), 1)
        r = self.m.coffre("lectures")
        self.assertCode(r, 0)
        lues = json.loads(r.sortie)
        self.assertEqual([x["id"] for x in lues], [self.m.id_secret("nord", "postgres_password")], "une absence ne compte pas")
        for mot in (b"nord", b"postgres", b"valeur-relevee"):
            self.assertNotIn(mot, r.sortie)

    def test_nom_hors_jeu_canonique_rend_2(self):
        for args in (("nes os", "x"), ("nord", "a/b"), ("nord", "")):
            r = self.m.coffre(*args)
            self.assertCode(r, 2, str(args))
            self.assertEqual(r.sortie, b"")

    def test_casse_canonique_un_seul_compte(self):
        self.m.poser_secrets({("nord", "postgres_password"): "v"})
        r = self.m.coffre("NORD", "Postgres_Password")
        self.assertCode(r, 0)
        self.assertEqual(r.sortie, b"v\n")

    def test_lit_serveur_apres_infra(self):
        op = self.m.op_secret("agent", "jeton", "dans-serveur", magasin="serveur")
        self.assertIn(self.m.envoyer([op]), (200, 201))
        r = self.m.coffre("agent", "jeton")
        self.assertCode(r, 0)
        self.assertEqual(r.sortie, b"dans-serveur\n")

    def test_jamais_perso_par_cette_forme(self):
        """Une entrée posée dans perso/ AU CHEMIN de l'id du secret (seul un serveur le peut)
        n'est jamais lue par `coffre <svc> <champ>` : la forme ne regarde qu'infra et serveur."""
        self.m.poser_secrets({("autre", "x"): "y"})
        id_ = self.m.id_secret("nord", "perso_piege")
        blob = self.m.op_secret("nord", "perso_piege", "valeur-piege").age
        tete = self.m.commit_serveur({ci.chemin("perso", id_): blob})
        r = self.m.coffre("nord", "perso_piege", COFFRE_INTERVALLE_FETCH="0.001")
        # contrôle positif : le clone a BIEN reçu l'entrée piégée (sinon « absent » ne prouve rien)
        import json as _json
        diag = _json.loads(self.m.coffre("diagnostic", "--json", "--hors-ligne").sortie)
        self.assertEqual(diag["clone"]["tete"], tete, "le clone n'a pas reçu l'entrée piégée : le banc ne prouve rien")
        self.assertCode(r, 1, "perso lu par <svc> <champ>")
        self.assertNotIn(b"valeur-piege", r.sortie)

    def test_aucune_interaction_stdin_ignore(self):
        self.m.poser_secrets({("nord", "k"): "v"})
        r = self.m.coffre("nord", "k", entree=b"ceci ne doit pas etre lu\n")
        self.assertCode(r, 0)
        self.assertEqual(r.sortie, b"v\n")

    def test_presse_papier_seulement_si_demande(self):
        self.m.poser_secrets({("nord", "k"): "valeur-pp\n"})
        r = self.m.coffre("nord", "k")  # stdout capturé : pas de presse-papier
        self.assertFalse(os.path.exists(self.m.presse_papier))
        r = self.m.coffre("nord", "k", COFFRE_NO_CLIP="", COFFRE_CLIP="1")
        self.assertCode(r, 0)
        self.assertEqual(r.sortie, b"valeur-pp\n")
        with open(self.m.presse_papier, "rb") as f:
            self.assertEqual(f.read(), b"valeur-pp", "presse-papier : la valeur sans fin de ligne")
        self.assertIn("presse-papier", r.erreur)

    def test_aide_sans_valeur(self):
        self.m.poser_secrets({("nord", "k"): "valeur-dans-aide-interdite"})
        r = self.m.coffre("help")
        self.assertCode(r, 0)
        self.assertNotIn(b"valeur-dans-aide-interdite", r.sortie)
        self.assertIn(b"coffre <service> <champ>", r.sortie)



class AbsenceRenseignee(BancCoffre):
    """Une absence affirme quelque chose : « supprimé » n'est pas « jamais existé », et les deux
    appellent des gestes différents. Le code reste 1 et stdout vide : seul stderr le dit."""

    MESSAGE = "a existé, supprimé au commit %s ; l'historique garde ses versions"

    def test_supprime_dit_le_commit_de_la_suppression(self):
        m = self.m
        m.poser_secrets({("nord", "k"): "v"})
        self.assertCode(m.coffre("delete", "--target", "pro", "--id", m.id_secret("nord", "k"), "--par-moi"), 0)
        suppression = m.serveur_git("rev-parse", "main").strip()
        r = m.coffre("nord", "k")
        self.assertCode(r, 1, "supprimé")
        self.assertEqual(r.sortie, b"")
        self.assertIn(self.MESSAGE % suppression[:12], r.erreur, "l'absence doit dire la suppression")
        # jamais existé : l'absence simple, rien de plus
        r = m.coffre("nord", "jamais_ecrit")
        self.assertCode(r, 1)
        self.assertEqual(r.sortie, b"")
        self.assertIn("nord.jamais_ecrit absent", r.erreur)
        self.assertNotIn("a existé", r.erreur, "une entrée jamais écrite n'a pas d'historique")

    @sauter_en_mode_reel("le fetch d'après écriture échoue par scénario du faux ssh")
    def test_suppression_acquittee_pas_encore_recue_est_dite(self):
        """La suppression est acquittée, mais le clone ne l'a pas reçue (fetch d'après écriture ET
        fetch de la lecture en échec) : l'entrée est absente par l'écriture en attente, et c'est
        cette suppression-là, par son commit, qui est dite."""
        m = self.m
        m.poser_secrets({("nord", "k"): "v"})
        m.scenario(**{"upload-pack": ["normal", "injoignable", "injoignable"]})
        self.assertCode(m.coffre("delete", "--target", "pro", "--id", m.id_secret("nord", "k"), "--par-moi"), 0)
        suppression = m.serveur_git("rev-parse", "main").strip()
        r = m.coffre("nord", "k")
        self.assertCode(r, 1, "supprimé, même avant d'être reçu")
        self.assertEqual(r.sortie, b"")
        self.assertIn(self.MESSAGE % suppression[:12], r.erreur, "l'absence doit dire la suppression en attente")

    def _deplacer_vers_serveur(self, service: str, champ: str) -> str:
        """{suppression infra/X, écriture serveur/X} en UN lot, `precedent_id` posé (FORMAT § 7)."""
        from coffre_cli import entrees
        from coffre_cli.depot import Lecteur
        from coffre_cli.ecriture import Operation, construire_put
        ctx = self.m.contexte()
        ctx.preparer_ecriture()
        id_, magasin, champs = Lecteur(ctx).trouver_secret(service, champ)
        self.assertEqual(magasin, "infra")
        e = entrees.version(entrees.reprendre(champs), "alice@banc", champs["_blob"], precedent_id=id_)
        ops = [Operation("delete", "infra", id_, champs["_blob"]),
               construire_put(ctx, "serveur", id_, e, ctx.cles_secret(), "absent")]
        self.assertEqual(self.m.envoyer(ops), 200)
        return id_

    def test_deplacement_vers_serveur_ne_le_declenche_pas(self):
        m = self.m
        m.poser_secrets({("nord", "k"): "v"})
        id_ = self._deplacer_vers_serveur("nord", "k")
        self.assertIn("coffre/v1 deplacer serveur/", m.serveur_git("log", "-1", "--format=%s"),
                      "contrôle positif : c'est bien un déplacement")
        deplacement = m.serveur_git("rev-parse", "main").strip()
        r = m.coffre("nord", "k")
        self.assertCode(r, 0, "une entrée déplacée vers serveur se lit")
        self.assertEqual(r.sortie, b"v\n")
        self.assertNotIn("a existé", r.erreur, "un déplacement n'est pas une suppression")
        # déplacée PUIS supprimée : c'est la suppression la plus récente qui est nommée
        self.assertCode(m.coffre("delete", "--target", "pro", "--id", id_, "--par-moi"), 0)
        suppression = m.serveur_git("rev-parse", "main").strip()
        r = m.coffre("nord", "k")
        self.assertCode(r, 1)
        self.assertEqual(r.sortie, b"")
        self.assertIn(self.MESSAGE % suppression[:12], r.erreur, "la suppression la plus récente doit être nommée")
        self.assertNotIn(deplacement[:12], r.erreur)

if __name__ == "__main__":
    unittest.main()
