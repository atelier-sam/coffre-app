"""Les contrôles POSITIFS de la plomberie : le service ne croit git sur parole ni pour les
empreintes des blobs, ni pour l'arbre écrit. Un git (ou un disque) qui rendrait autre chose que
ce qui a été demandé fait refuser l'écriture — 500 NOMMÉ, rien de publié."""
from __future__ import annotations

import subprocess

from banc_service import corps_put_brut, ident
from coffre_service.git import Git
from coffre_service.metier import Service


def git_qui_ment(sous_commande, faux):
    vrai = Git.executer

    def executer(self, arguments, *a, **k):
        r = vrai(self, arguments, *a, **k)
        if arguments and arguments[0] == sous_commande and r.returncode == 0:
            return subprocess.CompletedProcess(r.args, 0, faux(self, r.stdout), r.stderr)
        return r
    return executer


def test_arbre_ecrit_different_de_l_attendu_refuse(coffre, monkeypatch):
    avant = coffre.tete()
    ancien_arbre = coffre.git.texte(["rev-parse", avant + "^{tree}"]).encode()
    monkeypatch.setattr(Git, "executer", git_qui_ment("write-tree", lambda self, sortie: ancien_arbre + b"\n"))
    svc = Service(coffre.chemins)
    statut, corps = svc.put("mac-mini", "infra", ident(1), corps_put_brut(svc, "infra"))
    assert (statut, corps) == (500, {"erreur": "arbre_incoherent"})
    assert coffre.tete() == avant


def test_empreinte_de_blob_differente_refusee(coffre, monkeypatch):
    avant = coffre.tete()
    monkeypatch.setattr(Git, "executer", git_qui_ment("hash-object", lambda self, sortie: b"0" * 40 + b"\n"))
    svc = Service(coffre.chemins)
    statut, corps = svc.put("mac-mini", "infra", ident(1), corps_put_brut(svc, "infra"))
    assert (statut, corps) == (500, {"erreur": "arbre_incoherent"})
    assert coffre.tete() == avant


def test_panne_de_git_500_nommee_et_rien_publie(coffre, monkeypatch):
    avant = coffre.tete()
    vrai = Git.executer

    def executer(self, arguments, *a, **k):
        if arguments and arguments[0] == "commit-tree":
            return subprocess.CompletedProcess(arguments, 128, b"", b"fatal: disque plein")
        return vrai(self, arguments, *a, **k)
    monkeypatch.setattr(Git, "executer", executer)
    svc = Service(coffre.chemins)
    statut, corps = svc.put("mac-mini", "infra", ident(1), corps_put_brut(svc, "infra"))
    assert (statut, corps) == (500, {"erreur": "git"})
    assert coffre.tete() == avant
    assert coffre.journal()[-1]["statut"] == "git"
