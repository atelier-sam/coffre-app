"""`coffre rechiffrer <magasin>` (R20) éprouvé sur la perte de la clé fichier infra.

Rotation jouée ici comme la cérémonie la jouera : nouvelle clé infra, nouveaux destinataires
d'infra et de serveur et `cles/secret.age` rechiffré publiés par l'opération d'administration,
épingles déplacées, ANCIENNE clé retirée. Avant rechiffrement les entrées ne s'ouvrent plus avec
la clé du Mac (8) ; après, elles s'ouvrent avec la nouvelle clé SEULE, et jamais avec l'ancienne.
"""
import json
import os
import subprocess
import unittest

from tests.outillage import AGE, BancCoffre, ci, generer_cle, sauter_en_mode_reel


class PerteDeLaCleInfra(BancCoffre):
    def setUp(self):
        super().setUp()
        self.valeurs = {("nord", "k%d" % i): "valeur-%d" % i for i in range(5)}
        self.m.poser_secrets(self.valeurs)

    def _tourner_la_cle_infra(self):
        m = self.m
        ancienne = os.path.join(m.etat, "cle-infra.txt")
        with open(ancienne) as f:
            self.ancienne_cle = f.read()
        vault_pub = m.serveur_git("show", "main:perso/.age-recipients").strip()
        blob_secret = subprocess.run(["/usr/bin/git", "--git-dir=" + m.depot_serveur, "show", "main:cles/secret.age"],
                                     capture_output=True, check=True).stdout
        k_secret = subprocess.run([AGE, "-d", "-i", ancienne], input=blob_secret, capture_output=True,
                                  check=True).stdout
        prive, public = generer_cle()
        dest = "%s\n%s\n" % (public, vault_pub)
        nouveau_secret = subprocess.run([AGE, "-e", "-r", public, "-r", vault_pub], input=k_secret,
                                        capture_output=True, check=True).stdout
        fichiers = {"infra/.age-recipients": dest.encode(), "serveur/.age-recipients": dest.encode(),
                    "cles/secret.age": nouveau_secret}
        m.publier_cles(fichiers)  # l'opération d'administration : la VRAIE en mode service réel
        from coffre_cli.gitoutil import empreinte_blob
        chemin_ep = os.path.join(m.etat, "epingles.json")
        with open(chemin_ep) as f:
            ep = json.load(f)
        for c, b in fichiers.items():
            ep["blobs"][c] = empreinte_blob(b)
        with open(chemin_ep, "w") as f:
            json.dump(ep, f)
        with open(ancienne, "w") as f:  # l'ancienne clé est PERDUE : le Mac n'a plus que la neuve
            f.write("# public key: %s\n%s\n" % (public, prive))
        return public

    def test_rechiffrement_complet_puis_reprise(self):
        m = self.m
        self._tourner_la_cle_infra()
        r = m.coffre("nord", "k0", COFFRE_INTERVALLE_FETCH="0.001")
        self.assertCode(r, 8, "avant rechiffrement, la clé neuve ne peut pas ouvrir l'ancienne version")
        r = m.coffre("rechiffrer", "infra")
        self.assertCode(r, 0)
        self.assertIn("5 entrée(s) rechiffrée(s) en 1 lot(s)", r.texte)
        self.assertIn("coffre/v1 lot 5 op", m.serveur_git("log", "-1", "--format=%s"))
        for (s, c), v in self.valeurs.items():
            r = m.coffre(s, c)
            self.assertCode(r, 0, c)
            self.assertEqual(r.sortie, (v + "\n").encode())
        # l'ANCIENNE clé ne rouvre aucune version courante
        ancienne = os.path.join(m.racine, "ancienne-cle.txt")
        with open(ancienne, "w") as f:
            f.write(self.ancienne_cle)
        for (s, c) in self.valeurs:
            chemin = ci.chemin("infra", m.id_secret(s, c))
            blob = subprocess.run(["/usr/bin/git", "--git-dir=" + m.depot_serveur, "show", "main:" + chemin],
                                  capture_output=True, check=True).stdout
            self.assertNotEqual(subprocess.run([AGE, "-d", "-i", ancienne], input=blob, capture_output=True).returncode, 0)
        # historique continu : 2 versions, même valeur
        logins = json.loads(m.coffre("logins", "--target", "pro").sortie)
        for l in logins:
            h = json.loads(m.coffre("history", "--target", "pro", "--id", l["id"]).sortie)
            self.assertEqual([x["field"] for x in h], ["version", "creation"],
                             "rechiffrer ne change pas la valeur ; la création reste en bas")
        # reprise : rien à refaire
        r = m.coffre("rechiffrer", "infra")
        self.assertCode(r, 0)
        self.assertIn("0 entrée(s) rechiffrée(s)", r.texte)

    def test_progression_demandee_par_l_app(self):
        """Coffre.app suit le rechiffrement : deux compteurs sur stderr, jusqu'au bout, et rien au terminal sans la demande."""
        r = self.m.coffre("rechiffrer", "infra", "--tout", COFFRE_PROGRESSION="1")
        self.assertCode(r, 0)
        for ligne in ("progression prepare:infra 0 5", "progression prepare:infra 5 5", "progression recu:infra 5 5"):
            self.assertIn(ligne, r.erreur.splitlines())
        self.assertNotIn("progression", self.m.coffre("rechiffrer", "infra", "--tout").erreur)

    def test_magasin_inconnu(self):
        self.assertCode(self.m.coffre("rechiffrer", "autre"), 2)


class AcquittementVerifie(BancCoffre):
    """Revue Codex de d5838c8 : `rechiffrer` était le seul écrivain qui ne vérifiait pas ce que le
    service rend. Chaque lot passe désormais par `ecriture._acquitter`, comme toute écriture."""

    @sauter_en_mode_reel("réponse du service FORCÉE par scénario : 200 avec une empreinte autre que celle envoyée")
    def test_service_qui_rend_une_autre_empreinte_rend_8_et_alarme(self):
        valeurs = {("nord", "k%d" % i): "valeur-%d" % i for i in range(3)}
        self.m.poser_secrets(valeurs)
        autres = {"infra/%s" % self.m.id_secret(s, c): "e" * 40 for (s, c) in valeurs}
        # le lot est TRAITÉ (le service l'écrit), puis la réponse dit d'autres empreintes
        self.m.scenario(api=[{"type": "statut", "statut": 200, "traiter": True,
                              "corps": {"commit": "f" * 40, "versions": autres}}])
        r = self.m.coffre("rechiffrer", "infra", "--tout")
        self.assertCode(r, 8, "un service qui rend une autre empreinte")
        self.assertNotIn("rechiffrée(s)", r.texte)
        self.assertIn("empreinte différente du blob envoyé", r.erreur)
        with open(os.path.join(self.m.etat, "etat.json")) as f:
            self.assertIn("version_inattendue", json.load(f)["alarmes"], "l'écart doit lever une alarme d'état")
        journal = os.path.join(self.m.etat, "rechiffrer-infra.json")
        faits = {}
        if os.path.exists(journal):
            with open(journal) as f:
                faits = json.load(f).get("faits", {})
        self.assertEqual(faits, {}, "le journal de reprise ne retient jamais une version non confirmée")


if __name__ == "__main__":
    unittest.main()
