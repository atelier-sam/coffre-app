"""L'hôte vu par la mise en service (docs/API.md § 8) : lancer `hote_distant.py` par `admin_hote`, lire ses réponses.

Rien ici ne décide : ce module transporte et JUGE la forme de ce que l'hôte rend (lignes `authorized_keys`, faits du
bundle, sortie du synchroniseur). Les décisions sont dans `mise_en_service.py`.

`admin_hote` est un préfixe ssh root (`/usr/bin/ssh -o BatchMode=yes root@10.0.0.5`, mesuré : sans `-i`, le
`~/.ssh/config` du Mac suffit, ceremonie-p6 § 1 (a)). Le programme d'hôte part sur l'entrée standard de
`python3 -I -` : ssh joint les mots par des espaces et l'hôte les relit par son shell, donc AUCUN mot variable n'y passe
sans avoir une forme fermée (le verbe est une constante, la clé d'enrôlement est du base64 vérifié).
"""
from __future__ import annotations

import json
import os
import re
import shlex
import signal
import subprocess
from typing import Dict, List, Optional, Tuple

from . import processus
from . import signatures
from .codes import CONNEXION, INCONNUE, INTEGRITE, USAGE, ErreurCoffre
from .config import Config

PORTIER = "/boot/config/coffre/portier"
SYNCHRONISEUR = "/boot/config/coffre/synchroniseur"
ENROLEMENT = "/boot/config/coffre/enrolement"
BORNE_FAITS = 15.0
BORNE_GESTE = 120.0
BORNE_BUNDLE = 900.0
TAILLE_FAITS = 512 * 1024
PROGRAMME = os.path.join(os.path.dirname(os.path.abspath(__file__)), "hote_distant.py")

# Une ligne d'accès d'appareil, telle que le synchroniseur la DÉRIVE (`deploy/synchroniseur:ligne_acces`). Découpée ici
# avec tolérance ; c'est la RECONSTRUCTION à l'octet (`ligne_acces`) qui décide si elle est reprise (E-8).
RX_COMMANDE_PORTIER = re.compile(r'command="bash ([^"]+)/portier ([a-z0-9][a-z0-9-]*)"')


def prefixe(config: Config) -> List[str]:
    if not config.admin_hote:
        raise ErreurCoffre(USAGE, "%s : « coffre mise-en-service admin » le pose" % config.reglage_manquant("COFFRE_ADMIN_HOTE"))
    return shlex.split(config.admin_hote)


def _programme() -> bytes:
    with open(PROGRAMME, "rb") as f:
        return f.read()


def lancer(config: Config, verbe: str, *args: str, borne: float = BORNE_GESTE) -> processus.Resultat:
    return processus.lancer(prefixe(config) + ["python3", "-I", "-", verbe] + list(args), entree=_programme(), borne=borne)


def message(octets: bytes) -> str:
    """La DERNIÈRE ligne de stderr (celle du programme d'hôte ; ssh peut en écrire avant), bornée."""
    texte = octets.decode("utf-8", "replace").strip()
    return texte.splitlines()[-1][:300] if texte else ""


def echec(r: processus.Resultat, quoi: str) -> ErreurCoffre:
    """Code de l'hôte → code de la CLI. 255 = ssh n'a pas joint l'hôte (rien n'est parti) ; 2 = refus du programme."""
    if r.borne_atteinte:
        return ErreurCoffre(CONNEXION, "%s : l'hôte ne répond pas dans le délai" % quoi)
    if r.code == 255 or r.code == 127:
        return ErreurCoffre(CONNEXION, "%s : hôte injoignable (code %d) — rien n'a été fait" % (quoi, r.code))
    if r.code == 2:
        return ErreurCoffre(USAGE, "%s : %s" % (quoi, message(r.erreur)))
    return ErreurCoffre(INCONNUE, "%s : code %d de l'hôte — %s" % (quoi, r.code, message(r.erreur)))


def _json(octets: bytes, quoi: str) -> Dict:
    if len(octets) > TAILLE_FAITS:
        raise ErreurCoffre(INTEGRITE, "%s : réponse démesurée" % quoi)
    try:
        d = json.loads(octets.decode("utf-8"))
    except ValueError:
        raise ErreurCoffre(INTEGRITE, "%s : réponse illisible" % quoi) from None
    if not isinstance(d, dict):
        raise ErreurCoffre(INTEGRITE, "%s : objet JSON attendu" % quoi)
    return d


def faits(config: Config, borne: float = BORNE_FAITS) -> Dict:
    r = lancer(config, "faits", borne=borne)
    if not r.ok:
        raise echec(r, "faits de l'hôte")
    d = _json(r.sortie, "faits de l'hôte")
    cles, bundle = d.get("cles"), d.get("bundle")
    if d.get("format") != 1 or not isinstance(cles, dict) or not isinstance(bundle, dict) \
            or not all(isinstance(l, str) for l in list(cles.get("coffre") or []) + list(cles.get("enrolement") or [])):
        raise ErreurCoffre(INTEGRITE, "faits de l'hôte : forme inattendue")
    return d


def lancer_json(config: Config, verbe: str, *args: str, borne: float = BORNE_GESTE) -> Dict:
    r = lancer(config, verbe, *args, borne=borne)
    if not r.ok:
        raise echec(r, verbe)
    return _json(r.sortie, verbe)


def telecharger_bundle(config: Config, chemin: str, borne: float = BORNE_BUNDLE) -> None:
    """Le bundle de l'hôte dans `chemin` (créé 0600, jamais écrasé) : la sortie va droit au fichier, sans passer par la
    mémoire (un bundle fait des dizaines de Mio)."""
    argv = prefixe(config) + ["python3", "-I", "-", "lire-bundle"]
    fd = os.open(chemin, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=fd, stderr=subprocess.PIPE, start_new_session=True,
                             close_fds=True)
    except OSError:
        os.close(fd)
        os.unlink(chemin)
        raise ErreurCoffre(CONNEXION, "bundle : commande d'hôte non lancée") from None
    os.close(fd)
    try:
        _, erreur = p.communicate(input=_programme(), timeout=borne)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except OSError:
            pass
        p.communicate()
        os.unlink(chemin)
        raise ErreurCoffre(CONNEXION, "bundle : téléchargement hors délai") from None
    if p.returncode != 0:
        os.unlink(chemin)
        raise echec(processus.Resultat(p.returncode, b"", erreur or b"", False), "bundle")


# ── lignes d'accès ──────────────────────────────────────────────────────────────────────────────────


def ligne_acces(nom: str, ssh: str) -> str:
    """`deploy/synchroniseur:ligne_acces`, recopiée : la ligne que le registre dérivera pour cet appareil."""
    return 'restrict,command="bash %s %s" %s coffre-%s' % (PORTIER, nom, ssh, nom)


def analyser_ligne(ligne: str) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """(nom, clé ssh « type base64 », motif de refus) d'une ligne `coffre-*` de l'hôte. Refusée (motif non nul) si elle
    n'est pas EXACTEMENT celle que le synchroniseur dériverait de ce nom et de cette clé : sinon `--migrer` ne la
    reprendrait pas, et aucune commande ne corrige un registre publié (E-8, ceremonie-p6 § 5)."""
    m = RX_COMMANDE_PORTIER.search(ligne)
    morceaux = ligne.split()
    if not m or len(morceaux) < 4:
        return None, None, "ligne sans commande forcée sur le portier"
    nom = m.group(2)
    ssh = " ".join(morceaux[-3:-1])
    if not signatures.RX_NOM.fullmatch(nom) or not signatures.RX_CLE_PUBLIQUE.fullmatch(ssh):
        return nom, None, "nom ou clé ssh hors forme"
    if ligne_acces(nom, ssh) != ligne:
        return nom, ssh, "ligne différente, à l'octet, de celle que le registre dériverait"
    return nom, ssh, None


# ── le synchroniseur ────────────────────────────────────────────────────────────────────────────────

# Codes de `deploy/synchroniseur` (API § 7.5) qui DISENT un état, par opposition aux refus.
CODES_ETAT_SYNCHRONISEUR = {0: "a-jour", 6: "derive", 7: "orphelines", 8: "migration-en-attente"}


def etat_synchroniseur(code: int, ligne: str) -> str:
    if code == 0 and ligne.startswith("dormant"):
        return "dormant"
    return CODES_ETAT_SYNCHRONISEUR.get(code, "refus")


def lancer_synchroniseur(config: Config, option: Optional[str]) -> processus.Resultat:
    if not config.admin_synchroniseur:
        raise ErreurCoffre(USAGE, "%s : « coffre mise-en-service admin » le pose"
                           % config.reglage_manquant("COFFRE_ADMIN_SYNCHRONISEUR"))
    argv = shlex.split(config.admin_synchroniseur) + ([option] if option else [])
    return processus.lancer(argv, borne=BORNE_GESTE)


def code_cli_du_synchroniseur(code: int) -> int:
    """Un refus du synchroniseur → code de la CLI (API § 8.4)."""
    return {3: INTEGRITE, 4: USAGE, 255: CONNEXION}.get(code, INCONNUE)


def analyser_a_blanc(sortie: str) -> Dict:
    """La sortie de `synchroniseur --a-blanc` (deploy/synchroniseur:mode_a_blanc) en lignes STRUCTURÉES. Le diff unifié
    (difflib, clés abrégées) devient `{fichier, op, texte}` ; les lignes de résumé deviennent des champs."""
    d: Dict = {"resume": None, "fichiers": [], "migration": False, "reprises": 0, "retirees": [], "orphelines": [],
               "dormant": False, "lignes": []}
    fichier = None
    for l in sortie.splitlines():
        if l.startswith("à blanc · "):
            d["resume"] = l[len("à blanc · "):].split(" · rien n'est écrit")[0]
        elif l.startswith("dormant"):
            d["dormant"] = True
        elif l.startswith("--- "):
            fichier = l[4:].split(" (actuel)")[0]
        elif l.startswith("+++ ") or l.startswith("@@"):
            continue
        elif fichier and l[:1] in ("+", "-", " "):
            d["lignes"].append({"fichier": fichier, "op": "=" if l[:1] == " " else l[:1], "texte": l[1:]})
        elif l.startswith("à écrire : "):
            d["fichiers"] = [f.strip() for f in l[len("à écrire : "):].split(",") if f.strip()]
            fichier = None
        elif l.startswith("lignes reprises à l'identique dans le bloc : "):
            n = l[len("lignes reprises à l'identique dans le bloc : "):].split()[0]
            d["reprises"] = int(n) if n.isdigit() else 0
        elif l.startswith("lignes retirées par révocation : "):
            d["retirees"] = [n.strip() for n in l[len("lignes retirées par révocation : "):].split(",") if n.strip()]
        elif l.startswith("migration : "):
            d["migration"] = True
        elif l.startswith("ligne(s) coffre HORS bloc non reconnue(s) pour : "):
            reste = l[len("ligne(s) coffre HORS bloc non reconnue(s) pour : "):].split(" — ")[0]
            d["orphelines"] = [n.strip() for n in reste.split(",") if n.strip()]
    return d


def noms_du_diff(lignes: List[Dict], op: str) -> List[str]:
    """Les appareils dont une ligne d'accès apparaît dans le diff d'`authorized_keys` avec cette opération."""
    noms = []
    for l in lignes:
        if l["fichier"] == "authorized_keys" and l["op"] == op:
            m = RX_COMMANDE_PORTIER.search(l["texte"])
            if m and m.group(2) not in noms:
                noms.append(m.group(2))
    return noms
