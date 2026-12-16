"""Session perso (docs/SESSION.md) : la clé perso passée par un TUBE hérité, jamais ailleurs.

Ce que ces bancs prouvent, chacun par le CAS et non par la règle :
- une session lit ET écrit le magasin perso sans jamais solliciter l'enclave — l'identité
  d'enclave est rendue ABSENTE pendant les commandes par session (une seule tentative d'enclave
  ferait tomber la commande), et un contrôle positif montre que sans session la même commande
  tombe bien ;
- chaque refus de descripteur a lieu AVANT toute invite ET avant toute synchronisation ;
- le matériau est lu à la forme exacte du § 1 (taille, ligne, clés fermées) ;
- une session périmée rend 9 et n'est JAMAIS rattrapée par l'enclave — sur une rotation où
  l'enclave, elle, AURAIT su déballer (sinon « jamais réessayée » ne se distingue pas d'un échec) ;
- une clé étrangère rend 8, y compris sur un magasin vide (où, sans le contrôle, tout passerait) ;
- la clé n'apparaît ni sur stdout, ni sur stderr, ni dans l'argv ou l'environnement d'un
  sous-processus (espion de `processus.lancer`), ni sur disque.
"""
import base64
import hashlib
import json
import os
import re
import socket
import unittest

from tests.outillage import BancCoffre, generer_cle, lire_jusqu_a_la_fin, materiau

NOTICE_SESSION = r"lecture perso par session : %s, par .+ \(pid \d+\)"


def aiguilles(clair):
    """Toutes les formes de la clé perso et de k_site qu'une fuite pourrait prendre."""
    cle = clair["cle_coffre_perso"]
    return [cle.encode(), cle.lower().encode(), clair["k_site"].encode(), base64.b64decode(clair["k_site"])]


class Commun(BancCoffre):
    def setUp(self):
        super().setUp()
        self.clair = self.m.cles_perso_en_clair()  # par la clé PAPIER, côté banc

    def materiau_vrai(self, **changes):
        d = {"epingle": self.m.epingle(), "cle": self.clair["cle_coffre_perso"], "k_site": self.clair["k_site"]}
        d.update(changes)
        return materiau(d.pop("epingle"), d.pop("cle"), d.pop("k_site"), **d)

    def ouvrir(self, **env):
        r, lu = self.m.ouvrir_session(**env)
        self.assertCode(r, 0, "session ouvrir")
        return lu

    def assertSansEnclave(self, r, debut_bin: int, msg: str):
        """Ni la notice d'invite (R18), ni un `age -i <identité d'enclave>` journalisé."""
        self.assertNotIn("lecture perso demandée", r.erreur, msg)
        self.assertNotIn("-i " + self.m.enclave, self.m.argv_bin()[debut_bin:], msg)

    def assertRienSurStdout(self, r, msg=""):
        self.assertEqual(r.sortie, b"", "%s — stdout : %r" % (msg, r.sortie[:200]))


# ── session ouvrir ─────────────────────────────────────────────────────────────────────────────

class Ouvrir(Commun):
    def test_le_materiau_part_sur_le_tube_et_nulle_part_ailleurs(self):
        r, lu = self.m.ouvrir_session()
        self.assertCode(r, 0)
        ep = self.m.epingle()
        self.assertEqual(r.sortie, ('{"ouverte":true,"epingle":"%s"}\n' % ep[:12]).encode(), "stdout du contrat")
        self.assertRegex(r.erreur, r"lecture perso demandée : ouverture de session, par .+ \(pid \d+\)",
                         "notice R18 d'ouverture absente")
        # Le matériau : UNE ligne, clés fermées dans l'ordre du contrat, le clair vérifié + l'épingle.
        self.assertTrue(lu.endswith(b"\n") and lu.count(b"\n") == 1, "une seule ligne terminée par \\n")
        self.assertLessEqual(len(lu), 8192)
        paires = json.loads(lu, object_pairs_hook=list)
        self.assertEqual([k for k, _ in paires], ["format", "epingle", "cle_coffre_perso", "k_site"])
        d = dict(paires)
        self.assertEqual(d, {"format": 1, "epingle": ep, "cle_coffre_perso": self.clair["cle_coffre_perso"],
                             "k_site": self.clair["k_site"]})
        for a in aiguilles(self.clair):
            self.assertNotIn(a, r.sortie, "la clé est sur stdout")
            self.assertNotIn(a, r.erreur.encode(), "la clé est sur stderr")
        self.assertIn(self.clair["cle_coffre_perso"].encode(), lu, "contrôle positif : la recherche trouve la clé")

    def test_une_socket_est_acceptee_dans_les_deux_sens(self):
        a, b = socket.socketpair()
        try:
            r = self.m.coffre_fds("session", "ouvrir", "--vers-fd", str(b.fileno()), fds=(b.fileno(),))
            self.assertCode(r, 0, "socket refusée à l'ouverture")
            b.close()
            lu = lire_jusqu_a_la_fin(a.fileno())
        finally:
            a.close()
            b.close()
        self.assertEqual(json.loads(lu)["cle_coffre_perso"], self.clair["cle_coffre_perso"])
        a, b = socket.socketpair()
        try:
            a.sendall(lu)
            a.shutdown(socket.SHUT_WR)
            r = self.m.coffre_fds("--cles-perso-fd", str(b.fileno()), "logins", "--target", "perso",
                                  fds=(b.fileno(),))
        finally:
            a.close()
            b.close()
        self.assertCode(r, 0, "socket refusée en lecture par session")

    def test_echec_d_ecriture_code_2_et_rien_sur_stdout(self):
        """L'appelant a fermé son bout : EPIPE ⇒ 2, pas un « ouverte » mensonger."""
        lecture, ecriture = os.pipe()
        os.close(lecture)
        try:
            r = self.m.coffre_fds("session", "ouvrir", "--vers-fd", str(ecriture), fds=(ecriture,))
        finally:
            os.close(ecriture)
        self.assertCode(r, 2, "écriture ratée prise pour un succès")
        self.assertRienSurStdout(r, "écriture ratée prise pour un succès")
        self.assertIn("écriture impossible", r.erreur)

    def test_usage(self):
        for args in (("session",), ("session", "fermer"), ("session", "ouvrir"), ("session", "ouvrir", "--vers-fd"),
                     ("session", "ouvrir", "--vers-fd", "trois"), ("session", "ouvrir", "--vers-fd", "3", "x")):
            with self.subTest(args=args):
                r = self.m.coffre(*args)
                self.assertCode(r, 2)
                self.assertNotIn("lecture perso demandée", r.erreur)


# ── le descripteur : refusé AVANT toute invite ─────────────────────────────────────────────────

class DescripteurRefuse(Commun):
    def _cas(self, pour_lecture: bool):
        """(nom, numéro, descripteurs à hériter, fragment du refus, contrôle après coup)."""
        cas = []
        chemin = os.path.join(self.m.tmp, "fichier-ordinaire")
        fd = os.open(chemin, os.O_RDWR | os.O_CREAT | os.O_TRUNC, 0o600)
        attendu = b""
        if pour_lecture:  # l'attaque : un matériau VALIDE posé sur disque — refusé quand même
            attendu = self.materiau_vrai()
            os.write(fd, attendu)
            os.lseek(fd, 0, os.SEEK_SET)
        self.addCleanup(os.close, fd)
        cas.append(("fichier ordinaire", fd, (fd,), "fichier ordinaire", (chemin, attendu)))
        maitre, esclave = os.openpty()
        self.addCleanup(os.close, maitre)
        self.addCleanup(os.close, esclave)
        cas.append(("terminal", esclave, (esclave,), "terminal", maitre))
        nul = os.open("/dev/null", os.O_RDONLY if pour_lecture else os.O_WRONLY)
        self.addCleanup(os.close, nul)
        cas.append(("périphérique", nul, (nul,), "ni un tube ni une socket", None))
        cas.append(("fermé", 250, (), "descripteur fermé", None))
        for n in (0, 1, 2):
            cas.append(("standard %d" % n, n, (), "0, 1 et 2", None))
        return cas

    def _verifier(self, nom, r, fragment, apres):
        # Le code d'abord : c'est le seul verdict qui ne dépend pas du chemin pris (une commande
        # par session acceptée à tort ne fetche que si l'intervalle est écoulé).
        self.assertCode(r, 2, "descripteur accepté (%s)" % nom)
        # Puis l'ORDRE : une invite ou une synchronisation AVANT le refus serait le défaut.
        self.assertSansEnclave(r, 0, "invite demandée avant le refus du descripteur (%s)" % nom)
        self.assertEqual(self.m.argv_ssh(), "", "synchronisation avant le refus du descripteur (%s)" % nom)
        self.assertIn(fragment, r.erreur, "le refus ne dit pas pourquoi (%s)" % nom)
        self.assertRienSurStdout(r, nom)
        if nom == "fichier ordinaire":
            chemin, attendu = apres
            with open(chemin, "rb") as f:
                self.assertEqual(f.read(), attendu, "la clé a été écrite dans un fichier")
        if nom == "terminal":
            os.set_blocking(apres, False)
            try:
                ecrit = os.read(apres, 65536)
            except BlockingIOError:
                ecrit = b""
            self.assertEqual(ecrit, b"", "quelque chose a été écrit sur le terminal")

    def test_session_ouvrir(self):
        for nom, n, fds, fragment, apres in self._cas(pour_lecture=False):
            with self.subTest(nom):
                r = self.m.coffre_fds("session", "ouvrir", "--vers-fd", str(n), fds=fds)
                self._verifier(nom, r, fragment, apres)

    def test_cles_perso_fd(self):
        for nom, n, fds, fragment, apres in self._cas(pour_lecture=True):
            with self.subTest(nom):
                debut = len(self.m.argv_bin())
                r = self.m.coffre_fds("--cles-perso-fd", str(n), "logins", "--target", "perso", fds=fds)
                self._verifier(nom, r, fragment, apres)
                self.assertNotIn("age-keygen", self.m.argv_bin()[debut:], "matériau lu malgré le refus (%s)" % nom)

    def test_descripteur_standard_refuse(self):
        """`--vers-fd 1` écrirait la clé sur stdout : dans un journal, un transcript."""
        r = self.m.coffre("session", "ouvrir", "--vers-fd", "1")
        for a in aiguilles(self.clair):
            self.assertNotIn(a, r.sortie, "descripteur standard accepté : la clé est sur stdout")
        self.assertCode(r, 2, "descripteur standard accepté")


# ── lecture et écriture par session ────────────────────────────────────────────────────────────

class LectureParSession(Commun):
    def test_lire_et_ecrire_perso_sans_jamais_l_enclave(self):
        m = self.m
        for url, user, mdp in (("https://ex.fr/a", "alice", b"mdp-1"), ("https://autre.fr", "alice", b"mdp-2")):
            self.assertCode(m.coffre("site-add", "--url", url, "--user", user, "--pass-stdin", entree=mdp), 0)
        self.assertIn("-i " + m.enclave, m.argv_bin(), "contrôle positif : le journal VOIT l'enclave quand elle sert")
        lu = self.ouvrir()
        # L'enclave disparaît : chemin configuré absent ET fichier réel déplacé.
        absente = os.path.join(m.racine, "enclave-absente")
        os.rename(m.enclave, m.enclave + ".cachee")
        self.addCleanup(lambda: os.path.exists(m.enclave + ".cachee") and os.rename(m.enclave + ".cachee", m.enclave))
        sans = {"COFFRE_IDENTITE_ENCLAVE": absente}
        temoin = m.coffre("logins", "--target", "perso", **sans)
        self.assertCode(temoin, 8, "contrôle positif : sans session, l'enclave absente fait tomber la commande")
        debut = len(m.argv_bin())

        def par_session(*args, entree=None):
            r = m.par_session(lu, *args, entree=entree, **sans)
            self.assertSansEnclave(r, debut, "l'enclave a été sollicitée pendant une session (%s)" % args[0])
            self.assertCode(r, 0, "commande perso par session (%s)" % args[0])
            self.assertIn("lecture perso par session : ", r.erreur, args[0])
            return r

        logins = json.loads(par_session("logins", "--target", "perso").sortie)
        self.assertEqual(len(logins), 2)
        ids = {l["url"]: l["id"] for l in logins}
        i = ids["https://ex.fr/a"]
        self.assertEqual(par_session("reveal", "--target", "perso", "--id", i).sortie, b"mdp-1\n")
        self.assertEqual(len(json.loads(par_session("site-find", "ex").sortie)), 1)
        par_session("site-add", "--url", "https://neuf.fr", "--user", "alice", "--pass-stdin", entree=b"mdp-3")
        r = par_session("set", "--target", "perso", "--id", i, "--field", "password", "--value-stdin", entree=b"mdp-1b")
        self.assertEqual(json.loads(r.sortie), {"id": i, "deplace": False})
        historique = json.loads(par_session("history", "--target", "perso", "--id", i).sortie)
        self.assertEqual([h["field"] for h in historique], ["password", "creation"],
                         "l'historique par session voit le changement")
        par_session("delete", "--target", "perso", "--id", ids["https://autre.fr"])
        # Ce que la session a écrit se relit par l'ENCLAVE : scellé avec les vraies clés.
        os.rename(m.enclave + ".cachee", m.enclave)
        par_enclave = {l["url"]: l["id"] for l in json.loads(m.coffre("logins", "--target", "perso").sortie)}
        self.assertEqual(sorted(par_enclave), ["https://ex.fr/a", "https://neuf.fr"])
        self.assertEqual(m.coffre("reveal", "--target", "perso", "--id", i).sortie, b"mdp-1b\n")
        self.assertEqual(m.coffre("reveal", "--target", "perso", "--id", par_enclave["https://neuf.fr"]).sortie,
                         b"mdp-3\n")

    def test_notice_R18_par_session(self):
        r = self.m.par_session(self.ouvrir(), "logins", "--target", "perso")
        self.assertCode(r, 0)
        self.assertRegex(r.erreur, NOTICE_SESSION % re.escape("liste des comptes (logins)"), "notice R18 absente")
        self.assertNotIn("lecture perso demandée", r.erreur)

    def test_une_commande_sans_perso_ne_dit_rien(self):
        """La session est validée (étapes 1 à 5) mais la clé n'est LUE que si la commande la
        demande : pas de notice pour une lecture infra."""
        self.assertCode(self.m.ajouter("nord", "k", "v1"), 0)
        r = self.m.par_session(self.ouvrir(), "nord", "k")
        self.assertCode(r, 0)
        self.assertEqual(r.sortie, b"v1\n")
        self.assertNotIn("lecture perso", r.erreur)

    def test_rechiffrer_infra_par_session_apres_perte_de_la_cle_infra(self):
        """`cles_secret()` retombe sur la clé perso DÉJÀ déballée : par session aussi."""
        m = self.m
        self.assertCode(m.ajouter("nord", "k", "v1"), 0)
        lu = self.ouvrir()
        sans = {"COFFRE_IDENTITE_ENCLAVE": os.path.join(m.racine, "enclave-absente"),
                "COFFRE_CLE_INFRA": os.path.join(m.racine, "cle-infra-perdue")}
        temoin = m.coffre("nord", "k", **sans)
        self.assertCode(temoin, 8, "contrôle positif : sans la clé infra, la lecture tombe")
        r = m.par_session(lu, "rechiffrer", "infra", **sans)
        self.assertCode(r, 0)
        self.assertIn("1 entrée(s) rechiffrée(s)", r.sortie.decode())
        self.assertNotIn("lecture perso demandée", r.erreur)
        self.assertEqual(m.coffre("nord", "k").sortie, b"v1\n")


class LaCleNApparaitNullePart(Commun):
    def test_ni_stdout_ni_stderr_ni_argv_ni_environnement_ni_disque(self):
        m = self.m
        espion = os.path.join(m.racine, "espion.jsonl")
        self.assertCode(m.coffre("site-add", "--url", "https://ex.fr", "--user", "alice", "--pass-stdin",
                                 entree=b"mdp-1"), 0)
        resultats = []
        r, lu = m.ouvrir_session(espion=espion)
        resultats.append(("ouvrir", r))
        i = None
        for args, entree in ((("logins", "--target", "perso"), None),
                             (("site-add", "--url", "https://b.fr", "--user", "alice", "--pass-stdin"), b"mdp-2"),
                             (("site-find", "ex"), None)):
            r = m.par_session(lu, *args, entree=entree, espion=espion)
            resultats.append((args[0], r))
            if args[0] == "logins" and r.code == 0:
                i = json.loads(r.sortie)[0]["id"]
        if i:
            resultats.append(("reveal", m.par_session(lu, "reveal", "--target", "perso", "--id", i, espion=espion)))
        with open(espion, encoding="utf-8") as f:
            lancements = [json.loads(l) for l in f]
        cle = self.clair["cle_coffre_perso"]
        textes = [cle, cle.lower(), self.clair["k_site"]]

        def fuite(obj):
            s = json.dumps(obj)
            return any(t in s for t in textes)

        self.assertTrue(fuite({"argv": ["x", cle]}), "contrôle positif : la recherche voit une clé posée")
        # D'abord les FUITES (un défaut qui fait aussi échouer la commande doit être accusé ici).
        for l in lancements:
            self.assertFalse(fuite(l["argv"]), "la clé est passée en argument d'un sous-processus : %s" % l["argv"][:2])
            self.assertFalse(fuite(l["env"]), "la clé est dans l'environnement d'un sous-processus : %s" % l["argv"][:2])
        for nom, r in resultats:
            for a in aiguilles(self.clair):
                self.assertNotIn(a, r.sortie, "la clé est sur stdout (%s)" % nom)
                self.assertNotIn(a, r.erreur.encode("utf-8"), "la clé est sur stderr (%s)" % nom)
        for nom, r in resultats:
            self.assertCode(r, 0, nom)
        # Contrôles positifs : l'espion a VU les lancements, et le canal de la clé est l'entrée
        # standard d'age-keygen -y (son empreinte), puis un tube /dev/fd pour age.
        empreinte = hashlib.sha256((cle + "\n").encode()).hexdigest()
        derivations = [l for l in lancements if os.path.basename(l["argv"][0]) == "age-keygen" and l["argv"][1:] == ["-y"]]
        self.assertGreaterEqual(len(derivations), 5, "l'espion n'a pas vu les dérivations (ouvrir + 4 commandes)")
        self.assertTrue(all(l["entree_sha256"] == empreinte for l in derivations), "clé non passée par stdin")
        self.assertTrue(any(os.path.basename(l["argv"][0]) == "age" and "-d" in l["argv"]
                            and any(a.startswith("/dev/fd/") for a in l["argv"]) for l in lancements),
                        "aucun déchiffrement par tube vu : l'espion ne prouve rien")
        # Sur disque : nulle part (le journal de l'espion et celui des cales compris).
        trouves = m.fichiers_contenant(aiguilles(self.clair))
        self.assertEqual(trouves, [], "la clé de coffre perso ou k_site est sur disque : %s" % trouves)
        with open(os.path.join(m.tmp, "temoin"), "wb") as f:
            f.write(b"xx" + cle.encode() + b"xx")
        self.assertEqual(m.fichiers_contenant(aiguilles(self.clair)), ["tmp/temoin"])


# ── le matériau ────────────────────────────────────────────────────────────────────────────────

class MateriauRefuse(Commun):
    def assertRefus(self, lu, fragment, msg):
        debut = len(self.m.argv_bin())
        r = self.m.par_session(lu, "logins", "--target", "perso")
        self.assertCode(r, 2, msg)
        self.assertIn(fragment, r.erreur, msg)
        self.assertRienSurStdout(r, msg)
        self.assertSansEnclave(r, debut, msg)
        self.assertNotIn("age-keygen", self.m.argv_bin()[debut:], "%s : clé dérivée malgré la forme refusée" % msg)
        for a in aiguilles(self.clair):
            self.assertNotIn(a, r.erreur.encode(), "%s : la clé est citée sur stderr" % msg)
        return r

    def test_trop_gros(self):
        """Le MÊME matériau valide, bourré d'espaces JSON : 8 192 octets passent, 8 193 non —
        la taille est la seule raison du refus."""
        ligne = self.materiau_vrai()[:-1]
        juste = ligne + b" " * (8192 - len(ligne) - 1) + b"\n"
        self.assertEqual(len(juste), 8192)
        self.assertCode(self.m.par_session(juste, "logins", "--target", "perso"), 0,
                        "contrôle positif : 8 192 octets valides acceptés")
        trop = ligne + b" " * (8193 - len(ligne) - 1) + b"\n"
        self.assertEqual(len(trop), 8193)
        self.assertRefus(trop, "8192", "matériau trop gros accepté")

    def test_mal_forme(self):
        vrai = self.materiau_vrai()
        ep, cle, k = self.m.epingle(), self.clair["cle_coffre_perso"], self.clair["k_site"]
        kb = base64.b64decode(k)
        # 32 octets en base64 : 43 caractères utiles, les 2 bits de poids faible du dernier sont
        # du bourrage. Les mettre à 1 donne les MÊMES octets sous une forme non canonique.
        alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
        dernier = alphabet.index(k[42])
        non_canonique = k[:42] + alphabet[dernier | 3] + "=" if dernier & 3 == 0 else None
        cas = [
            ("sans fin de ligne", vrai[:-1], "une seule ligne"),
            ("deux lignes", json.dumps(json.loads(vrai), indent=1).encode() + b"\n", "une seule ligne"),
            ("pas du JSON", b"format=1\n", "JSON illisible"),
            ("tableau", b"[1,2]\n", "clés attendues"),
            ("non ASCII", vrai.replace(b'"format"', b'"f\xc3\xa9rmat"'), "JSON illisible"),
            ("clé en double", vrai[:-2] + b',"format":1}\n', "JSON illisible"),
            ("format 2", materiau(ep, cle, k).replace(b'"format":1', b'"format":2'), "format inconnu"),
            ("format true", materiau(ep, cle, k).replace(b'"format":1', b'"format":true'), "format inconnu"),
            ("format texte", materiau(ep, cle, k).replace(b'"format":1', b'"format":"1"'), "format inconnu"),
            ("épingle courte", materiau(ep[:39], cle, k), "épingle invalide"),
            ("épingle majuscule", materiau(ep.upper(), cle, k), "épingle invalide"),
            ("clé minuscule", materiau(ep, cle.lower(), k), "format inconnu"),
            ("clé tronquée", materiau(ep, cle[:-1], k), "format inconnu"),
            ("pas une clé age", materiau(ep, "AGE-PLUGIN-SE-1" + cle[16:], k), "format inconnu"),
            ("k_site 31 octets", materiau(ep, cle, base64.b64encode(kb[:31]).decode()), "k_site invalide"),
            ("k_site pas base64", materiau(ep, cle, "!" * 44), "k_site invalide"),
        ]
        if non_canonique:
            self.assertEqual(base64.b64decode(non_canonique), kb, "le témoin non canonique décode les mêmes octets")
            cas.append(("k_site non canonique", materiau(ep, cle, non_canonique), "k_site invalide"))
        for nom, lu, fragment in cas:
            with self.subTest(nom):
                self.assertRefus(lu, fragment, "matériau mal formé accepté (%s)" % nom)

    def test_cle_en_plus(self):
        self.assertRefus(self.materiau_vrai(note="x"), "clés attendues exactement", "clé en plus acceptée")

    def test_cle_en_moins(self):
        d = json.loads(self.materiau_vrai())
        del d["k_site"]
        self.assertRefus((json.dumps(d, separators=(",", ":")) + "\n").encode(), "clés attendues exactement",
                         "clé en moins acceptée")

    def test_bout_d_ecriture_jamais_ferme(self):
        lecture, ecriture = os.pipe()
        try:
            os.write(ecriture, self.materiau_vrai())
            r = self.m.coffre_fds("--cles-perso-fd", str(lecture), "logins", "--target", "perso", fds=(lecture,),
                                  COFFRE_BORNE_SESSION="1", borne=60)
        finally:
            os.close(lecture)
            os.close(ecriture)
        self.assertCode(r, 2)
        self.assertIn("n'est pas arrivé", r.erreur)

    def test_placement_de_l_option(self):
        lu = self.materiau_vrai()
        r = self.m.coffre("logins", "--target", "perso", "--cles-perso-fd", "3")
        self.assertCode(r, 2)
        self.assertIn("option globale", r.erreur)
        r = self.m.par_session(lu, "--cles-perso-fd", "9", "logins", "--target", "perso")
        self.assertCode(r, 2, "option répétée acceptée")
        self.assertNotIn("lecture perso", r.erreur)
        self.assertRienSurStdout(r)

    def test_jamais_une_session_devant_session_ouvrir(self):
        """Un VRAI tube en --vers-fd : sans le refus, l'ouverture irait jusqu'à l'invite."""
        lecture, ecriture = os.pipe()
        os.write(ecriture, self.materiau_vrai())
        os.close(ecriture)
        vers_lecture, vers_ecriture = os.pipe()
        try:
            r = self.m.coffre_fds("--cles-perso-fd", str(lecture), "session", "ouvrir", "--vers-fd", str(vers_ecriture),
                                  fds=(lecture, vers_ecriture))
        finally:
            os.close(lecture)
            os.close(vers_ecriture)
        try:
            ecrit = lire_jusqu_a_la_fin(vers_lecture)
        finally:
            os.close(vers_lecture)
        self.assertNotIn("lecture perso", r.erreur, "session ouverte depuis une session")
        self.assertCode(r, 2, "session ouverte depuis une session")
        self.assertEqual(ecrit, b"", "session ouverte depuis une session : matériau écrit")
        self.assertRienSurStdout(r)


# ── session périmée (9) et clé étrangère (8) ───────────────────────────────────────────────────

class Peremption(Commun):
    def test_epingle_changee_9_jamais_reessayee_par_l_enclave(self):
        m = self.m
        ancien = self.ouvrir()
        m.tourner_cles_perso(nouvelle_cle=False)  # MÊME clé, nouveau blob : l'enclave déballerait encore
        debut = len(m.argv_bin())
        r = m.par_session(ancien, "logins", "--target", "perso")
        self.assertSansEnclave(r, debut, "session périmée réessayée par l'enclave")
        self.assertCode(r, 9, "session périmée acceptée")
        self.assertRienSurStdout(r)
        self.assertIn("rouvrir", r.erreur)
        # Contrôle positif : l'enclave SAIT déballer le nouveau blob — un repli aurait réussi.
        self.assertCode(m.coffre("logins", "--target", "perso"), 0, "contrôle positif : l'enclave déballe")
        neuf = self.ouvrir()
        self.assertNotEqual(json.loads(neuf)["epingle"], json.loads(ancien)["epingle"])
        self.assertCode(m.par_session(neuf, "logins", "--target", "perso"), 0, "session rouverte")

    def test_rotation_de_cle_9_avant_8(self):
        """Clé perso ET destinataires tournés : l'ancienne session serait AUSSI étrangère (8) ;
        c'est la péremption qui est dite (étape 4 avant 5), pour que l'appelant rouvre."""
        ancien = self.ouvrir()
        self.m.tourner_cles_perso(nouvelle_cle=True)
        r = self.m.par_session(ancien, "logins", "--target", "perso")
        self.assertCode(r, 9, "péremption non dite en premier")
        self.assertRienSurStdout(r)


class CleEtrangere(Commun):
    def test_cle_etrangere_8_meme_sur_un_magasin_vide(self):
        """Magasin perso VIDE : rien à déchiffrer, donc sans le contrôle des destinataires une
        clé quelconque « marcherait » (liste vide, écriture acceptée)."""
        m = self.m
        self.assertCode(m.par_session(self.materiau_vrai(), "logins", "--target", "perso"), 0,
                        "contrôle positif : la vraie clé passe")
        prive, _ = generer_cle()
        etranger = self.materiau_vrai(cle=prive)
        debut_bin, debut_ssh = len(m.argv_bin()), len(m.argv_ssh())
        r = m.par_session(etranger, "logins", "--target", "perso")
        self.assertCode(r, 8, "clé étrangère acceptée")
        self.assertIn("n'ouvre pas ce coffre", r.erreur)
        self.assertRienSurStdout(r)
        self.assertIn("age-keygen -y", m.argv_bin()[debut_bin:], "l'étape 5 n'a pas tourné")
        r = m.par_session(etranger, "site-add", "--url", "https://ex.fr", "--user", "alice", "--pass-stdin", entree=b"p")
        self.assertCode(r, 8, "clé étrangère acceptée en écriture")
        self.assertNotIn('"genre": "api"', m.argv_ssh()[debut_ssh:], "une écriture est partie avec une clé étrangère")

    def test_k_site_faux_ne_cree_pas_de_doublon(self):
        """SESSION § 2.2 : un k_site faux ne peut pas écrire un doublon en silence."""
        m = self.m
        self.assertCode(m.coffre("site-add", "--url", "https://ex.fr", "--user", "alice", "--pass-stdin", entree=b"p1"), 0)
        self.assertEqual(len(json.loads(m.coffre("logins", "--target", "perso").sortie)), 1)
        faux = self.materiau_vrai(k_site=base64.b64encode(os.urandom(32)).decode())
        debut_ssh = len(m.argv_ssh())
        r = m.par_session(faux, "site-add", "--url", "https://ex.fr", "--user", "alice", "--pass-stdin", entree=b"p2")
        self.assertCode(r, 8, "k_site faux : écriture acceptée")
        self.assertNotIn('"genre": "api"', m.argv_ssh()[debut_ssh:], "une écriture est partie avec un k_site faux")
        logins = json.loads(m.coffre("logins", "--target", "perso").sortie)
        self.assertEqual(len(logins), 1, "doublon créé par un k_site faux")
        self.assertEqual(m.coffre("reveal", "--target", "perso", "--id", logins[0]["id"]).sortie, b"p1\n")

    def test_k_site_faux_refuse_meme_pour_une_identite_neuve(self):
        """Étape 5 bis. Sans elle, une identité NEUVE partait sous un id et un sceau faux (rien à
        relire avant d'écrire), et ne tombait en 8 qu'à la relecture par la vraie clé."""
        m = self.m
        self.assertCode(m.coffre("site-add", "--url", "https://ex.fr", "--user", "alice", "--pass-stdin", entree=b"p1"), 0)
        self.assertCode(m.par_session(self.materiau_vrai(), "site-add", "--url", "https://controle.fr", "--user", "alice",
                                      "--pass-stdin", entree=b"c"), 0,
                        "contrôle positif : le vrai k_site crée une identité neuve")
        # Cache des métadonnées À JOUR : sans lui, la recherche d'alias de site-add relisait
        # l'entrée tout juste écrite et tombait au sceau PAR HASARD (vu en mutation : sans la garde,
        # le banc restait rouge pour cette raison). Le cas réel est un cache à jour : rien à relire.
        self.assertCode(m.par_session(self.materiau_vrai(), "logins", "--target", "perso"), 0)
        faux = self.materiau_vrai(k_site=base64.b64encode(os.urandom(32)).decode())
        debut_ssh = len(m.argv_ssh())
        r = m.par_session(faux, "site-add", "--url", "https://neuf.fr", "--user", "alice", "--pass-stdin", entree=b"p2")
        self.assertCode(r, 8, "k_site faux : identité neuve écrite")
        self.assertIn("ne scelle pas", r.erreur, "refusé par la garde du k_site, pas plus loin")
        self.assertRienSurStdout(r)
        self.assertNotIn('"genre": "api"', m.argv_ssh()[debut_ssh:], "une écriture est partie avec un k_site faux")
        self.assertEqual(len(json.loads(m.coffre("logins", "--target", "perso").sortie)), 2)
        with open(os.path.join(m.etat, "etat.json")) as f:
            self.assertNotIn("integrite", json.load(f)["alarmes"],
                             "une session fausse n'est pas un coffre corrompu : aucune alarme d'intégrité")

    def test_magasin_perso_vide_la_garde_du_k_site_se_tait(self):
        """Rien ne scelle encore rien : la garde n'a rien à comparer (dit dans session.py)."""
        faux = self.materiau_vrai(k_site=base64.b64encode(os.urandom(32)).decode())
        r = self.m.par_session(faux, "logins", "--target", "perso")
        self.assertCode(r, 0, "magasin vide : la garde ne doit ni planter ni refuser")
        self.assertEqual(json.loads(r.sortie), [])


if __name__ == "__main__":
    unittest.main()
