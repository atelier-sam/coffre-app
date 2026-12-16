"""`coffre mise-en-service` : l'assistant de Coffre.app, côté CLI (PLAN § 9.12, docs/API.md § 8).

L'utilisateur ne tape aucune commande : l'app lance celles-ci par `LanceurCLI` et ne lui demande que ce qui doit venir de lui
(Touch ID, la clé papier une fois, le code d'un appareil). Deux sortes de commandes :

- `etat` : où en est chacune des cinq étapes, DÉDUIT DES FAITS lus sur le Mac (fichiers d'autorité, épingles, clone du
  dépôt, identité neuve, plan) et sur l'hôte (lignes `coffre-*` d'authorized_keys, ligne d'enrôlement, bundle,
  synchroniseur, file des demandes), jamais d'un journal d'étapes. Pourquoi : une coupure (temps R, app fermée, hôte
  absent) doit reprendre au bon endroit, et un journal dirait ce qu'on a CRU faire, pas ce qui est. La seule mémoire
  écrite est la PREUVE de l'essai de secours (`essai-secours.json`) : l'essai demande la clé papier, il ne se rejoue pas
  à chaque ouverture ; la preuve n'est crue que si elle porte sur les épingles et la chaîne d'aujourd'hui.
- des GESTES idempotents : une seconde exécution ne fait rien de plus (elle le dit : `"deja"`). Chacun rend UN objet JSON
  sur la sortie standard (code 0), ou un message sur stderr et un code de `codes.py`.

Ce qui ne passe JAMAIS par ici : la signature (le geste « fonder » de P7c, `coffre appareils fonder`, reste celui qui
signe et juge), une valeur du coffre, la clé papier ailleurs que par un descripteur (ni argv, ni environnement, ni
entrée standard : `--cle-papier-fd`, un tube ou une socket, `session.controler_descripteur`).
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import random
import shlex
import stat
import sys
import threading
import time
from typing import Dict, List, Optional, Tuple

import coffre_identite as ci

from . import ancre as ancre_mod
from . import appareils as appareils_mod
from . import avance, enrolement, fondation, hote, processus, secours, session, signatures
from . import epingles as epingles_mod
from . import registre as R
from .ageoutil import DESTINATAIRE
from .chaine import id_du_chemin
from .codes import INCONNUE, INTEGRITE, USAGE, ErreurCoffre
from .config import NOM_REGLAGES_ADMIN, Config, lire_reglages_admin
from .contexte import Contexte, _cle_32, avertir
from .etat import assurer_dossier, ecrire_atomique, maintenant_iso

FORMAT = 1
ETAPES = ("cle-du-mac", "cle-papier", "fondation", "serveur", "inscription")
NOM_AUTORITE = "mac-se"  # `AutoriteEnclave.nomParDefaut` de Coffre.app
NOM_SECOURS = "secours"
PORTEE_SECOURS = ["remplacer-autorite", "reprise"]
# Les appareils que l'hôte connaît déjà, hors ce Mac (un second appareil) : avant la chaîne, la SEULE identité age qui
# lit l'infra, en dehors de la clé de coffre perso, est la clé fichier du Mac (cle-infra.txt). Un tel appareil en tient
# donc une copie : c'est elle qu'il reçoit au plan, en lecture d'infra seulement, et il est à retirer (PLAN § 9.11).
CAPACITES_ANCIENS = ["lire:infra"]
CLES_ADMIN = ("admin_hote", "admin_publier", "admin_synchroniseur", "admin_demandes")
USAGE_TEXTE = ("usage : coffre mise-en-service etat [--synchroniser] | admin [--remplacer] | cle-papier --cle-papier-fd N "
               "| plan | serveur a-blanc|migrer|enrolement|bundle | bascule [--retour]")


@dataclasses.dataclass(frozen=True)
class Chemins:
    dossier: str
    plan: str
    secours: str
    preuve: str
    enrolement: str
    autorite_pub: str
    autorite_poignee: str
    neuve: str
    ancienne: str


def chemins(config: Config) -> Chemins:
    d = config.chemin_etat("mise-en-service")
    a = config.chemin_etat("autorite")
    base = os.path.dirname(config.cle_infra) or "."
    return Chemins(d, os.path.join(d, "plan-fondation.json"), os.path.join(d, "secours.pub"),
                   os.path.join(d, "essai-secours.json"), os.path.join(d, "enrolement"),
                   os.path.join(a, NOM_AUTORITE + ".pub"), os.path.join(a, NOM_AUTORITE + ".poignee"),
                   os.path.join(base, "cle-infra.neuve.txt"), config.cle_archive)


# ── petites lectures sûres ──────────────────────────────────────────────────────────────────────────


def _lire(chemin: str, borne: int = 64 * 1024) -> Optional[bytes]:
    """Le contenu d'un fichier ORDINAIRE (jamais suivi par un lien), ou None."""
    try:
        fd = os.open(chemin, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        return os.read(fd, borne)
    finally:
        os.close(fd)


def _cle_ssh(chemin: str) -> Optional[str]:
    """« type base64 » de la première ligne d'un `.pub` (commentaire retiré), ou None hors forme."""
    brut = _lire(chemin, 8192)
    if brut is None:
        return None
    lignes = brut.decode("utf-8", "replace").splitlines()
    cle = " ".join(lignes[0].split()[:2]) if lignes else ""
    return cle if signatures.RX_CLE_PUBLIQUE.fullmatch(cle) else None


def _age_public(chemin: str) -> Optional[str]:
    """La ligne `# public key: age1…` d'un fichier d'identité age. La ligne secrète n'est jamais rendue ni copiée."""
    brut = _lire(chemin, 8192)
    if brut is None:
        return None
    for ligne in brut.decode("ascii", "replace").splitlines():
        if ligne.startswith("# public key: "):
            v = ligne[len("# public key: "):].strip()
            return v if DESTINATAIRE.fullmatch(v) else None
    return None


def _ecrire_si_change(chemin: str, octets: bytes) -> bool:
    if _lire(chemin, len(octets) + 1) == octets:
        return False
    assurer_dossier(os.path.dirname(chemin))
    ecrire_atomique(chemin, octets, 0o600)
    return True


def _sha256(octets: bytes) -> str:
    return hashlib.sha256(octets).hexdigest()


def _empreinte_epingles(pins: epingles_mod.Pins) -> str:
    """Ce sur quoi porte une preuve d'essai : format, empreintes, transition. Une épingle qui bouge la rend caduque."""
    return _sha256(json.dumps({"format": pins.format, "blobs": pins.blobs, "transition": pins.transition,
                               "empreinte": pins.empreinte}, sort_keys=True).encode("ascii"))


def _registre(ctx: Contexte) -> R.Registre:
    return R.analyser_registre(ctx.git.lire(ctx.pins().blobs[epingles_mod.CHEMIN_REGISTRE]))


def _autorites(ctx: Contexte) -> R.Autorites:
    return R.analyser_autorites(ctx.git.lire(ctx.pins().blobs[epingles_mod.CHEMIN_AUTORITES]))


def _ma_fiche(ctx: Contexte) -> Optional[R.Appareil]:
    cle = appareils_mod.ma_cle_publique(ctx.config)
    fiches = [a for a in _registre(ctx).appareils.values() if a.ssh == cle] if cle else []
    return fiches[0] if len(fiches) == 1 else None


# ── faits : rechiffrement, bundle, preuve d'essai ───────────────────────────────────────────────────


def rechiffrement(ctx: Contexte, tete: str) -> Dict[str, Dict[str, int]]:
    """{magasin: {faits, total}} pour la liste de destinataires ÉPINGLÉE, déduit du DÉPÔT seul.

    Une entrée est rechiffrée si son blob a changé depuis le commit qui a posé cette liste (celui de la dernière transition
    adoptée qui la rechiffre : la transition et ses listes partent dans le même commit d'administration). Toute écriture
    postérieure chiffre pour la liste épinglée, et le service refuse des stanzas qui n'en ont pas le nombre ni les types
    (service/coffre_service/age.py). Le journal de reprise de `rechiffrer` n'est PAS lu : il n'existe que sur l'appareil
    qui a joué le temps R, et s'efface avec lui ; le dépôt, lui, dit la même chose partout."""
    pins = ctx.pins()
    jsons, _ = avance.transitions_de_tete(ctx, tete)
    derniere: Dict[str, int] = {}
    for n in range(1, pins.transition + 1):
        if n in jsons:
            for m in R.analyser_transition(ctx.git.lire(jsons[n])).rechiffrement:
                derniere[m] = n
    sortie: Dict[str, Dict[str, int]] = {}
    for m in R.MAGASINS:
        apres = {c: s for c, s in ctx.git.arbre(tete, [m + "/"]).items() if id_du_chemin(c)}
        if m not in derniere:  # liste inchangée depuis la cérémonie : tout est déjà chiffré pour elle
            sortie[m] = {"faits": len(apres), "total": len(apres)}
            continue
        r = ctx.git.lancer(["log", "-1", "--format=%H", tete, "--", R.chemin_transition(derniere[m])], borne=60)
        commit = r.sortie.decode("ascii", "replace").strip()
        if not r.ok or len(commit) != 40:
            raise ErreurCoffre(INTEGRITE, "commit de la transition %d introuvable dans le clone" % derniere[m])
        avant = ctx.git.arbre(commit, [m + "/"])
        sortie[m] = {"faits": sum(1 for c, s in apres.items() if avant.get(c) != s), "total": len(apres)}
    return sortie


def _complet(r: Optional[Dict[str, Dict[str, int]]], magasins=R.MAGASINS) -> bool:
    return r is not None and all(r[m]["faits"] >= r[m]["total"] for m in magasins)


def _transition_au_commit(ctx: Contexte, commit: Optional[str], n: int) -> Optional[str]:
    """SHA-256 des octets de la transition `n` au commit donné (connu du clone), ou None."""
    if not commit or n < 1 or not ctx.git.objet_existe(commit):
        return None
    sha = ctx.git.blob(commit, R.chemin_transition(n))
    return R.sha256_hex(ctx.git.lire(sha)) if sha else None


def _faits_bundle(ctx: Contexte, b: Dict, tete: Optional[str]) -> Dict:
    pins = ctx.pins()
    porte = None  # inconnu : pas de chaîne, ou un bundle plus récent que le clone (sa tête n'y est pas encore)
    t = b.get("tete")
    if b.get("present") and pins.format == epingles_mod.FORMAT_COURANT and t and ctx.git.objet_existe(t):
        porte = _transition_au_commit(ctx, t, pins.transition) == pins.empreinte
    mtime = b.get("mtime") if isinstance(b.get("mtime"), int) else None
    return {"present": bool(b.get("present")), "date": _iso(mtime), "age_s": int(time.time()) - mtime if mtime else None,
            "taille": b.get("taille"), "tete": b.get("tete"), "frais": bool(tete) and b.get("tete") == tete,
            "porte_transition": porte}


def _iso(t: Optional[int]) -> Optional[str]:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t)) if t else None


def lire_preuve(ctx: Contexte, c: Chemins) -> Dict:
    """La preuve d'essai, et ce qu'elle VAUT aujourd'hui : `avant_fondation` si elle porte sur les épingles actuelles de
    format 1 ; `chaine` si elle porte sur une transition de la chaîne épinglée, `site.age` comparé."""
    vide = {"faite": False, "date": None, "transition": None, "avant_fondation": False, "chaine": False, "a_jour": False}
    brut = _lire(c.preuve)
    try:
        p = json.loads(brut.decode("utf-8")) if brut else None
    except ValueError:
        p = None
    if not isinstance(p, dict) or p.get("format") != FORMAT:
        return vide
    pins = ctx.pins()
    n = p.get("transition") if isinstance(p.get("transition"), int) else -1
    avant = pins.format == 1 and n == 0 and p.get("epingles") == _empreinte_epingles(pins)
    chaine = (pins.format == epingles_mod.FORMAT_COURANT and 1 <= n <= pins.transition and p.get("site") is True
              and _transition_au_commit(ctx, ctx.git.resoudre(), n) == p.get("empreinte_transition"))
    return {"faite": avant or chaine, "date": p.get("date"), "transition": n, "avant_fondation": avant, "chaine": chaine,
            "a_jour": p.get("epingles") == _empreinte_epingles(pins)}


# ── état ─────────────────────────────────────────────────────────────────────────────────────────────


def _faits_hote_dans(config: Config, boite: Dict) -> None:
    try:
        boite["faits"] = hote.faits(config)
    except ErreurCoffre as e:
        boite["motif"] = e.message


def _ligne_enrolement_attendue(c: Chemins) -> Optional[str]:
    cle = _cle_ssh(c.enrolement + ".pub")
    if not cle or not cle.startswith("ssh-ed25519 "):
        return None
    return 'restrict,command="python3 -I %s guichet" %s coffre-enrolement' % (hote.ENROLEMENT, cle)


def etat(ctx: Contexte, synchroniser: bool = False) -> Dict:
    debut = time.monotonic()
    config, c = ctx.config, chemins(ctx.config)
    boite: Dict = {}
    fil = None
    if config.admin_hote:  # l'hôte EN MÊME TEMPS que les lectures locales : la seconde de l'app tient ainsi
        fil = threading.Thread(target=_faits_hote_dans, args=(config, boite), daemon=True)
        fil.start()
    else:
        boite["motif"] = config.reglage_manquant("COFFRE_ADMIN_HOTE")
    if synchroniser:
        try:
            ctx.synchroniser(force=False, borne=config.borne_fetch)
        except ErreurCoffre as e:
            avertir("synchronisation impossible (code %d) : état lu sur le clone local" % e.code)
        ctx.invalider_epingles()
    pins = ctx.pins()
    tete = ctx.git.resoudre()
    adoptee = pins.format == epingles_mod.FORMAT_COURANT

    # 1. clé de ce Mac (Secure Enclave) : les deux fichiers de Coffre.app
    cle_autorite = _cle_ssh(c.autorite_pub) if os.path.isfile(c.autorite_poignee) else None
    inscrites = {a.nom: a for a in _autorites(ctx).liste} if adoptee else {}
    autorite = {"nom": NOM_AUTORITE, "presente": cle_autorite is not None, "cle": cle_autorite,
                "inscrite": NOM_AUTORITE in inscrites and inscrites[NOM_AUTORITE].cle == cle_autorite}
    # 2. clé papier : la clé publique de secours (fichier, puis autorités épinglées) et la preuve d'essai
    cle_secours = _cle_ssh(c.secours)
    sec_inscrite = inscrites.get(NOM_SECOURS)
    secours_ = {"connue": cle_secours is not None or sec_inscrite is not None,
                "cle": sec_inscrite.cle if sec_inscrite else cle_secours, "inscrite": sec_inscrite is not None}
    preuve = lire_preuve(ctx, c)
    # 3. fondation : réglages d'administration, identité neuve, plan, chaîne, temps R
    admin = {"pose": all(getattr(config, k) for k in CLES_ADMIN), "manque": [k for k in CLES_ADMIN if not getattr(config, k)],
             "refus": config.reglages_admin_refus}
    plan = _faits_plan(c)
    a_la_tete = ctx.git.arbre(tete, [epingles_mod.CHEMIN_AUTORITES]) if tete else {}
    chaine = {"adoptee": adoptee, "format": pins.format, "transition": pins.transition if adoptee else 0,
              "ancre": ancre_mod.grouper(ancre_mod.ancre(ctx.git.lire(pins.blobs[epingles_mod.CHEMIN_AUTORITES])))
              if adoptee else None,
              "depot_fonde": bool(a_la_tete.get(epingles_mod.CHEMIN_AUTORITES)), "ancre_a_adopter": None}
    if not adoptee and chaine["depot_fonde"] and plan["present"] and plan.get("blob_autorites") == a_la_tete.get(
            epingles_mod.CHEMIN_AUTORITES):
        # La fondation a publié puis le processus est mort avant l'adoption : le plan donne l'ancre, jamais le dépôt.
        chaine["ancre_a_adopter"] = plan["ancre"]
    rech = rechiffrement(ctx, tete) if adoptee and tete else None
    neuve = _age_public(c.neuve)
    # 5. inscription : appareils, inscrits depuis la fondation, identité du Mac
    appareils_: List[Dict] = []
    inscrits: List[str] = []
    identite = None
    if adoptee:
        reg, fiche = _registre(ctx), _ma_fiche(ctx)
        appareils_ = [{"nom": n, "actif": a.actif, "capacites": list(a.capacites), "moi": fiche is not None and n == fiche.nom}
                      for n, a in sorted(reg.appareils.items())]
        inscrits = sorted({n for n, a in reg.appareils.items() if a.actif} - set(_noms_de_la_fondation(ctx, tete)))
        identite = _faits_identite(ctx, c, fiche, rech)

    if fil:
        fil.join(hote.BORNE_FAITS + 5)
    fh = boite.get("faits")
    h_bundle = _faits_bundle(ctx, fh["bundle"], tete) if fh else None
    h_sync = None
    h_enrol = None
    demandes = None
    if fh:
        s = fh.get("synchroniseur") or {}
        code, ligne = s.get("code") if isinstance(s.get("code"), int) else -1, str(s.get("ligne") or "")[:300]
        h_sync = {"etat": hote.etat_synchroniseur(code, ligne), "code": code, "ligne": ligne}
        attendue = _ligne_enrolement_attendue(c)
        lignes = fh["cles"].get("enrolement") or []
        h_enrol = {"posee": bool(lignes) if attendue is None else attendue in lignes, "cle_locale": attendue is not None,
                   "lignes": len(lignes)}
        f = fh.get("file") or {}
        if adoptee and f.get("code") == 0 and isinstance(f.get("sortie"), str):
            try:
                demandes = [d.vers_json() for d in enrolement.juger_file(ctx, f["sortie"].encode("utf-8"))]
            except ErreurCoffre as e:
                avertir("file des demandes illisible : %s" % e.message)

    e = {}
    e[1] = "faite" if autorite["presente"] else "a-faire"
    if adoptee:
        e[2] = "faite" if secours_["inscrite"] else "a-faire"
    else:
        e[2] = "faite" if cle_secours and preuve["avant_fondation"] else "a-faire"
    if adoptee:
        e[3] = "faite" if pins.transition >= 2 or _complet(rech) else "en-cours"
    else:
        e[3] = "en-cours" if chaine["depot_fonde"] else "a-faire"
    if not adoptee:
        e[4] = e[5] = "a-faire"
    else:
        e[4] = "attente-hote" if fh is None else (
            "faite" if h_sync["etat"] == "a-jour" and h_enrol["posee"] and preuve["chaine"] else "a-faire")
        # Le Mac basculé, il n'y a plus rien à régler : un autre appareil s'inscrit quand on en a un.
        e[5] = "faite" if inscrits or identite["basculee"] else ("attente-hote" if fh is None else "a-faire")
    courante = next((n for n in range(1, 6) if e[n] != "faite"), None)
    return {
        "format": FORMAT,
        "etape_courante": courante,
        "hote": {"joignable": fh is not None, "motif": None if fh else boite.get("motif")},
        "etapes": [
            {"n": 1, "nom": ETAPES[0], "etat": e[1], "faits": {"autorite": autorite}},
            {"n": 2, "nom": ETAPES[1], "etat": e[2], "faits": {"secours": secours_, "essai": preuve}},
            {"n": 3, "nom": ETAPES[2], "etat": e[3], "faits": {
                "admin": admin, "identite_neuve": {"presente": neuve is not None, "age": neuve, "chemin": c.neuve},
                "plan": {k: v for k, v in plan.items() if k != "blob_autorites"}, "chaine": chaine, "rechiffrement": rech}},
            {"n": 4, "nom": ETAPES[3], "etat": e[4], "faits": {
                "synchroniseur": h_sync, "enrolement": h_enrol, "bundle": h_bundle, "essai": preuve}},
            {"n": 5, "nom": ETAPES[4], "etat": e[5], "faits": {
                "demandes": demandes, "appareils": appareils_, "inscrits": inscrits, "identite_du_mac": identite}},
        ],
        "duree_ms": int((time.monotonic() - debut) * 1000),
    }


def _faits_plan(c: Chemins) -> Dict:
    brut = _lire(c.plan, fondation.TAILLE_PLAN + 1)
    if brut is None:
        return {"present": False, "chemin": c.plan, "ancre": None, "sha256": None, "refus": None, "blob_autorites": None}
    try:
        octets_aut, _ = fondation.lire_plan(c.plan)
    except ErreurCoffre as e:
        return {"present": True, "chemin": c.plan, "ancre": None, "sha256": _sha256(brut), "refus": e.message,
                "blob_autorites": None}
    from .gitoutil import empreinte_blob
    return {"present": True, "chemin": c.plan, "ancre": ancre_mod.grouper(ancre_mod.ancre(octets_aut)),
            "sha256": _sha256(brut), "refus": None, "blob_autorites": empreinte_blob(octets_aut)}


def _noms_de_la_fondation(ctx: Contexte, tete: str) -> List[str]:
    """Les appareils du registre v1 (ceux du plan) : lus dans l'état d'après de la transition 1."""
    jsons, _ = avance.transitions_de_tete(ctx, tete)
    if 1 not in jsons:
        return []
    t = R.analyser_transition(ctx.git.lire(jsons[1]))
    return list(R.analyser_registre(ctx.git.lire(t.apres.registre)).appareils) if t.apres.registre else []


def _faits_identite(ctx: Contexte, c: Chemins, fiche: Optional[R.Appareil], rech) -> Dict:
    actuelle, neuve, ancienne = _age_public(ctx.config.cle_infra), _age_public(c.neuve), _age_public(c.ancienne)
    basculee = fiche is not None and actuelle == fiche.age
    infra = ctx.destinataires("infra")[0]
    return {"basculee": basculee, "neuve_presente": neuve is not None, "ancienne_presente": ancienne is not None,
            "possible": (not basculee and fiche is not None and neuve == fiche.age and _complet(rech, ("infra", "serveur"))),
            "retour_possible": basculee and ancienne is not None and ancienne in infra}


# ── geste : admin.json ───────────────────────────────────────────────────────────────────────────────


def admin_attendu(ctx: Contexte) -> Dict[str, str]:
    """Les commandes d'administration, MESURÉES (ceremonie-p6 § 1 (a)) : ssh du Mac, `-o BatchMode=yes`, l'hôte, et rien
    d'autre (pas de `-i` : le `~/.ssh/config` suffit, et une clé nommée ici serait un chemin de plus à protéger).
    `COFFRE_ADMIN_HOTE`, s'il est posé, remplace le préfixe (bancs, ou un autre hôte choisi par l'opérateur)."""
    base = os.environ.get("COFFRE_ADMIN_HOTE") or shlex.join([ctx.config.ssh, "-o", "BatchMode=yes", ctx.config.hote])
    fiche = _ma_fiche(ctx) if ctx.pins().format == epingles_mod.FORMAT_COURANT else None
    # L'auteur d'un commit d'administration est un appareil ACTIF de appareils.json (service/coffre_service/admin.py) :
    # ce Mac, sous son nom du registre, ou « mac-mini » avant la chaîne (le nom que l'hôte lui connaît).
    nom = fiche.nom if fiche else R.APPAREIL_PROTEGE
    return {"admin_hote": base,
            "admin_publier": base + " docker exec -i coffre coffre-service ecrire-cles --appareil " + nom,
            "admin_synchroniseur": base + " python3 -I " + hote.SYNCHRONISEUR,
            "admin_demandes": base + " python3 -I " + hote.ENROLEMENT + " file"}


def geste_admin(ctx: Contexte, remplacer: bool) -> Dict:
    chemin = ctx.config.chemin_etat(NOM_REGLAGES_ADMIN)
    attendu = admin_attendu(ctx)
    existant = lire_reglages_admin(chemin)  # un fichier défectueux est refusé (code 2), jamais écrasé en silence
    manque = sorted(k for k in attendu if k not in existant)
    ecarts = sorted(k for k in attendu if k in existant and existant[k] != attendu[k])
    if ecarts and not remplacer:
        raise ErreurCoffre(USAGE, "%s porte d'autres commandes pour : %s — « coffre mise-en-service admin --remplacer » "
                                  "les remplace (l'ancien fichier est gardé en %s.precedent)"
                           % (NOM_REGLAGES_ADMIN, ", ".join(ecarts), NOM_REGLAGES_ADMIN))
    if not manque and not ecarts:
        return {"admin": "deja", "chemin": chemin, "ajoutees": [], "remplacees": []}
    nouveau = dict(existant)
    nouveau.update({k: attendu[k] for k in manque + ecarts})
    contenu = (json.dumps(dict([("format", 1)] + sorted(nouveau.items())), indent=1, ensure_ascii=False) + "\n").encode()
    assurer_dossier(ctx.config.etat)
    if ecarts:
        ecrire_atomique(chemin + ".precedent", _lire(chemin, 16 * 1024) or b"", 0o600)
    temporaire = "%s.tmp-%d" % (chemin, os.getpid())
    try:
        fd = os.open(temporaire, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        try:
            os.fchmod(fd, 0o600)  # EXACTEMENT 600 quel que soit l'umask : la CLI refuse tout autre mode
            os.write(fd, contenu)
            os.fsync(fd)
        finally:
            os.close(fd)
        if set(lire_reglages_admin(temporaire)) != set(nouveau):  # le schéma de config.py juge AVANT la pose
            raise ErreurCoffre(INTEGRITE, "%s : relecture différente de ce qui a été écrit" % NOM_REGLAGES_ADMIN)
        os.replace(temporaire, chemin)
    finally:
        if os.path.lexists(temporaire):
            os.unlink(temporaire)
    return {"admin": "pose", "chemin": chemin, "ajoutees": manque, "remplacees": ecarts}


# ── geste : clé papier ───────────────────────────────────────────────────────────────────────────────


def _lire_cle_papier(fd: int) -> bytearray:
    """La clé papier par le descripteur `fd` (tube ou socket, jamais un fichier ni un terminal), qui est FERMÉ ici."""
    try:
        session.controler_descripteur(fd, "--cle-papier-fd")
        return secours.lire_cle_papier(fd)
    finally:
        session.fermer(fd)


def geste_cle_papier(ctx: Contexte, fd: int) -> Dict:
    """Dérive la clé publique de secours, puis restaure EN ESSAI le bundle de l'hôte et y relit une entrée de chaque
    magasin (et `site.age` sur une chaîne fondée). La clé publique n'est écrite qu'APRÈS un essai réussi : une clé papier
    mal tapée mais de forme valide ne doit pas devenir l'autorité de secours du plan."""
    cle = _lire_cle_papier(fd)
    try:
        secours.effacer(secours.decoder_cle_age(cle))  # forme et somme de contrôle avant tout réseau
        publique = " ".join(secours.autorite_publique(cle).split()[:2])
        pins = ctx.pins()
        if pins.format == epingles_mod.FORMAT_COURANT:
            inscrite = next((a for a in _autorites(ctx).liste if a.nom == NOM_SECOURS), None)
            if inscrite is None or inscrite.cle != publique:
                raise ErreurCoffre(INTEGRITE, "cette clé papier n'est pas celle de l'autorité de secours inscrite à la "
                                              "chaîne : rien n'est essayé")
        essai = _essai(ctx, chemins(ctx.config), cle, publique, pins)
    finally:
        secours.effacer(cle)
    ecrite = _ecrire_si_change(chemins(ctx.config).secours, (publique + "\n").encode("ascii"))
    return {"secours": publique, "secours_ecrit": ecrite, "essai": essai}


def _essai(ctx: Contexte, c: Chemins, cle: bytearray, publique: str, pins: epingles_mod.Pins) -> Dict:
    b = hote.faits(ctx.config)["bundle"]
    if not b.get("present"):
        raise ErreurCoffre(USAGE, "aucun bundle sur l'hôte : « coffre mise-en-service serveur bundle » d'abord")
    fondee = pins.format == epingles_mod.FORMAT_COURANT
    if fondee and _transition_au_commit(ctx, b.get("tete"), pins.transition) != pins.empreinte:
        raise ErreurCoffre(USAGE, "le bundle de l'hôte ne porte pas la transition %d épinglée (il est d'avant) : "
                                  "« coffre mise-en-service serveur bundle » d'abord" % pins.transition)
    preuve = _lire(c.preuve)
    try:
        ancienne = json.loads(preuve.decode("utf-8")) if preuve else {}
    except ValueError:
        ancienne = {}
    if (isinstance(ancienne, dict) and ancienne.get("tete") == b.get("tete") and ancienne.get("mtime") == b.get("mtime")
            and ancienne.get("epingles") == _empreinte_epingles(pins) and ancienne.get("secours") == publique
            and b.get("tete")):
        return {"deja": True, "date": ancienne.get("date"), "transition": ancienne.get("transition"),
                "site": ancienne.get("site"), "lignes": []}
    assurer_dossier(c.dossier)
    chemin = os.path.join(c.dossier, "depot-%d.bundle" % os.getpid())
    try:
        hote.telecharger_bundle(ctx.config, chemin)
        with open(chemin, "rb") as f:
            empreinte = hashlib.sha256()
            for morceau in iter(lambda: f.read(1024 * 1024), b""):
                empreinte.update(morceau)
        lignes = secours.essai_sur_bundle(ctx.config, chemin, pins, ctx.config.cle_infra, cle, c.dossier)
    finally:
        if os.path.exists(chemin):
            os.unlink(chemin)
    site = any(l.startswith("essai site : cles/site.age ouvert") for l in lignes)
    if fondee and not site:
        raise ErreurCoffre(INTEGRITE, "essai sur la chaîne fondée sans cles/site.age comparé : dossier NON FIABLE")
    # Les lignes de l'essai vont à l'écran, sans le chemin du dossier jetable (déjà supprimé). La PREUVE n'en garde aucune :
    # elles nomment une entrée et une empreinte de valeur, qui n'ont rien à faire sur le disque.
    gardees = [l for l in lignes if not l.startswith("clone")]
    d = {"format": FORMAT, "date": maintenant_iso(), "secours": publique, "tete": b.get("tete"), "mtime": b.get("mtime"),
         "bundle_sha256": empreinte.hexdigest(), "transition": pins.transition if fondee else 0,
         "empreinte_transition": pins.empreinte if fondee else None, "epingles": _empreinte_epingles(pins), "site": site}
    ecrire_atomique(c.preuve, (json.dumps(d, ensure_ascii=False, indent=1) + "\n").encode("utf-8"), 0o600)
    return {"deja": False, "date": d["date"], "transition": d["transition"], "site": site, "lignes": gardees}


# ── geste : plan de fondation ────────────────────────────────────────────────────────────────────────


def _identite_neuve(ctx: Contexte, c: Chemins) -> Tuple[str, bool]:
    """(destinataire, créée maintenant) de l'identité age neuve de ce Mac, à côté de cle-infra.txt. Jamais écrasée, jamais
    basculée ici (c'est `bascule`) : tant que l'autre appareil est actif, le Mac continue de lire avec l'ancienne."""
    public = _age_public(c.neuve)
    if public:
        return public, False
    if os.path.lexists(c.neuve):
        raise ErreurCoffre(USAGE, "%s existe mais n'est pas une identité age lisible : rien n'est écrasé" % c.neuve)
    prive, public = ctx.age.generer_cle()
    assurer_dossier(os.path.dirname(c.neuve))
    fd = os.open(c.neuve, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w", encoding="ascii") as f:  # même forme que cle-infra.txt (ceremonie.fabriquer)
        f.write("# created: %s\n# public key: %s\n%s\n" % (maintenant_iso(), public, prive))
    return public, True


def geste_plan(ctx: Contexte) -> Dict:
    config, c = ctx.config, chemins(ctx.config)
    if ctx.pins().format != 1:
        raise ErreurCoffre(USAGE, "la chaîne est déjà fondée sur ce Mac : pas de plan de fondation")
    autorite = _cle_ssh(c.autorite_pub) if os.path.isfile(c.autorite_poignee) else None
    if not autorite:
        raise ErreurCoffre(USAGE, "étape 1 d'abord : aucune clé « %s » dans le Secure Enclave" % NOM_AUTORITE)
    cle_secours = _cle_ssh(c.secours)
    if not cle_secours:
        raise ErreurCoffre(USAGE, "étape 2 d'abord : la clé publique de secours n'est pas connue")
    ma_cle = appareils_mod.ma_cle_publique(config)
    if not ma_cle:
        raise ErreurCoffre(USAGE, "clé ssh publique de ce Mac illisible (%s.pub)" % os.path.basename(config.ssh_cle))
    connus = _appareils_de_l_hote(hote.faits(config))
    moi = [n for n, s in connus.items() if s == ma_cle]
    if len(moi) != 1:
        raise ErreurCoffre(USAGE, "la clé ssh de ce Mac n'est pas une fois, et une seule, parmi les accès coffre de l'hôte")
    # Les listes d'AVANT : la fondation les remplace par celles du registre. Un destinataire qu'elles portent et que le
    # plan ignore disparaîtrait sans bruit (ceremonie-p6 P8) : on s'arrête.
    infra_actuelle = _age_public(config.cle_infra)
    listes = {m: set(ctx.destinataires(m)[0]) for m in R.MAGASINS}
    if len(listes["perso"]) != 1 or not infra_actuelle:
        raise ErreurCoffre(USAGE, "liste perso d'une seule clé de coffre et clé fichier infra lisible attendues")
    cle_perso = next(iter(listes["perso"]))
    for m in ("infra", "serveur"):
        if listes[m] != {infra_actuelle, cle_perso}:
            raise ErreurCoffre(USAGE, "la liste %s porte un destinataire que le plan ne connaît pas : rien n'est préparé "
                                      "(à comprendre avant de fonder)" % m)
    age_neuf, creee = _identite_neuve(ctx, c)
    plan = {"format": 1,
            "autorites": [{"nom": NOM_AUTORITE, "cle": autorite, "portee": "*"},
                          {"nom": NOM_SECOURS, "cle": cle_secours, "portee": PORTEE_SECOURS}],
            "appareils": {}}
    for nom, ssh in sorted(connus.items()):
        if nom == moi[0]:
            # D1 = B (PLAN § 9.11) : le jeu complet de l'approbation, sans `autoriser` (D2), sous l'identité NEUVE.
            plan["appareils"][nom] = {"ssh": ssh, "age": age_neuf, "capacites": list(R.CAPACITES_APPROBATION), "actif": True}
        else:
            plan["appareils"][nom] = {"ssh": ssh, "age": infra_actuelle, "capacites": CAPACITES_ANCIENS, "actif": True}
    octets = (json.dumps(plan, indent=1, ensure_ascii=True) + "\n").encode("ascii")
    assurer_dossier(c.dossier)
    temporaire = c.plan + ".tmp-%d" % os.getpid()
    try:
        ecrire_atomique(temporaire, octets, 0o600)
        octets_aut, apps = fondation.lire_plan(temporaire)  # le juge de `fonder` relira ce MÊME fichier
        registre = R.analyser_registre(R.octets_registre(1, None, apps))
        R.gardes(registre, R.analyser_autorites(octets_aut), None, "ajout")
        ecrit = _lire(c.plan, len(octets) + 1) != octets
        if ecrit:
            os.replace(temporaire, c.plan)
    finally:
        if os.path.exists(temporaire):
            os.unlink(temporaire)
    attendues = R.listes_attendues(registre, cle_perso)
    from .ageoutil import lire_destinataires
    rechiffres = sorted(m for m in R.MAGASINS if set(lire_destinataires(attendues[m].decode("ascii"))) != listes[m])
    tete = ctx.git.resoudre()
    entrees = {m: len([x for x in ctx.git.arbre(tete, [m + "/"]) if id_du_chemin(x)]) if tete else 0 for m in rechiffres}
    return {"plan": plan, "chemin": c.plan, "sha256": _sha256(octets), "ecrit": ecrit,
            "ancre": ancre_mod.grouper(ancre_mod.ancre(octets_aut)), "moi": moi[0],
            "identite_neuve": {"chemin": c.neuve, "age": age_neuf, "creee": creee},
            "rechiffre": {m: entrees[m] for m in rechiffres}}


def _appareils_de_l_hote(f: Dict) -> Dict[str, str]:
    """{nom: clé ssh} des lignes `coffre-*` de l'hôte, chacune RECOPIÉE À L'OCTET (E-8) : une ligne que le synchroniseur
    ne reprendrait pas fait refuser tout le plan, avec son nom, plutôt qu'un registre publié qu'aucune commande ne corrige."""
    cles = f["cles"]
    if not cles.get("lisible"):
        raise ErreurCoffre(INCONNUE, "authorized_keys de l'hôte : %s" % cles.get("motif"))
    connus: Dict[str, str] = {}
    refus: List[str] = []
    for ligne in cles.get("coffre") or []:
        nom, ssh, motif = hote.analyser_ligne(ligne)
        if motif is None and nom in connus:
            motif = "deux lignes pour ce nom"
        if motif:
            refus.append("%s (%s)" % (nom or "?", motif))
        else:
            connus[nom] = ssh
    if refus:
        raise ErreurCoffre(USAGE, "accès coffre de l'hôte que la fondation ne reprendrait pas : %s — rien n'est préparé"
                           % "; ".join(refus))
    return connus


# ── gestes : serveur ─────────────────────────────────────────────────────────────────────────────────


def _refus_synchroniseur(r: processus.Resultat, option: str) -> ErreurCoffre:
    if r.borne_atteinte or r.code == 255:
        return hote.echec(r, "synchroniseur %s" % option)
    return ErreurCoffre(hote.code_cli_du_synchroniseur(r.code), "synchroniseur %s : code %d — %s"
                        % (option, r.code, hote.message(r.erreur) or hote.message(r.sortie)))


def geste_a_blanc(ctx: Contexte) -> Dict:
    r = hote.lancer_synchroniseur(ctx.config, "--a-blanc")
    if r.code not in (0, 6, 7) or r.borne_atteinte:
        raise _refus_synchroniseur(r, "--a-blanc")
    d = hote.analyser_a_blanc(r.sortie.decode("utf-8", "replace"))
    d["code_synchroniseur"] = r.code
    acces: List[Dict] = []
    if ctx.pins().format == epingles_mod.FORMAT_COURANT:
        plus, moins = hote.noms_du_diff(d["lignes"], "+"), hote.noms_du_diff(d["lignes"], "-")
        fiche = _ma_fiche(ctx)
        for nom, a in sorted(_registre(ctx).appareils.items()):
            if a.actif:  # une ligne qui sort d'avant le bloc pour y entrer, ou qui n'apparaît pas, est inchangée
                op = "+" if nom in plus and nom not in moins else "="
            else:
                op = "-" if nom in moins else "absent"
            acces.append({"nom": nom, "op": op, "actif": a.actif, "moi": fiche is not None and nom == fiche.nom})
    f = hote.faits(ctx.config)
    attendue = _ligne_enrolement_attendue(chemins(ctx.config))
    posee = bool(attendue) and attendue in (f["cles"].get("enrolement") or [])
    acces.append({"nom": "enrolement", "op": "=" if posee else "+", "actif": True, "moi": False})
    d["acces"] = acces
    return d


def geste_migrer(ctx: Contexte) -> Dict:
    v = hote.lancer_synchroniseur(ctx.config, "--verifier")
    etat_ = hote.etat_synchroniseur(v.code, hote.message(v.sortie))
    if etat_ in ("a-jour", "orphelines"):
        return {"migration": "deja", "verifier": {"code": v.code, "ligne": hote.message(v.sortie)}}
    if etat_ == "dormant":
        raise ErreurCoffre(USAGE, "synchroniseur dormant : aucun registre au dépôt, la chaîne n'est pas fondée")
    if etat_ not in ("migration-en-attente", "derive"):
        raise _refus_synchroniseur(v, "--verifier")
    r = hote.lancer_synchroniseur(ctx.config, "--migrer")
    if r.code not in (0, 7) or r.borne_atteinte:
        raise _refus_synchroniseur(r, "--migrer")
    v = hote.lancer_synchroniseur(ctx.config, "--verifier")
    return {"migration": "faite", "code_synchroniseur": r.code,
            "sortie": [l for l in r.sortie.decode("utf-8", "replace").splitlines() if l][:20],
            "verifier": {"code": v.code, "ligne": hote.message(v.sortie)}}


def geste_enrolement(ctx: Contexte) -> Dict:
    """La clé d'enrôlement (ed25519 sans phrase de passe : elle est livrée avec le client et publique par construction,
    deploy/enrolement) dans `<état>/mise-en-service/`, et sa ligne posée sur l'hôte (hote_distant.poser_enrolement)."""
    c = chemins(ctx.config)
    assurer_dossier(c.dossier)
    creee = False
    if not os.path.lexists(c.enrolement):
        r = processus.lancer([signatures.localiser(None), "-q", "-t", "ed25519", "-N", "", "-C", "coffre-enrolement",
                              "-f", c.enrolement], borne=30, env={"PATH": "/usr/bin:/bin", "HOME": c.dossier})
        if not r.ok:
            raise ErreurCoffre(USAGE, "ssh-keygen n'a pas fabriqué la clé d'enrôlement (code %d)" % r.code)
        creee = True
    cle = _cle_ssh(c.enrolement + ".pub")
    if not cle or not cle.startswith("ssh-ed25519 "):
        raise ErreurCoffre(USAGE, "%s.pub : clé ssh-ed25519 attendue" % c.enrolement)
    d = hote.lancer_json(ctx.config, "poser-enrolement", cle.split()[1])
    return {"enrolement": d.get("pose"), "cle": cle, "cle_creee": creee, "cle_privee": c.enrolement}


def geste_bundle(ctx: Contexte) -> Dict:
    try:  # la tête que le bundle doit porter : celle de l'hôte, rapportée par un fetch borné (au mieux)
        ctx.synchroniser(force=True, borne=ctx.config.borne_fetch_ecriture)
    except ErreurCoffre as e:
        avertir("fetch impossible (code %d) : comparé au clone local" % e.code)
    tete = ctx.git.resoudre()
    b = hote.faits(ctx.config)["bundle"]
    if b.get("present") and b.get("tete") and b.get("tete") == tete:
        return {"bundle": "deja", **_faits_bundle(ctx, b, tete)}
    nouveau = hote.lancer_json(ctx.config, "bundle-frais", borne=hote.BORNE_BUNDLE)
    return {"bundle": "fait", **_faits_bundle(ctx, nouveau, tete)}


# ── geste : bascule de l'identité du Mac (ex-étape 12) ───────────────────────────────────────────────


def preuve_identite(ctx: Contexte, chemin: str) -> Dict:
    """L'identité du fichier `chemin` ouvre `cles/secret.age` épinglé ET une entrée infra tirée au hasard, sceau vérifié.
    Rien n'est affiché qu'un identifiant court."""
    clair = ctx.age.dechiffrer_fichier(ctx.fichier_epingle("cles/secret.age"), chemin)
    k_id, k_sceau = ci.deriver(_cle_32(clair, "k_secret", "cles/secret.age"))
    tete = ctx.git.resoudre()
    entrees = sorted((c, s) for c, s in ctx.git.arbre(tete, ["infra/"]).items() if id_du_chemin(c)) if tete else []
    if not entrees:
        return {"secret_age": True, "entree": None}
    c, sha = random.SystemRandom().choice(entrees)
    id_ = id_du_chemin(c)
    try:
        ci.verifier(ctx.age.dechiffrer_fichier(ctx.git.lire(sha), chemin), "infra", id_, k_id, k_sceau)
    except ci.ErreurIntegrite:
        raise ErreurCoffre(INTEGRITE, "entrée infra/%s : sceau faux sous cette identité" % id_[:8]) from None
    return {"secret_age": True, "entree": "infra/" + id_[:8]}


def _deplacer(source: str, cible: str) -> None:
    """`mv -n` atomique : un lien dur (refusé si la cible existe), puis la source retirée. Jamais un écrasement."""
    os.link(source, cible)
    os.unlink(source)


def geste_bascule(ctx: Contexte, retour: bool) -> Dict:
    config, c = ctx.config, chemins(ctx.config)
    if ctx.pins().format != epingles_mod.FORMAT_COURANT:
        raise ErreurCoffre(USAGE, "aucune chaîne adoptée : rien à basculer")
    fiche = _ma_fiche(ctx)
    if fiche is None or not fiche.actif:
        raise ErreurCoffre(USAGE, "ce Mac n'est pas un appareil actif du registre vérifié")
    actuelle, neuve, ancienne = _age_public(config.cle_infra), _age_public(c.neuve), _age_public(c.ancienne)
    if retour:
        return _retour(ctx, c, fiche, actuelle, neuve, ancienne)
    if actuelle == fiche.age:
        return {"bascule": "deja", "age": actuelle}
    if actuelle is not None:  # pas encore commencée (une reprise après coupure n'a plus de cle-infra.txt)
        if neuve != fiche.age:
            raise ErreurCoffre(INTEGRITE, "l'identité neuve n'est pas celle que le registre donne à ce Mac : rien n'est "
                                          "déplacé")
        rech = rechiffrement(ctx, ctx.git.resoudre())
        for m in ("infra", "serveur"):
            if rech[m]["faits"] < rech[m]["total"]:
                raise ErreurCoffre(USAGE, "temps R de %s pas fini (%d/%d) : l'identité neuve ne lit pas encore tout"
                                   % (m, rech[m]["faits"], rech[m]["total"]))
        avant = preuve_identite(ctx, c.neuve)
        if os.path.lexists(c.ancienne):
            raise ErreurCoffre(USAGE, "%s existe déjà : rien n'est déplacé" % c.ancienne)
        _deplacer(config.cle_infra, c.ancienne)
    else:
        if neuve != fiche.age or ancienne is None:
            raise ErreurCoffre(USAGE, "cle-infra.txt absente sans bascule à reprendre : rien n'est déplacé")
        avant = None
    _deplacer(c.neuve, config.cle_infra)
    return {"bascule": "faite", "age": fiche.age, "preuve_avant": avant,
            "preuve_apres": preuve_identite(ctx, config.cle_infra), "ancienne": c.ancienne}


def _retour(ctx: Contexte, c: Chemins, fiche: R.Appareil, actuelle, neuve, ancienne) -> Dict:
    config = ctx.config
    if ancienne is None:
        if actuelle is not None and actuelle != fiche.age and neuve == fiche.age:
            return {"bascule": "retour-deja", "age": actuelle}
        raise ErreurCoffre(USAGE, "aucune ancienne identité : rien à rétablir")
    if ancienne not in ctx.destinataires("infra")[0]:
        raise ErreurCoffre(USAGE, "l'ancienne identité n'est plus destinataire d'infra (appareil révoqué) : le retour "
                                  "ne la ferait plus lire")
    if actuelle is not None:
        if os.path.lexists(c.neuve):
            raise ErreurCoffre(USAGE, "%s existe déjà : rien n'est déplacé" % c.neuve)
        _deplacer(config.cle_infra, c.neuve)
    _deplacer(c.ancienne, config.cle_infra)
    return {"bascule": "retour", "age": ancienne, "preuve_apres": preuve_identite(ctx, config.cle_infra)}


# ── commande ─────────────────────────────────────────────────────────────────────────────────────────


def ecrire_json(d: Dict) -> None:
    sys.stdout.write(json.dumps(d, ensure_ascii=False) + "\n")


def main(argv: List[str]) -> int:
    from .principal import _options
    if not argv:
        raise ErreurCoffre(USAGE, USAGE_TEXTE)
    geste, reste = argv[0], argv[1:]
    if geste == "etat":
        opts, _ = _options(reste, (), ("--synchroniser",))
        ecrire_json(etat(Contexte(), "--synchroniser" in opts))
    elif geste == "admin":
        opts, _ = _options(reste, (), ("--remplacer",))
        ecrire_json(geste_admin(Contexte(), "--remplacer" in opts))
    elif geste == "cle-papier":
        opts, _ = _options(reste, ("--cle-papier-fd",), ())
        if "--cle-papier-fd" not in opts:
            raise ErreurCoffre(USAGE, "--cle-papier-fd N : la clé papier arrive par un tube de Coffre.app, jamais en "
                                      "argument, dans l'environnement ni au terminal")
        fd = session.numero_de_descripteur(opts["--cle-papier-fd"], "--cle-papier-fd")
        ecrire_json(geste_cle_papier(Contexte(), fd))
    elif geste == "plan":
        _options(reste, (), ())
        ecrire_json(geste_plan(Contexte()))
    elif geste == "serveur":
        opts, pos = _options(reste, (), (), positionnels_max=1)
        gestes = {"a-blanc": geste_a_blanc, "migrer": geste_migrer, "enrolement": geste_enrolement, "bundle": geste_bundle}
        if len(pos) != 1 or pos[0] not in gestes:
            raise ErreurCoffre(USAGE, USAGE_TEXTE)
        ecrire_json(gestes[pos[0]](Contexte()))
    elif geste == "bascule":
        opts, _ = _options(reste, (), ("--retour",))
        ecrire_json(geste_bascule(Contexte(), "--retour" in opts))
    else:
        raise ErreurCoffre(USAGE, USAGE_TEXTE)
    return 0
