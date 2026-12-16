"""MÊME SITE ? La règle unique qui dit si un compte du coffre peut être proposé à une page (docs/securite/remplissage-chrome.md).

Entrée : l'ORIGINE que le navigateur certifie (`https://accounts.exemple.fr`), jamais une adresse écrite par la page, et les
hôtes canoniques d'un compte (`hote_canonique`). Aucune ressemblance, aucune sous-chaîne : l'égalité d'un hôte ou celle d'un
domaine enregistrable selon la liste publique des suffixes.
"""
from __future__ import annotations

import functools
import ipaddress
import os
import re
from dataclasses import dataclass
from typing import FrozenSet, Iterable, List, Optional

from . import ErreurIdentite, hote_canonique

_ORIGINE = re.compile(r"(https?)://([^/?#\\@\s]+)")
# Les noms qui ne sortent pas de la maison : là, un port désigne un service, et « le même domaine » ne veut rien dire.
_LOCAUX = ("local", "lan", "internal", "localhost", "home.arpa")
EXACT, DOMAINE = 2, 1


@functools.lru_cache(maxsize=1)
def _regles() -> FrozenSet[str]:
    with open(os.path.join(os.path.dirname(__file__), "_vendor", "suffixes.txt"), encoding="utf-8") as f:
        return frozenset(l.strip() for l in f if l.strip() and not l.startswith("#"))


def _nu(hote: str) -> str:
    """L'hôte canonique sans son port."""
    if hote.startswith("["):
        return hote[: hote.index("]") + 1]
    return hote.partition(":")[0]


def domaine(hote: str) -> Optional[str]:
    """Le domaine enregistrable d'un hôte canonique (« accounts.exemple.co.uk » → « exemple.co.uk ») ; None quand il n'y en a
    pas : adresse IP, nom sans point, nom de la maison, ou suffixe public nu (« github.io »)."""
    nu = _nu(hote)
    if nu.startswith("["):
        return None
    try:
        ipaddress.ip_address(nu)
        return None
    except ValueError:
        pass
    e = nu.split(".")
    if len(e) < 2 or any(nu == l or nu.endswith("." + l) for l in _LOCAUX):
        return None
    regles, longueur = _regles(), 1  # à défaut de règle, la dernière étiquette est le suffixe (« * »)
    for i in range(len(e)):
        fin = ".".join(e[i:])
        if "!" + fin in regles:
            longueur = len(e) - i - 1
            break
        if fin in regles or (i + 1 < len(e) and "*." + ".".join(e[i + 1:]) in regles):
            longueur = len(e) - i
            break
    return ".".join(e[-longueur - 1:]) if len(e) > longueur else None


@dataclass(frozen=True)
class Page:
    hote: str                 # canonique, port compris
    domaine: Optional[str]
    chiffree: bool

    @property
    def site(self) -> str:
        """Ce que l'utilisateur approuve : le domaine, ou l'hôte exact quand il n'y a pas de domaine."""
        return self.domaine or self.hote


def page(origine: str) -> Page:
    """L'origine d'un document. Refusée (ErreurIdentite) : opaque (« null »), autre schéma, ou nom public sans chiffrement."""
    m = _ORIGINE.fullmatch(origine or "")
    if not m:
        raise ErreurIdentite("origine de page refusée")
    h = hote_canonique(origine)
    d = domaine(h)
    if m.group(1) == "http" and (d is not None or h.partition(":")[0] in _regles()):
        raise ErreurIdentite("page non chiffrée sur un nom public")
    return Page(h, d, m.group(1) == "https")


def page_du_cadre(origines: List[str]) -> Page:
    """Le document qui demande, puis TOUS ses parents jusqu'à la page : un seul étranger dans la chaîne et rien n'est servi."""
    if not origines:
        raise ErreurIdentite("origine de page manquante")
    pages = [page(o) for o in origines]
    if any(p.site != pages[0].site for p in pages):
        raise ErreurIdentite("cadre d'un autre site")
    return pages[0]


def correspond(p: Page, hotes: Iterable[str], url: str = "") -> int:
    """EXACT, DOMAINE ou 0. `url` : l'adresse rangée, pour ne jamais rendre en clair un compte rangé en https."""
    hotes = list(hotes)
    if not p.chiffree and url.strip().lower().startswith("https:"):
        return 0
    if p.hote in hotes:
        return EXACT
    if p.domaine is not None and any(domaine(h) == p.domaine for h in hotes if not h.startswith(("android:", "ios:"))):
        return DOMAINE
    return 0
