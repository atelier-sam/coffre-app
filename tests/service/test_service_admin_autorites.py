"""`ecrire-cles` étendu (API § 7.3) : les fichiers d'autorité de FORMAT § 11 passent par le SEUL chemin
d'administration, avec leurs formes gardées, et le dépôt les range sans jamais lâcher les cinq fichiers V1.

Le service ne VÉRIFIE aucune signature (rôle des appareils et du synchroniseur) : ces bancs tiennent les
FORMES — chemins fermés, tailles, objet JSON, enveloppe armée, paire fichier/signature dans le même lot,
transition écrite UNE fois — et l'inventaire du journal (`registre`, `transition`).
"""
from __future__ import annotations

import json

import pytest

from banc_service import A, B, LISTES, b64, fabriquer_age
from coffre_service import admin, depot
from coffre_service.depot import (CHEMINS_ADMIN, CHEMINS_V1, RX_MESSAGE, EtatInvalide, classer, est_chemin_admin,
                                  est_transition, verifier_arbre)

SIG = b"-----BEGIN SSH SIGNATURE-----\nU1NIU0lHAAAAAQ==\n-----END SSH SIGNATURE-----\n"
SHA = "a" * 40


def paquet(fichiers, versions=None):
    versions = versions or {}
    return json.dumps({"fichiers": {c: {"contenu_b64": b64(o), "version_attendue": versions.get(c, "absent")}
                                    for c, o in fichiers.items()}}).encode()


def ecrire(coffre, fichiers, versions=None):
    return admin.ecrire_cles(coffre.chemins, "mac-mini", paquet(fichiers, versions))


AUTORITES = b'{"format":1,"autorites":[]}'
REGISTRE = b'{"format":1,"version":1,"precedent":null,"appareils":{}}'
TRANSITION = b'{"format":1,"n":1,"type":"ajout"}'


# ── le message de commit : jusqu'à douze fichiers (neuf avant P7b : `cles/site.age` s'y ajoute) ──
@pytest.mark.parametrize("message, admis", [
    ("coffre/v1 cles 1 fichier", True), ("coffre/v1 cles 5 fichiers", True), ("coffre/v1 cles 9 fichiers", True),
    ("coffre/v1 cles 10 fichiers", True), ("coffre/v1 cles 11 fichiers", True), ("coffre/v1 cles 12 fichiers", True),
    ("coffre/v1 cles 13 fichiers", False), ("coffre/v1 cles 19 fichiers", False), ("coffre/v1 cles 120 fichiers", False),
    ("coffre/v1 cles 0 fichier", False), ("coffre/v1 cles 9 fichier ", False), ("coffre/v1 cles 012 fichiers", False),
    ("coffre/v1 cles 5 fichiers de Alice", False),
])
def test_message_de_commit_douze_fichiers_au_plus(message, admis):
    assert (RX_MESSAGE.fullmatch(message) is not None) == admis


# ── les chemins ──────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("chemin, classe", [
    ("cles/autorites.json", ("autorite", "cles/autorites.json")),
    ("cles/registre.json", ("autorite", "cles/registre.json")),
    ("cles/registre.json.sig", ("autorite", "cles/registre.json.sig")),
    ("cles/transitions/1.json", ("autorite", "cles/transitions/1.json")),
    ("cles/transitions/123456789.json.sig", ("autorite", "cles/transitions/123456789.json.sig")),
    ("cles/perso.age", ("cle", "cles/perso.age")),
    ("infra/.age-recipients", ("destinataires", "infra")),
])
def test_classer_les_fichiers_d_autorite(chemin, classe):
    assert classer(chemin) == classe


@pytest.mark.parametrize("chemin", [
    "cles/transitions/0.json", "cles/transitions/01.json", "cles/transitions/1.sig", "cles/transitions/1.json.sig.sig",
    "cles/transitions/1234567890.json", "cles/transitions/-1.json", "cles/transitions/a.json", "cles/transitions/1.json/x",
    "cles/transitions//1.json", "cles/transitions/../registre.json", "cles/registre.sig", "cles/registre.json.bak",
    "cles/autorites.json.sig", "cles/Autorites.json", "autorites.json", "/cles/registre.json", "cles/autre.age",
])
def test_chemins_d_autorite_hors_forme_sont_interdits(chemin):
    assert classer(chemin) is None and not est_chemin_admin(chemin)
    with pytest.raises(EtatInvalide):
        verifier_arbre({chemin: SHA})


def test_les_fichiers_d_autorite_entrent_dans_un_arbre_valide():
    verifier_arbre({c: SHA for c in CHEMINS_ADMIN})
    verifier_arbre({"cles/transitions/7.json": SHA, "cles/transitions/7.json.sig": SHA})
    assert est_transition("cles/transitions/7.json") and not est_transition("cles/registre.json")
    assert set(CHEMINS_V1) < set(CHEMINS_ADMIN) and len(CHEMINS_V1) == 5


# ── ecrire-cles : le chemin d'écriture ───────────────────────────────────────────────────────
def test_autorites_registre_et_transition_s_ecrivent_dans_un_seul_commit(coffre):
    sortie = ecrire(coffre, {"cles/autorites.json": AUTORITES, "cles/registre.json": REGISTRE,
                             "cles/registre.json.sig": SIG, "cles/transitions/1.json": TRANSITION,
                             "cles/transitions/1.json.sig": SIG})
    assert set(sortie["versions"]) == {"cles/autorites.json", "cles/registre.json", "cles/registre.json.sig",
                                       "cles/transitions/1.json", "cles/transitions/1.json.sig"}
    assert coffre.log("--format=%s|%an", "-1") == "coffre/v1 cles 5 fichiers|mac-mini\n"
    for chemin, octets in (("cles/autorites.json", AUTORITES), ("cles/registre.json", REGISTRE),
                           ("cles/transitions/1.json.sig", SIG)):
        assert depot.sha1_blob(octets) == coffre.version(chemin)
    # les cinq fichiers V1 sont intacts
    assert all(coffre.version(c) for c in CHEMINS_V1)
    # l'arbre complet se relit (verifier_arbre passe) et le dépôt reste sain
    assert admin.verifier_depot(coffre.chemins.depot) == []
    coffre.fsck()


def test_journal_registre_transition_et_cles(coffre):
    avant = len(coffre.journal())
    ecrire(coffre, {"cles/autorites.json": AUTORITES, "cles/registre.json": REGISTRE, "cles/registre.json.sig": SIG,
                    "cles/transitions/1.json": TRANSITION, "cles/transitions/1.json.sig": SIG})
    nouveaux = coffre.journal()[avant:]
    assert [(e["action"], e["magasin"], e["statut"]) for e in nouveaux] == [
        ("registre", None, "ok"), ("registre", None, "ok"), ("registre", None, "ok"),
        ("transition", None, "ok"), ("transition", None, "ok")]
    # un fichier V1 reste « cles »
    ecrire(coffre, {"perso/.age-recipients": ("%s\n%s\n" % (A, B)).encode()},
           {"perso/.age-recipients": coffre.version("perso/.age-recipients")})
    assert coffre.journal()[-1]["action"] == "cles"


def test_un_lot_de_huit_fichiers(coffre):
    """Les cinq V1 réécrits + autorités + registre + sa signature : `cles 8 fichiers` (≤ 9)."""
    versions = {c: coffre.version(c) for c in CHEMINS_V1}
    neufs = {
        "cles/perso.age": fabriquer_age(["p256tag", "X25519"]),
        "cles/secret.age": fabriquer_age(["X25519", "X25519"]),
        "perso/.age-recipients": ("# neuf\n%s\n" % LISTES["perso"][0]).encode(),
        "infra/.age-recipients": ("# neuf\n%s\n%s\n" % tuple(LISTES["infra"])).encode(),
        "serveur/.age-recipients": ("# neuf\n" + "\n".join(LISTES["serveur"]) + "\n").encode(),
        "cles/autorites.json": AUTORITES, "cles/registre.json": REGISTRE, "cles/registre.json.sig": SIG,
    }
    ecrire(coffre, neufs, versions)
    assert coffre.log("--format=%s", "-1") == "coffre/v1 cles 8 fichiers\n"


@pytest.mark.parametrize("fichiers, motif", [
    ({"cles/autorites.json": b"pas du json"}, "JSON illisible"),
    ({"cles/autorites.json": b"[1, 2]"}, "un objet JSON"),
    ({"cles/autorites.json": b"\xff\xfe"}, "JSON illisible"),
    ({"cles/autorites.json": b'{"a":"' + b"x" * 5000 + b'"}'}, "plus de 4 Kio"),
    # 64 Kio est aussi la borne générale d'un fichier de `ecrire-cles` (age.TAILLE_MAX) : elle parle la première
    ({"cles/registre.json": b'{"a":"' + b"x" * (64 * 1024) + b'"}', "cles/registre.json.sig": SIG}, "plus de 65536 octets"),
    ({"cles/transitions/1.json": b'{"a":"' + b"x" * (16 * 1024) + b'"}', "cles/transitions/1.json.sig": SIG},
     "plus de 16 Kio"),
    ({"cles/registre.json.sig": b"signature\n", "cles/registre.json": REGISTRE}, "enveloppe SSHSIG"),
    ({"cles/registre.json.sig": SIG + b"x", "cles/registre.json": REGISTRE}, "enveloppe SSHSIG"),
    ({"cles/registre.json.sig": SIG.replace(b"U1NI", "é".encode() * 2), "cles/registre.json": REGISTRE}, "enveloppe SSHSIG"),
    ({"cles/transitions/0.json": TRANSITION}, "chemin non admis"),
    ({"cles/transitions/01.json": TRANSITION}, "chemin non admis"),
    ({"cles/transitions/1.json.bak": TRANSITION}, "chemin non admis"),
    ({"cles/registre.sig": SIG}, "chemin non admis"),
])
def test_formes_refusees(coffre, fichiers, motif):
    avant = coffre.tete()
    with pytest.raises(admin.ErreurAdmin, match=motif):
        ecrire(coffre, fichiers)
    assert coffre.tete() == avant


@pytest.mark.parametrize("fichiers", [
    {"cles/registre.json": REGISTRE},
    {"cles/registre.json.sig": SIG},
    {"cles/transitions/1.json": TRANSITION},
    {"cles/transitions/1.json.sig": SIG},
    {"cles/registre.json": REGISTRE, "cles/transitions/1.json.sig": SIG},
])
def test_un_fichier_et_sa_signature_voyagent_ensemble(coffre, fichiers):
    avant = coffre.tete()
    with pytest.raises(admin.ErreurAdmin, match="PAR PAIRE"):
        ecrire(coffre, fichiers)
    assert coffre.tete() == avant


def test_autorites_n_a_pas_de_signature(coffre):
    """Contrôle positif : `autorites.json` seul passe (il est signé PAR le registre/les transitions, pas par un .sig)."""
    ecrire(coffre, {"cles/autorites.json": AUTORITES})
    assert coffre.version("cles/autorites.json")


def test_une_transition_s_ecrit_une_fois(coffre):
    ecrire(coffre, {"cles/transitions/1.json": TRANSITION, "cles/transitions/1.json.sig": SIG})
    v, vs = coffre.version("cles/transitions/1.json"), coffre.version("cles/transitions/1.json.sig")
    avant = coffre.tete()
    # rejouée « absent » : la comparaison-échange refuse (code 1) ; avec la version courante : refusée d'office (code 2)
    with pytest.raises(admin.ErreurAdmin, match="version actuelle") as e:
        ecrire(coffre, {"cles/transitions/1.json": b'{"format":1,"n":1,"type":"revocation"}',
                        "cles/transitions/1.json.sig": SIG})
    assert e.value.code == 1
    with pytest.raises(admin.ErreurAdmin, match="UNE fois") as e:
        ecrire(coffre, {"cles/transitions/1.json": b'{"format":1,"n":1,"type":"revocation"}',
                        "cles/transitions/1.json.sig": SIG}, {"cles/transitions/1.json": v,
                                                              "cles/transitions/1.json.sig": vs})
    assert e.value.code == 2
    assert coffre.tete() == avant
    # la transition suivante, elle, s'écrit
    ecrire(coffre, {"cles/transitions/2.json": TRANSITION, "cles/transitions/2.json.sig": SIG})
    assert coffre.version("cles/transitions/2.json")


def test_registre_et_autorites_se_remplacent_avec_leur_version(coffre):
    ecrire(coffre, {"cles/registre.json": REGISTRE, "cles/registre.json.sig": SIG})
    v, vs = coffre.version("cles/registre.json"), coffre.version("cles/registre.json.sig")
    suivant = b'{"format":1,"version":2,"precedent":"%s","appareils":{}}' % (b"0" * 64)
    ecrire(coffre, {"cles/registre.json": suivant, "cles/registre.json.sig": SIG + b""},
           {"cles/registre.json": v, "cles/registre.json.sig": vs})
    assert coffre.version("cles/registre.json") == depot.sha1_blob(suivant)


# ── « les cinq fichiers V1 sont TOUJOURS présents » ──────────────────────────────────────────
def test_sans_les_cinq_fichiers_v1_les_fichiers_d_autorite_ne_suffisent_pas(coffre_vide):
    """Dépôt neuf, sans clés : écrire des autorités d'abord est refusé — la règle n'est pas « cinq OU autorités »."""
    with pytest.raises(admin.ErreurAdmin, match="cinq fichiers de clés V1"):
        ecrire(coffre_vide, {"cles/autorites.json": AUTORITES, "cles/registre.json": REGISTRE,
                             "cles/registre.json.sig": SIG})
    assert coffre_vide.tete() is None


def test_la_ceremonie_initiale_porte_aussi_les_autorites(coffre_vide):
    fichiers = json.loads(coffre_vide.paquet_cles())["fichiers"]
    fichiers["cles/autorites.json"] = {"contenu_b64": b64(AUTORITES), "version_attendue": "absent"}
    sortie = admin.ecrire_cles(coffre_vide.chemins, "mac-mini", json.dumps({"fichiers": fichiers}).encode())
    assert len(sortie["versions"]) == 6
    assert coffre_vide.log("--format=%s", "-1") == "coffre/v1 cles 6 fichiers\n"
