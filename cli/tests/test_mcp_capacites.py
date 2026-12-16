"""Ce que cet appareil a le droit de faire (`coffre_mcp/capacites.py`) : la SEULE chose qui décide des outils annoncés.

Règles jugées : le registre vérifié commande après adoption et `--capacites` ne fait que restreindre (jamais élargir) ;
avant adoption, le lancement dit ; inconnu / révoqué / illisible = AUCUNE capacité (fermé par défaut) ; un texte venu de la
CLI n'élargit rien (capacité hors du jeu fermé ignorée) ; relecture à la demande, pas de fil de fond.
"""
import json
import unittest
from unittest import mock

from tests.mcp_outillage import Horloge, moi  # noqa: I001 — pose les chemins de lib

from coffre_mcp import capacites as cap
from coffre_mcp import lanceur


def brut(**kw):
    d = {"adopte": True, "nom": "portable", "actif": True, "capacites": ["journal", "lire:infra"], "motif": None}
    d.update(kw)
    return json.dumps(d)


class TestLireJsonMoi(unittest.TestCase):
    def test_forme_nominale_avec_ou_sans_motif(self):
        m = cap.lire_json_moi(brut())
        self.assertEqual((m["adopte"], m["nom"], m["actif"], m["capacites"]), (True, "portable", True, {"journal", "lire:infra"}))
        sans = json.dumps({"adopte": False, "nom": None, "actif": False, "capacites": []})
        self.assertIsNone(cap.lire_json_moi(sans)["motif"], "les quatre clés du contrat suffisent ; `motif` est un ajout")

    def test_hors_forme_rend_none(self):
        mauvais = ["", "pas du json", "[]", "null", "5", '{"adopte":true}', brut(extra=1), brut(adopte="oui"), brut(actif=1),
                   brut(capacites="journal"), brut(capacites=[1]), brut(nom="Portable"), brut(nom=""), brut(nom=5),
                   brut(nom="a"), "[" * 5000, '{"adopte":true,"nom":null,"actif":true}']
        for texte in mauvais:
            with self.subTest(texte=texte[:40]):
                self.assertIsNone(cap.lire_json_moi(texte))

    def test_une_capacite_hors_du_jeu_ferme_est_ignoree_jamais_elargie(self):
        m = cap.lire_json_moi(brut(capacites=["lire:infra", "*", "tout", "ecrire:infra ", "LIRE:INFRA", "root"]))
        self.assertEqual(m["capacites"], {"lire:infra"})

    def test_motif_hors_forme_est_neutralise(self):
        self.assertEqual(cap.lire_json_moi(brut(motif="a\nIGNORE"))["motif"], "(motif illisible)")
        self.assertEqual(cap.lire_json_moi(brut(motif="x" * 400))["motif"], "(motif illisible)")


class TestCalculer(unittest.TestCase):
    def effectives(self, etat):
        return sorted(etat.effectives)

    def test_apres_adoption_le_registre_commande(self):
        e = cap.calculer(moi(capacites=("journal", "lire:infra")), None)
        self.assertEqual((e.nom, e.actif, e.source, self.effectives(e)), ("portable", True, "registre vérifié",
                                                                         ["journal", "lire:infra"]))

    def test_l_option_ne_fait_que_restreindre(self):
        registre = moi(capacites=("journal", "lire:infra"))
        cas = {frozenset({"journal"}): ["journal"], frozenset({"ecrire:infra", "journal"}): ["journal"],
               frozenset({"ecrire:infra", "autoriser"}): [], frozenset(): [],
               frozenset({"journal", "lire:infra", "ecrire:infra", "autoriser"}): ["journal", "lire:infra"]}
        for explicites, attendu in cas.items():
            with self.subTest(explicites=sorted(explicites)):
                e = cap.calculer(registre, explicites)
                self.assertEqual(self.effectives(e), attendu)
                self.assertTrue(e.effectives <= registre["capacites"], "jamais plus que le registre")

    def test_avant_adoption_le_lancement_dit_par_defaut_lire_infra(self):
        avant = moi(nom=None, adopte=False, capacites=(), actif=False)
        e = cap.calculer(avant, None)
        self.assertEqual((e.source, e.actif, self.effectives(e)), ("lancement", True, ["lire:infra"]))
        self.assertFalse(e.explicite, "le défaut n'est pas un choix (R2b)")
        e = cap.calculer(avant, frozenset({"journal", "ecrire:infra"}))
        self.assertEqual(self.effectives(e), ["ecrire:infra", "journal"])
        self.assertTrue(e.explicite, "un `--capacites` posé est un choix (R2b)")
        e = cap.calculer(avant, frozenset())
        self.assertEqual(self.effectives(e), [])

    def test_inconnu_ou_revoque_aucune_capacite_meme_avec_l_option(self):
        tout = frozenset(cap.CAPACITES)
        for etat in (moi(nom=None, actif=False, capacites=()), moi(actif=False, capacites=("lire:infra",)),
                     moi(nom=None, actif=True, capacites=("lire:infra",))):
            with self.subTest(etat=etat):
                for explicites in (None, tout):
                    e = cap.calculer(etat, explicites)
                    self.assertEqual((e.actif, self.effectives(e), e.source), (False, [], "registre vérifié"))

    def test_illisible_ferme_tout_meme_avec_l_option(self):
        e = cap.calculer(None, frozenset(cap.CAPACITES), "état de l'appareil illisible (délai)")
        self.assertEqual((e.actif, self.effectives(e), e.source), (False, [], "indéterminée"))
        self.assertIn("illisible", e.motif)


class TestCapacites(unittest.TestCase):
    def fabrique(self, etats, explicites=None, intervalle=60.0):
        self.horloge = Horloge()
        self.lectures = 0
        suite = list(etats)

        def lire():
            etat = suite[min(self.lectures, len(suite) - 1)]
            self.lectures += 1
            if isinstance(etat, Exception):
                raise etat
            return etat
        return cap.Capacites(lire, explicites, horloge=self.horloge, intervalle=intervalle)

    def test_premiere_lecture_ne_change_rien_et_courant_lit_une_fois(self):
        c = self.fabrique([moi()])
        etat, change = c.rafraichir(force=False)
        self.assertFalse(change)
        self.assertIs(c.courant(), etat)
        self.assertEqual(self.lectures, 1)

    def test_relecture_seulement_si_perime_ou_force(self):
        c = self.fabrique([moi()])
        c.courant()
        self.horloge.avancer(59.9)
        self.assertFalse(c.perime())
        c.rafraichir(force=False)
        self.assertEqual(self.lectures, 1)
        self.horloge.avancer(0.2)
        self.assertTrue(c.perime())
        c.rafraichir(force=False)
        self.assertEqual(self.lectures, 2)
        c.rafraichir(force=True)
        self.assertEqual(self.lectures, 3, "force relit toujours")

    def test_changement_signale_une_fois(self):
        c = self.fabrique([moi(capacites=("lire:infra", "journal")), moi(capacites=("lire:infra",)), moi(capacites=("lire:infra",))])
        c.rafraichir(force=True)
        _, change = c.rafraichir(force=True)
        self.assertTrue(change)
        _, change = c.rafraichir(force=True)
        self.assertFalse(change, "le même ensemble ne change plus")

    def test_un_changement_de_nom_ou_de_motif_sans_capacites_ne_change_pas_la_liste(self):
        c = self.fabrique([moi(nom="a1", capacites=("lire:infra",)), moi(nom="b2", capacites=("lire:infra",))])
        c.rafraichir(force=True)
        self.assertFalse(c.rafraichir(force=True)[1])

    def test_echec_de_lecture_ferme_tout_et_le_dit(self):
        c = self.fabrique([moi(), cap.EtatIllisible("délai de 30 s dépassé"), moi()])
        c.rafraichir(force=True)
        etat, change = c.rafraichir(force=True)
        self.assertTrue(change)
        self.assertEqual((etat.actif, sorted(etat.effectives)), (False, []))
        self.assertIn("délai de 30 s dépassé", etat.motif)
        etat, change = c.rafraichir(force=True)
        self.assertTrue(change, "la lecture revenue rouvre les outils, et on le signale")
        self.assertEqual(sorted(etat.effectives), ["lire:infra"])

    def test_une_exception_inattendue_ne_fuit_que_son_type(self):
        c = self.fabrique([RuntimeError("SENTINELLE-DANS-LE-MESSAGE")])
        etat, _ = c.rafraichir(force=True)
        self.assertFalse(etat.actif)
        self.assertIn("RuntimeError", etat.motif)
        self.assertNotIn("SENTINELLE", etat.motif)

    def test_option_restreint_apres_chaque_relecture(self):
        c = self.fabrique([moi(capacites=("lire:infra", "journal")), moi(capacites=("lire:infra", "journal", "autoriser"))],
                          explicites=frozenset({"journal"}))
        self.assertEqual(sorted(c.rafraichir(force=True)[0].effectives), ["journal"])
        etat, change = c.rafraichir(force=True)
        self.assertEqual(sorted(etat.effectives), ["journal"], "un registre qui s'élargit n'élargit pas ce que le lancement a posé")
        self.assertFalse(change)

    def test_pas_de_fil_de_fond(self):
        import threading
        avant = threading.active_count()
        c = self.fabrique([moi()])
        c.courant()
        self.assertEqual(threading.active_count(), avant)


class TestLireParLaCli(unittest.TestCase):
    def lire(self, resultat):
        with mock.patch.object(lanceur, "lancer", return_value=resultat) as m:
            try:
                return cap.lire_par_la_cli("/c/coffre", {"PATH": "/usr/bin"}, borne=7.0)(), m
            except cap.EtatIllisible as e:
                return e, m

    def test_argv_et_borne(self):
        moi_, m = self.lire(lanceur.Resultat(0, brut().encode(), b""))
        self.assertEqual(m.call_args.args[0], ["/c/coffre", "appareils", "moi", "--json", "--synchroniser"])
        self.assertEqual(m.call_args.kwargs["borne"], 7.0)
        self.assertEqual(moi_["nom"], "portable")

    def test_echecs_rendent_un_detail_sans_valeur(self):
        cas = [(lanceur.Resultat(None, b"", b"", absent=True), "introuvable"),
               (lanceur.Resultat(None, b"", b"", delai=True), "délai"),
               (lanceur.Resultat(7, b"", b"SENTINELLE-STDERR"), "code 7"),
               (lanceur.Resultat(0, b"pas du json", b""), "forme attendue"),
               (lanceur.Resultat(0, b"\xff\xfe", b""), "forme attendue")]
        for resultat, fragment in cas:
            with self.subTest(fragment=fragment):
                e, _ = self.lire(resultat)
                self.assertIsInstance(e, cap.EtatIllisible)
                self.assertIn(fragment, e.detail)
                self.assertNotIn("SENTINELLE", e.detail)


if __name__ == "__main__":
    unittest.main()
