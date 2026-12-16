"""Le portier du mode « seul » : `python3 -I portier_local.py <racine> <geste>`, lancé par la CLI, jamais par un humain.

    api <MÉTHODE> <route>   la requête (corps JSON sur l'entrée standard), la réponse {"statut", "corps"} sur une ligne
    ecrire-cles             les fichiers de clés (JSON sur l'entrée standard), comme `coffre-service ecrire-cles`
    initialiser             crée `<racine>/` : dépôt, configuration, journal (sans effet s'ils sont sains)

Même contrat que deploy/portier, donc transport.py ne distingue pas les deux : 0 réponse rendue, 75 rien n'a été fait,
76 issue inconnue, 77 commande refusée. Le moteur est appelé EN DIRECT (`metier.Service`) : il prend lui-même le verrou
d'écriture du dépôt, deux commandes simultanées passent donc l'une après l'autre."""
import json
import os
import re
import sys

sys.dont_write_bytecode = True
_PAQUET = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path[:0] = [os.path.join(_PAQUET, "service"), os.path.join(_PAQUET, "lib", "identite")]

APPAREIL = "ce-mac"  # = modes.APPAREIL_LOCAL ; ce fichier tourne seul, sans le paquet coffre_cli
LIMITE = 16 * 1024 * 1024
RX_ENTREE = re.compile(r"/v1/entrees/(perso|infra|serveur)/([0-9a-f]{32})")
RX_JOURNAL = re.compile(r"/v1/journal(?:\?depuis=([0-9A-Za-z:.%+_-]{1,64}))?")


def _dire(message, code):
    print("portier local : %s" % message, file=sys.stderr)
    return code


def _chemins(racine):
    from pathlib import Path

    from coffre_service.config import Chemins

    r = Path(racine)
    return Chemins(depot=r / "depot.git", socket=r / "sans-socket", config=r / "config", journal=r / "journal")


def initialiser(racine):
    from coffre_service import admin

    c = _chemins(racine)
    for dossier in (c.depot.parent, c.config, c.journal):
        dossier.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(dossier, 0o700)
    if not c.appareils.exists():
        temporaire = str(c.appareils) + ".neuf"
        with open(temporaire, "w", encoding="utf-8") as f:
            json.dump({"appareils": {APPAREIL: {"actif": True}}}, f)
        os.replace(temporaire, c.appareils)
    print(admin.initialiser(c.depot), file=sys.stderr)
    return 0


def api(racine, methode, route):
    from urllib.parse import unquote

    entree, journal = RX_ENTREE.fullmatch(route), RX_JOURNAL.fullmatch(route)
    admise = {"GET": route == "/v1/etat" or journal, "PUT": entree, "DELETE": entree, "POST": route == "/v1/lots"}
    if not admise.get(methode):
        return _dire("commande refusée", 77)
    from coffre_service import admin, metier

    c = _chemins(racine)
    if not (c.depot / "HEAD").is_file():
        return _dire("aucun dépôt dans %s : rien n'a été fait" % racine, 75)
    ecarts = admin.verifier_depot(c.depot)
    if ecarts:
        return _dire("dépôt refusé, rien n'a été fait : %s" % " ; ".join(ecarts), 75)
    service = metier.Service(c)
    if methode == "GET":
        if route == "/v1/etat":
            statut, corps = service.etat()
        else:
            refus = service.exiger(APPAREIL, "journal", "journal")
            statut, corps = refus or service.lire_journal(unquote(journal.group(1) or "") or None)
    else:
        octets = sys.stdin.buffer.read(LIMITE + 1)
        if len(octets) > LIMITE:
            return _dire("requête trop grande, rien n'a été fait", 77)
        if methode == "POST":
            statut, corps = service.lot(APPAREIL, octets)
        else:
            geste = service.put if methode == "PUT" else service.delete
            statut, corps = geste(APPAREIL, entree.group(1), entree.group(2), octets)
    print(json.dumps({"statut": statut, "corps": corps}, separators=(",", ":"), ensure_ascii=False))
    return 0


def ecrire_cles(racine):
    from coffre_service import admin

    print(json.dumps(admin.ecrire_cles(_chemins(racine), APPAREIL, sys.stdin.buffer.read(LIMITE)), separators=(",", ":")))
    return 0


def main(argv):
    os.umask(0o077)
    if len(argv) < 2 or not os.path.isabs(argv[0]):
        return _dire("usage : portier_local.py <racine> api|ecrire-cles|initialiser", 77)
    racine, geste, suite = argv[0], argv[1], argv[2:]
    if geste == "initialiser" and not suite:
        return initialiser(racine)
    if geste == "ecrire-cles" and not suite:
        return ecrire_cles(racine)
    if geste == "api" and len(suite) == 2:
        try:
            return api(racine, *suite)
        except Exception as e:  # noqa: BLE001 : l'écriture a pu avoir lieu avant la panne, jamais « rien n'a été fait »
            return _dire("panne (%s) : issue inconnue, relire" % type(e).__name__, 76)
    return _dire("commande refusée", 77)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
