"""QUI écrit, et POURQUOI, pour les deux outils d'écriture (`coffre_ecrire`, `coffre_perso_ecrire`).

La CLI refuse toute écriture sans `--auteur` ET `--motif` (cli/coffre_cli/attribution.py) : seul l'utilisateur en est
dispensé, en prouvant qu'il est l'utilisateur (session de Coffre.app, `--par-moi`). Un serveur MCP n'a aucune preuve de ce genre : il
écrit donc TOUJOURS comme un agent, signé. Les deux moitiés de la signature ne viennent pas de la même main :

- le MOTIF vient de l'agent : paramètre OBLIGATOIRE de l'outil, la raison réelle que l'utilisateur lira dans Coffre.app ;
- l'AUTEUR n'est PAS demandé à l'agent, il est DÉRIVÉ de ce que le serveur sait déjà : `clientInfo.name` du handshake MCP
  `initialize` (posé par l'application cliente, pas par le modèle), puis `/` et le nom du dossier courant du serveur (le
  projet dans lequel l'agent travaille) — `claude-code/projet-a`. Sans `clientInfo` : `agent-mcp/<projet>`. Ainsi un agent
  ne peut ni s'attribuer l'écriture d'un autre, ni signer « l'utilisateur » : ce qu'il tape n'entre jamais dans l'auteur.

La grammaire de la signature (longueurs, une seule ligne, « ressemble à l'utilisateur ») n'est PAS recopiée ici : elle est jugée par
`coffre_cli.attribution.declaree`, la fonction même que la CLI appelle. C'est le SEUL import de la CLI que fait ce paquet
(le reste la pilote par sous-processus) : une copie dériverait un jour de la règle et laisserait passer ce que la CLI
refuse, ou refuserait ce qu'elle accepte. `tests/test_mcp_signature.py` rougit si un autre import de la CLI apparaît.

Si la forme dérivée est refusée, l'outil rend un refus clair : jamais une écriture non signée, jamais un repli sur l'utilisateur.
"""
from __future__ import annotations

import os
import re
import unicodedata
from typing import Any, Callable, List, Mapping, Optional, Tuple

from coffre_cli import attribution
from coffre_cli.codes import ErreurCoffre

MOTIF_MIN = attribution.MOTIF_MIN
MOTIF_MAX = attribution.MOTIF_MAX
CLIENT_REPLI = "agent-mcp"  # `clientInfo` absent, illisible ou vide une fois assaini
PROJET_REPLI = "sans-projet"  # dossier courant introuvable ou racine (`/`)
CLIENT_MAX = 32
PROJET_MAX = 40  # 32 + « / » + 40 = 73 ≤ attribution.AUTEUR_MAX (80)
_HORS_JEU = re.compile(r"[^a-z0-9._-]+")


class ErreurSignature(Exception):
    """Une signature que la CLI refuserait : `message` est dit tel quel à l'agent (sans caractère de contrôle)."""


def segment(texte: Any, maxi: int) -> str:
    """Un morceau d'auteur ramené à `[a-z0-9._-]` (minuscules ASCII, le reste devient « - »), sans ponctuation en bordure,
    de `maxi` caractères au plus. Rend « » si rien n'en subsiste. La normalisation NFKD ramène « é » à « e » : un nom de
    dossier accentué reste lisible au lieu de se réduire à des tirets."""
    if not isinstance(texte, str):
        return ""
    ascii_ = unicodedata.normalize("NFKD", texte).encode("ascii", "ignore").decode("ascii").lower()
    propre = _HORS_JEU.sub("-", ascii_).strip("-._")
    return propre[:maxi].strip("-._")


def projet_de(cwd: str) -> str:
    return segment(os.path.basename(cwd.rstrip("/")), PROJET_MAX) or PROJET_REPLI


def auteur_derive(client: Any, cwd: str) -> str:
    """`<client>/<projet>` : le client est `clientInfo.name` assaini (ou `agent-mcp`), le projet le dossier courant."""
    return "%s/%s" % (segment(client, CLIENT_MAX) or CLIENT_REPLI, projet_de(cwd))


def _cwd_courant() -> str:
    try:
        return os.getcwd()
    except OSError:  # le dossier a été supprimé sous le serveur : la CLI scellera son propre cwd, ou rien
        return ""


def attribuer(client: Any, cwd: str, motif: str, proprio: attribution.Proprietaire) -> Tuple[str, str]:
    """(auteur, motif) tels que la CLI les acceptera, ou `ErreurSignature`. `proprio` : le propriétaire du coffre tel que la
    CLI le lira (`attribution.proprietaire_de` sur l'environnement qu'elle recevra), dont elle refuse les noms."""
    auteur = auteur_derive(client, cwd)
    if not isinstance(motif, str) or not motif:
        # `declaree` dirait « vont ensemble » + l'aide de la CLI : ici le motif est le seul manquant, et c'est lui qu'on nomme.
        raise ErreurSignature("signature refusée : « motif » manque (%d à %d caractères, une seule ligne)"
                              % (MOTIF_MIN, MOTIF_MAX))
    try:
        a = attribution.declaree(auteur, motif, proprio)
    except ErreurCoffre as e:
        # Le message de la CLI parle de ses options : dit ici dans les mots de l'outil.
        texte = (e.message.replace(" (Coffre.app ou --par-moi)", " (depuis Coffre.app)")
                 .replace("--motif", "« motif »").replace("--auteur", "l'auteur dérivé"))
        if "l'auteur dérivé" in texte:
            texte += " — l'auteur vient du client MCP et du dossier du serveur, ce n'est pas un réglage de l'agent"
        raise ErreurSignature("signature refusée : " + texte) from None
    if a is None:  # `declaree` ne rend None que sans auteur ni motif : impossible ici, mais jamais une écriture non signée
        raise ErreurSignature("signature refusée : auteur et motif manquent")
    return a.auteur, a.motif or ""


class Signataire:
    """Ce que le serveur sait de QUI parle : le `clientInfo.name` du handshake, relu à chaque `initialize` (un client peut
    se ré-initialiser). Fabrique `--auteur A --motif M` pour un motif donné, ou lève `ErreurSignature`."""

    def __init__(self, cwd: Callable[[], str] = _cwd_courant) -> None:
        self._cwd = cwd
        self.client: Optional[str] = None

    def definir_client(self, nom: Any) -> None:
        self.client = nom if isinstance(nom, str) else None

    def auteur(self) -> str:
        return auteur_derive(self.client, self._cwd())

    def options(self, motif: str, env: Mapping[str, str]) -> List[str]:
        """`env` : l'environnement de la CLI qui sera lancée ; le propriétaire y est lu par la fonction même de la CLI."""
        a, m = attribuer(self.client, self._cwd(), motif, attribution.proprietaire_de(env))
        return ["--auteur", a, "--motif", m]
