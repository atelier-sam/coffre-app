"""Écritures : chiffrées et scellées sur le Mac, envoyées au service avec la version attendue.

Déroulé d'une écriture (R16, R17) :
1. fetch FORCÉ qui doit réussir — sinon 3, rien n'est parti (la session n'a jamais servi) ;
2. épingles comparées à la tête — sinon 8 ;
3. plan construit sur CE commit (precedent, version attendue), blobs posés dans le clone local ;
4. envoi ; 409 `version`/`magasin` ⇒ refetch, replan UNE fois (si la valeur voulue est déjà là :
   succès sans nouvelle version) ; second 409 ⇒ 6 ;
5. acquitté ⇒ l'empreinte rendue doit être celle du blob envoyé (sinon 8), l'écriture est notée
   « en attente » puis un fetch forcé la rend visible ; s'il échoue, la lecture suivante refetche
   d'abord et, en attendant, lit la version acquittée (jamais l'ancienne valeur en silence).
"""
from __future__ import annotations

import base64
import json
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional

import coffre_identite as ci

from . import transport
from .codes import CONFLIT, INCONNUE, INTEGRITE, USAGE, ErreurCoffre
from .contexte import ClesFamille, Contexte, avertir
from .depot import Lecteur
from .gitoutil import empreinte_blob

TAILLE_MAX_ENTREE = 64 * 1024


@dataclass
class Operation:
    op: str  # "put" | "delete"
    magasin: str
    id: str
    version_attendue: str  # empreinte, ou "absent"
    age: Optional[bytes] = None
    destinataires_version: Optional[str] = None

    @property
    def chemin(self) -> str:
        return ci.chemin(self.magasin, self.id)

    @property
    def version(self) -> Optional[str]:
        return empreinte_blob(self.age) if self.age is not None else None

    def json(self) -> Dict:
        d = {"op": self.op, "magasin": self.magasin, "id": self.id, "version_attendue": self.version_attendue}
        if self.op == "put":
            d["age_b64"] = base64.b64encode(self.age or b"").decode("ascii")
            d["destinataires_version"] = self.destinataires_version
        return d


@dataclass
class Plan:
    operations: List[Operation] = field(default_factory=list)
    deja_fait: bool = False  # la valeur voulue est déjà l'état courant : rien à envoyer
    resultat: Dict = field(default_factory=dict)  # ce que la commande rendra (ex. nouvel id)


def construire_put(ctx: Contexte, magasin: str, id_: str, entree: Dict, famille: ClesFamille,
                   version_attendue: str, poser_localement: bool = True) -> Operation:
    """Clair scellé → chiffré pour les destinataires ÉPINGLÉS du magasin → blob posé localement."""
    entree = dict(entree, magasin=magasin, id=id_)
    try:
        clair = ci.serialiser(entree, famille.k_sceau)
    except ci.ErreurIdentite as e:
        raise ErreurCoffre(USAGE, "entrée refusée : %s" % e) from None
    destinataires, dest_sha = ctx.destinataires(magasin)
    blob = ctx.age.chiffrer(clair, destinataires)
    if len(blob) > TAILLE_MAX_ENTREE:
        raise ErreurCoffre(USAGE, "entrée trop grande (%d octets chiffrés > 64 Kio) : rien n'a été envoyé" % len(blob))
    if poser_localement:  # la lecture de ses propres écritures en aura besoin (la fusion, non)
        ctx.git.ecrire_objet(blob)
    return Operation("put", magasin, id_, version_attendue, blob, dest_sha)


def envoyer(ctx: Contexte, operations: List[Operation]) -> transport.Reponse:
    if len(operations) == 1:
        o = operations[0]
        route = "/v1/entrees/%s/%s" % (o.magasin, o.id)
        if o.op == "put":
            corps = {"age_b64": base64.b64encode(o.age or b"").decode("ascii"),
                     "version_attendue": o.version_attendue,
                     "destinataires_version": o.destinataires_version}
            return transport.appeler(ctx.config, "PUT", route, corps, borne=ctx.config.borne_ecriture)
        return transport.appeler(ctx.config, "DELETE", route, {"version_attendue": o.version_attendue},
                                 borne=ctx.config.borne_ecriture)
    return transport.appeler(ctx.config, "POST", "/v1/lots", {"operations": [o.json() for o in operations]},
                             borne=max(ctx.config.borne_api, ctx.config.borne_lot))


def _refus(rep: transport.Reponse, ctx: Contexte) -> ErreurCoffre:
    """Une réponse du service qui n'est ni un succès ni un conflit de version."""
    err = rep.erreur()
    if rep.statut == 409 and err == "destinataires_perimes":
        ctx.etat.lever_seule("epingle", "le service refuse la version de destinataires épinglée")
        return ErreurCoffre(INTEGRITE, "destinataires périmés : l'épingle ne correspond plus au dépôt")
    if rep.statut == 400 and err == "age_invalide":
        # Le service contrôle les destinataires AVANT l'en-tête (409 destinataires_perimes) : un
        # en-tête refusé ensuite est un défaut de chiffrement (stanzas ≠ destinataires épinglés).
        ctx.etat.lever_seule("age_refuse", "le service refuse l'en-tête age d'une écriture")
        return ErreurCoffre(INTEGRITE, "en-tête age refusé par le service (stanzas ≠ destinataires épinglés)")
    if 400 <= rep.statut < 500:
        return ErreurCoffre(USAGE, "requête refusée par le service (%d %s)" % (rep.statut, err or "?"))
    return ErreurCoffre(INCONNUE, "réponse %d du service : issue inconnue, relire" % rep.statut)


def ecrire(ctx: Contexte, planifier: Callable[[Lecteur], Plan], objet_perso: str = "écriture perso",
           par_cle_perso: bool = False) -> Plan:
    """Boucle d'écriture à UNE relecture. `planifier` reçoit un lecteur au commit fraîchement
    fetché et rend les opérations (ou `deja_fait`) ; il peut lever ErreurCoffre (1, 2, 8…)."""
    for tentative in (1, 2):
        base = ctx.preparer_ecriture()
        lecteur = Lecteur(ctx, objet_perso=objet_perso, par_cle_perso=par_cle_perso)
        plan = planifier(lecteur)
        if plan.deja_fait or not plan.operations:
            return plan
        try:
            rep = envoyer(ctx, plan.operations)
        except ErreurCoffre as e:
            if e.code == INCONNUE:
                # La requête est peut-être passée : la lecture suivante DOIT refetcher d'abord.
                ctx.etat.modifier(lambda d: d.update(a_rafraichir=True))
            raise
        if rep.statut in (200, 201):
            _acquitter(ctx, plan, rep, base)
            return plan
        if rep.statut == 409 and rep.erreur() in ("version", "magasin"):
            if tentative == 1:
                continue
            # Le serveur a une version que le clone n'a pas : la lecture suivante la recevra.
            ctx.etat.modifier(lambda d: d.update(a_rafraichir=True))
            raise ErreurCoffre(CONFLIT, "conflit persistant après relecture (409 %s)" % rep.erreur())
        raise _refus(rep, ctx)
    raise ErreurCoffre(CONFLIT, "conflit persistant")  # pragma: no cover — la boucle rend ou lève


def _acquitter(ctx: Contexte, plan: Plan, rep: transport.Reponse, base: str) -> None:
    corps = rep.corps if isinstance(rep.corps, dict) else {}
    commit = corps.get("commit")
    if not isinstance(commit, str) or len(commit) != 40:
        raise ErreurCoffre(INCONNUE, "acquittement sans commit lisible : issue inconnue, relire")
    attendues = {o.chemin: o.version for o in plan.operations}
    if len(plan.operations) == 1:
        rendues = {plan.operations[0].chemin: corps.get("version") if plan.operations[0].op == "put" else None}
    else:
        brutes = corps.get("versions") or {}
        rendues = {ci.chemin(*cle.split("/", 1)): v for cle, v in brutes.items() if "/" in cle}
    for chemin, version in attendues.items():
        if rendues.get(chemin, "manquante") != version:
            ctx.etat.lever_seule("version_inattendue", "%s : le service rend une autre empreinte" % chemin)
            raise ErreurCoffre(INTEGRITE, "le service rend une empreinte différente du blob envoyé (%s)" % chemin)
    ctx.noter_en_attente(attendues, commit, base)
    if not ctx.synchroniser(force=True, borne=ctx.config.borne_fetch_ecriture):
        avertir("écriture acquittée (commit %s) ; le clone n'a pas pu la recevoir : la prochaine "
                "lecture refera un fetch et, d'ici là, lira la version acquittée" % commit[:12])
    elif ctx.git.resoudre() and not ctx.git.est_ancetre(commit, ctx.git.resoudre()):
        avertir("écriture acquittée (commit %s) mais absente de la tête fetchée : ALARME" % commit[:12])


def decouper_lots(operations: List[Operation], max_ops: int = 1000, max_octets: int = 15 * 1024 * 1024
                  ) -> List[List[Operation]]:
    """Lots conformes à l'API (≤ 1 000 opérations, ≤ 16 Mio) : marge d'un Mio pour l'enveloppe
    JSON. Chaque id au plus une fois par lot : c'est à l'appelant de ne pas mêler deux versions
    du même id (un lot = UN commit = une seule version par fichier, R15)."""
    lots: List[List[Operation]] = []
    courant: List[Operation] = []
    taille = 0
    for o in operations:
        t = len(json.dumps(o.json())) + 2
        if courant and (len(courant) >= max_ops or taille + t > max_octets):
            lots.append(courant)
            courant, taille = [], 0
        courant.append(o)
        taille += t
    if courant:
        lots.append(courant)
    return lots

