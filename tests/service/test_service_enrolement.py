"""Le guichet d'enrôlement et la file de l'approbateur (deploy/enrolement, API § 7.4, PLAN P4).

Joué par le VRAI interpréteur de l'hôte au plancher (/usr/bin/python3, 3.9, en `-I`), sur un FAUX hôte (dépôt nu,
spool) et de VRAIES demandes signées par de vraies clés ssh jetables. La notification passe par un faux notificateur
qui consigne ses arguments.

Contrôle positif d'abord dans chaque famille : une demande ADMISE est déposée et notifiée — sinon « tout est refusé »
serait vert sur tous les refus. Chaque refus est jugé par ce qu'il a ÉVITÉ : la file est restée vide (ou inchangée)
et aucune notification n'est partie.
"""
from __future__ import annotations

import base64
import importlib.machinery
import importlib.util
import json
import stat
import subprocess
import sys
import threading
import unicodedata  # identifiants de cas en ASCII : pytest échappe les accents, un nœud accentué ne se retrouve pas
from pathlib import Path

import pytest

from banc_service import RACINE
from banc_synchroniseur import Hote, Jeu, age, etat_signe, fiche, json_canon, registre

ENROLEMENT = RACINE / "deploy" / "enrolement"
PYTHON_HOTE = "/usr/bin/python3"  # le plancher 3.9 ; le serveur a 3.11
SOURCE = "192.0.2.7"


@pytest.fixture(scope="module")
def jeu(tmp_path_factory):
    return Jeu(tmp_path_factory.mktemp("cles-enrolement"))


@pytest.fixture
def hote(tmp_path, jeu):
    """Un hôte dont le dépôt porte une chaîne d'autorités et un registre v1 (mac-mini, portable)."""
    h = Hote(tmp_path, jeu)
    h.publier(etat_signe(jeu, registre(1, {"mac-mini": fiche(jeu.pub("mac-mini"), 1, ["lire:perso", "ecrire:perso"]),
                                           "portable": fiche(jeu.pub("portable"), 2, ["journal"])})))
    h.notifications = tmp_path / "notifications.jsonl"
    h.notificateur = tmp_path / "notifier"
    h.notificateur.write_text("#!/bin/sh\n/usr/bin/python3 -c 'import json,sys; print(json.dumps(sys.argv[1:]))' \"$@\" >> %s\n"
                              % h.notifications)
    h.notificateur.chmod(0o700)
    return h


def lancer(h, *argv, verbe=None, entree=b"", source=SOURCE, notificateur=None):
    env = {"PATH": "/usr/bin:/bin", "COFFRE_ENROLEMENT_RACINE": str(h.racine),
           "COFFRE_ENROLEMENT_NOTIFIER": str(notificateur or h.notificateur)}
    if verbe is not None:
        env["SSH_ORIGINAL_COMMAND"] = verbe
    if source is not None:
        env["SSH_CLIENT"] = "%s 50122 22" % source
    return subprocess.run([PYTHON_HOTE, "-I", str(ENROLEMENT), *argv], input=entree, capture_output=True, env=env,
                          timeout=60)


def ligne_demande(jeu, nom="iphone", capacites=("journal",), nonce="0" * 31 + "1", cle="iphone", **forcer) -> bytes:
    """Une ligne de dépôt : la demande (FORMAT § 11.7) signée par la clé qu'elle propose. `forcer` remplace un champ
    de la demande APRÈS sa fabrication (pour les refus de forme)."""
    demande = {"format": 1, "nom": nom, "ssh": jeu.pub(cle), "age": age(9), "capacites_demandees": sorted(capacites),
               "nonce": nonce}
    demande.update(forcer)
    octets = json_canon(demande)
    signature = jeu.signer(cle, octets, "coffre-demande").decode("ascii")
    return (json.dumps({"demande_b64": base64.b64encode(octets).decode("ascii"), "signature": signature}) + "\n").encode()


def deposer(h, ligne, **kw):
    return lancer(h, "guichet", verbe="deposer", entree=ligne, **kw)


def file(h):
    r = lancer(h, "file", source=None)
    assert r.returncode == 0, r.stderr.decode()
    return json.loads(r.stdout)["demandes"]


def notifications(h):
    try:
        return [json.loads(l) for l in h.notifications.read_text().splitlines()]
    except FileNotFoundError:
        return []


def module_cli(nom):
    """Un module de la CLI, consommateur de la file (la CLI lit coffre_identite depuis lib/identite)."""
    for chemin in (RACINE / "lib" / "identite", RACINE / "cli"):
        if str(chemin) not in sys.path:
            sys.path.append(str(chemin))
    return importlib.import_module("coffre_cli." + nom)


def refuse(h, r, fragment, code=77):
    assert r.returncode == code, (r.returncode, r.stderr.decode())
    assert fragment in r.stderr.decode(), r.stderr.decode()
    assert r.stdout == b""


# ── les autorités ─────────────────────────────────────────────────────────────────────────────────


def test_autorites_servies_telles_quelles(hote, jeu):
    r = lancer(hote, "guichet", verbe="autorites")
    assert r.returncode == 0, r.stderr.decode()
    assert r.stdout == etat_signe(jeu, b"{}")["cles/autorites.json"], "les octets du dépôt, à l'octet (l'ancre en dépend)"


def test_sans_chaine_d_autorites_l_enrolement_n_est_pas_ouvert(tmp_path, jeu):
    h = Hote(tmp_path, jeu)
    h.publier({"cles/perso.age": b"x"})
    h.notificateur = tmp_path / "rien"
    refuse(h, lancer(h, "guichet", verbe="autorites"), "l'enrôlement n'est pas ouvert")


def test_depot_illisible_75(tmp_path, jeu):
    h = Hote(tmp_path, jeu)  # dépôt nu SANS branche main
    h.notificateur = tmp_path / "rien"
    refuse(h, lancer(h, "guichet", verbe="autorites"), "dépôt illisible", code=75)


@pytest.mark.parametrize("argv,verbe,fragment", [
    (("guichet",), None, "session interactive"),
    (("guichet",), "file", "commande non admise"),
    (("guichet",), "autorites; id", "commande non admise"),
    (("guichet",), "deposer --remplacer", "commande non admise"),
    ((), None, "usage"),
    (("file", "x"), None, "usage"),
    (("guichet", "deposer"), "deposer", "usage"),
])
def test_rien_d_autre_n_est_admis(hote, argv, verbe, fragment):
    refuse(hote, lancer(hote, *argv, verbe=verbe), fragment)


# ── le dépôt ──────────────────────────────────────────────────────────────────────────────────────


def test_depot_nominal_file_et_notification(hote, jeu):
    ligne = ligne_demande(jeu)
    r = deposer(hote, ligne)
    assert r.returncode == 0, r.stderr.decode()
    [d] = file(hote)
    envoye = json.loads(ligne)
    assert (d["demande_b64"], d["signature"], d["origine"]) == (envoye["demande_b64"], envoye["signature"], SOURCE)
    assert 0 <= d["depuis_s"] <= 60 and len(d["id"]) == 16  # récente ; borne large, la machine peut être chargée
    [n] = notifications(hote)
    assert n[:4] == ["-e", "Coffre", "-s", "Demande d'accès : iphone"]
    message = " ".join(n)
    assert "journal" in message and SOURCE in message
    for interdit in (envoye["signature"][30:60], "0" * 31 + "1", jeu.pub("iphone").split()[1][:20]):
        assert interdit not in message, "la notification ne porte ni signature, ni nonce, ni clé"


def test_spool_prive(hote, jeu):
    assert deposer(hote, ligne_demande(jeu)).returncode == 0
    spool = hote.racine / "enrolement"
    assert stat.S_IMODE(spool.stat().st_mode) == 0o700
    for f in [*spool.iterdir(), *(spool / "demandes").iterdir()]:
        if f.is_file():
            assert stat.S_IMODE(f.stat().st_mode) == 0o600, f


def test_demande_lue_par_la_cli_comme_valide(hote, jeu):
    """Parité avec le consommateur : ce que la file rend, la CLI le juge valide (preuve de possession comprise)."""
    cli_enrolement = module_cli("enrolement")
    assert deposer(hote, ligne_demande(jeu)).returncode == 0
    [brut] = file(hote)
    autorites = etat_signe(jeu, b"{}")["cles/autorites.json"]
    jugee = cli_enrolement._juger(brut, autorites, ["mac-mini", "portable"])
    assert jugee.valide and jugee.code, jugee.motif


@pytest.mark.parametrize("cas,fragment", [
    ("sans saut de ligne", "terminée par un saut de ligne"),
    ("trop longue", "terminée par un saut de ligne"),
    ("deux lignes", "terminée par un saut de ligne"),
    ("JSON illisible", "JSON illisible"),
    ("clé en trop", "clés demande_b64, signature exactement"),
    ("base64 faux", "base64 d'un document JSON"),
    ("signature non armée", "enveloppe SSHSIG armée"),
    ("nom hors forme", "nom hors forme"),
    ("nom réservé", "est réservé"),
    ("capacité inconnue", "capacites_demandees"),
    ("capacités non triées", "capacites_demandees"),
    ("capacités de types mêlés", "capacites_demandees"),
    ("aucune capacité", "capacites_demandees"),
    ("clé de demande en trop", "demande : clés"),
    ("format 2", "format 1 attendu"),
    ("nonce hors forme", "nonce hors forme"),
    ("age hors forme", "age hors forme"),
], ids=lambda v: unicodedata.normalize("NFKD", v).encode("ascii", "ignore").decode().replace(" ", "_"))
def test_forme_refusee_rien_n_est_depose(hote, jeu, cas, fragment):
    bonne = ligne_demande(jeu)
    d = json.loads(bonne)
    lignes = {
        "sans saut de ligne": bonne[:-1],
        "trop longue": json.dumps(dict(d, signature=d["signature"] + " " * 5000)).encode() + b"\n",
        "deux lignes": bonne + bonne,
        "JSON illisible": b"{pas du json\n",
        "clé en trop": json.dumps(dict(d, origine="1.2.3.4")).encode() + b"\n",
        "base64 faux": json.dumps(dict(d, demande_b64="@@@")).encode() + b"\n",
        "signature non armée": json.dumps(dict(d, signature="AAAA")).encode() + b"\n",
        "nom hors forme": ligne_demande(jeu, nom="X"),
        "nom réservé": ligne_demande(jeu, nom="admin"),
        "capacité inconnue": ligne_demande(jeu, capacites=("voler",)),
        "capacités non triées": ligne_demande(jeu, capacites_demandees=["lire:infra", "journal"]),
        "capacités de types mêlés": ligne_demande(jeu, capacites_demandees=[1, "journal"]),
        "aucune capacité": ligne_demande(jeu, capacites_demandees=[]),
        "clé de demande en trop": ligne_demande(jeu, remplacer=True),
        "format 2": ligne_demande(jeu, format=2),
        "nonce hors forme": ligne_demande(jeu, nonce="ABC"),
        "age hors forme": ligne_demande(jeu, age="age1b" + "q" * 57),
    }
    refuse(hote, deposer(hote, lignes[cas]), fragment)
    assert file(hote) == [] and notifications(hote) == []


def test_nom_deja_inscrit_au_registre(hote, jeu):
    refuse(hote, deposer(hote, ligne_demande(jeu, nom="portable", cle="portable")), "déjà inscrit au registre")
    assert file(hote) == []
    assert deposer(hote, ligne_demande(jeu)).returncode == 0, "contrôle : un nom libre passe"


def test_registre_illisible_rien_n_est_juge(tmp_path, jeu):
    h = Hote(tmp_path, jeu)
    fichiers = etat_signe(jeu, b"{}")
    fichiers["cles/registre.json"] = b"{pas du json"
    h.publier(fichiers)
    h.notificateur = tmp_path / "rien"
    refuse(h, deposer(h, ligne_demande(jeu)), "registre illisible", code=75)
    assert file(h) == []


def test_sans_registre_seuls_les_noms_reserves_comptent(tmp_path, jeu):
    """Avant la première transition (dépôt qui ne porte que les autorités) : le guichet ouvre, aucun nom n'est pris."""
    h = Hote(tmp_path, jeu)
    h.publier({"cles/autorites.json": etat_signe(jeu, b"{}")["cles/autorites.json"]})
    h.notificateur = tmp_path / "notifier-absent"
    r = deposer(h, ligne_demande(jeu, nom="portable", cle="portable"))
    assert r.returncode == 0, r.stderr.decode()
    assert "notification non envoyée" in r.stderr.decode(), "un notificateur absent ne refuse pas le dépôt"


def test_meme_nom_deja_en_attente(hote, jeu):
    assert deposer(hote, ligne_demande(jeu)).returncode == 0
    refuse(hote, deposer(hote, ligne_demande(jeu, nonce="0" * 31 + "2", cle="intrus")), "déjà en attente")
    assert len(file(hote)) == 1 and len(notifications(hote)) == 1


def test_nonce_rejoue(hote, jeu):
    assert deposer(hote, ligne_demande(jeu)).returncode == 0
    refuse(hote, deposer(hote, ligne_demande(jeu, nom="autre", cle="intrus")), "nonce déjà présenté")
    assert len(file(hote)) == 1


def test_debit_par_adresse_source(hote, jeu):
    for i in range(3):
        r = deposer(hote, ligne_demande(jeu, nom="app-%d" % i, nonce="%032x" % (i + 10)))
        assert r.returncode == 0, r.stderr.decode()
    refuse(hote, deposer(hote, ligne_demande(jeu, nom="app-3", nonce="%032x" % 13)), "dépôts depuis %s" % SOURCE)
    r = deposer(hote, ligne_demande(jeu, nom="app-4", nonce="%032x" % 14), source="192.0.2.8")
    assert r.returncode == 0, "une autre adresse n'est pas comptée avec la première"
    assert len(file(hote)) == 4


def test_plafond_de_vingt_demandes(hote, jeu):
    for i in range(20):
        r = deposer(hote, ligne_demande(jeu, nom="app-%d" % i, nonce="%032x" % (i + 100)), source="192.0.2.%d" % (i + 10))
        assert r.returncode == 0, r.stderr.decode()
    refuse(hote, deposer(hote, ligne_demande(jeu, nom="app-20", nonce="%032x" % 999), source="198.51.100.1"),
           "la file est pleine")
    assert len(file(hote)) == 20 and len(notifications(hote)) == 20


def vieillir(h, secondes):
    """Recule la date de dépôt de chaque demande (l'horloge de l'hôte, seule à compter) et de ses mémoires."""
    spool = h.racine / "enrolement"
    for f in (spool / "demandes").glob("*.json"):
        d = json.loads(f.read_text())
        d["depose"] -= secondes
        f.write_text(json.dumps(d))
    for nom in ("nonces.json", "debit.json"):
        f = spool / nom
        f.write_text(json.dumps({k: [t - secondes for t in v] for k, v in json.loads(f.read_text()).items()}))


def test_expiration_a_quinze_minutes_mesuree_par_l_hote(hote, jeu):
    assert deposer(hote, ligne_demande(jeu)).returncode == 0
    vieillir(hote, 895)
    [d] = file(hote)
    assert d["depuis_s"] >= 895, "encore là à 15 minutes moins le temps du banc"
    vieillir(hote, 10)
    assert file(hote) == [], "expirée : purgée"
    assert list((hote.racine / "enrolement" / "demandes").glob("*.json")) == [], "le fichier est SUPPRIMÉ, pas caché"
    r = deposer(hote, ligne_demande(jeu))
    assert r.returncode == 0, "après expiration, le même nonce et le même nom repassent : %s" % r.stderr.decode()
    for nom in ("nonces.json", "debit.json"):
        memoire = json.loads((hote.racine / "enrolement" / nom).read_text())
        assert all(len(v) == 1 for v in memoire.values()) and len(memoire) == 1, \
            "%s oublie ce qui est sorti de la fenêtre : %r" % (nom, memoire)


def test_depots_concurrents_du_meme_nom_un_seul_passe(hote, jeu):
    lignes = [ligne_demande(jeu, nonce="%032x" % (i + 500)) for i in range(4)]
    resultats = [None] * 4

    def un(i):
        resultats[i] = deposer(hote, lignes[i], source="192.0.2.%d" % (i + 50))

    fils = [threading.Thread(target=un, args=(i,)) for i in range(4)]
    for f in fils:
        f.start()
    for f in fils:
        f.join(60)
    assert sorted(r.returncode for r in resultats) == [0, 77, 77, 77], [r.stderr.decode() for r in resultats]
    assert len(file(hote)) == 1


def test_notification_en_echec_ne_refuse_pas(hote, jeu, tmp_path):
    faux = tmp_path / "notifier-en-echec"
    faux.write_text("#!/bin/sh\nexit 3\n")
    faux.chmod(0o700)
    r = deposer(hote, ligne_demande(jeu), notificateur=faux)
    assert r.returncode == 0 and "notification non envoyée" in r.stderr.decode()
    assert len(file(hote)) == 1


def test_aucune_trace_python_vers_le_client(hote, jeu, tmp_path):
    """Un spool corrompu : le client lit un motif, jamais l'intérieur de l'hôte."""
    assert deposer(hote, ligne_demande(jeu)).returncode == 0
    (hote.racine / "enrolement" / "nonces.json").write_text("[1,2")
    r = deposer(hote, ligne_demande(jeu, nom="autre", nonce="%032x" % 77))
    assert r.returncode == 75 and b"Traceback" not in r.stderr, r.stderr.decode()


# ── parité des formes avec la CLI ─────────────────────────────────────────────────────────────────


def test_formes_identiques_a_celles_de_la_cli():
    chargeur = importlib.machinery.SourceFileLoader("enrolement_hote", str(ENROLEMENT))
    spec = importlib.util.spec_from_loader("enrolement_hote", chargeur)
    hote_mod = importlib.util.module_from_spec(spec)
    chargeur.exec_module(hote_mod)
    ancre, enrolement, R, signatures = (module_cli(n) for n in ("ancre", "enrolement", "registre", "signatures"))
    paires = [(hote_mod.RX_NOM, signatures.RX_NOM), (hote_mod.RX_SSH, signatures.RX_CLE_PUBLIQUE),
              (hote_mod.RX_AGE, ancre.RX_AGE), (hote_mod.RX_NONCE, ancre.RX_NONCE)]
    for a, b in paires:
        assert a.pattern == b.pattern
    assert hote_mod.CAPACITES == tuple(R.CAPACITES) and hote_mod.NOMS_RESERVES == tuple(R.NOMS_RESERVES)
    assert (hote_mod.EXPIRATION_S, hote_mod.MAX_ATTENTE) == (enrolement.EXPIRATION_S, enrolement.MAX_DEMANDES)
    assert enrolement.RX_ORIGINE.fullmatch("inconnue") and enrolement.RX_ORIGINE.fullmatch("2001:db8::7")
    assert enrolement.RX_ID.fullmatch("0123456789abcdef"), "l'identifiant de l'hôte est lisible par la CLI"
    assert enrolement.RX_ORIGINE.fullmatch("inconnue"), "l'origine par défaut de l'hôte est lisible par la CLI"
