"""Le binaire `age` en sous-processus : chiffrer pour des destinataires, déchiffrer par identité.

Choix (stack pre-flight) : le binaire `age` 1.3.1 d'Homebrew. pyrage n'est pas installé sous
l'interpréteur épinglé et ne connaît pas le greffon de l'enclave (age-plugin-se) ; une
implémentation maison est exclue. Les destinataires `age1tag1…` (p256tag) se chiffrent SANS
greffon avec age ≥ 1.3 (mesuré le 27/09 : stanza `p256tag` émise).

Une identité SECRÈTE tenue en mémoire (clé de coffre perso) passe par `-i /dev/fd/N` : un tube
dont le processus hérite, jamais un fichier (R18). Le clair et le chiffré passent par
l'entrée et la sortie standard. Aucun secret n'apparaît dans `argv`.
"""
from __future__ import annotations

import os
import re
from typing import List, Optional, Sequence, Tuple

from . import processus
from .codes import CONNEXION, INTEGRITE, USAGE, ErreurCoffre
from .config import Config

ENTETE_AGE = b"age-encryption.org/v1\n"
DESTINATAIRE = re.compile(r"age1[0-9a-z]+")
_ENV_AGE = {"PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin", "LANG": "C", "LC_ALL": "C"}


def lire_destinataires(texte: str) -> List[str]:
    """Format de `age -R` : un destinataire par ligne, lignes vides et `#` ignorés."""
    sortie = []
    for ligne in texte.splitlines():
        s = ligne.strip()
        if not s or s.startswith("#"):
            continue
        if not DESTINATAIRE.fullmatch(s):
            raise ErreurCoffre(INTEGRITE, "liste de destinataires illisible (ligne non age1…)")
        sortie.append(s)
    if not sortie:
        raise ErreurCoffre(INTEGRITE, "liste de destinataires vide")
    return sortie


class Age:
    def __init__(self, config: Config) -> None:
        self.config = config

    def _env(self) -> dict:
        env = dict(_ENV_AGE)
        # Le greffon de l'enclave se cherche dans PATH : celui qui est livré à côté de CET age d'abord.
        env["PATH"] = os.path.dirname(self.config.age) + ":" + env["PATH"]
        env["HOME"] = self.config.etat  # age ne lit rien du HOME ; on ne lui prête pas le vrai
        return env

    def chiffrer(self, clair: bytes, destinataires: Sequence[str]) -> bytes:
        if not destinataires:
            raise ErreurCoffre(INTEGRITE, "aucun destinataire")
        argv = [self.config.age, "-e"]
        for d in destinataires:
            if not DESTINATAIRE.fullmatch(d):
                raise ErreurCoffre(INTEGRITE, "destinataire invalide")
            argv += ["-r", d]
        r = processus.lancer(argv, entree=clair, borne=self.config.borne_age, env=self._env())
        _si_interrompu(r, "chiffrement")
        if not r.ok or not r.sortie.startswith(ENTETE_AGE):
            raise ErreurCoffre(INTEGRITE, "chiffrement age impossible : %s" % _court(r.erreur))
        return r.sortie

    def chiffrer_pour_fichier_identite(self, clair: bytes, chemin_identite: str) -> bytes:
        """`age -e -i <fichier>` : pour le destinataire d'une identité FICHIER (clé infra) —
        ce que seule cette clé rouvrira (le cache local des métadonnées d'infra)."""
        if not os.path.exists(chemin_identite):
            raise ErreurCoffre(INTEGRITE, "identité introuvable : %s" % chemin_identite)
        r = processus.lancer([self.config.age, "-e", "-i", chemin_identite], entree=clair,
                             borne=self.config.borne_age, env=self._env())
        _si_interrompu(r, "chiffrement")
        if not r.ok or not r.sortie.startswith(ENTETE_AGE):
            raise ErreurCoffre(INTEGRITE, "chiffrement age impossible : %s" % _court(r.erreur))
        return r.sortie

    def chiffrer_pour_identite(self, clair: bytes, identite: str) -> bytes:
        """`age -e -i` : chiffre pour le destinataire d'une identité tenue en mémoire."""
        return self._avec_identite_memoire(["-e"], clair, identite, "chiffrement")

    def dechiffrer_fichier(self, blob: bytes, chemin_identite: str, borne: Optional[float] = None,
                           archive: Optional[str] = None) -> bytes:
        """Identité lue dans un FICHIER : la clé fichier infra, ou l'identité de l'enclave
        (age-plugin-se : une poignée vers la clé matérielle, pas un secret exportable).
        `archive` : une seconde identité, essayée par age après la première si son fichier existe."""
        if not os.path.exists(chemin_identite):
            raise ErreurCoffre(INTEGRITE, "identité introuvable : %s" % chemin_identite)
        argv = [self.config.age, "-d", "-i", chemin_identite]
        if archive and os.path.exists(archive):
            argv += ["-i", archive]
        r = processus.lancer(argv, entree=blob, borne=borne if borne is not None else self.config.borne_age,
                             env=self._env())
        _si_interrompu(r, "déchiffrement")
        if not r.ok:
            raise ErreurCoffre(INTEGRITE, "déchiffrement age refusé : %s" % _court(r.erreur))
        return r.sortie

    def dechiffrer_memoire(self, blob: bytes, identite: str) -> bytes:
        return self._avec_identite_memoire(["-d"], blob, identite, "déchiffrement")

    def _avec_identite_memoire(self, mode: List[str], entree: bytes, identite: str, quoi: str) -> bytes:
        lecture, ecriture = os.pipe()
        try:
            donnees = (identite.strip() + "\n").encode("ascii")
            if len(donnees) > 4096:  # un tube de 16 Kio minimum : jamais d'interblocage
                raise ErreurCoffre(USAGE, "identité trop longue")
            os.write(ecriture, donnees)
            os.close(ecriture)
            ecriture = -1
            argv = [self.config.age] + mode + ["-i", "/dev/fd/%d" % lecture]
            r = processus.lancer(argv, entree=entree, borne=self.config.borne_age, env=self._env(),
                                 pass_fds=(lecture,))
        finally:
            if ecriture >= 0:
                os.close(ecriture)
            os.close(lecture)
        _si_interrompu(r, quoi)
        if not r.ok:
            raise ErreurCoffre(INTEGRITE, "%s age refusé : %s" % (quoi, _court(r.erreur)))
        return r.sortie

    def destinataire_de(self, identite: str) -> str:
        """Le destinataire (`age1…`) d'une identité tenue en mémoire, par `age-keygen -y` :
        l'identité sur l'ENTRÉE STANDARD, jamais en argument ni dans un fichier. Le stderr
        d'age-keygen n'est jamais repris : il parle de la clé qu'il n'a pas su lire."""
        donnees = (identite.strip() + "\n").encode("ascii")
        r = processus.lancer([self.config.age_keygen, "-y"], entree=donnees, borne=self.config.borne_age,
                             env=self._env())
        public = r.sortie.decode("ascii", "replace").strip() if r.ok else ""
        if not DESTINATAIRE.fullmatch(public):
            raise ErreurCoffre(INTEGRITE, "identité illisible par age-keygen : elle n'ouvre aucun coffre")
        return public

    def generer_cle(self) -> Tuple[str, str]:
        """(identité secrète, destinataire) tirés par `age-keygen`, reçus par un TUBE : la clé
        privée n'existe qu'en mémoire (l'appelant décide seul de l'écrire, et où)."""
        r = processus.lancer([self.config.age_keygen], borne=self.config.borne_age, env=self._env())
        if not r.ok:
            raise ErreurCoffre(INTEGRITE, "age-keygen a échoué : %s" % _court(r.erreur))
        prive, public = None, None
        for ligne in r.sortie.decode("ascii", "replace").splitlines():
            if ligne.startswith("# public key: "):
                public = ligne[len("# public key: "):].strip()
            elif ligne.startswith("AGE-SECRET-KEY-1"):
                prive = ligne.strip()
        if not prive or not public or not DESTINATAIRE.fullmatch(public):
            raise ErreurCoffre(INTEGRITE, "sortie d'age-keygen illisible")
        return prive, public


def types_stanzas(blob: bytes) -> List[str]:
    """Types des stanzas d'un fichier age v1 (`X25519`, `p256tag`, …), sans rien déchiffrer."""
    if not blob.startswith(ENTETE_AGE):
        raise ErreurCoffre(INTEGRITE, "fichier age invalide")
    types = []
    for ligne in blob.split(b"\n")[1:]:
        if ligne.startswith(b"-> "):
            types.append(ligne[3:].split(b" ", 1)[0].decode("ascii", "replace"))
        elif ligne.startswith(b"--- "):
            return types
    raise ErreurCoffre(INTEGRITE, "en-tête age sans ligne ---")


def type_attendu(destinataire: str) -> str:
    return "p256tag" if destinataire.startswith("age1tag1") else "X25519"


def _si_interrompu(r: processus.Resultat, quoi: str) -> None:
    """Un age TUÉ (délai `COFFRE_BORNE_AGE` dépassé, ou signal) n'a rien jugé : ce n'est PAS une faute
    d'intégrité. Vécu le 26/11 18:56 : Mac saturé (disque système plein), un age tué sans un mot a levé
    l'alarme `integrite` sur infra/fde85bc7… — fichier intact, relu sans faute ensuite — et l'alarme est
    restée levée un jour entier. Code 3 : tous les appels d'age précèdent l'envoi (ecriture.ecrire
    chiffre dans `planifier`, rien n'est déchiffré après un acquittement), donc rien n'est parti."""
    if r.borne_atteinte or r.code < 0:
        cause = "délai dépassé" if r.borne_atteinte else "tué par le signal %d" % -r.code
        raise ErreurCoffre(CONNEXION, "%s : age interrompu (%s), rien n'est jugé ni envoyé — réessayer" % (quoi, cause))


def _court(erreur: bytes) -> str:
    """Première ligne du stderr d'age, bornée : jamais un tampon entier dans un message."""
    t = erreur.decode("utf-8", "replace").strip().splitlines()
    return (t[0][:160] if t else "sans message")
