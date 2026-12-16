"""Cache local des MÉTADONNÉES (noms, jamais une valeur secrète), incrémental depuis git.

Pourquoi : les noms ne vivent que DANS les fichiers chiffrés. Lister (`coffre`, `coffre <svc>`,
`logins`, `find`, la recherche d'alias de `site-add`) sans cache déchiffrerait tout le magasin à
chaque appel. Le cache retient, par entrée, son empreinte et ses métadonnées VÉRIFIÉES (sceau,
id) ; à chaque usage, seuls les chemins changés depuis son commit sont relus.

Ce qu'il contient, et pourquoi c'est borné :
- infra/serveur : type, service, champ, dates, auteur, « a une valeur », et la valeur des seuls
  champs COMPAGNONS (email, user, username, url, *_user, *_url…) dont `logins --target pro` a
  besoin pour l'identifiant et l'URL affichés — URL masquée (userinfo entier retiré) ;
- infra/serveur encore : la MARQUE de la valeur (HMAC sous k_secret, voir `marque`), pour reconnaître une clé déjà
  rangée sans relire tout le magasin ;
- perso : hôte, login, hôtes des lignes `url:` (pour la recherche « une entrée couvre-t-elle
  déjà cet hôte + ce login ? »), première URL masquée, nom des notes.
Chiffré : `cache-infra.age` pour la clé fichier infra, `cache-perso.age` pour la clé de coffre
perso. Les écritures en attente (R16) n'y figurent pas : elles concernent les VALEURS.

Chaque entrée lue pour le cache l'est avec la chaîne COMPLÈTE (maillon `precedent` et anti-rejeu,
chaine.verifier), comme une lecture de valeur : sans elle, une ancienne version rejouée à la tête
par un serveur compromis s'affichait dans `logins` sans alarme — seule la lecture de sa valeur
l'attrapait (revue Codex de d5838c8). Le format passe à 2 : un cache construit sans ce contrôle
n'est jamais réutilisé, il est reconstruit (et chaque entrée revérifiée).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Dict, List, Tuple

import coffre_identite as ci

from .codes import ErreurCoffre
from .contexte import MAGASINS_PERIMETRABLES, Contexte, magasins_secrets
from .depot import Lecteur
from .etat import ecrire_atomique

_CHEMIN_ENTREE = re.compile(r"(perso|infra|serveur)/([0-9a-f]{2})/([0-9a-f]{32})\.age")
COMPAGNON = re.compile(r"^(email|user|username|url)$|_(user|url|username|email)$", re.I)
_USERINFO = re.compile(r"^([A-Za-z][A-Za-z0-9+.-]*://)[^/@\s]+@")
PARALLELISME = 8
FORMAT = 2  # 2 : entrées vérifiées chaîne comprise (un cache de format 1 ne l'a pas été)
FORMAT_SECRETS = 3  # 3 : avec la marque des valeurs. Le cache perso reste au 2 : le reconstruire relirait tous les comptes.
MARQUE_MIN = 16  # en dessous, ce n'est pas une clé : deux services peuvent avoir le même identifiant ou le même code court


def marque(k: bytes, champ: str, valeur: str) -> str:
    """De quoi dire « c'est la même valeur » sans garder la valeur : un HMAC sous une clé du coffre, inutilisable sans elle.
    Vide pour ce qui se répète sans être un doublon (adresse, identifiant, valeur courte)."""
    v = valeur.strip()
    if len(v) < MARQUE_MIN or COMPAGNON.search(champ):
        return ""
    return hmac.new(k, b"coffre/marque-de-valeur\0" + v.encode("utf-8"), hashlib.sha256).hexdigest()


def masquer_url(url: str) -> str:
    """Le userinfo ENTIER (tout entre `://` et `@`), quelle que soit sa forme (mémoire « un
    masque qui suppose une forme laisse passer les autres »)."""
    return _USERINFO.sub(r"\1<masqué>@", url or "")


def _hotes(urls: List[str], site: str) -> List[str]:
    hotes = {site}
    for u in urls:
        try:
            hotes.add(ci.hote_canonique(u))
        except ci.ErreurIdentite:
            pass
    return sorted(hotes)


def meta_secret(champs: Dict) -> Dict:
    m = {"type": "secret", "service": champs["service"], "champ": champs["champ"],
         "a_valeur": champs.get("valeur", "") != "", "modifie": champs.get("modifie"),
         "provenance": champs.get("modifie-provenance"), "ecrit": champs.get("ecrit"),
         "auteur": champs.get("auteur")}
    if COMPAGNON.search(champs["champ"]):
        m["compagnon"] = masquer_url(champs.get("valeur", "").rstrip("\r\n"))
    return m


def meta_perso(champs: Dict) -> Dict:
    base = {"type": champs["type"], "a_valeur": champs.get("valeur", "") != "",
            "modifie": champs.get("modifie"), "provenance": champs.get("modifie-provenance"),
            "ecrit": champs.get("ecrit"), "auteur": champs.get("auteur")}
    if champs["type"] == "site":
        urls = champs.get("url") or []
        base.update(site=champs["site"], login=champs.get("login", ""),
                    login_original=champs.get("login-original") or champs.get("login", ""),
                    hotes=_hotes(urls, champs["site"]), url=masquer_url(urls[0]) if urls else "")
    else:
        base.update(nom=champs["nom"], nom_original=champs.get("nom-original") or champs["nom"])
    return base


class Cache:
    def __init__(self, ctx: Contexte, lecteur: Lecteur, magasins: Tuple[str, ...], fichier: str,
                 extraire: Callable[[Dict], Dict], chiffrer: Callable[[bytes], bytes],
                 dechiffrer: Callable[[bytes], bytes], format_: int = FORMAT) -> None:
        self.ctx, self.lecteur, self.magasins, self.fichier = ctx, lecteur, magasins, fichier
        self.extraire, self.chiffrer, self.dechiffrer, self.format = extraire, chiffrer, dechiffrer, format_

    def _charger(self) -> Dict:
        try:
            with open(self.fichier, "rb") as f:
                d = json.loads(self.dechiffrer(f.read()).decode("utf-8"))
            if d.get("format") == self.format and isinstance(d.get("entrees"), dict):
                return d
        except (OSError, ValueError, ErreurCoffre):
            pass  # absent, illisible ou d'un autre format : reconstruit depuis git, rien n'est perdu
        return {"format": self.format, "commit": None, "entrees": {}}

    def entrees(self) -> Dict[str, Dict]:
        commit = self.lecteur.commit
        d = self._charger()
        if d["commit"] == commit:
            return d["entrees"]
        prefixes = [m + "/" for m in self.magasins]
        a_lire: List[Tuple[str, str, str, str]] = []  # (clé, magasin, id, empreinte)
        ancien = d["commit"]
        if ancien and self.ctx.git.objet_existe(ancien) and self.ctx.git.est_ancetre(ancien, commit):
            entrees = d["entrees"]
            for e in self.ctx.git.changements(ancien, commit, prefixes):
                m = _CHEMIN_ENTREE.fullmatch(e.chemin)
                if not m:
                    continue
                cle = "%s/%s" % (m.group(1), m.group(3))
                if e.statut == "D":
                    entrees.pop(cle, None)
                else:
                    a_lire.append((cle, m.group(1), m.group(3), e.nouveau))
        else:
            entrees = {}
            for chemin, sha in self.ctx.git.arbre(commit, prefixes).items():
                m = _CHEMIN_ENTREE.fullmatch(chemin)
                if m:
                    a_lire.append(("%s/%s" % (m.group(1), m.group(3)), m.group(1), m.group(3), sha))
        if a_lire:
            for m in {x[1] for x in a_lire}:  # clés chargées AVANT les fils d'exécution
                self.lecteur.famille(m)

            def lire(x):
                champs = self.lecteur.lire_version(x[1], x[2], x[3], chaine_complete=True)
                meta = self.extraire(champs)
                meta["blob"] = x[3]
                return x[0], meta

            with ThreadPoolExecutor(max_workers=PARALLELISME) as pool:
                for cle, meta in pool.map(lire, a_lire):
                    entrees[cle] = meta
        nouveau = {"format": self.format, "commit": commit, "entrees": entrees}
        ecrire_atomique(self.fichier, self.chiffrer(json.dumps(nouveau, sort_keys=True).encode("utf-8")))
        return entrees


def secrets(ctx: Contexte, lecteur: Lecteur) -> Dict[str, Dict]:
    """Métadonnées d'infra et de serveur (lisibles sans interaction), bornées au PÉRIMÈTRE du processus (`--magasin`,
    revue AVAL R2) : un périmètre restreint a SON fichier (`cache-infra-<magasin>.age`), jamais le cache des deux
    magasins filtré après coup — le cache complet contient des noms que ce processus n'a pas le droit de voir."""
    cle = ctx.config.cle_infra
    magasins = magasins_secrets()
    nom = "cache-infra.age" if magasins == MAGASINS_PERIMETRABLES else "cache-infra-%s.age" % "-".join(magasins)
    return Cache(ctx, lecteur, magasins, ctx.config.chemin_etat(nom),
                 lambda c: dict(meta_secret(c), marque=marque(ctx.cles_secret().k_id, c["champ"], c.get("valeur", ""))),
                 lambda b: ctx.age.chiffrer_pour_fichier_identite(b, cle),
                 lambda b: ctx.age.dechiffrer_fichier(b, cle), FORMAT_SECRETS).entrees()


def meme_valeur(ctx: Contexte, lecteur: Lecteur, champ: str, valeur: str) -> List[Tuple[str, str]]:
    """Les (service, champ) qui portent déjà cette valeur, dans le périmètre du processus."""
    m = marque(ctx.cles_secret().k_id, champ, valeur)
    if not m:
        return []
    return sorted((e["service"], e["champ"]) for e in secrets(ctx, lecteur).values()
                  if hmac.compare_digest(e.get("marque", ""), m))


def perso(ctx: Contexte, lecteur: Lecteur) -> Dict[str, Dict]:
    """Métadonnées perso : exige la clé de coffre perso (déjà déballée par l'appelant)."""
    ident = ctx.cles_perso(lecteur.objet_perso).identite
    return Cache(ctx, lecteur, ("perso",), ctx.config.chemin_etat("cache-perso.age"), meta_perso,
                 lambda b: ctx.age.chiffrer_pour_identite(b, ident),
                 lambda b: ctx.age.dechiffrer_memoire(b, ident)).entrees()


def services(entrees: Dict[str, Dict]) -> Dict[str, Dict[str, Tuple[str, Dict]]]:
    """{service: {champ: (id, méta)}}"""
    sortie: Dict[str, Dict[str, Tuple[str, Dict]]] = {}
    for cle, meta in entrees.items():
        if meta.get("type") == "secret":
            sortie.setdefault(meta["service"], {})[meta["champ"]] = (cle.split("/", 1)[1], meta)
    return sortie


def supprimer_caches(ctx: Contexte) -> List[str]:
    retires = []
    for nom in ("cache-infra.age", "cache-infra-infra.age", "cache-infra-serveur.age", "cache-perso.age"):
        p = ctx.config.chemin_etat(nom)
        if os.path.exists(p):
            os.unlink(p)
            retires.append(nom)
    return retires
