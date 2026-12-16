"""`coffre approuver` et `coffre revoquer` : une approbation est une TRANSITION signée, jamais une route (FORMAT § 11.4).

Le déroulé, dans l'ordre (chaque étape peut s'arrêter sans avoir rien envoyé tant que le temps T n'est pas parti) :

1. PRÉPARATION (rien n'est envoyé) : l'état de confiance courant est celui des épingles de format 3 ; le registre
   suivant (version + 1, `precedent` = SHA-256 du courant) est fabriqué ; les gardes de registre sont jouées sur ce
   qui sera signé ; les listes de destinataires suivent le registre (I9) ; `cles/secret.age` est ré-enveloppé vers la
   nouvelle liste d'infra et `cles/site.age` vers la nouvelle liste perso (FORMAT § 12) ; la transition lie l'état
   AVANT à l'état APRÈS, `site` compris.
   Une approbation accorde le JEU COMPLET (`R.CAPACITES_APPROBATION`, toutes les capacités sauf `autoriser`) : un
   appareil approuvé a tout, le coffre perso compris. Ce que la demande dit vouloir ne borne rien ; seul
   `--capacites` explicite restreint.
2. SIGNATURE (rien n'est envoyé) : la CLI écrit sur un descripteur ce qu'il y a à signer, avec un libellé qui nomme
   l'appareil, le code de comparaison et le nombre de capacités (M6), et reçoit sur un autre les signatures BRUTES de
   l'autorité (Coffre.app, clé dans l'enclave). Elle fabrique elle-même l'enveloppe SSHSIG et la FAIT VÉRIFIER par
   `ssh-keygen -Y verify` : une réponse fausse n'atteint jamais le dépôt.
3. VÉRIFICATION de bout en bout : la transition signée est rejouée par `transitions.verifier_transition` sur l'état
   courant, exactement ce que fera chaque autre appareil. Ce qui ne passe pas ici ne part pas.
4. TEMPS T : publication par `ceremonie.publier` (opération d'administration, version attendue par fichier), fetch,
   avance des épingles de CET appareil par sa propre vérification de chaîne.
5. SYNCHRONISEUR de l'hôte (s'il est configuré) : l'accès ssh de l'appareil approuvé s'ouvre, ou celui du révoqué
   se ferme. Un échec n'est pas fatal : le cron de l'hôte rattrape à son prochain passage.
6. TEMPS R : `coffre rechiffrer` pour chaque magasin dont la liste a changé (UNE invite Touch ID). Facultatif
   (`--sans-rechiffrer`) : la cérémonie peut grouper plusieurs transitions avant un seul temps R.

⚠ Une révocation retire la clé de la liste ET la clé ssh de l'hôte ; elle ne reprend pas ce que l'appareil a déjà
lu : les versions ANCIENNES des entrées restent chiffrées pour lui dans l'historique, et NI `k_secret` NI `k_site` ne
changent (D5 : pas de rotation à la révocation). Les deux enveloppes sont refaites sans lui, mais sa copie ancienne
les ouvre encore : la CLI le DIT à la fin de la révocation (`_exposition`), le perso et l'infra qu'il lisait sont à
considérer comme exposés.
"""
from __future__ import annotations

import base64
import json
import os
import select
import shlex
import sys
import time
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

from . import avance, ceremonie, enrolement, processus, rechiffrer, session
from . import epingles as epingles_mod
from . import registre as R
from . import signatures, transitions
from .ageoutil import lire_destinataires
from .chaine import id_du_chemin
from .codes import CONNEXION, INCONNUE, INTEGRITE, REFUSE, USAGE, ErreurCoffre
from .contexte import Contexte, avertir
from .gitoutil import empreinte_blob

BORNE_SIGNATURE = 300.0  # l'invite Touch ID attend l'utilisateur : on ne coupe pas une validation en cours, on finit par la rendre
TAILLE_REPONSE = 16 * 1024
LOT_ENTREES = 1000


@dataclass
class Preparation:
    type: str
    nom: str
    courant: transitions.EtatConfiance
    registre: R.Registre  # celui de l'état APRÈS
    transition: bytes
    fichiers: Dict[str, bytes]  # à publier (listes, secret.age, registre) — les signatures s'y ajoutent
    objets: Dict[str, bytes]  # empreinte de blob → octets, pour juger la transition avant qu'elle soit au dépôt
    rechiffrement: Dict[str, str]
    entrees: Dict[str, int]
    libelle: str
    code: Optional[str]
    # Dit à l'utilisateur APRÈS la publication, à la place de rien : ce que la transition ne peut pas défaire (une révocation).
    avertissement: Optional[str] = None
    # Revue AVAL R11 : chemin → version vue à la BASE de la préparation (« absent » ou sha de blob), pour tout ce qui sera
    # publié, signatures comprises. Figées ici, envoyées telles quelles : l'invite de signature attend l'utilisateur, et relire la
    # tête APRÈS elle laisserait écraser sans le voir ce que quelqu'un d'autre a écrit entre-temps.
    attendues: Optional[Dict[str, str]] = None
    # Le GESTE que la demande de signature annonce à Coffre.app, quand il n'est pas le type de la transition. La
    # fondation signe une transition de type `ajout` (la transition 1 ajoute la confiance), mais l'app la juge contre
    # un plan, pas contre une demande d'accès : la demande dit donc « fondation », et un juge d'approbation ne peut pas
    # la prendre pour la sienne (P7c, `AttenteSignature.fondation`).
    operation: Optional[str] = None

    def lecteur(self, ctx: Contexte):
        def lire(sha: str) -> bytes:
            return self.objets[sha] if sha in self.objets else ctx.git.lire(sha)
        return lire


# ── préparation ────────────────────────────────────────────────────────────────────────────────────


def _etat_courant(ctx: Contexte) -> Tuple[str, transitions.EtatConfiance]:
    """(commit de base, état de confiance) : fetch forcé, aucune alarme bloquante, épingles de format 2, et la tête ne
    porte AUCUNE transition que cet appareil n'a pas adoptée (sinon le numéro suivant serait déjà pris)."""
    base = ctx.preparer_ecriture()
    pins = ctx.pins()
    if pins.format != epingles_mod.FORMAT_COURANT:
        raise ErreurCoffre(USAGE, "aucune chaîne adoptée sur cet appareil : « coffre appareils adopter --ancre … » d'abord")
    jsons, _ = avance.transitions_de_tete(ctx, base)
    if max(jsons, default=0) != pins.transition:
        raise ErreurCoffre(INTEGRITE, "le dépôt porte des transitions que cet appareil n'a pas adoptées : « coffre diagnostic »")
    return base, transitions.etat_de_confiance(pins.blobs, pins.blobs[epingles_mod.CHEMIN_AUTORITES],
                                              pins.blobs[epingles_mod.CHEMIN_REGISTRE], pins.transition,
                                              pins.empreinte, ctx.git.lire)


def _construire(ctx: Contexte, base: str, courant: transitions.EtatConfiance, type_: str, nom: str,
                appareils: Dict[str, R.Appareil], libelle, code: Optional[str]) -> Preparation:
    lecteur = ctx.git.lire
    octets_registre = R.octets_registre(courant.registre.version + 1, R.sha256_hex(courant.registre.octets), appareils)
    registre = R.analyser_registre(octets_registre)
    R.gardes(registre, courant.autorites, courant.registre, type_)  # AVANT toute signature (revue I7)
    avant_listes = transitions.lire_listes(courant.etat, lecteur)
    cle_perso = R.coherence(courant.registre, avant_listes)  # l'état courant doit déjà être cohérent (I9)
    attendues = R.listes_attendues(registre, cle_perso)
    blobs = dict(courant.etat.blobs)
    objets: Dict[str, bytes] = {}
    fichiers: Dict[str, bytes] = {}
    rechiffrement: Dict[str, str] = {}
    for m in R.MAGASINS:
        chemin = epingles_mod.recipients_de(m)
        if set(lire_destinataires(attendues[m].decode("ascii"))) == set(avant_listes[m]):
            continue  # même ensemble : on garde les octets en place (aucun rechiffrement pour rien)
        sha = empreinte_blob(attendues[m])
        blobs[chemin], objets[sha], fichiers[chemin], rechiffrement[m] = sha, attendues[m], attendues[m], sha
    if epingles_mod.recipients_de("infra") in fichiers:
        # k_secret reste le même : seul son enveloppe change, vers les nouveaux destinataires d'infra.
        secret = ctx.age.chiffrer(ctx.clair_secret_age(), lire_destinataires(attendues["infra"].decode("ascii")))
        sha = empreinte_blob(secret)
        blobs["cles/secret.age"], objets[sha], fichiers["cles/secret.age"] = sha, secret, secret
    site_apres = courant.etat.site
    if "perso" in rechiffrement:
        # `cles/site.age` SUIT la liste perso (FORMAT § 12) : même `k_site`, enveloppe vers la NOUVELLE liste perso, dans
        # la même transition (« site change si et seulement si la liste perso change », `transitions._controler_site`).
        # Sans cette ré-enveloppe un appareil approuvé ne pourrait pas ouvrir le fichier, et un appareil révoqué
        # l'ouvrirait encore à la tête.
        site = ctx.age.chiffrer(ctx.clair_site_age(), lire_destinataires(attendues["perso"].decode("ascii")))
        site_apres = empreinte_blob(site)
        objets[site_apres], fichiers[epingles_mod.CHEMIN_SITE] = site, site
    sha_registre = empreinte_blob(octets_registre)
    objets[sha_registre], fichiers[epingles_mod.CHEMIN_REGISTRE] = octets_registre, octets_registre
    apres = R.EtatCles(blobs, courant.etat.autorites, sha_registre, site_apres)
    transition = R.octets_transition(courant.n + 1, type_, courant.empreinte, courant.etat, apres, rechiffrement)
    entrees = {m: len([c for c in ctx.git.arbre(base, [m + "/"]) if id_du_chemin(c)]) for m in rechiffrement}
    n_apres = courant.n + 1
    a_publier = sorted(set(fichiers) | {R.CHEMIN_SIG_REGISTRE, R.chemin_transition(n_apres), R.chemin_transition(n_apres) + ".sig"})
    vus = ctx.git.arbre(base, a_publier)
    return Preparation(type_, nom, courant, registre, transition, fichiers, objets, rechiffrement, entrees,
                       libelle(registre), code, attendues={c: vus.get(c) or "absent" for c in a_publier})


def preparer_approbation(ctx: Contexte, reference: str, capacites: Optional[Sequence[str]]) -> Preparation:
    base, courant = _etat_courant(ctx)
    demande = enrolement.choisir(enrolement.lire_demandes(ctx), reference)
    if not demande.valide:
        raise ErreurCoffre(USAGE, "demande %s refusée à l'approbation : %s" % (demande.id[:8], demande.motif))
    d = demande.demande
    if d.nom in courant.registre.appareils:
        raise ErreurCoffre(USAGE, "« %s » est déjà inscrit au registre (une rotation de clés n'est pas une approbation)" % d.nom)
    # Revue AVAL R5 : une identité age = UN appareil. Deux fiches qui la partageraient n'apparaîtraient qu'une fois dans
    # les listes de destinataires (dédupliquées) : révoquer l'une laisserait l'accès à l'autre. Les fiches RÉVOQUÉES
    # comptent : leur identité a lu des clés, la réutiliser les rendrait à un nouvel appareil sans qu'aucune liste change.
    pris = R.fiche_portant_l_age(courant.registre, d.age)
    if pris is not None:
        raise ErreurCoffre(USAGE, "l'identité age de « %s » est déjà portée par « %s » (active ou révoquée) : un appareil, "
                                  "une identité — la demande doit proposer une clé age neuve" % (d.nom, pris))
    if d.age == R.coherence(courant.registre, transitions.lire_listes(courant.etat, ctx.git.lire)):
        raise ErreurCoffre(USAGE, "l'identité age de « %s » est la clé de coffre perso : un appareil ne la partage pas" % d.nom)
    # Un appareil approuvé a TOUT, le coffre perso compris. Les capacités que la demande DIT vouloir
    # (`d.capacites`) ne bornent plus rien : une demande étroite reçoit quand même le jeu complet (D3), car c'est
    # l'approbateur qui décide, et il approuve un appareil, pas une liste de cases. Seul `--capacites` EXPLICITE restreint.
    accordees = tuple(sorted(set(capacites))) if capacites else R.CAPACITES_APPROBATION
    if not accordees or not set(accordees) <= set(R.CAPACITES):
        raise ErreurCoffre(USAGE, "--capacites : au moins une, parmi %s" % ", ".join(R.CAPACITES))
    appareils = dict(courant.registre.appareils)
    appareils[d.nom] = R.Appareil(d.nom, d.ssh, d.age, accordees, True)
    return _construire(
        ctx, base, courant, "ajout", d.nom, appareils,
        lambda registre: "Approuver « %s » (code %s) : %s%d capacité(s) — %s" % (
            d.nom, demande.code, "accès complet, " if set(accordees) == set(R.CAPACITES_APPROBATION) else "",
            len(accordees), " ".join(accordees)), demande.code)


def preparer_revocation(ctx: Contexte, nom: str) -> Preparation:
    base, courant = _etat_courant(ctx)
    ancien = courant.registre.appareils.get(nom)
    if ancien is None or not ancien.actif:
        raise ErreurCoffre(USAGE, "« %s » n'est pas un appareil actif du registre" % nom)
    appareils = dict(courant.registre.appareils)
    appareils[nom] = R.Appareil(nom, ancien.ssh, ancien.age, ancien.capacites, False)
    prep = _construire(
        ctx, base, courant, "revocation", nom, appareils,
        lambda registre: "Révoquer « %s » : %d capacité(s) retirée(s)" % (nom, len(ancien.capacites)), None)
    prep.avertissement = _exposition(nom, ancien)
    return prep


def _exposition(nom: str, ancien: R.Appareil) -> Optional[str]:
    """Ce que l'appareil révoqué SAIT et qu'aucune transition ne lui reprend (D5 : ni `k_site` ni `k_secret` ne tournent).

    Un appareil de la liste perso a ouvert `cles/site.age` (donc `k_site`) ; un appareil de la liste infra a ouvert
    `cles/secret.age` (donc `k_secret`). La révocation ré-enveloppe ces deux fichiers sans lui, mais sa COPIE ANCIENNE
    s'ouvre encore, et avec `k_site` ou `k_secret` il peut déchiffrer et sceller les entrées qu'il a déjà vues."""
    connues = [cle for cap, cle in (("lire:perso", "k_site"), ("lire:infra", "k_secret")) if cap in ancien.capacites]
    if not connues:
        return None
    return ("⚠ « %s » connaît %s, et la révocation ne les renouvelle PAS : elle lui ferme les lectures à venir, pas ce "
            "qu'il a déjà lu. Le perso et l'infra qu'il pouvait lire sont à considérer comme exposés ; changer ces "
            "secrets (et, au besoin, la clé de coffre) est un geste à part." % (nom, " et ".join(connues)))


# ── signature par descripteurs ─────────────────────────────────────────────────────────────────────


def _b64(octets: bytes) -> str:
    return base64.b64encode(octets).decode("ascii")


def _ecrire(fd: int, octets: bytes, borne: float) -> None:
    fin, vu = time.monotonic() + borne, 0
    while vu < len(octets):
        reste = fin - time.monotonic()
        if reste <= 0 or not select.select([], [fd], [], reste)[1]:
            raise ErreurCoffre(CONNEXION, "l'autorité ne lit pas la demande de signature : rien n'a été envoyé")
        try:
            vu += os.write(fd, octets[vu:vu + 4096])
        except BrokenPipeError:
            raise ErreurCoffre(CONNEXION, "l'autorité a fermé le descripteur de demande : rien n'a été envoyé") from None


def _lire_ligne(fd: int, borne: float) -> bytes:
    fin, tampon = time.monotonic() + borne, b""
    while b"\n" not in tampon:
        reste = fin - time.monotonic()
        if reste <= 0 or not select.select([fd], [], [], reste)[0]:
            raise ErreurCoffre(CONNEXION, "signature non reçue dans le délai : rien n'a été envoyé")
        morceau = os.read(fd, 4096)
        if not morceau:
            break
        tampon += morceau
        if len(tampon) > TAILLE_REPONSE:
            raise ErreurCoffre(INTEGRITE, "réponse de l'autorité démesurée : refus")
    if not tampon.strip():
        raise ErreurCoffre(CONNEXION, "l'autorité n'a rien signé (fermeture sans réponse) : rien n'a été envoyé")
    return tampon.split(b"\n", 1)[0]


def faire_signer(ctx: Contexte, prep: Preparation, fd_demande: int, fd_signature: int,
                 borne: float = BORNE_SIGNATURE) -> Tuple[bytes, bytes]:
    """(signature du registre, signature de la transition), enveloppes SSHSIG déjà vérifiées par ssh-keygen.

    CONSOMME les deux descripteurs (fermés à la sortie, quelle qu'elle soit) : le propriétaire d'un descripteur
    est celui qui le ferme, et un numéro fermé deux fois peut viser le descripteur d'un autre."""
    ouverts = {fd_demande, fd_signature}
    try:
        signataires = [a for a in prep.courant.autorites.candidates(prep.type) if a.portee == "*"]
        if not signataires:
            raise ErreurCoffre(USAGE, "aucune autorité de portée « * » ne peut signer une transition « %s »" % prep.type)
        a_signer = [("registre", "coffre-registre", prep.registre.octets),
                    ("transition", "coffre-transition", prep.transition)]
        demande = {"format": 1, "operation": prep.operation or prep.type, "libelle": prep.libelle, "nom": prep.nom, "code": prep.code,
                   "autorites": [a.nom for a in signataires], "rechiffrement": prep.entrees,
                   "a_signer": [{"nom": n, "espace": e, "octets_b64": _b64(o),
                                 "donnee_b64": _b64(signatures.donnee_a_signer(e, o))} for n, e, o in a_signer]}
        _ecrire(fd_demande, (json.dumps(demande, separators=(",", ":")) + "\n").encode("utf-8"),
                ctx.config.borne_session)
        os.close(fd_demande)  # la fin du flux dit à l'autorité que la demande est complète
        ouverts.discard(fd_demande)
        reponse = R.lire_json_ferme(_lire_ligne(fd_signature, borne), TAILLE_REPONSE, "réponse de l'autorité")
        return _verifier_reponse(reponse, signataires, a_signer)
    finally:
        for fd in ouverts:
            try:
                os.close(fd)
            except OSError:
                pass


def _verifier_reponse(reponse: Dict, signataires: Sequence[R.Autorite],
                      a_signer: Sequence[Tuple[str, str, bytes]]) -> Tuple[bytes, bytes]:
    if set(reponse) == {"refus"}:
        raise ErreurCoffre(REFUSE, "l'autorité a refusé de signer : rien n'a été envoyé")
    R.cles_fermees(reponse, ("autorite", "signatures"), (), "réponse de l'autorité")
    autorite = next((a for a in signataires if a.nom == reponse["autorite"]), None)
    brutes = reponse["signatures"]
    if autorite is None or not isinstance(brutes, dict) or set(brutes) != {n for n, _, _ in a_signer}:
        raise R.refus("réponse de l'autorité : signataire ou signatures hors de ce qui a été demandé")
    enveloppes = []
    for nom, espace, octets in a_signer:
        try:
            brut = base64.b64decode(brutes[nom], validate=True) if isinstance(brutes[nom], str) else b""
        except ValueError:
            brut = b""
        enveloppes.append(signatures.enveloppe_verifiee(octets, autorite.cle, espace, brut))
    return enveloppes[0], enveloppes[1]


# ── publication, hôte, rechiffrement ───────────────────────────────────────────────────────────────


def publier_temps_t(ctx: Contexte, prep: Preparation, sig_registre: bytes, sig_transition: bytes) -> None:
    n = prep.courant.n + 1
    fichiers = dict(prep.fichiers)
    fichiers[R.CHEMIN_SIG_REGISTRE] = sig_registre
    fichiers[R.chemin_transition(n)] = prep.transition
    fichiers[R.chemin_transition(n) + ".sig"] = sig_transition
    ceremonie.publier(ctx, fichiers, prep.attendues)


def lancer_synchroniseur(ctx: Contexte) -> bool:
    """Vrai si l'hôte a appliqué le registre. Jamais fatal : la transition est au dépôt, le cron de l'hôte rattrape."""
    if not ctx.config.admin_synchroniseur:
        avertir("%s : l'hôte appliquera le registre au prochain passage de son cron"
                % ctx.config.reglage_manquant("COFFRE_ADMIN_SYNCHRONISEUR"))
        return False
    r = processus.lancer(shlex.split(ctx.config.admin_synchroniseur), borne=120)
    if not r.ok:
        avertir("synchroniseur de l'hôte : code %d — le cron de l'hôte appliquera le registre (5 min)" % r.code)
        return False
    sys.stdout.write("synchroniseur de l'hôte : registre appliqué\n")
    return True


def temps_r(ctx: Contexte, prep: Preparation) -> None:
    for m in sorted(prep.rechiffrement):
        try:
            rechiffrer.main(ctx, m)
        except ErreurCoffre as e:
            raise ErreurCoffre(e.code, "%s — la transition est publiée ; relancer « coffre rechiffrer %s » (ce qui est fait "
                                       "est retenu)" % (e.message, m)) from None


def _resume(prep: Preparation) -> str:
    if not prep.rechiffrement:
        return "aucune liste de destinataires ne change : rien à rechiffrer"
    return " ; ".join("%s : %d entrée(s), au moins %d lot(s)" % (m, prep.entrees[m], max(1, -(-prep.entrees[m] // LOT_ENTREES)))
                      for m in sorted(prep.rechiffrement))


def executer(ctx: Contexte, prep: Preparation, fd_demande: int, fd_signature: int, rechiffrer_: bool) -> int:
    avertir("%s — rechiffrement : %s" % (prep.libelle, _resume(prep)))
    sig_registre, sig_transition = faire_signer(ctx, prep, fd_demande, fd_signature)
    # Ce que chaque autre appareil fera : la transition SIGNÉE rejouée sur l'état courant, objets nouveaux compris.
    # (la signature du registre a déjà été vérifiée par `faire_signer`, contre la clé de l'autorité qui répond.)
    transitions.verifier_transition(prep.courant, prep.transition, sig_transition, prep.lecteur(ctx))
    publier_temps_t(ctx, prep, sig_registre, sig_transition)
    sys.stdout.write("transition %d publiée et adoptée (%s %s)\n" % (prep.courant.n + 1, prep.type, prep.nom))
    if prep.avertissement:
        sys.stdout.write(prep.avertissement + "\n")
    appliquee = lancer_synchroniseur(ctx)
    if rechiffrer_:
        temps_r(ctx, prep)
    elif prep.rechiffrement:
        for m in sorted(prep.rechiffrement):
            avertir("rechiffrement différé : « coffre rechiffrer %s » à lancer" % m)
    return 0 if appliquee or not ctx.config.admin_synchroniseur else INCONNUE


# ── commandes ──────────────────────────────────────────────────────────────────────────────────────


def _descripteurs(opts: Dict[str, str]) -> Tuple[int, int]:
    """Validés AVANT toute synchronisation ou invite : un refus ne coûte rien à l'utilisateur."""
    if "--demande-fd" not in opts or "--signature-fd" not in opts:
        raise ErreurCoffre(USAGE, "--demande-fd N et --signature-fd M : l'autorité (Coffre.app) signe par descripteurs, "
                                  "jamais au terminal")
    fd_d = session.numero_de_descripteur(opts["--demande-fd"], "--demande-fd")
    fd_s = session.numero_de_descripteur(opts["--signature-fd"], "--signature-fd")
    if fd_d == fd_s:
        raise ErreurCoffre(USAGE, "--demande-fd et --signature-fd sont deux descripteurs distincts")
    session.controler_descripteur(fd_d, "--demande-fd")
    session.controler_descripteur(fd_s, "--signature-fd")
    return fd_d, fd_s


def main_approuver(argv: List[str]) -> int:
    from .principal import _options
    opts, pos = _options(argv, ("--capacites", "--demande-fd", "--signature-fd"), ("--sans-rechiffrer",), positionnels_max=1)
    if len(pos) != 1:
        raise ErreurCoffre(USAGE, "usage : coffre approuver <id|nom> [--capacites a,b] [--sans-rechiffrer] "
                                  "--demande-fd N --signature-fd M")
    fd_d, fd_s = _descripteurs(opts)
    ctx = Contexte()
    prep = preparer_approbation(ctx, pos[0], opts["--capacites"].split(",") if "--capacites" in opts else None)
    return executer(ctx, prep, fd_d, fd_s, "--sans-rechiffrer" not in opts)


def main_revoquer(argv: List[str]) -> int:
    from .principal import _options
    opts, pos = _options(argv, ("--demande-fd", "--signature-fd"), ("--sans-rechiffrer",), positionnels_max=1)
    if len(pos) != 1:
        raise ErreurCoffre(USAGE, "usage : coffre revoquer <nom> [--sans-rechiffrer] --demande-fd N --signature-fd M")
    fd_d, fd_s = _descripteurs(opts)
    ctx = Contexte()
    return executer(ctx, preparer_revocation(ctx, pos[0]), fd_d, fd_s, "--sans-rechiffrer" not in opts)
