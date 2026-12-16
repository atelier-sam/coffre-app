"""Le journal du service (API § 5) : `journal/AAAA-MM.jsonl`, une ligne JSON par événement,
HORS du dépôt, ajouté puis `fsync`, lu par `GET /v1/journal`.

    {"ts","appareil","action","magasin","id8","version","commit","statut"}

JAMAIS DE NOM, JAMAIS DE CONTENU (FORMAT § 0.4) — et ce n'est pas une consigne, c'est une
FORME : chaque champ est vérifié contre une forme close AVANT d'être écrit (magasin du jeu fermé,
`id8` = 8 hex, empreintes = 40 hex, appareil de forme close, action et statut d'un vocabulaire
fermé). Un événement qui porterait autre chose lève `ValueError` : le texte libre d'un client —
un « id » qui serait en fait un nom de site — ne peut pas atteindre le disque. Les appelants ne
passent au journal que ce qui a DÉJÀ passé ces formes (sinon `None`).

Écriture : un seul `write` par lot de lignes, en `O_APPEND`, puis `fsync` — sous le verrou
d'écriture pour les écritures acceptées (l'ordre du journal suit celui des commits), sous un
verrou de fil pour les refus.
"""
from __future__ import annotations

import json
import os
import re
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

from . import MAGASINS
from .depot import RX_APPAREIL, RX_SHA

CLES = ("ts", "appareil", "action", "magasin", "id8", "version", "commit", "statut")
# « registre » et « transition » : les fichiers d'autorité écrits par `ecrire-cles` (FORMAT § 11) ;
# « cles » reste les cinq fichiers V1. « capacite_refusee » : 403 d'une capacité absente (API § 7.2).
# Le vocabulaire est FERMÉ : `ecrire_sans_echouer` AVALE un statut inconnu (M3 de la revue) — le
# refus n'aurait alors aucune trace. tests/service/test_service_capacites.py compare ce que le code
# émet à ces deux ensembles.
ACTIONS = frozenset({"ecrire", "supprimer", "lot", "cles", "lecture", "registre", "transition"})
STATUTS = frozenset({
    "ok", "inchange",
    "requete_invalide", "age_invalide", "trop_grand", "destinataires_perimes", "version",
    "magasin", "lot_invalide", "appareil_refuse", "capacite_refusee",
    "verrou_indisponible", "reference_concurrente", "destinataires_illisibles", "etat_invalide",
    "arbre_incoherent", "git", "configuration_appareils", "interne",
})
_RX_ID8 = re.compile(r"[0-9a-f]{8}")
_RX_TS = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z")
_RX_FICHIER = re.compile(r"(\d{4})-(\d{2})\.jsonl")
_fil = threading.Lock()


def maintenant() -> datetime:
    return datetime.now(timezone.utc)


def horodatage(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ" % (t.microsecond // 1000)


def verifier_evenement(e: Dict[str, Optional[str]]) -> None:
    if tuple(e) != CLES:
        raise ValueError("événement de journal : clés %s au lieu de %s" % (tuple(e), CLES))
    formes = {
        "ts": lambda v: isinstance(v, str) and _RX_TS.fullmatch(v),
        "appareil": lambda v: v is None or (isinstance(v, str) and RX_APPAREIL.fullmatch(v)),
        "action": lambda v: v in ACTIONS,
        "magasin": lambda v: v is None or v in MAGASINS,
        "id8": lambda v: v is None or (isinstance(v, str) and _RX_ID8.fullmatch(v)),
        "version": lambda v: v is None or (isinstance(v, str) and RX_SHA.fullmatch(v)),
        "commit": lambda v: v is None or (isinstance(v, str) and RX_SHA.fullmatch(v)),
        "statut": lambda v: v in STATUTS,
    }
    for cle, forme in formes.items():
        if not forme(e[cle]):
            raise ValueError("événement de journal : champ « %s » hors de sa forme close" % cle)


def evenement(t: datetime, appareil: Optional[str], action: str, magasin: Optional[str] = None,
              ident: Optional[str] = None, version: Optional[str] = None, commit: Optional[str] = None,
              statut: str = "ok") -> Dict[str, Optional[str]]:
    e = {
        "ts": horodatage(t), "appareil": appareil, "action": action, "magasin": magasin,
        "id8": ident[:8] if ident else None, "version": version, "commit": commit, "statut": statut,
    }
    verifier_evenement(e)
    return e


class Journal:
    def __init__(self, dossier: Path):
        self.dossier = Path(dossier)

    def ecrire(self, evenements: Iterable[Dict[str, Optional[str]]]) -> None:
        evenements = list(evenements)
        if not evenements:
            return
        for e in evenements:
            verifier_evenement(e)
        mois = evenements[0]["ts"][:7]
        if any(e["ts"][:7] != mois for e in evenements):
            raise ValueError("un lot d'événements à cheval sur deux mois")
        donnees = "".join(json.dumps(e, separators=(",", ":"), ensure_ascii=True) + "\n" for e in evenements)
        chemin = self.dossier / ("%s.jsonl" % mois)
        with _fil:
            fd = os.open(str(chemin), os.O_RDWR | os.O_APPEND | os.O_CREAT | getattr(os, "O_CLOEXEC", 0), 0o600)
            try:
                # Une ligne coupée par un crash (pas de « \n » final) collerait l'événement suivant
                # à ses restes : les deux deviendraient illisibles. On repart sur une ligne neuve.
                taille = os.fstat(fd).st_size
                if taille and os.pread(fd, 1, taille - 1) != b"\n":
                    donnees = "\n" + donnees
                vue = memoryview(donnees.encode("ascii"))
                while vue:
                    n = os.write(fd, vue)
                    vue = vue[n:]
                os.fsync(fd)
            finally:
                os.close(fd)

    def ecrire_sans_echouer(self, evenements: Iterable[Dict[str, Optional[str]]]) -> bool:
        """Pour les journaux d'APRÈS un commit acquitté : l'écriture a eu lieu, le journal qui
        échoue (disque plein…) ne doit pas faire dire « échec » au client. Il est DIT sur
        stderr, et rend False."""
        try:
            self.ecrire(evenements)
            return True
        except Exception as e:  # noqa: BLE001 — dit, jamais tu
            print("coffre-service: JOURNAL NON ÉCRIT (%s) — l'écriture, elle, est commitée" % type(e).__name__,
                  file=sys.stderr, flush=True)
            return False

    def lire(self, depuis: datetime, limite: int = 10000) -> Tuple[List[dict], bool]:
        """Les événements de `ts` ≥ `depuis`, dans l'ordre ; (événements, tronqué ?)."""
        depuis = depuis.astimezone(timezone.utc)
        mois_min = (depuis.year, depuis.month)
        fichiers = []
        if self.dossier.is_dir():
            for f in self.dossier.iterdir():
                m = _RX_FICHIER.fullmatch(f.name)
                if m and (int(m.group(1)), int(m.group(2))) >= mois_min:
                    fichiers.append(((int(m.group(1)), int(m.group(2))), f))
        seuil = horodatage(depuis)
        sortie: List[dict] = []
        for _, f in sorted(fichiers):
            with open(f, "r", encoding="ascii", errors="replace") as flux:
                for ligne in flux:
                    try:
                        e = json.loads(ligne)
                        verifier_evenement(e)
                    except (ValueError, TypeError, KeyError):
                        continue  # une ligne coupée par un crash : illisible, sautée
                    if e["ts"] >= seuil:
                        if len(sortie) >= limite:
                            return sortie, True
                        sortie.append(e)
        return sortie, False
