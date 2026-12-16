"""La porte APPAREIL (FORMAT § 12, PLAN § 9.4) : un appareil approuvé SANS enclave lit et écrit le perso par
`cles/site.age`, et chaque refus a son contrôle positif.

Le monde est celui d'une chaîne fondée (`jeu_monde.jeu_du_monde`) : `site.age` est un VRAI fichier age, ouvert par la clé
fichier de l'appareil du banc (`mac-mini`, destinataire de la liste perso) ; les entrées perso sont écrites APRÈS la
chaîne, par la porte enclave du banc (qui joue ici le Mac), donc chiffrées pour la liste perso épinglée, appareil compris.
« Sans enclave » = `COFFRE_IDENTITE_ENCLAVE` désigne un fichier absent : la seule chose qui sépare les deux portes.

Ce que ces bancs prouvent, chacun par le CAS :
- un appareil sans enclave lit ET écrit le perso, et ce qu'il écrit se relit par la porte enclave (sans que l'une ou
  l'autre n'ait servi à fabriquer le résultat de l'autre) ;
- le Mac, enclave présente, garde son invite : la porte appareil ne le détourne pas ;
- un refus ne se rattrape JAMAIS par l'autre porte : enclave présente puis en échec, session périmée ;
- les contrôles de la porte appareil : épinglée, destinataire, `k_site` du fichier, témoin, substitution par le serveur.
"""
import json
import os

from tests.outillage import BancCoffre, generer_cle, materiau  # EN PREMIER : pose le chemin de lib/identite

from coffre_cli.codes import INTEGRITE, SESSION_PERIMEE
from tests.jeu_monde import adopter, jeu_du_monde

AVERTISSEMENT_APPAREIL = "lecture perso par l'appareil"
AVERTISSEMENT_ENCLAVE = "lecture perso demandée"


class Base(BancCoffre):
    def fonder(self, **forge):
        self.j = jeu_du_monde(self.m, **forge)
        adopter(self.m, self.j)

    def sans_enclave(self, **env):
        env = dict(env)
        env["COFFRE_IDENTITE_ENCLAVE"] = os.path.join(self.m.racine, "absente")
        return env

    def ecrire_au_mac(self, url="https://ex.fr/a", user="alice", mdp=b"mdp-1"):
        """Une entrée perso écrite par la porte enclave : chiffrée pour la liste perso ÉPINGLÉE (appareil compris)."""
        r = self.m.coffre("site-add", "--url", url, "--user", user, "--pass-stdin", entree=mdp,
                          COFFRE_INTERVALLE_FETCH="0.001")
        self.assertCode(r, 0, "écriture de banc par la porte enclave")

    def comptes(self, **env):
        r = self.m.coffre("logins", "--target", "perso", COFFRE_INTERVALLE_FETCH="0.001", **env)
        return r, (json.loads(r.sortie) if r.code == 0 else None)


class PorteAppareil(Base):
    def test_un_appareil_sans_enclave_lit_et_ecrit_le_perso(self):
        self.fonder()
        self.ecrire_au_mac("https://ex.fr/a", "alice", b"mdp-1")
        debut = len(self.m.argv_bin())
        r, comptes = self.comptes(**self.sans_enclave())
        self.assertCode(r, 0, "lecture par la porte appareil")
        self.assertEqual([c["url"] for c in comptes], ["https://ex.fr/a"])
        self.assertIn(AVERTISSEMENT_APPAREIL, r.erreur)
        self.assertNotIn(AVERTISSEMENT_ENCLAVE, r.erreur)
        self.assertNotIn("-i " + self.m.enclave, self.m.argv_bin()[debut:], "la porte appareil n'a pas touché à l'enclave")
        # écriture par la porte appareil, relue par la porte enclave : les deux portes tiennent le MÊME k_site.
        # Revue AVAL R1 : la porte appareil ne prouve pas l'utilisateur, l'écriture est donc DÉCLARÉE (--auteur ET --motif).
        r = self.m.coffre("site-add", "--url", "https://autre.fr", "--user", "alice", "--pass-stdin",
                          "--auteur", "claude/banc", "--motif", "écriture de banc par la porte appareil", entree=b"mdp-2",
                          COFFRE_INTERVALLE_FETCH="0.001", **self.sans_enclave())
        self.assertCode(r, 0, "écriture par la porte appareil")
        r, comptes = self.comptes()
        self.assertCode(r, 0)
        self.assertEqual(sorted(c["url"] for c in comptes), ["https://autre.fr", "https://ex.fr/a"])

    def test_le_mac_garde_son_enclave(self):
        self.fonder()
        self.ecrire_au_mac()
        debut = len(self.m.argv_bin())
        r, _ = self.comptes()
        self.assertCode(r, 0)
        self.assertIn(AVERTISSEMENT_ENCLAVE, r.erreur)
        self.assertNotIn(AVERTISSEMENT_APPAREIL, r.erreur)
        self.assertIn("-i " + self.m.enclave, self.m.argv_bin()[debut:], "la porte enclave a ouvert cles/perso.age")

    def test_la_cle_de_l_appareil_n_apparait_ni_sur_stdout_ni_sur_stderr(self):
        self.fonder()
        self.ecrire_au_mac()
        r, _ = self.comptes(**self.sans_enclave())
        self.assertCode(r, 0)
        cle = self.m.prive(os.path.join(self.m.etat, "cle-infra.txt"))
        for flux, nom in ((r.sortie.decode("utf-8", "replace"), "stdout"), (r.erreur, "stderr")):
            self.assertNotIn(cle, flux, "la clé de l'appareil est sur " + nom)


class Refus(Base):
    def test_sans_enclave_ni_site_age_epingle(self):
        # le monde NON fondé : épingles de format 1, pas de `site.age` — l'état d'un appareil que la cérémonie n'a pas atteint
        r, _ = self.comptes(**self.sans_enclave())
        self.assertCode(r, INTEGRITE, "aucune porte (le code d'avant : une enclave absente rendait déjà 8)")
        self.assertIn("aucune porte perso sur cet appareil", r.erreur)
        self.assertEqual(r.sortie, b"")
        r, _ = self.comptes()  # contrôle positif : avec l'enclave, la même commande passe
        self.assertCode(r, 0)

    def test_identite_absente_de_la_liste_perso(self):
        self.fonder()
        self.ecrire_au_mac()
        autre, public = generer_cle()
        chemin = os.path.join(self.m.racine, "autre-cle.txt")
        with open(chemin, "w") as f:
            f.write("# public key: %s\n%s\n" % (public, autre))
        os.chmod(chemin, 0o600)
        r, _ = self.comptes(**self.sans_enclave(COFFRE_CLE_INFRA=chemin))
        self.assertCode(r, INTEGRITE, "identité étrangère")
        self.assertIn("n'est pas destinataire de perso/.age-recipients", r.erreur)
        self.assertEqual(r.sortie, b"")
        r, _ = self.comptes(**self.sans_enclave())  # contrôle positif : la clé de l'appareil passe
        self.assertCode(r, 0)

    def test_site_age_d_un_autre_k_site_est_refuse_par_le_temoin(self):
        self.fonder(k_site_du_fichier=bytes(range(32)))
        self.ecrire_au_mac()  # scellée par le VRAI k_site (celui de cles/perso.age)
        r, _ = self.comptes(**self.sans_enclave())
        self.assertCode(r, INTEGRITE, "k_site étranger")
        self.assertIn("ne scelle pas les entrées de ce coffre", r.erreur)
        self.assertIn("cles/site.age", r.erreur)
        self.assertEqual(r.sortie, b"")
        # R1 : la porte appareil ne prouve pas l'utilisateur, l'écriture dit donc QUI et POURQUOI (sinon elle n'arriverait pas au témoin)
        r = self.m.coffre("site-add", "--url", "https://autre.fr", "--user", "alice", "--pass-stdin", "--auteur", "agent-banc",
                          "--motif", "essai du témoin k_site", entree=b"mdp-2",
                          COFFRE_INTERVALLE_FETCH="0.001", **self.sans_enclave())
        self.assertCode(r, INTEGRITE, "une écriture sous un k_site faux est refusée avant d'écrire")
        r, comptes = self.comptes()  # la porte enclave, elle, tient le bon k_site : rien n'a été écrit de faux
        self.assertCode(r, 0)
        self.assertEqual([c["url"] for c in comptes], ["https://ex.fr/a"])

    def test_l_enclave_presente_puis_en_echec_n_est_jamais_remplacee_par_l_appareil(self):
        self.fonder()
        self.ecrire_au_mac()
        mauvaise, public = generer_cle()  # un fichier d'enclave qui EXISTE mais n'ouvre pas cles/perso.age
        chemin = os.path.join(self.m.racine, "enclave-cassee.txt")
        with open(chemin, "w") as f:
            f.write("# public key: %s\n%s\n" % (public, mauvaise))
        os.chmod(chemin, 0o600)
        debut = len(self.m.argv_bin())
        r, _ = self.comptes(COFFRE_IDENTITE_ENCLAVE=chemin)
        self.assertNotEqual(r.code, 0, "l'enclave a échoué : la commande échoue")
        self.assertEqual(r.sortie, b"")
        self.assertNotIn(AVERTISSEMENT_APPAREIL, r.erreur, "aucun repli sur la porte appareil")
        self.assertIn("-i " + chemin, self.m.argv_bin()[debut:], "l'enclave cassée a bien été essayée")
        r, _ = self.comptes(COFFRE_IDENTITE_ENCLAVE=self.m.enclave)  # contrôle positif : la vraie enclave passe
        self.assertCode(r, 0)

    def test_une_session_perimee_rend_9_sans_repli_sur_l_appareil(self):
        self.fonder()
        self.ecrire_au_mac()
        clair = self.m.cles_perso_en_clair()
        faux = "0" * 40
        r = self.m.par_session(materiau(faux, clair["cle_coffre_perso"], clair["k_site"]), "logins", "--target", "perso",
                               **self.sans_enclave(COFFRE_INTERVALLE_FETCH="0.001"))
        self.assertCode(r, SESSION_PERIMEE, "session périmée")
        self.assertNotIn(AVERTISSEMENT_APPAREIL, r.erreur, "la porte appareil aurait pu ouvrir : elle ne doit pas")
        r = self.m.par_session(materiau(self.m.epingle(), clair["cle_coffre_perso"], clair["k_site"]), "logins",
                               "--target", "perso", **self.sans_enclave(COFFRE_INTERVALLE_FETCH="0.001"))
        self.assertCode(r, 0, "contrôle positif : la session à jour passe")

    def test_site_age_substitue_par_le_depot_n_est_pas_lu(self):
        self.fonder()
        self.ecrire_au_mac()
        r, _ = self.comptes(**self.sans_enclave())
        self.assertCode(r, 0)
        # le serveur remplace `site.age` (un fichier age pour la MÊME liste, mais d'un autre `k_site`) sans transition
        faux = self.j.stocker(b"site.age:substitue")  # octets quelconques : c'est l'épingle qui doit parler
        self.m.commit_serveur({"cles/site.age": self.j.lecteur(faux)}, "coffre/v1 cles banc")
        r, comptes = self.comptes(**self.sans_enclave())
        self.assertCode(r, 0, "les lectures continuent par le blob ÉPINGLÉ")
        self.assertEqual([c["url"] for c in comptes], ["https://ex.fr/a"])
        r = self.m.coffre("site-add", "--url", "https://autre.fr", "--user", "alice", "--pass-stdin", "--auteur", "agent-banc",
                          "--motif", "essai de l'épingle", entree=b"mdp-2",
                          COFFRE_INTERVALLE_FETCH="0.001", **self.sans_enclave())
        self.assertCode(r, INTEGRITE, "les écritures sont refusées tant que la tête ne correspond plus aux épingles")

    def test_entree_non_rechiffree_pour_l_appareil_est_dite(self):
        # Fenêtre T → R (FORMAT § 12) : l'appareil est déjà destinataire de la liste perso mais ses entrées ne le sont pas
        # encore. La commande le dit en toutes lettres : ce n'est ni un coffre altéré ni une clé fausse.
        self.m.coffre("site-add", "--url", "https://ex.fr/a", "--user", "alice", "--pass-stdin", entree=b"mdp-1")
        self.fonder()
        r, _ = self.comptes(**self.sans_enclave())
        self.assertCode(r, INTEGRITE)
        self.assertIn("pas encore fait pour cet appareil", r.erreur)
        self.assertEqual(r.sortie, b"")
