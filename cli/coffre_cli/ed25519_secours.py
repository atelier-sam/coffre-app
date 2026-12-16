"""Ed25519 (RFC 8032 § 5.1) en Python pur : la clé publique et la signature de l'AUTORITÉ DE SECOURS.

Pourquoi ici et pas une bibliothèque (stack pre-flight de la phase P0) : l'autorité de secours est
dérivée de la clé papier (docs/secours.md § 4) et doit se refaire avec ce qu'on a sous la main le
jour où le Mac n'existe plus. Le Python système (3.9) n'a pas `cryptography` ; OpenSSH sait
signer et vérifier mais exige une clé PRIVÉE posée sur disque, ce que la règle « la graine ne
touche jamais le disque » interdit. Reste l'arithmétique : ~80 lignes d'entiers, vérifiées contre
les cinq vecteurs de la RFC 8032 § 7.1 (cli/tests/vecteurs/rfc8032.json) et contre
`ssh-keygen -Y verify` (cli/tests/test_secours_ed25519.py).

⚠ LIMITES, dites une fois pour toutes :
- ce code n'est PAS à temps constant (entiers Python, branches sur les bits du scalaire) : il sert
  à une opération manuelle, hors ligne, sur la machine de l'utilisateur, jamais à un service exposé ;
- l'effacement de la graine est « au mieux » : les `int` et `bytes` intermédiaires de Python ne
  s'effacent pas. L'appelant efface ce qu'il PEUT (le `bytearray` qu'il possède).

Aucune dépendance hors bibliothèque standard ; compatible Python 3.9.
"""
from __future__ import annotations

import hashlib
from typing import Optional, Tuple

_P = 2 ** 255 - 19
_Q = 2 ** 252 + 27742317777372353535851937790883648493  # ordre du sous-groupe premier
_D = -121665 * pow(121666, _P - 2, _P) % _P
_RACINE_MOINS_UN = pow(2, (_P - 1) // 4, _P)

Point = Tuple[int, int, int, int]  # coordonnées étendues (X, Y, Z, T)


def _inverse(x: int) -> int:
    return pow(x, _P - 2, _P)


def _additionner(a: Point, b: Point) -> Point:
    # Formules d'addition unifiées de la RFC 8032 § 5.1.4 (complètes sur Ed25519 : le doublement et
    # le point neutre passent par les mêmes lignes).
    aa = (a[1] - a[0]) * (b[1] - b[0]) % _P
    bb = (a[1] + a[0]) * (b[1] + b[0]) % _P
    cc = 2 * a[3] * b[3] * _D % _P
    dd = 2 * a[2] * b[2] % _P
    e, f, g, h = bb - aa, dd - cc, dd + cc, bb + aa
    return (e * f % _P, g * h % _P, f * g % _P, e * h % _P)


def _multiplier(s: int, p: Point) -> Point:
    q: Point = (0, 1, 1, 0)  # élément neutre
    while s > 0:
        if s & 1:
            q = _additionner(q, p)
        p = _additionner(p, p)
        s >>= 1
    return q


def _egaux(a: Point, b: Point) -> bool:
    return (a[0] * b[2] - b[0] * a[2]) % _P == 0 and (a[1] * b[2] - b[1] * a[2]) % _P == 0


def _recuperer_x(y: int, signe: int) -> Optional[int]:
    if y >= _P:
        return None
    x2 = (y * y - 1) * _inverse(_D * y * y + 1) % _P
    if x2 == 0:
        return None if signe else 0
    x = pow(x2, (_P + 3) // 8, _P)
    if (x * x - x2) % _P != 0:
        x = x * _RACINE_MOINS_UN % _P
    if (x * x - x2) % _P != 0:
        return None
    if (x & 1) != signe:
        x = _P - x
    return x


def _base() -> Point:
    y = 4 * _inverse(5) % _P
    x = _recuperer_x(y, 0)
    assert x is not None
    return (x, y, 1, x * y % _P)


_G = _base()


def _comprimer(p: Point) -> bytes:
    zinv = _inverse(p[2])
    x, y = p[0] * zinv % _P, p[1] * zinv % _P
    return (y | ((x & 1) << 255)).to_bytes(32, "little")


def _decomprimer(octets: bytes) -> Optional[Point]:
    if len(octets) != 32:
        return None
    y = int.from_bytes(octets, "little")
    signe, y = y >> 255, y & ((1 << 255) - 1)
    x = _recuperer_x(y, signe)
    return None if x is None else (x, y, 1, x * y % _P)


def _sha512_mod_q(*morceaux: bytes) -> int:
    h = hashlib.sha512()
    for m in morceaux:
        h.update(m)
    return int.from_bytes(h.digest(), "little") % _Q


def _developper(graine: bytes) -> Tuple[int, bytes]:
    if len(graine) != 32:
        raise ValueError("graine de 32 octets attendue")
    h = hashlib.sha512(bytes(graine)).digest()
    a = int.from_bytes(h[:32], "little")
    a &= (1 << 254) - 8
    a |= 1 << 254
    return a, h[32:]


def cle_publique(graine: bytes) -> bytes:
    """La clé publique (32 octets) de la graine (32 octets) — RFC 8032 § 5.1.5."""
    a, _ = _developper(graine)
    return _comprimer(_multiplier(a, _G))


def signer(graine: bytes, message: bytes) -> bytes:
    """La signature (64 octets, R ‖ S) de `message` — RFC 8032 § 5.1.6. Déterministe."""
    a, prefixe = _developper(graine)
    pub = _comprimer(_multiplier(a, _G))
    r = _sha512_mod_q(prefixe, bytes(message))
    r_comprime = _comprimer(_multiplier(r, _G))
    h = _sha512_mod_q(r_comprime, pub, bytes(message))
    s = (r + h * a) % _Q
    return r_comprime + s.to_bytes(32, "little")


def verifier(publique: bytes, message: bytes, signature: bytes) -> bool:
    """Vrai si `signature` est valide pour `message` sous `publique` — RFC 8032 § 5.1.7.

    Rend Faux (jamais une exception) pour toute entrée mal formée : clé ou R qui ne se
    décompressent pas, S ≥ l (malléabilité), longueurs fausses."""
    if len(publique) != 32 or len(signature) != 64:
        return False
    a = _decomprimer(bytes(publique))
    r = _decomprimer(bytes(signature[:32]))
    if a is None or r is None:
        return False
    s = int.from_bytes(signature[32:], "little")
    if s >= _Q:
        return False
    h = _sha512_mod_q(bytes(signature[:32]), bytes(publique), bytes(message))
    return _egaux(_multiplier(s, _G), _additionner(r, _multiplier(h, a)))
