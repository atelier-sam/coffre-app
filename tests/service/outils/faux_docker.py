#!/usr/bin/env python3
"""Une DOUBLURE de `docker` pour les bancs du déployeur et du crochet — assez fidèle pour que le
script d'hôte ne sache pas qu'il n'est pas sur le serveur, sans jamais toucher un vrai démon.

État : un fichier JSON (FAUX_DOCKER_ETAT) — conteneurs (nom → image, révision, en marche…),
images (étiquette → id, révision), scénario (ce qui doit réussir ou échouer), et `racine` : le
dossier de l'hôte (bancs) où vivent depot.git, run/, config/, journal/, sauvegarde/.
Journal : chaque appel, une ligne JSON dans FAUX_DOCKER_JOURNAL — le banc y lit ce que le script
a fait (et surtout ce qu'il n'a PAS fait : aucun `rm`).

Ce qui est VRAI dans cette doublure, parce que c'est ce que le déployeur éprouve :
  · `docker run … verifier|initialiser` joue le VRAI `coffre-service` sur le dépôt monté ;
  · `docker exec coffre coffre-service gc|bundle` aussi (le crochet) ;
  · un conteneur « sain » en marche SERT le socket de l'hôte (<racine>/run/api.sock) : un petit
    serveur qui répond {"ok":true} à /sante — le déployeur le sonde par curl, comme en vrai ;
  · `compose config` lit le VRAI compose du commit, avec son interpolation `${VAR:?…}`.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

ETAT = Path(os.environ["FAUX_DOCKER_ETAT"])
JOURNAL = Path(os.environ["FAUX_DOCKER_JOURNAL"])
SERVICE = Path(__file__).resolve().parents[3] / "service"
# Le format EXACT de deploy/sonde-kuma : un autre format de santé est refusé (code 2), pour
# que la sonde ne puisse pas changer de format sans que ses bancs le voient.
FORMAT_SONDE_KUMA = ('{{.State.Status}}|{{if .State.Health}}{{.State.Health.Status}}|'
                     '{{.State.Health.FailingStreak}}{{else}}aucune|0{{end}}|'
                     '{{index .Config.Labels "org.opencontainers.image.revision"}}')


def charger():
    return json.loads(ETAT.read_text())


def sauver(e):
    ETAT.write_text(json.dumps(e, indent=1))


def journaliser(argv):
    with JOURNAL.open("a") as f:
        f.write(json.dumps(argv) + "\n")


def id_image(graine):
    return "sha256:" + hashlib.sha256(graine.encode()).hexdigest()


def serveur_sante(socket_hote):
    code = (
        "import socket, os, sys\n"
        "p = sys.argv[1]\n"
        "if os.path.lexists(p): os.unlink(p)\n"
        "s = socket.socket(socket.AF_UNIX); s.bind(p); s.listen(8)\n"
        "while True:\n"
        "    c, _ = s.accept(); d = b''\n"
        "    while b'\\r\\n\\r\\n' not in d:\n"
        "        m = c.recv(4096)\n"
        "        if not m: break\n"
        "        d += m\n"
        "    corps = b'{\"ok\":true}'\n"
        "    c.sendall(b'HTTP/1.1 200 OK\\r\\nContent-Type: application/json\\r\\nContent-Length: %d\\r\\nConnection: close\\r\\n\\r\\n' % len(corps) + corps)\n"
        "    c.close()\n")
    p = subprocess.Popen([sys.executable, "-c", code, socket_hote], start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(100):
        if os.path.exists(socket_hote):
            break
        time.sleep(0.02)
    return p.pid


def arreter_serveur(c):
    pid = c.pop("serveur", None)
    if pid:
        try:
            os.killpg(pid, signal.SIGTERM)
        except OSError:
            pass


def demarrer(e, nom):
    c = e["conteneurs"][nom]
    c["running"] = True
    if e["scenario"].get("sante", {}).get(c["revision"], "ok") == "ok":
        c["serveur"] = serveur_sante(os.path.join(e["racine"], "run", "api.sock"))


def service(env_sup, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("COFFRE_")}
    env.update(env_sup)
    env["PYTHONPATH"] = str(SERVICE)
    return subprocess.run([sys.executable, "-m", "coffre_service", *args], env=env, capture_output=True, text=True)


def interpoler(texte):
    def remplacer(m):
        nom, reste = m.group(1), m.group(2) or ""
        valeur = os.environ.get(nom, "")
        if reste.startswith(":?") and not valeur:
            sys.stderr.write("error while interpolating: required variable %s is missing a value: %s\n" % (nom, reste[2:]))
            sys.exit(15)
        return valeur
    return re.sub(r"\$\{([A-Z_]+)(:\?[^}]*)?\}", remplacer, texte)


def main(argv):
    journaliser(argv)
    e = charger()
    if not argv:
        return 1
    cmd, reste = argv[0], argv[1:]
    conteneurs = e["conteneurs"]

    if cmd == "rm" or (cmd == "container" and reste[:1] == ["rm"]):
        sys.stderr.write("DOUBLURE : docker rm est INTERDIT par la règle du propriétaire\n")
        return 1

    if cmd == "inspect":
        fmt = reste[reste.index("--format") + 1] if "--format" in reste else "{{json .}}"
        noms = [a for i, a in enumerate(reste) if a != "--format" and (i == 0 or reste[i - 1] != "--format")]
        nom = noms[0]
        if nom not in conteneurs:
            sys.stderr.write("Error: No such object: %s\n" % nom)
            return 1
        c = conteneurs[nom]
        if fmt == "{{json .}}":
            print(json.dumps({"Image": c["image"], "Config": {"Image": c["config_image"], "Labels": {
                "org.opencontainers.image.revision": c["revision"], "com.docker.compose.project": c.get("projet", "")}},
                "State": {"Running": c["running"]}}))
        elif fmt == "{{.State.Running}}":
            print("true" if c["running"] else "false")
        elif fmt == FORMAT_SONDE_KUMA:
            # deploy/sonde-kuma — sortie MESURÉE du vrai docker le 2026-09-28 sur le serveur :
            # « running|healthy|0|8c1aac1a… », et « …|aucune|0|… » pour un conteneur sans HEALTHCHECK.
            statut = c.get("statut", "running" if c["running"] else "exited")
            if c.get("sans_sante"):
                print("%s|aucune|0|%s" % (statut, c["revision"]))
            else:
                print("%s|%s|%d|%s" % (statut, c.get("sante", "healthy"), c.get("echecs", 0), c["revision"]))
        elif "{{" in fmt and "State.Health" in fmt:
            # Un format de santé que la doublure ne connaît pas : la sonde a changé sans elle.
            sys.stderr.write("DOUBLURE : format inconnu %r — mettre FORMAT_SONDE_KUMA à jour\n" % fmt)
            return 2
        else:
            print("%s %d %s %s" % ("true" if c["running"] else "false", c.get("restarts", 0), c["image"], c["revision"]))
        return 0

    if cmd == "tag":
        source, cible = reste
        trouvee = next((i for t, i in e["images"].items() if t == source or i["id"] == source), None)
        if trouvee is None:
            return 1
        e["images"][cible] = dict(trouvee)
        sauver(e)
        return 0

    if cmd == "build":
        etiquette = reste[reste.index("-t") + 1]
        revision = next(a.split("=", 1)[1] for a in reste if a.startswith("REVISION="))
        if e["scenario"].get("build") == "echec":
            print("ERROR: failed to solve: process \"pip install\" did not complete successfully")
            return 1
        if e["scenario"].get("build") == "revision_fausse":
            revision = "0" * 40
        e["images"][etiquette] = {"id": id_image(etiquette + revision), "revision": revision}
        sauver(e)
        print("#12 naming to docker.io/library/%s done" % etiquette)
        return 0

    if cmd == "image" and reste[:1] == ["inspect"]:
        img = e["images"].get(reste[1])
        if img is None:
            return 1
        print(img["revision"])
        return 0

    if cmd == "run":
        depot = next(re.search(r"source=([^,]+)", a).group(1) for a in reste if a.startswith("type=bind,"))
        image = next(a for a in reste if a.startswith(("coffre:",)) and "=" not in a)
        commande = reste[reste.index(image) + 1:]
        if image not in e["images"]:
            return 125
        if commande[:1] == ["verifier"] and e["scenario"].get("verifier") == "echec":
            print('{"sain":false,"ecarts":["réglage gc.auto = \'1\' au lieu de \'0\'"]}')
            return 1
        if commande[:1] == ["initialiser"]:
            r = service({}, "initialiser", depot)
        else:
            r = service({"COFFRE_DEPOT": depot}, *commande)
        sys.stdout.write(r.stdout)
        sys.stderr.write(r.stderr)
        return r.returncode

    if cmd == "compose":
        projet = reste[reste.index("-p") + 1]
        fichier = reste[reste.index("-f") + 1]
        if "config" in reste:
            import yaml
            print(json.dumps(yaml.safe_load(interpoler(Path(fichier).read_text()))))
            return 0
        if "up" in reste:
            if "coffre" in conteneurs:
                sys.stderr.write('Error: Conflict. The container name "/coffre" is already in use\n')
                return 1
            etiquette = "coffre:" + os.environ["COFFRE_TAG"]
            img = e["images"][etiquette]
            conteneurs["coffre"] = {"image": img["id"], "config_image": etiquette, "revision": img["revision"],
                                    "running": False, "projet": projet}
            demarrer(e, "coffre")
            sauver(e)
            return 0
        return 1

    if cmd == "stop":
        nom = reste[-1]
        if nom not in conteneurs:
            return 1
        arreter_serveur(conteneurs[nom])
        conteneurs[nom]["running"] = False
        sauver(e)
        print(nom)
        return 0

    if cmd == "start":
        nom = reste[-1]
        if nom not in conteneurs:
            return 1
        demarrer(e, nom)
        sauver(e)
        print(nom)
        return 0

    if cmd == "rename":
        ancien, neuf = reste
        if ancien not in conteneurs or neuf in conteneurs:
            return 1
        conteneurs[neuf] = conteneurs.pop(ancien)
        sauver(e)
        return 0

    if cmd == "exec":
        nom, commande = reste[0], reste[1:]
        c = conteneurs.get(nom)
        if c is None or not c["running"]:
            sys.stderr.write("Error response from daemon: container %s is not running\n" % nom)
            return 1
        if commande == ["coffre-service", "sonde"]:
            return 0 if c.get("serveur") else 1
        if commande[:2] == ["coffre-service", "gc"]:
            if e["scenario"].get("gc") == "echec":
                sys.stderr.write("coffre-service: fsck après gc : error: object corrupt\n")
                return 3
            r = service({"COFFRE_DEPOT": os.path.join(e["racine"], "depot.git")}, "gc")
        elif commande[:2] == ["coffre-service", "bundle"]:
            cible = commande[2].replace("/coffre/", e["racine"].rstrip("/") + "/", 1)
            r = service({"COFFRE_DEPOT": os.path.join(e["racine"], "depot.git")}, "bundle", cible)
        else:
            return 1
        sys.stdout.write(r.stdout)
        sys.stderr.write(r.stderr)
        return r.returncode

    sys.stderr.write("DOUBLURE : commande docker non prévue : %s\n" % argv)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
