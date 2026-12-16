"""Revue AVAL R2 : le PÉRIMÈTRE de magasins (`coffre --magasin infra|serveur <commande>`).

Contexte : `coffre_ecrire` (MCP) appelle `add`, qui GARDE le magasin de l'entrée existante. Sur un appareil doté de
`ecrire:serveur`, un serveur MCP restreint à `ecrire:infra` modifiait donc une entrée `serveur` ; les lectures, listes et
caches empruntaient les deux magasins sans que le serveur puisse s'en borner. Ce que ces bancs prouvent, chacun par le CAS :
- sous `--magasin infra`, `add --force` sur une entrée de `serveur` est refusé (2), la tête du dépôt est inchangée et la
  valeur de `serveur` aussi ; SANS périmètre, la même commande la modifie (contrôle négatif : le refus vient du périmètre) ;
- `add` ne CRÉE rien dans infra pour une identité qui vit déjà dans un magasin hors périmètre (pas de doublon) ;
- recherches, listes et lectures se bornent au périmètre, et un périmètre restreint a SON fichier de cache (le cache des
  deux magasins n'est ni lu ni écrit) ;
- l'option est globale (avant la commande) et fermée (infra ou serveur, une seule valeur).
"""
import os

from tests.outillage import BancCoffre  # noqa: I001 — EN PREMIER : pose le chemin de lib/identite

AGENT = ("--auteur", "claude/essai", "--motif", "essai du périmètre de magasin")


class PerimetreDeMagasin(BancCoffre):
    def setUp(self):
        super().setUp()
        self.m.poser_secrets({("nord", "cle"): "dans-infra"})
        self.assertIn(self.m.envoyer([self.m.op_secret("agent", "jeton", "dans-serveur", magasin="serveur")]), (200, 201))

    def lire(self, *args):
        r = self.m.coffre(*args)
        return r.code, r.sortie

    # ── écriture ───────────────────────────────────────────────────────────────────────────

    def add(self, service, champ, *, perimetre=None, valeur=b"neuf", force=True):
        avant = ["--magasin", perimetre] if perimetre else []
        return self.m.coffre(*avant, "add", service, champ, "--from-stdin", *(["--force"] if force else []), *AGENT,
                             entree=valeur)

    def test_add_sous_perimetre_infra_ne_touche_pas_une_entree_de_serveur(self):
        tete = self.m.depot_serveur_obj().tete()
        r = self.add("agent", "jeton", perimetre="infra")
        self.assertEqual(r.code, 2, r.erreur[-400:])
        self.assertIn("serveur", r.erreur)
        self.assertEqual(self.m.depot_serveur_obj().tete(), tete, "un refus n'écrit RIEN")
        self.assertEqual(self.lire("agent", "jeton"), (0, b"dans-serveur\n"), "la valeur de serveur est intacte")

    def test_sans_perimetre_le_meme_add_modifie_serveur_controle_negatif(self):
        r = self.add("agent", "jeton")
        self.assertEqual(r.code, 0, r.erreur[-400:])
        self.assertEqual(self.lire("agent", "jeton"), (0, b"neuf\n"))

    def test_add_sous_perimetre_infra_ecrit_dans_infra_controle_positif(self):
        self.assertEqual(self.add("nord", "cle", perimetre="infra").code, 0)
        self.assertEqual(self.lire("nord", "cle"), (0, b"neuf\n"))
        r = self.add("nord", "autre", perimetre="infra", valeur=b"cree", force=False)
        self.assertEqual(r.code, 0, r.erreur[-400:])
        self.assertEqual(self.lire("nord", "autre"), (0, b"cree\n"))
        # l'entrée créée est bien dans infra : le périmètre serveur ne la voit pas
        self.assertEqual(self.lire("--magasin", "serveur", "nord", "autre")[0], 1)

    def test_add_sous_perimetre_serveur_ne_cree_rien_car_add_cree_dans_infra(self):
        """Une entrée NEUVE naît dans infra : un périmètre qui ne le couvre pas ne laisse rien se créer, ni avec `--force`
        ni sans."""
        tete = self.m.depot_serveur_obj().tete()
        for force in (True, False):
            with self.subTest(force=force):
                r = self.add("nord", "neuf", perimetre="serveur", force=force)
                self.assertEqual(r.code, 2, r.erreur[-400:])
                self.assertIn("hors de ce périmètre", r.erreur)
                self.assertEqual(self.m.depot_serveur_obj().tete(), tete)

    def test_add_sous_perimetre_serveur_modifie_une_entree_de_serveur_controle_positif(self):
        """Le périmètre ne FERME que : une entrée qui vit DANS le périmètre se modifie comme avant (et reste dans son
        magasin, aucun doublon dans infra)."""
        self.assertEqual(self.add("agent", "jeton", perimetre="serveur").code, 0)
        self.assertEqual(self.lire("--magasin", "serveur", "agent", "jeton"), (0, b"neuf\n"))
        self.assertEqual(self.lire("--magasin", "infra", "agent", "jeton")[0], 1, "aucun doublon dans infra")

    def test_add_sans_force_sous_perimetre_ne_cree_pas_de_doublon_dans_infra(self):
        """Sans le contrôle, la recherche (bornée à infra) ne trouvait rien et `add` créait `infra/<id>` à côté de
        `serveur/<id>` : deux entrées pour la même identité."""
        tete = self.m.depot_serveur_obj().tete()
        r = self.add("agent", "jeton", perimetre="infra", valeur=b"doublon", force=False)
        self.assertEqual(r.code, 2, r.erreur[-400:])
        self.assertEqual(self.m.depot_serveur_obj().tete(), tete)

    # ── lectures, listes, caches ───────────────────────────────────────────────────────────

    def test_les_listes_et_les_lectures_se_bornent_au_perimetre(self):
        self.assertEqual(self.lire("services"), (0, b"agent\nnord\n"), "sans périmètre : les deux magasins")
        self.assertEqual(self.lire("--magasin", "infra", "services"), (0, b"nord\n"))
        self.assertEqual(self.lire("--magasin", "serveur", "services"), (0, b"agent\n"))
        cas = (("infra", ("nord", "cle"), 0), ("infra", ("agent", "jeton"), 1),
               ("serveur", ("agent", "jeton"), 0), ("serveur", ("nord", "cle"), 1))
        for magasin, (service, champ), code in cas:
            with self.subTest(magasin=magasin, entree=service):
                self.assertEqual(self.lire("--magasin", magasin, service, champ)[0], code)
                self.assertEqual(self.lire("--magasin", magasin, service)[0], code, "les champs d'un service aussi")

    def test_un_perimetre_restreint_a_son_propre_cache(self):
        etat = self.m.etat
        complet, infra = (os.path.join(etat, n) for n in ("cache-infra.age", "cache-infra-infra.age"))
        self.assertEqual(self.lire("--magasin", "infra", "services")[0], 0)
        self.assertTrue(os.path.exists(infra))
        self.assertFalse(os.path.exists(complet), "le cache des DEUX magasins n'est pas construit sous un périmètre")
        self.assertEqual(self.lire("services")[0], 0)
        self.assertTrue(os.path.exists(complet), "sans périmètre, le cache complet (contrôle négatif)")

    # ── la forme de l'option ───────────────────────────────────────────────────────────────

    def test_l_option_est_globale_fermee_et_veut_une_commande(self):
        for args, fragment in ((("--magasin", "perso", "services"), "usage"), (("--magasin", "infra"), "usage"),
                               (("--magasin",), "usage"), (("services", "--magasin", "infra"), "AVANT la commande")):
            with self.subTest(args=args):
                r = self.m.coffre(*args)
                self.assertEqual(r.code, 2, r.erreur[-300:])
                self.assertIn(fragment, r.erreur)

    def test_le_perimetre_est_refuse_pour_une_commande_qui_ne_l_applique_pas(self):
        """N4 — `--magasin` était ACCEPTÉ puis IGNORÉ par `rechiffrer` (et par toute commande qui ne passe pas par les
        magasins secrets) : un appelant restreint à infra croyait borner un rechiffrement de `serveur`. Refusé (2) avant tout
        geste, la tête du dépôt est inchangée ; les commandes qui l'appliquent, elles, l'acceptent (contrôle positif)."""
        tete = self.m.depot_serveur_obj().tete()
        sans_perimetre = (("rechiffrer", "serveur"), ("rechiffrer", "infra", "--tout"), ("diagnostic",), ("appareils", "moi"),
                          ("journal",), ("site-add", "--url", "https://x.example", "--user", "u", "--pass-stdin"),
                          ("secours", "restaurer"), ("cles", "x"), ("reconcile",), ("session", "ouvrir", "--vers-fd", "3"))
        for args in sans_perimetre:
            with self.subTest(commande=args[0]):
                r = self.m.coffre("--magasin", "infra", *args, entree=b"x")
                self.assertEqual(r.code, 2, r.erreur[-300:])
                self.assertIn("ne s'applique pas", r.erreur)
                self.assertIn(args[0], r.erreur)
        self.assertEqual(self.m.depot_serveur_obj().tete(), tete, "un refus ne fait rien")
        for args in (("services",), ("nord",), ("nord", "cle")):
            self.assertEqual(self.lire("--magasin", "infra", *args)[0], 0, "les commandes qui l'appliquent restent permises")
