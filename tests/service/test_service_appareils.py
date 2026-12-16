"""Identité d'appareil (API § 2) : absent, inconnu, inactif, en double ⇒ 403 sans rien écrire ;
fichier illisible ⇒ 500 et toujours rien d'écrit ; l'auteur du commit est l'APPAREIL (FORMAT § 8)."""
from __future__ import annotations

import json

import pytest

from banc_service import corps_put, ident

ID1 = ident(1)


def put(client, coffre, headers):
    return client.put("/v1/entrees/infra/%s" % ID1, content=json.dumps(corps_put(coffre, "infra")), headers=headers)


@pytest.mark.parametrize("valeur, raison", [
    ("", "vide"), ("inconnu", "absent du fichier"), ("ancien-mac", "inactif"), ("MAC-MINI", "casse"),
    ("mac-mini ", "espace"), ("mac-mini\tx", "tabulation"),
])
def test_appareil_refuse_403(coffre, client, valeur, raison):
    avant = coffre.tete()
    r = put(client, coffre, {"X-Coffre-Appareil": valeur})
    assert (r.status_code, r.json()) == (403, {"erreur": "appareil_refuse"}), raison
    assert coffre.tete() == avant
    assert coffre.journal()[-1]["statut"] == "appareil_refuse"


def test_sans_en_tete_403(coffre):
    from fastapi.testclient import TestClient

    from coffre_service.api import creer_app
    with TestClient(creer_app(coffre.chemins), base_url="http://coffre") as c:
        for methode, route in (("GET", "/v1/etat"), ("GET", "/v1/journal?depuis=2026-01-01T00:00:00Z"),
                               ("POST", "/v1/lots"), ("GET", "/v1/nimporte-quoi")):
            r = c.request(methode, route)
            assert (r.status_code, r.json()) == (403, {"erreur": "appareil_refuse"}), route


def test_en_tete_en_double_403(coffre, client):
    avant = coffre.tete()
    r = client.put("/v1/entrees/infra/%s" % ID1, content=json.dumps(corps_put(coffre, "infra")),
                   headers=[("X-Coffre-Appareil", "mac-mini"), ("X-Coffre-Appareil", "mac-mini")])
    assert r.status_code == 403
    assert coffre.tete() == avant


@pytest.mark.parametrize("actif", ["true", 1, None, "oui"])
def test_actif_doit_etre_le_booleen_vrai(coffre, client, actif):
    coffre.poser_appareils({"mac-mini": {"actif": actif}})
    assert put(client, coffre, {"X-Coffre-Appareil": "mac-mini"}).status_code == 403


def test_revocation_immediate_sans_redemarrage(coffre, client):
    assert client.get("/v1/etat").status_code == 200
    coffre.poser_appareils({"mac-mini": {"actif": False}})
    assert client.get("/v1/etat").status_code == 403
    coffre.poser_appareils({"mac-mini": {"actif": True}})
    assert client.get("/v1/etat").status_code == 200


@pytest.mark.parametrize("contenu", [None, b"{pas du json", b'{"appareils": []}', b'{"autre": {}}',
                                     b'{"appareils": {"Mac Mini": {"actif": true}}}',
                                     b'{"appareils": {"mac-mini": true}}'])
def test_configuration_illisible_500_et_rien_ecrit(coffre, client, contenu):
    f = coffre.chemins.config / "appareils.json"
    if contenu is None:
        f.unlink()
    else:
        f.write_bytes(contenu)
    avant = coffre.tete()
    r = put(client, coffre, {"X-Coffre-Appareil": "mac-mini"})
    assert (r.status_code, r.json()) == (500, {"erreur": "configuration_appareils"})
    assert coffre.tete() == avant
    assert client.get("/sante").json() == {"ok": True}, "/sante ne dépend pas des appareils"


def test_auteur_et_committeur_sont_l_appareil(coffre, client):
    coffre.poser_appareils({"mac-mini": {"actif": True}, "iphone": {"actif": True}})
    assert put(client, coffre, {"X-Coffre-Appareil": "iphone"}).status_code == 201
    ligne = coffre.log("-1", "--format=%an|%ae|%cn|%ce|%ad", "--date=format-local:%z").strip()
    assert ligne == "iphone|iphone@coffre.invalid|iphone|iphone@coffre.invalid|+0000"
