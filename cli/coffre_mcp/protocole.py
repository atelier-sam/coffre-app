"""Le protocole : JSON-RPC 2.0 sur l'entrée et la sortie standard, une ligne JSON par message (MCP, transport stdio).

Garanties de ce module (chacune est un banc, `tests/test_mcp_protocole.py`) :
- stdout ne porte QUE du JSON-RPC, une ligne par message, en ASCII pur (`ensure_ascii`) : U+2028 et U+0085 ne cassent
  jamais le cadrage par ligne d'un client. Les diagnostics vont sur stderr, sans argument d'outil ni valeur ;
- une ligne reçue dépasse 1 Mio : -32600 et on CONTINUE (le reste de la ligne est jeté, la suivante est lue) ;
- TRAITEMENT SÉQUENTIEL : une requête à la fois, dans l'ordre d'arrivée. Un appel d'outil long (30 s en lecture, 120 s en
  écriture au plus) retient les suivantes, `ping` compris ; `notifications/cancelled` est ignorée. C'est voulu : la CLI
  pilotée écrit dans un dépôt git, deux écritures de front ne seraient pas plus sûres, et un serveur muet n'a aucun fil ;
- une notification (message sans `id`) ne reçoit JAMAIS de réponse ; un lot (tableau JSON) est refusé (-32600) — MCP
  2025-06-18 a retiré les lots ;
- la version est négociée parmi `PROTOCOLES` ; `title`, `outputSchema` et `structuredContent` ne sont émis que pour les
  versions qui les connaissent.
"""
from __future__ import annotations

import json
import sys
import time
from typing import Any, BinaryIO, Callable, Dict, Optional, Tuple

from . import NOM_SERVEUR
from . import capacites as cap
from .outils import Catalogue, Sortie

PROTOCOLES = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")  # la plus récente d'abord
LIGNE_MAX = 1024 * 1024

PARSE = -32700
REQUETE = -32600
METHODE = -32601
PARAMS = -32602
INTERNE = -32603

INSTRUCTIONS = (
    "Coffre de secrets de l'utilisateur. Ce serveur n'annonce que les outils que cet appareil a le droit d'employer (coffre_etat "
    "donne la liste et les capacités). Une valeur lue avec coffre_lire est un SECRET : ne jamais la copier dans un "
    "fichier, un commit, un message ni un journal. L'approbation d'un nouvel appareil se fait dans Coffre.app, jamais ici."
)


class ErreurRpc(Exception):
    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def negocier(demandee: Any) -> str:
    """La version que le serveur répond : celle du client si le serveur la sait, sinon la plus récente qu'il sait."""
    return demandee if isinstance(demandee, str) and demandee in PROTOCOLES else PROTOCOLES[0]


def _identifiant_valide(valeur: Any) -> bool:
    return isinstance(valeur, (str, int)) and not isinstance(valeur, bool)


class Serveur:
    def __init__(self, catalogue: Catalogue, capacites: cap.Capacites, entree: BinaryIO, sortie: BinaryIO,
                 erreur: Any, revision: str = "dev", horloge: Callable[[], float] = time.monotonic) -> None:
        self.catalogue = catalogue
        self.capacites = capacites
        self.entree = entree
        self.sortie = sortie
        self.erreur = erreur
        self.revision = revision
        self._horloge = horloge
        self.version = PROTOCOLES[-1]  # tant que `initialize` n'a pas eu lieu (aucun outil n'est servi avant)
        self.initialise = False
        self.pret = False  # `notifications/initialized` reçue
        self._liste_changee = False

    # ── sortie ──────────────────────────────────────────────────────────────────────────────────────────

    def _ecrire(self, message: Dict[str, Any]) -> None:
        octets = json.dumps(message, ensure_ascii=True, separators=(",", ":")).encode("ascii") + b"\n"
        self.sortie.write(octets)
        self.sortie.flush()

    def _repondre(self, id_: Any, resultat: Dict[str, Any]) -> None:
        self._ecrire({"jsonrpc": "2.0", "id": id_, "result": resultat})

    def _echouer(self, id_: Any, code: int, message: str) -> None:
        self._ecrire({"jsonrpc": "2.0", "id": id_, "error": {"code": code, "message": message}})

    def _journal(self, texte: str) -> None:
        """stderr : jamais un argument, jamais une valeur — le nom de l'outil et son issue suffisent."""
        try:
            self.erreur.write("coffre-mcp : %s\n" % texte)
            self.erreur.flush()
        except (OSError, ValueError):
            pass

    # ── entrée ──────────────────────────────────────────────────────────────────────────────────────────

    def _lire_ligne(self) -> Tuple[Optional[bytes], bool]:
        """(ligne, trop_longue). (None, False) à la fin du flux. Une ligne trop longue est JETÉE jusqu'à son « \\n » :
        on ne garde jamais plus de LIGNE_MAX + 1 octets, quelle que soit la taille de ce que le client envoie."""
        ligne = self.entree.readline(LIGNE_MAX + 1)
        if not ligne:
            return None, False
        if len(ligne) > LIGNE_MAX and not ligne.endswith(b"\n"):
            while True:
                reste = self.entree.readline(65536)
                if not reste or reste.endswith(b"\n"):
                    break
            return b"", True
        return ligne, False

    def boucle(self) -> int:
        """Sert jusqu'à la fin de l'entrée. Rend 0."""
        while True:
            ligne, trop_longue = self._lire_ligne()
            if ligne is None:
                return 0
            if trop_longue:
                self._echouer(None, REQUETE, "ligne de plus de 1 Mio : refusée (le serveur continue)")
                continue
            if not ligne.strip():
                continue
            self.traiter(ligne)

    # ── dispatch ────────────────────────────────────────────────────────────────────────────────────────

    def traiter(self, ligne: bytes) -> None:
        """Un message reçu → sa réponse (s'il en attend une), puis, si la liste des outils a changé pendant ce traitement,
        la notification. APRÈS la réponse : le client reçoit son résultat avant d'apprendre que la liste a bougé."""
        self._dispatcher(ligne)
        if self._liste_changee:
            self._liste_changee = False
            self._ecrire({"jsonrpc": "2.0", "method": "notifications/tools/list_changed"})

    def _dispatcher(self, ligne: bytes) -> None:
        try:
            message = json.loads(ligne.decode("utf-8"))
        except (ValueError, RecursionError):  # UnicodeDecodeError est un ValueError
            self._echouer(None, PARSE, "JSON invalide")
            return
        if isinstance(message, list):
            self._echouer(None, REQUETE, "les lots JSON-RPC ne sont pas pris en charge : un message par ligne")
            return
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            self._echouer(None, REQUETE, "message JSON-RPC 2.0 attendu")
            return
        est_requete = "id" in message
        id_ = message.get("id")
        if est_requete and not _identifiant_valide(id_):
            self._echouer(None, REQUETE, "« id » : une chaîne ou un entier")
            return
        methode = message.get("method")
        if not isinstance(methode, str):
            if "result" in message or "error" in message:
                return  # une RÉPONSE du client (le serveur n'envoie aucune requête) : rien à faire
            self._echouer(id_ if est_requete else None, REQUETE, "« method » : une chaîne")
            return
        params = message.get("params")
        if params is not None and not isinstance(params, dict):
            if est_requete:
                self._echouer(id_, PARAMS, "« params » : un objet")
            return
        params = params or {}
        if not est_requete:
            self._notification(methode)
            return
        try:
            resultat = self._requete(methode, params)
        except ErreurRpc as e:
            self._echouer(id_, e.code, e.message)
            return
        except Exception as e:  # noqa: BLE001 — un bogue ne doit ni tuer le serveur ni rendre un message qui cite une valeur
            self._journal("erreur interne (%s) sur %s" % (type(e).__name__, methode if len(methode) < 64 else "?"))
            self._echouer(id_, INTERNE, "erreur interne du serveur")
            return
        self._repondre(id_, resultat)

    def _notification(self, methode: str) -> None:
        if methode == "notifications/initialized" and self.initialise:
            self.pret = True
        # toute autre notification (cancelled, progress, roots/list_changed…) est ignorée : le serveur n'en emploie aucune

    def _requete(self, methode: str, params: Dict[str, Any]) -> Dict[str, Any]:
        if methode == "initialize":
            return self._initialize(params)
        if methode == "ping":
            return {}
        if methode in ("tools/list", "tools/call"):
            if not self.initialise:
                raise ErreurRpc(REQUETE, "le serveur n'est pas initialisé : envoyer « initialize » d'abord")
            return self._tools_list(params) if methode == "tools/list" else self._tools_call(params)
        raise ErreurRpc(METHODE, "méthode inconnue")

    def _initialize(self, params: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(params.get("protocolVersion"), str):
            raise ErreurRpc(PARAMS, "« protocolVersion » : une chaîne attendue")
        self.version = negocier(params["protocolVersion"])
        # Le nom de l'application cliente (`clientInfo.name`) devient la première moitié de l'AUTEUR des écritures : il vient
        # du client, pas du modèle. Absent ou mal typé : le signataire retombe sur « agent-mcp » (signature.py).
        info = params.get("clientInfo")
        self.catalogue.definir_client(info.get("name") if isinstance(info, dict) else None)
        self.initialise = True
        resultat: Dict[str, Any] = {"protocolVersion": self.version, "capabilities": {"tools": {"listChanged": True}},
                                    "serverInfo": {"name": NOM_SERVEUR, "version": self.revision}}
        if self.version >= "2025-03-26":
            resultat["instructions"] = INSTRUCTIONS
        return resultat

    def _tools_list(self, _params: Dict[str, Any]) -> Dict[str, Any]:
        # Relecture FORCÉE : c'est ici qu'un agent apprend ce qu'il peut faire ; le résultat porte déjà le changement,
        # inutile d'envoyer en plus une notification (le client vient de lister).
        etat, _ = self.capacites.rafraichir(force=True)
        return {"tools": [self.catalogue.definition(o, self.version) for o in self.catalogue.annonces(etat)]}

    def _tools_call(self, params: Dict[str, Any]) -> Dict[str, Any]:
        nom = params.get("name")
        if not isinstance(nom, str) or not self.catalogue.connait(nom):
            raise ErreurRpc(PARAMS, "outil inconnu")  # le nom n'est pas répété : il vient du client
        arguments = params.get("arguments", {})
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            raise ErreurRpc(PARAMS, "« arguments » : un objet")
        debut = self._horloge()
        # `coffre_etat` relit TOUJOURS (c'est la question « qu'ai-je le droit de faire maintenant ») ; les autres outils
        # relisent seulement si l'état a plus de 60 s.
        etat, change = self.capacites.rafraichir(force=(nom == "coffre_etat"))
        sortie = self.catalogue.appeler(nom, arguments, etat)
        self._journal("%s %s (%.2f s)" % (nom, "erreur" if sortie.erreur else "ok", self._horloge() - debut))
        if change:
            self._liste_changee = True
        return self._resultat(sortie)

    def _resultat(self, sortie: Sortie) -> Dict[str, Any]:
        resultat: Dict[str, Any] = {"content": [{"type": "text", "text": sortie.texte}], "isError": sortie.erreur}
        if sortie.structure is not None and not sortie.erreur and self.version >= "2025-06-18":
            resultat["structuredContent"] = sortie.structure
        return resultat


def stdio_binaire() -> Tuple[BinaryIO, BinaryIO]:
    """Les flux binaires du processus : le texte est encodé et décodé ICI (UTF-8 strict / ASCII), pas par la locale."""
    return sys.stdin.buffer, sys.stdout.buffer
