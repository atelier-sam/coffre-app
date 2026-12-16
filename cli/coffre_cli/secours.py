"""Secours (docs/secours.md) : rejouer un bundle nocturne, et dériver l'autorité de secours.

Deux commandes, aucune ne touche au réseau, au service ni à l'état réel de l'appareil :

- `coffre secours restaurer <bundle> <dossier> [--epingle-racine <fichier|->] [--essai]` : clone le
  bundle dans un dossier NEUF, le fait passer par `git fsck --full --strict`, montre la tête, la
  compare aux cinq épingles racine fournies (écart ⇒ code 8), et, avec `--essai`, prouve qu'on sait
  RELIRE le coffre restauré : une entrée infra au hasard par la clé fichier infra, une entrée perso
  au hasard par la SEULE clé papier lue sur l'entrée standard. Ne sort jamais une valeur : un nom
  (service/champ pour infra, magasin/id court pour perso) et une empreinte tronquée de la valeur.
- `coffre secours autorite --publique` : la clé publique SSH (`ssh-ed25519 AAAA… coffre-secours`) de
  l'autorité de secours, dérivée de la clé papier lue sur l'entrée standard.

Dérivation de l'autorité (à ne JAMAIS changer sans changer `info`, sinon l'autorité enregistrée
n'est plus la même) :

    ikm   = les 32 octets décodés de la clé papier (Bech32 `AGE-SECRET-KEY-1…`)
    graine = HKDF-SHA256(ikm, sel = 32 octets nuls, info = "coffre/v1/autorite-secours", L = 32)
    clé   = Ed25519 (RFC 8032) de cette graine

Pourquoi dérivée de la clé papier : c'est la seule clé que l'utilisateur garde HORS de tout appareil. Une
autorité qui se refait depuis elle ne dépend d'aucun fichier perdu avec le Mac.

La clé papier et la graine ne sont jamais écrites sur disque, jamais en argument, jamais dans un
message. Effacement « au mieux » : les `bytearray` que ce module possède sont remis à zéro dès
qu'ils ne servent plus ; Python garde des copies que rien n'efface (chaînes, entiers, condensats),
et la clé papier passe par `Age.dechiffrer_memoire` qui en fait une chaîne — ce n'est donc PAS une
garantie, seulement une réduction de la durée de vie.
"""
from __future__ import annotations

import base64
import dataclasses
import hashlib
import hmac
import json
import os
import random
import re
import struct
import sys
import tempfile
from typing import Dict, List, Optional, Tuple

import coffre_identite as ci

from . import avance as avance_mod
from . import ed25519_secours
from . import epingles as epingles_mod
from . import processus
from . import registre as R
from .ageoutil import Age
from .codes import INTEGRITE, USAGE, ErreurCoffre
from .config import Config, charger
from .contexte import _cle_32, avertir, valider_clair_perso, valider_clair_site
from .gitoutil import Git, _court

INFO_AUTORITE = b"coffre/v1/autorite-secours"
COMMENTAIRE_SSH = "coffre-secours"
_PREFIXE_CLE = b"AGE-SECRET-KEY-1"
_FORME_CLE = re.compile(rb"AGE-SECRET-KEY-1[02-9AC-HJ-NP-Z]{58}")
_ALPHABET = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"
_VALEUR = {**{ord(c): i for i, c in enumerate(_ALPHABET)}, **{ord(c.upper()): i for i, c in enumerate(_ALPHABET)}}
_HRP_AGE = "age-secret-key-"
_MAX_ENTREE = 256  # une clé papier fait 74 octets : au-delà, ce n'est pas une clé
_ENTREE_MAGASIN = re.compile(r"(infra|perso)/([0-9a-f]{2})/([0-9a-f]{32})\.age")
_DATE_ISO = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(Z|[+-]\d{2}:\d{2})")
USAGE_TEXTE = ("usage : coffre secours restaurer <bundle> <dossier> [--epingle-racine <fichier|->] "
               "[--essai [--cle-infra <fichier>]] | coffre secours autorite --publique  "
               "(la clé papier se lit sur l'entrée standard, jamais en argument)")


# ── la clé papier : lue sur l'entrée standard, décodée en mémoire ──────────────────────────────

def effacer(octets: bytearray) -> None:
    """Remet à zéro un `bytearray` que nous possédons. AU MIEUX : voir l'en-tête du module."""
    for i in range(len(octets)):
        octets[i] = 0


def lire_cle_papier(fd: int = 0) -> bytearray:
    """La clé papier (`AGE-SECRET-KEY-1…`) lue sur l'entrée standard, dans un `bytearray` rempli
    directement par `readv` (aucun `bytes` intermédiaire). Refuse un terminal : la saisie y serait
    affichée, donc gardée par le défilement. Le tube de docs/secours.md § 1 évite cela.

    Aucun message ne reprend ce qui a été lu."""
    if os.isatty(fd):
        raise ErreurCoffre(USAGE, "la clé papier se lit sur un TUBE, pas au clavier du terminal (elle s'y "
                                  "afficherait) : voir docs/secours.md § 1")
    tampon = bytearray(_MAX_ENTREE + 1)
    vue = memoryview(tampon)
    total = 0
    try:
        while total < len(tampon):
            n = os.readv(fd, [vue[total:]])
            if n == 0:
                break
            total += n
    except OSError:
        vue.release()
        effacer(tampon)
        raise ErreurCoffre(USAGE, "entrée standard illisible") from None
    vue.release()
    if total > _MAX_ENTREE:
        effacer(tampon)
        raise ErreurCoffre(USAGE, "entrée standard : une clé papier tient en moins de %d octets" % _MAX_ENTREE)
    while total and tampon[total - 1] in (10, 13):
        total -= 1
    for i in range(total, len(tampon)):
        tampon[i] = 0
    del tampon[total:]
    return tampon


def _polymod(valeurs: List[int]) -> int:
    generateur = (0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3)
    chk = 1
    for v in valeurs:
        haut = chk >> 25
        chk = (chk & 0x1FFFFFF) << 5 ^ v
        for i in range(5):
            if (haut >> i) & 1:
                chk ^= generateur[i]
    return chk


def decoder_cle_age(cle: bytearray) -> bytearray:
    """Les 32 octets d'une identité age (`AGE-SECRET-KEY-1…`, Bech32 d'origine, BIP-173), somme de
    contrôle vérifiée. Une clé recopiée à la main avec une faute est refusée ICI, avec un message
    qui ne la répète pas."""
    if not _FORME_CLE.fullmatch(cle):
        raise ErreurCoffre(USAGE, "clé papier illisible (AGE-SECRET-KEY-1… attendu)")
    valeurs = [_VALEUR[c] for c in cle[len(_PREFIXE_CLE):]]
    etendu = [ord(x) >> 5 for x in _HRP_AGE] + [0] + [ord(x) & 31 for x in _HRP_AGE]
    if _polymod(etendu + valeurs) != 1:
        raise ErreurCoffre(USAGE, "clé papier : somme de contrôle fausse (une faute de recopie)")
    donnees = valeurs[:-6]
    acc, bits, sortie = 0, 0, bytearray()
    for v in donnees:
        acc = (acc << 5) | v
        bits += 5
        while bits >= 8:
            bits -= 8
            sortie.append((acc >> bits) & 0xFF)
        acc &= (1 << bits) - 1
    if len(sortie) != 32 or acc != 0:
        effacer(sortie)
        raise ErreurCoffre(USAGE, "clé papier : longueur ou bourrage faux")
    return sortie


# ── l'autorité de secours ──────────────────────────────────────────────────────────────────────

def deriver_graine(secret: bytearray) -> bytearray:
    """HKDF-SHA256 (RFC 5869) : la même fonction que la dérivation des clés d'identité
    (`coffre_identite.hkdf_sha256`), sel nul de 32 octets posé EXPLICITEMENT."""
    return bytearray(ci.hkdf_sha256(bytes(secret), INFO_AUTORITE, 32, sel=bytes(32)))


def _chaine_ssh(octets: bytes) -> bytes:
    return struct.pack(">I", len(octets)) + octets


def cle_publique_ssh(publique: bytes, commentaire: str = COMMENTAIRE_SSH) -> str:
    """La ligne `ssh-ed25519 AAAA… commentaire` (RFC 4253 § 6.6 : chaîne « ssh-ed25519 » puis clé)."""
    blob = _chaine_ssh(b"ssh-ed25519") + _chaine_ssh(publique)
    return "ssh-ed25519 %s %s" % (base64.b64encode(blob).decode("ascii"), commentaire)


def autorite_publique(cle_papier: bytearray) -> str:
    secret = decoder_cle_age(cle_papier)
    graine = deriver_graine(secret)
    try:
        return cle_publique_ssh(ed25519_secours.cle_publique(bytes(graine)))
    finally:
        effacer(graine)
        effacer(secret)


# ── restaurer ──────────────────────────────────────────────────────────────────────────────────

def _verifier_dossier_neuf(dossier: str) -> None:
    if os.path.islink(dossier) or (os.path.exists(dossier) and not os.path.isdir(dossier)):
        raise ErreurCoffre(USAGE, "le dossier de restauration existe et n'est pas un dossier")
    if os.path.isdir(dossier) and os.listdir(dossier):
        raise ErreurCoffre(USAGE, "le dossier de restauration n'est pas vide : refus de mêler une "
                                  "restauration à autre chose")
    parent = os.path.dirname(dossier)
    if not os.path.isdir(parent):
        raise ErreurCoffre(USAGE, "le dossier parent du dossier de restauration n'existe pas")


def _charger_epingle_racine(source: str) -> epingles_mod.Pins:
    """Les épingles ENTIÈRES (empreintes de fichiers ET, aux formats 2 et 3, numéro et empreinte de la transition)."""
    if source == "-":
        if os.isatty(0):
            raise ErreurCoffre(USAGE, "--epingle-racine - lit un tube, pas le terminal")
        return epingles_mod.charger_pins("/dev/stdin")
    if not os.path.isfile(source):
        raise ErreurCoffre(USAGE, "--epingle-racine : fichier introuvable")
    return epingles_mod.charger_pins(source)


def _ecart_de_transition(pins: epingles_mod.Pins, git: Git, tete: str) -> Optional[str]:
    """R16 : la transition épinglée (numéro ET SHA-256, FORMAT § 11.5) doit être celle que porte la tête du bundle.

    Les empreintes de fichiers seules ne suffisent pas : un bundle peut présenter les bons fichiers de clés avec une
    HISTOIRE de transitions autre (numéro plus haut ou plus bas, octets de la transition `n` différents) que celle que
    l'appareil a adoptée. Format 1 : pas de chaîne épinglée, rien à comparer."""
    if pins.format < 2:
        return None
    jsons, _ = avance_mod.transitions_du_depot(git, tete)
    haut = max(jsons, default=0)
    if haut != pins.transition:
        return "la tête du bundle porte la transition %d, l'épingle racine la %d" % (haut, pins.transition)
    if pins.transition >= 1:
        try:
            octets = git.lire(jsons[pins.transition])
        except ErreurCoffre:
            return "la transition %d du bundle est illisible" % pins.transition
        if R.sha256_hex(octets) != pins.empreinte:
            return "la transition %d du bundle n'est pas celle de l'épingle racine (SHA-256 différent)" % pins.transition
    return None


def _tete(git: Git) -> str:
    tete = git.resoudre("refs/heads/main")
    if tete is None:
        raise ErreurCoffre(INTEGRITE, "le bundle ne porte pas la branche main")
    return tete


def _description_tete(git: Git, tete: str) -> str:
    n = git.lancer(["rev-list", "--count", tete], borne=60)
    d = git.lancer(["log", "-1", "--format=%cI", tete], borne=60)
    nombre = n.sortie.decode("ascii", "replace").strip() if n.ok else ""
    date = d.sortie.decode("ascii", "replace").strip() if d.ok else ""
    return "%s (%s commits, %s)" % (tete, nombre if nombre.isdigit() else "?",
                                    date if _DATE_ISO.fullmatch(date) else "date illisible")


def _empreinte_valeur(valeur: str) -> str:
    """Huit hexadécimaux du sha256 de la valeur : de quoi comparer à une valeur CONNUE, trop peu
    pour remonter à une valeur inconnue (32 bits). Voir docs/secours.md § 2."""
    return hashlib.sha256(valeur.encode("utf-8")).hexdigest()[:8]


def _entrees(git: Git, tete: str, magasin: str) -> List[Tuple[str, str, str]]:
    """(chemin, id, empreinte du blob) des entrées d'un magasin, triées — les `.age-recipients`
    et tout ce qui n'a pas la forme `<magasin>/<id[0:2]>/<id>.age` sont écartés."""
    trouvees = []
    for chemin, sha in git.arbre(tete, [magasin + "/"]).items():
        m = _ENTREE_MAGASIN.fullmatch(chemin)
        if m and m.group(1) == magasin and m.group(3).startswith(m.group(2)):
            trouvees.append((chemin, m.group(3), sha))
    return sorted(trouvees)


def _verifier_entree(clair: bytes, magasin: str, id_: str, k: bytes) -> Dict:
    k_id, k_sceau = ci.deriver(k)
    try:
        return ci.verifier(clair, magasin, id_, k_id, k_sceau)
    except ci.ErreurIntegrite:
        raise ErreurCoffre(INTEGRITE, "entrée %s/%s : forme, identifiant ou sceau faux" % (magasin, id_[:8])) from None


def _fichier_de_cles(git: Git, tete: str, chemin: str) -> bytes:
    sha = git.blob(tete, chemin)
    if sha is None:
        raise ErreurCoffre(INTEGRITE, "%s absent de la tête du bundle" % chemin)
    return git.lire(sha)


def _essai_infra(cfg: Config, git: Git, tete: str, cle_infra: str) -> str:
    """Déchiffre `cles/secret.age` puis UNE entrée infra tirée au hasard, par la clé fichier infra,
    et vérifie son sceau. Rend la ligne à afficher."""
    age = Age(cfg)
    clair = age.dechiffrer_fichier(_fichier_de_cles(git, tete, "cles/secret.age"), cle_infra)
    k_secret = _cle_32(clair, "k_secret", "cles/secret.age")
    entrees = _entrees(git, tete, "infra")
    if not entrees:
        return "essai infra : cles/secret.age déchiffré par la clé fichier (aucune entrée infra à essayer)"
    _, id_, sha = random.SystemRandom().choice(entrees)
    e = _verifier_entree(age.dechiffrer_fichier(git.lire(sha), cle_infra), "infra", id_, k_secret)
    return "essai infra : déchiffrement OK (%s/%s), empreinte %s" % (
        e["service"], e["champ"], _empreinte_valeur(e["valeur"]))


def _essai_perso(cfg: Config, git: Git, tete: str, cle_papier: bytearray) -> str:
    """Déchiffre `cles/perso.age` par la SEULE clé papier, puis UNE entrée perso au hasard par la
    clé de coffre perso qu'il contient. Le nom affiché est `perso/<huit premiers de l'id>` : ni
    site ni identifiant, qui sont des données personnelles."""
    age = Age(cfg)
    blob = _fichier_de_cles(git, tete, "cles/perso.age")
    try:
        clair = age.dechiffrer_memoire(blob, cle_papier.decode("ascii"))
    except ErreurCoffre:
        raise ErreurCoffre(INTEGRITE, "la clé papier n'ouvre pas cles/perso.age (mauvaise clé, "
                                      "ou bundle d'un autre coffre)") from None
    try:
        d = json.loads(clair.decode("utf-8"))
    except ValueError:
        raise ErreurCoffre(INTEGRITE, "cles/perso.age : clair illisible") from None
    identite, k_site = valider_clair_perso(d, INTEGRITE, "cles/perso.age")
    ligne_site = _essai_site(age, git, tete, identite, k_site)
    entrees = _entrees(git, tete, "perso")
    if not entrees:
        return "essai perso : cles/perso.age déchiffré par la clé papier (aucune entrée perso à essayer)\n" + ligne_site
    _, id_, sha = random.SystemRandom().choice(entrees)
    e = _verifier_entree(age.dechiffrer_memoire(git.lire(sha), identite), "perso", id_, k_site)
    return ("essai perso : déchiffrement OK (perso/%s), empreinte %s\n" % (id_[:8], _empreinte_valeur(e["valeur"]))
            + ligne_site)


def _essai_site(age: Age, git: Git, tete: str, identite: str, k_site: bytes) -> str:
    """Épreuve T12 de `cles/site.age` (FORMAT § 12, PLAN P7b) : le fichier de la tête s'ouvre par la clé de coffre perso
    (que la clé papier vient de rendre : elle est destinataire de la liste perso, donc de `site.age`) et porte le MÊME
    `k_site` que `cles/perso.age`. Un `site.age` d'un autre `k_site` ferait lire le perso par une porte appareil sous des
    ids et des sceaux faux, sans que le Mac, qui passe par `perso.age`, ne s'en aperçoive : c'est CE jour d'essai qui
    le voit, avant qu'on en ait besoin. Sans `site.age` (coffre d'avant la fondation du format 3), rien à comparer."""
    sha = git.blob(tete, epingles_mod.CHEMIN_SITE)
    if sha is None:
        return "essai site : pas de cles/site.age à la tête (coffre sans chaîne de format 3), rien à comparer"
    try:
        clair = age.dechiffrer_memoire(git.lire(sha), identite)
    except ErreurCoffre:
        raise ErreurCoffre(INTEGRITE, "cles/site.age ne s'ouvre pas par la clé de coffre perso que la clé papier a rendue : "
                                      "la liste perso et site.age ne se correspondent pas") from None
    try:
        d = json.loads(clair.decode("utf-8"))
    except ValueError:
        raise ErreurCoffre(INTEGRITE, "cles/site.age : clair illisible") from None
    k_du_fichier = valider_clair_site(d, INTEGRITE, "cles/site.age")
    if not hmac.compare_digest(k_du_fichier, k_site):
        raise ErreurCoffre(INTEGRITE, "cles/site.age porte un autre k_site que cles/perso.age : un appareil sans enclave "
                                      "lirait le perso sous des ids et des sceaux faux — dossier NON FIABLE")
    return "essai site : cles/site.age ouvert par la clé de coffre perso, même k_site que cles/perso.age"


def restaurer(cfg: Config, bundle: str, dossier: str, source_epingle: Optional[str], essai: bool,
              cle_infra: Optional[str]) -> int:
    bundle, dossier = os.path.abspath(bundle), os.path.abspath(dossier)
    if not os.path.isfile(bundle):
        raise ErreurCoffre(USAGE, "bundle introuvable")
    _verifier_dossier_neuf(dossier)
    if essai and source_epingle == "-":
        raise ErreurCoffre(USAGE, "--essai lit la clé papier sur l'entrée standard : --epingle-racine doit "
                                  "alors être un fichier")
    if essai:
        cle_infra = cle_infra or cfg.cle_infra
        if not os.path.isfile(cle_infra):
            raise ErreurCoffre(USAGE, "--essai : clé fichier infra introuvable (--cle-infra <fichier>)")
    epingles = _charger_epingle_racine(source_epingle) if source_epingle else None
    cle_papier: Optional[bytearray] = None
    try:
        if essai:
            cle_papier = lire_cle_papier()
            effacer(decoder_cle_age(cle_papier))  # forme et somme de contrôle AVANT tout travail
        with tempfile.TemporaryDirectory(prefix="coffre-secours-") as vide:
            # Un HOME vide : ni la configuration de git ni celle d'age de l'utilisateur n'entrent dans l'essai.
            cfg_vide = dataclasses.replace(cfg, etat=vide)
            return _restaurer(cfg_vide, bundle, dossier, epingles, essai, cle_infra, cle_papier)
    finally:
        if cle_papier is not None:
            effacer(cle_papier)


def essai_sur_bundle(cfg: Config, bundle: str, epingles: epingles_mod.Pins, cle_infra: str, cle_papier: bytearray,
                     parent: str) -> List[str]:
    """L'épreuve de `restaurer --essai` pour la mise en service (`mise_en_service.geste_cle_papier`) : le MÊME code, la clé
    papier déjà lue (par descripteur, jamais l'entrée standard), un dossier de restauration jetable sous `parent` (supprimé
    à la sortie, réussite ou refus), les lignes RENDUES au lieu d'être écrites. Un refus lève l'erreur de `_restaurer`."""
    lignes: List[str] = []
    with tempfile.TemporaryDirectory(prefix="coffre-essai-", dir=parent) as travail:
        vide = os.path.join(travail, "home")
        os.mkdir(vide, 0o700)
        _restaurer(dataclasses.replace(cfg, etat=vide), os.path.abspath(bundle), os.path.join(travail, "restaure"),
                   epingles, True, cle_infra, cle_papier, ecrire=lignes.append)
    return [l for morceau in lignes for l in morceau.splitlines() if l]


def _restaurer(cfg: Config, bundle: str, dossier: str, epingles: Optional[epingles_mod.Pins], essai: bool,
               cle_infra: Optional[str], cle_papier: Optional[bytearray], ecrire=None) -> int:
    w = ecrire or sys.stdout.write
    git = Git(cfg, depot=dossier)
    r = processus.lancer([cfg.git, "-c", "core.hooksPath=/dev/null", "-c", "gc.auto=0",
                          "-c", "transfer.fsckObjects=true", "clone", "--mirror", "--quiet", "--", bundle, dossier],
                         borne=600, env=git.env())
    if not r.ok:
        raise ErreurCoffre(INTEGRITE, "bundle illisible ou altéré (git clone) : %s" % _court(r.erreur))
    r = git.lancer(["fsck", "--full", "--strict"], borne=600)
    if not r.ok:
        raise ErreurCoffre(INTEGRITE, "git fsck --full --strict en échec : %s — dossier NON FIABLE" % _court(r.erreur))
    tete = _tete(git)
    w("clone   : %s\nfsck    : OK (--full --strict)\ntête    : %s\n" % (dossier, _description_tete(git, tete)))
    if epingles is None:
        avertir("AUCUNE épingle racine fournie : la tête du bundle n'est pas authentifiée (docs/secours.md § 2)")
        w("épingles : NON CONTRÔLÉES\n")
    else:
        ecarts = epingles_mod.ecarts(epingles.blobs, dict(git.arbre(tete, list(epingles_mod.CHEMINS_V3))))
        if ecarts:
            raise ErreurCoffre(INTEGRITE, "la tête du bundle diffère des épingles racine pour : %s — dossier NON "
                                          "FIABLE, ne pas l'utiliser" % ", ".join(ecarts))
        ecart = _ecart_de_transition(epingles, git, tete)
        if ecart:
            raise ErreurCoffre(INTEGRITE, "%s — dossier NON FIABLE, ne pas l'utiliser" % ecart)
        n = len(epingles.blobs)
        w("épingles : OK (%d/%d fichiers de clés conformes%s)\n"
          % (n, n, ", transition %d conforme" % epingles.transition if epingles.format >= 2 else ""))
    if essai:
        assert cle_infra is not None and cle_papier is not None
        w(_essai_infra(cfg, git, tete, cle_infra) + "\n")
        w(_essai_perso(cfg, git, tete, cle_papier) + "\n")
    return 0


def main(argv: List[str]) -> int:
    from .principal import _options
    if not argv or argv[0] not in ("restaurer", "autorite"):
        raise ErreurCoffre(USAGE, USAGE_TEXTE)
    if argv[0] == "autorite":
        opts, _ = _options(argv[1:], (), ("--publique",))
        if "--publique" not in opts:
            raise ErreurCoffre(USAGE, USAGE_TEXTE)
        cle = lire_cle_papier()
        try:
            ligne = autorite_publique(cle)
        finally:
            effacer(cle)
        sys.stdout.write(ligne + "\n")
        return 0
    opts, pos = _options(argv[1:], ("--epingle-racine", "--cle-infra"), ("--essai",), positionnels_max=2)
    if len(pos) != 2:
        raise ErreurCoffre(USAGE, USAGE_TEXTE)
    if "--cle-infra" in opts and "--essai" not in opts:
        raise ErreurCoffre(USAGE, "--cle-infra n'a de sens qu'avec --essai")
    return restaurer(charger(), pos[0], pos[1], opts.get("--epingle-racine"), "--essai" in opts,
                     opts.get("--cle-infra"))
