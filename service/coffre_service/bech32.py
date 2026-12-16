"""Décodage Bech32 (BIP 173), tel que l'emploie age pour ses destinataires.

Pourquoi le recoder ici : le service n'a AUCUNE dépendance cryptographique (il ne déchiffre rien),
et il lui faut seulement savoir, d'une ligne de `.age-recipients`, QUEL type de stanza age
produira pour elle. Le type se lit dans la partie humaine (HRP) : `age` ⇒ X25519, `age1tag` ⇒
p256tag. Or `age1tag1…`, `age1pq1…`, `age1tagpq1…` et les greffons (`age1se1…`,
`age1yubikey1…`) COMMENCENT TOUS par `age1` : un test de préfixe les confondrait. Le seul moyen
sûr est de décoder : la HRP est tout ce qui précède le DERNIER `1` (le jeu de données de Bech32
exclut `1`, `b`, `i`, `o`).

Règles (C2SP age, « Bech32 strings can only be all uppercase or all lowercase, but the checksum
is always computed over the lowercase string ») : Bech32 d'origine (constante 1, PAS Bech32m),
sans la borne de 90 caractères de BIP 173 (les destinataires post-quantiques la dépassent).
"""
from __future__ import annotations

from typing import List, Tuple

JEU = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"
_VALEUR = {c: i for i, c in enumerate(JEU)}
_GENERATEUR = (0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3)


class Bech32Invalide(ValueError):
    """Chaîne qui n'est pas du Bech32 valide (casse mêlée, caractère hors jeu, somme fausse…)."""


def _polymod(valeurs: List[int]) -> int:
    chk = 1
    for v in valeurs:
        haut = chk >> 25
        chk = ((chk & 0x1FFFFFF) << 5) ^ v
        for i in range(5):
            if (haut >> i) & 1:
                chk ^= _GENERATEUR[i]
    return chk


def _etendre_hrp(hrp: str) -> List[int]:
    return [ord(c) >> 5 for c in hrp] + [0] + [ord(c) & 31 for c in hrp]


def _convertir_5_vers_8(donnees: List[int]) -> bytes:
    """Regroupe des mots de 5 bits en octets ; le bourrage final doit être NUL et < 5 bits
    (sinon deux chaînes différentes décoderaient vers les mêmes octets)."""
    acc = 0
    bits = 0
    sortie = bytearray()
    for valeur in donnees:
        acc = (acc << 5) | valeur
        bits += 5
        while bits >= 8:
            bits -= 8
            sortie.append((acc >> bits) & 0xFF)
    if bits >= 5 or (acc & ((1 << bits) - 1)):
        raise Bech32Invalide("bourrage final non nul ou trop long")
    return bytes(sortie)


def decoder(chaine: str) -> Tuple[str, bytes]:
    """Rend (hrp en minuscules, octets). Lève Bech32Invalide."""
    if not chaine or any(not (33 <= ord(c) <= 126) for c in chaine):
        raise Bech32Invalide("caractère hors de l'ASCII imprimable (espace compris)")
    if chaine.lower() != chaine and chaine.upper() != chaine:
        raise Bech32Invalide("casse mêlée")
    chaine = chaine.lower()
    pos = chaine.rfind("1")
    if pos < 1:
        raise Bech32Invalide("séparateur « 1 » absent ou partie humaine vide")
    if pos + 7 > len(chaine):
        raise Bech32Invalide("partie de données plus courte que la somme de contrôle")
    hrp = chaine[:pos]
    try:
        donnees = [_VALEUR[c] for c in chaine[pos + 1:]]
    except KeyError as e:
        raise Bech32Invalide("caractère hors du jeu Bech32 : %r" % e.args[0]) from None
    if _polymod(_etendre_hrp(hrp) + donnees) != 1:
        raise Bech32Invalide("somme de contrôle fausse")
    return hrp, _convertir_5_vers_8(donnees[:-6])


def encoder(hrp: str, octets: bytes) -> str:
    """Pour les bancs : fabrique un destinataire (le service n'en écrit jamais)."""
    acc = 0
    bits = 0
    mots: List[int] = []
    for o in octets:
        acc = (acc << 8) | o
        bits += 8
        while bits >= 5:
            bits -= 5
            mots.append((acc >> bits) & 31)
    if bits:
        mots.append((acc << (5 - bits)) & 31)
    pm = _polymod(_etendre_hrp(hrp) + mots + [0] * 6) ^ 1
    somme = [(pm >> 5 * (5 - i)) & 31 for i in range(6)]
    return hrp + "1" + "".join(JEU[m] for m in mots + somme)
