"""Un serveur compromis contre la CLI (FORMAT § 3 et § 6, R3, R4).

Le serveur peut écrire n'importe quoi dans le dépôt, mais n'a ni k_secret ni k_site. Chaque cas
ci-dessous est un commit DIRECT sur le dépôt « serveur » (sans le service) ; la CLI doit rendre 8,
RIEN sur stdout, lever une alarme — ou, pour les épingles, refuser d'écrire AVANT de chiffrer.
"""
import json
import os
import unittest

from tests.outillage import BancCoffre, ci


class Forgeries(BancCoffre):
    def setUp(self):
        super().setUp()
        self.m.poser_secrets({("nord", "k"): "v1", ("nord", "autre"): "w1"})
        self.ctx = self.m.contexte()
        self.fam = self.ctx.cles_secret()
        self.id = self.m.id_secret("nord", "k")
        self.chemin = ci.chemin("infra", self.id)

    def _chiffrer_infra(self, clair: bytes) -> bytes:
        dest, _ = self.ctx.destinataires("infra")
        return self.ctx.age.chiffrer(clair, dest)

    def _entree(self, **surcharges):
        e = {"type": "secret", "magasin": "infra", "id": self.id, "service": "nord", "champ": "k",
             "valeur": "forgee", "ecrit": "2026-09-27T20:00:00Z", "auteur": "attaquant",
             "precedent": self.m.blob_serveur(self.chemin)}
        e.update(surcharges)
        return e

    def _lecture_refusee(self, service="nord", champ="k", motif=""):
        # intervalle de fetch annulé : le clone DOIT recevoir ce que le serveur vient d'écrire
        r = self.m.coffre(service, champ, COFFRE_INTERVALLE_FETCH="0.001")
        self.assertCode(r, 8, motif)
        self.assertEqual(r.sortie, b"", "rien ne doit sortir sur stdout en cas d'échec d'intégrité")
        self.assertIn("intégrité", r.erreur)
        with open(os.path.join(self.m.etat, "etat.json")) as f:
            self.assertIn("integrite", json.load(f)["alarmes"], "l'échec doit lever une alarme d'état")
        return r

    def test_sceau_forge(self):
        clair = ci.serialiser(self._entree(), bytes(32))  # sans k_sceau, le serveur scelle au hasard
        self.m.commit_serveur({self.chemin: self._chiffrer_infra(clair)})
        r = self._lecture_refusee(motif="sceau")
        self.assertIn("sceau", r.erreur)

    def test_blob_d_un_autre_id_recopie(self):
        autre = ci.chemin("infra", self.m.id_secret("nord", "autre"))
        self.m.commit_serveur({self.chemin: self.m.depot_serveur_obj().lire(self.m.blob_serveur(autre))})
        self._lecture_refusee(motif="id")

    def test_version_rejouee(self):
        v1 = self.m.blob_serveur(self.chemin)
        self.assertCode(self.m.ajouter("nord", "k", "v2", force=True), 0)
        self.m.commit_serveur({self.chemin: self.m.depot_serveur_obj().lire(v1)})
        self._lecture_refusee(motif="rejeu d'une version")

    def test_double_rejeu_passe_le_maillon_mais_pas_l_anti_rejeu(self):
        """a0 puis b1 remis à la suite : le `precedent` de b1 est bien a0 (le maillon passe) ;
        seule l'unicité de la version dans l'historique l'arrête."""
        d = self.m.depot_serveur_obj()
        v1 = self.m.blob_serveur(self.chemin)
        self.assertCode(self.m.ajouter("nord", "k", "v2", force=True), 0)
        v2 = self.m.blob_serveur(self.chemin)
        self.assertCode(self.m.ajouter("nord", "k", "v3", force=True), 0)
        self.m.commit_serveur({self.chemin: d.lire(v1)})
        self.m.commit_serveur({self.chemin: d.lire(v2)})
        r = self._lecture_refusee(motif="double rejeu")
        self.assertIn("REJOUÉE", r.erreur)

    def test_reveal_version_apres_double_rejeu_rend_8(self):
        """Revue Codex de d5838c8 : « `reveal --version` lit l'historique sans anti-rejeu ».
        L'orchestrateur le croit faux : `historique.versions` vérifie la chaîne `precedent` sur
        TOUT l'historique, et un blob répété la casse forcément (le seul maillon terminal est
        `absent`). Deux anciennes versions rejouées à la tête, puis chacune demandée."""
        d = self.m.depot_serveur_obj()
        v1 = self.m.blob_serveur(self.chemin)
        self.assertCode(self.m.ajouter("nord", "k", "v2", force=True), 0)
        v2 = self.m.blob_serveur(self.chemin)
        self.assertCode(self.m.ajouter("nord", "k", "v3", force=True), 0)
        r = self.m.coffre("reveal", "--target", "pro", "--id", self.id, "--version", v1)
        self.assertCode(r, 0, "contrôle positif : avant le rejeu, la version v1 se lit")
        self.assertEqual(r.sortie, b"v1\n")
        self.m.commit_serveur({self.chemin: d.lire(v1)})
        self.m.commit_serveur({self.chemin: d.lire(v2)})
        for v, nom in ((v1, "v1"), (v2, "v2")):
            r = self.m.coffre("reveal", "--target", "pro", "--id", self.id, "--version", v,
                              COFFRE_INTERVALLE_FETCH="0.001")
            self.assertCode(r, 8, "reveal --version %s après double rejeu" % nom)
            self.assertEqual(r.sortie, b"", "rien ne doit sortir sur stdout en cas d'échec d'intégrité")
            self.assertIn("chaîne rompue", r.erreur)
        with open(os.path.join(self.m.etat, "etat.json")) as f:
            self.assertIn("integrite", json.load(f)["alarmes"], "l'échec doit lever une alarme d'état")

    def test_recreation_avec_une_version_perimee(self):
        d = self.m.depot_serveur_obj()
        v1 = self.m.blob_serveur(self.chemin)
        self.assertCode(self.m.ajouter("nord", "k", "v2", force=True), 0)
        self.m.commit_serveur({self.chemin: None})
        self.m.commit_serveur({self.chemin: d.lire(v1)})
        self._lecture_refusee(motif="recréation périmée")

    def test_precedent_faux_meme_scelle_legitimement(self):
        """Isole le contrôle du MAILLON : une version neuve (jamais vue), scellée avec la bonne clé
        (un écrivain bogué), mais dont `precedent` ne désigne pas la version remplacée."""
        clair = ci.serialiser(self._entree(valeur="bogue", precedent="absent"), self.fam.k_sceau)
        self.m.commit_serveur({self.chemin: self._chiffrer_infra(clair)})
        r = self._lecture_refusee(motif="maillon")
        self.assertIn("chaîne rompue", r.erreur)

    def test_type_interdit_dans_infra(self):
        """Même scellé par une clé légitime, un `site` n'a rien à faire dans infra."""
        canon = "example.com|alice"
        id_ = ci.identifiant(self.fam.k_id, "site", canon)
        e = {"type": "site", "magasin": "infra", "id": id_, "site": "example.com", "login": "alice",
             "valeur": "x", "ecrit": "2026-09-27T20:00:00Z", "auteur": "bogue", "precedent": "absent"}
        chemin = ci.chemin("infra", id_)
        self.m.commit_serveur({chemin: self._chiffrer_infra(ci.serialiser(e, self.fam.k_sceau))})
        from coffre_cli.codes import ErreurCoffre
        from coffre_cli.depot import Lecteur
        c = self.m.contexte(COFFRE_INTERVALLE_FETCH="0.001")
        c.preparer_lecture()
        with self.assertRaises(ErreurCoffre) as erreur:
            Lecteur(c).lire("infra", id_)
        self.assertEqual(erreur.exception.code, 8)
        self.assertIn("interdit", erreur.exception.message)

    def test_objet_rendu_par_git_different_de_son_empreinte(self):
        """Un clone altéré (objet remplacé) ne passe pas pour sain : l'empreinte du contenu
        rendu par git est recalculée à chaque lecture."""
        blob = self.m.blob_serveur(self.chemin)
        autre = self.m.blob_serveur(ci.chemin("infra", self.m.id_secret("nord", "autre")))
        self.assertEqual(self.m.coffre("nord", "k").sortie, b"v1\n")
        cale = os.path.join(self.m.bin, "git-altere")
        with open(cale, "w") as f:
            f.write('#!/bin/sh\nexec /usr/bin/git $(printf "%%s " "$@" | sed "s/%s/%s/g")\n' % (blob, autre))
        os.chmod(cale, 0o755)
        r = self.m.coffre("nord", "k", COFFRE_GIT=cale)
        self.assertCode(r, 8)
        self.assertEqual(r.sortie, b"")
        self.assertIn("altéré", r.erreur)


class RejeuVuParLeCache(BancCoffre):
    """Revue Codex de d5838c8 : une ancienne version rejouée à la tête s'affichait dans `logins`
    sans alarme — seule la lecture de sa VALEUR l'attrapait. Le cache vérifie désormais la chaîne
    de chaque entrée qu'il lit : à la première construction comme en incrémental."""

    def _rejouer(self) -> None:
        m = self.m
        m.poser_secrets({("nord", "api_password"): "v1"})
        chemin = ci.chemin("infra", m.id_secret("nord", "api_password"))
        v1 = m.blob_serveur(chemin)
        self.assertCode(m.ajouter("nord", "api_password", "v2", force=True), 0)
        self.chemin, self.v1 = chemin, v1

    def _logins_refuses(self, motif: str) -> None:
        self.m.commit_serveur({self.chemin: self.m.depot_serveur_obj().lire(self.v1)})
        r = self.m.coffre("logins", "--target", "pro", COFFRE_INTERVALLE_FETCH="0.001")
        self.assertCode(r, 8, motif)
        self.assertEqual(r.sortie, b"", "rien ne doit sortir sur stdout en cas d'échec d'intégrité")
        self.assertIn("REJOUÉE", r.erreur)
        with open(os.path.join(self.m.etat, "etat.json")) as f:
            self.assertIn("integrite", json.load(f)["alarmes"], "l'échec doit lever une alarme d'état")

    def test_rejeu_a_la_tete_cache_incremental(self):
        self._rejouer()
        r = self.m.coffre("logins", "--target", "pro")
        self.assertCode(r, 0, "contrôle positif : avant le rejeu, logins passe")
        self.assertIn("nord / api", [l["name"] for l in json.loads(r.sortie)], "l'entrée doit être affichée")
        self.assertTrue(os.path.exists(os.path.join(self.m.etat, "cache-infra.age")), "le cache doit exister")
        self._logins_refuses("rejeu à la tête vu par le cache incrémental")

    def test_rejeu_a_la_tete_premiere_construction(self):
        self._rejouer()
        cache = os.path.join(self.m.etat, "cache-infra.age")
        if os.path.exists(cache):
            os.unlink(cache)
        self._logins_refuses("rejeu à la tête vu à la première construction")

    def test_cache_d_un_format_anterieur_reconstruit_et_reverifie(self):
        """Un cache de format 1 a été construit SANS la vérification de chaîne : il n'est jamais
        réutilisé. Ici, il est posé à la main après le rejeu, au commit du rejeu — le réutiliser
        afficherait l'entrée rejouée sans alarme."""
        self._rejouer()
        self.assertCode(self.m.coffre("logins", "--target", "pro"), 0)
        self.m.commit_serveur({self.chemin: self.m.depot_serveur_obj().lire(self.v1)})
        self.assertCode(self.m.coffre("nord", "autre_inexistant", COFFRE_INTERVALLE_FETCH="0.001"), 1)
        ctx = self.m.contexte()
        ctx.preparer_lecture()
        cle = ctx.config.cle_infra
        ancien = {"format": 1, "commit": ctx.commit, "entrees": {
            "infra/%s" % self.m.id_secret("nord", "api_password"): {
                "type": "secret", "service": "nord", "champ": "api_password", "a_valeur": True, "blob": self.v1}}}
        with open(os.path.join(self.m.etat, "cache-infra.age"), "wb") as f:
            f.write(ctx.age.chiffrer_pour_fichier_identite(json.dumps(ancien).encode(), cle))
        r = self.m.coffre("logins", "--target", "pro")
        self.assertCode(r, 8, "un cache de format 1 ne doit pas être réutilisé")
        self.assertIn("REJOUÉE", r.erreur)


class Deplacements(BancCoffre):
    def test_deplacement_rejoue_sans_suppression_de_l_origine(self):
        r = self.m.coffre("site-add", "--url", "https://ex.fr", "--user", "a", "--pass-stdin", entree=b"p1")
        self.assertCode(r, 0)
        id_a = json.loads(self.m.coffre("logins", "--target", "perso").sortie)[0]["id"]
        r = self.m.coffre("set", "--target", "perso", "--id", id_a, "--champs-stdin", entree=b'{"username": "b"}')
        self.assertCode(r, 0)
        id_b = json.loads(r.sortie)["id"]
        b1 = self.m.blob_serveur(ci.chemin("perso", id_b))
        r = self.m.coffre("set", "--target", "perso", "--id", id_b, "--champs-stdin", entree=b'{"password": "p2"}')
        self.assertCode(r, 0)
        d = self.m.depot_serveur_obj()
        self.m.commit_serveur({ci.chemin("perso", id_b): None})
        self.m.commit_serveur({ci.chemin("perso", id_b): d.lire(b1)})  # b1 porte precedent_id = a
        r = self.m.coffre("reveal", "--target", "perso", "--id", id_b, COFFRE_INTERVALLE_FETCH="0.001")
        self.assertCode(r, 8)
        self.assertEqual(r.sortie, b"")


class DeplacementBogue(BancCoffre):
    def test_deplacement_sans_suppression_meme_scelle(self):
        """Isole le contrôle du DÉPLACEMENT : une version neuve, scellée par la bonne clé, qui se
        dit déplacée (`precedent_id`) sans que son commit supprime l'origine — deux entrées
        vivantes pour un même compte."""
        self.assertCode(self.m.coffre("site-add", "--url", "https://ex.fr", "--user", "a", "--pass-stdin", entree=b"p"), 0)
        ctx = self.m.contexte()
        ctx.preparer_lecture()
        famille = ctx.cles_perso("banc").famille
        id_a = ci.identifiant(famille.k_id, "site", "ex.fr|a")
        blob_a = self.m.blob_serveur(ci.chemin("perso", id_a))
        id_b = ci.identifiant(famille.k_id, "site", "ex.fr|b")
        e = {"type": "site", "magasin": "perso", "id": id_b, "site": "ex.fr", "login": "b", "url": ["https://ex.fr"],
             "valeur": "p", "ecrit": "2026-09-27T20:00:00Z", "auteur": "bogue", "precedent": blob_a,
             "precedent_id": id_a}
        dest, _ = ctx.destinataires("perso")
        self.m.commit_serveur({ci.chemin("perso", id_b): ctx.age.chiffrer(ci.serialiser(e, famille.k_sceau), dest)})
        r = self.m.coffre("reveal", "--target", "perso", "--id", id_b, COFFRE_INTERVALLE_FETCH="0.001")
        self.assertCode(r, 8, "déplacement non atomique")
        self.assertIn("déplacement sans suppression", r.erreur)


class Epingles(BancCoffre):
    def setUp(self):
        super().setUp()
        self.m.poser_secrets({("nord", "k"): "v1"})

    def test_destinataires_changes_cote_depot_ecriture_refusee_avant_chiffrement(self):
        from tests.outillage import generer_cle
        _, cle_attaquant = generer_cle()
        d = self.m.depot_serveur_obj()
        actuel = d.lire(self.m.blob_serveur("infra/.age-recipients"))
        self.m.commit_serveur({"infra/.age-recipients": actuel + cle_attaquant.encode() + b"\n"})
        avant = self.m.argv_bin()
        r = self.m.ajouter("nord", "k", "v2", force=True)
        self.assertCode(r, 8)
        self.assertIn("épingle", r.erreur)
        nouveau = self.m.argv_bin()[len(avant):]
        self.assertNotIn(cle_attaquant, nouveau, "la CLI a chiffré pour la clé de l'attaquant")
        self.assertNotIn('"genre": "api"', self.m.argv_ssh().split("upload-pack")[-1],
                         "une requête est partie malgré l'épingle")
        r = self.m.coffre("nord", "k")  # les lectures continuent, alarme dite
        self.assertCode(r, 0)
        self.assertEqual(r.sortie, b"v1\n")
        self.assertIn("ALARME epingle", r.erreur)

    def test_cles_perso_remplacee_lecture_par_l_epingle(self):
        self.assertCode(self.m.coffre("site-add", "--url", "https://ex.fr", "--user", "a", "--pass-stdin",
                                      entree=b"vrai"), 0)
        # l'attaquant remplace cles/perso.age par une clé de coffre qu'il a choisie, chiffrée
        # pour l'enclave (dont il connaît la clé publique)
        from tests.outillage import generer_cle
        import base64
        import subprocess
        prive, _ = generer_cle()
        faux = json.dumps({"format": 1, "cle_coffre_perso": prive,
                           "k_site": base64.b64encode(bytes(32)).decode()}).encode()
        blob = subprocess.run(["/opt/homebrew/bin/age", "-e", "-r", self.m.public(self.m.enclave)], input=faux,
                              capture_output=True, check=True).stdout
        self.m.commit_serveur({"cles/perso.age": blob})
        r = self.m.coffre("logins", "--target", "perso", COFFRE_INTERVALLE_FETCH="0.001")
        self.assertCode(r, 0, "la lecture perso doit continuer par le blob ÉPINGLÉ")
        self.assertIn("ALARME epingle", r.erreur)
        self.assertEqual(len(json.loads(r.sortie)), 1)
        r = self.m.coffre("site-add", "--url", "https://ex.fr", "--user", "a", "--pass-stdin", entree=b"autre")
        self.assertCode(r, 8)


class AgeInterrompu(BancCoffre):
    """Un age TUÉ (délai dépassé, signal) n'a rien jugé : code 3, AUCUNE alarme d'intégrité.

    Vécu le 26/11/2026 18:56 : Mac saturé, un age tué sans un mot a levé l'alarme `integrite` sur un
    fichier d'infra intact ; l'alarme est restée levée un jour. Le contrôle positif (`exit 1` muet)
    prouve que le banc distingue : un REFUS d'age reste une faute d'intégrité."""

    def setUp(self):
        super().setUp()
        self.m.poser_secrets({("nord", "k"): "v1"})

    def _faux_age(self, corps: str) -> str:
        chemin = os.path.join(self.m.racine, "faux-age")
        with open(chemin, "w") as f:
            f.write("#!/bin/sh\n" + corps + "\n")
        os.chmod(chemin, 0o755)
        return chemin

    def _alarmes(self):
        with open(os.path.join(self.m.etat, "etat.json")) as f:
            return json.load(f).get("alarmes", {})

    def _lire_l_entree_avec(self, corps: str, borne: float = 60.0):
        """Le faux age ne sert QU'AU déchiffrement de l'ENTRÉE (chemin de l'alarme du 26/11, depot.lire_version) :
        la clé de famille est déjà chargée par le vrai age. Rend l'ErreurCoffre levée."""
        import dataclasses
        from coffre_cli.codes import ErreurCoffre
        from coffre_cli.depot import Lecteur
        c = self.m.contexte(COFFRE_INTERVALLE_FETCH="0.001")
        c.preparer_lecture()
        c.cles_secret()
        c.age.config = dataclasses.replace(c.age.config, age=self._faux_age(corps), borne_age=borne)
        with self.assertRaises(ErreurCoffre) as erreur:
            Lecteur(c).lire("infra", self.m.id_secret("nord", "k"))
        return erreur.exception

    def test_delai_depasse_code_3_sans_alarme(self):
        e = self._lire_l_entree_avec("exec /bin/sleep 30", borne=1.0)
        self.assertEqual(e.code, 3, "un age en délai dépassé n'est pas une faute d'intégrité : %s" % e.message)
        self.assertIn("age interrompu (délai dépassé)", e.message)
        self.assertNotIn("integrite", self._alarmes())

    def test_tue_par_un_signal_code_3_sans_alarme(self):
        e = self._lire_l_entree_avec("kill -9 $$")
        self.assertEqual(e.code, 3, e.message)
        self.assertIn("tué par le signal 9", e.message)
        self.assertNotIn("integrite", self._alarmes())

    def test_refus_muet_d_age_reste_une_faute_d_integrite(self):
        e = self._lire_l_entree_avec("exit 1")
        self.assertEqual(e.code, 8, "contrôle positif : un age qui REFUSE doit rester 8")
        self.assertIn("sans message", e.message)
        self.assertIn("integrite", self._alarmes(), "contrôle positif : ce chemin lève bien l'alarme")

    def test_le_vrai_age_relit_ensuite(self):
        """Après une interruption, la même lecture réussit : rien n'a été gâté ni latché."""
        self.assertCode(self.m.coffre("nord", "k", COFFRE_AGE=self._faux_age("exec /bin/sleep 30"),
                                      COFFRE_BORNE_AGE="1"), 3)
        r = self.m.coffre("nord", "k")
        self.assertCode(r, 0)
        self.assertEqual(r.sortie, b"v1\n")


if __name__ == "__main__":
    unittest.main()
