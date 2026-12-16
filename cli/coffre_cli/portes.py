"""Les portes qui mènent à la clé perso d'une commande (FORMAT § 12, PLAN § 9.4, docs/SESSION.md).

Trois portes, essayées dans cet ordre par `Contexte.cles_perso`, SANS repli de l'une sur l'autre :

1. la SESSION de Coffre.app, si le processus en a reçu une (`contexte.installer_session`) ;
2. l'ENCLAVE, si le fichier d'identité de l'enclave existe (`Contexte.deballer_perso`) : l'invite macOS ;
3. l'APPAREIL, sinon : `cles/site.age` lu par son épingle, ouvert par la clé fichier de l'appareil.

Pourquoi « jamais de repli » : une enclave qui existe et échoue (mot de passe refusé, clé matérielle absente) ne
rend pas la clé perso à une autre porte derrière le dos de l'appelant. Sans cela, l'échec d'une porte forte ferait
tomber sur une porte plus faible, et un refus ne dirait plus rien de celui qui le subit.

La porte appareil ne donne PAS la clé de coffre perso : seulement `k_site` (identifiant et sceau des entrées perso,
FORMAT § 4 et § 6). L'identité qu'elle rend dans `ClesPerso.identite` est celle de l'appareil lui-même, que les
entrées perso ont été chiffrées pour (invariant I9 : tout appareil `lire:perso` est destinataire de `perso`), si bien
que les consommateurs (`depot.py`, `cache.py`, `rechiffrer.py`, `commandes.py`) ne changent pas.

Le TÉMOIN `verifier_k_site` est commun à la session et à la porte appareil : un `k_site` qui ne scelle pas les entrées
déjà commitées ferait écrire une identité sous un id et un sceau faux, découverte à la relecture par la vraie clé.
"""
from __future__ import annotations

import json
import re
from typing import Optional

import coffre_identite as ci

from . import epingles as epingles_mod
from .codes import INTEGRITE, ErreurCoffre

# « Aucune porte » rend INTEGRITE (8), comme avant ce chantier : une enclave dont le fichier manque faisait déjà
# « identité introuvable » (8), et Coffre.app, l'hôte du navigateur et le serveur MCP lisent ce code. Un code neuf
# casserait des appelants pour une nuance que le message dit déjà.
from .contexte import (CLE_AGE, ClesPerso, Contexte, avertir, cles_perso_de, processus_parent, valider_clair_site)

_ENTREE_PERSO = re.compile(r"perso/[0-9a-f]{2}/([0-9a-f]{32})\.age")


def verifier_k_site(ctx: Contexte, identite: str, cles: ClesPerso, source: str, consequence: str,
                    si_non_dechiffrable: Optional[str] = None) -> None:
    """Le `k_site` de `cles` SCELLE-t-il ce coffre ?

    L'étape qui prouve que la CLÉ ouvre le coffre ne lie pas `k_site` à elle, sinon l'honnêteté de la source. Un `k_site`
    faux faisait écrire une identité NEUVE sous un id et un sceau faux, découverte seulement à la relecture par la vraie
    clé. On relit donc UNE entrée perso déjà commitée (la première de l'arbre, déterministe) et l'on vérifie son id et son
    sceau par les clés dérivées du `k_site` reçu : la vérification même de la lecture (`ci.verifier`).

    Pas par `Lecteur.lire` : un échec y lève l'alarme d'INTÉGRITÉ du coffre, or c'est la source du `k_site` (la session,
    `site.age`) qui serait fausse, pas le coffre. Une lecture d'arbre, un objet, un déchiffrement par commande.

    `si_non_dechiffrable` : ce que dit un témoin que `identite` n'ouvre pas, SI ce cas a un sens propre. Pour la porte
    appareil, c'est la fenêtre T → R (FORMAT § 12) : l'appareil est déjà destinataire de la liste mais ses entrées ne sont
    pas encore rechiffrées pour lui ; ce n'est ni un coffre altéré ni une clé fausse. `None` : l'erreur d'age remonte
    telle quelle (une session détient la clé de coffre, destinataire de toutes les entrées : un échec y est anormal).

    Magasin perso vide : aucune entrée ne scelle encore rien, la garde n'a rien à comparer et se tait (la première
    écriture fixera le `k_site` ; en production le magasin porte 2 582 entrées)."""
    if not ctx.git.existe():
        return
    tete = ctx.commit or ctx.git.resoudre()
    if tete is None:
        return
    temoins = sorted((c, sha) for c, sha in ctx.git.arbre(tete, ["perso"]).items() if _ENTREE_PERSO.fullmatch(c))
    if not temoins:
        return
    chemin, sha = temoins[0]
    id_ = _ENTREE_PERSO.fullmatch(chemin).group(1)
    try:
        clair = ctx.age.dechiffrer_memoire(ctx.git.lire(sha), identite)
    except ErreurCoffre:
        if si_non_dechiffrable is None:
            raise
        # Le dire « faux » ferait lever une alarme à tort : c'est un état d'attente, pas une altération.
        raise ErreurCoffre(INTEGRITE, "%s : le témoin %s… n'est pas chiffré pour cette clé (%s)"
                           % (source, id_[:8], si_non_dechiffrable)) from None
    try:
        ci.verifier(clair, "perso", id_, cles.famille.k_id, cles.famille.k_sceau)
    except ci.ErreurIntegrite:
        raise ErreurCoffre(INTEGRITE, "%s : ce k_site ne scelle pas les entrées de ce coffre (témoin %s…) — %s"
                           % (source, id_[:8], consequence)) from None


def identite_appareil(chemin: str) -> str:
    """La clé fichier de l'appareil (`AGE-SECRET-KEY-1…`), lue EN MÉMOIRE pour la commande, jamais réécrite ni citée.

    Le fichier est celui des clés `age-keygen` : des lignes de commentaire (`#`) et la clé."""
    try:
        with open(chemin, "r", encoding="ascii") as f:
            lignes = [l.strip() for l in f.read().splitlines() if l.strip() and not l.startswith("#")]
    except (OSError, UnicodeDecodeError):
        raise ErreurCoffre(INTEGRITE, "aucune porte perso sur cet appareil : ni enclave, ni clé fichier lisible (%s)"
                           % chemin) from None
    if len(lignes) != 1 or not CLE_AGE.fullmatch(lignes[0]):
        raise ErreurCoffre(INTEGRITE, "porte appareil : la clé fichier (%s) n'est pas une clé age" % chemin)
    return lignes[0]


def porte_appareil(ctx: Contexte, objet: str) -> ClesPerso:
    """La clé perso d'un appareil APPROUVÉ sans enclave : `k_site` par `cles/site.age` (FORMAT § 12).

    Ordre, chaque étape un refus nommé (rien n'est écrit, aucune clé n'est affichée) :
    1. les épingles portent `cles/site.age` (format 3) — sinon aucune porte, c'est l'état d'un appareil jamais fondé ;
    2. l'identité de l'appareil figure dans `perso/.age-recipients` ÉPINGLÉ (sinon : pas destinataire du perso) ;
    3. `site.age`, lu PAR SON ÉPINGLE, s'ouvre avec cette identité et son clair est de la forme du § 12.1 ;
    4. le témoin : une entrée perso déjà commitée doit se vérifier avec les clés dérivées de ce `k_site`."""
    pins = ctx.pins()
    if pins.format < 3 or epingles_mod.CHEMIN_SITE not in pins.blobs:
        raise ErreurCoffre(INTEGRITE, "aucune porte perso sur cet appareil : pas d'enclave (%s absent) et %s n'est pas "
                                  "épinglé (épingles de format %d)" % (ctx.config.identite_enclave,
                                                                      epingles_mod.CHEMIN_SITE, pins.format))
    identite = identite_appareil(ctx.config.cle_infra)
    destinataires, _ = ctx.destinataires("perso")
    if ctx.age.destinataire_de(identite) not in destinataires:
        raise ErreurCoffre(INTEGRITE, "porte appareil : cet appareil n'est pas destinataire de perso/.age-recipients "
                                      "épinglé (capacité lire:perso absente ou approbation pas encore adoptée)")
    avertir("lecture perso par l'appareil : %s, par %s" % (objet, processus_parent(ctx.config)))
    try:
        clair = ctx.age.dechiffrer_memoire(ctx.fichier_epingle(epingles_mod.CHEMIN_SITE), identite)
    except ErreurCoffre:
        raise ErreurCoffre(INTEGRITE, "porte appareil : %s ne s'ouvre pas avec la clé de cet appareil"
                           % epingles_mod.CHEMIN_SITE) from None
    try:
        d = json.loads(clair.decode("utf-8"))
    except ValueError:
        raise ErreurCoffre(INTEGRITE, "%s : clair illisible" % epingles_mod.CHEMIN_SITE) from None
    k_site = valider_clair_site(d, INTEGRITE, epingles_mod.CHEMIN_SITE)
    cles = cles_perso_de(identite, k_site)
    verifier_k_site(ctx, identite, cles, "porte appareil (%s)" % epingles_mod.CHEMIN_SITE,
                    "fichier refusé, aucune lecture ni écriture perso",
                    si_non_dechiffrable="rechiffrement du perso pas encore fait pour cet appareil ?")
    return cles
