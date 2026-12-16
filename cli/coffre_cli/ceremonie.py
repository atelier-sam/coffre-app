"""Cérémonie des clés (FORMAT § 2-3) : `coffre cles initialiser`, `coffre cles publier`.

Ce qui est TIRÉ ici : k_site, k_secret (32 octets aléatoires), la clé de coffre perso et une
NOUVELLE clé fichier infra (R5 : l'ancienne clé age, qui ouvre tout le SOPS gelé, n'est PAS
réemployée). Ce qui est FOURNI : les DESTINATAIRES de l'enclave (`age1tag1…`, age-plugin-se) et
de la clé papier — la clé papier privée n'est jamais vue par ce programme, donc jamais écrite.

Où chaque secret finit :
- clé de coffre perso et k_site : dans `cles/perso.age` (chiffré pour l'enclave et la clé papier) ; k_site seul
  aussi dans `cles/site.age` (chiffré pour la liste perso : la porte d'un appareil sans enclave, FORMAT § 12) —
  jamais sur disque en clair, jamais affichés ;
- k_secret : UNIQUEMENT dans `cles/secret.age` (chiffré pour les destinataires d'infra) ;
- clé fichier infra : `cle-infra.txt` (0600) — c'est son rôle : lectures sans interaction.

Publication : les cinq fichiers partent au service par son opération d'ADMINISTRATION,
`coffre-service ecrire-cles --appareil <n>` (service/coffre_service/admin.py), jamais par l'API.
La commande `COFFRE_ADMIN_PUBLIER` la désigne (par ex. `ssh root@10.0.0.5 docker exec -i coffre
coffre-service ecrire-cles --appareil mac-mini`) et reçoit sur son entrée standard EXACTEMENT
`{"fichiers": {chemin: {"contenu_b64", "version_attendue"}}}` (clés fermées, « absent » à la
cérémonie initiale). Le Mac vérifie ENSUITE, par fetch, que la tête porte exactement les
empreintes épinglées. Les fichiers restent dans `<état>/ceremonie/` (chiffrés ou publics) pour
rejouer `coffre cles publier` si la publication a échoué.
"""
from __future__ import annotations

import base64
import json
import os
import shlex
import sys
from typing import Dict, List, Optional

from . import epingles as epingles_mod
from . import modes, processus
from .ageoutil import DESTINATAIRE
from .codes import INCONNUE, INTEGRITE, USAGE, ErreurCoffre
from .contexte import Contexte, avertir
from .etat import assurer_dossier, ecrire_atomique, maintenant_iso
from .gitoutil import empreinte_blob


def _destinataire(valeur: Optional[str], nom: str, tag_permis: bool) -> str:
    if not valeur or not DESTINATAIRE.fullmatch(valeur):
        raise ErreurCoffre(USAGE, "%s : destinataire age attendu (age1…)" % nom)
    if valeur.startswith("age1tag1") and not tag_permis:
        raise ErreurCoffre(USAGE, "%s : destinataire X25519 attendu (la clé papier n'est pas matérielle)" % nom)
    return valeur


def _dossier_sortie(ctx: Contexte, sortie: Optional[str]) -> str:
    return sortie or ctx.config.chemin_etat("ceremonie")


def fabriquer(ctx: Contexte, enclave: str, papier: str, serveur: Optional[str] = None) -> Dict[str, bytes]:
    """Tire les clés et rend les cinq fichiers. Écrit la clé fichier infra (0600, jamais écrasée)."""
    if os.path.exists(ctx.config.epingles):
        raise ErreurCoffre(USAGE, "épingles déjà présentes : la cérémonie initiale a déjà eu lieu sur cet appareil")
    if os.path.exists(ctx.config.cle_infra):
        raise ErreurCoffre(USAGE, "une clé fichier infra existe déjà (%s) : refus de l'écraser" % ctx.config.cle_infra)
    k_site, k_secret = os.urandom(32), os.urandom(32)
    perso_prive, perso_public = ctx.age.generer_cle()
    infra_prive, infra_public = ctx.age.generer_cle()
    recipients_perso = perso_public + "\n"
    recipients_infra = infra_public + "\n" + perso_public + "\n"
    recipients_serveur = (serveur + "\n" if serveur else "") + recipients_infra
    clair_perso = json.dumps({"format": 1, "cle_coffre_perso": perso_prive,
                              "k_site": base64.b64encode(k_site).decode("ascii")}).encode("utf-8")
    clair_secret = json.dumps({"format": 1, "k_secret": base64.b64encode(k_secret).decode("ascii")}).encode("utf-8")
    # `cles/site.age` (FORMAT § 12) : le jumeau perso de `secret.age`, pour la liste perso. Un coffre neuf naît avec,
    # comme avec les cinq autres ; il n'est ÉPINGLÉ qu'à la fondation de la chaîne (`coffre appareils fonder`).
    clair_site = json.dumps({"format": 1, "k_site": base64.b64encode(k_site).decode("ascii")}).encode("utf-8")
    fichiers = {
        "cles/perso.age": ctx.age.chiffrer(clair_perso, [enclave, papier]),
        "cles/secret.age": ctx.age.chiffrer(clair_secret, [infra_public, perso_public]),
        epingles_mod.CHEMIN_SITE: ctx.age.chiffrer(clair_site, [perso_public]),
        "perso/.age-recipients": recipients_perso.encode("ascii"),
        "infra/.age-recipients": recipients_infra.encode("ascii"),
        "serveur/.age-recipients": recipients_serveur.encode("ascii"),
    }
    assurer_dossier(os.path.dirname(ctx.config.cle_infra) or ".")
    fd = os.open(ctx.config.cle_infra, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="ascii") as f:
        f.write("# created: %s\n# public key: %s\n%s\n" % (maintenant_iso(), infra_public, infra_prive))
    return fichiers


def ecrire_sortie(dossier: str, fichiers: Dict[str, bytes]) -> None:
    for chemin, contenu in fichiers.items():
        ecrire_atomique(os.path.join(dossier, chemin), contenu, 0o600)


def lire_sortie(dossier: str) -> Dict[str, bytes]:
    fichiers = {}
    for chemin in epingles_mod.CHEMINS:
        try:
            with open(os.path.join(dossier, chemin), "rb") as f:
                fichiers[chemin] = f.read()
        except OSError:
            raise ErreurCoffre(USAGE, "fichier de cérémonie absent : %s" % chemin) from None
    # `cles/site.age` : facultatif ici (un dossier de cérémonie d'avant P7b ne l'a pas), publié s'il y est.
    try:
        with open(os.path.join(dossier, epingles_mod.CHEMIN_SITE), "rb") as f:
            fichiers[epingles_mod.CHEMIN_SITE] = f.read()
    except OSError:
        pass
    return fichiers


def publier(ctx: Contexte, fichiers: Dict[str, bytes], attendues: Optional[Dict[str, str]] = None) -> None:
    """Envoie à l'opération d'administration (`coffre-service ecrire-cles`) les fichiers qui ne
    sont pas déjà à la tête, chacun avec sa version attendue (comparaison-échange : une
    cérémonie ne remplace jamais en aveugle un fichier que quelqu'un d'autre a changé), puis
    vérifie par fetch que la tête porte exactement les empreintes épinglées.

    `attendues` (revue AVAL R11) : les versions que la PRÉPARATION a vues, figées avec elle. Sans elles, les versions sont
    relues à la tête AU MOMENT de l'envoi — c'est-à-dire APRÈS l'invite de signature, qui attend l'utilisateur : un fichier changé par
    quelqu'un d'autre pendant ce temps serait écrasé sans que la comparaison-échange le voie."""
    envoyer(ctx, fichiers, attendues)
    verifier_tete(ctx)


def envoyer(ctx: Contexte, fichiers: Dict[str, bytes], attendues: Optional[Dict[str, str]] = None) -> None:
    """La première moitié de `publier` : l'envoi et le fetch qui le suit. La FONDATION de la chaîne (`fondation.py`)
    s'arrête ici : ses épingles sont encore de format 1, et ne rejoignent la tête (format 3) que par l'adoption, qui vient
    après l'envoi. `verifier_tete` est alors jouée APRÈS l'adoption."""
    seul = ctx.config.mode == "seul"
    commande = ctx.config.admin_publier
    if not commande and not seul:
        raise ErreurCoffre(USAGE, "%s : les fichiers sont prêts dans le dossier de cérémonie, à publier par "
                                  "l'opération d'administration du service"
                           % ctx.config.reglage_manquant("COFFRE_ADMIN_PUBLIER"))
    ctx.synchroniser(force=True, borne=ctx.config.borne_fetch_ecriture)  # dépôt vide : échec attendu, tête nulle
    tete = ctx.git.resoudre()
    # Les chemins À PUBLIER, pas seulement les cinq de la cérémonie : une approbation ajoute le registre, ses
    # signatures et une transition (docs/API.md § 7.3), chacun avec sa version attendue ou « absent ».
    a_la_tete = ctx.git.arbre(tete, sorted(fichiers)) if tete else {}
    if attendues is not None:
        manquantes = sorted(set(fichiers) - set(attendues))
        if manquantes:  # une précondition oubliée serait relue à la tête : exactement ce que R11 interdit
            raise ErreurCoffre(INTEGRITE, "préparation sans version attendue pour : %s" % ", ".join(manquantes))
    demandes = {c: {"contenu_b64": base64.b64encode(b).decode("ascii"),
                    "version_attendue": (attendues[c] if attendues is not None else a_la_tete.get(c) or "absent")}
                for c, b in fichiers.items() if a_la_tete.get(c) != empreinte_blob(b)}
    if demandes:
        corps = json.dumps({"fichiers": demandes})
        r = processus.lancer(modes.argv_local(ctx.config, "ecrire-cles") if seul else shlex.split(commande), entree=corps.encode("utf-8"), borne=120)
        if not r.ok:
            raise ErreurCoffre(INCONNUE, "publication des clés en échec (code %d) : relancer « coffre cles publier »" % r.code)
    if not ctx.synchroniser(force=True, borne=ctx.config.borne_fetch_ecriture):
        raise ErreurCoffre(INCONNUE, "clés publiées mais fetch impossible : « coffre diagnostic » puis relancer")


def verifier_tete(ctx: Contexte) -> None:
    """La seconde moitié de `publier` : la tête du dépôt porte exactement les empreintes épinglées de CET appareil."""
    tete = ctx.git.resoudre()
    # Contre les épingles COURANTES : l'avance de chaîne de la synchronisation ci-dessus les a déplacées si (et
    # seulement si) la transition publiée se vérifie. Une transition refusée laisse donc l'écart, et l'erreur.
    ecarts = ctx.ecarts_a(tete)[0] if tete else list(ctx.chemins_epingles())
    if ecarts:
        raise ErreurCoffre(INTEGRITE, "après publication, la tête diffère des épingles : %s" % ", ".join(ecarts))


def initialiser(ctx: Contexte, enclave: str, papier: str, serveur: Optional[str], publier_: bool,
                sortie: Optional[str], verifier_enclave: bool) -> int:
    enclave = _destinataire(enclave, "--enclave", tag_permis=True)
    papier = _destinataire(papier, "--papier", tag_permis=False)
    if serveur is not None:
        serveur = _destinataire(serveur, "--serveur", tag_permis=False)
    fichiers = fabriquer(ctx, enclave, papier, serveur)
    dossier = _dossier_sortie(ctx, sortie)
    ecrire_sortie(dossier, fichiers)
    blobs = {c: empreinte_blob(b) for c, b in fichiers.items()}
    epingles_mod.ecrire(ctx.config.epingles, blobs)
    ctx.invalider_epingles()
    if verifier_enclave:
        # UNE invite Touch ID : l'enclave sait-elle déballer ce qu'on vient de lui confier ?
        clair = ctx.age.dechiffrer_fichier(fichiers["cles/perso.age"], ctx.config.identite_enclave, borne=300)
        if b"cle_coffre_perso" not in clair:
            raise ErreurCoffre(INTEGRITE, "l'identité d'enclave ne déballe pas cles/perso.age")
    sys.stdout.write("Cérémonie : fichiers dans %s, épingles écrites dans %s\n" % (dossier, ctx.config.epingles))
    for c in epingles_mod.CHEMINS:
        sys.stdout.write("  %-26s %s\n" % (c, blobs[c]))
    if publier_:
        publier(ctx, fichiers)
        sys.stdout.write("Publiés et vérifiés à la tête du dépôt.\n")
    else:
        avertir("fichiers NON publiés : « coffre cles publier » quand l'opération d'administration est prête")
    return 0


def cle_papier(ctx: Contexte) -> int:
    """Une clé papier NEUVE, pour la personne qui crée son coffre : `{"cle", "destinataire"}` sur la sortie standard, rien sur
    le disque. Coffre.app la montre, la fait recopier en partie, puis ne garde que le destinataire pour `cles creer`."""
    prive, public = ctx.age.generer_cle()
    sys.stdout.write(json.dumps({"cle": prive, "destinataire": public}) + "\n")
    return 0


def creer(ctx: Contexte, papier: Optional[str]) -> int:
    """Un coffre neuf sur CE Mac, d'un geste (premier lancement de Coffre.app) : clé de l'enclave tirée si elle manque, moteur
    local (`modes.creer_local`), puis la cérémonie complète, publiée et éprouvée par l'enclave (une invite Touch ID)."""
    papier = _destinataire(papier, "--papier", tag_permis=False)
    c = ctx.config
    if c.mode is not None or os.path.exists(c.epingles) or os.path.exists(c.cle_infra):
        raise ErreurCoffre(USAGE, "ce Mac a déjà un coffre : rien n'a été créé")
    greffon = os.path.join(os.path.dirname(c.age), "age-plugin-se")
    if not os.path.exists(c.identite_enclave):
        assurer_dossier(os.path.dirname(c.identite_enclave))
        r = processus.lancer([greffon, "keygen", "--recipient-type", "tag", "--access-control", "any-biometry-or-passcode",
                              "-o", c.identite_enclave], borne=120, env=ctx.age._env())
        if not r.ok:
            raise ErreurCoffre(USAGE, "clé de ce Mac impossible à créer dans le Secure Enclave : %s"
                               % r.erreur.decode("utf-8", "replace").strip()[:200])
        os.chmod(c.identite_enclave, 0o600)
    r = processus.lancer([greffon, "recipients", "--recipient-type", "tag", "-i", c.identite_enclave], borne=30, env=ctx.age._env())
    enclave = r.sortie.decode("ascii", "replace").strip() if r.ok else ""
    if not enclave.startswith("age1tag1"):
        raise ErreurCoffre(INTEGRITE, "clé de ce Mac illisible (%s)" % c.identite_enclave)
    modes.creer_local(c)
    return initialiser(Contexte(), enclave, papier, None, True, None, True)


def main(argv: List[str]) -> int:
    from .principal import _options
    if argv[:1] == ["papier"] and len(argv) == 1:
        return cle_papier(Contexte())
    if argv[:1] == ["creer"]:
        opts, _ = _options(argv[1:], ("--papier",), ())
        return creer(Contexte(), opts.get("--papier"))
    if not argv or argv[0] not in ("initialiser", "publier"):
        raise ErreurCoffre(USAGE, "usage : coffre cles initialiser --enclave <age1tag1…> --papier <age1…> "
                                  "[--serveur <age1…>] [--publier] [--sortie DIR] [--verifier-enclave] | coffre cles publier [--sortie DIR] "
                                  "| coffre cles papier | coffre cles creer --papier <age1…>")
    ctx = Contexte()
    if argv[0] == "initialiser":
        opts, _ = _options(argv[1:], ("--enclave", "--papier", "--serveur", "--sortie"),
                           ("--publier", "--verifier-enclave"))
        return initialiser(ctx, opts.get("--enclave", ""), opts.get("--papier", ""), opts.get("--serveur"),
                           "--publier" in opts, opts.get("--sortie"), "--verifier-enclave" in opts)
    opts, _ = _options(argv[1:], ("--sortie",), ())
    fichiers = lire_sortie(_dossier_sortie(ctx, opts.get("--sortie")))
    ep = ctx.epingles()
    for c, b in fichiers.items():
        if c in ep and empreinte_blob(b) != ep[c]:  # `site.age` n'a pas d'épingle avant la fondation de la chaîne
            raise ErreurCoffre(INTEGRITE, "%s du dossier de cérémonie ≠ son épingle : refus de publier" % c)
    publier(ctx, fichiers)
    sys.stdout.write("Publiés et vérifiés à la tête du dépôt.\n")
    return 0
