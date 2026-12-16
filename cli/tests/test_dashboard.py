"""Contrats JSON consommés par le Dashboard (CoffreReader.swift) : `logins`, `reveal`, `history`,
`set`, `delete` — identifiants OPAQUES (32 hex) ; `find`/`site-find` sans mot de passe (R2).
"""
import json
import os
import re
import unittest

from tests.outillage import BancCoffre

CLES_LOGIN = {"id", "name", "username", "url", "updated_at", "has_password"}  # CoffreLogin
CLES_HISTOIRE = {"ts", "field", "old", "host", "src"}  # HistoryItem (+ empreintes en sus)
HEX32 = re.compile(r"[0-9a-f]{32}")


class LoginsPro(BancCoffre):
    def setUp(self):
        super().setUp()
        self.m.poser_secrets({
            ("gitea", "admin_password"): "VAL-gitea-pw",
            ("gitea", "admin_user"): "alice",
            ("gitea", "url"): "https://alice:VAL-dans-url@git.ex/",
            ("gitea", "port"): "3000",
            ("ovh", "api_key"): "VAL-ovh-key",
            ("ovh", "email"): "alice@ovh.ex",
            ("ovh", "note"): "texte de config",
            ("vide", "token"): "",
        })

    def test_forme_et_heuristique_du_champ_secret(self):
        r = self.m.coffre("logins", "--target", "pro")
        self.assertCode(r, 0)
        logins = json.loads(r.sortie)
        self.assertEqual([l["name"] for l in logins], ["gitea / admin", "ovh / api_key"],
                         "champs secrets retenus, config (port, url, note, email) exclue, valeur vide exclue")
        for l in logins:
            self.assertEqual(set(l), CLES_LOGIN)
            self.assertRegex(l["id"], HEX32)
            self.assertTrue(l["has_password"])
        g = logins[0]
        self.assertEqual(g["username"], "alice", "compagnon <label>_user")
        self.assertEqual(g["url"], "https://<masqué>@git.ex/", "userinfo ENTIER masqué")
        self.assertEqual(logins[1]["username"], "alice@ovh.ex", "repli sur email")
        self.assertNotIn(b"VAL-", r.sortie, "une valeur secrète dans les métadonnées")

    def test_compagnons_propres_au_label(self):
        """Cas réel du 12/11 : `caisse_suivi` range son compte sous `login_username`, et Coffre.app
        montrait le mot de passe de la caisse SANS identifiant. Chaque secret prend d'abord le
        compagnon de SON label (`_user`, `_username`, `_email`), puis ceux du service entier."""
        self.m.poser_secrets({
            ("caisse", "login_password"): "VAL-caisse-pw",
            ("caisse", "login_username"): "alice-caisse",
            ("caisse", "login_url"): "https://caisse.ex/",
            ("caisse", "admin_password"): "VAL-caisse-admin",
            ("caisse", "admin_email"): "admin@caisse.ex",
            ("caisse", "email"): "generique@caisse.ex",
            ("seul", "password"): "VAL-seul-pw",
            ("seul", "_user"): "jamais-pris",
            ("seul", "username"): "alice-seul",
            ("creux", "login_password"): "VAL-creux-pw",
            ("creux", "login_user"): "",
            ("creux", "user"): "alice-creux",
        })
        logins = {l["name"]: l for l in json.loads(self.m.coffre("logins", "--target", "pro").sortie)}
        # La priorité d'abord : une inversion (génériques avant le label) doit tomber SUR elle.
        self.assertEqual(logins["caisse / admin"]["username"], "admin@caisse.ex",
                         "<label>_email passe AVANT l'email générique du service")
        self.assertEqual(logins["caisse / login"]["username"], "alice-caisse", "compagnon <label>_username")
        self.assertEqual(logins["caisse / login"]["url"], "https://caisse.ex/", "compagnon <label>_url")
        self.assertEqual(logins["seul"]["username"], "alice-seul",
                         "un `password` sans label ne cherche pas `_user`")
        self.assertEqual(logins["creux / login"]["username"], "alice-creux",
                         "un compagnon présent mais VIDE ne masque pas le suivant")

    def test_reveal_history_set_delete(self):
        logins = json.loads(self.m.coffre("logins", "--target", "pro").sortie)
        i = logins[0]["id"]
        self.assertEqual(self.m.coffre("reveal", "--target", "pro", "--id", i).sortie, b"VAL-gitea-pw\n")
        r = self.m.coffre("set", "--target", "pro", "--id", i, "--field", "value", "--value-stdin", "--par-moi",
                          entree=b"VAL-v2")
        self.assertCode(r, 0)
        self.assertEqual(json.loads(r.sortie), {"id": i, "deplace": False})
        h = json.loads(self.m.coffre("history", "--target", "pro", "--id", i).sortie)
        self.assertEqual([x["field"] for x in h], ["admin_password", "creation"],
                         "le changement, puis la CRÉATION (plus ancienne version, toujours rendue)")
        self.assertEqual((h[1]["precedente"], h[1]["old"]), ("absent", ""))
        self.assertTrue(CLES_HISTOIRE <= set(h[0]))
        self.assertTrue(CLES_HISTOIRE <= set(h[1]))
        self.assertEqual(h[0]["old"], "", "l'historique ne rend JAMAIS une ancienne valeur")
        self.assertEqual(h[0]["field"], "admin_password")
        ancienne = self.m.coffre("reveal", "--target", "pro", "--id", i, "--version", h[0]["precedente"])
        self.assertEqual(ancienne.sortie, b"VAL-gitea-pw\n", "une ancienne valeur se lit une à une, sur demande")
        self.assertCode(self.m.coffre("delete", "--target", "pro", "--id", i, "--par-moi"), 0)
        self.assertCode(self.m.coffre("reveal", "--target", "pro", "--id", i), 1)
        self.assertCode(self.m.coffre("gitea", "admin_password"), 1)

    def test_identifiants_opaques_exiges(self):
        for mauvais in ("gitea|admin_password", "12", "Z" * 32):
            r = self.m.coffre("reveal", "--target", "pro", "--id", mauvais)
            self.assertCode(r, 2, mauvais)

    def test_find_sans_mot_de_passe(self):
        r = self.m.coffre("find", "git")
        self.assertCode(r, 0)
        res = json.loads(r.sortie)
        self.assertEqual(len(res), 1)
        self.assertEqual(set(res[0]), {"id", "name", "username", "url"})
        self.assertNotIn(b"VAL-", r.sortie)
        self.assertCode(self.m.coffre("find", "g"), 2)


class LoginsPerso(BancCoffre):
    def test_forme_perso_et_site_find(self):
        m = self.m
        self.assertCode(m.coffre("site-add", "--url", "https://Ex.fr/a", "--user", "Alice@Ex.fr", "--pass-stdin",
                                 entree=b"VAL-site"), 0)
        r = m.coffre("logins", "--target", "perso")
        logins = json.loads(r.sortie)
        self.assertEqual(len(logins), 1)
        self.assertEqual(set(logins[0]), CLES_LOGIN)
        self.assertEqual((logins[0]["name"], logins[0]["username"], logins[0]["url"]),
                         ("ex.fr", "Alice@Ex.fr", "https://Ex.fr/a"))
        self.assertNotIn(b"VAL-site", r.sortie)
        r = m.coffre("site-find", "ex.f")
        self.assertEqual(set(json.loads(r.sortie)[0]), {"id", "name", "username", "url"})
        self.assertNotIn(b"VAL-site", r.sortie)

    def test_site_add_rend_id_et_cree_sur_la_sortie_standard(self):
        """L'app et le relais lisaient « ajouté / mis à jour » sur stderr, repli « indéterminé ».
        MUTATION : retirer l'`ecrire_json` de site-add → rouge."""
        m = self.m
        r = m.coffre("site-add", "--url", "https://ex.fr", "--user", "alice", "--pass-stdin", entree=b"v1")
        self.assertCode(r, 0)
        premier = json.loads(r.sortie)
        self.assertEqual(set(premier), {"id", "cree"})
        self.assertIs(premier["cree"], True)
        self.assertRegex(premier["id"], r"^[0-9a-f]{32}$")
        self.assertNotIn(b"v1", r.sortie)
        r = m.coffre("site-add", "--url", "https://ex.fr", "--user", "alice", "--pass-stdin", entree=b"v2")
        second = json.loads(r.sortie)
        self.assertIs(second["cree"], False, "même compte : mis à jour, pas créé")

    def test_site_find_lit_la_requete_sur_l_entree_standard(self):
        """En argument, la requête se lit dans `ps` et « -x » est pris pour une option."""
        m = self.m
        self.assertCode(m.coffre("site-add", "--url", "https://-tiret.fr", "--user", "alice", "--pass-stdin",
                                 entree=b"VAL"), 0)
        r = m.coffre("site-find", "--requete-stdin", entree=b"-tiret\n")
        self.assertCode(r, 0)
        self.assertEqual([l["name"] for l in json.loads(r.sortie)], ["-tiret.fr"])
        self.assertCode(m.coffre("site-find", "-tiret"), 2)  # contrôle : en argument, c'est une option
        self.assertCode(m.coffre("site-find", "--requete-stdin", "ex", entree=b"ex"), 2)


class Provenance(BancCoffre):
    """`history` dit QUI a écrit chaque version : `auteur` (scellé au contenu) et `par_moi` (l'auteur
    de cette machine = l'utilisateur). Une version d'un agent → par_moi False ; une de l'utilisateur → par_moi True."""

    def test_history_dit_qui_a_ecrit(self):
        m = self.m
        # v1 puis v3 par l'utilisateur (auteur du banc = alice@banc) ; v2 injectée par un agent « sage ».
        self.assertCode(m.ajouter("api", "token", "V1"), 0)
        self.assertEqual(m.envoyer([m.op_secret("api", "token", "V2", auteur="sage")]), 200)
        i = json.loads(m.coffre("logins", "--target", "pro").sortie)[0]["id"]
        self.assertCode(m.coffre("set", "--target", "pro", "--id", i, "--field", "value",
                                 "--value-stdin", "--par-moi", entree=b"V3"), 0)
        h = json.loads(m.coffre("history", "--target", "pro", "--id", i).sortie)
        self.assertEqual(len(h), 3, "deux transitions (V3←V2, V2←V1), puis la création de V1")
        self.assertEqual((h[0]["auteur"], h[0]["par_moi"]), ("alice@banc", True), "V3 : par le propriétaire")
        self.assertEqual((h[1]["auteur"], h[1]["par_moi"]), ("sage", False), "V2 : par un agent")
        self.assertEqual((h[2]["field"], h[2]["auteur"], h[2]["par_moi"]), ("creation", "alice@banc", True),
                         "V1 : créée par le propriétaire")
        # `host` garde l'auteur (rétrocompat), `auteur` le nomme ; toujours les clés d'origine.
        self.assertEqual(h[0]["host"], "alice@banc")
        self.assertTrue(CLES_HISTOIRE <= set(h[0]))
        self.assertNotIn(b"V1", m.coffre("history", "--target", "pro", "--id", i).sortie)


class Attribution(BancCoffre):
    """L'utilisateur, 27/11 : « obligatoire d'avoir un nom de la personne qui l'a fait et ensuite du motif. Sauf quand
    c'est moi ». Hors de Coffre.app et sans --par-moi, une écriture sans --auteur/--motif est refusée ; un
    nom qui ressemble à l'utilisateur aussi ; l'auteur et le motif déclarés arrivent dans l'historique."""

    def _id(self) -> str:
        return json.loads(self.m.coffre("logins", "--target", "pro").sortie)[0]["id"]

    def test_sans_attribution_refuse_sans_rien_ecrire(self):
        m = self.m
        r = m.coffre("add", "api", "token", "--from-stdin", entree=b"V1")
        self.assertCode(r, 2)
        self.assertIn("--auteur", r.erreur)
        self.assertEqual(json.loads(m.coffre("logins", "--target", "pro").sortie), [], "rien n'a été écrit")
        # Contrôle positif : la même écriture, attribuée, passe.
        self.assertCode(m.ajouter("api", "token", "V1", qui=("--auteur", "claude/halo", "--motif", "clé neuve")), 0)

    def test_set_pro_sans_attribution_refuse(self):
        m = self.m
        self.assertCode(m.ajouter("api", "token", "V1"), 0)
        r = m.coffre("set", "--target", "pro", "--id", self._id(), "--field", "value", "--value-stdin", entree=b"V2")
        self.assertCode(r, 2)
        self.assertEqual(m.coffre("reveal", "--target", "pro", "--id", self._id()).sortie, b"V1\n")

    def test_auteur_et_motif_arrivent_dans_l_historique(self):
        m = self.m
        self.assertCode(m.ajouter("api", "token", "V1"), 0)
        self.assertCode(m.coffre("set", "--target", "pro", "--id", self._id(), "--field", "value", "--value-stdin",
                                 "--auteur", "claude/halo", "--motif", "rotation de la clé OVH", entree=b"V2"), 0)
        h = json.loads(m.coffre("history", "--target", "pro", "--id", self._id()).sortie)
        self.assertEqual((h[0]["auteur"], h[0]["par_moi"], h[0]["motif"]),
                         ("claude/halo", False, "rotation de la clé OVH"))
        self.assertEqual((h[-1]["field"], h[-1]["par_moi"], h[-1]["motif"]), ("creation", True, None),
                         "la création par --par-moi est du propriétaire, sans motif exigé")

    def test_un_nom_du_proprietaire_ne_se_declare_pas(self):
        """Le propriétaire du banc signe `alice@banc` (COFFRE_AUTEUR) : ce qui se lirait « par lui » est refusé."""
        m = self.m
        for nom in ("alice", "Alice", "alice@mac-mini", "alice@banc", "ALICE (agent)", "toi", "Propriétaire"):
            r = m.coffre("add", "api", "token", "--from-stdin", "--auteur", nom, "--motif", "essai", entree=b"V")
            self.assertCode(r, 2, nom)
            self.assertIn("l'identité du propriétaire se prouve", r.erreur)
        # « alicante » ou « malice » ne sont pas le propriétaire.
        self.assertCode(m.ajouter("api", "token", "V", qui=("--auteur", "alicante-sync", "--motif", "essai")), 0)

    def _fichier_du_proprietaire(self, contenu, mode=0o600):
        chemin = os.path.join(self.m.etat, "proprietaire.json")
        with open(chemin, "w") as f:
            json.dump(contenu, f)
        os.chmod(chemin, mode)

    def test_le_fichier_du_proprietaire_signe_ses_ecritures_et_reserve_ses_noms(self):
        """`<état>/proprietaire.json` : sa signature quand COFFRE_AUTEUR est absente (les versions qu'elle signe sont
        « par moi »), et ses noms réservés MÊME quand COFFRE_AUTEUR dit autre chose : l'environnement ajoute, ne retire rien."""
        m = self.m
        self._fichier_du_proprietaire({"format": 1, "auteur": "zoe@mac-mini", "noms": ["Zoé", "zozo"]})
        self.assertCode(m.ajouter("api", "token", "V1", COFFRE_AUTEUR=""), 0)
        h = json.loads(m.coffre("history", "--target", "pro", "--id", self._id(), COFFRE_AUTEUR="").sortie)
        self.assertEqual((h[0]["field"], h[0]["auteur"], h[0]["par_moi"]), ("creation", "zoe@mac-mini", True))
        for nom in ("zoe", "Zoé (agent)", "zozo/x", "zoe@mac-mini"):
            for auteur_env in ("", "alice@banc", "autre@ailleurs"):
                with self.subTest(nom=nom, auteur_env=auteur_env):
                    r = m.coffre("set", "--target", "pro", "--id", self._id(), "--field", "value", "--value-stdin",
                                 "--auteur", nom, "--motif", "essai", entree=b"V2", COFFRE_AUTEUR=auteur_env)
                    self.assertCode(r, 2, nom)
        self.assertEqual(m.coffre("reveal", "--target", "pro", "--id", self._id()).sortie, b"V1\n", "rien n'a été écrit")
        # Contrôle positif : un autre nom passe, avec le même fichier.
        self.assertCode(m.coffre("set", "--target", "pro", "--id", self._id(), "--field", "value", "--value-stdin",
                                 "--auteur", "claude/halo", "--motif", "essai", entree=b"V2"), 0)

    def test_un_fichier_du_proprietaire_defectueux_refuse_toute_ecriture_jamais_ignore(self):
        """On ne sait plus qui est réservé : aucune écriture n'est attribuée (déclarée ou prouvée), les lectures continuent."""
        m = self.m
        self.assertCode(m.ajouter("api", "token", "V1"), 0)
        for contenu, mode in (({"format": 1, "noms": ["zoe"]}, 0o644), ({"format": 1, "inconnu": 1}, 0o600),
                              ({"format": 1, "noms": "zoe"}, 0o600), ({"format": 2}, 0o600)):
            with self.subTest(contenu=contenu, mode=oct(mode)):
                self._fichier_du_proprietaire(contenu, mode)
                for qui in (("--auteur", "claude/halo", "--motif", "essai"), ("--par-moi",)):
                    r = m.coffre("set", "--target", "pro", "--id", self._id(), "--field", "value", "--value-stdin", *qui,
                                 entree=b"V2")
                    self.assertCode(r, 2, qui)
                    self.assertIn("proprietaire.json", r.erreur)
                self.assertEqual(m.coffre("reveal", "--target", "pro", "--id", self._id()).sortie, b"V1\n")

    def test_auteur_sans_motif_et_motif_vide_refuses(self):
        m = self.m
        for qui in (("--auteur", "claude/halo"), ("--motif", "rotation"),
                    ("--auteur", "claude/halo", "--motif", "  "), ("--auteur", "claude/halo", "--motif", "a\nb")):
            self.assertCode(m.coffre("add", "api", "token", "--from-stdin", *qui, entree=b"V"), 2, qui)


if __name__ == "__main__":
    unittest.main()
