"""`coffre sante-fuites` : contrôle Have I Been Pwned en k-anonymat (fuites.py, commandes.py).

Le VRAI HIBP n'est JAMAIS appelé : chaque banc lance sa propre DOUBLURE HTTP locale (le range API),
et `COFFRE_HIBP_BASE` la désigne. La doublure JOURNALISE les chemins reçus — c'est l'espion qui
prouve que seuls 5 caractères hexadécimaux partent (jamais le hash complet, jamais le mot de passe).

Ce que les bancs prouvent :
- un mot de passe connu fuité est détecté (le compte de fuites remonte) ;
- un mot de passe absent des fuites rend 0 ;
- une panne réseau rend un statut DISTINCT de « 0 fuite » (jamais « sûr » sur un échec) ;
- seuls 5 caractères partent (chemins de la doublure) ; l'en-tête `Add-Padding: true` est envoyé ;
- les préfixes sont DÉDUPLIQUÉS (un appel par préfixe distinct) ;
- le chemin perso passe par la lecture vérifiée (enclave/session) ;
- la forme JSON est stable, à clés fermées (comme test_dashboard), et sans aucune valeur ni hash.
"""
from __future__ import annotations

import hashlib
import http.server
import json
import os
import re
import threading
import time
import unittest

from tests.outillage import BancCoffre, ci

HEX32 = re.compile(r"[0-9a-f]{32}")
CLES_RAPPORT = {"cible", "total", "fuites", "erreurs", "repris", "entrees"}
CLES_ENTREE = {"id", "name", "username", "fuites", "statut", "verifie_le"}

# Mots de passe DISTINCTIFS : on peut ensuite affirmer qu'aucun d'eux (ni son SHA-1) ne fuit dans
# la sortie. Ce ne sont pas de vrais mots de passe fuités : la doublure décide, pas le vrai HIBP.
MDP_FUITE = "Xy!fuite-connue-2718"
MDP_SAIN = "Zq?jamais-vue-31415"
PADDING = ["%s:0" % ("0" * 35), "%s:0" % ("F" * 35), "%s:0" % ("A" * 35)]


def _prefixe_suffixe(mot: str):
    h = hashlib.sha1(mot.encode("utf-8")).hexdigest().upper()
    return h[:5], h[5:]


class ServeurHIBP:
    """Doublure locale du range API. `connus` : {préfixe(5 hex maj): {suffixe(35 hex maj): compte}}."""

    def __init__(self, connus, delai: float = 0.0):
        self.connus = connus
        self.chemins = []          # les chemins reçus, dans l'ordre (l'espion de l'URL)
        self.entetes_padding = []  # la valeur de l'en-tête Add-Padding par requête
        self.delai = delai         # temps de réponse simulé (s) : rend la simultanéité observable
        self.en_vol = 0
        self.max_en_vol = 0        # le plus grand nombre de requêtes servies EN MÊME TEMPS
        self._verrou = threading.Lock()
        serveur = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):  # aucune sortie parasite sur stderr du banc
                pass

            def do_GET(self):
                with serveur._verrou:
                    serveur.en_vol += 1
                    serveur.max_en_vol = max(serveur.max_en_vol, serveur.en_vol)
                try:
                    self._repondre()
                finally:
                    with serveur._verrou:
                        serveur.en_vol -= 1

            def _repondre(self):
                if serveur.delai:
                    time.sleep(serveur.delai)
                serveur.chemins.append(self.path)
                serveur.entetes_padding.append(self.headers.get("Add-Padding"))
                prefixe = self.path.rsplit("/", 1)[-1] if self.path.startswith("/range/") else ""
                lignes = ["%s:%d" % (s, c) for s, c in serveur.connus.get(prefixe, {}).items()] + PADDING
                corps = ("\r\n".join(lignes) + "\r\n").encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Content-Length", str(len(corps)))
                self.end_headers()
                self.wfile.write(corps)

        # La file d'attente d'écoute par défaut de socketserver est de 5 ; le client lance 16 appels
        # à la fois (`fuites.APPELS_PARALLELES`). Sous macOS un dépassement de file REMET LA
        # CONNEXION À ZÉRO (mesuré : 16 à 17 `ConnectionResetError` sur 24, file à 128 : 0), là où
        # Linux retransmet le SYN et réussit plus lentement. Ce défaut est celui de la DOUBLURE, pas
        # du client : une file au moins égale au parallélisme maximal rend le banc indépendant de l'OS.
        class Serveur(http.server.ThreadingHTTPServer):
            request_queue_size = 128

        self.httpd = Serveur(("127.0.0.1", 0), H)
        self.fil = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.fil.start()

    @property
    def base(self):
        return "http://127.0.0.1:%d" % self.httpd.server_address[1]

    def arreter(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class SanteFuitesPro(BancCoffre):
    def setUp(self):
        super().setUp()
        pf, sf = _prefixe_suffixe(MDP_FUITE)
        self.serveur = ServeurHIBP({pf: {sf: 4211}})   # SAIN absent → 0
        self.m.poser_secrets({
            ("compte-fuite", "password"): MDP_FUITE,
            ("compte-sain", "password"): MDP_SAIN,
            ("compte-sans-valeur", "password"): "",
        })

    def tearDown(self):
        self.serveur.arreter()
        super().tearDown()

    def _rapport(self):
        r = self.m.coffre("sante-fuites", "--target", "pro", "--json", COFFRE_HIBP_BASE=self.serveur.base)
        self.assertCode(r, 0)
        return r, json.loads(r.sortie)

    def test_mot_de_passe_fuite_detecte_et_absent_rend_0(self):
        r, rapport = self._rapport()
        self.assertEqual(rapport["cible"], "pro")
        par_nom = {e["name"]: e for e in rapport["entrees"]}
        # La valeur vide n'a pas de mot de passe à contrôler : elle n'est pas dans le rapport.
        self.assertEqual(set(par_nom), {"compte-fuite", "compte-sain"})
        self.assertEqual(par_nom["compte-fuite"]["fuites"], 4211, "un mot de passe fuité doit être détecté")
        self.assertEqual(par_nom["compte-fuite"]["statut"], "verifie")
        self.assertEqual(par_nom["compte-sain"]["fuites"], 0,
                         "un mot de passe absent des fuites doit rendre 0 (comparaison locale du suffixe)")
        self.assertEqual((rapport["total"], rapport["fuites"], rapport["erreurs"]), (2, 1, 0))

    def test_seuls_5_caracteres_hex_partent_et_add_padding(self):
        self._rapport()
        self.assertTrue(self.serveur.chemins, "aucun appel : l'espion ne prouverait rien")
        for chemin in self.serveur.chemins:
            self.assertRegex(chemin, r"^/range/[0-9A-F]{5}$",
                             "seuls 5 caractères hexadécimaux partent vers HIBP : %s" % chemin)
        self.assertTrue(all(v == "true" for v in self.serveur.entetes_padding),
                        "l'en-tête Add-Padding: true doit être envoyé (l'oracle de taille sinon)")

    def test_forme_json_a_cles_fermees(self):
        r, rapport = self._rapport()
        self.assertEqual(set(rapport), CLES_RAPPORT)
        for e in rapport["entrees"]:
            self.assertEqual(set(e), CLES_ENTREE)
            self.assertRegex(e["id"], HEX32)
            self.assertIsInstance(e["fuites"], int)

    def test_aucun_mot_de_passe_ni_hash_ne_fuit(self):
        r, _ = self._rapport()
        for mot in (MDP_FUITE, MDP_SAIN):
            self.assertNotIn(mot.encode("utf-8"), r.sortie, "mot de passe dans stdout")
            self.assertNotIn(mot, r.erreur, "mot de passe dans stderr")
            self.assertNotIn(mot, self.m.argv_bin(), "mot de passe dans l'argv d'un sous-processus")
            plein = hashlib.sha1(mot.encode("utf-8")).hexdigest().upper()
            self.assertNotIn(plein.encode(), r.sortie, "hash SHA-1 complet dans stdout")
            self.assertNotIn(plein, self.m.argv_bin(), "hash SHA-1 complet dans l'argv d'un sous-processus")


class DedupDesPrefixes(BancCoffre):
    def test_un_appel_par_prefixe_distinct(self):
        pf, sf = _prefixe_suffixe(MDP_FUITE)
        serveur = ServeurHIBP({pf: {sf: 9}})
        self.addCleanup(serveur.arreter)
        # compte-a et compte-c ont le MÊME mot de passe → MÊME préfixe → un seul appel pour eux.
        self.m.poser_secrets({
            ("compte-a", "password"): MDP_FUITE,
            ("compte-b", "password"): MDP_SAIN,
            ("compte-c", "password"): MDP_FUITE,
        })
        r = self.m.coffre("sante-fuites", "--target", "pro", "--json", COFFRE_HIBP_BASE=serveur.base)
        self.assertCode(r, 0)
        rapport = json.loads(r.sortie)
        self.assertEqual(rapport["total"], 3)
        prefixes_distincts = {_prefixe_suffixe(m)[0] for m in (MDP_FUITE, MDP_SAIN)}
        self.assertEqual(len(serveur.chemins), len(prefixes_distincts),
                         "un appel par préfixe DISTINCT, pas par mot de passe")
        self.assertLess(len(serveur.chemins), rapport["total"],
                        "trois mots de passe, deux préfixes : la dédup a bien eu lieu")
        par_nom = {e["name"]: e["fuites"] for e in rapport["entrees"]}
        self.assertEqual((par_nom["compte-a"], par_nom["compte-c"]), (9, 9))


class SanteFuitesVolume(BancCoffre):
    """Un coffre réel compte des centaines d'entrées : en série, la fenêtre « Fuites » de
    Coffre.app dépassait sa borne (mesuré le 30/09 : 114 s pour 285 entrées infra, ~10 min pour le
    privé). Lectures et appels HIBP sont désormais parallèles ; ces bancs prouvent que le résultat
    ne change pas (comptes, ordre) et que la simultanéité est RÉELLE."""

    def test_parallele_resultat_identique_et_ordonne(self):
        # 24 comptes, mots de passe tous DISTINCTS (24 préfixes), un sur trois « fuité ».
        mots = {"compte-%02d" % i: "Mdp-volume-%02d-%s" % (i, "x" * i) for i in range(24)}
        connus = {}
        attendu = {}
        for i, (nom, mot) in enumerate(sorted(mots.items())):
            p, sfx = _prefixe_suffixe(mot)
            if i % 3 == 0:
                connus.setdefault(p, {})[sfx] = 100 + i
                attendu[nom] = 100 + i
            else:
                attendu[nom] = 0
        serveur = ServeurHIBP(connus, delai=0.2)
        self.addCleanup(serveur.arreter)
        self.m.poser_secrets({(nom, "password"): mot for nom, mot in mots.items()})
        r = self.m.coffre("sante-fuites", "--target", "pro", "--json", COFFRE_HIBP_BASE=serveur.base)
        self.assertCode(r, 0)
        rapport = json.loads(r.sortie)
        self.assertEqual(rapport["total"], 24)
        self.assertEqual({e["name"]: e["fuites"] for e in rapport["entrees"]}, attendu,
                         "chaque compte garde SON nombre de fuites (aucun mélange entre fils)")
        self.assertEqual([e["name"] for e in rapport["entrees"]], sorted(mots),
                         "l'ordre du rapport reste celui de la liste, pas celui des réponses")
        self.assertEqual((rapport["fuites"], rapport["erreurs"]), (8, 0))
        # Mutation « APPELS_PARALLELES = 1 » tuée ici : en série, jamais deux requêtes à la fois.
        self.assertGreaterEqual(serveur.max_en_vol, 2, "les appels HIBP partent en parallèle")
        self.assertLessEqual(serveur.max_en_vol, 16, "et jamais plus de 16 à la fois")

    def test_defaut_d_integrite_en_parallele_leve_8_sans_rapport(self):
        """La phase PARALLÈLE elle-même : un défaut d'intégrité levé par UNE lecture (parmi vingt)
        doit faire échouer la commande en code 8, sans rapport partiel ni appel HIBP. Joué dans le
        processus, en faisant lever `Lecteur.lire` pour une seule entrée APRÈS la construction du
        cache — le seul moyen d'atteindre ce chemin : de bout en bout, le cache (qui vérifie la
        chaîne complète) arrête tout défaut stocké AVANT (banc suivant). Mutation « l'erreur est
        avalée dans le fil » tuée ICI, pas par le banc suivant."""
        from unittest import mock
        from coffre_cli import commandes, depot
        from coffre_cli.codes import INTEGRITE, ErreurCoffre
        self.m.poser_secrets({("svc-%02d" % i, "password"): "Sain-%02d-unique" % i for i in range(20)})
        cible = self.m.id_secret("svc-07", "password")
        serveur = ServeurHIBP({})
        self.addCleanup(serveur.arreter)
        ctx = self.m.contexte(COFFRE_HIBP_BASE=serveur.base)
        vraie = depot.Lecteur.lire

        def lire(lecteur, magasin, id_):
            if id_ == cible:
                raise ErreurCoffre(INTEGRITE, "intégrité : défaut injecté pendant la phase parallèle")
            return vraie(lecteur, magasin, id_)

        with mock.patch.object(depot.Lecteur, "lire", lire), mock.patch.object(commandes, "ecrire_json") as sortie:
            with self.assertRaises(ErreurCoffre) as e:
                commandes.sante_fuites(ctx, "pro", True)
        self.assertEqual(e.exception.code, INTEGRITE)
        sortie.assert_not_called()
        self.assertEqual(serveur.chemins, [], "aucun préfixe envoyé : l'erreur arrête tout AVANT HIBP")

    def test_defaut_d_integrite_stocke_rend_8_et_rien_sur_stdout(self):
        # De bout en bout : une entrée au sceau FORGÉ parmi vingt saines. C'est la construction du
        # cache qui l'arrête (chaîne complète) : code 8, stdout vide, alarme d'état.
        self.m.poser_secrets({("svc-%02d" % i, "password"): "Sain-%02d-unique" % i for i in range(20)})
        ctx = self.m.contexte()
        id_ = self.m.id_secret("svc-07", "password")
        chemin = ci.chemin("infra", id_)
        dest, _ = ctx.destinataires("infra")
        e = {"type": "secret", "magasin": "infra", "id": id_, "service": "svc-07", "champ": "password",
             "valeur": "forgee", "ecrit": "2026-09-30T00:00:00Z", "auteur": "attaquant",
             "precedent": self.m.blob_serveur(chemin)}
        self.m.commit_serveur({chemin: ctx.age.chiffrer(ci.serialiser(e, bytes(32)), dest)})
        serveur = ServeurHIBP({})
        self.addCleanup(serveur.arreter)
        r = self.m.coffre("sante-fuites", "--target", "pro", "--json", COFFRE_HIBP_BASE=serveur.base,
                          COFFRE_INTERVALLE_FETCH="0.001")
        self.assertCode(r, 8)
        self.assertEqual(r.sortie, b"", "aucun rapport partiel sur un défaut d'intégrité")
        self.assertIn("intégrité", r.erreur)
        with open(os.path.join(self.m.etat, "etat.json")) as f:
            self.assertIn("integrite", json.load(f)["alarmes"])


class MemoireEtProgression(BancCoffre):
    """L'utilisateur, 30/09 : voir l'avancement en direct, et « que ça puisse être enregistré pour ne pas avoir
    à en faire une autre ». Un résultat est gardé par identifiant opaque et VERSION ; une analyse
    suivante reprend ce qui n'a pas bougé, sans relecture ni appel réseau."""

    MOTS = {"svc-a": "Mem-a-unique-1", "svc-b": "Mem-b-unique-2", "svc-c": "Mem-c-unique-3"}

    def setUp(self):
        super().setUp()
        pf, sf = _prefixe_suffixe(self.MOTS["svc-a"])
        self.serveur = ServeurHIBP({pf: {sf: 42}})
        self.addCleanup(self.serveur.arreter)
        self.m.poser_secrets({(nom, "password"): mot for nom, mot in self.MOTS.items()})

    def _lancer(self, *extra, **env):
        env.setdefault("COFFRE_HIBP_BASE", self.serveur.base)
        r = self.m.coffre("sante-fuites", "--target", "pro", "--json", *extra, **env)
        self.assertCode(r, 0)
        return r, json.loads(r.sortie)

    def test_seconde_analyse_reprend_tout_sans_reseau(self):
        _, premier = self._lancer()
        self.assertEqual((premier["total"], premier["repris"]), (3, 0))
        appels = len(self.serveur.chemins)
        self.assertEqual(appels, 3)
        _, second = self._lancer()
        # Mutation « jamais reprendre » tuée ici : aucun préfixe ne repart.
        self.assertEqual(len(self.serveur.chemins), appels, "rien n'est recontrôlé : tout est repris")
        self.assertEqual(second["repris"], 3)
        par_nom = lambda r: {e["name"]: (e["fuites"], e["statut"]) for e in r["entrees"]}  # noqa: E731
        self.assertEqual(par_nom(second), par_nom(premier), "le résultat repris est le même")
        self.assertEqual(par_nom(second)["svc-a"], (42, "verifie"))
        self.assertTrue(all(e["verifie_le"] for e in second["entrees"]), "chaque résultat porte sa date")

    def test_entree_modifiee_recontrolee_seule(self):
        self._lancer()
        self.assertCode(self.m.ajouter("svc-b", "password", "Mem-b-change-9", force=True), 0)
        avant = len(self.serveur.chemins)
        _, r = self._lancer(COFFRE_INTERVALLE_FETCH="0.001")
        # Mutation « reprendre sans comparer la version » tuée ici.
        self.assertEqual(len(self.serveur.chemins) - avant, 1, "seule l'entrée modifiée repart")
        self.assertEqual(r["repris"], 2)

    def test_tout_recontrole_tout(self):
        self._lancer()
        avant = len(self.serveur.chemins)
        _, r = self._lancer("--tout")
        self.assertEqual(len(self.serveur.chemins) - avant, 3)
        self.assertEqual(r["repris"], 0)

    def test_echec_reseau_jamais_memorise(self):
        _, r = self._lancer(COFFRE_HIBP_BASE="http://127.0.0.1:1", COFFRE_BORNE_HIBP="3")
        self.assertEqual(r["erreurs"], 3)
        _, r2 = self._lancer()
        # Un échec n'est pas un résultat : tout est contrôlé pour de bon la fois suivante.
        self.assertEqual((r2["repris"], r2["erreurs"], len(self.serveur.chemins)), (0, 0, 3))

    def test_ecriture_en_attente_jamais_reprise(self):
        self._lancer()
        ctx = self.m.contexte()
        chemin = ci.chemin("infra", self.m.id_secret("svc-c", "password"))

        def poser(d):
            d["en_attente"][chemin] = {"base": "0" * 40, "commit": "0" * 40, "version": None}
        ctx.etat.modifier(poser)
        avant = len(self.serveur.chemins)
        _, r = self._lancer()
        # Mutation « ignorer les écritures en attente » tuée ici : sa valeur n'est pas celle du cache.
        self.assertEqual((len(self.serveur.chemins) - avant, r["repris"]), (1, 2))

    def test_memoire_chiffree_sans_nom_ni_valeur(self):
        self._lancer()
        fichier = os.path.join(self.m.etat, "fuites-infra.age")
        with open(fichier, "rb") as f:
            brut = f.read()
        for aiguille in list(self.MOTS) + list(self.MOTS.values()):
            self.assertNotIn(aiguille.encode(), brut)
        ctx = self.m.contexte()
        clair = json.loads(ctx.age.dechiffrer_fichier(brut, ctx.config.cle_infra))
        self.assertEqual(set(clair), {"format", "entrees"})
        for cle, e in clair["entrees"].items():
            self.assertRegex(cle, r"^(infra|serveur)/[0-9a-f]{32}$", "identifiant OPAQUE, jamais un nom")
            self.assertEqual(set(e), {"version", "fuites", "le"})
        texte = json.dumps(clair)
        for aiguille in list(self.MOTS) + list(self.MOTS.values()):
            self.assertNotIn(aiguille, texte)
        for mot in self.MOTS.values():
            self.assertNotIn(hashlib.sha1(mot.encode()).hexdigest().upper()[5:], texte.upper())

    def test_progression_des_nombres_seulement(self):
        r, _ = self._lancer("--progression")
        lignes = [l for l in r.erreur.splitlines() if l.startswith("progression ")]
        self.assertTrue(lignes)
        for l in lignes:
            self.assertRegex(l, r"^progression (repris|lecture|hibp) \d+ \d+$")
        self.assertIn("progression repris 0 3", lignes)
        self.assertIn("progression lecture 3 3", lignes, "la dernière ligne d'une phase dit « fini »")
        self.assertIn("progression hibp 3 3", lignes)
        r2, _ = self._lancer("--progression")
        self.assertIn("progression repris 3 3", r2.erreur.splitlines())
        # Sans le drapeau : rien sur stderr de ce genre (les autres appelants ne changent pas).
        r3, _ = self._lancer()
        self.assertNotIn("progression ", r3.erreur)

    def test_reprise_bornee_a_trente_jours(self):
        from coffre_cli import fuites
        maintenant = 1_900_000_000.0
        le = lambda s: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(maintenant - s))  # noqa: E731
        memo = {"version": "v1", "fuites": 0, "le": le(29 * 86400)}
        self.assertTrue(fuites.reprenable(memo, "v1", maintenant))
        self.assertFalse(fuites.reprenable(memo, "v2", maintenant), "autre version")
        self.assertFalse(fuites.reprenable(dict(memo, le=le(31 * 86400)), "v1", maintenant), "trop vieux")
        self.assertFalse(fuites.reprenable(dict(memo, le=le(-3600)), "v1", maintenant), "date future")
        self.assertFalse(fuites.reprenable(dict(memo, fuites=None), "v1", maintenant), "pas un résultat")
        self.assertFalse(fuites.reprenable(None, "v1", maintenant))


class PanneReseau(BancCoffre):
    def test_panne_reseau_statut_distinct_de_zero_fuite(self):
        self.m.poser_secrets({("compte", "password"): MDP_FUITE})
        # Port fermé + délai court : connexion refusée, aucun mot de passe ne part nulle part.
        r = self.m.coffre("sante-fuites", "--target", "pro", "--json",
                          COFFRE_HIBP_BASE="http://127.0.0.1:1", COFFRE_BORNE_HIBP="3")
        self.assertCode(r, 0)
        rapport = json.loads(r.sortie)
        self.assertEqual(rapport["total"], 1)
        e = rapport["entrees"][0]
        self.assertEqual(e["statut"], "erreur_reseau", "une panne réseau n'est pas « 0 fuite »")
        self.assertIsNone(e["fuites"], "une panne réseau ne rend jamais un nombre de fuites")
        self.assertEqual((rapport["fuites"], rapport["erreurs"]), (0, 1),
                         "l'entrée en erreur ne compte pas comme fuitée ni comme sûre")


class SanteFuitesPerso(BancCoffre):
    def test_perso_par_le_chemin_verifie(self):
        pf, sf = _prefixe_suffixe(MDP_FUITE)
        serveur = ServeurHIBP({pf: {sf: 77}})
        self.addCleanup(serveur.arreter)
        # site-add passe par la clé de coffre perso (l'enclave de banc, sans invite réelle) : c'est
        # le MÊME chemin vérifié que reveal --target perso.
        self.assertCode(self.m.coffre("site-add", "--url", "https://fuite.test/c", "--user", "alice",
                                      "--pass-stdin", entree=MDP_FUITE.encode()), 0)
        self.assertCode(self.m.coffre("site-add", "--url", "https://sain.test/c", "--user", "alice",
                                      "--pass-stdin", entree=MDP_SAIN.encode()), 0)
        r = self.m.coffre("sante-fuites", "--target", "perso", "--json", COFFRE_HIBP_BASE=serveur.base)
        self.assertCode(r, 0)
        rapport = json.loads(r.sortie)
        par_nom = {e["name"]: e for e in rapport["entrees"]}
        self.assertEqual(par_nom["fuite.test"]["fuites"], 77)
        self.assertEqual(par_nom["sain.test"]["fuites"], 0)
        self.assertNotIn(MDP_FUITE.encode(), r.sortie)


if __name__ == "__main__":
    unittest.main()
