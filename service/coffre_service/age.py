"""En-tête age v1 et fichiers `.age-recipients` — validés SANS rien déchiffrer (API § 2).

CE QUE CE CONTRÔLE EST, ET CE QU'IL N'EST PAS
---------------------------------------------
age n'authentifie pas l'expéditeur et une stanza X25519 ne dit pas pour QUI elle est : ce
contrôle ne voit pas QUELLES clés, seulement COMBIEN et DE QUEL TYPE. C'est un DÉTECTEUR DE
BOGUES (une entrée chiffrée pour la mauvaise liste, une liste périmée), pas une frontière de
sécurité — la frontière, ce sont les épingles des appareils (FORMAT § 3). Il est donc STRICT :
le NOMBRE et les TYPES de stanzas doivent être exactement ceux du `.age-recipients` du magasin
(multi-ensemble : l'ordre des stanzas suit l'ordre des `-r`/`-R` du client, il ne dit rien).

Grammaire (C2SP age, ABNF) :
    header    = v1-line 1*stanza end
    v1-line   = "age-encryption.org/v1" LF
    stanza    = arg-line *full-line final-line
    arg-line  = "-> " argument *(SP argument) LF          argument = 1*VCHAR
    full-line = 64base64char LF        final-line = *63base64char LF
    end       = "--- " 43base64char LF
puis la charge utile BINAIRE : 16 octets d'aléa, puis au moins un morceau chiffré (≥ 16 octets
d'étiquette) — donc au moins 32 octets. Base64 standard SANS `=`, CANONIQUE (« decoders MUST
reject non-canonical encodings »).

Formes admises par type (C2SP age) :
    X25519   : 1 argument, 32 octets (43 car.) ; corps de 32 octets
    p256tag  : 2 arguments, étiquette de 4 octets (6 car.) et point P-256 NON compressé de 65
               octets (87 car., préfixe 0x04) ; corps de 32 octets

Destinataires (`age -R`, un par ligne, lignes vides et `#` ignorées ; `\\r\\n` toléré comme age) :
    age1…      (HRP « age »,     32 octets)                ⇒ X25519
    age1tag1…  (HRP « age1tag », point P-256 compressé 33) ⇒ p256tag
    TOUT LE RESTE EST REFUSÉ EXPLICITEMENT, avec sa raison : `age1pq1…` et `age1tagpq1…`
    (hybrides post-quantiques, types `mlkem768x25519` / `mlkem768p256tag`), les greffons
    (`age1se1…`, `age1yubikey1…` : type de stanza choisi par le greffon, inconnu ici), `ssh-…`,
    toute autre forme. Admettre l'un d'eux, c'est admettre un type de stanza que ce contrôle ne
    sait pas compter.

⚠ `rage` (et donc `pyrage`) ajoute une stanza de « graisse » à ~3 % des fichiers (notes de
version de rage 0.6.0) : un écrivain rage serait refusé PAR INTERMITTENCE. Les écrivains du
coffre emploient `age` (Go) ; l'API l'exige de fait (le contrat dit « le NOMBRE »).
"""
from __future__ import annotations

import base64
import binascii
from collections import Counter
from dataclasses import dataclass
from typing import List, Tuple

from . import bech32

LIGNE_VERSION = b"age-encryption.org/v1"
TAILLE_MAX = 64 * 1024  # FORMAT/API : un fichier d'entrée ≤ 64 Kio
CHARGE_MIN = 32  # 16 octets d'aléa + un morceau final (≥ 16 octets d'étiquette)
X25519 = "X25519"
P256TAG = "p256tag"
TYPES_ADMIS = (X25519, P256TAG)

# P-256 (SEC 2) : y² = x³ − 3x + b (mod p). Sert à refuser un destinataire `age1tag1…` dont les
# 33 octets passent la somme Bech32 sans être un point de la courbe (age le refuserait au
# chiffrement ; ici on le refuse à la cérémonie, avant qu'il n'entre dans le dépôt).
_P256_P = 2**256 - 2**224 + 2**192 + 2**96 - 1
_P256_B = 0x5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B


class AgeInvalide(ValueError):
    """Fichier age refusé ; `detail` dit pourquoi, sans rien de son contenu."""

    def __init__(self, detail: str):
        super().__init__(detail)
        self.detail = detail


class DestinatairesInvalides(ValueError):
    """Fichier `.age-recipients` refusé ; `detail` nomme la ligne et la raison."""

    def __init__(self, detail: str):
        super().__init__(detail)
        self.detail = detail


@dataclass(frozen=True)
class Stanza:
    type: str
    arguments: Tuple[str, ...]
    corps: bytes


# ── base64 canonique sans remplissage ────────────────────────────────────────────────────────
_B64 = frozenset(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/")


def b64_canonique(texte: bytes) -> bytes:
    """Décode du base64 standard SANS `=`, et refuse toute forme non canonique (bits de queue
    non nuls, longueur impossible, caractère hors alphabet, remplissage)."""
    if any(c not in _B64 for c in texte):
        raise AgeInvalide("base64 : caractère hors alphabet (ou remplissage « = »)")
    if len(texte) % 4 == 1:
        raise AgeInvalide("base64 : longueur impossible")
    try:
        brut = base64.b64decode(texte + b"=" * (-len(texte) % 4), validate=True)
    except (binascii.Error, ValueError):
        raise AgeInvalide("base64 illisible") from None
    if base64.b64encode(brut).rstrip(b"=") != texte:
        raise AgeInvalide("base64 non canonique")
    return brut


def _vchar(argument: bytes) -> bool:
    return bool(argument) and all(0x21 <= c <= 0x7E for c in argument)


# ── l'en-tête ─────────────────────────────────────────────────────────────────────────────────
def lire_entete(donnees: bytes) -> Tuple[List[Stanza], int]:
    """Analyse l'en-tête ; rend (stanzas, position du début de la charge utile). Lève AgeInvalide."""
    if not isinstance(donnees, (bytes, bytearray)):
        raise AgeInvalide("octets attendus")
    donnees = bytes(donnees)
    pos = 0

    def ligne() -> bytes:
        nonlocal pos
        fin = donnees.find(b"\n", pos)
        if fin < 0:
            raise AgeInvalide("en-tête tronqué (ligne sans fin)")
        texte = donnees[pos:fin]
        pos = fin + 1
        return texte

    if ligne() != LIGNE_VERSION:
        raise AgeInvalide("première ligne différente de « age-encryption.org/v1 » (armure ou autre format)")
    stanzas: List[Stanza] = []
    while True:
        l = ligne()
        if l.startswith(b"-> "):
            morceaux = l[3:].split(b" ")
            if not all(_vchar(m) for m in morceaux):
                raise AgeInvalide("stanza %d : argument vide ou hors VCHAR" % (len(stanzas) + 1))
            corps_b64 = b""
            while True:
                c = ligne()
                if len(c) > 64:
                    raise AgeInvalide("stanza %d : ligne de corps de plus de 64 colonnes" % (len(stanzas) + 1))
                corps_b64 += c
                if len(c) < 64:
                    break
            stanzas.append(Stanza(
                type=morceaux[0].decode("ascii"),
                arguments=tuple(m.decode("ascii") for m in morceaux[1:]),
                corps=b64_canonique(corps_b64),
            ))
        elif l.startswith(b"--- "):
            mac = l[4:]
            if len(mac) != 43 or len(b64_canonique(mac)) != 32:
                raise AgeInvalide("ligne « --- » : MAC de 32 octets (43 caractères) attendu")
            break
        else:
            raise AgeInvalide("ligne d'en-tête inattendue après la stanza %d" % len(stanzas))
    if not stanzas:
        raise AgeInvalide("aucune stanza")
    return stanzas, pos


def _forme_stanza(i: int, s: Stanza) -> None:
    """La forme exacte d'une stanza d'un type admis (arité, longueurs)."""
    def arg(k: int, octets: int) -> bytes:
        brut = b64_canonique(s.arguments[k].encode("ascii"))
        if len(brut) != octets:
            raise AgeInvalide("stanza %d (%s) : argument %d de %d octets au lieu de %d" % (i, s.type, k + 1, len(brut), octets))
        return brut

    if s.type == X25519:
        if len(s.arguments) != 1:
            raise AgeInvalide("stanza %d (X25519) : %d argument(s) au lieu de 1" % (i, len(s.arguments)))
        arg(0, 32)
    elif s.type == P256TAG:
        if len(s.arguments) != 2:
            raise AgeInvalide("stanza %d (p256tag) : %d argument(s) au lieu de 2" % (i, len(s.arguments)))
        arg(0, 4)
        point = arg(1, 65)
        if point[0] != 0x04:
            raise AgeInvalide("stanza %d (p256tag) : point encapsulé non « non compressé » (0x04)" % i)
        if not _sur_p256_non_compresse(point):
            # Un point hors de la courbe ne se déchiffre jamais : accepté, il ferait d'une écriture
            # « réussie » une version illisible (revue Codex du 2026-09-28).
            raise AgeInvalide("stanza %d (p256tag) : point encapsulé hors de la courbe P-256" % i)
    else:
        raise AgeInvalide("stanza %d : type « %s » non admis" % (i, s.type[:32]))
    if len(s.corps) != 32:
        raise AgeInvalide("stanza %d (%s) : corps de %d octets au lieu de 32" % (i, s.type, len(s.corps)))


def verifier_fichier(donnees: bytes, attendus: "Counter[str] | None") -> List[Stanza]:
    """Valide un fichier age COMPLET. `attendus` : le multi-ensemble des types de stanzas exigé
    (celui du `.age-recipients` du magasin) ; None = tout type ADMIS, au moins une stanza
    (fichiers `cles/*.age`, chiffrés pour des destinataires hors de tout `.age-recipients`).
    Ne regarde jamais la charge utile au-delà de sa longueur."""
    if len(donnees) > TAILLE_MAX:
        raise AgeInvalide("fichier de %d octets, au-delà de %d" % (len(donnees), TAILLE_MAX))
    stanzas, debut_charge = lire_entete(donnees)
    for i, s in enumerate(stanzas, 1):
        _forme_stanza(i, s)
    if attendus is not None:
        obtenus = Counter(s.type for s in stanzas)
        if obtenus != attendus:
            raise AgeInvalide("stanzas %s, attendues %s (liste de destinataires du magasin)"
                              % (_dire(obtenus), _dire(attendus)))
    if len(donnees) - debut_charge < CHARGE_MIN:
        raise AgeInvalide("charge utile de %d octets, au moins %d attendus" % (len(donnees) - debut_charge, CHARGE_MIN))
    return stanzas


def _dire(c: "Counter[str]") -> str:
    return "{" + ", ".join("%s×%d" % (t, n) for t, n in sorted(c.items())) + "}"


# ── les destinataires ─────────────────────────────────────────────────────────────────────────
def _sur_p256(point: bytes) -> bool:
    x = int.from_bytes(point[1:], "big")
    if x >= _P256_P:
        return False
    y2 = (pow(x, 3, _P256_P) - 3 * x + _P256_B) % _P256_P
    return y2 == 0 or pow(y2, (_P256_P - 1) // 2, _P256_P) == 1


def _sur_p256_non_compresse(point: bytes) -> bool:
    """0x04 ‖ x ‖ y (65 octets), x et y réduits, y² = x³ − 3x + b (mod p). Le cofacteur de P-256
    vaut 1 : tout point de la courbe est dans le groupe."""
    if len(point) != 65 or point[0] != 0x04:
        return False
    x, y = int.from_bytes(point[1:33], "big"), int.from_bytes(point[33:], "big")
    if x >= _P256_P or y >= _P256_P:
        return False
    return (y * y - (pow(x, 3, _P256_P) - 3 * x + _P256_B)) % _P256_P == 0


def type_de_destinataire(ligne: str) -> str:
    """Le type de stanza qu'age produira pour ce destinataire. Lève DestinatairesInvalides."""
    if ligne.startswith("ssh-") or ligne.startswith("ecdsa-"):
        raise DestinatairesInvalides("destinataire ssh non admis (stanza ssh-*, que ce service ne compte pas)")
    try:
        hrp, octets = bech32.decoder(ligne)
    except bech32.Bech32Invalide as e:
        raise DestinatairesInvalides("destinataire illisible (Bech32 : %s)" % e) from None
    if hrp == "age":
        if len(octets) != 32:
            raise DestinatairesInvalides("destinataire X25519 de %d octets au lieu de 32" % len(octets))
        return X25519
    if hrp == "age1tag":
        if len(octets) != 33 or octets[0] not in (2, 3) or not _sur_p256(octets):
            raise DestinatairesInvalides("destinataire age1tag1 : point P-256 compressé invalide")
        return P256TAG
    if hrp == "age1pq":
        raise DestinatairesInvalides("destinataire hybride post-quantique age1pq1 non admis en phase 1")
    if hrp == "age1tagpq":
        raise DestinatairesInvalides("destinataire matériel post-quantique age1tagpq1 non admis en phase 1")
    if hrp.startswith("age1"):
        raise DestinatairesInvalides("destinataire de greffon « %s » non admis (type de stanza inconnu ici)" % hrp[4:][:32])
    raise DestinatairesInvalides("forme de destinataire inconnue (partie humaine « %s »)" % hrp[:32])


def lire_destinataires(contenu: bytes) -> List[str]:
    """Rend la liste des types de stanzas (un par destinataire, dans l'ordre du fichier).
    Lève DestinatairesInvalides : fichier non ASCII, destinataire refusé, doublon, liste vide."""
    try:
        texte = contenu.decode("ascii")
    except UnicodeDecodeError:
        raise DestinatairesInvalides("fichier non ASCII") from None
    types: List[str] = []
    vus = set()
    for n, ligne in enumerate(texte.split("\n"), 1):
        if ligne.endswith("\r"):
            ligne = ligne[:-1]
        if ligne == "" or ligne.startswith("#"):
            continue
        try:
            t = type_de_destinataire(ligne)
        except DestinatairesInvalides as e:
            raise DestinatairesInvalides("ligne %d : %s" % (n, e.detail)) from None
        cle = ligne.lower()
        if cle in vus:
            raise DestinatairesInvalides("ligne %d : destinataire en double" % n)
        vus.add(cle)
        types.append(t)
    if not types:
        raise DestinatairesInvalides("aucun destinataire")
    return types


def attendus_pour(contenu_destinataires: bytes) -> "Counter[str]":
    return Counter(lire_destinataires(contenu_destinataires))
