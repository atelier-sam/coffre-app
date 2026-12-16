"""Les validations d'écriture d'API.md § 2, et le PLAN d'écriture qui en sort.

Ordre des contrôles (le premier qui refuse répond), et pourquoi cet ordre :
  1. FORME (400 `requete_invalide`) : corps JSON objet, clés EXACTES (une clé inconnue est
     refusée : une faute de frappe — `version_attendu` — ou un champ porteur d'un NOM ne passe
     jamais), `magasin ∈ {perso, infra, serveur}`, `id ~ ^[0-9a-f]{32}$`, empreintes de 40 hex ;
  2. TAILLE (413) : le fichier age décodé ≤ 64 Kio — avant toute analyse ;
     un lot : ≤ 1 000 opérations (400 `lot_invalide`), le corps ≤ 16 Mio (api.py, avant lecture) ;
  3. LOT (400 `lot_invalide`) : chaque `magasin/id` au plus une fois, chaque `id` au plus une
     fois tous magasins confondus — sauf le couple {delete A, put B} du même id (déplacement) ;
  4. DESTINATAIRES (409 `destinataires_perimes`) : avant l'en-tête age, parce qu'une liste
     périmée explique un mauvais nombre de stanzas, et que c'est ce que le client doit savoir ;
  5. EN-TÊTE AGE (400 `age_invalide`) : nombre et types de stanzas = le `.age-recipients` du
     magasin à la tête ;
  6. VERSION (409 `version`) : `version_attendue` = l'empreinte actuelle, ou `absent` ;
  7. MAGASIN (409 `magasin`) : l'id n'existe dans aucun AUTRE magasin, hors lot qui l'y retire.
Un lot est TOUT OU RIEN : le premier refus nomme l'opération (`"operation": <index>`).

Formes lues (strictes) — PUT : {age_b64, version_attendue, destinataires_version} ;
DELETE : {version_attendue} (40 hex : supprimer « absent » n'a pas de sens) ;
lot : {"operations": [...]}, put = {op, magasin, id, age_b64, version_attendue,
destinataires_version}, delete = {op, magasin, id, version_attendue}.
`age_b64` : base64 standard AVEC remplissage, canonique.
"""
from __future__ import annotations

import base64
import binascii
import json
from collections import Counter
from dataclasses import dataclass
from typing import Callable, Dict, List, Mapping, Optional, Sequence, Union

from . import MAGASINS, PREFIXE_COMMIT
from . import age
from .depot import RX_ID, RX_SHA, Etat, chemin_destinataires, chemin_entree

TAILLE_FICHIER_MAX = age.TAILLE_MAX
TAILLE_LOT_MAX = 16 * 1024 * 1024
OPERATIONS_MAX = 1000
_B64_MAX = 4 * ((TAILLE_FICHIER_MAX + 2) // 3)


class Refus(Exception):
    """Un refus prévu par le contrat : un code HTTP et un corps EXACT (`erreur` d'abord)."""

    def __init__(self, statut: int, corps: dict):
        super().__init__(corps.get("erreur"))
        self.statut = statut
        self.corps = corps


class ErreurServeur(Exception):
    """Un état que le client ne peut pas corriger (500), nommé."""

    def __init__(self, erreur: str):
        super().__init__(erreur)
        self.erreur = erreur


@dataclass(frozen=True)
class Ecriture:
    magasin: str
    ident: str
    age: bytes
    version_attendue: str
    destinataires_version: str

    @property
    def chemin(self) -> str:
        return chemin_entree(self.magasin, self.ident)


@dataclass(frozen=True)
class Suppression:
    magasin: str
    ident: str
    version_attendue: str

    @property
    def chemin(self) -> str:
        return chemin_entree(self.magasin, self.ident)


Operation = Union[Ecriture, Suppression]


def _invalide(**suite) -> Refus:
    return Refus(400, {"erreur": "requete_invalide", **suite})


# ── JSON strict ────────────────────────────────────────────────────────────────────────────────
def _sans_doublon(paires):
    d = {}
    for k, v in paires:
        if k in d:
            raise ValueError("clé en double")
        d[k] = v
    return d


def lire_json(corps: bytes) -> object:
    try:
        return json.loads(corps.decode("utf-8"), object_pairs_hook=_sans_doublon)
    except (UnicodeDecodeError, ValueError):
        raise _invalide() from None


# ── formes ─────────────────────────────────────────────────────────────────────────────────────
def forme_cible(magasin: object, ident: object) -> None:
    if not isinstance(magasin, str) or magasin not in MAGASINS:
        raise _invalide()
    if not isinstance(ident, str) or not RX_ID.fullmatch(ident):
        raise _invalide()


def _version(v: object, absent_admis: bool) -> str:
    if isinstance(v, str) and (RX_SHA.fullmatch(v) or (absent_admis and v == "absent")):
        return v
    raise _invalide()


def _age_depuis_b64(v: object) -> bytes:
    if not isinstance(v, str):
        raise _invalide()
    if len(v) > _B64_MAX:
        raise Refus(413, {"erreur": "trop_grand"})
    try:
        brut = base64.b64decode(v.encode("ascii"), validate=True)
    except (UnicodeEncodeError, binascii.Error, ValueError):
        raise Refus(400, {"erreur": "age_invalide", "detail": "age_b64 : base64 standard attendu"}) from None
    if base64.b64encode(brut).decode("ascii") != v:
        raise Refus(400, {"erreur": "age_invalide", "detail": "age_b64 : base64 non canonique"})
    if len(brut) > TAILLE_FICHIER_MAX:
        raise Refus(413, {"erreur": "trop_grand"})
    return brut


def _cles_exactes(d: object, cles: Sequence[str]) -> Mapping:
    if not isinstance(d, dict) or set(d) != set(cles):
        raise _invalide()
    return d


def analyser_put(magasin: str, ident: str, corps: object) -> Ecriture:
    forme_cible(magasin, ident)
    d = _cles_exactes(corps, ("age_b64", "version_attendue", "destinataires_version"))
    version = _version(d["version_attendue"], absent_admis=True)
    destinataires = _version(d["destinataires_version"], absent_admis=False)
    return Ecriture(magasin, ident, _age_depuis_b64(d["age_b64"]), version, destinataires)


def analyser_delete(magasin: str, ident: str, corps: object) -> Suppression:
    forme_cible(magasin, ident)
    d = _cles_exactes(corps, ("version_attendue",))
    return Suppression(magasin, ident, _version(d["version_attendue"], absent_admis=False))


def analyser_lot(corps: object) -> List[Operation]:
    d = _cles_exactes(corps, ("operations",))
    brutes = d["operations"]
    if not isinstance(brutes, list):
        raise _invalide()
    if not brutes:
        raise Refus(400, {"erreur": "lot_invalide", "detail": "vide"})
    if len(brutes) > OPERATIONS_MAX:
        raise Refus(400, {"erreur": "lot_invalide", "detail": "trop_d_operations"})
    ops: List[Operation] = []
    for i, o in enumerate(brutes):
        try:
            if not isinstance(o, dict) or o.get("op") not in ("put", "delete"):
                raise _invalide()
            if o["op"] == "put":
                _cles_exactes(o, ("op", "magasin", "id", "age_b64", "version_attendue", "destinataires_version"))
                ops.append(analyser_put(o["magasin"], o["id"],
                                        {k: o[k] for k in ("age_b64", "version_attendue", "destinataires_version")}))
            else:
                _cles_exactes(o, ("op", "magasin", "id", "version_attendue"))
                ops.append(analyser_delete(o["magasin"], o["id"], {"version_attendue": o["version_attendue"]}))
        except Refus as r:
            r.corps["operation"] = i
            raise
    # Un id au plus une fois (R15) ; un couple {delete A, put B} du même id est un déplacement.
    par_id: Dict[str, List[int]] = {}
    for i, op in enumerate(ops):
        par_id.setdefault(op.ident, []).append(i)
    for indices in par_id.values():
        if len(indices) == 1:
            continue
        paire = [ops[i] for i in indices]
        deplacement = (len(paire) == 2 and {type(p) for p in paire} == {Ecriture, Suppression}
                       and paire[0].magasin != paire[1].magasin)
        if not deplacement:
            raise Refus(400, {"erreur": "lot_invalide", "detail": "doublon", "operation": indices[1]})
    return ops


# ── le plan, sur l'état lu SOUS le verrou ─────────────────────────────────────────────────────
def attendus_depuis(lire_blob: Callable[[str], bytes], cache: Optional[Dict[str, Counter]] = None
                    ) -> Callable[[str], Counter]:
    """Le multi-ensemble des types de stanzas attendus pour le `.age-recipients` d'empreinte
    donnée. Mis en cache PAR EMPREINTE : un blob git ne change jamais de contenu, donc une
    empreinte connue n'a jamais besoin d'être relue (et une liste changée a une autre empreinte)."""
    cache = {} if cache is None else cache

    def attendus(sha: str) -> Counter:
        if sha not in cache:
            try:
                cache[sha] = age.attendus_pour(lire_blob(sha))
            except age.DestinatairesInvalides:
                raise ErreurServeur("destinataires_illisibles") from None
        return cache[sha]
    return attendus


def planifier(ops: Sequence[Operation], etat: Etat, attendus_de: Callable[[str], Counter],
              en_lot: bool) -> Dict[str, Optional[bytes]]:
    retires = {op.chemin for op in ops if isinstance(op, Suppression)}

    changements: Dict[str, Optional[bytes]] = {}
    for i, op in enumerate(ops):
        try:
            if isinstance(op, Ecriture):
                actuel = etat.version(chemin_destinataires(op.magasin))
                if actuel != op.destinataires_version:
                    raise Refus(409, {"erreur": "destinataires_perimes", "actuel": actuel or "absent"})
                try:
                    age.verifier_fichier(op.age, attendus_de(actuel))
                except age.AgeInvalide as e:
                    raise Refus(400, {"erreur": "age_invalide", "detail": e.detail}) from None
            version = etat.version(op.chemin) or "absent"
            if version != op.version_attendue:
                raise Refus(409, {"erreur": "version", "version_actuelle": version})
            if isinstance(op, Ecriture):
                for m in etat.magasins_de(op.ident):
                    if m != op.magasin and chemin_entree(m, op.ident) not in retires:
                        raise Refus(409, {"erreur": "magasin", "magasin_existant": m})
                changements[op.chemin] = op.age
            else:
                changements[op.chemin] = None
        except Refus as r:
            if en_lot:
                r.corps["operation"] = i
            raise
    return changements


def message(ops: Sequence[Operation], en_lot: bool) -> str:
    """FORMAT § 8 : `ecrire` / `supprimer` pour les routes unitaires, `lot <n> op` pour un lot.
    Un lot de DEUX opérations — une suppression et une écriture `absent` — est un déplacement
    (FORMAT § 7 : changer d'identité ou de magasin) : `deplacer`, nommé par sa destination.
    Aucun autre texte n'entre dans un message (grammaire close vérifiée par depot.RX_MESSAGE)."""
    if not en_lot:
        op = ops[0]
        action = "ecrire" if isinstance(op, Ecriture) else "supprimer"
        return "%s %s %s/%s" % (PREFIXE_COMMIT, action, op.magasin, op.ident[:8])
    ecritures = [o for o in ops if isinstance(o, Ecriture)]
    if len(ops) == 2 and len(ecritures) == 1 and ecritures[0].version_attendue == "absent":
        e = ecritures[0]
        return "%s deplacer %s/%s" % (PREFIXE_COMMIT, e.magasin, e.ident[:8])
    return "%s lot %d op" % (PREFIXE_COMMIT, len(ops))
