"""Ancre d'autorités et code de comparaison (docs/FORMAT.md § 11.6) : les formules, figées.

Quatre preuves, parce qu'une empreinte que personne ne recalcule ailleurs ne protège de rien :
1. VECTEURS FIGÉS (autorités, ancre, code) : une ancre déjà montrée à l'utilisateur ne doit jamais changer parce
   qu'on a retouché le code. Coffre.app (Swift) les rejouera à l'identique ;
2. RECALCUL INDÉPENDANT : hashlib + `base64.b32encode` (RFC 4648) traduit vers l'alphabet de Crockford,
   sans rien emprunter à `coffre_cli.ancre` ;
3. SENSIBILITÉ : chaque octet des autorités, et chacun des quatre champs du code, change le résultat
   (c'est la revue C2 : « un écart d'autorités fait un écart de code ») ;
4. FORMES FERMÉES : tout décalage de frontière entre `ssh`, `age` et `nonce` est refusé, sans quoi deux
   demandes différentes pourraient porter le même code.

Aucune clé de ces bancs n'est réelle : les chaînes sont fixées pour l'épreuve.
"""
import base64
import hashlib
import unittest
from unittest import mock

from coffre_cli import ancre as A
from coffre_cli.codes import USAGE, ErreurCoffre

# --- entrées figées (aucun secret : une clé publique ed25519 tirée d'un condensat, un destinataire age de
# forme valide, un nonce de 16 octets) ---------------------------------------------------------------
SSH = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIBALGnJe+9U9b5ZAYPwy5IynihfPG7Uo2ARMR0hUzrra"
AGE = "age1jr0x4fwhm2aqxzezz99em2rwm6ql6d8jpfnanf9vtksssqdj967wym6flj"
NONCE = "fbaacd6dd186cccd95a15d068315ffbb"
AUTORITES = (
    '{"format":1,"autorites":[{"nom":"mac-se","cle":"ecdsa-sha2-nistp256 '
    'AAAAE2VjZHNhLXNoYTItbmlzdHAyNTYAAAAIbmlzdHAyNTYAAABBBBANCRE","portee":"*"},'
    '{"nom":"secours","cle":"' + SSH + '","portee":["remplacer-autorite","reprise"]}]}\n'
).encode("utf-8")

# Valeurs FIGÉES, recalculées à part (hashlib + b32encode RFC) avant d'être écrites ici.
ANCRE_FIGEE = "9VXQSVD2MEQR390STB4H"
CODE_FIGE = "64W18G18"

RFC4648 = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"
CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_VERS_CROCKFORD = str.maketrans(RFC4648, CROCKFORD)


def base32_independant(octets, caracteres):
    """Le même résultat par un autre chemin : base32 RFC 4648 (stdlib) traduit lettre à lettre."""
    return base64.b32encode(octets).decode("ascii").translate(_VERS_CROCKFORD)[:caracteres]


def ancre_independante(autorites):
    return base32_independant(hashlib.sha256(b"coffre/v1/ancre" + autorites).digest(), 20)


def code_independant(ssh, age, nonce, autorites):
    entree = b"coffre/v1/code" + ssh.encode() + age.encode() + nonce.encode() + hashlib.sha256(autorites).digest()
    return base32_independant(hashlib.sha256(entree).digest(), 8)


def altere(octets, i):
    """`octets` dont l'octet `i` change de valeur (jamais la même)."""
    b = bytearray(octets)
    b[i] ^= 0x01
    return bytes(b)


class Base32(unittest.TestCase):
    def test_vecteurs_connus_de_crockford(self):
        # « foobar » (RFC 4648 § 10, MZXW6YTBOI) : Crockford CSQPYRK1E. 48 bits ne font que 9 caractères
        # pleins ; le dixième demanderait des bits qui n'existent pas et est refusé (voir plus bas).
        self.assertEqual(A.base32(b"foobar", 9), "CSQPYRK1E")
        self.assertEqual(A.base32(b"f", 1), "C")
        self.assertEqual(A.base32(b"fo", 3), "CSQ")
        self.assertEqual(A.base32(b"\x00" * 5, 8), "00000000")
        self.assertEqual(A.base32(b"\xff" * 5, 8), "ZZZZZZZZ")

    def test_alphabet_est_celui_de_crockford(self):
        self.assertEqual(A.ALPHABET, CROCKFORD)
        self.assertEqual(len(set(A.ALPHABET)), 32)
        for lettre in "ILOU":
            self.assertNotIn(lettre, A.ALPHABET)

    def test_meme_resultat_que_le_base32_de_la_stdlib(self):
        for i in range(60):
            condensat = hashlib.sha256(b"base32-%d" % i).digest()
            for n in (1, 8, 20, 51):
                self.assertEqual(A.base32(condensat, n), base32_independant(condensat, n), (i, n))

    def test_troncature_par_le_debut_bits_de_poids_fort_d_abord(self):
        condensat = hashlib.sha256(b"troncature").digest()
        longue = A.base32(condensat, 30)
        for n in (1, 5, 8, 20):
            self.assertEqual(A.base32(condensat, n), longue[:n])

    def test_longueur_hors_des_bits_disponibles_est_refusee(self):
        for octets, n in ((b"abc", 0), (b"abc", -1), (b"abc", 5), (b"", 1), (b"foobar", 10)):
            with self.assertRaises(ValueError):
                A.base32(octets, n)
        self.assertEqual(len(A.base32(b"abc", 4)), 4)  # 24 bits : 4 caractères de 5 bits tiennent
        with self.assertRaises(ValueError):
            A.base32("pas des octets", 3)


class Ancre(unittest.TestCase):
    def test_vecteur_fige(self):
        self.assertEqual(A.ancre(AUTORITES), ANCRE_FIGEE)

    def test_recalcul_independant(self):
        self.assertEqual(A.ancre(AUTORITES), ancre_independante(AUTORITES))
        for i in range(20):
            autres = b"autorites-%d" % i
            self.assertEqual(A.ancre(autres), ancre_independante(autres))

    def test_forme(self):
        valeur = A.ancre(AUTORITES)
        self.assertEqual(len(valeur), A.LONGUEUR_ANCRE)
        self.assertEqual(A.LONGUEUR_ANCRE, 20)  # 100 bits : la confiance tient là
        self.assertTrue(set(valeur) <= set(A.ALPHABET))

    def test_chaque_octet_des_autorites_change_l_ancre(self):
        vues = {A.ancre(AUTORITES)}
        for i in range(len(AUTORITES)):
            vues.add(A.ancre(altere(AUTORITES, i)))
        self.assertEqual(len(vues), len(AUTORITES) + 1, "deux autorités différentes ont la même ancre")

    def test_l_ajout_ou_le_retrait_d_un_octet_change_l_ancre(self):
        base = A.ancre(AUTORITES)
        self.assertNotEqual(A.ancre(AUTORITES + b" "), base)
        self.assertNotEqual(A.ancre(AUTORITES[:-1]), base)  # le saut de ligne final compte
        self.assertNotEqual(A.ancre(AUTORITES.rstrip(b"\n")), base)

    def test_le_separateur_de_domaine_compte(self):
        sans_domaine = base32_independant(hashlib.sha256(AUTORITES).digest(), 20)
        self.assertNotEqual(A.ancre(AUTORITES), sans_domaine)
        autre_domaine = base32_independant(hashlib.sha256(b"coffre/v1/code" + AUTORITES).digest(), 20)
        self.assertNotEqual(A.ancre(AUTORITES), autre_domaine)
        self.assertEqual(A.DOMAINE_ANCRE, b"coffre/v1/ancre")

    def test_octets_ou_tableau_d_octets_seulement(self):
        self.assertEqual(A.ancre(bytearray(AUTORITES)), ANCRE_FIGEE)
        for mauvais in (b"", bytearray(), "du texte", None, 12, [1, 2]):
            with self.assertRaises(ErreurCoffre) as c:
                A.ancre(mauvais)
            self.assertEqual(c.exception.code, USAGE, repr(mauvais))


class Code(unittest.TestCase):
    def test_vecteur_fige(self):
        self.assertEqual(A.code(SSH, AGE, NONCE, AUTORITES), CODE_FIGE)

    def test_recalcul_independant(self):
        self.assertEqual(A.code(SSH, AGE, NONCE, AUTORITES), code_independant(SSH, AGE, NONCE, AUTORITES))
        for i in range(10):
            nonce = hashlib.sha256(b"nonce-%d" % i).hexdigest()[:32]
            autres = b"autorites-recues-%d" % i
            self.assertEqual(A.code(SSH, AGE, nonce, autres), code_independant(SSH, AGE, nonce, autres))

    def test_forme(self):
        valeur = A.code(SSH, AGE, NONCE, AUTORITES)
        self.assertEqual(len(valeur), A.LONGUEUR_CODE)
        self.assertEqual(A.LONGUEUR_CODE, 8)  # 40 bits : une aide, jamais la confiance
        self.assertTrue(set(valeur) <= set(A.ALPHABET))

    def test_chacun_des_quatre_champs_change_le_code(self):
        base = A.code(SSH, AGE, NONCE, AUTORITES)
        ssh2 = SSH[:-3] + ("AAA" if not SSH.endswith("AAA") else "BBB")
        age2 = AGE[:-1] + ("a" if AGE[-1] != "a" else "c")
        nonce2 = NONCE[:-1] + ("0" if NONCE[-1] != "0" else "1")
        self.assertNotEqual(A.code(ssh2, AGE, NONCE, AUTORITES), base)
        self.assertNotEqual(A.code(SSH, age2, NONCE, AUTORITES), base)
        self.assertNotEqual(A.code(SSH, AGE, nonce2, AUTORITES), base)
        self.assertNotEqual(A.code(SSH, AGE, NONCE, altere(AUTORITES, 40)), base)

    def test_un_ecart_d_autorites_fait_un_ecart_de_code_c2(self):
        """L'appareil et Coffre.app comparent leurs codes : si le serveur a servi d'autres autorités à
        l'appareil, les deux codes DIFFÈRENT. Un code qui ne couvrirait pas les autorités reçues ne
        verrait pas l'attaque."""
        coffre_app = A.code(SSH, AGE, NONCE, AUTORITES)
        recues_du_serveur = AUTORITES.replace(b"mac-se", b"intrus")
        self.assertNotEqual(recues_du_serveur, AUTORITES)
        self.assertNotEqual(A.code(SSH, AGE, NONCE, recues_du_serveur), coffre_app)
        for i in range(len(AUTORITES)):
            self.assertNotEqual(A.code(SSH, AGE, NONCE, altere(AUTORITES, i)), coffre_app, i)

    def test_le_code_n_est_pas_l_ancre(self):
        self.assertNotEqual(A.code(SSH, AGE, NONCE, AUTORITES), A.ancre(AUTORITES)[:8])

    def test_octets_ou_tableau_d_octets_pour_les_autorites(self):
        self.assertEqual(A.code(SSH, AGE, NONCE, bytearray(AUTORITES)), CODE_FIGE)
        for mauvais in (b"", bytearray(), "du texte", None):
            with self.assertRaises(ErreurCoffre) as c:
                A.code(SSH, AGE, NONCE, mauvais)
            self.assertEqual(c.exception.code, USAGE, repr(mauvais))


class CodeFormesFermees(unittest.TestCase):
    def refuse(self, ssh=SSH, age=AGE, nonce=NONCE, autorites=AUTORITES):
        with self.assertRaises(ErreurCoffre) as c:
            A.code(ssh, age, nonce, autorites)
        self.assertEqual(c.exception.code, USAGE)

    def test_controle_positif(self):
        self.assertEqual(A.code(SSH, AGE, NONCE, AUTORITES), CODE_FIGE)

    def test_cle_ssh_hors_forme(self):
        for ssh in ("", None, 12, b"ssh-ed25519 AAAA", SSH + "\n", SSH + " commentaire", " " + SSH, SSH.upper(),
                    "ssh-rsa AAAAB3NzaC1yc2E", "ssh-ed25519", "ssh-ed25519 ", "ssh-ed25519  AAAA",
                    SSH.replace(" ", "\t"), SSH + "\x00"):
            with self.subTest(ssh=ssh):
                self.refuse(ssh=ssh)

    def test_age_hors_forme(self):
        for age in ("", None, AGE + "\n", AGE[:-1], AGE + "q", AGE.upper(), "AGE1" + AGE[4:], "age2" + AGE[4:],
                    AGE[:10] + "b" + AGE[11:], AGE[:10] + "i" + AGE[11:], AGE[:10] + "o" + AGE[11:],
                    AGE[:10] + "1" + AGE[11:], " " + AGE, AGE + " ", AGE.encode()):
            with self.subTest(age=age):
                self.refuse(age=age)

    def test_nonce_hors_forme(self):
        for nonce in ("", None, NONCE + "\n", NONCE[:-1], NONCE + "0", NONCE.upper(), NONCE[:-1] + "g",
                      NONCE[:-1] + " ", " " + NONCE, NONCE.encode(), "0x" + NONCE[2:]):
            with self.subTest(nonce=nonce):
                self.refuse(nonce=nonce)

    def test_aucun_decalage_de_frontiere_n_est_accepte(self):
        """Sans formes fermées, `ssh+age[:k]` et `age[k:]` donneraient LA MÊME concaténation : deux demandes
        différentes, un seul code. Les regex de forme sont ce qui l'interdit, pour chaque k."""
        for k in range(1, len(AGE)):
            self.assertEqual((SSH + AGE[:k]) + AGE[k:] + NONCE, SSH + AGE + NONCE)  # l'ambiguïté EXISTE
            self.refuse(ssh=SSH + AGE[:k], age=AGE[k:])
        for k in range(1, len(NONCE)):
            self.refuse(age=AGE + NONCE[:k], nonce=NONCE[k:])
            self.refuse(age=AGE[:-k], nonce=AGE[-k:] + NONCE)
        for k in range(1, 30):
            self.refuse(ssh=SSH[:-k], age=SSH[-k:] + AGE)

    def test_aucun_calcul_avant_le_refus(self):
        with mock.patch.object(A.hashlib, "sha256", side_effect=AssertionError("condensat avant validation")):
            for ssh, age, nonce in ((SSH + "\n", AGE, NONCE), (SSH, AGE[:-1], NONCE), (SSH, AGE, NONCE + "0")):
                with self.assertRaises(ErreurCoffre):
                    A.code(ssh, age, nonce, AUTORITES)


class Saisie(unittest.TestCase):
    def test_normaliser(self):
        self.assertEqual(A.normaliser("9vxq-svd2 meqr\t390s\nTB4H"), "9VXQSVD2MEQR390STB4H")
        self.assertEqual(A.normaliser("oO iI lL"), "00" + "11" + "11")
        self.assertEqual(A.normaliser(""), "")
        self.assertEqual(A.normaliser(None), "")
        self.assertEqual(A.normaliser(12), "")

    def test_egales_tolere_la_recopie(self):
        valeur = A.ancre(AUTORITES)
        self.assertTrue(A.egales(valeur, valeur))
        self.assertTrue(A.egales(A.grouper(valeur), valeur))
        self.assertTrue(A.egales(valeur.lower(), valeur))
        self.assertTrue(A.egales(" " + A.grouper(valeur).replace("-", " ") + " ", valeur))
        self.assertTrue(A.egales("O0OO-1IL1", "0000-1111"))  # O lu 0, I et L lus 1

    def test_egales_refuse_un_ecart(self):
        valeur = A.ancre(AUTORITES)
        for i in range(len(valeur)):
            autre = valeur[:i] + ("0" if valeur[i] != "0" else "1") + valeur[i + 1:]
            self.assertFalse(A.egales(autre, valeur), i)
        self.assertFalse(A.egales(valeur[:-1], valeur))
        self.assertFalse(A.egales(valeur + "0", valeur))
        self.assertFalse(A.egales(valeur[:8], valeur))

    def test_une_chaine_vide_n_egale_rien(self):
        valeur = A.ancre(AUTORITES)
        for a, b in (("", ""), ("", valeur), (valeur, ""), (" - ", " - "), (None, None), (None, valeur),
                     (12, 12), (b"ABCD", b"ABCD")):
            self.assertFalse(A.egales(a, b), (a, b))

    def test_un_caractere_hors_de_l_alphabet_n_egale_rien(self):
        for hors in ("U", "UUUU", "!", "é", "9VXQ-SVD2-MEQR-390S-TB4U"):
            self.assertFalse(A.egales(hors, hors), hors)

    def test_comparaison_a_temps_constant(self):
        with mock.patch.object(A.hmac, "compare_digest", wraps=A.hmac.compare_digest) as comparer:
            self.assertTrue(A.egales("ABCD", "abcd"))
            self.assertFalse(A.egales("ABCD", "ABCE"))
        self.assertEqual(comparer.call_count, 2)

    def test_grouper(self):
        valeur = A.ancre(AUTORITES)
        self.assertEqual(A.grouper(valeur), "9VXQ-SVD2-MEQR-390S-TB4H")
        self.assertEqual(A.grouper(A.code(SSH, AGE, NONCE, AUTORITES)), "64W1-8G18")
        self.assertEqual(A.grouper("ABCDEFG"), "ABCD-EFG")
        self.assertEqual(A.grouper("ABCDEF", 3), "ABC-DEF")
        self.assertEqual(A.grouper(""), "")
        self.assertEqual(A.normaliser(A.grouper(valeur)), valeur)


if __name__ == "__main__":
    unittest.main()
