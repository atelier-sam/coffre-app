"""Compatibilité des clients d'AVANT le chantier « tout pour tout appareil autorisé » (PLAN § 9.3, P7b-8).

Un client déjà installé (Portable, un Mac pas encore mis à jour) ne comprend ni `cles/site.age`, ni la chaîne, ni les
épingles de format 2 ou 3. Le PLAN l'a MESURÉ sur le code ; ce banc le PROUVE : il extrait le vrai client par
`git archive 905bca3` (le dernier commit d'avant le chantier) et le rejoue, dans le même monde de banc que la CLI
courante, contre un dépôt qui porte `site.age`, la chaîne et des listes de destinataires CHANGÉES.

Ce que le client ancien a le droit de faire, et rien de plus :
- LIRE ce qu'il vérifie : par ses blobs épinglés (jamais au chemin courant), le perso déchiffré par son enclave se relit ;
- ÉCRIRE : jamais. Une liste de destinataires qui change à la tête lève l'alarme `epingle`, écritures REFUSÉES (code 8) :
  il ne chiffrerait pas pour les appareils que la chaîne vient d'ajouter ;
- des épingles de format 3 (la CLI courante après adoption) : REFUSÉES « format inconnu », jamais lues de travers.

Chaque refus a son contrôle positif : le même client, dans le même monde, AVANT que le dépôt ne change, lit et écrit.
Le banc ne tourne que dans un dépôt git qui contient le commit (un instantané sans `.git` le saute, en le disant :
`COFFRE_DEPOT_GIT_COMPAT` désigne alors le `.git` à lire).
"""
import os
import shutil
import subprocess
import tempfile

from tests.outillage import GIT, RACINE_DEPOT, BancCoffre  # EN PREMIER : pose le chemin de lib/identite

from coffre_cli.codes import INTEGRITE
from tests.jeu_monde import adopter, jeu_du_monde

COMMIT_ANCIEN = "905bca3"
DEPOT_GIT = os.environ.get("COFFRE_DEPOT_GIT_COMPAT") or os.path.join(RACINE_DEPOT, ".git")
ENV_GIT = {"PATH": "/usr/bin:/bin", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}


def extraire_le_client_ancien(destination: str) -> str:
    """`cli/` et `lib/identite/` du commit d'avant le chantier, extraits dans `destination` ; rend le chemin de `coffre`."""
    r = subprocess.run([GIT, "--git-dir", DEPOT_GIT, "archive", "--format=tar", COMMIT_ANCIEN, "cli", "lib/identite"],
                       capture_output=True, env=ENV_GIT, timeout=120)
    if r.returncode != 0:
        raise AssertionError("git archive %s : %s" % (COMMIT_ANCIEN, r.stderr.decode("utf-8", "replace")[-300:]))
    t = subprocess.run(["/usr/bin/tar", "-x", "-C", destination], input=r.stdout, capture_output=True, timeout=120)
    if t.returncode != 0:
        raise AssertionError("tar : %s" % t.stderr.decode("utf-8", "replace")[-300:])
    return os.path.join(destination, "cli", "coffre")


def depot_lisible() -> bool:
    if not os.path.isdir(DEPOT_GIT):
        return False
    return subprocess.run([GIT, "--git-dir", DEPOT_GIT, "cat-file", "-e", COMMIT_ANCIEN + "^{commit}"],
                          capture_output=True, env=ENV_GIT, timeout=60).returncode == 0


class ClientAncien(BancCoffre):
    def setUp(self) -> None:
        if not depot_lisible():
            self.skipTest("le commit %s n'est pas lisible dans %s (instantané sans .git ? COFFRE_DEPOT_GIT_COMPAT)"
                          % (COMMIT_ANCIEN, DEPOT_GIT))
        super().setUp()
        self.dossier_ancien = tempfile.mkdtemp(prefix="coffre-client-ancien-")
        self.addCleanup(shutil.rmtree, self.dossier_ancien, True)
        self.coffre_ancien = extraire_le_client_ancien(self.dossier_ancien)

    def ancien(self, *args: str, entree: bytes = b"", **env: str):
        """Le client d'AVANT, dans le monde du banc (même état, même dépôt, même enclave) ; rend (code, sortie, erreur)."""
        r = subprocess.run([self.coffre_ancien] + list(args), input=entree, capture_output=True,
                           env=self.m.env(COFFRE_INTERVALLE_FETCH="0.001", **env), timeout=600)
        return r.returncode, r.stdout, r.stderr.decode("utf-8", "replace")

    def test_le_client_extrait_est_bien_celui_d_avant(self):
        """Garde du banc : sans elle, un `git archive` qui rendrait le code COURANT ferait passer tout le reste."""
        self.assertFalse(os.path.exists(os.path.join(self.dossier_ancien, "cli", "coffre_cli", "portes.py")))
        self.assertFalse(os.path.exists(os.path.join(self.dossier_ancien, "cli", "coffre_cli", "fondation.py")))
        self.assertFalse(os.path.exists(os.path.join(self.dossier_ancien, "cli", "coffre_cli", "registre.py")))

    def test_lecture_sur_les_blobs_epingles_ecriture_refusee_quand_les_listes_changent(self):
        # contrôle positif : AVANT que le dépôt ne change, le client ancien écrit et lit
        code, _, erreur = self.ancien("site-add", "--url", "https://ex.fr/a", "--user", "alice", "--pass-stdin", entree=b"mdp-1")
        self.assertEqual(code, 0, "écriture du client ancien avant tout changement : " + erreur[-400:])
        code, sortie, erreur = self.ancien("logins", "--target", "perso")
        self.assertEqual(code, 0, erreur[-400:])
        self.assertIn(b"https://ex.fr/a", sortie)

        # le dépôt reçoit site.age, la chaîne et des listes de destinataires CHANGÉES (mac-mini et portable ajoutés)
        liste_avant = self.m.serveur_git("rev-parse", "main:perso/.age-recipients")
        jeu_du_monde(self.m)
        self.assertNotEqual(self.m.serveur_git("rev-parse", "main:perso/.age-recipients"), liste_avant,
                            "contrôle du banc : la liste perso A changé (sinon l'alarme n'a aucune raison de se lever)")
        self.assertIn("cles/site.age", self.m.serveur_git("ls-tree", "-r", "--name-only", "main"),
                      "contrôle du banc : le dépôt porte site.age")

        # lecture : les blobs ÉPINGLÉS, pas ceux de la tête ; le perso se relit, la valeur aussi
        code, sortie, erreur = self.ancien("logins", "--target", "perso")
        self.assertEqual(code, 0, "lecture par le client ancien après le changement : " + erreur[-400:])
        comptes = sortie.decode("utf-8")
        self.assertIn("https://ex.fr/a", comptes)
        # écriture : refusée, code 8, l'alarme nomme les chemins qui ont changé, RIEN n'est publié
        tete_avant = self.m.serveur_git("rev-parse", "main").strip()
        code, sortie, erreur = self.ancien("site-add", "--url", "https://autre.fr", "--user", "alice", "--pass-stdin",
                                           entree=b"mdp-2")
        self.assertEqual(code, INTEGRITE, "écriture du client ancien après le changement : " + erreur[-400:])
        self.assertIn("perso/.age-recipients", erreur)
        self.assertEqual(sortie, b"")
        self.assertEqual(self.m.serveur_git("rev-parse", "main").strip(), tete_avant, "le client refusé n'a RIEN publié")

    def test_des_epingles_de_format_3_sont_refusees_format_inconnu(self):
        # contrôle positif : la CLI COURANTE adopte (épingles 1 → 3) et lit le perso dans CE monde, état compris
        j = jeu_du_monde(self.m)
        adopter(self.m, j)
        r = self.m.coffre("logins", "--target", "perso", COFFRE_INTERVALLE_FETCH="0.001")
        self.assertCode(r, 0, "la CLI courante lit sous des épingles de format 3")
        # le client ancien, sur le MÊME état : refus net, aucune lecture « de travers »
        for args in (("logins", "--target", "perso"), ("site-find", "ex")):
            with self.subTest(commande=args[0]):
                code, sortie, erreur = self.ancien(*args)
                self.assertEqual(code, INTEGRITE, erreur[-400:])
                self.assertIn("format inconnu", erreur)
                self.assertEqual(sortie, b"", "aucune valeur n'est relayée par un client qui refuse ses épingles")
