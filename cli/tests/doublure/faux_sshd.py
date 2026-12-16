#!/usr/bin/python3
"""Faux `ssh` du mode SERVICE RÉEL : il ne fait QUE ce que fait sshd devant une commande forcée.

    faux_sshd.py <configuration.json> [options ssh…] <hôte> <commande…>

Ce que sshd fait, et donc ce que fait ce script — rien de plus :
- le client ssh RECOLLE les arguments de la commande distante avec des espaces ; sshd la remet
  telle quelle dans `SSH_ORIGINAL_COMMAND` (absente pour une session interactive) ;
- la commande FORCÉE de `authorized_keys` s'exécute à sa place — ici
  `bash deploy/portier mac-mini`, comme `command="bash /boot/config/coffre/portier mac-mini"` ;
- son environnement est RECONSTRUIT : aucune variable du client ne passe (aucun `AcceptEnv` sur
  le serveur, mesuré par l'agent A) — donc pas de `GIT_PROTOCOL` : git parle en protocole v0,
  comme en production. `COFFRE_PORTIER_RACINE` est le seul ajout, et c'est un réglage de BANC du
  portier (son défaut, /mnt/cache/appdata/coffre, ne doit jamais être visé ici).

Chaque appel ajoute son argv au journal, au même format que le faux ssh de la doublure : les
bancs qui prouvent « aucune valeur en argument » lisent ce journal dans les deux modes.
Aucun scénario de panne : en mode réel, les pannes sont celles du réel (service arrêté ⇒ 75).
"""
import json
import os
import sys

OPTIONS_A_VALEUR = set("BbcDEeFIiJLlmOoPpQRSWw")


def main():
    with open(sys.argv[1]) as f:
        config = json.load(f)
    args = sys.argv[2:]
    i = 0
    while i < len(args) and args[i].startswith("-"):
        a = args[i]
        i += 2 if (len(a) == 2 and a[1] in OPTIONS_A_VALEUR) else 1
    if i >= len(args):
        sys.stderr.write("faux sshd : hôte manquant\n")
        sys.exit(255)
    commande = " ".join(args[i + 1:])
    genre = "upload-pack" if commande.startswith("git-upload-pack") else ("api" if commande.startswith("api ") else "autre")
    with open(config["journal_argv"], "a") as f:
        f.write(json.dumps({"genre": genre, "argv": args}) + "\n")
    env = {
        "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
        "HOME": config["home_distant"],
        "USER": "root", "LOGNAME": "root", "SHELL": "/bin/bash",
        "SSH_CONNECTION": "127.0.0.1 50000 127.0.0.1 22", "SSH_CLIENT": "127.0.0.1 50000 22",
        "COFFRE_PORTIER_RACINE": config["racine_portier"],
    }
    if i + 1 < len(args):
        env["SSH_ORIGINAL_COMMAND"] = commande
    os.execve("/bin/bash", ["/bin/bash", config["portier"], config["appareil"]], env)


if __name__ == "__main__":
    main()
