"""Doublure du service du coffre (agent A) — pour les bancs de la CLI, en mode DOUBLURE.

C'est une RÉPLIQUE INDÉPENDANTE de docs/API.md, écrite sans importer une ligne du service : c'est
ce qui donne un sens à la comparaison des deux modes (outillage.py) — un écart réel ↔ doublure
désigne soit la doublure, soit le service. Là où le contrat se tait, elle suit le service réel
(service/coffre_service : regles.py, metier.py, api.py, admin.py), et le DIT ci-dessous.

Ce qu'elle tient, et que les bancs éprouvent à travers la CLI :
- identité d'appareil posée par le portier (jamais par la requête), 403 si inconnue ou inactive ;
  puis corps borné à 16 Mio (lot : 400 `lot_invalide`/`trop_grand` ; ailleurs 413) — l'ordre des
  deux gardes d'api.py ; puis le routage (404 `route_inconnue`, 405 `methode_non_admise`) ;
- validations dans l'ordre d'API.md, forme (400) → taille (413) → lot (400) → destinataires (409)
  → en-tête age (400) → version (409) → magasin (409). Ce que le contrat ne tranche pas, pris du
  service réel : les étapes 1-2 PAR opération, dans l'ordre, puis l'étape 3 sur le lot entier,
  puis les étapes 4 à 7 PAR opération, dans l'ordre (le premier refus nomme son opération) ;
  dans une opération `put` : cible → `version_attendue` → `destinataires_version` → `age_b64`
  (chaîne, longueur base64 bornée AVANT tout décodage ⇒ 413, base64 standard et canonique, puis
  ≤ 64 Kio) ; JSON strict (une clé en double est refusée) ; un corps PUT/DELETE ne porte QUE ses
  clés (`magasin`, `id` ou `op` dans le corps sont refusés, jamais écrasés par la route) ;
- `destinataires_perimes.actuel` vaut `"absent"` quand le magasin n'a pas de liste (convention
  de `version_actuelle`) ; `lot_invalide`/`doublon` porte TOUJOURS `operation` : la seconde
  occurrence de l'id, les ids pris dans l'ordre de leur première apparition ;
- l'arbre de la tête est VALIDÉ à chaque lecture (`/v1/etat`, écritures) : chemins de FORMAT § 1
  seulement, blobs 100644, un id dans un seul magasin — sinon 500 `etat_invalide` ;
- écriture par la plomberie git : index TEMPORAIRE, commit-tree, `update-ref <neuf> <ancien>`
  (CAS), sous `flock` ; messages de commit sans aucun nom ; auteur = l'appareil ; mêmes octets ⇒
  aucun nouveau commit ; une erreur git ⇒ 500 `git`, toute autre exception ⇒ 500 `interne`.

Ce qu'elle ne tient PAS (simplifications ASSUMÉES, aucune n'est observable par la CLI) :
- le journal est MINIMAL (API.md § 5, `journal/AAAA-MM.jsonl` dans le dépôt de la doublure, hors de l'arbre git) :
  les écritures acceptées (un événement par opération, `ok` ou `inchange`), les refus d'écriture (forme, version,
  magasin… : la cible n'y figure que si elle a passé sa forme ; un lot nomme l'opération fautive), le refus
  d'identité (`appareil_refuse`), la borne de corps, et la publication des clés (`cles`, `registre`,
  `transition`). Ne sont PAS journalisés, comme dans le réel : les 404/405 du routage et les lectures. Absents ici :
  la capacité `journal` (tout appareil actif a toutes les capacités, comme au format 1), `lecture`/`capacite_refusee`,
  `verrou_indisponible` et `reference_concurrente` (aucune attente de verrou bornée). `GET /v1/journal` lit ce
  fichier comme le réel (`ts` ≥ `depuis`, dans l'ordre, 413 au-delà de 200 000 événements). La parité des
  événements est tenue par `test_parite_doublure.test_journal_memes_evenements` ;
- l'en-tête age n'est contrôlé que dans sa STRUCTURE (1ʳᵉ ligne, types et nombre de stanzas,
  ligne `---`), pas dans sa grammaire complète (tailles d'arguments, corps de 32 octets, MAC,
  charge ≥ 32 octets : service/coffre_service/age.py) — la CLI n'envoie que la sortie d'`age` (Go),
  et les fichiers forgés des bancs passent par `commit_serveur`, jamais par l'API ;
- une liste de destinataires illisible n'est pas refusée (le réel : 500 `destinataires_illisibles`,
  et `ecrire-cles` la refuse en 2 : ligne hors forme Bech32, destinataire en double, ssh, pq…) ;
- l'attente du verrou n'est pas bornée (le réel : 500 `verrou_indisponible`), et une branche
  déplacée hors verrou n'est pas rejouée (le réel : une relecture, puis 500 `reference_concurrente`).

`publier_cles` est la doublure de `coffre-service ecrire-cles --appareil <n>` (admin.py) : mêmes
formes, mêmes refus, mêmes codes de sortie (2 : entrée refusée, 1 : état refusé, 3 : git).
"""
from __future__ import annotations

import base64
import binascii
import contextlib
import fcntl
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import traceback
from datetime import datetime, timezone
from typing import Dict, Iterable, List, Optional, Sequence, Tuple
from urllib.parse import parse_qsl

MAGASINS = ("perso", "infra", "serveur")
ID = re.compile(r"[0-9a-f]{32}")
SHA = re.compile(r"[0-9a-f]{40}")
APPAREIL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,30}[a-z0-9])?")
ENTREE = re.compile(r"(perso|infra|serveur)/([0-9a-f]{2})/([0-9a-f]{32})\.age")
ZERO = "0" * 40
TAILLE_MAX = 64 * 1024
B64_MAX = 4 * ((TAILLE_MAX + 2) // 3)  # la longueur base64 d'un fichier de 64 Kio : bornée AVANT décodage
OPS_MAX = 1000
CORPS_MAX = 16 * 1024 * 1024
CLE_SECRET = "cles/secret.age"
CHEMINS_CLES = ("cles/perso.age", CLE_SECRET, "perso/.age-recipients", "infra/.age-recipients",
                "serveur/.age-recipients")
# FORMAT § 11 / API § 7.3 : les fichiers d'autorité, que `ecrire-cles` accepte en plus des cinq de clés V1.
CHEMIN_AUTORITES = "cles/autorites.json"
CHEMIN_REGISTRE = "cles/registre.json"
CHEMIN_REGISTRE_SIG = "cles/registre.json.sig"
CHEMINS_AUTORITE = (CHEMIN_AUTORITES, CHEMIN_REGISTRE, CHEMIN_REGISTRE_SIG)
# FORMAT § 12 / API § 2 : `cles/site.age` (k_site d'un appareil sans enclave). Hors des cinq de V1 : présence
# CONDITIONNELLE (un dépôt d'avant la cérémonie reste sain), jamais retiré, rechiffré avec la liste perso.
CHEMIN_SITE = "cles/site.age"
RX_TRANSITION = re.compile(r"cles/transitions/([1-9][0-9]{0,8})\.json(\.sig)?")
BORNES_AUTORITE = {CHEMIN_AUTORITES: 4 * 1024, CHEMIN_REGISTRE: 64 * 1024}
BORNE_TRANSITION = 16 * 1024
BORNE_SIGNATURE = 16 * 1024
DEBUT_SIGNATURE = b"-----BEGIN SSH SIGNATURE-----\n"
FIN_SIGNATURE = b"-----END SSH SIGNATURE-----\n"


class Refus(Exception):
    def __init__(self, statut: int, corps: Dict) -> None:
        super().__init__(corps)
        self.statut, self.corps = statut, corps
        self.deja_journalise = False  # `_ecrire` journalise SES refus (cible = l'opération fautive), l'entrée les autres


class RefusAdmin(Exception):
    """Refus de l'opération d'administration ; `code` = code de sortie (comme admin.ErreurAdmin)."""

    def __init__(self, message: str, code: int) -> None:
        super().__init__(message)
        self.code = code


class ErreurGit(RuntimeError):
    pass


class EtatInvalide(RuntimeError):
    pass


def chemin(magasin: str, id_: str) -> str:
    return "%s/%s/%s.age" % (magasin, id_[:2], id_)


def _classer(c: str) -> Optional[Tuple[str, ...]]:
    m = ENTREE.fullmatch(c)
    if m and m.group(2) == m.group(3)[:2]:
        return ("entree", m.group(1), m.group(3))
    if c in CHEMINS_CLES or c == CHEMIN_SITE:
        return ("admin", c)
    # Comme depot.classer du service (FORMAT § 11) : sans ce cas, le premier arbre portant une chaîne d'autorités
    # rendait TOUT le dépôt « hors FORMAT » (lectures, écritures et publication en 500).
    if c in CHEMINS_AUTORITE or RX_TRANSITION.fullmatch(c):
        return ("autorite", c)
    return None


def maintenant() -> datetime:
    return datetime.now(timezone.utc)


def horodatage(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ" % (t.microsecond // 1000)


def _evenement(t: datetime, appareil: Optional[str], action: str, magasin: Optional[str] = None,
               id_: Optional[str] = None, version: Optional[str] = None, commit: Optional[str] = None,
               statut: str = "ok") -> Dict[str, Optional[str]]:
    """Un événement de journal (API § 5). JAMAIS un nom ni un contenu : un appareil hors forme, une cible hors forme
    ne sont pas écrits (None) — un « id » hors forme peut être un nom de site."""
    return {"ts": horodatage(t),
            "appareil": appareil if isinstance(appareil, str) and APPAREIL.fullmatch(appareil) else None,
            "action": action,
            "magasin": magasin if magasin in MAGASINS else None,
            "id8": id_[:8] if isinstance(id_, str) and ID.fullmatch(id_) else None,
            "version": version, "commit": commit, "statut": statut}


class Journal:
    """`journal/AAAA-MM.jsonl`, une ligne JSON par événement, ajoutée en `O_APPEND` sous `flock` (chaque appel du
    faux ssh est un PROCESSUS : le fichier est la seule mémoire commune)."""

    def __init__(self, dossier: str) -> None:
        self.dossier = dossier

    def ecrire(self, evenements: Iterable[Dict[str, Optional[str]]]) -> None:
        par_mois: Dict[str, List[str]] = {}
        for e in evenements:
            par_mois.setdefault(e["ts"][:7], []).append(json.dumps(e, separators=(",", ":"), ensure_ascii=True) + "\n")
        for mois, lignes in par_mois.items():
            os.makedirs(self.dossier, mode=0o700, exist_ok=True)
            fd = os.open(os.path.join(self.dossier, mois + ".jsonl"), os.O_RDWR | os.O_APPEND | os.O_CREAT, 0o600)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
                os.write(fd, "".join(lignes).encode("ascii"))
            finally:
                os.close(fd)

    def ecrire_sans_echouer(self, evenements: Iterable[Dict[str, Optional[str]]]) -> None:
        """Comme le réel après un commit acquitté : un journal qui échoue est DIT sur stderr, jamais une erreur."""
        try:
            self.ecrire(evenements)
        except Exception as e:  # noqa: BLE001
            sys.stderr.write("doublure : JOURNAL NON ÉCRIT (%s)\n" % type(e).__name__)

    def lire(self, depuis: datetime, limite: int) -> Tuple[List[Dict], bool]:
        seuil = horodatage(depuis)
        sortie: List[Dict] = []
        if not os.path.isdir(self.dossier):
            return sortie, False
        for nom in sorted(os.listdir(self.dossier)):
            if not re.fullmatch(r"\d{4}-\d{2}\.jsonl", nom) or nom[:7] < seuil[:7]:
                continue
            with open(os.path.join(self.dossier, nom), encoding="ascii", errors="replace") as f:
                for ligne in f:
                    try:
                        e = json.loads(ligne)
                    except ValueError:
                        continue  # une ligne coupée : sautée, comme le réel
                    if isinstance(e, dict) and isinstance(e.get("ts"), str) and e["ts"] >= seuil:
                        if len(sortie) >= limite:
                            return sortie, True
                        sortie.append(e)
        return sortie, False


class Depot:
    def __init__(self, chemin_depot: str, git: str = "/usr/bin/git") -> None:
        self.chemin = chemin_depot
        self.git_bin = git
        self.journal = Journal(os.path.join(chemin_depot, "journal"))

    def git(self, *args: str, entree: Optional[bytes] = None, env: Optional[Dict[str, str]] = None,
            verifier: bool = True) -> bytes:
        e = {"PATH": "/usr/bin:/bin", "HOME": self.chemin, "GIT_CONFIG_NOSYSTEM": "1",
             "GIT_CONFIG_GLOBAL": "/dev/null", "LANG": "C", "LC_ALL": "C"}
        if env:
            e.update(env)
        r = subprocess.run([self.git_bin, "--git-dir=" + self.chemin, "-c", "core.hooksPath=/dev/null"] + list(args),
                           input=entree, capture_output=True, env=e)
        if verifier and r.returncode != 0:
            raise ErreurGit("git %s : %s" % (args[0], r.stderr.decode(errors="replace").strip()))
        return r.stdout

    def tete(self) -> Optional[str]:
        s = self.git("rev-parse", "--verify", "--quiet", "refs/heads/main", verifier=False).decode().strip()
        return s or None

    def blob(self, commit: Optional[str], c: str) -> Optional[str]:
        if commit is None:
            return None
        s = self.git("rev-parse", "--verify", "--quiet", "%s:%s" % (commit, c), verifier=False).decode().strip()
        return s or None

    def lire(self, sha: str) -> bytes:
        return self.git("cat-file", "blob", sha)

    def fichiers(self, commit: Optional[str]) -> Dict[str, str]:
        """L'arbre de `commit`, VALIDÉ comme le fait le service (depot.lister + verifier_arbre)."""
        if commit is None:
            return {}
        fichiers: Dict[str, str] = {}
        ou: Dict[str, str] = {}
        for entree in self.git("ls-tree", "-r", "-z", "--full-tree", commit).split(b"\0"):
            if not entree:
                continue
            meta, _, c = entree.partition(b"\t")
            mode, genre, sha = meta.decode("ascii").split(" ")
            c = c.decode("utf-8", "surrogateescape")
            classe = _classer(c)
            if mode != "100644" or genre != "blob" or classe is None:
                raise EtatInvalide("arbre hors FORMAT § 1")
            if classe[0] == "entree":
                if classe[2] in ou:
                    raise EtatInvalide("un id dans deux magasins")
                ou[classe[2]] = classe[1]
            fichiers[c] = sha
        return fichiers

    @contextlib.contextmanager
    def verrou(self):
        fd = os.open(os.path.join(self.chemin, "coffre.lock"), os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)

    def ecrire_commit(self, changements: Dict[str, Optional[bytes]], message: str, appareil: str,
                      ancien: Optional[str]) -> Tuple[str, Dict[str, Optional[str]]]:
        """Plomberie : blobs → index temporaire → arbre → commit → update-ref CAS. Aucune règle :
        les bancs s'en servent aussi pour ce qu'un serveur COMPROMIS peut écrire (`commit_serveur`)."""
        versions: Dict[str, Optional[str]] = {}
        fd, index = tempfile.mkstemp(prefix="index-", dir=self.chemin)
        os.close(fd)
        os.unlink(index)
        env = {"GIT_INDEX_FILE": index}
        try:
            if ancien:
                self.git("read-tree", ancien, env=env)
            else:
                self.git("read-tree", "--empty", env=env)
            lignes = []
            for c, contenu in sorted(changements.items()):
                if contenu is None:
                    lignes.append("0 %s\t%s" % (ZERO, c))  # mode 0 : retrait (dépôt nu, sans arbre de travail)
                    versions[c] = None
                else:
                    sha = self.git("hash-object", "-w", "--stdin", entree=contenu).decode().strip()
                    lignes.append("100644 %s\t%s" % (sha, c))
                    versions[c] = sha
            self.git("update-index", "--index-info", entree=("\n".join(lignes) + "\n").encode(), env=env)
            arbre = self.git("write-tree", env=env).decode().strip()
        finally:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(index)
        if ancien and arbre == self.git("rev-parse", ancien + "^{tree}").decode().strip():
            return ancien, versions  # mêmes octets : aucun nouveau commit, la tête est rendue
        date = "%d +0000" % int(time.time())
        ident = {"GIT_AUTHOR_NAME": appareil, "GIT_AUTHOR_EMAIL": "%s@coffre.invalid" % appareil,
                 "GIT_COMMITTER_NAME": appareil, "GIT_COMMITTER_EMAIL": "%s@coffre.invalid" % appareil,
                 "GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date}
        args = ["commit-tree", arbre, "-m", message] + (["-p", ancien] if ancien else [])
        neuf = self.git(*args, env=ident).decode().strip()
        self.git("update-ref", "refs/heads/main", neuf, ancien or ZERO)
        return neuf, versions


# ── en-tête age et destinataires : STRUCTURE seulement (cf. la docstring) ───────────────────

def _types_stanzas(blob: bytes) -> List[str]:
    lignes = blob.split(b"\n")
    if not lignes or lignes[0] != b"age-encryption.org/v1":
        raise ValueError("en-tête")
    types = []
    for l in lignes[1:]:
        if l.startswith(b"-> "):
            types.append(l[3:].split(b" ", 1)[0].decode("ascii", "replace"))
        elif l.startswith(b"--- "):
            if not types:
                raise ValueError("aucune stanza")
            return types
    raise ValueError("pas de ligne ---")


def _types_attendus(recipients: bytes) -> List[str]:
    types = []
    for l in recipients.decode("utf-8", "replace").splitlines():
        s = l.strip()
        if not s or s.startswith("#"):
            continue
        types.append("p256tag" if s.startswith("age1tag1") else "X25519")
    return types


# ── formes (étapes 1 et 2) ───────────────────────────────────────────────────────────────────

def _invalide() -> Refus:
    return Refus(400, {"erreur": "requete_invalide"})


def _json_strict(corps: bytes) -> object:
    def sans_doublon(paires):
        d = {}
        for k, v in paires:
            if k in d:
                raise ValueError("clé en double")
            d[k] = v
        return d
    try:
        return json.loads(corps.decode("utf-8"), object_pairs_hook=sans_doublon)
    except (UnicodeDecodeError, ValueError):
        raise _invalide() from None


def _cles(d: object, cles: Sequence[str]) -> Dict:
    if not isinstance(d, dict) or set(d) != set(cles):
        raise _invalide()
    return d


def _cible(magasin: object, id_: object) -> None:
    if not isinstance(magasin, str) or magasin not in MAGASINS or not isinstance(id_, str) or not ID.fullmatch(id_):
        raise _invalide()


def _version(v: object, absent_admis: bool) -> str:
    if isinstance(v, str) and (SHA.fullmatch(v) or (absent_admis and v == "absent")):
        return v
    raise _invalide()


def _age(v: object) -> bytes:
    if not isinstance(v, str):
        raise _invalide()
    if len(v) > B64_MAX:
        raise Refus(413, {"erreur": "trop_grand"})
    try:
        brut = base64.b64decode(v.encode("ascii"), validate=True)
    except (UnicodeEncodeError, binascii.Error, ValueError):
        raise Refus(400, {"erreur": "age_invalide", "detail": "age_b64 : base64 standard attendu"}) from None
    if base64.b64encode(brut).decode("ascii") != v:
        raise Refus(400, {"erreur": "age_invalide", "detail": "age_b64 : base64 non canonique"})
    if len(brut) > TAILLE_MAX:
        raise Refus(413, {"erreur": "trop_grand"})
    return brut


def _put(magasin: object, id_: object, corps: object) -> Dict:
    _cible(magasin, id_)
    d = _cles(corps, ("age_b64", "version_attendue", "destinataires_version"))
    version = _version(d["version_attendue"], absent_admis=True)
    destinataires = _version(d["destinataires_version"], absent_admis=False)
    return {"op": "put", "magasin": magasin, "id": id_, "version_attendue": version,
            "destinataires_version": destinataires, "age": _age(d["age_b64"])}


def _delete(magasin: object, id_: object, corps: object) -> Dict:
    _cible(magasin, id_)
    d = _cles(corps, ("version_attendue",))
    return {"op": "delete", "magasin": magasin, "id": id_,
            "version_attendue": _version(d["version_attendue"], absent_admis=False)}


def _lot(corps: object) -> List[Dict]:
    brutes = _cles(corps, ("operations",))["operations"]
    if not isinstance(brutes, list):
        raise _invalide()
    if not brutes:
        raise Refus(400, {"erreur": "lot_invalide", "detail": "vide"})
    if len(brutes) > OPS_MAX:
        raise Refus(400, {"erreur": "lot_invalide", "detail": "trop_d_operations"})
    ops = []
    for i, o in enumerate(brutes):
        try:
            if not isinstance(o, dict) or o.get("op") not in ("put", "delete"):
                raise _invalide()
            if o["op"] == "put":
                _cles(o, ("op", "magasin", "id", "age_b64", "version_attendue", "destinataires_version"))
                ops.append(_put(o["magasin"], o["id"], {k: o[k] for k in ("age_b64", "version_attendue",
                                                                            "destinataires_version")}))
            else:
                _cles(o, ("op", "magasin", "id", "version_attendue"))
                ops.append(_delete(o["magasin"], o["id"], {"version_attendue": o["version_attendue"]}))
        except Refus as r:
            r.corps["operation"] = i
            raise
    # 3. LOT : un id au plus une fois, sauf le couple {delete A, put B} du même id (déplacement).
    par_id: Dict[str, List[int]] = {}
    for i, op in enumerate(ops):
        par_id.setdefault(op["id"], []).append(i)
    for indices in par_id.values():
        if len(indices) == 1:
            continue
        paire = [ops[i] for i in indices]
        deplacement = (len(paire) == 2 and {p["op"] for p in paire} == {"put", "delete"}
                       and paire[0]["magasin"] != paire[1]["magasin"])
        if not deplacement:
            raise Refus(400, {"erreur": "lot_invalide", "detail": "doublon", "operation": indices[1]})
    return ops


# ── étapes 4 à 7, sous le verrou, PAR opération ──────────────────────────────────────────────

def _planifier(depot: Depot, ops: List[Dict], fichiers: Dict[str, str], en_lot: bool) -> Dict[str, Optional[bytes]]:
    retires = {chemin(op["magasin"], op["id"]) for op in ops if op["op"] == "delete"}
    attendus: Dict[str, List[str]] = {}
    changements: Dict[str, Optional[bytes]] = {}
    for i, op in enumerate(ops):
        try:
            c = chemin(op["magasin"], op["id"])
            if op["op"] == "put":
                actuel = fichiers.get("%s/.age-recipients" % op["magasin"])
                if actuel != op["destinataires_version"]:
                    raise Refus(409, {"erreur": "destinataires_perimes", "actuel": actuel or "absent"})
                if actuel not in attendus:
                    attendus[actuel] = sorted(_types_attendus(depot.lire(actuel)))
                try:
                    if sorted(_types_stanzas(op["age"])) != attendus[actuel]:
                        raise ValueError("stanzas")
                except ValueError:
                    raise Refus(400, {"erreur": "age_invalide", "detail": "stanzas"}) from None
            version = fichiers.get(c) or "absent"
            if version != op["version_attendue"]:
                raise Refus(409, {"erreur": "version", "version_actuelle": version})
            if op["op"] == "put":
                for m in MAGASINS:
                    if m != op["magasin"] and chemin(m, op["id"]) in fichiers and chemin(m, op["id"]) not in retires:
                        raise Refus(409, {"erreur": "magasin", "magasin_existant": m})
                changements[c] = op["age"]
            else:
                changements[c] = None
        except Refus as r:
            if en_lot:
                r.corps["operation"] = i
            raise
    return changements


def _message(ops: List[Dict], en_lot: bool) -> str:
    if not en_lot:
        op = ops[0]
        return "coffre/v1 %s %s/%s" % ("ecrire" if op["op"] == "put" else "supprimer", op["magasin"], op["id"][:8])
    ecritures = [o for o in ops if o["op"] == "put"]
    if len(ops) == 2 and len(ecritures) == 1 and ecritures[0]["version_attendue"] == "absent":
        return "coffre/v1 deplacer %s/%s" % (ecritures[0]["magasin"], ecritures[0]["id"][:8])
    return "coffre/v1 lot %d op" % len(ops)


def _action(op: Dict) -> str:
    return "ecrire" if op["op"] == "put" else "supprimer"


def _code_500(e: BaseException) -> str:
    return "etat_invalide" if isinstance(e, EtatInvalide) else "git" if isinstance(e, ErreurGit) else "interne"


def _ecrire(depot: Depot, appareil: str, ops: List[Dict], en_lot: bool,
            evenements: List[Dict[str, Optional[str]]]) -> Tuple[int, Dict]:
    """Écrit sous le verrou ET journalise, comme metier.ecrire : un événement PAR opération sur un succès (`ok`, ou
    `inchange` si les mêmes octets ne font aucun commit) ; sur un refus, UN événement — l'action du lot, ou celle de
    l'opération seule, avec la cible de l'opération FAUTIVE (un lot ne dit pas « toutes »)."""
    try:
        with depot.verrou():
            tete = depot.tete()
            t = maintenant()  # SOUS le verrou : la date du journal suit l'ordre des commits
            changements = _planifier(depot, ops, depot.fichiers(tete), en_lot)
            commit, versions = depot.ecrire_commit(changements, _message(ops, en_lot), appareil, tete)
    except Refus as r:
        fautive = ops[r.corps["operation"]] if en_lot else ops[0]
        evenements.append(_evenement(maintenant(), appareil, "lot" if en_lot else _action(ops[0]), fautive["magasin"],
                                     fautive["id"], statut=r.corps["erreur"]))
        r.deja_journalise = True
        raise
    except Exception as e:  # noqa: BLE001 — traiter() en fait un 500 NOMMÉ ; ici, sa trace dans le journal
        cible = None if en_lot else ops[0]
        evenements.append(_evenement(maintenant(), appareil, "lot" if en_lot else _action(ops[0]),
                                     cible["magasin"] if cible else None, cible["id"] if cible else None,
                                     statut=_code_500(e)))
        raise
    statut = "inchange" if commit == tete else "ok"
    evenements.extend(_evenement(t, appareil, _action(op), op["magasin"], op["id"],
                                 versions.get(chemin(op["magasin"], op["id"])), commit, statut) for op in ops)
    if en_lot:
        return 200, {"commit": commit,
                     "versions": {"%s/%s" % (op["magasin"], op["id"]): versions[chemin(op["magasin"], op["id"])]
                                  for op in ops}}
    op = ops[0]
    if op["op"] == "delete":
        return 200, {"commit": commit}
    return (201 if op["version_attendue"] == "absent" else 200), {"version": versions[chemin(op["magasin"], op["id"])],
                                                                   "commit": commit}


# ── lectures ─────────────────────────────────────────────────────────────────────────────────

def _etat(depot: Depot) -> Tuple[int, Dict]:
    tete = depot.tete()
    compte = {m: 0 for m in MAGASINS}
    for c in depot.fichiers(tete):
        classe = _classer(c)
        if classe and classe[0] == "entree":
            compte[classe[1]] += 1
    return 200, {"tete": tete, "compte": compte}


JOURNAL_LIMITE = 200_000  # metier.lire_journal : au-delà, 413 — jamais une liste coupée en silence


def _journal(depot: Depot, route: str) -> Tuple[int, Dict]:
    """Paramètres lus comme Starlette (`+` devient une espace, `%2B` un plus) ; `depuis` UNIQUE, seul
    paramètre, date ISO 8601 AVEC fuseau. Le 3.11 du service lit `Z` ; le 3.9 d'ici non : traduit."""
    _, _, requete = route.partition("?")
    paires = parse_qsl(requete, keep_blank_values=True)
    valeurs = [v for k, v in paires if k == "depuis"]
    if len(valeurs) != 1 or {k for k, _ in paires} != {"depuis"} or not valeurs[0]:
        return 400, {"erreur": "requete_invalide"}
    brut = valeurs[0][:-1] + "+00:00" if valeurs[0].endswith("Z") else valeurs[0]
    try:
        depuis = datetime.fromisoformat(brut)
    except ValueError:
        return 400, {"erreur": "requete_invalide"}
    if depuis.tzinfo is None:
        return 400, {"erreur": "requete_invalide"}
    evenements, tronque = depot.journal.lire(depuis, JOURNAL_LIMITE)
    if tronque:
        return 413, {"erreur": "trop_grand"}
    return 200, {"evenements": evenements}


# ── l'entrée : ce que feraient le portier, api.py et metier.py ──────────────────────────────

def _action_de(methode: str, chemin_seul: str) -> str:
    """api._action_de : l'action d'un refus qui n'a pas de métier derrière lui (identité, borne de corps)."""
    if chemin_seul == "/v1/lots":
        return "lot"
    return {"PUT": "ecrire", "DELETE": "supprimer"}.get(methode, "lecture")


def traiter(depot: Depot, appareil: str, actifs: List[str], methode: str, route: str,
            corps_brut: bytes) -> Tuple[int, Dict]:
    """Une requête ; ses événements de journal sont écrits À LA FIN, qu'elle réussisse ou refuse."""
    evenements: List[Dict[str, Optional[str]]] = []
    try:
        return _traiter(depot, appareil, actifs, methode, route, corps_brut, evenements)
    finally:
        depot.journal.ecrire_sans_echouer(evenements)


def _traiter(depot: Depot, appareil: str, actifs: List[str], methode: str, route: str, corps_brut: bytes,
             evenements: List[Dict[str, Optional[str]]]) -> Tuple[int, Dict]:
    chemin_seul = route.split("?", 1)[0]
    action = _action_de(methode, chemin_seul)
    if appareil not in actifs:
        evenements.append(_evenement(maintenant(), appareil, action, statut="appareil_refuse"))
        return 403, {"erreur": "appareil_refuse"}
    if len(corps_brut) > CORPS_MAX:  # BorneCorps, AVANT le routage
        refus = {"erreur": "lot_invalide", "detail": "trop_grand"} if chemin_seul == "/v1/lots" \
            else {"erreur": "trop_grand"}
        evenements.append(_evenement(maintenant(), appareil, action, statut=refus["erreur"]))
        return (400 if chemin_seul == "/v1/lots" else 413), refus
    cible: Tuple[Optional[str], Optional[str]] = (None, None)  # celle d'un refus DE FORME : seulement si elle a passé sa forme
    try:
        if chemin_seul in ("/v1/etat", "/v1/journal"):
            if methode != "GET":
                return 405, {"erreur": "methode_non_admise"}
            return _etat(depot) if chemin_seul == "/v1/etat" else _journal(depot, route)
        m = re.fullmatch(r"/v1/entrees/([^/]+)/([^/]+)", chemin_seul)
        if m and methode in ("PUT", "DELETE"):
            if m.group(1) in MAGASINS and ID.fullmatch(m.group(2)):
                cible = (m.group(1), m.group(2))
            corps = _json_strict(corps_brut)
            op = (_put if methode == "PUT" else _delete)(m.group(1), m.group(2), corps)
            return _ecrire(depot, appareil, [op], False, evenements)
        if chemin_seul == "/v1/lots":
            if methode != "POST":
                return 405, {"erreur": "methode_non_admise"}
            return _ecrire(depot, appareil, _lot(_json_strict(corps_brut)), True, evenements)
        if m:
            return 405, {"erreur": "methode_non_admise"}
        return 404, {"erreur": "route_inconnue"}
    except Refus as r:
        if not r.deja_journalise:  # un refus de FORME : l'action de la route, la cible de la route si elle est saine
            evenements.append(_evenement(maintenant(), appareil, action, cible[0], cible[1], statut=r.corps["erreur"]))
        return r.statut, r.corps
    except (EtatInvalide, ErreurGit, Exception) as e:  # noqa: BLE001 — comme le réel : un 500 NOMMÉ
        # … et, comme le réel, la cause sur stderr (jamais dans la réponse) : un défaut de la
        # doublure ne doit pas se déguiser en refus muet.
        sys.stderr.write("doublure : %s\n" % traceback.format_exc()[-1500:])
        return 500, {"erreur": "etat_invalide" if isinstance(e, EtatInvalide) else
                     "git" if isinstance(e, ErreurGit) else "interne"}


# ── l'opération d'administration (cérémonie) ─────────────────────────────────────────────────

def _decoder_admin(contenu_b64: object) -> bytes:
    if not isinstance(contenu_b64, str):
        raise RefusAdmin("contenu_b64 : une chaîne base64 attendue", 2)
    try:
        brut = base64.b64decode(contenu_b64.encode("ascii"), validate=True)
    except (UnicodeEncodeError, binascii.Error, ValueError):
        raise RefusAdmin("contenu_b64 : base64 standard attendu", 2) from None
    if base64.b64encode(brut).decode("ascii") != contenu_b64:
        raise RefusAdmin("contenu_b64 : base64 non canonique", 2)
    if len(brut) > TAILLE_MAX:
        raise RefusAdmin("fichier de plus de %d octets" % TAILLE_MAX, 2)
    return brut


def _partenaire_signature(chemin: str) -> Optional[str]:
    """Le fichier qui va PAR PAIRE avec `chemin` (registre ou transition ↔ sa signature), sinon None."""
    if chemin.endswith(".sig"):
        return chemin[:-4]
    if chemin == CHEMIN_REGISTRE or RX_TRANSITION.fullmatch(chemin):
        return chemin + ".sig"
    return None


def _forme_autorite(chemin: str, contenu: bytes) -> None:
    """La FORME d'un fichier d'autorité (jamais sa signature : le service n'en vérifie aucune)."""
    if chemin.endswith(".sig"):
        if len(contenu) > BORNE_SIGNATURE:
            raise RefusAdmin("%s : plus de %d Kio" % (chemin, BORNE_SIGNATURE // 1024), 2)
        if not (contenu.startswith(DEBUT_SIGNATURE) and contenu.endswith(FIN_SIGNATURE) and contenu.isascii()):
            raise RefusAdmin("%s : enveloppe SSHSIG armée attendue" % chemin, 2)
        return
    borne = BORNES_AUTORITE.get(chemin, BORNE_TRANSITION)
    if len(contenu) > borne:
        raise RefusAdmin("%s : plus de %d Kio" % (chemin, borne // 1024), 2)
    try:
        objet = json.loads(contenu.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise RefusAdmin("%s : JSON illisible" % chemin, 2) from None
    if not isinstance(objet, dict):
        raise RefusAdmin("%s : un objet JSON attendu" % chemin, 2)


def publier_cles(depot: Depot, entree: bytes, appareil: str, actifs: Sequence[str]) -> Dict:
    """Doublure de `coffre-service ecrire-cles --appareil <n>` (service/coffre_service/admin.py) :
    {"fichiers": {<chemin>: {"contenu_b64", "version_attendue"}}}, clés FERMÉES, comparaison-
    échange par fichier, les cinq fichiers présents après le lot, `infra/.age-recipients` jamais
    changé sans `cles/secret.age` rechiffré dans le même lot, et `cles/secret.age` chiffré pour
    exactement les TYPES de `infra/.age-recipients` ; un commit « coffre/v1 cles N fichier(s) ».
    FORMAT § 11 : les fichiers d'autorité n'ont que leur FORME vérifiée ; un registre ou une transition va PAR
    PAIRE avec sa signature dans le même lot ; une transition s'écrit une fois (`version_attendue` = « absent »).
    FORMAT § 12 : `cles/site.age`, s'il existe après le lot, a les stanzas de `perso/.age-recipients`, et la liste perso
    ne change pas sans lui dans le même lot."""
    if appareil not in actifs or not APPAREIL.fullmatch(appareil):
        raise RefusAdmin("appareil « %s » absent ou inactif dans appareils.json" % appareil[:40], 2)
    try:
        d = json.loads(entree.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise RefusAdmin("entrée : JSON illisible", 2) from None
    if not isinstance(d, dict) or set(d) != {"fichiers"} or not isinstance(d["fichiers"], dict) or not d["fichiers"]:
        raise RefusAdmin("entrée : {\"fichiers\": {<chemin>: {contenu_b64, version_attendue}}} attendu", 2)
    demandes: Dict[str, Tuple[bytes, str]] = {}
    for c, fiche in d["fichiers"].items():
        if c not in CHEMINS_CLES + (CHEMIN_SITE,) + CHEMINS_AUTORITE and not RX_TRANSITION.fullmatch(c):
            raise RefusAdmin("chemin non admis", 2)
        if not isinstance(fiche, dict) or set(fiche) != {"contenu_b64", "version_attendue"}:
            raise RefusAdmin("%s : {contenu_b64, version_attendue} attendu" % c, 2)
        v = fiche["version_attendue"]
        if not (isinstance(v, str) and (v == "absent" or SHA.fullmatch(v))):
            raise RefusAdmin("%s : version_attendue = « absent » ou 40 hex" % c, 2)
        if RX_TRANSITION.fullmatch(c) and v != "absent":
            raise RefusAdmin("%s : une transition s'écrit UNE fois (version_attendue = « absent »)" % c, 2)
        contenu = _decoder_admin(fiche["contenu_b64"])
        if c in CHEMINS_AUTORITE or RX_TRANSITION.fullmatch(c):
            _forme_autorite(c, contenu)
        else:
            try:
                if c.endswith(".age-recipients"):
                    if not _types_attendus(contenu):
                        raise ValueError("aucun destinataire")
                else:
                    _types_stanzas(contenu)
            except ValueError as e:
                raise RefusAdmin("%s : %s" % (c, e), 2) from None
        demandes[c] = (contenu, v)
    with depot.verrou():
        tete = depot.tete()
        avant = depot.fichiers(tete)
        for c, (_, v) in demandes.items():
            if (avant.get(c) or "absent") != v:
                raise RefusAdmin("%s : version actuelle %s, attendue %s — rien n'est écrit" % (c, avant.get(c) or "absent", v), 1)

        def apres(c: str) -> Optional[bytes]:
            if c in demandes:
                return demandes[c][0]
            return depot.lire(avant[c]) if c in avant else None

        manquants = [c for c in CHEMINS_CLES if apres(c) is None]
        if manquants:
            raise RefusAdmin("après ce lot il manquerait : %s" % ", ".join(manquants), 1)
        orphelins = [c for c in demandes if _partenaire_signature(c) and _partenaire_signature(c) not in demandes]
        if orphelins:
            raise RefusAdmin("fichier d'autorité sans son partenaire dans le MÊME lot : %s" % ", ".join(orphelins), 1)
        infra = "infra/.age-recipients"
        if infra in demandes and infra in avant and CLE_SECRET not in demandes:
            raise RefusAdmin("infra/.age-recipients change sans cles/secret.age rechiffré dans le même lot", 1)
        try:
            if sorted(_types_stanzas(apres(CLE_SECRET))) != sorted(_types_attendus(apres(infra))):
                raise ValueError("stanzas")
        except ValueError:
            raise RefusAdmin("cles/secret.age ne correspond pas à infra/.age-recipients", 1) from None
        if apres(CHEMIN_SITE) is not None:  # FORMAT § 12 : `site.age` suit la liste perso comme `secret.age` suit infra
            perso = "perso/.age-recipients"
            if perso in demandes and perso in avant and CHEMIN_SITE not in demandes:
                raise RefusAdmin("perso/.age-recipients change sans cles/site.age rechiffré dans le même lot", 1)
            try:
                if sorted(_types_stanzas(apres(CHEMIN_SITE))) != sorted(_types_attendus(apres(perso))):
                    raise ValueError("stanzas")
            except ValueError:
                raise RefusAdmin("cles/site.age ne correspond pas à perso/.age-recipients", 1) from None
        n = len(demandes)
        t = maintenant()
        commit, versions = depot.ecrire_commit({c: b for c, (b, _) in demandes.items()},
                                               "coffre/v1 cles %d fichier%s" % (n, "s" if n > 1 else ""), appareil, tete)
    # admin._action_du_chemin : transition · registre (autorités, registre, sa signature) · cles (les cinq de V1) ;
    # le magasin n'est dit que pour les `.age-recipients` (le préfixe d'un chemin de `cles/` n'est pas un magasin).
    depot.journal.ecrire_sans_echouer(
        _evenement(t, appareil,
                   "transition" if RX_TRANSITION.fullmatch(c) else "registre" if c in CHEMINS_AUTORITE else "cles",
                   c.split("/")[0] if c.split("/")[0] in MAGASINS else None, None, versions[c], commit,
                   "inchange" if commit == tete else "ok")
        for c in demandes)
    return {"commit": commit, "versions": versions}
