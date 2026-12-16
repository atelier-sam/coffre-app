"""Avance de l'état de confiance d'un appareil le long de la chaîne de transitions (FORMAT § 11.4-11.5).

Appelée par `Contexte.synchroniser` après chaque fetch réussi, sous le verrou de l'appareil. Trois issues :

- RIEN À FAIRE : épingles de format 1 (l'appareil n'a pas adopté de chaîne) ou de format 2 (lues, jamais avancées :
  pas de migration 2 → 3), ou la tête n'a pas de transition de plus ;
- AVANCE : les transitions `n0+1 … N` de la tête se vérifient TOUTES (`transitions.rejouer`, depuis les épingles et
  les seules autorités qu'elles désignent), et les épingles sont réécrites en UNE fois (fichier temporaire +
  renommage) à l'état d'après la dernière ;
- ALARME : `recul-transition` (le dépôt présente un `n` plus petit que l'épingle : rollback du serveur) ou
  `bifurcation` (la transition `n0` du dépôt n'a pas les octets de celle adoptée). Les deux BLOQUENT les écritures
  et ne se lèvent que d'elles-mêmes quand le dépôt redevient celui que l'appareil a adopté.

Une transition refusée (signature, chaîne, registre, cohérence) n'avance RIEN et ne lève pas d'alarme propre : la
tête n'est plus celle des épingles, l'alarme `epingle` (écritures refusées) la dit déjà ; le motif est rendu à l'appelant
pour stderr. Les transitions se prennent par lots bornés (`LOT_MAX`) : un dépôt qui en présente des milliers ne fait pas
tourner `ssh-keygen` indéfiniment, la suite vient au fetch suivant.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Tuple

from . import epingles as epingles_mod
from . import registre as R
from . import transitions
from .codes import ErreurCoffre

LOT_MAX = 256
_RX = re.compile(r"cles/transitions/([1-9][0-9]*)\.json(\.sig)?")


@dataclass
class Resultat:
    avancee: bool = False
    alarmes: List[Tuple[str, str]] = field(default_factory=list)  # (type, détail) à lever
    a_baisser: List[str] = field(default_factory=list)
    messages: List[str] = field(default_factory=list)  # pour stderr


def transitions_de_tete(ctx, tete: str):
    """({n: empreinte du .json}, {n: empreinte du .sig}) des fichiers `cles/transitions/` de la tête."""
    return transitions_du_depot(ctx.git, tete)


def transitions_du_depot(git, tete: str):
    """Idem sur un `Git` quelconque (le restaurateur de secours n'a pas de contexte d'appareil, seulement un clone)."""
    jsons, sigs = {}, {}
    for chemin, sha in git.arbre(tete, [R.DOSSIER_TRANSITIONS]).items():
        m = _RX.fullmatch(chemin)
        if m:
            (sigs if m.group(2) else jsons)[int(m.group(1))] = sha
    return jsons, sigs


def tenter(ctx, tete: str, **options) -> Resultat:
    res = Resultat()
    pins = ctx.pins()
    if pins.format != epingles_mod.FORMAT_COURANT:  # 1 : pas de chaîne adoptée ; 2 : lu, jamais avancé (pas de migration)
        return res
    jsons, sigs = transitions_de_tete(ctx, tete)
    haut, n0 = max(jsons, default=0), pins.transition
    if haut < n0:
        res.alarmes.append(("recul-transition", "le dépôt présente la transition %d, l'épingle est à la %d : "
                                                "le serveur a reculé" % (haut, n0)))
        return res
    if n0 >= 1:
        try:
            adoptee = R.sha256_hex(ctx.git.lire(jsons[n0])) if n0 in jsons else None
        except ErreurCoffre:
            adoptee = None
        if adoptee != pins.empreinte:
            res.alarmes.append(("bifurcation", "la transition %d du dépôt n'est pas celle que cet appareil a adoptée" % n0))
            return res
    res.a_baisser += ["recul-transition", "bifurcation"]
    if haut == n0:
        return res
    jusqu_a = min(haut, n0 + LOT_MAX)
    manquantes = [n for n in range(n0 + 1, jusqu_a + 1) if n not in jsons or n not in sigs]
    if manquantes:
        res.messages.append("transition %d incomplète au dépôt (fichier ou signature absent) : rien adopté" % manquantes[0])
        return res
    lecteur = ctx.git.lire
    try:
        courant = transitions.etat_de_confiance(pins.blobs, pins.blobs[epingles_mod.CHEMIN_AUTORITES],
                                                pins.blobs[epingles_mod.CHEMIN_REGISTRE], n0, pins.empreinte, lecteur)
        apres = transitions.rejouer(courant, ((lecteur(jsons[n]), lecteur(sigs[n])) for n in range(n0 + 1, jusqu_a + 1)),
                                    lecteur, **options)
        if jusqu_a == haut:
            # R15 : le `.sig` du registre de TÊTE ne dit rien d'un registre intermédiaire (lot borné) : on ne le juge qu'en
            # atteignant la tête. Absent ou faux, l'hôte refuserait ce registre : l'appareil n'avance pas sans lui.
            en_tete = ctx.git.arbre(tete, [R.CHEMIN_REGISTRE, R.CHEMIN_SIG_REGISTRE])
            # R15b : le `.sig` vaut pour le registre que la dernière transition DÉSIGNE ; si `registre.json` en tête a
            # d'autres octets, l'hôte lirait ceux-là avec cette signature et refuserait. L'appareil n'avance donc pas :
            # sans ce contrôle il écrivait ses épingles, et l'alarme `epingle` démentait l'avance une fois faite.
            if en_tete.get(R.CHEMIN_REGISTRE) != apres.etat.registre:
                raise R.refus("registre de tête (%s) différent de celui que la dernière transition désigne" % R.CHEMIN_REGISTRE)
            sha_sig = en_tete.get(R.CHEMIN_SIG_REGISTRE)
            if sha_sig is None:
                raise R.refus("registre de tête sans signature (%s)" % R.CHEMIN_SIG_REGISTRE)
            transitions.verifier_signature_registre(apres.autorites, apres.registre.octets, lecteur(sha_sig),
                                                    R.analyser_transition(lecteur(jsons[haut])).type, **options)
    except ErreurCoffre as e:
        res.messages.append("transition refusée, état de confiance gardé (code %d) : %s" % (e.code, e.message))
        return res
    blobs = dict(apres.etat.blobs)
    blobs[epingles_mod.CHEMIN_AUTORITES], blobs[epingles_mod.CHEMIN_REGISTRE] = apres.etat.autorites, apres.etat.registre
    blobs[epingles_mod.CHEMIN_SITE] = apres.etat.site  # jamais null : `_controler_site` l'interdit après la fondation
    epingles_mod.ecrire_v3(ctx.config.epingles, blobs, apres.n, apres.empreinte)
    ctx.invalider_epingles()
    res.avancee = True
    return res
