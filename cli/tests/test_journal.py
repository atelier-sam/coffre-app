"""`coffre journal` : toutes les modifications du coffre, du plus récent au plus ancien. Jamais une valeur ; de quoi agir (id,
cible, version) ; l'auteur, le motif et le lieu d'un agent ; un déplacement est UN événement."""
from __future__ import annotations

import json
import os
import unittest

from tests.outillage import BancCoffre

AGENT = ("--auteur", "claude/halo", "--motif", "rotation de la clé")


class Journal(BancCoffre):
    def journal(self, *args: str):
        r = self.m.coffre("journal", *args)
        self.assertCode(r, 0)
        return json.loads(r.sortie)

    def test_tout_le_coffre_du_plus_recent_au_plus_ancien(self):
        m = self.m
        self.assertCode(m.ajouter("api", "token", "VAL-1"), 0)
        i = json.loads(m.coffre("logins", "--target", "pro").sortie)[0]["id"]
        self.assertCode(m.coffre("set", "--target", "pro", "--id", i, "--field", "value", "--value-stdin", *AGENT,
                                 entree=b"VAL-2"), 0)
        self.assertCode(m.coffre("site-add", "--url", "https://ex.fr", "--user", "alice", "--pass-stdin",
                                 entree=b"VAL-3"), 0)
        r = m.coffre("journal")
        self.assertCode(r, 0)
        for v in (b"VAL-1", b"VAL-2", b"VAL-3"):
            self.assertNotIn(v, r.sortie, "jamais une valeur dans le journal")
        j = json.loads(r.sortie)
        self.assertEqual([(e["libelle"], e["field"]) for e in j],
                         # un secret d'infra : l'événement porte le nom de son champ, comme `history`
                         [("ex.fr", "creation"), ("api.token", "token"), ("api.token", "creation")])
        agent = j[1]
        self.assertEqual((agent["auteur"], agent["par_moi"], agent["motif"], agent["cible"], agent["id"]),
                         ("claude/halo", False, "rotation de la clé", "pro", i))
        self.assertTrue(os.path.isabs(agent["lieu"]["cwd"]), "le dossier d'où l'agent a écrit")
        self.assertTrue(agent["version"] and agent["precedente"] == j[2]["version"])
        self.assertTrue(j[2]["par_moi"], "la création par --par-moi est de l'utilisateur")
        self.assertIsNone(j[2]["lieu"], "aucun lieu pour l'utilisateur")
        # L'ancienne valeur se relit par l'événement : id + version.
        self.assertEqual(m.coffre("reveal", "--target", "pro", "--id", i, "--version", j[2]["version"]).sortie,
                         b"VAL-1\n")

    def test_un_deplacement_est_un_seul_evenement_une_suppression_aussi(self):
        m = self.m
        self.assertCode(m.coffre("site-add", "--url", "https://ex.fr", "--user", "a", "--pass-stdin", entree=b"p"), 0)
        i = json.loads(m.coffre("logins", "--target", "perso").sortie)[0]["id"]
        r = m.coffre("set", "--target", "perso", "--id", i, "--champs-stdin", entree=b'{"username": "b"}')
        self.assertCode(r, 0)
        neuf = json.loads(r.sortie)["id"]
        j = self.journal()
        self.assertEqual([e["field"] for e in j], ["username", "creation"], "pas de « suppression » pour un renommage")
        self.assertEqual((j[0]["id"], j[0]["identifiant"]), (neuf, "b"))
        self.assertCode(m.coffre("delete", "--target", "perso", "--id", neuf), 0)
        j = self.journal()
        self.assertEqual((j[0]["field"], j[0]["libelle"], j[0]["auteur"]), ("suppression", "ex.fr", ""))

    def test_infra_seule_sans_cle_perso_et_cache_reutilise(self):
        m = self.m
        self.assertCode(m.ajouter("api", "token", "V"), 0)
        self.assertCode(m.coffre("site-add", "--url", "https://ex.fr", "--user", "a", "--pass-stdin", entree=b"p"), 0)
        infra = self.journal("--perimetre", "infra")
        self.assertEqual([e["libelle"] for e in infra], ["api.token"])
        cache = os.path.join(m.etat, "journal-infra.age")
        self.assertTrue(os.path.exists(cache))
        self.assertFalse(os.path.exists(os.path.join(m.etat, "journal-perso.age")), "le perso n'a pas été lu")
        # Second appel : même réponse, servie par le cache (inchangé : aucun commit nouveau à lire).
        avant = os.stat(cache).st_mtime_ns
        self.assertEqual(self.journal("--perimetre", "infra"), infra)
        self.assertEqual(os.stat(cache).st_mtime_ns, avant, "aucun commit nouveau : le cache n'est pas réécrit")

    def test_usage(self):
        self.assertCode(self.m.coffre("journal", "--limite", "x"), 2)
        self.assertCode(self.m.coffre("journal", "--perimetre", "tout"), 2)


if __name__ == "__main__":
    unittest.main()
