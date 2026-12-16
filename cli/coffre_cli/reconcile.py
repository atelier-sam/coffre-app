"""`coffre reconcile --chrome-profile <dossier> --target perso` : Chrome EN DIRECT contre le coffre.

Contrat JSON du Dashboard (`ReconcileReport`) gardé : `{ok, target, counts{identical, different,
onlyChrome, onlyCoffre, chromeTotal, coffreTotal}, different[], onlyChrome[], onlyCoffre[]}`,
chaque liste en `{name, username, url}` — JAMAIS un mot de passe. Sans `--importer-stdin`, lecture seule.

L'appariement est celui du coffre (identité canonique `hôte|identifiant`, puis alias des lignes
`url:`), jamais la sous-chaîne de l'ancien outil (I2). La cible `pro` est coupée (R2) : les
connexions de sites vivent en perso. L'export CSV est retiré (lecture directe seulement).
"""
from __future__ import annotations

import json
import os
import sys
from typing import Dict, List

import coffre_identite as ci

from . import cache, chrome
from .codes import USAGE, ErreurCoffre
from .contexte import Contexte
from .depot import Lecteur


def _sortir(obj: Dict, code: int) -> int:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    return code


def main(argv: List[str]) -> int:
    from .principal import _options
    try:
        opts, _ = _options(argv, ("--chrome-profile", "--target", "--csv"), ("--importer-stdin",))
    except ErreurCoffre as e:
        return _sortir({"ok": False, "error": e.message}, USAGE)
    if "--csv" in opts:
        return _sortir({"ok": False, "error": "export CSV retiré : --chrome-profile (lecture directe)"}, USAGE)
    if opts.get("--target") != "perso":
        return _sortir({"ok": False, "error": "cible « pro » coupée (R2) : --target perso"}, USAGE)
    profil = opts.get("--chrome-profile")
    if not profil:
        return _sortir({"ok": False, "error": "--chrome-profile requis"}, USAGE)
    base = os.environ.get("COFFRE_CHROME_BASE") or os.path.join(
        os.path.expanduser("~"), "Library", "Application Support", "Google", "Chrome")
    try:
        rangees = chrome.lire_profil(os.path.join(base, profil), _source_cle())
    except chrome.ErreurChrome as e:
        return _sortir({"ok": False, "error": str(e)}, 1)
    ctx = Contexte()
    try:
        if "--importer-stdin" in opts:
            from .principal import lire_stdin
            return _sortir(importer(ctx, rangees, lire_stdin()), 0)
        return _sortir(comparer(ctx, rangees), 0)
    except ErreurCoffre as e:
        return _sortir({"ok": False, "error": e.message}, e.code)


def _source_cle():
    commande = os.environ.get("COFFRE_CHROME_CLE_CMD")
    if not commande:
        return chrome.safe_storage_trousseau

    def lire() -> bytes:
        import shlex
        import subprocess
        r = subprocess.run(shlex.split(commande), capture_output=True, timeout=60)
        if r.returncode != 0:
            raise chrome.ErreurChrome("source de clé Chrome en échec")
        return r.stdout.strip()
    return lire


def importer(ctx: Contexte, rangees: List[Dict], texte: str) -> Dict:
    """Range les comptes CHOISIS (`{"comptes": [{"url", "username"}]}`, des noms) avec le mot de passe que Chrome a maintenant.
    L'appelant ne voit ni ne fournit aucune valeur ; un compte que Chrome n'a plus est refusé, jamais deviné."""
    from . import commandes
    try:
        choisis = [(c["url"], c["username"]) for c in json.loads(texte)["comptes"]]
    except (ValueError, KeyError, TypeError):
        choisis = []
    if not choisis or not all(isinstance(x, str) for c in choisis for x in c):
        raise ErreurCoffre(USAGE, 'import : {"comptes": [{"url", "username"}]} attendu sur l\'entrée standard')
    connus = {(r["url"], r["username"]): r["password"] for r in rangees if not r["ignore"] and r["password"]}
    absents = [c for c in dict.fromkeys(choisis) if c not in connus]
    bons = [{"url": u, "username": i, "password": connus[(u, i)]} for u, i in dict.fromkeys(choisis) if (u, i) in connus]
    r = commandes.importer_sites(ctx, bons) if bons else {"importes": 0, "inchanges": 0, "refuses": []}
    r["refuses"] += [{"url": u, "username": i, "error": "Chrome ne l'a plus"} for u, i in absents]
    return dict(r, ok=True)


def comparer(ctx: Contexte, rangees: List[Dict]) -> Dict:
    ctx.preparer_lecture()
    lecteur = Lecteur(ctx, objet_perso="audit Chrome (reconcile)")
    meta = cache.perso(ctx, lecteur)
    sites = {cle.split("/", 1)[1]: m for cle, m in meta.items() if m.get("type") == "site"}
    k_id = ctx.cles_perso(lecteur.objet_perso).famille.k_id
    identiques, differents, seulement_chrome, vus = 0, [], [], set()
    total_chrome = 0
    for r in rangees:
        if r["ignore"] or not r["password"]:
            continue
        total_chrome += 1
        entree = {"name": r["url"], "username": r["username"], "url": r["url"]}
        try:
            hote, login, canon = ci.canon_site(r["url"], r["username"])
        except ci.ErreurIdentite:
            seulement_chrome.append(entree)
            continue
        id_ = ci.identifiant(k_id, "site", canon)
        if id_ not in sites:
            alias = [i for i, m in sites.items() if m.get("login") == login and hote in (m.get("hotes") or [])]
            id_ = alias[0] if len(alias) == 1 else None
        if id_ is None:
            seulement_chrome.append(entree)
            continue
        vus.add(id_)
        champs = lecteur.lire("perso", id_)
        if champs is not None and champs["valeur"] == r["password"]:
            identiques += 1
        else:
            differents.append(entree)
    seulement_coffre = [{"name": m["site"], "username": m.get("login_original", ""), "url": m.get("url", "")}
                        for i, m in sites.items() if i not in vus]
    return {"ok": True, "target": "perso",
            "counts": {"identical": identiques, "different": len(differents), "onlyChrome": len(seulement_chrome),
                       "onlyCoffre": len(seulement_coffre), "chromeTotal": total_chrome, "coffreTotal": len(sites)},
            "different": differents, "onlyChrome": seulement_chrome, "onlyCoffre": seulement_coffre}
