"""Lecteur des mots de passe ENREGISTRÉS dans Chrome (macOS), refait d'après `coffre-chrome-read`.

Ce qui change, et pourquoi :
- la clé AES n'est JAMAIS en argument de commande : l'ancien lecteur la passait à `openssl enc
  -K <hex>` (S5 de l'audit, visible dans `ps`). Ici le déchiffrement AES-128-CBC se fait EN
  MÉMOIRE par CommonCrypto (`CCCrypt`, bibliothèque système d'Apple, appelée par ctypes) : ni
  implémentation maison, ni dépendance à installer ;
- les DATES sont lues (R13) : `date_created`, `date_password_modified`, `date_last_used`,
  `times_used` — ce sont elles qui arbitrent la fusion ;
- un texte indéchiffrable n'est JAMAIS « réparé » (l'ancien remplaçait les octets invalides) :
  il est signalé comme illisible.

Méthode standard macOS : clé « Chrome Safe Storage » du trousseau (lue par `security`, sur sa
sortie standard), PBKDF2-HMAC-SHA1(clé, "saltysalt", 1003, 16), base copiée (Chrome la
verrouille), `password_value` = "v10" + AES-128-CBC (IV = 16 espaces, PKCS7).

⚠️ DEUX BASES PAR PROFIL (2026-10-08). `Login Data` est le stockage LOCAL à l'appareil ;
`Login Data For Account` est celui du COMPTE Google, où Chrome range désormais les nouveaux mots
de passe d'un profil connecté. Même schéma, même chiffrement. Mesuré : Default 126 en local et
1 866 au compte ; le profil pro 0 en local et 1 780 au compte ; depuis le 28/09, aucun mot de
passe créé en local. Ce lecteur ne lisait que `Login Data` : l'audit de Coffre.app comparait le
coffre à une base devenue marginale, et ProTiming (créé le 17/09, seulement au compte) n'y
apparaissait pas. Les deux bases sont lues ; une même entrée (adresse, identifiant) présente dans
les deux est rendue UNE fois, celle du compte prime.
"""
from __future__ import annotations

import ctypes
import hashlib
import os
import shutil
import sqlite3
import subprocess
import tempfile
from datetime import datetime, timedelta, timezone
from typing import Callable, Dict, List, Optional

from .etat import assurer_dossier

_CC = None
K_DECHIFFRER, K_CHIFFRER, K_AES, K_PKCS7 = 1, 0, 0, 1
IV_CHROME = b" " * 16
EPOQUE_WEBKIT = datetime(1601, 1, 1, tzinfo=timezone.utc)


class ErreurChrome(Exception):
    pass


def _commoncrypto():
    global _CC
    if _CC is None:
        cc = ctypes.CDLL("/usr/lib/system/libcommonCrypto.dylib")
        cc.CCCrypt.argtypes = [ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_size_t,
                               ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t,
                               ctypes.POINTER(ctypes.c_size_t)]
        cc.CCCrypt.restype = ctypes.c_int32
        _CC = cc
    return _CC


def aes_cbc(operation: int, cle: bytes, iv: bytes, donnees: bytes) -> bytes:
    """AES-128-CBC PKCS7 par CommonCrypto ; lève ErreurChrome si CCCrypt refuse."""
    cc = _commoncrypto()
    sortie = ctypes.create_string_buffer(len(donnees) + 16)
    deplace = ctypes.c_size_t(0)
    statut = cc.CCCrypt(operation, K_AES, K_PKCS7, cle, len(cle), iv, donnees, len(donnees), sortie,
                        len(sortie), ctypes.byref(deplace))
    if statut != 0:
        raise ErreurChrome("CCCrypt : statut %d" % statut)
    return sortie.raw[:deplace.value]


def cle_aes(safe_storage: bytes) -> bytes:
    return hashlib.pbkdf2_hmac("sha1", safe_storage, b"saltysalt", 1003, 16)


def safe_storage_trousseau() -> bytes:
    """Le mot de passe « Chrome Safe Storage », sur la SORTIE de `security` (jamais en argv)."""
    r = subprocess.run(["/usr/bin/security", "find-generic-password", "-ws", "Chrome Safe Storage"],
                       capture_output=True, timeout=120)
    if r.returncode != 0:
        raise ErreurChrome("clé « Chrome Safe Storage » inaccessible (trousseau refusé ?)")
    return r.stdout.strip()


def dechiffrer_valeur(blob: bytes, cle: bytes) -> Optional[str]:
    """Rend le mot de passe, "" pour un champ vide, None si illisible (JAMAIS « réparé »)."""
    if not blob:
        return ""
    if blob[:3] != b"v10":
        return None
    try:
        clair = aes_cbc(K_DECHIFFRER, cle, IV_CHROME, blob[3:])
    except ErreurChrome:
        return None
    for candidat in (clair, clair[32:] if len(clair) > 32 else None):  # préfixe d'empreinte de 32 o
        if candidat is None:
            continue
        try:
            return candidat.decode("utf-8")
        except UnicodeDecodeError:
            continue
    return None


def date_webkit(microsecondes) -> Optional[str]:
    try:
        n = int(microsecondes or 0)
    except (TypeError, ValueError):
        return None
    if n <= 0:
        return None
    try:
        return (EPOQUE_WEBKIT + timedelta(microseconds=n)).strftime("%Y-%m-%dT%H:%M:%SZ")
    except OverflowError:
        return None


COLONNES = ("id", "origin_url", "signon_realm", "username_value", "password_value", "blacklisted_by_user",
            "date_created", "date_password_modified", "date_last_used", "times_used")


#: Les bases d'un profil, dans l'ORDRE DE PRIORITÉ : le compte d'abord (là où Chrome range ce qui
#: est neuf), le local ensuite. Le nom court est rendu dans `source` de chaque rangée.
BASES = (("Login Data For Account", "compte"), ("Login Data", "local"))


def lire_profil(dossier_profil: str, safe_storage: Callable[[], bytes] = safe_storage_trousseau,
                temporaire: Optional[str] = None) -> List[Dict]:
    """Rangées de `logins` d'un profil, ses DEUX bases réunies : url, identifiant, mot de passe
    (None si illisible), dates (ISO UTC ou None), compte d'usages, et `source` (« compte » ou
    « local »). Une entrée (adresse, identifiant) présente dans les deux bases n'est rendue qu'une
    fois : celle du compte. Une base présente mais illisible fait échouer la lecture entière — un
    audit à moitié lu se lirait comme un audit complet."""
    presentes = [(nom, src) for nom, src in BASES if os.path.exists(os.path.join(dossier_profil, nom))]
    if not presentes:
        raise ErreurChrome("aucune base de mots de passe (Login Data, Login Data For Account) : %s"
                           % os.path.basename(dossier_profil))
    cle = cle_aes(safe_storage())
    sortie: List[Dict] = []
    vues = set()
    for nom, source in presentes:
        for r in _lire_base(os.path.join(dossier_profil, nom), source, cle, temporaire):
            k = (r["url"], r["username"])
            if k in vues:
                continue
            vues.add(k)
            sortie.append(r)
    return sortie


def _lire_base(base: str, source: str, cle: bytes, temporaire: Optional[str]) -> List[Dict]:
    """Une base copiée dans un dossier 0700 (les mots de passe y sont CHIFFRÉS), lue, retirée."""
    dossier = tempfile.mkdtemp(prefix="coffre-chrome-", dir=temporaire)
    try:
        assurer_dossier(dossier)
        copie = os.path.join(dossier, "login.db")
        shutil.copy2(base, copie)
        con = sqlite3.connect("file:%s?mode=ro" % copie, uri=True)
        try:
            presentes = {r[1] for r in con.execute("PRAGMA table_info(logins)")}
            colonnes = [c for c in COLONNES if c in presentes]
            con.text_factory = bytes
            rangees = con.execute("SELECT %s FROM logins" % ", ".join(colonnes)).fetchall()
        finally:
            con.close()
    except sqlite3.Error as e:
        raise ErreurChrome("lecture SQLite (%s) : %s" % (os.path.basename(base), type(e).__name__)) from None
    finally:
        shutil.rmtree(dossier, ignore_errors=True)
    sortie = []
    for r in rangees:
        d = dict(zip(colonnes, r))

        def texte(cle_):
            v = d.get(cle_)
            return v.decode("utf-8", "replace") if isinstance(v, bytes) else ("" if v is None else str(v))

        sortie.append({
            # L'identifiant de rangée n'est unique que DANS une base : il porte sa source.
            "id": "%s:%s" % (source, texte("id")),
            "source": source,
            "url": texte("origin_url") or texte("signon_realm"),
            "username": texte("username_value"),
            "password": dechiffrer_valeur(d.get("password_value") or b"", cle),
            "ignore": texte("blacklisted_by_user") == "1",
            "date_created": date_webkit(texte("date_created")),
            "date_password_modified": date_webkit(texte("date_password_modified")),
            "date_last_used": date_webkit(texte("date_last_used")),
            "times_used": int(texte("times_used") or 0) if texte("times_used").isdigit() else 0,
        })
    return sortie
