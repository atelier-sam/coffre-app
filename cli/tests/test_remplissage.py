"""Remplir dans Chrome : la CLI ne rend un mot de passe qu'à une page du site du compte (docs/securite/remplissage-chrome.md)."""
import json

from tests.outillage import BancCoffre

MDP = b"VAL-mdp-du-site"


class Remplissage(BancCoffre):
    def setUp(self):
        super().setUp()
        for url, qui, mdp in (("https://www.exemple.fr/login", "Alice@Ex.fr", MDP), ("https://boutique.exemple.fr", "alice", b"VAL-2"),
                              ("https://autre.fr", "alice", b"VAL-3"), ("http://10.0.0.5:3200", "admin", b"VAL-4")):
            self.assertCode(self.m.coffre("site-add", "--url", url, "--user", qui, "--pass-stdin", entree=mdp), 0)

    def demander(self, commande, **d):
        return self.m.coffre(commande, "--from-stdin", entree=json.dumps(d).encode())

    def comptes(self, *cadres):
        r = self.demander("site-comptes", cadres=list(cadres))
        self.assertCode(r, 0)
        self.assertNotIn(b"VAL-", r.sortie)
        return json.loads(r.sortie)

    def test_comptes_du_site_l_hote_exact_d_abord(self):
        r = self.comptes("https://exemple.fr")
        self.assertEqual(r["site"], "exemple.fr")
        self.assertEqual([(c["identifiant"], c["hote"], c["exact"]) for c in r["comptes"]],
                         [("Alice@Ex.fr", "exemple.fr", True), ("alice", "boutique.exemple.fr", False)])
        self.assertEqual([c["identifiant"] for c in self.comptes("http://10.0.0.5:3200")["comptes"]], ["admin"])
        self.assertEqual(self.comptes("https://exemple.fr.mechant.com")["comptes"], [])
        self.assertEqual(self.comptes("http://10.0.0.5:8080")["comptes"], [])

    def test_remplir_rejuge_le_site(self):
        page = "https://exemple.fr"
        id_ = self.comptes(page)["comptes"][0]["id"]
        r = self.demander("site-remplir", cadres=[page], id=id_)
        self.assertCode(r, 0)
        self.assertEqual(json.loads(r.sortie), {"identifiant": "Alice@Ex.fr", "mot_de_passe": MDP.decode()})
        lue = json.loads(self.m.coffre("lectures").sortie)[0]
        self.assertEqual((lue["id"], lue["geste"], lue["programme"], lue["projet"]), (id_, "remplissage", "Chrome", ""))
        # Le MÊME identifiant, demandé par une autre page ou à travers un cadre étranger : rien ne sort.
        for cadres, code in ((["https://mechant.com"], 1), (["https://exemple.fr", "https://mechant.com"], 2),
                             (["http://exemple.fr"], 2), ([], 2)):
            r = self.demander("site-remplir", cadres=cadres, id=id_)
            self.assertCode(r, code, str(cadres))
            self.assertNotIn(b"VAL-", r.sortie + r.erreur.encode())

    def test_demande_illisible(self):
        for entree in (b"", b"[]", b"{}", b'{"cadres":"https://exemple.fr"}', b'{"cadres":[1]}', b'{"cadres":["https://exemple.fr"],"x":1}'):
            self.assertCode(self.m.coffre("site-comptes", "--from-stdin", entree=entree), 2, entree)
        self.assertCode(self.m.coffre("site-comptes", "https://exemple.fr"), 2, "jamais d'adresse en argument")
