"""Outillage des bancs du serveur MCP : un serveur EN PROCESSUS, un faux lanceur de la CLI, une horloge à la main.

Le serveur n'importe de la CLI que la grammaire d'une signature et la pilote par un sous-processus : un banc d'unité remplace ce sous-processus par
`FauxLanceur`, qui ENREGISTRE chaque appel (argv, entrée standard) — c'est le « journal d'argv » dont les bancs tirent
leurs preuves (« refusé : aucun lancement », « la valeur n'est jamais dans l'argv »). Les bancs de bout en bout
(`test_mcp_bout_en_bout.py`) lancent le VRAI `cli/coffre-mcp` contre la VRAIE CLI d'un monde jetable.
"""
from __future__ import annotations

import io
import json
import os
import sys
from typing import Any, Dict, List, Optional, Sequence, Tuple

ICI = os.path.dirname(os.path.abspath(__file__))
RACINE_CLI = os.path.dirname(ICI)
RACINE_DEPOT = os.path.dirname(RACINE_CLI)
LIB = os.path.join(RACINE_DEPOT, "lib", "identite")
for _p in (RACINE_CLI, LIB):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from coffre_mcp import capacites as cap  # noqa: E402
from coffre_mcp import lanceur  # noqa: E402
from coffre_mcp.outils import Catalogue, Moteur  # noqa: E402
from coffre_mcp.protocole import Serveur  # noqa: E402
from coffre_mcp.signature import Signataire  # noqa: E402

COFFRE_FAUX = "/faux/coffre"
DOSSIER_DU_SERVEUR = "/projets/halo-web"
AUTEUR_DU_BANC = "banc/halo-web"  # clientInfo.name = « banc » (Banc.initialiser) + le dossier du serveur
TOUTES = frozenset(cap.CAPACITES)
INFRA_LECTURE = frozenset({"lire:infra"})
INFRA_COMPLETE = frozenset({"lire:infra", "ecrire:infra"})


def moi(nom: Optional[str] = "portable", actif: bool = True, capacites: Sequence[str] = ("lire:infra",),
        adopte: bool = True, motif: Optional[str] = None) -> Dict[str, Any]:
    """Ce que rend `appareils moi --json`, après `lire_json_moi` (capacités en ensemble)."""
    return {"adopte": adopte, "nom": nom, "actif": actif, "capacites": frozenset(capacites), "motif": motif}


class FauxLanceur:
    """`lanceur.lancer` scénarisé. `repondre(prefixe, ...)` : la réponse à tout appel dont l'argv (sans le chemin de la CLI)
    COMMENCE par `prefixe` ; le plus long préfixe gagne. Un appel sans réponse prévue fait échouer le banc."""

    def __init__(self) -> None:
        self.appels: List[Tuple[List[str], Optional[bytes], float]] = []
        self._reponses: List[Tuple[Tuple[str, ...], lanceur.Resultat]] = []

    def repondre(self, prefixe: Sequence[str], code: int = 0, sortie: bytes = b"", erreur: bytes = b"", **drapeaux: bool) -> None:
        self._reponses.append((tuple(prefixe), lanceur.Resultat(code, sortie, erreur, **drapeaux)))

    def __call__(self, argv: Sequence[str], entree: Optional[bytes] = None, borne: float = lanceur.BORNE_LECTURE,
                 env: Optional[Dict[str, str]] = None, sortie_max: int = lanceur.SORTIE_MAX) -> lanceur.Resultat:
        self.appels.append((list(argv), entree, borne))
        suite = _sans_perimetre(argv)
        candidats = [(p, r) for p, r in self._reponses if suite[:len(p)] == p]
        if not candidats:
            raise AssertionError("appel de la CLI non prévu par le banc : %r" % (suite,))
        return max(candidats, key=lambda c: len(c[0]))[1]

    def argv(self) -> List[Tuple[str, ...]]:
        """Les argv lancés, sans le chemin de la CLI NI l'option globale `--magasin M` (son périmètre se juge à part,
        par `perimetres()` : les bancs qui jugent la commande ne rougissent pas pour un périmètre qu'ils ne regardent pas)."""
        return [_sans_perimetre(a) for a, _, _ in self.appels]

    def perimetres(self) -> List[Optional[str]]:
        """Le `--magasin` de chaque lancement (None : aucun périmètre demandé à la CLI) — revue AVAL R2."""
        return [a[2] if len(a) > 2 and a[1] == "--magasin" else None for a, _, _ in self.appels]


def _sans_perimetre(argv: Sequence[str]) -> Tuple[str, ...]:
    suite = tuple(argv[1:])
    return suite[2:] if suite[:1] == ("--magasin",) else suite


class Horloge:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t

    def avancer(self, secondes: float) -> None:
        self.t += secondes


class Banc:
    """Un serveur initialisé en processus. `etats` : la suite de ce que `appareils moi` rend successivement (le dernier se
    répète) ; `explicites` : `--capacites`."""

    def __init__(self, etats: Sequence[Optional[Dict[str, Any]]], explicites: Optional[frozenset] = None,
                 version: str = "2025-06-18", initialiser: bool = True) -> None:
        self.lanceur = FauxLanceur()
        self.horloge = Horloge()
        self._etats = list(etats)
        self.lectures = 0
        self.entree = io.BytesIO()
        self.sortie = io.BytesIO()
        self.erreur = io.StringIO()
        capacites = cap.Capacites(self._lire, explicites, horloge=self.horloge)
        moteur = Moteur(coffre=COFFRE_FAUX, env={"PATH": "/usr/bin"}, lancer=self.lanceur)
        # Le dossier du serveur est posé à la main (le projet de l'agent) : l'auteur dérivé du banc est donc `banc/halo-web`
        # (`clientInfo.name` de `initialiser` + ce dossier), jamais le dossier d'où le banc tourne.
        self.signataire = Signataire(cwd=lambda: DOSSIER_DU_SERVEUR)
        self.serveur = Serveur(Catalogue(moteur, signataire=self.signataire), capacites, self.entree, self.sortie, self.erreur,
                               "dev", self.horloge)
        self._vus = 0
        self._id = 0
        if initialiser:
            self.initialiser(version)

    def _lire(self) -> Optional[Dict[str, Any]]:
        etat = self._etats[min(self.lectures, len(self._etats) - 1)]
        self.lectures += 1
        if etat is None:
            raise cap.EtatIllisible("banc")
        return etat

    def messages(self) -> List[Dict[str, Any]]:
        """Les messages écrits sur stdout depuis le dernier appel (chaque ligne doit être un JSON ASCII)."""
        brut = self.sortie.getvalue()[self._vus:]
        self._vus += len(brut)
        sortie = []
        for ligne in brut.decode("ascii").split("\n"):
            if ligne:
                sortie.append(json.loads(ligne))
        return sortie

    def envoyer(self, message: Dict[str, Any]) -> List[Dict[str, Any]]:
        self.serveur.traiter(json.dumps(message).encode("utf-8") + b"\n")
        return self.messages()

    def requete(self, methode: str, params: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
        self._id += 1
        message: Dict[str, Any] = {"jsonrpc": "2.0", "id": self._id, "method": methode}
        if params is not None:
            message["params"] = params
        return self.envoyer(message)

    def initialiser(self, version: str = "2025-06-18") -> Dict[str, Any]:
        reponse = self.requete("initialize", {"protocolVersion": version, "capabilities": {},
                                              "clientInfo": {"name": "banc", "version": "0"}})[0]
        self.envoyer({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return reponse

    def lister(self) -> List[str]:
        return [t["name"] for t in self.requete("tools/list")[0]["result"]["tools"]]

    def appeler(self, nom: str, arguments: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
        params: Dict[str, Any] = {"name": nom}
        if arguments is not None:
            params["arguments"] = arguments
        return self.requete("tools/call", params)

    def resultat(self, nom: str, arguments: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Le `result` d'un appel d'outil (le seul message attendu)."""
        messages = self.appeler(nom, arguments)
        assert len(messages) == 1 and "result" in messages[0], messages
        return messages[0]["result"]


def texte(resultat: Dict[str, Any]) -> str:
    return resultat["content"][0]["text"]


# ── un validateur de JSON Schema MINIMAL, pour juger les sorties contre l'`outputSchema` qu'on publie ─────

def erreurs_schema(schema: Dict[str, Any], valeur: Any, chemin: str = "$") -> List[str]:
    """Le sous-ensemble employé par les `outputSchema` du serveur : object/properties/required/additionalProperties,
    array/items, string/integer/boolean/null (types en liste)."""
    types = schema.get("type")
    types = [types] if isinstance(types, str) else (types or [])
    correspond = {"object": isinstance(valeur, dict), "array": isinstance(valeur, list), "string": isinstance(valeur, str),
                  "boolean": isinstance(valeur, bool), "null": valeur is None,
                  "integer": isinstance(valeur, int) and not isinstance(valeur, bool)}
    if types and not any(correspond[t] for t in types):
        return ["%s : type %s attendu" % (chemin, types)]
    erreurs: List[str] = []
    if isinstance(valeur, dict):
        for k in schema.get("required", []):
            if k not in valeur:
                erreurs.append("%s : « %s » manque" % (chemin, k))
        proprietes = schema.get("properties", {})
        for k, v in valeur.items():
            if k in proprietes:
                erreurs += erreurs_schema(proprietes[k], v, "%s.%s" % (chemin, k))
            elif schema.get("additionalProperties") is False:
                erreurs.append("%s : « %s » non admis" % (chemin, k))
    if isinstance(valeur, list) and "items" in schema:
        for i, v in enumerate(valeur):
            erreurs += erreurs_schema(schema["items"], v, "%s[%d]" % (chemin, i))
    return erreurs
