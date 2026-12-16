"""`coffre executer` : le programme a ses clés, la sortie ne les porte pas."""
import unittest

from coffre_cli.executer import MASQUE, Masque, analyser
from coffre_cli.codes import ErreurCoffre
from tests.outillage import BancCoffre


class Flux(unittest.TestCase):
    def test_masque_quel_que_soit_le_decoupage(self):
        texte, v = b"cle=SECRET-123 puis SECRET-123-LONG, SECRE fin SECRET", [b"SECRET-123", b"SECRET-123-LONG"]
        attendu = b"cle=" + MASQUE + b" puis " + MASQUE + b", SECRE fin SECRET"
        for pas in range(1, len(texte) + 1):
            m = Masque(v)
            rendu = b"".join(m.passer(texte[i:i + pas]) for i in range(0, len(texte), pas)) + m.passer(b"", fin=True)
            self.assertEqual(rendu, attendu, "découpé tous les %d octets" % pas)

    def test_une_sortie_ordinaire_n_attend_pas(self):
        self.assertEqual(Masque([b"SECRET-123"]).passer(b"invite : "), b"invite : ")

    def test_usages_refuses(self):
        for a in ([], ["A=b/c"], ["--", "env"], ["A=b/c", "--"], ["PATH=b/c", "--", "env"], ["A=bc", "--", "env"],
                  ["A=b/c", "A=b/d", "--", "env"]):
            with self.assertRaises(ErreurCoffre):
                analyser(list(a))


class Bout(BancCoffre):
    def test_le_programme_recoit_et_la_sortie_est_masquee(self):
        self.m.poser_secrets({("github", "jeton"): "jeton-tres-secret\n", ("github", "pin"): "1234"})
        r = self.m.coffre("executer", "J=github/jeton", "--", "sh", "-c",
                          'printf "%s %s\\n" "${#J}" "$J"; echo "$J" >&2; exit 3')
        self.assertCode(r, 3)
        self.assertEqual(r.sortie, b"17 " + MASQUE + b"\n")
        self.assertNotIn("jeton-tres-secret", r.erreur)
        r = self.m.coffre("executer", "--stdin", "github/pin", "--", "cat")
        self.assertEqual(r.sortie, b"1234\n")
        r = self.m.coffre("executer", "J=github/jeton", "K=github/absent", "--", "sh", "-c", "echo lance")
        self.assertCode(r, 1)
        self.assertEqual(r.sortie, b"")


if __name__ == "__main__":
    unittest.main()
