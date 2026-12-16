"""REMPLIR DANS CHROME : les comptes du site d'une page, puis le couple d'un de ces comptes (docs/securite/remplissage-chrome.md).

Deux commandes pour Coffre.app, une demande JSON sur l'entrée standard, une réponse JSON sur la sortie :
- `site-comptes` : {"cadres": [origine du document, ses parents…]} → {"site", "comptes": [{id, identifiant, hote, exact}]}, sans
  aucune valeur ;
- `site-remplir` : la même, plus "id" → {"identifiant", "mot_de_passe"}. L'appartenance du compte au site est REJUGÉE ici :
  un identifiant envoyé seul, ou gardé d'une autre page, ne rend rien.

Une page refusée (autre schéma, cadre d'un autre site) sort en code 2, et l'extension se tait."""
from __future__ import annotations

import json
from typing import Dict, List, Tuple

import coffre_identite as ci
from coffre_identite import sites

from . import cache, commandes, lectures
from .codes import ABSENT, USAGE, ErreurCoffre
from .contexte import Contexte, avertir
from .depot import Lecteur

COMPTES_MAX = 25
CADRES_MAX = 16


def _demande(texte: str, cles: Tuple[str, ...]) -> Dict:
    try:
        d = json.loads(texte)
        if set(d) != set(cles) or not all(isinstance(o, str) for o in d["cadres"]) or not 1 <= len(d["cadres"]) <= CADRES_MAX:
            raise ValueError
    except (ValueError, TypeError, KeyError):
        raise ErreurCoffre(USAGE, "demande illisible") from None  # jamais répétée : elle vient d'une page
    return d


def _du_site(ctx: Contexte, lecteur: Lecteur, page: sites.Page) -> List[Dict]:
    trouves = []
    for cle, m in cache.perso(ctx, lecteur).items():
        if m.get("type") != "site" or not m.get("a_valeur"):
            continue
        force = sites.correspond(page, m.get("hotes") or [m["site"]], m.get("url", ""))
        if force:
            trouves.append({"id": cle.split("/", 1)[1], "identifiant": m.get("login_original", ""), "hote": m["site"],
                            "exact": force == sites.EXACT})
    return sorted(trouves, key=lambda c: (not c["exact"], c["identifiant"].lower(), c["hote"]))


def comptes(texte: str) -> int:
    page = sites.page_du_cadre(_demande(texte, ("cadres",))["cadres"])
    ctx = Contexte()
    ctx.preparer_lecture()
    commandes.ecrire_json({"site": page.site,
                           "comptes": _du_site(ctx, Lecteur(ctx, objet_perso="comptes d'un site"), page)[:COMPTES_MAX]})
    return 0


def remplir(texte: str) -> int:
    d = _demande(texte, ("cadres", "id"))
    page, id_ = sites.page_du_cadre(d["cadres"]), commandes._id(d["id"])
    ctx = Contexte()
    ctx.preparer_lecture()
    lecteur = Lecteur(ctx, objet_perso="mot de passe du compte %s…" % id_[:8])
    if not any(c["id"] == id_ for c in _du_site(ctx, lecteur, page)):
        avertir("ce compte n'est pas celui de ce site")
        return ABSENT
    champs = lecteur.lire("perso", id_)
    if champs is None:
        return ABSENT
    # L'entrée relue fait foi, pas le cache : c'est elle qui porte le sceau.
    urls = champs.get("url") or []
    if not sites.correspond(page, cache._hotes(urls, champs["site"]), urls[0] if urls else ""):
        avertir("ce compte n'est pas celui de ce site")
        return ABSENT
    commandes.ecrire_json({"identifiant": champs.get("login-original") or champs.get("login", ""),
                           "mot_de_passe": ci.sortie_lecture(champs["valeur"])[:-1].decode("utf-8")})
    lectures.noter(ctx, id_, "remplissage", programme="Chrome")
    return 0
