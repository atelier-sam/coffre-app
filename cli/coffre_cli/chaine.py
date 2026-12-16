"""Chaîne `precedent` (FORMAT § 6.5, § 7) : ce que l'écrivain pose, ce que le lecteur exige.

Écrivain : `precedent` = l'empreinte que le chemin porte à la tête ; s'il n'y est plus, la dernière
empreinte avant sa suppression ; sinon `absent`. Un déplacement pose EXPLICITEMENT l'empreinte de
l'ancienne version et `precedent_id`.

Lecteur, à CHAQUE lecture :
1. la version lue est celle que git dit introduite en dernier à ce chemin ;
2. son `precedent` scellé = ce que l'historique git dit du maillon précédent (modification,
   recréation après suppression, ou déplacement — et alors le MÊME commit doit supprimer
   l'origine avec cette empreinte : un déplacement non atomique est un faux) ;
3. ANTI-REJEU : la version lue n'apparaît qu'UNE fois dans l'historique du chemin. Un blob age
   n'est jamais réémis à l'identique (clé éphémère aléatoire), donc un blob répété est une
   ancienne version remise en place. Sans ce contrôle, un serveur compromis qui rejoue DEUX
   anciennes versions à la suite (a0 puis b1) passe le seul contrôle du maillon : le
   `precedent` de b1 est bien a0. Le contrôle 3 le ferme sans déchiffrer tout l'historique.
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional

from .codes import INTEGRITE, ErreurCoffre
from .gitoutil import Enregistrement, Git

_ID_CHEMIN = re.compile(r"(?:perso|infra|serveur)/[0-9a-f]{2}/([0-9a-f]{32})\.age")


def id_du_chemin(chemin: str) -> Optional[str]:
    m = _ID_CHEMIN.fullmatch(chemin)
    return m.group(1) if m else None


def precedent_pour_ecriture(git: Git, commit: Optional[str], chemin: str) -> str:
    """Le `precedent` d'une NOUVELLE version de `chemin` posée sur `commit` (hors déplacement)."""
    if commit is None:
        return "absent"
    b = git.blob(commit, chemin)
    if b:
        return b
    hist = git.historique(commit, chemin)
    if hist:
        if hist[0].statut != "D":
            raise ErreurCoffre(INTEGRITE, "historique incohérent pour %s" % chemin)
        return hist[0].ancien
    return "absent"


def _attendu(git: Git, hist: List[Enregistrement], champs: Dict) -> str:
    e0 = hist[0]
    if e0.statut == "M":
        return e0.ancien
    pid = champs.get("precedent_id")
    if pid:
        for d in git.diff_commit(e0.commit):
            if d.statut == "D" and id_du_chemin(d.chemin) == pid:
                return d.ancien
        raise ErreurCoffre(INTEGRITE, "déplacement sans suppression de l'origine dans le même commit")
    if len(hist) > 1:
        if hist[1].statut != "D":
            raise ErreurCoffre(INTEGRITE, "historique incohérent (création sur un chemin vivant)")
        return hist[1].ancien
    return "absent"


def verifier(git: Git, commit: str, chemin: str, blob: str, champs: Dict) -> None:
    """Contrôles 1 à 3 pour la version `blob` lue à `chemin` au `commit`. Lève ErreurCoffre(8)."""
    hist = git.historique(commit, chemin)
    if not hist or hist[0].statut not in ("A", "M") or hist[0].nouveau != blob:
        raise ErreurCoffre(INTEGRITE, "historique git incohérent avec la version lue")
    if any(e.nouveau == blob for e in hist[1:]):
        raise ErreurCoffre(INTEGRITE, "version REJOUÉE (déjà présente plus tôt dans l'historique)")
    if champs.get("precedent") != _attendu(git, hist, champs):
        raise ErreurCoffre(INTEGRITE, "chaîne rompue (precedent ≠ version précédente)")


def verifier_en_attente(git: Git, commit: str, chemin: str, blob: str, champs: Dict) -> None:
    """Une écriture ACQUITTÉE que le clone n'a pas encore reçue : sa base doit être `commit`."""
    hist = git.historique(commit, chemin)
    if any(e.nouveau == blob for e in hist):
        raise ErreurCoffre(INTEGRITE, "écriture en attente déjà présente dans l'historique")
    if champs.get("precedent_id"):
        return  # déplacement : `precedent` a été vérifié contre l'origine au moment d'écrire
    if champs.get("precedent") != precedent_pour_ecriture(git, commit, chemin):
        raise ErreurCoffre(INTEGRITE, "écriture en attente incohérente avec le clone")
