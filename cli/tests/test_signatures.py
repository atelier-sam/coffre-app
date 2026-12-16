"""coffre_cli.signatures : l'enveloppe SSHSIG et l'enrobage de `ssh-keygen -Y`, contre OpenSSH lui-même.

Ce que ces bancs prouvent, dans l'ordre où une erreur coûterait le plus cher :
1. L'enveloppe fabriquée depuis un `r‖s` brut est OCTET POUR OCTET celle que `ssh-keygen -Y sign` produit
   (24 signatures réelles, deux types de clé) : le format n'est pas « accepté par chance », il est le bon.
2. Les cas limites de `mpint` (octet de tête 0 pour le bit de poids fort, zéros de tête retirés) sont
   éprouvés par un FAUX Secure Enclave de banc (`p256_banc`, nonces figés) et jugés par `ssh-keygen`.
3. Une vraie signature est acceptée, puis CHACUNE des altérations est refusée (message, signature, clé,
   espace de noms, hachage, longueur, absente, tronquée) : un banc qui ne montre que le refus ne prouverait
   pas que le vérificateur fonctionne (revue § 8.1).
4. Un vérificateur absent, muet, trop lent, tué ou qui rend 0 sans l'attestation d'OpenSSH fait REFUSER avec
   le code 10 : jamais « passe ».
5. Rien de secret ni de volumineux dans argv, un dossier temporaire 0700 supprimé, aucune injection par la
   clé ou le nom dans `allowed_signers`.

Aucune clé de ces bancs n'est réelle : toutes sont jetables, tirées ou fixées pour l'épreuve.
"""
import base64
import hashlib
import os
import stat
import struct
import subprocess
import tempfile
import time
import unittest
from unittest import mock

from tests import p256_banc
from tests.test_secours_ed25519 import enveloppe_sshsig

from coffre_cli import ed25519_secours as ed
from coffre_cli import signatures as S
from coffre_cli.codes import INTEGRITE, USAGE, VERIFICATEUR_ABSENT, ErreurCoffre

SSH_KEYGEN = "/usr/bin/ssh-keygen"
ESPACE = "coffre-registre"
D_BANC = int.from_bytes(hashlib.sha256(b"coffre/banc/p256/1").digest(), "big") % (p256_banc.N - 1) + 1
MESSAGE_MPINT = b"vecteur-mpint"
# Nonces FIGÉS (cherchés une fois, contrôlés plus bas) pour D_BANC et S.donnee_a_signer(ESPACE, MESSAGE_MPINT).
K_BITS_HAUTS = 6  # r et s ont leur bit 255 levé : mpint avec octet de tête 0
K_S_COURT = 194  # s sur 246 bits : zéros de tête à retirer
K_R_COURT = 379  # r sur 247 bits : zéros de tête à retirer


def _chaine(b):
    return struct.pack(">I", len(b)) + b


def armer(corps):
    b64 = base64.b64encode(corps).decode("ascii")
    lignes = [b64[i:i + 70] for i in range(0, len(b64), 70)]
    return ("-----BEGIN SSH SIGNATURE-----\n" + "\n".join(lignes) + "\n-----END SSH SIGNATURE-----\n").encode()


def desarmer(enveloppe):
    lignes = enveloppe.decode().splitlines()
    assert lignes[0] == "-----BEGIN SSH SIGNATURE-----" and lignes[-1] == "-----END SSH SIGNATURE-----"
    return base64.b64decode("".join(lignes[1:-1]))


def lire(blob, pos):
    (n,) = struct.unpack(">I", blob[pos:pos + 4])
    return blob[pos + 4:pos + 4 + n], pos + 4 + n


def decomposer(enveloppe):
    """Second analyseur, INDÉPENDANT de signatures.py : les champs d'une enveloppe et la signature BRUTE."""
    corps = desarmer(enveloppe)
    assert corps[:6] == b"SSHSIG" and corps[6:10] == b"\x00\x00\x00\x01"
    cle, p = lire(corps, 10)
    espace, p = lire(corps, p)
    reserve, p = lire(corps, p)
    hachage, p = lire(corps, p)
    signature, p = lire(corps, p)
    assert p == len(corps)
    algo, q = lire(signature, 0)
    donnees, q = lire(signature, q)
    assert q == len(signature)
    if algo == b"ssh-ed25519":
        brut = donnees
    else:
        r, q2 = lire(donnees, 0)
        s, q2 = lire(donnees, q2)
        assert q2 == len(donnees)
        brut = int.from_bytes(r, "big").to_bytes(32, "big") + int.from_bytes(s, "big").to_bytes(32, "big")
    return {"cle": cle, "espace": espace, "reserve": reserve, "hachage": hachage, "algo": algo, "brut": brut}


def generer(dossier, nom, type_, passphrase=""):
    chemin = os.path.join(dossier, nom)
    args = [SSH_KEYGEN, "-q", "-t", type_] + (["-b", "256"] if type_ == "ecdsa" else []) + [
        "-N", passphrase, "-f", chemin, "-C", ""]
    subprocess.run(args, check=True, capture_output=True, timeout=60)
    with open(chemin + ".pub", encoding="ascii") as f:
        type_cle, b64 = f.read().split()[:2]
    return chemin, "%s %s" % (type_cle, b64)


def signature_faux_enclave(message, espace=ESPACE, k=None):
    """Ce que fait Coffre.app : signer les OCTETS que la CLI lui passe, rendre r‖s ; la CLI enveloppe."""
    return p256_banc.signer_brut(D_BANC, S.donnee_a_signer(espace, message), k)


_MONDE = {}


def setUpModule():
    """Trois clés jetables, générées UNE fois pour tout le module (un `ssh-keygen -t` coûte du temps sous charge)."""
    dossier = tempfile.TemporaryDirectory(prefix="coffre-banc-sig-")
    _MONDE["dossier"] = dossier
    d = dossier.name
    _MONDE["p256"] = generer(d, "p256", "ecdsa")
    _MONDE["ed"] = generer(d, "ed", "ed25519")
    _MONDE["autre"] = generer(d, "autre", "ed25519")


def tearDownModule():
    _MONDE.pop("dossier").cleanup()
    _MONDE.clear()


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._dossier = _MONDE["dossier"]
        cls.cle_p256, cls.pub_p256 = _MONDE["p256"]
        cls.cle_ed, cls.pub_ed = _MONDE["ed"]
        _, cls.pub_autre = _MONDE["autre"]
        cls.pub_faux_enclave = p256_banc.cle_publique_ssh(D_BANC)

    def script(self, texte, nom="ssh-keygen-faux"):
        """Un faux `ssh-keygen` exécutable, posé dans le dossier du banc."""
        chemin = os.path.join(self._dossier.name, nom)
        with open(chemin, "w") as f:
            f.write(texte)
        os.chmod(chemin, 0o755)
        return chemin


class EnveloppeContreOpenSSH(Base):
    def test_enveloppe_identique_a_celle_d_openssh_p256_et_ed25519(self):
        """24 signatures RÉELLES : r‖s extrait par un autre analyseur, enveloppe refaite, octet pour octet."""
        identiques = 0
        for i in range(12):
            for chemin, cle in ((self.cle_p256, self.pub_p256), (self.cle_ed, self.pub_ed)):
                message = b"message-%d" % i
                reelle = S.signer(message, chemin, ESPACE)
                champs = decomposer(reelle)
                refaite = S.enveloppe(cle, ESPACE, champs["brut"])
                self.assertEqual(refaite, reelle, "enveloppe ≠ celle de ssh-keygen (%s, n°%d)" % (champs["algo"], i))
                S.verifier(message, refaite, cle, ESPACE)
                identiques += 1
        self.assertEqual(identiques, 24)

    def test_cas_limites_mpint_jugees_par_openssh(self):
        """Un FAUX Secure Enclave, des nonces figés : bit de poids fort sur r et s, s court, r court."""
        donnee = S.donnee_a_signer(ESPACE, MESSAGE_MPINT)
        e = int.from_bytes(hashlib.sha256(donnee).digest(), "big")
        for nom, k, controle in (
            ("bits hauts", K_BITS_HAUTS, lambda r, s: r >> 255 and s >> 255),
            ("s court", K_S_COURT, lambda r, s: s.bit_length() <= 248),
            ("r court", K_R_COURT, lambda r, s: r.bit_length() <= 248),
        ):
            brut = p256_banc.signer_brut(D_BANC, donnee, k)
            r, s = int.from_bytes(brut[:32], "big"), int.from_bytes(brut[32:], "big")
            self.assertTrue(controle(r, s), "le nonce figé %s n'est plus le cas limite voulu (r %d bits, s %d bits)"
                            % (nom, r.bit_length(), s.bit_length()))
            env = S.enveloppe_verifiee(MESSAGE_MPINT, self.pub_faux_enclave, ESPACE, brut)
            self.assertEqual(decomposer(env)["brut"], brut, nom)

    def test_ed25519_octet_pour_octet_comme_la_main_du_banc_de_secours(self):
        """Ed25519 est déterministe : l'enveloppe de production égale celle faite à la main au banc P0."""
        graine = bytes(range(32))
        message = b"message-de-secours"
        publique = ed.cle_publique(graine)
        cle = "ssh-ed25519 " + base64.b64encode(_chaine(b"ssh-ed25519") + _chaine(publique)).decode()
        brut = ed.signer(graine, S.donnee_a_signer("coffre-secours", message))
        production = S.enveloppe_verifiee(message, cle, "coffre-secours", brut)
        self.assertEqual(production, enveloppe_sshsig(graine, message, "coffre-secours"))

    def test_la_donnee_a_signer_est_celle_que_signe_openssh(self):
        """`ssh-keygen -Y sign` (ed25519) signe EXACTEMENT donnee_a_signer : la signature brute vérifie dessus."""
        message = b"ce-que-signe-openssh"
        reelle = S.signer(message, self.cle_ed, "coffre-transition")
        champs = decomposer(reelle)
        publique = base64.b64decode(self.pub_ed.split()[1])[-32:]
        self.assertTrue(ed.verifier(publique, S.donnee_a_signer("coffre-transition", message), champs["brut"]))
        self.assertFalse(ed.verifier(publique, S.donnee_a_signer("coffre-registre", message), champs["brut"]))

    def test_champs_de_l_enveloppe(self):
        env = S.enveloppe_verifiee(MESSAGE_MPINT, self.pub_faux_enclave, "coffre-demande",
                                   signature_faux_enclave(MESSAGE_MPINT, "coffre-demande"))
        champs = decomposer(env)
        self.assertEqual((champs["espace"], champs["reserve"], champs["hachage"], champs["algo"]),
                         (b"coffre-demande", b"", b"sha512", b"ecdsa-sha2-nistp256"))
        self.assertTrue(env.startswith(b"-----BEGIN SSH SIGNATURE-----\n") and env.endswith(b"-----END SSH SIGNATURE-----\n"))
        self.assertTrue(all(len(l) <= 70 for l in env.decode().splitlines()[1:-1]), "armure à 70 colonnes au plus")


class DonneeASigner(unittest.TestCase):
    def test_vecteur_fige(self):
        """Non-régression : ce que l'enclave signe ne change JAMAIS sans que ce banc le dise."""
        donnee = S.donnee_a_signer("coffre-registre", b"abc")
        attendu = (b"SSHSIG" + struct.pack(">I", 15) + b"coffre-registre" + struct.pack(">I", 0)
                   + struct.pack(">I", 6) + b"sha512" + struct.pack(">I", 64) + hashlib.sha512(b"abc").digest())
        self.assertEqual(donnee, attendu)
        # Valeur FIGÉE à part : `attendu` ci-dessus est recalculée avec les mêmes idées que le code.
        self.assertEqual(hashlib.sha256(donnee).hexdigest(),
                         "7ac8ac23287a7aece7f71f0c7ddb10ec6a6a8aab342ca62fed6a00d3f1752617")

    def test_espace_inconnu_refuse(self):
        for espace in ("", "coffre", "coffre-autre", "COFFRE-REGISTRE", "coffre-registre ", "coffre-registre\n", None):
            with self.assertRaises(ErreurCoffre) as c:
                S.donnee_a_signer(espace, b"x")
            self.assertEqual(c.exception.code, USAGE, repr(espace))

    def test_les_quatre_espaces_du_contrat(self):
        self.assertEqual(S.ESPACES, ("coffre-demande", "coffre-registre", "coffre-transition", "coffre-secours"))


class Mpint(unittest.TestCase):
    def test_vecteurs(self):
        self.assertEqual(S._mpint(0), b"")
        self.assertEqual(S._mpint(0x7F), b"\x7f")
        self.assertEqual(S._mpint(0x80), b"\x00\x80")
        self.assertEqual(S._mpint(0xFF), b"\x00\xff")
        self.assertEqual(S._mpint(0x100), b"\x01\x00")
        self.assertEqual(S._mpint(1 << 255), b"\x00\x80" + bytes(31))
        self.assertEqual(S._mpint((1 << 255) - 1), b"\x7f" + b"\xff" * 31)
        self.assertEqual(S._mpint(0x1234), b"\x12\x34", "pas de zéro de tête superflu")
        with self.assertRaises(ValueError):
            S._mpint(-1)


class SignatureBrute(Base):
    def test_longueurs_refusees(self):
        # Des octets NON NULS : avec des zéros, r ou s nul ferait refuser P-256 pour une autre raison que la
        # longueur, et ed25519 (qui n'a pas de contrôle de plage) laisserait passer n'importe quelle longueur.
        for cle in (self.pub_faux_enclave, self.pub_ed):
            for brut in (b"", b"\x01" * 63, b"\x01" * 65, b"\x01" * 32, b"\x01" * 128, None, "x" * 64, 64):
                with self.assertRaises(ErreurCoffre) as c:
                    S.enveloppe(cle, ESPACE, brut)
                self.assertEqual(c.exception.code, USAGE, "%s %s" % (cle[:12], repr(brut)[:30]))
            S.enveloppe(cle, ESPACE, b"\x01" * 64)  # contrôle positif : 64 octets, ni r ni s hors plage
            S.enveloppe(cle, ESPACE, bytearray(b"\x01" * 64))

    def test_r_ou_s_hors_de_l_ordre_refuses_en_p256(self):
        bon_r = (5).to_bytes(32, "big")
        for r, s in ((0, 5), (5, 0), (p256_banc.N, 5), (5, p256_banc.N), (2 ** 256 - 1, 5), (5, 2 ** 256 - 1)):
            with self.assertRaises(ErreurCoffre) as c:
                S.enveloppe(self.pub_faux_enclave, ESPACE, r.to_bytes(32, "big") + s.to_bytes(32, "big"))
            self.assertEqual(c.exception.code, USAGE, (r, s))
        S.enveloppe(self.pub_faux_enclave, ESPACE, bon_r + bon_r)  # contrôle positif : r et s dans [1, n-1]
        S.enveloppe(self.pub_faux_enclave, ESPACE, (p256_banc.N - 1).to_bytes(32, "big") * 2)  # borne haute admise

    def test_ed25519_accepte_64_octets_quelconques_a_l_enveloppe(self):
        """Le contrôle de validité d'une signature ed25519 est celui d'OpenSSH, pas celui de l'enveloppe."""
        env = S.enveloppe(self.pub_ed, ESPACE, bytes(64))
        with self.assertRaises(S.SignatureFausse):
            S.verifier(b"x", env, self.pub_ed, ESPACE)


class Verification(Base):
    def vraie_p256(self, message=b"le-registre"):
        env = S.enveloppe_verifiee(message, self.pub_faux_enclave, ESPACE, signature_faux_enclave(message))
        return message, env

    def test_positif_p256_ed25519_et_openssh(self):
        message, env = self.vraie_p256()
        self.assertIsNone(S.verifier(message, env, self.pub_faux_enclave, ESPACE))
        reelle = S.signer(b"m", self.cle_ed, ESPACE)
        self.assertIsNone(S.verifier(b"m", reelle, self.pub_ed, ESPACE))
        reelle = S.signer(b"m", self.cle_p256, ESPACE)
        self.assertIsNone(S.verifier(b"m", reelle, self.pub_p256, ESPACE))

    def test_message_vide_signe_et_verifie(self):
        env = S.enveloppe_verifiee(b"", self.pub_faux_enclave, ESPACE, signature_faux_enclave(b""))
        self.assertIsNone(S.verifier(b"", env, self.pub_faux_enclave, ESPACE))
        with self.assertRaises(S.SignatureFausse):
            S.verifier(b"x", env, self.pub_faux_enclave, ESPACE)

    def refuse(self, message, signature, cle, espace=ESPACE, **options):
        with self.assertRaises(S.SignatureFausse) as c:
            S.verifier(message, signature, cle, espace, **options)
        self.assertEqual(c.exception.code, INTEGRITE)

    def test_alteration_du_message(self):
        message, env = self.vraie_p256()
        S.verifier(message, env, self.pub_faux_enclave, ESPACE)  # contrôle positif
        self.refuse(message + b"\n", env, self.pub_faux_enclave)
        self.refuse(message[:-1], env, self.pub_faux_enclave)
        self.refuse(b"", env, self.pub_faux_enclave)

    def test_alteration_de_la_signature(self):
        message, env = self.vraie_p256()
        corps = bytearray(desarmer(env))
        for position in (-1, -40):  # le dernier octet de s ; un octet de r
            alteree = bytearray(corps)
            alteree[position] ^= 0x01
            self.refuse(message, armer(bytes(alteree)), self.pub_faux_enclave)

    def test_mauvaise_cle(self):
        message, env = self.vraie_p256()
        self.refuse(message, env, self.pub_p256)
        self.refuse(message, env, self.pub_autre)
        reelle = S.signer(b"m", self.cle_ed, ESPACE)
        self.refuse(b"m", reelle, self.pub_autre)

    def test_mauvais_espace_de_noms(self):
        message, env = self.vraie_p256()
        for autre in ("coffre-demande", "coffre-transition", "coffre-secours"):
            self.refuse(message, env, self.pub_faux_enclave, espace=autre)
        reelle = S.signer(b"m", self.cle_ed, "coffre-demande")
        S.verifier(b"m", reelle, self.pub_ed, "coffre-demande")  # contrôle positif
        self.refuse(b"m", reelle, self.pub_ed, espace="coffre-transition")

    def test_hachage_change_dans_l_enveloppe(self):
        message, env = self.vraie_p256()
        corps = desarmer(env)
        self.assertEqual(corps.count(_chaine(b"sha512")), 1)
        self.refuse(message, armer(corps.replace(_chaine(b"sha512"), _chaine(b"sha256"))), self.pub_faux_enclave)

    def test_longueur_changee(self):
        message, env = self.vraie_p256()
        corps = desarmer(env)
        self.refuse(message, armer(corps + b"\x00\x00\x00\x00"), self.pub_faux_enclave)  # octets en trop
        self.refuse(message, armer(corps[:-3]), self.pub_faux_enclave)  # tronquée dans la signature
        self.refuse(message, armer(corps[:20]), self.pub_faux_enclave)  # tronquée dans l'en-tête
        self.refuse(message, env.replace(b"-----END SSH SIGNATURE-----\n", b""), self.pub_faux_enclave)

    def test_absente_vide_et_hors_forme(self):
        message, env = self.vraie_p256()
        for faux in (b"", b"\n", b"pas une signature", b"-----BEGIN SSH SIGNATURE-----\n-----END SSH SIGNATURE-----\n",
                     env[: len(env) // 2], bytes(range(256))):
            self.refuse(message, faux, self.pub_faux_enclave)
        with self.assertRaises(S.SignatureFausse):
            S.verifier(message, None, self.pub_faux_enclave, ESPACE)
        self.refuse(message, b"A" * (S.TAILLE_MAX_SIGNATURE + 1), self.pub_faux_enclave)

    def test_une_clef_de_secours_ed25519_ne_signe_pas_dans_l_espace_de_la_transition_ordinaire(self):
        """Séparation de domaine bout en bout : la même clé, deux espaces, deux verdicts."""
        message = b"transition"
        reelle = S.signer(message, self.cle_ed, "coffre-secours")
        S.verifier(message, reelle, self.pub_ed, "coffre-secours")
        self.refuse(message, reelle, self.pub_ed, espace="coffre-transition")


class VerificateurDefaillant(Base):
    """Le vérificateur ne peut pas conclure : REFUS (code 10), jamais « passe »."""

    def vraie(self):
        message = b"le-registre"
        return message, S.enveloppe_verifiee(message, self.pub_faux_enclave, ESPACE, signature_faux_enclave(message))

    def absent(self, **appel):
        message, env = self.vraie()
        with self.assertRaises(S.VerificateurAbsent) as c:
            S.verifier(message, env, self.pub_faux_enclave, ESPACE, **appel)
        self.assertEqual(c.exception.code, VERIFICATEUR_ABSENT)
        self.assertEqual(c.exception.code, 10)
        return c.exception

    def test_binaire_absent(self):
        self.absent(ssh_keygen=os.path.join(self._dossier.name, "n-existe-pas"))

    def test_binaire_non_executable(self):
        chemin = self.script("#!/bin/sh\nexit 0\n", "pas-executable")
        os.chmod(chemin, 0o644)
        self.absent(ssh_keygen=chemin)

    def test_binaire_qui_rend_zero_sans_l_attestation_d_openssh(self):
        self.absent(ssh_keygen=self.script("#!/bin/sh\nexit 0\n"))
        self.absent(ssh_keygen=self.script("#!/bin/sh\necho 'Good'\nexit 0\n"))
        self.absent(ssh_keygen=self.script('#!/bin/sh\necho \'Good "coffre-demande" signature for autorite with X\'\nexit 0\n'))

    def test_binaire_trop_lent(self):
        debut = time.monotonic()
        self.absent(ssh_keygen=self.script("#!/bin/sh\nsleep 30\n"), borne=0.5)
        self.assertLess(time.monotonic() - debut, 15, "la borne n'a pas coupé le vérificateur")

    def test_binaire_tue_par_un_signal(self):
        self.absent(ssh_keygen=self.script("#!/bin/sh\nkill -9 $$\n"))

    def test_binaire_qui_dit_non_est_une_signature_fausse_pas_un_verificateur_absent(self):
        message, env = self.vraie()
        with self.assertRaises(S.SignatureFausse):
            S.verifier(message, env, self.pub_faux_enclave, ESPACE, ssh_keygen=self.script("#!/bin/sh\nexit 255\n"))

    def test_signer_avec_binaire_absent(self):
        with self.assertRaises(S.VerificateurAbsent) as c:
            S.signer(b"x", self.cle_ed, ESPACE, ssh_keygen=os.path.join(self._dossier.name, "n-existe-pas"))
        self.assertEqual(c.exception.code, 10)

    def test_le_verificateur_par_defaut_est_trouve_hors_du_path_de_l_utilisateur(self):
        with mock.patch.dict(os.environ, {"PATH": "/nonexistent"}):
            self.assertEqual(os.path.basename(S._localiser(None)), "ssh-keygen")


class EnrobageHygiene(Base):
    """Ce que l'enrobage fait AUTOUR de ssh-keygen : argv, dossier temporaire, entrée standard."""

    def test_le_message_passe_par_l_entree_standard_jamais_par_argv(self):
        message = b"MARQUEUR-DE-MESSAGE-" * 50
        env = S.enveloppe_verifiee(message, self.pub_faux_enclave, ESPACE, signature_faux_enclave(message))
        vus = []
        vrai = S.lancer

        def espion(argv, entree=None, **kw):
            vus.append((list(argv), entree, kw))
            return vrai(argv, entree=entree, **kw)

        with mock.patch.object(S, "lancer", espion):
            S.verifier(message, env, self.pub_faux_enclave, ESPACE)
        self.assertEqual(len(vus), 1)
        argv, entree, kw = vus[0]
        self.assertEqual(entree, message)
        self.assertFalse(any(b"MARQUEUR" in a.encode() for a in argv), "le message est dans argv")
        self.assertEqual(argv[1:3], ["-Y", "verify"])
        self.assertEqual(argv[argv.index("-n") + 1], ESPACE)
        self.assertEqual(argv[argv.index("-I") + 1], "autorite")
        self.assertEqual(sorted(kw["env"]), ["HOME", "LC_ALL", "PATH"])
        self.assertNotIn("SSH_AUTH_SOCK", kw["env"])

    def test_dossier_temporaire_prive_puis_supprime(self):
        marque = os.path.join(self._dossier.name, "marque.txt")
        faux = self.script(
            "#!/bin/sh\n"
            'while [ $# -gt 0 ]; do case "$1" in -f) F="$2";; -s) SIG="$2";; esac; shift; done\n'
            'D=$(dirname "$F")\n'
            # stat -c %a (GNU, banc Linux du serveur) sinon stat -f %Lp (BSD, macOS) : mêmes droits octaux. GNU
            # D'ABORD : sous GNU, `stat -f` existe aussi (état du système de fichiers) et réussit, le repli ne jouerait
            # jamais ; sous BSD, `-c` est refusé et le repli joue.
            'p() { stat -c %%a "$1" 2>/dev/null || stat -f %%Lp "$1"; }\n'
            "printf '%%s %%s %%s %%s' \"$(p \"$D\")\" \"$(p \"$F\")\" \"$(p \"$SIG\")\" \"$D\" > '%s'\n"
            "exit 255\n" % marque)
        reste = tempfile.mkdtemp(prefix="coffre-banc-tmp-")
        try:
            vrai = tempfile.tempdir
            tempfile.tempdir = reste
            try:
                with self.assertRaises(S.SignatureFausse):
                    S.verifier(b"x", b"signature", self.pub_ed, ESPACE, ssh_keygen=faux)
                with self.assertRaises(S.VerificateurAbsent):
                    S.verifier(b"x", b"signature", self.pub_ed, ESPACE, ssh_keygen=os.path.join(reste, "absent"))
                message, env = b"m", S.signer(b"m", self.cle_ed, ESPACE)
                S.verifier(message, env, self.pub_ed, ESPACE)
            finally:
                tempfile.tempdir = vrai
            self.assertEqual(os.listdir(reste), [], "dossier temporaire laissé derrière (succès, refus ou binaire absent)")
        finally:
            os.rmdir(reste)
        with open(marque) as f:
            dossier, fichier_signataires, fichier_signature, _ = f.read().split(" ", 3)
        self.assertEqual((dossier, fichier_signataires, fichier_signature), ("700", "600", "600"))

    def test_la_ligne_allowed_signers_est_exactement_celle_du_contrat(self):
        marque = os.path.join(self._dossier.name, "ligne.txt")
        faux = self.script(
            "#!/bin/sh\n"
            'while [ $# -gt 0 ]; do case "$1" in -f) F="$2";; esac; shift; done\n'
            "cat \"$F\" > '%s'\nexit 255\n" % marque)
        with self.assertRaises(S.SignatureFausse):
            S.verifier(b"x", b"signature", self.pub_ed, "coffre-transition", nom="mac-se", ssh_keygen=faux)
        with open(marque) as f:
            self.assertEqual(f.read(), 'mac-se namespaces="coffre-transition" %s\n' % self.pub_ed)

    def test_aucun_processus_ssh_keygen_sans_appel_valide(self):
        """Les refus de FORME se jouent avant tout sous-processus."""
        with mock.patch.object(S, "lancer", side_effect=AssertionError("sous-processus lancé")):
            for cle in (None, "", "ssh-ed25519", self.pub_ed + "\n", self.pub_ed + " commentaire",
                        self.pub_ed + "\nattaquant " + self.pub_ed, "ssh-rsa AAAA", self.pub_ed.upper(),
                        'ssh-ed25519 AAAA" cert-authority', " " + self.pub_ed):
                with self.assertRaises(ErreurCoffre) as c:
                    S.verifier(b"x", b"sig", cle, ESPACE)
                self.assertEqual(c.exception.code, USAGE, repr(cle))
            for nom in ("", "A", "a b", 'a"b', "a\nb", "-a", "a" * 40, None, "autorite\n"):
                with self.assertRaises(ErreurCoffre) as c:
                    S.verifier(b"x", b"sig", self.pub_ed, ESPACE, nom=nom)
                self.assertEqual(c.exception.code, USAGE, repr(nom))
            with self.assertRaises(ErreurCoffre) as c:
                S.verifier(b"x", b"sig", self.pub_ed, "coffre-inconnu")
            self.assertEqual(c.exception.code, USAGE)
            with self.assertRaises(ErreurCoffre):
                S.verifier("pas des octets", b"sig", self.pub_ed, ESPACE)


class VerifierParmiEtSigner(Base):
    def candidats(self):
        return [("secours", self.pub_ed, "coffre-secours"), ("mac-se", self.pub_faux_enclave, "coffre-transition")]

    def test_parmi_nomme_le_signataire(self):
        message = b"transition-4"
        par_enclave = S.enveloppe_verifiee(message, self.pub_faux_enclave, "coffre-transition",
                                           signature_faux_enclave(message, "coffre-transition"))
        par_secours = S.signer(message, self.cle_ed, "coffre-secours")
        self.assertEqual(S.verifier_parmi(message, par_enclave, self.candidats()), "mac-se")
        self.assertEqual(S.verifier_parmi(message, par_secours, self.candidats()), "secours")

    def test_parmi_refuse_quand_personne_n_a_signe_dans_son_espace(self):
        message = b"transition-4"
        # Le secours signe dans l'espace de la transition ordinaire : sa propre ligne est en `coffre-secours`.
        mauvais_espace = S.signer(message, self.cle_ed, "coffre-transition")
        autre = S.signer(message, self.cle_p256, "coffre-secours")
        for signature in (mauvais_espace, autre, b"n'importe quoi"):
            with self.assertRaises(S.SignatureFausse):
                S.verifier_parmi(message, signature, self.candidats())
        with self.assertRaises(S.SignatureFausse):
            S.verifier_parmi(message, mauvais_espace, [])

    def test_parmi_s_arrete_des_que_le_verificateur_est_absent(self):
        message = b"transition-4"
        signature = S.signer(message, self.cle_ed, "coffre-secours")
        absent = os.path.join(self._dossier.name, "n-existe-pas")
        with mock.patch.object(S, "_localiser", wraps=S._localiser) as localiser:
            with self.assertRaises(S.VerificateurAbsent):
                S.verifier_parmi(message, signature, self.candidats(), ssh_keygen=absent)
        self.assertEqual(localiser.call_count, 1, "essayer d'autres autorités sans vérificateur ne prouve rien")

    def test_enveloppe_verifiee_refuse_une_signature_brute_fausse(self):
        message = b"le-registre"
        bonne = signature_faux_enclave(message)
        S.enveloppe_verifiee(message, self.pub_faux_enclave, ESPACE, bonne)  # contrôle positif
        for brut in (signature_faux_enclave(b"un autre message"), bonne[:32] + bytes(31) + b"\x01", bytes([1]) * 64):
            with self.assertRaises(S.SignatureFausse):
                S.enveloppe_verifiee(message, self.pub_faux_enclave, ESPACE, brut)
        with self.assertRaises(S.SignatureFausse):  # la bonne signature, mais pour un autre espace de noms
            S.enveloppe_verifiee(message, self.pub_faux_enclave, "coffre-demande", bonne)

    def test_signer_refuse_un_fichier_absent_et_une_cle_chiffree(self):
        with self.assertRaises(ErreurCoffre) as c:
            S.signer(b"x", os.path.join(self._dossier.name, "absente"), ESPACE)
        self.assertEqual(c.exception.code, USAGE)
        chiffree, _ = generer(self._dossier.name, "chiffree", "ed25519", passphrase="phrase-de-banc")
        debut = time.monotonic()
        with self.assertRaises(ErreurCoffre) as c:
            S.signer(b"x", chiffree, ESPACE)
        self.assertEqual(c.exception.code, USAGE)
        self.assertLess(time.monotonic() - debut, 15, "ssh-keygen a attendu une phrase de passe")

    def test_signer_passe_le_message_par_l_entree_standard(self):
        message = b"MARQUEUR-A-SIGNER-" * 20
        vus = []
        vrai = S.lancer

        def espion(argv, entree=None, **kw):
            vus.append((list(argv), entree))
            return vrai(argv, entree=entree, **kw)

        with mock.patch.object(S, "lancer", espion):
            S.signer(message, self.cle_ed, ESPACE)
        argv, entree = vus[0]
        self.assertEqual(entree, message)
        self.assertFalse(any(b"MARQUEUR" in a.encode() for a in argv))
        self.assertEqual(argv[1:3], ["-Y", "sign"])
        self.assertEqual(argv[argv.index("-n") + 1], ESPACE)


class ClePublique(Base):
    def test_cles_valides(self):
        self.assertEqual(S.decomposer_cle_publique(self.pub_ed)[0], "ssh-ed25519")
        self.assertEqual(S.decomposer_cle_publique(self.pub_p256)[0], "ecdsa-sha2-nistp256")
        self.assertEqual(S.decomposer_cle_publique(self.pub_faux_enclave)[0], "ecdsa-sha2-nistp256")

    def refuse(self, cle):
        with self.assertRaises(ErreurCoffre) as c:
            S.decomposer_cle_publique(cle)
        self.assertEqual(c.exception.code, USAGE, cle if isinstance(cle, str) else repr(cle))

    def test_cles_malformees(self):
        type_, b64 = self.pub_ed.split(" ")
        blob = base64.b64decode(b64)
        _, b64p = self.pub_faux_enclave.split(" ")
        blob_p = base64.b64decode(b64p)

        def forme(t, b):
            return "%s %s" % (t, base64.b64encode(b).decode())

        self.refuse(forme("ssh-ed25519", blob[:-1]))  # clé de 31 octets
        self.refuse(forme("ssh-ed25519", blob + b"\x00"))  # octets en trop
        self.refuse(forme("ecdsa-sha2-nistp256", blob))  # type interne ≠ type annoncé
        self.refuse(forme("ssh-ed25519", blob_p))  # idem dans l'autre sens
        self.refuse(forme("ecdsa-sha2-nistp256", blob_p[:-1]))  # point de 64 octets
        self.refuse(forme("ecdsa-sha2-nistp256", blob_p.replace(b"\x00\x00\x00\x41\x04", b"\x00\x00\x00\x41\x02")))  # préfixe ≠ 04
        self.refuse(forme("ecdsa-sha2-nistp256", blob_p.replace(b"nistp256", b"nistp384", 1)))  # courbe fausse
        self.refuse(forme("ssh-ed25519", b""))
        self.refuse(forme("ssh-ed25519", b"\x00\x00\x00"))
        self.assertEqual(type_, "ssh-ed25519")

    def test_cles_bien_formees_de_longueur_fausse(self):
        """Des blobs dont chaque champ est cohérent avec son préfixe de longueur : seule la LONGUEUR de la clé
        ou du point les distingue d'une vraie (un blob tronqué est déjà refusé par la lecture des chaînes)."""
        _, b64 = self.pub_ed.split(" ")
        cle32 = base64.b64decode(b64)[-32:]
        _, b64p = self.pub_faux_enclave.split(" ")
        point = base64.b64decode(b64p)[-65:]

        def ed(octets):
            return "ssh-ed25519 " + base64.b64encode(_chaine(b"ssh-ed25519") + _chaine(octets)).decode()

        def p256(octets, courbe=b"nistp256"):
            blob = _chaine(b"ecdsa-sha2-nistp256") + _chaine(courbe) + _chaine(octets)
            return "ecdsa-sha2-nistp256 " + base64.b64encode(blob).decode()

        self.assertEqual(S.decomposer_cle_publique(ed(cle32))[0], "ssh-ed25519")  # contrôles positifs
        self.assertEqual(S.decomposer_cle_publique(p256(point))[0], "ecdsa-sha2-nistp256")
        for longueur in (0, 1, 31, 33, 64):
            self.refuse(ed(cle32[:1] * longueur))
        for faux in (point[:33], point[:64], point + b"\x00", point[:1], b"", b"\x03" + point[1:33],
                     b"\x02" + point[1:33], point[:1] * 66):
            self.refuse(p256(faux))
        self.refuse(p256(point, courbe=b"nistp384"))

    def test_formes_textuelles_refusees_sans_valueerror(self):
        """Saut de ligne, commentaire, options ou espaces autour : un refus d'usage, jamais une exception brute."""
        for cle in (self.pub_ed + "\n", self.pub_ed + " commentaire", " " + self.pub_ed, self.pub_ed + "  ",
                    self.pub_ed + "\nattaquant " + self.pub_ed, 'cert-authority ' + self.pub_ed,
                    self.pub_ed.replace(" ", "\t"), "", None, 12, self.pub_ed.encode()):
            self.refuse(cle)

    def test_base64_non_canonique_refuse(self):
        """Les bits de remplissage non nuls du dernier caractère ne font pas une seconde écriture de la même clé.

        Le blob P-256 fait 104 octets : un `=` de remplissage, donc deux bits libres dans l'avant-dernier caractère.
        """
        type_, b64 = self.pub_faux_enclave.split(" ")
        self.assertEqual(b64.count("="), 1, "le banc suppose un blob P-256 à un seul caractère de remplissage")
        alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
        i = alphabet.index(b64[-2])
        S.decomposer_cle_publique(self.pub_faux_enclave)  # contrôle positif : la forme canonique passe
        self.refuse("%s %s%s=" % (type_, b64[:-2], alphabet[i ^ 1]))


if __name__ == "__main__":
    unittest.main()
