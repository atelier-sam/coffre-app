"""Historique d'une entrée : ses versions, du plus récent au plus ancien, chaîne VÉRIFIÉE.

L'historique traverse les déplacements (`precedent_id`, FORMAT § 7) : renommer un compte ne coupe
pas son passé (R11). Chaque version est vérifiée (sceau, id) et chaque maillon aussi : la
version i a pour `precedent` l'empreinte de la version i+1, la plus ancienne a `absent`.

C'est AUSSI l'anti-rejeu de `reveal --version` et de `history` (revue Codex de d5838c8, qui le
croyait absent — réfuté par test_integrite) : le `precedent` de chaque version est scellé, donc la
chaîne à partir d'une version est unique ; si un blob apparaît deux fois dans l'historique, les deux
suites qui partent de lui sont identiques et de même longueur, ce qui n'est possible qu'à la même
position. Toute répétition casse la chaîne : le seul maillon terminal est `absent`.

Un défaut d'historique est un défaut d'intégrité comme un autre : 8 ET alarme d'état (le banc du
double rejeu l'a montré : le 8 sortait, l'alarme non).

Ce que l'historique REND au Dashboard : des dates, des champs modifiés, des empreintes de
version. Jamais une ancienne valeur (`old` reste vide) : une ancienne valeur se lit une par une,
sur demande, par `reveal --version`.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Dict, List, Optional

import coffre_identite as ci

from .chaine import id_du_chemin
from .codes import INTEGRITE, ErreurCoffre
from .depot import Lecteur


def _defaut(lecteur: Lecteur, magasin: str, id_: str, message: str) -> ErreurCoffre:
    """Comme depot.Lecteur.lire_version : alarme d'état, puis 8 (l'appelant lève)."""
    lecteur.ctx.etat.lever_seule("integrite", "%s/%s… : %s" % (magasin, id_[:8], message))
    return ErreurCoffre(INTEGRITE, "intégrité : %s/%s… : %s" % (magasin, id_[:8], message))


@dataclass
class Version:
    sha: str
    magasin: str
    id: str
    champs: Dict
    commit: Optional[str]  # commit qui l'a introduite (None : écriture acquittée pas encore reçue)


def _versions_du_chemin(lecteur: Lecteur, commit: str, magasin: str, id_: str) -> List[Version]:
    chemin = ci.chemin(magasin, id_)
    sortie = []
    for e in lecteur.ctx.git.historique(commit, chemin):
        if e.statut in ("A", "M"):
            sortie.append(Version(e.nouveau, magasin, id_, lecteur.lire_version(magasin, id_, e.nouveau), e.commit))
    return sortie


def versions(lecteur: Lecteur, magasin: str, id_: str) -> List[Version]:
    git = lecteur.ctx.git
    sortie: List[Version] = []
    sha, attente = lecteur.blob(magasin, id_)
    if attente is not None and sha:
        sortie.append(Version(sha, magasin, id_, lecteur.lire_version(magasin, id_, sha), None))
    sortie += _versions_du_chemin(lecteur, lecteur.commit, magasin, id_)
    garde = 0
    while sortie and sortie[-1].champs.get("precedent_id"):
        garde += 1
        if garde > 1000:
            raise _defaut(lecteur, magasin, id_, "historique : déplacements en boucle")
        plus_ancienne = sortie[-1]
        pid = plus_ancienne.champs["precedent_id"]
        suite: List[Version] = []
        if plus_ancienne.commit is None:  # déplacement acquitté, pas encore reçu : l'origine est à la tête
            for m in ("perso", "infra", "serveur"):
                if git.blob(lecteur.commit, ci.chemin(m, pid)):
                    suite = _versions_du_chemin(lecteur, lecteur.commit, m, pid)
                    break
        else:
            origine = [d for d in git.diff_commit(plus_ancienne.commit)
                       if d.statut == "D" and id_du_chemin(d.chemin) == pid]
            if not origine:
                raise _defaut(lecteur, magasin, id_, "historique : déplacement sans origine supprimée")
            m = origine[0].chemin.split("/", 1)[0]
            suite = _versions_du_chemin(lecteur, plus_ancienne.commit + "^", m, pid)
        if not suite:
            raise _defaut(lecteur, magasin, id_, "historique : origine du déplacement introuvable")
        sortie += suite
    for i, v in enumerate(sortie):
        attendu = sortie[i + 1].sha if i + 1 < len(sortie) else "absent"
        if v.champs.get("precedent") != attendu:
            raise _defaut(lecteur, magasin, id_, "historique : chaîne rompue à la version %s" % v.sha[:12])
    return sortie


def _changements(nv: Dict, av: Dict) -> List[str]:
    t = nv.get("type")
    champs = []
    if t == "secret":
        if (nv.get("service"), nv.get("champ")) != (av.get("service"), av.get("champ")):
            champs.append("nom")
        if nv.get("valeur") != av.get("valeur"):
            champs.append(nv.get("champ", "valeur"))
    elif t == "site":
        if nv.get("valeur") != av.get("valeur"):
            champs.append("password")
        if (nv.get("login"), nv.get("login-original")) != (av.get("login"), av.get("login-original")):
            champs.append("username")
        if nv.get("url") != av.get("url") or nv.get("site") != av.get("site"):
            champs.append("url")
        if nv.get("note") != av.get("note"):
            champs.append("note")
    else:
        if nv.get("valeur") != av.get("valeur"):
            champs.append("valeur")
        if (nv.get("nom"), nv.get("nom-original")) != (av.get("nom"), av.get("nom-original")):
            champs.append("nom")
        if nv.get("note") != av.get("note"):
            champs.append("note")
    return champs or ["version"]


def lieu(champs: Dict) -> Optional[Dict]:
    """Le `lieu` scellé (JSON d'une ligne) en objet ; None s'il manque ou ne se lit pas (jamais une
    erreur : c'est une aide pour retrouver l'agent, pas une donnée d'intégrité — le sceau l'est)."""
    brut = champs.get("lieu")
    if not brut:
        return None
    try:
        d = json.loads(brut)
    except ValueError:
        return None
    return d if isinstance(d, dict) else None


def elements(vs: List[Version], moi: Optional[str] = None) -> List[Dict]:
    """Contrat JSON du Dashboard (`HistoryItem` : ts, field, old, host, src) + empreintes.

    Provenance : `auteur` est QUI a écrit cette version (le champ `auteur` du contenu, déjà scellé),
    et `par_moi` dit si c'est l'utilisateur courant (`moi`, l'auteur de CETTE machine) — pour que
    l'écran affiche « par l'utilisateur » sans deviner l'identité de l'utilisateur, et « par <agent> » sinon. `host`
    portait déjà l'auteur (rétrocompat) ; `auteur` le nomme explicitement, sans rien retirer."""
    sortie = []
    for i in range(len(vs) - 1):
        nv, av = vs[i].champs, vs[i + 1].champs
        valeur_changee = nv.get("valeur") != av.get("valeur")
        auteur = nv.get("auteur") or ""
        for champ in _changements(nv, av):
            # La date d'un changement de VALEUR est `modifie` (date réelle à la source) ; tout
            # autre changement date de l'écriture de la version.
            de_valeur = valeur_changee and champ not in ("username", "url", "note", "nom", "version")
            sortie.append({
                "ts": (nv.get("modifie") if de_valeur else None) or nv.get("ecrit") or "",
                "field": champ,
                "old": "",
                "host": auteur,
                "auteur": auteur,
                "par_moi": bool(moi) and auteur == moi,
                # POURQUOI (attribution.py) : obligatoire pour tout écrivain autre que l'utilisateur.
                "motif": nv.get("motif"),
                "lieu": lieu(nv),
                "src": (nv.get("modifie-provenance") if de_valeur else None) or "coffre",
                "version": vs[i].sha,
                "precedente": vs[i + 1].sha,
            })
    # La CRÉATION (la plus ancienne version, `precedent` = absent) est un événement, elle aussi. Sans elle,
    # toute entrée importée par une migration (une seule version) rendait une liste vide, et
    # Coffre.app disait « aucune modification » partout.
    if vs:
        premiere = vs[-1].champs
        auteur = premiere.get("auteur") or ""
        sortie.append({
            "ts": premiere.get("ecrit") or premiere.get("modifie") or "",
            "field": "creation",
            "old": "",
            "host": auteur,
            "auteur": auteur,
            "par_moi": bool(moi) and auteur == moi,
            "motif": premiere.get("motif"),
            "lieu": lieu(premiere),
            "src": premiere.get("modifie-provenance") or "coffre",
            "version": vs[-1].sha,
            "precedente": "absent",
        })
    return sortie
