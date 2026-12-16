"""Un FAUX HÔTE pour les bancs du synchroniseur (deploy/synchroniseur) et de sa sonde de Kuma.

Tout vit sous un dossier temporaire, rien n'atteint le serveur (aucun ssh, aucun chemin réel) :

    <tmp>/racine/depot.git          le dépôt nu du coffre (branche `main`), alimenté par `publier`
    <tmp>/racine/config/            appareils.json (celui que le service et le portier lisent)
    <tmp>/boot/config/ssh/root/     le dossier PERSISTANT de la clé USB : authorized_keys y vit
    <tmp>/root/.ssh                 un LIEN vers ce dossier (la disposition mesurée par la sonde P-1 § 3)

Les clés sont de VRAIES clés ssh jetables (ssh-keygen), les signatures de VRAIES signatures SSHSIG
(`ssh-keygen -Y sign`) : le vérificateur du synchroniseur est le vrai `ssh-keygen -Y verify`.
Aucune valeur de secret : le registre ne porte que des clés PUBLIQUES.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from banc_service import RACINE

SYNC = RACINE / "deploy" / "synchroniseur"
PORTIER_HOTE = "/boot/config/coffre/portier"
ALPHABET_AGE = "023456789acdefghjklmnpqrstuvwxyz"
ENV_PROPRE = {"PATH": "/usr/bin:/bin", "LC_ALL": "C"}


def age(n: int) -> str:
    """Un destinataire age de FORME valide (le synchroniseur ne vérifie que la forme), distinct par n."""
    return "age1" + "".join(ALPHABET_AGE[(n * 7 + i) % len(ALPHABET_AGE)] for i in range(58))


def sha256(octets: bytes) -> str:
    return hashlib.sha256(octets).hexdigest()


def sha_blob(octets: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(octets) + octets).hexdigest()


class Jeu:
    """Des clés jetables, une fois pour la session de test : {nom: (fichier privé, ligne publique sans commentaire)}."""

    def __init__(self, dossier: Path) -> None:
        self.dossier = dossier
        self.cles: Dict[str, Tuple[Path, str]] = {}
        for nom, type_ in (("mac-se", "ed25519"), ("mac-p256", "ecdsa"), ("secours", "ed25519"), ("intrus", "ed25519"),
                           ("mac-mini", "ed25519"), ("portable", "ed25519"), ("iphone", "ed25519"),
                           ("ancien-mac", "ed25519"), ("mac-mini-bis", "ed25519"),
                           ("admin1", "ed25519"), ("admin2", "ed25519")):
            self.cles[nom] = self._creer(nom, type_)

    def _creer(self, nom: str, type_: str) -> Tuple[Path, str]:
        chemin = self.dossier / nom
        args = ["ssh-keygen", "-q", "-t", type_, "-N", "", "-C", "", "-f", str(chemin)]
        if type_ == "ecdsa":
            args[4:4] = ["-b", "256"]
        subprocess.run(args, check=True, capture_output=True, env=ENV_PROPRE)
        pub = (self.dossier / (nom + ".pub")).read_text().split()
        return chemin, "%s %s" % (pub[0], pub[1])

    def pub(self, nom: str) -> str:
        return self.cles[nom][1]

    def signer(self, nom: str, octets: bytes, espace: str) -> bytes:
        """Une signature SSHSIG armée de `octets`, dans `espace`, par la clé `nom`."""
        travail = self.dossier / ("sig-" + sha256(octets + espace.encode())[:12])
        travail.mkdir(exist_ok=True)
        message = travail / "message"
        message.write_bytes(octets)
        signature = travail / "message.sig"
        if signature.exists():
            signature.unlink()
        subprocess.run(["ssh-keygen", "-Y", "sign", "-q", "-f", str(self.cles[nom][0]), "-n", espace, str(message)],
                       check=True, capture_output=True, env=ENV_PROPRE)
        return signature.read_bytes()


def fiche(pub: str, n_age: int, capacites: Iterable[str] = (), actif: bool = True) -> dict:
    return {"ssh": pub, "age": age(n_age), "capacites": sorted(set(capacites)), "actif": actif}


def json_canon(objet) -> bytes:
    return json.dumps(objet, sort_keys=True, separators=(",", ":")).encode()


def registre(version: int, appareils: Dict[str, dict], precedent: Optional[str] = None) -> bytes:
    return json_canon({"format": 1, "version": version, "precedent": precedent, "appareils": appareils})


def autorites(jeu: Jeu, noms: Sequence[str] = ("mac-se", "secours")) -> bytes:
    portees = {"mac-se": "*", "mac-p256": "*", "secours": ["remplacer-autorite", "reprise"]}
    return json_canon({"format": 1, "autorites": [{"nom": n, "cle": jeu.pub(n), "portee": portees[n]} for n in noms]})


def etat_signe(jeu: Jeu, octets_registre: bytes, signataire: str = "mac-se", espace: str = "coffre-registre",
               noms_autorites: Sequence[str] = ("mac-se", "secours"),
               transitions: Optional[Dict[int, dict]] = None) -> Dict[str, bytes]:
    """Les fichiers `cles/…` d'un état signé : autorités, registre, signature, transitions éventuelles."""
    fichiers = {"cles/autorites.json": autorites(jeu, noms_autorites), "cles/registre.json": octets_registre,
                "cles/registre.json.sig": jeu.signer(signataire, octets_registre, espace)}
    for n, t in (transitions or {}).items():
        fichiers["cles/transitions/%d.json" % n] = json_canon(t)
        fichiers["cles/transitions/%d.json.sig" % n] = b"-----BEGIN SSH SIGNATURE-----\nbanc\n-----END SSH SIGNATURE-----\n"
    return fichiers


def ligne(pub: str, nom: str, portier: str = PORTIER_HOTE) -> str:
    """La ligne qu'un déploiement précédent a posée pour `nom` — et que le synchroniseur dérive à l'identique."""
    return 'restrict,command="bash %s %s" %s coffre-%s' % (portier, nom, pub, nom)


class Hote:
    def __init__(self, tmp: Path, jeu: Jeu) -> None:
        self.tmp = tmp
        self.jeu = jeu
        self.racine = tmp / "racine"
        self.config = self.racine / "config"
        self.ssh = tmp / "boot" / "config" / "ssh" / "root"
        self.cles = self.ssh / "authorized_keys"
        self.vues = tmp / "root" / ".ssh" / "authorized_keys"
        self.travail = tmp / "travail"
        for d in (self.config, self.ssh, self.vues.parent.parent, self.travail, self.racine / "journal"):
            d.mkdir(parents=True, exist_ok=True)
        os.symlink(self.ssh, self.vues.parent)
        self._git(self.travail, "init", "-q", "-b", "main")
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.racine / "depot.git")], check=True,
                       capture_output=True, env=self._env_git())

    # ── git ───────────────────────────────────────────────────────────────────────────────
    def _env_git(self) -> Dict[str, str]:
        return {"PATH": "/usr/bin:/bin", "HOME": str(self.tmp), "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
                "GIT_AUTHOR_NAME": "banc", "GIT_AUTHOR_EMAIL": "b@b", "GIT_COMMITTER_NAME": "banc", "GIT_COMMITTER_EMAIL": "b@b"}

    def _git(self, cwd: Path, *args: str) -> None:
        subprocess.run(["git", *args], cwd=str(cwd), check=True, capture_output=True, env=self._env_git())

    def publier(self, fichiers: Dict[str, bytes], autres: Optional[Dict[str, bytes]] = None) -> None:
        """Remplace TOUT `cles/` de la branche main par ces fichiers (un commit de plus)."""
        import shutil
        cles = self.travail / "cles"
        if cles.exists():
            shutil.rmtree(cles)
        for chemin, octets in {**(autres or {}), **fichiers}.items():
            f = self.travail / chemin
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(octets)
        self._git(self.travail, "add", "-A")
        self._git(self.travail, "commit", "-q", "--allow-empty", "-m", "banc")
        self._git(self.travail, "push", "-q", "-f", str(self.racine / "depot.git"), "main")

    # ── fichiers de l'hôte ──────────────────────────────────────────────────────────────────
    def poser_cles(self, lignes: Sequence[str], fin_de_ligne: bool = True) -> bytes:
        octets = ("\n".join(lignes) + ("\n" if fin_de_ligne else "")).encode()
        self.cles.write_bytes(octets)
        return octets

    def lire_cles(self) -> bytes:
        return self.cles.read_bytes()

    def poser_appareils(self, octets: bytes, mode: int = 0o644) -> None:
        f = self.config / "appareils.json"
        f.write_bytes(octets)
        os.chmod(f, mode)

    def lire_appareils(self) -> Optional[bytes]:
        f = self.config / "appareils.json"
        return f.read_bytes() if f.exists() else None

    def photo(self) -> Dict[str, Tuple[bytes, int, int]]:
        """Tout ce que le synchroniseur pourrait toucher : octets, date de modification (ns) et mode, par chemin relatif."""
        vue: Dict[str, Tuple[bytes, int, int]] = {}
        for base in (self.ssh, self.config):
            for f in sorted(base.rglob("*")):
                if f.is_file():
                    st = f.stat()
                    vue[str(f.relative_to(self.tmp))] = (f.read_bytes(), st.st_mtime_ns, st.st_mode & 0o777)
        return vue

    def fichiers_voisins(self) -> List[str]:
        return sorted(p.name for base in (self.ssh, self.config) for p in base.iterdir())

    # ── lancement ───────────────────────────────────────────────────────────────────────────
    def env(self, **plus: str) -> Dict[str, str]:
        env = dict(ENV_PROPRE)
        env.update({"COFFRE_SYNC_RACINE": str(self.racine), "COFFRE_SYNC_CLES": str(self.cles),
                    "COFFRE_SYNC_CLES_VUES": str(self.vues), "COFFRE_SYNC_PORTIER": PORTIER_HOTE})
        env.update(plus)
        return env

    def lancer(self, *args: str, env_plus: Optional[Dict[str, str]] = None, delai: float = 120) -> "subprocess.CompletedProcess[str]":
        return subprocess.run([sys.executable, "-I", str(SYNC), *args], capture_output=True, text=True,
                              env=self.env(**(env_plus or {})), timeout=delai)

    def etat_standard(self, appareils: Optional[Dict[str, dict]] = None, version: int = 1, **options) -> bytes:
        """Publie un état signé (mac-mini et portable par défaut) et rend les octets du registre."""
        if appareils is None:
            appareils = {
                "mac-mini": fiche(self.jeu.pub("mac-mini"), 1, ["ecrire:infra", "ecrire:perso", "journal", "lire:infra", "lire:perso"]),
                "portable": fiche(self.jeu.pub("portable"), 2, ["ecrire:infra", "lire:infra"]),
            }
        octets = registre(version, appareils)
        self.publier(etat_signe(self.jeu, octets, **options))
        return octets

    def cles_avant_migration(self) -> List[str]:
        """Ce que le serveur porte aujourd'hui (sondes P-1 § 3) : deux clés d'admin sans commande, puis les deux lignes coffre."""
        return ["ssh-ed25519 %s alice@example.com" % self.jeu.pub("admin1").split()[1],
                "ssh-ed25519 %s bob@portable.lan" % self.jeu.pub("admin2").split()[1],
                ligne(self.jeu.pub("mac-mini"), "mac-mini"), ligne(self.jeu.pub("portable"), "portable")]
