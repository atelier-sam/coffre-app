"""R18 : le socket de multiplexage ssh (`ControlPath`) est propre à l'hôte ET à l'identité ssh.

Un socket `ControlMaster` est une session DÉJÀ authentifiée : qui s'y branche écrit sous l'identité de celui qui l'a
ouverte. Par hôte seul, deux clés locales (deux appareils sur un même compte, ou une clé remplacée pendant les 60 s de
`ControlPersist`) partageaient la connexion de la première venue.
"""
import os

from tests.outillage import BancCoffre  # noqa: I001 — EN PREMIER : pose le chemin de lib/identite

from coffre_cli import transport
from coffre_cli.codes import USAGE, ErreurCoffre

CLE_A = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIA" + "A" * 43 + " appareil-a"
CLE_B = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIB" + "B" * 43 + " appareil-b"


def chemin_de_controle(ctx) -> str:
    options = transport.options_ssh(ctx.config)
    [chemin] = [o[len("ControlPath="):] for o in options if o.startswith("ControlPath=")]
    return chemin


class ControlPathParIdentite(BancCoffre):
    def cle(self, nom, publique=None):
        """Un fichier de clé privée (contenu sans importance ici) et, si `publique`, son `.pub`."""
        dossier = os.path.join(self.m.racine, "cles-" + nom)
        os.makedirs(dossier, exist_ok=True)
        chemin = os.path.join(dossier, "coffre-agent")
        with open(chemin, "w") as f:
            f.write("pas une vraie clé privée\n")
        if publique:
            with open(chemin + ".pub", "w") as f:
                f.write(publique + "\n")
        return chemin

    def ctx(self, cle, hote=None):
        env = {"COFFRE_SSH_CLE": cle, "COFFRE_SSH_CONTROLE": "/tmp/cb-controle"}  # court : la racine d'un monde dépasserait
        if hote:
            env["COFFRE_HOTE"] = hote
        return self.m.contexte(**env)

    def test_deux_identites_sur_le_meme_hote_ne_partagent_pas_de_socket(self):
        a, b = self.ctx(self.cle("a", CLE_A)), self.ctx(self.cle("b", CLE_B))
        self.assertEqual(a.config.hote, b.config.hote, "même hôte : seule l'identité diffère")
        self.assertNotEqual(chemin_de_controle(a), chemin_de_controle(b))

    def test_une_meme_identite_garde_le_meme_socket_et_il_ne_depend_pas_du_chemin_de_la_cle(self):
        """Contrôle positif : le multiplexage continue pour UNE identité (c'est tout son intérêt), même si le fichier de
        clé change de dossier — c'est la clé PUBLIQUE qui nomme le socket."""
        a1 = self.ctx(self.cle("a1", CLE_A))
        a2 = self.ctx(self.cle("a2", CLE_A))
        self.assertEqual(chemin_de_controle(a1), chemin_de_controle(a1))
        self.assertEqual(chemin_de_controle(a1), chemin_de_controle(a2))

    def test_le_commentaire_de_la_cle_publique_ne_change_pas_le_socket(self):
        a = self.ctx(self.cle("a", CLE_A))
        b = self.ctx(self.cle("a-bis", CLE_A.rsplit(" ", 1)[0] + " autre-commentaire"))
        self.assertEqual(chemin_de_controle(a), chemin_de_controle(b), "type et blob seuls désignent la clé")

    def test_hotes_differents_meme_cle_sockets_differents(self):
        cle = self.cle("a", CLE_A)
        self.assertNotEqual(chemin_de_controle(self.ctx(cle, "coffre@hote-un")), chemin_de_controle(self.ctx(cle, "coffre@hote-deux")))

    def test_sans_cle_publique_deux_chemins_de_cle_ne_partagent_pas_de_socket(self):
        a, b = self.ctx(self.cle("sans-pub-a")), self.ctx(self.cle("sans-pub-b"))
        self.assertNotEqual(chemin_de_controle(a), chemin_de_controle(b))
        self.assertEqual(chemin_de_controle(a), chemin_de_controle(self.ctx(self.cle("sans-pub-a"))),
                         "et le nom reste stable pour une même clé")

    def test_le_chemin_reste_sous_la_limite_des_sockets_unix(self):
        """Un socket unix tient dans 104 octets (macOS) ; ssh ajoute ~17 octets de suffixe temporaire à `ControlPath`."""
        chemin = chemin_de_controle(self.ctx(self.cle("a", CLE_A)))
        self.assertLessEqual(len(os.path.basename(chemin)), 40, "nom court : le dossier de l'utilisateur garde sa marge")

    def test_le_nom_du_socket_n_est_pas_plus_long_qu_avant_l_identite(self):
        """N6 — R18 avait porté le nom de 21 à 31 octets (hôte 10 hex + clé 10 hex) : un `COFFRE_SSH_CONTROLE` qui tenait
        avant ne tenait plus. UNE empreinte combinée hôte+clé : l'hôte ET l'identité y sont toujours, en 21 octets au plus."""
        a = self.ctx(self.cle("a", CLE_A))
        self.assertLessEqual(len(os.path.basename(chemin_de_controle(a))), 21)
        # hôte et clé nomment toujours ensemble : changer l'un OU l'autre change le socket (contrôle de la combinaison)
        autre_hote = self.ctx(self.cle("a", CLE_A), "coffre@autre-hote")
        autre_cle = self.ctx(self.cle("b", CLE_B))
        self.assertEqual(len({chemin_de_controle(x) for x in (a, autre_hote, autre_cle)}), 3)

    def test_un_dossier_de_controle_trop_long_est_refuse_avant_ssh(self):
        """N6 — la limite d'un socket unix (104 octets, NUL compris sur macOS) s'applique au chemin COMPLET, suffixe
        temporaire de ssh (17 octets) compris. Un dossier qui la dépasse est refusé (2) AVANT de lancer ssh, avec la longueur
        permise, au lieu de laisser ssh échouer ou se passer de multiplexage sans le dire. La borne exacte passe."""
        nom = os.path.basename(chemin_de_controle(self.ctx(self.cle("a", CLE_A))))
        limite = transport.LIMITE_SOCKET_UNIX - 1 - transport.SUFFIXE_TEMPORAIRE_SSH  # octets du chemin complet
        for dossier_len, ok in ((limite - len(nom) - 1, True), (limite - len(nom), False)):
            with self.subTest(dossier=dossier_len):
                dossier = "/" + "d" * (dossier_len - 1)
                env = {"COFFRE_SSH_CLE": self.cle("a", CLE_A), "COFFRE_SSH_CONTROLE": dossier}
                ctx = self.m.contexte(**env)
                if ok:
                    self.assertEqual(len(chemin_de_controle(ctx)) , limite)
                else:
                    with self.assertRaises(ErreurCoffre) as e:
                        transport.options_ssh(ctx.config)
                    self.assertEqual(e.exception.code, USAGE)
                    self.assertIn("COFFRE_SSH_CONTROLE", e.exception.message)
                    self.assertIn(str(limite - len(nom) - 1), e.exception.message, "la longueur de dossier permise est dite")


if __name__ == "__main__":
    import unittest

    unittest.main()
