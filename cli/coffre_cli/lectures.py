"""QUI LIT : le relevé local des clés demandées par `coffre <service> <champ>`.

Pourquoi : il manquait un résumé de tout ce qui se fait en temps réel. Le journal git ne connaît
que les écritures ; ce que font les agents toute la journée, c'est LIRE, et rien ne le disait.

Ce que le relevé contient, une ligne JSON par lecture dans `<état>/lectures.jsonl` (0600) : l'heure, l'identifiant OPAQUE
de l'entrée (HMAC, FORMAT § 3), le projet et le programme appelants. Jamais un nom de clé ni une valeur : Coffre.app
retrouve le nom par l'inventaire. Il reste sur cet appareil ; il n'est ni scellé ni envoyé, c'est un confort et pas une
preuve (un agent du Mac peut l'effacer).

Règle : une lecture ne dépend JAMAIS du relevé. Tout échec ici est muet, et la ligne s'écrit après la valeur rendue."""
from __future__ import annotations

import functools
import json
import os
import re
from typing import Dict, List, Optional, Tuple

from . import processus
from .contexte import PROGRAMMES_AGENTS, Contexte, ancetres
from .etat import assurer_dossier, ecrire_atomique, maintenant_iso

NOM = "lectures.jsonl"
TAILLE_MAX = 512 * 1024       # au-delà, on ne garde que les dernières lignes
LIGNES_GARDEES = 2000
LIMITE_DEFAUT = 400
_LSOF = "/usr/sbin/lsof"
_INTERPRETE = re.compile(r"(ba|z|da|fi)?sh$|env$|python[0-9.]*$|perl$|sudo$|timeout$|caffeinate$|login$|launchd$", re.IGNORECASE)


@functools.lru_cache(maxsize=256)
def projet_de(cwd: str) -> str:
    """Le nom du PROJET d'un dossier : celui du dépôt git, et pour un arbre de travail celui du dépôt principal (« coffre »
    et non « coffre-wt-p7d-app »). Hors de git, le nom du dossier ; vide pour un dossier qui ne dit rien (/tmp, la maison)."""
    d = os.path.normpath(cwd)
    maison = os.path.expanduser("~")
    while d not in ("/", maison):
        git = os.path.join(d, ".git")
        if os.path.isdir(git):
            return os.path.basename(d)
        if os.path.isfile(git):
            try:
                with open(git, encoding="utf-8") as f:
                    cible = f.read(4096).partition("gitdir:")[2].strip()
            except (OSError, ValueError):
                cible = ""
            racine = os.path.normpath(os.path.join(d, cible)).partition("/.git/worktrees/")[0] if cible else ""
            return os.path.basename(racine or d)
        d = os.path.dirname(d)
    if muet(cwd):
        return ""
    return os.path.basename(os.path.normpath(cwd))


def muet(cwd: str) -> bool:
    """Un dossier de passage : il ne dit pas pour quel projet on travaille."""
    return cwd in ("", "/", os.path.expanduser("~")) or cwd.startswith(("/tmp", "/private/tmp", "/private/var", "/var/"))


def _dossier_de(pid: int) -> str:
    """Le dossier d'une session d'agent : son outil shell a pu se déplacer dans /tmp, elle non."""
    r = processus.lancer([_LSOF, "-a", "-p", str(pid), "-d", "cwd", "-Fn"], borne=3, env={"PATH": "/usr/bin:/bin"})
    for ligne in r.sortie.decode("utf-8", "replace").splitlines() if r.ok else ():
        if ligne.startswith("n/"):
            return ligne[1:]
    return ""


def _lanceur(ctx: Contexte, chaine: List[Tuple[int, str]]) -> str:
    """Sans agent (une tâche du Mac, un service) : le script le plus haut de la chaîne (« sauvegarde-nextcloud.sh »), sinon
    le premier programme qui n'est pas un interpréteur. D'une ligne de commande, seul le NOM DE FICHIER du script est lu :
    un argument peut porter une valeur, il n'est ni gardé ni affiché."""
    for pid, nom in reversed(chaine):
        if not _INTERPRETE.match(nom.lstrip("-")):
            continue
        r = processus.lancer([ctx.config.ps, "-o", "args=", "-p", str(pid)], borne=3, env={"PATH": "/usr/bin:/bin", "LANG": "C"})
        mots = r.sortie.decode("utf-8", "replace").strip().split(" ") if r.ok else []
        for fin in range(2, len(mots) + 1):  # un chemin peut contenir des espaces
            chemin = " ".join(mots[1:fin])
            if chemin.startswith("/") and os.path.isfile(chemin):
                return os.path.basename(chemin)
    noms = [nom.lstrip("-") for _, nom in chaine]
    return next((n for n in noms if not _INTERPRETE.match(n)), noms[0] if noms else "")


def noter(ctx: Contexte, id_: str, geste: str = "lecture", programme: str = "") -> None:
    """`programme` : celui qui reçoit la valeur quand ce n'est pas l'appelant (Chrome, servi par Coffre.app)."""
    try:
        try:
            cwd = os.getcwd()
        except OSError:
            cwd = ""
        chaine = ancetres(ctx.config)
        agent = next(((pid, nom) for pid, nom in chaine if nom.lower() in PROGRAMMES_AGENTS), None)
        if muet(cwd) and agent:
            cwd = _dossier_de(agent[0]) or cwd
        projet = "" if programme else projet_de(cwd)
        programme = programme or (agent[1] if agent else _lanceur(ctx, chaine))
        ligne = json.dumps({"ts": maintenant_iso(), "id": id_, "projet": projet, "programme": programme,
                            "geste": geste},
                           ensure_ascii=False) + "\n"
        chemin = ctx.config.chemin_etat(NOM)
        assurer_dossier(ctx.config.etat)
        fd = os.open(chemin, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
        try:
            os.write(fd, ligne.encode("utf-8"))  # un seul write en O_APPEND : deux lectures à la fois ne se mêlent pas
            taille = os.fstat(fd).st_size
        finally:
            os.close(fd)
        if taille > TAILLE_MAX:
            with open(chemin, "rb") as f:
                ecrire_atomique(chemin, b"".join(f.readlines()[-LIGNES_GARDEES:]))
    except Exception:  # noqa: BLE001 — voir la règle en tête : la valeur est déjà rendue, rien ne doit la démentir
        pass


def lire(ctx: Contexte, limite: int = LIMITE_DEFAUT) -> List[Dict]:
    """Les lectures, de la plus récente à la plus ancienne. Aucun déchiffrement, aucune invite."""
    try:
        with open(ctx.config.chemin_etat(NOM), "rb") as f:
            lignes = f.readlines()[-max(1, limite):]
    except OSError:
        return []
    sortie: List[Dict] = []
    for brute in reversed(lignes):
        d = _ligne(brute)
        if d:
            sortie.append(d)
    return sortie


def _ligne(brute: bytes) -> Optional[Dict]:
    try:
        d = json.loads(brute.decode("utf-8"))
        # `geste` : « lecture » ou « code » (un code 2FA) ou « remplissage » (Chrome) ; absent des premières lignes du relevé.
        return dict({c: str(d[c]) for c in ("ts", "id", "projet", "programme")}, geste=str(d.get("geste", "lecture")))
    except (ValueError, KeyError, TypeError):
        return None  # une ligne abîmée n'emporte pas les autres
