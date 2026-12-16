#!/usr/bin/env python3
"""Programme d'hôte de la MISE EN SERVICE (docs/API.md § 8) : ce que l'assistant de Coffre.app lit et pose sur le serveur.

Il n'est JAMAIS installé sur l'hôte : la CLI du Mac l'envoie sur l'entrée standard de `python3 -I -` par la commande
d'administration `admin_hote` (ssh root), à chaque geste. Pourquoi ainsi plutôt qu'un script déployé : le programme
voyage avec la CLI qui le comprend (même commit, mêmes bancs), et la mise en service ne dépend d'aucun redéploiement de
l'hôte. Il ne fait que ce que l'opérateur faisait à la main dans la cérémonie P6 (lire `authorized_keys`, poser la ligne
d'enrôlement, refaire le bundle), avec les mêmes chemins.

Il n'importe RIEN de `coffre_cli` : il tourne seul, sur l'hôte (Python 3.9+, bibliothèque standard).

    python3 -I - faits                   JSON : lignes `coffre-*` d'authorized_keys, ligne d'enrôlement, bundle,
                                         `synchroniseur --verifier`, file des demandes
    python3 -I - poser-enrolement <b64>  pose la ligne d'enrôlement (clé ed25519 publique en base64) si elle manque
    python3 -I - bundle-frais            `coffre-service bundle` dans le conteneur, puis les faits du bundle (JSON)
    python3 -I - lire-bundle             les octets du bundle sur la sortie standard

Ce qui sort de l'hôte : des clés PUBLIQUES (seulement les lignes dont le commentaire commence par `coffre-` : les autres
clés de root, celles de l'utilisateur, ne quittent jamais l'hôte), des dates, des tailles, le bundle (chiffré par age, comme le
dépôt que le Mac clone déjà).

Codes : 0 fait · 2 refus (une AUTRE ligne d'enrôlement est posée : rien n'est touché) · 5 hôte inattendu (fichier
absent, deux chemins de clés qui divergent, fichier changé pendant l'écriture, verrou, outil absent) · 64 usage.

Réglages pour les BANCS seulement (ssh ne transmet aucune variable du client ; en production ce sont les défauts) :
COFFRE_MES_CLES, COFFRE_MES_CLES_VUES, COFFRE_MES_RACINE, COFFRE_MES_SYNCHRONISEUR, COFFRE_MES_FILE, COFFRE_MES_BUNDLE
(ces trois-là : un tableau JSON d'arguments), COFFRE_MES_SSH_KEYGEN, COFFRE_MES_ATTENTE_VERROU.
"""
from __future__ import annotations

import base64
import binascii
import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import time

PATH_SUR = "/usr/local/bin:/usr/bin:/bin"
CLES = os.environ.get("COFFRE_MES_CLES", "/boot/config/ssh/root/authorized_keys")
CLES_VUES = os.environ.get("COFFRE_MES_CLES_VUES", "/root/.ssh/authorized_keys")
RACINE = os.environ.get("COFFRE_MES_RACINE", "/mnt/cache/appdata/coffre")
BUNDLE = os.path.join(RACINE, "sauvegarde", "depot.bundle")
# Le verrou du synchroniseur (deploy/synchroniseur, `Reglages.verrou`) : une pose d'enrôlement ne tombe jamais au milieu
# d'une réécriture d'authorized_keys par le cron, ni l'inverse.
VERROU = os.path.join(RACINE, "synchroniseur.verrou")
SAUVEGARDE = CLES + ".avant-mise-en-service"


def _argv(variable: str, defaut: list) -> list:
    brut = os.environ.get(variable)
    if not brut:
        return defaut
    valeur = json.loads(brut)
    if not isinstance(valeur, list) or not all(isinstance(a, str) for a in valeur):
        raise Refus(64, "%s : tableau JSON de chaînes attendu" % variable)
    return valeur


SYNCHRONISEUR_DEFAUT = ["python3", "-I", "/boot/config/coffre/synchroniseur", "--verifier"]
FILE_DEFAUT = ["python3", "-I", "/boot/config/coffre/enrolement", "file"]
# La commande du crochet de la nuit (deploy/crochet-borgmatic) : sous le verrou du service, `git bundle create` puis
# `git bundle verify` (API § 2, Sauvegarde). Le chemin est celui du conteneur.
BUNDLE_DEFAUT = ["docker", "exec", "coffre", "coffre-service", "bundle", "/coffre/sauvegarde/depot.bundle"]

ENROLEMENT_COMMANDE = 'restrict,command="python3 -I /boot/config/coffre/enrolement guichet" '
ENROLEMENT_COMMENTAIRE = "coffre-enrolement"
RX_B64_ED25519 = re.compile(r"AAAAC3NzaC1lZDI1NTE5AAAAI[A-Za-z0-9+/]{43}")
RX_SHA1 = re.compile(r"[0-9a-f]{40}")
TAILLE_CLES = 1024 * 1024
TAILLE_BUNDLE = 4 * 1024 * 1024 * 1024
BORNE = 60.0


class Refus(Exception):
    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _env() -> dict:
    return {"PATH": PATH_SUR, "HOME": "/", "LC_ALL": "C"}


def _lancer(argv: list, borne: float = BORNE) -> "subprocess.CompletedProcess[bytes]":
    try:
        return subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=borne, env=_env())
    except (OSError, subprocess.TimeoutExpired) as e:
        return subprocess.CompletedProcess(argv, 127, b"", type(e).__name__.encode())


def _lire_cles() -> bytes:
    try:
        if not os.path.samefile(CLES, CLES_VUES):
            raise Refus(5, "authorized_keys : le fichier écrit et celui que sshd lit ne sont plus le même — rien n'est touché")
        with open(CLES, "rb") as f:
            octets = f.read(TAILLE_CLES + 1)
    except FileNotFoundError:
        raise Refus(5, "authorized_keys absent : on ne le crée pas — rien n'est touché") from None
    except OSError as e:
        raise Refus(5, "authorized_keys illisible (%s)" % type(e).__name__) from None
    if len(octets) > TAILLE_CLES or b"\0" in octets:
        raise Refus(5, "authorized_keys : octet nul ou plus de %d octets" % TAILLE_CLES)
    return octets


def _commentaire(ligne: str) -> str:
    morceaux = ligne.split()
    return morceaux[-1] if morceaux else ""


def _lignes_enrolement(lignes: list) -> list:
    return [l for l in lignes if "/coffre/enrolement guichet" in l or _commentaire(l) == ENROLEMENT_COMMENTAIRE]


def _faits_bundle() -> dict:
    try:
        st = os.stat(BUNDLE)
    except OSError:
        return {"present": False, "mtime": None, "taille": None, "tete": None}
    tete = None
    r = _lancer(["git", "bundle", "list-heads", BUNDLE, "refs/heads/main"])
    if r.returncode == 0:
        morceaux = r.stdout.decode("ascii", "replace").split()
        if len(morceaux) >= 2 and RX_SHA1.fullmatch(morceaux[0]) and morceaux[1] == "refs/heads/main":
            tete = morceaux[0]
    return {"present": True, "mtime": int(st.st_mtime), "taille": st.st_size, "tete": tete}


def _premiere_ligne(octets: bytes) -> str:
    texte = octets.decode("utf-8", "replace").strip()
    return texte.splitlines()[0][:300] if texte else ""


def faits() -> dict:
    d: dict = {"format": 1}
    try:
        # Les commentaires (marqueurs du bloc du synchroniseur, « # >>> coffre-synchroniseur ») ne sont pas des accès.
        lignes = [l for l in _lire_cles().decode("utf-8", "replace").splitlines()
                  if l.strip() and not l.lstrip().startswith("#")]
        d["cles"] = {"lisible": True, "motif": None,
                     # Seules les lignes du coffre sortent : la recopie à l'octet (E-8) en a besoin, le reste ne regarde
                     # pas l'assistant.
                     "coffre": [l for l in lignes if _commentaire(l).startswith("coffre-")
                                and _commentaire(l) != ENROLEMENT_COMMENTAIRE],
                     "enrolement": _lignes_enrolement(lignes)}
    except Refus as e:
        d["cles"] = {"lisible": False, "motif": e.message, "coffre": [], "enrolement": []}
    d["bundle"] = _faits_bundle()
    r = _lancer(_argv("COFFRE_MES_SYNCHRONISEUR", SYNCHRONISEUR_DEFAUT))
    d["synchroniseur"] = {"code": r.returncode,
                          "ligne": _premiere_ligne(r.stdout) or _premiere_ligne(r.stderr)}
    r = _lancer(_argv("COFFRE_MES_FILE", FILE_DEFAUT))
    # La file telle que l'hôte la rend : la CLI la JUGE (preuve de possession, nom, délai), l'hôte ne fait foi de rien.
    d["file"] = {"code": r.returncode, "sortie": r.stdout.decode("utf-8", "replace") if r.returncode == 0 else None}
    return d


def _verrouiller() -> int:
    os.makedirs(RACINE, exist_ok=True)
    fd = os.open(VERROU, os.O_RDWR | os.O_CREAT, 0o600)
    fin = time.monotonic() + float(os.environ.get("COFFRE_MES_ATTENTE_VERROU", "30"))
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fd
        except OSError:
            if time.monotonic() > fin:
                os.close(fd)
                raise Refus(5, "verrou du synchroniseur tenu trop longtemps — rien n'est touché") from None
            time.sleep(0.1)


def _compter_cles(chemin: str) -> int:
    keygen = os.environ.get("COFFRE_MES_SSH_KEYGEN") or shutil.which("ssh-keygen", path=PATH_SUR)
    if not keygen:
        raise Refus(5, "ssh-keygen introuvable : la ligne ne peut pas être éprouvée — rien n'est touché")
    r = _lancer([keygen, "-l", "-f", chemin])
    if r.returncode != 0:
        raise Refus(5, "ssh-keygen refuse le fichier de clés éprouvé — rien n'est touché")
    return len([l for l in r.stdout.splitlines() if l.strip()])


def poser_enrolement(b64: str) -> dict:
    """La ligne `restrict,command="… enrolement guichet" ssh-ed25519 <b64> coffre-enrolement`, ajoutée à la fin.

    Idempotent : déjà là à l'octet ⇒ rien. Une AUTRE ligne d'enrôlement ⇒ refus (2), jamais un remplacement silencieux :
    une clé d'enrôlement est livrée aux appareils, en changer est un geste à part. Écriture comme le synchroniseur :
    verrou, fichier voisin éprouvé par `ssh-keygen -l`, sauvegarde unique, état relu juste avant le renommage."""
    if not RX_B64_ED25519.fullmatch(b64 or ""):
        raise Refus(64, "clé d'enrôlement : base64 d'une clé ssh-ed25519 attendu")
    try:
        base64.b64decode(b64, validate=True)
    except (binascii.Error, ValueError):
        raise Refus(64, "clé d'enrôlement : base64 invalide") from None
    ligne = "%sssh-ed25519 %s %s" % (ENROLEMENT_COMMANDE, b64, ENROLEMENT_COMMENTAIRE)
    fd = _verrouiller()
    try:
        avant = _lire_cles()
        lignes = avant.decode("utf-8", "replace").splitlines()
        if ligne in lignes:
            return {"pose": "deja", "lignes": None}
        if _lignes_enrolement(lignes):
            raise Refus(2, "une autre ligne d'enrôlement est déjà posée (clé différente) : rien n'est touché")
        apres = avant + (b"" if not avant or avant.endswith(b"\n") else b"\n") + ligne.encode("ascii") + b"\n"
        dossier = os.path.dirname(CLES)
        temporaire = os.path.join(dossier, ".authorized_keys.mise-en-service.%d" % os.getpid())
        try:
            with open(temporaire, "wb") as f:
                f.write(apres)
                f.flush()
                os.fsync(f.fileno())
            os.chmod(temporaire, 0o600)
            n_avant = _compter_cles(CLES) if avant.strip() else 0
            n_apres = _compter_cles(temporaire)
            if n_apres != n_avant + 1:
                raise Refus(5, "le fichier éprouvé ne compte pas une clé de plus — rien n'est touché")
            if not os.path.exists(SAUVEGARDE):
                shutil.copy2(CLES, SAUVEGARDE)  # le retour arrière de la cérémonie : une fois, jamais écrasée
            if _lire_cles() != avant:  # l'interface du serveur écrit aussi ce fichier
                raise Refus(5, "authorized_keys a changé pendant la pose — rien n'est touché, relancer")
            os.replace(temporaire, CLES)
        finally:
            if os.path.exists(temporaire):
                os.unlink(temporaire)
        if ligne not in _lire_cles().decode("utf-8", "replace").splitlines():
            raise Refus(5, "relecture : la ligne d'enrôlement n'est pas dans le fichier posé")
        return {"pose": "faite", "lignes": n_apres}
    finally:
        os.close(fd)


def bundle_frais() -> dict:
    r = _lancer(_argv("COFFRE_MES_BUNDLE", BUNDLE_DEFAUT), borne=600)
    if r.returncode != 0:
        raise Refus(5, "coffre-service bundle en échec (code %d) : %s" % (r.returncode, _premiere_ligne(r.stderr)))
    return _faits_bundle()


def lire_bundle() -> None:
    try:
        taille = os.stat(BUNDLE).st_size
        if taille > TAILLE_BUNDLE:
            raise Refus(5, "bundle démesuré (%d octets)" % taille)
        with open(BUNDLE, "rb") as f:
            shutil.copyfileobj(f, sys.stdout.buffer, 1024 * 1024)
    except FileNotFoundError:
        raise Refus(5, "aucun bundle sur l'hôte") from None


def principal(argv: list) -> int:
    if argv == ["faits"]:
        sys.stdout.write(json.dumps(faits(), ensure_ascii=False) + "\n")
    elif len(argv) == 2 and argv[0] == "poser-enrolement":
        sys.stdout.write(json.dumps(poser_enrolement(argv[1])) + "\n")
    elif argv == ["bundle-frais"]:
        sys.stdout.write(json.dumps(bundle_frais()) + "\n")
    elif argv == ["lire-bundle"]:
        lire_bundle()
    else:
        raise Refus(64, "usage : faits | poser-enrolement <b64> | bundle-frais | lire-bundle")
    return 0


if __name__ == "__main__":
    os.umask(0o077)
    try:
        code = principal(sys.argv[1:])
    except Refus as e:
        sys.stderr.write("hôte : %s (code %d)\n" % (e.message, e.code))
        code = e.code
    except (ValueError, OSError) as e:  # jamais une trace : elle pourrait citer un chemin ou un contenu
        sys.stderr.write("hôte : erreur %s (code 5)\n" % type(e).__name__)
        code = 5
    sys.stdout.flush()
    sys.exit(code)
