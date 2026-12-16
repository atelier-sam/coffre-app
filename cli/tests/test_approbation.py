"""Approbation et révocation de bout en bout (FORMAT § 11.4, PLAN P3) : préparation, signature par descripteurs,
vérification, temps T par l'opération d'administration, avance des épingles, synchroniseur, temps R.

Le monde est cohérent avec ses VRAIES clés (`jeu_monde.jeu_du_monde`) : `secret.age` est réellement déchiffré et
ré-enveloppé, et l'opération d'administration (doublure du service) juge ses stanzas contre la liste d'infra.
L'autorité qui signe tient le rôle de Coffre.app (`AutoriteDeBanc`).

Chaque refus est jugé par ce qu'il a ÉVITÉ : la tête du dépôt est inchangée (aucune transition, aucun registre).
"""
import contextlib
import io
import os

import json

from tests.outillage import BancCoffre, generer_cle  # noqa: I001 — EN PREMIER : pose le chemin de lib/identite (contexte l'importe)

from coffre_cli import appareils, approbation, enrolement
from coffre_cli import registre as R
from coffre_cli.ageoutil import lire_destinataires
from coffre_cli.codes import INCONNUE, INTEGRITE, REFUSE, USAGE, ErreurCoffre
from coffre_cli.gitoutil import empreinte_blob
from tests.jeu_chaine import appareil
from tests.jeu_monde import (AutoriteDeBanc, adopter, demande_signee, deposer, env_guichet, jeu_du_monde,
                             reponse_signee)


class BancApprobation(BancCoffre):
    def setUp(self):
        super().setUp()
        self.j = jeu_du_monde(self.m)
        self.guichet = os.path.join(self.m.racine, "guichet")
        self.env = env_guichet(self.guichet)
        self.ctx = adopter(self.m, self.j, **self.env)
        self.tete_avant = self.m.depot_serveur_obj().tete()

    def contexte(self, **env):
        self.ctx = adopter_sans_rejouer(self.m, **dict(self.env, **env))
        return self.ctx

    def executer(self, prep, repondre=None, rechiffrer_=False):
        a = AutoriteDeBanc(self.j, repondre)
        sortie = io.StringIO()
        try:
            with contextlib.redirect_stdout(sortie):
                return approbation.executer(self.ctx, prep, a.fd_demande, a.fd_signature, rechiffrer_), a, sortie.getvalue()
        finally:
            a.attendre()

    def refus(self, code, fragment, prep, repondre):
        with self.assertRaises(ErreurCoffre) as c:
            self.executer(prep, repondre)
        # EN PREMIER, la propriété qui compte : rien n'a quitté le Mac. Le code seul ne la prouve pas — sans les
        # gardes d'avant publication, la vérification d'APRÈS (tête ≠ épingles) rend aussi 8, mais trop tard.
        self.assertEqual(self.m.depot_serveur_obj().tete(), self.tete_avant, "un refus a quand même publié")
        self.assertEqual(c.exception.code, code, c.exception.message)
        self.assertIn(fragment, c.exception.message)
        self.assertEqual(self.ctx.pins().transition, 1)

    def registre_serveur(self) -> R.Registre:
        d = self.m.depot_serveur_obj()
        return R.analyser_registre(d.lire(d.blob(d.tete(), "cles/registre.json")))

    def liste_serveur(self, magasin):
        d = self.m.depot_serveur_obj()
        return lire_destinataires(d.lire(d.blob(d.tete(), "%s/.age-recipients" % magasin)).decode("ascii"))


def adopter_sans_rejouer(m, **env):
    """Un contexte NEUF du même appareil (épingles déjà adoptées sur disque) : ce que voit la commande suivante."""
    ctx = m.contexte(COFFRE_INTERVALLE_FETCH="0.001", **env)
    ctx.synchroniser(force=True, borne=60)
    return ctx


class TestApprouver(BancApprobation):
    def approuver(self, nom="agent-neuf", capacites=("journal",), accordees=None, age=None):
        """`capacites` = ce que la DEMANDE dit vouloir ; `accordees` = le `--capacites` explicite (None : l'approbateur ne
        restreint rien, donc le jeu complet, quelle que soit la demande)."""
        deposer(self.guichet, demande_signee(nom, capacites, age=age))
        return approbation.preparer_approbation(self.ctx, nom, accordees)

    def test_journal_seul_publie_la_transition_et_avance_les_epingles(self):
        prep = self.approuver(accordees=["journal"])
        self.assertEqual(prep.rechiffrement, {}, "journal seul : aucune liste de destinataires ne change")
        code, a, sortie = self.executer(prep)
        self.assertEqual(code, 0)
        self.assertIn("agent-neuf", a.demande["libelle"], "le libellé nomme l'appareil (M6)")
        self.assertIn(prep.code, a.demande["libelle"], "le libellé porte le code de comparaison")
        self.assertIn("transition 2 publiée", sortie)
        reg = self.registre_serveur()
        self.assertEqual((reg.version, reg.appareils["agent-neuf"].capacites), (2, ("journal",)))
        self.assertEqual(self.m.blob_serveur("cles/transitions/2.json") is not None, True)
        ctx = adopter_sans_rejouer(self.m, **self.env)  # la commande suivante de cet appareil : chaîne vérifiée
        self.assertEqual((ctx.pins().transition, ctx.etat.lire()["alarmes"]), (2, {}))

    def test_lire_infra_reenveloppe_secret_age_vers_la_nouvelle_liste(self):
        clair_avant = self.ctx.clair_secret_age()
        prep = self.approuver(accordees=["lire:infra"])
        self.assertEqual(set(prep.rechiffrement), {"infra"})
        self.assertNotIn("cles/site.age", prep.fichiers, "la liste perso ne change pas : site.age reste tel quel")
        code, _, _ = self.executer(prep)
        self.assertEqual(code, 0)
        neuf = prep.registre.appareils["agent-neuf"].age
        self.assertIn(neuf, self.liste_serveur("infra"))
        ctx = adopter_sans_rejouer(self.m, **self.env)
        self.assertEqual(ctx.clair_secret_age(), clair_avant, "k_secret inchangé, seule son enveloppe change")
        self.assertEqual(self.liste_serveur("perso"), lire_destinataires(
            self.j.listes({n: a for n, a in self.j.registre.appareils.items()})["perso"].decode("ascii")),
            "la liste perso n'a pas bougé")

    def test_un_fichier_change_par_un_tiers_pendant_l_invite_n_est_pas_ecrase(self):
        """R11 : `version_attendue` était relue à la tête APRÈS l'invite de signature (qui attend l'utilisateur). Un tiers qui écrit
        `infra/.age-recipients` pendant ce temps était écrasé en aveugle par une transition préparée sur l'ANCIEN état.
        Les préconditions sont figées dans la préparation : la publication est refusée, la tête reste celle du tiers.
        Contrôle positif : sans tiers, la même approbation passe (test_lire_infra_reenveloppe_…)."""
        prep = self.approuver(accordees=["lire:infra"])
        chemin = "infra/.age-recipients"
        self.assertIn(chemin, prep.fichiers)
        self.assertEqual(prep.attendues[chemin], self.m.blob_serveur(chemin), "la précondition est celle de la préparation")
        self.assertEqual(prep.attendues["cles/transitions/2.json"], "absent")
        tiers = {}

        def repondre(demande):
            d = self.m.depot_serveur_obj()
            tiers["commit"] = self.m.commit_serveur({chemin: d.lire(d.blob(d.tete(), chemin)) + b"\n"},
                                                    "coffre/v1 un tiers pendant l'invite")
            return reponse_signee(self.j, demande, "mac-se")

        with self.assertRaises(ErreurCoffre) as c:
            self.executer(prep, repondre)
        self.assertEqual(c.exception.code, INCONNUE, c.exception.message)
        self.assertEqual(self.m.depot_serveur_obj().tete(), tiers["commit"], "rien n'a écrasé l'écriture du tiers")
        self.assertIsNone(self.m.blob_serveur("cles/transitions/2.json"), "aucune transition n'est partie")

    def test_capacites_explicites_restreignent_et_remplacent_les_demandees(self):
        deposer(self.guichet, demande_signee("agent-neuf", ("journal", "lire:infra")))
        prep = approbation.preparer_approbation(self.ctx, "agent-neuf", ["journal"])
        self.assertEqual(prep.registre.appareils["agent-neuf"].capacites, ("journal",))
        self.assertEqual(prep.rechiffrement, {})
        self.assertNotIn("cles/site.age", prep.fichiers)

    def test_sans_capacites_le_jeu_complet_meme_pour_une_demande_etroite(self):
        # L'utilisateur, 15/11 : un appareil approuvé a tout, le coffre perso compris. La demande dit « journal » ; l'approbateur
        # n'a rien restreint : l'appareil reçoit les SEPT capacités (toutes sauf `autoriser`), et les trois listes changent.
        prep = self.approuver(capacites=("journal",))
        self.assertEqual(prep.registre.appareils["agent-neuf"].capacites, R.CAPACITES_APPROBATION)
        self.assertNotIn("autoriser", prep.registre.appareils["agent-neuf"].capacites, "devenir autorité est une autre cérémonie")
        self.assertEqual(set(prep.rechiffrement), {"perso", "infra", "serveur"})
        self.assertIn("accès complet", prep.libelle)
        self.assertIn(prep.code, prep.libelle)

    def test_une_identite_age_deja_portee_ne_s_approuve_pas(self):
        """R5 : deux fiches qui partageraient une identité age n'apparaîtraient qu'une fois dans les listes (dédupliquées) :
        révoquer l'une laisserait l'accès à l'autre. Refusé à l'APPROBATION, avant toute signature ; la clé de coffre perso
        non plus ; contrôle positif : une identité neuve passe."""
        for nom, age, qui in (("agent-neuf", self.m.public(self.ctx.config.cle_infra), "mac-mini"),
                              ("agent-deux", self.j.cle_perso, "clé de coffre perso")):
            with self.subTest(partage=qui), self.assertRaises(ErreurCoffre) as c:
                self.approuver(nom, age=age)
            self.assertEqual(c.exception.code, USAGE, c.exception.message)
            self.assertIn("identité age", c.exception.message)
            self.assertEqual(self.m.depot_serveur_obj().tete(), self.tete_avant, "rien n'a été publié")
        prep = self.approuver("agent-trois")
        self.assertEqual(prep.nom, "agent-trois", "contrôle positif : une identité neuve s'approuve")

    def test_le_refus_nomme_la_fiche_qui_porte_l_identite(self):
        with self.assertRaises(ErreurCoffre) as c:
            self.approuver("agent-neuf", age=self.m.public(self.ctx.config.cle_infra))
        self.assertIn("« mac-mini »", c.exception.message)

    def test_la_fiche_revoquee_garde_son_identite_et_un_doublon_ancien_reste_lisible(self):
        """Les fiches RÉVOQUÉES comptent (leur identité a lu des clés) ; mais `analyser_registre` ne refuse JAMAIS un
        doublon déjà inscrit (l'ancien `portable`) : la règle porte sur les nouvelles approbations."""
        vieux = appareil("vieux", ("journal",), actif=False)
        reg = R.analyser_registre(R.octets_registre(1, None, {"vieux": vieux}))
        self.assertEqual(R.fiche_portant_l_age(reg, vieux.age), "vieux")
        self.assertIsNone(R.fiche_portant_l_age(reg, appareil("autre", ("journal",)).age))
        commun = appareil("aa", ("journal",)).age
        doublon = R.analyser_registre(R.octets_registre(1, None, {
            "aa": appareil("aa", ("journal",), age=commun), "bb": appareil("bb", ("journal",), age=commun)}))
        self.assertEqual(sorted(doublon.appareils), ["aa", "bb"], "un doublon déjà inscrit reste lisible")

    def test_le_jeu_complet_est_toutes_les_capacites_sauf_autoriser(self):
        self.assertEqual(set(R.CAPACITES_APPROBATION), set(R.CAPACITES) - {"autoriser"})
        self.assertEqual(list(R.CAPACITES_APPROBATION), sorted(R.CAPACITES_APPROBATION), "l'ordre du littéral est celui du registre")
        self.assertEqual(enrolement.CAPACITES_PAR_DEFAUT, R.CAPACITES_APPROBATION, "la demande par défaut dit le jeu complet")

    def test_capacites_explicites_hors_registre_refusees(self):
        deposer(self.guichet, demande_signee("agent-neuf", ("journal",)))
        # `--capacites ""` donne [""] côté CLI : une capacité inconnue, pas « sans --capacites »
        for caps in ([""], ["lire:tout"], ["journal", "lire:tout"]):
            with self.subTest(caps=caps), self.assertRaises(ErreurCoffre) as c:
                approbation.preparer_approbation(self.ctx, "agent-neuf", caps)
            self.assertEqual(c.exception.code, USAGE)
            self.assertIn("--capacites", c.exception.message)
        approbation.preparer_approbation(self.ctx, "agent-neuf", ["journal", "lire:infra"])  # contrôle positif

    def test_refus_de_l_autorite(self):
        self.refus(REFUSE, "a refusé de signer", self.approuver(), lambda d: {"refus": True})

    def test_signature_d_une_autre_cle_sous_le_nom_de_l_autorite(self):
        self.refus(INTEGRITE, "", self.approuver(), lambda d: reponse_signee(self.j, d, "mac-se", cle="mac-se-2"))

    def test_autorite_de_portee_limitee_ne_signe_pas_un_ajout(self):
        self.refus(INTEGRITE, "signataire", self.approuver(), lambda d: reponse_signee(self.j, d, "secours"))

    def test_signatures_incompletes(self):
        def une_seule(d):
            r = reponse_signee(self.j, d)
            del r["signatures"]["transition"]
            return r
        self.refus(INTEGRITE, "signatures hors de ce qui a été demandé", self.approuver(), une_seule)

    def test_demande_invalide_ne_s_approuve_pas(self):
        deposer(self.guichet, demande_signee("agent-faux", signe_par="intrus"))
        liste = enrolement.lire_demandes(self.ctx)
        with self.assertRaises(ErreurCoffre) as c:
            approbation.preparer_approbation(self.ctx, liste[0].id[:8], None)
        self.assertEqual(c.exception.code, USAGE)
        self.assertIn("refusée à l'approbation", c.exception.message)

    def test_synchroniseur_de_l_hote(self):
        self.contexte(COFFRE_ADMIN_SYNCHRONISEUR="/usr/bin/false")
        code, _, _ = self.executer(self.approuver())
        self.assertEqual(code, INCONNUE, "synchroniseur en échec : la transition est publiée, l'issue est dite")
        self.assertIsNotNone(self.m.blob_serveur("cles/transitions/2.json"))
        self.contexte(COFFRE_ADMIN_SYNCHRONISEUR="/usr/bin/true")
        code, _, sortie = self.executer(self.approuver("agent-deux"))
        self.assertEqual(code, 0)
        self.assertIn("registre appliqué", sortie)


class TestRevoquer(BancApprobation):
    def test_revocation_retire_la_cle_de_la_liste_et_marque_l_appareil(self):
        portable_age = self.j.registre.appareils["portable"].age
        self.assertIn(portable_age, self.liste_serveur("infra"))
        prep = approbation.preparer_revocation(self.ctx, "portable")
        self.assertEqual(set(prep.rechiffrement), {"infra"})
        code, a, _ = self.executer(prep)
        self.assertEqual(code, 0)
        self.assertEqual(a.demande["operation"], "revocation")
        self.assertFalse(self.registre_serveur().appareils["portable"].actif, "un révoqué reste inscrit, inactif")
        self.assertNotIn(portable_age, self.liste_serveur("infra"))

    def test_revocation_d_un_appareil_d_infra_ne_touche_pas_site_age_et_ne_dit_que_k_secret(self):
        prep = approbation.preparer_revocation(self.ctx, "portable")  # journal + lire:infra : pas dans la liste perso
        self.assertNotIn("cles/site.age", prep.fichiers, "la liste perso ne change pas : site.age reste tel quel")
        self.assertIn("k_secret", prep.avertissement)
        self.assertNotIn("k_site", prep.avertissement, "il n'a jamais ouvert site.age")
        _, _, sortie = self.executer(prep)
        self.assertIn(prep.avertissement, sortie, "dit à l'utilisateur à la fin de la révocation")
        # contrôle positif : un appareil qui ne lisait rien n'a rien d'exposé à dire
        self.assertIsNone(approbation._exposition("x", R.Appareil("x", "s", "a", ("journal",), True)))

    def test_mac_mini_ne_se_revoque_pas_hors_reprise(self):
        with self.assertRaises(ErreurCoffre) as c:
            approbation.preparer_revocation(self.ctx, "mac-mini")
        self.assertEqual(c.exception.code, USAGE)
        self.assertIn("ne se révoque pas", c.exception.message)

    def test_appareil_inconnu_ou_deja_revoque(self):
        for nom in ("fantome", "portable"):
            if nom == "portable":
                self.executer(approbation.preparer_revocation(self.ctx, "portable"))
                self.ctx = adopter_sans_rejouer(self.m, **self.env)
            with self.subTest(nom=nom), self.assertRaises(ErreurCoffre) as c:
                approbation.preparer_revocation(self.ctx, nom)
            self.assertEqual(c.exception.code, USAGE)

    def test_temps_r_rechiffre_les_entrees_d_infra(self):
        self.m.poser_secrets({("svc", "token"): "VAL-banc-1", ("svc", "autre"): "VAL-banc-2"})
        self.ctx = adopter_sans_rejouer(self.m, **self.env)
        prep = approbation.preparer_revocation(self.ctx, "portable")
        code, _, _ = self.executer(prep, rechiffrer_=True)
        self.assertEqual(code, 0)
        ctx = adopter_sans_rejouer(self.m, **self.env)
        compteur = appareils.compteur_rechiffrement(ctx, "infra")
        self.assertEqual(compteur["faits"], compteur["total"], "temps R complet")
        r = self.m.coffre("svc", "token", COFFRE_INTERVALLE_FETCH="0.001")
        self.assertCode(r, 0)
        self.assertEqual(r.sortie, b"VAL-banc-1\n", "l'entrée se lit encore après rechiffrement")


class JeuComplet(BancApprobation):
    """« Tout pour tout appareil approuvé » : l'appareil approuvé reçoit le jeu complet, et
    `cles/site.age` le suit — ré-enveloppé vers la nouvelle liste perso dans la MÊME transition, `k_site` inchangé.

    L'appareil neuf est un vrai porteur de clé age (fichier d'identité jetable) qui lit SANS enclave : la seule chose
    qui lui ouvre le perso est `site.age` à la tête. Chaque refus a son contrôle positif dans le même cas."""

    def setUp(self):
        super().setUp()
        prive, self.public = generer_cle()
        self.prive = prive
        self.cle_neuf = os.path.join(self.m.racine, "cle-agent-neuf.txt")
        with open(self.cle_neuf, "w") as f:
            f.write("# public key: %s\n%s\n" % (self.public, prive))
        os.chmod(self.cle_neuf, 0o600)
        r = self.m.coffre("site-add", "--url", "https://ex.fr/a", "--user", "alice", "--pass-stdin", entree=b"mdp-1",
                          COFFRE_INTERVALLE_FETCH="0.001")
        self.assertCode(r, 0, "une entrée perso écrite par le Mac AVANT l'approbation")

    def approuver_complet(self, rechiffrer_):
        deposer(self.guichet, demande_signee("agent-neuf", ("journal",), age=self.public))
        prep = approbation.preparer_approbation(self.ctx, "agent-neuf", None)
        # Le LOT, avant tout envoi : la règle de transition (« site change si et seulement si la liste perso change ») et
        # le service refusent aussi un lot sans site.age, mais c'est ICI que l'approbation est jugée sur ce qu'elle a posé.
        self.assertIn("cles/site.age", prep.fichiers, "la liste perso change : site.age est ré-enveloppé dans le lot")
        code, a, sortie = self.executer(prep, rechiffrer_=rechiffrer_)
        self.assertEqual(code, 0)
        return prep, sortie

    def lire_par_le_neuf(self):
        return self.m.coffre("logins", "--target", "perso", COFFRE_INTERVALLE_FETCH="0.001",
                             COFFRE_IDENTITE_ENCLAVE=os.path.join(self.m.racine, "absente"), COFFRE_CLE_INFRA=self.cle_neuf)

    def octets_serveur(self, chemin):
        d = self.m.depot_serveur_obj()
        return d.lire(d.blob(d.tete(), chemin))

    def test_site_age_suit_la_liste_perso_dans_la_meme_transition(self):
        clair_avant = self.ctx.clair_site_age()
        sha_avant = self.ctx.epingle("cles/site.age")
        prep, _ = self.approuver_complet(rechiffrer_=False)
        t = R.analyser_transition(prep.transition)
        self.assertNotEqual(t.apres.site, t.avant.site, "la liste perso change : site change dans la transition")
        self.assertEqual(t.apres.site, empreinte_blob(prep.fichiers["cles/site.age"]))
        self.assertEqual(t.avant.site, sha_avant)
        site = self.octets_serveur("cles/site.age")
        self.assertEqual(empreinte_blob(site), t.apres.site, "ce qui est publié est ce que la transition épingle")
        self.assertEqual(self.ctx.age.dechiffrer_memoire(site, self.prive), clair_avant,
                         "le NOUVEL appareil ouvre site.age, et c'est le même k_site")
        self.assertEqual(self.ctx.age.dechiffrer_memoire(site, self.m.prive(self.ctx.config.cle_infra)), clair_avant,
                         "le Mac l'ouvre toujours")

    def test_apres_le_temps_r_le_nouvel_appareil_lit_le_perso_sans_enclave(self):
        self.approuver_complet(rechiffrer_=True)
        r = self.lire_par_le_neuf()
        self.assertCode(r, 0, "lecture perso par le nouvel appareil après R")
        self.assertEqual([c["url"] for c in json.loads(r.sortie)], ["https://ex.fr/a"])
        self.assertIn("lecture perso par l'appareil", r.erreur)

    def test_avant_le_temps_r_le_nouvel_appareil_est_refuse_avec_un_message_dedie(self):
        prep, _ = self.approuver_complet(rechiffrer_=False)
        r = self.lire_par_le_neuf()
        self.assertCode(r, INTEGRITE, "entrées perso pas encore rechiffrées pour lui")
        self.assertIn("rechiffrement du perso pas encore fait pour cet appareil", r.erreur)
        self.assertEqual(r.sortie, b"")
        approbation.temps_r(self.ctx, prep)  # contrôle positif : le temps R fait, la même commande passe
        self.assertCode(self.lire_par_le_neuf(), 0)

    def test_revocation_ferme_site_age_a_la_tete_mais_pas_la_copie_ancienne(self):
        clair = self.ctx.clair_site_age()
        self.approuver_complet(rechiffrer_=True)
        copie_ancienne = self.octets_serveur("cles/site.age")  # celle que l'appareil a pu lire tant qu'il était inscrit
        self.assertCode(self.lire_par_le_neuf(), 0)
        self.ctx = adopter_sans_rejouer(self.m, **self.env)
        prep = approbation.preparer_revocation(self.ctx, "agent-neuf")
        self.assertEqual(set(prep.rechiffrement), {"perso", "infra", "serveur"})
        self.assertIn("cles/site.age", prep.fichiers, "la liste perso change : site.age est ré-enveloppé sans lui")
        code, _, sortie = self.executer(prep, rechiffrer_=True)
        self.assertEqual(code, 0)
        tete = self.octets_serveur("cles/site.age")
        self.assertNotEqual(tete, copie_ancienne)
        with self.assertRaises(ErreurCoffre, msg="le révoqué ouvre encore site.age À LA TÊTE"):
            self.ctx.age.dechiffrer_memoire(tete, self.prive)
        self.assertEqual(self.ctx.age.dechiffrer_memoire(copie_ancienne, self.prive), clair,
                         "sa copie ANCIENNE s'ouvre toujours, avec le même k_site : D5, dit au rapport")
        self.assertEqual(self.ctx.clair_site_age(), clair, "k_site n'a pas tourné, et le Mac l'ouvre à la tête")
        r = self.lire_par_le_neuf()
        self.assertCode(r, INTEGRITE, "le révoqué n'est plus dans la liste perso")
        self.assertIn("n'est pas destinataire de perso/.age-recipients", r.erreur)
        # le RAPPORT le dit : k_site ET k_secret connus de l'appareil, perso à considérer comme exposé
        self.assertIn("k_site et k_secret", sortie)
        self.assertIn("ne les renouvelle PAS", sortie)
        self.assertIn("à considérer comme exposés", sortie)


class TestDescripteurs(BancApprobation):
    def test_descripteurs_valides_avant_tout(self):
        for args in (("approuver", "agent-neuf"), ("approuver", "agent-neuf", "--demande-fd", "5"),
                     ("approuver", "agent-neuf", "--demande-fd", "5", "--signature-fd", "5"),
                     ("revoquer", "portable", "--demande-fd", "abc", "--signature-fd", "6")):
            with self.subTest(args=args):
                r = self.m.coffre(*args, **self.env)
                self.assertCode(r, USAGE)
        self.assertEqual(self.m.depot_serveur_obj().tete(), self.tete_avant)
