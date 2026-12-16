"""`coffre appareils fonder` (PLAN § 9.7 point 0, D4) : la transition 1 naît d'un coffre qui n'a QUE ses cinq fichiers V1.

Le monde est celui de la cérémonie du banc (`BancCoffre` : cinq fichiers V1 épinglés au format 1, un `cles/site.age`
posé par `cles initialiser` mais pas encore épinglé). L'autorité de banc (`AutoriteDeBanc`, clés du `Jeu`) tient le
rôle de Coffre.app ; la publication passe par l'opération d'administration de la doublure, qui juge les stanzas de
`secret.age` et de `site.age` contre les listes.

Ce que ces bancs prouvent, chacun par son CAS :
- la chaîne fondée est CELLE que n'importe quel autre appareil adoptera (même ancre, même code) ;
- `site.age` porte le `k_site` de `perso.age` (le jour où un appareil sans enclave le lira, les ids et sceaux tiendront) ;
- un refus n'a RIEN publié : tête du dépôt inchangée, épingles toujours de format 1 ;
- la chaîne fondée se CONTINUE (une approbation par `approuver` passe les règles de `site`).
"""
import base64
import contextlib
import io
import json
import os
import tempfile

from tests.outillage import BancCoffre, generer_cle  # noqa: I001 — EN PREMIER : pose le chemin de lib/identite

from coffre_cli import ancre as ancre_mod
from coffre_cli import appareils, approbation, fondation
from coffre_cli import epingles as epingles_mod
from coffre_cli import registre as R
from coffre_cli.codes import INTEGRITE, REFUSE, USAGE, ErreurCoffre
from coffre_cli.contexte import valider_clair_site
from tests.jeu_chaine import CAPS_MAC, Cle, Jeu, age_factice
from tests.jeu_monde import AutoriteDeBanc, demande_signee, deposer, env_guichet, jeu_du_monde, reponse_signee

PORTABLE = ("journal", "lire:infra")


class BancFondation(BancCoffre):
    def setUp(self):
        super().setUp()
        self.j = Jeu()  # les clés de signature (mac-se, secours, mac-se-2) : l'autorité de banc
        self.guichet = os.path.join(self.m.racine, "guichet")
        self.env = env_guichet(self.guichet)
        self.ctx = self.m.contexte(COFFRE_INTERVALLE_FETCH="0.001", **self.env)
        self.ctx.synchroniser(force=True, borne=60)
        self.tete_avant = self.m.depot_serveur_obj().tete()

    # ── le plan ────────────────────────────────────────────────────────────────────────────────

    def plan(self, **retouches):
        """Un plan SAIN, retouché clé par clé (un défaut seul par cas)."""
        d = {"format": 1,
             "autorites": [{"nom": "mac-se", "cle": self.j.cles["mac-se"].ssh, "portee": "*"},
                           {"nom": "secours", "cle": self.j.cles["secours"].ssh,
                            "portee": ["remplacer-autorite", "reprise"]}],
             "appareils": {
                 "mac-mini": {"ssh": Cle("mac-mini").ssh, "age": self.m.public(self.ctx.config.cle_infra),
                              "capacites": sorted(CAPS_MAC), "actif": True},
                 "portable": {"ssh": Cle("portable").ssh, "age": age_factice("portable"),
                               "capacites": sorted(PORTABLE), "actif": True}}}
        d.update(retouches)
        chemin = os.path.join(self.m.racine, "plan-%d.json" % len(os.listdir(self.m.racine)))
        with open(chemin, "w") as f:
            json.dump(d, f)
        return chemin

    def fonder(self, plan=None, repondre=None, rechiffrer_=False):
        prep = fondation.preparer_fondation(self.ctx, plan or self.plan())
        a = AutoriteDeBanc(self.j, repondre)
        sortie = io.StringIO()
        try:
            with contextlib.redirect_stdout(sortie):
                code = fondation.executer(self.ctx, prep, a.fd_demande, a.fd_signature, rechiffrer_)
        finally:
            a.attendre()
        return code, prep, a, sortie.getvalue()

    def tete(self):
        return self.m.depot_serveur_obj().tete()

    def octets_serveur(self, chemin):
        d = self.m.depot_serveur_obj()
        return d.lire(d.blob(d.tete(), chemin))

    def sans_rien_publie(self):
        self.assertEqual(self.tete(), self.tete_avant, "un refus a quand même publié")
        self.assertEqual(self.ctx.pins().format, 1, "un refus a quand même déplacé les épingles")


class Fondation(BancFondation):
    def test_la_chaine_fondee_est_celle_que_tout_autre_appareil_adoptera(self):
        code, prep, a, sortie = self.fonder()
        self.assertEqual(code, 0)
        self.assertIn("chaîne fondée : transition 1", sortie)
        ancre = ancre_mod.ancre(R.octets_autorites([R.Autorite("mac-se", self.j.cles["mac-se"].ssh, "*"),
                                                    R.Autorite("secours", self.j.cles["secours"].ssh,
                                                               ("remplacer-autorite", "reprise"))]))
        self.assertIn(ancre_mod.grouper(ancre), sortie, "l'ancre est dite à la fin (Coffre.app la montre hors bande)")
        self.assertIn(ancre_mod.grouper(ancre), a.demande["libelle"], "et le signataire la lit dans ce qu'il signe")
        # P7c : la demande annonce le GESTE (Coffre.app la juge contre le plan, `AttenteSignature.fondation`), la
        # transition garde son type ; le nom et l'absence de code sont ceux que l'app attend.
        self.assertEqual((a.demande["operation"], a.demande["nom"], a.demande["code"]), ("fondation", "fondation", None))
        self.assertEqual(R.analyser_transition(base64.b64decode(a.demande["a_signer"][1]["octets_b64"])).type, "ajout")
        # les épingles de CET appareil : format 3, transition 1, huit chemins
        pins = self.ctx.pins()
        self.assertEqual((pins.format, pins.transition), (3, 1))
        self.assertEqual(set(pins.blobs), set(epingles_mod.CHEMINS_V3))
        # un AUTRE appareil, par l'ancre seule, adopte la même chaîne (épingles dans un fichier jetable)
        chaine = appareils.charger_chaine(self.ctx)
        with tempfile.TemporaryDirectory(dir=self.m.racine) as d:
            chemin = os.path.join(d, "epingles.json")
            autre = epingles_mod.adopter(chemin, ancre, chaine, self.ctx.git.lire)
            self.assertEqual((autre.format, autre.transition), (3, 1))
            self.assertEqual(autre.blobs, pins.blobs, "mêmes épingles que l'appareil fondateur")

    def test_la_transition_1_pose_site_age_les_listes_et_l_etat_d_apres(self):
        _, prep, _, _ = self.fonder()
        t = R.analyser_transition(self.octets_serveur("cles/transitions/1.json"))
        self.assertEqual((t.n, t.type, t.precedent, t.avant.autorites, t.avant.registre, t.avant.site),
                         (1, "ajout", None, None, None, None))
        self.assertEqual(t.apres.site, epingles_mod.charger_pins(self.ctx.config.epingles).blobs[epingles_mod.CHEMIN_SITE])
        self.assertIsNotNone(t.autorites_octets, "la transition 1 PORTE les autorités (l'ancre les épingle)")
        self.assertEqual(set(t.rechiffrement), {"perso", "infra"}, "perso et infra changent ; serveur garde ses destinataires")
        reg = R.analyser_registre(self.octets_serveur("cles/registre.json"))
        self.assertEqual((reg.version, sorted(reg.appareils)), (1, ["mac-mini", "portable"]))
        # les capacités de mac-mini sont CELLES DU PLAN (D1 hors du code), pas une valeur du programme
        self.assertEqual(reg.appareils["mac-mini"].capacites, tuple(sorted(CAPS_MAC)))

    def test_site_age_porte_le_k_site_de_perso_age_et_s_ouvre_par_l_appareil_du_plan(self):
        _, identite, k_perso = self.ctx.deballer_perso("banc : k_site de perso.age")
        cles = (("la clé de coffre perso", identite),
                ("mac-mini (clé fichier de l'appareil)", self.m.prive(self.ctx.config.cle_infra)))
        # Le LOT d'abord, avant tout envoi : le service refuse aussi des stanzas qui ne sont pas celles de la liste perso
        # (P7b-1), mais la fondation est jugée ICI sur ce qu'elle a posé, pas sur le refus d'une garde placée derrière.
        lot = fondation.preparer_fondation(self.ctx, self.plan()).fichiers["cles/site.age"]
        for qui, cle in cles:
            with self.subTest(etat="lot", qui=qui):
                k = valider_clair_site(json.loads(self.ctx.age.dechiffrer_memoire(lot, cle)), INTEGRITE, "site.age")
                self.assertEqual(k, k_perso, "même k_site que cles/perso.age")
        self.fonder()
        site = self.octets_serveur("cles/site.age")
        for qui, cle in cles:
            with self.subTest(etat="publié", qui=qui):
                k = valider_clair_site(json.loads(self.ctx.age.dechiffrer_memoire(site, cle)), INTEGRITE, "site.age")
                self.assertEqual(k, k_perso, "même k_site que cles/perso.age")

    def test_secret_age_suit_la_liste_d_infra_du_registre(self):
        clair = self.ctx.clair_secret_age()
        self.fonder()
        self.assertIn(age_factice("portable"), self.ctx.destinataires("infra")[0])
        self.assertEqual(self.ctx.clair_secret_age(), clair, "k_secret inchangé, seule son enveloppe change")

    def test_apres_le_temps_r_le_perso_se_lit_encore_par_l_enclave(self):
        r = self.m.coffre("site-add", "--url", "https://ex.fr/a", "--user", "alice", "--pass-stdin", entree=b"mdp-1",
                          COFFRE_INTERVALLE_FETCH="0.001")
        self.assertCode(r, 0, "une entrée perso AVANT la fondation (format 1)")
        code, _, _, _ = self.fonder(rechiffrer_=True)
        self.assertEqual(code, 0)
        r = self.m.coffre("logins", "--target", "perso", COFFRE_INTERVALLE_FETCH="0.001")
        self.assertCode(r, 0, "le Mac lit son perso par l'enclave, chaîne fondée")
        self.assertEqual([c["url"] for c in json.loads(r.sortie)], ["https://ex.fr/a"])

    def test_une_approbation_continue_la_chaine_fondee(self):
        self.fonder(rechiffrer_=False)
        deposer(self.guichet, demande_signee("agent-neuf", ("journal",)))
        prep = approbation.preparer_approbation(self.ctx, "agent-neuf", None)
        self.assertIn("perso", prep.rechiffrement, "jeu complet : la liste perso change, site.age est ré-enveloppé")
        a = AutoriteDeBanc(self.j)
        sortie = io.StringIO()
        try:
            with contextlib.redirect_stdout(sortie):
                self.assertEqual(approbation.executer(self.ctx, prep, a.fd_demande, a.fd_signature, False), 0)
        finally:
            a.attendre()
        self.assertEqual(self.ctx.pins().transition, 2)
        self.assertNotEqual(self.octets_serveur("cles/site.age"), None)


class AgeNeufDuMac(BancFondation):
    """P7c (PLAN § 9.11, `ceremonie-p6.md` § 2.1.1) : au plan de P6, `mac-mini` reçoit un âge NEUF, et l'ancien `portable`
    garde l'âge PARTAGÉ (celui de `cle-infra.txt`, l'identité locale du Mac, dont il a une copie).

    La garde de registre force `lire:perso` pour `mac-mini` (D1 = B) et `listes_attendues` déduplique les âges : si le Mac
    gardait l'âge partagé, la liste perso le contiendrait et l'ancien Portable lirait le perso jusqu'à sa révocation.
    Rien dans `fondation.py` ne compare l'âge du plan à l'identité locale (seul `secret.age` est rouvert par elle) : ce
    banc prouve que la parade tient — perso sans l'âge partagé, infra toujours lisible par l'identité locale — et, par
    son contrôle positif, qu'il saurait voir l'âge partagé s'il entrait dans le perso."""

    def plan_p6(self, age_mac):
        partage = self.m.public(self.ctx.config.cle_infra)
        return self.plan(appareils={
            "mac-mini": {"ssh": Cle("mac-mini").ssh, "age": age_mac, "capacites": sorted(CAPS_MAC), "actif": True},
            "portable": {"ssh": Cle("portable").ssh, "age": partage, "capacites": ["lire:infra"], "actif": True}})

    def site_s_ouvre(self, prive):
        try:
            self.ctx.age.dechiffrer_memoire(self.octets_serveur("cles/site.age"), prive)
            return True
        except ErreurCoffre:
            return False

    def test_l_age_partage_n_entre_pas_dans_le_perso_et_l_infra_reste_lisible(self):
        partage, prive_partage = self.m.public(self.ctx.config.cle_infra), self.m.prive(self.ctx.config.cle_infra)
        prive_neuf, neuf = generer_cle()
        self.assertNotEqual(neuf, partage)
        r = self.m.coffre("add", "nord", "k", "--from-stdin", "--auteur", "banc", "--motif", "infra d'avant la fondation",
                          entree=b"v", COFFRE_INTERVALLE_FETCH="0.001")
        self.assertCode(r, 0, "une entrée infra AVANT la fondation (format 1)")
        code, prep, _, _ = self.fonder(self.plan_p6(neuf), rechiffrer_=True)
        self.assertEqual(code, 0)
        self.assertLessEqual({"perso", "infra"}, set(prep.rechiffrement), "les listes perso et infra changent")
        perso, infra = self.ctx.destinataires("perso")[0], self.ctx.destinataires("infra")[0]
        self.assertNotIn(partage, perso, "l'âge partagé avec l'ancien portable est entré dans la liste perso")
        self.assertIn(neuf, perso, "l'âge neuf du Mac porte le perso")
        self.assertEqual(len(perso), 2, "perso = l'âge neuf du Mac et la clé de coffre perso, rien d'autre")
        self.assertLessEqual({partage, neuf}, set(infra), "infra : l'âge partagé (ancien portable) et l'âge neuf")
        # `site.age` suit la liste perso : l'identité neuve l'ouvre, l'identité partagée NON.
        self.assertTrue(self.site_s_ouvre(prive_neuf), "l'identité neuve du Mac n'ouvre pas cles/site.age")
        self.assertFalse(self.site_s_ouvre(prive_partage), "l'identité partagée ouvre cles/site.age")
        # L'infra reste lisible par l'identité LOCALE (cle-infra.txt) tant que l'ancien portable est actif (étape 4
        # de P6 : la nouvelle identité ne la remplace qu'après) : `secret.age` et l'entrée rechiffrée au temps R.
        r = self.m.coffre("nord", "k", COFFRE_INTERVALLE_FETCH="0.001")
        self.assertCode(r, 0, "l'infra ne se lit plus par l'identité locale")
        self.assertEqual(r.sortie, b"v\n")

    def test_controle_positif_avec_l_age_partage_le_perso_le_contient(self):
        # Le MÊME plan, l'âge du Mac étant l'âge partagé (la « baseline » écartée de ceremonie-p6 § 2.1.1) : les
        # contrôles du cas précédent voient bien l'âge partagé quand il entre dans le perso.
        partage, prive_partage = self.m.public(self.ctx.config.cle_infra), self.m.prive(self.ctx.config.cle_infra)
        code, _, _, _ = self.fonder(self.plan_p6(partage))
        self.assertEqual(code, 0)
        self.assertIn(partage, self.ctx.destinataires("perso")[0], "la baseline met l'âge partagé dans le perso")
        self.assertTrue(self.site_s_ouvre(prive_partage), "et l'identité partagée ouvre alors cles/site.age")


class Refus(BancFondation):
    def test_fondation_deux_fois(self):
        self.fonder()
        tete = self.tete()
        with self.assertRaises(ErreurCoffre) as c:
            fondation.preparer_fondation(self.ctx, self.plan())
        self.assertEqual(c.exception.code, USAGE)
        self.assertIn("déjà fondée", c.exception.message)
        self.assertEqual(self.tete(), tete)

    def test_tete_deja_fondee_pour_un_appareil_qui_n_a_pas_adopte(self):
        jeu_du_monde(self.m)  # la tête porte une chaîne ; CET appareil a toujours des épingles de format 1
        with self.assertRaises(ErreurCoffre) as c:
            fondation.preparer_fondation(self.ctx, self.plan())
        self.assertIn(c.exception.code, (USAGE, INTEGRITE))
        self.assertNotIn("déjà fondée sur cet appareil", c.exception.message)

    def test_la_tete_porte_deja_des_autorites_sans_que_les_cinq_fichiers_aient_bouge(self):
        # Les épingles de format 1 ne regardent que les cinq fichiers V1 : un `autorites.json` posé seul n'allume aucune
        # alarme. La garde de la fondation le voit, et renvoie vers l'adoption plutôt que de fonder PAR-DESSUS.
        octets = R.octets_autorites([R.Autorite("mac-se", self.j.cles["mac-se"].ssh, "*")])
        self.m.commit_serveur({"cles/autorites.json": octets}, "coffre/v1 autorites posees seules")
        tete = self.tete()
        with self.assertRaises(ErreurCoffre) as c:
            fondation.preparer_fondation(self.ctx, self.plan())
        self.assertEqual(c.exception.code, USAGE)
        self.assertIn("porte déjà une chaîne d'autorités", c.exception.message)
        self.assertEqual(self.tete(), tete)

    def test_autorite_qui_refuse_de_signer(self):
        with self.assertRaises(ErreurCoffre) as c:
            self.fonder(repondre=lambda d: {"refus": True})
        self.assertEqual(c.exception.code, REFUSE)
        self.sans_rien_publie()

    def test_signature_d_une_autorite_hors_du_plan(self):
        # `mac-se-2` n'est PAS dans le plan : sa signature, valide pour sa clé, ne vaut rien ici
        with self.assertRaises(ErreurCoffre) as c:
            self.fonder(repondre=lambda d: reponse_signee(self.j, d, "mac-se", cle="mac-se-2"))
        self.assertEqual(c.exception.code, INTEGRITE)
        self.sans_rien_publie()

    def test_ancre_fausse_refusee_a_l_adoption_et_la_vraie_passe(self):
        self.fonder()
        chaine = appareils.charger_chaine(self.ctx)
        vraie = ancre_mod.ancre(chaine.autorites)
        fausse = ("0" if vraie[0] != "0" else "1") + vraie[1:]
        with tempfile.TemporaryDirectory(dir=self.m.racine) as d:
            with self.assertRaises(ErreurCoffre) as c:
                epingles_mod.adopter(os.path.join(d, "e.json"), fausse, chaine, self.ctx.git.lire)
            self.assertEqual(c.exception.code, INTEGRITE)
            self.assertFalse(os.path.exists(os.path.join(d, "e.json")), "rien n'est écrit sur une ancre fausse")
            epingles_mod.adopter(os.path.join(d, "e.json"), vraie, chaine, self.ctx.git.lire)  # contrôle positif

    def test_plans_invalides_refuses_avant_tout(self):
        sains = self.plan()
        with open(sains) as f:
            sain = json.load(f)
        cas = {
            "clé en trop": dict(sain, extra=1),
            "format 2": dict(sain, format=2),
            "aucune autorité de portée *": dict(sain, autorites=[
                {"nom": "secours", "cle": self.j.cles["secours"].ssh, "portee": ["reprise"]}]),
            "capacité inconnue": dict(sain, appareils={"mac-mini": dict(sain["appareils"]["mac-mini"],
                                                                        capacites=["tout"])}),
            "appareil sans clé age": dict(sain, appareils={"mac-mini": {"ssh": Cle("mac-mini").ssh,
                                                                        "capacites": ["journal"], "actif": True}}),
            "nom réservé": dict(sain, appareils={"root": sain["appareils"]["mac-mini"]}),
        }
        for nom, d in cas.items():
            with self.subTest(cas=nom):
                chemin = os.path.join(self.m.racine, "mauvais.json")
                with open(chemin, "w") as f:
                    json.dump(d, f)
                with self.assertRaises(ErreurCoffre) as c:
                    fondation.preparer_fondation(self.ctx, chemin)
                self.assertEqual(c.exception.code, USAGE, c.exception.message)
                self.assertIn("--plan", c.exception.message)
                self.sans_rien_publie()
        fondation.preparer_fondation(self.ctx, sains)  # contrôle positif : le plan sain passe

    def test_aucun_appareil_ne_garde_lire_et_ecrire_perso(self):
        # La garde de registre vaut à la fondation comme ailleurs : un registre v1 sans appareil `lire:perso` ET
        # `ecrire:perso` couperait l'accès au perso (revue I7). Avec D1 = A (mac-mini sans `lire:perso`), la fondation
        # se refuse donc, bruyamment, plutôt que de livrer un registre que rien ne saurait continuer.
        d = json.load(open(self.plan()))
        d["appareils"]["mac-mini"]["capacites"] = sorted(set(CAPS_MAC) - {"lire:perso"})
        chemin = os.path.join(self.m.racine, "sans-perso.json")
        with open(chemin, "w") as f:
            json.dump(d, f)
        with self.assertRaises(ErreurCoffre) as c:
            fondation.preparer_fondation(self.ctx, chemin)
        self.assertEqual(c.exception.code, USAGE)
        self.assertIn("lire:perso ET ecrire:perso", c.exception.message)
        self.sans_rien_publie()

    def test_descripteurs_valides_avant_tout(self):
        for args in (("appareils", "fonder"), ("appareils", "fonder", "--plan", "x"),
                     ("appareils", "fonder", "--plan", "x", "--demande-fd", "5", "--signature-fd", "5")):
            with self.subTest(args=args):
                self.assertCode(self.m.coffre(*args), USAGE)
        self.sans_rien_publie()
