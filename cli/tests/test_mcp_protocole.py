"""Le protocole du serveur MCP (docs/MCP.md, API § 7.7) : JSON-RPC 2.0 sur stdio, une ligne JSON par message.

Chaque garantie du module `protocole` a son banc : négociation de version, cadrage (une ligne, ASCII, 1 Mio), les quatre
codes d'erreur, notifications sans réponse, lots refusés, traitement séquentiel, gating des champs par version,
`list_changed` après un changement de capacités, et le VRAI exécutable `cli/coffre-mcp` (la commande de validation du brief).
"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest

from tests.mcp_outillage import Banc, RACINE_CLI, moi, texte  # noqa: I001 — pose les chemins de lib

from coffre_mcp.protocole import LIGNE_MAX, PROTOCOLES

LANCEUR = os.path.join(RACINE_CLI, "coffre-mcp")


class TestNegociation(unittest.TestCase):
    def test_chaque_version_connue_est_rendue_telle_quelle(self):
        for v in PROTOCOLES:
            with self.subTest(version=v):
                b = Banc([moi()], initialiser=False)
                r = b.requete("initialize", {"protocolVersion": v})[0]["result"]
                self.assertEqual(r["protocolVersion"], v)

    def test_version_inconnue_ou_mal_typee(self):
        b = Banc([moi()], initialiser=False)
        r = b.requete("initialize", {"protocolVersion": "1999-01-01"})[0]["result"]
        self.assertEqual(r["protocolVersion"], "2025-11-25", "la plus récente que le serveur sait")
        e = Banc([moi()], initialiser=False).requete("initialize", {"protocolVersion": 20251125})[0]["error"]
        self.assertEqual(e["code"], -32602)
        e = Banc([moi()], initialiser=False).requete("initialize", {})[0]["error"]
        self.assertEqual(e["code"], -32602)

    def test_identite_capacites_et_instructions(self):
        r = Banc([moi()], initialiser=False).requete("initialize", {"protocolVersion": "2025-06-18"})[0]["result"]
        self.assertEqual(r["serverInfo"], {"name": "coffre", "version": "dev"})
        self.assertEqual(r["capabilities"], {"tools": {"listChanged": True}})
        self.assertIn("SECRET", r["instructions"])
        ancien = Banc([moi()], initialiser=False).requete("initialize", {"protocolVersion": "2024-11-05"})[0]["result"]
        self.assertNotIn("instructions", ancien, "le champ n'existe pas dans cette version du protocole")

    def test_rien_n_est_servi_avant_initialize(self):
        b = Banc([moi()], initialiser=False)
        for methode in ("tools/list", "tools/call"):
            e = b.requete(methode, {"name": "coffre_etat"})[0]["error"]
            self.assertEqual(e["code"], -32600, methode)
        self.assertEqual(b.lanceur.appels, [], "aucune CLI lancée tant que le protocole n'est pas ouvert")
        self.assertEqual(b.requete("ping")[0]["result"], {}, "ping est permis avant initialize")


class TestCodesEtCadrage(unittest.TestCase):
    def setUp(self):
        self.b = Banc([moi()])

    def brut(self, octets):
        self.b.serveur.traiter(octets)
        return self.b.messages()

    def test_json_invalide_rend_32700_id_nul(self):
        for octets in (b"{pas du json\n", b"\xff\xfe\n", b'{"jsonrpc":"2.0","id":1,"method":\n'):
            with self.subTest(octets=octets):
                (m,) = self.brut(octets)
                self.assertEqual((m["error"]["code"], m["id"]), (-32700, None))

    def test_requete_invalide_rend_32600(self):
        cas = [b"42\n", b'"x"\n', b"null\n", b'{"id":1,"method":"ping"}\n', b'{"jsonrpc":"1.0","id":1,"method":"ping"}\n',
               b'{"jsonrpc":"2.0","id":true,"method":"ping"}\n', b'{"jsonrpc":"2.0","id":[1],"method":"ping"}\n',
               b'{"jsonrpc":"2.0","id":1,"method":7}\n', b'{"jsonrpc":"2.0","id":1}\n']
        for octets in cas:
            with self.subTest(octets=octets):
                (m,) = self.brut(octets)
                self.assertEqual(m["error"]["code"], -32600)

    def test_lot_refuse(self):
        (m,) = self.brut(b'[{"jsonrpc":"2.0","id":1,"method":"ping"}]\n')
        self.assertEqual(m["error"]["code"], -32600)
        self.assertIn("lots", m["error"]["message"])

    def test_methode_inconnue_32601_et_params_32602(self):
        (m,) = self.b.requete("resources/list")
        self.assertEqual(m["error"]["code"], -32601)
        (m,) = self.brut(b'{"jsonrpc":"2.0","id":9,"method":"ping","params":[1]}\n')
        self.assertEqual((m["error"]["code"], m["id"]), (-32602, 9))

    def test_les_notifications_ne_recoivent_jamais_de_reponse(self):
        for octets in (b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n',
                       b'{"jsonrpc":"2.0","method":"notifications/cancelled","params":{"requestId":1}}\n',
                       b'{"jsonrpc":"2.0","method":"quelque/chose/d/inconnu"}\n',
                       b'{"jsonrpc":"2.0","method":"ping"}\n',  # même `ping` : sans `id`, c'est une notification
                       b'{"jsonrpc":"2.0","method":"tools/call","params":{"name":"coffre_etat"}}\n'):
            with self.subTest(octets=octets):
                self.assertEqual(self.brut(octets), [])
        self.assertEqual(self.b.lanceur.appels, [], "une notification n'exécute aucun outil")

    def test_une_reponse_du_client_est_ignoree(self):
        self.assertEqual(self.brut(b'{"jsonrpc":"2.0","id":5,"result":{}}\n'), [])

    def test_l_id_est_rendu_tel_quel(self):
        for id_ in (0, 7, "abc", "é", 2 ** 40):
            with self.subTest(id=id_):
                (m,) = self.brut(json.dumps({"jsonrpc": "2.0", "id": id_, "method": "ping"}).encode() + b"\n")
                self.assertEqual(m["id"], id_)

    def test_stdout_est_de_l_ascii_une_ligne_par_message(self):
        # U+2028 / U+0085 / emoji / « é » dans un RÉSULTAT d'outil : échappés, jamais bruts, jamais une ligne coupée.
        self.b.lanceur.repondre(("nord", "cle"), 0, "a b\u0085c é🔑\n".encode("utf-8"))
        r = self.b.resultat("coffre_lire", {"service": "nord", "champ": "cle"})
        self.assertEqual(texte(r), "a b\u0085c é🔑", "le client reçoit la valeur exacte, une fois décodé")
        brut = self.b.sortie.getvalue()
        brut.decode("ascii")
        self.assertIn(b"\\u2028", brut)
        self.assertEqual(brut.count(b"\n"), len([l for l in brut.split(b"\n") if l]), "un message par ligne")
        for ligne in brut.split(b"\n"):
            if ligne:
                json.loads(ligne)

    def test_ligne_trop_longue_refusee_puis_le_serveur_continue(self):
        self.b.entree.write(b'{"jsonrpc":"2.0","id":1,"method":"x","params":{"a":"' + b"A" * (LIGNE_MAX + 100) + b'"}}\n'
                            b'{"jsonrpc":"2.0","id":2,"method":"ping"}\n')
        self.b.entree.seek(0)
        self.b.serveur.boucle()
        msgs = self.b.messages()
        self.assertEqual([m.get("error", {}).get("code") for m in msgs], [-32600, None])
        self.assertEqual(msgs[1], {"jsonrpc": "2.0", "id": 2, "result": {}})

    def test_ligne_de_la_taille_maximale_est_servie(self):
        remplissage = LIGNE_MAX - len(b'{"jsonrpc":"2.0","id":1,"method":"ping","params":{"a":""}}')
        ligne = b'{"jsonrpc":"2.0","id":1,"method":"ping","params":{"a":"' + b"A" * remplissage + b'"}}'
        self.assertEqual(len(ligne), LIGNE_MAX)
        self.b.entree.write(ligne + b"\n")
        self.b.entree.seek(0)
        self.b.serveur.boucle()
        self.assertEqual(self.b.messages(), [{"jsonrpc": "2.0", "id": 1, "result": {}}])

    def test_derniere_ligne_sans_fin_de_ligne_et_lignes_vides(self):
        self.b.entree.write(b'\n\n{"jsonrpc":"2.0","id":3,"method":"ping"}')
        self.b.entree.seek(0)
        self.assertEqual(self.b.serveur.boucle(), 0)
        self.assertEqual(self.b.messages(), [{"jsonrpc": "2.0", "id": 3, "result": {}}])

    def test_traitement_sequentiel_dans_l_ordre(self):
        self.b.entree.write(b"".join(json.dumps({"jsonrpc": "2.0", "id": i, "method": "ping"}).encode() + b"\n"
                                     for i in range(1, 6)))
        self.b.entree.seek(0)
        self.b.serveur.boucle()
        self.assertEqual([m["id"] for m in self.b.messages()], [1, 2, 3, 4, 5])

    def test_un_bogue_d_outil_ne_tue_pas_le_serveur_ni_ne_fuit(self):
        def boum(*_a, **_k):
            raise RuntimeError("SENTINELLE-DANS-UNE-EXCEPTION")
        self.b.serveur.catalogue.moteur.lancer = boum
        (m,) = self.b.appeler("coffre_services", {})
        self.assertEqual(m["error"]["code"], -32603)
        self.assertNotIn("SENTINELLE", json.dumps(m))
        self.assertNotIn("SENTINELLE", self.b.erreur.getvalue(), "stderr ne cite que le TYPE de l'exception")
        self.assertEqual(self.b.requete("ping")[0]["result"], {})


class TestGatingParVersion(unittest.TestCase):
    def outil(self, version, nom="coffre_services"):
        b = Banc([moi()], version=version)
        tools = b.requete("tools/list")[0]["result"]["tools"]
        return {t["name"]: t for t in tools}[nom]

    def test_champs_selon_la_version(self):
        for version, annotations, titre, sortie in (("2024-11-05", False, False, False), ("2025-03-26", True, False, False),
                                                    ("2025-06-18", True, True, True), ("2025-11-25", True, True, True)):
            with self.subTest(version=version):
                t = self.outil(version)
                self.assertEqual(("annotations" in t, "title" in t, "outputSchema" in t), (annotations, titre, sortie))
                self.assertFalse(t["inputSchema"]["additionalProperties"], "inputSchema strict à toutes les versions")

    def test_structured_content_seulement_des_2025_06_18(self):
        for version, attendu in (("2024-11-05", False), ("2025-03-26", False), ("2025-06-18", True), ("2025-11-25", True)):
            with self.subTest(version=version):
                b = Banc([moi()], version=version)
                b.lanceur.repondre(("services",), 0, b"nord\n")
                r = b.resultat("coffre_services", {})
                self.assertEqual("structuredContent" in r, attendu)
                self.assertIn("nord", texte(r), "le texte porte toujours l'information")

    def test_une_erreur_d_outil_n_a_pas_de_structured_content(self):
        b = Banc([moi()])
        b.lanceur.repondre(("services",), 3, b"", b"connexion")
        r = b.resultat("coffre_services", {})
        self.assertTrue(r["isError"])
        self.assertNotIn("structuredContent", r)


class TestListeChangee(unittest.TestCase):
    def test_revocation_vue_au_prochain_appel_apres_60_s(self):
        b = Banc([moi(capacites=("lire:infra",)), moi(actif=False, capacites=())])
        self.assertEqual(b.lister(), ["coffre_etat", "coffre_services", "coffre_champs", "coffre_lire", "coffre_2fa"])
        self.assertEqual(b.lectures, 1)
        b.lanceur.repondre(("services",), 0, b"nord\n")
        b.horloge.avancer(30)
        self.assertFalse(b.resultat("coffre_services", {})["isError"], "moins de 60 s : l'état connu sert")
        self.assertEqual(b.lectures, 1, "pas de relecture avant l'intervalle")
        b.horloge.avancer(31)
        messages = b.appeler("coffre_services", {})
        self.assertEqual(b.lectures, 2)
        self.assertEqual(len(messages), 2)
        self.assertTrue(messages[0]["result"]["isError"], "l'appel qui découvre la révocation est refusé")
        self.assertIn("capacité", texte(messages[0]["result"]))
        self.assertEqual(messages[1], {"jsonrpc": "2.0", "method": "notifications/tools/list_changed"},
                         "la notification vient APRÈS la réponse")
        self.assertEqual(b.lanceur.argv(), [("services",)], "l'appel refusé n'a lancé aucune CLI")
        self.assertEqual(b.lister(), ["coffre_etat"])

    def test_tools_list_relit_toujours_et_la_premiere_lecture_ne_change_rien(self):
        b = Banc([moi(capacites=("lire:infra", "ecrire:infra")), moi(capacites=("lire:infra",))])
        self.assertEqual(len(b.requete("tools/list")), 1, "première lecture : pas de notification")
        messages = b.requete("tools/list")
        self.assertEqual(len(messages), 1, "le résultat de tools/list porte déjà le changement : pas de notification en plus")
        self.assertNotIn("coffre_ecrire", [t["name"] for t in messages[0]["result"]["tools"]])
        self.assertEqual(b.lectures, 2, "chaque tools/list relit, sans attendre 60 s")

    def test_coffre_etat_relit_toujours(self):
        b = Banc([moi(capacites=("lire:infra", "journal")), moi(capacites=("lire:infra",))])
        b.lister()
        self.assertEqual(b.lectures, 1)
        messages = b.appeler("coffre_etat", {})
        self.assertEqual(b.lectures, 2)
        self.assertNotIn("journal", messages[0]["result"]["structuredContent"]["capacites"])
        self.assertEqual(messages[1]["method"], "notifications/tools/list_changed")

    def test_sans_changement_pas_de_notification(self):
        b = Banc([moi()])
        b.lister()
        b.horloge.avancer(500)
        b.lanceur.repondre(("services",), 0, b"x\n")
        self.assertEqual(len(b.appeler("coffre_services", {})), 1)
        self.assertEqual(b.lectures, 2, "relu (état périmé), inchangé, donc muet")


class TestExecutable(unittest.TestCase):
    """Le VRAI `cli/coffre-mcp`, derrière une fausse CLI : la commande de validation du brief."""

    def setUp(self):
        self.dossier = tempfile.mkdtemp(prefix="coffre-mcp-banc-")
        self.addCleanup(shutil.rmtree, self.dossier, True)
        self.faux = os.path.join(self.dossier, "coffre")
        with open(self.faux, "w") as f:
            f.write("#!/bin/sh\n"
                    'if [ "$1 $2" = "appareils moi" ]; then\n'
                    "  printf '%s\\n' '{\"adopte\":true,\"nom\":\"portable\",\"actif\":true,\"capacites\":[\"journal\",\"lire:infra\"]}'\n"
                    "  exit 0\nfi\nexit 9\n")
        os.chmod(self.faux, 0o755)

    def lancer(self, lignes, *options, borne=60):
        entree = "".join(json.dumps(l) + "\n" for l in lignes).encode()
        env = {"PATH": "/usr/bin:/bin", "HOME": self.dossier}
        return subprocess.run([LANCEUR, "--coffre", self.faux] + list(options), input=entree, capture_output=True, env=env,
                              timeout=borne)

    ECHANGE = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
               {"jsonrpc": "2.0", "method": "notifications/initialized"},
               {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}]

    def test_validation_du_brief_deux_reponses_valides_et_outils_selon_les_capacites(self):
        r = self.lancer(self.ECHANGE)
        self.assertEqual(r.returncode, 0, r.stderr)
        lignes = [json.loads(l) for l in r.stdout.decode("ascii").splitlines()]
        self.assertEqual([l["id"] for l in lignes], [1, 2], "deux réponses, aucune pour la notification")
        noms = [t["name"] for t in lignes[1]["result"]["tools"]]
        self.assertEqual(noms, ["coffre_etat", "coffre_services", "coffre_champs", "coffre_lire", "coffre_2fa", "coffre_journal"])

    def test_capacites_ne_fait_que_restreindre_apres_adoption(self):
        r = self.lancer(self.ECHANGE, "--capacites", "journal,ecrire:infra,autoriser")
        noms = [t["name"] for t in json.loads(r.stdout.decode().splitlines()[1])["result"]["tools"]]
        self.assertEqual(noms, ["coffre_etat", "coffre_journal"], "registre ∩ option : ni ecrire:infra ni autoriser")

    def test_option_inconnue_ou_capacite_inconnue_rend_2_sans_rien_sur_stdout(self):
        for options in (("--bidon",), ("--capacites", "lire:infra,tout"), ("--capacites",), ("--cap", "journal")):
            with self.subTest(options=options):
                r = self.lancer([], *options)
                self.assertEqual(r.returncode, 2)
                self.assertEqual(r.stdout, b"")
                self.assertNotIn(b"Traceback", r.stderr)

    def test_fin_d_entree_rend_0_et_cli_introuvable_ne_fait_pas_tomber_le_serveur(self):
        entree = "".join(json.dumps(l) + "\n" for l in self.ECHANGE).encode()
        r = subprocess.run([LANCEUR, "--coffre", os.path.join(self.dossier, "absent")], input=entree, capture_output=True,
                           env={"PATH": "/usr/bin:/bin"}, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        noms = [t["name"] for t in json.loads(r.stdout.decode().splitlines()[1])["result"]["tools"]]
        self.assertEqual(noms, ["coffre_etat"], "état illisible : fermé par défaut, seul l'outil d'état reste")

    def test_executable_et_interpreteur_epingle(self):
        self.assertTrue(os.access(LANCEUR, os.X_OK))
        with open(LANCEUR) as f:
            self.assertEqual(f.readline(), "#!/usr/bin/python3 -I\n")

    def test_la_cli_voisine_par_defaut(self):
        from coffre_mcp.principal import coffre_voisin
        self.assertEqual(os.path.realpath(coffre_voisin()), os.path.realpath(os.path.join(RACINE_CLI, "coffre")))
        self.assertTrue(os.access(coffre_voisin(), os.X_OK))

    def test_aide(self):
        r = subprocess.run([LANCEUR, "--help"], capture_output=True, env={"PATH": "/usr/bin:/bin"}, timeout=30)
        self.assertEqual(r.returncode, 0)
        self.assertIn(b"--capacites", r.stdout)


if __name__ == "__main__":
    unittest.main()
