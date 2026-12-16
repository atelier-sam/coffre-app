"""Bancs de coffre_identite (unittest : l'interpréteur épinglé, /usr/bin/python3, n'a pas pytest).

Joués sous /usr/bin/python3 (Unicode 13) ET python3.11 (Unicode 14) : les deux doivent rendre les
mêmes identifiants, c'est la raison d'être de la table figée.

    cd lib/identite && /usr/bin/python3 -m unittest -v tests.test_identite
"""
import base64
import hashlib
import json
import os
import sys
import unittest

ICI = os.path.dirname(os.path.abspath(__file__))
RACINE = os.path.dirname(ICI)
sys.path.insert(0, RACINE)
import coffre_identite as ci  # noqa: E402

with open(os.path.join(RACINE, "vecteurs.json"), encoding="utf-8") as f:
    V = json.load(f)
K_ID, K_SCEAU = bytes.fromhex(V["k_id"]), bytes.fromhex(V["k_sceau"])


def resceller(corps: bytes) -> bytes:
    """Scelle un corps falsifié avec la BONNE clé : ce que ferait un écrivain légitime mais bogué."""
    import hmac as _hmac
    sceau = _hmac.new(K_SCEAU, b"coffre/v1/sceau\n" + corps, hashlib.sha256).hexdigest()
    return corps + ("sceau: " + sceau + "\n").encode("ascii")


class Vecteurs(unittest.TestCase):
    def test_norm(self):
        for cas in V["norm"]:
            self.assertEqual(ci.norm(cas["entree"]), cas["sortie"], cas)
        for s in V["norm_erreurs"]:
            with self.assertRaises(ci.ErreurIdentite, msg=repr(s)):
                ci.norm(s)

    def test_hote(self):
        for cas in V["hote"]:
            self.assertEqual(ci.hote_canonique(cas["url"]), cas["hote"], cas)
        for url in V["hote_erreurs"]:
            with self.assertRaises(ci.ErreurIdentite, msg=repr(url)):
                ci.hote_canonique(url)

    def test_secret_refuse_hors_jeu(self):
        for service, champ in V["secret_erreurs"]:
            with self.assertRaises(ci.ErreurIdentite):
                ci.canon_secret(service, champ)

    def test_hkdf_rfc5869(self):
        c = V["hkdf_rfc5869_cas1"]
        okm = ci.hkdf_sha256(bytes.fromhex(c["ikm"]), bytes.fromhex(c["info"]), c["longueur"],
                             sel=bytes.fromhex(c["sel"]))
        self.assertEqual(okm.hex(), c["okm"])

    def test_derivation_et_identifiants(self):
        k_id, k_sceau = ci.deriver(bytes.fromhex(V["cle_test"]))
        self.assertEqual((k_id.hex(), k_sceau.hex()), (V["k_id"], V["k_sceau"]))
        for cas in V["identifiants"]:
            self.assertEqual(ci.identifiant(k_id, cas["type"], cas["canon"]), cas["id"], cas)

    def test_clair_fige_a_l_octet(self):
        c = V["clair"]
        clair = ci.serialiser(c["entree"], K_SCEAU)
        self.assertEqual(len(clair), c["longueur"])
        self.assertEqual(clair.decode("utf-8"), c["texte"])
        self.assertEqual(hashlib.sha256(clair).hexdigest(), c["sha256"])

    def test_sortie_lecture(self):
        for cas in V["sortie_lecture"]:
            self.assertEqual(ci.sortie_lecture(cas["valeur"]), cas["sortie"].encode("utf-8"), cas)


class Sceau(unittest.TestCase):
    """Chaque falsification d'un clair DOIT lever ErreurIntegrite (FORMAT § 6)."""

    def setUp(self):
        self.entree = dict(V["clair"]["entree"])
        self.id = self.entree["id"]
        self.clair = ci.serialiser(self.entree, K_SCEAU)

    def verifier(self, clair, magasin="infra", id_=None):
        return ci.verifier(clair, magasin, id_ or self.id, K_ID, K_SCEAU)

    def test_controle_positif(self):
        e = self.verifier(self.clair)
        self.assertEqual(e["valeur"], self.entree["valeur"])
        self.assertEqual(e["motif"], "fusion de test")

    def test_octet_de_valeur_change(self):
        texte = self.clair.decode()
        v64 = base64.b64encode(b"autre-valeur").decode()
        falsifie = texte.replace("valeur64: " + base64.b64encode(self.entree["valeur"].encode()).decode(),
                                 "valeur64: " + v64)
        self.assertNotEqual(falsifie, texte)
        with self.assertRaises(ci.ErreurIntegrite):
            self.verifier(falsifie.encode())

    def test_mauvaise_cle_de_sceau(self):
        with self.assertRaises(ci.ErreurIntegrite):
            ci.verifier(self.clair, "infra", self.id, K_ID, bytes(32))

    def test_mauvais_magasin_ou_chemin(self):
        with self.assertRaises(ci.ErreurIntegrite):
            self.verifier(self.clair, magasin="serveur")
        with self.assertRaises(ci.ErreurIntegrite):
            self.verifier(self.clair, id_="0" * 32)

    def test_entree_scellee_sous_un_autre_id(self):
        """Un écrivain qui scelle une entrée sous un id qui n'est pas celui de son canon."""
        e = dict(self.entree, id="f" * 32)
        clair = ci.serialiser(e, K_SCEAU)
        with self.assertRaises(ci.ErreurIntegrite):
            self.verifier(clair, id_="f" * 32)

    def test_sceau_pas_en_derniere_ligne(self):
        texte = self.clair.decode()
        derniere = texte.rstrip("\n").split("\n")[-1]
        deplace = texte.replace(derniere + "\n", "").replace("format: 1\n", "format: 1\n" + derniere + "\n")
        with self.assertRaises(ci.ErreurIntegrite):
            self.verifier(deplace.encode())

    def test_ligne0_incoherente_meme_rescellee(self):
        """Isole le contrôle « ligne 0 = valeur64 » : la falsification est RE-SCELLÉE, donc seul ce
        contrôle peut la refuser (sinon le banc serait vert par le sceau, pour une autre raison)."""
        texte = ci.serialiser(dict(self.entree, valeur="une-ligne"), K_SCEAU).decode()
        corps = texte[: texte.rfind("sceau: ")]
        self.assertTrue(corps.startswith("une-ligne\n"))
        corps = "autre\n" + corps[len("une-ligne\n"):]
        with self.assertRaises(ci.ErreurIntegrite) as ctx:
            self.verifier(resceller(corps.encode()))
        self.assertIn("ligne 0", str(ctx.exception))

    def test_id_incoherent_meme_rescelle(self):
        """Isole le recalcul de l'id : service changé, id gardé, clair re-scellé."""
        texte = self.clair.decode()
        corps = texte[: texte.rfind("sceau: ")].replace("service: nord\n", "service: autre\n")
        with self.assertRaises(ci.ErreurIntegrite) as ctx:
            self.verifier(resceller(corps.encode()))
        self.assertIn("identifiant", str(ctx.exception))

    def test_valeur_vide_se_scelle_et_se_relit(self):
        e = dict(self.entree, valeur="")
        clair = ci.serialiser(e, K_SCEAU)
        self.assertIn(b"\nvaleur64: \n", clair)
        self.assertEqual(self.verifier(clair)["valeur"], "")

    def test_bourrage_multiple_de_256(self):
        for n in range(0, 600, 37):
            clair = ci.serialiser(dict(self.entree, valeur="x" * n), K_SCEAU)
            self.assertEqual(len(clair) % 256, 0, n)


class Site(unittest.TestCase):
    def test_site_se_scelle_et_se_relit(self):
        hote, login, canon = ci.canon_site("https://WWW.Example.COM/login", " Alice.Martin@Example.COM ")
        id_ = ci.identifiant(K_ID, "site", canon)
        e = {"type": "site", "magasin": "perso", "id": id_, "site": hote, "login": login,
             "url": ["https://www.example.com/login"], "valeur": "mdp", "ecrit": "2026-09-27T20:00:00Z",
             "auteur": "alice@mac-mini", "precedent": "absent", "login-original": "Alice.Martin@Example.COM"}
        r = ci.verifier(ci.serialiser(e, K_SCEAU), "perso", id_, K_ID, K_SCEAU)
        self.assertEqual((r["site"], r["login"], r["url"]), ("example.com", "alice.martin@example.com",
                                                             ["https://www.example.com/login"]))
        self.assertEqual(r["login-original"], "Alice.Martin@Example.COM")

    def test_meme_compte_meme_identifiant(self):
        """La promesse centrale : deux saisies du même compte donnent le MÊME fichier."""
        a = ci.canon_site("https://www.example.com/a", "Alice@Example.com")[2]
        b = ci.canon_site("https://EXAMPLE.com.:443/b?x", "  alice@example.COM ")[2]
        self.assertEqual(ci.identifiant(K_ID, "site", a), ci.identifiant(K_ID, "site", b))

    def test_sous_domaines_distincts(self):
        a = ci.canon_site("https://ai.exemple.fr", "alice")[2]
        b = ci.canon_site("https://vault.exemple.fr", "alice")[2]
        self.assertNotEqual(ci.identifiant(K_ID, "site", a), ci.identifiant(K_ID, "site", b))


if __name__ == "__main__":
    unittest.main()
