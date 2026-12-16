"""Ed25519 en Python pur et autorité de secours : les maths, sans monde ni réseau.

Trois preuves INDÉPENDANTES, parce qu'une arithmétique maison ne se croit pas sur parole :
1. les cinq vecteurs de la RFC 8032 § 7.1 (cli/tests/vecteurs/rfc8032.json, recopiés du texte de
   la RFC par extraction, jamais retapés) : clé publique, signature, vérification ;
2. `ssh-keygen -Y verify` (OpenSSH, code d'autrui) accepte une signature faite par ce module sous
   une enveloppe SSHSIG construite à la main ici — et refuse la même signature altérée, sans quoi
   le « accepte » ne prouverait rien ;
3. la dérivation de l'autorité à partir d'une clé papier : HKDF recalculé ici par un second code
   (HMAC direct, un seul bloc), et une valeur FIGÉE (vecteur de non-régression : une autorité
   enregistrée ne doit jamais changer d'identité parce qu'on a retouché la dérivation).

Aucune clé de ces bancs n'est réelle : toutes sont tirées ou fixées pour l'épreuve.
"""
import base64
import hashlib
import hmac
import json
import os
import struct
import subprocess
import tempfile
import unittest

from tests.outillage import generer_cle
from tests.test_ceremonie import _bech32

from coffre_cli import ed25519_secours as ed
from coffre_cli import secours
from coffre_cli.codes import USAGE, ErreurCoffre

SSH_KEYGEN = "/usr/bin/ssh-keygen"
ICI = os.path.dirname(os.path.abspath(__file__))


def vecteurs():
    with open(os.path.join(ICI, "vecteurs", "rfc8032.json"), encoding="utf-8") as f:
        brut = json.load(f)["vecteurs"]
    return [{k: (v if k == "nom" else bytes.fromhex(v)) for k, v in vec.items()} for vec in brut]


def cle_age_depuis(octets: bytes) -> bytearray:
    """Une identité age (`AGE-SECRET-KEY-1…`) pour ces 32 octets, encodée par le Bech32 du banc."""
    return bytearray(_bech32("age-secret-key-", octets).upper().encode("ascii"))


def hkdf_independant(ikm: bytes, info: bytes) -> bytes:
    """RFC 5869 pour UN bloc de sortie (L ≤ 32), écrit sans rien reprendre de coffre_identite."""
    prk = hmac.new(bytes(32), ikm, hashlib.sha256).digest()
    return hmac.new(prk, info + b"\x01", hashlib.sha256).digest()


def _chaine(octets: bytes) -> bytes:
    return struct.pack(">I", len(octets)) + octets


def enveloppe_sshsig(graine: bytes, message: bytes, espace: str) -> bytes:
    """Une signature SSHSIG complète (PROTOCOL.sshsig d'OpenSSH), faite à la main :
    l'enveloppe, les données signées (magie, espace de noms, condensat sha512 du message) et
    l'armure PEM à 70 colonnes."""
    publique = ed.cle_publique(graine)
    cle = _chaine(b"ssh-ed25519") + _chaine(publique)
    a_signer = (b"SSHSIG" + _chaine(espace.encode()) + _chaine(b"") + _chaine(b"sha512")
                + _chaine(hashlib.sha512(message).digest()))
    sig = _chaine(b"ssh-ed25519") + _chaine(ed.signer(graine, a_signer))
    blob = (b"SSHSIG" + struct.pack(">I", 1) + _chaine(cle) + _chaine(espace.encode()) + _chaine(b"")
            + _chaine(b"sha512") + _chaine(sig))
    b64 = base64.b64encode(blob).decode("ascii")
    corps = "\n".join(b64[i:i + 70] for i in range(0, len(b64), 70))
    return ("-----BEGIN SSH SIGNATURE-----\n%s\n-----END SSH SIGNATURE-----\n" % corps).encode("ascii")


def verifier_par_ssh_keygen(ligne_publique: str, signature: bytes, message: bytes, espace: str):
    with tempfile.TemporaryDirectory(prefix="coffre-sshsig-") as d:
        permis, fichier_sig = os.path.join(d, "allowed_signers"), os.path.join(d, "message.sig")
        with open(permis, "w", encoding="ascii") as f:
            f.write("secours %s\n" % ligne_publique)
        with open(fichier_sig, "wb") as f:
            f.write(signature)
        return subprocess.run([SSH_KEYGEN, "-Y", "verify", "-f", permis, "-I", "secours", "-n", espace,
                               "-s", fichier_sig], input=message, capture_output=True, timeout=120)


class Rfc8032(unittest.TestCase):
    def test_vecteurs_cle_publique(self):
        for v in vecteurs():
            self.assertEqual(ed.cle_publique(v["secret"]), v["public"], "%s : clé publique" % v["nom"])

    def test_vecteurs_signature(self):
        for v in vecteurs():
            self.assertEqual(ed.signer(v["secret"], v["message"]), v["signature"], "%s : signature" % v["nom"])

    def test_vecteurs_verification(self):
        for v in vecteurs():
            self.assertTrue(ed.verifier(v["public"], v["message"], v["signature"]), "%s : vérification" % v["nom"])

    def test_les_cinq_vecteurs_sont_la(self):
        # Garde du banc lui-même : un fichier de vecteurs tronqué ferait « tout vert » sur rien.
        self.assertEqual([v["nom"] for v in vecteurs()], ["TEST 1", "TEST 2", "TEST 3", "TEST 1024", "TEST SHA(abc)"])
        self.assertEqual([len(v["message"]) for v in vecteurs()], [0, 1, 2, 1023, 64])

    def test_verification_refuse_toute_alteration(self):
        v = vecteurs()[1]
        pub, msg, sig = v["public"], v["message"], v["signature"]
        self.assertFalse(ed.verifier(pub, msg + b"x", sig), "message altéré accepté")
        self.assertFalse(ed.verifier(pub, msg, bytes([sig[0] ^ 1]) + sig[1:]), "R altéré accepté")
        self.assertFalse(ed.verifier(pub, msg, sig[:32] + bytes([sig[32] ^ 1]) + sig[33:]), "S altéré accepté")
        self.assertFalse(ed.verifier(vecteurs()[0]["public"], msg, sig), "autre clé publique acceptée")
        self.assertFalse(ed.verifier(pub, msg, sig[:63]), "signature courte acceptée")
        self.assertFalse(ed.verifier(pub[:31], msg, sig), "clé publique courte acceptée")

    def test_verification_refuse_s_non_reduit(self):
        # Malléabilité : S + l est une AUTRE signature valide pour l'équation, que la RFC 8032
        # § 5.1.7 interdit (S doit être < l). OpenSSH la refuse aussi.
        v = vecteurs()[0]
        s = int.from_bytes(v["signature"][32:], "little") + ed._Q
        malleable = v["signature"][:32] + s.to_bytes(32, "little")
        self.assertFalse(ed.verifier(v["public"], v["message"], malleable), "S non réduit accepté (malléabilité)")

    def test_verification_ne_leve_jamais_sur_une_cle_hors_courbe(self):
        # y ≥ p ne se décompresse pas : un refus, pas une exception.
        hors_courbe = (2 ** 255 - 1).to_bytes(32, "little")
        self.assertFalse(ed.verifier(hors_courbe, b"m", bytes(64)))

    def test_graine_de_mauvaise_taille(self):
        with self.assertRaises(ValueError):
            ed.cle_publique(bytes(31))
        with self.assertRaises(ValueError):
            ed.signer(bytes(33), b"m")


class SignatureOpenSSH(unittest.TestCase):
    """`ssh-keygen -Y verify` est l'arbitre : du code qu'on n'a pas écrit."""

    def setUp(self):
        self.graine = os.urandom(32)
        self.ligne = secours.cle_publique_ssh(ed.cle_publique(self.graine))
        self.message = b"transition de bench\n" + os.urandom(16)

    def test_signature_acceptee(self):
        sig = enveloppe_sshsig(self.graine, self.message, "coffre-secours-banc")
        r = verifier_par_ssh_keygen(self.ligne, sig, self.message, "coffre-secours-banc")
        self.assertEqual(r.returncode, 0, "ssh-keygen refuse une signature valide : %s" % r.stderr.decode()[-300:])
        self.assertIn(b"Good", r.stdout)

    def test_message_altere_refuse(self):
        sig = enveloppe_sshsig(self.graine, self.message, "coffre-secours-banc")
        r = verifier_par_ssh_keygen(self.ligne, sig, self.message + b"!", "coffre-secours-banc")
        self.assertNotEqual(r.returncode, 0, "ssh-keygen accepte un message altéré : le banc ne prouve rien")

    def test_autre_espace_de_noms_refuse(self):
        sig = enveloppe_sshsig(self.graine, self.message, "coffre-secours-banc")
        r = verifier_par_ssh_keygen(self.ligne, sig, self.message, "autre-espace")
        self.assertNotEqual(r.returncode, 0, "ssh-keygen accepte un autre espace de noms")

    def test_autre_cle_refusee(self):
        sig = enveloppe_sshsig(self.graine, self.message, "coffre-secours-banc")
        autre = secours.cle_publique_ssh(ed.cle_publique(os.urandom(32)))
        r = verifier_par_ssh_keygen(autre, sig, self.message, "coffre-secours-banc")
        self.assertNotEqual(r.returncode, 0, "ssh-keygen accepte la signature d'une autre clé")

    def test_chaine_complete_cle_papier_vers_signature(self):
        # clé papier → autorité (graine HKDF) → signature → ssh-keygen, avec la clé publique
        # annoncée par `autorite_publique`.
        prive, _ = generer_cle()
        cle = bytearray(prive.encode("ascii"))
        secret = secours.decoder_cle_age(cle)
        graine = secours.deriver_graine(secret)
        sig = enveloppe_sshsig(bytes(graine), self.message, "coffre-secours-banc")
        r = verifier_par_ssh_keygen(secours.autorite_publique(cle), sig, self.message, "coffre-secours-banc")
        self.assertEqual(r.returncode, 0, "ssh-keygen refuse la signature de l'autorité dérivée : %s"
                         % r.stderr.decode()[-300:])

    def test_encodage_de_la_cle_publique_ssh(self):
        # La ligne est lue par OpenSSH lui-même : `ssh-keygen -l` donne l'empreinte de la clé.
        with tempfile.TemporaryDirectory(prefix="coffre-sshsig-") as d:
            fichier = os.path.join(d, "autorite.pub")
            with open(fichier, "w", encoding="ascii") as f:
                f.write(self.ligne + "\n")
            r = subprocess.run([SSH_KEYGEN, "-l", "-f", fichier], capture_output=True, timeout=60)
        self.assertEqual(r.returncode, 0, "ssh-keygen ne lit pas la clé publique : encodage ssh faux")
        attendu = base64.b64encode(hashlib.sha256(base64.b64decode(self.ligne.split()[1])).digest()).decode().rstrip("=")
        self.assertIn(("SHA256:" + attendu).encode(), r.stdout)
        self.assertTrue(self.ligne.endswith(" coffre-secours"))


class Derivation(unittest.TestCase):
    # Octets FIXES pour la valeur figée — une clé de banc, qui ne garde rien.
    OCTETS = bytes(range(32))

    def test_hkdf_recalcule_par_un_second_code(self):
        graine = secours.deriver_graine(bytearray(self.OCTETS))
        self.assertEqual(bytes(graine), hkdf_independant(self.OCTETS, b"coffre/v1/autorite-secours"),
                         "graine ≠ HKDF-SHA256(sel nul, info coffre/v1/autorite-secours)")

    def test_vecteur_fige_de_l_autorite(self):
        # NON-RÉGRESSION : l'autorité enregistrée dans un coffre ne doit jamais changer d'identité.
        # Si ce test rougit, c'est la dérivation qui a bougé, pas la valeur attendue qui est à corriger.
        cle = cle_age_depuis(self.OCTETS)
        self.assertEqual(secours.autorite_publique(cle),
                         "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIG3j7WmjBlUe4L4gitwDlIkuj4i4vWjOhXEaTtk1uIud coffre-secours")

    def test_la_cle_publique_vient_de_la_graine_derivee(self):
        graine = hkdf_independant(self.OCTETS, b"coffre/v1/autorite-secours")
        attendu = secours.cle_publique_ssh(ed.cle_publique(graine))
        self.assertEqual(secours.autorite_publique(cle_age_depuis(self.OCTETS)), attendu)

    def test_deux_cles_deux_autorites(self):
        a = secours.autorite_publique(cle_age_depuis(self.OCTETS))
        b = secours.autorite_publique(cle_age_depuis(bytes(reversed(self.OCTETS))))
        self.assertNotEqual(a, b)

    def test_l_autorite_ne_se_confond_pas_avec_la_cle_publique_age(self):
        # La graine n'est pas la clé papier : dériver ≠ réutiliser.
        graine = secours.deriver_graine(bytearray(self.OCTETS))
        self.assertNotEqual(bytes(graine), self.OCTETS)


class DecodageCleAge(unittest.TestCase):
    def test_decodage_egal_a_l_encodage_d_age_keygen(self):
        # Une VRAIE clé tirée par age-keygen : décodée ici, ré-encodée par le Bech32 du banc, elle
        # doit se retrouver à l'identique. Le décodeur est donc d'accord avec age.
        for _ in range(3):
            prive, _ = generer_cle()
            octets = secours.decoder_cle_age(bytearray(prive.encode("ascii")))
            self.assertEqual(len(octets), 32)
            self.assertEqual(_bech32("age-secret-key-", bytes(octets)).upper(), prive, "décodage ≠ encodage d'age")

    def test_somme_de_controle_verifiee(self):
        prive, _ = generer_cle()
        faux = prive[:-1] + ("Q" if prive[-1] != "Q" else "P")
        with self.assertRaises(ErreurCoffre) as ctx:
            secours.decoder_cle_age(bytearray(faux.encode("ascii")))
        self.assertEqual(ctx.exception.code, USAGE)
        self.assertIn("somme de contrôle", ctx.exception.message)
        self.assertNotIn(faux, ctx.exception.message)

    def test_formes_refusees_sans_repeter_l_entree(self):
        prive, _ = generer_cle()
        for mauvais in (b"", b"age1xyz", prive.lower().encode(), (prive + "A").encode(), prive[:-2].encode(),
                        prive.replace("AGE-SECRET-KEY-1", "AGE-SECRET-KEY-2").encode()):
            with self.assertRaises(ErreurCoffre) as ctx:
                secours.decoder_cle_age(bytearray(mauvais))
            self.assertEqual(ctx.exception.code, USAGE)
            self.assertNotIn(prive, ctx.exception.message)

    def test_effacement_au_mieux(self):
        tampon = bytearray(b"secret-de-banc")
        secours.effacer(tampon)
        self.assertEqual(bytes(tampon), bytes(len(b"secret-de-banc")))


if __name__ == "__main__":
    unittest.main()
