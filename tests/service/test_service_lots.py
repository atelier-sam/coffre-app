"""`POST /v1/lots` (API § 2, R15) : un lot = UN commit, tout ou rien ; un id au plus par lot sauf
le déplacement {delete A, put B} ; bornes 1 000 opérations / 16 Mio ; la réponse nomme
l'opération fautive."""
from __future__ import annotations

import json

import pytest

from banc_service import TYPES, b64, corps_put, entree_pour, fabriquer_age, ident, sha1_blob

ID1, ID2, ID3 = ident(1), ident(2), ident(3)


def op_put(coffre, magasin, i, fichier=None, version="absent", destinataires=None):
    c = corps_put(coffre, magasin, fichier, version, destinataires)
    return {"op": "put", "magasin": magasin, "id": i, **c}


def op_delete(magasin, i, version):
    return {"op": "delete", "magasin": magasin, "id": i, "version_attendue": version}


def lot(client, operations):
    return client.post("/v1/lots", content=json.dumps({"operations": operations}))


def test_lot_un_seul_commit_et_versions(client, coffre):
    f = {i: entree_pour("infra") for i in (ID1, ID2, ID3)}
    avant = coffre.tete()
    r = lot(client, [op_put(coffre, "infra", i, f[i]) for i in (ID1, ID2, ID3)])
    assert r.status_code == 200
    assert r.json() == {"commit": coffre.tete(), "versions": {"infra/%s" % i: sha1_blob(f[i]) for i in (ID1, ID2, ID3)}}
    assert coffre.git.texte(["rev-parse", coffre.tete() + "^"]) == avant, "UN commit pour trois opérations"
    assert coffre.log("--format=%s", "-1") == "coffre/v1 lot 3 op\n"
    r = lot(client, [op_delete("infra", ID1, sha1_blob(f[ID1])), op_put(coffre, "infra", ID2, version=sha1_blob(f[ID2]))])
    assert r.status_code == 200
    assert r.json()["versions"]["infra/%s" % ID1] is None
    assert coffre.log("--format=%s", "-1") == "coffre/v1 lot 2 op\n", \
        "une suppression + une NOUVELLE version n'est pas un déplacement"


def test_lot_tout_ou_rien(client, coffre):
    avant = coffre.tete()
    ops = [op_put(coffre, "infra", ID1), op_put(coffre, "infra", ID2, fabriquer_age(["X25519"])),
           op_put(coffre, "infra", ID3)]
    r = lot(client, ops)
    assert r.status_code == 400
    assert r.json()["erreur"] == "age_invalide" and r.json()["operation"] == 1
    assert coffre.tete() == avant, "une opération refusée ⇒ AUCUN commit"
    assert coffre.version("infra/%s/%s.age" % (ID1[:2], ID1)) is None


@pytest.mark.parametrize("fautive, attendu", [
    (lambda c: op_put(c, "infra", ID2, version="b" * 40), (409, {"erreur": "version", "version_actuelle": "absent"})),
    (lambda c: op_put(c, "infra", ID2, destinataires="c" * 40),
     (409, {"erreur": "destinataires_perimes", "actuel": None})),
    (lambda c: {"op": "put", "magasin": "pro", "id": ID2}, (400, {"erreur": "requete_invalide"})),
    (lambda c: op_put(c, "infra", ID2, fabriquer_age(TYPES["infra"], charge=65 * 1024)), (413, {"erreur": "trop_grand"})),
])
def test_lot_nomme_l_operation_fautive(client, coffre, fautive, attendu):
    avant = coffre.tete()
    r = lot(client, [op_put(coffre, "infra", ID1), fautive(coffre)])
    statut, corps = attendu
    if corps.get("actuel", "") is None:
        corps = {**corps, "actuel": coffre.destinataires_version("infra")}
    assert (r.status_code, r.json()) == (statut, {**corps, "operation": 1})
    assert coffre.tete() == avant


def test_lot_magasin_existant_409(client, coffre):
    lot(client, [op_put(coffre, "perso", ID1)])
    r = lot(client, [op_put(coffre, "infra", ID2), op_put(coffre, "serveur", ID1)])
    assert (r.status_code, r.json()) == (409, {"erreur": "magasin", "magasin_existant": "perso", "operation": 1})


@pytest.mark.parametrize("ordre", ["delete_puis_put", "put_puis_delete"])
def test_lot_deplacement_de_magasin(client, coffre, ordre):
    f = entree_pour("infra")
    lot(client, [op_put(coffre, "infra", ID1, f)])
    ops = [op_delete("infra", ID1, sha1_blob(f)), op_put(coffre, "serveur", ID1)]
    if ordre == "put_puis_delete":
        ops.reverse()
    r = lot(client, ops)
    assert r.status_code == 200, r.json()
    assert coffre.version("infra/%s/%s.age" % (ID1[:2], ID1)) is None
    assert coffre.version("serveur/%s/%s.age" % (ID1[:2], ID1)) is not None
    assert coffre.log("--format=%s", "-1") == "coffre/v1 deplacer serveur/%s\n" % ID1[:8]


def test_lot_deplacement_d_identite(client, coffre):
    f = entree_pour("perso")
    lot(client, [op_put(coffre, "perso", ID1, f)])
    r = lot(client, [op_delete("perso", ID1, sha1_blob(f)), op_put(coffre, "perso", ID2)])
    assert r.status_code == 200
    assert coffre.log("--format=%s", "-1") == "coffre/v1 deplacer perso/%s\n" % ID2[:8]


def test_lot_deplacement_version_perimee_refuse(client, coffre):
    lot(client, [op_put(coffre, "infra", ID1)])
    avant = coffre.tete()
    r = lot(client, [op_delete("infra", ID1, "d" * 40), op_put(coffre, "serveur", ID1)])
    assert r.status_code == 409 and r.json()["erreur"] == "version" and r.json()["operation"] == 0
    assert coffre.tete() == avant


@pytest.mark.parametrize("ops, raison", [
    (lambda c: [op_put(c, "infra", ID1), op_put(c, "infra", ID1)], "même magasin/id deux fois"),
    (lambda c: [op_put(c, "infra", ID1), op_put(c, "serveur", ID1)], "même id, deux écritures"),
    (lambda c: [op_delete("infra", ID1, "a" * 40), op_delete("serveur", ID1, "a" * 40)], "même id, deux suppressions"),
    (lambda c: [op_delete("infra", ID1, "a" * 40), op_put(c, "infra", ID1)], "delete + put du MÊME magasin"),
    (lambda c: [op_delete("infra", ID1, "a" * 40), op_put(c, "serveur", ID1), op_put(c, "perso", ID1)],
     "un id trois fois"),
])
def test_lot_id_en_double_400(client, coffre, ops, raison):
    avant = coffre.tete()
    r = lot(client, ops(coffre))
    assert r.status_code == 400, raison
    assert r.json()["erreur"] == "lot_invalide" and r.json()["detail"] == "doublon", raison
    assert coffre.tete() == avant


def test_lot_bornes(client, coffre):
    r = lot(client, [])
    assert (r.status_code, r.json()) == (400, {"erreur": "lot_invalide", "detail": "vide"})
    base = op_delete("infra", ID1, "a" * 40)
    r = lot(client, [{**base, "id": ident(n)} for n in range(1001)])
    assert (r.status_code, r.json()) == (400, {"erreur": "lot_invalide", "detail": "trop_d_operations"})
    r = client.post("/v1/lots", content=b'{"operations": [' + b" " * (16 * 1024 * 1024) + b"]}")
    assert (r.status_code, r.json()) == (400, {"erreur": "lot_invalide", "detail": "trop_grand"})


def test_lot_de_1000_operations_passe(client, coffre):
    """La borne est ATTEIGNABLE : 1 000 écritures en un commit (et 16 Mio de corps suffisent)."""
    f = fabriquer_age(TYPES["infra"])
    dv = coffre.destinataires_version("infra")
    ops = [{"op": "put", "magasin": "infra", "id": ident(n), "age_b64": b64(f), "version_attendue": "absent",
            "destinataires_version": dv} for n in range(1000)]
    corps = json.dumps({"operations": ops}).encode()
    assert len(corps) < 16 * 1024 * 1024
    r = client.post("/v1/lots", content=corps)
    assert r.status_code == 200, r.text[:200]
    assert client.get("/v1/etat").json()["compte"]["infra"] == 1000
    assert coffre.log("--format=%s", "-1") == "coffre/v1 lot 1000 op\n"


@pytest.mark.parametrize("corps", [
    {"operations": "non"}, {"ops": []}, {"operations": [], "autre": 1}, [],
    {"operations": [{"op": "patch", "magasin": "infra", "id": ID1}]},
    {"operations": [{"op": "delete", "magasin": "infra", "id": ID1, "version_attendue": "a" * 40, "age_b64": "QQ=="}]},
    {"operations": [{"op": "put", "magasin": "infra", "id": ID1, "age_b64": "QQ==", "version_attendue": "absent"}]},
])
def test_lot_formes_refusees(client, coffre, corps):
    r = client.post("/v1/lots", content=json.dumps(corps))
    assert r.status_code == 400 and r.json()["erreur"] == "requete_invalide", r.json()
