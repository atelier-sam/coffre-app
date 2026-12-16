"""Les routes d'API.md § 2 : formes EXACTES des réponses, codes, et « rien d'écrit » à chaque refus.

Chaque refus est éprouvé sur ses DEUX faces : le code et le corps attendus, ET l'absence d'effet
(la tête n'a pas bougé, aucun événement `ok` au journal). Un refus qui écrirait quand même serait
vert sur le code seul.
"""
from __future__ import annotations

import base64
import json

import pytest

from banc_service import (TYPES, b64, corps_put, entree_pour, fabriquer_age, ident, sha1_blob)

ID1, ID2, ID3 = ident(1), ident(2), ident(3)


def chemin(magasin, i):
    return "%s/%s/%s.age" % (magasin, i[:2], i)


def put(client, magasin, i, corps):
    return client.put("/v1/entrees/%s/%s" % (magasin, i), content=json.dumps(corps))


def rien_ecrit(coffre, tete_avant):
    assert coffre.tete() == tete_avant, "la tête a bougé malgré le refus"
    assert not [e for e in coffre.journal() if e["statut"] == "ok" and e["action"] != "cles"], \
        "un événement « ok » d'écriture au journal malgré le refus"


# ── /sante et /v1/etat ─────────────────────────────────────────────────────────────────────────
def test_sante_ne_rend_que_ok(client):
    r = client.get("/sante", headers={"X-Coffre-Appareil": ""})
    assert r.status_code == 200
    assert r.content == b'{"ok":true}', "« /sante » ne rend RIEN d'autre que {ok} (M4)"


def test_sante_sans_appareil_repond(coffre):
    from fastapi.testclient import TestClient

    from coffre_service.api import creer_app
    with TestClient(creer_app(coffre.chemins), base_url="http://coffre") as c:
        assert c.get("/sante").json() == {"ok": True}
        assert c.get("/v1/etat").status_code == 403, "toute autre route exige l'appareil"


def test_sante_dit_non_quand_le_depot_manque(coffre, client):
    coffre.chemins.depot.rename(coffre.chemins.depot.with_name("ailleurs.git"))
    r = client.get("/sante")
    assert (r.status_code, r.json()) == (500, {"ok": False})


def test_etat_rend_tete_et_compte(client, coffre):
    r = client.get("/v1/etat")
    assert r.status_code == 200
    assert r.json() == {"tete": coffre.tete(), "compte": {"perso": 0, "infra": 0, "serveur": 0}}
    assert put(client, "infra", ID1, corps_put(coffre, "infra")).status_code == 201
    assert put(client, "serveur", ID2, corps_put(coffre, "serveur")).status_code == 201
    assert client.get("/v1/etat").json() == {"tete": coffre.tete(), "compte": {"perso": 0, "infra": 1, "serveur": 1}}


def test_etat_d_un_depot_vide(coffre_vide):
    from fastapi.testclient import TestClient

    from coffre_service.api import creer_app
    with TestClient(creer_app(coffre_vide.chemins), base_url="http://coffre",
                    headers={"X-Coffre-Appareil": "mac-mini"}) as c:
        assert c.get("/v1/etat").json() == {"tete": None, "compte": {"perso": 0, "infra": 0, "serveur": 0}}


def test_documentation_interactive_coupee(client):
    for route in ("/docs", "/redoc", "/openapi.json"):
        r = client.get(route)
        assert (r.status_code, r.json()) == (404, {"erreur": "route_inconnue"}), route


# ── PUT ────────────────────────────────────────────────────────────────────────────────────────
def test_put_cree_201_puis_version_200(client, coffre):
    f1 = entree_pour("infra")
    r = put(client, "infra", ID1, corps_put(coffre, "infra", f1))
    assert r.status_code == 201
    assert r.json() == {"version": sha1_blob(f1), "commit": coffre.tete()}
    assert coffre.version(chemin("infra", ID1)) == sha1_blob(f1)
    f2 = entree_pour("infra")
    r = put(client, "infra", ID1, corps_put(coffre, "infra", f2, version=sha1_blob(f1)))
    assert r.status_code == 200
    assert r.json() == {"version": sha1_blob(f2), "commit": coffre.tete()}
    assert coffre.log("--format=%s").splitlines()[:2] == [
        "coffre/v1 ecrire infra/%s" % ID1[:8], "coffre/v1 ecrire infra/%s" % ID1[:8]]


def test_put_version_perimee_409_et_rien_ecrit(client, coffre):
    f1 = entree_pour("infra")
    put(client, "infra", ID1, corps_put(coffre, "infra", f1))
    avant = coffre.tete()
    journal_avant = len(coffre.journal())
    r = put(client, "infra", ID1, corps_put(coffre, "infra", version="absent"))
    assert (r.status_code, r.json()) == (409, {"erreur": "version", "version_actuelle": sha1_blob(f1)})
    r = put(client, "infra", ID1, corps_put(coffre, "infra", version="0" * 40))
    assert (r.status_code, r.json()) == (409, {"erreur": "version", "version_actuelle": sha1_blob(f1)})
    r = put(client, "infra", ID2, corps_put(coffre, "infra", version="a" * 40))
    assert (r.status_code, r.json()) == (409, {"erreur": "version", "version_actuelle": "absent"})
    assert coffre.tete() == avant
    nouveaux = coffre.journal()[journal_avant:]
    assert [e["statut"] for e in nouveaux] == ["version"] * 3


def test_put_destinataires_perimes_409(client, coffre):
    avant = coffre.tete()
    r = put(client, "infra", ID1, corps_put(coffre, "infra", destinataires="1" * 40))
    assert (r.status_code, r.json()) == (409, {"erreur": "destinataires_perimes",
                                               "actuel": coffre.destinataires_version("infra")})
    rien_ecrit(coffre, avant)


def test_put_destinataires_absents_409_avant_la_ceremonie(coffre_vide):
    from fastapi.testclient import TestClient

    from coffre_service.api import creer_app
    with TestClient(creer_app(coffre_vide.chemins), base_url="http://coffre",
                    headers={"X-Coffre-Appareil": "mac-mini"}) as c:
        r = put(c, "infra", ID1, {"age_b64": b64(entree_pour("infra")), "version_attendue": "absent",
                                  "destinataires_version": "2" * 40})
        assert (r.status_code, r.json()) == (409, {"erreur": "destinataires_perimes", "actuel": "absent"})
        assert coffre_vide.tete() is None


def test_put_unicite_inter_magasins_409(client, coffre):
    put(client, "infra", ID1, corps_put(coffre, "infra"))
    avant = coffre.tete()
    r = put(client, "serveur", ID1, corps_put(coffre, "serveur"))
    assert (r.status_code, r.json()) == (409, {"erreur": "magasin", "magasin_existant": "infra"})
    r = put(client, "perso", ID1, corps_put(coffre, "perso"))
    assert (r.status_code, r.json()) == (409, {"erreur": "magasin", "magasin_existant": "infra"})
    assert coffre.tete() == avant
    assert coffre.version(chemin("serveur", ID1)) is None


@pytest.mark.parametrize("magasin, types, raison", [
    ("infra", ["X25519"], "une stanza de moins que la liste"),
    ("infra", ["X25519", "X25519", "X25519"], "une stanza de plus"),
    ("infra", ["p256tag", "X25519"], "le bon nombre, un type faux"),
    ("serveur", ["X25519", "X25519", "X25519"], "p256tag attendu, X25519 reçu"),
    ("perso", ["X25519", "X25519-grease"], "une stanza de graisse (rage) en plus"),
])
def test_put_entete_age_refuse_400(client, coffre, magasin, types, raison):
    avant = coffre.tete()
    r = put(client, magasin, ID1, corps_put(coffre, magasin, fabriquer_age(types)))
    assert r.status_code == 400, raison
    assert r.json()["erreur"] == "age_invalide", raison
    assert set(r.json()) <= {"erreur", "detail"}
    rien_ecrit(coffre, avant)


@pytest.mark.parametrize("fichier, raison", [
    (b"ceci n'est pas un fichier age\n" * 20, "pas un fichier age"),
    (b"", "vide"),
    (b"-----BEGIN AGE ENCRYPTED FILE-----\nYWdl\n-----END AGE ENCRYPTED FILE-----\n", "armure"),
    (fabriquer_age(["X25519", "X25519"], charge=31), "charge utile trop courte"),
    (fabriquer_age(["X25519", "X25519"]).replace(b"--- ", b"-- ", 1), "ligne MAC cassée"),
])
def test_put_pas_un_fichier_age_400(client, coffre, fichier, raison):
    avant = coffre.tete()
    r = put(client, "infra", ID1, corps_put(coffre, "infra", fichier))
    assert (r.status_code, r.json()["erreur"]) == (400, "age_invalide"), raison
    rien_ecrit(coffre, avant)


def test_put_taille_413(client, coffre):
    avant = coffre.tete()
    trop = fabriquer_age(TYPES["infra"], charge=64 * 1024)  # l'en-tête pousse au-delà de 64 Kio
    assert len(trop) > 64 * 1024
    r = put(client, "infra", ID1, corps_put(coffre, "infra", trop))
    assert (r.status_code, r.json()) == (413, {"erreur": "trop_grand"})
    rien_ecrit(coffre, avant)
    juste = fabriquer_age(TYPES["infra"], charge=0)
    juste += b"\0" * (64 * 1024 - len(juste))
    assert len(juste) == 64 * 1024
    assert put(client, "infra", ID1, corps_put(coffre, "infra", juste)).status_code == 201, "64 Kio pile passe"


@pytest.mark.parametrize("magasin, i", [
    ("pro", ID1), ("PERSO", ID1), ("perso", ID1.upper()), ("perso", ID1[:-1]), ("perso", ID1 + "0"),
    ("perso", "g" * 32), ("perso", "github.com"),
])
def test_put_magasin_ou_id_hors_forme_400(client, coffre, magasin, i):
    avant = coffre.tete()
    r = put(client, magasin, i, corps_put(coffre, "perso"))
    assert (r.status_code, r.json()) == (400, {"erreur": "requete_invalide"})
    rien_ecrit(coffre, avant)


@pytest.mark.parametrize("modifier, raison", [
    (lambda c: {k: v for k, v in c.items() if k != "destinataires_version"}, "clé manquante"),
    (lambda c: {**c, "motif": "github.com"}, "clé inconnue (un nom n'entre pas par là)"),
    (lambda c: {**c, "version_attendue": "ABSENT"}, "version hors forme"),
    (lambda c: {**c, "version_attendue": None}, "version nulle"),
    (lambda c: {**c, "destinataires_version": "absent"}, "destinataires « absent »"),
    (lambda c: {**c, "age_b64": 12}, "age_b64 non texte"),
    (lambda c: [c], "corps non objet"),
])
def test_put_corps_hors_forme_400(client, coffre, modifier, raison):
    r = put(client, "infra", ID1, modifier(corps_put(coffre, "infra")))
    assert (r.status_code, r.json()) == (400, {"erreur": "requete_invalide"}), raison


def test_put_corps_json_illisible_ou_cle_en_double_400(client, coffre):
    c = corps_put(coffre, "infra")
    brut = '{"age_b64": "%s", "version_attendue": "absent", "version_attendue": "absent", ' \
           '"destinataires_version": "%s"}' % (c["age_b64"], c["destinataires_version"])
    r = client.put("/v1/entrees/infra/%s" % ID1, content=brut)
    assert (r.status_code, r.json()) == (400, {"erreur": "requete_invalide"}), "clé en double"
    r = client.put("/v1/entrees/infra/%s" % ID1, content=b"{pas du json")
    assert (r.status_code, r.json()) == (400, {"erreur": "requete_invalide"})


def _non_canonique(octets: bytes) -> str:
    """Le base64 d'un VRAI fichier age, dont les bits de bourrage du dernier caractère sont mis
    à 1 : Python le décode vers les MÊMES octets — seul le contrôle de forme canonique le refuse."""
    while len(octets) % 3 == 0:
        octets = entree_pour("infra")
    texte = base64.b64encode(octets).decode()
    dernier = texte.rstrip("=")[-1]
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
    i = len(texte.rstrip("=")) - 1
    faux = texte[:i] + alphabet[alphabet.index(dernier) + 1] + texte[i + 1:]
    assert base64.b64decode(faux) == octets and faux != texte
    return faux


@pytest.mark.parametrize("age_b64, raison", [
    ("@@@@", "hors alphabet"),
    (base64.b64encode(b"x" * 10).decode().rstrip("="), "sans remplissage"),
    ("QUJD\n", "retour à la ligne"),
    (_non_canonique(entree_pour("infra")), "non canonique : un vrai fichier, des bits de queue à 1"),
])
def test_put_base64_refuse(client, coffre, age_b64, raison):
    c = {**corps_put(coffre, "infra"), "age_b64": age_b64}
    r = put(client, "infra", ID1, c)
    assert (r.status_code, r.json()["erreur"]) == (400, "age_invalide"), raison
    assert coffre.version("infra/%s/%s.age" % (ID1[:2], ID1)) is None


def test_put_meme_octets_ne_cree_pas_de_commit(client, coffre):
    f = entree_pour("infra")
    put(client, "infra", ID1, corps_put(coffre, "infra", f))
    avant = coffre.tete()
    r = put(client, "infra", ID1, corps_put(coffre, "infra", f, version=sha1_blob(f)))
    assert (r.status_code, r.json()) == (200, {"version": sha1_blob(f), "commit": avant})
    assert coffre.tete() == avant
    assert coffre.journal()[-1]["statut"] == "inchange"


def test_put_serveur_avec_stanza_materielle(client, coffre):
    f = fabriquer_age(["X25519", "p256tag", "X25519"])  # l'ordre des stanzas ne dit rien
    r = put(client, "serveur", ID1, corps_put(coffre, "serveur", f))
    assert r.status_code == 201


# ── DELETE ─────────────────────────────────────────────────────────────────────────────────────
def test_delete_200_et_cas(client, coffre):
    f = entree_pour("perso")
    put(client, "perso", ID1, corps_put(coffre, "perso", f))
    avant = coffre.tete()
    r = client.request("DELETE", "/v1/entrees/perso/%s" % ID1, content=json.dumps({"version_attendue": "0" * 40}))
    assert (r.status_code, r.json()) == (409, {"erreur": "version", "version_actuelle": sha1_blob(f)})
    assert coffre.tete() == avant
    r = client.request("DELETE", "/v1/entrees/perso/%s" % ID1, content=json.dumps({"version_attendue": sha1_blob(f)}))
    assert (r.status_code, r.json()) == (200, {"commit": coffre.tete()})
    assert coffre.version(chemin("perso", ID1)) is None
    assert coffre.log("--format=%s", "-1") == "coffre/v1 supprimer perso/%s\n" % ID1[:8]
    r = client.request("DELETE", "/v1/entrees/perso/%s" % ID1, content=json.dumps({"version_attendue": sha1_blob(f)}))
    assert (r.status_code, r.json()) == (409, {"erreur": "version", "version_actuelle": "absent"})


def test_delete_absent_hors_forme_400(client, coffre):
    r = client.request("DELETE", "/v1/entrees/perso/%s" % ID1, content=json.dumps({"version_attendue": "absent"}))
    assert (r.status_code, r.json()) == (400, {"erreur": "requete_invalide"})


def test_recreation_apres_suppression(client, coffre):
    f1 = entree_pour("perso")
    put(client, "perso", ID1, corps_put(coffre, "perso", f1))
    client.request("DELETE", "/v1/entrees/perso/%s" % ID1, content=json.dumps({"version_attendue": sha1_blob(f1)}))
    r = put(client, "perso", ID1, corps_put(coffre, "perso"))
    assert r.status_code == 201, "une identité supprimée se recrée avec « absent » (FORMAT § 7)"


# ── routes et méthodes ─────────────────────────────────────────────────────────────────────────
def test_route_inconnue_et_methode_json(client):
    r = client.get("/v1/inconnue")
    assert (r.status_code, r.json()) == (404, {"erreur": "route_inconnue"})
    r = client.post("/v1/etat")
    assert (r.status_code, r.json()) == (405, {"erreur": "methode_non_admise"})
    r = client.get("/v1/entrees/perso/%s" % ID1)
    assert r.status_code == 405 and r.json() == {"erreur": "methode_non_admise"}


def test_toute_reponse_est_une_ligne_json(client, coffre):
    reponses = [
        client.get("/sante"), client.get("/v1/etat"), client.get("/v1/inconnue"),
        put(client, "infra", ID1, corps_put(coffre, "infra")),
        put(client, "infra", ID1, corps_put(coffre, "infra")),
        client.post("/v1/lots", content=b"[]"),
        client.get("/v1/etat", headers={"X-Coffre-Appareil": "inconnu"}),
    ]
    for r in reponses:
        assert r.headers["content-type"].startswith("application/json")
        assert b"\n" not in r.content and r.content.startswith(b"{") and r.content.endswith(b"}")
        json.loads(r.content)
