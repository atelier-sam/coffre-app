"""Cérémonie des clés (`coffre cles initialiser`, `coffre cles publier`) et secours au seul `age`.

La cérémonie TIRE k_site, k_secret, la clé de coffre perso et une NOUVELLE clé fichier infra ;
l'enclave et la clé papier sont des DESTINATAIRES fournis. On vérifie ce qui finit où, que rien
de secret ne touche le disque en clair, que l'épingle égale la tête, et que le secours de
FORMAT § 9 marche avec le binaire `age` seul (M5).
"""
import base64
import json
import os
import stat
import subprocess
import tempfile
import unittest

from tests.outillage import AGE, BancCoffre, Monde, ci

CHARSET = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"


def _bech32(hrp: str, donnees: bytes) -> str:
    def polymod(valeurs):
        gen = [0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3]
        chk = 1
        for v in valeurs:
            b = chk >> 25
            chk = (chk & 0x1FFFFFF) << 5 ^ v
            for i in range(5):
                chk ^= gen[i] if ((b >> i) & 1) else 0
        return chk

    acc, bits, cinq = 0, 0, []
    for o in donnees:
        acc = (acc << 8) | o
        bits += 8
        while bits >= 5:
            bits -= 5
            cinq.append((acc >> bits) & 31)
    if bits:
        cinq.append((acc << (5 - bits)) & 31)
    etendu = [ord(x) >> 5 for x in hrp] + [0] + [ord(x) & 31 for x in hrp]
    pm = polymod(etendu + cinq + [0] * 6) ^ 1
    return hrp + "1" + "".join(CHARSET[x] for x in cinq + [(pm >> 5 * (5 - i)) & 31 for i in range(6)])


def destinataire_p256tag(dossier: str) -> str:
    """Un VRAI destinataire `age1tag1…` (clé P-256 compressée, ce qu'age-plugin-se publie)."""
    cle = os.path.join(dossier, "p256.pem")
    subprocess.run(["openssl", "ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", cle],
                   check=True, capture_output=True)
    der = subprocess.run(["openssl", "ec", "-in", cle, "-pubout", "-conv_form", "compressed", "-outform", "DER"],
                         check=True, capture_output=True).stdout
    return _bech32("age1tag", der[-33:])


def monde_vierge():
    """Un monde AVANT la cérémonie (dépôt vide) — en mode réel, service lancé sur ce dépôt vide."""
    m = Monde(tempfile.mkdtemp(prefix="coffre-vierge-"))
    try:
        m.preparer()
        m.demarrer_service()
    except BaseException:
        m.fermer()  # l'appelant n'a pas encore son try/finally : ne rien laisser derrière soi
        raise
    return m


class Ceremonie(BancCoffre):
    def test_ce_qui_finit_ou(self):
        m = self.m
        with open(os.path.join(m.etat, "epingles.json")) as f:
            ep = json.load(f)["blobs"]
        for chemin, sha in ep.items():
            self.assertEqual(m.serveur_git("rev-parse", "main:" + chemin).strip(), sha, chemin)
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(m.etat, "cle-infra.txt")).st_mode), 0o600)
        clair = m.cles_perso_en_clair()  # par la clé PAPIER
        self.assertEqual(set(clair), {"format", "cle_coffre_perso", "k_site"})
        par_enclave = subprocess.run([AGE, "-d", "-i", m.enclave],
                                     input=subprocess.run(["/usr/bin/git", "--git-dir=" + m.depot_serveur, "show",
                                                           "main:cles/perso.age"], capture_output=True).stdout,
                                     capture_output=True)
        self.assertEqual(par_enclave.returncode, 0, "l'enclave doit déballer cles/perso.age")
        perso_pub = subprocess.run(["/opt/homebrew/bin/age-keygen", "-y"],
                                   input=clair["cle_coffre_perso"].encode(), capture_output=True).stdout.decode().strip()
        infra_pub = m.public(os.path.join(m.etat, "cle-infra.txt"))
        self.assertEqual(m.serveur_git("show", "main:perso/.age-recipients"), perso_pub + "\n")
        self.assertEqual(m.serveur_git("show", "main:infra/.age-recipients"), infra_pub + "\n" + perso_pub + "\n")
        self.assertEqual(m.serveur_git("show", "main:serveur/.age-recipients"), infra_pub + "\n" + perso_pub + "\n")
        secret = subprocess.run([AGE, "-d", "-i", os.path.join(m.etat, "cle-infra.txt")],
                                input=subprocess.run(["/usr/bin/git", "--git-dir=" + m.depot_serveur, "show",
                                                      "main:cles/secret.age"], capture_output=True).stdout,
                                capture_output=True)
        self.assertEqual(len(base64.b64decode(json.loads(secret.stdout)["k_secret"])), 32)
        trouves = m.fichiers_contenant([clair["cle_coffre_perso"].encode(), clair["k_site"].encode()])
        self.assertEqual(trouves, [])

    def test_seconde_ceremonie_refusee(self):
        r = self.m.coffre("cles", "initialiser", "--enclave", self.m.public(self.m.enclave), "--papier",
                          self.m.public(self.m.papier))
        self.assertCode(r, 2)

    def test_papier_materiel_refuse(self):
        m = monde_vierge()
        try:
            r = m.coffre("cles", "initialiser", "--enclave", m.public(m.enclave), "--papier",
                         destinataire_p256tag(m.racine))
            self.assertCode(r, 2)
            self.assertFalse(os.path.exists(os.path.join(m.etat, "epingles.json")))
        finally:
            m.fermer()

    def test_enclave_p256tag_reelle(self):
        m = monde_vierge()
        try:
            tag = destinataire_p256tag(m.racine)
            r = m.coffre("cles", "initialiser", "--enclave", tag, "--papier", m.public(m.papier), "--publier")
            self.assertCode(r, 0)
            blob = subprocess.run(["/usr/bin/git", "--git-dir=" + m.depot_serveur, "show", "main:cles/perso.age"],
                                  capture_output=True).stdout
            stanzas = sorted(l.split()[1] for l in blob.decode("latin-1").splitlines() if l.startswith("-> "))
            self.assertEqual(stanzas, ["X25519", "p256tag"])
            self.assertIn("cle_coffre_perso", m.cles_perso_en_clair())
        finally:
            m.fermer()

    def test_publication_en_echec_puis_reprise(self):
        m = monde_vierge()
        try:
            r = m.coffre("cles", "initialiser", "--enclave", m.public(m.enclave), "--papier", m.public(m.papier),
                         "--publier", COFFRE_ADMIN_PUBLIER="/usr/bin/false")
            self.assertCode(r, 5)
            self.assertTrue(os.path.exists(os.path.join(m.etat, "epingles.json")))
            self.assertTrue(os.path.exists(os.path.join(m.etat, "ceremonie", "cles", "perso.age")))
            r = m.coffre("cles", "publier")
            self.assertCode(r, 0)
            self.assertCode(m.ajouter("nord", "k", "v"), 0)
            self.assertEqual(m.coffre("nord", "k").sortie, b"v\n")
        finally:
            m.fermer()


class Secours(BancCoffre):
    """FORMAT § 9 : sans la CLI ni le service, le binaire `age` seul rend une valeur."""

    def _valeur(self, clair: bytes) -> str:
        v64 = [l for l in clair.decode().splitlines() if l.startswith("valeur64: ")][0][10:]
        return base64.b64decode(v64).decode()

    def test_infra_par_la_cle_fichier(self):
        self.m.poser_secrets({("nord", "k"): "valeur-secours"})
        chemin = ci.chemin("infra", self.m.id_secret("nord", "k"))
        blob = subprocess.run(["/usr/bin/git", "--git-dir=" + self.m.depot_serveur, "show", "main:" + chemin],
                              capture_output=True).stdout
        clair = subprocess.run([AGE, "-d", "-i", os.path.join(self.m.etat, "cle-infra.txt")], input=blob,
                               capture_output=True, check=True).stdout
        self.assertEqual(self._valeur(clair), "valeur-secours")

    def test_perso_par_la_seule_cle_papier(self):
        self.assertCode(self.m.coffre("site-add", "--url", "https://ex.fr", "--user", "alice", "--pass-stdin",
                                      entree=b"perso-secours"), 0)
        cle = self.m.cles_perso_en_clair()["cle_coffre_perso"]
        chemins = [l for l in self.m.serveur_git("ls-tree", "-r", "--name-only", "main").splitlines()
                   if l.startswith("perso/") and l.endswith(".age") and "/.age" not in l]
        self.assertEqual(len(chemins), 1)
        blob = subprocess.run(["/usr/bin/git", "--git-dir=" + self.m.depot_serveur, "show", "main:" + chemins[0]],
                              capture_output=True).stdout
        lecture, ecriture = os.pipe()
        os.write(ecriture, (cle + "\n").encode())
        os.close(ecriture)
        r = subprocess.run([AGE, "-d", "-i", "/dev/fd/%d" % lecture], input=blob, capture_output=True, pass_fds=(lecture,))
        os.close(lecture)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(self._valeur(r.stdout), "perso-secours")


if __name__ == "__main__":
    unittest.main()
