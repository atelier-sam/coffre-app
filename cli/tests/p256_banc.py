"""FAUX Secure Enclave de banc : ECDSA P-256 en Python pur, pour les BANCS seulement.

Rôle : produire, depuis un scalaire jetable, une signature BRUTE `r‖s` de 64 octets comme le fait CryptoKit
(`P256.Signing.PrivateKey.signature(for:)` = ECDSA sur SHA-256 de la donnée), afin d'éprouver
`coffre_cli.signatures.enveloppe` contre `ssh-keygen -Y verify`. Le code de production N'EN CONTIENT PAS (DT1 :
l'arithmétique de courbe écrite à la main est un vérificateur qui ouvre quand il se trompe ; ici elle ne sert
qu'à fabriquer des entrées, et `ssh-keygen` juge).

Pas à temps constant, nonce choisi par l'appelant (pour figer des cas limites), aucune clé réelle : jamais
utilisé hors des bancs. Les constantes sont contrôlées au chargement (G sur la courbe, n·G = infini) : une
faute de recopie fait échouer le banc au lieu de signer de travers.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import struct
from typing import Optional, Tuple

P = 0xFFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF
N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
A = P - 3
B = 0x5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B
G = (0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296,
     0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5)

Point = Optional[Tuple[int, int]]  # None = point à l'infini


def _ajouter(p: Point, q: Point) -> Point:
    if p is None:
        return q
    if q is None:
        return p
    (x1, y1), (x2, y2) = p, q
    if x1 == x2 and (y1 + y2) % P == 0:
        return None
    if p == q:
        lam = (3 * x1 * x1 + A) * pow(2 * y1, -1, P) % P
    else:
        lam = (y2 - y1) * pow(x2 - x1, -1, P) % P
    x3 = (lam * lam - x1 - x2) % P
    return (x3, (lam * (x1 - x3) - y1) % P)


def multiplier(k: int, p: Point = G) -> Point:
    resultat: Point = None
    ajout = p
    while k:
        if k & 1:
            resultat = _ajouter(resultat, ajout)
        ajout = _ajouter(ajout, ajout)
        k >>= 1
    return resultat


assert (G[1] * G[1] - (G[0] ** 3 + A * G[0] + B)) % P == 0, "P-256 : G hors de la courbe (constante mal recopiée)"
assert multiplier(N) is None, "P-256 : n·G n'est pas l'infini (n mal recopié)"


def _chaine(octets: bytes) -> bytes:
    return struct.pack(">I", len(octets)) + octets


def cle_publique_ssh(d: int) -> str:
    """La clé publique de scalaire `d` au format OpenSSH `ecdsa-sha2-nistp256 <base64>`, sans commentaire."""
    x, y = multiplier(d)
    point = b"\x04" + x.to_bytes(32, "big") + y.to_bytes(32, "big")
    blob = _chaine(b"ecdsa-sha2-nistp256") + _chaine(b"nistp256") + _chaine(point)
    return "ecdsa-sha2-nistp256 " + base64.b64encode(blob).decode("ascii")


def nonce(d: int, donnee: bytes, compteur: int = 0) -> int:
    """Nonce déterministe de banc (HMAC), PAS le RFC 6979 : il rend les bancs reproductibles, rien de plus."""
    brut = hmac.new(d.to_bytes(32, "big"), donnee + struct.pack(">I", compteur), hashlib.sha256).digest()
    return int.from_bytes(brut, "big") % (N - 1) + 1


def signer_brut(d: int, donnee: bytes, k: Optional[int] = None) -> bytes:
    """Signature ECDSA `r‖s` (64 octets) de `donnee` (hachée par SHA-256, comme CryptoKit), nonce `k`."""
    e = int.from_bytes(hashlib.sha256(donnee).digest(), "big")
    compteur = 0
    while True:
        kk = k if k is not None else nonce(d, donnee, compteur)
        r = multiplier(kk)[0] % N
        s = pow(kk, -1, N) * (e + r * d) % N
        if r and s:
            return r.to_bytes(32, "big") + s.to_bytes(32, "big")
        if k is not None:
            raise ValueError("nonce imposé : r ou s nul")
        compteur += 1
