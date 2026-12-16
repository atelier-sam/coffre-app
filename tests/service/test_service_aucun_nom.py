"""AUCUN NOM en clair (FORMAT § 0.4) : ni dans les messages de commit, ni dans les auteurs, ni dans
les noms de fichiers, ni dans le journal — quoi que le client envoie.

Méthode : des NOMS TÉMOINS (un site, un service.champ, une adresse) sont glissés dans CHAQUE
entrée que le client contrôle — l'id du chemin, le magasin, des clés en trop du corps, l'en-tête
d'appareil, la requête — sur des écritures acceptées ET refusées. Puis on balaie TOUT ce que le
dépôt et le journal portent. Le balayage a son contrôle positif : un commit fait À LA MAIN avec
un témoin dans son message est trouvé, dans chacune des surfaces balayées (sinon « zéro témoin »
voudrait aussi dire « balayage aveugle »).
"""
from __future__ import annotations

import json

import pytest

from banc_service import corps_put, entree_pour, ident, sha1_blob

TEMOINS = ("github.com", "nord.postgres_password", "alice@exemple.fr", "vault.exemple")


def surfaces(coffre):
    """Tout ce qu'un dépôt et un journal exposent à qui les copie."""
    git = coffre.git
    messages = git.sortie(["log", "--all", "--format=%B"]).decode("utf-8", "replace")
    idents = git.sortie(["log", "--all", "--format=%an <%ae> %cn <%ce>"]).decode("utf-8", "replace")
    fichiers = git.sortie(["log", "--all", "--name-only", "--format="]).decode("utf-8", "replace")
    refs = git.sortie(["for-each-ref", "--format=%(refname)"]).decode()
    journal = "".join(f.read_text() for f in sorted(coffre.chemins.journal.glob("*.jsonl")))
    return {"messages": messages, "auteurs": idents, "fichiers": fichiers, "refs": refs, "journal": journal}


def temoins_trouves(coffre):
    return {nom: [t for t in TEMOINS if t in texte] for nom, texte in surfaces(coffre).items()
            if any(t in texte for t in TEMOINS)}


def test_aucun_nom_quoi_que_le_client_envoie(client, coffre):
    for t in TEMOINS:
        # le nom À LA PLACE de l'id, et du magasin
        client.put("/v1/entrees/infra/%s" % t, content=json.dumps(corps_put(coffre, "infra")))
        client.put("/v1/entrees/%s/%s" % (t, ident(1)), content=json.dumps(corps_put(coffre, "infra")))
        client.request("DELETE", "/v1/entrees/perso/%s" % t, content=json.dumps({"version_attendue": "a" * 40}))
        # le nom dans des clés EN TROP d'une écriture qui serait sinon acceptée
        client.put("/v1/entrees/infra/%s" % ident(2), content=json.dumps({**corps_put(coffre, "infra"),
                                                                          "motif": t, "nom": t}))
        client.post("/v1/lots", content=json.dumps({"operations": [
            {"op": "put", "magasin": "infra", "id": t, **corps_put(coffre, "infra")}]}))
        client.post("/v1/lots", content=json.dumps({"operations": [
            {"op": "put", "magasin": "infra", "id": ident(3), "service": t, **corps_put(coffre, "infra")}]}))
        # le nom comme APPAREIL, et dans la requête
        client.put("/v1/entrees/infra/%s" % ident(4), content=json.dumps(corps_put(coffre, "infra")),
                   headers={"X-Coffre-Appareil": t})
        client.get("/v1/journal", params={"depuis": t})
    # des écritures ACCEPTÉES, pour que les surfaces ne soient pas vides
    f = entree_pour("infra")
    assert client.put("/v1/entrees/infra/%s" % ident(5), content=json.dumps(corps_put(coffre, "infra", f))).status_code == 201
    assert client.request("DELETE", "/v1/entrees/infra/%s" % ident(5),
                          content=json.dumps({"version_attendue": sha1_blob(f)})).status_code == 200
    s = surfaces(coffre)
    assert len(s["messages"].splitlines()) >= 3 and "infra/" in s["fichiers"] and s["journal"].count("\n") >= 20, \
        "surfaces presque vides : le balayage ne balaierait rien"
    assert temoins_trouves(coffre) == {}, "un NOM en clair a atteint le dépôt ou le journal"


def test_le_balayage_voit_un_nom_plante_a_la_main(coffre):
    """Contrôle positif : un témoin planté dans un commit ET dans le journal est TROUVÉ."""
    git = coffre.git
    tete = coffre.tete()
    arbre = git.texte(["rev-parse", tete + "^{tree}"])
    env = {"GIT_AUTHOR_NAME": "github.com", "GIT_AUTHOR_EMAIL": "alice@exemple.fr",
           "GIT_COMMITTER_NAME": "x", "GIT_COMMITTER_EMAIL": "x@x"}
    c = git.texte(["commit-tree", arbre, "-p", tete, "-m", "nord.postgres_password"], env=env)
    git.sortie(["update-ref", "refs/heads/main", c, tete])
    (coffre.chemins.journal / "2026-09.jsonl").open("a").write('{"id8": "vault.exemple"}\n')
    trouves = temoins_trouves(coffre)
    assert set(trouves) == {"messages", "auteurs", "journal"}, trouves


@pytest.mark.parametrize("message", [
    "coffre/v1 ecrire infra/github.c", "coffre/v1 ecrire github.com/01234567", "coffre/v1 lot 3 op github.com",
    "coffre/v1 cles 5 fichiers nord", "coffre/v1 ecrire infra/0123456789", "nord.postgres_password",
])
def test_la_transaction_refuse_un_message_hors_grammaire(coffre, message):
    """La forme, pas la consigne : même un appelant fautif ne peut pas commiter un texte libre."""
    from coffre_service.depot import Depot
    d = Depot(coffre.chemins.depot)
    avant = coffre.tete()
    with d.transaction() as tx:
        with pytest.raises(ValueError, match="grammaire"):
            tx.appliquer({"infra/01/%s.age" % ("01" + "0" * 30): entree_pour("infra")}, message, "mac-mini", 0)
    assert coffre.tete() == avant


@pytest.mark.parametrize("chemin", ["infra/github.com.age", "infra/01/01aa.age", "notes/x.age",
                                    "infra/02/01" + "0" * 30 + ".age", "cles/autre.age", "infra/.age-recipients.bak"])
def test_la_transaction_refuse_un_chemin_hors_format(coffre, chemin):
    from coffre_service.depot import Depot
    d = Depot(coffre.chemins.depot)
    with d.transaction() as tx:
        with pytest.raises(ValueError, match="chemin interdit"):
            tx.appliquer({chemin: b"x"}, "coffre/v1 lot 1 op", "mac-mini", 0)


def test_un_arbre_deja_pollue_est_refuse_pas_servi(coffre, client):
    """Un fichier inattendu arrivé HORS du service (push direct) : le service refuse d'écrire
    dessus (500 etat_invalide) au lieu de le perpétuer commit après commit."""
    import tempfile
    from pathlib import Path
    git = coffre.git
    tete = coffre.tete()
    with tempfile.TemporaryDirectory() as t:
        f = Path(t) / "b"
        f.write_bytes(b"github.com\n")
        blob = git.texte(["hash-object", "-w", str(f)])
        idx = {"GIT_INDEX_FILE": str(Path(t) / "i")}
        git.sortie(["read-tree", tete], env=idx)
        git.sortie(["update-index", "--add", "--cacheinfo", "100644,%s,notes/intrus.txt" % blob], env=idx)
        arbre = git.texte(["write-tree"], env=idx)
    c = git.texte(["commit-tree", arbre, "-p", tete, "-m", "intrus"],
                  env={"GIT_AUTHOR_NAME": "x", "GIT_AUTHOR_EMAIL": "x@x", "GIT_COMMITTER_NAME": "x", "GIT_COMMITTER_EMAIL": "x@x"})
    git.sortie(["update-ref", "refs/heads/main", c, tete])
    r = client.put("/v1/entrees/infra/%s" % ident(1), content=json.dumps(corps_put(coffre, "infra")))
    assert (r.status_code, r.json()) == (500, {"erreur": "etat_invalide"})
    assert client.get("/v1/etat").status_code == 500
    assert coffre.tete() == c
