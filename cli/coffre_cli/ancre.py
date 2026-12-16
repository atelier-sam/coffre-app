"""Ancre d'autorités et code de comparaison d'une demande d'accès (docs/FORMAT.md § 11.6).

Deux empreintes courtes, DEUX rôles qu'il ne faut pas confondre (revue C2) :

- l'ANCRE (100 bits) est la confiance. Elle couvre `cles/autorites.json`, vient de Coffre.app par
  un canal que le serveur ne contrôle pas, et un appareil neuf REFUSE toute autre liste d'autorités.
  Demander l'ancre au guichet du serveur reviendrait à demander à l'adversaire de se présenter ;
- le CODE (40 bits) est une aide : deux demandes simultanées ne se confondent pas à l'écran. 40 bits
  ne résistent pas à un adversaire qui cherche une collision, donc il ne remplace JAMAIS l'ancre.
  Il couvre pourtant l'empreinte des autorités reçues : un écart d'autorités fait un écart de code.

Pas de dépendance hors stdlib. Les formules ne sont pas recalculées « à peu près » ailleurs : Coffre.app
(Swift) suit FORMAT.md § 11.6 et les vecteurs figés de `cli/tests/test_ancre.py`.
"""
from __future__ import annotations

import hashlib
import hmac
import re

from .codes import USAGE, ErreurCoffre
from .signatures import RX_CLE_PUBLIQUE

# Alphabet de Crockford : pas de I, L, O, U (lisibles à la voix et sur papier). Un caractère de plus ne
# change pas la sécurité, il change la façon dont l'humain recopie : c'est le seul critère.
ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
DOMAINE_ANCRE = b"coffre/v1/ancre"
DOMAINE_CODE = b"coffre/v1/code"
LONGUEUR_ANCRE = 20  # 100 bits
LONGUEUR_CODE = 8  # 40 bits

# Formes FERMÉES des trois champs du code : la concaténation `ssh ‖ age ‖ nonce` n'est sans ambiguïté
# que parce qu'ils ne peuvent pas se prêter des caractères (FORMAT § 11.6). `fullmatch`, jamais `match`
# avec `$` : `$` accepterait un saut de ligne final.
RX_AGE = re.compile(r"age1[023456789acdefghjklmnpqrstuvwxyz]{58}")
RX_NONCE = re.compile(r"[0-9a-f]{32}")

# Saisie tolérante (une personne recopie) : ces substitutions sont celles de Crockford.
_LECTURE = str.maketrans({"O": "0", "I": "1", "L": "1"})


def base32(octets: bytes, caracteres: int) -> str:
    """Les `caracteres` premiers caractères Crockford de `octets`, bits de poids fort d'abord, sans remplissage."""
    if not isinstance(octets, (bytes, bytearray)) or caracteres < 1 or caracteres * 5 > len(octets) * 8:
        raise ValueError("base32 : longueur demandée hors des bits disponibles")
    valeur = int.from_bytes(octets, "big")
    total = len(octets) * 8
    sortie = []
    for i in range(caracteres):
        decalage = total - 5 * (i + 1)
        sortie.append(ALPHABET[(valeur >> decalage) & 31])
    return "".join(sortie)


def ancre(autorites: bytes) -> str:
    """Ancre des autorités : base32(SHA-256("coffre/v1/ancre" ‖ octets de cles/autorites.json))[0:20]."""
    if not isinstance(autorites, (bytes, bytearray)) or not autorites:
        raise ErreurCoffre(USAGE, "ancre : les octets de cles/autorites.json sont requis")
    return base32(hashlib.sha256(DOMAINE_ANCRE + bytes(autorites)).digest(), LONGUEUR_ANCRE)


def code(ssh: str, age: str, nonce: str, autorites: bytes) -> str:
    """Code de comparaison : base32(SHA-256("coffre/v1/code" ‖ ssh ‖ age ‖ nonce ‖ SHA-256(autorites reçues)))[0:8].

    Refuse toute entrée hors de sa forme fermée : c'est ce qui rend la concaténation sans ambiguïté.
    """
    if not (isinstance(ssh, str) and RX_CLE_PUBLIQUE.fullmatch(ssh)):
        raise ErreurCoffre(USAGE, "code : clé ssh hors de la forme « <type> <base64> »")
    if not (isinstance(age, str) and RX_AGE.fullmatch(age)):
        raise ErreurCoffre(USAGE, "code : destinataire age hors de la forme age1 + 58 caractères")
    if not (isinstance(nonce, str) and RX_NONCE.fullmatch(nonce)):
        raise ErreurCoffre(USAGE, "code : nonce hors de la forme 32 hexadécimaux minuscules")
    if not isinstance(autorites, (bytes, bytearray)) or not autorites:
        raise ErreurCoffre(USAGE, "code : les octets de cles/autorites.json reçus sont requis")
    empreinte_autorites = hashlib.sha256(bytes(autorites)).digest()
    entree = DOMAINE_CODE + ssh.encode("ascii") + age.encode("ascii") + nonce.encode("ascii") + empreinte_autorites
    return base32(hashlib.sha256(entree).digest(), LONGUEUR_CODE)


def normaliser(saisie: str) -> str:
    """Forme canonique d'une ancre ou d'un code saisis : majuscules, sans espaces ni `-`, O->0, I et L->1."""
    if not isinstance(saisie, str):
        return ""
    sans_separateur = re.sub(r"[\s-]", "", saisie).upper()
    return sans_separateur.translate(_LECTURE)


def egales(a: str, b: str) -> bool:
    """Comparaison de deux ancres ou codes après normalisation, à temps constant. Une chaîne vide n'égale rien."""
    na, nb = normaliser(a), normaliser(b)
    if not na or not nb or any(c not in ALPHABET for c in na + nb):
        return False
    return hmac.compare_digest(na.encode("ascii"), nb.encode("ascii"))


def grouper(valeur: str, taille: int = 4) -> str:
    """Affichage : groupes de `taille` caractères séparés par `-` (la saisie les ignore)."""
    return "-".join(valeur[i:i + taille] for i in range(0, len(valeur), taille))
