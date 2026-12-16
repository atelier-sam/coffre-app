"""Le VRAI `cli/coffre-mcp` contre la VRAIE CLI d'un monde jetable (doublure, ou service réel avec COFFRE_BANCS_SERVICE_REEL=1).

Ce que les bancs d'unité ne peuvent pas prouver : que l'enchaînement serveur → lanceur épinglé → CLI → transport → service
tient ses promesses de bout en bout —
- les outils annoncés suivent le REGISTRE VÉRIFIÉ après adoption (`appareils moi`), le lancement avant, et `--capacites` ne
  fait que restreindre ;
- une révocation devient visible au `tools/list` suivant (le portier refuse le fetch) ;
- une valeur écrite voyage par l'entrée standard : un espion posé devant la CLI journalise chaque argv, et la valeur n'y est
  jamais ; elle n'est sur le disque du monde nulle part en clair, ni sur le stderr du serveur ;
- `coffre_autoriser` prépare, il n'approuve rien : le registre ne bouge pas.
"""
import json
import os
import queue
import subprocess
import threading
import time

from tests.outillage import CLI, MODE_REEL, BancCoffre, sauter_en_mode_reel, seulement_en_mode_reel  # noqa: I001 — EN PREMIER : pose les chemins (lib/identite)

from coffre_cli import ancre as ancre_mod
from tests.jeu_chaine import CAPS_MAC, Cle
from tests.jeu_monde import adopter, demande_signee, deposer, env_guichet, jeu_du_monde
from tests.mcp_outillage import RACINE_CLI, erreurs_schema

LANCEUR = os.path.join(RACINE_CLI, "coffre-mcp")
SENTINELLE = "SENTINELLE-b7e1-VALEUR-DE-BANC"
OUTILS_INFRA = ["coffre_etat", "coffre_services", "coffre_champs", "coffre_lire", "coffre_2fa"]
OUTILS_PERSO = ["coffre_perso_chercher", "coffre_perso_lire", "coffre_perso_ecrire"]
CAPACITES_SERVICE = ("journal", "lire:infra", "ecrire:infra", "autoriser")
MOTIF = "rotation de la clé de banc demandée par le propriétaire"
AUTEUR = "banc/halo-web"  # clientInfo.name « banc » + le dossier du serveur (BancMCP.projet)
SIGNATURE = " --auteur %s --motif %s" % (AUTEUR, MOTIF)  # la fin de l'argv d'une écriture, telle que l'espion la journalise


class Session:
    """Un serveur MCP vivant, piloté message par message (le banc intervient ENTRE deux messages : révoquer, écrire…)."""

    def __init__(self, banc, options=(), cwd=None, intermediaire=None, client="banc", **env):
        """`cwd` : le dossier du serveur (le PROJET de l'agent, dont le nom fait la seconde moitié de l'auteur signé) ;
        `client` : le `clientInfo.name` du handshake (la première moitié) ; `intermediaire` : un exécutable nommé `claude`
        qui lance le serveur comme son ENFANT (claude -> coffre-mcp -> CLI, la chaîne réelle d'un agent) au lieu que le banc
        le lance lui-même."""
        self.banc = banc
        self.client = client
        self.messages = queue.Queue()
        self.notifications = []
        self.stderr = []
        argv = [LANCEUR, "--coffre", banc.espion] + list(options)
        if intermediaire:
            # `"$@"; exit $?` : deux commandes, donc le shell NE se remplace PAS par le serveur et en reste le parent.
            argv = [intermediaire, "-c", '"$@"; exit $?', "claude-faux"] + argv
        self.p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  env=banc.m.env(**env), cwd=cwd)
        self._fils = [threading.Thread(target=self._lire_sortie, daemon=True),
                      threading.Thread(target=self._lire_erreur, daemon=True)]
        for f in self._fils:
            f.start()
        self._id = 0
        self.sortie_brute = []

    def _lire_sortie(self):
        for ligne in self.p.stdout:
            self.sortie_brute.append(ligne)
            self.messages.put(json.loads(ligne.decode("ascii")))
        self.messages.put(None)

    def _lire_erreur(self):
        for ligne in self.p.stderr:
            self.stderr.append(ligne.decode("utf-8", "replace"))

    def envoyer(self, message):
        self.p.stdin.write(json.dumps(message).encode() + b"\n")
        self.p.stdin.flush()

    def requete(self, methode, params=None, delai=300):
        self._id += 1
        message = {"jsonrpc": "2.0", "id": self._id, "method": methode}
        if params is not None:
            message["params"] = params
        self.envoyer(message)
        fin = time.monotonic() + delai
        while True:
            m = self.messages.get(timeout=max(0.1, fin - time.monotonic()))
            if m is None:
                raise AssertionError("le serveur a fermé stdout sans répondre à %s : %s" % (methode, "".join(self.stderr)[-500:]))
            if "id" not in m:
                self.notifications.append(m)
                continue
            assert m["id"] == self._id, m
            return m

    def initialiser(self):
        r = self.requete("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                        "clientInfo": {"name": self.client, "version": "0"}})
        self.envoyer({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return r["result"]

    def outils(self):
        return [t["name"] for t in self.requete("tools/list")["result"]["tools"]]

    def appeler(self, nom, **arguments):
        return self.requete("tools/call", {"name": nom, "arguments": arguments})["result"]

    def fermer(self):
        if self.p.poll() is None:
            try:
                self.p.stdin.close()
            except OSError:
                pass
            try:
                self.p.wait(timeout=60)
            except subprocess.TimeoutExpired:
                self.p.kill()
                self.p.wait()
        for f in self._fils:
            f.join(5)
        for flux in (self.p.stdout, self.p.stderr):
            flux.close()
        return self.p.returncode


class BancMCP(BancCoffre):
    def setUp(self):
        super().setUp()
        self.sessions = []
        self.projet = os.path.join(self.m.racine, "projets", "halo-web")
        os.makedirs(self.projet)
        self.journal_coffre = os.path.join(self.m.racine, "argv-coffre.log")
        self.espion = os.path.join(self.m.bin, "coffre-espion")
        with open(self.espion, "w") as f:  # journalise l'argv de chaque appel de la CLI puis l'exécute (stdin transmise)
            f.write("#!/bin/sh\n{ printf 'coffre'; for a in \"$@\"; do printf ' %%s' \"$a\"; done; printf '\\n'; } >> '%s'\n"
                    "exec '%s' \"$@\"\n" % (self.journal_coffre, CLI))
        os.chmod(self.espion, 0o755)
        if MODE_REEL:  # la fiche de l'appareil AU SERVICE (le portier la lit) : de quoi lire, écrire et journaliser
            self.m.poser_appareils_v2(CAPACITES_SERVICE)

    def tearDown(self):
        for s in self.sessions:
            s.fermer()
        super().tearDown()

    def session(self, *options, **env):
        env.setdefault("COFFRE_INTERVALLE_FETCH", "0.001")  # un tools/list relit pour de bon (sinon : au plus un fetch / 30 s)
        env.setdefault("cwd", self.projet)  # le projet de l'agent : l'auteur signé est `banc/halo-web`
        s = Session(self, options, **env)
        self.sessions.append(s)
        s.initialiser()
        return s

    def argv_coffre(self):
        try:
            with open(self.journal_coffre, encoding="utf-8") as f:
                return f.read().splitlines()
        except FileNotFoundError:
            return []

    def hors_etat(self):
        """Les argv de la CLI qui ne sont pas la relecture des capacités."""
        return [l for l in self.argv_coffre() if not l.startswith("coffre appareils moi")]

    def evenement(self, perimetre, **cle):
        """L'UN événement du journal du coffre (`coffre journal`, la CLI de Coffre.app : l'historique des modifications, pas le
        journal du service) dont les champs valent `cle` — l'auteur, le motif et le lieu SCELLÉS dans la version écrite."""
        r = self.m.coffre("journal", "--perimetre", perimetre, COFFRE_INTERVALLE_FETCH="0.001")
        self.assertEqual(r.code, 0, r.erreur)
        trouves = [e for e in json.loads(r.sortie) if all(e.get(k) == v for k, v in cle.items())]
        self.assertEqual(len(trouves), 1, "un événement attendu pour %r, trouvé %r" % (cle, trouves))
        return trouves[0]

    def poser_cle_ssh(self, nom):
        with open(os.path.join(self.m.racine, "ssh", "cle-de-banc.pub"), "w") as f:
            f.write(Cle(nom).ssh + " banc\n")

    def adopter_chaine(self, nom="mac-mini", **env):
        """La chaîne du jeu (mac-mini : CAPS_MAC, portable : journal + lire:infra), adoptée ; l'appareil du banc EST `nom`."""
        j = jeu_du_monde(self.m)
        adopter(self.m, j, **env)
        self.poser_cle_ssh(nom)
        return j


class TestCapacitesDeBoutEnBout(BancMCP):
    def test_avant_adoption_le_lancement_dit_et_le_defaut_est_lire_infra(self):
        s = self.session()
        self.assertEqual(s.outils(), OUTILS_INFRA)
        etat = s.appeler("coffre_etat")["structuredContent"]
        self.assertEqual((etat["source"], etat["actif"], etat["appareil"]), ("lancement", True, None))
        s2 = self.session("--capacites", "journal,ecrire:infra")
        self.assertEqual(s2.outils(), ["coffre_etat", "coffre_ecrire", "coffre_2fa_ecrire", "coffre_generer", "coffre_journal"])
        s3 = self.session("--capacites", "")
        self.assertEqual(s3.outils(), ["coffre_etat"])

    def test_apres_adoption_le_registre_verifie_commande_et_l_option_restreint(self):
        self.adopter_chaine("portable")
        s = self.session()
        self.assertEqual(s.outils(), OUTILS_INFRA + ["coffre_journal"], "portable : journal + lire:infra")
        etat = s.appeler("coffre_etat")["structuredContent"]
        self.assertEqual((etat["appareil"], etat["source"], etat["capacites"]), ("portable", "registre vérifié", ["journal", "lire:infra"]))
        # --capacites tente d'ÉLARGIR : sans effet. Il restreint : effet.
        self.assertEqual(self.session("--capacites", "lire:infra,ecrire:infra,autoriser").outils(), OUTILS_INFRA)
        self.assertEqual(self.session("--capacites", "journal").outils(), ["coffre_etat", "coffre_journal"])

    def test_mac_mini_a_toutes_les_fiches_perso_compris(self):
        self.adopter_chaine("mac-mini")
        s = self.session()
        self.assertEqual(s.outils(), ["coffre_etat", "coffre_services", "coffre_champs", "coffre_lire", "coffre_ecrire",
                                      "coffre_2fa", "coffre_2fa_ecrire", "coffre_generer"]
                         + OUTILS_PERSO + ["coffre_journal", "coffre_demandes", "coffre_autoriser"])
        etat = s.appeler("coffre_etat")["structuredContent"]
        self.assertEqual(etat["sans_outil"], [], "mac-mini n'a pas ecrire:serveur : rien à dire")
        self.assertEqual(erreurs_schema(_sortie("coffre_etat"), etat), [])

    def test_portable_n_a_aucun_outil_perso_et_n_en_obtient_pas(self):
        self.adopter_chaine("portable")  # journal + lire:infra
        s = self.session()
        self.assertEqual([n for n in s.outils() if n in OUTILS_PERSO], [])
        for nom, args in (("coffre_perso_chercher", {"requete": "exemple"}), ("coffre_perso_lire", {"id": "0" * 32}),
                          ("coffre_perso_ecrire", {"url": "https://exemple.fr", "valeur": SENTINELLE, "motif": MOTIF})):
            r = s.appeler(nom, **args)
            self.assertTrue(r["isError"], nom)
            self.assertIn("capacité", r["content"][0]["text"])
        self.assertEqual(self.hors_etat(), [], "refusé sans rien lancer")

    def test_appareil_inconnu_du_registre_ou_sans_cle_publique_ne_garde_que_l_etat(self):
        self.adopter_chaine("inconnu-du-registre")
        s = self.session()
        self.assertEqual(s.outils(), ["coffre_etat"])
        etat = s.appeler("coffre_etat")["structuredContent"]
        self.assertEqual((etat["actif"], etat["capacites"], etat["source"]), (False, [], "registre vérifié"))
        self.assertIn("registre", etat["motif"])
        r = s.appeler("coffre_lire", service="nord", champ="x")
        self.assertTrue(r["isError"])
        self.assertEqual(self.hors_etat(), [], "refusé sans lancer la lecture")
        os.unlink(os.path.join(self.m.racine, "ssh", "cle-de-banc.pub"))
        s2 = self.session()
        self.assertEqual(s2.outils(), ["coffre_etat"])
        self.assertIn("publique", s2.appeler("coffre_etat")["structuredContent"]["motif"])

    def test_revocation_visible_au_tools_list_suivant(self):
        self.adopter_chaine("portable")
        s = self.session()
        self.assertEqual(s.outils(), OUTILS_INFRA + ["coffre_journal"])
        self.m.ecrire_cales(())  # l'hôte révoque : le portier refuse désormais la lecture de cet appareil
        self.assertEqual(s.outils(), ["coffre_etat"], "le fetch refusé retire tout")
        etat = s.appeler("coffre_etat")["structuredContent"]
        self.assertEqual((etat["appareil"], etat["actif"], etat["capacites"]), ("portable", False, []))
        self.assertIn("portier", etat["motif"])
        r = s.appeler("coffre_lire", service="nord", champ="x")
        self.assertTrue(r["isError"])
        self.assertIn("capacité", r["content"][0]["text"])
        self.m.ecrire_cales()  # réactivé : les outils reviennent (la révocation n'est pas collante côté serveur MCP)
        self.assertEqual(s.outils(), OUTILS_INFRA + ["coffre_journal"])

    @sauter_en_mode_reel("le refus d'authentification ssh est joué par scénario du faux ssh")
    def test_un_refus_ssh_avant_le_portier_ferme_le_catalogue(self):
        """R9 : l'hôte a déjà retiré la clé de l'appareil révoqué, sshd le renvoie AVANT le portier. Sans cela le MCP gardait
        les capacités épinglées et servait le clone local indéfiniment. Contrôle : un hôte injoignable ne ferme rien."""
        self.adopter_chaine("portable")
        s = self.session()
        self.assertEqual(s.outils(), OUTILS_INFRA + ["coffre_journal"])
        self.m.scenario(**{"upload-pack": ["injoignable"]})
        self.assertEqual(s.outils(), OUTILS_INFRA + ["coffre_journal"], "un hôte injoignable n'est pas une révocation")
        # L'hôte a RETIRÉ la clé : le refus se répète à chaque contact (`defaut_`), pas une fois. Une file d'une étape ne le
        # simulait qu'au premier rafraîchissement ; le second (celui de `coffre_etat`) était alors un contact RÉUSSI, qui lève le
        # refus mémorisé (R9b) : ce que ce test prenait pour une réouverture à tort.
        self.m.scenario(**{"defaut_upload-pack": "auth_refusee"})
        self.assertEqual(s.outils(), ["coffre_etat"], "un refus d'authentification ssh retire tout")
        etat = s.appeler("coffre_etat")["structuredContent"]
        self.assertEqual((etat["appareil"], etat["actif"], etat["capacites"]), ("portable", False, []))
        self.assertIn("ssh", etat["motif"])
        self.m.scenario()
        self.assertEqual(s.outils(), OUTILS_INFRA + ["coffre_journal"], "un fetch réussi rouvre (non collant)")

    def test_un_changement_vu_pendant_un_appel_est_notifie(self):
        self.adopter_chaine("portable")
        s = self.session()
        s.outils()
        self.m.ecrire_cales(())
        etat = s.appeler("coffre_etat")  # coffre_etat relit toujours
        self.assertFalse(etat["isError"])
        deadline = time.monotonic() + 30
        while not s.notifications and time.monotonic() < deadline:
            try:
                m = s.messages.get(timeout=1)
            except queue.Empty:
                continue
            if m is not None and "id" not in m:
                s.notifications.append(m)
        self.assertEqual([n["method"] for n in s.notifications], ["notifications/tools/list_changed"])


class TestOutilsDeBoutEnBout(BancMCP):
    def test_lecture_valeur_une_seule_fois_et_nulle_part_ailleurs(self):
        self.m.poser_secrets({("nord", "postgres_password"): SENTINELLE, ("nord", "autre"): "x", ("agent", "jeton"): "y"})
        s = self.session()
        self.assertEqual(s.appeler("coffre_services")["structuredContent"], {"services": ["agent", "nord"]})
        self.assertEqual(s.appeler("coffre_champs", service="NORD")["structuredContent"],
                         {"service": "nord", "champs": ["autre", "postgres_password"]})
        r = s.appeler("coffre_lire", service="nord", champ="postgres_password")
        self.assertFalse(r["isError"])
        self.assertEqual(r["content"][0]["text"], SENTINELLE)
        self.assertEqual(b"".join(s.sortie_brute).count(SENTINELLE.encode()), 1, "la valeur est dans UN message, une fois")
        self.assertNotIn(SENTINELLE, "".join(s.stderr), "ni sur le stderr du serveur")
        self.assertNotIn(SENTINELLE, "\n".join(self.argv_coffre()), "ni dans un argv de la CLI")
        self.assertFalse(os.path.exists(self.m.presse_papier), "aucune copie dans le presse-papier")
        r = s.appeler("coffre_lire", service="nord", champ="inexistant")
        self.assertTrue(r["isError"])
        self.assertIn("absent", r["content"][0]["text"])
        r = s.appeler("coffre_champs", service="service-inexistant")
        self.assertTrue(r["isError"])

    def test_formes_de_valeur_a_l_octet_comme_la_cli(self):
        cas = {("octet", "multi"): ("a\nb", "a\nb"), ("octet", "fin_ligne"): ("s3cret\n", "s3cret"),
               ("octet", "unicode"): ("é🔑 ", "é🔑 "), ("octet", "env"): ("A=1\nB='x y'\n# c\n", "A=1\nB='x y'\n# c"),
               ("octet", "vide"): ("", "")}
        self.m.poser_secrets({k: v for k, (v, _) in cas.items()})
        s = self.session()
        for (service, champ), (_, attendu) in cas.items():
            with self.subTest(champ=champ):
                self.assertEqual(s.appeler("coffre_lire", service=service, champ=champ)["content"][0]["text"], attendu)

    def test_ecriture_par_stdin_jamais_en_argv_puis_refus_d_ecraser(self):
        s = self.session("--capacites", "lire:infra,ecrire:infra")
        valeur = SENTINELLE + "\né🔑 multi-ligne"
        r = s.appeler("coffre_ecrire", service="nord", champ="jeton", valeur=valeur, motif=MOTIF)
        self.assertFalse(r["isError"], r["content"][0]["text"])
        self.assertEqual(self.m.coffre("nord", "jeton").sortie.decode(), valeur + "\n", "écrit tel quel (relu par la CLI)")
        # R2 : `coffre_ecrire` passe TOUJOURS `--magasin infra` (son seul magasin), avant la commande.
        ecritures = [l for l in self.argv_coffre() if l.startswith("coffre --magasin infra add")]
        self.assertEqual(ecritures, ["coffre --magasin infra add nord jeton --from-stdin" + SIGNATURE])
        self.assertEqual([l for l in self.argv_coffre() if l.startswith("coffre add")], [], "jamais sans le périmètre")
        self.assertNotIn(SENTINELLE, "\n".join(self.argv_coffre()), "la valeur n'est JAMAIS dans l'argv")
        self.assertNotIn(SENTINELLE, json.dumps(r) + "".join(s.stderr), "ni rendue à l'écriture, ni sur stderr")
        r = s.appeler("coffre_ecrire", service="nord", champ="jeton", valeur="autre-valeur", motif=MOTIF)
        self.assertTrue(r["isError"])
        self.assertIn("ecraser=true", r["content"][0]["text"])
        self.assertEqual(self.m.coffre("nord", "jeton").sortie.decode(), valeur + "\n", "refus : l'ancienne valeur est intacte")
        r = s.appeler("coffre_ecrire", service="nord", champ="jeton", valeur="nouvelle", ecraser=True, motif=MOTIF)
        self.assertFalse(r["isError"], r["content"][0]["text"])
        self.assertEqual(self.m.coffre("nord", "jeton").sortie.decode(), "nouvelle\n")
        self.assertIn("coffre --magasin infra add nord jeton --from-stdin --force" + SIGNATURE, self.argv_coffre())
        self.assertEqual(self.m.fichiers_contenant([SENTINELLE.encode()]), [], "la valeur n'est en clair nulle part dans le monde")

    def test_ecriture_sans_la_capacite_ne_lance_rien(self):
        s = self.session()  # lire:infra seulement
        r = s.appeler("coffre_ecrire", service="nord", champ="jeton", valeur=SENTINELLE, motif=MOTIF)
        self.assertTrue(r["isError"])
        self.assertIn("capacité", r["content"][0]["text"], "c'est la capacité qui refuse, pas le schéma")
        self.assertEqual(self.hors_etat(), [])
        self.assertEqual(self.m.coffre("nord", "jeton").code, 1, "rien n'a été écrit")

    def test_journal_dit_qui_et_quoi_jamais_un_nom_ni_une_valeur(self):
        self.m.poser_secrets({("nord", "postgres_password"): SENTINELLE})
        s = self.session("--capacites", "lire:infra,journal")
        r = s.appeler("coffre_journal")
        self.assertFalse(r["isError"], r["content"][0]["text"])
        evenements = r["structuredContent"]["evenements"]
        self.assertTrue(any(e["action"] == "ecrire" and e["magasin"] == "infra" and e["appareil"] == "mac-mini" for e in evenements),
                        evenements)
        brut = json.dumps(r)
        for interdit in (SENTINELLE, "nord", "postgres_password"):
            self.assertNotIn(interdit, brut)
        recent = s.appeler("coffre_journal", depuis="2999-01-01T00:00:00Z")
        self.assertEqual(recent["structuredContent"]["evenements"], [], "depuis dans le futur : rien")
        self.assertIn("coffre journal-service --json --depuis 2999-01-01T00:00:00Z", self.argv_coffre())
        r = s.appeler("coffre_journal", depuis="hier")
        self.assertTrue(r["isError"])

    def test_demandes_et_autoriser_preparent_sans_rien_approuver(self):
        guichet = os.path.join(self.m.racine, "guichet")
        env = env_guichet(guichet)
        j = jeu_du_monde(self.m)
        adopter(self.m, j, **env)
        self.poser_cle_ssh("mac-mini")  # CAPS_MAC : autoriser
        deposer(guichet, demande_signee("robot", ("journal", "lire:infra"), nonce="%032x" % 5))
        s = self.session(**env)
        self.assertIn("coffre_autoriser", s.outils())
        r = s.appeler("coffre_demandes")
        self.assertFalse(r["isError"], r["content"][0]["text"])
        [d] = r["structuredContent"]["demandes"]
        self.assertEqual((d["nom"], d["valide"], d["capacites_demandees"]), ("robot", True, ["journal", "lire:infra"]))
        attendu = ancre_mod.grouper(json.loads(self.m.coffre("demandes", "--json", **env).sortie)["demandes"][0]["code"])
        self.assertEqual(d["code"], attendu, "le code que l'utilisateur comparera dans Coffre.app")
        r = s.appeler("coffre_autoriser", demande="robot")
        self.assertFalse(r["isError"], r["content"][0]["text"])
        self.assertIn(attendu, r["content"][0]["text"])
        self.assertIn("Coffre.app", r["content"][0]["text"])
        interdits = [l for l in self.argv_coffre() if l.split()[1:2] and l.split()[1] in
                     ("approuver", "revoquer", "adopter", "add", "set", "delete", "rechiffrer", "cles")]
        self.assertEqual(interdits, [], "aucune approbation, aucune écriture")
        registre = json.loads(self.m.coffre("appareils", "--json", **env).sortie)
        self.assertEqual([a["nom"] for a in registre["appareils"]], ["mac-mini", "portable"], "le registre n'a pas bougé")
        r = s.appeler("coffre_autoriser", demande="introuvable")
        self.assertTrue(r["isError"])


class TestPersoDeBoutEnBout(BancMCP):
    """P7b-6 : le coffre perso par le serveur MCP, de bout en bout, sur un appareil de banc SANS enclave.

    Le serveur ne transmet pas `COFFRE_IDENTITE_ENCLAVE` à la CLI (lanceur.ENV_REFUSEES) : la CLI trouve donc le fichier
    d'enclave par défaut, absent du monde de banc, et prend la PORTE APPAREIL (FORMAT § 12) — `cles/site.age`, ouvert par
    la clé de l'appareil, que la chaîne du jeu (`jeu_du_monde`) a fondée. Les entrées de départ sont écrites par la porte
    enclave du banc (qui joue le Mac) ; ce que le serveur écrit se relit par cette même porte, sans que l'une serve à
    fabriquer le résultat de l'autre."""

    URL = "https://exemple.fr/connexion"

    def monde(self, nom="mac-mini"):
        self.adopter_chaine(nom)
        if MODE_REEL:
            # La fiche AU SERVICE de l'appareil du banc (mac-mini), telle que le synchroniseur la dérive de la chaîne qu'on
            # vient d'adopter : CAPS_MAC, perso compris. Celle de BancMCP.setUp (infra seulement) sert les bancs infra ; ici
            # elle contredirait le registre, et le service (API § 7.2 : `ecrire:<m>` par appareil, quelle que soit la porte
            # de la CLI, qu'il ne voit pas) refusait la fondation du monde par la porte enclave (403 capacite_refusee).
            self.m.poser_appareils_v2(CAPS_MAC)
        r = self.m.coffre("site-add", "--url", self.URL, "--user", "alice", "--pass-stdin", entree=SENTINELLE.encode(),
                          COFFRE_INTERVALLE_FETCH="0.001")
        self.assertEqual(r.code, 0, r.erreur)

    def id_du_compte(self, s):
        r = s.appeler("coffre_perso_chercher", requete="exemple")
        self.assertFalse(r["isError"], r["content"][0]["text"])
        [c] = r["structuredContent"]["comptes"]
        return c["id"]

    def test_chercher_lire_ecrire_de_bout_en_bout(self):
        self.monde()
        s = self.session()
        r = s.appeler("coffre_perso_chercher", requete="exemple")
        self.assertFalse(r["isError"], r["content"][0]["text"])
        [c] = r["structuredContent"]["comptes"]
        self.assertEqual((c["username"], c["url"]), ("alice", self.URL))
        self.assertEqual(erreurs_schema(_sortie("coffre_perso_chercher"), r["structuredContent"]), [])
        self.assertNotIn(SENTINELLE, json.dumps(r), "chercher ne rend jamais un mot de passe")
        # lire : la valeur, une seule fois
        r = s.appeler("coffre_perso_lire", id=c["id"])
        self.assertFalse(r["isError"], r["content"][0]["text"])
        self.assertEqual(r["content"][0]["text"], SENTINELLE)
        self.assertEqual(b"".join(s.sortie_brute).count(SENTINELLE.encode()), 1, "la valeur est dans UN message, une fois")
        # écrire : un nouveau compte, puis la mise à jour du même
        neuf = SENTINELLE + "-NEUF\né🔑"
        r = s.appeler("coffre_perso_ecrire", url="https://autre.fr", identifiant="alice", valeur=neuf, note="NOTE-" + SENTINELLE,
                      motif=MOTIF)
        self.assertFalse(r["isError"], r["content"][0]["text"])
        self.assertIs(r["structuredContent"]["cree"], True)
        neuf_id = r["structuredContent"]["id"]
        relu = self.m.coffre("reveal", "--target", "perso", "--id", neuf_id, COFFRE_INTERVALLE_FETCH="0.001")
        self.assertEqual((relu.code, relu.sortie.decode()), (0, neuf + "\n"), "relu par la porte ENCLAVE du banc")
        r = s.appeler("coffre_perso_ecrire", url="https://autre.fr", identifiant="alice", valeur="remplace", motif=MOTIF)
        self.assertFalse(r["isError"], r["content"][0]["text"])
        self.assertEqual((r["structuredContent"]["cree"], r["structuredContent"]["id"]), (False, neuf_id))
        self.assertEqual(s.appeler("coffre_perso_lire", id=neuf_id)["content"][0]["text"], "remplace")
        # un site sans identifiant (--user vide) s'écrit aussi
        r = s.appeler("coffre_perso_ecrire", url="https://sans-id.fr", valeur="mdp-sans-id", motif=MOTIF)
        self.assertFalse(r["isError"], r["content"][0]["text"])
        # un identifiant inconnu : absent, dit comment trouver le bon
        r = s.appeler("coffre_perso_lire", id="0" * 32)
        self.assertTrue(r["isError"])
        self.assertIn("coffre_perso_chercher", r["content"][0]["text"])

    def test_une_ecriture_perso_est_signee_auteur_derive_motif_et_lieu(self):
        self.monde()
        s = self.session()
        r = s.appeler("coffre_perso_ecrire", url="https://autre.fr", identifiant="alice", valeur=SENTINELLE, motif=MOTIF)
        self.assertFalse(r["isError"], r["content"][0]["text"])
        e = self.evenement("perso", id=r["structuredContent"]["id"])
        self.assertEqual((e["auteur"], e["motif"], e["par_moi"], e["cible"]), (AUTEUR, MOTIF, False, "perso"),
                         "écrit comme un AGENT, signé : jamais comme le propriétaire, même sur la porte appareil")
        self.assertEqual(e["lieu"]["cwd"], os.path.realpath(self.projet), "le dossier du serveur est scellé")
        self.assertNotIn(SENTINELLE, json.dumps(e))

    def test_aucune_valeur_ni_requete_dans_un_argv_un_stderr_ou_un_fichier(self):
        self.monde()
        s = self.session()
        s.appeler("coffre_perso_chercher", requete="exemple-REQUETE-UNIQUE")
        c = self.id_du_compte(s)
        s.appeler("coffre_perso_lire", id=c)
        s.appeler("coffre_perso_ecrire", url="https://autre.fr", identifiant="alice", valeur=SENTINELLE + "-ECRIT",
                  note="NOTE-DE-BANC", motif=MOTIF)
        argv = self.hors_etat()
        for interdit in (SENTINELLE, "REQUETE-UNIQUE", "NOTE-DE-BANC"):
            self.assertNotIn(interdit, "\n".join(argv), "%s est dans un argv de la CLI" % interdit)
        self.assertIn("coffre site-find --requete-stdin", argv)
        self.assertIn("coffre reveal --target perso --id " + c, argv)
        self.assertIn("coffre site-add --user alice --champs-stdin" + SIGNATURE, argv)
        self.assertNotIn("autre.fr", "\n".join(argv), "R13 : l'adresse n'est dans aucun argv")
        self.assertNotIn(SENTINELLE, "".join(s.stderr), "ni sur le stderr du serveur")
        self.assertFalse(os.path.exists(self.m.presse_papier), "aucune copie dans le presse-papier")
        self.assertEqual(self.m.fichiers_contenant([(SENTINELLE + "-ECRIT").encode(), b"NOTE-DE-BANC"]), [],
                         "ni valeur ni note en clair dans le monde")

    def test_l_option_restreint_et_un_outil_non_annonce_ne_lance_rien(self):
        self.monde()
        lecture = self.session("--capacites", "lire:perso")
        self.assertEqual([n for n in lecture.outils() if n in OUTILS_PERSO], ["coffre_perso_chercher", "coffre_perso_lire"])
        r = lecture.appeler("coffre_perso_ecrire", url="https://autre.fr", valeur=SENTINELLE, motif=MOTIF)
        self.assertTrue(r["isError"])
        self.assertEqual([l for l in self.hors_etat() if l.startswith("coffre site-add")], [])
        ecriture = self.session("--capacites", "ecrire:perso")
        self.assertEqual([n for n in ecriture.outils() if n in OUTILS_PERSO], ["coffre_perso_ecrire"])
        r = ecriture.appeler("coffre_perso_chercher", requete="exemple")
        self.assertTrue(r["isError"])
        self.assertEqual([l for l in self.hors_etat() if l.startswith("coffre site-find")], [])

    def test_le_service_refuse_malgre_l_annonce(self):
        """L'appareil est révoqué APRÈS la dernière lecture de ses capacités (le serveur ne relit qu'au plus toutes les
        60 s) : les outils perso sont encore annoncés, la CLI est lancée, et c'est le portier/le service qui refuse."""
        self.monde()
        s = self.session()
        self.assertEqual([n for n in s.outils() if n in OUTILS_PERSO], OUTILS_PERSO)
        self.m.ecrire_cales(())  # l'hôte révoque
        r = s.appeler("coffre_perso_lire", id="0" * 32)
        self.assertTrue(r["isError"])
        self.assertNotIn(SENTINELLE, json.dumps(r))
        self.assertTrue([l for l in self.hors_etat() if l.startswith("coffre reveal")], "le serveur a bien lancé la CLI")
        r = s.appeler("coffre_perso_ecrire", url="https://autre.fr", valeur=SENTINELLE, motif=MOTIF)
        self.assertTrue(r["isError"])
        self.m.ecrire_cales()  # réactivé : on vérifie par la porte enclave qu'aucune écriture n'a eu lieu
        relu = self.m.coffre("logins", "--target", "perso", COFFRE_INTERVALLE_FETCH="0.001")
        self.assertEqual(relu.code, 0, relu.erreur)
        self.assertEqual(sorted(c["url"] for c in json.loads(relu.sortie)), [self.URL], "rien n'a été écrit")

    @seulement_en_mode_reel("la fiche de format 2 n'est lue que par le vrai service")
    def test_la_fiche_du_service_borne_l_ecriture_perso_malgre_le_registre(self):
        """Contrôle de la fiche que `monde()` pose : c'est ELLE, et non le registre, qui ouvre l'écriture perso au service.
        Le registre adopté accorde toujours `ecrire:perso` (l'outil reste annoncé, la CLI est lancée) ; la fiche du service
        ne l'accorde plus : 403 `capacite_refusee`, rien d'écrit. Ce que les cinq bancs ci-dessus ne prouvaient qu'à moitié :
        avec la fiche du setUp (infra seulement), même la porte enclave du banc était refusée, et pour la même raison."""
        self.monde()
        s = self.session()
        self.assertIn("coffre_perso_ecrire", s.outils(), "le registre l'annonce toujours")
        self.m.poser_appareils_v2(tuple(c for c in CAPS_MAC if c != "ecrire:perso"))
        r = s.appeler("coffre_perso_ecrire", url="https://autre.fr", valeur=SENTINELLE, motif=MOTIF)
        self.assertTrue(r["isError"])
        self.assertIn("capacité refusée", r["content"][0]["text"])
        self.assertTrue([l for l in self.hors_etat() if l.startswith("coffre site-add")], "le serveur a bien lancé la CLI")
        relu = self.m.coffre("logins", "--target", "perso", COFFRE_INTERVALLE_FETCH="0.001")
        self.assertEqual(relu.code, 0, relu.erreur)
        self.assertEqual(sorted(c["url"] for c in json.loads(relu.sortie)), [self.URL], "rien n'a été écrit")


class TestSignatureDeBoutEnBout(BancMCP):
    """Les écritures du serveur sont SIGNÉES (docs/MCP.md § 7) : la VRAIE CLI les accepte et scelle auteur, motif et lieu dans
    la version, que `coffre journal` (Coffre.app) relit. Le lieu est le point délicat : la CLI est lancée par le SERVEUR, qui
    n'est pas un agent ; il faut qu'elle remonte jusqu'à la session `claude` qui a lancé le serveur, sans s'arrêter à lui."""

    ECRIRE = "lire:infra,ecrire:infra"

    def test_une_ecriture_infra_porte_l_auteur_derive_le_motif_et_le_lieu(self):
        s = self.session("--capacites", self.ECRIRE)
        r = s.appeler("coffre_ecrire", service="nord", champ="jeton", valeur=SENTINELLE, motif=MOTIF)
        self.assertFalse(r["isError"], r["content"][0]["text"])
        e = self.evenement("infra", libelle="nord.jeton")
        self.assertEqual((e["auteur"], e["motif"], e["par_moi"]), (AUTEUR, MOTIF, False))
        self.assertEqual(e["lieu"]["cwd"], os.path.realpath(self.projet), "le dossier du serveur, scellé par la CLI")
        self.assertNotIn(SENTINELLE, json.dumps(e), "jamais une valeur dans l'événement")

    def test_l_auteur_suit_le_client_du_handshake_et_le_projet_du_serveur(self):
        autre = os.path.join(self.m.racine, "projets", "Projet Pilote")
        os.makedirs(autre)
        s = self.session("--capacites", self.ECRIRE, client="Claude Code", cwd=autre)
        self.assertFalse(s.appeler("coffre_ecrire", service="nord", champ="jeton", valeur="v", motif=MOTIF)["isError"])
        self.assertEqual(self.evenement("infra", libelle="nord.jeton")["auteur"], "claude-code/projet-pilote")

    def test_le_lieu_remonte_jusqu_a_la_session_claude_a_travers_le_serveur(self):
        """claude -> coffre-mcp -> CLI : le parent direct de la CLI est le serveur (un programme qui n'est pas un agent) ;
        la remontée le traverse et scelle le pid et le nom de la session `claude`, de quoi la retrouver depuis Coffre.app."""
        faux = os.path.join(self.m.bin, "claude")
        os.symlink("/bin/sh", faux)  # un exécutable NOMMÉ claude (`ps` rend le nom du chemin lancé)
        s = self.session("--capacites", self.ECRIRE, intermediaire=faux)
        r = s.appeler("coffre_ecrire", service="nord", champ="jeton", valeur=SENTINELLE, motif=MOTIF)
        self.assertFalse(r["isError"], r["content"][0]["text"])
        lieu = self.evenement("infra", libelle="nord.jeton")["lieu"]
        self.assertEqual((lieu.get("programme"), lieu.get("session_pid")), ("claude", s.p.pid),
                         "la CLI s'est arrêtée trop tôt (au serveur) ou trop loin : %r" % lieu)
        self.assertEqual(lieu["cwd"], os.path.realpath(self.projet))

    def test_sans_motif_ou_sous_le_nom_du_proprietaire_aucune_cli_n_est_lancee(self):
        s = self.session("--capacites", self.ECRIRE)
        r = s.appeler("coffre_ecrire", service="nord", champ="jeton", valeur=SENTINELLE)  # pas de motif
        self.assertTrue(r["isError"])
        self.assertIn("motif", r["content"][0]["text"])
        # Le propriétaire du banc signe `alice@banc` (COFFRE_AUTEUR de l'outillage) : un client « Alice » se lirait comme lui.
        alice = self.session("--capacites", self.ECRIRE, client="Alice")
        r = alice.appeler("coffre_ecrire", service="nord", champ="jeton", valeur=SENTINELLE, motif=MOTIF)
        self.assertTrue(r["isError"])
        self.assertIn("signature refusée", r["content"][0]["text"])
        self.assertEqual(self.hors_etat(), [], "refusé AVANT de lancer : ni écriture signée, ni écriture non signée")
        self.assertEqual(self.m.coffre("nord", "jeton").code, 1, "rien n'a été écrit")

    def test_la_cli_refuse_toujours_une_ecriture_non_signee_meme_lancee_a_la_main(self):
        """Le filet sous le serveur : sans `--auteur` ni `--motif`, la CLI (main) refuse — le serveur n'est pas la seule garde."""
        r = self.m.coffre("add", "nord", "jeton", "--from-stdin", entree=SENTINELLE.encode())
        self.assertNotEqual(r.code, 0)
        self.assertEqual(self.m.coffre("nord", "jeton").code, 1)


class TestFermeture(BancMCP):
    def test_fin_d_entree_rend_0_et_stdout_ne_porte_que_du_protocole(self):
        s = self.session()
        s.outils()
        self.assertEqual(s.fermer(), 0)
        for ligne in s.sortie_brute:
            self.assertEqual(json.loads(ligne.decode("ascii"))["jsonrpc"], "2.0")


def _sortie(nom):
    from coffre_mcp.outils import OUTILS
    return next(o.sortie for o in OUTILS if o.nom == nom)
