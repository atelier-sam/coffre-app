"""`coffre appareils fonder` : la FONDATION de la chaîne d'autorités (FORMAT § 11, § 12, PLAN § 9.7 point 0, D4).

Aucun outil de production ne la faisait : `approuver` et `revoquer` continuent une chaîne EXISTANTE. Ici naît la
transition 1, dans UN seul commit d'administration : autorités, registre v1, sa signature, `cles/site.age`, les listes
de destinataires que le registre promet (I9), `cles/secret.age` ré-enveloppé si la liste d'infra change, la transition 1
et sa signature.

Ce que la commande reçoit, et d'où :
- le PLAN (`--plan FICHIER`, JSON à clés fermées) : les autorités (nom, clé ssh, portée) et les appareils du registre v1
  (nom, clé ssh, destinataire age, capacités, actif). Les capacités de CHAQUE appareil y sont un paramètre EXPLICITE, y
  compris celles de `mac-mini` : la décision D1 (le Mac a-t-il `lire:perso` ?) est celle de l'utilisateur, pas du code ;
- la signature : par descripteurs, comme `approuver` (Coffre.app, clé dans l'enclave). La CLI fabrique l'enveloppe
  SSHSIG et la FAIT VÉRIFIER avant d'envoyer quoi que ce soit ;
- `k_site` : extrait de `cles/perso.age` par l'enclave (UNE invite), pour poser `cles/site.age`. Jamais écrit, jamais
  affiché, jamais en argument ; il reste en mémoire de la commande.

Le déroulé :
1. PRÉPARATION (rien n'est envoyé) : refus si la chaîne est déjà fondée (épingles d'un format autre que 1, ou autorités
   déjà à la tête) ; gardes de registre ; la clé de coffre perso déduite de la liste perso d'avant est confrontée à celle
   de `perso.age` ; listes et `secret.age` ; la transition 1 lie l'état d'avant (cinq fichiers V1) à l'état d'après.
2. SIGNATURE puis VÉRIFICATION de bout en bout : la chaîne qui va partir est jouée par `transitions.verifier_adoption`,
   exactement ce que fera chaque autre appareil à son adoption. Ce qui ne passe pas ici ne part pas.
3. ENVOI (`ceremonie.envoyer`), puis ADOPTION par ce même appareil (`appareils.adopter`, avec l'ancre calculée ici : ses
   épingles passent de 1 à 3), puis `ceremonie.verifier_tete`.
4. TEMPS R : `coffre rechiffrer` pour chaque magasin dont la liste a changé (facultatif : `--sans-rechiffrer`).

Le synchroniseur de l'hôte n'est PAS lancé ici : P6 veut un diff à blanc d'abord, par l'utilisateur.
"""
from __future__ import annotations

import base64
import json
import sys
from typing import Dict, List, Tuple

from . import ancre as ancre_mod
from . import appareils, approbation, ceremonie, transitions
from . import epingles as epingles_mod
from . import registre as R
from .ageoutil import lire_destinataires
from .chaine import id_du_chemin
from .codes import INTEGRITE, USAGE, ErreurCoffre
from .contexte import Contexte, avertir
from .gitoutil import empreinte_blob

TAILLE_PLAN = 64 * 1024
USAGE_TEXTE = ("usage : coffre appareils fonder --plan <fichier> [--sans-rechiffrer] --demande-fd N --signature-fd M  "
               "(réservé à Coffre.app : l'autorité signe par descripteurs)")


def _usage(e: ErreurCoffre) -> ErreurCoffre:
    """Un défaut du PLAN est une erreur d'usage (2), pas une alarme d'intégrité : le plan vient de l'utilisateur, pas du dépôt."""
    return ErreurCoffre(USAGE, "--plan : %s" % e.message)


def lire_plan(chemin: str) -> Tuple[bytes, Dict[str, R.Appareil]]:
    """(octets de `cles/autorites.json`, appareils du registre v1) d'un plan de fondation, ou une erreur d'usage."""
    try:
        with open(chemin, "rb") as f:
            octets = f.read(TAILLE_PLAN + 1)
    except OSError:
        raise ErreurCoffre(USAGE, "--plan : fichier illisible") from None
    try:
        d = R.lire_json_ferme(octets, TAILLE_PLAN, "plan de fondation")
        R.cles_fermees(d, ("format", "autorites", "appareils"), (), "plan de fondation")
        if d["format"] != 1 or type(d["format"]) is not int:
            raise R.refus("plan de fondation : format 1 attendu")
        brutes, fiches = d["autorites"], d["appareils"]
        if not isinstance(brutes, list) or not isinstance(fiches, dict):
            raise R.refus("plan de fondation : `autorites` est un tableau, `appareils` un objet")
        autorites: List[R.Autorite] = []
        for a in brutes:
            if not isinstance(a, dict):
                raise R.refus("plan de fondation : objet d'autorité attendu")
            R.cles_fermees(a, ("nom", "cle", "portee"), (), "autorité")
            portee = a["portee"]
            if portee != "*" and not (isinstance(portee, list) and all(isinstance(t, str) for t in portee)):
                raise R.refus("autorité : `portee` est « * » ou un tableau de types de transition")
            autorites.append(R.Autorite(a["nom"], a["cle"], "*" if portee == "*" else tuple(portee)))
        appareils_: Dict[str, R.Appareil] = {}
        for nom, a in fiches.items():
            if not isinstance(a, dict):
                raise R.refus("plan de fondation : objet d'appareil attendu")
            R.cles_fermees(a, ("ssh", "age", "capacites", "actif"), (), "appareil")
            caps = a["capacites"]
            if not isinstance(caps, list) or not all(isinstance(c, str) for c in caps):
                raise R.refus("appareil : `capacites` est un tableau de chaînes")
            appareils_[nom] = R.Appareil(nom, a["ssh"], a["age"], tuple(sorted(set(caps))), a["actif"])
        octets_aut = R.octets_autorites(autorites)  # relus par `analyser_autorites` avant d'être rendus
        R.octets_registre(1, None, appareils_)  # idem pour le registre : un plan faux échoue ICI, avant tout
    except ErreurCoffre as e:
        raise _usage(e) from None
    except (KeyError, TypeError):
        raise ErreurCoffre(USAGE, "--plan : forme inattendue") from None
    return octets_aut, appareils_


def preparer_fondation(ctx: Contexte, chemin_plan: str) -> approbation.Preparation:
    octets_aut, appareils_ = lire_plan(chemin_plan)
    autorites = R.analyser_autorites(octets_aut)
    if not any(a.portee == "*" for a in autorites.liste):
        raise ErreurCoffre(USAGE, "--plan : au moins une autorité de portée « * » (qui signera la transition 1)")
    base = ctx.preparer_ecriture()
    pins = ctx.pins()
    if pins.format != 1:
        raise ErreurCoffre(USAGE, "la chaîne est déjà fondée sur cet appareil (épingles de format %d) : une fondation ne "
                                  "se rejoue pas" % pins.format)
    if ctx.git.arbre(base, [epingles_mod.CHEMIN_AUTORITES, epingles_mod.CHEMIN_REGISTRE]):
        raise ErreurCoffre(USAGE, "la tête du dépôt porte déjà une chaîne d'autorités : rien à fonder "
                                  "(« coffre appareils adopter --ancre … » pour l'adopter)")
    octets_reg = R.octets_registre(1, None, appareils_)
    registre = R.analyser_registre(octets_reg)
    R.gardes(registre, autorites, None, "ajout")  # AVANT toute signature, comme une approbation

    etat_avant = R.EtatCles({c: pins.blobs[c] for c in epingles_mod.CHEMINS_V1}, None, None, None)
    avant_listes = transitions.lire_listes(etat_avant, ctx.git.lire)
    if len(avant_listes["perso"]) != 1:
        raise ErreurCoffre(INTEGRITE, "la liste perso d'avant la fondation doit être la seule clé de coffre perso "
                                      "(%d destinataires)" % len(avant_listes["perso"]))
    cle_perso = avant_listes["perso"][0]
    # UNE invite d'enclave : `k_site` ne sort de `perso.age` que pour devenir `site.age`, et reste en mémoire.
    _, identite, k_site = ctx.deballer_perso("fondation de la chaîne : k_site pour cles/site.age")
    if ctx.age.destinataire_de(identite) != cle_perso:
        raise ErreurCoffre(INTEGRITE, "la clé de coffre perso de cles/perso.age n'est pas celle de perso/.age-recipients : "
                                      "rien n'est signé")
    attendues = R.listes_attendues(registre, cle_perso)
    blobs = dict(etat_avant.blobs)
    objets: Dict[str, bytes] = {}
    fichiers: Dict[str, bytes] = {}
    rechiffrement: Dict[str, str] = {}
    for m in R.MAGASINS:
        chemin = epingles_mod.recipients_de(m)
        if set(lire_destinataires(attendues[m].decode("ascii"))) == set(avant_listes[m]):
            continue  # même ensemble : les octets en place restent, aucun rechiffrement pour rien
        sha = empreinte_blob(attendues[m])
        blobs[chemin], objets[sha], fichiers[chemin], rechiffrement[m] = sha, attendues[m], attendues[m], sha
    if epingles_mod.recipients_de("infra") in fichiers:
        # k_secret reste le même : seul son enveloppe change, vers les nouveaux destinataires d'infra.
        secret = ctx.age.chiffrer(ctx.clair_secret_age(), lire_destinataires(attendues["infra"].decode("ascii")))
        sha = empreinte_blob(secret)
        blobs["cles/secret.age"], objets[sha], fichiers["cles/secret.age"] = sha, secret, secret
    # `site.age` est POSÉ ici, toujours, pour la liste perso d'APRÈS (un coffre neuf en a déjà un, d'avant la liste).
    clair_site = json.dumps({"format": 1, "k_site": base64.b64encode(k_site).decode("ascii")}).encode("utf-8")
    site = ctx.age.chiffrer(clair_site, lire_destinataires(attendues["perso"].decode("ascii")))
    sha_site, sha_aut, sha_reg = empreinte_blob(site), empreinte_blob(octets_aut), empreinte_blob(octets_reg)
    objets[sha_site], fichiers[epingles_mod.CHEMIN_SITE] = site, site
    objets[sha_aut], fichiers[epingles_mod.CHEMIN_AUTORITES] = octets_aut, octets_aut
    objets[sha_reg], fichiers[epingles_mod.CHEMIN_REGISTRE] = octets_reg, octets_reg
    apres = R.EtatCles(blobs, sha_aut, sha_reg, sha_site)
    transition = R.octets_transition(1, "ajout", None, etat_avant, apres, rechiffrement, octets_aut)
    entrees = {m: len([c for c in ctx.git.arbre(base, [m + "/"]) if id_du_chemin(c)]) for m in rechiffrement}
    ancre = ancre_mod.ancre(octets_aut)
    libelle = "Fonder la chaîne : %d autorité(s), %d appareil(s) (%s), ancre %s" % (
        len(autorites.liste), len(registre.appareils), ", ".join(sorted(registre.appareils)), ancre_mod.grouper(ancre))
    courant = transitions.EtatConfiance(autorites, None, etat_avant, 0, None)
    # `operation="fondation"` : la demande de signature annonce le geste, la transition reste de type `ajout`.
    return approbation.Preparation("ajout", "fondation", courant, registre, transition, fichiers, objets, rechiffrement,
                                   entrees, libelle, None, operation="fondation")


def ancre_de(prep: approbation.Preparation) -> str:
    return ancre_mod.ancre(prep.courant.autorites.octets)


def executer(ctx: Contexte, prep: approbation.Preparation, fd_demande: int, fd_signature: int, rechiffrer_: bool) -> int:
    avertir("%s — rechiffrement : %s" % (prep.libelle, approbation._resume(prep)))
    sig_registre, sig_transition = approbation.faire_signer(ctx, prep, fd_demande, fd_signature)
    ancre = ancre_de(prep)
    # Ce que chaque autre appareil fera à son adoption : la chaîne qui va partir, rejouée par le même code.
    apres = R.analyser_transition(prep.transition).apres
    chaine = transitions.ChaineDepot(
        prep.courant.autorites.octets, prep.registre.octets, sig_registre,
        {**{c: apres.blobs[c] for c in epingles_mod.CHEMINS_V1}, epingles_mod.CHEMIN_SITE: apres.site},
        [(prep.transition, sig_transition)])
    transitions.verifier_adoption(ancre, chaine, prep.lecteur(ctx))
    fichiers = dict(prep.fichiers)
    fichiers[R.CHEMIN_SIG_REGISTRE] = sig_registre
    fichiers[R.chemin_transition(1)] = prep.transition
    fichiers[R.chemin_transition(1) + ".sig"] = sig_transition
    ceremonie.envoyer(ctx, fichiers)
    appareils.adopter(ctx, ancre)  # épingles 1 → 3 par l'ancre calculée ici : le dépôt ne s'est pas jugé lui-même
    ceremonie.verifier_tete(ctx)
    sys.stdout.write("chaîne fondée : transition 1, ancre %s\n" % ancre_mod.grouper(ancre))
    sys.stdout.write("synchroniseur de l'hôte non lancé : un diff à blanc d'abord (PLAN P6, étape 2)\n")
    if rechiffrer_:
        approbation.temps_r(ctx, prep)
    elif prep.rechiffrement:
        for m in sorted(prep.rechiffrement):
            avertir("rechiffrement différé : « coffre rechiffrer %s » à lancer" % m)
    return 0


def main(argv: List[str]) -> int:
    from .principal import _options
    opts, pos = _options(argv, ("--plan", "--demande-fd", "--signature-fd"), ("--sans-rechiffrer",))
    if pos or "--plan" not in opts:
        raise ErreurCoffre(USAGE, USAGE_TEXTE)
    fd_d, fd_s = approbation._descripteurs(opts)
    ctx = Contexte()
    return executer(ctx, preparer_fondation(ctx, opts["--plan"]), fd_d, fd_s, "--sans-rechiffrer" not in opts)
