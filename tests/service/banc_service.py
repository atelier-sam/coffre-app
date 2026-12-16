"""Outils des bancs du service : un coffre JETABLE (dépôt, config, journal) sous tmp_path, des
fichiers age SYNTHÉTIQUES bien formés, et un client HTTP.

Rien ici ne désigne le serveur ni le vrai coffre : tous les chemins viennent de `tmp_path` (le
conftest retire en plus toute variable COFFRE_* héritée du shell). Les destinataires employés
sont les clés PUBLIQUES jetables de fixtures/destinataires.txt (produites par le vrai age).

POURQUOI DES FICHIERS AGE SYNTHÉTIQUES : le service ne déchiffre jamais — il lit la grammaire de
l'en-tête et la longueur de la charge. Un fichier dont les octets « chiffrés » sont de l'aléa
mais dont la GRAMMAIRE est celle d'age lui est indiscernable d'un vrai, et se fabrique à la
demande (tel nombre, tel type de stanza, telle taille). Le témoin que cette grammaire est bien
celle d'age : test_service_age.py valide les fichiers du VRAI binaire (fixtures/) avec le même
code, et compare leurs formes à celles du fabricant.
"""
from __future__ import annotations

import atexit
import base64
import json
import os
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

ICI = Path(__file__).resolve().parent
RACINE = ICI.parents[1]
FIXTURES = ICI / "fixtures"

from coffre_service import admin  # noqa: E402
from coffre_service.config import Chemins  # noqa: E402
from coffre_service.depot import sha1_blob  # noqa: E402
from coffre_service.git import GIT, Git  # noqa: E402

DESTINATAIRES_REELS = dict(l.split() for l in (FIXTURES / "destinataires.txt").read_text().splitlines())
A, B, TAG = DESTINATAIRES_REELS["a"], DESTINATAIRES_REELS["b"], DESTINATAIRES_REELS["tag"]
# Les listes des bancs : serveur porte un destinataire matériel pour éprouver p256tag par l'API.
LISTES = {"perso": [A], "infra": [A, B], "serveur": [TAG, A, B]}
TYPES = {"perso": ["X25519"], "infra": ["X25519", "X25519"], "serveur": ["p256tag", "X25519", "X25519"]}


def b64(octets: bytes) -> str:
    return base64.b64encode(octets).decode("ascii")


def _b64_age(octets: bytes) -> bytes:
    return base64.b64encode(octets).rstrip(b"=")


def _corps(octets: bytes) -> List[bytes]:
    texte = _b64_age(octets)
    lignes = [texte[i:i + 64] for i in range(0, len(texte), 64)] or [b""]
    if len(lignes[-1]) == 64:
        lignes.append(b"")
    return lignes


_P256_P = 2**256 - 2**224 + 2**192 + 2**96 - 1
_P256_B = 0x5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B


def point_p256(alea=os.urandom) -> bytes:
    """Un point P-256 VALIDE, non compressé (0x04 ‖ x ‖ y) : x tiré au hasard jusqu'à ce que
    x³ − 3x + b soit un carré ; p ≡ 3 (mod 4), donc y = (x³ − 3x + b)^((p+1)/4)."""
    while True:
        x = int.from_bytes(alea(32), "big")
        if x >= _P256_P:
            continue
        y2 = (pow(x, 3, _P256_P) - 3 * x + _P256_B) % _P256_P
        y = pow(y2, (_P256_P + 1) // 4, _P256_P)
        if y * y % _P256_P == y2:
            return b"\x04" + x.to_bytes(32, "big") + y.to_bytes(32, "big")


def fabriquer_age(types: List[str], charge: int = 288, alea=os.urandom) -> bytes:
    """Un fichier age v1 BIEN FORMÉ, stanzas des types donnés (inconnus compris : forme
    générique), charge utile aléatoire de `charge` octets (288 = 16 + 256 + 16, un clair bourré)."""
    lignes = [b"age-encryption.org/v1"]
    for t in types:
        if t == "X25519":
            args = [_b64_age(alea(32))]
        elif t == "p256tag":
            args = [_b64_age(alea(4)), _b64_age(point_p256(alea))]
        else:
            args = [_b64_age(alea(16))]
        lignes.append(b"-> " + t.encode("ascii") + b" " + b" ".join(args))
        lignes += _corps(alea(32))
    lignes.append(b"--- " + _b64_age(alea(32)))
    return b"\n".join(lignes) + b"\n" + alea(charge)


def entree_pour(magasin: str, charge: int = 288) -> bytes:
    return fabriquer_age(TYPES[magasin], charge)


def ident(n: int, prefixe: str = "") -> str:
    """Un id de 32 hex déterministe (les bancs n'ont pas besoin du HMAC : le service ne le calcule pas)."""
    return (prefixe + "%032x" % (n * 0x9E3779B97F4A7C15 % (1 << 128)))[-32:]


@dataclass
class CoffreDeBanc:
    racine: Path
    chemins: Chemins
    appareils: Dict[str, dict] = field(default_factory=dict)

    @property
    def git(self) -> Git:
        return Git(self.chemins.depot)

    def tete(self) -> Optional[str]:
        r = self.git.executer(["rev-parse", "--verify", "--quiet", "refs/heads/main"])
        return r.stdout.decode().strip() if r.returncode == 0 else None

    def version(self, chemin: str) -> Optional[str]:
        t = self.tete()
        if not t:
            return None
        r = self.git.executer(["rev-parse", "--verify", "--quiet", "%s:%s" % (t, chemin)])
        return r.stdout.decode().strip() if r.returncode == 0 else None

    def destinataires_version(self, magasin: str) -> str:
        return self.version("%s/.age-recipients" % magasin)

    def fsck(self) -> str:
        r = self.git.executer(["fsck", "--full", "--strict", "--no-progress"])
        assert r.returncode == 0, "git fsck en échec : %s" % r.stderr.decode()
        return r.stdout.decode() + r.stderr.decode()

    def log(self, *args: str) -> str:
        return self.git.sortie(["log", "--no-color", *args, "refs/heads/main"]).decode("utf-8", "replace")

    def journal(self) -> List[dict]:
        lignes: List[dict] = []
        for f in sorted(self.chemins.journal.glob("*.jsonl")):
            lignes += [json.loads(l) for l in f.read_text().splitlines() if l.strip()]
        return lignes

    def poser_appareils(self, appareils: Dict[str, dict]) -> None:
        self.appareils = appareils
        (self.chemins.config / "appareils.json").write_text(json.dumps({"appareils": appareils}))

    def poser_appareils_v2(self, appareils: Dict[str, dict], registre: str = "0" * 64,
                           genere_par: str = "synchroniseur") -> None:
        """Un `appareils.json` de FORMAT 2 (API § 7.1) — tel que le synchroniseur le dérive."""
        self.appareils = appareils
        (self.chemins.config / "appareils.json").write_text(json.dumps(
            {"format": 2, "genere_par": genere_par, "registre": registre, "appareils": appareils}))

    def paquet_cles(self, listes: Optional[Dict[str, List[str]]] = None, versions: Optional[Dict[str, str]] = None,
                    secret_types: Optional[List[str]] = None) -> bytes:
        listes = listes or LISTES
        fichiers = {
            "cles/perso.age": fabriquer_age(["p256tag", "X25519"]),
            "cles/secret.age": fabriquer_age(secret_types or ["X25519"] * len(listes["infra"])),
        }
        for m, l in listes.items():
            fichiers["%s/.age-recipients" % m] = ("# destinataires de banc\n" + "\n".join(l) + "\n").encode()
        versions = versions or {}
        return json.dumps({"fichiers": {c: {"contenu_b64": b64(o), "version_attendue": versions.get(c, "absent")}
                                        for c, o in fichiers.items()}}).encode()


def _chemins(racine: Path) -> Chemins:
    return Chemins(depot=racine / "depot.git", socket=racine / "run" / "api.sock",
                   config=racine / "config", journal=racine / "journal", attente_verrou=10.0)


def _fabriquer(racine: Path, cles: bool) -> None:
    for d in ("run", "config", "journal", "sauvegarde"):
        (racine / d).mkdir(parents=True, exist_ok=True)
    chemins = _chemins(racine)
    admin.initialiser(chemins.depot)
    # SEUL écart avec la production, et il ne touche pas la logique : sur macOS, git traduit
    # `core.fsync` en F_FULLFSYNC (vidage du cache du disque), ~100 ms par objet. Les bancs ne
    # peuvent pas éprouver une coupure de courant ; ils éprouvent l'ordre des gestes. Le dépôt
    # de PRODUCTION garde la méthode par défaut (test_service_admin vérifie qu'`initialiser`
    # ne pose pas ce réglage).
    Git(chemins.depot).sortie(["config", "--local", "core.fsyncMethod", "writeout-only"])
    c = CoffreDeBanc(racine=racine, chemins=chemins)
    c.poser_appareils({"mac-mini": {"actif": True}, "ancien-mac": {"actif": False}})
    if cles:
        admin.ecrire_cles(chemins, "mac-mini", c.paquet_cles())


_GABARITS: Dict[bool, Path] = {}


def creer_coffre(racine: Path, cles: bool = True) -> CoffreDeBanc:
    """Un coffre de banc NEUF sous `racine`. Fabriqué une fois par session (git coûte ~35 ms par
    appel sur ce Mac), puis COPIÉ : chaque banc a son propre dépôt, identique au départ."""
    if cles not in _GABARITS:
        dossier = Path(tempfile.mkdtemp(prefix="coffre-gabarit-"))
        # Retiré à la fin du processus : sans lui, chaque session de bancs laissait son gabarit
        # dans le dossier temporaire du Mac (119 comptés le 2026-09-28).
        atexit.register(shutil.rmtree, dossier, True)
        gabarit = dossier / "coffre"
        _fabriquer(gabarit, cles)
        _GABARITS[cles] = gabarit
    shutil.copytree(_GABARITS[cles], racine, symlinks=True)
    c = CoffreDeBanc(racine=racine, chemins=_chemins(racine))
    c.appareils = {"mac-mini": {"actif": True}, "ancien-mac": {"actif": False}}
    return c


def environnement(c: CoffreDeBanc, attente_verrou: int = 20) -> Dict[str, str]:
    """L'environnement d'un sous-processus du service pointé sur CE coffre de banc."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("COFFRE_")}
    # Le dossier temporaire du SERVICE (index git provisoire de chaque écriture) vit dans le coffre
    # de banc : un processus tué exprès (test_service_crash) n'y peut rien retirer, et chaque
    # campagne laissait ses restes dans le dossier temporaire du Mac (72 comptés le 2026-09-28).
    tmp = c.racine / "tmp"
    tmp.mkdir(exist_ok=True)
    env.update({
        "TMPDIR": str(tmp),
        "COFFRE_DEPOT": str(c.chemins.depot), "COFFRE_SOCKET": str(c.chemins.socket),
        "COFFRE_CONFIG": str(c.chemins.config), "COFFRE_JOURNAL": str(c.chemins.journal),
        "COFFRE_VERROU_ATTENTE": str(attente_verrou), "COFFRE_GIT": GIT,
        "PYTHONPATH": str(RACINE / "service"),
    })
    return env


def corps_put(c: CoffreDeBanc, magasin: str, fichier: Optional[bytes] = None, version: str = "absent",
              destinataires: Optional[str] = None) -> dict:
    return {"age_b64": b64(fichier if fichier is not None else entree_pour(magasin)),
            "version_attendue": version,
            "destinataires_version": destinataires or c.destinataires_version(magasin)}


def corps_put_brut(service, magasin: str, version: str = "absent", fichier: Optional[bytes] = None) -> bytes:
    """Le corps JSON d'un PUT, construit contre l'état ACTUEL du dépôt d'un `metier.Service`."""
    etat = service.depot.etat()
    return json.dumps({"age_b64": b64(fichier if fichier is not None else entree_pour(magasin)),
                       "version_attendue": version,
                       "destinataires_version": etat.version("%s/.age-recipients" % magasin)}).encode()


__all__ = ["A", "B", "TAG", "LISTES", "TYPES", "b64", "fabriquer_age", "entree_pour", "ident", "CoffreDeBanc",
           "creer_coffre", "environnement", "corps_put", "corps_put_brut", "sha1_blob", "FIXTURES", "RACINE"]
