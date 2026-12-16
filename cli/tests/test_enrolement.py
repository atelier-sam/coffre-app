"""Enrôlement côté CLI (FORMAT § 11.7, API § 7.4) : `demander-acces` (l'appareil neuf) et `demandes` (l'approbateur).

Ce que ces bancs tiennent :
- rien n'est fabriqué ni déposé tant que le nom, les capacités et l'ancre ne sont pas valides, et tant que les
  autorités du guichet ne donnent pas l'ancre saisie (le guichet est le serveur : il ne prouve rien) ;
- un dépôt refusé ne laisse AUCUNE clé (ni à l'emplacement final, ni dans un dossier temporaire) ;
- la demande déposée porte la clé qu'elle propose ET sa preuve de possession, vérifiable par `ssh-keygen` ;
- l'approbateur juge chaque demande de la file (forme fermée, signature, nom libre, âge) et lui calcule le code de
  comparaison avec SES autorités épinglées ; une file démesurée ou illisible est refusée en bloc.
"""
import base64
import contextlib
import io
import json
import os
import stat
import subprocess

from tests.outillage import BancCoffre  # noqa: I001 — EN PREMIER : pose le chemin de lib/identite (contexte l'importe)

from coffre_cli import ancre as ancre_mod
from coffre_cli import enrolement
from coffre_cli import registre as R
from coffre_cli import signatures
from coffre_cli.codes import CONFLIT, INTEGRITE, USAGE, ErreurCoffre
from tests.jeu_chaine import Jeu
from tests.jeu_monde import adopter, demande_signee, deposer, env_guichet
from tests.test_avance import fichiers_de
from tests.test_chaine_autorites import jeu_a_deux, mac_et_portable


class BancDemander(BancCoffre):
    """L'appareil NEUF : ses clés finales n'existent pas encore ; le guichet présente les autorités du jeu."""

    def setUp(self):
        super().setUp()
        self.j = jeu_a_deux()
        self.guichet = os.path.join(self.m.racine, "guichet")
        self.neuf = os.path.join(self.m.racine, "neuf")
        self.env = dict(env_guichet(self.guichet), COFFRE_SSH_CLE=os.path.join(self.neuf, "ssh", "coffre-agent"),
                        COFFRE_CLE_INFRA=os.path.join(self.neuf, "cle-infra.txt"))
        with open(os.path.join(self.guichet, "autorites.json"), "wb") as f:
            f.write(self.j.autorites.octets)
        self.ancre = ancre_mod.ancre(self.j.autorites.octets)
        self.ctx = self.m.contexte(**self.env)

    def demander(self, nom="agent-neuf", ancre=None, capacites=("lire:infra",)):
        sortie = io.StringIO()
        with contextlib.redirect_stdout(sortie):
            code = enrolement.demander_acces(self.ctx, nom, ancre or self.ancre, list(capacites))
        return code, sortie.getvalue()

    def refuse(self, code, fragment, **kw):
        with self.assertRaises(ErreurCoffre) as c:
            self.demander(**kw)
        self.assertEqual(c.exception.code, code, c.exception.message)
        self.assertIn(fragment, c.exception.message)
        return c.exception

    def depots(self):
        try:
            with open(os.path.join(self.guichet, "depots.jsonl"), "rb") as f:
                return [json.loads(l) for l in f.read().splitlines()]
        except FileNotFoundError:
            return []

    def assertAucuneCle(self):
        for chemin in (self.ctx.config.ssh_cle, self.ctx.config.ssh_cle + ".pub", self.ctx.config.cle_infra):
            self.assertFalse(os.path.exists(chemin), "clé orpheline laissée : %s" % os.path.basename(chemin))
        restes = [n for n in os.listdir(self.ctx.config.etat) if n.startswith("demande-") and n != "demande-acces.json"]
        self.assertEqual(restes, [], "dossier temporaire de clés laissé dans l'état")


class TestDemanderAcces(BancDemander):
    def test_nominal_depose_une_demande_signee_par_la_cle_proposee(self):
        code, sortie = self.demander()
        self.assertEqual(code, 0)
        [ligne] = self.depots()
        octets = base64.b64decode(ligne["demande_b64"])
        d = R.analyser_demande(octets)
        self.assertEqual((d.nom, d.capacites), ("agent-neuf", ("lire:infra",)))
        # la preuve de possession : signée par la clé ssh que la demande PROPOSE, espace coffre-demande
        signatures.verifier(octets, ligne["signature"].encode("ascii"), d.ssh, "coffre-demande", nom=d.nom)
        with open(self.ctx.config.ssh_cle + ".pub") as f:
            self.assertEqual(" ".join(f.read().split()[:2]), d.ssh, "la clé proposée est celle posée sur l'appareil")
        self.assertEqual(self.m.public(self.ctx.config.cle_infra), d.age, "le destinataire age proposé est le sien")
        for chemin in (self.ctx.config.ssh_cle, self.ctx.config.cle_infra):
            self.assertEqual(stat.S_IMODE(os.stat(chemin).st_mode), 0o600, "clé privée lisible par d'autres")
        with open(self.ctx.config.chemin_etat("demande-acces.json")) as f:
            trace = json.load(f)
        attendu = ancre_mod.code(d.ssh, d.age, d.nonce, self.j.autorites.octets)
        self.assertEqual(trace["code"], attendu)
        self.assertIn(ancre_mod.grouper(attendu), sortie, "le code de comparaison est affiché")
        self.assertNotIn("PRIVATE", sortie)
        self.assertNotIn("AGE-SECRET-KEY", sortie)
        self.assertNotIn("AGE-SECRET-KEY", json.dumps(trace), "une clé privée dans la trace de la demande")

    def test_ancre_qui_ne_correspond_pas_rien_n_est_depose(self):
        autre = Jeu()
        autre.avancer("ajout", mac_et_portable(), nouvelles_autorites=autre.autorites_par_defaut(("mac-se-2",)))
        self.refuse(INTEGRITE, "ne correspondent pas à l'ancre", ancre=ancre_mod.ancre(autre.autorites.octets))
        self.assertEqual(self.depots(), [])
        self.assertAucuneCle()

    def test_un_second_enrolement_concurrent_est_refuse_sans_rien_toucher(self):
        """R14 : deux enrôlements simultanés passaient tous deux « existe déjà » puis se renommaient l'un sur l'autre (clé
        ssh de l'un, clé age de l'autre). Un verrou local exclusif : le second est refusé AVANT le guichet et les clés.
        Contrôle positif : une fois le verrou rendu, la même demande passe."""
        import fcntl
        os.makedirs(self.ctx.config.etat, exist_ok=True)
        fd = os.open(self.ctx.config.chemin_etat(enrolement.FICHIER_VERROU), os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)  # « le premier enrôlement » tient le verrou
            self.refuse(CONFLIT, "un autre enrôlement")
            self.assertEqual(self.depots(), [], "le guichet n'a rien reçu")
            self.assertAucuneCle()
        finally:
            os.close(fd)  # le verrou tombe avec le descripteur
        code, _ = self.demander()
        self.assertEqual(code, 0, "contrôle positif : le verrou rendu, l'enrôlement passe")
        self.assertEqual(len(self.depots()), 1)

    def test_depot_refuse_ne_laisse_aucune_cle(self):
        open(os.path.join(self.guichet, "refus"), "w").close()
        e = self.refuse(USAGE, "le guichet a refusé la demande")
        self.assertIn("dépôt refusé (banc)", e.message, "le motif du guichet est rapporté")
        self.assertAucuneCle()

    def test_identite_existante_jamais_ecrasee(self):
        os.makedirs(os.path.dirname(self.ctx.config.ssh_cle))
        with open(self.ctx.config.ssh_cle, "w") as f:
            f.write("ancienne\n")
        self.refuse(USAGE, "existe déjà")
        with open(self.ctx.config.ssh_cle) as f:
            self.assertEqual(f.read(), "ancienne\n")
        self.assertEqual(self.depots(), [])

    def test_tout_est_valide_avant_le_guichet(self):
        # Un guichet qui laisse une TRACE s'il est appelé : la preuve que la validation a refusé AVANT lui.
        trace = os.path.join(self.m.racine, "guichet-appele")
        # `sh -c` ignore le verbe que la CLI ajoute (`autorites`) : un `touch` nu le créait dans le dossier COURANT.
        self.ctx = self.m.contexte(**dict(self.env, COFFRE_ENROLEMENT="/bin/sh -c 'touch %s' guichet" % trace))
        cas = [({"nom": "X"}, "nom d'appareil"), ({"nom": "admin"}, "nom d'appareil"),
               ({"capacites": ("voler",)}, "--capacites"), ({"capacites": ("journal", "journal")}, "--capacites"),
               ({"capacites": ()}, "--capacites"), ({"ancre": "COURTE"}, "--ancre")]
        for kw, fragment in cas:
            with self.subTest(kw=kw):
                self.refuse(USAGE, fragment, **kw)
                self.assertFalse(os.path.exists(trace), "le guichet a été appelé avant la validation")
        with self.assertRaises(ErreurCoffre):  # contrôle positif : une demande valide APPELLE bien ce guichet
            self.demander()
        self.assertTrue(os.path.exists(trace), "la trace ne prouve rien si un appel valide ne la laisse pas")
        self.assertEqual(self.depots(), [])
        self.assertAucuneCle()

    def test_sans_guichet_configure(self):
        self.ctx = self.m.contexte(COFFRE_SSH_CLE=self.env["COFFRE_SSH_CLE"], COFFRE_CLE_INFRA=self.env["COFFRE_CLE_INFRA"])
        self.refuse(USAGE, "COFFRE_ENROLEMENT non configuré")
        self.assertAucuneCle()

    def test_commande_sans_ancre_refusee_avant_tout(self):
        r = self.m.coffre("demander-acces", "agent-neuf", **self.env)
        self.assertCode(r, USAGE)
        self.assertIn("sans elle, rien n'est déposé", r.erreur)
        self.assertEqual(self.depots(), [])

    def test_appareil_non_adopte_ne_lit_pas_la_file(self):
        """Ce monde n'a pas adopté de chaîne (épingles de format 1) : il ne juge aucune demande."""
        with self.assertRaises(ErreurCoffre) as c:
            enrolement.lire_demandes(self.ctx)
        self.assertEqual(c.exception.code, USAGE)
        self.assertIn("aucune chaîne adoptée", c.exception.message)


class BancFile(BancCoffre):
    """L'APPROBATEUR : un appareil qui a adopté la chaîne du jeu (mac-mini, portable) et lit la file."""

    def setUp(self):
        super().setUp()
        self.j = jeu_a_deux()
        self.m.commit_serveur(fichiers_de(self.j), "coffre/v1 cles banc")
        self.guichet = os.path.join(self.m.racine, "guichet")
        self.env = env_guichet(self.guichet)
        self.ctx = adopter(self.m, self.j, **self.env)

    def file(self, *lignes, depuis=None):
        deposer(self.guichet, *lignes)
        if depuis is not None:
            with open(os.path.join(self.guichet, "depuis"), "w") as f:
                f.write(str(depuis))
        return enrolement.lire_demandes(self.ctx)


class TestFileDesDemandes(BancFile):
    def test_demande_valide_et_son_code_par_les_autorites_epinglees(self):
        [x] = self.file(demande_signee("agent-neuf"))
        self.assertTrue(x.valide, x.motif)
        d = x.demande
        self.assertEqual(x.code, ancre_mod.code(d.ssh, d.age, d.nonce, self.j.autorites.octets))

    def test_signature_d_une_autre_cle_rend_la_demande_invalide(self):
        [x] = self.file(demande_signee("agent-neuf", signe_par="intrus"))
        self.assertFalse(x.valide)
        self.assertIsNone(x.code, "une demande invalide n'a pas de code à comparer")

    def test_nom_deja_inscrit(self):
        [x] = self.file(demande_signee("portable"))
        self.assertEqual(x.motif, "ce nom est déjà inscrit au registre")

    def test_identite_age_deja_portee_rend_la_demande_invalide(self):
        """R5 : une identité age = un appareil. Une demande qui propose celle d'une fiche du registre est jugée invalide
        (jamais approuvable) ; la demande voisine, avec une identité neuve, reste valide (contrôle positif)."""
        pris = self.j.registre.appareils["portable"].age
        [x, y] = self.file(demande_signee("agent-neuf", age=pris), demande_signee("agent-deux"))
        self.assertFalse(x.valide)
        self.assertEqual(x.motif, enrolement.MOTIF_AGE_PRIS % "portable")
        self.assertIsNone(x.code, "une demande invalide n'a pas de code à comparer")
        self.assertTrue(y.valide, y.motif)

    def test_expiration_a_15_minutes(self):
        [x] = self.file(demande_signee("agent-neuf"), depuis=900)
        self.assertTrue(x.valide, "15 minutes pile : encore valide")
        with open(os.path.join(self.guichet, "depuis"), "w") as f:
            f.write("901")
        [x] = enrolement.lire_demandes(self.ctx)
        self.assertEqual(x.motif, "demande expirée (plus de 15 minutes)")

    def test_file_demesuree_refusee_en_bloc(self):
        lignes = [demande_signee("agent-%d" % i, nonce="%032x" % (i + 1)) for i in range(enrolement.MAX_DEMANDES + 1)]
        with self.assertRaises(ErreurCoffre) as c:
            self.file(*lignes)
        self.assertEqual(c.exception.code, INTEGRITE)

    def test_file_illisible_refusee(self):
        with open(os.path.join(self.guichet, "depots.jsonl"), "w") as f:
            f.write('{"demande_b64":"pas du base64 !","signature":"x"}\n')
        [x] = enrolement.lire_demandes(self.ctx)
        self.assertFalse(x.valide, "une demande illisible est invalide, jamais approuvable")

    def test_choisir_par_prefixe_ou_par_nom(self):
        liste = self.file(demande_signee("agent-un", nonce="%032x" % 1), demande_signee("agent-deux", nonce="%032x" % 2))
        un = [x for x in liste if x.demande.nom == "agent-un"][0]
        self.assertIs(enrolement.choisir(liste, un.id[:8]), un)
        self.assertIs(enrolement.choisir(liste, "agent-un"), un)
        for reference in ("agent-trois", ""):
            with self.subTest(reference=reference), self.assertRaises(ErreurCoffre) as c:
                enrolement.choisir(liste, reference)
            self.assertEqual(c.exception.code, USAGE)

    def test_sortie_texte_et_json(self):
        deposer(self.guichet, demande_signee("agent-neuf"), demande_signee("agent-faux", signe_par="intrus"))
        for en_json in (False, True):
            sortie = io.StringIO()
            with contextlib.redirect_stdout(sortie):
                self.assertEqual(enrolement.demandes(self.ctx, en_json), 0)
            if en_json:
                d = json.loads(sortie.getvalue())["demandes"]
                self.assertEqual({x["nom"] for x in d if x["valide"]}, {"agent-neuf"})
                self.assertEqual(set(d[0]), {"id", "depuis_s", "origine", "valide", "motif", "nom",
                                             "capacites_demandees", "code"})
            else:
                self.assertIn("INVALIDE", sortie.getvalue())
                self.assertIn("agent-neuf", sortie.getvalue())


# ── de bout en bout : le VRAI guichet de l'hôte (deploy/enrolement), joué par l'interpréteur au plancher ──────────

GUICHET_HOTE = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                            "deploy", "enrolement")


class TestGuichetReel(BancCoffre):
    """L'appareil neuf dépose par le guichet de l'hôte, l'approbateur lit la file de l'hôte : les deux moitiés de la
    CLI et le guichet, sans doublure entre eux. Le dépôt nu porte la chaîne du jeu sur `main`, comme le serveur."""

    def setUp(self):
        super().setUp()
        self.j = jeu_a_deux()
        self.m.commit_serveur(fichiers_de(self.j), "coffre/v1 cles banc")
        self.hote = os.path.join(self.m.racine, "hote")
        travail = os.path.join(self.m.racine, "hote-travail")
        os.makedirs(os.path.join(travail, "cles"))
        with open(os.path.join(travail, "cles", "autorites.json"), "wb") as f:
            f.write(self.j.autorites.octets)
        git = ["git", "-c", "user.name=banc", "-c", "user.email=banc@exemple.invalid", "-c", "init.defaultBranch=main"]
        subprocess.run(git + ["init", "-q", "--bare", os.path.join(self.hote, "depot.git")], check=True)
        subprocess.run(git + ["init", "-q", travail], check=True)
        subprocess.run(git + ["-C", travail, "add", "cles"], check=True)
        subprocess.run(git + ["-C", travail, "commit", "-q", "-m", "chaine"], check=True)
        subprocess.run(git + ["-C", travail, "push", "-q", os.path.join(self.hote, "depot.git"), "HEAD:main"], check=True)
        # La commande forcée de l'hôte : le verbe ajouté par la CLI devient SSH_ORIGINAL_COMMAND, comme sshd le fait.
        lanceur = ("/bin/sh -c 'SSH_ORIGINAL_COMMAND=\"$1\" COFFRE_ENROLEMENT_RACINE=%s COFFRE_ENROLEMENT_NOTIFIER=%s "
                   "exec /usr/bin/python3 -I %s guichet' guichet" % (self.hote, "/usr/bin/true", GUICHET_HOTE))
        file_ = "/usr/bin/env COFFRE_ENROLEMENT_RACINE=%s /usr/bin/python3 -I %s file" % (self.hote, GUICHET_HOTE)
        self.approbateur = adopter(self.m, self.j, COFFRE_ADMIN_DEMANDES=file_)
        neuf = os.path.join(self.m.racine, "neuf")
        self.neuf = self.m.contexte(COFFRE_ENROLEMENT=lanceur, COFFRE_SSH_CLE=os.path.join(neuf, "ssh", "coffre-agent"),
                                    COFFRE_CLE_INFRA=os.path.join(neuf, "cle-infra.txt"))
        self.ancre = ancre_mod.ancre(self.j.autorites.octets)

    def demander(self, nom="agent-neuf"):
        with contextlib.redirect_stdout(io.StringIO()):
            return enrolement.demander_acces(self.neuf, nom, self.ancre, ["lire:infra"])

    def test_depot_par_le_guichet_lu_valide_par_l_approbateur_avec_le_meme_code(self):
        self.assertEqual(self.demander(), 0)
        with open(self.neuf.config.chemin_etat("demande-acces.json")) as f:
            code_du_demandeur = json.load(f)["code"]
        [x] = enrolement.lire_demandes(self.approbateur)
        self.assertTrue(x.valide, x.motif)
        self.assertEqual((x.demande.nom, x.code), ("agent-neuf", code_du_demandeur),
                         "les deux écrans affichent le même code : c'est ce que l'utilisateur compare")

    def test_refus_du_guichet_rapporte_et_aucune_cle_laissee(self):
        self.assertEqual(self.demander(), 0)
        for chemin in (self.neuf.config.ssh_cle, self.neuf.config.ssh_cle + ".pub", self.neuf.config.cle_infra):
            os.unlink(chemin)  # un second appareil, même nom : ses clés n'existent pas encore
        with self.assertRaises(ErreurCoffre) as c:
            self.demander()
        self.assertEqual(c.exception.code, USAGE, c.exception.message)
        self.assertIn("code 77", c.exception.message)
        self.assertIn("déjà en attente", c.exception.message, "le motif de l'hôte est rapporté")
        self.assertFalse(os.path.exists(self.neuf.config.ssh_cle), "un dépôt refusé ne laisse aucune clé")
        self.assertEqual(len(enrolement.lire_demandes(self.approbateur)), 1)
