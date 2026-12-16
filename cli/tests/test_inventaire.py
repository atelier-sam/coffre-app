"""`coffre inventaire` — la liste UNIQUE consommée par Coffre.app (EntreeInventaire.swift) : toutes
les entrées (perso sites + infra services) rattachées à leur HÔTE canonique, plus « à ranger » pour
celles sans hôte. Réunit `_logins_pro` et `_logins_perso` : la même règle d'hôte, jamais une jumelle.

Ce banc éprouve la FORME (clés fermées), le rattachement à l'hôte (dérivé de l'URL par
`ci.hote_canonique`, comme le reste du coffre), le groupement (deux entrées d'un même hôte),
« à ranger » (une entrée sans URL), le périmètre (perso vs infra), le tri, et le fait qu'aucune
valeur secrète ne fuit. Il vérifie AUSSI que `logins --target pro|perso` n'a rien perdu (compat).
"""
import json
import re
import unittest

from tests.outillage import BancCoffre

CLES_INVENTAIRE = {"id", "hote", "groupe", "service", "champ", "url", "libelle", "identifiant", "perimetre", "has_password"}
CLES_LOGIN = {"id", "name", "username", "url", "updated_at", "has_password"}  # compat logins
HEX32 = re.compile(r"[0-9a-f]{32}")


class Inventaire(BancCoffre):
    def setUp(self):
        super().setUp()
        # Infra : un secret AVEC url (→ hôte git.exemple), un secret SANS url (→ « à ranger »),
        # un secret à valeur vide (exclu, comme logins), et de la config (exclue).
        self.m.poser_secrets({
            ("gitea", "admin_password"): "VAL-gitea-pw",
            ("gitea", "admin_user"): "alice",
            ("gitea", "url"): "https://alice:VAL-dans-url@git.exemple/",
            ("ovh", "api_key"): "VAL-ovh-key",
            ("ovh", "email"): "alice@ovh.exemple",
            ("vide", "token"): "",
            # Un service SANS url à PLUSIEURS clés (comme agent_pilote) : il doit faire UNE seule
            # ligne (groupe = son nom), pas une par clé.
            ("agent_pilote", "comms_token"): "VAL-ap-comms",
            ("agent_pilote", "session_secret"): "VAL-ap-sess",
        })
        # Perso : un compte de site sur LE MÊME hôte que gitea (il doit se grouper avec l'infra),
        # et un compte sur un autre hôte.
        self.assertCode(self.m.coffre("site-add", "--url", "https://git.exemple/", "--user", "alice-perso",
                                      "--pass-stdin", entree=b"VAL-site-gitea"), 0)
        self.assertCode(self.m.coffre("site-add", "--url", "https://forum.exemple/x", "--user", "alice@exemple",
                                      "--pass-stdin", entree=b"VAL-site-forum"), 0)

    def _inventaire(self, *args):
        r = self.m.coffre("inventaire", *args)
        self.assertCode(r, 0, "inventaire " + " ".join(args))
        return json.loads(r.sortie), r

    def test_forme_et_cles_fermees(self):
        lignes, r = self._inventaire()
        self.assertTrue(lignes)
        for l in lignes:
            self.assertEqual(set(l), CLES_INVENTAIRE, "clés fermées de EntreeInventaire")
            self.assertRegex(l["id"], HEX32)
            self.assertIn(l["perimetre"], ("perso", "infra"))
            self.assertIsInstance(l["has_password"], bool)
        self.assertNotIn(b"VAL-", r.sortie, "une valeur secrète a fui dans l'inventaire")

    def test_hote_derive_de_l_url_et_groupement(self):
        lignes, _ = self._inventaire()
        par_hote = {}
        for l in lignes:
            par_hote.setdefault(l["hote"], []).append((l["libelle"], l["perimetre"]))
        # git.exemple réunit l'infra (gitea/admin) ET le compte de site perso : c'est le cœur de la
        # liste unique — mutation « ne pas grouper par hôte » tuée ici.
        self.assertIn("git.exemple", par_hote)
        perimetres = {p for _, p in par_hote["git.exemple"]}
        self.assertEqual(perimetres, {"perso", "infra"},
                         "l'hôte git.exemple réunit le compte perso et la clé du service")
        self.assertIn("forum.exemple", par_hote)

    def test_service_sans_url_groupe_par_son_nom(self):
        """Cœur du correctif : un service infra sans URL ne s'éparpille PLUS en une ligne par clé —
        ses clés partagent le même `groupe` (le nom du service). Mutation « groupe = hôte seulement »
        tuée ici (agent_pilote éclaterait en groupes vides distincts)."""
        lignes, _ = self._inventaire()
        ap = [l for l in lignes if l["service"] == "agent_pilote"]
        self.assertEqual(len(ap), 2, "les deux clés d'agent_pilote (comms_token, session_secret)")
        self.assertEqual({l["groupe"] for l in ap}, {"agent_pilote"},
                         "un seul groupe pour un service sans URL — UNE ligne, pas trente")
        self.assertEqual({l["hote"] for l in ap}, {""}, "elles n'ont pas d'hôte, mais un groupe")
        self.assertEqual({l["champ"] for l in ap}, {"comms_token", "session_secret"},
                         "chaque clé porte son champ pour la fiche")
        # ovh (une seule clé, sans URL) : groupe = « ovh », pas « à ranger ».
        ovh = next(l for l in lignes if l["service"] == "ovh")
        self.assertEqual(ovh["groupe"], "ovh")

    def test_url_reelle_sans_userinfo(self):
        """L'écran ouvre l'URL RÉELLE (schéma, chemin) ; l'userinfo (« alice:VAL-dans-url@ ») n'en sort
        jamais. Garde de SORTIE : elle vaut quelle que soit la couche qui retire l'userinfo (le cache
        d'abord, `_inventaire_ligne` en défense) — retirer l'une seule ne la fait pas rougir."""
        lignes, r = self._inventaire()
        gitea = next(l for l in lignes if l["libelle"] == "gitea / admin")
        self.assertEqual(gitea["url"], "https://git.exemple/")
        self.assertNotIn(b"dans-url", r.sortie)
        forum = next(l for l in lignes if l["hote"] == "forum.exemple")
        self.assertEqual(forum["url"], "https://forum.exemple/x", "le chemin est gardé")

    def test_perimetre_par_entree(self):
        lignes, _ = self._inventaire()
        par_libelle = {l["libelle"]: l for l in lignes}
        # Mutation « échanger perso/infra » tuée : gitea = infra, le compte de site = perso.
        self.assertEqual(par_libelle["gitea / admin"]["perimetre"], "infra")
        site_gitea = next(l for l in lignes if l["hote"] == "git.exemple" and l["perimetre"] == "perso")
        self.assertEqual(site_gitea["identifiant"], "alice-perso")

    def test_un_secret_au_nom_libre_se_voit(self):
        self.m.poser_secrets({("mariadb", "halo_web"): "VAL-m", ("mariadb", "host"): "h", ("mariadb", "totp"): "VAL-t",
                              ("halo", "db_url"): "mysql://VAL-x"})
        champs = {(l["service"], l["champ"]) for l in self._inventaire("--perimetre", "infra")[0]}
        self.assertLessEqual({("mariadb", "halo_web"), ("mariadb", "totp"), ("halo", "db_url")}, champs)
        self.assertNotIn(("mariadb", "host"), champs)

    def test_valeur_vide_exclue(self):
        lignes, _ = self._inventaire()
        self.assertNotIn("vide / token", {l["libelle"] for l in lignes},
                         "une valeur vide ne figure pas dans l'inventaire (comme logins)")

    def test_tri_groupes_alpha_puis_a_ranger_en_dernier(self):
        lignes, _ = self._inventaire()
        groupes = [l["groupe"] for l in lignes]
        avec = [g for g in groupes if g != ""]
        self.assertEqual(avec, sorted(avec), "groupes (hôte ou service) par ordre alphabétique")
        # Toute entrée sans groupe (note perso : ni hôte ni service) est APRÈS la dernière avec groupe.
        derniere_avec = max((i for i, g in enumerate(groupes) if g != ""), default=-1)
        premiere_sans = min((i for i, g in enumerate(groupes) if g == ""), default=len(groupes))
        self.assertLess(derniere_avec, premiere_sans, "« à ranger » (groupe vide) en dernier")

    def test_perimetre_infra_seul_sans_perso(self):
        lignes, _ = self._inventaire("--perimetre", "infra")
        self.assertTrue(lignes)
        self.assertTrue(all(l["perimetre"] == "infra" for l in lignes),
                        "--perimetre infra ne rend QUE l'infra")
        # Le compte de site perso (git.exemple) n'y est pas.
        self.assertFalse(any(l["hote"] == "git.exemple" and l["perimetre"] == "perso" for l in lignes))

    def test_perimetre_perso_seul(self):
        lignes, _ = self._inventaire("--perimetre", "perso")
        self.assertTrue(lignes)
        self.assertTrue(all(l["perimetre"] == "perso" for l in lignes))

    def test_perimetre_inconnu_refuse(self):
        r = self.m.coffre("inventaire", "--perimetre", "serveur")
        self.assertCode(r, 2)

    def test_compat_logins_inchange(self):
        # La liste unique s'ajoute, elle ne retire rien : `logins --target pro|perso` garde sa forme.
        pro = json.loads(self.m.coffre("logins", "--target", "pro").sortie)
        self.assertTrue(pro and all(set(l) == CLES_LOGIN for l in pro))
        perso = json.loads(self.m.coffre("logins", "--target", "perso").sortie)
        self.assertTrue(perso and all(set(l) == CLES_LOGIN for l in perso))


if __name__ == "__main__":
    unittest.main()
