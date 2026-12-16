"""Vérification de la chaîne de transitions (FORMAT § 11.4) : ce qu'un appareil croit, et pourquoi.

Le dépôt vient du serveur, que le modèle de menace dit compromis. Un appareil n'avance donc son état de
confiance (ses épingles) que par une transition dont CHAQUE condition est vérifiée ici, dans l'ordre :

1. `n` et `precedent` : la suivante de celle adoptée, accrochée par le SHA-256 de ses octets (rollback et
   bifurcation se voient à ce lien) ;
2. `avant` = l'état adopté (blobs, autorités, registre) : aucune lacune entre deux transitions ;
3. la SIGNATURE, par une autorité de l'état AVANT (jamais d'APRÈS : une transition ne s'auto-autorise pas), dans
   la portée du type, espace de noms de CETTE autorité (`ssh-keygen -Y verify`, jamais une autre arithmétique) ;
4. les autorités d'APRÈS : portées par la transition (`autorites_b64`) et d'empreinte exacte ;
5. le registre d'APRÈS : version + 1, `precedent` = SHA-256 de l'ancien, forme fermée ;
6. la COHÉRENCE (I9) du registre avec les listes de destinataires d'APRÈS, et toute liste changée annoncée dans
   `rechiffrement` ;
7. pour `revocation` et `remplacer-autorite` : l'état d'après ne GAGNE rien (aucun appareil, aucune capacité,
   aucun destinataire de plus) ;
8. `cles/site.age` (transition de format 2, FORMAT § 12) : jamais retiré, posé seulement par la fondation, et
   changé SI ET SEULEMENT SI la liste perso change (la liste est son jeu de destinataires, `site.age` la suit).

Un vérificateur absent fait REFUSER (code 10), jamais passer. Ce module ne lit rien lui-même : on lui passe un
`lecteur(empreinte) -> octets` (en production `Git.lire`, qui contrôle l'empreinte de l'objet lu).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from . import ancre as ancre_mod
from . import registre as R
from . import signatures
from .ageoutil import lire_destinataires
from .codes import INTEGRITE, ErreurCoffre
from .gitoutil import empreinte_blob

Lecteur = Callable[[str], bytes]


@dataclass(frozen=True)
class EtatConfiance:
    """Ce que l'appareil croit à l'instant `n` : les autorités en vigueur, le registre, les empreintes."""

    autorites: Optional[R.Autorites]  # None seulement pour la transition `k` d'une adoption (voir `verifier_adoption`)
    registre: Optional[R.Registre]
    etat: R.EtatCles
    n: int
    empreinte: Optional[str]  # SHA-256 des octets de la transition `n` ; None tant que n = 0


@dataclass(frozen=True)
class ChaineDepot:
    """Ce qu'un clone présente à une adoption : la tête des fichiers de clés et TOUTES les transitions."""

    autorites: bytes
    registre: bytes
    signature_registre: bytes
    blobs: Dict[str, str]  # empreintes des cinq fichiers V1 à la tête, et de `cles/site.age` s'il y figure
    transitions: List[Tuple[bytes, bytes]]  # (octets, signature) pour n = 1, 2, …, N


def _recipients(magasin: str) -> str:
    return "%s/.age-recipients" % magasin


def lire_listes(etat: R.EtatCles, lecteur: Lecteur) -> Dict[str, List[str]]:
    return {m: lire_destinataires(lecteur(etat.blobs[_recipients(m)]).decode("utf-8", "replace")) for m in R.MAGASINS}


def _ne_gagne_rien(avant: Optional[R.Registre], apres: R.Registre, listes_avant: Optional[Dict[str, List[str]]],
                   listes_apres: Dict[str, List[str]]) -> None:
    anciens = {n: a for n, a in (avant.appareils.items() if avant else []) if a.actif}
    for a in apres.actifs():
        ancien = anciens.get(a.nom)
        if ancien is None or ancien.ssh != a.ssh or ancien.age != a.age or not set(a.capacites) <= set(ancien.capacites):
            raise R.refus("transition : ce type ne peut rien ajouter (appareil, clé ou capacité de plus)")
    if listes_avant is not None:
        for m in R.MAGASINS:
            if not set(listes_apres[m]) <= set(listes_avant[m]):
                raise R.refus("transition : ce type ne peut ajouter aucun destinataire")


def _controler(courant: EtatConfiance, t: R.Transition, lecteur: Lecteur) -> EtatConfiance:
    """Tout sauf la signature (celle-ci a besoin des autorités d'AVANT, que l'adoption n'a pas toujours)."""
    if t.n != courant.n + 1:
        raise R.refus("chaîne : la transition %d suit la %d, pas la %d" % (t.n, t.n - 1, courant.n))
    if t.precedent != courant.empreinte:
        raise R.refus("chaîne rompue : `precedent` ≠ SHA-256 de la transition adoptée")
    if t.avant != courant.etat:
        raise R.refus("chaîne : l'état AVANT de la transition %d n'est pas celui adopté" % t.n)
    autorites = courant.autorites
    if t.autorites_octets is not None:
        if empreinte_blob(t.autorites_octets) != t.apres.autorites:
            raise R.refus("transition %d : les autorités portées n'ont pas l'empreinte annoncée" % t.n)
        autorites = R.analyser_autorites(t.autorites_octets)
    if t.apres.registre is None:
        raise R.refus("transition %d : l'état APRÈS n'a pas de registre" % t.n)
    registre = R.analyser_registre(lecteur(t.apres.registre))
    version = courant.registre.version + 1 if courant.registre else 1
    precedent = R.sha256_hex(courant.registre.octets) if courant.registre else None
    if registre.version != version or registre.precedent != precedent:
        raise R.refus("transition %d : le registre n'est pas le suivant de l'adopté (version, précédent)" % t.n)
    listes = lire_listes(t.apres, lecteur)
    R.coherence(registre, listes)
    listes_avant = lire_listes(t.avant, lecteur) if courant.registre is not None else None
    for m in R.MAGASINS:
        if listes_avant is not None and t.apres.blobs[_recipients(m)] != t.avant.blobs[_recipients(m)] \
                and m not in t.rechiffrement:
            raise R.refus("transition %d : la liste de %s change sans être annoncée dans `rechiffrement`" % (t.n, m))
    # `reprise` AUSSI (revue AVAL R3) : FORMAT § 11.2 dit du secours — le seul à signer une reprise — qu'il « ne peut ni
    # ajouter un appareil ni ajouter un destinataire ». Une reprise ne fait que RETIRER (la perte du Mac) et changer les
    # autorités ; le jour où elle devra aussi accorder quelque chose, ce sera un `ajout` signé par la NOUVELLE autorité.
    if t.type in ("revocation", "remplacer-autorite", "reprise"):
        _ne_gagne_rien(courant.registre, registre, listes_avant, listes)
    _controler_site(t)
    return EtatConfiance(autorites, registre, t.apres, t.n, t.empreinte)


def _controler_site(t: R.Transition) -> None:
    """Les trois règles de `cles/site.age` (FORMAT § 12), une par garde : chacune a son banc et sa mutation."""
    avant, apres = t.avant.site, t.apres.site
    if avant is not None and apres is None:
        raise R.refus("transition %d : %s ne repasse jamais à null" % (t.n, R.CHEMIN_SITE))
    if avant is None and apres is not None and t.avant.autorites is not None:
        raise R.refus("transition %d : %s n'est posé que par la transition de fondation" % (t.n, R.CHEMIN_SITE))
    if avant is not None:
        perso = _recipients("perso")
        if (apres != avant) != (t.apres.blobs[perso] != t.avant.blobs[perso]):
            raise R.refus("transition %d : %s change si et seulement si la liste de destinataires de perso change"
                          % (t.n, R.CHEMIN_SITE))


def verifier_transition(courant: EtatConfiance, octets: bytes, signature: bytes, lecteur: Lecteur,
                        **options) -> EtatConfiance:
    """L'état de confiance APRÈS la transition `octets`, ou une exception (8, ou 10 si le vérificateur manque)."""
    t = R.analyser_transition(octets)
    if courant.autorites is None:
        raise R.refus("transition : aucune autorité d'AVANT pour la vérifier")
    candidates = [(a.nom, a.cle, a.espace) for a in courant.autorites.candidates(t.type)]
    if not candidates:
        raise R.refus("transition %d : aucune autorité n'a la portée du type" % t.n)
    signatures.verifier_parmi(t.octets, signature, candidates, **options)  # SignatureFausse (8) ou VerificateurAbsent (10)
    return _controler(courant, t, lecteur)


def rejouer(courant: EtatConfiance, transitions: Sequence[Tuple[bytes, bytes]], lecteur: Lecteur,
            **options) -> EtatConfiance:
    for octets, signature in transitions:
        courant = verifier_transition(courant, octets, signature, lecteur, **options)
    return courant


def etat_de_confiance(blobs: Dict[str, str], autorites: str, registre: str, n: int, empreinte: Optional[str],
                      lecteur: Lecteur) -> EtatConfiance:
    """L'état de confiance d'un appareil depuis ses épingles format 3 (objets lus PAR EMPREINTE).

    `blobs` est le dictionnaire des épingles : `cles/site.age` y est lu s'il y figure (format 3 : toujours)."""
    return EtatConfiance(R.analyser_autorites(lecteur(autorites)), R.analyser_registre(lecteur(registre)),
                         R.EtatCles({c: blobs[c] for c in R.CHEMINS_V1}, autorites, registre, blobs.get(R.CHEMIN_SITE)),
                         n, empreinte)


def verifier_signature_registre(autorites: R.Autorites, registre: bytes, signature: bytes, type_derniere: str,
                                *, quand: str = "registre de tête", **options) -> str:
    """Le nom de l'autorité qui a signé (`coffre-registre`) le registre de TÊTE, ou une exception (FORMAT § 11.3).

    Le registre est déjà LIÉ par la transition signée (`apres.registre`, § 11.4) : ce contrôle n'ajoute pas de barrière
    contre un faussaire, il garde l'appareil d'accord avec l'hôte, qui n'applique QUE ce `.sig` (un registre sans bonne
    signature y est refusé, code 3). Une autorité de portée limitée (le secours) ne vaut que pour une `reprise`.
    Un point unique pour l'adoption ET l'avance : deux lectures de la même règle finissent par diverger."""
    signataire = signatures.verifier_parmi(
        registre, signature, [(a.nom, a.cle, "coffre-registre") for a in autorites.liste], **options)
    if autorites.par_nom(signataire).portee != "*" and type_derniere != "reprise":
        raise R.refus("%s : registre signé par une autorité limitée hors d'une reprise" % quand)
    return signataire


def verifier_adoption(ancre_saisie: str, chaine: ChaineDepot, lecteur: Lecteur, **options) -> EtatConfiance:
    """L'état de confiance qu'un appareil NEUF peut adopter, ou une exception : son seul point de naissance.

    L'ancre (100 bits, obtenue hors bande) épingle les autorités de la tête. La chaîne est rejouée depuis la
    DERNIÈRE transition qui a changé les autorités (celle-ci est crue sur l'ancre : sa signature est celle
    d'une autorité d'avant, que cet appareil n'a jamais vue) ; toutes les suivantes sont vérifiées entièrement.
    """
    if not ancre_mod.egales(ancre_mod.ancre(chaine.autorites), ancre_saisie):
        raise R.refus("adoption refusée : l'ancre ne correspond pas aux autorités présentées par le dépôt")
    autorites = R.analyser_autorites(chaine.autorites)
    registre = R.analyser_registre(chaine.registre)
    if not chaine.transitions:
        raise R.refus("adoption refusée : le dépôt ne porte aucune transition")
    transitions = []
    for i, (octets, _) in enumerate(chaine.transitions, 1):
        t = R.analyser_transition(octets)
        if t.n != i or t.precedent != (transitions[-1].empreinte if transitions else None):
            raise R.refus("adoption refusée : chaîne de transitions rompue ou incomplète")
        if transitions and transitions[-1].apres != t.avant:
            raise R.refus("adoption refusée : lacune entre deux transitions")
        transitions.append(t)
    attendu = R.EtatCles({c: chaine.blobs[c] for c in R.CHEMINS_V1}, empreinte_blob(chaine.autorites),
                         empreinte_blob(chaine.registre), chaine.blobs.get(R.CHEMIN_SITE))
    derniere = transitions[-1]
    if derniere.apres != attendu:
        raise R.refus("adoption refusée : la tête des fichiers de clés n'est pas l'état APRÈS de la dernière transition")
    # Le registre de la tête est signé par une autorité ; une autorité limitée ne vaut que pour une `reprise`.
    verifier_signature_registre(autorites, chaine.registre, chaine.signature_registre, derniere.type,
                                quand="adoption refusée", **options)
    k = max((t.n for t in transitions if t.avant.autorites != t.apres.autorites), default=0)
    if k:
        depart_t = transitions[k - 1]
        if depart_t.autorites_octets != chaine.autorites:
            raise R.refus("adoption refusée : les autorités de la tête ne sont pas celles portées par la transition %d" % k)
        avant_k = EtatConfiance(None, R.analyser_registre(lecteur(depart_t.avant.registre))
                                if depart_t.avant.registre else None, depart_t.avant, k - 1,
                                transitions[k - 2].empreinte if k > 1 else None)
        courant = _controler(avant_k, depart_t, lecteur)
        courant = EtatConfiance(autorites, courant.registre, courant.etat, courant.n, courant.empreinte)
    else:
        premiere = transitions[0]
        if premiere.avant.autorites != attendu.autorites:
            raise R.refus("adoption refusée : les autorités de la tête ne sont pas celles de la première transition")
        courant = EtatConfiance(autorites, R.analyser_registre(lecteur(premiere.avant.registre))
                                if premiere.avant.registre else None, premiere.avant, 0, None)
    # Rejouées ENTIÈREMENT (signature comprise) : toutes celles d'après `k`, ou toutes si les autorités n'ont jamais changé.
    reste = [(octets, sig) for (octets, sig), t in zip(chaine.transitions, transitions) if t.n > k]
    return rejouer(courant, reste, lecteur, **options)
