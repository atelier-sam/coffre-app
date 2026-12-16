"""Magasin perso : clé de coffre perso JAMAIS sur disque (R18), renommer = déplacer (R11),
recherche d'alias avant toute création (FORMAT § 4.3), message avant l'invite Touch ID.
"""
import base64
import json
import os
import unittest

from tests.outillage import BancCoffre


class ClePersoJamaisSurDisque(BancCoffre):
    def test_aucune_trace_de_la_cle_de_coffre_perso_ni_de_k_site(self):
        m = self.m
        self.assertCode(m.coffre("site-add", "--url", "https://ex.fr/a", "--user", "alice", "--pass-stdin",
                                 entree=b"mdp-1"), 0)
        self.assertCode(m.coffre("site-add", "--url", "https://autre.fr", "--user", "alice", "--pass-stdin",
                                 entree=b"mdp-2"), 0)
        logins = json.loads(m.coffre("logins", "--target", "perso").sortie)
        i = logins[0]["id"]
        for args in (("reveal", "--target", "perso", "--id", i), ("history", "--target", "perso", "--id", i),
                     ("site-find", "ex")):
            self.assertCode(m.coffre(*args), 0, args[0])
        r = m.coffre("set", "--target", "perso", "--id", i, "--champs-stdin", entree=b'{"username": "autre"}')
        self.assertCode(r, 0)
        self.assertCode(m.coffre("delete", "--target", "perso", "--id", json.loads(r.sortie)["id"]), 0)
        clair = m.cles_perso_en_clair()
        cle = clair["cle_coffre_perso"].encode()
        k_site_b64 = clair["k_site"].encode()
        k_site = base64.b64decode(k_site_b64)
        aiguilles = [cle, cle.lower(), k_site_b64, k_site]
        trouves = m.fichiers_contenant(aiguilles)
        self.assertEqual(trouves, [], "la clé de coffre perso ou k_site est sur disque : %s" % trouves)
        # contrôle positif : la même recherche TROUVE une aiguille qu'on a posée
        with open(os.path.join(m.tmp, "temoin"), "wb") as f:
            f.write(b"xx" + cle + b"xx")
        self.assertEqual(m.fichiers_contenant(aiguilles), ["tmp/temoin"])

    def test_message_avant_l_invite(self):
        r = self.m.coffre("logins", "--target", "perso")
        self.assertCode(r, 0)
        self.assertRegex(r.erreur, r"lecture perso demandée : liste des comptes \(logins\), par .+ \(pid \d+\)")

    def test_la_requete_n_entre_ni_dans_l_invite_ni_dans_l_etat(self):
        """Revue Codex de d5838c8 : le libellé de l'invite (dit sur stderr) portait la requête de
        la recherche — souvent un nom de site ou un identifiant. Il nomme l'ACTE seulement."""
        m = self.m
        sentinelle = "REQUETE-TEMOIN-c0de"
        self.assertCode(m.coffre("site-add", "--url", "https://ex.fr", "--user", "alice", "--pass-stdin",
                                 entree=b"mdp"), 0)
        r = m.coffre("site-find", sentinelle)
        self.assertCode(r, 0)
        self.assertIn("lecture perso demandée : ", r.erreur, "contrôle positif : le libellé de l'invite est dit")
        self.assertNotIn(sentinelle, r.erreur, "la requête est dite sur stderr")
        self.assertIn("lecture perso demandée : recherche de comptes, par", r.erreur)
        trouves = [t for t in m.fichiers_contenant([sentinelle.encode()]) if t.startswith("etat/")]
        self.assertEqual(trouves, [], "la requête est écrite dans l'état : %s" % trouves)

    def test_sans_identite_d_enclave_rien_ne_s_ouvre(self):
        r = self.m.coffre("logins", "--target", "perso", COFFRE_IDENTITE_ENCLAVE=os.path.join(self.m.racine, "absente"))
        self.assertCode(r, 8)
        self.assertEqual(r.sortie, b"")


class RenommerPuisCapturer(BancCoffre):
    def test_zero_doublon_et_historique_continu(self):
        m = self.m
        self.assertCode(m.coffre("site-add", "--url", "https://ex.fr/login", "--user", "alice.faute", "--pass-stdin",
                                 entree=b"p1"), 0)
        i = json.loads(m.coffre("logins", "--target", "perso").sortie)[0]["id"]
        # L'utilisateur corrige la faute d'identifiant dans le Dashboard : UN appel, l'id suit le canon
        r = m.coffre("set", "--target", "perso", "--id", i, "--champs-stdin",
                     entree=json.dumps({"username": "alice", "password": "p2"}).encode())
        self.assertCode(r, 0)
        sortie = json.loads(r.sortie)
        self.assertTrue(sortie["deplace"], "changer l'identifiant doit DÉPLACER l'entrée (l'id suit le canon)")
        # puis Chrome capture le MÊME compte : même entrée, pas une seconde
        self.assertCode(m.coffre("site-add", "--url", "https://www.ex.fr/autre", "--user", "ALICE", "--pass-stdin",
                                 entree=b"p3"), 0)
        logins = json.loads(m.coffre("logins", "--target", "perso").sortie)
        self.assertEqual(len(logins), 1, "doublon après renommage : %s" % logins)
        self.assertEqual(logins[0]["id"], sortie["id"])
        h = json.loads(m.coffre("history", "--target", "perso", "--id", sortie["id"]).sortie)
        versions = ({x["version"] for x in h} | {x["precedente"] for x in h}) - {"absent"}
        self.assertEqual(len(versions), 3, "l'historique doit traverser le renommage (3 versions)")
        self.assertEqual(h[-1]["field"], "creation", "la création de la première version termine l'historique")
        self.assertEqual(m.coffre("reveal", "--target", "perso", "--id", sortie["id"]).sortie, b"p3\n")

    def test_renommer_vers_une_identite_existante_est_refuse(self):
        m = self.m
        for user in ("a", "b"):
            self.assertCode(m.coffre("site-add", "--url", "https://ex.fr", "--user", user, "--pass-stdin",
                                     entree=b"p"), 0)
        logins = {l["username"]: l["id"] for l in json.loads(m.coffre("logins", "--target", "perso").sortie)}
        r = m.coffre("set", "--target", "perso", "--id", logins["a"], "--champs-stdin", entree=b'{"username": "b"}')
        self.assertCode(r, 1)
        self.assertIn("conflit", r.erreur)
        self.assertEqual(len(json.loads(m.coffre("logins", "--target", "perso").sortie)), 2)

    def test_ancienne_forme_un_champ_par_appel(self):
        m = self.m
        self.assertCode(m.coffre("site-add", "--url", "https://ex.fr", "--user", "a", "--pass-stdin", entree=b"p"), 0)
        i = json.loads(m.coffre("logins", "--target", "perso").sortie)[0]["id"]
        r = m.coffre("set", "--target", "perso", "--id", i, "--field", "password", "--value-stdin", entree=b"neuf")
        self.assertCode(r, 0)
        self.assertEqual(json.loads(r.sortie), {"id": i, "deplace": False})
        self.assertEqual(m.coffre("reveal", "--target", "perso", "--id", i).sortie, b"neuf\n")


class SansIdentifiant(BancCoffre):
    def test_une_capture_sans_identifiant_est_enregistree(self):
        """L'ancien hôte natif enregistrait un site sans identifiant ; `--user ""` ne doit pas le refuser."""
        m = self.m
        r = m.coffre("site-add", "--url", "https://sans-login.fr", "--user", "", "--pass-stdin", entree=b"pw")
        self.assertCode(r, 0, "capture sans identifiant refusée")
        logins = json.loads(m.coffre("logins", "--target", "perso").sortie)
        trouves = [l for l in logins if "sans-login.fr" in l["url"] + l["name"]]
        self.assertEqual(len(trouves), 1, "une entrée, une seule")
        self.assertEqual(trouves[0]["username"], "", "enregistrée SANS identifiant")
        self.assertCode(m.coffre("site-add", "--url", "https://sans-login.fr", "--pass-stdin", entree=b"pw"), 2,
                        "contrôle : l'option --user reste obligatoire")


class Alias(BancCoffre):
    def test_une_entree_qui_couvre_deja_l_hote_est_mise_a_jour(self):
        m = self.m
        self.assertCode(m.coffre("site-add", "--url", "https://google.com", "--user", "alice", "--pass-stdin",
                                 entree=b"p1"), 0)
        i = json.loads(m.coffre("logins", "--target", "perso").sortie)[0]["id"]
        # une ligne url: d'alias, posée par une capture sur accounts.google.com
        from coffre_cli import commandes
        ctx = m.contexte()
        commandes.ajouter_site(ctx, "https://google.com", "alice", "p1", "")  # identité exacte : aucune nouvelle entrée
        self.assertEqual(len(json.loads(m.coffre("logins", "--target", "perso").sortie)), 1)
        # rattacher l'alias : l'entrée existante reçoit l'URL de l'autre hôte
        from coffre_cli import ecriture, entrees

        def planifier(lecteur):
            champs = lecteur.lire("perso", i)
            e = entrees.reprendre(champs)
            e["url"] = e["url"] + ["https://accounts.google.com/signin"]
            e = entrees.version(e, "alice@banc", champs["_blob"])
            return ecriture.Plan([ecriture.construire_put(ctx, "perso", i, e, lecteur.famille("perso"), champs["_blob"])])

        ecriture.ecrire(ctx, planifier)
        self.assertCode(m.coffre("site-add", "--url", "https://accounts.google.com/x", "--user", "alice", "--pass-stdin",
                                 entree=b"p2"), 0)
        logins = json.loads(m.coffre("logins", "--target", "perso").sortie)
        self.assertEqual(len(logins), 1, "l'alias n'a pas été reconnu : doublon créé")
        self.assertEqual(m.coffre("reveal", "--target", "perso", "--id", i).sortie, b"p2\n")


if __name__ == "__main__":
    unittest.main()
