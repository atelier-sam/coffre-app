"""L'avance des épingles le long de la chaîne d'autorités, par le VRAI `Contexte.synchroniser` (FORMAT § 11.4-11.5).

Le dépôt « serveur » du monde de banc reçoit des commits DIRECTS (ce que fait un serveur, honnête ou compromis) ;
la CLI doit n'avancer ses épingles que par des transitions VÉRIFIÉES, et lever les deux alarmes bloquantes de la
chaîne (`recul-transition`, `bifurcation`) quand le dépôt n'est plus celui qu'elle a adopté. Un commit par transition,
comme le fait l'opération d'administration : les états intermédiaires existent dans l'histoire, la CLI les lit.
"""
import copy
import json
import os

from coffre_cli import avance
from coffre_cli import ancre as ancre_mod
from coffre_cli import epingles as epingles_mod
from coffre_cli.codes import INTEGRITE, ErreurCoffre
from tests.jeu_chaine import CHEMINS_V1, Jeu, appareil
from tests.outillage import BancCoffre
from tests.test_chaine_autorites import PORTABLE, jeu_a_deux, mac_et_portable


def fichiers_de(j: Jeu, numero: int = 0) -> dict:
    """Les fichiers que le dépôt porte quand la chaîne du jeu en est à sa dernière transition (ou à `numero`)."""
    fichiers = {c: j.lecteur(j.etat.blobs[c]) for c in CHEMINS_V1}
    if j.etat.site is not None:
        fichiers["cles/site.age"] = j.lecteur(j.etat.site)
    fichiers["cles/autorites.json"] = j.autorites.octets
    fichiers["cles/registre.json"] = j.registre.octets
    fichiers["cles/registre.json.sig"] = j.sig_registre or j.signer_registre()
    for n, (octets, sig) in enumerate(j.transitions, 1):
        fichiers["cles/transitions/%d.json" % n] = octets
        fichiers["cles/transitions/%d.json.sig" % n] = sig
    return fichiers


class BancAvance(BancCoffre):
    def setUp(self):
        super().setUp()
        self.j = jeu_a_deux()
        self.publier()

    def publier(self):
        self.m.commit_serveur(fichiers_de(self.j), "coffre/v1 cles banc")

    def ajouter_une_transition(self, **options):
        self.j.avancer(options.pop("type_", "ajout"),
                       options.pop("appareils", {**mac_et_portable(), "agent-%d" % len(self.j.transitions):
                                                 appareil("agent-%d" % len(self.j.transitions), PORTABLE)}),
                       **options)

    def ctx(self, **env):
        return self.m.contexte(COFFRE_INTERVALLE_FETCH="0.001", **env)

    def adopter(self, ctx=None):
        ctx = ctx or self.ctx()
        ctx.synchroniser(force=True, borne=20)
        epingles_mod.adopter(ctx.config.epingles, ancre_mod.ancre(self.j.autorites.octets), self.j.chaine(), ctx.git.lire)
        ctx.invalider_epingles()
        ctx.synchroniser(force=True, borne=20)  # l'alarme « appareil non migré » tombe avec l'adoption
        return ctx

    def alarmes(self, ctx):
        return ctx.etat.lire()["alarmes"]


class TestAvanceDeLaChaine(BancAvance):
    def test_appareil_non_migre_est_dit_comme_tel(self):
        ctx = self.ctx()
        ctx.synchroniser(force=True, borne=20)
        a = self.alarmes(ctx)
        self.assertIn("epingle", a)
        self.assertIn("appareil non migré", a["epingle"]["detail"])
        self.assertIn("coffre appareils adopter", a["epingle"]["detail"])
        self.assertEqual(ctx.pins().format, 1)  # aucune adoption silencieuse

    def test_l_adoption_ne_leve_aucune_alarme(self):
        ctx = self.adopter()
        self.assertTrue(ctx.synchroniser(force=True, borne=20))
        self.assertEqual(self.alarmes(ctx), {})
        self.assertEqual((ctx.pins().format, ctx.pins().transition), (3, 1))

    def test_une_transition_verifiee_avance_les_epingles(self):
        ctx = self.adopter()
        self.ajouter_une_transition()
        self.publier()
        self.assertTrue(ctx.synchroniser(force=True, borne=20))
        self.assertEqual(self.alarmes(ctx), {})
        p = ctx.pins()
        self.assertEqual((p.transition, p.blobs["cles/registre.json"]), (2, self.j.etat.registre))
        self.assertEqual(p.blobs["infra/.age-recipients"], self.j.etat.blobs["infra/.age-recipients"])
        with open(ctx.config.epingles) as f:  # le fichier est celui de la nouvelle épingle, jamais un mélange
            d = json.load(f)
        self.assertEqual((d["format"], d["transition"]), (3, 2))
        self.assertEqual(d["blobs"]["cles/site.age"], self.j.etat.site)  # `site.age` est épinglé comme le reste

    def test_plusieurs_transitions_d_un_coup(self):
        ctx = self.adopter()
        for _ in range(3):
            self.ajouter_une_transition()
            self.m.commit_serveur({k: v for k, v in fichiers_de(self.j).items()}, "coffre/v1 cles banc")
        self.assertTrue(ctx.synchroniser(force=True, borne=20))
        self.assertEqual((ctx.pins().transition, self.alarmes(ctx)), (4, {}))

    def test_le_lot_est_borne_et_la_suite_vient_au_fetch_suivant(self):
        ctx = self.adopter()
        for _ in range(3):
            self.ajouter_une_transition()
            self.publier()
        ancien, avance.LOT_MAX = avance.LOT_MAX, 2
        try:
            ctx.synchroniser(force=True, borne=20)
            self.assertEqual(ctx.pins().transition, 3)
            ctx.synchroniser(force=True, borne=20)
        finally:
            avance.LOT_MAX = ancien
        self.assertEqual((ctx.pins().transition, self.alarmes(ctx)), (4, {}))

    def test_transition_mal_signee_n_avance_rien(self):
        ctx = self.adopter()
        self.ajouter_une_transition(sig_de="mac-se-2")  # une clé qui n'est PAS l'autorité nommée
        self.publier()
        ctx.synchroniser(force=True, borne=20)
        self.assertEqual(ctx.pins().transition, 1)
        a = self.alarmes(ctx)
        self.assertIn("epingle", a)  # la tête n'est plus celle des épingles : écritures refusées
        self.assertNotIn("recul-transition", a)
        r = self.m.coffre("diagnostic", "--hors-ligne", "--json")
        self.assertEqual(r.code, INTEGRITE, r.erreur)

    def test_signature_du_secours_hors_portee_n_avance_rien(self):
        ctx = self.adopter()
        self.ajouter_une_transition(signataire="secours")
        self.publier()
        ctx.synchroniser(force=True, borne=20)
        self.assertEqual(ctx.pins().transition, 1)

    def test_registre_incoherent_avec_les_listes_n_avance_rien(self):
        ctx = self.adopter()
        j = self.j
        tout = {**mac_et_portable(), "intrus": appareil("intrus", PORTABLE)}
        j.avancer("ajout", tout, listes=j.listes(mac_et_portable()), rechiffrement={})  # le registre promet plus
        self.publier()
        ctx.synchroniser(force=True, borne=20)
        self.assertEqual(ctx.pins().transition, 1)

    def test_verificateur_absent_n_avance_rien_code_10(self):
        ctx = self.adopter()
        self.ajouter_une_transition()
        self.publier()
        ctx.git.fetch(20)  # le fetch seul : c'est `synchroniser` qui lance l'avance, ici on la joue à la main
        tete = ctx.git.resoudre()
        res = avance.tenter(ctx, tete, ssh_keygen="/inexistant/ssh-keygen")
        self.assertFalse(res.avancee)
        self.assertTrue(any("code 10" in m for m in res.messages), res.messages)
        self.assertEqual(ctx.pins().transition, 1)
        self.assertTrue(avance.tenter(ctx, tete).avancee, "contrôle positif : le vrai vérificateur avance")
        self.assertEqual(ctx.pins().transition, 2)

    def test_registre_de_tete_sans_signature_n_avance_pas(self):
        """R15 (PREUVE par ce test, constat de Codex 13 que Sonnet contestait) : AVANT le correctif, une transition valide
        dont le registre de tête n'avait pas de `.sig` AVANÇAIT (le registre est lié par `apres.registre` dans la transition
        signée, mais `avance` ne lisait jamais le `.sig`, que seul l'hôte applique) : appareil et hôte divergeaient."""
        self._refuse_puis_avance_avec_le_vrai_sig(self._tete_avec_sig_registre(None))

    def _tete_avec_sig_registre(self, sig):
        """Une transition VALIDE publiée avec un `cles/registre.json.sig` que `sig(j)` rend (None : absent). Rend le ctx."""
        ctx = self.adopter()
        self.ajouter_une_transition()
        fichiers = fichiers_de(self.j)
        if sig is None:
            fichiers.pop("cles/registre.json.sig")
        else:
            fichiers["cles/registre.json.sig"] = sig(self.j)
        self.m.commit_serveur(fichiers, "coffre/v1 cles banc : registre de tête à signature douteuse")
        ctx.synchroniser(force=True, borne=20)
        return ctx

    def _refuse_puis_avance_avec_le_vrai_sig(self, ctx):
        self.assertEqual(ctx.pins().transition, 1, "un registre de tête sans bonne signature `coffre-registre` n'avance pas")
        self.publier()  # contrôle positif : la MÊME transition avec le vrai `.sig` avance
        ctx.synchroniser(force=True, borne=20)
        self.assertEqual(ctx.pins().transition, 2)

    def test_registre_de_tete_signe_dans_le_mauvais_espace_de_noms_n_avance_pas(self):
        self._refuse_puis_avance_avec_le_vrai_sig(self._tete_avec_sig_registre(
            lambda j: j.cles["mac-se"].signer(j.registre.octets, "coffre-transition")))

    def test_registre_de_tete_a_signature_quelconque_n_avance_pas(self):
        self._refuse_puis_avance_avec_le_vrai_sig(self._tete_avec_sig_registre(lambda j: b"pas une signature\n"))

    def test_registre_de_tete_signe_par_une_autre_cle_que_les_autorites_n_avance_pas(self):
        self._refuse_puis_avance_avec_le_vrai_sig(self._tete_avec_sig_registre(
            lambda j: j.cles["mac-se-2"].signer(j.registre.octets, "coffre-registre")))  # une clé du jeu, hors des autorités

    def test_la_signature_du_registre_n_est_jugee_qu_a_la_tete_d_un_lot_borne(self):
        """Lot borné : le `.sig` du dépôt est celui de la TÊTE, il ne dit rien d'un registre intermédiaire. L'avance d'un
        lot qui n'atteint pas la tête ne le juge donc pas (sinon elle refuserait à tort) ; le dernier lot, lui, le juge."""
        ctx = self.adopter()
        for _ in range(3):
            self.ajouter_une_transition()
            self.publier()  # un commit par transition : le registre de chaque étape doit être lisible au dépôt
        ancien, avance.LOT_MAX = avance.LOT_MAX, 2
        try:
            ctx.synchroniser(force=True, borne=20)
            self.assertEqual(ctx.pins().transition, 3, "le premier lot (2 sur 3) n'atteint pas la tête : pas de contrôle du .sig")
            ctx.synchroniser(force=True, borne=20)
        finally:
            avance.LOT_MAX = ancien
        self.assertEqual((ctx.pins().transition, self.alarmes(ctx)), (4, {}))

    def test_registre_aux_octets_alteres_n_avance_pas_meme_signe_pour_ces_octets(self):
        """R15, contrôle négatif : ce qui protège est la LIAISON transition signée -> empreinte du registre, pas le `.sig`.
        Un registre aux octets que la transition ne désigne pas n'avance jamais, même avec un `.sig` valable pour lui."""
        ctx = self.adopter()
        self.ajouter_une_transition()
        fichiers = fichiers_de(self.j)
        fichiers["cles/registre.json"] = fichiers["cles/registre.json"] + b" "
        fichiers["cles/registre.json.sig"] = self.j.cles["mac-se"].signer(fichiers["cles/registre.json"], "coffre-registre")
        self.m.commit_serveur(fichiers, "coffre/v1 cles banc : registre altéré, signé pour ses nouveaux octets")
        ctx.synchroniser(force=True, borne=20)
        self.assertEqual(ctx.pins().transition, 1, "un registre autre que celui de la transition signée n'avance JAMAIS")
        self.publier()  # contrôle positif : le registre fidèle, vrai .sig
        ctx.synchroniser(force=True, borne=20)
        self.assertEqual(ctx.pins().transition, 2)

    def test_registre_de_tete_different_du_designe_n_avance_pas_meme_avec_le_sig_du_designe(self):
        """R15b — le `.sig` vaut pour le registre que la dernière transition DÉSIGNE, mais `registre.json` en tête a d'autres
        octets (un espace de plus) : l'hôte lirait ceux-là avec cette signature et refuserait ; l'appareil, lui, avançait
        et signalait l'écart APRÈS avoir écrit ses épingles. Il doit refuser AVANT. Contrôle positif : le registre fidèle."""
        ctx = self.adopter()
        self.ajouter_une_transition()
        self.publier()  # l'état fidèle existe dans l'histoire : le registre DÉSIGNÉ est un objet du clone (sans lui, refus banal)
        fichiers = fichiers_de(self.j)  # `.sig` = le vrai, celui du registre désigné
        fichiers["cles/registre.json"] = fichiers["cles/registre.json"] + b" "
        self.m.commit_serveur(fichiers, "coffre/v1 cles banc : registre de tête ≠ celui que la transition désigne")
        ctx.synchroniser(force=True, borne=20)
        self.assertEqual(ctx.pins().transition, 1, "les épingles n'ont pas avancé : l'écart se dit APRÈS coup, jamais écrit")
        self.assertIn("epingle", self.alarmes(ctx), "l'écart reste signalé : la tête n'est plus celle des épingles")
        self.publier()
        ctx.synchroniser(force=True, borne=20)
        self.assertEqual(ctx.pins().transition, 2)

    def test_epingles_de_format_1_ne_sont_jamais_avancees(self):
        ctx = self.ctx()
        ctx.synchroniser(force=True, borne=20)
        self.ajouter_une_transition()
        self.publier()
        ctx.synchroniser(force=True, borne=20)
        self.assertEqual(ctx.pins().format, 1)

    def test_une_liste_perso_qui_change_epingle_le_nouveau_site_age(self):
        """FORMAT § 12 : `site.age` suit la liste perso ; l'épingle suit `site.age` (sinon l'avance épinglerait un fichier
        que l'appareil ne lira jamais). Contrôle positif : une transition qui ne touche pas au perso garde la même épingle."""
        ctx = self.adopter()
        avant = ctx.pins().blobs["cles/site.age"]
        self.ajouter_une_transition()  # un appareil lire:infra : la liste perso ne bouge pas
        self.publier()
        ctx.synchroniser(force=True, borne=20)
        self.assertEqual((ctx.pins().transition, ctx.pins().blobs["cles/site.age"]), (2, avant))
        self.ajouter_une_transition(appareils={**mac_et_portable(), "agent-9": appareil("agent-9", ("journal", "lire:perso"))})
        self.publier()
        ctx.synchroniser(force=True, borne=20)
        self.assertEqual(ctx.pins().transition, 3)
        self.assertNotEqual(ctx.pins().blobs["cles/site.age"], avant)
        self.assertEqual(ctx.pins().blobs["cles/site.age"], self.j.etat.site)
        self.assertEqual(self.alarmes(ctx), {})

    def test_site_age_substitue_par_le_depot_leve_l_alarme_epingle(self):
        """Un serveur qui remplace `cles/site.age` sans transition : l'épingle ne bouge pas, l'alarme `epingle` se lève
        (écritures refusées). Contrôle positif : la même tête, `site.age` intact, ne lève rien."""
        ctx = self.adopter()
        self.assertEqual(self.alarmes(ctx), {})
        self.m.commit_serveur({"cles/site.age": b"site.age:substitue"}, "coffre/v1 cles banc")
        ctx.synchroniser(force=True, borne=20)
        self.assertIn("epingle", self.alarmes(ctx))
        self.assertIn("cles/site.age", self.alarmes(ctx)["epingle"]["detail"])

    def test_diagnostic_montre_les_huit_epingles(self):
        self.adopter()
        r = self.m.coffre("diagnostic", "--hors-ligne", "--json")
        self.assertEqual(r.code, 0, r.erreur)
        ep = json.loads(r.sortie)["epingles"]
        self.assertEqual(set(ep), set(epingles_mod.CHEMINS_V3))
        self.assertTrue(all(v["egal"] for v in ep.values()))


class TestAlarmesDeLaChaine(BancAvance):
    def test_recul_de_transition_bloque_les_ecritures_et_se_leve_seul(self):
        self.ajouter_une_transition()
        self.publier()
        ctx = self.adopter()  # adopte à la transition 2
        self.assertEqual(ctx.pins().transition, 2)
        self.m.commit_serveur({"cles/transitions/2.json": None, "cles/transitions/2.json.sig": None}, "recul")
        ctx.synchroniser(force=True, borne=20)
        a = self.alarmes(ctx)
        self.assertIn("recul-transition", a)
        self.assertEqual(ctx.pins().transition, 2)  # l'épingle ne bouge jamais en arrière
        with self.assertRaises(ErreurCoffre) as e:
            ctx.preparer_ecriture()
        self.assertEqual(e.exception.code, INTEGRITE)
        self.assertIn("recul-transition", e.exception.message)
        # le dépôt redevient celui que l'appareil a adopté : l'alarme tombe d'elle-même
        self.publier()
        ctx.synchroniser(force=True, borne=20)
        self.assertNotIn("recul-transition", self.alarmes(ctx))

    def test_bifurcation_bloque_les_ecritures(self):
        parallele = copy.deepcopy(self.j)  # même passé (transition 1), autre transition 2 : une histoire parallèle
        self.ajouter_une_transition()
        self.publier()
        ctx = self.adopter()
        self.assertEqual(ctx.pins().transition, 2)
        # Le dépôt présente une autre transition 2, signée par la bonne autorité, qui mène au MÊME état (type différent) :
        # seuls les octets de la transition changent, donc seule l'alarme de bifurcation peut tenir (pas `epingle`).
        parallele.avancer("rotation", {**mac_et_portable(), "agent-1": appareil("agent-1", PORTABLE)})
        self.assertNotEqual(parallele.transitions[1][0], self.j.transitions[1][0])
        self.assertEqual(parallele.etat, self.j.etat)
        self.m.commit_serveur(fichiers_de(parallele), "bifurcation")
        ctx.synchroniser(force=True, borne=20)
        self.assertEqual(set(self.alarmes(ctx)), {"bifurcation"})
        self.assertEqual(ctx.pins().transition, 2)  # l'épingle reste sur l'histoire adoptée
        with self.assertRaises(ErreurCoffre) as e:
            ctx.preparer_ecriture()
        self.assertEqual(e.exception.code, INTEGRITE)
        self.assertIn("bifurcation", e.exception.message)


class TestLecteursDeLaCle(BancAvance):
    def test_un_appareil_qui_n_a_pas_adopte_garde_ses_lectures(self):
        """Les épingles de format 1 restent lisibles et rien ne s'écrit : c'est la compatibilité ascendante."""
        ctx = self.ctx()
        self.assertEqual(sorted(ctx.epingles()), sorted(epingles_mod.CHEMINS_V1))
        self.assertEqual(ctx.chemins_epingles(), tuple(epingles_mod.CHEMINS_V1))
