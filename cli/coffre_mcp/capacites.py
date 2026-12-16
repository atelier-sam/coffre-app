"""Ce que CET appareil a le droit de faire — la seule chose qui décide des outils annoncés.

La source, dans l'ordre :
1. APRÈS adoption de la chaîne d'autorités, le registre VÉRIFIÉ : `coffre appareils moi --json --synchroniser` (la CLI
   reconnaît l'appareil par sa clé ssh publique, jamais par un nom déclaré). Le registre COMMANDE ; `--capacites` ne peut
   que RESTREINDRE (intersection) — une option de lancement qui élargirait ce que le registre accorde ferait de ce
   serveur une porte de plus (docs/MCP.md § 3).
2. AVANT l'adoption (aucune chaîne : le registre n'existe pas encore sur cet appareil), ce que le lancement dit
   (`--capacites a,b`, par défaut `lire:infra` — l'ancien monde, où un appareil actif lit ; le service et le portier font
   foi de toute façon, API § 7.2).
3. Un appareil inconnu du registre, révoqué, ou dont l'état est illisible : AUCUNE capacité. Fermé par défaut — jamais
   « toutes » faute de savoir.

Ce n'est PAS une barrière : un outil retiré ici reste refusé là-bas par le portier et le service. Cette couche ne fait
qu'éviter d'annoncer à un agent ce qu'il n'obtiendra pas.

Rafraîchissement : à chaque `tools/list` et, au plus toutes les `INTERVALLE` secondes, avant un appel d'outil. Jamais
de fil de fond : un serveur muet ne consomme rien. Le coût d'une relecture est celui de `appareils moi --synchroniser` :
un fetch borné au plus par `COFFRE_INTERVALLE_FETCH` (30 s) et la lecture locale du registre épinglé.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from typing import Callable, FrozenSet, Optional, Tuple

from . import lanceur

# Le jeu FERMÉ des capacités (API § 7.1). Une capacité d'un autre nom, lue de la CLI, est ignorée : on ne fait pas confiance
# à un texte pour ÉLARGIR quoi que ce soit.
CAPACITES = frozenset({"autoriser", "ecrire:infra", "ecrire:perso", "ecrire:serveur", "journal", "lire:infra",
                       "lire:perso", "lire:serveur"})
# Les capacités sans outil : `ecrire:serveur` n'a aucun écrivain côté CLI. (`lire:perso` et `ecrire:perso` ont leurs outils
# depuis P7b ; `lire:serveur` n'a pas d'outil PROPRE — le magasin serveur se lit par le cache d'infra, donc par les outils
# d'infra — et n'est donc pas « sans outil » : un appareil qui l'a lit déjà ce qu'il y a à lire.)
SANS_OUTIL = ("ecrire:serveur",)
PAR_DEFAUT_AVANT_ADOPTION = frozenset({"lire:infra"})
INTERVALLE = 60.0
RX_NOM = re.compile(r"[a-z][a-z0-9-]{0,30}[a-z0-9]")  # signatures.RX_NOM
RX_MOTIF = re.compile(r"[^\x00-\x1f\x7f]{0,300}")

SOURCE_REGISTRE = "registre vérifié"
SOURCE_LANCEMENT = "lancement"
SOURCE_INDETERMINEE = "indéterminée"


class EtatIllisible(Exception):
    """La CLI n'a pas su dire qui est cet appareil ; `detail` est une phrase SANS valeur (un code, « délai »…)."""

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


@dataclass(frozen=True)
class Etat:
    nom: Optional[str]
    actif: bool
    effectives: FrozenSet[str]
    source: str
    motif: Optional[str]
    # `--capacites` a été posé au lancement (et non le défaut d'avant adoption) : un CHOIX de l'opérateur, qui borne les
    # lectures au magasin qu'il nomme même sans registre vérifié (revue AVAL-2 R2b).
    explicite: bool = False


def lire_json_moi(texte: str) -> Optional[dict]:
    """La réponse de `appareils moi --json`, ou None si elle n'a pas EXACTEMENT la forme attendue (fermé par défaut)."""
    try:
        d = json.loads(texte)
    except (ValueError, RecursionError):
        return None
    if not isinstance(d, dict) or not {"adopte", "nom", "actif", "capacites"} <= set(d) \
            or not set(d) <= {"adopte", "nom", "actif", "capacites", "motif"}:
        return None
    if not isinstance(d["adopte"], bool) or not isinstance(d["actif"], bool) or not isinstance(d["capacites"], list) \
            or not all(isinstance(c, str) for c in d["capacites"]):
        return None
    nom = d["nom"]
    if nom is not None and not (isinstance(nom, str) and RX_NOM.fullmatch(nom)):
        return None
    motif = d.get("motif")
    if motif is not None and not (isinstance(motif, str) and RX_MOTIF.fullmatch(motif)):
        motif = "(motif illisible)"
    return {"adopte": d["adopte"], "nom": nom, "actif": d["actif"],
            "capacites": frozenset(c for c in d["capacites"] if c in CAPACITES), "motif": motif}


def calculer(moi: Optional[dict], explicites: Optional[FrozenSet[str]], motif_echec: Optional[str] = None) -> Etat:
    """Les capacités EFFECTIVES. `explicites` : ce que `--capacites` a posé (None si l'option est absente)."""
    if moi is None:
        return Etat(None, False, frozenset(), SOURCE_INDETERMINEE, motif_echec or "état de l'appareil illisible")
    if not moi["adopte"]:
        effectives = PAR_DEFAUT_AVANT_ADOPTION if explicites is None else explicites
        return Etat(None, True, effectives, SOURCE_LANCEMENT,
                    moi["motif"] or "aucune chaîne adoptée : capacités posées au lancement", explicites is not None)
    if moi["nom"] is None or not moi["actif"]:
        return Etat(moi["nom"], False, frozenset(), SOURCE_REGISTRE, moi["motif"] or "appareil inconnu ou révoqué")
    registre = moi["capacites"]
    return Etat(moi["nom"], True, registre if explicites is None else registre & explicites, SOURCE_REGISTRE, None)


class Capacites:
    """L'état courant des capacités, rafraîchi à la demande ; `lire` est l'appel de la CLI (ou son faux, dans les bancs)."""

    def __init__(self, lire: Callable[[], Optional[dict]], explicites: Optional[FrozenSet[str]],
                 horloge: Callable[[], float] = time.monotonic, intervalle: float = INTERVALLE) -> None:
        self._lire = lire
        self._explicites = explicites
        self._horloge = horloge
        self._intervalle = intervalle
        self._etat: Optional[Etat] = None
        self._lu_a = 0.0

    @property
    def explicites(self) -> Optional[FrozenSet[str]]:
        return self._explicites

    def courant(self) -> Etat:
        """L'état connu ; le premier appel le lit."""
        return self._etat if self._etat is not None else self.rafraichir(force=True)[0]

    def perime(self) -> bool:
        return self._etat is None or self._horloge() - self._lu_a >= self._intervalle

    def rafraichir(self, force: bool) -> Tuple[Etat, bool]:
        """(état, changé ?). Sans `force`, ne relit que si l'état a plus de `intervalle` secondes. `changé` : l'ENSEMBLE
        des capacités effectives n'est plus celui d'avant (la première lecture ne « change » rien : personne n'a rien vu)."""
        if self._etat is not None and not force and not self.perime():
            return self._etat, False
        avant = self._etat
        try:
            moi = self._lire()
            echec = None
        except Exception as e:  # noqa: BLE001 — un état illisible ferme tout, il ne fait pas tomber le serveur
            moi = None
            echec = "état de l'appareil illisible (%s)" % (e.detail if isinstance(e, EtatIllisible) else type(e).__name__)
        self._etat = calculer(moi, self._explicites, echec)
        self._lu_a = self._horloge()
        return self._etat, avant is not None and avant.effectives != self._etat.effectives


def lire_par_la_cli(coffre: str, env: dict, borne: float = lanceur.BORNE_LECTURE) -> Callable[[], Optional[dict]]:
    """Le `lire` de production : `coffre appareils moi --json --synchroniser`, par le sous-processus borné."""
    def lire() -> Optional[dict]:
        r = lanceur.lancer([coffre, "appareils", "moi", "--json", "--synchroniser"], borne=borne, env=env)
        if r.absent:
            raise EtatIllisible("CLI introuvable")
        if r.delai:
            raise EtatIllisible("délai de %g s dépassé" % borne)
        if not r.ok:
            raise EtatIllisible("la CLI a rendu le code %s" % r.code)
        moi = lire_json_moi(r.sortie.decode("utf-8", "replace"))
        if moi is None:
            raise EtatIllisible("réponse de la CLI hors de la forme attendue")
        return moi
    return lire
