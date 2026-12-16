"""Signatures du coffre : enrobage de `ssh-keygen -Y verify|sign` et fabrication de l'enveloppe SSHSIG.

Stack pre-flight (mesuré, audit-avant § 4) : le vérificateur de TOUT le chantier est `ssh-keygen -Y verify`
(OpenSSH). Aucune arithmétique de courbe ici : un ECDSA écrit à la main ouvre quand il se trompe (il accepte du
faux), alors qu'OpenSSH n'ouvre que si OpenSSH se trompe. Ce module est donc un ENROBAGE, pas un vérificateur :

- `verifier` : une ligne `allowed_signers` à UNE clé, `namespaces="<espace>"` ET `-n <espace>`, le message sur
  l'entrée standard (jamais dans argv), un dossier temporaire 0700 supprimé en sortie ;
- `enveloppe` : fabrique l'enveloppe SSHSIG depuis une signature BRUTE (P-256 : `r‖s`, 64 octets), parce que
  Coffre.app ne signe que des OCTETS (revue I12) : une seule implémentation d'enveloppe, testée ici contre
  `ssh-keygen`, au lieu d'une seconde en Swift sans mutation possible ;
- `signer` : `ssh-keygen -Y sign` avec une clé dont l'APPELANT a déjà le fichier (clé ssh d'un appareil) ;
  aucune graine ni clé de secours n'y passe (docs/secours.md : la graine ne touche jamais le disque).

Politique d'échec, la seule qui compte : un vérificateur ABSENT, inutilisable, tué, hors délai ou dont la
sortie n'est pas celle d'un succès d'OpenSSH fait REFUSER avec le code 10 (VerificateurAbsent). Jamais « passe ».
Une signature fausse est un 8 (INTEGRITE). Les deux sont des exceptions : aucune fonction ne rend `False`,
donc aucun appelant ne peut oublier de tester un booléen.
"""
from __future__ import annotations

import base64
import hashlib
import os
import re
import shutil
import struct
import tempfile
from typing import Optional, Sequence, Tuple

from .codes import INTEGRITE, USAGE, VERIFICATEUR_ABSENT, ErreurCoffre
from .processus import lancer

# Espaces de noms SSHSIG, ensemble FERMÉ, un par usage (FORMAT § 11.1) : une signature faite pour un usage
# n'est jamais valable pour un autre.
ESPACES = ("coffre-demande", "coffre-registre", "coffre-transition", "coffre-secours")

# Forme FERMÉE d'une clé publique du coffre : `<type> <base64>`, sans commentaire. `fullmatch`, jamais `$` :
# `$` accepterait un saut de ligne final, donc une seconde ligne d'`allowed_signers` (injection d'options).
RX_CLE_PUBLIQUE = re.compile(r"(ssh-ed25519|ecdsa-sha2-nistp256) [A-Za-z0-9+/]+={0,2}")
# Nom d'une autorité ou d'un appareil (FORMAT § 11.2) : sert de « principal » dans `allowed_signers`.
RX_NOM = re.compile(r"[a-z][a-z0-9-]{0,30}[a-z0-9]")

# Ordre du groupe P-256 : r et s d'une signature valide sont dans [1, N-1].
ORDRE_P256 = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551

BORNE = 20.0  # secondes ; un ssh-keygen qui ne répond pas refuse (code 10)
TAILLE_MAX_SIGNATURE = 16 * 1024
# PATH fixe pour LOCALISER ssh-keygen : celui de l'utilisateur est une surface (un `ssh-keygen` posé devant).
_CHEMINS = "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"
_ENV = {"PATH": "/usr/bin:/bin", "LC_ALL": "C"}


class VerificateurAbsent(ErreurCoffre):
    """`ssh-keygen` introuvable, inutilisable, tué, hors délai, ou à la sortie inattendue : REFUS (code 10)."""

    def __init__(self, message: str) -> None:
        super().__init__(VERIFICATEUR_ABSENT, message)


class SignatureFausse(ErreurCoffre):
    """La signature ne vérifie pas (message, clé, espace de noms, hachage, longueur ou enveloppe altérés) : code 8."""

    def __init__(self, message: str) -> None:
        super().__init__(INTEGRITE, message)


# ── encodages SSH ─────────────────────────────────────────────────────────────────────────────────────


def _chaine(octets: bytes) -> bytes:
    return struct.pack(">I", len(octets)) + octets


def _mpint(n: int) -> bytes:
    """Entier SSH : grand-boutiste minimal, un octet 0 devant si le bit de poids fort est levé, zéro = vide."""
    if n < 0:
        raise ValueError("mpint : entier négatif")
    if n == 0:
        return b""
    octets = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return (b"\x00" + octets) if octets[0] & 0x80 else octets


def _lire_chaine(blob: bytes, position: int) -> Tuple[bytes, int]:
    if position + 4 > len(blob):
        raise ValueError("chaîne SSH tronquée")
    (n,) = struct.unpack(">I", blob[position:position + 4])
    fin = position + 4 + n
    if fin > len(blob):
        raise ValueError("chaîne SSH tronquée")
    return blob[position + 4:fin], fin


# ── clés publiques ────────────────────────────────────────────────────────────────────────────────────


def decomposer_cle_publique(cle: str) -> Tuple[str, bytes]:
    """Valide la forme fermée d'une clé publique OpenSSH et rend `(type, blob)`.

    Refuse tout ce qu'`allowed_signers` interpréterait autrement (saut de ligne, options, commentaire), un
    base64 non canonique, un blob dont le type interne diffère, une longueur de point ou de clé fausse.
    """
    if not isinstance(cle, str) or not RX_CLE_PUBLIQUE.fullmatch(cle):
        raise ErreurCoffre(USAGE, "clé publique hors de la forme « <ssh-ed25519|ecdsa-sha2-nistp256> <base64> »")
    try:
        # Dans le `try` : la forme est DÉJÀ garantie par la regex, mais si quelqu'un l'assouplit, un écart de
        # forme reste un refus d'usage (code 2), jamais une ValueError qui s'échappe de la CLI.
        type_, b64 = cle.split(" ")
        blob = base64.b64decode(b64, validate=True)
        interne, position = _lire_chaine(blob, 0)
        if base64.b64encode(blob).decode("ascii") != b64 or interne.decode("ascii") != type_:
            raise ValueError("base64 non canonique ou type interne différent")
        if type_ == "ssh-ed25519":
            cle32, position = _lire_chaine(blob, position)
            if len(cle32) != 32:
                raise ValueError("clé ed25519 de longueur fausse")
        else:
            courbe, position = _lire_chaine(blob, position)
            point, position = _lire_chaine(blob, position)
            if courbe != b"nistp256" or len(point) != 65 or point[0] != 4:
                raise ValueError("point P-256 non décompressé ou courbe fausse")
        if position != len(blob):
            raise ValueError("octets en trop")
    except (ValueError, UnicodeDecodeError) as e:
        raise ErreurCoffre(USAGE, "clé publique illisible : %s" % e) from None
    return type_, blob


# ── enveloppe SSHSIG ──────────────────────────────────────────────────────────────────────────────────


def _verifier_espace(espace: str) -> None:
    if espace not in ESPACES:
        raise ErreurCoffre(USAGE, "espace de noms inconnu : %r (admis : %s)" % (espace, ", ".join(ESPACES)))


def donnee_a_signer(espace: str, message: bytes) -> bytes:
    """Les octets que la clé signe réellement (PROTOCOL.sshsig) : le message n'est signé que par son SHA-512.

    C'est CELA que Coffre.app reçoit et signe (la CLI le lui passe) ; la clé, elle, y applique son propre hachage
    (P-256 : SHA-256, ed25519 : intégré), comme `ssh-keygen -Y sign` le fait.
    """
    _verifier_espace(espace)
    condensat = hashlib.sha512(bytes(message)).digest()
    return b"SSHSIG" + _chaine(espace.encode("ascii")) + _chaine(b"") + _chaine(b"sha512") + _chaine(condensat)


def _signature_ssh(type_: str, brut: bytes) -> bytes:
    """Le champ « signature » de l'enveloppe depuis la signature BRUTE de 64 octets."""
    if not isinstance(brut, (bytes, bytearray)) or len(brut) != 64:
        raise ErreurCoffre(USAGE, "signature brute : 64 octets attendus")
    brut = bytes(brut)
    if type_ == "ssh-ed25519":
        return _chaine(b"ssh-ed25519") + _chaine(brut)
    r, s = int.from_bytes(brut[:32], "big"), int.from_bytes(brut[32:], "big")
    if not (1 <= r < ORDRE_P256 and 1 <= s < ORDRE_P256):
        raise ErreurCoffre(USAGE, "signature brute P-256 : r ou s hors de [1, n-1]")
    return _chaine(b"ecdsa-sha2-nistp256") + _chaine(_chaine(_mpint(r)) + _chaine(_mpint(s)))


def _armer(corps: bytes) -> bytes:
    b64 = base64.b64encode(corps).decode("ascii")
    lignes = [b64[i:i + 70] for i in range(0, len(b64), 70)]
    return ("-----BEGIN SSH SIGNATURE-----\n" + "\n".join(lignes) + "\n-----END SSH SIGNATURE-----\n").encode("ascii")


def enveloppe(cle_publique: str, espace: str, brut: bytes) -> bytes:
    """Enveloppe SSHSIG armée depuis une signature BRUTE de `donnee_a_signer(espace, message)`.

    NE VÉRIFIE PAS la signature : voir `enveloppe_verifiee`, qui est ce qu'un appelant doit employer.
    """
    _verifier_espace(espace)
    type_, blob = decomposer_cle_publique(cle_publique)
    corps = (b"SSHSIG" + struct.pack(">I", 1) + _chaine(blob) + _chaine(espace.encode("ascii")) + _chaine(b"")
             + _chaine(b"sha512") + _chaine(_signature_ssh(type_, brut)))
    return _armer(corps)


def enveloppe_verifiee(message: bytes, cle_publique: str, espace: str, brut: bytes, **options) -> bytes:
    """Fabrique l'enveloppe PUIS la vérifie avec `ssh-keygen` : une signature brute fausse ne sort jamais d'ici."""
    env = enveloppe(cle_publique, espace, brut)
    verifier(message, env, cle_publique, espace, **options)
    return env


# ── ssh-keygen ────────────────────────────────────────────────────────────────────────────────────────


def _localiser(ssh_keygen: Optional[str]) -> str:
    chemin = ssh_keygen if ssh_keygen else shutil.which("ssh-keygen", path=_CHEMINS)
    if not chemin or not os.path.isfile(chemin) or not os.access(chemin, os.X_OK):
        raise VerificateurAbsent("ssh-keygen introuvable : aucune signature ne peut être vérifiée, REFUS")
    return chemin


localiser = _localiser  # le même ssh-keygen pour fabriquer une clé d'appareil que pour vérifier une signature


def _ecrire_prive(chemin: str, octets: bytes) -> None:
    descripteur = os.open(chemin, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descripteur, "wb") as f:
        f.write(octets)


def _derniere_ligne(octets: bytes) -> str:
    lignes = [l.strip() for l in octets.decode("utf-8", "replace").splitlines() if l.strip()]
    return (lignes[-1] if lignes else "")[:160]


def verifier(message: bytes, signature: bytes, cle_publique: str, espace: str, *, nom: str = "autorite",
             ssh_keygen: Optional[str] = None, borne: float = BORNE) -> None:
    """Rend `None` si et seulement si `ssh-keygen -Y verify` accepte `signature` pour `message`, `cle_publique`, `espace`.

    Lève `SignatureFausse` (code 8) si la signature est fausse ; `VerificateurAbsent` (code 10) si le
    vérificateur ne peut pas conclure ; `ErreurCoffre(USAGE)` si l'appel est mal formé. Jamais de booléen.
    """
    _verifier_espace(espace)
    decomposer_cle_publique(cle_publique)
    if not isinstance(nom, str) or not RX_NOM.fullmatch(nom):
        raise ErreurCoffre(USAGE, "nom d'autorité hors de la forme [a-z][a-z0-9-]{1,31}")
    if not isinstance(message, (bytes, bytearray)):
        raise ErreurCoffre(USAGE, "le message à vérifier est des octets")
    if not isinstance(signature, (bytes, bytearray)) or not signature:
        raise SignatureFausse("signature absente ou vide")
    if len(signature) > TAILLE_MAX_SIGNATURE:
        raise SignatureFausse("signature de plus de %d Kio" % (TAILLE_MAX_SIGNATURE // 1024))
    chemin = _localiser(ssh_keygen)
    dossier = tempfile.mkdtemp(prefix="coffre-sig-")  # 0700 : ni la clé ni la signature ne sont des secrets, mais autant
    try:
        fichier_signature = os.path.join(dossier, "signature")
        fichier_signataires = os.path.join(dossier, "allowed_signers")
        _ecrire_prive(fichier_signature, bytes(signature))
        _ecrire_prive(fichier_signataires, ('%s namespaces="%s" %s\n' % (nom, espace, cle_publique)).encode("ascii"))
        r = lancer(
            [chemin, "-Y", "verify", "-f", fichier_signataires, "-I", nom, "-n", espace, "-s", fichier_signature],
            entree=bytes(message), borne=borne, env=dict(_ENV, HOME=dossier), cwd=dossier,
        )
    finally:
        shutil.rmtree(dossier, ignore_errors=True)
    if r.borne_atteinte:
        raise VerificateurAbsent("ssh-keygen n'a pas répondu en %g s : REFUS" % borne)
    if r.code == 127 or r.code < 0:
        raise VerificateurAbsent("ssh-keygen inutilisable (code %d) : REFUS" % r.code)
    if r.code != 0:
        raise SignatureFausse("signature fausse pour l'espace %s (%s)" % (espace, _derniere_ligne(r.erreur) or "ssh-keygen refuse"))
    # Un succès d'OpenSSH se reconnaît : un programme qui rend 0 sans le dire n'est pas un vérificateur.
    attendu = ('Good "%s" signature for %s with ' % (espace, nom)).encode("ascii")
    if not r.sortie.startswith(attendu):
        raise VerificateurAbsent("ssh-keygen a rendu 0 sans l'attestation d'OpenSSH : REFUS")


def verifier_parmi(message: bytes, signature: bytes, candidats: Sequence[Tuple[str, str, str]], **options) -> str:
    """Nom du premier candidat `(nom, cle_publique, espace)` dont la signature vérifie ; `SignatureFausse` sinon.

    Un `VerificateurAbsent` interrompt TOUT : essayer les autres candidats avec un vérificateur inutilisable
    ne prouverait rien. L'espace de noms est celui de CHAQUE candidat (FORMAT § 11.1 : portée `*` ou limitée).
    """
    if not candidats:
        raise SignatureFausse("aucune autorité candidate")
    for nom, cle, espace in candidats:
        try:
            verifier(message, signature, cle, espace, nom=nom, **options)
            return nom
        except SignatureFausse:
            continue
    raise SignatureFausse("aucune des %d autorité(s) n'a signé" % len(candidats))


def signer(message: bytes, fichier_cle: str, espace: str, *, ssh_keygen: Optional[str] = None,
           borne: float = BORNE) -> bytes:
    """`ssh-keygen -Y sign -f <fichier_cle> -n <espace>` : message sur l'entrée standard, enveloppe sur la sortie.

    `fichier_cle` est une clé que l'appelant POSSÈDE déjà sur disque (la clé ssh d'un appareil, qui prouve sa
    possession dans `coffre-demande`). Une clé chiffrée par phrase de passe échoue au lieu de demander : le
    sous-processus n'a pas de terminal.
    """
    _verifier_espace(espace)
    if not isinstance(fichier_cle, str) or not os.path.isfile(fichier_cle):
        raise ErreurCoffre(USAGE, "fichier de clé introuvable")
    chemin = _localiser(ssh_keygen)
    dossier = tempfile.mkdtemp(prefix="coffre-sig-")
    try:
        r = lancer([chemin, "-Y", "sign", "-f", fichier_cle, "-n", espace], entree=bytes(message), borne=borne,
                   env=dict(_ENV, HOME=dossier), cwd=dossier)
    finally:
        shutil.rmtree(dossier, ignore_errors=True)
    if r.borne_atteinte or r.code == 127 or r.code < 0:
        raise VerificateurAbsent("ssh-keygen inutilisable pour signer (code %d) : REFUS" % r.code)
    if r.code != 0 or not r.sortie.startswith(b"-----BEGIN SSH SIGNATURE-----\n"):
        raise ErreurCoffre(USAGE, "ssh-keygen n'a pas signé (%s)" % (_derniere_ligne(r.erreur) or "code %d" % r.code))
    return r.sortie
