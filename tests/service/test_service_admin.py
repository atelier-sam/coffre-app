"""Les gestes d'administration : initialiser, verifier, ecrire-cles, bundle, gc — par la commande
`coffre-service` elle-même (sous-processus, comme `docker exec` la lancera), et par leurs
fonctions pour les cas fins."""
from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from banc_service import A, B, TAG, b64, environnement, entree_pour, fabriquer_age, ident
from coffre_service import admin
from coffre_service.git import GIT, Git


def commande(coffre, *args, entree=b""):
    return subprocess.run([sys.executable, "-m", "coffre_service", *args], input=entree, capture_output=True,
                          env=environnement(coffre), timeout=300)


# ── initialiser / verifier ─────────────────────────────────────────────────────────────────────
def test_initialiser_un_depot_nu_durci(tmp_path):
    d = tmp_path / "depot.git"
    admin.initialiser(d)
    g = Git(d)
    assert g.texte(["rev-parse", "--is-bare-repository"]) == "true"
    assert g.texte(["rev-parse", "--show-object-format"]) == "sha1"
    assert g.texte(["rev-parse", "--show-ref-format"]) == "files"
    assert g.texte(["symbolic-ref", "HEAD"]) == "refs/heads/main"
    for cle, valeur in admin.REGLAGES:
        assert g.texte(["config", "--local", "--get", cle]) == valeur, cle
    assert g.executer(["config", "--local", "--get", "core.fsyncMethod"]).returncode == 1, \
        "le dépôt de production garde la méthode fsync PAR DÉFAUT (les bancs seuls l'allègent)"
    assert not (d / "hooks").exists(), "aucun gabarit : pas de hooks/ d'exemple"
    assert (d / "coffre.lock").is_file()
    assert oct(os.stat(d).st_mode & 0o777) == "0o700"
    assert admin.verifier_depot(d) == []


def test_initialiser_epingle_sha1_et_files_quel_que_soit_le_defaut_de_git(tmp_path, monkeypatch):
    """git 3 passera ses défauts à SHA-256 et reftable : le contrat (API : empreintes de 40 hex)
    ne doit pas suivre. On simule ce git-là par les variables qu'il honore déjà."""
    import coffre_service.git as g
    vrai = g.environnement
    monkeypatch.setattr(g, "environnement", lambda depot, sup=None: {
        **vrai(depot, sup), "GIT_DEFAULT_HASH": "sha256", "GIT_DEFAULT_REF_FORMAT": "reftable"})
    temoin = tmp_path / "temoin.git"
    Git(temoin).sortie(["init", "--bare", "--quiet", str(temoin)])
    assert Git(temoin).texte(["rev-parse", "--show-object-format"]) == "sha256", \
        "contrôle positif : ce git-là crée bien du SHA-256 par défaut"
    d = tmp_path / "depot.git"
    admin.initialiser(d)
    assert Git(d).texte(["rev-parse", "--show-object-format"]) == "sha1"
    assert Git(d).texte(["rev-parse", "--show-ref-format"]) == "files"


def test_initialiser_est_idempotent_et_ne_touche_pas_un_depot_etranger(tmp_path, coffre):
    assert "déjà initialisé" in admin.initialiser(coffre.chemins.depot)
    etranger = tmp_path / "etranger"
    etranger.mkdir()
    (etranger / "photo.jpg").write_bytes(b"x")
    with pytest.raises(admin.ErreurAdmin, match="refus d'y toucher"):
        admin.initialiser(etranger)
    assert [p.name for p in etranger.iterdir()] == ["photo.jpg"]
    autre_git = tmp_path / "autre.git"
    Git(autre_git).sortie(["init", "--bare", "--quiet", str(autre_git)])
    with pytest.raises(admin.ErreurAdmin, match="coffre.format"):
        admin.initialiser(autre_git)


def test_verifier_voit_chaque_ecart(coffre):
    d = coffre.chemins.depot
    g = Git(d)
    g.sortie(["config", "--local", "gc.auto", "1"])
    (d / "hooks").mkdir()
    (d / "hooks" / "reference-transaction").write_text("#!/bin/sh\n")
    ecarts = admin.verifier_depot(d)
    assert any("gc.auto" in e for e in ecarts) and any("hooks" in e for e in ecarts), ecarts


def test_verifier_refuse_un_proprietaire_etranger(coffre):
    ecarts = admin.verifier_depot(coffre.chemins.depot, proprietaire=os.geteuid() + 1)
    assert len(ecarts) == 1 and "appartient" in ecarts[0]


def test_commande_verifier(coffre):
    r = commande(coffre, "verifier")
    assert r.returncode == 0 and json.loads(r.stdout) == {"sain": True, "ecarts": []}


# ── ecrire-cles ────────────────────────────────────────────────────────────────────────────────
def test_ceremonie_par_la_commande(coffre_vide):
    r = commande(coffre_vide, "ecrire-cles", "--appareil", "mac-mini", entree=coffre_vide.paquet_cles())
    assert r.returncode == 0, r.stderr.decode()
    sortie = json.loads(r.stdout)
    assert sortie["commit"] == coffre_vide.tete()
    assert set(sortie["versions"]) == {"cles/perso.age", "cles/secret.age", "perso/.age-recipients",
                                       "infra/.age-recipients", "serveur/.age-recipients"}
    assert coffre_vide.log("--format=%s|%an", "-1") == "coffre/v1 cles 5 fichiers|mac-mini\n"
    assert [e["action"] for e in coffre_vide.journal()] == ["cles"] * 5


def test_ceremonie_cas_par_fichier(coffre):
    """Rejouer la cérémonie « absent » sur un coffre qui a ses clés : refusé, rien d'écrit."""
    avant = coffre.tete()
    r = commande(coffre, "ecrire-cles", "--appareil", "mac-mini", entree=coffre.paquet_cles())
    assert r.returncode == 1 and b"version actuelle" in r.stderr
    assert coffre.tete() == avant


def test_rotation_de_perso_avec_la_bonne_version(coffre):
    v = coffre.version("perso/.age-recipients")
    paquet = {"fichiers": {"perso/.age-recipients": {"contenu_b64": b64(("%s\n%s\n" % (A, B)).encode()),
                                                     "version_attendue": v}}}
    sortie = admin.ecrire_cles(coffre.chemins, "mac-mini", json.dumps(paquet).encode())
    assert coffre.version("perso/.age-recipients") == sortie["versions"]["perso/.age-recipients"] != v
    assert coffre.log("--format=%s", "-1") == "coffre/v1 cles 1 fichier\n"


@pytest.mark.parametrize("fichiers, motif", [
    ({"cles/autre.age": b"x"}, "chemin non admis"),
    ({"../x": b"x"}, "chemin non admis"),
    ({"perso/.age-recipients": b"ssh-ed25519 AAAA\n"}, "ssh"),
    ({"perso/.age-recipients": b"# vide\n"}, "aucun destinataire"),
    ({"cles/perso.age": b"pas un fichier age\n"}, "première ligne"),
])
def test_ceremonie_refuse_les_formes(coffre_vide, fichiers, motif):
    paquet = {"fichiers": {c: {"contenu_b64": b64(o), "version_attendue": "absent"} for c, o in fichiers.items()}}
    with pytest.raises(admin.ErreurAdmin, match=motif):
        admin.ecrire_cles(coffre_vide.chemins, "mac-mini", json.dumps(paquet).encode())
    assert coffre_vide.tete() is None


def test_ceremonie_incomplete_refusee(coffre_vide):
    paquet = json.loads(coffre_vide.paquet_cles())
    del paquet["fichiers"]["serveur/.age-recipients"]
    with pytest.raises(admin.ErreurAdmin, match="manquerait.*serveur/.age-recipients"):
        admin.ecrire_cles(coffre_vide.chemins, "mac-mini", json.dumps(paquet).encode())


def test_cle_secrete_doit_suivre_infra(coffre_vide, coffre):
    with pytest.raises(admin.ErreurAdmin, match="cles/secret.age ne correspond pas"):
        admin.ecrire_cles(coffre_vide.chemins, "mac-mini", coffre_vide.paquet_cles(secret_types=["X25519"]))
    v = coffre.version("infra/.age-recipients")
    paquet = {"fichiers": {"infra/.age-recipients": {"contenu_b64": b64(("%s\n%s\n%s\n" % (A, B, TAG)).encode()),
                                                     "version_attendue": v}}}
    with pytest.raises(admin.ErreurAdmin, match="sans cles/secret.age"):
        admin.ecrire_cles(coffre.chemins, "mac-mini", json.dumps(paquet).encode())
    paquet["fichiers"]["cles/secret.age"] = {"contenu_b64": b64(fabriquer_age(["X25519", "X25519", "p256tag"])),
                                             "version_attendue": coffre.version("cles/secret.age")}
    admin.ecrire_cles(coffre.chemins, "mac-mini", json.dumps(paquet).encode())


def test_ceremonie_exige_un_appareil_actif(coffre_vide):
    for nom in ("ancien-mac", "inconnu", "Mac Mini"):
        r = commande(coffre_vide, "ecrire-cles", "--appareil", nom, entree=coffre_vide.paquet_cles())
        assert r.returncode == 2 and b"appareil" in r.stderr
    assert coffre_vide.tete() is None


# ── bundle ─────────────────────────────────────────────────────────────────────────────────────
def test_bundle_cree_verifie_et_restaurable(coffre, tmp_path):
    cible = coffre.racine / "sauvegarde" / "depot.bundle"
    r = commande(coffre, "bundle", str(cible))
    assert r.returncode == 0, r.stderr.decode()
    sortie = json.loads(r.stdout)
    assert sortie == {"paquet": str(cible), "tete": coffre.tete(), "octets": cible.stat().st_size}
    assert not [p for p in cible.parent.iterdir() if p.name.startswith(".")], "aucun reste provisoire"
    # restauration dans un dossier jetable : fsck et même tête
    restaure = tmp_path / "restaure.git"
    subprocess.run([GIT, "clone", "--bare", "--quiet", str(cible), str(restaure)], check=True, capture_output=True,
                   env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "GIT_CONFIG_NOSYSTEM": "1"})
    assert Git(restaure).texte(["rev-parse", "refs/heads/main"]) == coffre.tete()
    assert Git(restaure).executer(["fsck", "--full", "--strict"]).returncode == 0


def test_bundle_d_un_depot_vide_ne_casse_rien(coffre_vide):
    cible = coffre_vide.racine / "sauvegarde" / "depot.bundle"
    r = commande(coffre_vide, "bundle", str(cible))
    assert r.returncode == 0 and json.loads(r.stdout)["paquet"] is None
    assert not cible.exists()


def test_bundle_rate_ne_remplace_pas_le_precedent(coffre, monkeypatch):
    cible = coffre.racine / "sauvegarde" / "depot.bundle"
    admin.bundle(coffre.chemins.depot, cible)
    avant = cible.read_bytes()
    vrai = Git.executer

    def verify_rate(self, arguments, *a, **k):
        if arguments[:2] == ["bundle", "verify"]:
            return subprocess.CompletedProcess(arguments, 1, b"", b"paquet corrompu")
        return vrai(self, arguments, *a, **k)
    monkeypatch.setattr(Git, "executer", verify_rate)
    with pytest.raises(Exception):
        admin.bundle(coffre.chemins.depot, cible)
    assert cible.read_bytes() == avant, "un paquet non vérifié a remplacé le bon"
    assert not [p for p in cible.parent.iterdir() if p.name.startswith(".")]


def test_bundle_prend_le_verrou(coffre):
    from coffre_service.verrou import VerrouIndisponible, verrou_exclusif
    with verrou_exclusif(coffre.chemins.depot, 5):
        with pytest.raises(VerrouIndisponible):
            admin.bundle(coffre.chemins.depot, coffre.racine / "sauvegarde" / "x.bundle", attente=0.3)


# ── gc ─────────────────────────────────────────────────────────────────────────────────────────
def test_gc_sous_verrou_puis_fsck(coffre, client):
    for n in range(3):
        client.put("/v1/entrees/infra/%s" % ident(n), content=json.dumps({
            "age_b64": b64(entree_pour("infra")), "version_attendue": "absent",
            "destinataires_version": coffre.destinataires_version("infra")}))
    tete = coffre.tete()
    r = commande(coffre, "gc")
    assert r.returncode == 0 and json.loads(r.stdout) == {"gc": "ok", "fsck": "ok"}, r.stderr.decode()
    assert coffre.tete() == tete
    assert list((coffre.chemins.depot / "objects" / "pack").glob("*.pack")), "gc a bien empaqueté"
    from coffre_service.verrou import VerrouIndisponible, verrou_exclusif
    with verrou_exclusif(coffre.chemins.depot, 5):
        with pytest.raises(VerrouIndisponible):
            admin.gc(coffre.chemins.depot, attente=0.3)


def test_usage(coffre):
    for args in ([], ["inconnue"], ["bundle"], ["ecrire-cles"], ["gc", "x"]):
        assert commande(coffre, *args).returncode == 2, args
