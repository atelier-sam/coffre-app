"""Un ÉCRIVAIN de banc, dans son propre processus : le service réel (metier.Service), pointé sur un
coffre de banc par l'environnement (COFFRE_*, posé par banc_service.environnement).

    python3.11 ecrivain.py distincts <départ> <n> <top>     n créations d'ids neufs dans infra
    python3.11 ecrivain.py meme <id> <n> <top>              n versions du MÊME id, CAS relu sur 409
    python3.11 ecrivain.py crash <étape> avant|apres <id>   une écriture, SIGKILL autour d'une étape git

`<top>` : horodatage (secondes epoch) avant lequel l'écrivain ATTEND — tous partent ensemble,
sinon « concurrents » voudrait dire « les uns après les autres ».
Sortie : une ligne JSON (ce que l'écrivain a obtenu), pour que le banc confronte ce qui a été
ACQUITTÉ à ce que le dépôt contient.

Le crash est un vrai SIGKILL du processus : aucun `finally`, aucun nettoyage ne s'exécute —
exactement un OOM ou un `docker kill`. L'étape est reconnue par la sous-commande git.
"""
from __future__ import annotations

import json
import os
import signal
import sys
import time
from pathlib import Path

ICI = Path(__file__).resolve().parent
sys.path[:0] = [str(ICI.parents[2] / "service"), str(ICI.parent)]

from banc_service import corps_put_brut, ident  # noqa: E402
from coffre_service.config import depuis_environnement  # noqa: E402
from coffre_service.git import Git  # noqa: E402
from coffre_service.metier import Service  # noqa: E402


def attendre(top: float) -> None:
    while time.time() < top:
        time.sleep(0.005)


def main(argv) -> None:
    svc = Service(depuis_environnement())
    mode = argv[0]
    if mode == "distincts":
        depart, n, top = int(argv[1]), int(argv[2]), float(argv[3])
        attendre(top)
        resultats = []
        debut = time.time()
        for k in range(n):
            i = ident(depart + k)
            statut, corps = svc.put("mac-mini", "infra", i, corps_put_brut(svc, "infra"))
            resultats.append({"id": i, "statut": statut, "corps": corps})
        print(json.dumps({"resultats": resultats, "fenetre": [debut, time.time()]}))
    elif mode == "meme":
        i, n, top = argv[1], int(argv[2]), float(argv[3])
        attendre(top)
        reussis, conflits = [], 0
        while len(reussis) < n:
            etat = svc.depot.etat()
            version = etat.version("infra/%s/%s.age" % (i[:2], i)) or "absent"
            statut, corps = svc.put("mac-mini", "infra", i, corps_put_brut(svc, "infra", version))
            if statut in (200, 201):
                reussis.append(corps["version"])
            elif statut == 409 and corps["erreur"] == "version":
                conflits += 1
            else:
                print(json.dumps({"inattendu": [statut, corps]}))
                return
        print(json.dumps({"versions": reussis, "conflits": conflits}))
    elif mode == "crash":
        etape, quand, i = argv[1], argv[2], argv[3]
        vrai = Git.executer

        def executer(self, arguments, *a, **k):
            if arguments and arguments[0] == etape and quand == "avant":
                os.kill(os.getpid(), signal.SIGKILL)
            r = vrai(self, arguments, *a, **k)
            if arguments and arguments[0] == etape and quand == "apres":
                os.kill(os.getpid(), signal.SIGKILL)
            return r
        Git.executer = executer
        statut, corps = svc.put("mac-mini", "infra", i, corps_put_brut(svc, "infra"))
        print(json.dumps({"statut": statut, "corps": corps, "note": "l'étape visée n'a jamais été atteinte"}))
    else:
        raise SystemExit("mode inconnu : %s" % mode)


if __name__ == "__main__":
    main(sys.argv[1:])
