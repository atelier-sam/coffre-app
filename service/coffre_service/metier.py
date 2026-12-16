"""Le service, sans HTTP : lire une requête, écrire sous verrou, journaliser, rendre (code, corps).

L'API (api.py) n'est qu'un passe-plat : tout ce qui décide vit ici et dans regles.py / depot.py,
pour que les bancs éprouvent les mêmes chemins que la production.

Réf. déplacée pendant une écriture (`update-ref <neuf> <ancien>` refusé) : impossible sous
`flock` tant que tout écrivain le prend — donc le signe d'un écrivain qui ne le prend PAS (un push
direct, un git lancé à la main). Traité (API, R7) : sous le verrou, l'état est RELU, la requête
REVALIDÉE sur lui (le CAS du client peut alors refuser en 409 : c'est juste), et l'écriture
rejouée UNE fois ; un second refus rend 500 `reference_concurrente`, jamais une écriture sur un
état que personne n'a validé.
"""
from __future__ import annotations

import sys
from datetime import datetime
from typing import Callable, Dict, FrozenSet, List, Optional, Tuple

from . import journal as jl
from . import regles
from .appareils import ConfigurationAppareils, droits as droits_de
from .config import Chemins
from .depot import ArbreIncoherent, Depot, EtatInvalide, ReferenceDeplacee
from .git import ErreurGit
from .regles import Ecriture, ErreurServeur, Operation, Refus, Suppression
from .verrou import VerrouIndisponible

Reponse = Tuple[int, dict]


def _dire(message: str) -> None:
    print("coffre-service: %s" % message, file=sys.stderr, flush=True)


def erreur_serveur(e: BaseException) -> str:
    if isinstance(e, VerrouIndisponible):
        return "verrou_indisponible"
    if isinstance(e, ErreurServeur):
        return e.erreur
    if isinstance(e, ErreurGit):
        return "git"
    if isinstance(e, EtatInvalide):
        return "etat_invalide"
    if isinstance(e, ArbreIncoherent):
        return "arbre_incoherent"
    return "interne"


def _action(op: Operation) -> str:
    return "ecrire" if isinstance(op, Ecriture) else "supprimer"


class Service:
    def __init__(self, chemins: Chemins, horloge: Callable[[], datetime] = jl.maintenant):
        self.chemins = chemins
        self.depot = Depot(chemins.depot, chemins.attente_verrou)
        self.journal = jl.Journal(chemins.journal)
        self.horloge = horloge
        self.attendus = regles.attendus_depuis(self.depot.blob)

    # ── lecture ─────────────────────────────────────────────────────────────────────────────
    def sain(self) -> bool:
        try:
            r = self.depot.git.executer(["rev-parse", "--is-bare-repository"], delai=5)
        except Exception:  # noqa: BLE001 — une sonde dit non, elle ne lève pas
            return False
        return r.returncode == 0 and r.stdout.strip() == b"true"

    def etat(self) -> Reponse:
        try:
            e = self.depot.etat()
        except Exception as ex:  # noqa: BLE001
            _dire("lecture de l'état impossible : %s" % type(ex).__name__)
            return 500, {"erreur": erreur_serveur(ex)}
        return 200, {"tete": e.tete, "compte": e.compte()}

    def lire_journal(self, depuis_brut: Optional[str], limite: int = 200_000) -> Reponse:
        if not depuis_brut:
            return 400, {"erreur": "requete_invalide"}
        try:
            depuis = datetime.fromisoformat(depuis_brut)
        except ValueError:
            return 400, {"erreur": "requete_invalide"}
        if depuis.tzinfo is None:
            return 400, {"erreur": "requete_invalide"}
        evenements, tronque = self.journal.lire(depuis, limite=limite)
        if tronque:
            # Jamais une liste coupée en silence : une absence affirmerait « rien d'autre ».
            return 413, {"erreur": "trop_grand"}
        return 200, {"evenements": evenements}

    # ── capacités (API § 7.2) ───────────────────────────────────────────────────────────────
    def _droits(self, appareil: Optional[str], caps: Optional[FrozenSet[str]]) -> FrozenSet[str]:
        """Les capacités de l'appareil. `caps` vient d'`Identite` (une seule lecture par requête) ; à
        défaut (appel direct) le fichier est relu ici. FERMÉ : appareil inconnu, inactif ou fichier
        illisible ⇒ AUCUNE capacité — jamais « toutes » faute de savoir."""
        if caps is not None:
            return caps
        try:
            lues = droits_de(appareil, self.chemins.appareils)
        except ConfigurationAppareils:
            return frozenset()
        return lues if lues is not None else frozenset()

    def exiger(self, appareil: Optional[str], action: str, capacite: str,
               caps: Optional[FrozenSet[str]] = None) -> Optional[Reponse]:
        """Rend None si `appareil` a `capacite`, sinon le 403 `capacite_refusee` (journalisé)."""
        if capacite in self._droits(appareil, caps):
            return None
        self.refuser(appareil, action, "capacite_refusee")
        return 403, {"erreur": "capacite_refusee", "capacite": capacite}

    # ── écriture ────────────────────────────────────────────────────────────────────────────
    def refuser(self, appareil: Optional[str], action: str, statut: str,
                magasin: Optional[str] = None, ident: Optional[str] = None) -> None:
        """Journalise un refus. `magasin`/`ident` ne sont passés QUE s'ils ont passé leur forme."""
        self.journal.ecrire_sans_echouer([jl.evenement(self.horloge(), appareil, action, magasin, ident, statut=statut)])

    def put(self, appareil: str, magasin: str, ident: str, corps: bytes,
            caps: Optional[FrozenSet[str]] = None) -> Reponse:
        try:
            op = regles.analyser_put(magasin, ident, regles.lire_json(corps))
        except Refus as r:
            self._refus_de_forme(appareil, "ecrire", r, magasin, ident)
            return r.statut, r.corps
        return self.ecrire(appareil, [op], en_lot=False, caps=caps)

    def delete(self, appareil: str, magasin: str, ident: str, corps: bytes,
               caps: Optional[FrozenSet[str]] = None) -> Reponse:
        try:
            op = regles.analyser_delete(magasin, ident, regles.lire_json(corps))
        except Refus as r:
            self._refus_de_forme(appareil, "supprimer", r, magasin, ident)
            return r.statut, r.corps
        return self.ecrire(appareil, [op], en_lot=False, caps=caps)

    def lot(self, appareil: str, corps: bytes, caps: Optional[FrozenSet[str]] = None) -> Reponse:
        try:
            ops = regles.analyser_lot(regles.lire_json(corps))
        except Refus as r:
            self.refuser(appareil, "lot", r.corps["erreur"])
            return r.statut, r.corps
        return self.ecrire(appareil, ops, en_lot=True, caps=caps)

    def _refus_de_forme(self, appareil: str, action: str, r: Refus, magasin: str, ident: str) -> None:
        try:
            regles.forme_cible(magasin, ident)
        except Refus:
            magasin = ident = None  # un « id » hors forme peut être un NOM : jamais journalisé
        self.refuser(appareil, action, r.corps["erreur"], magasin, ident)

    def _refus_de_capacite(self, appareil: str, ops: List[Operation], en_lot: bool,
                           droits: FrozenSet[str]) -> Optional[Reponse]:
        """Le 403 `capacite_refusee` (journalisé) de la première opération dont `droits` n'a pas `ecrire:<magasin>`, ou None."""
        for i, op in enumerate(ops):
            if "ecrire:%s" % op.magasin not in droits:
                self.refuser(appareil, "lot" if en_lot else _action(op), "capacite_refusee", op.magasin, op.ident)
                corps = {"erreur": "capacite_refusee", "capacite": "ecrire:%s" % op.magasin}
                if en_lot:
                    corps["operation"] = i
                return 403, corps
        return None

    def ecrire(self, appareil: str, ops: List[Operation], en_lot: bool,
               caps: Optional[FrozenSet[str]] = None) -> Reponse:
        # CAPACITÉS (API § 7.2), APRÈS l'analyse de la requête et AVANT toute lecture du dépôt : un
        # appareil sans la capacité n'apprend rien de l'état (ni 409 ni 400 d'âge). CHAQUE opération,
        # put ET delete, exige `ecrire:<son magasin>` : un lot mixte exige tous ses magasins, un
        # déplacement (delete A + put B) les deux — le refus nomme l'opération fautive et AUCUN commit
        # ne part. Une capacité absente n'est PAS accordée (fermé par défaut).
        refus = self._refus_de_capacite(appareil, ops, en_lot, self._droits(appareil, caps))
        if refus is not None:
            return refus
        try:
            with self.depot.transaction() as tx:
                # R10 : `caps` a été lu AVANT le corps de la requête et AVANT ce verrou ; une révocation (le synchroniseur
                # réécrit `appareils.json`) peut tomber entre les deux, et l'écriture admise juste avant partirait quand
                # même. Le fichier est RELU ici, sous le verrou du dépôt, et de nouveau à chaque rejeu.
                refus = self._refus_de_capacite(appareil, ops, en_lot, self._droits(appareil, None))
                if refus is not None:
                    return refus
                t = self.horloge()  # SOUS le verrou : la date du commit suit l'ordre des commits
                for tentative in (1, 2):
                    if tentative == 2:
                        tx.relire()
                        refus = self._refus_de_capacite(appareil, ops, en_lot, self._droits(appareil, None))
                        if refus is not None:
                            return refus
                    changements = regles.planifier(ops, tx.etat, self.attendus, en_lot)
                    try:
                        res = tx.appliquer(changements, regles.message(ops, en_lot), appareil, int(t.timestamp()))
                        break
                    except ReferenceDeplacee:
                        if tentative == 2:
                            raise ErreurServeur("reference_concurrente") from None
                        _dire("branche déplacée HORS verrou pendant une écriture : état relu, requête "
                              "revalidée, écriture rejouée une fois")
                statut = "inchange" if res.inchange else "ok"
                self.journal.ecrire_sans_echouer([
                    jl.evenement(t, appareil, _action(op), op.magasin, op.ident, res.blobs.get(op.chemin),
                                 res.commit, statut) for op in ops])
        except Refus as r:
            fautive = ops[r.corps["operation"]] if en_lot else ops[0]
            self.refuser(appareil, "lot" if en_lot else _action(ops[0]), r.corps["erreur"],
                         fautive.magasin, fautive.ident)
            return r.statut, r.corps
        except Exception as e:  # noqa: BLE001 — tout le reste est un 500 NOMMÉ, jamais un silence
            code = erreur_serveur(e)
            _dire("écriture refusée (%s) : %s: %s" % (code, type(e).__name__, str(e)[:300]))
            cible = ops[0] if not en_lot else None
            self.refuser(appareil, "lot" if en_lot else _action(ops[0]), code,
                         cible.magasin if cible else None, cible.ident if cible else None)
            return 500, {"erreur": code}

        if en_lot:
            versions: Dict[str, Optional[str]] = {
                "%s/%s" % (op.magasin, op.ident): res.blobs.get(op.chemin) for op in ops}
            return 200, {"commit": res.commit, "versions": versions}
        op = ops[0]
        if isinstance(op, Suppression):
            return 200, {"commit": res.commit}
        return (201 if op.version_attendue == "absent" else 200), {"version": res.blobs[op.chemin], "commit": res.commit}
