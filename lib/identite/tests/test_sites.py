"""« Même site ? » : ce qui décide qu'un mot de passe peut partir vers une page. La moitié des cas sont des refus."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import coffre_identite as ci  # noqa: E402
from coffre_identite import sites  # noqa: E402


def lien(origine, url):
    return sites.correspond(sites.page(origine), [ci.hote_canonique(url)], url)


class Domaine(unittest.TestCase):
    def test_suffixes(self):
        for hote, attendu in (("accounts.google.com", "google.com"), ("a.b.exemple.co.uk", "exemple.co.uk"), ("co.uk", None),
                              ("moi.github.io", "moi.github.io"), ("github.io", None), ("www.ck", "www.ck"), ("a.b.ck", "a.b.ck"),
                              ("x.inconnu-tld", "x.inconnu-tld"), ("10.0.0.5:3200", None), ("[::1]:80", None),
                              ("localhost:3000", None), ("nas.local", None), ("git.maison.lan", None),
                              ("exemple.fr:8443", "exemple.fr"), ("食狮.公司.cn", None)):
            h = hote if hote.startswith("[") or ":" in hote else ci.hote_canonique(hote)
            if hote.startswith("食"):
                attendu = h  # « 公司.cn » est un suffixe public, écrit en punycode dans la liste
            self.assertEqual(sites.domaine(h), attendu, hote)


class MemeSite(unittest.TestCase):
    def test_exact_puis_domaine(self):
        self.assertEqual(lien("https://www.exemple.fr", "https://exemple.fr/login"), sites.EXACT)
        self.assertEqual(lien("https://compte.exemple.fr", "https://www.exemple.fr"), sites.DOMAINE)
        self.assertEqual(lien("https://exemple.fr", "http://exemple.fr"), sites.EXACT, "le site est passé en https depuis")

    def test_faux_sites(self):
        for origine in ("https://exemp1e.fr", "https://exemple.fr.mechant.com", "https://mechant.com", "https://exemple.com",
                        "https://mon-exemple.fr", "https://ехemple.fr", "https://exemple.fr.", "https://exemple-fr.com"):
            attendu = sites.EXACT if origine.endswith("fr.") else 0  # le point final désigne le même hôte
            self.assertEqual(lien(origine, "https://exemple.fr"), attendu, origine)

    def test_hebergeur_partage(self):
        self.assertEqual(lien("https://mechant.github.io", "https://moi.github.io"), 0)
        self.assertEqual(lien("https://github.io", "https://moi.github.io"), 0)

    def test_maison_hote_et_port_exacts(self):
        self.assertEqual(lien("http://10.0.0.5:3200", "http://10.0.0.5:3200/user/login"), sites.EXACT)
        self.assertEqual(lien("http://10.0.0.5:3200", "10.0.0.5:3200"), sites.EXACT)
        self.assertEqual(lien("http://10.0.0.5:8080", "http://10.0.0.5:3200"), 0)
        self.assertEqual(lien("http://nas.local", "http://autre.local"), 0)
        self.assertEqual(lien("http://10.0.0.5:3200", "https://10.0.0.5:3200"), 0, "rangé en https, jamais rendu en clair")

    def test_origines_refusees(self):
        for o in ("null", "", "file:///etc", "chrome-extension://abc", "http://exemple.fr", "https://exemple.fr/chemin", "http://github.io",
                  "https://u@exemple.fr", "javascript:alert(1)", "https://exemple.fr\n"):
            with self.assertRaises(ci.ErreurIdentite, msg=o):
                sites.page(o)

    def test_chaine_des_cadres(self):
        self.assertEqual(sites.page_du_cadre(["https://sso.exemple.fr", "https://www.exemple.fr"]).hote, "sso.exemple.fr")
        for chaine in ([], ["https://exemple.fr", "https://mechant.com"], ["https://mechant.com", "https://exemple.fr"],
                       ["https://exemple.fr", "https://mechant.com", "https://exemple.fr"], ["https://exemple.fr", "http://exemple.fr"],
                       ["http://10.0.0.5:3200", "http://10.0.0.5:8080"]):
            with self.assertRaises(ci.ErreurIdentite, msg=str(chaine)):
                sites.page_du_cadre(chaine)

    def test_application_mobile_jamais_un_site(self):
        p = sites.page("https://exemple.fr")
        self.assertEqual(sites.correspond(p, ["android:fr.exemple"]), 0)


if __name__ == "__main__":
    unittest.main()
