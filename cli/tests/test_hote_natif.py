"""Hôte natif Chrome (repris de `coffre-native-host`) : cible `pro` coupée, recherche sans mot de
passe (R2), capture perso par la même écriture que `site-add`, stdout réservé au protocole.

Et `reconcile` (Audit Chrome du Dashboard) sur un profil Chrome SYNTHÉTIQUE : base `Login Data`
fabriquée, mots de passe chiffrés « v10 » pour une clé de banc — jamais le vrai Chrome.
"""
import json
import os
import sqlite3
import struct
import subprocess
import unittest

from coffre_cli import chrome
from tests.outillage import RACINE_CLI, BancCoffre

HOTE = os.path.join(RACINE_CLI, "coffre-native-host")


def trame(obj):
    donnees = json.dumps(obj).encode()
    return struct.pack("=I", len(donnees)) + donnees


class HoteNatif(BancCoffre):
    def appeler(self, obj, brut=None):
        r = subprocess.run([HOTE], input=brut if brut is not None else trame(obj), capture_output=True,
                           env=self.m.env(), timeout=600)
        if not r.stdout:
            return None
        n = struct.unpack("=I", r.stdout[:4])[0]
        self.assertEqual(len(r.stdout), 4 + n, "stdout porte autre chose que la réponse du protocole")
        return json.loads(r.stdout[4:])

    def test_ping(self):
        self.assertTrue(self.appeler({"action": "ping"})["ok"])

    def test_cible_pro_coupee(self):
        r = self.appeler({"target": "pro", "url": "https://fournisseur.fr", "username": "alice", "password": "PW-pro-1"})
        self.assertFalse(r["ok"])
        self.assertIn("coupée", r["error"])
        self.assertCode(self.m.coffre("fournisseur_fr", "password"), 1)
        r = self.appeler({"action": "search", "target": "pro", "query": "four"})
        self.assertFalse(r["ok"])

    def test_capture_perso_puis_recherche_sans_mot_de_passe(self):
        r = self.appeler({"target": "perso", "url": "https://www.boutique.fr/compte", "username": "Alice@X.fr",
                          "password": "PW-perso-7"})
        self.assertTrue(r["ok"], r)
        r = self.appeler({"target": "perso", "url": "https://boutique.fr/login", "username": "alice@x.fr",
                          "password": "PW-perso-8"})
        self.assertTrue(r["ok"])
        self.assertIn("Mis à jour", r["message"])
        logins = json.loads(self.m.coffre("logins", "--target", "perso").sortie)
        self.assertEqual(len(logins), 1, "même compte, deux captures : une seule entrée")
        self.assertEqual(self.m.coffre("reveal", "--target", "perso", "--id", logins[0]["id"]).sortie, b"PW-perso-8\n")
        r = self.appeler({"action": "search", "target": "perso", "query": "bouti"})
        self.assertTrue(r["ok"])
        self.assertEqual(len(r["results"]), 1)
        self.assertNotIn("password", r["results"][0])
        self.assertNotIn("PW-perso", json.dumps(r))
        journal = os.path.join(self.m.home, "Library", "Logs", "Coffre", "coffre-host.log")
        with open(journal) as f:
            self.assertNotIn("PW-perso", f.read())

    def test_trame_invalide_sans_reponse(self):
        self.assertIsNone(self.appeler(None, brut=struct.pack("=I", 0)))
        self.assertIsNone(self.appeler(None, brut=b"\x01"))


class Reconcile(BancCoffre):
    def _profil(self, rangees, base="Login Data"):
        dossier = os.path.join(self.m.racine, "chrome", "Default")
        os.makedirs(dossier, exist_ok=True)
        con = sqlite3.connect(os.path.join(dossier, base))
        con.execute("CREATE TABLE logins (id INTEGER, origin_url TEXT, signon_realm TEXT, username_value TEXT, "
                    "password_value BLOB, blacklisted_by_user INTEGER, date_created INTEGER, times_used INTEGER)")
        cle = chrome.cle_aes(b"cle-chrome-de-banc")
        for i, (url, user, pw) in enumerate(rangees):
            blob = b"v10" + chrome.aes_cbc(chrome.K_CHIFFRER, cle, chrome.IV_CHROME, pw.encode())
            con.execute("INSERT INTO logins VALUES (?,?,?,?,?,0,13300000000000000,3)", (i, url, url, user, blob))
        con.commit()
        con.close()

    def test_audit_perso(self):
        for url, user, pw in (("https://a.fr", "alice", "PW-a"), ("https://b.fr", "alice", "PW-b"), ("https://c.fr", "alice", "PW-c")):
            self.assertCode(self.m.coffre("site-add", "--url", url, "--user", user, "--pass-stdin", entree=pw.encode()), 0)
        self._profil([("https://www.a.fr/login", "Alice", "PW-a"), ("https://b.fr", "alice", "PW-autre"),
                      ("https://d.fr", "alice", "PW-d")])
        r = self.m.coffre("reconcile", "--chrome-profile", "Default", "--target", "perso")
        self.assertCode(r, 0)
        d = json.loads(r.sortie)
        self.assertEqual(d["counts"], {"identical": 1, "different": 1, "onlyChrome": 1, "onlyCoffre": 1,
                                       "chromeTotal": 3, "coffreTotal": 3})
        self.assertNotIn(b"PW-", r.sortie)

    def test_importer_de_chrome(self):
        """Les comptes choisis entrent en UN commit avec la valeur de Chrome ; les autres et les refusés ne touchent à rien.
        MUTATION : prendre toutes les rangées au lieu des choisies ⇒ e.fr entre."""
        self.assertCode(self.m.coffre("site-add", "--url", "https://b.fr", "--user", "alice", "--pass-stdin", entree=b"PW-vieux"), 0)
        self._profil([("https://b.fr", "alice", "PW-b"), ("https://d.fr/login", "Alice", "PW-d"), ("https://e.fr", "alice", "PW-e"),
                      ("https:///x", "alice", "PW-x")])
        choix = [{"url": u, "username": i} for u, i in (("https://b.fr", "alice"), ("https://d.fr/login", "Alice"),
                                                         ("https:///x", "alice"), ("https://parti.fr", "alice"))]
        args = ("reconcile", "--chrome-profile", "Default", "--target", "perso")
        r = self.m.coffre(*args, "--importer-stdin", entree=json.dumps({"comptes": choix}).encode())
        self.assertCode(r, 0)
        d = json.loads(r.sortie)
        self.assertEqual((d["importes"], d["inchanges"], sorted(x["url"] for x in d["refuses"])),
                         (2, 0, ["https:///x", "https://parti.fr"]))
        self.assertNotIn(b"PW-", r.sortie)
        par_site = {x["name"]: x["id"] for x in json.loads(self.m.coffre("logins", "--target", "perso").sortie)}
        self.assertEqual(sorted(par_site), ["b.fr", "d.fr"])
        for site, valeur in (("b.fr", b"PW-b\n"), ("d.fr", b"PW-d\n")):
            self.assertEqual(self.m.coffre("reveal", "--target", "perso", "--id", par_site[site]).sortie, valeur)
        self.assertEqual(json.loads(self.m.coffre(*args).sortie)["counts"]["identical"], 2)
        for mauvais in (b"", b"[]", b'{"comptes":[]}', b'{"comptes":[{"url":1,"username":"a"}]}'):
            self.assertCode(self.m.coffre(*args, "--importer-stdin", entree=mauvais), 2)

    def test_les_deux_bases_le_compte_prime(self):
        """08/10 : Chrome range les nouveaux mots de passe dans « Login Data For Account » (compte Google).
        MUTATIONS : ne lire que « Login Data » ⇒ protiming absent ; lire le local d'abord ⇒ a.fr porte PW-local."""
        self._profil([("https://protiming.fr/login", "alice", "PW-p"), ("https://a.fr", "alice", "PW-compte")],
                     base="Login Data For Account")
        self._profil([("https://a.fr", "alice", "PW-local"), ("https://b.fr", "alice", "PW-b")])
        rangees = chrome.lire_profil(os.path.join(self.m.racine, "chrome", "Default"), lambda: b"cle-chrome-de-banc",
                                     temporaire=self.m.tmp)
        par_url = {r["url"]: r for r in rangees}
        self.assertEqual(sorted(par_url), ["https://a.fr", "https://b.fr", "https://protiming.fr/login"],
                         "une entrée présente dans les deux bases n'est rendue qu'une fois")
        self.assertEqual(par_url["https://protiming.fr/login"]["source"], "compte")
        self.assertEqual(par_url["https://a.fr"]["password"], "PW-compte", "la base du compte prime")
        self.assertEqual(par_url["https://b.fr"]["source"], "local")
        self.assertEqual(len({r["id"] for r in rangees}), 3, "un identifiant de rangée porte sa base")
        self.assertEqual(os.listdir(self.m.tmp), [], "les copies des deux bases sont retirées")

    def test_profil_qui_n_a_que_la_base_du_compte(self):
        """Le profil pro : 0 en local, tout au compte. L'audit le lit au lieu de répondre « introuvable »."""
        self.assertCode(self.m.coffre("site-add", "--url", "https://a.fr", "--user", "alice", "--pass-stdin",
                                      entree=b"PW-a"), 0)
        self._profil([("https://a.fr", "alice", "PW-a"), ("https://protiming.fr/login", "alice", "PW-p")],
                     base="Login Data For Account")
        r = self.m.coffre("reconcile", "--chrome-profile", "Default", "--target", "perso")
        self.assertCode(r, 0)
        d = json.loads(r.sortie)
        self.assertEqual((d["counts"]["identical"], d["counts"]["onlyChrome"], d["counts"]["chromeTotal"]), (1, 1, 2))
        self.assertNotIn(b"PW-", r.sortie)

    def test_cible_pro_et_csv_refuses(self):
        self.assertCode(self.m.coffre("reconcile", "--chrome-profile", "Default", "--target", "pro"), 2)
        self.assertCode(self.m.coffre("reconcile", "--csv", "x.csv", "--target", "perso"), 2)

    def test_lecteur_chrome_dates_et_illisible(self):
        self._profil([("https://a.fr", "u", "é-pw")])
        con = sqlite3.connect(os.path.join(self.m.racine, "chrome", "Default", "Login Data"))
        con.execute("INSERT INTO logins VALUES (9,'https://x.fr','https://x.fr','v',?,0,0,0)", (b"v10" + b"\x00" * 16,))
        con.commit()
        con.close()
        rangees = chrome.lire_profil(os.path.join(self.m.racine, "chrome", "Default"), lambda: b"cle-chrome-de-banc",
                                     temporaire=self.m.tmp)
        par_url = {r["url"]: r for r in rangees}
        self.assertEqual(par_url["https://a.fr"]["password"], "é-pw")
        self.assertEqual(par_url["https://a.fr"]["date_created"], "2022-06-18T04:26:40Z")  # 13 300 000 000 s − 11 644 473 600 s (1601→1970)
        self.assertIsNone(par_url["https://a.fr"]["date_password_modified"], "colonne absente ⇒ date absente")
        self.assertIsNone(par_url["https://x.fr"]["password"], "un texte indéchiffrable n'est jamais « réparé »")
        self.assertEqual(os.listdir(self.m.tmp), [], "la copie de la base doit être retirée")


if __name__ == "__main__":
    unittest.main()
