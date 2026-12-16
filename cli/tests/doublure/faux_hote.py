#!/usr/bin/python3
"""Faux HÔTE de la mise en service (docs/API.md § 8) : ce que `ssh -o BatchMode=yes root@serveur <commande>` ferait.

    faux_hote.py <configuration.json> <commande…>

Il tient la place du préfixe `admin_hote` (et des commandes d'administration qui en dérivent) dans les bancs : chaque
commande que la mise en service envoie à l'hôte est reconnue PAR SA FORME EXACTE et jouée sur une arborescence d'hôte
du monde (`<racine>/boot/config/ssh/root/authorized_keys`, `<racine>/root/.ssh` lien vers ce dossier, comme sur
le serveur ; racine du coffre = le dossier du dépôt du serveur du banc). Les programmes joués sont les VRAIS :
`hote_distant.py` (reçu sur l'entrée standard, comme en production) et `deploy/synchroniseur`. Seuls ceux qui vivent
dans le conteneur sont remplacés : la file des demandes (doublure du guichet), la publication (celle du monde),
`coffre-service bundle` (`git bundle create` du dépôt du serveur).

- `python3 -I - <verbe…>`                         ⇒ python -I -, réglages COFFRE_MES_* vers ce même faux hôte ;
- `python3 -I /boot/config/coffre/synchroniseur …` ⇒ deploy/synchroniseur, réglages COFFRE_SYNC_* du monde ;
- `python3 -I /boot/config/coffre/enrolement file` ⇒ la file de la doublure du guichet ;
- `docker exec -i coffre coffre-service ecrire-cles --appareil <nom>` ⇒ la publication du monde ;
- `docker exec coffre coffre-service bundle /coffre/sauvegarde/depot.bundle` ⇒ git bundle create puis verify ;
- tout le reste ⇒ 127 (commande inconnue de l'hôte).

Un fichier `<racine>/panne` rend l'hôte injoignable (255, comme ssh). Chaque appel ajoute son argv au journal
`journal` : c'est lui qui prouve qu'aucune clé papier ne part en argument vers l'hôte.
"""
import json
import os
import shlex
import subprocess
import sys

SYNCHRONISEUR = "/boot/config/coffre/synchroniseur"
ENROLEMENT = "/boot/config/coffre/enrolement"


def main() -> int:
    chemin_config, argv = sys.argv[1], sys.argv[2:]
    with open(chemin_config) as f:
        c = json.load(f)
    with open(c["journal"], "a") as f:
        f.write(json.dumps(argv) + "\n")
    if os.path.exists(os.path.join(c["racine"], "panne")):
        sys.stderr.write("ssh: connect to host doublure.invalid port 22: Connection refused\n")
        return 255
    moi = [c["python"], os.path.abspath(__file__), chemin_config]
    base = {"PATH": "/usr/bin:/bin", "HOME": c["racine"], "LC_ALL": "C"}
    if argv[:3] == ["python3", "-I", "-"]:
        env = dict(base, COFFRE_MES_CLES=c["cles"], COFFRE_MES_CLES_VUES=c["cles_vues"], COFFRE_MES_RACINE=c["racine"],
                   COFFRE_MES_SYNCHRONISEUR=json.dumps(moi + ["python3", "-I", SYNCHRONISEUR, "--verifier"]),
                   COFFRE_MES_FILE=json.dumps(moi + ["python3", "-I", ENROLEMENT, "file"]),
                   COFFRE_MES_BUNDLE=json.dumps(moi + ["docker", "exec", "coffre", "coffre-service", "bundle",
                                                       "/coffre/sauvegarde/depot.bundle"]))
        os.execve(c["python"], [c["python"], "-I", "-"] + argv[3:], env)
    if argv[:3] == ["python3", "-I", SYNCHRONISEUR]:
        env = dict(base, COFFRE_SYNC_RACINE=c["racine"], COFFRE_SYNC_CLES=c["cles"], COFFRE_SYNC_CLES_VUES=c["cles_vues"],
                   COFFRE_SYNC_PORTIER="/boot/config/coffre/portier")
        os.execve(c["python"], [c["python"], "-I", c["synchroniseur"]] + argv[3:], env)
    if argv == ["python3", "-I", ENROLEMENT, "file"]:
        os.execve(c["python"], [c["python"], c["guichet"], c["dossier_guichet"], "file"], base)
    if argv[:6] == ["docker", "exec", "-i", "coffre", "coffre-service", "ecrire-cles"] and len(argv) == 8 \
            and argv[6] == "--appareil":
        publier = shlex.split(c["publier"])
        os.execve(publier[0], publier, dict(os.environ))
    if argv == ["docker", "exec", "coffre", "coffre-service", "bundle", "/coffre/sauvegarde/depot.bundle"]:
        dossier = os.path.join(c["racine"], "sauvegarde")
        os.makedirs(dossier, exist_ok=True)
        cible = os.path.join(dossier, "depot.bundle")
        temporaire = cible + ".tmp"
        git = [c["git"], "--git-dir=" + os.path.join(c["racine"], "depot.git")]
        r = subprocess.run(git + ["bundle", "create", temporaire, "main"], capture_output=True, env=base)
        if r.returncode == 0:
            r = subprocess.run(git + ["bundle", "verify", temporaire], capture_output=True, env=base)
        if r.returncode != 0:
            sys.stderr.write(r.stderr.decode("utf-8", "replace"))
            return 1
        os.replace(temporaire, cible)
        return 0
    sys.stderr.write("bash: %s: command not found\n" % (argv[0] if argv else ""))
    return 127


if __name__ == "__main__":
    sys.exit(main())
