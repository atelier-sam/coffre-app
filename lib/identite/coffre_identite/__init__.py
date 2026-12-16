"""coffre_identite : identité canonique, identifiant, sceau et clair d'une entrée (FORMAT.md v1).

Contrat : docs/FORMAT.md. Toute autre implémentation (Swift, JS) DOIT reproduire
lib/identite/vecteurs.json à l'octet : un écart d'un seul caractère dans le canon donne deux
identifiants pour le même compte, c'est-à-dire exactement le doublon que le coffre interdit.

Python ≥ 3.9, bibliothèque standard + idna 3.11 vendorisé (table UTS 46). L'interpréteur qui
calcule les identifiants sur le Mac est ÉPINGLÉ (/usr/bin/python3) ; la table figée des points de
code attribués en Unicode 13.0 rend le résultat indépendant de sa version d'Unicode.
"""
from __future__ import annotations

import base64
import binascii
import bisect
import hashlib
import hmac
import ipaddress
import re
import unicodedata
from typing import Dict, List, Optional, Tuple

from ._unicode13 import PLAGES as _PLAGES_U13
from ._vendor import idna as _idna

FORMAT = 1
PREFIXE = "coffre/v1"
TYPES = ("site", "secret", "note")
MAGASINS = ("perso", "infra", "serveur")
LONGUEUR_SCEAU = len("sceau: ") + 64 + 1  # 72 octets
PALIER = 256


class ErreurIdentite(ValueError):
    """Entrée refusée par le canon : erreur d'USAGE (code 2), jamais une alarme."""


class ErreurIntegrite(Exception):
    """Clair incohérent (sceau, id, magasin, format) : code 8, rien sur la sortie standard."""


# ── 4.2 — normalisation de texte ──────────────────────────────────────────────────────────────

_ESPACES = frozenset(
    [chr(c) for c in range(0x09, 0x0E)]
    + [" ", "\u0085", " ", " "]
    + [chr(c) for c in range(0x2000, 0x200B)]
    + [" ", " ", " ", " ", "　", "﻿"]
)
_DEBUTS_U13 = [a for a, _ in _PLAGES_U13]


def _attribue_u13(cp: int) -> bool:
    i = bisect.bisect_right(_DEBUTS_U13, cp) - 1
    return i >= 0 and _PLAGES_U13[i][0] <= cp <= _PLAGES_U13[i][1]


def _controle_u13(s: str) -> None:
    for ch in s:
        if not _attribue_u13(ord(ch)):
            raise ErreurIdentite("point de code non attribué en Unicode 13.0 : U+%04X" % ord(ch))


def norm(s: str) -> str:
    """Espaces de l'ensemble fermé retirés aux bords, minuscule complète puis NFC (FORMAT § 4.2)."""
    if not isinstance(s, str):
        raise ErreurIdentite("texte attendu")
    debut, fin = 0, len(s)
    while debut < fin and s[debut] in _ESPACES:
        debut += 1
    while fin > debut and s[fin - 1] in _ESPACES:
        fin -= 1
    s = s[debut:fin]
    _controle_u13(s)
    return unicodedata.normalize("NFC", s.lower())


# ── 4.3 — canon par type ──────────────────────────────────────────────────────────────────────

_NOM_SECRET = re.compile(r"[a-z0-9_.-]+")


def canon_secret(service: str, champ: str) -> str:
    s, c = norm(service), norm(champ)
    for partie, quoi in ((s, "service"), (c, "champ")):
        if not _NOM_SECRET.fullmatch(partie):
            raise ErreurIdentite("%s hors du jeu [a-z0-9_.-] : %r" % (quoi, partie))
    return s + "|" + c


_PORTS_DEFAUT = {"http": "80", "https": "443"}
_APPLIS = {"android": "android", "androidapp": "android", "iosapp": "ios"}
_SCHEMA = re.compile(r"[a-z][a-z0-9+.-]*")


def _hote(brut: str) -> str:
    """Hôte d'autorité → forme canonique (FORMAT § 4.3). Déterministe, sans contrôle IDNA 2008."""
    if brut.startswith("["):
        if not brut.endswith("]"):
            raise ErreurIdentite("IPv6 mal fermée")
        try:
            return "[" + ipaddress.IPv6Address(brut[1:-1]).compressed + "]"
        except ValueError as e:
            raise ErreurIdentite("IPv6 invalide") from e
    if not brut:
        raise ErreurIdentite("hôte vide")
    _controle_u13(brut)
    try:
        mappe = _idna.uts46_remap(brut, std3_rules=False, transitional=False)
    except _idna.IDNAError as e:
        raise ErreurIdentite("hôte refusé par UTS 46 : %s" % e) from e
    if mappe.endswith("."):
        mappe = mappe[:-1]
    etiquettes = mappe.split(".")
    if any(not e for e in etiquettes):
        raise ErreurIdentite("étiquette d'hôte vide")
    ascii_ = []
    for e in etiquettes:
        if all(ord(ch) < 0x80 for ch in e):
            ascii_.append(e.lower())
        else:
            ascii_.append("xn--" + e.encode("punycode").decode("ascii"))
    if ascii_[0] == "www" and len(ascii_) >= 3:
        ascii_ = ascii_[1:]
    return ".".join(ascii_)


def hote_canonique(url: str) -> str:
    """URL → `hote` canonique. Lève ErreurIdentite si l'URL ne désigne pas un hôte."""
    if not isinstance(url, str):
        raise ErreurIdentite("URL attendue")
    u = url.strip("".join(_ESPACES))
    if not u:
        raise ErreurIdentite("URL vide")
    if "://" in u:
        schema, reste = u.split("://", 1)
        schema = schema.lower()
        if not _SCHEMA.fullmatch(schema):
            raise ErreurIdentite("schéma invalide")
    else:
        schema, reste = "https", u  # sans schéma (URI Bitwarden) : https, comme Bitwarden
    autorite = re.split(r"[/?#\\]", reste, maxsplit=1)[0]
    if "@" in autorite:
        autorite = autorite.rsplit("@", 1)[1]  # userinfo ignoré
    if schema in _APPLIS:
        if not autorite:
            raise ErreurIdentite("paquet d'appli vide")
        return "%s:%s" % (_APPLIS[schema], autorite.lower())
    port = ""
    if autorite.startswith("["):
        fin = autorite.find("]")
        if fin < 0:
            raise ErreurIdentite("IPv6 mal fermée")
        hote_brut, apres = autorite[: fin + 1], autorite[fin + 1 :]
        if apres:
            if not apres.startswith(":"):
                raise ErreurIdentite("autorité invalide")
            port = apres[1:]
    elif ":" in autorite:
        hote_brut, port = autorite.rsplit(":", 1)
    else:
        hote_brut = autorite
    if port and not port.isdigit():
        raise ErreurIdentite("port invalide")
    if port:
        port = str(int(port))
        if not 0 <= int(port) <= 65535:
            raise ErreurIdentite("port hors bornes")
    hote = _hote(hote_brut)
    if port and _PORTS_DEFAUT.get(schema) == port:
        port = ""
    base = hote + (":" + port if port else "")
    return base if schema in _PORTS_DEFAUT else "%s:%s" % (schema, base)


def canon_site(url: str, login: str) -> Tuple[str, str, str]:
    """→ (hote, login canonique, canon « hote|login »)."""
    hote = hote_canonique(url)
    l = norm(login if login is not None else "")
    return hote, l, hote + "|" + l


def canon_note(nom: str) -> str:
    n = norm(nom)
    if not n:
        raise ErreurIdentite("nom de note vide")
    return n


# ── 4.1 — dérivations et identifiant ──────────────────────────────────────────────────────────

_SEL_NUL = b"\x00" * 32


def hkdf_sha256(ikm: bytes, info: bytes, longueur: int = 32, sel: bytes = _SEL_NUL) -> bytes:
    """RFC 5869 (extraction puis expansion)."""
    prk = hmac.new(sel, ikm, hashlib.sha256).digest()
    t, okm, i = b"", b"", 1
    while len(okm) < longueur:
        t = hmac.new(prk, t + info + bytes([i]), hashlib.sha256).digest()
        okm += t
        i += 1
    return okm[:longueur]


def deriver(k: bytes) -> Tuple[bytes, bytes]:
    """k_site ou k_secret (32 octets) → (k_id, k_sceau). Ces clés ne quittent JAMAIS l'appareil."""
    if not isinstance(k, (bytes, bytearray)) or len(k) != 32:
        raise ValueError("clé de 32 octets attendue")
    return hkdf_sha256(bytes(k), b"coffre/v1/id"), hkdf_sha256(bytes(k), b"coffre/v1/sceau")


def identifiant(k_id: bytes, type_: str, canon: str) -> str:
    if type_ not in TYPES:
        raise ErreurIdentite("type inconnu : %r" % type_)
    message = (PREFIXE + "|" + type_ + "|" + canon).encode("utf-8")
    return hmac.new(k_id, message, hashlib.sha256).hexdigest()[:32]


def chemin(magasin: str, id_: str) -> str:
    if magasin not in MAGASINS or not re.fullmatch(r"[0-9a-f]{32}", id_ or ""):
        raise ErreurIdentite("magasin ou identifiant invalide")
    return "%s/%s/%s.age" % (magasin, id_[:2], id_)


# ── 5 — clair d'une entrée ────────────────────────────────────────────────────────────────────

_ORDRE = ("format", "type", "magasin", "id", "service", "champ", "site", "login", "nom",
          "valeur64", "url", "login-original64", "nom-original64", "modifie",
          "modifie-provenance", "ecrit", "auteur", "precedent", "precedent_id",
          "note64", "motif64", "lieu64")
# Textes libres, encodés en base64 dans le clair. `lieu` (27/11) : d'où un agent a écrit (dossier,
# session), JSON sur une ligne — pour que Coffre.app retrouve la session et que l'utilisateur lui écrive.
# Un lecteur d'avant ce champ l'accepte (analyser garde toute clé, le sceau la couvre).
TEXTES_LIBRES = ("note", "motif", "login-original", "nom-original", "lieu")
_EMPREINTE = re.compile(r"[0-9a-f]{40}")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z")


def _b64(s: str) -> str:
    return base64.b64encode(s.encode("utf-8")).decode("ascii")


def _une_ligne(cle: str, v: str) -> str:
    if "\n" in v or "\r" in v:
        raise ErreurIdentite("valeur sur plusieurs lignes interdite pour %r" % cle)
    return "%s: %s" % (cle, v)


def serialiser(entree: Dict, k_sceau: bytes) -> bytes:
    """Construit le clair (ordre fixe, bourrage, sceau). `entree` porte `valeur` (str) et les champs
    du tableau de FORMAT § 5, `url` étant une liste ; les textes libres (`note`, `motif`, originaux)
    sont passés EN CLAIR et encodés ici en base64."""
    valeur = entree.get("valeur", "")
    if not isinstance(valeur, str):
        raise ErreurIdentite("valeur texte attendue")
    ligne0 = valeur if ("\n" not in valeur and "\r" not in valeur) else ""
    champs = dict(entree)
    champs["format"] = str(FORMAT)
    champs["valeur64"] = _b64(valeur)
    for libre in TEXTES_LIBRES:
        if champs.get(libre):
            champs[libre + "64"] = _b64(champs[libre])
    lignes = [ligne0]
    for cle in _ORDRE:
        if cle == "url":
            for u in champs.get("url") or []:
                lignes.append(_une_ligne("url", u))
            continue
        v = champs.get(cle)
        if (v is None or v == "") and cle != "valeur64":  # valeur vide : « valeur64: » quand même
            continue
        lignes.append(_une_ligne(cle, str(v)))
    corps = ("\n".join(lignes) + "\n").encode("utf-8")
    manque = (-(len(corps) + len("bourrage: ") + 1 + LONGUEUR_SCEAU)) % PALIER
    corps += ("bourrage: " + "0" * manque + "\n").encode("ascii")
    sceau = hmac.new(k_sceau, b"coffre/v1/sceau\n" + corps, hashlib.sha256).hexdigest()
    clair = corps + ("sceau: " + sceau + "\n").encode("ascii")
    assert len(clair) % PALIER == 0
    return clair


def analyser(clair: bytes) -> Dict:
    """Découpe un clair (sans vérifier le sceau). Lève ErreurIntegrite si la forme est fausse."""
    try:
        texte = clair.decode("utf-8")
    except UnicodeDecodeError as e:
        raise ErreurIntegrite("clair non UTF-8") from e
    if not texte.endswith("\n"):
        raise ErreurIntegrite("clair sans fin de ligne finale")
    lignes = texte[:-1].split("\n")
    if len(lignes) < 3 or not lignes[-1].startswith("sceau: "):
        raise ErreurIntegrite("la dernière ligne doit être le sceau")
    champs: Dict = {"ligne0": lignes[0], "url": []}
    for l in lignes[1:]:
        cle, sep, v = l.partition(": ")
        if not sep:
            raise ErreurIntegrite("ligne sans « clé: »")
        if cle == "url":
            champs["url"].append(v)
        elif cle in champs:
            raise ErreurIntegrite("clé en double : %r" % cle)
        else:
            champs[cle] = v
    return champs


def verifier(clair: bytes, magasin: str, id_: str, k_id: bytes, k_sceau: bytes) -> Dict:
    """FORMAT § 6, étapes 2 à 4 (la chaîne `precedent`, étape 5, se vérifie avec git : c'est à
    l'appelant). Rend les champs, `valeur` décodée comprise ; lève ErreurIntegrite sinon."""
    e = analyser(clair)
    fin = clair.rfind(b"\nsceau: ") + 1
    attendu = hmac.new(k_sceau, b"coffre/v1/sceau\n" + clair[:fin], hashlib.sha256).hexdigest()
    if not hmac.compare_digest(attendu, e["sceau"]):
        raise ErreurIntegrite("sceau invalide")
    if e.get("format") != str(FORMAT):
        raise ErreurIntegrite("format inconnu")
    if e.get("magasin") != magasin or e.get("id") != id_:
        raise ErreurIntegrite("magasin ou identifiant incohérent avec le chemin")
    type_ = e.get("type")
    try:
        if type_ == "secret":
            canon = canon_secret(e["service"], e["champ"])
            if canon != e["service"] + "|" + e["champ"]:
                raise ErreurIntegrite("service/champ non canoniques")
        elif type_ == "site":
            login = e.get("login", "")  # login vide : ligne absente
            if norm(login) != login:
                raise ErreurIntegrite("login non canonique")
            site = e["site"]
            if not site or site != site.lower() or any(ch in _ESPACES for ch in site):
                raise ErreurIntegrite("hôte non canonique")
            canon = site + "|" + login
        elif type_ == "note":
            canon = canon_note(e["nom"])
            if canon != e["nom"]:
                raise ErreurIntegrite("nom non canonique")
        else:
            raise ErreurIntegrite("type inconnu")
    except KeyError as manque:
        raise ErreurIntegrite("champ manquant : %s" % manque) from None
    except ErreurIdentite as err:
        raise ErreurIntegrite("canon refusé : %s" % err) from None
    if identifiant(k_id, type_, canon) != id_:
        raise ErreurIntegrite("identifiant ≠ HMAC du canon")
    prec = e.get("precedent", "")
    if prec != "absent" and not _EMPREINTE.fullmatch(prec):
        raise ErreurIntegrite("precedent invalide")
    for cle in ("ecrit", "modifie"):
        if cle in e and not _DATE.fullmatch(e[cle]):
            raise ErreurIntegrite("date invalide : %s" % cle)
    try:
        valeur = base64.b64decode(e["valeur64"], validate=True).decode("utf-8")
    except (KeyError, binascii.Error, UnicodeDecodeError) as err:
        raise ErreurIntegrite("valeur64 illisible") from err
    if e["ligne0"] != (valeur if ("\n" not in valeur and "\r" not in valeur) else ""):
        raise ErreurIntegrite("ligne 0 ≠ valeur64")
    e["valeur"] = valeur
    for libre in TEXTES_LIBRES:
        if libre + "64" in e:
            try:
                e[libre] = base64.b64decode(e[libre + "64"], validate=True).decode("utf-8")
            except (binascii.Error, UnicodeDecodeError) as err:
                raise ErreurIntegrite("%s64 illisible" % libre) from err
    return e


def sortie_lecture(valeur: str) -> bytes:
    """Règle de sortie de `coffre <svc> <champ>` (API.md § 4) : fins de ligne finales retirées,
    puis exactement un « \\n »."""
    return (valeur.rstrip("\r\n") + "\n").encode("utf-8")


__all__ = [
    "FORMAT", "PREFIXE", "TYPES", "MAGASINS", "ErreurIdentite", "ErreurIntegrite", "norm",
    "canon_secret", "hote_canonique", "canon_site", "canon_note", "hkdf_sha256", "deriver",
    "identifiant", "chemin", "serialiser", "analyser", "verifier", "sortie_lecture",
]
