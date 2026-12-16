"""`coffre appareils` : ce que le registre VÉRIFIÉ dit des appareils, et l'adoption de la chaîne (FORMAT § 11.5-11.6).

- `coffre appareils [--json]` : le registre est lu par l'empreinte ÉPINGLÉE (jamais au chemin courant du dépôt,
  qui vient du serveur), avec le compteur de rechiffrement que cet appareil tient (« infra 412/668 »).
- `coffre appareils adopter --ancre A` : le SEUL point de naissance des épingles de format 2 (`epingles.adopter`).
  L'ancre vient de Coffre.app, hors bande ; ce que le dépôt présente est jugé contre elle, jamais l'inverse.

- `coffre appareils moi [--json] [--synchroniser]` : QUI est cet appareil pour le registre vérifié (nom, actif,
  capacités). Lu par la clé ssh de l'appareil : la partie publique (`<ssh_cle>.pub`) est comparée à celle des fiches
  du registre ÉPINGLÉ — jamais un nom déclaré. Réponse de la couche qui doit n'annoncer que ce qu'un appareil peut
  faire (le serveur MCP, docs/MCP.md § 3) : elle ne l'élargit jamais, le service et le portier font foi.

Le compteur de rechiffrement n'existe que sur l'appareil qui a joué `coffre rechiffrer` (son journal de reprise
`rechiffrer-<magasin>.json`) : les autres ne savent pas où en est le temps R, et le disent (« non suivi ici »).
"""
from __future__ import annotations

import json
import os
import sys
from typing import Dict, List, Optional

from . import ancre as ancre_mod
from . import avance
from . import epingles as epingles_mod
from . import gitoutil
from . import registre as R
from . import signatures
from . import transitions
from .chaine import id_du_chemin
from .codes import CONNEXION, INTEGRITE, USAGE, ErreurCoffre
from .contexte import Contexte, avertir

TRANSITIONS_MAX = 10000  # une chaîne plus longue n'est pas une chaîne : on refuse de la charger en mémoire


def charger_chaine(ctx: Contexte) -> transitions.ChaineDepot:
    """Tout ce que la tête du clone présente pour une adoption (lu par empreinte de blob, une fois chacun)."""
    tete = ctx.git.resoudre()
    if tete is None:
        raise ErreurCoffre(CONNEXION, "dépôt absent : aucun fetch n'a réussi, rien à adopter")
    arbre = ctx.git.arbre(tete, list(epingles_mod.CHEMINS_V3) + [R.CHEMIN_SIG_REGISTRE, R.DOSSIER_TRANSITIONS])
    for c in epingles_mod.CHEMINS_V2 + (R.CHEMIN_SIG_REGISTRE,):
        if c not in arbre:
            raise ErreurCoffre(INTEGRITE, "le dépôt ne porte pas de chaîne d'autorités (%s absent) : rien à adopter" % c)
    # `cles/site.age` peut manquer (dépôt de format 2) : `epingles.adopter` le refuse alors, avec son propre message.
    site = {epingles_mod.CHEMIN_SITE: arbre[epingles_mod.CHEMIN_SITE]} if epingles_mod.CHEMIN_SITE in arbre else {}
    jsons, sigs = avance.transitions_de_tete(ctx, tete)
    haut = max(jsons, default=0)
    if haut == 0 or haut > TRANSITIONS_MAX or set(jsons) != set(range(1, haut + 1)) or set(sigs) != set(jsons):
        raise ErreurCoffre(INTEGRITE, "chaîne de transitions absente, trouée ou démesurée au dépôt")
    return transitions.ChaineDepot(
        autorites=ctx.git.lire(arbre[epingles_mod.CHEMIN_AUTORITES]),
        registre=ctx.git.lire(arbre[epingles_mod.CHEMIN_REGISTRE]),
        signature_registre=ctx.git.lire(arbre[R.CHEMIN_SIG_REGISTRE]),
        blobs={**{c: arbre[c] for c in epingles_mod.CHEMINS_V1}, **site},
        transitions=[(ctx.git.lire(jsons[n]), ctx.git.lire(sigs[n])) for n in range(1, haut + 1)])


def adopter(ctx: Contexte, ancre: str) -> int:
    if not ancre_mod.normaliser(ancre) or any(c not in ancre_mod.ALPHABET for c in ancre_mod.normaliser(ancre)) \
            or len(ancre_mod.normaliser(ancre)) != ancre_mod.LONGUEUR_ANCRE:
        raise ErreurCoffre(USAGE, "--ancre : %d caractères (0-9 A-Z sans I L O U), lue dans Coffre.app" % ancre_mod.LONGUEUR_ANCRE)
    if ctx.synchroniser(force=True, borne=ctx.config.borne_fetch_ecriture) is False and ctx.git.resoudre() is None:
        raise ErreurCoffre(CONNEXION, "fetch impossible : rien n'a été adopté")
    pins = epingles_mod.adopter(ctx.config.epingles, ancre, charger_chaine(ctx), ctx.git.lire)
    ctx.invalider_epingles()
    ctx.synchroniser(force=True, borne=ctx.config.borne_fetch_ecriture)  # l'alarme « appareil non migré » tombe ici
    registre = R.analyser_registre(ctx.git.lire(pins.blobs[epingles_mod.CHEMIN_REGISTRE]))
    sys.stdout.write("adopté : transition %d, registre v%d, %d appareil(s) actif(s)\n"
                     % (pins.transition, registre.version, len(registre.actifs())))
    return 0


# ── compteur de rechiffrement ──────────────────────────────────────────────────────────────────────


def compteur_rechiffrement(ctx: Contexte, magasin: str) -> Optional[Dict[str, int]]:
    """{faits, total} pour la liste de destinataires ÉPINGLÉE, ou None si cet appareil ne suit pas ce temps R."""
    try:
        with open(ctx.config.chemin_etat("rechiffrer-%s.json" % magasin), encoding="utf-8") as f:
            journal = json.load(f)
    except (OSError, ValueError):
        return None
    _, sha = ctx.destinataires(magasin)
    if not isinstance(journal, dict) or journal.get("destinataires") != sha or not isinstance(journal.get("faits"), dict):
        return None
    tete = ctx.git.resoudre()
    total = len([c for c in ctx.git.arbre(tete, [magasin + "/"]) if id_du_chemin(c)]) if tete else 0
    return {"faits": min(len(journal["faits"]), total), "total": total}


def lister(ctx: Contexte, en_json: bool) -> int:
    pins = ctx.pins()
    if pins.format != epingles_mod.FORMAT_COURANT:
        # Format 2 : adopter est REFUSÉ (R12), on ne conseille pas la commande.
        message = MOTIF_FORMAT_2 if pins.format == 2 else (
            "aucune chaîne adoptée (épingles de format %d, il faut le 3) : « coffre appareils adopter --ancre <ancre> », "
            % pins.format + "ancre lue dans Coffre.app")
        if en_json:
            sys.stdout.write(json.dumps({"adopte": False, "message": message}, ensure_ascii=False) + "\n")
        else:
            sys.stdout.write(message + "\n")
        return 0
    registre = R.analyser_registre(ctx.git.lire(pins.blobs[epingles_mod.CHEMIN_REGISTRE]))
    octets_autorites = ctx.git.lire(pins.blobs[epingles_mod.CHEMIN_AUTORITES])
    autorites = R.analyser_autorites(octets_autorites)
    # L'ancre que Coffre.app affiche dans la commande à coller sur un appareil neuf : calculée ICI, sur les octets
    # ÉPINGLÉS, par la seule implémentation de FORMAT § 11.6 (l'app ne recalcule aucune formule, revue I12).
    ancre = ancre_mod.grouper(ancre_mod.ancre(octets_autorites))
    compteurs = {m: compteur_rechiffrement(ctx, m) for m in R.MAGASINS}
    if en_json:
        sys.stdout.write(json.dumps({
            "adopte": True, "transition": pins.transition, "ancre": ancre, "registre": {"version": registre.version},
            "autorites": [{"nom": a.nom, "portee": a.portee if a.portee == "*" else list(a.portee)} for a in autorites.liste],
            "appareils": [{"nom": n, "actif": a.actif, "capacites": list(a.capacites), "age": a.age}
                          for n, a in sorted(registre.appareils.items())],
            "rechiffrement": compteurs}, ensure_ascii=False) + "\n")
        return 0
    w = sys.stdout.write
    w("ancre %s\n" % ancre)
    w("registre v%d · transition %d · autorités : %s\n" % (registre.version, pins.transition, ", ".join(
        "%s (%s)" % (a.nom, a.portee if a.portee == "*" else ", ".join(a.portee)) for a in autorites.liste)))
    for nom, a in sorted(registre.appareils.items()):
        w("  %-16s %-8s %s\n" % (nom, "actif" if a.actif else "révoqué", " ".join(a.capacites) or "(aucune capacité)"))
    suivi = ["%s %d/%d" % (m, c["faits"], c["total"]) if c["faits"] < c["total"] else "%s à jour (%d)" % (m, c["total"])
             for m, c in compteurs.items() if c is not None]
    w("rechiffrement   %s\n" % (" · ".join(suivi) if suivi else "non suivi par cet appareil"))
    return 0


# ── moi : cet appareil, tel que le registre VÉRIFIÉ le connaît ────────────────────────────────────

# Ce que le fetch dit d'un refus (gitoutil.fetch) : la lecture de CET appareil est refusée, par le portier OU, quand l'hôte
# a déjà retiré sa clé, par ssh avant le portier (revue AVAL R9).
REFUS_FETCH = gitoutil.REFUS_FETCH


def ma_cle_publique(config) -> Optional[str]:
    """« <type> <base64> » de la clé PUBLIQUE ssh de l'appareil (`<ssh_cle>.pub`, commentaire retiré), ou None.
    Jamais la clé privée : seul le `.pub` est ouvert, et une ligne hors de la forme fermée des clés du registre
    (signatures.RX_CLE_PUBLIQUE) n'est pas une clé — pas de repli, pas de devinette."""
    try:
        with open(config.ssh_cle + ".pub", "rb") as f:
            brut = f.read(4096)
    except OSError:
        return None
    lignes = brut.decode("utf-8", "replace").splitlines()
    morceaux = lignes[0].split() if lignes else []
    cle = " ".join(morceaux[:2])
    return cle if len(morceaux) >= 2 and signatures.RX_CLE_PUBLIQUE.fullmatch(cle) else None


MOTIF_FORMAT_2 = ("chaîne adoptée au format 2, figée : il n'y a pas de migration vers le format 3 (FORMAT § 12), la "
                  "cérémonie des clés est à refaire ; aucune capacité n'est accordée d'ici là")


def _moi_json(adopte: bool, nom: Optional[str], actif: bool, capacites: List[str], motif: Optional[str]) -> Dict:
    return {"adopte": adopte, "nom": nom, "actif": actif, "capacites": capacites, "motif": motif}


def identite(ctx: Contexte, synchroniser: bool) -> Dict:
    """{adopte, nom, actif, capacites, motif}. FERMÉ par défaut : tout ce qui n'est pas prouvé par le registre vérifié
    rend `actif: false` et AUCUNE capacité. `motif` (texte pour une personne) dit pourquoi, ou vaut None.

    Sans `synchroniser`, rien ne part sur le réseau (le registre épinglé, lu localement). Avec, UN fetch au plus par
    `COFFRE_INTERVALLE_FETCH` : s'il réussit, la chaîne avance (`avance.tenter`, seul chemin des épingles de format 2) et
    une RÉVOCATION devient visible. Si le portier refuse la lecture, le registre épinglé ne peut plus avancer — c'est la
    situation d'un appareil révoqué, qui croirait sinon rester actif pour toujours : le refus l'emporte alors sur la
    fiche épinglée (il ne l'élargit jamais : il ne fait que retirer)."""
    if not os.path.exists(ctx.config.epingles):
        return _moi_json(False, None, False, [], "aucune épingle sur cet appareil : la cérémonie des clés n'a pas eu lieu ici")
    pins = ctx.pins()
    if pins.format == 2:
        # R12 : un état à part, ni « jamais adoptée » ni utilisable. Le MCP retombait sur `--capacites`/`lire:infra` et
        # conseillait une adoption que la CLI refuse (« épingles de format 2 ou 3 ne sont jamais remplacées »).
        return _moi_json(True, None, False, [], MOTIF_FORMAT_2)
    if pins.format != epingles_mod.FORMAT_COURANT:
        return _moi_json(False, None, False, [], "aucune chaîne adoptée (épingles de format %d, il faut le 3) : « coffre "
                                                  "appareils adopter --ancre <ancre> », ancre lue dans Coffre.app"
                         % pins.format)
    refuse = False
    if synchroniser:
        try:
            ctx.synchroniser(force=False, borne=ctx.config.borne_fetch)
        except ErreurCoffre as e:  # le registre local reste vrai ; on le dit, on n'en fait pas un échec de « moi »
            avertir("synchronisation impossible (code %d) : registre épinglé localement" % e.code)
        ctx.invalider_epingles()
        pins = ctx.pins()
        refuse = ctx.fetch_refuse or str(ctx.etat.lire().get("derniere_erreur_fetch") or "").startswith(REFUS_FETCH)
    cle = ma_cle_publique(ctx.config)
    if cle is None:
        return _moi_json(True, None, False, [], "clé publique de l'appareil illisible (%s.pub) : impossible de le "
                                                "reconnaître dans le registre" % os.path.basename(ctx.config.ssh_cle))
    registre = R.analyser_registre(ctx.git.lire(pins.blobs[epingles_mod.CHEMIN_REGISTRE]))
    fiches = [a for a in registre.appareils.values() if a.ssh == cle]
    if not fiches:
        return _moi_json(True, None, False, [], "cette clé ssh n'est pas dans le registre vérifié (v%d)" % registre.version)
    if len(fiches) > 1:  # ambigu : jamais choisir une fiche au hasard
        return _moi_json(True, None, False, [], "plusieurs fiches du registre portent cette clé ssh")
    fiche = fiches[0]
    if not fiche.actif:
        return _moi_json(True, fiche.nom, False, [], "appareil révoqué dans le registre vérifié (v%d)" % registre.version)
    if refuse:
        return _moi_json(True, fiche.nom, False, [], "le portier ou ssh refuse la lecture de cet appareil (révoqué, inconnu "
                                                     "ou sans capacité lire:*) : le registre épinglé n'a pas pu avancer")
    return _moi_json(True, fiche.nom, True, sorted(fiche.capacites), None)


def moi(ctx: Contexte, en_json: bool, synchroniser: bool) -> int:
    r = identite(ctx, synchroniser)
    if en_json:
        sys.stdout.write(json.dumps(r, ensure_ascii=False) + "\n")
    elif r["nom"] is None or not r["actif"]:
        sys.stdout.write("appareil non reconnu comme actif : %s\n" % r["motif"] if r["nom"] is None
                         else "appareil %s : INACTIF — %s\n" % (r["nom"], r["motif"]))
    else:
        sys.stdout.write("appareil %s · actif · %s\n" % (r["nom"], " ".join(r["capacites"]) or "(aucune capacité)"))
    return 0


def main(argv: List[str]) -> int:
    from .principal import _options
    if argv and argv[0] == "moi":
        opts, _ = _options(argv[1:], (), ("--json", "--synchroniser"))
        return moi(Contexte(), "--json" in opts, "--synchroniser" in opts)
    if argv and argv[0] == "fonder":
        from . import fondation  # ici et non en tête : `fondation` importe ce module
        return fondation.main(argv[1:])
    if argv and argv[0] == "adopter":
        opts, _ = _options(argv[1:], ("--ancre",), ())
        if "--ancre" not in opts:
            raise ErreurCoffre(USAGE, "usage : coffre appareils adopter --ancre <ancre>  (l'ancre vient de Coffre.app, "
                                      "jamais du dépôt)")
        return adopter(Contexte(), opts["--ancre"])
    opts, _ = _options(argv, (), ("--json",))
    return lister(Contexte(), "--json" in opts)
