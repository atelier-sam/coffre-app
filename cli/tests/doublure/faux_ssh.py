#!/usr/bin/python3
"""Faux `ssh` qui joue le PORTIER (docs/API.md § 1) devant la doublure du service.

    faux_ssh.py <configuration.json> [options ssh…] <hôte> <commande…>

- `git-upload-pack '<dépôt distant>'` ⇒ `git upload-pack` du dépôt « serveur » du banc, comme le
  portier réel (deploy/portier) : pour un appareil ACTIF seulement (sinon refus 77, garde de
  b771a3a), environnement RECONSTRUIT (aucune variable du client, donc pas de `GIT_PROTOCOL` :
  protocole v0, comme derrière le vrai sshd sans AcceptEnv), aucun crochet, `--strict --timeout=120` ;
- `api <MÉTHODE> <route>` (liste fermée du portier réel, `depuis` compris) ⇒ corps lu sur l'entrée
  standard (au plus 16 Mio + 1 octet : c'est le SERVICE qui juge la taille, 413 ou
  `lot_invalide`/`trop_grand`, jamais le portier ; rien pour un GET), appareil posé PAR LE
  PORTIER, UNE ligne `{"statut", "corps"}` ⇒ code 0 ;
- tout le reste ⇒ message sur stderr, code 77. Un refus a la forme de celui du portier réel,
  `portier : <motif> — refusé` : la CLI la reconnaît sur le chemin du fetch, où git perd le 77.

Chaque appel ajoute son argv au journal : c'est ce journal qui prouve qu'aucune valeur ne passe
en argument. Un SCÉNARIO (fichier JSON, une file d'étapes par genre d'appel) injecte les pannes :
`injoignable` (255 immédiat), `auth_refusee` (« Permission denied (publickey) », 255 : l'hôte a déjà retiré la clé), `muet` (paquets perdus : ne répond jamais), `muet_sigterm` (ignore
aussi SIGTERM), `reponse_perdue` (la requête est TRAITÉE, puis 255 sans réponse), `portier_75`
(rien n'est parti), `portier_76` (traitée, réponse perdue) et `portier_76_avant` (partie, non
traitée), `portier_77`, `illisible`, `statut` (réponse forcée, avec ou sans traitement), `proprietaire`
(upload-pack refusé : « dubious ownership »), `concurrent` (un autre appareil écrit juste avant).
"""
import fcntl
import json
import os
import re
import signal
import sys
import time

ICI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ICI)
import service  # noqa: E402

OPTIONS_A_VALEUR = set("BbcDEeFIiJLlmOoPpQRSWw")
LIMITE = 16 * 1024 * 1024
ROUTES = re.compile(r"(GET) (/v1/etat|/v1/journal(\?depuis=[0-9A-Za-z:.%+_-]{1,64})?)"
                    r"|(PUT|DELETE) (/v1/entrees/(perso|infra|serveur)/[0-9a-f]{32})|(POST) (/v1/lots)")


def etape(config, genre):
    chemin = config.get("scenario")
    if not chemin or not os.path.exists(chemin):
        return {"type": "normal"}
    with open(chemin, "r+") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        d = json.load(f)
        file_ = d.get(genre) or []
        e = file_.pop(0) if file_ else {"type": d.get("defaut_" + genre, "normal")}
        d[genre] = file_
        f.seek(0)
        f.truncate()
        json.dump(d, f)
    return e if isinstance(e, dict) else {"type": e}


def refuser(motif):
    """deploy/portier, `refuser()` : même forme de message, même code."""
    sys.stderr.write("portier : %s — refusé\n" % motif)
    sys.exit(77)


def journaliser(config, genre, argv):
    with open(config["journal_argv"], "a") as f:
        f.write(json.dumps({"genre": genre, "argv": argv}) + "\n")


def panne(e):
    t = e["type"]
    if t == "injoignable":
        sys.stderr.write("ssh: connect to host doublure port 22: Connection refused\n")
        sys.exit(255)
    if t == "auth_refusee":  # sshd renvoie l'appareil AVANT le portier (sa ligne authorized_keys est retirée : R9)
        sys.stderr.write("alice@doublure: Permission denied (publickey).\n")
        sys.exit(255)
    if t in ("muet", "muet_sigterm"):
        if t == "muet_sigterm":
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
        time.sleep(3600)
        sys.exit(255)
    if t == "portier_75":
        sys.stderr.write("portier : socket du service injoignable\n")
        sys.exit(75)
    if t == "portier_77":
        refuser("commande refusée (scénario)")
    if t == "portier_76_avant":  # la requête est partie ; ici, le service ne l'a pas vue
        sys.stderr.write("portier : réponse perdue (curl 28) — la requête a pu être traitée : relire\n")
        sys.exit(76)


def main():
    config = json.load(open(sys.argv[1]))
    args = sys.argv[2:]
    i = 0
    while i < len(args) and args[i].startswith("-"):
        a = args[i]
        i += 2 if (len(a) == 2 and a[1] in OPTIONS_A_VALEUR) else 1
    if i >= len(args):
        sys.stderr.write("faux ssh : hôte manquant\n")
        sys.exit(255)
    commande = " ".join(args[i + 1:])
    distant = config.get("depot_distant", "/coffre/depot.git")
    if commande == "git-upload-pack '%s'" % distant:
        journaliser(config, "upload-pack", sys.argv[2:])
        e = etape(config, "upload-pack")
        panne(e)
        if config["appareil"] not in config["appareils_actifs"]:
            refuser("appareil « %s » inactif ou inconnu : lecture du dépôt refusée" % config["appareil"])
        if e["type"] == "proprietaire":
            sys.stderr.write("fatal: detected dubious ownership in repository at '%s'\n" % config["depot"])
            sys.exit(128)
        git = config.get("git", "/usr/bin/git")
        env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": "/", "LC_ALL": "C",
               "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null"}
        os.execve(git, [git, "-c", "safe.directory=" + config["depot"], "-c", "core.hooksPath=/dev/null",
                        "upload-pack", "--strict", "--timeout=120", config["depot"]], env)
    m = re.fullmatch(r"api (.+)", commande)
    if not m or not ROUTES.fullmatch(m.group(1)):
        journaliser(config, "refus", sys.argv[2:])
        refuser("commande non admise")
    journaliser(config, "api", sys.argv[2:])
    e = etape(config, "api")
    panne(e)
    methode, route = m.group(1).split(" ", 1)
    if e["type"] == "concurrent":
        # Un AUTRE appareil écrit juste avant que notre requête soit traitée : la course réelle
        # que le 409 `version` résout.
        autre = service.Depot(config["depot"], config.get("git", "/usr/bin/git"))
        for ops in e["lots"]:
            statut, reponse = service.traiter(autre, "autre-appareil", ["autre-appareil"], "POST", "/v1/lots",
                                              json.dumps({"operations": ops}).encode())
            if statut != 200:  # un scénario qui n'a pas eu lieu ne doit pas passer pour une course
                sys.stderr.write("faux ssh : écriture concurrente du scénario REFUSÉE (%d %s)\n" % (statut, reponse))
                sys.exit(70)
    corps = b"" if methode == "GET" else sys.stdin.buffer.read(LIMITE + 1)  # le portier : `head -c`
    if e["type"] == "illisible":
        sys.stdout.write("pas du json\n")
        sys.exit(0)
    if e["type"] == "statut" and not e.get("traiter"):
        sys.stdout.write(json.dumps({"statut": e["statut"], "corps": e.get("corps", {})}) + "\n")
        sys.exit(0)
    depot = service.Depot(config["depot"], config.get("git", "/usr/bin/git"))
    statut, reponse = service.traiter(depot, config["appareil"], config["appareils_actifs"], methode, route, corps)
    if e["type"] == "reponse_perdue":
        sys.exit(255)
    if e["type"] == "portier_76":  # la requête est partie ET traitée, la réponse s'est perdue
        sys.stderr.write("portier : réponse perdue (curl 52) — la requête a pu être traitée : relire\n")
        sys.exit(76)
    if e["type"] == "statut":
        statut, reponse = e["statut"], e.get("corps", {})
    sys.stdout.write(json.dumps({"statut": statut, "corps": reponse}) + "\n")
    sys.exit(0)


if __name__ == "__main__":
    main()
