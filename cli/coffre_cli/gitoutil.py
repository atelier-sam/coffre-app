"""Le clone NU du Mac : fetch durci (R6) et lecture par objets à un commit résolu une fois.

Règles tenues ici :
- jamais d'arbre de travail : on lit `git cat-file` sur des empreintes ;
- refspec SANS `+` : un serveur qui recule (restauration, réécriture) voit son fetch REFUSÉ par
  git ; on garde l'état local et on lève une alarme (`--porcelain` rend la ligne `!`, sans
  analyser un message en anglais) ;
- environnement minimal : ni la configuration système (credential.helper d'Apple), ni celle de
  l'utilisateur (insteadOf, hooks), ni son HOME ; objets vérifiés à la réception ;
- verrous `*.lock` de plus de 60 s retirés AVANT un fetch — l'appelant tient le verrou de l'état,
  donc aucun autre processus de la CLI n'utilise git sur ce dépôt à cet instant ;
- un fetch REFUSÉ par le portier (appareil inactif ou inconnu : la garde de b771a3a) n'est pas
  une panne de connexion : git rend 128 et perd le 77 du portier, mais la ligne de refus du
  portier (`portier : <motif> — refusé`) traverse ssh sur stderr. Elle est reconnue, et
  l'appelant rend 7 (appareil refusé) au lieu de 3 — un 3 ferait réessayer à l'infini un appareil
  retiré.
"""
from __future__ import annotations

import hashlib
import os
import re
import shlex
import time
from dataclasses import dataclass
from typing import Dict, Iterable, List, NamedTuple, Optional, Sequence, Tuple

from . import modes, processus
from .codes import INTEGRITE, ErreurCoffre
from .config import Config
from .transport import options_ssh

ZERO = "0" * 40
REF_SUIVI = "refs/remotes/coffre/main"
_SHA = re.compile(r"[0-9a-f]{40}")
AGE_VERROU_PERIME = 60.0
# deploy/portier, `refuser()` : printf 'portier : %s — refusé\n' (sur stderr, puis 77)
_REFUS_PORTIER = re.compile(r"^portier : .+ — refusé$")
# Un appareil RÉVOQUÉ n'est pas toujours refusé par le portier : l'hôte retire sa ligne `authorized_keys` (synchroniseur) et
# sshd le renvoie AVANT le portier, par `Permission denied (publickey).` (revue AVAL R9). `Host key verification failed`,
# `Connection refused` ou un délai ne sont PAS une révocation : seul un refus d'authentification l'est.
_REFUS_SSH = re.compile(r"^(?:[^\s@]+@\S+: )?Permission denied \([a-z,-]+\)\.?$")
# Les deux préfixes de message que `appareils.identite` reconnaît pour un fetch refusé.
MESSAGE_REFUS_PORTIER = "lecture refusée par le portier"
MESSAGE_REFUS_SSH = "lecture refusée par ssh"
REFUS_FETCH = (MESSAGE_REFUS_PORTIER, MESSAGE_REFUS_SSH)


def est_un_refus_memorise(message) -> bool:
    """Le `derniere_erreur_fetch` mémorisé dit-il un refus de lecture (portier ou ssh) ? Ce refus ne se lève que sur un
    contact RÉUSSI : un échec réseau ou un délai ne dit rien de la révocation, il ne l'efface donc pas (revue AVAL R9b)."""
    return str(message or "").startswith(REFUS_FETCH)


class Enregistrement(NamedTuple):
    """Une ligne `--raw` : ce qu'un commit a fait à un chemin."""

    commit: str
    statut: str  # A, M, D (T : jamais écrit par le service)
    ancien: str  # empreinte avant, ZERO si le chemin n'existait pas
    nouveau: str  # empreinte après, ZERO si supprimé
    chemin: str


@dataclass
class ResultatFetch:
    ok: bool
    recul: bool
    borne_atteinte: bool
    message: str
    refuse: bool = False  # le portier a refusé la lecture (appareil inactif ou inconnu)


def empreinte_blob(contenu: bytes) -> str:
    """L'empreinte que git donnera à ce contenu (objet blob, SHA-1) — calculée sans git."""
    return hashlib.sha1(b"blob %d\x00" % len(contenu) + contenu).hexdigest()


def _analyser_raw(lignes: Iterable[str], commit: Optional[str] = None) -> List[Enregistrement]:
    sortie = []
    courant = commit
    for ligne in lignes:
        if ligne.startswith("commit "):
            courant = ligne[7:].strip()
            continue
        if not ligne.startswith(":"):
            continue
        meta, _, chemin = ligne.partition("\t")
        morceaux = meta[1:].split()
        if len(morceaux) != 5 or courant is None:
            raise ErreurCoffre(INTEGRITE, "sortie git --raw illisible")
        _, _, ancien, nouveau, statut = morceaux
        sortie.append(Enregistrement(courant, statut[:1], ancien, nouveau, chemin))
    return sortie


class Git:
    def __init__(self, config: Config, depot: Optional[str] = None) -> None:
        self.config = config
        self.depot = depot or config.depot

    # ── plomberie ──────────────────────────────────────────────────────────────────────────

    def commande_ssh(self) -> str:
        """Les MÊMES options que les appels `api` (une seule définition, transport.options_ssh)."""
        return " ".join(shlex.quote(m) for m in options_ssh(self.config))

    def url_distante(self) -> str:
        modes.exiger(self.config)
        if self.config.mode == "seul":
            return os.path.join(modes.racine_locale(self.config), "depot.git")
        return "%s:%s" % (self.config.hote, self.config.depot_distant)

    def env(self) -> Dict[str, str]:
        env = {
            "PATH": "/usr/bin:/bin",
            "HOME": self.config.etat,
            "LANG": "C",
            "LC_ALL": "C",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_SSH_COMMAND": self.commande_ssh(),
            "GIT_SSH_VARIANT": "ssh",
        }
        if os.environ.get("SSH_AUTH_SOCK"):
            env["SSH_AUTH_SOCK"] = os.environ["SSH_AUTH_SOCK"]
        return env

    def lancer(self, args: Sequence[str], entree: Optional[bytes] = None,
               borne: Optional[float] = None) -> processus.Resultat:
        argv = [self.config.git, "--git-dir=" + self.depot, "-c", "core.hooksPath=/dev/null",
                "-c", "gc.auto=0", "-c", "maintenance.auto=false", "-c", "transfer.fsckObjects=true"]
        return processus.lancer(argv + list(args), entree=entree, borne=borne, env=self.env())

    def _sortie(self, args: Sequence[str], entree: Optional[bytes] = None) -> str:
        r = self.lancer(args, entree=entree, borne=60)
        if not r.ok:
            raise ErreurCoffre(INTEGRITE, "git %s : %s" % (args[0], _court(r.erreur)))
        return r.sortie.decode("utf-8", "replace")

    # ── dépôt local ────────────────────────────────────────────────────────────────────────

    def existe(self) -> bool:
        return os.path.isfile(os.path.join(self.depot, "HEAD"))

    def initialiser(self) -> None:
        if self.existe():
            return
        os.makedirs(os.path.dirname(self.depot) or ".", mode=0o700, exist_ok=True)
        r = processus.lancer([self.config.git, "init", "--quiet", "--bare", self.depot], borne=30,
                             env=self.env())
        if not r.ok:
            raise ErreurCoffre(INTEGRITE, "git init du clone : %s" % _court(r.erreur))
        os.chmod(self.depot, 0o700)

    def nettoyer_verrous(self, age_min: float = AGE_VERROU_PERIME) -> List[str]:
        retires = []
        limite = time.time() - age_min
        for racine, _, fichiers in os.walk(self.depot):
            for f in fichiers:
                if not f.endswith(".lock"):
                    continue
                p = os.path.join(racine, f)
                try:
                    if os.lstat(p).st_mtime < limite:
                        os.unlink(p)
                        retires.append(os.path.relpath(p, self.depot))
                except FileNotFoundError:
                    pass
        return retires

    def fetch(self, borne: float) -> ResultatFetch:
        r = self.lancer(["fetch", "--porcelain", "--no-tags", "--no-write-fetch-head",
                         self.url_distante(), "refs/heads/main:" + REF_SUIVI], borne=borne)
        if r.borne_atteinte:
            return ResultatFetch(False, False, True, "fetch borné à %gs : abandonné" % borne)
        rejete = any(l.startswith("!") for l in r.sortie.decode("utf-8", "replace").splitlines())
        if rejete:
            return ResultatFetch(False, True, False, "le serveur a reculé (avance rapide refusée)")
        if r.code != 0:
            lignes = [l.strip() for l in r.erreur.decode("utf-8", "replace").splitlines()]
            refus = [l for l in lignes if _REFUS_PORTIER.match(l)]
            if refus:
                return ResultatFetch(False, False, False, "%s (%s)" % (MESSAGE_REFUS_PORTIER, refus[0][:200]),
                                     refuse=True)
            refus_ssh = [l for l in lignes if _REFUS_SSH.match(l)]
            if refus_ssh:
                return ResultatFetch(False, False, False, "%s (%s : appareil révoqué ou clé inconnue de l'hôte)"
                                     % (MESSAGE_REFUS_SSH, refus_ssh[0][:200]), refuse=True)
            return ResultatFetch(False, False, False, "fetch en échec (code %d) : %s" % (r.code, _court(r.erreur)))
        return ResultatFetch(True, False, False, "")

    def resoudre(self, ref: str = REF_SUIVI) -> Optional[str]:
        r = self.lancer(["rev-parse", "--verify", "--quiet", ref + "^{commit}"], borne=30)
        sha = r.sortie.decode().strip()
        return sha if r.ok and _SHA.fullmatch(sha) else None

    def blob(self, commit: str, chemin: str) -> Optional[str]:
        r = self.lancer(["rev-parse", "--verify", "--quiet", "%s:%s" % (commit, chemin)], borne=30)
        sha = r.sortie.decode().strip()
        return sha if r.ok and _SHA.fullmatch(sha) else None

    def lire(self, sha: str) -> bytes:
        if not _SHA.fullmatch(sha or ""):
            raise ErreurCoffre(INTEGRITE, "empreinte invalide")
        r = self.lancer(["cat-file", "blob", sha], borne=30)
        if not r.ok:
            raise ErreurCoffre(INTEGRITE, "objet %s introuvable dans le clone" % sha[:12])
        if empreinte_blob(r.sortie) != sha:  # un clone altéré ne passe pas pour sain
            raise ErreurCoffre(INTEGRITE, "objet %s altéré dans le clone" % sha[:12])
        return r.sortie

    def objet_existe(self, sha: str) -> bool:
        return self.lancer(["cat-file", "-e", sha], borne=30).code == 0

    def ecrire_objet(self, contenu: bytes) -> str:
        sha = self._sortie(["hash-object", "-w", "--stdin"], entree=contenu).strip()
        if sha != empreinte_blob(contenu):
            raise ErreurCoffre(INTEGRITE, "hash-object incohérent")
        return sha

    def est_ancetre(self, a: str, b: str) -> bool:
        return self.lancer(["merge-base", "--is-ancestor", a, b], borne=30).code == 0

    def historique(self, commit: str, chemin: str) -> List[Enregistrement]:
        """Ce que chaque commit a fait à `chemin`, du plus récent au plus ancien."""
        t = self._sortie(["log", "--format=commit %H", "--raw", "--no-abbrev", "--no-renames",
                          commit, "--", chemin])
        return [e for e in _analyser_raw(t.splitlines()) if e.chemin == chemin]

    def journal(self, commit: str, prefixes: Sequence[str], limite: int) -> Tuple[List[Enregistrement], Dict[str, str]]:
        """Ce que les `limite` derniers commits ont fait sous `prefixes`, du plus récent au plus ancien,
        et la date (RFC 3339) de chaque commit. Le journal de Coffre.app (journal.py)."""
        t = self._sortie(["log", "-n", str(limite), "--format=commit %H", "--raw", "--no-abbrev", "--no-renames",
                          commit, "--"] + list(prefixes))
        dates: Dict[str, str] = {}
        for ligne in self._sortie(["log", "-n", str(limite), "--format=%H %cI", commit, "--"]
                                  + list(prefixes)).splitlines():
            sha, _, date = ligne.partition(" ")
            if sha:
                dates[sha] = date.strip()
        return _analyser_raw(t.splitlines()), dates

    def diff_commit(self, commit: str) -> List[Enregistrement]:
        t = self._sortie(["diff-tree", "--root", "-r", "--no-renames", "--no-abbrev", "--no-commit-id",
                          commit])
        return _analyser_raw(t.splitlines(), commit)

    def changements(self, avant: str, apres: str, prefixes: Sequence[str]) -> List[Enregistrement]:
        t = self._sortie(["diff-tree", "-r", "--no-renames", "--no-abbrev", avant, apres, "--"]
                         + list(prefixes))
        return _analyser_raw(t.splitlines(), apres)

    def arbre(self, commit: str, prefixes: Sequence[str]) -> Dict[str, str]:
        t = self._sortie(["ls-tree", "-r", commit, "--"] + list(prefixes))
        sortie = {}
        for ligne in t.splitlines():
            meta, _, chemin = ligne.partition("\t")
            morceaux = meta.split()
            if len(morceaux) == 3 and morceaux[1] == "blob":
                sortie[chemin] = morceaux[2]
        return sortie


def _court(erreur: bytes) -> str:
    """La ligne qui DIT la cause (`fatal:`/`error:`), sinon la dernière ; bornée."""
    t = [l.strip() for l in erreur.decode("utf-8", "replace").splitlines() if l.strip()]
    for l in t:
        if l.startswith(("fatal:", "error:")):
            return l[:200]
    return t[-1][:200] if t else "sans message"
