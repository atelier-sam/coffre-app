"""`cles/site.age` dans la chaîne (FORMAT § 12) : épingles de format 3, transition de format 2, règles de `site`.

Couche PURE, comme `test_chaine_autorites` : des octets, des clés jetables, aucun dépôt. Chaque refus a son CONTRÔLE
POSITIF dans le même banc (le cas sain passe d'abord) : un banc qui ne montre que des refus ne prouverait pas que la
garde sait ouvrir. Les règles de `site` (jamais null, posé à la fondation, change SSI la liste perso change) ont
chacune leur garde sur UNE ligne de `transitions._controler_site`, donc chacune sa mutation (`mutations.py`).
"""
import json
import os
import tempfile
import unittest

from coffre_cli import ancre as ancre_mod
from coffre_cli import epingles as E
from coffre_cli import registre as R
from coffre_cli import transitions as T
from coffre_cli.codes import INTEGRITE, USAGE, ErreurCoffre
from tests.jeu_chaine import CAPS_MAC, Jeu, age_factice, appareil
from tests.test_chaine_autorites import PORTABLE, Base, etat_de, jeu_a_deux, mac_et_portable

SHA = "1" * 40


def avec_agent(**caps):
    """Le registre du jeu plus un appareil qui lit le perso : ajouter ou retirer sa clé change la liste perso."""
    return {**mac_et_portable(), "agent": appareil("agent", ("journal", "lire:infra", "lire:perso"), **caps)}


class Formes(Base):
    """La FORME fermée des deux formats de transition."""

    def test_une_transition_de_format_2_porte_site_et_le_rend(self):
        j = jeu_a_deux()
        octets, _ = j.transitions[0]
        t = R.analyser_transition(octets)
        self.assertEqual((t.format, t.apres.site), (2, j.etat.site))
        self.assertIsNone(t.avant.site)  # avant la fondation : null
        d = json.loads(octets)
        self.assertIn("site", d["apres"])

    def test_une_transition_de_format_1_reste_lisible_sans_site(self):
        j = Jeu()
        octets, _ = j.avancer("ajout", mac_et_portable(), format_=1)
        t = R.analyser_transition(octets)  # positif : la forme ancienne se lit
        self.assertEqual((t.format, t.avant.site, t.apres.site), (1, None, None))
        self.assertNotIn("site", json.loads(octets)["apres"])

    def test_la_forme_fermee_refuse_la_cle_site_en_format_1_et_son_absence_en_format_2(self):
        j = Jeu()
        octets, _ = j.avancer("ajout", mac_et_portable(), format_=1)
        d = json.loads(octets)
        R.analyser_transition(json.dumps(d).encode())  # positif
        d["apres"]["site"] = None
        self.refuse(lambda: R.analyser_transition(json.dumps(d).encode()), fragment="clés fermées")  # clé en trop
        j2 = Jeu()
        octets2, _ = j2.avancer("ajout", mac_et_portable())
        d2 = json.loads(octets2)
        R.analyser_transition(json.dumps(d2).encode())  # positif
        del d2["avant"]["site"]
        self.refuse(lambda: R.analyser_transition(json.dumps(d2).encode()), fragment="clés fermées")  # clé manquante

    def test_une_cle_en_trop_ou_un_format_inconnu_sont_refuses(self):
        j = jeu_a_deux()
        d = json.loads(j.transitions[0][0])
        d["apres"]["intrus"] = None
        self.refuse(lambda: R.analyser_transition(json.dumps(d).encode()))
        d = json.loads(j.transitions[0][0])
        d["format"] = 3
        self.refuse(lambda: R.analyser_transition(json.dumps(d).encode()), fragment="format")

    def test_site_est_null_ou_une_empreinte(self):
        j = jeu_a_deux()
        d = json.loads(j.transitions[0][0])
        d["apres"]["site"] = "pas-une-empreinte"
        self.refuse(lambda: R.analyser_transition(json.dumps(d).encode()), fragment="site")
        d["apres"]["site"] = 7
        self.refuse(lambda: R.analyser_transition(json.dumps(d).encode()), fragment="site")


class RegleSite(Base):
    """Les trois règles de `site` sur une transition rejouée contre l'état adopté (signature comprise)."""

    def rejouer(self, j: Jeu, e1, type_="ajout", appareils=None, **forge):
        octets, sig = j.avancer(type_, appareils if appareils is not None else avec_agent(), **forge)
        return lambda: T.verifier_transition(e1, octets, sig, j.lecteur)

    def test_une_liste_perso_qui_change_avec_son_site_passe(self):
        j = jeu_a_deux()
        e1 = etat_de(j)
        avant = j.etat.site
        e2 = self.rejouer(j, e1)()  # `agent` lit le perso : la liste perso change, `site` suit (contrôle positif)
        self.assertNotEqual(e2.etat.site, avant)
        self.assertEqual(e2.etat.site, j.etat.site)

    def test_une_liste_inchangee_garde_son_site(self):
        j = jeu_a_deux()
        e1 = etat_de(j)
        tout = {**mac_et_portable(), "agent": appareil("agent", ("journal", "lire:infra"))}  # n'ajoute rien au perso
        e2 = self.rejouer(j, e1, appareils=tout)()
        self.assertEqual(e2.etat.site, e1.etat.site)

    def test_site_qui_change_sans_la_liste_perso_est_refuse(self):
        j = jeu_a_deux()
        e1 = etat_de(j)
        tout = {**mac_et_portable(), "agent": appareil("agent", ("journal", "lire:infra"))}
        self.refuse(self.rejouer(j, e1, appareils=tout, site=j.stocker(b"site.age:autre")),
                    fragment="change si et seulement si")

    def test_la_liste_perso_qui_change_sans_site_est_refusee(self):
        j = jeu_a_deux()
        e1 = etat_de(j)
        self.refuse(self.rejouer(j, e1, site=j.etat.site), fragment="change si et seulement si")

    def test_site_ne_repasse_jamais_a_null(self):
        # La liste perso CHANGE (un appareil lire:perso) : la règle « change SSI la liste change » est alors satisfaite par
        # `null` (null != empreinte, la liste a changé) ; seule la règle « jamais null » l'arrête. Avec une liste
        # inchangée, la règle 3 refuserait aussi et masquerait celle-ci.
        j = jeu_a_deux()
        e1 = etat_de(j)
        tout = {**mac_et_portable(), "agent": appareil("agent", ("journal", "lire:perso"))}
        self.rejouer(j, e1, appareils=tout)()  # positif : même transition, `site` ré-enveloppé
        j = jeu_a_deux()
        e1 = etat_de(j)
        self.refuse(self.rejouer(j, e1, appareils=tout, site=None), fragment="ne repasse jamais à null")

    def test_site_n_est_pose_que_par_la_fondation(self):
        # Fondation SANS site (permise en soi : c'est `adopter` qui exige l'épingle), puis tentative de le poser après.
        j = Jeu()
        j.avancer("ajout", mac_et_portable(), site=None)
        e1 = T.verifier_adoption(ancre_mod.ancre(j.autorites.octets), j.chaine(), j.lecteur)
        self.assertIsNone(e1.etat.site)
        self.refuse(self.rejouer(j, e1, appareils=avec_agent()), fragment="fondation")
        # contrôle positif : la fondation elle-même pose `site` (toute chaîne saine du jeu commence ainsi)
        self.assertIsNotNone(jeu_a_deux().etat.site)

    def test_un_type_conforme_par_type_de_transition(self):
        # ajout : couvert plus haut. revocation : l'agent retire sa clé de la liste perso, `site` suit.
        j = jeu_a_deux()
        j.avancer("ajout", avec_agent())
        e = T.verifier_adoption(ancre_mod.ancre(j.autorites.octets), j.chaine(), j.lecteur)
        revoque = {**mac_et_portable(), "agent": appareil("agent", ("journal", "lire:infra", "lire:perso"), actif=False)}
        e = self.rejouer(j, e, "revocation", revoque)()
        self.assertEqual(e.etat.site, j.etat.site)
        # rotation : la clé age de l'agent change, la liste perso aussi, `site` suit
        j = jeu_a_deux()
        j.avancer("ajout", avec_agent())
        e = T.verifier_adoption(ancre_mod.ancre(j.autorites.octets), j.chaine(), j.lecteur)
        autre_cle = {**mac_et_portable(), "agent": appareil("agent", ("journal", "lire:infra", "lire:perso"),
                                                             age=age_factice("agent-2"))}
        avant = e.etat.site
        e = self.rejouer(j, e, "rotation", autre_cle)()
        self.assertNotEqual(e.etat.site, avant)
        # reprise (signée par le secours) : l'agent est retiré, `site` suit
        j = jeu_a_deux()
        j.avancer("ajout", avec_agent())
        e = T.verifier_adoption(ancre_mod.ancre(j.autorites.octets), j.chaine(), j.lecteur)
        e = self.rejouer(j, e, "reprise", mac_et_portable(), signataire="secours")()
        self.assertEqual(e.etat.site, j.etat.site)

    def test_une_transition_de_format_1_n_avance_pas_un_etat_qui_a_un_site(self):
        j = jeu_a_deux()
        e1 = etat_de(j)
        octets, sig = j.avancer("ajout", avec_agent(), format_=1)
        self.refuse(lambda: T.verifier_transition(e1, octets, sig, j.lecteur), fragment="AVANT")


class Adoption(Base):
    """`epingles.adopter` : le seul point de naissance d'épingles de format 3."""

    def setUp(self):
        self._d = tempfile.TemporaryDirectory()
        self.addCleanup(self._d.cleanup)
        self.chemin = os.path.join(self._d.name, "epingles.json")

    def ancre(self, j):
        return ancre_mod.ancre(j.autorites.octets)

    def ecrire_pins(self, format_, **extra):
        blobs = {c: SHA for c in E.CHEMINS_V1}
        if format_ >= 2:
            blobs.update({c: SHA for c in (E.CHEMIN_AUTORITES, E.CHEMIN_REGISTRE)})
        if format_ >= 3:
            blobs[E.CHEMIN_SITE] = SHA
        d = {"format": format_, "blobs": blobs}
        if format_ >= 2:
            d.update({"transition": 1, "empreinte_transition": "2" * 64})
        d.update(extra)
        with open(self.chemin, "w") as f:
            json.dump(d, f)

    def test_adopter_epingle_site_en_format_3(self):
        j = jeu_a_deux()
        pins = E.adopter(self.chemin, self.ancre(j), j.chaine(), j.lecteur)
        self.assertEqual((pins.format, pins.transition), (3, 1))
        relues = E.charger_pins(self.chemin)
        self.assertEqual(relues.blobs[E.CHEMIN_SITE], j.etat.site)
        self.assertEqual(set(relues.blobs), set(E.CHEMINS_V3))

    def test_une_chaine_sans_site_est_refusee(self):
        j = Jeu()
        j.avancer("ajout", mac_et_portable(), format_=1)  # un dépôt de format 2 : aucune clé `site`, aucun fichier
        # le message de `adopter` lui-même : `ecrire_v3` refuserait aussi (son propre contrôle des huit chemins), avec un
        # autre message, et un fragment commun masquerait la garde d'`adopter`
        self.refuse(lambda: E.adopter(self.chemin, self.ancre(j), j.chaine(), j.lecteur), fragment="n'épingle pas")
        self.assertFalse(os.path.exists(self.chemin))  # rien d'écrit
        j = jeu_a_deux()
        E.adopter(self.chemin, self.ancre(j), j.chaine(), j.lecteur)  # contrôle positif : la chaîne du jeu actuel passe

    def test_des_epingles_de_format_2_ou_3_ne_sont_jamais_remplacees(self):
        j = jeu_a_deux()
        for format_ in (2, 3):
            self.ecrire_pins(format_)
            avant = open(self.chemin, "rb").read()
            self.refuse(lambda: E.adopter(self.chemin, self.ancre(j), j.chaine(), j.lecteur), fragment="format 2 ou 3")
            self.assertEqual(open(self.chemin, "rb").read(), avant)
        self.ecrire_pins(1)  # contrôle positif : des épingles de format 1 se migrent
        self.assertEqual(E.adopter(self.chemin, self.ancre(j), j.chaine(), j.lecteur).format, 3)

    def test_la_tete_n_est_pas_celle_de_la_derniere_transition_si_site_diffère(self):
        j = jeu_a_deux()
        chaine = j.chaine()
        T.verifier_adoption(self.ancre(j), chaine, j.lecteur)  # positif
        faux = T.ChaineDepot(chaine.autorites, chaine.registre, chaine.signature_registre,
                             {**chaine.blobs, E.CHEMIN_SITE: j.stocker(b"site.age:substitue")}, chaine.transitions)
        self.refuse(lambda: T.verifier_adoption(self.ancre(j), faux, j.lecteur), fragment="tête")


class FormatsEpingles(Base):
    def setUp(self):
        self._d = tempfile.TemporaryDirectory()
        self.addCleanup(self._d.cleanup)
        self.chemin = os.path.join(self._d.name, "epingles.json")

    def poser(self, d):
        with open(self.chemin, "w") as f:
            json.dump(d, f)

    def test_le_format_3_exige_site_le_format_2_non(self):
        blobs = {c: SHA for c in E.CHEMINS_V2}
        base = {"blobs": blobs, "transition": 1, "empreinte_transition": "2" * 64}
        self.poser({"format": 2, **base})
        self.assertEqual(E.charger_pins(self.chemin).format, 2)  # lu, comme avant
        self.poser({"format": 3, **base})  # le numéro 3 PORTE « site obligatoire »
        self.refuse(lambda: E.charger_pins(self.chemin), fragment="cles/site.age")
        self.poser({"format": 3, **base, "blobs": {**blobs, E.CHEMIN_SITE: SHA}})  # positif
        self.assertEqual(E.charger_pins(self.chemin).blobs[E.CHEMIN_SITE], SHA)
        self.poser({"format": 4, **base, "blobs": {**blobs, E.CHEMIN_SITE: SHA}})
        self.refuse(lambda: E.charger_pins(self.chemin), fragment="format inconnu")

    def test_ecrire_v3_exige_les_huit_chemins(self):
        blobs = {c: SHA for c in E.CHEMINS_V3}
        E.ecrire_v3(self.chemin, blobs, 1, "2" * 64)  # positif
        self.assertEqual(E.charger_pins(self.chemin).format, 3)
        sans_site = {c: v for c, v in blobs.items() if c != E.CHEMIN_SITE}
        self.refuse(lambda: E.ecrire_v3(self.chemin, sans_site, 1, "2" * 64), fragment="cles/site.age")
        self.refuse(lambda: E.ecrire_v3(self.chemin, blobs, 0, "2" * 64), fragment="incohérentes")

    def test_un_ecart_de_site_est_compte_s_il_est_epingle_et_ignore_sinon(self):
        epingles = {c: SHA for c in E.CHEMINS_V3}
        a_la_tete = dict(epingles)
        self.assertEqual(E.ecarts(epingles, a_la_tete), [])  # positif
        a_la_tete[E.CHEMIN_SITE] = "3" * 40
        self.assertEqual(E.ecarts(epingles, a_la_tete), [E.CHEMIN_SITE])
        a_la_tete[E.CHEMIN_SITE] = None  # retiré à la tête : compte aussi
        self.assertEqual(E.ecarts(epingles, a_la_tete), [E.CHEMIN_SITE])
        v2 = {c: SHA for c in E.CHEMINS_V2}  # un appareil de format 2 ne regarde pas `site` : il ne l'a pas épinglé
        self.assertEqual(E.ecarts(v2, {**v2, E.CHEMIN_SITE: "3" * 40}), [])


class GardeServeur(Base):
    """`lire:serveur` exige `lire:infra` : le serveur se lit par le cache d'infra (`k_secret`)."""

    def test_lire_serveur_sans_lire_infra_est_refuse_avant_signature(self):
        j = jeu_a_deux()
        sain = R.Registre(b"", 2, "0" * 64, {"mac-mini": j.registre.appareils["mac-mini"],
                                             "agent": appareil("agent", ("journal", "lire:infra", "lire:serveur"))})
        R.gardes(sain, j.autorites, j.registre, "ajout")  # contrôle positif
        sans_infra = R.Registre(b"", 2, "0" * 64, {"mac-mini": j.registre.appareils["mac-mini"],
                                                   "agent": appareil("agent", ("journal", "lire:serveur"))})
        self.refuse(lambda: R.gardes(sans_infra, j.autorites, j.registre, "ajout"), USAGE, "lire:serveur exige lire:infra")


if __name__ == "__main__":
    unittest.main()
