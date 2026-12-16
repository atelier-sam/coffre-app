"""Écriture `coffre add` : codes 0/1/2/3/5/6/7/8/11 (API.md § 4, R17) et lire ses écritures (R16).

Les pannes sont celles d'un vrai réseau : paquets PERDUS (un faux ssh qui ne répond jamais, pas un
port fermé), réponse perdue APRÈS traitement, autre appareil qui écrit juste avant nous.
"""
import json
import os
import time
import unittest

from tests.outillage import BancCoffre, sauter_en_mode_reel, seulement_en_mode_reel


def nb_commits(m):
    return len(m.serveur_git("rev-list", "main").split())


class Codes(BancCoffre):
    def test_creation_puis_version(self):
        self.assertCode(self.m.ajouter("nord", "k", "v1"), 0)
        n = nb_commits(self.m)
        self.assertCode(self.m.ajouter("nord", "k", "v2"), 1, "existe sans --force")
        self.assertEqual(nb_commits(self.m), n, "rien ne doit être écrit")
        self.assertEqual(self.m.coffre("nord", "k").sortie, b"v1\n")
        self.assertCode(self.m.ajouter("nord", "k", "v2", force=True), 0)
        self.assertEqual(nb_commits(self.m), n + 1)
        self.assertEqual(self.m.coffre("nord", "k").sortie, b"v2\n")

    def test_valeur_identique_aucune_version(self):
        self.assertCode(self.m.ajouter("nord", "k", "v1"), 0)
        n = nb_commits(self.m)
        for force in (False, True):
            r = self.m.ajouter("nord", "k", "v1", force=force)
            self.assertCode(r, 0)
            self.assertIn("déjà à jour", r.erreur)
        self.assertEqual(nb_commits(self.m), n)

    @sauter_en_mode_reel("panne injectée par scénario du faux ssh : connexion refusée avant tout envoi")
    def test_connexion_impossible_rien_envoye(self):
        self.m.scenario(**{"upload-pack": ["injoignable"]})
        avant = self.m.serveur_git("rev-parse", "main")
        r = self.m.ajouter("nord", "k", "v")
        self.assertCode(r, 3)
        self.assertEqual(self.m.serveur_git("rev-parse", "main"), avant)
        self.assertNotIn('"genre": "api"', self.m.argv_ssh(), "une requête est partie malgré le code 3")

    @sauter_en_mode_reel("panne injectée par scénario : paquets perdus pendant le fetch")
    def test_paquets_perdus_avant_envoi_rend_3_dans_la_borne(self):
        self.m.scenario(**{"upload-pack": [{"type": "muet_sigterm"}]})
        t = time.monotonic()
        r = self.m.coffre("add", "nord", "k", "--from-stdin", "--auteur", "banc", "--motif", "essai de gel",
                          entree=b"v", borne=180,  # un gel rougit, il ne pend pas
                          COFFRE_BORNE_FETCH_ECRITURE="2")
        duree = time.monotonic() - t
        self.assertCode(r, 3)
        self.assertLess(duree, 40, "la borne n'a pas borné (SIGTERM ignoré ⇒ SIGKILL attendu)")
        self.assertNotIn('"genre": "api"', self.m.argv_ssh())
        with open(os.path.join(self.m.etat, "etat.json")) as f:
            self.assertIn("borné", json.load(f)["derniere_erreur_fetch"])

    @sauter_en_mode_reel("panne injectée par scénario : réponse perdue APRÈS traitement")
    def test_reponse_perdue_apres_envoi_rend_5_et_la_relecture_voit_l_ecriture(self):
        self.m.poser_secrets({("nord", "k"): "v1"})
        self.m.scenario(api=["reponse_perdue"])
        r = self.m.ajouter("nord", "k", "v2", force=True)
        self.assertCode(r, 5)
        self.assertIn("issue inconnue", r.erreur)
        # l'issue était inconnue du CLIENT, pas du serveur : relire montre l'écriture
        r = self.m.coffre("nord", "k")
        self.assertCode(r, 0)
        self.assertEqual(r.sortie, b"v2\n")

    @sauter_en_mode_reel("panne injectée par scénario : service muet après le fetch")
    def test_service_muet_apres_fetch_rend_5(self):
        self.m.scenario(api=["muet"])
        r = self.m.ajouter("nord", "k", "v", COFFRE_BORNE_API="2")
        self.assertCode(r, 5)

    @sauter_en_mode_reel("codes du portier et corps d'erreur FORCÉS par scénario (le réel est joué par test_service_arrete_rend_3 et les bancs d'A)")
    def test_portier(self):
        """Chaque code du portier et chaque corps d'erreur servi (API.md, construction du 27/09)."""
        etapes = [
            ("portier_75", 3),  # rien n'est parti
            ("portier_76", 5),  # partie et traitée, réponse perdue
            ("portier_76_avant", 5),  # partie, non traitée : on ne peut pas le savoir, donc 5
            ("portier_77", 7),
            ("illisible", 5),
            ({"type": "statut", "statut": 403, "corps": {"erreur": "appareil_refuse"}}, 7),  # retiré ENTRE fetch et envoi
            ({"type": "statut", "statut": 403, "corps": {"erreur": "capacite_refusee", "capacite": "ecrire:infra"}}, 11),
            ({"type": "statut", "statut": 403, "corps": {"erreur": "capacite_refusee"}}, 11),  # sans nom : 11 quand même
            ({"type": "statut", "statut": 404, "corps": {"erreur": "route_inconnue"}}, 2),
            ({"type": "statut", "statut": 405, "corps": {"erreur": "methode_non_admise"}}, 2),
            ({"type": "statut", "statut": 413, "corps": {"erreur": "trop_grand"}}, 2),
            ({"type": "statut", "statut": 500, "corps": {"erreur": "verrou_indisponible"}}, 5),
            ({"type": "statut", "statut": 500, "corps": {"erreur": "interne"}, "traiter": True}, 5),
            ({"type": "statut", "statut": 400, "corps": {"erreur": "age_invalide", "detail": "stanzas"}}, 8),
            ({"type": "statut", "statut": 409, "corps": {"erreur": "destinataires_perimes", "actuel": "0" * 40}}, 8),
        ]
        for n, (etape, code) in enumerate(etapes):
            self.m.scenario(api=[etape])
            r = self.m.ajouter("nord", "k_%d" % n, "v")  # un champ neuf par étape : jamais « déjà à jour »
            self.assertCode(r, code, str(etape))
            self.assertEqual(r.sortie, b"")

    @sauter_en_mode_reel("76 forcé par scénario : le portier réel ne le rend que sur une réponse perdue "
                         "(curl coupé en pleine réponse, ou 300 s de silence du service)")
    def test_portier_76_la_requete_est_partie_jamais_3(self):
        """76 = « la requête est partie, la réponse manque » : issue INCONNUE (5), jamais « rien
        envoyé » (3) — et la relecture montre que l'écriture a bien eu lieu."""
        self.m.poser_secrets({("nord", "k"): "v1"})
        self.m.scenario(api=["portier_76"])
        r = self.m.ajouter("nord", "k", "v2", force=True)
        self.assertCode(r, 5)
        self.assertIn("issue inconnue", r.erreur)
        self.assertEqual(self.m.coffre("nord", "k").sortie, b"v2\n")

    def test_memes_octets_200_sans_nouveau_commit_accepte(self):
        """Réécrire EXACTEMENT les mêmes octets : 200, `commit` = la tête, aucun nouveau commit —
        la lecture de ses propres écritures l'accepte."""
        from coffre_cli import ecriture
        from tests.outillage import ci
        self.m.poser_secrets({("nord", "k"): "v1"})
        id_ = self.m.id_secret("nord", "k")
        actuel = self.m.blob_serveur(ci.chemin("infra", id_))
        contenu = self.m.depot_serveur_obj().lire(actuel)
        ctx = self.m.contexte()
        _, dest = ctx.destinataires("infra")
        n = nb_commits(self.m)
        plan = ecriture.ecrire(ctx, lambda lecteur: ecriture.Plan([ecriture.Operation("put", "infra", id_, actuel, contenu, dest)]))
        self.assertFalse(plan.deja_fait)
        self.assertEqual(nb_commits(self.m), n, "mêmes octets : aucun nouveau commit")
        with open(os.path.join(self.m.etat, "etat.json")) as f:
            self.assertEqual(json.load(f)["en_attente"], {})
        self.assertEqual(self.m.coffre("nord", "k").sortie, b"v1\n")

    @seulement_en_mode_reel("n'a de sens que face au VRAI service : c'est lui qu'on arrête")
    def test_service_arrete_rend_3_rien_envoye(self):
        """Le vrai service arrêté : le fetch passe encore (upload-pack n'a pas besoin de lui), le
        VRAI portier ne joint plus le socket et rend 75 — la CLI dit 3, « rien n'a été envoyé »."""
        self.m.poser_secrets({("nord", "k"): "v1"})
        self.m.arreter_service()
        avant = self.m.serveur_git("rev-parse", "main")
        r = self.m.ajouter("nord", "k", "v2", force=True)
        self.assertCode(r, 3, "service arrêté")
        self.assertIn("rien n'a été relayé", r.erreur)
        self.assertEqual(self.m.serveur_git("rev-parse", "main"), avant)
        self.assertIn('"genre": "api"', self.m.argv_ssh(), "la requête doit avoir atteint le portier")
        self.m.demarrer_service()
        self.assertCode(self.m.ajouter("nord", "k", "v2", force=True), 0, "service relancé")
        self.assertEqual(self.m.coffre("nord", "k").sortie, b"v2\n")

    def test_appareil_refuse_rend_7(self):
        """Un appareil retiré de appareils.json : depuis b771a3a, le portier lui refuse DÉJÀ la
        lecture du dépôt (upload-pack, 77), avant toute requête au service. git rend 128 et perd le
        77 : la CLI lit la ligne de refus du portier et rend 7 — pas 3, qui ferait réessayer à
        l'infini un appareil retiré. Joué dans les deux modes (le vrai portier ; la doublure,
        alignée sur lui)."""
        self.m.poser_secrets({("nord", "k"): "v0"})
        self.m.ecrire_cales(actifs=[])
        avant = self.m.serveur_git("rev-parse", "main")
        deja = len(self.m.argv_ssh())
        r = self.m.ajouter("nord", "k", "v", force=True)
        self.assertCode(r, 7, "appareil retiré : écriture")
        self.assertIn("appareil refusé par le portier", r.erreur)
        self.assertEqual(self.m.serveur_git("rev-parse", "main"), avant, "quelque chose a été écrit")
        apres = self.m.argv_ssh()[deja:]
        self.assertIn('"genre": "upload-pack"', apres, "contrôle positif : le fetch a bien été tenté")
        self.assertNotIn('"genre": "api"', apres, "une requête est partie au service")
        r = self.m.coffre("diagnostic")
        self.assertCode(r, 7, "appareil retiré : diagnostic")
        self.assertIn("lecture refusée par le portier", r.texte)
        self.m.ecrire_cales()
        self.assertCode(self.m.ajouter("nord", "k", "v", force=True), 0, "appareil réactivé")

    @seulement_en_mode_reel("format 2 : le VRAI service refuse l'opération sans la capacité (la doublure ne connaît que le format 1)")
    def test_capacite_absente_rend_11_sans_rien_ecrire(self):
        """Un appareil ACTIF qui lit mais n'a pas `ecrire:infra` : le service répond 403 `capacite_refusee`, la CLI rend
        11 (pas 7 : l'appareil n'est ni inconnu ni révoqué), dit la capacité, et le dépôt est intact. La lecture, elle,
        passe : la capacité d'écrire ne se confond pas avec celle de lire."""
        self.m.poser_secrets({("nord", "k"): "v0"})
        self.m.poser_appareils_v2(["lire:infra", "lire:perso"])
        avant = self.m.serveur_git("rev-parse", "main")
        self.assertEqual(self.m.coffre("nord", "k").sortie, b"v0\n", "contrôle positif : la lecture passe")
        r = self.m.ajouter("nord", "k", "v", force=True)
        self.assertCode(r, 11, "capacité d'écrire absente")
        self.assertIn("capacité refusée", r.erreur)
        self.assertIn("ecrire:infra", r.erreur)
        self.assertEqual(r.sortie, b"")
        self.assertEqual(self.m.serveur_git("rev-parse", "main"), avant, "quelque chose a été écrit")
        self.assertIn('"genre": "api"', self.m.argv_ssh(), "contrôle positif : la requête a bien atteint le service")
        self.m.poser_appareils_v2(["lire:infra", "lire:perso", "ecrire:infra"])
        self.assertCode(self.m.ajouter("nord", "k", "v", force=True), 0, "capacité accordée")
        self.assertEqual(self.m.coffre("nord", "k").sortie, b"v\n")

    @seulement_en_mode_reel("format 2 : le VRAI portier refuse la lecture sans capacité lire:*")
    def test_sans_aucune_capacite_de_lecture_le_portier_refuse_7(self):
        """Sans `lire:*` le portier ne sert même pas le dépôt : c'est un refus d'appareil (7), pas un 11 — le portier ne
        dit rien de plus, et la CLI n'en invente pas."""
        self.m.poser_secrets({("nord", "k"): "v0"})
        self.m.poser_appareils_v2(["ecrire:infra"])
        deja = len(self.m.argv_ssh())
        r = self.m.ajouter("nord", "k", "v", force=True)
        self.assertCode(r, 7, "aucune capacité de lecture")
        apres = self.m.argv_ssh()[deja:]
        self.assertIn('"genre": "upload-pack"', apres, "contrôle positif : le fetch a bien été tenté")
        self.assertNotIn('"genre": "api"', apres, "une requête est partie au service")

    def test_trop_grand_rend_2_sans_envoi(self):
        r = self.m.ajouter("nord", "k", "x" * (70 * 1024))
        self.assertCode(r, 2)
        self.assertNotIn('"genre": "api"', self.m.argv_ssh())

    def test_entree_non_utf8_rend_2(self):
        r = self.m.coffre("add", "nord", "k", "--from-stdin", "--auteur", "banc", "--motif", "essai utf-8",
                          entree=b"\xff\xfe")
        self.assertCode(r, 2)

    def test_aucun_nom_dans_les_routes(self):
        self.assertCode(self.m.ajouter("nord_secret_nom", "champ_secret_nom", "v"), 0)
        self.assertNotIn("nord_secret_nom", self.m.argv_ssh())
        self.assertNotIn("champ_secret_nom", self.m.argv_ssh())


@sauter_en_mode_reel("course simulée par scénario : un autre appareil écrit entre le fetch et l'envoi")
class Conflits(BancCoffre):
    def test_409_valeur_deja_voulue_rend_0_sans_nouvelle_version(self):
        self.m.poser_secrets({("nord", "k"): "v1"})
        op = self.m.op_secret("nord", "k", "voulue")
        self.m.scenario(api=[{"type": "concurrent", "lots": [[op.json()]]}])
        n = nb_commits(self.m)
        r = self.m.ajouter("nord", "k", "voulue", force=True)
        self.assertCode(r, 0)
        self.assertEqual(nb_commits(self.m), n + 1, "seul le commit de l'autre appareil doit exister")
        self.assertEqual(self.m.coffre("nord", "k").sortie, b"voulue\n")

    def test_409_puis_relecture_et_seconde_tentative(self):
        self.m.poser_secrets({("nord", "k"): "v1"})
        op = self.m.op_secret("nord", "k", "celle-de-l-autre")
        self.m.scenario(api=[{"type": "concurrent", "lots": [[op.json()]]}])
        n = nb_commits(self.m)
        self.assertCode(self.m.ajouter("nord", "k", "la-mienne", force=True), 0)
        self.assertEqual(nb_commits(self.m), n + 2)
        self.assertEqual(self.m.coffre("nord", "k").sortie, b"la-mienne\n")

    def test_409_sans_force_si_quelqu_un_a_cree_entre_temps(self):
        op = self.m.op_secret("nord", "k", "de-l-autre")
        self.m.scenario(api=[{"type": "concurrent", "lots": [[op.json()]]}])
        self.assertCode(self.m.ajouter("nord", "k", "la-mienne"), 1)
        self.assertEqual(self.m.coffre("nord", "k").sortie, b"de-l-autre\n")

    def test_409_repete_rend_6(self):
        self.m.poser_secrets({("nord", "k"): "v1"})
        op1 = self.m.op_secret("nord", "k", "autre-1")
        op2 = self.m.op_secret("nord", "k", "autre-2", apres=op1.version)
        self.m.scenario(api=[{"type": "concurrent", "lots": [[op1.json()]]},
                             {"type": "concurrent", "lots": [[op2.json()]]}])
        r = self.m.ajouter("nord", "k", "la-mienne", force=True)
        self.assertCode(r, 6)
        self.assertEqual(self.m.coffre("nord", "k").sortie, b"autre-2\n")


class LireSesEcritures(BancCoffre):
    def test_lecture_immediate_apres_ecriture(self):
        self.m.poser_secrets({("nord", "k"): "ancienne"})
        self.assertEqual(self.m.coffre("nord", "k").sortie, b"ancienne\n")
        self.assertCode(self.m.ajouter("nord", "k", "nouvelle", force=True), 0)
        self.assertEqual(self.m.coffre("nord", "k").sortie, b"nouvelle\n")

    @sauter_en_mode_reel("panne injectée par scénario : fetch post-écriture en échec")
    def test_fetch_post_ecriture_en_echec_la_lecture_rend_quand_meme_la_nouvelle_valeur(self):
        self.m.poser_secrets({("nord", "k"): "ancienne"})
        self.m.scenario(**{"upload-pack": ["normal", "injoignable", "injoignable"]})
        r = self.m.ajouter("nord", "k", "nouvelle", force=True)
        self.assertCode(r, 0)
        self.assertIn("acquittée", r.erreur)
        r = self.m.coffre("nord", "k")  # fetch encore en échec : l'écriture acquittée fait foi
        self.assertCode(r, 0)
        self.assertEqual(r.sortie, b"nouvelle\n", "lecture PÉRIMÉE après une écriture acquittée")
        r = self.m.coffre("nord", "k")  # réseau revenu : le drapeau force le fetch
        self.assertEqual(r.sortie, b"nouvelle\n")
        with open(os.path.join(self.m.etat, "etat.json")) as f:
            d = json.load(f)
        self.assertEqual(d["en_attente"], {}, "l'écriture reçue par fetch doit quitter la liste d'attente")
        self.assertFalse(d["a_rafraichir"])


if __name__ == "__main__":
    unittest.main()
