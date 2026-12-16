"""Les CAPACITÉS d'un appareil (API § 7.1-7.2) : `appareils.json` de format 2, appliqué par le service.

Ce que ces bancs tiennent :
  · le format 1 garde son sens (un appareil actif a TOUT) — le service neuf sert un `appareils.json` d'avant ;
  · une capacité ABSENTE n'est pas accordée (fermé par défaut), un format 2 qui n'est pas DÉRIVÉ par le
    synchroniseur est refusé en bloc (500, aucune écriture) ;
  · `ecrire:<magasin>` est exigé pour CHAQUE opération (put ET delete), la table route × capacité ×
    magasin est exhaustive, un lot mixte exige tous ses magasins, un déplacement les deux ;
  · un refus est un 403 `capacite_refusee` qui nomme la capacité (et l'opération d'un lot), sans AUCUN
    commit, journalisé ;
  · `journal` ouvre GET /v1/journal ; `GET /v1/etat` n'exige rien d'autre qu'être actif ;
  · le vocabulaire du journal est FERMÉ et le code ne l'enfreint pas (M3 de la revue).
Chaque contrôle négatif a son contrôle POSITIF : sinon « tout rend 403 » serait vert sur tous les refus.
"""
from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

from banc_service import RACINE, corps_put, entree_pour, ident, sha1_blob
from coffre_service import journal as jl
from coffre_service.appareils import CAPACITES, ConfigurationAppareils, charger_table, droits
from coffre_service.metier import Service

MAGASINS = ("perso", "infra", "serveur")
ID1 = ident(1)


def tout_sauf(*retirees):
    return [c for c in CAPACITES if c not in retirees]


def poser(coffre, capacites, nom="mac-mini"):
    coffre.poser_appareils_v2({nom: {"actif": True, "capacites": sorted(capacites)}})


def put(client, coffre, magasin, n=1, **kw):
    return client.put("/v1/entrees/%s/%s" % (magasin, ident(n)), content=json.dumps(corps_put(coffre, magasin, **kw)))


def lot(client, ops):
    return client.post("/v1/lots", content=json.dumps({"operations": ops}))


def op_put(coffre, magasin, n, **kw):
    return {"op": "put", "magasin": magasin, "id": ident(n), **corps_put(coffre, magasin, **kw)}


def op_delete(magasin, n, version):
    return {"op": "delete", "magasin": magasin, "id": ident(n), "version_attendue": version}


def refus(magasin, **suite):
    return {"erreur": "capacite_refusee", "capacite": "ecrire:%s" % magasin, **suite}


# ── compatibilité : le format 1 garde son sens ────────────────────────────────────────────────
@pytest.mark.parametrize("magasin", MAGASINS)
def test_format_1_un_appareil_actif_a_toutes_les_capacites(coffre, client, magasin):
    """`appareils.json` d'AVANT le chantier, service neuf : tout passe, comme aujourd'hui."""
    assert json.loads((coffre.chemins.config / "appareils.json").read_text()) == \
        {"appareils": {"mac-mini": {"actif": True}, "ancien-mac": {"actif": False}}}, "contrôle : c'est bien du format 1"
    assert put(client, coffre, magasin).status_code == 201
    assert client.get("/v1/journal?depuis=2000-01-01T00:00:00Z").status_code == 200
    assert droits("mac-mini", coffre.chemins.config / "appareils.json") == frozenset(CAPACITES)


def test_format_1_un_appareil_inactif_n_a_aucune_capacite(coffre):
    assert droits("ancien-mac", coffre.chemins.config / "appareils.json") is None


# ── la table : route × capacité × magasin ────────────────────────────────────────────────────
def appel(route, client, coffre, magasin, n):
    """Prépare l'état (sous TOUTES les capacités) et rend (le callable à rejouer, le statut si permis)."""
    poser(coffre, CAPACITES)
    if route in ("delete", "lot-delete"):
        f = entree_pour(magasin)
        assert put(client, coffre, magasin, n, fichier=f).status_code == 201
        version = sha1_blob(f)
    if route == "put":
        return lambda: put(client, coffre, magasin, n), 201
    if route == "delete":
        return lambda: client.request("DELETE", "/v1/entrees/%s/%s" % (magasin, ident(n)),
                                      content=json.dumps({"version_attendue": version})), 200
    if route == "lot-put":
        return lambda: lot(client, [op_put(coffre, magasin, n)]), 200
    return lambda: lot(client, [op_delete(magasin, n, version)]), 200


@pytest.mark.parametrize("route", ["put", "delete", "lot-put", "lot-delete"])
@pytest.mark.parametrize("magasin", MAGASINS)
def test_table_route_capacite_magasin(coffre, client, route, magasin):
    rejouer, permis = appel(route, client, coffre, magasin, 7)
    # NÉGATIF : toutes les capacités SAUF ecrire:<magasin> (y compris les autres ecrire:*, journal, lire:*)
    poser(coffre, tout_sauf("ecrire:%s" % magasin))
    avant = coffre.tete()
    r = rejouer()
    attendu = refus(magasin, **({"operation": 0} if route.startswith("lot") else {}))
    assert (r.status_code, r.json()) == (403, attendu), route
    assert coffre.tete() == avant, "un refus de capacité ne laisse AUCUN commit"
    e = coffre.journal()[-1]
    assert (e["statut"], e["magasin"], e["id8"], e["appareil"]) == ("capacite_refusee", magasin, ident(7)[:8], "mac-mini")
    assert e["action"] == ("lot" if route.startswith("lot") else "ecrire" if route == "put" else "supprimer")
    # POSITIF : la SEULE capacité ecrire:<magasin> suffit (aucune autre n'est nécessaire à cette opération)
    poser(coffre, ["ecrire:%s" % magasin])
    r = rejouer()
    assert r.status_code == permis, (route, r.json())
    assert coffre.tete() != avant


@pytest.mark.parametrize("magasin", MAGASINS)
def test_ecrire_d_un_magasin_n_ouvre_pas_les_autres(coffre, client, magasin):
    poser(coffre, ["ecrire:%s" % magasin])
    for autre in MAGASINS:
        if autre == magasin:
            continue
        avant = coffre.tete()
        r = put(client, coffre, autre, 3)
        assert (r.status_code, r.json()) == (403, refus(autre)), autre
        assert coffre.tete() == avant


def test_lire_seul_n_ouvre_aucune_ecriture(coffre, client):
    poser(coffre, [c for c in CAPACITES if c.startswith("lire:")] + ["journal", "autoriser"])
    for magasin in MAGASINS:
        assert put(client, coffre, magasin, 4).status_code == 403


# ── un lot : TOUS ses magasins, une opération nommée ─────────────────────────────────────────
def test_lot_mixte_exige_tous_ses_magasins(coffre, client):
    """Mutation « contrôle sur la 1re opération seulement » : la 1re passe, la 2e non."""
    poser(coffre, ["ecrire:infra"])
    avant = coffre.tete()
    r = lot(client, [op_put(coffre, "infra", 11), op_put(coffre, "perso", 12)])
    assert (r.status_code, r.json()) == (403, refus("perso", operation=1))
    assert coffre.tete() == avant, "TOUT OU RIEN : la 1re opération, permise, n'est pas commitée"
    poser(coffre, ["ecrire:perso"])
    r = lot(client, [op_put(coffre, "infra", 11), op_put(coffre, "perso", 12)])
    assert (r.status_code, r.json()) == (403, refus("infra", operation=0))
    poser(coffre, ["ecrire:infra", "ecrire:perso"])
    r = lot(client, [op_put(coffre, "infra", 11), op_put(coffre, "perso", 12)])
    assert r.status_code == 200 and coffre.tete() != avant, "contrôle positif : les deux capacités, le lot passe"


def test_lot_la_troisieme_operation_est_nommee(coffre, client):
    poser(coffre, ["ecrire:infra", "ecrire:perso"])
    r = lot(client, [op_put(coffre, "infra", 21), op_put(coffre, "perso", 22), op_put(coffre, "serveur", 23)])
    assert (r.status_code, r.json()) == (403, refus("serveur", operation=2))


def test_deplacement_exige_les_deux_magasins(coffre, client):
    """Mutation « destination seule contrôlée » : `delete perso` + `put infra` du même id."""
    poser(coffre, CAPACITES)
    f = entree_pour("perso")
    assert put(client, coffre, "perso", 31, fichier=f).status_code == 201
    deplacement = lambda: lot(client, [op_delete("perso", 31, sha1_blob(f)), op_put(coffre, "infra", 31)])  # noqa: E731
    avant = coffre.tete()
    poser(coffre, ["ecrire:infra"])  # la destination SEULE
    assert (lambda r: (r.status_code, r.json()))(deplacement()) == (403, refus("perso", operation=0))
    poser(coffre, ["ecrire:perso"])  # la source SEULE
    assert (lambda r: (r.status_code, r.json()))(deplacement()) == (403, refus("infra", operation=1))
    assert coffre.tete() == avant
    poser(coffre, ["ecrire:infra", "ecrire:perso"])
    r = deplacement()
    assert r.status_code == 200, "contrôle positif : les deux magasins, le déplacement passe"
    assert "deplacer infra/%s" % ident(31)[:8] in coffre.log("-1", "--format=%s")


# ── fermé par défaut ─────────────────────────────────────────────────────────────────────────
def test_format_2_sans_capacites_n_en_accorde_aucune(coffre, client):
    """Mutation « capacité absente = ouverte » : une fiche {actif} sans `capacites` ne donne RIEN."""
    coffre.poser_appareils_v2({"mac-mini": {"actif": True}})
    assert client.get("/v1/etat").status_code == 200, "actif : l'état seul"
    for magasin in MAGASINS:
        assert put(client, coffre, magasin, 5).status_code == 403
    assert lot(client, [op_put(coffre, "infra", 6)]).status_code == 403
    assert client.get("/v1/journal?depuis=2000-01-01T00:00:00Z").status_code == 403
    assert droits("mac-mini", coffre.chemins.config / "appareils.json") == frozenset()


def test_format_2_capacites_vides_n_en_accordent_aucune(coffre, client):
    poser(coffre, [])
    assert put(client, coffre, "infra", 5).status_code == 403


def test_format_2_inactif_est_refuse_comme_en_format_1(coffre, client):
    coffre.poser_appareils_v2({"mac-mini": {"actif": False, "capacites": list(CAPACITES)}})
    r = client.get("/v1/etat")
    assert (r.status_code, r.json()) == (403, {"erreur": "appareil_refuse"}), "des capacités n'activent pas un appareil retiré"


def test_la_capacite_retiree_coupe_a_la_requete_suivante(coffre, client):
    poser(coffre, ["ecrire:infra"])
    assert put(client, coffre, "infra", 8).status_code == 201
    poser(coffre, [])
    assert put(client, coffre, "infra", 9).status_code == 403
    poser(coffre, ["ecrire:infra"])
    assert put(client, coffre, "infra", 9).status_code == 201


# ── journal et état ──────────────────────────────────────────────────────────────────────────
def test_journal_exige_la_capacite_journal(coffre, client):
    poser(coffre, tout_sauf("journal"))
    r = client.get("/v1/journal?depuis=2000-01-01T00:00:00Z")
    assert (r.status_code, r.json()) == (403, {"erreur": "capacite_refusee", "capacite": "journal"})
    e = coffre.journal()[-1]
    assert (e["action"], e["statut"], e["appareil"]) == ("lecture", "capacite_refusee", "mac-mini")
    # le 403 passe AVANT le 400 : un appareil sans `journal` n'apprend rien de la forme attendue
    assert client.get("/v1/journal").status_code == 403
    poser(coffre, ["journal"])
    assert client.get("/v1/journal?depuis=2000-01-01T00:00:00Z").status_code == 200
    assert client.get("/v1/journal").status_code == 400, "contrôle positif : avec la capacité, la forme est jugée"


def test_etat_n_exige_aucune_capacite(coffre, client):
    poser(coffre, [])
    r = client.get("/v1/etat")
    assert r.status_code == 200 and set(r.json()) == {"tete", "compte"}


def test_sante_ne_depend_pas_des_capacites(coffre, client):
    poser(coffre, [])
    assert client.get("/sante").json() == {"ok": True}


# ── un appel direct du métier est FERMÉ lui aussi ─────────────────────────────────────────────
def corps_brut(coffre, magasin):
    return json.dumps(corps_put(coffre, magasin)).encode()


def test_appel_direct_sans_caps_relit_le_fichier(coffre):
    """`Service.put` sans `caps` ne devient jamais « ouvert » : il relit `appareils.json`."""
    s = Service(coffre.chemins)
    poser(coffre, ["ecrire:infra"])
    assert s.put("mac-mini", "infra", ident(41), corps_brut(coffre, "infra"))[0] == 201
    statut, corps = s.put("mac-mini", "perso", ident(42), corps_brut(coffre, "perso"))
    assert (statut, corps) == (403, refus("perso"))
    # inconnu, inactif, fichier illisible : AUCUNE capacité
    assert s.put("inconnu", "infra", ident(43), corps_brut(coffre, "infra"))[0] == 403
    (coffre.chemins.config / "appareils.json").write_text("{")
    assert s.put("mac-mini", "infra", ident(44), corps_brut(coffre, "infra"))[0] == 403


def test_les_caps_capturees_ne_survivent_pas_a_une_revocation_avant_le_verrou(coffre):
    """R10 : `caps` est lu par `Identite` AVANT le corps de la requête et AVANT le verrou du dépôt. Une écriture admise juste
    avant une révocation était commitée après (l'ancien test affirmait même que les caps passées « priment sur le fichier »).
    Le fichier est relu SOUS le verrou : la révocation tombée entre les deux refuse l'écriture, sans commit."""
    s = Service(coffre.chemins)
    poser(coffre, ["ecrire:infra"])
    capturees = droits("mac-mini", coffre.chemins.config / "appareils.json")
    assert s.put("mac-mini", "infra", ident(45), corps_brut(coffre, "infra"), caps=capturees)[0] == 201, \
        "contrôle positif : le fichier accorde encore ce que `caps` annonce"
    poser(coffre, [])  # la révocation tombe APRÈS la capture des caps
    avant = coffre.tete()
    statut, corps = s.put("mac-mini", "infra", ident(46), corps_brut(coffre, "infra"), caps=capturees)
    assert (statut, corps) == (403, refus("infra"))
    assert coffre.tete() == avant, "aucun commit : l'écriture admise avant la révocation n'est pas commitée après"
    coffre.poser_appareils_v2({"mac-mini": {"actif": False, "capacites": ["ecrire:infra"]}})  # révoqué pour de bon
    assert s.put("mac-mini", "infra", ident(47), corps_brut(coffre, "infra"), caps=capturees)[0] == 403
    assert coffre.tete() == avant


def test_la_revocation_tombee_pendant_un_rejeu_refuse_aussi(coffre, monkeypatch):
    """R10, rejeu : si la branche a bougé hors verrou, l'écriture est rejouée UNE fois — avec les droits RELUS, pas ceux
    de la première tentative."""
    from coffre_service.depot import ReferenceDeplacee, Transaction
    s = Service(coffre.chemins)
    poser(coffre, ["ecrire:infra"])
    capturees = droits("mac-mini", coffre.chemins.config / "appareils.json")
    vrai = Transaction.appliquer
    jeu = {"n": 0, "revoquer": True}

    def appliquer_puis_revoquer(self, *a, **kw):
        jeu["n"] += 1
        if jeu["n"] == 1:  # la 1re tentative : la branche « a bougé » ; la révocation tombe avant le rejeu
            if jeu["revoquer"]:
                poser(coffre, [])
            raise ReferenceDeplacee("banc")
        return vrai(self, *a, **kw)

    monkeypatch.setattr(Transaction, "appliquer", appliquer_puis_revoquer)
    avant = coffre.tete()
    statut, corps = s.put("mac-mini", "infra", ident(48), corps_brut(coffre, "infra"), caps=capturees)
    assert (statut, corps) == (403, refus("infra")) and jeu["n"] == 1, "le rejeu aurait écrit sans les droits relus"
    assert coffre.tete() == avant
    # contrôle positif : sans révocation, le MÊME rejeu aboutit (deux tentatives d'application)
    poser(coffre, ["ecrire:infra"])
    jeu.update(n=0, revoquer=False)
    assert s.put("mac-mini", "infra", ident(49), corps_brut(coffre, "infra"), caps=capturees)[0] == 201
    assert jeu["n"] == 2


# ── le fichier : un format 2 qui n'est pas dérivé est refusé en bloc ─────────────────────────
def v2(**remplacements):
    d = {"format": 2, "genere_par": "synchroniseur", "registre": "a" * 64,
         "appareils": {"mac-mini": {"actif": True, "capacites": ["ecrire:infra", "journal"]}}}
    d.update(remplacements)
    return d


FICHIERS_REFUSES = {
    "sans genere_par": {k: v for k, v in v2().items() if k != "genere_par"},
    "genere_par à la main": v2(genere_par="alice"),
    "genere_par vide": v2(genere_par=""),
    "format 3": v2(format=3),
    "format booléen": v2(format=True),
    "format 2.0": v2(format=2.0),
    "clé en plus": {**v2(), "extra": 1},
    "sans registre": {k: v for k, v in v2().items() if k != "registre"},
    "registre court": v2(registre="a" * 63),
    "registre en majuscules": v2(registre="A" * 64),
    "capacité inconnue": v2(appareils={"mac-mini": {"actif": True, "capacites": ["ecrire:tout"]}}),
    "capacité non triée": v2(appareils={"mac-mini": {"actif": True, "capacites": ["journal", "ecrire:infra"]}}),
    "capacité en double": v2(appareils={"mac-mini": {"actif": True, "capacites": ["journal", "journal"]}}),
    "capacité non chaîne": v2(appareils={"mac-mini": {"actif": True, "capacites": [1]}}),
    "capacites non tableau": v2(appareils={"mac-mini": {"actif": True, "capacites": "journal"}}),
    "actif chaîne": v2(appareils={"mac-mini": {"actif": "true", "capacites": []}}),
    "clé de fiche en plus": v2(appareils={"mac-mini": {"actif": True, "capacites": [], "root": True}}),
    "nom hors forme": v2(appareils={"Mac Mini": {"actif": True, "capacites": []}}),
}


@pytest.mark.parametrize("nom", sorted(FICHIERS_REFUSES))
def test_format_2_non_derive_ou_malforme_est_refuse_en_bloc(coffre, client, nom):
    (coffre.chemins.config / "appareils.json").write_text(json.dumps(FICHIERS_REFUSES[nom]))
    avant = coffre.tete()
    r = put(client, coffre, "infra", 51)
    assert (r.status_code, r.json()) == (500, {"erreur": "configuration_appareils"}), nom
    assert client.get("/v1/etat").status_code == 500
    assert coffre.tete() == avant
    with pytest.raises(ConfigurationAppareils):
        charger_table(coffre.chemins.config / "appareils.json")


def test_format_2_derive_est_servi(coffre, client):
    """Contrôle positif des refus ci-dessus : la même forme, bien dérivée, est acceptée."""
    (coffre.chemins.config / "appareils.json").write_text(json.dumps(v2()))
    assert put(client, coffre, "infra", 52).status_code == 201
    assert put(client, coffre, "perso", 53).status_code == 403


def test_cle_en_double_dans_appareils_json_est_refusee(coffre, client):
    (coffre.chemins.config / "appareils.json").write_text(
        '{"appareils": {"mac-mini": {"actif": false}, "mac-mini": {"actif": true}}}')
    assert client.get("/v1/etat").status_code == 500


# ── le journal : un vocabulaire fermé, que le code respecte (M3) ─────────────────────────────
SERVICE = RACINE / "service" / "coffre_service"


def _litteraux():
    """(codes d'erreur, actions) que le code du service peut écrire dans le journal, relevés dans la SOURCE."""
    erreurs, actions = set(), set()
    for source in ("api.py", "metier.py", "regles.py", "admin.py"):
        arbre = ast.parse((SERVICE / source).read_text())
        for n in ast.walk(arbre):
            if isinstance(n, ast.Dict):
                for k, v in zip(n.keys, n.values):
                    if isinstance(k, ast.Constant) and k.value == "erreur" and isinstance(v, ast.Constant):
                        erreurs.add(v.value)
            elif isinstance(n, ast.Call):
                nom = getattr(n.func, "id", getattr(n.func, "attr", ""))
                if nom == "ErreurServeur" and n.args and isinstance(n.args[0], ast.Constant):
                    erreurs.add(n.args[0].value)
                if nom == "refuser" and len(n.args) >= 3:
                    if isinstance(n.args[1], ast.Constant):
                        actions.add(n.args[1].value)
                    if isinstance(n.args[2], ast.Constant):
                        erreurs.add(n.args[2].value)
            elif isinstance(n, ast.FunctionDef) and n.name in ("erreur_serveur", "_action", "_action_de", "_action_du_chemin"):
                cible = erreurs if n.name == "erreur_serveur" else actions
                for r in ast.walk(n):
                    if isinstance(r, ast.Return):
                        for c in ast.walk(r.value):
                            if isinstance(c, ast.Constant) and isinstance(c.value, str):
                                cible.add(c.value)
    return erreurs, actions


NON_JOURNALISES = {"route_inconnue", "methode_non_admise"}  # 404/405 : jamais portés au journal


def test_tout_statut_emis_par_le_code_est_dans_le_vocabulaire_du_journal():
    erreurs, actions = _litteraux()
    assert "capacite_refusee" in erreurs and "registre" in actions and "transition" in actions, \
        "contrôle positif : la relève de la source voit les valeurs neuves"
    assert erreurs - NON_JOURNALISES <= jl.STATUTS, sorted(erreurs - NON_JOURNALISES - jl.STATUTS)
    assert actions <= jl.ACTIONS, sorted(actions - jl.ACTIONS)


def test_un_refus_de_capacite_laisse_une_trace_au_journal(coffre, client, monkeypatch):
    """`ecrire_sans_echouer` avale un statut inconnu : on le rend STRICT pour que l'avalement échoue le banc."""
    def strict(self, evenements):
        self.ecrire(evenements)
        return True
    monkeypatch.setattr(jl.Journal, "ecrire_sans_echouer", strict)
    poser(coffre, [])
    avant = len(coffre.journal())
    assert put(client, coffre, "infra", 61).status_code == 403
    assert lot(client, [op_put(coffre, "infra", 62)]).status_code == 403
    assert client.get("/v1/journal?depuis=2000-01-01T00:00:00Z").status_code == 403
    assert [e["statut"] for e in coffre.journal()[avant:]] == ["capacite_refusee"] * 3
