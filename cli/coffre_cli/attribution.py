"""QUI écrit, et POURQUOI : l'attribution scellée dans chaque version écrite.

Pourquoi : quand un mot de passe est ajouté, il faut le nom de la personne ou de l'agent qui l'a fait, puis le
motif, sauf quand c'est le propriétaire du coffre lui-même. Avant cette règle, l'auteur par défaut était
`COFFRE_AUTEUR` (un nom du genre `prenom@machine`) : tout agent de la machine qui écrivait sans rien préciser signait
comme le propriétaire, et l'historique de Coffre.app le disait.

La règle est mécanique (une consigne ne suffit pas : un agent ne doit pas pouvoir poster sous l'identité du propriétaire) :

- **Le propriétaire prouve qu'il est le propriétaire** par ce qu'un agent n'a pas : la session de Coffre.app (ouverte par
  l'enclave, donc par son mot de passe ou Touch ID) ou une invite de l'enclave dans CE processus
  (`--par-moi`, ou toute commande perso qui la déclenche déjà). L'auteur est alors `Proprietaire.auteur`
  et le motif est facultatif.
- **Tout autre écrivain** donne `--auteur <nom>` ET `--motif <texte>`. Un nom qui ressemble au propriétaire
  est refusé (`Proprietaire.ressemble`) : l'identité du propriétaire se prouve, elle ne se déclare pas.
- Sans l'un ni l'autre : refus (code 2) AVANT toute lecture de l'entrée standard ou toute invite.
  Un agent qui oublie son motif ne fait jamais apparaître une invite Touch ID sur l'écran du propriétaire.

QUI est le propriétaire (`proprietaire`) : rien n'est écrit en dur dans le code, et rien ne s'en RETIRE par
l'environnement. Les noms réservés sont l'UNION de trois sources, pour qu'aucune ne puisse affaiblir les autres :
1. le compte du système qui lance la CLI (`pwd`), s'il est celui d'une PERSONNE (un nom complet, pas root) : son
   identifiant et les mots de son nom complet, et tout début de trois lettres ou plus de son prénom (un diminutif est
   d'ordinaire le début du prénom). Un agent qui travaille sous le même compte ne peut pas le changer sans droits
   d'administrateur : c'est la garde qui tient même sans réglage. Un compte de service (root, un utilisateur de conteneur
   sans nom complet) n'est la personne de personne et n'apporte rien : réserver « banc » ou « runner » refuserait des
   clients légitimes sans protéger qui que ce soit ;
2. le fichier `<état>/proprietaire.json` (`{"format":1, "auteur": "...", "noms": [...]}`, mode 600, à l'utilisateur),
   écrit par le propriétaire : sa signature habituelle et les noms sous lesquels on le connaît ;
3. la signature effective (`COFFRE_AUTEUR`, sinon celle du fichier, sinon `proprietaire`, la même sur tous les
   appareils) : en entière, et sa partie avant `@`. Une variable d'environnement peut donc AJOUTER un nom réservé, jamais en retirer un.
Plus quelques mots qui se liraient « par le propriétaire » quel que soit son nom (`MOTS_DU_PROPRIETAIRE`).

Limites connues : un processus qui détiendrait la clé perso par un autre chemin pourrait la donner
à `--cles-perso-fd` ; un processus du même compte peut réécrire `proprietaire.json` (pas le compte). Ce sont des
contournements délibérés, pas des oublis : la garde vise l'agent qui écrit « comme le propriétaire » par défaut, le cas
réel."""
from __future__ import annotations

import json
import os
import re
import unicodedata
from dataclasses import dataclass, field, replace
from typing import Dict, FrozenSet, Iterable, Mapping, Optional, Tuple

from .codes import USAGE, ErreurCoffre

AUTEUR_MAX = 80
MOTIF_MIN, MOTIF_MAX = 3, 300
_CONTROLE = re.compile(r"[\x00-\x1f\x7f]")

NOM_FICHIER_PROPRIETAIRE = "proprietaire.json"
PROPRIETAIRE_TAILLE_MAX = 4096
NOMS_MAX = 32
# Ce qui se lirait « par le propriétaire » dans un historique, quel que soit son nom (« par toi », « par moi »…).
MOTS_DU_PROPRIETAIRE = frozenset({"moi", "toi", "me", "proprietaire", "owner"})
PREFIXE_PRENOM_MIN = 3
AUTEUR_DE_REPLI = "proprietaire"  # ni COFFRE_AUTEUR, ni `auteur` dans le fichier

AIDE_REFUS = ("écriture refusée : dire QUI écrit et POURQUOI — --auteur <nom de l'agent ou de la personne> "
              "--motif <raison>, ex. --auteur claude/projet --motif \"rotation de la clé OVH\". "
              "Le propriétaire écrit par Coffre.app, ou ajoute --par-moi (Touch ID).")


def plier(texte: str) -> str:
    """Minuscules ASCII, accents retirés (NFKD) : « Émile » et « emile » se valent."""
    return unicodedata.normalize("NFKD", texte).encode("ascii", "ignore").decode("ascii").lower().strip()


def _mots(texte: str) -> Tuple[str, ...]:
    return tuple(re.findall(r"[a-z0-9]+", plier(texte)))


def _tete(texte: str) -> str:
    """Le nom plié, sans ce qui précède sa première lettre ou son premier chiffre (« (al) » se lit « al) »)."""
    t = plier(texte)
    m = re.search(r"[a-z0-9]", t)
    return t[m.start():] if m else ""


@dataclass(frozen=True)
class Proprietaire:
    """Le propriétaire du coffre sur CET appareil : sa signature et les noms qu'un écrivain déclaré ne peut pas prendre.

    `auteur` signe les écritures prouvées ; l'historique dit « par toi » quand l'auteur d'une version est exactement lui
    (journal.py, historique.py). `noms` : des noms pliés ; un auteur déclaré qui COMMENCE par l'un d'eux, suivi de rien ou
    d'un caractère qui n'est ni lettre ni chiffre, est refusé. `prenoms` : un auteur dont le premier mot est un début de
    trois lettres ou plus de l'un d'eux est refusé aussi. `refus` : le fichier du propriétaire est défectueux ; aucune
    écriture n'est alors attribuée (on ne sait plus qui est réservé), les lectures continuent."""

    auteur: str
    noms: FrozenSet[str] = field(default_factory=frozenset)
    prenoms: FrozenSet[str] = field(default_factory=frozenset)
    refus: Optional[str] = None

    def ressemble(self, nom: str) -> bool:
        if plier(nom) == plier(self.auteur):
            return True
        tete = _tete(nom)
        if not tete:
            return False
        for n in self.noms | MOTS_DU_PROPRIETAIRE:
            if n and tete.startswith(n) and (len(tete) == len(n) or not tete[len(n)].isalnum()):
                return True
        premier = re.match(r"[a-z0-9]+", tete).group(0)
        return len(premier) >= PREFIXE_PRENOM_MIN and any(p.startswith(premier) for p in self.prenoms)

    def exiger_lisible(self) -> None:
        if self.refus is not None:
            raise ErreurCoffre(USAGE, "écriture refusée : %s" % self.refus)


def _noms_de(textes: Iterable[str]) -> FrozenSet[str]:
    # Pliés et sans ponctuation en bordure, comme une tête d'auteur (`_tete`) : un nom déclaré « (al) » réserve « al »,
    # jamais un nom qu'aucune tête ne pourrait atteindre.
    return frozenset(n for n in (re.sub(r"[^a-z0-9]+$", "", _tete(t)) for t in textes) if n)


def compte_du_systeme() -> Tuple[Optional[str], Tuple[str, ...]]:
    """(identifiant, mots du nom complet) du compte qui lance la CLI ; (None, ()) pour root, un compte sans nom complet ou
    un compte illisible. Root n'est la personne de personne : ses champs (« System Administrator », « Console and webGui
    login account »…) réserveraient des mots sans rapport avec le propriétaire ; un compte de service (`banc`, `runner`)
    non plus, et réserver son identifiant refuserait un client MCP du même nom."""
    try:
        import pwd
        if os.getuid() == 0:
            return None, ()
        p = pwd.getpwuid(os.getuid())
    except (ImportError, KeyError, OSError):
        return None, ()
    mots = _mots((p.pw_gecos or "").split(",")[0])
    if not mots:
        return None, ()
    return p.pw_name or None, mots


def _refus_fichier(chemin: str, raison: str) -> ErreurCoffre:
    return ErreurCoffre(USAGE, "%s : %s" % (chemin, raison))


def lire_fichier_proprietaire(chemin: str) -> Tuple[Optional[str], Tuple[str, ...]]:
    """(auteur, noms) de `<état>/proprietaire.json`, (None, ()) s'il n'existe pas. Mêmes exigences que les réglages
    d'administration (config.lire_fichier_prive : pas de lien, à l'utilisateur, mode 600), schéma FERMÉ. Tout défaut lève
    ErreurCoffre : l'appelant en fait un refus d'écrire, jamais un fichier ignoré en silence."""
    from .config import lire_fichier_prive  # ici et pas en tête : config importe ce module
    donnees = lire_fichier_prive(chemin, PROPRIETAIRE_TAILLE_MAX, lambda r: _refus_fichier(chemin, r))
    if donnees is None:
        return None, ()
    try:
        d = json.loads(donnees.decode("utf-8"))
    except (ValueError, RecursionError):
        raise _refus_fichier(chemin, "JSON illisible") from None
    if not isinstance(d, dict) or type(d.get("format")) is not int or d.get("format") != 1:
        raise _refus_fichier(chemin, "objet JSON {\"format\":1, \"auteur\": …, \"noms\": […]} attendu")
    if not set(d) <= {"format", "auteur", "noms"}:
        raise _refus_fichier(chemin, "clés connues seulement : format, auteur, noms")
    auteur = d.get("auteur")
    if auteur is not None and (not isinstance(auteur, str) or not 2 <= len(auteur.strip()) <= AUTEUR_MAX
                               or _CONTROLE.search(auteur)):
        raise _refus_fichier(chemin, "« auteur » : une ligne de 2 à %d caractères" % AUTEUR_MAX)
    noms = d.get("noms", [])
    if not isinstance(noms, list) or len(noms) > NOMS_MAX or not all(
            isinstance(n, str) and 1 <= len(n.strip()) <= AUTEUR_MAX and not _CONTROLE.search(n) for n in noms):
        raise _refus_fichier(chemin, "« noms » : une liste d'au plus %d noms d'une ligne" % NOMS_MAX)
    return (auteur.strip() if auteur else None), tuple(n.strip() for n in noms)


def _avant_arobase(auteur: str) -> str:
    return auteur.split("@", 1)[0]


def proprietaire(auteur_env: Optional[str], etat: str,
                 compte: Optional[Tuple[Optional[str], Tuple[str, ...]]] = None) -> Proprietaire:
    """Le propriétaire de cet appareil (docstring du module). `compte` : pour les bancs, sinon le compte du système."""
    identifiant, mots_du_nom = compte_du_systeme() if compte is None else compte
    refus = None
    try:
        auteur_fichier, noms_fichier = lire_fichier_proprietaire(os.path.join(etat, NOM_FICHIER_PROPRIETAIRE))
    except ErreurCoffre as e:
        auteur_fichier, noms_fichier, refus = None, (), e.message
    # Pas l'identifiant du compte : la signature par défaut est la même sur tous les appareils du propriétaire (« par toi »
    # se décide par égalité), quel que soit le compte ou le nom de la machine.
    auteur = auteur_env or auteur_fichier or AUTEUR_DE_REPLI
    signatures = [a for a in (auteur, auteur_fichier) if a]
    noms = _noms_de(list(noms_fichier) + [identifiant or ""] + list(mots_du_nom)
                    + signatures + [_avant_arobase(a) for a in signatures])
    prenoms = frozenset(mots_du_nom[:1])
    return Proprietaire(auteur=auteur, noms=noms, prenoms=prenoms, refus=refus)


def etat_par_defaut(env: Mapping[str, str]) -> str:
    maison = env.get("HOME") or os.path.expanduser("~")
    return os.path.join(maison, "Library", "Application Support", "Coffre")


def proprietaire_de(env: Mapping[str, str]) -> Proprietaire:
    """Le propriétaire tel que la CLI le lira avec cet environnement : le serveur MCP juge une signature avec la même
    source que la CLI qu'il lance (mêmes `COFFRE_ETAT`, `COFFRE_AUTEUR`, `HOME`), pas avec une copie."""
    return proprietaire(env.get("COFFRE_AUTEUR") or None, env.get("COFFRE_ETAT") or etat_par_defaut(env))


@dataclass(frozen=True)
class Attribution:
    auteur: str
    motif: Optional[str]
    par_proprietaire: bool
    # D'où écrit un agent (contexte.lieu_de_l_ecrivain) : rempli par `resoudre`, jamais pour le propriétaire.
    lieu: Optional[Dict[str, object]] = None


def _propre(texte: str, quoi: str, mini: int, maxi: int) -> str:
    t = texte.strip()
    if not (mini <= len(t) <= maxi):
        raise ErreurCoffre(USAGE, "%s : entre %d et %d caractères" % (quoi, mini, maxi))
    if _CONTROLE.search(t):
        raise ErreurCoffre(USAGE, "%s : une seule ligne, sans caractère de contrôle" % quoi)
    return t


def declaree(auteur: Optional[str], motif: Optional[str], proprio: Proprietaire) -> Optional[Attribution]:
    """L'attribution DÉCLARÉE (`--auteur`/`--motif`), validée ; None si aucune des deux n'est donnée.
    Contrôlée avant toute lecture de stdin : un refus ne consomme pas la valeur."""
    if auteur is None and motif is None:
        return None
    if not auteur or not motif:
        raise ErreurCoffre(USAGE, "--auteur et --motif vont ensemble. " + AIDE_REFUS)
    a = _propre(auteur, "--auteur", 2, AUTEUR_MAX)
    proprio.exiger_lisible()
    if proprio.ressemble(a):
        raise ErreurCoffre(USAGE, "--auteur « %s » : l'identité du propriétaire se prouve (Coffre.app ou --par-moi), "
                                  "elle ne se déclare pas" % a)
    return Attribution(a, _propre(motif, "--motif", MOTIF_MIN, MOTIF_MAX), False)


AIDE_REFUS_APPAREIL = ("écriture refusée : cet appareil n'a ni session de Coffre.app ni enclave, il ne peut donc pas "
                       "prouver que c'est le propriétaire — dire QUI écrit et POURQUOI : --auteur <nom de l'agent ou de "
                       "la personne> --motif <raison>, ex. --auteur claude/projet --motif \"rotation de la clé OVH\" "
                       "(--par-moi n'y change rien : la porte appareil ne prouve pas le propriétaire).")

# Les portes qui PROUVENT le propriétaire (contexte.porte_perso) : la session de Coffre.app (ouverte par l'enclave) et
# l'enclave elle-même (une invite dans CE processus). La porte appareil (`cles/site.age` par la clé fichier de l'appareil)
# ne prouve que la présence d'un appareil approuvé : un agent qui la tient n'est pas le propriétaire (revue AVAL R1).
PORTES_QUI_PROUVENT_LE_PROPRIETAIRE = ("session", "enclave")


def exiger_avant_lecture(decl: Optional[Attribution], par_moi: bool, porte: str, perso: bool) -> None:
    """Refus précoce : ni déclaration, ni preuve possible. `porte` est ce que `Contexte.porte_previsible()` rend : sans
    session ni enclave (porte appareil), AUCUNE preuve du propriétaire n'existe — ni `--par-moi`, ni une commande perso,
    qui ouvrent précisément cette porte-là. Avec une porte qui prouve, une preuve est possible si Coffre.app est là, si
    `--par-moi` la demande ou si la commande passe d'elle-même par l'enclave (commande perso)."""
    if decl is not None:
        return
    if porte not in PORTES_QUI_PROUVENT_LE_PROPRIETAIRE:
        raise ErreurCoffre(USAGE, AIDE_REFUS_APPAREIL)
    if not (par_moi or porte == "session" or perso):
        raise ErreurCoffre(USAGE, AIDE_REFUS)


def resoudre(ctx, decl: Optional[Attribution], par_moi: bool, objet: str) -> Attribution:
    """L'attribution finale. Sans déclaration, la preuve est la clé perso obtenue par la session
    ou par l'enclave (`ctx.cles_perso` : la session si le processus en a une, sinon UNE invite)."""
    if decl is not None:
        from .contexte import lieu_de_l_ecrivain
        return replace(decl, lieu=lieu_de_l_ecrivain(ctx.config))
    proprio = ctx.config.proprio
    proprio.exiger_lisible()  # AVANT l'invite : un fichier défectueux ne fait pas toucher l'enclave pour rien
    # `exiger_avant_lecture` a déjà écarté le cas sans preuve possible : ici, session, --par-moi ou
    # commande perso. Les trois passent par la même porte, qui ne s'ouvre qu'UNE fois par processus.
    ctx.cles_perso("écriture par le propriétaire : %s" % objet)
    # Seconde garde, sur la porte RÉELLEMENT prise (et non prévue) : un appelant qui aurait oublié le refus précoce, ou un
    # contexte dont la clé perso a déjà été ouverte par l'appareil plus tôt, ne signe JAMAIS « le propriétaire » (R1).
    if ctx.porte_perso not in PORTES_QUI_PROUVENT_LE_PROPRIETAIRE:
        raise ErreurCoffre(USAGE, AIDE_REFUS_APPAREIL)
    return Attribution(proprio.auteur, None, True)
