"""Crash (SIGKILL) à CHAQUE étape de la plomberie (R7) ⇒ la branche est intacte (ou complète, si
le crash suit `update-ref`), `git fsck` est propre, et l'écriture SUIVANTE passe sans rien réparer
à la main.

Ce que ces bancs ferment : l'état « à réparer » d'un arbre de travail + commit (fichier écrit mais
pas commité, `index.lock` périmé qui bloque tout — I6/R7). Le crash est un VRAI SIGKILL du
processus écrivain (outils/ecrivain.py) : aucun `finally` ne s'exécute. Le verrou `flock` meurt
avec lui ; un `refs/heads/main.lock` laissé par un git tué pendant `update-ref` est retiré sous le
verrou par l'écrivain suivant (et ce retrait est lui-même éprouvé : muté, l'écriture suivante
échoue).
"""
from __future__ import annotations

import signal
import subprocess
import sys
from pathlib import Path

import pytest

from banc_service import corps_put_brut, environnement, ident
from coffre_service.depot import Transaction
from coffre_service.metier import Service

ECRIVAIN = Path(__file__).resolve().parent / "outils" / "ecrivain.py"
AVANT_UPDATE_REF = [(e, q) for e in Transaction.ETAPES for q in ("avant", "apres")
                    if (e, q) != ("update-ref", "apres")]


def crasher(coffre, etape, quand, i):
    p = subprocess.run([sys.executable, str(ECRIVAIN), "crash", etape, quand, i], env=environnement(coffre),
                       capture_output=True, timeout=300)
    return p


def l_ecriture_suivante_passe(coffre):
    svc = Service(coffre.chemins)
    statut, corps = svc.put("mac-mini", "infra", ident(99), corps_put_brut(svc, "infra"))
    assert statut == 201, "après le crash, l'écriture suivante doit passer sans réparation : %s" % corps


def test_les_etapes_nommees_sont_celles_que_git_execute(coffre, monkeypatch):
    """Contrôle positif du banc : chaque étape visée est bien une sous-commande que l'écriture
    exécute (sinon le « crash » ne tomberait jamais, et le banc serait vert pour rien)."""
    from coffre_service.git import Git
    vues = []
    vrai = Git.executer
    monkeypatch.setattr(Git, "executer", lambda self, a, *x, **k: (vues.append(a[0]), vrai(self, a, *x, **k))[1])
    svc = Service(coffre.chemins)
    assert svc.put("mac-mini", "infra", ident(5), corps_put_brut(svc, "infra"))[0] == 201
    for etape in Transaction.ETAPES:
        assert etape in vues, etape
    assert vues.index("hash-object") < vues.index("read-tree") < vues.index("update-index") \
        < vues.index("write-tree") < vues.index("commit-tree") < vues.index("update-ref")


@pytest.mark.parametrize("etape, quand", AVANT_UPDATE_REF)
def test_crash_avant_la_publication_branche_intacte(coffre, etape, quand):
    avant = coffre.tete()
    p = crasher(coffre, etape, quand, ident(1))
    assert p.returncode == -signal.SIGKILL, "le crash n'a pas eu lieu : %s" % p.stdout.decode()[:300]
    assert coffre.tete() == avant, "la branche a bougé alors que update-ref n'a pas eu lieu"
    # Le dossier provisoire (blobs, index) ne vit que de hash-object à write-tree. Tué DEDANS, le
    # processus l'a laissé, et il doit être dans le coffre de banc, pas dans le dossier temporaire du
    # Mac (contrôle positif : il existe, et il est LÀ) ; tué APRÈS, il était déjà retiré.
    restes = list((coffre.racine / "tmp").glob("coffre-*"))
    if etape in ("hash-object", "read-tree", "update-index", "write-tree"):
        assert restes, "dossier provisoire hors du coffre de banc"
    else:
        assert not restes, "dossier provisoire encore là après write-tree : %s" % restes
    assert coffre.version("infra/%s/%s.age" % (ident(1)[:2], ident(1))) is None
    assert not [e for e in coffre.journal() if e["action"] == "ecrire"], "rien de journalisé pour un non-commit"
    coffre.fsck()
    l_ecriture_suivante_passe(coffre)
    coffre.fsck()


def test_crash_apres_la_publication_ecriture_complete(coffre):
    avant = coffre.tete()
    p = crasher(coffre, "update-ref", "apres", ident(1))
    assert p.returncode == -signal.SIGKILL
    assert coffre.git.texte(["rev-parse", "refs/heads/main^"]) == avant, "le commit est publié, sur l'ancien"
    assert coffre.version("infra/%s/%s.age" % (ident(1)[:2], ident(1))) is not None
    coffre.fsck()
    l_ecriture_suivante_passe(coffre)


def test_verrou_de_ref_perime_retire_sous_flock(coffre):
    """Un git tué PENDANT update-ref laisse refs/heads/main.lock : sans retrait, plus AUCUNE
    écriture ne passerait (« cannot lock ref »)."""
    (coffre.chemins.depot / "refs" / "heads" / "main.lock").write_text(coffre.tete() + "\n")
    (coffre.chemins.depot / "packed-refs.lock").write_text("")
    l_ecriture_suivante_passe(coffre)
    assert not (coffre.chemins.depot / "refs" / "heads" / "main.lock").exists()
    assert not (coffre.chemins.depot / "packed-refs.lock").exists()


def test_sans_retrait_le_verrou_perime_bloque_tout(coffre, monkeypatch):
    """Contrôle positif du précédent : sans le retrait, le verrou périmé BLOQUE — c'est bien lui
    que le retrait débloque, pas un hasard du décor."""
    from coffre_service.depot import Depot
    monkeypatch.setattr(Depot, "_retirer_verrous_perimes", lambda self: None)
    (coffre.chemins.depot / "refs" / "heads" / "main.lock").write_text(coffre.tete() + "\n")
    svc = Service(coffre.chemins)
    statut, corps = svc.put("mac-mini", "infra", ident(1), corps_put_brut(svc, "infra"))
    assert (statut, corps) == (500, {"erreur": "git"})


def test_crash_pendant_qu_un_autre_attend_le_verrou(coffre):
    """Le verrou d'un processus TUÉ est rendu par le noyau : l'écrivain qui l'attendait passe."""
    import os
    import threading
    import time
    from coffre_service.verrou import VerrouIndisponible, verrou_exclusif
    tenant = subprocess.Popen([sys.executable, "-c", (
        "import sys, time; sys.path.insert(0, %r)\n"
        "from coffre_service.verrou import verrou_exclusif\n"
        "from pathlib import Path\n"
        "with verrou_exclusif(Path(%r), 5):\n"
        "    print('tenu', flush=True); time.sleep(600)\n") % (str(Path(__file__).resolve().parents[2] / "service"),
                                                            str(coffre.chemins.depot))],
        stdout=subprocess.PIPE)
    try:
        assert tenant.stdout.readline().strip() == b"tenu"
        with pytest.raises(VerrouIndisponible):  # contrôle positif : il est VRAIMENT tenu
            with verrou_exclusif(coffre.chemins.depot, 0.3):
                pass
        obtenu = {}

        def attendre():
            with verrou_exclusif(coffre.chemins.depot, 60):
                obtenu["t"] = time.monotonic()
        f = threading.Thread(target=attendre)
        f.start()
        time.sleep(0.5)
        assert "t" not in obtenu, "l'attente n'attendait rien"
        tue = time.monotonic()
        os.kill(tenant.pid, signal.SIGKILL)
        f.join(timeout=60)
        assert obtenu.get("t", 0) >= tue, "l'écrivain en attente n'a pas obtenu le verrou après la mort du tenant"
    finally:
        tenant.kill()
        tenant.wait()
