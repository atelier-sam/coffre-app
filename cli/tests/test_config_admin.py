"""Les réglages d'ADMINISTRATION par fichier (revue AVAL R4) : la CLI que lance Coffre.app (HOME, PATH, LANG et rien d'autre)
atteint la file des demandes et la publication des clés, sans variable d'environnement.

Deux étages :
- le fichier `<état>/admin.json` en lui-même : schéma fermé, propriété de l'utilisateur, mode 600, jamais un lien ;
  chaque refus a son contrôle positif (le même fichier, sans le défaut, passe) et ne cite JAMAIS une valeur ;
- de bout en bout sur la doublure : la CLI SANS variable d'administration échoue (« non configuré »), puis, avec le
  fichier posé, lit la file des demandes et publie les clés.
"""
import json
import os
import stat
import tempfile
import unittest
from unittest import mock

from tests.outillage import BancCoffre  # noqa: I001 — EN PREMIER : pose le chemin de lib/identite

from coffre_cli import config
from coffre_cli.codes import USAGE, ErreurCoffre
from tests.jeu_monde import adopter, demande_signee, deposer, env_guichet, jeu_du_monde
from tests.test_ceremonie import monde_vierge

COMPLET = {"format": 1, "admin_publier": "/usr/bin/ssh h docker exec -i coffre coffre-service ecrire-cles --appareil mac-mini",
           "admin_synchroniseur": "/usr/bin/ssh h synchroniseur", "admin_demandes": "/usr/bin/ssh h demandes",
           "enrolement": "/usr/bin/ssh h guichet"}
SENTINELLE = "VALEUR-A-NE-JAMAIS-CITER"


class Fichier(unittest.TestCase):
    def setUp(self):
        self.dossier = tempfile.mkdtemp(prefix="coffre-reglages-")
        self.addCleanup(lambda: __import__("shutil").rmtree(self.dossier, ignore_errors=True))
        self.chemin = os.path.join(self.dossier, config.NOM_REGLAGES_ADMIN)

    def poser(self, contenu=COMPLET, mode=0o600, brut=None):
        if os.path.isdir(self.chemin) and not os.path.islink(self.chemin):
            os.rmdir(self.chemin)
        elif os.path.lexists(self.chemin):
            os.unlink(self.chemin)  # un fichier de mode 400 ne se rouvre pas en écriture : on le remplace
        with open(self.chemin, "wb") as f:
            f.write(brut if brut is not None else json.dumps(contenu).encode("utf-8"))
        os.chmod(self.chemin, mode)

    def charger(self, **env):
        return config.charger(dict({"HOME": self.dossier, "COFFRE_ETAT": self.dossier}, **env))

    def refuse(self, fragment, **kw):
        """Le fichier posé comme `kw` est refusé : par `lire_reglages_admin` (code 2) ET, sans bloquer la CLI, par `charger`."""
        with self.assertRaises(ErreurCoffre) as c:
            config.lire_reglages_admin(self.chemin)
        self.assertEqual(c.exception.code, USAGE)
        self.assertIn(fragment, c.exception.message)
        self.assertNotIn(SENTINELLE, c.exception.message, "un refus ne cite jamais une valeur")
        cfg = self.charger()  # lire un secret ne dépend pas de ce fichier : aucune exception ici
        for cle, _ in config.REGLAGES_ADMIN:
            self.assertIsNone(getattr(cfg, cle), "aucun réglage ne vient d'un fichier refusé : %s" % cle)
        self.assertIn(fragment, cfg.reglages_admin_refus)
        self.assertIn(fragment, cfg.reglage_manquant("COFFRE_ADMIN_PUBLIER"), "la commande dit POURQUOI, pas « non configuré »")

    def controle_positif(self):
        self.poser()
        self.assertEqual(config.lire_reglages_admin(self.chemin), {k: v for k, v in COMPLET.items() if k != "format"})


class Lecture(Fichier):
    def test_absent_rien_n_est_regle(self):
        self.assertEqual(config.lire_reglages_admin(self.chemin), {})
        cfg = self.charger()
        self.assertEqual((cfg.admin_publier, cfg.admin_demandes, cfg.admin_synchroniseur, cfg.enrolement, cfg.reglages_admin_refus),
                         (None, None, None, None, None))
        self.assertIn("non configuré", cfg.reglage_manquant("COFFRE_ADMIN_PUBLIER"))

    def test_valide_et_chemin_par_defaut_depuis_home(self):
        self.poser()
        cfg = self.charger()
        self.assertEqual((cfg.admin_publier, cfg.admin_synchroniseur, cfg.admin_demandes, cfg.enrolement),
                         (COMPLET["admin_publier"], COMPLET["admin_synchroniseur"], COMPLET["admin_demandes"], COMPLET["enrolement"]))
        self.assertIsNone(cfg.reglages_admin_refus)
        # HOME seul (tout ce que Coffre.app passe) désigne le fichier : `<HOME>/Library/Application Support/Coffre/admin.json`
        etat = os.path.join(self.dossier, "Library", "Application Support", "Coffre")
        os.makedirs(etat)
        os.rename(self.chemin, os.path.join(etat, config.NOM_REGLAGES_ADMIN))
        self.assertEqual(config.charger({"HOME": self.dossier}).admin_publier, COMPLET["admin_publier"])

    def test_un_sous_ensemble_de_cles_est_valide(self):
        self.poser({"format": 1, "admin_demandes": "/usr/bin/ssh h demandes"})
        cfg = self.charger()
        self.assertEqual((cfg.admin_demandes, cfg.admin_publier), ("/usr/bin/ssh h demandes", None))


class Priorite(Fichier):
    def test_l_environnement_garde_la_priorite(self):
        self.poser()
        cfg = self.charger(COFFRE_ADMIN_PUBLIER="/bin/echo env")
        self.assertEqual(cfg.admin_publier, "/bin/echo env")
        self.assertEqual(cfg.admin_demandes, COMPLET["admin_demandes"], "les clés sans variable viennent du fichier")

    def test_une_variable_vide_ferme_la_cle(self):
        self.poser()
        cfg = self.charger(COFFRE_ADMIN_PUBLIER="")
        self.assertIsNone(cfg.admin_publier, "le serveur MCP pose les variables VIDES : jamais l'administration du fichier")
        self.assertEqual(cfg.admin_demandes, COMPLET["admin_demandes"])

    def test_toutes_les_variables_posees_le_fichier_n_est_pas_ouvert(self):
        self.poser(mode=0o644)  # défectueux : s'il était lu, il serait refusé
        self.assertIsNotNone(self.charger().reglages_admin_refus, "contrôle positif : seul, ce fichier est refusé")
        env = {var: "/bin/echo %s" % var for _, var in config.REGLAGES_ADMIN}
        cfg = self.charger(**env)
        self.assertIsNone(cfg.reglages_admin_refus)
        self.assertEqual(cfg.admin_publier, "/bin/echo COFFRE_ADMIN_PUBLIER")

    def test_un_fichier_refuse_ne_prive_pas_les_cles_de_l_environnement(self):
        self.poser(mode=0o644)
        cfg = self.charger(COFFRE_ADMIN_PUBLIER="/bin/echo env")
        self.assertEqual(cfg.admin_publier, "/bin/echo env")
        self.assertIsNone(cfg.admin_demandes)
        self.assertIsNotNone(cfg.reglages_admin_refus)


class Refus(Fichier):
    def test_mode_autre_que_600(self):
        for mode in (0o644, 0o640, 0o604, 0o660, 0o700, 0o400, 0o666):
            with self.subTest(mode=oct(mode)):
                self.controle_positif()
                self.poser(mode=mode)
                self.refuse("600 exigé")

    def test_lien_symbolique(self):
        self.controle_positif()
        os.rename(self.chemin, self.chemin + ".reel")
        os.symlink(self.chemin + ".reel", self.chemin)
        self.refuse("lien symbolique refusé")

    def test_pas_un_fichier_ordinaire(self):
        self.controle_positif()
        os.unlink(self.chemin)
        os.mkfifo(self.chemin, 0o600)
        self.refuse("fichier ordinaire attendu")

    def test_dossier(self):
        self.controle_positif()
        os.unlink(self.chemin)
        os.mkdir(self.chemin, 0o700)
        self.refuse("fichier ordinaire attendu")

    def test_autre_proprietaire(self):
        self.controle_positif()
        with mock.patch("os.geteuid", return_value=os.geteuid() + 1):
            self.refuse("appartenir à l'utilisateur")

    def test_cle_inconnue_jamais_executee_ni_ignoree(self):
        self.controle_positif()
        self.poser(dict(COMPLET, commande_surprise=SENTINELLE))
        self.refuse("clés connues seulement")
        self.assertIsNone(self.charger().admin_publier, "une clé inconnue invalide TOUT le fichier : aucune autre commande n'est reprise")

    def test_cle_en_double(self):
        self.controle_positif()
        self.poser(brut=b'{"format":1,"admin_publier":"/bin/true","admin_publier":"/bin/false"}')
        self.refuse("clé en double")

    def test_format(self):
        self.controle_positif()
        for contenu in ({"admin_publier": "/bin/true"}, dict(COMPLET, format=2), dict(COMPLET, format=True),
                        dict(COMPLET, format=1.0), dict(COMPLET, format="1")):
            with self.subTest(contenu=contenu):
                self.poser(contenu)
                self.refuse("{\"format\":1")
        for brut in (b"[]", b'"x"', b"null"):
            with self.subTest(brut=brut):
                self.poser(brut=brut)
                self.refuse("{\"format\":1")

    def test_json_illisible(self):
        self.controle_positif()
        self.poser(brut=b'{"format":1,')
        self.refuse("JSON illisible")
        self.poser(brut=b"\xff\xfe")
        self.refuse("JSON illisible")

    def test_valeurs_mal_formees(self):
        self.controle_positif()
        mauvaises = ({"admin_publier": 12}, {"admin_publier": ["/bin/true"]}, {"admin_publier": ""}, {"admin_publier": "   "},
                     {"admin_publier": "/bin/true\n/bin/false"}, {"admin_publier": "/bin/true\x00"},
                     {"admin_publier": "x" * (config.REGLAGE_ADMIN_LONGUEUR_MAX + 1)}, {"admin_publier": None})
        for contenu in mauvaises:
            with self.subTest(contenu=repr(contenu)[:40]):
                self.poser(dict(COMPLET, **contenu))
                self.refuse("une ligne de texte")

    def test_commande_non_decoupable(self):
        self.controle_positif()
        self.poser(dict(COMPLET, admin_publier="/usr/bin/ssh 'guillemet ouvert " + SENTINELLE))
        self.refuse("pas découpable")

    def test_fichier_trop_gros(self):
        self.controle_positif()
        self.poser(brut=b'{"format":1,"admin_publier":"' + b"a" * config.REGLAGES_ADMIN_TAILLE_MAX + b'"}')
        self.refuse("plus de %d octets" % config.REGLAGES_ADMIN_TAILLE_MAX)


    def test_json_tres_imbrique_est_un_refus_pas_une_erreur_interne(self):
        """N3 — un `admin.json` de moins de 8 Kio mais imbriqué sur des milliers de niveaux levait `RecursionError` (ni
        `ValueError` ni `ErreurCoffre`), qui remontait de `charger` jusque dans les lectures ordinaires : un fichier
        d'administration abîmé cassait `coffre <service> <champ>`. C'est un fichier REFUSÉ, comme les autres."""
        self.controle_positif()
        profondeur = config.REGLAGES_ADMIN_TAILLE_MAX // 2 - 32
        for nom, brut in (("tableaux", b"[" * profondeur + b"]" * profondeur),
                          ("objets", b'{"a":' * ((config.REGLAGES_ADMIN_TAILLE_MAX - 64) // 6) + b"1"
                           + b"}" * ((config.REGLAGES_ADMIN_TAILLE_MAX - 64) // 6)),
                          ("sous la clé format", b'{"format":1,"x":' + b"[" * profondeur + b"]" * profondeur + b"}")):
            with self.subTest(forme=nom):
                self.assertLess(len(brut), config.REGLAGES_ADMIN_TAILLE_MAX)
                self.poser(brut=brut)
                self.refuse("JSON illisible")


class DeBoutEnBout(BancCoffre):
    """La CLI que lance Coffre.app : aucune variable d'ADMINISTRATION (`COFFRE_ADMIN_*`, `COFFRE_ENROLEMENT`). Le banc garde
    celles qui l'empêchent de toucher le réel (ssh, hôte, âge…) : ce n'est pas ce que R4 règle."""

    SANS_ADMIN = {"COFFRE_ADMIN_PUBLIER": None, "COFFRE_ADMIN_DEMANDES": None, "COFFRE_ADMIN_SYNCHRONISEUR": None,
                  "COFFRE_ENROLEMENT": None}

    def poser(self, m, **reglages):
        chemin = os.path.join(m.etat, config.NOM_REGLAGES_ADMIN)
        with open(chemin, "w") as f:
            json.dump(dict({"format": 1}, **reglages), f)
        os.chmod(chemin, 0o600)
        return chemin

    def test_la_file_des_demandes_est_lue_par_le_fichier(self):
        j = jeu_du_monde(self.m)
        adopter(self.m, j)
        guichet = os.path.join(self.m.racine, "guichet")
        commande = env_guichet(guichet)["COFFRE_ADMIN_DEMANDES"]
        deposer(guichet, demande_signee("agent-neuf"))
        r = self.m.coffre("demandes", "--json", COFFRE_INTERVALLE_FETCH="0.001", **self.SANS_ADMIN)
        self.assertCode(r, USAGE, "sans variable ni fichier : non configuré")
        self.assertIn("COFFRE_ADMIN_DEMANDES non configuré", r.erreur)
        self.poser(self.m, admin_demandes=commande)
        r = self.m.coffre("demandes", "--json", COFFRE_INTERVALLE_FETCH="0.001", **self.SANS_ADMIN)
        self.assertCode(r, 0, "avec le fichier posé, la file se lit")
        [d] = json.loads(r.sortie)["demandes"]
        self.assertEqual((d["nom"], d["valide"]), ("agent-neuf", True))

    def test_un_fichier_refuse_est_dit_et_ne_donne_rien(self):
        j = jeu_du_monde(self.m)
        adopter(self.m, j)
        guichet = os.path.join(self.m.racine, "guichet")
        commande = env_guichet(guichet)["COFFRE_ADMIN_DEMANDES"]
        deposer(guichet, demande_signee("agent-neuf"))
        chemin = self.poser(self.m, admin_demandes=commande)
        os.chmod(chemin, 0o644)
        r = self.m.coffre("demandes", "--json", COFFRE_INTERVALLE_FETCH="0.001", **self.SANS_ADMIN)
        self.assertCode(r, USAGE)
        self.assertIn("600 exigé", r.erreur, "la raison du refus est dite, pas seulement « non configuré »")
        self.assertEqual(r.sortie, b"")
        # lire un secret ne dépend pas du fichier d'administration : la commande ordinaire passe malgré lui
        r = self.m.coffre("services", **self.SANS_ADMIN)
        self.assertCode(r, 0, "un fichier d'administration défectueux ne bloque pas la lecture")

    def test_la_publication_des_cles_passe_par_le_fichier(self):
        m = monde_vierge()
        try:
            r = m.coffre("cles", "initialiser", "--enclave", m.public(m.enclave), "--papier", m.public(m.papier),
                         "--publier", COFFRE_ADMIN_PUBLIER="/usr/bin/false")
            self.assertCode(r, 5, "publication en échec : les fichiers sont prêts")
            commande = m.env()["COFFRE_ADMIN_PUBLIER"]
            r = m.coffre("cles", "publier", **self.SANS_ADMIN)
            self.assertCode(r, USAGE, "sans variable ni fichier : non configuré")
            self.assertIn("COFFRE_ADMIN_PUBLIER non configuré", r.erreur)
            self.poser(m, admin_publier=commande)
            r = m.coffre("cles", "publier", **self.SANS_ADMIN)
            self.assertCode(r, 0, "avec le fichier posé, la cérémonie publie")
            self.assertTrue(m.blob_serveur("cles/perso.age"), "les clés sont à la tête du service")
            self.assertEqual(stat.S_IMODE(os.stat(os.path.join(m.etat, config.NOM_REGLAGES_ADMIN)).st_mode), 0o600)
        finally:
            m.fermer()


if __name__ == "__main__":
    unittest.main()
