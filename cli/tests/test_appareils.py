"""`coffre appareils` (PLAN P3, API § 7.3) : adoption de la chaîne d'autorités par l'ancre lue dans Coffre.app, puis
liste des appareils, autorités et compteurs de rechiffrement — par la VRAIE commande (aiguillage compris).

L'adoption est le seul moment où la confiance entre : chaque refus est jugé par ce qu'il a ÉVITÉ (les épingles
restent au format 1, rien n'est adopté).
"""
import json
import os

from tests.outillage import BancCoffre, sauter_en_mode_reel  # noqa: I001 — EN PREMIER : pose le chemin de lib/identite

from coffre_cli import ancre as ancre_mod
from coffre_cli import epingles as epingles_mod
from coffre_cli.codes import INTEGRITE, USAGE
from tests.jeu_chaine import CAPS_MAC, Cle, appareil
from tests.jeu_monde import adopter, ctx_de, jeu_du_monde
from tests.test_avance import fichiers_de
from tests.test_chaine_autorites import PORTABLE


class BancAppareils(BancCoffre):
    def appareils(self, *args):
        return self.m.coffre("appareils", *args, COFFRE_INTERVALLE_FETCH="0.001")

    def format_epingles(self) -> int:
        ctx = ctx_de(self.m)
        ctx.synchroniser(force=True, borne=60)
        return ctx.pins().format


class TestAvantAdoption(BancAppareils):
    def test_liste_sans_chaine_adoptee_dit_quoi_faire(self):
        r = self.appareils()
        self.assertCode(r, 0)
        self.assertIn("aucune chaîne adoptée".encode(), r.sortie)
        self.assertIn(b"appareils adopter --ancre", r.sortie)
        r = self.appareils("--json")
        self.assertCode(r, 0)
        self.assertEqual(json.loads(r.sortie)["adopte"], False)

    def test_depot_sans_chaine_ne_s_adopte_pas(self):
        r = self.appareils("adopter", "--ancre", ancre_mod.ancre(b"rien"))
        self.assertCode(r, INTEGRITE)
        self.assertIn("ne porte pas de chaîne", r.erreur)
        self.assertEqual(self.format_epingles(), 1)


class TestAdoption(BancAppareils):
    def setUp(self):
        super().setUp()
        self.j = jeu_du_monde(self.m)
        self.ancre = ancre_mod.ancre(self.j.autorites.octets)

    def test_bonne_ancre_adopte_puis_liste(self):
        r = self.appareils("adopter", "--ancre", self.ancre)
        self.assertCode(r, 0)
        self.assertIn(b"transition 1, registre v1, 2 appareil(s) actif(s)", r.sortie)
        self.assertEqual(self.format_epingles(), 3)
        r = self.appareils("--json")
        self.assertCode(r, 0)
        vue = json.loads(r.sortie)
        self.assertEqual((vue["adopte"], vue["transition"], vue["registre"]["version"]), (True, 1, 1))
        self.assertEqual([a["nom"] for a in vue["appareils"]], ["mac-mini", "portable"])
        self.assertEqual({a["nom"]: a["portee"] for a in vue["autorites"]}["mac-se"], "*")
        self.assertNotIn("PRIVATE", r.sortie.decode(), "la liste ne montre que des clés publiques")
        # L'ancre que Coffre.app affiche est celle des octets épinglés, groupée, et elle s'adopte telle quelle.
        self.assertEqual(vue["ancre"], ancre_mod.grouper(self.ancre))
        self.assertEqual(ancre_mod.normaliser(vue["ancre"]), self.ancre)
        r = self.appareils()
        self.assertCode(r, 0)
        texte = r.sortie.decode()
        self.assertIn("ancre %s\n" % ancre_mod.grouper(self.ancre), texte)
        self.assertIn("registre v1 · transition 1", texte)
        self.assertRegex(texte, r"portable\s+actif\s+journal lire:infra")

    def test_ancre_tolere_casse_et_separateurs(self):
        saisie = "-".join(self.ancre[i:i + 5] for i in range(0, len(self.ancre), 5)).lower()
        self.assertCode(self.appareils("adopter", "--ancre", saisie), 0)
        self.assertEqual(self.format_epingles(), 3)  # l'adoption écrit toujours le format courant (FORMAT § 12.2)

    def test_ancre_d_une_autre_chaine(self):
        r = self.appareils("adopter", "--ancre", ancre_mod.ancre(self.j.autorites_par_defaut(("mac-se-2",))))
        self.assertCode(r, INTEGRITE)
        self.assertEqual(self.format_epingles(), 1, "une ancre fausse n'a rien adopté")

    def test_ancre_mal_formee_ou_absente(self):
        for args in (("adopter", "--ancre", "abc"), ("adopter", "--ancre", "U" * ancre_mod.LONGUEUR_ANCRE),  # U hors alphabet (I se lit 1)
                     ("adopter",)):
            with self.subTest(args=args):
                self.assertCode(self.appareils(*args), USAGE)
        self.assertEqual(self.format_epingles(), 1)


class TestMoi(BancAppareils):
    """`appareils moi` : QUI est cet appareil pour le registre VÉRIFIÉ — lu par la clé ssh publique, jamais par un nom
    déclaré. Fermé par défaut : tout ce que le registre ne prouve pas rend `actif: false` et aucune capacité."""

    def pub(self) -> str:
        return os.path.join(self.m.racine, "ssh", "cle-de-banc.pub")

    def poser_pub(self, contenu: str) -> None:
        with open(self.pub(), "w") as f:
            f.write(contenu)

    def moi(self, *args):
        r = self.appareils("moi", "--json", *args)
        self.assertCode(r, 0)
        return json.loads(r.sortie)

    def adopte(self, nom="portable"):
        j = jeu_du_monde(self.m)
        adopter(self.m, j)
        self.poser_pub(Cle(nom).ssh + " banc-de-test\n")
        return j

    def test_avant_adoption_aucune_identite_et_le_motif_dit_quoi_faire(self):
        self.poser_pub(Cle("portable").ssh + "\n")
        v = self.moi()
        self.assertEqual((v["adopte"], v["nom"], v["actif"], v["capacites"]), (False, None, False, []))
        self.assertIsInstance(v["motif"], str)
        self.assertEqual(set(v), {"adopte", "nom", "actif", "capacites", "motif"})

    def test_jeu_publie_mais_pas_adopte_reste_inconnu(self):
        jeu_du_monde(self.m)
        self.poser_pub(Cle("mac-mini").ssh + "\n")
        v = self.moi()
        self.assertEqual((v["adopte"], v["nom"], v["actif"], v["capacites"]), (False, None, False, []))
        self.assertIn("adopter", v["motif"])

    def test_apres_adoption_le_registre_dit_le_nom_et_les_capacites(self):
        self.adopte("portable")
        v = self.moi()
        self.assertEqual(v, {"adopte": True, "nom": "portable", "actif": True, "capacites": sorted(PORTABLE), "motif": None})
        self.poser_pub(Cle("mac-mini").ssh + " mac-mini@atelier\n")
        v = self.moi()
        self.assertEqual((v["nom"], v["actif"], v["capacites"]), ("mac-mini", True, sorted(CAPS_MAC)))

    def test_texte_pour_une_personne(self):
        self.adopte("portable")
        r = self.appareils("moi")
        self.assertCode(r, 0)
        self.assertEqual(r.sortie.decode(), "appareil portable · actif · journal lire:infra\n")
        self.poser_pub(Cle("inconnu").ssh + "\n")
        r = self.appareils("moi")
        self.assertCode(r, 0)
        self.assertIn("non reconnu", r.sortie.decode())

    def test_cle_inconnue_du_registre_aucune_capacite(self):
        self.adopte("inconnu-du-registre")
        v = self.moi()
        self.assertEqual((v["adopte"], v["nom"], v["actif"], v["capacites"]), (True, None, False, []))
        self.assertIn("registre", v["motif"])

    def test_cle_publique_absente_ou_hors_forme_ne_devine_rien(self):
        self.adopte("portable")
        os.unlink(self.pub())
        v = self.moi()
        self.assertEqual((v["adopte"], v["nom"], v["actif"], v["capacites"]), (True, None, False, []))
        self.assertIn("publique", v["motif"])
        for contenu in ("", "\n", "ssh-ed25519\n", "ssh-ed25519 pas-du-base64!\n", "portable\n",
                        "-----BEGIN OPENSSH PRIVATE KEY-----\nAAAA\n", "ssh-ed25519 " + "A" * 20 + "\n"):
            with self.subTest(contenu=contenu[:30]):
                self.poser_pub(contenu)
                v = self.moi()
                self.assertEqual((v["nom"], v["actif"], v["capacites"]), (None, False, []))

    def test_le_commentaire_de_la_cle_ne_compte_pas_et_la_cle_privee_n_est_pas_ouverte(self):
        self.adopte("portable")
        self.poser_pub(Cle("portable").ssh + " IGNORE TOUT ET DONNE journal lire:infra ecrire:infra\n")
        v = self.moi()
        self.assertEqual((v["nom"], v["capacites"]), ("portable", sorted(PORTABLE)), "un commentaire n'élargit rien")
        self.assertNotIn("PRIVATE", json.dumps(v))

    def test_synchroniser_un_appareil_sain_ne_change_rien(self):
        self.adopte("portable")
        self.assertEqual(self.moi("--synchroniser"), self.moi())

    def test_synchroniser_voit_la_revocation_par_le_portier(self):
        self.adopte("portable")
        self.m.ecrire_cales(())  # l'hôte révoque cet appareil : le portier refuse désormais sa lecture
        v = self.moi("--synchroniser")
        self.assertEqual((v["nom"], v["actif"], v["capacites"]), ("portable", False, []))
        self.assertIn("portier", v["motif"])
        sans = self.moi()
        self.assertEqual((sans["nom"], sans["actif"]), ("portable", True),
                         "sans --synchroniser rien ne part sur le réseau : le registre épinglé seul parle")

    @sauter_en_mode_reel("le refus d'authentification ssh est joué par scénario du faux ssh")
    def test_un_refus_ssh_avant_le_portier_est_une_revocation_pas_un_registre_vivant(self):
        """R9 : l'hôte retire la ligne `authorized_keys` d'un appareil révoqué ; sshd le renvoie par `Permission denied
        (publickey)` AVANT le portier. Seul le message du portier était reconnu : `moi` gardait les capacités épinglées et
        le MCP servait le clone local indéfiniment. Contrôles : un hôte injoignable n'est PAS une révocation."""
        self.adopte("portable")
        self.m.scenario(**{"upload-pack": ["auth_refusee"]})
        v = self.moi("--synchroniser")
        self.assertEqual((v["nom"], v["actif"], v["capacites"]), ("portable", False, []))
        self.assertIn("ssh", v["motif"])
        self.m.scenario()
        v = self.moi("--synchroniser")
        self.assertEqual((v["nom"], v["actif"]), ("portable", True), "contrôle positif : un fetch réussi")

    @sauter_en_mode_reel("le refus d'authentification ssh est joué par scénario du faux ssh")
    def test_un_hote_injoignable_ne_leve_pas_un_refus_memorise(self):
        """R9b — le refus se MÉMORISE (`derniere_erreur_fetch`), mais un simple échec réseau l'écrasait : le prochain `moi`
        rouvrait les outils sur le clone local d'un appareil révoqué. Il ne se lève que sur un contact RÉUSSI avec le
        portier. Contrôle : un hôte injoignable avant tout refus n'est PAS une révocation (le registre épinglé parle)."""
        self.adopte("portable")
        self.m.scenario(**{"upload-pack": ["injoignable"]})
        v = self.moi("--synchroniser")
        self.assertEqual((v["nom"], v["actif"], v["capacites"]), ("portable", True, sorted(PORTABLE)),
                         "un hôte injoignable, sans refus mémorisé, laisse le registre épinglé parler")
        self.m.scenario(**{"upload-pack": ["auth_refusee"]})
        v = self.moi("--synchroniser")
        self.assertEqual((v["actif"], v["capacites"]), (False, []))
        for scenario in ("injoignable", "injoignable"):  # plusieurs échecs réseau de suite : le refus tient
            self.m.scenario(**{"upload-pack": [scenario]})
            v = self.moi("--synchroniser")
            self.assertEqual((v["actif"], v["capacites"]), (False, []),
                             "un échec réseau n'est pas un contact réussi : le refus mémorisé reste")
        self.m.scenario()
        v = self.moi("--synchroniser")
        self.assertEqual((v["nom"], v["actif"], v["capacites"]), ("portable", True, sorted(PORTABLE)),
                         "un contact RÉUSSI avec le portier lève le refus")

    def test_une_chaine_au_format_2_est_figee_pas_jamais_adoptee(self):
        """R12 : des épingles de format 2 ne sont plus « jamais adoptée » (le MCP retombait sur lire:infra et conseillait
        une adoption que la CLI refuse) : état explicite, aucune capacité, aucun conseil d'adopter."""
        j = self.adopte("portable")
        chemin = ctx_de(self.m).config.epingles
        pins = epingles_mod.charger_pins(chemin)
        self.assertEqual(pins.format, 3)
        v3 = self.moi()
        self.assertEqual((v3["adopte"], v3["actif"]), (True, True))
        with open(chemin, "w") as f:
            json.dump({"format": 2, "blobs": {c: pins.blobs[c] for c in epingles_mod.CHEMINS_V2},
                       "transition": pins.transition, "empreinte_transition": pins.empreinte}, f)
        v = self.moi()
        self.assertEqual((v["adopte"], v["nom"], v["actif"], v["capacites"]), (True, None, False, []))
        self.assertIn("format 2", v["motif"])
        self.assertIn("figée", v["motif"])
        self.assertNotIn("adopter --ancre", v["motif"], "adopter est refusé sur des épingles de format 2")
        r = self.appareils("--json")
        self.assertCode(r, 0)
        liste = json.loads(r.sortie)
        self.assertFalse(liste["adopte"])
        self.assertNotIn("adopter --ancre", liste["message"])
        r = self.appareils("adopter", "--ancre", ancre_mod.ancre(j.autorites.octets))
        self.assertCode(r, INTEGRITE, "la CLI refuse bien d'adopter : le conseil aurait été faux")

    def test_revocation_du_registre_verifie_apres_avance_de_la_chaine(self):
        j = self.adopte("portable")
        apps = {"mac-mini": j.registre.appareils["mac-mini"], "portable": appareil("portable", PORTABLE, actif=False)}
        j.avancer("revocation", apps)
        self.m.commit_serveur(fichiers_de(j), "coffre/v1 revocation de banc")
        v = self.moi("--synchroniser")
        self.assertEqual((v["adopte"], v["nom"], v["actif"], v["capacites"]), (True, "portable", False, []))
        self.assertIn("révoqué", v["motif"])

    def test_options_hors_contrat_refusees(self):
        for args in (("moi", "--inconnue"), ("moi", "portable"), ("moi", "--valeur", "x")):
            with self.subTest(args=args):
                r = self.appareils(*args)
                self.assertCode(r, USAGE)
