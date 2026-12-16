"""`coffre secours` (restaurer, autorite) et le jeu de clés EXACT de `cles/perso.age` (C1).

Le monde de banc après cérémonie porte : deux secrets infra, deux entrées perso, une clé fichier
infra et une clé papier. Le bundle est fabriqué comme le fait le service (`git bundle create
--all` ; en mode réel, par `coffre-service bundle`). On ne touche ni au vrai bundle, ni à la vraie
clé papier, ni au réseau : le journal de ssh du monde doit rester VIDE.

Règle de tous ces bancs : aucune VALEUR n'est lue par ce que `secours` imprime. Chaque test qui
fait tourner `restaurer --essai` ou `autorite` vérifie que ni la sortie, ni l'erreur, ni les argv
des binaires, ni un fichier du monde ne contient une valeur, la clé papier, la clé de coffre
perso ou les clés dérivées.
"""
import base64
import hashlib
import json
import os
import pty
import re
import stat
import subprocess
import tempfile
import unittest

from tests.outillage import AGE, CLI, GIT, MODE_REEL, BancCoffre, ci, generer_cle
from tests.test_avance import BancAvance
from tests.test_ceremonie import _bech32, monde_vierge

from coffre_cli import ceremonie
from coffre_cli.epingles import CHEMINS

INFRA = {("nord", "jeton-un"): "valeur-infra-un-9f3a", ("nord", "jeton-deux"): "valeur-infra-deux-77c1"}
PERSO = {"https://un.example.fr": ("alice", "motdepasse-perso-un-b21d"),
         "https://deux.example.fr": ("alice", "motdepasse-perso-deux-4e8a")}
LIGNE_INFRA = re.compile(r"essai infra : déchiffrement OK \(([a-z0-9_.-]+)/([a-z0-9_.-]+)\), empreinte ([0-9a-f]{8})$",
                         re.M)
LIGNE_PERSO = re.compile(r"essai perso : déchiffrement OK \(perso/([0-9a-f]{8})\), empreinte ([0-9a-f]{8})$", re.M)


def empreinte(valeur: str) -> str:
    return hashlib.sha256(valeur.encode("utf-8")).hexdigest()[:8]


def fabriquer_bundle(m, chemin: str) -> None:
    """Le paquet nocturne : ce que `coffre-service bundle` pose pour borgmatic."""
    if MODE_REEL:
        r = m.admin_service("bundle", chemin)
        if r.returncode != 0:
            raise RuntimeError("coffre-service bundle : %s" % r.stderr.decode()[-300:])
        return
    subprocess.run([GIT, "--git-dir=" + m.depot_serveur, "bundle", "create", "--quiet", chemin, "--all"],
                   check=True, capture_output=True, env={"PATH": "/usr/bin:/bin", "GIT_CONFIG_GLOBAL": "/dev/null",
                                                         "GIT_CONFIG_NOSYSTEM": "1"})


class MondeAvecDonnees(BancCoffre):
    """Un monde avec deux secrets infra et deux entrées perso, et son bundle."""

    def setUp(self):
        super().setUp()
        m = self.m
        m.poser_secrets(INFRA)
        for url, (login, mdp) in PERSO.items():
            self.assertCode(m.coffre("site-add", "--url", url, "--user", login, "--pass-stdin", entree=mdp.encode()), 0)
        self.bundle = os.path.join(m.racine, "depot.bundle")
        fabriquer_bundle(m, self.bundle)
        self.dossier = os.path.join(m.racine, "restauration")
        self.epingles = os.path.join(m.etat, "epingles.json")
        self.papier = m.prive(m.papier)
        self.clair_perso = m.cles_perso_en_clair()
        self.secrets_du_monde = [self.papier, self.clair_perso["cle_coffre_perso"], self.clair_perso["k_site"]] \
            + list(INFRA.values()) + [mdp for _, mdp in PERSO.values()]
        # La préparation du monde a parlé à ssh (fetchs, écritures) : on compare AVANT/APRÈS.
        self.ssh_avant = m.argv_ssh()

    def tete_serveur(self) -> str:
        return self.m.serveur_git("rev-parse", "refs/heads/main").strip()

    def restaurer(self, *options, entree=None, **env):
        return self.m.coffre("secours", "restaurer", self.bundle, self.dossier, *options, entree=entree, **env)

    def rien_ne_fuit(self, *sorties: str):
        """Aucune valeur, ni clé, ni clé dérivée, dans ce qui est imprimé, les argv ou les fichiers."""
        m = self.m
        tout = "\n".join(sorties) + "\n" + m.argv_bin() + "\n" + m.argv_ssh()
        for secret in self.secrets_du_monde:
            self.assertNotIn(secret, tout, "un secret apparaît dans une sortie ou un argv")
        self.assertEqual(m.argv_ssh(), self.ssh_avant, "restaurer ne doit ouvrir aucune connexion ssh")
        trouves = m.fichiers_contenant([s.encode() for s in self.secrets_du_monde if s != self.papier],
                                       exclure=[m.papier])
        self.assertEqual(trouves, [], "un secret en clair sur le disque du monde")
        trouves = m.fichiers_contenant([self.papier.encode()], exclure=[m.papier])
        self.assertEqual(trouves, [], "la clé papier est écrite quelque part")


class Restaurer(MondeAvecDonnees):
    def test_restauration_nominale(self):
        r = self.restaurer("--epingle-racine", self.epingles)
        self.assertCode(r, 0)
        self.assertIn("fsck    : OK (--full --strict)", r.texte)
        self.assertIn("épingles : OK", r.texte)
        self.assertIn("tête    : %s" % self.tete_serveur(), r.texte)
        self.assertEqual(r.erreur, "", "aucun avertissement quand l'épingle racine est fournie")
        tete = subprocess.run([GIT, "--git-dir=" + self.dossier, "rev-parse", "refs/heads/main"], capture_output=True,
                              check=True).stdout.decode().strip()
        self.assertEqual(tete, self.tete_serveur(), "le clone doit porter la tête du bundle")
        self.assertTrue(os.path.isfile(os.path.join(self.dossier, "HEAD")), "un clone NU (miroir)")
        self.assertIn("fsck --full --strict", self.m.argv_bin(), "git fsck --full --strict doit être lancé")
        self.assertIn("transfer.fsckObjects=true", self.m.argv_bin())
        self.rien_ne_fuit(r.texte, r.erreur)

    def test_la_restauration_est_complete_les_cinq_fichiers_de_cles_y_sont(self):
        self.assertCode(self.restaurer("--epingle-racine", self.epingles), 0)
        for chemin in CHEMINS:
            r = subprocess.run([GIT, "--git-dir=" + self.dossier, "cat-file", "-e", "refs/heads/main:" + chemin])
            self.assertEqual(r.returncode, 0, "%s absent du clone restauré" % chemin)

    def test_dossier_non_vide_refuse(self):
        os.makedirs(self.dossier)
        presence = os.path.join(self.dossier, "important.txt")
        with open(presence, "w") as f:
            f.write("ne pas toucher")
        r = self.restaurer("--epingle-racine", self.epingles)
        self.assertCode(r, 2)
        self.assertIn("pas vide", r.erreur)
        self.assertEqual(os.listdir(self.dossier), ["important.txt"], "le dossier non vide a été modifié")
        self.assertNotIn("clone --mirror", self.m.argv_bin(), "git clone ne doit même pas être lancé")

    def test_dossier_deja_la_mais_vide_accepte(self):
        os.makedirs(self.dossier)
        self.assertCode(self.restaurer("--epingle-racine", self.epingles), 0)

    def test_dossier_qui_est_un_fichier_refuse(self):
        with open(self.dossier, "w") as f:
            f.write("x")
        self.assertCode(self.restaurer("--epingle-racine", self.epingles), 2)

    def test_bundle_absent(self):
        r = self.m.coffre("secours", "restaurer", os.path.join(self.m.racine, "nexiste-pas.bundle"), self.dossier)
        self.assertCode(r, 2)
        self.assertFalse(os.path.exists(self.dossier))

    def test_bundle_qui_n_en_est_pas_un_code_8(self):
        faux = os.path.join(self.m.racine, "faux.bundle")
        with open(faux, "wb") as f:
            f.write(b"ceci n'est pas un paquet git\n" * 20)
        r = self.m.coffre("secours", "restaurer", faux, self.dossier)
        self.assertCode(r, 8)
        self.assertIn("bundle illisible", r.erreur)

    def test_bundle_tronque_code_8(self):
        with open(self.bundle, "rb") as f:
            entier = f.read()
        tronque = os.path.join(self.m.racine, "tronque.bundle")
        with open(tronque, "wb") as f:
            f.write(entier[: len(entier) // 2])
        self.assertCode(self.m.coffre("secours", "restaurer", tronque, self.dossier), 8)

    def test_fsck_en_echec_refuse_et_dit_non_fiable(self):
        # Un `git` de banc qui laisse tout passer SAUF fsck : on prouve que le verdict de fsck décide.
        faux = os.path.join(self.m.racine, "git-fsck-casse")
        with open(faux, "w") as f:
            f.write("#!/bin/sh\nfor a in \"$@\"; do if [ \"$a\" = fsck ]; then echo 'error: objet corrompu simulé' >&2; "
                    "exit 2; fi; done\nexec %s \"$@\"\n" % GIT)
        os.chmod(faux, 0o755)
        r = self.restaurer("--epingle-racine", self.epingles, COFFRE_GIT=faux)
        self.assertCode(r, 8)
        self.assertIn("fsck", r.erreur)
        self.assertIn("NON FIABLE", r.erreur)

    def test_epingle_racine_differente_code_8(self):
        # Un serveur compromis ajoute une clé aux destinataires d'infra, puis le bundle nocturne
        # l'emporte : le bundle est PARFAITEMENT valide pour git, seules les épingles le trahissent.
        destinataires = self.m.serveur_git("show", "main:infra/.age-recipients")
        self.m.commit_serveur({"infra/.age-recipients": (destinataires + "age1" + "q" * 58 + "\n").encode()})
        fabriquer_bundle(self.m, self.bundle + ".infecte")
        r = self.m.coffre("secours", "restaurer", self.bundle + ".infecte", self.dossier, "--epingle-racine", self.epingles)
        self.assertCode(r, 8)
        self.assertIn("infra/.age-recipients", r.erreur)
        self.assertIn("NON FIABLE", r.erreur)
        self.assertNotIn("perso/.age-recipients", r.erreur, "seul l'écart réel doit être nommé")

    def test_epingle_racine_erronee_dans_le_fichier_code_8(self):
        with open(self.epingles) as f:
            pins = json.load(f)
        pins["blobs"]["cles/perso.age"] = "0" * 40
        faux = os.path.join(self.m.racine, "epingles-fausses.json")
        with open(faux, "w") as f:
            json.dump(pins, f)
        r = self.restaurer("--epingle-racine", faux)
        self.assertCode(r, 8)
        self.assertIn("cles/perso.age", r.erreur)

    def test_sans_epingle_racine_avertit_et_reussit(self):
        r = self.restaurer()
        self.assertCode(r, 0)
        self.assertIn("AUCUNE épingle racine", r.erreur)
        self.assertIn("épingles : NON CONTRÔLÉES", r.texte)

    def test_epingle_racine_par_l_entree_standard(self):
        with open(self.epingles, "rb") as f:
            contenu = f.read()
        r = self.restaurer("--epingle-racine", "-", entree=contenu)
        self.assertCode(r, 0)
        self.assertIn("épingles : OK", r.texte)

    def test_epingle_racine_introuvable_ou_illisible(self):
        self.assertCode(self.restaurer("--epingle-racine", os.path.join(self.m.racine, "absent.json")), 2)
        mauvais = os.path.join(self.m.racine, "mauvais.json")
        with open(mauvais, "w") as f:
            f.write("{pas du json")
        self.assertCode(self.restaurer("--epingle-racine", mauvais), 8)
        self.assertFalse(os.path.exists(self.dossier), "rien n'est cloné avant d'avoir lu l'épingle")

    def test_usage(self):
        self.assertCode(self.m.coffre("secours"), 2)
        self.assertCode(self.m.coffre("secours", "restaurer", self.bundle), 2)
        self.assertCode(self.m.coffre("secours", "restaurer", self.bundle, self.dossier, "extra"), 2)
        self.assertCode(self.m.coffre("secours", "reprendre"), 2)  # différée après P3 : pas une commande
        r = self.m.coffre("secours", "restaurer", self.bundle, self.dossier, "--cle-infra", "x")
        self.assertCode(r, 2)  # --cle-infra n'a de sens qu'avec --essai


class Essai(MondeAvecDonnees):
    def lancer_essai(self, papier=None, *options, **env):
        return self.restaurer("--epingle-racine", self.epingles, "--essai", *options,
                              entree=(papier or self.papier).encode() + b"\n", **env)

    def test_essai_nominal(self):
        r = self.lancer_essai()
        self.assertCode(r, 0)
        infra, perso = LIGNE_INFRA.search(r.texte), LIGNE_PERSO.search(r.texte)
        self.assertIsNotNone(infra, "ligne d'essai infra absente : %r" % r.texte[-400:])
        self.assertIsNotNone(perso, "ligne d'essai perso absente : %r" % r.texte[-400:])
        service, champ, empreinte_lue = infra.groups()
        self.assertIn((service, champ), INFRA, "l'entrée infra essayée doit être l'une de celles du coffre")
        self.assertEqual(empreinte_lue, empreinte(INFRA[(service, champ)]), "empreinte infra ≠ sha256(valeur)[:8]")
        self.assertIn(perso.group(2), {empreinte(mdp) for _, mdp in PERSO.values()},
                      "empreinte perso ≠ sha256(mot de passe)[:8] d'une entrée perso")
        self.rien_ne_fuit(r.texte, r.erreur)

    # ── l'épreuve T12 de cles/site.age (FORMAT § 12, PLAN P7b-5) ──────────────────────────────────────
    # Le jour d'essai est le SEUL moment où un site.age qui ne porte pas le k_site de perso.age se voit : le Mac passe
    # par perso.age, et c'est un appareil SANS enclave qui lirait le perso sous des ids et des sceaux faux.

    def publier_site_age(self, clair: dict, pour=None) -> None:
        """Pose un `cles/site.age` FORGÉ à la tête du dépôt du monde (commit direct) et refait le bundle."""
        perso_public = self.m.serveur_git("show", "main:perso/.age-recipients").split()[0]
        blob = self.m.contexte().age.chiffrer(json.dumps(clair).encode("utf-8"), [pour or perso_public])
        self.m.commit_serveur({"cles/site.age": blob}, "coffre/v1 site.age forge")
        self.bundle = os.path.join(self.m.racine, "depot-site.bundle")
        fabriquer_bundle(self.m, self.bundle)

    def test_essai_site_meme_k_site_que_perso_age(self):
        r = self.lancer_essai()
        self.assertCode(r, 0)
        self.assertIn("essai site : cles/site.age ouvert par la clé de coffre perso, même k_site que cles/perso.age",
                      r.texte)
        self.rien_ne_fuit(r.texte, r.erreur)

    def test_essai_site_d_un_autre_k_site_est_refuse(self):
        autre = base64.b64encode(b"\x07" * 32).decode("ascii")
        self.assertNotEqual(autre, self.clair_perso["k_site"])
        self.publier_site_age({"format": 1, "k_site": autre})
        r = self.lancer_essai()
        self.assertCode(r, 8)
        self.assertIn("porte un autre k_site que cles/perso.age", r.erreur)
        self.rien_ne_fuit(r.texte, r.erreur)
        self.assertNotIn(autre, r.texte + r.erreur)

    def test_essai_site_que_la_cle_de_coffre_perso_n_ouvre_pas_est_refuse(self):
        _, public_etrangere = generer_cle()
        self.publier_site_age({"format": 1, "k_site": self.clair_perso["k_site"]}, pour=public_etrangere)
        r = self.lancer_essai()
        self.assertCode(r, 8)
        self.assertIn("ne s'ouvre pas par la clé de coffre perso", r.erreur)
        self.rien_ne_fuit(r.texte, r.erreur)

    def test_essai_site_de_forme_fausse_est_refuse(self):
        self.publier_site_age({"format": 1, "k_site": self.clair_perso["k_site"], "extra": 1})
        r = self.lancer_essai()
        self.assertCode(r, 8)
        self.assertIn("clés attendues exactement format, k_site", r.erreur)
        self.rien_ne_fuit(r.texte, r.erreur)

    def test_essai_sans_site_age_a_la_tete_le_dit_et_reussit(self):
        self.m.commit_serveur({"cles/site.age": None}, "coffre/v1 sans site.age")
        self.bundle = os.path.join(self.m.racine, "depot-sans-site.bundle")
        fabriquer_bundle(self.m, self.bundle)
        r = self.lancer_essai()
        self.assertCode(r, 0)
        self.assertIn("essai site : pas de cles/site.age à la tête", r.texte)
        self.rien_ne_fuit(r.texte, r.erreur)

    def test_essai_n_imprime_aucun_site_ni_identifiant(self):
        r = self.lancer_essai()
        self.assertCode(r, 0)
        for url, (login, _) in PERSO.items():
            self.assertNotIn(url.split("//")[1], r.texte + r.erreur, "un site perso est imprimé")
        self.assertNotRegex(r.texte, r"login|alice@")

    def test_essai_ne_sort_pas_de_valeur_meme_avec_les_deux_tirages(self):
        # Trois tirages : quel que soit l'élément choisi, rien d'autre que nom + empreinte.
        for i in range(3):
            if os.path.exists(self.dossier):
                self.dossier = os.path.join(self.m.racine, "restauration-%d" % i)
            r = self.lancer_essai()
            self.assertCode(r, 0)
            sortie = r.texte
            for ligne in sortie.splitlines():
                self.assertLess(len(ligne), 200, "une ligne anormalement longue : elle pourrait porter une valeur")
            self.rien_ne_fuit(sortie, r.erreur)

    def test_essai_dans_un_home_vide_et_la_cle_papier_hors_argv(self):
        journal = os.path.join(self.m.racine, "espion.jsonl")
        r = self.m.coffre_fds("secours", "restaurer", self.bundle, self.dossier, "--epingle-racine", self.epingles,
                              "--essai", entree=self.papier.encode() + b"\n", espion=journal)
        self.assertCode(r, 0)
        with open(journal, encoding="utf-8") as f:
            lignes = [json.loads(l) for l in f if l.strip()]
        self.assertTrue(lignes, "aucun sous-processus journalisé")
        for l in lignes:
            home = l["env"].get("HOME", "")
            self.assertTrue(os.path.basename(home).startswith("coffre-secours-"),
                            "HOME d'un sous-processus ≠ le HOME vide de l'essai : %s" % os.path.basename(home))
            self.assertNotIn(self.m.etat, home)
            self.assertNotIn(self.papier, json.dumps(l), "la clé papier est dans l'argv ou l'environnement d'un binaire")
            self.assertNotEqual(os.path.basename(l["argv"][0]), "ssh")
        # le dossier temporaire a disparu
        for l in lignes:
            self.assertFalse(os.path.exists(l["env"]["HOME"]), "le HOME vide de l'essai n'est pas nettoyé")

    def test_essai_clef_papier_erronee_code_8(self):
        # Une clé age VALIDE tirée à neuf. (Pas l'« enclave » du monde de banc : elle est destinataire
        # de cles/perso.age et l'ouvrirait.)
        autre, _ = generer_cle()
        r = self.lancer_essai(autre)
        self.assertCode(r, 8)
        self.assertIn("la clé papier n'ouvre pas cles/perso.age", r.erreur)
        self.assertNotIn(autre, r.erreur + r.texte)

    def test_essai_cle_papier_mal_recopiee_code_2_avant_tout_travail(self):
        faux = self.papier[:-1] + ("Q" if self.papier[-1] != "Q" else "P")
        r = self.lancer_essai(faux)
        self.assertCode(r, 2)
        self.assertIn("somme de contrôle", r.erreur)
        self.assertNotIn(faux, r.erreur)
        self.assertFalse(os.path.exists(self.dossier), "rien n'est cloné avec une clé papier illisible")

    def test_essai_sans_cle_infra_code_2(self):
        r = self.lancer_essai(None, "--cle-infra", os.path.join(self.m.racine, "absente.txt"))
        self.assertCode(r, 2)
        self.assertIn("clé fichier infra introuvable", r.erreur)

    def test_essai_avec_la_cle_infra_par_defaut_de_l_etat(self):
        # Sans --cle-infra : la clé du dossier d'état de l'appareil (COFFRE_CLE_INFRA).
        r = self.lancer_essai()
        self.assertCode(r, 0)
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(self.m.etat, "cle-infra.txt")).st_mode), 0o600)

    def test_essai_et_epingle_sur_stdin_incompatibles(self):
        r = self.restaurer("--epingle-racine", "-", "--essai", entree=self.papier.encode() + b"\n")
        self.assertCode(r, 2)
        self.assertNotIn(self.papier, r.erreur)

    def test_essai_refuse_un_terminal_pour_la_cle_papier(self):
        # La clé écrite au clavier d'un terminal s'y afficherait : refus, même si elle est bonne.
        maitre, esclave = pty.openpty()
        try:
            os.write(maitre, self.papier.encode() + b"\n\x04")  # ^D : voir AutoriteCli
            r = subprocess.run([CLI, "secours", "restaurer", self.bundle, self.dossier, "--epingle-racine",
                                self.epingles, "--essai"], stdin=esclave, capture_output=True, env=self.m.env(),
                               timeout=120)
        finally:
            os.close(maitre)
            os.close(esclave)
        self.assertEqual(r.returncode, 2, "stderr : %s" % r.stderr.decode()[-400:])
        self.assertIn("TUBE", r.stderr.decode())
        self.assertNotIn(self.papier, r.stderr.decode() + r.stdout.decode())

    def test_essai_refuse_une_entree_standard_trop_longue(self):
        r = self.restaurer("--epingle-racine", self.epingles, "--essai", entree=b"A" * 5000)
        self.assertCode(r, 2)
        self.assertIn("moins de", r.erreur)

    def test_essai_detecte_une_entree_infra_alteree(self):
        # Une entrée dont la valeur a été remplacée EN GARDANT le chiffrement valide (un serveur qui
        # connaît les destinataires publics) : le déchiffrement réussit, le sceau ne tient pas.
        m = self.m
        cle_infra = os.path.join(m.etat, "cle-infra.txt")
        destinataires = [l for l in m.serveur_git("show", "main:infra/.age-recipients").splitlines() if l]
        remplaces = {}
        # LES DEUX entrées sont altérées : le tirage au hasard ne peut pas en choisir une saine.
        for champ in ("jeton-un", "jeton-deux"):
            chemin = ci.chemin("infra", m.id_secret("nord", champ))
            blob = subprocess.run([GIT, "--git-dir=" + m.depot_serveur, "show", "main:" + chemin],
                                  capture_output=True, check=True).stdout
            clair = subprocess.run([AGE, "-d", "-i", cle_infra], input=blob, capture_output=True, check=True).stdout
            altere = re.sub(rb"valeur64: [A-Za-z0-9+/=]*", b"valeur64: QUJD", clair, count=1)
            self.assertNotEqual(altere, clair)
            argv = [AGE, "-e"] + [x for d in destinataires for x in ("-r", d)]
            remplaces[chemin] = subprocess.run(argv, input=altere, capture_output=True, check=True).stdout
        m.commit_serveur(remplaces)
        fabriquer_bundle(m, self.bundle + ".altere")
        r = m.coffre("secours", "restaurer", self.bundle + ".altere", self.dossier, "--epingle-racine", self.epingles,
                     "--essai", entree=self.papier.encode() + b"\n")
        self.assertEqual(r.code, 8, "entrée altérée acceptée par l'essai : %s" % r.erreur[-300:])
        self.assertIn("forme, identifiant ou sceau faux", r.erreur)
        self.rien_ne_fuit(r.texte, r.erreur)


class PasAPasAvecAgeSeul(MondeAvecDonnees):
    """docs/secours.md § 3 doit MARCHER : on rejoue ses blocs de shell, tels quels, avec `age` et
    `git` seuls (aucun `coffre`), dans un dossier où `depot.bundle` et `cle-infra.txt` sont posés.
    Un pas-à-pas faux le jour du sinistre est pire que pas de pas-à-pas."""

    DOC = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "docs", "secours.md")

    def blocs(self):
        with open(self.DOC, encoding="utf-8") as f:
            texte = f.read()
        section = texte.split("\n## 3.", 1)[1].split("\n## 4.", 1)[0]
        return re.findall(r"```sh\n(.*?)```", section, re.S)

    def lancer(self, script: str, entree: bytes = b""):
        env = {"PATH": "/opt/homebrew/bin:/usr/bin:/bin", "HOME": self.m.home, "LANG": "C",
               "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}
        return subprocess.run(["/bin/bash", "-c", script], input=entree, capture_output=True, env=env,
                              cwd=self.m.racine, timeout=300)

    def test_les_blocs_de_la_doc_marchent(self):
        blocs = self.blocs()
        self.assertEqual(len(blocs), 4, "docs/secours.md § 3 : quatre blocs de shell attendus")
        with open(os.path.join(self.m.etat, "cle-infra.txt"), "rb") as f:
            cle_infra = f.read()
        with open(os.path.join(self.m.racine, "cle-infra.txt"), "wb") as f:
            f.write(cle_infra)
        # 1 — clone et fsck
        r = self.lancer(blocs[0])
        self.assertEqual(r.returncode, 0, r.stderr.decode()[-400:])
        # 2 — les épingles lues à la tête sont celles de la cérémonie
        r = self.lancer(blocs[1])
        self.assertEqual(r.returncode, 0, r.stderr.decode()[-400:])
        with open(self.epingles) as f:
            attendues = json.load(f)["blobs"]
        lues = {l.split()[0]: l.split()[1] for l in r.stdout.decode().splitlines()}
        self.assertEqual(lues, attendues, "les épingles du pas-à-pas ≠ celles de la cérémonie")
        # 3 — l'infra : les noms, puis UNE valeur (le chemin d'exemple est remplacé par un vrai)
        chemin = ci.chemin("infra", self.m.id_secret("nord", "jeton-un"))
        r = self.lancer(blocs[2].replace("infra/ab/<id>.age", chemin))
        self.assertEqual(r.returncode, 0, r.stderr.decode()[-400:])
        sortie = r.stdout.decode()
        self.assertIn("service: nord", sortie)
        self.assertIn("champ: jeton-un", sortie)
        self.assertTrue(sortie.endswith(INFRA[("nord", "jeton-un")]), "la valeur décodée par le pas-à-pas est fausse")
        # 4 — le perso par la seule clé papier : les sites sont lisibles, sans aucun fichier de clé
        r = self.lancer(blocs[3], entree=self.papier.encode() + b"\n")
        self.assertEqual(r.returncode, 0, r.stderr.decode()[-400:])
        sortie = r.stdout.decode()
        self.assertIn("site: un.example.fr", sortie)
        self.assertIn("site: deux.example.fr", sortie)
        self.assertNotIn(self.papier, sortie + r.stderr.decode())
        self.assertNotIn(self.clair_perso["cle_coffre_perso"], sortie + r.stderr.decode())
        self.assertEqual(self.m.fichiers_contenant([self.clair_perso["cle_coffre_perso"].encode()], exclure=[]), [],
                         "le pas-à-pas a écrit la clé de coffre perso sur le disque")


class RestaurerAvecChaine(BancAvance):
    """R16 : l'épingle racine d'un appareil qui a adopté la chaîne (formats 2 et 3) dit AUSSI quelle transition il tient."""

    def setUp(self):
        super().setUp()
        self.ctx_adopte = self.adopter()  # épingles de format 3 à la transition 1, calées sur la tête du dépôt de banc
        self.bundle = os.path.join(self.m.racine, "depot.bundle")
        fabriquer_bundle(self.m, self.bundle)
        self.numero = 0

    def epingles(self, **changements):
        """Un fichier d'épingles forgé à partir de celles de l'appareil. Une valeur `None` retire la clé."""
        with open(self.ctx_adopte.config.epingles) as f:
            d = json.load(f)
        if changements.pop("format2", False):  # un appareil de la chaîne de format 2 : sept chemins, pas de site.age
            d["format"] = 2
            del d["blobs"]["cles/site.age"]
        d.update(changements)
        self.numero += 1
        chemin = os.path.join(self.m.racine, "epingles-%d.json" % self.numero)
        with open(chemin, "w") as f:
            json.dump(d, f)
        return chemin

    def restaurer(self, epingles):
        self.numero += 1
        return self.m.coffre("secours", "restaurer", self.bundle, os.path.join(self.m.racine, "restauration-%d" % self.numero),
                             "--epingle-racine", epingles)

    def test_la_transition_epinglee_conforme_est_dite_et_acceptee(self):
        """Contrôle positif des deux formats : mêmes épingles que la tête, numéro et SHA-256 de la transition conformes."""
        r = self.restaurer(self.ctx_adopte.config.epingles)
        self.assertCode(r, 0)
        self.assertIn("transition 1 conforme", r.texte)
        r = self.restaurer(self.epingles(format2=True))
        self.assertCode(r, 0)
        self.assertIn("transition 1 conforme", r.texte)

    def test_un_sha256_de_transition_different_est_refuse_aux_formats_2_et_3(self):
        for format2 in (False, True):
            with self.subTest(format2=format2):
                r = self.restaurer(self.epingles(format2=format2, empreinte_transition="0" * 64))
                self.assertCode(r, 8)
                self.assertIn("SHA-256", r.erreur)
                self.assertIn("NON FIABLE", r.erreur)

    def test_un_numero_de_transition_different_est_refuse_aux_formats_2_et_3(self):
        """Les fichiers de clés sont les bons ; seul le NUMÉRO épinglé ne correspond pas à l'histoire du bundle : plus haut,
        puis (épingle « jamais de transition ») plus bas."""
        for format2 in (False, True):
            with self.subTest(format2=format2, cas="plus haut"):
                r = self.restaurer(self.epingles(format2=format2, transition=2))
                self.assertCode(r, 8)
                self.assertIn("transition", r.erreur)
            with self.subTest(format2=format2, cas="plus bas"):
                r = self.restaurer(self.epingles(format2=format2, transition=0, empreinte_transition=None))
                self.assertCode(r, 8)
                self.assertIn("transition", r.erreur)
        self.assertCode(self.restaurer(self.ctx_adopte.config.epingles), 0, "contrôle : les vraies épingles restaurent")


class AutoriteCli(BancCoffre):
    OCTETS_BANC = bytes(range(32))

    def cle(self) -> str:
        return _bech32("age-secret-key-", self.OCTETS_BANC).upper()

    def test_autorite_publique(self):
        cle = self.cle()
        r = self.m.coffre("secours", "autorite", "--publique", entree=cle.encode() + b"\n")
        self.assertCode(r, 0)
        self.assertEqual(r.texte, "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIG3j7WmjBlUe4L4gitwDlIkuj4i4vWjOhXEaTtk1uIud "
                                  "coffre-secours\n")
        self.assertEqual(r.erreur, "")
        self.assertNotIn(cle, r.texte + r.erreur + self.m.argv_bin() + self.m.argv_ssh())

    def test_autorite_stable(self):
        a = self.m.coffre("secours", "autorite", "--publique", entree=self.cle().encode())
        b = self.m.coffre("secours", "autorite", "--publique", entree=self.cle().encode() + b"\r\n")
        self.assertEqual(a.sortie, b.sortie, "la fin de ligne ne doit pas changer l'autorité")

    def test_autorite_sans_option_publique(self):
        self.assertCode(self.m.coffre("secours", "autorite", entree=self.cle().encode()), 2)

    def test_la_cle_en_argument_est_refusee_sans_etre_repetee(self):
        cle = self.cle()
        r = self.m.coffre("secours", "autorite", "--publique", cle)
        self.assertCode(r, 2)
        self.assertNotIn(cle, r.erreur + r.texte)
        r = self.m.coffre("secours", "autorite", "--publique", "--cle=" + cle)
        self.assertCode(r, 2)
        self.assertNotIn(cle, r.erreur + r.texte)

    def test_cle_illisible_code_2_sans_la_repeter(self):
        for mauvaise in ("age1abcdef", "AGE-SECRET-KEY-1QQQQ", "n'importe quoi " * 3):
            r = self.m.coffre("secours", "autorite", "--publique", entree=mauvaise.encode())
            self.assertCode(r, 2)
            self.assertNotIn(mauvaise.strip(), r.erreur)

    def test_aucune_cle_sur_l_entree_code_2(self):
        self.assertCode(self.m.coffre("secours", "autorite", "--publique", entree=b""), 2)

    def test_autorite_refuse_un_terminal(self):
        maitre, esclave = pty.openpty()
        try:
            # ^D (EOF du terminal) après la ligne : si le refus manquait, la lecture finirait au lieu
            # d'attendre à l'infini, et le banc tomberait sur l'assertion ci-dessous.
            os.write(maitre, self.cle().encode() + b"\n\x04")
            r = subprocess.run([CLI, "secours", "autorite", "--publique"], stdin=esclave, capture_output=True,
                               env=self.m.env(), timeout=120)
        finally:
            os.close(maitre)
            os.close(esclave)
        self.assertEqual(r.returncode, 2, "terminal accepté pour la clé papier")
        self.assertIn("TUBE", r.stderr.decode())

    def test_autorite_ne_touche_ni_au_disque_ni_au_reseau(self):
        before = sorted(os.listdir(self.m.etat))
        self.assertCode(self.m.coffre("secours", "autorite", "--publique", entree=self.cle().encode()), 0)
        self.assertEqual(sorted(os.listdir(self.m.etat)), before, "l'état de l'appareil a changé")
        self.assertEqual(self.m.argv_ssh(), "")
        self.assertEqual(self.m.argv_bin(), "", "autorite ne lance aucun binaire (ni age, ni git)")
        trouves = self.m.fichiers_contenant([self.cle().encode()])
        self.assertEqual(trouves, [], "la clé papier est écrite quelque part")

    def test_l_aide_annonce_secours(self):
        r = self.m.coffre("help")
        self.assertCode(r, 0)
        self.assertIn("coffre secours restaurer", r.texte)
        self.assertIn("coffre secours autorite --publique", r.texte)


class ClairDePerso(unittest.TestCase):
    """C1 : `cles/perso.age` ne porte QUE {format, cle_coffre_perso, k_site}. Un champ de plus (un
    scalaire de secours, une clé d'autorité) ferait de ce fichier — lisible par l'enclave du Mac et
    donc par un agent qui y a accès — une autorité de signature : la propriété « un agent du Mac ne
    peut pas signer » tomberait. L'autorité de secours se DÉRIVE de la clé papier (docs/secours.md)."""

    def test_jeu_de_cles_exact(self):
        m = monde_vierge()
        try:
            ctx = m.contexte()
            fichiers = ceremonie.fabriquer(ctx, m.public(m.enclave), m.public(m.papier))
            clair_perso = json.loads(subprocess.run([AGE, "-d", "-i", m.papier], input=fichiers["cles/perso.age"],
                                                    capture_output=True, check=True).stdout)
            self.assertEqual(set(clair_perso), {"format", "cle_coffre_perso", "k_site"},
                             "clair de perso.age : jeu de clés EXACT (C1)")
            self.assertEqual(clair_perso["format"], 1)
            clair_secret = json.loads(subprocess.run([AGE, "-d", "-i", os.path.join(m.etat, "cle-infra.txt")],
                                                     input=fichiers["cles/secret.age"], capture_output=True,
                                                     check=True).stdout)
            self.assertEqual(set(clair_secret), {"format", "k_secret"}, "clair de secret.age : jeu de clés EXACT")
            # `cles/site.age` (FORMAT § 12) : le jumeau perso de secret.age, k_site SEUL (jamais la clé de coffre perso),
            # chiffré pour la liste perso (ici, la clé de coffre perso) : un coffre neuf naît avec, les cinq autres inchangés.
            clair_site = json.loads(ctx.age.dechiffrer_memoire(fichiers["cles/site.age"], clair_perso["cle_coffre_perso"]))
            self.assertEqual(set(clair_site), {"format", "k_site"}, "clair de site.age : jeu de clés EXACT (jamais la clé perso)")
            self.assertEqual(clair_site["k_site"], clair_perso["k_site"], "même k_site que perso.age")
            self.assertEqual(sorted(fichiers), sorted(CHEMINS + ("cles/site.age",)),
                             "la cérémonie produit les cinq fichiers de clés et cles/site.age, rien d'autre")
        finally:
            m.fermer()


if __name__ == "__main__":
    unittest.main()
