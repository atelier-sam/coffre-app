"""Bancs de `coffre deposer` — PORTÉS des essais d'un ancien script `coffre-deposer`.

Même contrat, mêmes cas, mêmes assertions. Ce qui change, et c'est le point (R21) : l'ancien banc
lisait par un FAUX lecteur (`COFFRE_DEPOSER_LECTEUR`) ; celui-ci lit par la VRAIE lecture de la
nouvelle CLI, sur un dépôt de banc (valeurs chiffrées, scellées, chaîne vérifiée).

Doublures : `ssh` de l'hôte CIBLE exécute la commande distante EN LOCAL et journalise ses
arguments (c'est ce journal qui prouve qu'aucune valeur ne passe en argument) ; `docker inspect`
rend l'environnement d'un faux conteneur.
"""
import os
import stat
import time
import unittest

from tests.outillage import PYTHON, BancCoffre

# Des valeurs qui éprouvent la littéralité : `$`, `#` précédé d'un espace, espaces, `\`.
COFFRE = {
    "agent_pilote": {"comms_auth_token": "tok-comms-$HOME-#1 x\\y-9f3a", "s2s": "s2s-7c1d"},
    "langfuse": {"public_key": "pk-lf-2b8e", "secret_key": "sk-lf-5d0c"},
    "ai_cluster": {"dispatcher_key": "cle-en-vigueur-4e1a", "vide": "", "multi": "a\nb", "apostrophe": "l'autre"},
}

CORRESPONDANCE = """# projet-a — secrets rendus depuis le coffre
COMMS_AUTH_TOKEN          agent_pilote  comms_auth_token
COMMS_INTERNAL_S2S_TOKEN  agent_pilote  s2s
LANGFUSE_PUBLIC_KEY       langfuse        public_key
PROXY_API_KEY             ai_cluster      dispatcher_key   # la clé EN VIGUEUR
"""


def lire_env(p):
    """Lecture « comme compose » d'une valeur entre apostrophes : littérale."""
    out = {}
    with open(p) as f:
        for l in f.read().splitlines():
            if "=" in l and not l.lstrip().startswith("#"):
                k, v = l.split("=", 1)
                out[k] = v[1:-1] if len(v) >= 2 and v[0] == v[-1] == "'" else v
    return out


class Deposer(BancCoffre):
    def setUp(self):
        super().setUp()
        self.m.poser_secrets({(s, c): v for s, champs in COFFRE.items() for c, v in champs.items()})
        r = self.m.racine
        self.journal = os.path.join(r, "ssh-cible.log")
        faux_ssh = os.path.join(r, "ssh-cible.py")
        with open(faux_ssh, "w") as f:
            f.write("import subprocess,sys,json\n"
                    "open(%r,'a').write(json.dumps(sys.argv[1:])+'\\n')\n"
                    "sys.exit(subprocess.run(['bash','-c',sys.argv[2]],stdin=sys.stdin).returncode)\n" % self.journal)
        docker = os.path.join(r, "docker")
        with open(docker, "w") as f:
            f.write("#!/usr/bin/python3\nimport json,sys\n"
                    "env={'projet-a-manager':['COMMS_AUTH_TOKEN=tok-comms-$HOME-#1 x\\\\y-9f3a','PROXY_API_KEY=graine-perimee','AUTRE=1']}\n"
                    "c=sys.argv[2]\n"
                    "sys.exit(1) if c not in env else print(json.dumps(env[c]))\n")
        os.chmod(docker, 0o755)
        self.env = {"COFFRE_DEPOSER_SSH": "%s %s" % (PYTHON, faux_ssh), "DOCKER": docker, "PATH": "/usr/bin:/bin"}

    def correspondance(self, texte):
        p = os.path.join(self.m.racine, "secrets.coffre")
        with open(p, "w") as f:
            f.write(texte)
        return p

    def deposer(self, *args):
        return self.m.coffre("deposer", *args, **self.env)

    def test_ecrit_un_fichier_absent_en_0600_et_le_rapport_ne_porte_aucune_valeur(self):
        cible = os.path.join(self.m.racine, "hote", ".env")
        os.makedirs(os.path.dirname(cible))
        r = self.deposer(self.correspondance(CORRESPONDANCE), "serveur", cible)
        self.assertCode(r, 0)
        self.assertEqual(stat.S_IMODE(os.stat(cible).st_mode), 0o600)
        lu = lire_env(cible)
        self.assertEqual(lu["COMMS_AUTH_TOKEN"], COFFRE["agent_pilote"]["comms_auth_token"])
        self.assertEqual(lu["PROXY_API_KEY"], "cle-en-vigueur-4e1a")
        sortie = r.texte + r.erreur
        for service in COFFRE.values():
            for v in service.values():
                if len(v) > 3:
                    self.assertNotIn(v, sortie, "une valeur apparaît dans le rapport")
        self.assertIn("ajouté", sortie)

    def test_aucune_valeur_ne_passe_en_argument_de_commande(self):
        self.deposer(self.correspondance(CORRESPONDANCE), "serveur", os.path.join(self.m.racine, ".env"))
        with open(self.journal) as f:
            argv = f.read()
        self.assertTrue(argv, "le faux ssh n'a pas été appelé : le banc ne prouve rien")
        argv += self.m.argv_ssh() + self.m.argv_bin()
        for service in COFFRE.values():
            for v in service.values():
                if len(v) > 3:
                    self.assertNotIn(v, argv, "une valeur est passée en argument")

    def test_remplace_en_place_garde_le_reste_et_retire_les_doublons(self):
        cible = os.path.join(self.m.racine, ".env")
        with open(cible, "w") as f:
            f.write("# réglages\nGOOGLE_CLIENT_ID=abc\nPROXY_API_KEY=graine-perimee\nNODE=x\nPROXY_API_KEY=encore\n")
        os.chmod(cible, 0o644)
        r = self.deposer(self.correspondance(CORRESPONDANCE), "serveur", cible)
        self.assertCode(r, 0)
        with open(cible) as f:
            lignes = f.read().splitlines()
        self.assertEqual(lignes[:4], ["# réglages", "GOOGLE_CLIENT_ID=abc", "PROXY_API_KEY='cle-en-vigueur-4e1a'", "NODE=x"])
        self.assertEqual(sum(1 for l in lignes if l.startswith("PROXY_API_KEY=")), 1, "doublon gardé")
        self.assertEqual(stat.S_IMODE(os.stat(cible).st_mode), 0o600, "un 644 doit repasser en 600")
        self.assertIn("modifié", r.texte)
        copies = [f for f in os.listdir(self.m.racine) if f.startswith(".env.avant-coffre-")]
        self.assertEqual(len(copies), 1)
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(self.m.racine, copies[0])).st_mode), 0o600)

    def test_essai_n_ecrit_rien(self):
        cible = os.path.join(self.m.racine, ".env")
        with open(cible, "w") as f:
            f.write("PROXY_API_KEY=graine-perimee\n")
        with open(cible, "rb") as f:
            avant = f.read()
        r = self.deposer(self.correspondance(CORRESPONDANCE), "serveur", cible, "--essai")
        self.assertCode(r, 0)
        with open(cible, "rb") as f:
            self.assertEqual(f.read(), avant)
        self.assertFalse([f for f in os.listdir(self.m.racine) if f.startswith(".env.avant-coffre-")])
        self.assertIn("rien n'est écrit", r.texte)

    def test_compare_au_conteneur_par_nom(self):
        r = self.deposer(self.correspondance(CORRESPONDANCE), "serveur", os.path.join(self.m.racine, ".env"),
                         "--conteneur", "projet-a-manager", "--essai")
        self.assertCode(r, 0)
        verdicts = {l.split()[0]: l for l in r.texte.splitlines() if l[:1].isupper() and " " in l}
        self.assertIn("égal au conteneur", verdicts["COMMS_AUTH_TOKEN"])
        self.assertIn("DIFFÉRENT du conteneur", verdicts["PROXY_API_KEY"])
        self.assertIn("absent du conteneur", verdicts["LANGFUSE_PUBLIC_KEY"])

    def test_refus_avant_tout_envoi(self):
        for ligne, motif in (("X ai_cluster inexistant\n", "absent ou vide"), ("X ai_cluster vide\n", "absent ou vide"),
                             ("X ai_cluster multi\n", "plusieurs lignes"), ("X ai_cluster apostrophe\n", "apostrophe")):
            with self.subTest(ligne=ligne):
                r = self.deposer(self.correspondance(CORRESPONDANCE + ligne), "serveur", os.path.join(self.m.racine, ".env"))
                self.assertCode(r, 3)
                self.assertIn(motif, r.erreur)
                self.assertIn("X ←", r.erreur)
                self.assertFalse(os.path.exists(self.journal), "quelque chose a été envoyé malgré le refus")
                self.assertFalse(os.path.exists(os.path.join(self.m.racine, ".env")))

    def test_correspondance_invalide(self):
        for texte in ("A agent_pilote s2s\nA langfuse public_key\n", "a agent_pilote s2s\n", "A agent_pilote\n", ""):
            with self.subTest(texte=texte):
                r = self.deposer(self.correspondance(texte), "serveur", os.path.join(self.m.racine, ".env"))
                self.assertCode(r, 2)

    def test_conteneur_introuvable_rien_ecrit(self):
        r = self.deposer(self.correspondance(CORRESPONDANCE), "serveur", os.path.join(self.m.racine, ".env"),
                         "--conteneur", "inconnu")
        self.assertCode(r, 4)
        self.assertFalse(os.path.exists(os.path.join(self.m.racine, ".env")))

    def test_cinq_copies_au_plus(self):
        cible = os.path.join(self.m.racine, ".env")
        with open(cible, "w") as f:
            f.write("A=1\n")
        for _ in range(7):
            self.assertCode(self.deposer(self.correspondance(CORRESPONDANCE), "serveur", cible), 0)
            time.sleep(1.05)  # l'horodatage des copies est à la seconde
        self.assertEqual(len([f for f in os.listdir(self.m.racine) if f.startswith(".env.avant-coffre-")]), 5)

    # ── ce que la nouvelle lecture ajoute ──────────────────────────────────────────────────

    def test_une_entree_forgee_est_refusee_par_nom_rien_envoye(self):
        from tests.outillage import ci
        chemin = ci.chemin("infra", self.m.id_secret("langfuse", "public_key"))
        autre = ci.chemin("infra", self.m.id_secret("langfuse", "secret_key"))
        self.m.commit_serveur({chemin: self.m.depot_serveur_obj().lire(self.m.blob_serveur(autre))})
        r = self.m.coffre("deposer", self.correspondance(CORRESPONDANCE), "serveur", os.path.join(self.m.racine, ".env"),
                          COFFRE_INTERVALLE_FETCH="0.001", **self.env)
        self.assertCode(r, 3)
        self.assertIn("LANGFUSE_PUBLIC_KEY ←", r.erreur)
        self.assertIn("intégrité", r.erreur)
        self.assertFalse(os.path.exists(self.journal))

    def test_deposer_juste_apres_add_rend_la_nouvelle_valeur(self):
        self.assertCode(self.m.ajouter("ai_cluster", "dispatcher_key", "cle-TOURNEE-8b2", force=True), 0)
        cible = os.path.join(self.m.racine, ".env")
        self.assertCode(self.deposer(self.correspondance(CORRESPONDANCE), "serveur", cible), 0)
        self.assertEqual(lire_env(cible)["PROXY_API_KEY"], "cle-TOURNEE-8b2")


if __name__ == "__main__":
    unittest.main()
