"""Session perso (docs/SESSION.md § 1-2) : la clé perso ouverte dans Coffre.app, passée par un TUBE.

L'utilisateur n'a pas de Touch ID : chaque déballage de `cles/perso.age` par l'enclave lui fait taper le mot
de passe du Mac. Coffre.app le lui demande UNE fois (`coffre session ouvrir --vers-fd N`), garde le
matériau en mémoire, et le passe aux seules commandes qu'ELLE lance (`coffre --cles-perso-fd N …`).

Pourquoi un descripteur hérité, et seulement lui : une variable d'environnement se lit par
`KERN_PROCARGS2` depuis tout processus du même utilisateur (les agents en sont) ; un argument, par
`ps` ; un fichier temporaire est sur disque. Un tube anonyme n'existe que pour les deux processus
qui en tiennent un bout. D'où le contrôle du descripteur AVANT toute invite : un fichier ordinaire
mettrait la clé sur disque, un terminal l'afficherait.

La CLI n'est PAS cliente d'une session (invariant 2) : rien ici ne cherche une session ailleurs que
dans le descripteur qu'on lui désigne, et `coffre` lancé au terminal garde son invite.
"""
from __future__ import annotations

import base64
import json
import os
import re
import select
import stat
import sys
import time
from dataclasses import dataclass
from typing import Dict, List, Tuple

from . import contexte as contexte_mod
from . import epingles as epingles_mod
from . import portes
from . import registre as R
from .codes import INTEGRITE, SESSION_PERIMEE, USAGE, ErreurCoffre
from .contexte import ClesPerso, Contexte

TAILLE_MAX = 8192  # SESSION § 1 : une ligne, au plus 8 192 octets
CLES_MATERIAU = ("format", "epingle", "cle_coffre_perso", "k_site")  # FERMÉES, dans cet ordre
_SHA = re.compile(r"[0-9a-f]{40}")
# select() ne sait pas surveiller au-delà de FD_SETSIZE (1 024 sur macOS).
_DESCRIPTEUR_MAX = 1023


@dataclass
class Materiau:
    epingle: str
    identite: str  # la clé de coffre perso — en mémoire SEULEMENT
    k_site: bytes


# ── le descripteur ─────────────────────────────────────────────────────────────────────────────

def numero_de_descripteur(texte: str, option: str) -> int:
    """`N` ≥ 3 : 0, 1 et 2 sont l'entrée et les sorties standard. `--vers-fd 1` écrirait la clé
    sur stdout, donc dans le journal ou le transcript de qui lit la sortie."""
    if not re.fullmatch(r"[0-9]{1,4}", texte or ""):
        raise ErreurCoffre(USAGE, "%s attend un numéro de descripteur" % option)
    n = int(texte)
    if n < 3:
        raise ErreurCoffre(USAGE, "%s %d : 0, 1 et 2 sont l'entrée et les sorties standard — un descripteur ≥ 3 "
                                  "(un tube) est attendu" % (option, n))
    if n > _DESCRIPTEUR_MAX:
        raise ErreurCoffre(USAGE, "%s %d : descripteur hors bornes (≤ %d)" % (option, n, _DESCRIPTEUR_MAX))
    return n


def controler_descripteur(n: int, option: str) -> None:
    """SESSION § 2.1.1 : ouvert, et un TUBE ou une socket. Joué AVANT toute invite, toute
    synchronisation, toute lecture : un refus ne coûte à l'utilisateur aucun mot de passe."""
    try:
        mode = os.fstat(n).st_mode
    except OSError:
        raise ErreurCoffre(USAGE, "%s %d : descripteur fermé" % (option, n)) from None
    if stat.S_ISREG(mode):
        raise ErreurCoffre(USAGE, "%s %d est un fichier ordinaire : la clé y serait sur disque — un tube ou une "
                                  "socket est attendu" % (option, n))
    if os.isatty(n):
        raise ErreurCoffre(USAGE, "%s %d est un terminal : la clé s'y afficherait — un tube ou une socket est "
                                  "attendu" % (option, n))
    if not (stat.S_ISFIFO(mode) or stat.S_ISSOCK(mode)):
        raise ErreurCoffre(USAGE, "%s %d n'est ni un tube ni une socket" % (option, n))


def fermer(n: int) -> None:
    try:
        os.close(n)
    except OSError:
        pass


# ── --cles-perso-fd : recevoir le matériau ─────────────────────────────────────────────────────

def recevoir(n: int, borne: float) -> Materiau:
    """SESSION § 2.2, étapes 1 à 3 : contrôle du descripteur, lecture jusqu'à la fin (≤ 8 192
    octets), fermeture de `N` DANS TOUS LES CAS, forme du § 1. Code 2 sur tout défaut."""
    try:
        controler_descripteur(n, "--cles-perso-fd")
        donnees = _lire_jusqu_a_la_fin(n, borne)
    finally:
        fermer(n)
    return analyser(donnees)


def _lire_jusqu_a_la_fin(n: int, borne: float) -> bytes:
    morceaux: List[bytes] = []
    total = 0
    fin = time.monotonic() + borne
    while True:
        reste = fin - time.monotonic()
        if reste <= 0:
            raise ErreurCoffre(USAGE, "--cles-perso-fd : le matériau n'est pas arrivé en %g s (bout d'écriture "
                                      "jamais fermé ?)" % borne)
        try:
            prets, _, _ = select.select([n], [], [], reste)
            if not prets:
                continue
            morceau = os.read(n, TAILLE_MAX + 1 - total)
        except OSError:
            raise ErreurCoffre(USAGE, "--cles-perso-fd : lecture impossible") from None
        if not morceau:
            return b"".join(morceaux)
        morceaux.append(morceau)
        total += len(morceau)
        if total > TAILLE_MAX:
            raise ErreurCoffre(USAGE, "--cles-perso-fd : matériau de plus de %d octets" % TAILLE_MAX)


class _Doublon(ValueError):
    pass


def _sans_doublon(paires: List[Tuple[str, object]]) -> Dict[str, object]:
    d: Dict[str, object] = {}
    for k, v in paires:
        if k in d:  # json.loads garderait la DERNIÈRE en silence : deux lectures possibles d'un matériau
            raise _Doublon()
        d[k] = v
    return d


def analyser(donnees: bytes) -> Materiau:
    """SESSION § 1 : une seule ligne terminée par `\\n`, un objet JSON aux clés FERMÉES. Aucun
    refus ne cite le matériau, ni une clé inattendue (ce pourrait être une valeur)."""
    if not donnees.endswith(b"\n") or donnees.count(b"\n") != 1:
        raise ErreurCoffre(USAGE, "matériau de session : une seule ligne terminée par « \\n » attendue")
    try:
        d = json.loads(donnees[:-1].decode("ascii"), object_pairs_hook=_sans_doublon)
    except ValueError:  # UnicodeDecodeError, JSONDecodeError et _Doublon en sont
        raise ErreurCoffre(USAGE, "matériau de session : JSON illisible") from None
    if not isinstance(d, dict) or set(d) != set(CLES_MATERIAU):
        raise ErreurCoffre(USAGE, "matériau de session : clés attendues exactement %s" % ", ".join(CLES_MATERIAU))
    epingle = d["epingle"]
    if not isinstance(epingle, str) or not _SHA.fullmatch(epingle):
        raise ErreurCoffre(USAGE, "matériau de session : épingle invalide (40 hex attendus)")
    identite, k_site = contexte_mod.valider_clair_perso(d, USAGE, "matériau de session")
    return Materiau(epingle, identite, k_site)


def valider(ctx: Contexte, m: Materiau) -> ClesPerso:
    """SESSION § 2.2, étapes 4 et 5, dans cet ordre. L'épingle comparée est `ctx.epingle`, celle
    par laquelle `cles/perso.age` est lu : une seule source. Une session périmée n'est JAMAIS
    rattrapée par l'enclave (invariant 5) : elle rend 9, l'appelant rouvre."""
    actuelle = ctx.epingle("cles/perso.age")
    if m.epingle != actuelle:
        raise ErreurCoffre(SESSION_PERIMEE, "session périmée : la clé perso a changé depuis l'ouverture "
                                            "(session %s…, épingle %s…) — rouvrir la session"
                                            % (m.epingle[:12], actuelle[:12]))
    destinataires, _ = ctx.destinataires("perso")
    destinataire = ctx.age.destinataire_de(m.identite)
    if destinataire not in destinataires:
        raise ErreurCoffre(INTEGRITE, "session : cette clé n'ouvre pas ce coffre (absente de perso/.age-recipients "
                                      "épinglé)")
    # Revue AVAL R1 : depuis la chaîne d'autorités, `perso/.age-recipients` porte AUSSI les clés age des appareils
    # `lire:perso`. « Destinataire de la liste » ne dit donc plus « clé de coffre perso » : un appareil qui tient sa propre
    # clé et le `k_site` de `cles/site.age` fabriquerait un matériau accepté, et la session vaut preuve de l'utilisateur
    # (attribution.py). La clé de la session est la clé de COFFRE perso : celle qu'aucune fiche du registre épinglé ne porte.
    if ctx.pins().format >= 2 and epingles_mod.CHEMIN_REGISTRE in ctx.pins().blobs:
        registre = R.analyser_registre(ctx.git.lire(ctx.pins().blobs[epingles_mod.CHEMIN_REGISTRE]))
        if destinataire in {a.age for a in registre.appareils.values()}:
            raise ErreurCoffre(INTEGRITE, "session : cette clé est celle d'un appareil du registre, pas la clé de coffre "
                                          "perso (une session prouve le propriétaire, pas un appareil)")
    cles = contexte_mod.cles_perso_de(m.identite, m.k_site)
    # Étape 5 bis : le `k_site` reçu SCELLE-t-il ce coffre ? L'étape 5 prouve que la CLÉ ouvre le coffre ; rien ne liait
    # `k_site` à elle, sinon l'honnêteté de l'app. Le témoin est celui de la porte appareil (`portes.verifier_k_site`) :
    # une seule garde pour les deux chemins qui reçoivent un `k_site` d'ailleurs que de `cles/perso.age`.
    portes.verifier_k_site(ctx, m.identite, cles, "session", "matériau refusé, rien n'est envoyé")
    return cles


def installer(ctx: Contexte, m: Materiau) -> None:
    """Étape 6 : tout `Contexte` du processus lit désormais la clé perso par la session."""
    contexte_mod.installer_session(valider(ctx, m))


# ── session ouvrir : déballer par l'enclave, écrire le matériau ────────────────────────────────

def ouvrir(n: int) -> int:
    """SESSION § 2.1. Le descripteur est contrôlé AVANT tout le reste (synchronisation, invite) ;
    `N` est fermé dans tous les cas."""
    try:
        controler_descripteur(n, "--vers-fd")
        ctx = Contexte()
        ctx.preparer_lecture()
        epingle, identite, k_site = ctx.deballer_perso("ouverture de session")
        m = Materiau(epingle, identite, k_site)
        # Le matériau rendu est exactement celui que `--cles-perso-fd` acceptera : une clé que
        # les destinataires épinglés ne connaissent pas est refusée ICI (8), pas à chaque usage.
        valider(ctx, m)
        # En échec comme en succès, la clé déballée est « oubliée » au sens de Python : plus
        # aucune référence, et le processus finit juste après. Une chaîne Python ne s'efface
        # pas (le tampon verrouillé et effacé, c'est Coffre.app : SESSION § 3).
        _ecrire_tout(n, serialiser(m), ctx.config.borne_session)
    finally:
        fermer(n)
    sys.stdout.write(json.dumps({"ouverte": True, "epingle": epingle[:12]}, separators=(",", ":")) + "\n")
    sys.stdout.flush()
    return 0


def serialiser(m: Materiau) -> bytes:
    d = {"format": 1, "epingle": m.epingle, "cle_coffre_perso": m.identite,
         "k_site": base64.b64encode(m.k_site).decode("ascii")}
    donnees = (json.dumps(d, separators=(",", ":")) + "\n").encode("ascii")
    if len(donnees) > TAILLE_MAX:  # impossible pour une identité X25519 ; dit plutôt que tronqué
        raise ErreurCoffre(INTEGRITE, "matériau de session trop long")
    return donnees


def _ecrire_tout(n: int, donnees: bytes, borne: float) -> None:
    """Tout le matériau sur `n`, ou code 2. Borné : un tube plein que personne ne lit ne bloque
    pas la commande pour toujours."""
    ecrit = 0
    fin = time.monotonic() + borne
    try:
        while ecrit < len(donnees):
            reste = fin - time.monotonic()
            if reste <= 0:
                raise ErreurCoffre(USAGE, "--vers-fd %d : l'appelant ne lit pas (%g s) : la clé déballée est "
                                          "oubliée" % (n, borne))
            _, prets, _ = select.select([], [n], [], reste)
            if prets:
                ecrit += os.write(n, donnees[ecrit:])
    except OSError:  # EPIPE (Python ignore SIGPIPE), EBADF : l'appelant a fermé son bout
        raise ErreurCoffre(USAGE, "--vers-fd %d : écriture impossible (l'appelant a fermé son bout ?) : la clé "
                                  "déballée est oubliée" % n) from None
