"""`coffre mise-en-service` (docs/API.md § 8) : l'assistant de Coffre.app, côté CLI.

Le monde est celui de la cérémonie du banc (cinq fichiers V1 épinglés au format 1). L'HÔTE est `doublure/faux_hote.py` :
une arborescence du serveur sous le monde (`authorized_keys` avec les lignes `coffre-mac-mini`, `coffre-portable` et une
clé personnelle de l'utilisateur), les VRAIS `hote_distant.py` et `deploy/synchroniseur`. L'autorité de banc (`AutoriteDeBanc`,
clés du `Jeu`) tient le rôle de Coffre.app au moment de signer la fondation.

Ce que ces bancs prouvent :
- chaque fait de `etat` a son contrôle POSITIF et NÉGATIF, et l'état se DÉDUIT des faits (aucun journal : on en efface) ;
- l'hôte injoignable : `etat` le dit et rend quand même les faits du Mac ;
- la reprise après une coupure au milieu du temps R se lit dans le dépôt seul ;
- la clé papier n'arrive que par un descripteur (tube), jamais par argv, l'environnement ni un fichier, et ne se retrouve
  dans aucun fichier du monde ni aucun argv parti vers l'hôte ;
- une seconde exécution de chaque geste ne fait rien de plus ;
- le plan recopie à l'octet les lignes d'accès de l'hôte, et refuse tout le plan pour une seule ligne non canonique.
"""
import contextlib
import io
import json
import os
import shlex
import stat

from tests.outillage import (DOUBLURE, PYTHON, RACINE_DEPOT, BancCoffre,  # noqa: I001 — EN PREMIER : lib/identite
                             generer_cle, sauter_en_mode_reel)

from coffre_cli import approbation, fondation, hote, mise_en_service
from coffre_cli import registre as R
from coffre_cli.config import lire_reglages_admin
from tests.jeu_chaine import Cle, Jeu
from tests.jeu_monde import AutoriteDeBanc, demande_signee, deposer

FAUX_HOTE = os.path.join(DOUBLURE, "faux_hote.py")
GUICHET = os.path.join(DOUBLURE, "guichet.py")
SYNCHRONISEUR = os.path.join(RACINE_DEPOT, "deploy", "synchroniseur")
SECRETS = {("nord", "k%d" % i): "valeur-de-banc-%d" % i for i in range(3)}


class BancMiseEnService(BancCoffre):
    def setUp(self):
        super().setUp()
        m = self.m
        self.j = Jeu()
        self.guichet = os.path.join(m.racine, "guichet")
        os.makedirs(self.guichet)
        # L'arborescence du serveur : la clé USB persistante, et /root/.ssh qui est un LIEN vers elle (mesuré, P-1).
        hote_ = os.path.join(m.racine, "hote")
        dossier_ssh = os.path.join(hote_, "boot", "config", "ssh", "root")
        os.makedirs(dossier_ssh)
        os.makedirs(os.path.join(hote_, "root"))
        os.symlink(dossier_ssh, os.path.join(hote_, "root", ".ssh"))
        self.cles_hote = os.path.join(dossier_ssh, "authorized_keys")
        self.ssh_mac = Cle("mac-mini").ssh
        with open(os.path.join(m.racine, "ssh", "cle-de-banc.pub"), "w") as f:
            f.write(self.ssh_mac + " coffre-mac-mini\n")
        self.ligne_perso = Cle("alice-portable").ssh + " alice@portable"
        self.poser_cles_hote([hote.ligne_acces("mac-mini", self.ssh_mac),
                              hote.ligne_acces("portable", Cle("portable").ssh), self.ligne_perso])
        self.racine_hote = os.path.dirname(m.depot_serveur)  # la racine du coffre sur l'hôte : depot.git y vit
        os.makedirs(os.path.join(self.racine_hote, "config"), mode=0o700, exist_ok=True)  # celui du service
        self.journal_hote = os.path.join(m.racine, "argv-hote.log")
        config = os.path.join(m.racine, "faux-hote.json")
        with open(config, "w") as f:
            json.dump({"python": PYTHON, "racine": self.racine_hote, "cles": self.cles_hote,
                       "cles_vues": os.path.join(hote_, "root", ".ssh", "authorized_keys"),
                       "synchroniseur": SYNCHRONISEUR, "guichet": GUICHET, "dossier_guichet": self.guichet,
                       "publier": m.env()["COFFRE_ADMIN_PUBLIER"], "git": "/usr/bin/git",
                       "journal": self.journal_hote}, f)
        prefixe = shlex.join([PYTHON, FAUX_HOTE, config])
        self.envh = {"COFFRE_ADMIN_HOTE": prefixe,
                     "COFFRE_ADMIN_SYNCHRONISEUR": prefixe + " python3 -I " + hote.SYNCHRONISEUR,
                     "COFFRE_ADMIN_DEMANDES": prefixe + " python3 -I " + hote.ENROLEMENT + " file",
                     "COFFRE_INTERVALLE_FETCH": "0.001"}
        self.c = mise_en_service.chemins(self.ctx().config)

    # ── outils ─────────────────────────────────────────────────────────────────────────────────

    def ctx(self):
        return self.m.contexte(**self.envh)

    def poser_cles_hote(self, lignes):
        with open(self.cles_hote, "w") as f:
            f.write("".join(l + "\n" for l in lignes))
        os.chmod(self.cles_hote, 0o600)

    def mes(self, *args, code=0, **env):
        r = self.m.coffre("mise-en-service", *args, **dict(self.envh, **env))
        self.assertCode(r, code, " ".join(args))
        return json.loads(r.sortie) if code == 0 else r

    def etat(self, **env):
        d = self.mes("etat", **env)
        return d, {e["n"]: e for e in d["etapes"]}

    def poser_autorite(self):
        dossier = os.path.dirname(self.c.autorite_pub)
        os.makedirs(dossier, exist_ok=True)
        with open(self.c.autorite_poignee, "wb") as f:
            f.write(b"poignee-de-banc")
        with open(self.c.autorite_pub, "w") as f:
            f.write(self.j.cles["mac-se"].ssh + "\n")

    def tube(self, octets):
        lecture, ecriture = os.pipe()
        os.write(ecriture, octets)
        os.close(ecriture)
        return lecture

    def cle_papier(self, code=0, espion=None, cle=None):
        lecture = self.tube(((cle or self.m.prive(self.m.papier)) + "\n").encode("ascii"))
        try:
            r = self.m.coffre_fds("mise-en-service", "cle-papier", "--cle-papier-fd", str(lecture), fds=(lecture,),
                                  espion=espion, **self.envh)
        finally:
            os.close(lecture)
        self.assertCode(r, code, "cle-papier")
        return json.loads(r.sortie) if code == 0 else r

    def fonder(self):
        ctx = self.ctx()
        ctx.synchroniser(force=True, borne=60)
        prep = fondation.preparer_fondation(ctx, self.c.plan)
        a = AutoriteDeBanc(self.j)
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                code = fondation.executer(ctx, prep, a.fd_demande, a.fd_signature, False)
        finally:
            a.attendre()
        self.assertEqual(code, 0, "fondation par le plan de la mise en service")

    def jusqu_au_plan(self):
        self.poser_autorite()
        self.m.poser_secrets(SECRETS)
        self.mes("serveur", "bundle")
        self.cle_papier()
        return self.mes("plan")

    def jusqu_a_la_fondation(self):
        plan = self.jusqu_au_plan()
        self.fonder()
        return plan

    def rechiffrer(self, code=0, **env):
        r = self.m.coffre("rechiffrer", "infra", **dict(self.envh, **env))
        self.assertCode(r, code, "rechiffrer infra")


# ── les faits, un par un : positif et négatif ─────────────────────────────────────────────────


class Faits(BancMiseEnService):
    def test_etape_1_la_cle_du_mac(self):
        d, e = self.etat()
        self.assertEqual((e[1]["etat"], e[1]["faits"]["autorite"]["presente"]), ("a-faire", False), "négatif")
        self.assertEqual(d["etape_courante"], 1)
        self.poser_autorite()
        d, e = self.etat()
        self.assertEqual((e[1]["etat"], e[1]["faits"]["autorite"]["cle"]), ("faite", self.j.cles["mac-se"].ssh))
        self.assertEqual(d["etape_courante"], 2)
        # une clé publique hors forme ne compte pas : l'app doit la refaire
        with open(self.c.autorite_pub, "w") as f:
            f.write("pas une cle\n")
        self.assertEqual(self.etat()[1][1]["etat"], "a-faire", "clé publique hors forme")

    def test_etape_2_la_cle_papier_et_son_essai(self):
        self.poser_autorite()
        _, e = self.etat()
        self.assertEqual((e[2]["etat"], e[2]["faits"]["secours"]["connue"], e[2]["faits"]["essai"]["faite"]),
                         ("a-faire", False, False), "négatif")
        self.mes("serveur", "bundle")
        d = self.cle_papier()
        self.assertFalse(d["essai"]["deja"])
        self.assertTrue(any(l.startswith("essai perso") for l in d["essai"]["lignes"]), d["essai"])
        _, e = self.etat()
        self.assertEqual(e[2]["etat"], "faite")
        self.assertTrue(e[2]["faits"]["essai"]["avant_fondation"])
        self.assertEqual(e[2]["faits"]["secours"]["cle"], d["secours"])
        # la preuve est LIÉE aux épingles : une épingle qui bouge la rend caduque (jamais crue sur parole)
        with open(self.c.preuve) as f:
            preuve = json.load(f)
        preuve["epingles"] = "0" * 64
        with open(self.c.preuve, "w") as f:
            json.dump(preuve, f)
        self.assertEqual(self.etat()[1][2]["etat"], "a-faire", "preuve d'essai sur d'autres épingles")

    def test_etape_3_chaine_adoptee_et_temps_r_compte_dans_le_depot(self):
        self.jusqu_au_plan()
        _, e = self.etat()
        f = e[3]["faits"]
        self.assertEqual((e[3]["etat"], f["chaine"]["adoptee"], f["rechiffrement"]), ("a-faire", False, None), "négatif")
        self.assertTrue(f["plan"]["present"])
        self.fonder()
        _, e = self.etat()
        f = e[3]["faits"]
        self.assertEqual((e[3]["etat"], f["chaine"]["adoptee"], f["chaine"]["transition"]), ("en-cours", True, 1))
        self.assertEqual(f["chaine"]["ancre"], f["plan"]["ancre"], "la chaîne adoptée est celle du plan")
        self.assertEqual(f["rechiffrement"]["infra"], {"faits": 0, "total": len(SECRETS)})
        self.rechiffrer()
        _, e = self.etat()
        self.assertEqual(e[3]["faits"]["rechiffrement"]["infra"], {"faits": len(SECRETS), "total": len(SECRETS)})
        self.assertEqual(e[3]["etat"], "faite")

    def test_etape_4_synchroniseur_migre(self):
        self.jusqu_a_la_fondation()
        self.rechiffrer()
        _, e = self.etat()
        self.assertEqual(e[4]["faits"]["synchroniseur"]["etat"], "migration-en-attente", "négatif")
        d = self.mes("serveur", "migrer")
        self.assertEqual(d["migration"], "faite")
        _, e = self.etat()
        self.assertEqual(e[4]["faits"]["synchroniseur"]["etat"], "a-jour")
        with open(self.cles_hote) as f:
            contenu = f.read()
        self.assertIn(self.ligne_perso, contenu, "la clé de l'utilisateur hors bloc n'est jamais touchée")

    def test_etape_4_ligne_d_enrolement(self):
        _, e = self.etat()
        self.assertFalse(e[4]["faits"]["enrolement"]["posee"], "négatif")
        d = self.mes("serveur", "enrolement")
        self.assertEqual((d["enrolement"], d["cle_creee"]), ("faite", True))
        _, e = self.etat()
        self.assertTrue(e[4]["faits"]["enrolement"]["posee"])
        with open(self.cles_hote) as f:
            self.assertIn(d["cle"] + " coffre-enrolement", f.read())
        self.assertTrue(os.path.exists(self.cles_hote + ".avant-mise-en-service"), "sauvegarde unique avant la pose")

    def test_etape_4_bundle_et_essai_sur_la_chaine(self):
        self.jusqu_a_la_fondation()
        _, e = self.etat()
        b = e[4]["faits"]["bundle"]
        self.assertTrue(b["present"])
        self.assertEqual((b["frais"], b["porte_transition"]), (False, False), "négatif : le bundle est d'avant la fondation")
        self.assertFalse(e[4]["faits"]["essai"]["chaine"])
        r = self.cle_papier(code=2)
        self.assertIn("ne porte pas la transition 1", r.erreur, "l'essai refuse un bundle d'avant la chaîne")
        self.rechiffrer()
        self.assertEqual(self.mes("serveur", "bundle")["bundle"], "fait")
        _, e = self.etat()
        b = e[4]["faits"]["bundle"]
        self.assertEqual((b["frais"], b["porte_transition"]), (True, True))
        d = self.cle_papier()
        self.assertTrue(d["essai"]["site"], "sur la chaîne fondée, site.age est comparé")
        _, e = self.etat()
        self.assertTrue(e[4]["faits"]["essai"]["chaine"])

    def test_etape_5_demandes_et_inscription(self):
        self.jusqu_a_la_fondation()
        _, e = self.etat()
        self.assertEqual((e[5]["faits"]["demandes"], e[5]["faits"]["inscrits"]), ([], []), "négatif")
        moi = [a for a in e[5]["faits"]["appareils"] if a["moi"]]
        self.assertEqual([a["nom"] for a in moi], ["mac-mini"])
        deposer(self.guichet, demande_signee("iphone", ("journal",)))
        _, e = self.etat()
        self.assertEqual([(x["nom"], x["valide"]) for x in e[5]["faits"]["demandes"]], [("iphone", True)])
        self.assertEqual(e[5]["etat"], "a-faire", "une demande en attente n'est pas une inscription")
        # positif : l'appareil approuvé (Coffre.app signe par l'autorité de banc) est un inscrit d'APRÈS la fondation.
        # L'ordre de l'assistant : le serveur migré d'abord (étape 4), sinon l'approbation dit « synchroniseur : code 8 ».
        self.mes("serveur", "migrer")
        ctx = self.ctx()
        ctx.synchroniser(force=True, borne=60)
        prep = approbation.preparer_approbation(ctx, "iphone", None)
        a = AutoriteDeBanc(self.j)
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(approbation.executer(ctx, prep, a.fd_demande, a.fd_signature, False), 0)
        finally:
            a.attendre()
        _, e = self.etat()
        self.assertEqual((e[5]["etat"], e[5]["faits"]["inscrits"]), ("faite", ["iphone"]))

    def test_hote_injoignable_dit_et_rend_les_faits_du_mac(self):
        self.poser_autorite()
        with open(os.path.join(self.racine_hote, "panne"), "w"):
            pass
        d, e = self.etat()
        self.assertFalse(d["hote"]["joignable"])
        self.assertIn("injoignable", d["hote"]["motif"])
        self.assertEqual(e[1]["etat"], "faite", "les faits du Mac restent rendus")
        self.assertIsNone(e[4]["faits"]["bundle"])
        os.unlink(os.path.join(self.racine_hote, "panne"))
        d, _ = self.etat()
        self.assertTrue(d["hote"]["joignable"])

    def test_etat_sans_admin_hote_le_dit(self):
        d, e = self.etat(COFFRE_ADMIN_HOTE=None)
        self.assertFalse(d["hote"]["joignable"])
        self.assertIn("COFFRE_ADMIN_HOTE", d["hote"]["motif"])
        self.assertIn("admin_hote", e[3]["faits"]["admin"]["manque"])


# ── reprise : l'état se lit dans le dépôt, jamais dans un journal ─────────────────────────────


class Reprise(BancMiseEnService):
    def test_coupure_au_milieu_du_temps_r_se_reprend_par_les_faits(self):
        self.jusqu_a_la_fondation()
        # UNE entrée rechiffrée (un autre geste a écrit pour la liste épinglée), puis la coupure
        op = self.m.op_secret("nord", "k0", "valeur-de-banc-0")
        self.assertIn(self.m.envoyer([op]), (200, 201))
        _, e = self.etat()
        self.assertEqual(e[3]["faits"]["rechiffrement"]["infra"], {"faits": 1, "total": len(SECRETS)})
        self.assertEqual(e[3]["etat"], "en-cours")
        # le journal local de reprise de `rechiffrer` n'est pas une source : effacé, l'état est le même
        journal = os.path.join(self.m.etat, "rechiffrer-infra.json")
        if os.path.exists(journal):
            os.unlink(journal)
        self.assertEqual(self.etat()[1][3]["faits"]["rechiffrement"]["infra"]["faits"], 1)
        self.rechiffrer()
        _, e = self.etat()
        self.assertEqual((e[3]["etat"], e[3]["faits"]["rechiffrement"]["infra"]["faits"]), ("faite", len(SECRETS)))

    @sauter_en_mode_reel("coupure FORCÉE par le scénario de la doublure (ssh injoignable pendant le lot)")
    def test_coupure_du_lot_puis_reprise(self):
        self.jusqu_a_la_fondation()
        self.m.scenario(api=["injoignable"])
        self.rechiffrer(code=5)  # transport coupé pendant le lot : issue inconnue, relire
        self.m.scenario()
        _, e = self.etat()
        self.assertEqual((e[3]["etat"], e[3]["faits"]["rechiffrement"]["infra"]["faits"]), ("en-cours", 0))
        self.rechiffrer()
        self.assertEqual(self.etat()[1][3]["etat"], "faite")

    def test_fondation_publiee_mais_pas_adoptee_donne_l_ancre_du_plan(self):
        plan = self.jusqu_au_plan()
        epingles = self.ctx().config.epingles
        with open(epingles, "rb") as f:
            format1 = f.read()
        self.fonder()
        # La mort entre la publication et l'adoption : le dépôt porte la chaîne, les épingles du Mac sont d'avant.
        with open(epingles, "wb") as f:
            f.write(format1)
        _, e = self.etat()
        chaine = e[3]["faits"]["chaine"]
        self.assertEqual((e[3]["etat"], chaine["adoptee"], chaine["depot_fonde"]), ("en-cours", False, True))
        self.assertEqual(chaine["ancre_a_adopter"], plan["ancre"], "l'ancre vient du PLAN, jamais du dépôt")
        self.assertCode(self.m.coffre("appareils", "adopter", "--ancre", plan["ancre"], **self.envh), 0, "adopter")
        _, e = self.etat()
        self.assertEqual((e[3]["faits"]["chaine"]["adoptee"], e[3]["faits"]["chaine"]["ancre_a_adopter"]), (True, None))
        # négatif : un plan qui ne porte pas les autorités du dépôt ne donne aucune ancre
        with open(epingles, "wb") as f:
            f.write(format1)
        os.unlink(self.c.plan)
        self.assertIsNone(self.etat()[1][3]["faits"]["chaine"]["ancre_a_adopter"])


# ── la clé papier : un descripteur, jamais argv, l'environnement ni un fichier ────────────────


class ClePapier(BancMiseEnService):
    def test_la_cle_papier_ne_passe_ni_par_argv_ni_par_l_environnement_ni_par_un_fichier(self):
        self.poser_autorite()
        self.mes("serveur", "bundle")
        espion = os.path.join(self.m.racine, "espion.jsonl")
        self.cle_papier(espion=espion)
        cle = self.m.prive(self.m.papier).encode("ascii")
        with open(espion, "rb") as f:
            self.assertNotIn(cle, f.read(), "clé papier dans l'argv ou l'environnement d'un sous-processus")
        with open(self.journal_hote, "rb") as f:
            self.assertNotIn(cle, f.read(), "clé papier dans un argv parti vers l'hôte")
        self.assertEqual(self.m.fichiers_contenant([cle, cle.lower()], exclure=[self.m.papier, espion]), [],
                         "clé papier écrite dans un fichier")

    def test_un_fichier_ordinaire_est_refuse(self):
        chemin = os.path.join(self.m.racine, "papier-sur-disque")
        with open(chemin, "w") as f:
            f.write(self.m.prive(self.m.papier) + "\n")
        fd = os.open(chemin, os.O_RDONLY)
        try:
            r = self.m.coffre_fds("mise-en-service", "cle-papier", "--cle-papier-fd", str(fd), fds=(fd,), **self.envh)
        finally:
            os.close(fd)
        self.assertCode(r, 2, "fichier ordinaire")
        self.assertIn("fichier ordinaire", r.erreur)
        self.assertFalse(os.path.exists(self.c.secours), "rien d'écrit sur un refus")

    def test_argument_et_absence_de_descripteur_refuses(self):
        self.assertIn("--cle-papier-fd", self.mes("cle-papier", code=2).erreur)
        r = self.mes("cle-papier", self.m.prive(self.m.papier), code=2)
        self.assertNotIn(self.m.prive(self.m.papier), r.erreur, "jamais répétée")
        self.assertIn("1", self.mes("cle-papier", "--cle-papier-fd", "1", code=2).erreur)

    def test_une_cle_papier_fausse_n_ecrit_rien(self):
        self.poser_autorite()
        self.mes("serveur", "bundle")
        prive, _ = generer_cle()
        r = self.cle_papier(code=8, cle=prive)
        self.assertNotIn(prive, r.erreur)
        self.assertFalse(os.path.exists(self.c.secours), "une clé papier qui n'ouvre rien ne devient pas l'autorité")
        self.assertFalse(os.path.exists(self.c.preuve))


# ── le plan de fondation ──────────────────────────────────────────────────────────────────────


class Plan(BancMiseEnService):
    def test_le_plan_recopie_l_hote_a_l_octet_et_donne_au_mac_une_identite_neuve(self):
        d = self.jusqu_au_plan()
        plan = d["plan"]
        self.assertEqual([a["nom"] for a in plan["autorites"]], ["mac-se", "secours"], "l'ordre fait partie de l'ancre")
        self.assertEqual(plan["autorites"][0]["cle"], self.j.cles["mac-se"].ssh)
        neuve = self.m.public(self.c.neuve)
        actuelle = self.m.public(self.ctx().config.cle_infra)
        self.assertNotEqual(neuve, actuelle)
        self.assertEqual(plan["appareils"]["mac-mini"],
                         {"ssh": self.ssh_mac, "age": neuve, "capacites": list(R.CAPACITES_APPROBATION), "actif": True})
        self.assertEqual(plan["appareils"]["portable"],
                         {"ssh": Cle("portable").ssh, "age": actuelle, "capacites": ["lire:infra"], "actif": True})
        self.assertEqual(sorted(plan["appareils"]), ["mac-mini", "portable"], "la clé de l'utilisateur n'entre pas au plan")
        self.assertEqual(stat.S_IMODE(os.stat(self.c.plan).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(self.c.neuve).st_mode), 0o600)
        self.assertEqual(self.m.public(self.ctx().config.cle_infra), actuelle, "le Mac n'a PAS basculé")
        fondation.lire_plan(self.c.plan)  # le juge de `fonder` l'accepte

    def test_une_ligne_non_canonique_fait_refuser_tout_le_plan(self):
        self.poser_autorite()
        self.mes("serveur", "bundle")
        self.cle_papier()
        ligne = hote.ligne_acces("portable", Cle("portable").ssh).replace("restrict,", "restrict,no-pty,")
        self.poser_cles_hote([hote.ligne_acces("mac-mini", self.ssh_mac), ligne])
        r = self.mes("plan", code=2)
        self.assertIn("portable (ligne différente, à l'octet", r.erreur)
        self.assertFalse(os.path.exists(self.c.plan), "rien n'est préparé")

    def test_le_plan_exige_les_etapes_d_avant(self):
        self.assertIn("étape 1", self.mes("plan", code=2).erreur)
        self.poser_autorite()
        self.assertIn("étape 2", self.mes("plan", code=2).erreur)

    def test_le_mac_absent_des_acces_de_l_hote_est_refuse(self):
        self.poser_autorite()
        self.mes("serveur", "bundle")
        self.cle_papier()
        self.poser_cles_hote([hote.ligne_acces("portable", Cle("portable").ssh)])
        self.assertIn("clé ssh de ce Mac", self.mes("plan", code=2).erreur)


# ── admin.json ────────────────────────────────────────────────────────────────────────────────


class Admin(BancMiseEnService):
    def test_admin_pose_les_commandes_mesurees_sans_ecraser(self):
        chemin = os.path.join(self.m.etat, "admin.json")
        d = self.mes("admin")
        self.assertEqual(d["admin"], "pose")
        self.assertEqual(stat.S_IMODE(os.stat(chemin).st_mode), 0o600)
        reglages = lire_reglages_admin(chemin)
        self.assertEqual(reglages["admin_hote"], self.envh["COFFRE_ADMIN_HOTE"])
        self.assertTrue(reglages["admin_publier"].endswith(" docker exec -i coffre coffre-service ecrire-cles "
                                                           "--appareil mac-mini"))
        self.assertTrue(reglages["admin_demandes"].endswith(" python3 -I /boot/config/coffre/enrolement file"))
        self.assertNotIn(" -i ", reglages["admin_hote"] + " ")
        # un réglage DIFFÉRENT posé par l'opérateur : refusé sans --remplacer, gardé en .precedent avec
        reglages["admin_demandes"] = "autre commande"
        with open(chemin, "w") as f:
            json.dump(dict(reglages, format=1), f)
        os.chmod(chemin, 0o600)
        self.assertIn("admin_demandes", self.mes("admin", code=2).erreur)
        d = self.mes("admin", "--remplacer")
        self.assertEqual(d["remplacees"], ["admin_demandes"])
        self.assertIn("autre commande", open(chemin + ".precedent").read())

    def test_sans_ssh_ni_hote_le_prefixe_vient_de_la_configuration(self):
        d = self.mes("admin", COFFRE_ADMIN_HOTE=None)
        self.assertEqual(d["admin"], "pose")
        reglages = lire_reglages_admin(os.path.join(self.m.etat, "admin.json"))
        self.assertEqual(shlex.split(reglages["admin_hote"])[1:], ["-o", "BatchMode=yes", "root@doublure.invalid"])


# ── idempotence : une seconde exécution ne fait rien de plus ──────────────────────────────────


class Idempotence(BancMiseEnService):
    def test_chaque_geste_rejoue_ne_fait_rien_de_plus(self):
        self.assertEqual(self.mes("admin")["admin"], "pose")
        self.assertEqual(self.mes("admin")["admin"], "deja")
        plan = self.jusqu_au_plan()
        self.assertTrue(plan["identite_neuve"]["creee"])
        neuve = open(self.c.neuve).read()
        encore = self.mes("plan")
        self.assertEqual((encore["ecrit"], encore["sha256"], encore["identite_neuve"]["creee"]),
                         (False, plan["sha256"], False))
        self.assertEqual(open(self.c.neuve).read(), neuve, "l'identité neuve n'est jamais retirée")
        self.assertTrue(self.cle_papier()["essai"]["deja"], "même bundle, mêmes épingles : l'essai n'est pas rejoué")
        self.assertEqual(self.mes("serveur", "bundle")["bundle"], "deja")
        self.fonder()
        self.rechiffrer()
        self.assertEqual(self.mes("serveur", "migrer")["migration"], "faite")
        avant = open(self.cles_hote, "rb").read()
        self.assertEqual(self.mes("serveur", "migrer")["migration"], "deja")
        self.assertEqual(open(self.cles_hote, "rb").read(), avant, "migrer rejoué : authorized_keys inchangé")
        self.assertEqual(self.mes("serveur", "enrolement")["enrolement"], "faite")
        avant = open(self.cles_hote, "rb").read()
        self.assertEqual(self.mes("serveur", "enrolement")["enrolement"], "deja")
        self.assertEqual(open(self.cles_hote, "rb").read(), avant, "authorized_keys inchangé au second passage")
        self.assertEqual(self.mes("serveur", "bundle")["bundle"], "fait")
        self.assertEqual(self.mes("serveur", "bundle")["bundle"], "deja")
        self.assertFalse(self.cle_papier()["essai"]["deja"])
        self.assertTrue(self.cle_papier()["essai"]["deja"])
        self.assertEqual(self.mes("bascule")["bascule"], "faite")
        self.assertEqual(self.mes("bascule")["bascule"], "deja")
        d, e = self.etat()
        self.assertEqual([x["etat"] for x in d["etapes"]], ["faite"] * 5, d)
        self.assertIsNone(d["etape_courante"])


# ── le serveur et la bascule ──────────────────────────────────────────────────────────────────


class Serveur(BancMiseEnService):
    def test_a_blanc_rend_un_diff_structure_et_les_acces(self):
        self.jusqu_a_la_fondation()
        d = self.mes("serveur", "a-blanc")
        self.assertTrue(d["migration"])
        self.assertEqual(d["reprises"], 2, d)
        acces = {a["nom"]: a for a in d["acces"]}
        self.assertEqual((acces["mac-mini"]["op"], acces["mac-mini"]["moi"]), ("=", True))
        self.assertEqual(acces["enrolement"]["op"], "+")
        self.assertEqual(open(self.cles_hote).read().count("coffre-"), 2, "à blanc : rien n'est écrit")

    def test_enrolement_rejoue_ne_touche_rien_et_une_autre_ligne_est_refusee(self):
        self.assertEqual(self.mes("serveur", "enrolement")["enrolement"], "faite")
        avant = open(self.cles_hote, "rb").read()
        self.assertEqual(self.mes("serveur", "enrolement")["enrolement"], "deja")
        self.assertEqual(open(self.cles_hote, "rb").read(), avant, "authorized_keys inchangé au second passage")
        # une AUTRE clé d'enrôlement posée sur l'hôte : refus, jamais un remplacement silencieux
        for suffixe in ("", ".pub"):
            os.unlink(self.c.enrolement + suffixe)
        self.assertIn("autre ligne d'enrôlement", self.mes("serveur", "enrolement", code=2).erreur)
        self.assertEqual(open(self.cles_hote, "rb").read(), avant)

    def test_migrer_avant_la_chaine_est_refuse(self):
        self.assertIn("dormant", self.mes("serveur", "migrer", code=2).erreur)


class Bascule(BancMiseEnService):
    def test_bascule_exige_le_temps_r_puis_prouve_avant_et_garde_le_retour(self):
        self.jusqu_a_la_fondation()
        cle_infra = self.ctx().config.cle_infra
        ancienne = self.m.public(cle_infra)
        self.assertIn("temps R de infra", self.mes("bascule", code=2).erreur, "négatif : temps R pas fini")
        self.assertEqual(self.m.public(cle_infra), ancienne)
        self.rechiffrer()
        d = self.mes("bascule")
        self.assertEqual(d["bascule"], "faite")
        self.assertTrue(d["preuve_avant"]["secret_age"])
        self.assertEqual(self.m.public(cle_infra), d["age"])
        self.assertEqual(self.m.public(self.c.ancienne), ancienne)
        self.assertFalse(os.path.exists(self.c.neuve))
        r = self.m.coffre("nord", "k1", **self.envh)
        self.assertCode(r, 0, "le Mac lit l'infra sous sa nouvelle identité")
        self.assertEqual(r.sortie, b"valeur-de-banc-1\n")
        # 15/12 : les versions d'AVANT le rechiffrement ne s'ouvrent que par l'ancienne identité ; le journal et l'historique
        # les relisent, et échouaient (fausse alarme d'intégrité) dès la bascule faite.
        r = self.m.coffre("journal", "--perimetre", "infra", **self.envh)
        self.assertCode(r, 0, "le journal relit les versions d'avant la bascule")
        self.assertNotIn("ALARME", r.erreur)
        os.rename(self.c.ancienne, self.c.ancienne + ".retiree")
        os.remove(self.ctx().config.chemin_etat("journal-infra.age"))
        self.assertCode(self.m.coffre("journal", "--perimetre", "infra", **self.envh), 8, "négatif : sans la clé d'archive")
        os.rename(self.c.ancienne + ".retiree", self.c.ancienne)
        _, e = self.etat()
        self.assertTrue(e[5]["faits"]["identite_du_mac"]["basculee"])
        self.assertTrue(e[5]["faits"]["identite_du_mac"]["retour_possible"])
        d = self.mes("bascule", "--retour")
        self.assertEqual((d["bascule"], d["age"]), ("retour", ancienne))
        self.assertEqual(self.m.public(cle_infra), ancienne)
        self.assertEqual(self.mes("bascule", "--retour")["bascule"], "retour-deja")


if __name__ == "__main__":
    import unittest
    unittest.main()
