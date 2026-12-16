"""Les codes 2FA : les vecteurs de la RFC 6238, puis le parcours d'un agent (activer, se connecter) sans voir la graine."""
import json
import unittest

from coffre_cli import double_facteur as df
from coffre_cli.codes import ErreurCoffre
from tests.outillage import BancCoffre

CLE = "JBSW Y3DP ehpk 3pxp"


class Calcul(unittest.TestCase):
    def test_vecteurs_rfc_6238(self):
        base = b"12345678901234567890"
        cles = {"SHA1": base, "SHA256": (base * 2)[:32], "SHA512": (base * 4)[:64]}
        for t, attendus in {59: ("94287082", "46119246", "90693936"),
                            1111111109: ("07081804", "68084774", "25091201"),
                            20000000000: ("65353130", "77737706", "47863826")}.items():
            for (algo, cle), attendu in zip(cles.items(), attendus):
                self.assertEqual(df.Graine(cle, algo, 8).code(t), attendu, "%s à %d" % (algo, t))

    def test_aller_retour_et_refus(self):
        g = df.analyser("otpauth://totp/GitHub:atelier?secret=JBSWY3DPEHPK3PXP&issuer=GitHub&digits=6")
        self.assertEqual((g.emetteur, g.compte), ("GitHub", "atelier"))
        self.assertEqual(df.analyser(g.adresse()), g)
        self.assertEqual(df.analyser(CLE).secret, g.secret)
        for faux in ("123456", "", "pas une clé !", "otpauth://hotp/x?secret=JBSWY3DPEHPK3PXP&counter=1",
                     "otpauth-migration://offline?data=abc", "otpauth://totp/x?secret=JBSWY3DPEHPK3PXP&digits=4"):
            with self.assertRaises(ErreurCoffre) as e:
                df.analyser(faux)
            if faux:
                self.assertNotIn(faux, str(e.exception))

    def test_est_graine(self):
        self.assertTrue(df.est_graine(CLE, "totp_secret") and df.est_graine("otpauth://totp/x?secret=A", "autre"))
        self.assertFalse(df.est_graine(CLE, "otp_code_secret") or df.est_graine("pas une graine", "totp"))

    def test_mot_de_passe(self):
        m = df.mot_de_passe(12)
        self.assertEqual(len(m), 12)
        self.assertTrue(m[0].isalpha() and any(c in df.SIGNES for c in m))


class Parcours(BancCoffre):
    SIGNE = ("--auteur", "banc", "--motif", "activation de la 2FA du compte de banc")

    def test_un_agent_active_puis_se_connecte_sans_voir_la_graine(self):
        r = self.m.coffre("2fa", "add", "github", "--from-stdin", *self.SIGNE, entree=CLE.encode())
        self.assertCode(r, 0)
        self.assertRegex(r.sortie, rb"\A[0-9]{6}\n\Z")
        self.assertCode(self.m.coffre("2fa", "add", "github", "--from-stdin", *self.SIGNE, entree=b"KRSXG5CTMVRXEZLU"), 1)

        self.assertEqual(self.m.coffre("2fa").sortie, b"github totp\n")
        r = self.m.coffre("2fa", "github", "--json")
        self.assertCode(r, 0)
        d = json.loads(r.sortie)
        self.assertRegex(d["code"], r"\A[0-9]{6}\Z")
        self.assertGreaterEqual(d["reste_s"], df.RESTE_MIN)
        r = self.m.coffre("2fa", "--tous")  # ce que lit la page « Codes 2FA » de l'app
        self.assertCode(r, 0)
        un, = json.loads(r.sortie)
        self.assertEqual(set(un), {"id", "compte", "code", "suivant", "reste_s", "periode_s"})
        self.assertNotIn(b"otpauth", r.sortie)
        refus = self.m.coffre("github", "totp")
        self.assertCode(refus, 2)
        self.assertEqual(refus.sortie, b"")
        self.assertNotIn("JBSWY3DP", refus.erreur)
        self.assertEqual(json.loads(self.m.coffre("lectures").sortie)[0]["geste"], "code")

    def test_une_valeur_deja_rangee_ne_se_double_pas(self):
        v, signe = b"jeton-de-banc-0123456789abcdef", ("--auteur", "banc", "--motif", "essai des doublons")
        self.assertCode(self.m.coffre("add", "fournisseur", "api_token", "--from-stdin", *signe, entree=v), 0)
        r = self.m.coffre("reconnaitre", "--from-stdin", entree=v + b"\n")
        self.assertEqual(json.loads(r.sortie), [{"service": "fournisseur", "champ": "api_token"}])
        self.assertEqual(json.loads(self.m.coffre("reconnaitre", "--from-stdin", entree=b"jamais-vue-0123456789").sortie), [])
        r = self.m.coffre("add", "autre", "token", "--from-stdin", *signe, entree=v)
        self.assertCode(r, 2)
        self.assertIn("fournisseur.api_token", r.erreur)
        self.assertNotIn(v.decode(), r.erreur)
        self.assertCode(self.m.coffre("add", "autre", "token", "--from-stdin", "--force", *signe, entree=v), 0)
        # Une adresse se répète d'un service à l'autre sans être un doublon.
        for s in ("un", "deux"):
            self.assertCode(self.m.coffre("add", s, "email", "--from-stdin", *signe, entree=b"atelier-de-banc@exemple.test"), 0)

    def test_generer_n_affiche_rien(self):
        r = self.m.coffre("generer", "github", "mot_de_passe", *self.SIGNE)
        self.assertCode(r, 0)
        self.assertEqual(r.sortie, b"")
        valeur = self.m.coffre("github", "mot_de_passe").sortie.rstrip(b"\n")
        self.assertEqual(len(valeur), df.LONGUEUR_DEFAUT)
        self.assertNotIn(valeur.decode(), r.erreur)
        self.assertCode(self.m.coffre("generer", "github", "mot_de_passe", *self.SIGNE), 1)


if __name__ == "__main__":
    unittest.main()
