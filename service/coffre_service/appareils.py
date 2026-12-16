"""Identité d'appareil : l'en-tête `X-Coffre-Appareil`, contrôlé contre `config/appareils.json`.

Format 1 (aujourd'hui, avant la cérémonie du chantier « Appareils et capacités ») :

    {"appareils": {"mac-mini": {"actif": true}}}

Format 2 (API § 7.1, DÉRIVÉ du registre signé par le synchroniseur de l'hôte, jamais édité à la main) :

    {"format": 2, "genere_par": "synchroniseur", "registre": "<sha256 hex de cles/registre.json>",
     "appareils": {"mac-mini": {"actif": true, "capacites": ["ecrire:infra", "journal", "lire:perso"]}}}

Pourquoi le service croit l'en-tête : son socket n'est joignable que par le portier (root, qui
POSE l'en-tête depuis la ligne `authorized_keys` — le client ne peut pas le choisir) et par le
service lui-même. Pourquoi il le recontrôle quand même : retirer un appareil de ce fichier (ou
`"actif": false`) le coupe À LA REQUÊTE SUIVANTE, sans redémarrage — le fichier est relu à
chaque requête (quelques octets).

Fermé par défaut, à chaque étage :
  · `actif` doit valoir EXACTEMENT `true` (le booléen) — `"true"`, `1`, absent ⇒ inactif ;
  · un nom hors forme close (`^[a-z0-9]([a-z0-9-]{0,30}[a-z0-9])?$`) ⇒ fichier refusé ;
  · fichier absent, illisible, mal formé ⇒ `ConfigurationAppareils` ⇒ 500 et AUCUNE écriture
    (on ne sert pas une décision d'accès qu'on n'a pas pu lire) ;
  · format 2 : clés FERMÉES, `genere_par` = « synchroniseur » EXIGÉ (un format 2 écrit à la main
    est refusé en bloc), capacités prises dans un ensemble fermé, tableau trié sans doublon — et
    une capacité ABSENTE vaut « aucune » (jamais « toutes ») ;
  · format 1 garde son sens : un appareil actif a TOUTES les capacités, comme avant le chantier.
Le fichier appartient à root sur l'hôte et est monté en LECTURE SEULE : le service ne peut pas
s'accorder un appareil.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, FrozenSet, Optional

from .depot import RX_APPAREIL

# FORMAT § 11.3 : l'ensemble FERMÉ des capacités. `lire:*` se joue au portier (git-upload-pack),
# `ecrire:<m>` dans le service (par opération), `journal` sur GET /v1/journal, `autoriser` pour la
# file des demandes d'accès (API § 7.4).
CAPACITES = ("autoriser", "ecrire:infra", "ecrire:perso", "ecrire:serveur", "journal",
             "lire:infra", "lire:perso", "lire:serveur")
TOUTES = frozenset(CAPACITES)
GENERE_PAR = "synchroniseur"
_RX_REGISTRE = re.compile(r"[0-9a-f]{64}")


class ConfigurationAppareils(RuntimeError):
    pass


@dataclass(frozen=True)
class Appareil:
    actif: bool
    capacites: FrozenSet[str]


def _sans_doublon(paires):
    d = {}
    for k, v in paires:
        if k in d:
            raise ValueError("clé en double")
        d[k] = v
    return d


def _fiche_format2(fiche: dict) -> Appareil:
    """Clés FERMÉES {actif, capacites}, mais FERMÉ PAR DÉFAUT : un `actif` absent vaut « inactif »,
    des `capacites` absentes valent « aucune » (jamais « toutes » — mutation « capacité absente = ouverte »)."""
    if not set(fiche) <= {"actif", "capacites"}:
        raise ConfigurationAppareils("appareils.json : fiche d'appareil de format 2 à clés fermées {actif, capacites}")
    actif = fiche.get("actif", False)
    if not isinstance(actif, bool):
        raise ConfigurationAppareils("appareils.json : « actif » doit être un booléen")
    caps = fiche.get("capacites", [])
    if not isinstance(caps, list) or not all(isinstance(c, str) for c in caps):
        raise ConfigurationAppareils("appareils.json : « capacites » doit être un tableau de chaînes")
    if any(c not in TOUTES for c in caps):
        raise ConfigurationAppareils("appareils.json : capacité hors de l'ensemble fermé")
    if caps != sorted(set(caps)):
        raise ConfigurationAppareils("appareils.json : « capacites » doit être trié et sans doublon")
    return Appareil(actif, frozenset(caps))


def charger_table(chemin: Path) -> Dict[str, Appareil]:
    """Le fichier, lu et VALIDÉ : nom → Appareil. Lève ConfigurationAppareils au moindre doute."""
    try:
        brut = Path(chemin).read_bytes()
    except OSError as e:
        raise ConfigurationAppareils("appareils.json illisible (%s)" % type(e).__name__) from None
    try:
        d = json.loads(brut.decode("utf-8"), object_pairs_hook=_sans_doublon)
    except (UnicodeDecodeError, ValueError):
        raise ConfigurationAppareils("appareils.json : JSON illisible") from None
    if not isinstance(d, dict) or not isinstance(d.get("appareils"), dict):
        raise ConfigurationAppareils("appareils.json : objet « appareils » attendu")
    # Pas de clé « format » = format 1 (l'existant). Toute autre valeur que 2 est refusée : un format
    # inconnu n'est pas lu « comme le 1 », ce serait lui prêter un sens qu'il n'a peut-être pas.
    if "format" in d:
        if type(d["format"]) is not int or d["format"] != 2:
            raise ConfigurationAppareils("appareils.json : format inconnu")
        if set(d) != {"format", "genere_par", "registre", "appareils"}:
            raise ConfigurationAppareils("appareils.json : clés fermées {format, genere_par, registre, appareils}")
        if d["genere_par"] != GENERE_PAR:
            raise ConfigurationAppareils("appareils.json : un format 2 est DÉRIVÉ par le synchroniseur, jamais écrit à la main")
        if not isinstance(d["registre"], str) or not _RX_REGISTRE.fullmatch(d["registre"]):
            raise ConfigurationAppareils("appareils.json : « registre » = sha256 hexadécimal")
    resultat: Dict[str, Appareil] = {}
    for nom, fiche in d["appareils"].items():
        if not isinstance(nom, str) or not RX_APPAREIL.fullmatch(nom):
            raise ConfigurationAppareils("appareils.json : nom d'appareil hors forme")
        if not isinstance(fiche, dict):
            raise ConfigurationAppareils("appareils.json : fiche d'appareil non objet")
        if "format" in d:
            resultat[nom] = _fiche_format2(fiche)
        else:
            resultat[nom] = Appareil(fiche.get("actif") is True, TOUTES)
    return resultat


def charger(chemin: Path) -> Dict[str, bool]:
    return {nom: a.actif for nom, a in charger_table(chemin).items()}


def droits(nom: Optional[str], chemin: Path) -> Optional[FrozenSet[str]]:
    """Les capacités de `nom`, ou None s'il n'est PAS admis (absent, inactif, nom hors forme).
    Format 1 : toutes. Format 2 : celles du fichier — une capacité absente n'est pas accordée.
    Lève ConfigurationAppareils si le fichier ne se lit pas."""
    table = charger_table(chemin)
    if not nom or RX_APPAREIL.fullmatch(nom) is None:
        return None
    fiche = table.get(nom)
    if fiche is None or not fiche.actif:
        return None
    return fiche.capacites


def appareil_admis(nom: Optional[str], chemin: Path) -> bool:
    """True si `nom` est un appareil ACTIF. Lève ConfigurationAppareils si le fichier ne se lit pas."""
    return droits(nom, chemin) is not None
