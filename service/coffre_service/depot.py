"""Le dépôt nu du coffre : lire l'état d'un commit, écrire par la PLOMBERIE git (R7).

POURQUOI LA PLOMBERIE, ET PAS UN ARBRE DE TRAVAIL
------------------------------------------------
Un arbre de travail + `git commit` laisse des fenêtres de crash à réparer au démarrage (fichier
écrit mais pas commité, `index.lock` périmé qui bloque tout). Ici le commit se CONSTRUIT à
part — objets, index TEMPORAIRE (`GIT_INDEX_FILE`), arbre, commit — et la branche ne bouge
qu'au dernier geste, d'un seul coup : `update-ref refs/heads/main <neuf> <ancien>`, qui est
lui-même une comparaison-échange (git refuse si la réf ne vaut plus <ancien>). Un crash AVANT
ce geste ne laisse que des objets inatteignables (ramassés par `gc` après deux semaines) : AUCUN
état à réparer. Le tout sous `flock` (verrou.py).

Ce qui reste possible, et qui est traité : un git tué PENDANT `update-ref` laisse
`refs/heads/main.lock`, qui bloquerait toutes les écritures. Sous le verrou `flock`, AUCUN
autre écrivain n'existe (le service, gc, bundle et ecrire-cles le prennent tous ; `upload-pack`
ne verrouille rien) : un `*.lock` de réf trouvé à ce moment-là est PÉRIMÉ par construction, il
est retiré et dit sur stderr.

LES FORMES FERMÉES (FORMAT § 0.4 et § 1) — des états rendus IMPOSSIBLES, pas vérifiés après :
  · un chemin écrit est une entrée `<magasin>/<id[0:2]>/<id>.age`, une clé `cles/*.age`, un
    `<magasin>/.age-recipients` ou, depuis le chantier « Appareils et capacités » (FORMAT § 11), un
    fichier d'autorité (`cles/autorites.json`, `cles/registre.json[.sig]`,
    `cles/transitions/<n>.json[.sig]`) — rien d'autre n'entre dans un arbre (`verifier_arbre`) ;
  · un message de commit suit une grammaire close (`RX_MESSAGE`) : aucun nom ne peut y entrer ;
  · l'auteur est un nom d'appareil de forme close ;
  · un `id` n'existe que dans UN magasin ;
  · l'arbre écrit est relu (`ls-tree`) et comparé à l'arbre attendu AVANT le commit.
"""
from __future__ import annotations

import hashlib
import re
import sys
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterator, List, Mapping, Optional, Tuple

from . import MAGASINS, PREFIXE_COMMIT
from .git import ZERO, ErreurGit, Git
from .verrou import verrou_exclusif

REF = "refs/heads/main"
CHEMIN_CLE_PERSO = "cles/perso.age"
CHEMIN_CLE_SECRET = "cles/secret.age"
# P7b (FORMAT § 12) : `cles/site.age` porte `k_site` pour les appareils SANS enclave. Hors de CHEMINS_V1 : sa présence
# est CONDITIONNELLE (un dépôt de production d'avant la cérémonie n'en a pas, et serait refusé s'il était exigé),
# mais une fois posé il ne disparaît plus (aucune voie de suppression d'un fichier de clés, admin ni API).
CHEMIN_CLE_SITE = "cles/site.age"
CHEMINS_CLES = (CHEMIN_CLE_PERSO, CHEMIN_CLE_SECRET)
RX_ID = re.compile(r"[0-9a-f]{32}")
RX_SHA = re.compile(r"[0-9a-f]{40}")
RX_APPAREIL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,30}[a-z0-9])?")
_RX_ENTREE = re.compile(r"(perso|infra|serveur)/([0-9a-f]{2})/([0-9a-f]{32})\.age")
# `cles 1 à 12` : jusqu'à douze fichiers par commit d'administration (FORMAT § 8) — les cinq fichiers
# V1, `cles/site.age` (P7b), autorités, registre (+ signature) et transition (+ signature) du chantier
# « Appareils et capacités » (FORMAT § 11) qui peuvent partir dans le même lot : onze, un de marge.
RX_MESSAGE = re.compile(
    r"%s (?:(?:ecrire|supprimer|deplacer) (?:perso|infra|serveur)/[0-9a-f]{8}"
    r"|lot [1-9][0-9]{0,3} op|cles (?:[1-9]|1[0-2]) fichiers?)" % re.escape(PREFIXE_COMMIT))


def chemin_destinataires(magasin: str) -> str:
    return "%s/.age-recipients" % magasin


# Les cinq fichiers de clés V1 (FORMAT § 1) : TOUJOURS présents dans un dépôt servi (admin.py).
CHEMINS_V1 = CHEMINS_CLES + tuple(chemin_destinataires(m) for m in MAGASINS)
# FORMAT § 11 : autorités, registre signé, transitions signées. Écrits par le SEUL chemin d'administration.
CHEMIN_AUTORITES = "cles/autorites.json"
CHEMIN_REGISTRE = "cles/registre.json"
CHEMIN_REGISTRE_SIG = "cles/registre.json.sig"
CHEMINS_AUTORITE = (CHEMIN_AUTORITES, CHEMIN_REGISTRE, CHEMIN_REGISTRE_SIG)
# `<n>` : entier sans zéro de tête, au plus neuf chiffres (FORMAT § 11.4).
_RX_TRANSITION = re.compile(r"cles/transitions/([1-9][0-9]{0,8})\.json(\.sig)?")
CHEMINS_ADMIN = CHEMINS_V1 + (CHEMIN_CLE_SITE,) + CHEMINS_AUTORITE


def est_chemin_admin(chemin: str) -> bool:
    """Un chemin que `coffre-service ecrire-cles` peut écrire : les dix fixes (dont `cles/site.age`) ou une transition."""
    return chemin in CHEMINS_ADMIN or _RX_TRANSITION.fullmatch(chemin) is not None


def est_transition(chemin: str) -> bool:
    return _RX_TRANSITION.fullmatch(chemin) is not None


def chemin_entree(magasin: str, ident: str) -> str:
    if magasin not in MAGASINS or not RX_ID.fullmatch(ident):
        raise ValueError("magasin ou id hors forme")
    return "%s/%s/%s.age" % (magasin, ident[:2], ident)


def classer(chemin: str) -> Optional[Tuple[str, ...]]:
    """("entree", magasin, id) · ("destinataires", magasin) · ("cle", chemin) · ("autorite", chemin)
    · None (interdit). « autorite » : autorités, registre, transitions et leurs signatures (FORMAT § 11)."""
    m = _RX_ENTREE.fullmatch(chemin)
    if m and m.group(2) == m.group(3)[:2]:
        return ("entree", m.group(1), m.group(3))
    if chemin in CHEMINS_CLES or chemin == CHEMIN_CLE_SITE:
        return ("cle", chemin)
    if chemin in CHEMINS_AUTORITE or _RX_TRANSITION.fullmatch(chemin):
        return ("autorite", chemin)
    for magasin in MAGASINS:
        if chemin == chemin_destinataires(magasin):
            return ("destinataires", magasin)
    return None


def sha1_blob(donnees: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(donnees) + donnees).hexdigest()


class EtatInvalide(RuntimeError):
    """Un arbre qui viole FORMAT § 1 (chemin interdit, mode, id dans deux magasins)."""


class ReferenceDeplacee(RuntimeError):
    """`update-ref <neuf> <ancien>` refusé : la branche ne valait plus <ancien>."""


class ArbreIncoherent(RuntimeError):
    """L'arbre écrit n'est pas l'arbre attendu : rien n'est commité."""


def verifier_arbre(fichiers: Mapping[str, str]) -> None:
    ou: Dict[str, str] = {}
    for chemin, sha in fichiers.items():
        c = classer(chemin)
        if c is None:
            raise EtatInvalide("chemin interdit dans l'arbre (FORMAT § 1)")
        if not RX_SHA.fullmatch(sha):
            raise EtatInvalide("empreinte de blob hors forme")
        if c[0] == "entree":
            if c[2] in ou:
                raise EtatInvalide("un id présent dans deux magasins (%s et %s)" % (ou[c[2]], c[1]))
            ou[c[2]] = c[1]


@dataclass(frozen=True)
class Etat:
    tete: Optional[str]
    fichiers: Mapping[str, str]

    def version(self, chemin: str) -> Optional[str]:
        return self.fichiers.get(chemin)

    def magasins_de(self, ident: str) -> List[str]:
        return [m for m in MAGASINS if chemin_entree(m, ident) in self.fichiers]

    def compte(self) -> Dict[str, int]:
        n = {m: 0 for m in MAGASINS}
        for chemin in self.fichiers:
            c = classer(chemin)
            if c and c[0] == "entree":
                n[c[1]] += 1
        return n


@dataclass
class Resultat:
    commit: Optional[str]
    blobs: Dict[str, Optional[str]] = field(default_factory=dict)
    inchange: bool = False


def _dire(message: str) -> None:
    print("coffre-service: %s" % message, file=sys.stderr, flush=True)


class Depot:
    def __init__(self, chemin: Path, attente_verrou: float = 30.0, git: Optional[Git] = None):
        self.chemin = Path(chemin)
        self.attente_verrou = attente_verrou
        self.git = git or Git(self.chemin)

    # ── lecture ─────────────────────────────────────────────────────────────────────────────
    def tete(self) -> Optional[str]:
        try:
            r = self.git.executer(["rev-parse", "--verify", "--quiet", REF + "^{commit}"])
        except Exception as e:  # délai dépassé
            raise ErreurGit("rev-parse", -1, str(e)) from None
        if r.returncode == 0:
            sha = r.stdout.decode("ascii").strip()
            if not RX_SHA.fullmatch(sha):
                raise ErreurGit("rev-parse", 0, "empreinte illisible")
            return sha
        if r.returncode == 1 and not r.stderr.strip():
            return None
        raise ErreurGit("rev-parse", r.returncode, r.stderr.decode("utf-8", "replace")[-400:])

    def lister(self, arbre_ou_commit: str) -> Dict[str, str]:
        brut = self.git.sortie(["ls-tree", "-r", "-z", "--full-tree", arbre_ou_commit])
        fichiers: Dict[str, str] = {}
        for entree in brut.split(b"\0"):
            if not entree:
                continue
            meta, _, chemin = entree.partition(b"\t")
            mode, genre, sha = meta.decode("ascii").split(" ")
            if mode != "100644" or genre != "blob":
                raise EtatInvalide("entrée d'arbre de mode %s / %s (seuls des fichiers 100644)" % (mode, genre))
            fichiers[chemin.decode("utf-8", "surrogateescape")] = sha
        return fichiers

    def etat(self) -> Etat:
        tete = self.tete()
        fichiers = self.lister(tete) if tete else {}
        verifier_arbre(fichiers)
        return Etat(tete=tete, fichiers=fichiers)

    def blob(self, sha: str) -> bytes:
        if not RX_SHA.fullmatch(sha):
            raise ValueError("empreinte hors forme")
        return self.git.sortie(["cat-file", "blob", sha])

    # ── écriture ────────────────────────────────────────────────────────────────────────────
    @contextmanager
    def transaction(self) -> Iterator["Transaction"]:
        with verrou_exclusif(self.chemin, self.attente_verrou):
            self._retirer_verrous_perimes()
            yield Transaction(self)

    def _retirer_verrous_perimes(self) -> None:
        candidats = [self.chemin / "packed-refs.lock", self.chemin / "HEAD.lock"]
        refs = self.chemin / "refs"
        if refs.is_dir():
            candidats += sorted(refs.rglob("*.lock"))
        for p in candidats:
            if p.is_file() or p.is_symlink():
                _dire("verrou de réf PÉRIMÉ retiré sous flock : %s (un git tué pendant une écriture)"
                      % p.relative_to(self.chemin))
                p.unlink()


class Transaction:
    """Tenue SOUS le verrou. `etat` est l'état lu sous le verrou ; `appliquer` écrit un commit
    sur cet état, et seulement sur lui (update-ref <neuf> <ancien>)."""

    ETAPES = ("hash-object", "read-tree", "update-index", "write-tree", "commit-tree", "update-ref")

    def __init__(self, depot: Depot):
        self.depot = depot
        self.etat = depot.etat()

    def relire(self) -> None:
        self.etat = self.depot.etat()

    def appliquer(self, changements: Mapping[str, Optional[bytes]], message: str, appareil: str,
                  maintenant: int) -> Resultat:
        """`changements` : chemin → octets (écrire) ou None (retirer). Valide la FORME de tout
        (chemins, message, appareil, arbre résultant) puis écrit. Les règles métier (CAS,
        destinataires, unicité) sont celles de regles.py, déjà jouées sur `self.etat`."""
        if not changements:
            raise ValueError("aucun changement")
        if not RX_MESSAGE.fullmatch(message):
            raise ValueError("message de commit hors de la grammaire close (FORMAT § 8)")
        if not RX_APPAREIL.fullmatch(appareil):
            raise ValueError("appareil hors forme")
        git = self.depot.git
        ancien = self.etat.tete
        attendu: Dict[str, str] = dict(self.etat.fichiers)
        blobs: Dict[str, Optional[str]] = {}
        a_ecrire: List[Tuple[str, bytes, str]] = []
        for chemin, donnees in changements.items():
            if classer(chemin) is None:
                raise ValueError("chemin interdit (FORMAT § 1)")
            if donnees is None:
                # Un fichier de clés ou d'autorité ne se retire JAMAIS (FORMAT § 12) : `cles/site.age` posé, plus
                # aucun appareil sans enclave ne lirait le perso. Seule une entrée se supprime (FORMAT § 7).
                if classer(chemin)[0] != "entree":
                    raise ValueError("retrait d'un fichier de clés interdit (FORMAT § 12)")
                if chemin not in attendu:
                    raise ValueError("retrait d'un chemin absent")
                del attendu[chemin]
                blobs[chemin] = None
            else:
                sha = sha1_blob(donnees)
                attendu[chemin] = sha
                blobs[chemin] = sha
                a_ecrire.append((chemin, donnees, sha))
        verifier_arbre(attendu)
        if attendu == dict(self.etat.fichiers):
            return Resultat(commit=ancien, blobs=blobs, inchange=True)

        with tempfile.TemporaryDirectory(prefix="coffre-") as tmp:
            # 1. les blobs : un seul git, les contenus par des fichiers (jamais en argument).
            if a_ecrire:
                chemins_tmp = []
                for i, (_, donnees, _) in enumerate(a_ecrire):
                    f = Path(tmp) / ("b%05d" % i)
                    f.write_bytes(donnees)
                    chemins_tmp.append(str(f))
                sortie = git.sortie(["hash-object", "-w", "--no-filters", "--stdin-paths"],
                                    entree=("\n".join(chemins_tmp) + "\n").encode())
                obtenus = sortie.decode("ascii").split()
                if obtenus != [sha for (_, _, sha) in a_ecrire]:
                    raise ArbreIncoherent("git hash-object ne rend pas les empreintes calculées")
            # 2-4. l'arbre, dans un index TEMPORAIRE.
            index = {"GIT_INDEX_FILE": str(Path(tmp) / "index")}
            if ancien:
                git.sortie(["read-tree", ancien], env=index)
            else:
                git.sortie(["read-tree", "--empty"], env=index)
            lignes = []
            for chemin, sha in blobs.items():
                if sha is None:
                    lignes.append("0 %s\t%s\n" % (ZERO, chemin))
                else:
                    lignes.append("100644 %s\t%s\n" % (sha, chemin))
            git.sortie(["update-index", "--index-info"], entree="".join(lignes).encode(), env=index)
            arbre = git.texte(["write-tree"], env=index)
        if not RX_SHA.fullmatch(arbre):
            raise ArbreIncoherent("write-tree illisible")
        if self.depot.lister(arbre) != attendu:
            raise ArbreIncoherent("l'arbre écrit n'est pas l'arbre attendu")

        # 5. le commit : auteur et committeur = l'appareil, date du service en UTC (FORMAT § 8).
        date = "@%d +0000" % int(maintenant)
        ident = {
            "GIT_AUTHOR_NAME": appareil, "GIT_AUTHOR_EMAIL": "%s@coffre.invalid" % appareil,
            "GIT_AUTHOR_DATE": date,
            "GIT_COMMITTER_NAME": appareil, "GIT_COMMITTER_EMAIL": "%s@coffre.invalid" % appareil,
            "GIT_COMMITTER_DATE": date,
        }
        arguments = ["commit-tree", arbre, "--no-gpg-sign", "-F", "-"]
        if ancien:
            arguments[2:2] = ["-p", ancien]
        commit = git.texte(arguments, entree=(message + "\n").encode("ascii"), env=ident)
        if not RX_SHA.fullmatch(commit):
            raise ArbreIncoherent("commit-tree illisible")

        # 6. le seul geste qui publie : comparaison-échange sur la réf.
        r = git.executer(["update-ref", REF, commit, ancien or ZERO])
        if r.returncode != 0:
            maintenant_tete = self.depot.tete()
            if maintenant_tete != ancien:
                raise ReferenceDeplacee("la branche a bougé pendant l'écriture")
            raise ErreurGit("update-ref", r.returncode, r.stderr.decode("utf-8", "replace")[-400:])
        return Resultat(commit=commit, blobs=blobs)
