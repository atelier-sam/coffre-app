"""Autorités, registre, transitions, cohérence (I9), gardes, adoption : la couche PURE de la chaîne (FORMAT § 11).

Aucun dépôt, aucun service : des octets, des clés jetables et `ssh-keygen -Y verify` pour juger. Chaque refus a son
CONTRÔLE POSITIF dans le même banc (le cas sain passe d'abord) : un banc qui ne montre que des refus ne prouverait pas
que la garde sait ouvrir (revue § 8.1).
"""
import base64
import json
import unittest

from coffre_cli import ancre as ancre_mod
from coffre_cli import registre as R
from coffre_cli import transitions as T
from coffre_cli.codes import INTEGRITE, USAGE, ErreurCoffre
from coffre_cli.gitoutil import empreinte_blob
from tests.jeu_chaine import CAPS_MAC, Cle, Jeu, age_factice, appareil

PORTABLE = ("journal", "lire:infra")


def mac_et_portable():
    return {"mac-mini": appareil("mac-mini", CAPS_MAC), "portable": appareil("portable", PORTABLE)}


def jeu_a_deux():
    j = Jeu()
    j.avancer("ajout", mac_et_portable())
    return j


def etat_de(j: Jeu):
    """L'état de confiance d'un appareil qui vient d'adopter la chaîne du jeu (par l'ancre, comme au premier jour)."""
    return T.verifier_adoption(ancre_mod.ancre(j.autorites.octets), j.chaine(), j.lecteur)


class Base(unittest.TestCase):
    def refuse(self, f, code=INTEGRITE, fragment=None):
        with self.assertRaises(ErreurCoffre) as c:
            f()
        self.assertEqual(c.exception.code, code, c.exception.message)
        if fragment:
            self.assertIn(fragment, c.exception.message)


class TestRegistre(Base):
    def reg(self, **changes):
        d = {"format": 1, "version": 1, "precedent": None, "appareils": {
            "mac-mini": {"ssh": Cle("a").ssh, "age": age_factice("a"), "capacites": ["journal", "lire:infra"], "actif": True}}}
        d.update(changes)
        return json.dumps(d).encode()

    def test_registre_sain_et_cles_fermees(self):
        r = R.analyser_registre(self.reg())
        self.assertEqual((r.version, r.precedent, list(r.appareils)), (1, None, ["mac-mini"]))
        self.refuse(lambda: R.analyser_registre(self.reg(extra=1)))
        d = json.loads(self.reg())
        del d["precedent"]
        self.refuse(lambda: R.analyser_registre(json.dumps(d).encode()))

    def test_types_stricts_et_json_hostile(self):
        self.refuse(lambda: R.analyser_registre(self.reg(version=True)))  # true n'est pas 1
        self.refuse(lambda: R.analyser_registre(self.reg(version=1.0)))
        self.refuse(lambda: R.analyser_registre(b'{"format":1,"format":1,"version":1,"precedent":null,"appareils":{}}'))
        self.refuse(lambda: R.analyser_registre(b'{"format":1,"version":NaN,"precedent":null,"appareils":{}}'))
        self.refuse(lambda: R.analyser_registre(b"\xff\xfe"))
        self.refuse(lambda: R.analyser_registre(b"[]"))
        self.refuse(lambda: R.analyser_registre(b"x" * (R.TAILLE_REGISTRE + 1)))

    def test_version_et_precedent(self):
        self.refuse(lambda: R.analyser_registre(self.reg(version=2)))  # v2 sans précédent
        self.refuse(lambda: R.analyser_registre(self.reg(precedent="0" * 64)))  # v1 avec précédent
        self.assertEqual(R.analyser_registre(self.reg(version=2, precedent="0" * 64)).version, 2)
        self.refuse(lambda: R.analyser_registre(self.reg(version=2, precedent="0" * 63 + "G")))

    def test_capacites_fermees_triees_sans_doublon(self):
        def avec(caps):
            d = json.loads(self.reg())
            d["appareils"]["mac-mini"]["capacites"] = caps
            return json.dumps(d).encode()
        R.analyser_registre(avec(["journal", "lire:infra"]))
        for mauvaises in (["lire:infra", "journal"], ["journal", "journal"], ["root"], ["lire:*"], "journal", [1]):
            self.refuse(lambda m=mauvaises: R.analyser_registre(avec(m)))

    def test_noms_et_cles(self):
        def avec_nom(nom):
            d = json.loads(self.reg())
            d["appareils"] = {nom: d["appareils"]["mac-mini"]}
            return json.dumps(d).encode()
        R.analyser_registre(avec_nom("portable-2"))
        for nom in R.NOMS_RESERVES + ("Mac", "a", "-x", "x-", "x" * 33, "a b"):
            self.refuse(lambda n=nom: R.analyser_registre(avec_nom(n)))
        d = json.loads(self.reg())
        d["appareils"]["mac-mini"]["age"] = "age1" + "q" * 58  # 'b' et 'i' hors alphabet : ici q est valide
        R.analyser_registre(json.dumps(d).encode())
        d["appareils"]["mac-mini"]["age"] = "age1tag1" + "q" * 60
        self.refuse(lambda: R.analyser_registre(json.dumps(d).encode()))
        d["appareils"]["mac-mini"] = dict(d["appareils"]["mac-mini"], age=age_factice("a"), ssh="ssh-rsa AAAA")
        self.refuse(lambda: R.analyser_registre(json.dumps(d).encode()))

    def test_une_cle_ssh_pour_deux_appareils_et_plafond(self):
        d = json.loads(self.reg())
        d["appareils"]["autre"] = dict(d["appareils"]["mac-mini"])
        self.refuse(lambda: R.analyser_registre(json.dumps(d).encode()))
        d = json.loads(self.reg())
        for i in range(R.MAX_APPAREILS):
            d["appareils"]["appareil-%02d" % i] = dict(d["appareils"]["mac-mini"], ssh=Cle("n%d" % i).ssh)
        self.refuse(lambda: R.analyser_registre(json.dumps(d).encode()))  # 33 appareils


class TestAutorites(Base):
    def test_sain_et_refus(self):
        j = Jeu()
        sain = j.autorites_par_defaut()
        a = R.analyser_autorites(sain)
        self.assertTrue(a.par_nom("mac-se").peut_signer("ajout"))
        self.assertFalse(a.par_nom("secours").peut_signer("ajout"))
        self.assertEqual((a.par_nom("mac-se").espace, a.par_nom("secours").espace), ("coffre-transition", "coffre-secours"))
        d = json.loads(sain)
        d["autorites"] = []
        self.refuse(lambda: R.analyser_autorites(json.dumps(d).encode()))  # jamais vide

    def test_une_portee_limitee_ne_peut_pas_ajouter(self):
        j = Jeu()
        d = json.loads(j.autorites_par_defaut())
        for interdit in ("ajout", "rotation"):
            d["autorites"][1]["portee"] = sorted({"reprise", interdit})
            self.refuse(lambda: R.analyser_autorites(json.dumps(d).encode()), fragment="C1")
        d["autorites"][1]["portee"] = ["reprise", "remplacer-autorite"]  # non triée
        self.refuse(lambda: R.analyser_autorites(json.dumps(d).encode()))
        d["autorites"][1]["portee"] = ["remplacer-autorite", "reprise", "reprise"]
        self.refuse(lambda: R.analyser_autorites(json.dumps(d).encode()))

    def test_nom_en_double_et_taille(self):
        j = Jeu()
        d = json.loads(j.autorites_par_defaut())
        d["autorites"][1]["nom"] = "mac-se"
        self.refuse(lambda: R.analyser_autorites(json.dumps(d).encode()))
        self.refuse(lambda: R.analyser_autorites(b"x" * (R.TAILLE_AUTORITES + 1)))


class TestCoherence(Base):
    """I9 : les listes de destinataires sont exactement celles que le registre promet."""

    def deux(self):
        j = jeu_a_deux()
        return j.registre, {m: j.lecteur(j.etat.blobs["%s/.age-recipients" % m]).decode().split() for m in R.MAGASINS}, j

    def test_cas_sain_rend_la_cle_perso(self):
        reg, listes, j = self.deux()
        self.assertEqual(R.coherence(reg, listes), j.cle_perso)

    def test_destinataire_promis_absent(self):
        reg, listes, j = self.deux()
        listes["infra"].remove(j.registre.appareils["portable"].age)
        self.refuse(lambda: R.coherence(reg, listes), fragment="infra")

    def test_destinataire_non_declare(self):
        reg, listes, j = self.deux()
        listes["infra"].append(age_factice("intrus"))
        self.refuse(lambda: R.coherence(reg, listes), fragment="infra")
        reg, listes, j = self.deux()
        listes["perso"].append(age_factice("intrus"))  # deux inconnus dans perso : pas de clé perso unique
        self.refuse(lambda: R.coherence(reg, listes), fragment="perso")

    def test_appareil_inactif_ne_compte_pas_et_doublon_refuse(self):
        j = jeu_a_deux()
        listes = {m: j.lecteur(j.etat.blobs["%s/.age-recipients" % m]).decode().split() for m in R.MAGASINS}
        revoque = R.Registre(j.registre.octets, 2, "0" * 64,
                             {"mac-mini": j.registre.appareils["mac-mini"],
                              "portable": appareil("portable", PORTABLE, actif=False)})
        self.refuse(lambda: R.coherence(revoque, listes), fragment="infra")  # la liste le garde encore : refus
        listes["infra"].remove(j.registre.appareils["portable"].age)
        R.coherence(revoque, listes)  # contrôle positif : liste mise à jour, cohérent
        listes["infra"].append(listes["infra"][0])
        self.refuse(lambda: R.coherence(revoque, listes), fragment="double")


class TestGardes(Base):
    def test_gardes_de_registre(self):
        j = jeu_a_deux()
        autorites, reg = j.autorites, j.registre
        R.gardes(reg, autorites, None, "ajout")  # contrôle positif
        sans_perso = R.Registre(b"", 2, "0" * 64, {"portable": reg.appareils["portable"],
                                                   "mac-mini": appareil("mac-mini", ("lire:infra",))})
        self.refuse(lambda: R.gardes(sans_perso, autorites, reg, "ajout"), USAGE, "lire:perso")
        sans_mac = R.Registre(b"", 2, "0" * 64, {"portable": reg.appareils["portable"],
                                                 "agent": appareil("agent", CAPS_MAC)})
        self.refuse(lambda: R.gardes(sans_mac, autorites, reg, "revocation"), USAGE, "mac-mini")
        R.gardes(sans_mac, autorites, reg, "reprise")  # la reprise est le seul chemin qui retire mac-mini
        inactif = R.Registre(b"", 2, "0" * 64, {"mac-mini": appareil("mac-mini", CAPS_MAC, actif=False),
                                                "agent": appareil("agent", CAPS_MAC)})
        self.refuse(lambda: R.gardes(inactif, autorites, reg, "revocation"), USAGE, "mac-mini")


class TestChaine(Base):
    def test_ajout_signe_par_l_autorite_de_l_etat_avant(self):
        j = jeu_a_deux()
        tout = {**mac_et_portable(), "portable-2": appareil("portable-2", PORTABLE)}
        octets, sig = j.avancer("ajout", tout)
        # état adopté à la transition 1 (par l'ancre), puis la 2 rejouée sur les autorités de l'état AVANT
        e1 = etat_de(jeu_a_deux())
        e2 = T.verifier_transition(e1, octets, sig, j.lecteur)
        self.assertEqual((e2.n, e2.empreinte, e2.registre.version), (2, R.sha256_hex(octets), 2))
        self.assertIn("portable-2", e2.registre.appareils)

    def refus_de(self, forge, fragment=None, code=INTEGRITE, **avancer):
        """La même transition saine passe (contrôle positif), la forgée est refusée."""
        j = jeu_a_deux()
        e1 = etat_de(j)
        tout = {**mac_et_portable(), "portable-2": appareil("portable-2", PORTABLE)}
        sain = Jeu.__new__(Jeu)
        sain.__dict__.update({k: (dict(v) if isinstance(v, dict) else list(v) if isinstance(v, list) else v)
                              for k, v in j.__dict__.items()})
        o, s = sain.avancer("ajout", tout)
        T.verifier_transition(e1, o, s, sain.lecteur)  # positif
        octets, sig = j.avancer(forge.pop("type", "ajout"), forge.pop("appareils", tout), **forge)
        self.refuse(lambda: T.verifier_transition(e1, octets, sig, j.lecteur), code, fragment)

    def test_signataire_inconnu_et_portee(self):
        self.refus_de({"signataire": "mac-se", "sig_de": "mac-se-2"}, "n'a signé")  # autre clé que l'autorité nommée
        self.refus_de({"signataire": "secours"}, "n'a signé")  # le secours est hors portée de « ajout » (C1)

    def test_espace_de_noms(self):
        self.refus_de({"espace": "coffre-secours"}, "n'a signé")  # bonne clé, mauvais espace

    def test_chainage_et_numerotation(self):
        self.refus_de({"precedent": "0" * 64}, "rompue")
        self.refus_de({"n": 3, "precedent": "calcule"}, "suit")
        self.refus_de({"n": 1, "precedent": None}, "suit")

    def test_etat_avant_et_registre(self):
        j = jeu_a_deux()
        faux = type(j.etat)(dict(j.etat.blobs, **{"cles/perso.age": age_factice("x")[:0] + "1" * 40}), j.etat.autorites, j.etat.registre)
        self.refus_de({"avant": faux}, "AVANT")
        self.refus_de({"version": 5}, "registre")
        self.refus_de({"precedent_registre": "1" * 64}, "registre")

    def test_coherence_et_liste_non_annoncee(self):
        incoherentes = {m: ("\n".join([age_factice("intrus")]) + "\n").encode() for m in R.MAGASINS}
        self.refus_de({"listes": incoherentes}, "cohérence")
        j = jeu_a_deux()
        saines = j.listes({**mac_et_portable(), "portable-2": appareil("portable-2", PORTABLE)})
        self.refus_de({"listes": saines, "rechiffrement": {}}, "annoncée")

    def test_octets_alteres_apres_signature(self):
        j = jeu_a_deux()
        e1 = etat_de(j)
        tout = {**mac_et_portable(), "xx": appareil("xx", PORTABLE)}
        o, s = j.avancer("ajout", tout)
        T.verifier_transition(e1, o, s, j.lecteur)
        self.refuse(lambda: T.verifier_transition(e1, o.replace(b'"n":2', b'"n":2 ', 1), s, j.lecteur))

    def test_revocation_qui_ajoute_est_refusee(self):
        j = jeu_a_deux()
        e1 = etat_de(j)
        revoque = {**mac_et_portable(), "portable": appareil("portable", PORTABLE, actif=False)}
        o, s = j.avancer("revocation", revoque)
        e2 = T.verifier_transition(e1, o, s, j.lecteur)  # positif : une vraie révocation passe
        self.assertFalse(e2.registre.appareils["portable"].actif)
        j = jeu_a_deux()
        e1 = etat_de(j)
        o, s = j.avancer("revocation", {**mac_et_portable(), "intrus": appareil("intrus", PORTABLE)})
        self.refuse(lambda: T.verifier_transition(e1, o, s, j.lecteur), fragment="rien ajouter")

    def test_reprise_signee_par_le_secours_ne_gagne_rien(self):
        """R3 — FORMAT § 11.2 : « le secours ne peut ni ajouter un appareil ni ajouter un destinataire ». Une reprise ne
        fait que retirer : un appareil de plus, une capacité de plus, une clé ssh ou age changée, un destinataire de plus
        sont refusés au REJEU, signature du secours parfaitement valide ; la reprise qui retire passe (contrôle positif)."""
        def reprise(appareils, **kw):
            j = jeu_a_deux()
            e1 = etat_de(j)
            o, s = j.avancer("reprise", appareils, signataire="secours", **kw)
            return lambda: T.verifier_transition(e1, o, s, j.lecteur)

        retire = {**mac_et_portable(), "portable": appareil("portable", PORTABLE, actif=False)}
        e2 = reprise(retire)()  # positif : la perte d'un appareil se reprend
        self.assertFalse(e2.registre.appareils["portable"].actif)
        self.assertEqual(reprise(mac_et_portable())().n, 2, "positif : une reprise qui ne change aucun droit passe")
        mauvais = {
            "un appareil actif de plus": {**mac_et_portable(), "intrus": appareil("intrus", PORTABLE)},
            "une capacité de plus": {**mac_et_portable(), "portable": appareil("portable", PORTABLE + ("lire:perso",))},
            "une autre clé age": {**mac_et_portable(), "portable": appareil("portable", PORTABLE, age=age_factice("autre"))},
        }
        for nom, appareils in mauvais.items():
            with self.subTest(gain=nom):
                self.refuse(reprise(appareils), fragment="rien ajouter")
        # un destinataire de plus dans une liste, registre inchangé : refusé aussi (liste ≠ registre → incohérence ou gain)
        j = jeu_a_deux()
        e1 = etat_de(j)
        listes = j.listes(mac_et_portable())
        listes["infra"] += (age_factice("intrus") + "\n").encode()
        o, s = j.avancer("reprise", mac_et_portable(), signataire="secours", listes=listes,
                         rechiffrement={"infra": empreinte_blob(listes["infra"])})
        self.refuse(lambda: T.verifier_transition(e1, o, s, j.lecteur))

    def test_les_types_de_la_portee_du_secours_gardent_leur_regle(self):
        """Contrôle négatif de R3 : `ajout` et `rotation` (signés par l'autorité `*`) PEUVENT gagner un droit — c'est la
        borne de la `reprise`, pas celle de la chaîne entière."""
        j = jeu_a_deux()
        e1 = etat_de(j)
        o, s = j.avancer("ajout", {**mac_et_portable(), "portable-2": appareil("portable-2", PORTABLE)})
        self.assertIn("portable-2", T.verifier_transition(e1, o, s, j.lecteur).registre.appareils)

    def test_autorites_portees_par_la_transition(self):
        j = jeu_a_deux()
        e1 = etat_de(j)
        nouvelles = j.autorites_par_defaut(("mac-se-2", "secours"))
        o, s = j.avancer("remplacer-autorite", mac_et_portable(), nouvelles_autorites=nouvelles)
        e2 = T.verifier_transition(e1, o, s, j.lecteur)
        self.assertIsNotNone(e2.autorites.par_nom("mac-se-2"))
        self.assertIsNone(e2.autorites.par_nom("mac-se"))
        # une transition qui change les autorités SANS les porter, ou qui les porte sans les changer : refus à l'analyse
        d = json.loads(o)
        del d["autorites_b64"]
        self.refuse(lambda: R.analyser_transition(json.dumps(d).encode()), fragment="autorites_b64")
        d["autorites_b64"] = base64.b64encode(b"autre").decode()
        d["apres"]["autorites"] = d["avant"]["autorites"]
        self.refuse(lambda: R.analyser_transition(json.dumps(d).encode()), fragment="autorites_b64")

    def test_sans_verificateur_on_refuse_code_10(self):
        j = jeu_a_deux()
        e1 = etat_de(j)
        o, s = j.avancer("ajout", {**mac_et_portable(), "xx": appareil("xx", PORTABLE)})
        self.refuse(lambda: T.verifier_transition(e1, o, s, j.lecteur, ssh_keygen="/inexistant/ssh-keygen"), 10)


class TestAdoption(Base):
    def ancre(self, j):
        return ancre_mod.ancre(j.autorites.octets)

    def test_adoption_saine(self):
        j = jeu_a_deux()
        e = T.verifier_adoption(self.ancre(j), j.chaine(), j.lecteur)
        self.assertEqual((e.n, e.empreinte, e.registre.version), (1, R.sha256_hex(j.transitions[-1][0]), 1))

    def test_mauvaise_ancre(self):
        j = jeu_a_deux()
        T.verifier_adoption(self.ancre(j), j.chaine(), j.lecteur)  # positif
        autre = ancre_mod.ancre(Jeu().autorites_par_defaut(("mac-se-2", "secours")))
        self.refuse(lambda: T.verifier_adoption(autre, j.chaine(), j.lecteur), fragment="ancre")

    def test_chaine_longue_rejouee_depuis_le_dernier_changement_d_autorites(self):
        j = jeu_a_deux()
        j.avancer("ajout", {**mac_et_portable(), "p2": appareil("p2", PORTABLE)})
        # Les autorités changent à la transition 3, signée par l'ANCIENNE (mac-se) : l'appareil neuf ne l'a jamais vue.
        j.avancer("remplacer-autorite", {**mac_et_portable(), "p2": appareil("p2", PORTABLE)},
                  nouvelles_autorites=j.autorites_par_defaut(("mac-se-2", "secours")))
        j.avancer("ajout", {**mac_et_portable(), "p2": appareil("p2", PORTABLE), "p3": appareil("p3", PORTABLE)},
                  signataire="mac-se-2")
        j.signer_registre("mac-se-2")
        e = T.verifier_adoption(self.ancre(j), j.chaine(), j.lecteur)
        self.assertEqual((e.n, e.registre.version), (4, 4))

    def test_une_transition_posterieure_mal_signee_est_refusee(self):
        j = jeu_a_deux()
        j.avancer("remplacer-autorite", mac_et_portable(), nouvelles_autorites=j.autorites_par_defaut(("mac-se-2", "secours")))
        j.avancer("ajout", {**mac_et_portable(), "p3": appareil("p3", PORTABLE)}, signataire="mac-se-2")
        j.signer_registre("mac-se-2")
        T.verifier_adoption(self.ancre(j), j.chaine(), j.lecteur)  # positif
        faux = j.chaine()
        faux.transitions[-1] = (faux.transitions[-1][0], j.cles["mac-se"].signer(faux.transitions[-1][0], "coffre-transition"))
        self.refuse(lambda: T.verifier_adoption(self.ancre(j), faux, j.lecteur), fragment="n'a signé")

    def test_registre_non_signe_par_une_autorite(self):
        j = jeu_a_deux()
        chaine = j.chaine()
        self.refuse(lambda: T.verifier_adoption(self.ancre(j), T.ChaineDepot(
            chaine.autorites, chaine.registre, Cle("intrus").signer(chaine.registre, "coffre-registre"), chaine.blobs,
            chaine.transitions), j.lecteur), fragment="autorité")
        j.signer_registre("mac-se", "coffre-transition")  # bonne clé, mauvais espace
        self.refuse(lambda: T.verifier_adoption(self.ancre(j), j.chaine(), j.lecteur), fragment="autorité")

    def test_registre_signe_par_le_secours_hors_reprise(self):
        j = jeu_a_deux()
        j.signer_registre("secours")
        self.refuse(lambda: T.verifier_adoption(self.ancre(j), j.chaine(), j.lecteur), fragment="reprise")

    def test_tete_differente_de_la_derniere_transition(self):
        j = jeu_a_deux()
        chaine = j.chaine()
        T.verifier_adoption(self.ancre(j), chaine, j.lecteur)  # positif
        blobs = dict(chaine.blobs, **{"cles/perso.age": j.stocker(b"remplace")})
        self.refuse(lambda: T.verifier_adoption(self.ancre(j), T.ChaineDepot(
            chaine.autorites, chaine.registre, chaine.signature_registre, blobs, chaine.transitions), j.lecteur), fragment="tête")

    def test_chaine_incomplete_ou_vide(self):
        j = jeu_a_deux()
        j.avancer("ajout", {**mac_et_portable(), "p2": appareil("p2", PORTABLE)})
        chaine = j.chaine()
        self.refuse(lambda: T.verifier_adoption(self.ancre(j), T.ChaineDepot(
            chaine.autorites, chaine.registre, chaine.signature_registre, chaine.blobs, chaine.transitions[1:]), j.lecteur),
            fragment="rompue")
        self.refuse(lambda: T.verifier_adoption(self.ancre(j), T.ChaineDepot(
            chaine.autorites, chaine.registre, chaine.signature_registre, chaine.blobs, []), j.lecteur), fragment="aucune")

    def test_sans_verificateur_pas_d_adoption(self):
        j = jeu_a_deux()
        self.refuse(lambda: T.verifier_adoption(self.ancre(j), j.chaine(), j.lecteur, ssh_keygen="/inexistant/ssh-keygen"), 10)


if __name__ == "__main__":
    unittest.main()
