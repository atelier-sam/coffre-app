"""coffre deposer — rend les secrets d'un service DEPUIS le coffre dans son fichier d'environnement.

    coffre deposer <correspondance> <hôte> <fichier-distant> [--conteneur NOM] [--essai]

Repris d'un ancien script `coffre-deposer`, quand le coffre est devenu la SEULE source des secrets : même contrat, mêmes codes, mêmes refus, même masquage, même programme
distant. Ce qui change, et pourquoi :
- il vit DANS le paquet de la CLI (R10) : plus jamais exécuté depuis un dossier synchronisé ;
- il lit les valeurs par la NOUVELLE lecture, en processus, à UN SEUL commit pour toutes les
  variables (un rendu ne mélange jamais deux états du coffre), avec la vérification complète
  (sceau, id, chaîne) : une entrée qui échoue est REFUSÉE par nom, rien n'est envoyé ;
- l'envoi distant est borné (un ssh muet ne gèle plus un déploiement).

<correspondance> — un fichier du dépôt du service, une ligne par secret, AUCUNE valeur :
    VARIABLE   service   champ        # commentaire libre

Sortie : 0 écrit (ou essai lu) ; 2 usage ; 3 refus avant tout envoi ; 4 échec distant.
"""
from __future__ import annotations

import base64
import json
import os
import re
import shlex
import sys
from typing import Dict, List, Tuple

import coffre_identite as ci

from . import processus
from .codes import ErreurCoffre
from .contexte import Contexte
from .depot import Lecteur

NOM_VARIABLE = re.compile(r"^[A-Z_][A-Z0-9_]*$")
NOM_COFFRE = re.compile(r"^[a-z0-9_]+$")

# ── Le programme DISTANT : exécuté par python3 sur l'hôte, valeurs lues sur son entrée ──
# Recopié OCTET POUR OCTET de l'ancien outil (ses bancs l'éprouvent) ; aucun secret dedans.
PROGRAMME_DISTANT = r'''
import json, os, subprocess, sys, time, glob, tempfile
fichier, conteneur, essai = sys.argv[1], sys.argv[2], sys.argv[3] == "1"
nouveaux = json.load(sys.stdin)

def lire_env(chemin):
    """(lignes brutes, {VAR: valeur}) — valeurs sans guillemets ; le premier gagne."""
    try:
        lignes = open(chemin, encoding="utf-8").read().splitlines()
    except FileNotFoundError:
        return [], {}
    valeurs = {}
    for l in lignes:
        s = l.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        cle, v = s.split("=", 1)
        cle = cle.strip()
        if cle.startswith("export "):
            cle = cle[7:].strip()
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
            v = v[1:-1]
        elif " #" in v:
            v = v.split(" #", 1)[0].rstrip()
        valeurs.setdefault(cle, v)
    return lignes, valeurs

lignes, actuels = lire_env(fichier)

env_conteneur = None
if conteneur:
    docker = os.environ.get("DOCKER", "docker")
    r = subprocess.run([docker, "inspect", conteneur, "--format", "{{json .Config.Env}}"],
                       capture_output=True, text=True)
    if r.returncode != 0:
        print(f"ERREUR conteneur « {conteneur} » introuvable ou illisible", flush=True)
        sys.exit(4)
    env_conteneur = {}
    for e in json.loads(r.stdout or "[]") or []:
        k, _, v = e.partition("=")
        env_conteneur.setdefault(k, v)

print("RAPPORT")
for var in sorted(nouveaux):
    v = nouveaux[var]
    f = "ajouté" if var not in actuels else ("identique" if actuels[var] == v else "modifié")
    if env_conteneur is None:
        c = "-"
    elif var not in env_conteneur:
        c = "absent du conteneur"
    else:
        c = "égal au conteneur" if env_conteneur[var] == v else "DIFFÉRENT du conteneur"
    print(f"{var}\t{f}\t{c}")

if essai:
    print("ESSAI rien n'est écrit")
    sys.exit(0)

dossier = os.path.dirname(os.path.abspath(fichier))
existe = os.path.exists(fichier)
if existe:
    st = os.stat(fichier)
    copie = f"{fichier}.avant-coffre-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}"
    with open(fichier, "rb") as src:
        contenu = src.read()
    fd = os.open(copie, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as dst:
        dst.write(contenu)
    for vieille in sorted(glob.glob(f"{glob.escape(fichier)}.avant-coffre-*"))[:-5]:
        os.remove(vieille)
    print(f"COPIE {copie}")

vus, sortie = set(), []
for l in lignes:
    s = l.strip()
    cle = s.split("=", 1)[0].strip() if ("=" in s and not s.startswith("#")) else None
    if cle and cle.startswith("export "):
        cle = cle[7:].strip()
    if cle in nouveaux:
        if cle in vus:
            continue                      # doublon : une seule ligne fait foi
        vus.add(cle)
        sortie.append(f"{cle}='{nouveaux[cle]}'")
    else:
        sortie.append(l)
for var in sorted(nouveaux):
    if var not in vus:
        sortie.append(f"{var}='{nouveaux[var]}'")

fd, tmp = tempfile.mkstemp(prefix=".coffre-deposer-", dir=dossier)
try:
    with os.fdopen(fd, "w", encoding="utf-8") as t:
        t.write("\n".join(sortie) + "\n")
        t.flush()
        os.fsync(t.fileno())
    os.chmod(tmp, 0o600)
    if existe:
        try:
            os.chown(tmp, st.st_uid, st.st_gid)
        except PermissionError:
            pass
    os.replace(tmp, fichier)
except BaseException:
    try: os.remove(tmp)
    except FileNotFoundError: pass
    raise
print(f"ÉCRIT {fichier} 0600")
'''


class Refus(Exception):
    def __init__(self, message: str, code: int = 3) -> None:
        super().__init__(message)
        self.message, self.code = message, code


def lire_correspondance(chemin: str) -> List[Tuple[str, str, str]]:
    try:
        texte = open(chemin, encoding="utf-8").read()
    except OSError as e:
        raise Refus(f"correspondance illisible : {chemin} ({e.strerror})", 2) from None
    entrees, vues = [], set()
    for n, brute in enumerate(texte.splitlines(), 1):
        ligne = brute.split("#", 1)[0].strip()
        if not ligne:
            continue
        morceaux = ligne.split()
        if len(morceaux) != 3:
            raise Refus(f"{chemin}:{n} — attendu « VARIABLE service champ », lu {len(morceaux)} mot(s)", 2)
        var, service, champ = morceaux
        if not NOM_VARIABLE.match(var) or not NOM_COFFRE.match(service) or not NOM_COFFRE.match(champ):
            raise Refus(f"{chemin}:{n} — nom invalide (VARIABLE en MAJUSCULES, service et champ en minuscules)", 2)
        if var in vues:
            raise Refus(f"{chemin}:{n} — {var} déclarée deux fois", 2)
        vues.add(var)
        entrees.append((var, service, champ))
    if not entrees:
        raise Refus(f"{chemin} ne déclare aucun secret", 2)
    return entrees


def lire_valeurs(entrees: List[Tuple[str, str, str]]) -> Dict[str, str]:
    """Toutes les valeurs à UN commit, chacune vérifiée ; la valeur est exactement ce que
    `coffre <service> <champ>` imprimerait, moins son `\\n` final."""
    ctx = Contexte()
    try:
        ctx.preparer_lecture()
    except ErreurCoffre as e:
        raise Refus("coffre illisible (%s) : rien n'est envoyé" % e.message) from None
    lecteur = Lecteur(ctx)
    valeurs, refus = {}, []
    for var, service, champ in entrees:
        try:
            _, _, champs = lecteur.trouver_secret(service, champ)
        except ErreurCoffre as e:
            refus.append(f"{var} ← {service}.{champ} : contrôle d'intégrité échoué ({e.message})")
            continue
        v = ci.sortie_lecture(champs["valeur"]).decode("utf-8")[:-1] if champs is not None else ""
        if not v:
            refus.append(f"{var} ← {service}.{champ} : absent ou vide dans le coffre")
        elif "\n" in v or "\r" in v:
            refus.append(f"{var} ← {service}.{champ} : valeur sur plusieurs lignes (un fichier d'environnement ne la porte pas)")
        elif "'" in v:
            refus.append(f"{var} ← {service}.{champ} : valeur avec une apostrophe (non représentable littéralement)")
        else:
            valeurs[var] = v
    if refus:
        raise Refus("rien n'est envoyé :\n  " + "\n  ".join(refus))
    return valeurs


def _executer(argv: List[str]) -> int:
    args, conteneur, essai = [], "", False
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--essai":
            essai = True
        elif a == "--conteneur":
            i += 1
            if i >= len(argv):
                raise Refus("--conteneur attend un nom", 2)
            conteneur = argv[i]
        elif a in ("-h", "--help"):
            print(__doc__)
            return 0
        elif a.startswith("--"):
            raise Refus(f"option inconnue : {a}", 2)
        else:
            args.append(a)
        i += 1
    if len(args) != 3:
        raise Refus("usage : coffre deposer <correspondance> <hôte> <fichier-distant> [--conteneur NOM] [--essai]", 2)
    correspondance, hote, fichier = args
    if not fichier.startswith("/"):
        raise Refus("le fichier distant doit être un chemin absolu", 2)

    valeurs = lire_valeurs(lire_correspondance(correspondance))
    programme = base64.b64encode(PROGRAMME_DISTANT.encode()).decode()
    distant = (
        f"f=$(mktemp) && printf %s {programme} | base64 -d > \"$f\" && "
        f"python3 \"$f\" {shlex.quote(fichier)} {shlex.quote(conteneur)} {'1' if essai else '0'}; "
        f"c=$?; rm -f \"$f\"; exit $c"
    )
    ssh = shlex.split(os.environ.get("COFFRE_DEPOSER_SSH", "/usr/bin/ssh -o BatchMode=yes -o ConnectTimeout=10"))
    borne = float(os.environ.get("COFFRE_DEPOSER_BORNE", "600"))
    r = processus.lancer([*ssh, hote, distant], entree=json.dumps(valeurs).encode("utf-8"), borne=borne)
    sortie = (r.sortie + r.erreur).decode("utf-8", "replace")
    # Le rapport ne porte que des noms et des verdicts ; par prudence, toute ligne qui
    # contiendrait une valeur est masquée avant affichage.
    for ligne in sortie.splitlines():
        if any(v in ligne for v in valeurs.values()):
            ligne = "[ligne masquée : elle contenait une valeur]"
        if ligne.startswith("RAPPORT"):
            print(f"{'VARIABLE':28} {'fichier':10} conteneur")
            continue
        morceaux = ligne.split("\t")
        print(f"{morceaux[0]:28} {morceaux[1]:10} {morceaux[2]}" if len(morceaux) == 3 else ligne)
    sys.stdout.flush()
    if r.borne_atteinte:
        print(f"coffre deposer : pas de réponse de l'hôte en {borne:g}s — le fichier distant a pu être écrit",
              file=sys.stderr)
        return 4
    if r.code != 0:
        print(f"coffre deposer : échec distant (code {r.code})", file=sys.stderr)
        return 4
    return 0


def main(argv: List[str]) -> int:
    try:
        return _executer(argv)
    except Refus as e:
        print(f"coffre deposer : {e.message}", file=sys.stderr)
        return e.code
