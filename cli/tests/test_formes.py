"""Formes dangereuses (D7 corrigé par M1, R2) et aucune valeur en argument de sous-processus.

- `coffre` et `coffre <service>` rendent des NOMS, jamais une valeur ;
- toute valeur en argument est refusée (2) SANS être répétée sur stderr, et rien n'est écrit ;
- les commandes retirées (déversements en masse) sont refusées ;
- aucune valeur n'apparaît dans l'argv d'un sous-processus (ssh, git, age, age-keygen) : même
  garde que `test_coffre_deposer.py`, étendue à tous les binaires par des cales qui journalisent.
"""
import json
import unittest

from tests.outillage import BancCoffre

VALEURS = {
    ("nord", "postgres_password"): "VALEUR-TEMOIN-pg-7f3a",
    ("nord", "env_file"): "A=VALEUR-TEMOIN-env-1\nB=2\n",
    ("telegram", "serveur_bot"): "VALEUR-TEMOIN-bot-9c2e",
}


class NomsSeulement(BancCoffre):
    def setUp(self):
        super().setUp()
        self.m.poser_secrets(VALEURS)

    def _aucune_valeur(self, r):
        for v in VALEURS.values():
            for morceau in v.split("\n"):
                if len(morceau) > 6:
                    self.assertNotIn(morceau.encode(), r.sortie)
                    self.assertNotIn(morceau, r.erreur)

    def test_coffre_seul_liste_les_services(self):
        r = self.m.coffre()
        self.assertCode(r, 0)
        self.assertEqual(r.sortie, b"nord\ntelegram\n")
        self._aucune_valeur(r)

    def test_coffre_service_liste_les_champs(self):
        r = self.m.coffre("nord")
        self.assertCode(r, 0)
        self.assertEqual(r.sortie, b"env_file\npostgres_password\n")
        self._aucune_valeur(r)

    def test_services_sans_sops(self):
        r = self.m.coffre("services")
        self.assertCode(r, 0)
        self.assertEqual(r.sortie.decode().split(), ["nord", "telegram"])

    def test_service_inconnu(self):
        r = self.m.coffre("inconnu")
        self.assertCode(r, 1)
        self.assertEqual(r.sortie, b"")


class ValeurEnArgumentRefusee(BancCoffre):
    SECRET = "VALEUR-EN-ARGV-5d1c"

    def _refus_sans_echo(self, *args, entree=b""):
        avant = self.m.serveur_git("rev-parse", "main")
        r = self.m.coffre(*args, entree=entree)
        self.assertCode(r, 2, " ".join(a if a != self.SECRET else "<secret>" for a in args))
        self.assertNotIn(self.SECRET, r.erreur, "la valeur refusée est répétée sur stderr")
        self.assertNotIn(self.SECRET.encode(), r.sortie)
        self.assertEqual(self.m.serveur_git("rev-parse", "main"), avant, "quelque chose a été écrit")
        self.assertNotIn('"genre": "api"', self.m.argv_ssh(), "une requête est partie au service")

    def test_add_positionnel(self):
        self._refus_sans_echo("add", "svc", "champ", self.SECRET)

    def test_add_positionnel_avec_from_stdin(self):
        self._refus_sans_echo("add", "svc", "champ", self.SECRET, "--from-stdin", entree=b"x")

    def test_options_de_valeur(self):
        for opt in ("--value", "--pass", "--valeur", "--password"):
            self._refus_sans_echo("add", "svc", "champ", opt, self.SECRET)
        self._refus_sans_echo("add", "svc", "champ", "--value=" + self.SECRET)
        self._refus_sans_echo("site-add", "--url", "https://x.fr", "--user", "u", "--pass", self.SECRET)
        self._refus_sans_echo("set", "--target", "pro", "--id", "0" * 32, "--value", self.SECRET)

    def test_add_sans_from_stdin(self):
        self._refus_sans_echo("add", "svc", "champ")

    def test_lecture_avec_argument_en_trop(self):
        self._refus_sans_echo("svc", "champ", self.SECRET)

    def test_option_inconnue_non_repetee(self):
        self._refus_sans_echo("logins", "--target", "pro", "--" + self.SECRET)

    def test_commandes_retirees(self):
        for cmd in ("edit", "chrome-read", "list", "ls", "all"):
            r = self.m.coffre(cmd)
            self.assertCode(r, 2, cmd)
            self.assertEqual(r.sortie, b"")


class NoteDeSiteParEntreeStandard(BancCoffre):
    """Revue Codex de d5838c8 : `site-add --note <texte>` mettait un texte libre dans argv, contre
    la règle « jamais une valeur en argument ». Retiré, et refusé EN LE NOMMANT : la note passe
    par `--champs-stdin` (JSON {"password", "note"?}, clés fermées), comme `set --champs-stdin`.
    Mesuré : aucun des anciens outils de l'utilisateur n'appelle `site-add`."""
    NOTE = "NOTE-TEMOIN-8e2b"
    MDP = "MDP-TEMOIN-41c7"

    def _rien_n_est_parti(self, avant):
        self.assertEqual(self.m.serveur_git("rev-parse", "main"), avant, "quelque chose a été écrit")
        self.assertNotIn('"genre": "api"', self.m.argv_ssh(), "une requête est partie au service")

    def test_note_en_argument_refusee_en_nommant_champs_stdin(self):
        avant = self.m.serveur_git("rev-parse", "main")
        for note in (["--note", self.NOTE], ["--note=" + self.NOTE]):
            r = self.m.coffre("site-add", "--url", "https://ex.fr", "--user", "alice", "--pass-stdin", *note,
                              entree=self.MDP.encode())
            self.assertCode(r, 2, "--note en argument")
            self.assertIn("--champs-stdin", r.erreur, "le refus doit nommer --champs-stdin")
            self.assertNotIn(self.NOTE, r.erreur, "la note refusée est répétée sur stderr")
        self._rien_n_est_parti(avant)

    def test_champs_stdin_porte_la_note_hors_de_argv(self):
        r = self.m.coffre("site-add", "--url", "https://ex.fr", "--user", "alice", "--champs-stdin",
                          entree=json.dumps({"password": self.MDP, "note": self.NOTE}).encode())
        self.assertCode(r, 0)
        id_ = json.loads(self.m.coffre("logins", "--target", "perso").sortie)[0]["id"]
        from coffre_cli.depot import Lecteur
        ctx = self.m.contexte()
        ctx.preparer_lecture()
        champs = Lecteur(ctx, objet_perso="banc").lire("perso", id_)
        self.assertEqual((champs["valeur"], champs.get("note")), (self.MDP, self.NOTE))
        argv = self.m.argv_ssh() + self.m.argv_bin()
        self.assertIn('"genre": "api"', argv, "contrôle positif : l'écriture est bien partie")
        for temoin in (self.NOTE, self.MDP):
            self.assertNotIn(temoin, argv, "une valeur est passée en argument de sous-processus")
        # --pass-stdin seul reste valable (sans note)
        self.assertCode(self.m.coffre("site-add", "--url", "https://autre.fr", "--user", "alice", "--pass-stdin",
                                      entree=b"p2"), 0)

    def test_champs_stdin_porte_l_adresse_hors_de_argv(self):
        """R13 : `site-add --user I --champs-stdin` prend l'adresse dans le JSON (clé `url`) : un jeton en paramètre ne
        passe pas par `ps`. Une adresse EN DOUBLE (argv et JSON), ou nulle part, est refusée avant toute écriture."""
        jeton = "TEMOIN-JETON-ADRESSE-5d1f"
        r = self.m.coffre("site-add", "--user", "alice", "--champs-stdin",
                          entree=json.dumps({"password": self.MDP, "url": "https://ex.fr/cb?jeton=" + jeton}).encode())
        self.assertCode(r, 0)
        argv = self.m.argv_ssh() + self.m.argv_bin()
        self.assertIn('"genre": "api"', argv, "contrôle positif : l'écriture est bien partie")
        self.assertNotIn(jeton, argv, "l'adresse est passée en argument de sous-processus")
        [compte] = json.loads(self.m.coffre("logins", "--target", "perso").sortie)
        self.assertIn("ex.fr", json.dumps(compte), "l'entrée est celle de l'adresse du JSON")
        avant = self.m.serveur_git("rev-parse", "main")
        debut = len(self.m.argv_ssh())  # l'écriture légitime ci-dessus est déjà au journal : on ne juge que les refus
        for args, corps, fragment in (
                (["--url", "https://ex.fr", "--champs-stdin"], {"password": "p", "url": "https://ex.fr"}, "UNE fois"),
                (["--champs-stdin"], {"password": "p"}, "adresse absente"),
                (["--pass-stdin"], b"p", "usage"),  # `--pass-stdin` ne porte pas d'adresse : `--url` reste requis
                (["--champs-stdin"], {"password": "p", "url": 3}, "attendu")):
            with self.subTest(args=args):
                entree = corps if isinstance(corps, bytes) else json.dumps(corps).encode()
                r = self.m.coffre("site-add", "--user", "alice", *args, entree=entree)
                self.assertCode(r, 2)
                self.assertIn(fragment, r.erreur)
        self.assertEqual(self.m.serveur_git("rev-parse", "main"), avant, "quelque chose a été écrit")
        self.assertNotIn('"genre": "api"', self.m.argv_ssh()[debut:], "une requête est partie au service")

    def test_champs_stdin_cles_fermees(self):
        avant = self.m.serveur_git("rev-parse", "main")
        for corps in ({"password": "p", "notes": self.NOTE}, {"note": self.NOTE}, {"password": 3},
                      {"password": "p", "note": 5}, [self.NOTE], self.NOTE):
            r = self.m.coffre("site-add", "--url", "https://ex.fr", "--user", "alice", "--champs-stdin",
                              entree=json.dumps(corps).encode())
            self.assertCode(r, 2, "clés fermées : %s refusé" % type(corps).__name__)
            self.assertNotIn(self.NOTE, r.erreur)
        r = self.m.coffre("site-add", "--url", "https://ex.fr", "--user", "alice", "--pass-stdin", "--champs-stdin",
                          entree=b"p")
        self.assertCode(r, 2, "--pass-stdin ET --champs-stdin")
        self._rien_n_est_parti(avant)


class AucuneValeurDansArgv(BancCoffre):
    def test_aucune_valeur_dans_l_argv_de_ssh_git_age(self):
        # écritures, lectures, perso, historique, recherche : tout ce qui touche une valeur
        for (s, c), v in VALEURS.items():
            self.assertCode(self.m.ajouter(s, c, v), 0)
        self.assertCode(self.m.ajouter("nord", "postgres_password", "VALEUR-TEMOIN-pg-v2", force=True), 0)
        for (s, c) in VALEURS:
            self.assertCode(self.m.coffre(s, c), 0)
        self.assertCode(self.m.coffre("site-add", "--url", "https://ex.fr", "--user", "alice", "--pass-stdin",
                                      entree=b"VALEUR-TEMOIN-site-11"), 0)
        logins = json.loads(self.m.coffre("logins", "--target", "pro").sortie)
        for l in logins:
            self.assertCode(self.m.coffre("reveal", "--target", "pro", "--id", l["id"]), 0)
            self.assertCode(self.m.coffre("history", "--target", "pro", "--id", l["id"]), 0)
        perso = json.loads(self.m.coffre("logins", "--target", "perso").sortie)
        self.assertCode(self.m.coffre("set", "--target", "perso", "--id", perso[0]["id"], "--champs-stdin",
                                      entree=json.dumps({"password": "VALEUR-TEMOIN-site-12"}).encode()), 0)
        self.assertCode(self.m.coffre("nord", "postgres_password", COFFRE_NO_CLIP="", COFFRE_CLIP="1"), 0)
        argv = self.m.argv_ssh() + self.m.argv_bin()
        self.assertIn('"genre": "api"', argv, "le faux ssh n'a pas vu d'écriture : le banc ne prouve rien")
        self.assertIn("age -d", argv, "aucun appel age journalisé : le banc ne prouve rien")
        self.assertIn("git ", argv)
        temoins = ["VALEUR-TEMOIN-pg-7f3a", "VALEUR-TEMOIN-env-1", "VALEUR-TEMOIN-bot-9c2e", "VALEUR-TEMOIN-pg-v2",
                   "VALEUR-TEMOIN-site-11", "VALEUR-TEMOIN-site-12"]
        for t in temoins:
            self.assertNotIn(t, argv, "une valeur est passée en argument de sous-processus")
        perso_clair = self.m.cles_perso_en_clair()
        self.assertNotIn(perso_clair["cle_coffre_perso"], argv, "la clé de coffre perso est passée en argument")


if __name__ == "__main__":
    unittest.main()
