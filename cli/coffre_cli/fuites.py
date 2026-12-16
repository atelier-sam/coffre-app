"""Contrôle « ce mot de passe a-t-il fuité » par Have I Been Pwned, en k-anonymat.

POURQUOI le range API (k-anonymat) et JAMAIS l'envoi du hash entier : aucun octet du mot de passe,
ni même son SHA-1 complet, ne quitte le Mac. On calcule le SHA-1 LOCALEMENT, on n'expédie que ses
5 PREMIERS caractères hexadécimaux (le « préfixe ») ; HIBP renvoie TOUS les suffixes (35 hex) qu'il
connaît pour ce préfixe, avec leur nombre de fuites. La comparaison des 35 caractères restants se
fait ICI, en mémoire. Le serveur ne voit qu'un préfixe partagé par des dizaines de milliers de mots
de passe : il ne peut pas savoir lequel on cherche. C'est la garantie de HIBP, et la seule raison
pour laquelle interroger un service tiers sur les mots de passe de l'utilisateur est acceptable. Envoyer le
hash entier reviendrait à confier chaque mot de passe (un SHA-1 non salé de mot de passe se casse).

`Add-Padding: true` : HIBP complète sa réponse de faux suffixes (compte 0) pour que la TAILLE de la
réponse ne trahisse pas combien de vrais suffixes porte un préfixe — sinon un observateur du réseau
en déduirait de l'information. On les ignore : on ne retient qu'un suffixe qu'on a DEMANDÉ, et un
faux suffixe n'égale jamais un vrai (un compte 0 est de toute façon « pas de fuite »).

urllib (pas requests) : l'interpréteur est `/usr/bin/python3 -I`, bibliothèque standard seulement.
UN seul appel réseau par préfixe DISTINCT (plusieurs mots de passe en partagent souvent un), en
parallèle borné (`APPELS_PARALLELES`), chacun borné par son délai ; l'ordre des appels ne révèle rien.

MÉMOIRE (`charger_memoire` / `enregistrer_memoire`) : le résultat de chaque entrée est gardé, par
identifiant OPAQUE et VERSION (l'empreinte vérifiée du blob), avec sa date. Une analyse suivante
ne relit ni ne recontrôle une entrée dont la version n'a pas changé et dont le contrôle a moins de
`VALIDITE_S` : c'est ce qui la rend quasi instantanée. La date borne la reprise parce que HIBP
publie de nouvelles fuites : un mot de passe sain le mois dernier peut ne plus l'être. La mémoire
ne porte ni nom, ni mot de passe, ni empreinte de mot de passe ; elle est chiffrée comme le cache
du même magasin (même clé), et une mémoire illisible est simplement ignorée.
"""
from __future__ import annotations

import calendar
import hashlib
import json
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

# HIBP EXIGE un User-Agent (403 sinon) ; il ne porte AUCUNE donnée de l'utilisateur.
_UA = "coffre-sante-fuites"
# Appels HIBP simultanés au plus (un par préfixe distinct).
APPELS_PARALLELES = 16
# Un résultat mémorisé se reprend tel quel pendant 30 jours (même version du blob) ; au-delà, on
# recontrôle : HIBP publie de nouvelles fuites.
VALIDITE_S = 30 * 86400
FORMAT_MEMOIRE = 1


class Progres:
    """Avancement d'une phase, annoncé sur stderr en lignes `progression <phase> <faits> <total>`
    (des NOMBRES seulement : jamais un nom ni une valeur). Sûr entre fils. Une ligne au plus tous
    les `pas_s`, plus la dernière (faits == total), pour que l'écran suive sans être inondé."""

    def __init__(self, phase: str, total: int, actif: bool, pas_s: float = 0.2,
                 ecrire: Optional[Callable[[str], None]] = None) -> None:
        self.phase, self.total, self.actif, self.pas_s = phase, total, actif, pas_s
        self.faits = 0
        self._verrou = threading.Lock()
        self._derniere = 0.0
        self._ecrire = ecrire or _ecrire_stderr
        self._annoncer(force=True)

    def un(self) -> None:
        with self._verrou:
            self.faits += 1
            self._annoncer(force=self.faits >= self.total)

    def _annoncer(self, force: bool) -> None:
        if not self.actif:
            return
        maintenant = time.monotonic()
        if force or maintenant - self._derniere >= self.pas_s:
            self._derniere = maintenant
            self._ecrire("progression %s %d %d" % (self.phase, self.faits, self.total))


def _ecrire_stderr(ligne: str) -> None:
    sys.stderr.write(ligne + "\n")
    sys.stderr.flush()


def annoncer(phase: str, faits: int, total: int) -> None:
    """Une ligne d'avancement isolée (même forme que `Progres`)."""
    _ecrire_stderr("progression %s %d %d" % (phase, faits, total))


def charger_memoire(fichier: str, dechiffrer: Callable[[bytes], bytes]) -> Dict[str, Dict]:
    """{"<magasin>/<id>": {"version", "fuites", "le"}} — vide si absente, illisible ou d'un autre
    format : on recontrôle, rien n'est perdu (la mémoire n'est qu'un raccourci)."""
    try:
        with open(fichier, "rb") as f:
            d = json.loads(dechiffrer(f.read()).decode("utf-8"))
        if d.get("format") == FORMAT_MEMOIRE and isinstance(d.get("entrees"), dict):
            return d["entrees"]
    except Exception:  # noqa: BLE001 — une mémoire corrompue ne doit JAMAIS empêcher l'analyse
        pass
    return {}


def enregistrer_memoire(fichier: str, chiffrer: Callable[[bytes], bytes], entrees: Dict[str, Dict],
                        ecrire: Callable[[str, bytes], None]) -> None:
    corps = json.dumps({"format": FORMAT_MEMOIRE, "entrees": entrees}, sort_keys=True).encode("utf-8")
    ecrire(fichier, chiffrer(corps))


def reprenable(memo: Optional[Dict], version: Optional[str], maintenant: float) -> bool:
    """Le résultat mémorisé vaut-il pour CETTE version, maintenant ? Même empreinte de blob, un
    nombre de fuites (jamais un échec réseau), et un contrôle de moins de `VALIDITE_S`."""
    if not memo or not version or memo.get("version") != version or not isinstance(memo.get("fuites"), int):
        return False
    try:
        le = calendar.timegm(time.strptime(memo["le"], "%Y-%m-%dT%H:%M:%SZ"))  # UTC, pas l'heure locale
    except (KeyError, TypeError, ValueError):
        return False
    return 0 <= maintenant - le < VALIDITE_S


class PanneReseau(Exception):
    """L'appel à HIBP a échoué. DISTINCT de « 0 fuite » : on n'affiche jamais « sûr » sur un
    échec réseau (mémoire « jamais de faux état »)."""


@dataclass
class Fuite:
    fuites: int   # nombre de fuites (0 si le suffixe est absent de la réponse du préfixe)
    erreur: bool  # True : l'appel réseau a échoué — `fuites` n'a alors aucun sens


def prefixe_suffixe(mot: str) -> Tuple[str, str]:
    """SHA-1 du mot de passe (octets UTF-8), en hexadécimal MAJUSCULE ; rendu (5 premiers, 35
    restants). Le hash COMPLET ne sort jamais de cette fonction : seul le préfixe part sur le
    réseau, et il n'est jamais ni journalisé ni mis en argument."""
    h = hashlib.sha1(mot.encode("utf-8")).hexdigest().upper()
    return h[:5], h[5:]


def interroger_prefixe(base: str, prefixe: str, borne: float) -> Dict[str, int]:
    """Les suffixes connus de HIBP pour ce préfixe → nombre de fuites. `base` est l'origine de
    HIBP (surchargeable par `COFFRE_HIBP_BASE`, pour les bancs : le vrai HIBP n'est jamais appelé
    par un test). Lève `PanneReseau` sur TOUT échec (réseau, HTTP ≠ 200, corps illisible)."""
    url = "%s/range/%s" % (base.rstrip("/"), prefixe)
    requete = urllib.request.Request(url, headers={"Add-Padding": "true", "User-Agent": _UA})
    try:
        with urllib.request.urlopen(requete, timeout=borne) as reponse:
            if reponse.status != 200:
                raise PanneReseau("HIBP a répondu %s" % reponse.status)
            corps = reponse.read().decode("utf-8", "replace")
    except PanneReseau:
        raise
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise PanneReseau(str(e)) from None
    return _analyser(corps)


def _analyser(corps: str) -> Dict[str, int]:
    """Corps du range API : une ligne `SUFFIXE:compte` par suffixe (suffixe en hex majuscule)."""
    suffixes: Dict[str, int] = {}
    for ligne in corps.splitlines():
        ligne = ligne.strip()
        if not ligne or ":" not in ligne:
            continue
        suffixe, _, compte = ligne.partition(":")
        try:
            suffixes[suffixe.strip().upper()] = int(compte.strip())
        except ValueError:
            continue
    return suffixes


def compter_fuites(base: str, borne: float, valeurs: List[Tuple[str, str]],
                   progression: bool = False) -> Dict[str, Fuite]:
    """Pour chaque `(clé, mot de passe)` : combien de fuites. UN appel réseau par préfixe DISTINCT
    (dédup ici : plusieurs mots de passe peuvent partager un préfixe). Une panne réseau sur un
    préfixe marque TOUTES ses clés en erreur — jamais « 0 fuite »."""
    # {préfixe: {clé: suffixe}} — c'est ici que les préfixes sont dédupliqués.
    par_prefixe: Dict[str, Dict[str, str]] = {}
    for cle, mot in valeurs:
        p, s = prefixe_suffixe(mot)
        par_prefixe.setdefault(p, {})[cle] = s
    # Les préfixes partent EN PARALLÈLE : un coffre privé en compte ~1 400, soit 3 à 4 minutes à
    # ~0,15 s l'un, en série (mesuré le 30/09 : la fenêtre « Fuites » de Coffre.app dépassait sa
    # borne et tournait sans fin). La plage de HIBP n'a pas de limite de débit ; chaque appel reste
    # borné par `borne`. Seul l'ORDRE d'envoi change : ce qui part (5 caractères) est le même.
    progres = Progres("hibp", len(par_prefixe), progression)

    def interroger(prefixe: str):
        try:
            return prefixe, interroger_prefixe(base, prefixe, borne)
        except PanneReseau:
            return prefixe, None
        finally:
            progres.un()

    resultats: Dict[str, Fuite] = {}
    with ThreadPoolExecutor(max_workers=APPELS_PARALLELES) as pool:
        reponses = dict(pool.map(interroger, list(par_prefixe)))
    for prefixe, cles in par_prefixe.items():
        connus = reponses[prefixe]
        if connus is None:
            for cle in cles:
                resultats[cle] = Fuite(0, erreur=True)
            continue
        for cle, suffixe in cles.items():
            # Comparaison LOCALE des 35 caractères restants : c'est elle qui distingue « fuité »
            # de « ce préfixe a d'autres suffixes, pas le nôtre ».
            resultats[cle] = Fuite(connus.get(suffixe, 0), erreur=False)
    return resultats
