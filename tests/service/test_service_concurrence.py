"""Écrivain unique PAR CONSTRUCTION (R7) : N processus DISTINCTS écrivent en même temps ⇒
historique linéaire, aucune écriture acquittée perdue, aucune mise à jour perdue sur un même id.

Contrôle positif de la concurrence elle-même : sur le même id, des 409 DOIVENT survenir — sinon
les écrivains se sont succédé et le banc n'a rien éprouvé. Et le filet sous le verrou : un
écrivain qui NE prend PAS le verrou (un push direct) déplace la branche entre `commit-tree` et
`update-ref` ; le CAS de git le voit, le service relit, revalide et rejoue UNE fois, puis refuse.
"""
from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from pathlib import Path

from banc_service import corps_put_brut, environnement, ident
from coffre_service.git import Git
from coffre_service.metier import Service

ECRIVAIN = Path(__file__).resolve().parent / "outils" / "ecrivain.py"


def lancer(coffre, *args):
    # Attente du verrou LARGE : ce banc éprouve l'ordre et la perte, pas la latence — sur un Mac
    # chargé (charge 650 mesurée le 2026-09-27), un appel git coûte jusqu'à 400 ms.
    return subprocess.Popen([sys.executable, str(ECRIVAIN), *map(str, args)],
                            env=environnement(coffre, attente_verrou=600),
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def recolter(p, delai=900):
    out, err = p.communicate(timeout=delai)
    assert p.returncode == 0, "écrivain en échec (%s) : %s" % (p.returncode, err.decode()[-800:])
    return json.loads(out)


def lineaire(coffre):
    fusions = coffre.git.texte(["rev-list", "--min-parents=2", "refs/heads/main"])
    assert fusions == "", "un commit de fusion : l'historique n'est plus linéaire"
    return int(coffre.git.texte(["rev-list", "--count", "refs/heads/main"]))


def test_n_ecrivains_ids_distincts(coffre):
    avant = lineaire(coffre)
    top = time.time() + 4.0
    procs = [lancer(coffre, "distincts", 1000 * k, 4, top) for k in range(5)]
    sorties = [recolter(p) for p in procs]
    resultats = [r for s in sorties for r in s["resultats"]]
    assert len(resultats) == 20
    fenetres = sorted(s["fenetre"] for s in sorties)
    assert any(b[0] < a[1] for a, b in zip(fenetres, fenetres[1:])), \
        "aucun écrivain ne s'est chevauché : le banc n'a rien éprouvé de concurrent"
    assert all(r["statut"] == 201 for r in resultats), [r for r in resultats if r["statut"] != 201][:3]
    assert lineaire(coffre) == avant + 20, "un commit par écriture acquittée, ni plus ni moins"
    arbre = dict(l.split("\t")[::-1] for l in coffre.git.texte(["ls-tree", "-r", "refs/heads/main", "infra"]).splitlines())
    arbre = {chemin: meta.split()[2] for chemin, meta in arbre.items()}
    for r in resultats:
        chemin = "infra/%s/%s.age" % (r["id"][:2], r["id"])
        assert arbre.get(chemin) == r["corps"]["version"], "écriture ACQUITTÉE absente du dépôt : %s" % chemin
    journalises = [e for e in coffre.journal() if e["action"] == "ecrire" and e["statut"] == "ok"]
    assert len(journalises) == 20
    coffre.fsck()


def test_n_ecrivains_meme_id_aucune_mise_a_jour_perdue(coffre):
    i = ident(7)
    top = time.time() + 4.0
    procs = [lancer(coffre, "meme", i, 3, top) for _ in range(5)]
    resultats = [recolter(p) for p in procs]
    for r in resultats:
        assert "versions" in r, r
    acquittees = [v for r in resultats for v in r["versions"]]
    conflits = sum(r["conflits"] for r in resultats)
    assert conflits > 0, "aucun 409 : les écrivains ne se sont pas croisés, le banc n'a rien éprouvé"
    chemin = "infra/%s/%s.age" % (i[:2], i)
    historique = coffre.git.texte(["log", "--format=%H", "refs/heads/main", "--", chemin]).split()
    assert len(historique) == len(acquittees) == 15, "chaque version acquittée est UN commit du chemin"
    versions = [coffre.git.texte(["rev-parse", "%s:%s" % (c, chemin)]) for c in historique]
    assert sorted(versions) == sorted(acquittees), "une version acquittée manque à l'historique"
    coffre.fsck()


def test_fils_du_meme_processus_serialises(coffre):
    """Le service réel : UN processus, ses fils (threadpool d'uvicorn). flock sérialise aussi les
    fils, parce que chaque écriture ouvre SA description de fichier."""
    svc = Service(coffre.chemins)
    resultats = []

    def ecrire(k):
        resultats.append(svc.put("mac-mini", "infra", ident(500 + k), corps_put_brut(svc, "infra")))
    fils = [threading.Thread(target=ecrire, args=(k,)) for k in range(8)]
    for f in fils:
        f.start()
    for f in fils:
        f.join()
    assert [s for s, _ in resultats] == [201] * 8
    assert svc.depot.etat().compte()["infra"] == 8
    lineaire(coffre)


# ── le filet sous le verrou : un écrivain qui ne prend pas le verrou ───────────────────────────
def commit_etranger(vrai, git, chemin=None):
    """Un commit fait SANS le service ni son verrou (comme un push direct) : vide, ou qui écrit
    `chemin`. Rend son empreinte."""
    tete = vrai(git, ["rev-parse", "refs/heads/main"]).stdout.decode().strip()
    ident_env = {"GIT_AUTHOR_NAME": "voyou", "GIT_AUTHOR_EMAIL": "v@x", "GIT_COMMITTER_NAME": "voyou",
                 "GIT_COMMITTER_EMAIL": "v@x"}
    if chemin is None:
        arbre = vrai(git, ["rev-parse", tete + "^{tree}"]).stdout.decode().strip()
    else:
        import tempfile
        from banc_service import entree_pour
        with tempfile.TemporaryDirectory() as t:
            f = Path(t) / "b"
            f.write_bytes(entree_pour("infra"))
            blob = vrai(git, ["hash-object", "-w", str(f)]).stdout.decode().strip()
            idx = {"GIT_INDEX_FILE": str(Path(t) / "i")}
            vrai(git, ["read-tree", tete], env=idx)
            vrai(git, ["update-index", "--add", "--cacheinfo", "100644,%s,%s" % (blob, chemin)], env=idx)
            arbre = vrai(git, ["write-tree"], env=idx).stdout.decode().strip()
    c = vrai(git, ["commit-tree", arbre, "-p", tete, "-m", "voyou"], env=ident_env).stdout.decode().strip()
    assert vrai(git, ["update-ref", "refs/heads/main", c, tete]).returncode == 0
    return c


def ecrivain_voyou(fois, chemin=None):
    """Enveloppe Git.executer : juste AVANT chaque `update-ref` du service, un commit étranger
    déplace la branche, `fois` fois au plus."""
    vrai = Git.executer
    compte = {"n": 0, "commits": []}

    def executer(self, arguments, *a, **k):
        if arguments and arguments[0] == "update-ref" and compte["n"] < fois:
            compte["n"] += 1
            compte["commits"].append(commit_etranger(vrai, self, chemin))
        return vrai(self, arguments, *a, **k)
    return executer, compte


def test_branche_deplacee_une_fois_rejouee_sans_rien_perdre(coffre, monkeypatch):
    executer, compte = ecrivain_voyou(1)
    monkeypatch.setattr(Git, "executer", executer)
    svc = Service(coffre.chemins)
    statut, corps = svc.put("mac-mini", "infra", ident(1), corps_put_brut(svc, "infra"))
    assert statut == 201, corps
    assert compte["n"] == 1
    base = coffre.git.executer(["merge-base", "--is-ancestor", compte["commits"][0], "refs/heads/main"])
    assert base.returncode == 0, "le commit étranger a été ÉCRASÉ : update-ref sans <ancien>"
    assert coffre.git.texte(["rev-parse", "refs/heads/main^"]) == compte["commits"][0]


def test_branche_deplacee_sans_cesse_refus_500(coffre, monkeypatch):
    executer, compte = ecrivain_voyou(99)
    monkeypatch.setattr(Git, "executer", executer)
    svc = Service(coffre.chemins)
    statut, corps = svc.put("mac-mini", "infra", ident(1), corps_put_brut(svc, "infra"))
    assert (statut, corps) == (500, {"erreur": "reference_concurrente"})
    assert compte["n"] == 2, "réessayé UNE fois, pas plus"
    assert coffre.git.texte(["rev-parse", "refs/heads/main"]) == compte["commits"][-1]
    assert coffre.journal()[-1]["statut"] == "reference_concurrente"


def test_branche_deplacee_qui_perime_la_requete_409(coffre, monkeypatch):
    """Le commit étranger ÉCRIT le chemin visé : la revalidation doit refuser (409 version),
    jamais écraser ce qu'elle n'a pas validé."""
    i = ident(3)
    chemin = "infra/%s/%s.age" % (i[:2], i)
    executer, compte = ecrivain_voyou(1, chemin)
    monkeypatch.setattr(Git, "executer", executer)
    svc = Service(coffre.chemins)
    statut, corps = svc.put("mac-mini", "infra", i, corps_put_brut(svc, "infra"))
    assert statut == 409 and corps["erreur"] == "version", corps
    assert corps["version_actuelle"] == coffre.git.texte(["rev-parse", "refs/heads/main:" + chemin])
    assert coffre.git.texte(["rev-parse", "refs/heads/main"]) == compte["commits"][0], "rien d'autre n'est écrit"
