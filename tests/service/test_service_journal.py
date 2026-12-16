"""Le journal (API § 5) : lignes aux huit clés EXACTES, un fichier par mois, fsync, lecture par
`GET /v1/journal?depuis=`, refus journalisés — et le refus, PAR FORME, de tout champ libre."""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone

import pytest

from banc_service import corps_put, entree_pour, ident, sha1_blob
from coffre_service import journal as jl

ID1, ID2 = ident(1), ident(2)
CLES = ["ts", "appareil", "action", "magasin", "id8", "version", "commit", "statut"]


def test_ecriture_journalisee(client, coffre):
    f = entree_pour("infra")
    r = client.put("/v1/entrees/infra/%s" % ID1, content=json.dumps(corps_put(coffre, "infra", f)))
    e = coffre.journal()[-1]
    assert list(e) == CLES
    assert {k: e[k] for k in CLES[1:]} == {"appareil": "mac-mini", "action": "ecrire", "magasin": "infra",
                                             "id8": ID1[:8], "version": sha1_blob(f), "commit": r.json()["commit"],
                                             "statut": "ok"}
    mois = datetime.now(timezone.utc).strftime("%Y-%m")
    assert (coffre.chemins.journal / ("%s.jsonl" % mois)).is_file()
    assert oct(os.stat(coffre.chemins.journal / ("%s.jsonl" % mois)).st_mode & 0o777) == "0o600"


def test_lot_journalise_une_ligne_par_operation(client, coffre):
    ops = [{"op": "put", "magasin": "infra", "id": i, **corps_put(coffre, "infra")} for i in (ID1, ID2)]
    commit = client.post("/v1/lots", content=json.dumps({"operations": ops})).json()["commit"]
    dernieres = coffre.journal()[-2:]
    assert [(e["action"], e["id8"], e["commit"]) for e in dernieres] == [("ecrire", ID1[:8], commit),
                                                                         ("ecrire", ID2[:8], commit)]


def test_refus_journalises_avec_leur_statut(client, coffre):
    client.put("/v1/entrees/infra/%s" % ID1, content=json.dumps(corps_put(coffre, "infra", version="e" * 40)))
    client.put("/v1/entrees/infra/github.com", content=json.dumps(corps_put(coffre, "infra")))
    e1, e2 = coffre.journal()[-2:]
    assert (e1["statut"], e1["magasin"], e1["id8"], e1["commit"]) == ("version", "infra", ID1[:8], None)
    assert (e2["statut"], e2["magasin"], e2["id8"]) == ("requete_invalide", None, None), \
        "un « id » hors forme (ici un nom de site) n'est JAMAIS journalisé"


def test_get_journal_depuis(client, coffre):
    t0 = datetime.now(timezone.utc) - timedelta(seconds=1)
    client.put("/v1/entrees/infra/%s" % ID1, content=json.dumps(corps_put(coffre, "infra")))
    r = client.get("/v1/journal", params={"depuis": t0.isoformat()})
    assert r.status_code == 200 and list(r.json()) == ["evenements"]
    evs = r.json()["evenements"]
    assert [e["action"] for e in evs] == ["ecrire"], "la ligne « cles » de la cérémonie est d'avant t0"
    futur = (datetime.now(timezone.utc) + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert client.get("/v1/journal", params={"depuis": futur}).json() == {"evenements": []}
    tout = client.get("/v1/journal", params={"depuis": "2000-01-01T00:00:00+00:00"}).json()["evenements"]
    assert [e["action"] for e in tout][0] == "cles" and len(tout) == len(coffre.journal())


@pytest.mark.parametrize("requete", ["/v1/journal", "/v1/journal?depuis=hier", "/v1/journal?depuis=2026-01-01T00:00:00",
                                     "/v1/journal?depuis=2026-01-01T00:00:00Z&x=1",
                                     "/v1/journal?depuis=2026-01-01T00:00:00Z&depuis=2026-01-02T00:00:00Z"])
def test_get_journal_depuis_invalide_400(client, requete):
    r = client.get(requete)
    assert (r.status_code, r.json()) == (400, {"erreur": "requete_invalide"}), requete


def test_journal_tronque_jamais_en_silence(coffre):
    from coffre_service.metier import Service
    s = Service(coffre.chemins)
    t = jl.maintenant()
    s.journal.ecrire([jl.evenement(t, "mac-mini", "lecture", statut="appareil_refuse") for _ in range(5)])
    statut, corps = s.lire_journal("2000-01-01T00:00:00Z", limite=3)
    assert (statut, corps) == (413, {"erreur": "trop_grand"})


def test_un_fichier_par_mois(tmp_path):
    j = jl.Journal(tmp_path)
    for mois in (1, 2):
        t = datetime(2026, mois, 15, 12, tzinfo=timezone.utc)
        j.ecrire([jl.evenement(t, "mac-mini", "ecrire", "perso", ID1, "a" * 40, "b" * 40)])
    assert sorted(p.name for p in tmp_path.iterdir()) == ["2026-01.jsonl", "2026-02.jsonl"]
    evs, _ = j.lire(datetime(2026, 2, 1, tzinfo=timezone.utc))
    assert [e["ts"][:7] for e in evs] == ["2026-02"]


def test_fsync_a_chaque_ecriture(tmp_path, monkeypatch):
    appels = []
    vrai = os.fsync
    monkeypatch.setattr(jl.os, "fsync", lambda fd: (appels.append(fd), vrai(fd)))
    jl.Journal(tmp_path).ecrire([jl.evenement(jl.maintenant(), "mac-mini", "ecrire", "perso", ID1)])
    assert len(appels) == 1


@pytest.mark.parametrize("champ, valeur", [
    ("appareil", "github.com"), ("magasin", "github"), ("id8", "nord.po"), ("version", "alice@example.com"),
    ("commit", "x" * 40), ("action", "nord"), ("statut", "postgres_password"),
])
def test_le_journal_refuse_tout_champ_libre(tmp_path, champ, valeur):
    e = jl.evenement(jl.maintenant(), "mac-mini", "ecrire", "perso", ID1, "a" * 40, "b" * 40)
    e[champ] = valeur
    with pytest.raises(ValueError):
        jl.Journal(tmp_path).ecrire([e])
    assert not list(tmp_path.iterdir()), "rien n'est écrit"


def test_ligne_coupee_par_un_crash_est_sautee(tmp_path):
    j = jl.Journal(tmp_path)
    t = datetime(2026, 9, 27, 12, tzinfo=timezone.utc)
    j.ecrire([jl.evenement(t, "mac-mini", "ecrire", "perso", ID1)])
    with open(tmp_path / "2026-09.jsonl", "a") as f:
        f.write('{"ts":"2026-09-27T12:00:01.000Z","appar')
    evs, tronque = j.lire(datetime(2026, 9, 1, tzinfo=timezone.utc))
    assert len(evs) == 1 and not tronque
    # L'événement SUIVANT ne doit pas se coller aux restes de la ligne coupée.
    j.ecrire([jl.evenement(t, "mac-mini", "supprimer", "perso", ID2)])
    evs, _ = j.lire(datetime(2026, 9, 1, tzinfo=timezone.utc))
    assert [e["action"] for e in evs] == ["ecrire", "supprimer"]
