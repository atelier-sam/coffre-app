"""La signature des écritures du serveur MCP (`coffre_mcp/signature.py`, docs/MCP.md § 7).

Depuis le 27/11 la CLI exige `--auteur` ET `--motif` de tout écrivain qui n'est pas l'utilisateur (`coffre_cli/attribution.py`). Ce que
ces bancs tiennent :
- le MOTIF est un paramètre OBLIGATOIRE des deux outils d'écriture, jugé comme la CLI le juge (une seule fonction : celle de la
  CLI) ; sans lui, ou avec un motif que la CLI refuserait, RIEN n'est lancé ;
- l'AUTEUR n'est jamais demandé à l'agent : `clientInfo.name` du handshake `initialize`, assaini, puis `/` et le dossier du
  serveur — `claude-code/halo-web` ; sans `clientInfo` : `agent-mcp/<projet>` ;
- la forme dérivée est TOUJOURS acceptée par la CLI, ou refusée ici avec une phrase claire : jamais un nom du propriétaire du
  coffre (le même `attribution.proprietaire` que la CLI, fichier `proprietaire.json` compris), jamais une écriture non signée ;
- le paquet n'importe de la CLI que `attribution` (et son code d'erreur) : la règle n'est pas recopiée, et aucune autre
  dépendance ne s'est glissée entre les deux couches.
Les bancs de bout en bout (vraie CLI, lieu scellé) sont dans `test_mcp_bout_en_bout.py`.
"""
import ast
import glob
import json
import os
import random
import tempfile
import unittest

from tests.mcp_outillage import (  # noqa: I001 — pose les chemins de lib
    AUTEUR_DU_BANC, DOSSIER_DU_SERVEUR, RACINE_CLI, Banc, moi, texte)

from coffre_cli import attribution
from coffre_mcp import signature as sig
from coffre_mcp.outils import OUTILS, _MOTIF

MOTIF = "rotation de la clé OVH demandée par le propriétaire"
ID_PERSO = "0123456789abcdef0123456789abcdef"
ECRIVAINS = ("ecrire:infra", "ecrire:perso")
SENTINELLE = "SENTINELLE-signature-VALEUR"
SANS_CLIENT = object()  # `clientInfo` absent du message `initialize`


# Le propriétaire des bancs, résolu par la fonction même de la CLI, avec un compte INJECTÉ (« alicem », Alice Martin) et un
# état sans fichier : le banc ne dépend ni du compte qui le joue ni d'un `proprietaire.json` réel.
PROPRIO = attribution.proprietaire("alice@mac-mini", "/nulle-part", compte=("alicem", ("alice", "martin")))
NEUTRE = attribution.proprietaire("x@y", "/nulle-part", compte=(None, ()))
RESSEMBLE_A_ALICE = ("alice", "Alice", "ALICE", "ali", "alic", "Alice Martin", "alice@mac", "alice (agent)", " alice",
                     "alice.agent", "martin", "alicem", "toi", "moi", "Propriétaire")


def banc(client=SANS_CLIENT, dossier=DOSSIER_DU_SERVEUR, etat="/nulle-part"):
    """Un serveur initialisé avec ce `clientInfo` (le message tel quel : un dict, ou autre chose), dans ce dossier. La CLI
    qu'il lancerait a pour propriétaire `alice@mac-mini` (COFFRE_AUTEUR) et pour état `etat`."""
    b = Banc([moi(capacites=ECRIVAINS)], initialiser=False)
    b.serveur.catalogue.moteur.env.update({"COFFRE_AUTEUR": "alice@mac-mini", "COFFRE_ETAT": etat})
    b.signataire._cwd = lambda: dossier
    params = {"protocolVersion": "2025-06-18", "capabilities": {}}
    if client is not SANS_CLIENT:
        params["clientInfo"] = client
    b.requete("initialize", params)
    b.envoyer({"jsonrpc": "2.0", "method": "notifications/initialized"})
    b.lanceur.repondre(("add",), 0)
    b.lanceur.repondre(("site-add",), 0, json.dumps({"id": ID_PERSO, "cree": True}).encode())
    return b


def ecrire_infra(b, **kw):
    return b.resultat("coffre_ecrire", dict({"service": "nord", "champ": "jeton", "valeur": SENTINELLE}, **kw))


def ecrire_perso(b, **kw):
    return b.resultat("coffre_perso_ecrire", dict({"url": "https://exemple.fr", "identifiant": "alice", "valeur": SENTINELLE}, **kw))


def options(b):
    """Le couple (auteur, motif) du dernier lancement, lu dans l'argv ; None si rien n'a été lancé."""
    if not b.lanceur.appels:
        return None
    argv = b.lanceur.appels[-1][0]
    return argv[argv.index("--auteur") + 1], argv[argv.index("--motif") + 1]


class TestFormeDeLAuteur(unittest.TestCase):
    def test_un_segment_est_ramene_a_la_grammaire_close(self):
        cas = [("claude-code", "claude-code"), ("Claude Code", "claude-code"), ("  VS Code (insiders)  ", "vs-code-insiders"),
               ("codex_mcp.client", "codex_mcp.client"), ("Éléphant", "elephant"), ("", ""), ("!!!", ""), ("--x--", "x"),
               ("..x..", "x"), ("a/b", "a-b"), ("a\nb", "a-b"), ("a b\tc", "a-b-c"), (None, ""), (5, ""), (["x"], ""),
               ({"name": "x"}, ""), ("日本語", "")]
        for brut, attendu in cas:
            with self.subTest(brut=repr(brut)):
                self.assertEqual(sig.segment(brut, 40), attendu)

    def test_un_segment_est_borne_sans_ponctuation_en_bordure(self):
        s = sig.segment("a" * 31 + "-" + "b" * 30, sig.CLIENT_MAX)
        self.assertLessEqual(len(s), sig.CLIENT_MAX)
        self.assertEqual(s, "a" * 31, "coupé APRÈS 32 caractères, puis le « - » de bordure retiré")

    def test_auteur_derive_client_slash_projet(self):
        self.assertEqual(sig.auteur_derive("claude-code", "/Users/x/Atelier/halo-web"), "claude-code/halo-web")
        self.assertEqual(sig.auteur_derive("claude-code", "/Users/x/halo-web/"), "claude-code/halo-web", "« / » final")
        self.assertEqual(sig.auteur_derive("Claude Code", "/p/Projet Été"), "claude-code/projet-ete")

    def test_repli_sans_client_exploitable(self):
        for client in (None, "", "!!!", 5, ["claude-code"], {"name": "x"}):
            with self.subTest(client=repr(client)):
                self.assertEqual(sig.auteur_derive(client, "/p/halo-web"), "agent-mcp/halo-web")

    def test_repli_sans_projet(self):
        for cwd in ("/", "", "//", "/p/!!!"):
            with self.subTest(cwd=cwd):
                self.assertEqual(sig.auteur_derive("claude-code", cwd), "claude-code/sans-projet")

    def test_toute_forme_derivee_est_acceptee_par_la_cli_ou_refusee_proprement(self):
        """Propriété : quoi que dise le client et quel que soit le dossier, `attribuer` rend un couple que `declaree` (la CLI)
        accepte tel quel — forme `client/projet`, 80 caractères au plus, jamais « ressemble à l'utilisateur » — ou lève ErreurSignature."""
        hasard = random.Random(20261127)
        alphabet = "abcXYZ019 _-./\\()@é日\n\t\x00‮"
        clients = list(RESSEMBLE_A_ALICE) + ["alice/x", "claude-code", "x" * 500, "é" * 100] + [
            "".join(hasard.choice(alphabet) for _ in range(hasard.randint(0, 50))) for _ in range(300)]
        dossiers = ["/p/halo-web", "/p/alice", "/alice", "/p/Alice", "/", "", "/p/" + "d" * 300] + [
            "/p/" + "".join(hasard.choice(alphabet.replace("/", "")) for _ in range(hasard.randint(0, 60))) for _ in range(100)]
        acceptes = refuses = 0
        for client in clients:
            for dossier in dossiers[:6] + hasard.sample(dossiers[6:], 8):
                try:
                    auteur, motif = sig.attribuer(client, dossier, MOTIF, PROPRIO)
                except sig.ErreurSignature as e:
                    refuses += 1
                    self.assertNotRegex(str(e), r"[\x00-\x1f\x7f]", "le refus est une ligne propre")
                    continue
                acceptes += 1
                self.assertRegex(auteur, r"^[a-z0-9][a-z0-9._-]*/[a-z0-9][a-z0-9._-]*$", repr((client, dossier)))
                self.assertLessEqual(len(auteur), attribution.AUTEUR_MAX)
                self.assertFalse(PROPRIO.ressemble(auteur), "jamais « par le propriétaire » : %r" % auteur)
                self.assertEqual(attribution.declaree(auteur, motif, PROPRIO).auteur, auteur)
        self.assertGreater(acceptes, 500, "la propriété doit avoir porté sur de vrais cas acceptés")
        self.assertGreater(refuses, 10, "…et sur de vrais refus")

    def test_ce_qui_ressemble_au_proprietaire_est_refuse_clairement(self):
        for client in RESSEMBLE_A_ALICE:
            with self.subTest(client=client):
                with self.assertRaises(sig.ErreurSignature) as c:
                    sig.attribuer(client, "/p/halo-web", MOTIF, PROPRIO)
                self.assertIn("signature refusée", str(c.exception))
                self.assertIn("l'auteur dérivé", str(c.exception))
                self.assertIn("propriétaire", str(c.exception))

    def test_l_auteur_du_proprietaire_lui_meme_est_refuse(self):
        with self.assertRaises(sig.ErreurSignature):
            sig.attribuer("agent", "/p/halo", MOTIF, attribution.proprietaire("agent/halo", "/nulle-part", compte=(None, ())))

    def test_le_motif_est_juge_par_la_cli(self):
        for motif in ("", "  ", "ab", "x" * 301, "deux\nlignes", "tab\tici", "nul\x00", "\x7f\x7f\x7f"):
            with self.subTest(motif=repr(motif)[:30]):
                with self.assertRaises(sig.ErreurSignature) as c:
                    sig.attribuer("claude-code", "/p/halo", motif, NEUTRE)
                self.assertIn("« motif »", str(c.exception))
        auteur, propre = sig.attribuer("claude-code", "/p/halo", "  rotation de clé  ", NEUTRE)
        self.assertEqual(propre, "rotation de clé", "les blancs de bordure sont retirés comme la CLI les retire")
        self.assertEqual(sig.attribuer("claude-code", "/p/halo", "x" * 300, NEUTRE)[1], "x" * 300)
        self.assertEqual(sig.attribuer("claude-code", "/p/halo", "abc", NEUTRE)[1], "abc")

    def test_les_bornes_du_motif_sont_celles_de_la_cli(self):
        self.assertEqual((sig.MOTIF_MIN, sig.MOTIF_MAX), (attribution.MOTIF_MIN, attribution.MOTIF_MAX))
        self.assertEqual((_MOTIF["minLength"], _MOTIF["maxLength"] - 50), (attribution.MOTIF_MIN, attribution.MOTIF_MAX))


class TestSchemaPublie(unittest.TestCase):
    def test_motif_est_obligatoire_pour_les_deux_outils_d_ecriture_et_seulement_eux(self):
        for o in OUTILS:
            with self.subTest(outil=o.nom):
                if o.nom in ("coffre_ecrire", "coffre_perso_ecrire", "coffre_2fa_ecrire", "coffre_generer"):
                    self.assertIn("motif", o.entree["required"])
                    self.assertEqual(o.entree["properties"]["motif"], _MOTIF)
                else:
                    self.assertNotIn("motif", o.entree["properties"], "une lecture ne signe rien")

    def test_aucun_outil_ne_demande_l_auteur(self):
        for o in OUTILS:
            self.assertNotIn("auteur", o.entree["properties"], o.nom)

    def test_la_description_dit_a_l_agent_d_ecrire_la_raison_reelle_et_que_l_auteur_n_est_pas_le_sien(self):
        d = {o.nom: o.description for o in OUTILS}
        for nom in ("coffre_ecrire", "coffre_perso_ecrire"):
            with self.subTest(outil=nom):
                self.assertRegex(d[nom], r"motif.*raison réelle")
                self.assertIn("Coffre.app", d[nom])
                self.assertIn("que tu ne choisis pas", d[nom])
        self.assertRegex(_MOTIF["description"], r"RAISON RÉELLE")
        self.assertIn("Coffre.app", _MOTIF["description"])
        self.assertIn("OBLIGATOIRE", _MOTIF["description"])


class TestEcrituresSignees(unittest.TestCase):
    def test_les_deux_outils_signent_client_slash_projet_et_transmettent_le_motif(self):
        b = banc({"name": "claude-code", "version": "2.1.0"})
        self.assertFalse(ecrire_infra(b, motif=MOTIF)["isError"])
        self.assertEqual(options(b), ("claude-code/halo-web", MOTIF))
        self.assertFalse(ecrire_perso(b, motif=MOTIF)["isError"])
        self.assertEqual(options(b), ("claude-code/halo-web", MOTIF))
        self.assertEqual(len(b.lanceur.appels), 2)

    def test_la_signature_est_dans_l_argv_la_valeur_seulement_sur_l_entree_standard(self):
        b = banc({"name": "claude-code"})
        ecrire_infra(b, motif=MOTIF)
        ecrire_perso(b, motif=MOTIF, note="NOTE-" + SENTINELLE)
        for argv, entree, _ in b.lanceur.appels:
            self.assertNotIn(SENTINELLE, " ".join(argv))
            self.assertIn(SENTINELLE.encode(), entree)
            self.assertEqual(argv.count("--auteur"), 1)
            self.assertEqual(argv.count("--motif"), 1)

    def test_le_client_info_absent_ou_inexploitable_donne_agent_mcp(self):
        for client in (SANS_CLIENT, None, "claude-code", ["x"], {}, {"version": "1"}, {"name": None}, {"name": 5}, {"name": ""},
                       {"name": "!!!"}):
            with self.subTest(client=repr(client)[:30]):
                b = banc(client)
                self.assertFalse(ecrire_infra(b, motif=MOTIF)["isError"])
                self.assertEqual(options(b), ("agent-mcp/halo-web", MOTIF))

    def test_le_nom_du_client_est_assaini(self):
        b = banc({"name": "Claude Code (VS Code)!"})
        ecrire_infra(b, motif=MOTIF)
        self.assertEqual(options(b)[0], "claude-code-vs-code/halo-web")

    def test_le_client_info_est_relu_a_chaque_initialize(self):
        b = banc({"name": "premier"})
        ecrire_infra(b, motif=MOTIF)
        b.requete("initialize", {"protocolVersion": "2025-06-18", "clientInfo": {"name": "second"}})
        ecrire_infra(b, motif=MOTIF)
        b.requete("initialize", {"protocolVersion": "2025-06-18"})
        ecrire_infra(b, motif=MOTIF)
        self.assertEqual([a[0][a[0].index("--auteur") + 1] for a in b.lanceur.appels],
                         ["premier/halo-web", "second/halo-web", "agent-mcp/halo-web"],
                         "un client qui se ré-initialise n'écrit pas sous le nom du précédent")

    def test_le_dossier_du_serveur_fait_le_projet(self):
        for dossier, projet in (("/Users/x/Atelier/halo-web", "halo-web"), ("/x/Projet Pilote", "projet-pilote"),
                                ("/", "sans-projet")):
            with self.subTest(dossier=dossier):
                b = banc({"name": "codex"}, dossier=dossier)
                ecrire_infra(b, motif=MOTIF)
                self.assertEqual(options(b)[0], "codex/" + projet)

    def test_sans_motif_ou_motif_inadmissible_rien_n_est_lance(self):
        for motif in (None, "", " ", "ab", "x" * 351, "deux\nlignes", "nul\x00ici", 5, True, ["m"]):
            for ecrire in (ecrire_infra, ecrire_perso):
                with self.subTest(motif=repr(motif)[:20], outil=ecrire.__name__):
                    b = banc({"name": "claude-code"})
                    args = {} if motif is None else {"motif": motif}
                    r = ecrire(b, **args)
                    self.assertTrue(r["isError"])
                    self.assertIn("rien n'a été lancé", texte(r))
                    self.assertEqual(b.lanceur.appels, [], "AUCUNE écriture, signée ou non")
                    self.assertNotIn(SENTINELLE, texte(r))

    def test_le_refus_d_un_motif_trop_court_ou_multiligne_nomme_le_motif(self):
        b = banc({"name": "claude-code"})
        for motif in ("ab", "deux\nlignes", "  "):
            r = ecrire_infra(b, motif=motif)
            self.assertIn("motif", texte(r), repr(motif))
        self.assertEqual(b.lanceur.appels, [])

    def test_un_auteur_derive_refuse_est_un_refus_clair_jamais_une_ecriture_non_signee(self):
        for client in ("alice", "Alice", "alice@mac-mini", "ALICE (agent)", "toi"):
            for ecrire in (ecrire_infra, ecrire_perso):
                with self.subTest(client=client, outil=ecrire.__name__):
                    b = banc({"name": client})
                    r = ecrire(b, motif=MOTIF)
                    self.assertTrue(r["isError"])
                    self.assertIn("signature refusée", texte(r))
                    self.assertIn("l'identité du propriétaire se prouve", texte(r))
                    self.assertIn("rien n'a été lancé", texte(r))
                    self.assertEqual(b.lanceur.appels, [], "ni signée, ni non signée, ni signée « propriétaire »")
                    self.assertNotIn(SENTINELLE, texte(r))

    def test_les_noms_du_fichier_du_proprietaire_sont_refuses_comme_la_cli_les_refuse(self):
        """`<état>/proprietaire.json` est lu par le serveur à l'état que la CLI recevra : un surnom qu'il déclare (« zoe ») est
        refusé AVANT tout lancement. Contrôle positif : sans le fichier, le même client signe ; fichier défectueux : refus."""
        with tempfile.TemporaryDirectory() as etat:
            self.assertFalse(ecrire_infra(banc({"name": "zoe"}, etat=etat), motif=MOTIF)["isError"], "pas de fichier : signé")
            chemin = os.path.join(etat, attribution.NOM_FICHIER_PROPRIETAIRE)
            with open(chemin, "w") as f:
                json.dump({"format": 1, "auteur": "alice@mac-mini", "noms": ["Zoé"]}, f)
            os.chmod(chemin, 0o600)
            b = banc({"name": "zoe"}, etat=etat)
            r = ecrire_infra(b, motif=MOTIF)
            self.assertTrue(r["isError"])
            self.assertIn("l'identité du propriétaire se prouve", texte(r))
            self.assertEqual(b.lanceur.appels, [])
            os.chmod(chemin, 0o644)  # un fichier que d'autres comptes peuvent lire n'est pas une source : refus, pas d'oubli
            b = banc({"name": "claude-code"}, etat=etat)
            r = ecrire_infra(b, motif=MOTIF)
            self.assertTrue(r["isError"])
            self.assertIn("600", texte(r))
            self.assertEqual(b.lanceur.appels, [])

    def test_l_agent_ne_peut_pas_choisir_son_auteur(self):
        b = banc({"name": "claude-code"})
        for ecrire in (ecrire_infra, ecrire_perso):
            r = ecrire(b, motif=MOTIF, auteur="alice")
            self.assertTrue(r["isError"])
            self.assertIn("non reconnu", texte(r))
        self.assertEqual(b.lanceur.appels, [])

    def test_une_ecriture_refusee_par_la_cli_ne_change_rien_a_la_signature_des_suivantes(self):
        b = banc({"name": "claude-code"})
        b.lanceur._reponses.clear()
        b.lanceur.repondre(("add",), 2, b"", b"--auteur refus")
        self.assertTrue(ecrire_infra(b, motif=MOTIF)["isError"])
        b.lanceur._reponses.clear()
        b.lanceur.repondre(("add",), 0)
        self.assertFalse(ecrire_infra(b, motif=MOTIF)["isError"])
        self.assertEqual([options(b)], [("claude-code/halo-web", MOTIF)])

    def test_la_cli_moi_de_l_environnement_est_refuse_comme_auteur(self):
        """`COFFRE_AUTEUR` (l'auteur de l'utilisateur, transmis à la CLI) est lu comme la CLI le lit : un client qui s'appellerait
        exactement ainsi serait refusé ici, pas par une CLI qui aurait déjà reçu l'écriture."""
        b = banc({"name": "agent"}, dossier="/p/halo")
        b.serveur.catalogue.moteur.env["COFFRE_AUTEUR"] = "agent/halo"
        r = ecrire_infra(b, motif=MOTIF)
        self.assertTrue(r["isError"])
        self.assertEqual(b.lanceur.appels, [])


class TestLeSeulImportDeLaCLI(unittest.TestCase):
    """Le serveur pilote la CLI par un sous-processus (docs/MCP.md) ; la grammaire d'une signature est la SEULE chose qu'il
    importe d'elle. Un autre import (même « de commodité ») rendrait les deux couches solidaires sans que personne l'ait décidé."""

    AUTORISES = {"coffre_cli.attribution", "coffre_cli.codes"}

    def test_coffre_mcp_n_importe_de_coffre_cli_que_attribution_et_codes_et_seulement_dans_signature(self):
        vus = {}
        for chemin in sorted(glob.glob(os.path.join(RACINE_CLI, "coffre_mcp", "*.py"))):
            with open(chemin, encoding="utf-8") as f:
                arbre = ast.parse(f.read(), chemin)
            for n in ast.walk(arbre):
                if isinstance(n, ast.Import):
                    noms = [a.name for a in n.names]
                elif isinstance(n, ast.ImportFrom) and n.level == 0 and n.module:
                    # `from coffre_cli import attribution` importe le SOUS-MODULE ; `from coffre_cli.codes import X` le module
                    noms = ["%s.%s" % (n.module, a.name) for a in n.names] if n.module == "coffre_cli" else [n.module]
                else:
                    continue
                for nom in noms:
                    if nom == "coffre_cli" or nom.startswith("coffre_cli."):
                        vus.setdefault(os.path.basename(chemin), set()).add(nom)
        for fichier, noms in vus.items():
            self.assertEqual(fichier, "signature.py", "import de la CLI hors de signature.py : %s" % sorted(noms))
            self.assertLessEqual(noms, self.AUTORISES, sorted(noms))
        self.assertIn("signature.py", vus, "le garde-fou doit voir l'import qu'il autorise")


if __name__ == "__main__":
    unittest.main()
