"""Parité doublure ↔ service RÉEL : les MÊMES requêtes, envoyées d'un côté au vrai portier (bash,
curl) et au vrai service (uvicorn), de l'autre au faux ssh de la doublure sur une COPIE miroir du
même dépôt, doivent rendre la même chose : code de sortie du portier, statut HTTP, et les champs du
corps que la CLI lit ou qu'API.md fixe (`erreur`, `operation`, `actuel`, `version_actuelle`,
`magasin_existant`, le `detail` d'un `lot_invalide`, les empreintes de blob, la tête).

Chaque cas est un ÉCART TROUVÉ le 2026-09-28 (lecture croisée de service/ et deploy/ contre la
doublure), aligné sur le réel — et sa reproduction minimale. Les deux mondes partent du même état
(la copie est refaite avant chaque cas) ; un seul banc rend TOUS les cas divergents d'un coup.

Mode service réel seulement : sans le réel, il n'y a rien à comparer.
"""
import base64
import contextlib
import datetime
import json
import os
import shutil
import subprocess
import tempfile
import unittest

from tests.outillage import (AGE, APPAREIL, BancCoffre, DOUBLURE, GIT, Monde, PYTHON, generer_cle,
                             seulement_en_mode_reel)

import coffre_identite as ci  # noqa: E402  (lib/identite : chemin posé par l'outillage)

FAUX_SSH = os.path.join(DOUBLURE, "faux_ssh.py")
PUBLIER = os.path.join(DOUBLURE, "publier_cles.py")
B64_MAX = 4 * ((64 * 1024 + 2) // 3)
ENV_GIT = {"PATH": "/usr/bin:/bin", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}
CHAMPS_LUS = ("erreur", "operation", "actuel", "version_actuelle", "magasin_existant")


def horodatage_ms(t: datetime.datetime) -> str:
    """Le `ts` du journal (API § 5) : UTC, millisecondes, `Z` — celui que le service sait relire en `depuis`."""
    return t.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ" % (t.microsecond // 1000)


def _reponse(r: subprocess.CompletedProcess):
    if r.returncode != 0:
        return {"code": r.returncode}
    d = json.loads(r.stdout)
    return {"code": 0, "statut": d["statut"], "corps": d["corps"]}


def _admin(r: subprocess.CompletedProcess) -> dict:
    """L'opération d'administration : son code de sortie, et les empreintes publiées."""
    if r.returncode != 0:
        return {"code": r.returncode}
    return {"code": 0, "versions": json.loads(r.stdout)["versions"]}


def _comparable(rep: dict, tete: str) -> dict:
    """Ce qui doit être identique des deux côtés. Un `commit` de succès diffère par sa DATE (le
    réel date sous son verrou, la doublure à son horloge) : on n'en garde que « = la tête » ou non."""
    if rep["code"] != 0:
        return rep
    corps = rep["corps"] or {}
    if rep["statut"] >= 400:
        garde = {k: corps[k] for k in CHAMPS_LUS if k in corps}
        if corps.get("erreur") == "lot_invalide":
            garde["detail"] = corps.get("detail")
        return {"statut": rep["statut"], "corps": garde}
    garde = {k: v for k, v in corps.items() if k != "commit"}
    if "commit" in corps:
        garde["commit=tete"] = corps["commit"] == tete
    return {"statut": rep["statut"], "corps": garde}


class _Parite(BancCoffre):
    """Les deux côtés et la matière ; aucun banc ici (les classes filles en portent)."""

    # ── les deux côtés ──────────────────────────────────────────────────────────────────────

    def reel(self, methode: str, route: str, corps: bytes = b""):
        r = subprocess.run([os.path.join(self.m.bin, "ssh"), "root@doublure.invalid", "api", methode, route],
                           input=corps, capture_output=True, timeout=300)
        return _reponse(r)

    @contextlib.contextmanager
    def copie_doublure(self, actifs=(APPAREIL,)):
        """Une copie MIROIR du dépôt réel, dans l'état de l'instant, et la configuration de la
        doublure qui la sert : les deux côtés partent du même état, et le réel n'est pas touché."""
        copie = tempfile.mkdtemp(prefix="parite-", dir=self.m.racine)  # dans le monde : fermé avec lui
        try:
            depot = os.path.join(copie, "depot.git")
            subprocess.run([GIT, "clone", "--quiet", "--mirror", self.m.depot_serveur, depot], check=True,
                           capture_output=True, env=ENV_GIT)
            conf = os.path.join(copie, "doublure.json")
            with open(conf, "w") as f:
                json.dump({"depot": depot, "appareil": APPAREIL, "appareils_actifs": list(actifs),
                           "journal_argv": os.path.join(copie, "argv.log"), "scenario": os.path.join(copie, "aucun.json"),
                           "git": GIT, "depot_distant": "/coffre/depot.git"}, f)
            yield conf
        finally:
            shutil.rmtree(copie, ignore_errors=True)

    def doublure(self, methode: str, route: str, corps: bytes = b"", actifs=(APPAREIL,)):
        with self.copie_doublure(actifs) as conf:
            return _reponse(subprocess.run([PYTHON, FAUX_SSH, conf, "root@doublure.invalid", "api", methode, route],
                                           input=corps, capture_output=True, timeout=300))

    def _des_deux_cotes(self, actifs, cote_doublure, cote_reel):
        d = cote_doublure()
        if actifs != (APPAREIL,):
            self.m.ecrire_cales(actifs)  # le réel relit appareils.json à chaque requête
        try:
            return d, cote_reel()
        finally:
            if actifs != (APPAREIL,):
                self.m.ecrire_cales()

    def comparer(self, cas):
        """`cas` : [(nom, méthode, route, corps, actifs)]. Rend la liste des écarts, tous à la fois."""
        ecarts = []
        for nom, methode, route, corps, actifs in cas:
            tete = self.m.depot_serveur_obj().tete() or ""
            d, r = self._des_deux_cotes(actifs, lambda: self.doublure(methode, route, corps, actifs),
                                        lambda: self.reel(methode, route, corps))
            cd, cr = _comparable(d, tete), _comparable(r, tete)
            if cd != cr:
                ecarts.append("%s\n      réel     : %s\n      doublure : %s" % (nom, cr, cd))
        return ecarts

    def comparer_admin(self, cas):
        """`cas` : [(nom, entrée, actifs)] — `coffre-service ecrire-cles` contre `publier_cles.py`."""
        ecarts = []
        for nom, entree, actifs in cas:
            def cote_doublure():
                with self.copie_doublure(actifs) as conf:
                    return _admin(subprocess.run([PYTHON, PUBLIER, conf], input=entree, capture_output=True, timeout=300))
            d, r = self._des_deux_cotes(actifs, cote_doublure, lambda: _admin(
                self.m.admin_service("ecrire-cles", "--appareil", APPAREIL, entree=entree)))
            if d != r:
                ecarts.append("%s\n      réel     : %s\n      doublure : %s" % (nom, r, d))
        return ecarts

    def cles(self, *fiches) -> bytes:
        """L'entrée d'`ecrire-cles` : (chemin, contenu, version attendue)…"""
        return json.dumps({"fichiers": {c: {"contenu_b64": base64.b64encode(b).decode(), "version_attendue": v}
                                        for c, b, v in fiches}}).encode()

    # ── matière : de vraies opérations, chiffrées par la CLI pour les destinataires épinglés ──

    def put(self, champ: str, **changer):
        o = self.m.op_secret("nord", champ, "v-" + champ).json()
        o.update(changer)
        return o

    @staticmethod
    def corps_put(o: dict, **extra) -> bytes:
        d = {k: o[k] for k in ("age_b64", "version_attendue", "destinataires_version")}
        d.update(extra)
        return json.dumps(d).encode()

    @staticmethod
    def route(o: dict) -> str:
        return "/v1/entrees/%s/%s" % (o["magasin"], o["id"])


@seulement_en_mode_reel("il faut le service réel pour comparer")
class PariteDoublure(_Parite):

    def test_memes_reponses(self):
        a, b = self.put("a"), self.put("b")
        lot = lambda *ops: json.dumps({"operations": list(ops)}).encode()  # noqa: E731
        vieux = dict(a, version_attendue="0" * 40)
        perime = dict(b, destinataires_version="1" * 40)
        suppr = {"op": "delete", "magasin": "infra", "id": a["id"], "version_attendue": "2" * 40}
        # une entrée écrite, pour les cas « mêmes octets »
        self.assertCode(self.m.ajouter("nord", "ecrit", "v"), 0)
        id_ecrit = self.m.id_secret("nord", "ecrit")
        sha = self.m.blob_serveur(ci.chemin("infra", id_ecrit))
        memes = {"age_b64": base64.b64encode(self.m.depot_serveur_obj().lire(sha)).decode(), "version_attendue": sha,
                 "destinataires_version": self.m.blob_serveur("infra/.age-recipients")}
        route_ecrit = "/v1/entrees/infra/" + id_ecrit
        double = b'{"age_b64": "%s", "version_attendue": "absent", "version_attendue": "absent", ' \
                 b'"destinataires_version": "%s"}' % (a["age_b64"].encode(), a["destinataires_version"].encode())
        grand = b'{"operations": [' + b" " * (16 * 1024 * 1024) + b"]}"
        R = (APPAREIL,)
        ecarts = self.comparer([
            # a — ordre des contrôles dans un lot : les étapes 4 à 7 PAR opération (réel), pas par étape
            ("a · lot : version fautive (op 0) avant destinataires périmés (op 1)", "POST", "/v1/lots",
             lot(vieux, perime), R),
            # c — le doublon porte `operation` (API.md), et c'est la SECONDE occurrence de l'id
            ("c1 · doublon inter-magasins : operation portée", "POST", "/v1/lots",
             lot(a, dict(a, magasin="perso")), R),
            ("c2 · doublon triple : la seconde occurrence", "POST", "/v1/lots",
             lot(suppr, dict(a, magasin="perso"), suppr), R),
            # d — `age_b64` : chaîne, longueur bornée AVANT tout décodage, après les versions
            ("d1 · age_b64 trop long et illisible ⇒ 413 avant décodage", "PUT", self.route(a),
             self.corps_put(a).replace(a["age_b64"].encode(), b"!" * (B64_MAX + 1)), R),
            ("d2 · age_b64 non chaîne ⇒ requete_invalide", "PUT", self.route(a),
             json.dumps({"age_b64": 12, "version_attendue": "absent",
                         "destinataires_version": a["destinataires_version"]}).encode(), R),
            ("d3 · destinataires_version hors forme avant age_b64 illisible", "PUT", self.route(a),
             json.dumps({"age_b64": "!!!", "version_attendue": "absent", "destinataires_version": "x"}).encode(), R),
            # m — un corps PUT ne porte QUE ses clés : la route ne les écrase pas
            ("m · clé de route dans le corps ⇒ refusée", "PUT", self.route(a), self.corps_put(a, magasin="infra"), R),
            # n — JSON strict
            ("n · clé en double ⇒ refusée", "PUT", self.route(a), double, R),
            # j — au-delà de 16 Mio, c'est le SERVICE qui juge (le portier relaie 16 Mio + 1 octet)
            ("j1 · lot de plus de 16 Mio ⇒ lot_invalide/trop_grand", "POST", "/v1/lots", grand, R),
            ("j2 · PUT de plus de 16 Mio ⇒ 413", "PUT", self.route(a), grand, R),
            # k — /v1/journal : l'alphabet du portier, puis la date lue par le service
            ("k1 · depuis hors alphabet du portier ⇒ 77", "GET", "/v1/journal?depuis=a&b=c", b"", R),
            ("k2 · depuis vide ⇒ 77", "GET", "/v1/journal?depuis=", b"", R),
            ("k3 · depuis sans fuseau ⇒ 400", "GET", "/v1/journal?depuis=2026-09-28T00:00:00", b"", R),
            ("k4 · depuis illisible ⇒ 400", "GET", "/v1/journal?depuis=hier", b"", R),
            ("k5 · depuis avec + non encodé ⇒ espace ⇒ 400", "GET", "/v1/journal?depuis=2026-09-28T00:00:00+00:00", b"", R),
            # contrôles : mêmes réponses AVANT l'alignement (le banc doit savoir dire « pareil »)
            ("ctl · mêmes octets ⇒ 200, commit = tête", "PUT", route_ecrit, json.dumps(memes).encode(), R),
            ("ctl · DELETE absent ⇒ 400", "DELETE", self.route(a), b'{"version_attendue": "absent"}', R),
            ("ctl · DELETE inexistant ⇒ 409 absent", "DELETE", self.route(a), b'{"version_attendue": "%s"}' % (b"3" * 40), R),
            ("ctl · appareil inactif ⇒ 403", "GET", "/v1/etat", b"", ()),
            ("ctl · route hors liste ⇒ 77", "PUT", "/v1/entrees/perso/zz", b"{}", R),
            ("ctl · etat", "GET", "/v1/etat", b"", R),
            ("ctl · version périmée ⇒ 409", "PUT", route_ecrit, self.corps_put(dict(memes, version_attendue="4" * 40)), R),
        ])
        self.assertEqual(ecarts, [], "écart réel ↔ doublure :\n  " + "\n  ".join(ecarts))

    def test_administration_memes_codes(self):
        """L'opération d'administration de la cérémonie : mêmes refus, mêmes codes de sortie
        (2 : entrée refusée, 1 : état refusé), mêmes empreintes publiées."""
        def lire(c):
            return self.m.depot_serveur_obj().lire(self.m.blob_serveur(c))
        v = self.m.blob_serveur
        rec = "perso/.age-recipients"
        infra = lire("infra/.age-recipients")
        n = len([l for l in infra.decode().splitlines() if l.strip() and not l.startswith("#")])
        publiques = [generer_cle()[1] for _ in range(n + 1)]
        trop = subprocess.run([AGE] + [x for p in publiques for x in ("-r", p)], input=b"x", capture_output=True,
                              check=True).stdout  # n + 1 stanzas pour n destinataires
        R = (APPAREIL,)
        ecarts = self.comparer_admin([
            ("A1 · appareil inactif ⇒ 2", self.cles((rec, lire(rec), v(rec))), ()),
            ("A2 · JSON illisible ⇒ 2", b"{", R),
            ("A3 · chemin non admis ⇒ 2", self.cles(("infra/autre", b"x", "absent")), R),
            ("A4 · version attendue fausse ⇒ 1", self.cles((rec, lire(rec), "0" * 40)), R),
            ("A5 · infra change sans cles/secret.age rechiffré ⇒ 1",
             self.cles(("infra/.age-recipients", infra + publiques[0].encode() + b"\n", v("infra/.age-recipients"))), R),
            ("A6 · cles/secret.age ≠ types d'infra ⇒ 1", self.cles(("cles/secret.age", trop, v("cles/secret.age"))), R),
            ("A7 · mêmes octets ⇒ 0", self.cles((rec, lire(rec), v(rec))), R),
        ])
        self.assertEqual(ecarts, [], "écart réel ↔ doublure (administration) :\n  " + "\n  ".join(ecarts))

    def test_upload_pack_en_protocole_v0(self):
        """l — la lecture git : le client (git) demande le protocole v2 par `GIT_PROTOCOL`, que le
        vrai sshd ne transmet pas (aucun AcceptEnv sur le serveur) : le portier sert du v0. La doublure
        faisait passer l'environnement du client, donc du v2 — une autre négociation que la prod."""
        commande = "git-upload-pack '/coffre/depot.git'"
        env = {"PATH": "/usr/bin:/bin", "GIT_PROTOCOL": "version=2"}

        def protocole(r):
            self.assertEqual(r.returncode, 0, r.stderr.decode(errors="replace")[-400:])
            return "v2" if r.stdout.startswith(b"000eversion 2") else "v0"
        with self.copie_doublure() as conf:
            d = protocole(subprocess.run([PYTHON, FAUX_SSH, conf, "root@doublure.invalid", commande],
                                         input=b"0000", capture_output=True, env=env, timeout=120))
        r = protocole(subprocess.run([os.path.join(self.m.bin, "ssh"), "root@doublure.invalid", commande],
                                     input=b"0000", capture_output=True, env=env, timeout=120))
        self.assertEqual((r, d), ("v0", "v0"), "l · upload-pack : protocole (réel, doublure)")

    def test_upload_pack_refuse_a_un_appareil_inactif(self):
        """u — la garde de b771a3a : le portier ne sert `upload-pack` qu'à un appareil ACTIF. Un
        appareil retiré lisait tout l'historique (l'API le refusait déjà, upload-pack non)."""
        commande = "git-upload-pack '/coffre/depot.git'"
        with self.copie_doublure(actifs=()) as conf:
            d = subprocess.run([PYTHON, FAUX_SSH, conf, "root@doublure.invalid", commande],
                               input=b"0000", capture_output=True, timeout=120)
        self.m.ecrire_cales(())
        try:
            r = subprocess.run([os.path.join(self.m.bin, "ssh"), "root@doublure.invalid", commande],
                               input=b"0000", capture_output=True, timeout=120)
        finally:
            self.m.ecrire_cales()
        self.assertEqual((r.returncode, d.returncode), (77, 77), "u · upload-pack, appareil inactif (réel, doublure)")
        for cote, sortie in (("réel", r), ("doublure", d)):
            self.assertEqual(sortie.stdout, b"", "%s : rien ne doit être servi" % cote)
            self.assertRegex(sortie.stderr.decode(), r"(?m)^portier : .+ — refusé$", "%s : forme du refus" % cote)

    def test_journal_memes_evenements(self):
        """Depuis P7 une commande de la CLI lit `/v1/journal` (`coffre journal-service`, outil MCP `coffre_journal`) : la
        doublure tient donc un vrai journal (API § 5), et la MÊME suite de requêtes — succès, refus de forme, de
        version, de lot, borne de corps, appareil refusé — doit y laisser les mêmes événements que dans le service
        réel. Comparés : appareil, action, magasin, id8, statut, version (empreinte de blob), et « a un commit » ;
        `ts` et l'empreinte du commit diffèrent par la date (leur FORME et l'ordre sont vérifiés à part)."""
        a, b, c = self.put("ja"), self.put("jb"), self.put("jc")
        lot = lambda *ops: json.dumps({"operations": list(ops)}).encode()  # noqa: E731
        grand = b'{"age_b64": "' + b"A" * (16 * 1024 * 1024) + b'"}'
        suite = [  # (nom, méthode, route, corps) ; `{sha}` = le blob de `a` posé à l'étape 1 (déterministe : mêmes octets)
            ("1 · création", "PUT", self.route(a), self.corps_put(a)),
            ("2 · mêmes octets ⇒ inchange", "PUT", self.route(a), "{mêmes}"),
            ("3 · existe déjà ⇒ version", "PUT", self.route(a), self.corps_put(a)),
            ("4 · JSON illisible ⇒ requete_invalide, cible saine", "PUT", self.route(a), b"{"),
            ("5 · DELETE sans version ⇒ requete_invalide", "DELETE", self.route(a), b'{"version_attendue": "absent"}'),
            ("6 · lot de deux écritures", "POST", "/v1/lots", lot(*[
                {"op": "put", "magasin": o["magasin"], "id": o["id"], "age_b64": o["age_b64"], "version_attendue": "absent",
                 "destinataires_version": o["destinataires_version"]} for o in (b, c)])),
            ("7 · lot refusé : l'opération fautive est nommée", "POST", "/v1/lots", lot(
                {"op": "put", "magasin": "infra", "id": a["id"], "age_b64": a["age_b64"], "version_attendue": "0" * 40,
                 "destinataires_version": a["destinataires_version"]},
                {"op": "put", "magasin": "infra", "id": b["id"], "age_b64": b["age_b64"], "version_attendue": "absent",
                 "destinataires_version": "1" * 40})),
            ("8 · lot vide ⇒ lot_invalide, sans cible", "POST", "/v1/lots", lot()),
            ("9 · corps de plus de 16 Mio ⇒ trop_grand, sans cible", "PUT", self.route(a), grand),
            ("10 · suppression", "DELETE", self.route(a), "{sha}"),
        ]
        depuis = horodatage_ms(datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(seconds=1))
        sha_a = None
        with self.copie_doublure() as conf:
            for nom, methode, route, corps in suite:
                if corps == "{mêmes}":
                    corps = json.dumps({"age_b64": a["age_b64"], "version_attendue": sha_a,
                                        "destinataires_version": a["destinataires_version"]}).encode()
                elif corps == "{sha}":
                    corps = json.dumps({"version_attendue": sha_a}).encode()
                d = _reponse(subprocess.run([PYTHON, FAUX_SSH, conf, "root@doublure.invalid", "api", methode, route],
                                            input=corps, capture_output=True, timeout=300))
                r = self.reel(methode, route, corps)
                self.assertEqual((d["statut"], (d["corps"] or {}).get("erreur")), (r["statut"], (r["corps"] or {}).get("erreur")),
                                 "%s : même réponse" % nom)
                if nom.startswith("1 "):
                    sha_a = r["corps"]["version"]
            # 11 · appareil refusé : le service journalise `lecture`/`appareil_refuse` AVANT de répondre 403
            self._actifs_de(conf, ())
            self.m.ecrire_cales(())
            try:
                d = _reponse(subprocess.run([PYTHON, FAUX_SSH, conf, "root@doublure.invalid", "api", "GET", "/v1/etat"],
                                            input=b"", capture_output=True, timeout=300))
                r = self.reel("GET", "/v1/etat")
            finally:
                self.m.ecrire_cales()
                self._actifs_de(conf, (APPAREIL,))
            self.assertEqual((d["statut"], r["statut"]), (403, 403))
            route_journal = "/v1/journal?depuis=" + depuis
            d = _reponse(subprocess.run([PYTHON, FAUX_SSH, conf, "root@doublure.invalid", "api", "GET", route_journal],
                                        input=b"", capture_output=True, timeout=300))
        r = self.reel("GET", route_journal)
        self.assertEqual((d["statut"], r["statut"]), (200, 200))

        def normaliser(evenements):
            for e in evenements:
                self.assertEqual(list(e), ["ts", "appareil", "action", "magasin", "id8", "version", "commit", "statut"])
                self.assertRegex(e["ts"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")
            self.assertEqual([e["ts"] for e in evenements], sorted(e["ts"] for e in evenements), "ordre chronologique")
            return [{**{k: e[k] for k in ("appareil", "action", "magasin", "id8", "version", "statut")},
                     "a_un_commit": e["commit"] is not None} for e in evenements]
        reel, doublure = normaliser(r["corps"]["evenements"]), normaliser(d["corps"]["evenements"])
        self.assertTrue(reel, "le réel journalise la suite : liste non vide attendue")
        self.assertEqual(doublure, reel, "événements de journal : doublure ↔ réel")
        self.assertIn({"appareil": APPAREIL, "action": "lecture", "magasin": None, "id8": None, "version": None,
                       "statut": "appareil_refuse", "a_un_commit": False}, reel, "contrôle : le refus d'identité est bien dans la suite")

    @staticmethod
    def _actifs_de(conf: str, actifs) -> None:
        with open(conf) as f:
            d = json.load(f)
        d["appareils_actifs"] = list(actifs)
        with open(conf, "w") as f:
            json.dump(d, f)

    def test_arbre_hors_format(self):
        """t — un arbre qui viole FORMAT § 1 (un id dans deux magasins, posé par un serveur
        compromis) : le réel refuse de le servir (500 etat_invalide), la doublure aussi."""
        a = self.put("t")
        blob = base64.b64decode(a["age_b64"])
        self.m.commit_serveur({ci.chemin("infra", a["id"]): blob, ci.chemin("perso", a["id"]): blob})
        self.assertEqual(self.comparer([("t · id dans deux magasins ⇒ 500 etat_invalide", "GET", "/v1/etat", b"",
                                         (APPAREIL,))]), [])
        self.assertEqual(self.reel("GET", "/v1/etat")["statut"], 500)

    def test_arbre_avec_chaine_d_autorites(self):
        """t — les fichiers d'autorité (FORMAT § 11) sont DANS le format : le réel sert l'arbre, la doublure aussi.
        Écart trouvé en P3 : la doublure les classait hors format et rendait tout le dépôt en 500."""
        self.put("t")
        self.m.commit_serveur({"cles/autorites.json": b"{}\n", "cles/registre.json": b"{}\n",
                               "cles/registre.json.sig": b"sig\n", "cles/transitions/1.json": b"{}\n",
                               "cles/transitions/1.json.sig": b"sig\n",
                               "cles/site.age": b"site\n"})  # FORMAT § 12 : un fichier de clés, pas un chemin inconnu
        self.assertEqual(self.comparer([("t · chaîne d'autorités et site.age dans l'arbre ⇒ servi", "GET", "/v1/etat", b"",
                                         (APPAREIL,))]), [])
        self.assertEqual(self.reel("GET", "/v1/etat")["statut"], 200, "contrôle : le réel sert bien cet arbre")


@seulement_en_mode_reel("il faut le service réel pour comparer")
class PariteDoublureAvantCeremonie(_Parite):
    """b — avant la cérémonie, aucun `.age-recipients` : `actuel` vaut « absent », pas null."""

    def setUp(self):
        self.m = Monde(tempfile.mkdtemp(prefix="coffre-vierge-"))
        try:
            self.m.preparer()
            self.m.demarrer_service()
        except BaseException:
            self.m.fermer()
            raise

    def test_memes_reponses(self):
        faux = base64.b64encode(b"age-encryption.org/v1\n-> X25519 a\nb\n--- c\nd").decode()
        ecarts = self.comparer([
            ("b · destinataires absents ⇒ actuel « absent »", "PUT", "/v1/entrees/infra/" + "a" * 32,
             json.dumps({"age_b64": faux, "version_attendue": "absent", "destinataires_version": "1" * 40}).encode(),
             (APPAREIL,)),
            ("ctl · etat avant cérémonie ⇒ tête nulle", "GET", "/v1/etat", b"", (APPAREIL,)),
        ])
        self.assertEqual(ecarts, [], "écart réel ↔ doublure :\n  " + "\n  ".join(ecarts))

    def test_administration_memes_codes(self):
        publique = generer_cle()[1]
        ecarts = self.comparer_admin([
            ("A8 · un seul fichier sur un dépôt vide ⇒ 1 (il en manquerait quatre)",
             self.cles(("perso/.age-recipients", ("# banc\n%s\n" % publique).encode(), "absent")), (APPAREIL,)),
        ])
        self.assertEqual(ecarts, [], "écart réel ↔ doublure (administration) :\n  " + "\n  ".join(ecarts))


if __name__ == "__main__":
    unittest.main()
