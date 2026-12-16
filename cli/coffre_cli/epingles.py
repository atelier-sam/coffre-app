"""Épingles (FORMAT § 3 et § 11.5, R3) : les clés et les listes de destinataires sont lues PAR EMPREINTE.

Le dépôt vient du serveur. Un serveur compromis qui ajoute sa clé à un `.age-recipients`, ou qui
remplace `cles/perso.age`, lirait toutes les écritures suivantes sans une erreur. D'où : ces fichiers
sont lus par l'empreinte ÉPINGLÉE sur l'appareil, jamais au chemin courant ; si la tête
diffère, les écritures sont refusées (8) et une alarme est levée ; les lectures continuent avec
les blobs épinglés (les entrées restent vérifiées par leur sceau).

Trois formats, que tout lecteur accepte :
- format 1 : les cinq fichiers V1 (`CHEMINS_V1`), posés par la cérémonie des clés ;
- format 2 : V1 + `cles/autorites.json` + `cles/registre.json`, la dernière transition adoptée (`transition`) et
  l'empreinte de ses octets. LU seulement : il n'a jamais été écrit en production et plus rien ne l'écrit ;
- format 3 : format 2 + `cles/site.age` (`k_site` d'un appareil sans enclave, FORMAT § 12). Le numéro porte une
  propriété de sécurité : « format 3 ⇒ `site.age` est épinglé ET obligatoire ». Réutiliser le numéro 2 ferait lire
  `site.age` comme « absent, donc facultatif » par un lecteur ancien, et ouvrirait un déclassement.
  Une épingle de format 3 n'avance que par une transition VÉRIFIÉE (`contexte.synchroniser`) ; elle NAÎT par la seule
  voie `adopter`, sur une ancre obtenue hors bande.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional

from .codes import INTEGRITE, ErreurCoffre
from .etat import ecrire_atomique

CHEMINS_V1 = (
    "cles/perso.age",
    "cles/secret.age",
    "perso/.age-recipients",
    "infra/.age-recipients",
    "serveur/.age-recipients",
)
CHEMIN_AUTORITES = "cles/autorites.json"
CHEMIN_REGISTRE = "cles/registre.json"
CHEMIN_SITE = "cles/site.age"
CHEMINS_V2 = CHEMINS_V1 + (CHEMIN_AUTORITES, CHEMIN_REGISTRE)
CHEMINS_V3 = CHEMINS_V2 + (CHEMIN_SITE,)
CHEMINS = CHEMINS_V1  # nom historique : la cérémonie initiale n'épingle que les cinq fichiers V1
FORMAT_COURANT = 3  # le seul format d'épingles qu'on ÉCRIT et le seul qui avance par une chaîne
_SHA = re.compile(r"[0-9a-f]{40}")
_SHA256 = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True)
class Pins:
    format: int
    blobs: Dict[str, str]
    transition: int = 0
    empreinte: Optional[str] = None


def recipients_de(magasin: str) -> str:
    return "%s/.age-recipients" % magasin


def charger_pins(chemin: str) -> Pins:
    try:
        with open(chemin, "rb") as f:
            d = json.loads(f.read().decode("utf-8"))
    except FileNotFoundError:
        raise ErreurCoffre(INTEGRITE, "épingles absentes (%s) : la cérémonie des clés n'a pas eu "
                                      "lieu sur cet appareil" % chemin) from None
    except (ValueError, OSError) as e:
        raise ErreurCoffre(INTEGRITE, "épingles illisibles : %s" % type(e).__name__) from None
    blobs = d.get("blobs") if isinstance(d, dict) else None
    fmt = d.get("format") if isinstance(d, dict) else None
    if fmt not in (1, 2, 3) or type(fmt) is not int or not isinstance(blobs, dict):
        raise ErreurCoffre(INTEGRITE, "épingles : format inconnu")
    chemins = {1: CHEMINS_V1, 2: CHEMINS_V2, 3: CHEMINS_V3}[fmt]
    for c in chemins:
        if not _SHA.fullmatch(str(blobs.get(c, ""))):
            raise ErreurCoffre(INTEGRITE, "épingles : %s manquante ou invalide" % c)
    if fmt == 1:
        return Pins(1, {c: blobs[c] for c in chemins})
    n, h = d.get("transition"), d.get("empreinte_transition")
    if type(n) is not int or n < 0 or (n == 0) != (h is None) or (h is not None and not _SHA256.fullmatch(str(h))):
        raise ErreurCoffre(INTEGRITE, "épingles : transition et empreinte incohérentes")
    return Pins(fmt, {c: blobs[c] for c in chemins}, n, h)


def charger(chemin: str) -> Dict[str, str]:
    """Les empreintes épinglées (cinq en format 1, sept en format 2, huit en format 3)."""
    return charger_pins(chemin).blobs


def ecrire(chemin: str, blobs: Dict[str, str]) -> None:
    for c in CHEMINS_V1:
        if not _SHA.fullmatch(str(blobs.get(c, ""))):
            raise ErreurCoffre(INTEGRITE, "épingle invalide pour %s" % c)
    contenu = json.dumps({"format": 1, "blobs": {c: blobs[c] for c in CHEMINS_V1}}, indent=1)
    ecrire_atomique(chemin, (contenu + "\n").encode("utf-8"))


def ecrire_v3(chemin: str, blobs: Dict[str, str], transition: int, empreinte: Optional[str]) -> None:
    """Réécriture ATOMIQUE (fichier temporaire + renommage) : un lecteur voit l'ancienne ou la nouvelle, jamais un mélange.

    Les huit chemins sont exigés, `cles/site.age` compris : une épingle de format 3 sans `site.age` n'existe pas."""
    for c in CHEMINS_V3:
        if not _SHA.fullmatch(str(blobs.get(c, ""))):
            raise ErreurCoffre(INTEGRITE, "épingle invalide pour %s" % c)
    if type(transition) is not int or transition < 0 or (transition == 0) != (empreinte is None):
        raise ErreurCoffre(INTEGRITE, "épingles : transition et empreinte incohérentes")
    contenu = json.dumps({"format": 3, "blobs": {c: blobs[c] for c in CHEMINS_V3}, "transition": transition,
                          "empreinte_transition": empreinte}, indent=1)
    ecrire_atomique(chemin, (contenu + "\n").encode("utf-8"))


def ecarts(epingles: Dict[str, str], a_la_tete: Dict[str, Optional[str]]) -> List[str]:
    """Chemins dont l'empreinte à la tête diffère de l'épingle (absents compris). Seuls les chemins ÉPINGLÉS comptent."""
    return [c for c in CHEMINS_V3 if c in epingles and a_la_tete.get(c) != epingles[c]]


def adopter(chemin: str, ancre: str, chaine, lecteur: Callable[[str], bytes], **options) -> Pins:
    """Le SEUL point de naissance d'épingles format 3 sans transition adoptée en amont (FORMAT § 11.6, § 12).

    `chaine` (transitions.ChaineDepot) est vérifiée contre `ancre` (obtenue hors bande, jamais fournie par le dépôt)
    avant la moindre écriture. Des épingles de format 1 (migration d'un appareil existant) sont REMPLACÉES ;
    des épingles de format 2 ou 3 ne le sont jamais ici : elles n'avancent que par une transition vérifiée.
    Une chaîne dont la tête n'épingle pas `cles/site.age` (dépôt de format 2) est REFUSÉE : il n'y a pas de migration
    2 → 3, la cérémonie est refaite (FORMAT § 12).
    """
    from . import transitions  # import tardif : transitions → registre → epingles

    if os.path.exists(chemin) and charger_pins(chemin).format >= 2:  # illisibles : charger_pins refuse, on ne les écrase pas
        raise ErreurCoffre(INTEGRITE, "adoption refusée : cet appareil a déjà des épingles de format 2 ou 3 "
                                      "(elles n'avancent que par une transition vérifiée)")
    etat = transitions.verifier_adoption(ancre, chaine, lecteur, **options)
    if etat.etat.site is None:
        raise ErreurCoffre(INTEGRITE, "adoption refusée : la chaîne n'épingle pas %s (dépôt de format 2 : "
                                      "la cérémonie est à refaire, il n'y a pas de migration)" % CHEMIN_SITE)
    blobs = dict(etat.etat.blobs)
    blobs[CHEMIN_AUTORITES], blobs[CHEMIN_REGISTRE] = etat.etat.autorites, etat.etat.registre
    blobs[CHEMIN_SITE] = etat.etat.site
    ecrire_v3(chemin, blobs, etat.n, etat.empreinte)
    return Pins(FORMAT_COURANT, blobs, etat.n, etat.empreinte)
