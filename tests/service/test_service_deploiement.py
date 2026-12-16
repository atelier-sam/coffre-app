"""Les invariants du déploiement, lus sur les FICHIERS du commit — compose, Dockerfile, dépendances.

Chaque invariant est un état rendu impossible : un port publié, un docker.sock, un conteneur sans
init, une image non épinglée, une dépendance non hachée, un utilisateur root, un secret dans
l'image. Le déployeur les revérifie sur la configuration RÉSOLUE par compose, sur l'hôte ;
ce banc les tient dès le Mac, sans Docker.
"""
from __future__ import annotations

import importlib.metadata as meta
import re

import pytest
import yaml

from banc_service import RACINE

DEPLOY = RACINE / "deploy"
UID = "20611"


@pytest.fixture(scope="module")
def compose():
    return yaml.safe_load((DEPLOY / "docker-compose.yml").read_text())


@pytest.fixture(scope="module")
def dockerfile():
    return (DEPLOY / "Dockerfile").read_text()


def instructions(dockerfile):
    """Les instructions du Dockerfile (continuations jointes, commentaires retirés)."""
    lignes, courante = [], ""
    for l in dockerfile.splitlines():
        if l.lstrip().startswith("#") or not l.strip():
            continue
        courante += l.rstrip("\\").rstrip() + " "
        if not l.rstrip().endswith("\\"):
            lignes.append(courante.strip())
            courante = ""
    return lignes


# ── compose ────────────────────────────────────────────────────────────────────────────────────
def test_un_seul_service_nomme_coffre(compose):
    assert list(compose["services"]) == ["coffre"]
    s = compose["services"]["coffre"]
    assert s["container_name"] == "coffre"
    assert s["image"].startswith("coffre:${COFFRE_TAG:?"), "l'image est CELLE du commit, posée par le déployeur"
    assert s["pull_policy"] == "never", "une étiquette absente est une erreur, jamais un téléchargement"
    assert "build" not in s


def test_aucun_port_aucun_reseau(compose):
    s = compose["services"]["coffre"]
    assert "ports" not in s and "expose" not in s
    assert s["network_mode"] == "none"
    assert "networks" not in s and "networks" not in compose


def test_durcissement(compose):
    s = compose["services"]["coffre"]
    assert s["init"] is True, "règle absolue n°5 : init obligatoire"
    assert s["restart"] == "unless-stopped"
    assert s["read_only"] is True
    assert s["user"] == "%s:%s" % (UID, UID)
    assert s["cap_drop"] == ["ALL"] and "cap_add" not in s
    assert "no-new-privileges:true" in s["security_opt"]
    assert s.get("privileged") in (None, False)
    assert s["mem_limit"] and s["pids_limit"]
    assert any(t.startswith("/tmp:") for t in s["tmpfs"])


def test_volumes_exactement_les_cinq_dossiers(compose):
    s = compose["services"]["coffre"]
    cibles = {v["target"]: v for v in s["volumes"]}
    assert set(cibles) == {"/coffre/depot.git", "/coffre/run", "/coffre/config", "/coffre/journal", "/coffre/sauvegarde"}
    for cible, v in cibles.items():
        assert v["type"] == "bind"
        assert v["source"].startswith("${COFFRE_RACINE:?"), cible
        assert "docker.sock" not in v["source"]
    assert cibles["/coffre/config"].get("read_only") is True, "le service ne peut pas s'accorder un appareil"
    assert "env_file" not in s and "environment" not in s and "secrets" not in s, "le service n'a AUCUN secret"


def test_compose_ne_mentionne_ni_socket_docker_ni_secret():
    texte = (DEPLOY / "docker-compose.yml").read_text()
    code = "\n".join(l for l in texte.splitlines() if not l.lstrip().startswith("#"))
    for interdit in ("docker.sock", "privileged: true", "ports:", "TOKEN", "PASSWORD", "SECRET"):
        assert interdit not in code, interdit


# ── Dockerfile ─────────────────────────────────────────────────────────────────────────────────
def test_image_de_base_epinglee_par_empreinte(dockerfile):
    froms = [i for i in instructions(dockerfile) if i.startswith("FROM ")]
    assert len(froms) == 1
    assert re.fullmatch(r"FROM python:3\.11\.\d+-slim-trixie@sha256:[0-9a-f]{64}", froms[0]), froms[0]


def test_utilisateur_non_root_et_aucun_port(dockerfile):
    ins = instructions(dockerfile)
    users = [i for i in ins if i.startswith("USER ")]
    assert users == ["USER %s:%s" % (UID, UID)]
    assert ins.index(users[0]) < ins.index([i for i in ins if i.startswith("ENTRYPOINT")][0])
    assert not [i for i in ins if i.startswith("EXPOSE")]
    assert any("useradd --uid %s --gid %s" % (UID, UID) in i for i in ins)
    assert any("--shell /usr/sbin/nologin" in i for i in ins)


def test_dependances_installees_hachees(dockerfile):
    pips = [i for i in instructions(dockerfile) if "pip install" in i]
    assert len(pips) == 1
    for option in ("--require-hashes", "--no-deps", "--only-binary=:all:"):
        assert option in pips[0], option
    assert [i for i in instructions(dockerfile) if "apt-get install" in i and " git" in i]
    assert not [i for i in instructions(dockerfile) if "apt-get install" in i and "curl" in i]


def test_aucun_secret_dans_l_image(dockerfile):
    for i in instructions(dockerfile):
        if i.startswith(("ENV ", "ARG ", "LABEL ")):
            for mot in ("TOKEN", "SECRET", "PASSWORD", "PASSWD", "KEY", "CLE_"):
                assert mot not in i.upper().replace("DESCRIPTION", ""), (mot, i)


def test_les_chemins_de_l_image_sont_ceux_du_compose(dockerfile, compose):
    env = dict(re.findall(r"(COFFRE_[A-Z]+)=(\S+)", " ".join(i for i in instructions(dockerfile) if i.startswith("ENV "))))
    cibles = {v["target"] for v in compose["services"]["coffre"]["volumes"]}
    assert env["COFFRE_DEPOT"] in cibles and env["COFFRE_CONFIG"] in cibles and env["COFFRE_JOURNAL"] in cibles
    assert env["COFFRE_SOCKET"].rsplit("/", 1)[0] in cibles


def test_sonde_par_le_socket(dockerfile):
    assert 'HEALTHCHECK --interval=30s --timeout=10s --start-period=20s --retries=3 CMD ["coffre-service", "sonde"]' \
        in instructions(dockerfile)


def test_contexte_de_construction_restreint():
    lignes = [l for l in (DEPLOY / "Dockerfile.dockerignore").read_text().splitlines() if l and not l.startswith("#")]
    assert lignes[0] == "*" and "!service/coffre_service/" in lignes and "!service/requirements.txt" in lignes


def test_uid_du_service_partout_le_meme():
    """L'uid est le même dans l'image, le compose, le déployeur (propriétaire des dossiers)."""
    texte = (DEPLOY / "deployer-hote.sh").read_text()
    assert 'UID_SERVICE="${COFFRE_UID:-%s}"' % UID in texte
    assert "\nUID_IMAGE=%s " % UID in texte, "l'uid de l'image, contrôlé contre le compose résolu"


# ── dépendances ────────────────────────────────────────────────────────────────────────────────
def lire_exigences():
    texte = (RACINE / "service" / "requirements.txt").read_text()
    blocs = re.findall(r"^([a-z0-9-]+)==([0-9][^ \\]*) \\\n((?:    --hash=sha256:[0-9a-f]{64}(?: \\\n)?)+)", texte, re.M)
    return {nom: (v, re.findall(r"sha256:([0-9a-f]{64})", h)) for nom, v, h in blocs}, texte


def test_chaque_dependance_epinglee_et_hachee():
    exig, texte = lire_exigences()
    lignes_paquets = [l for l in texte.splitlines() if l and not l.startswith((" ", "#"))]
    assert len(exig) == len(lignes_paquets) >= 10, "une ligne sans version exacte ou sans empreinte"
    assert all(hs for _, hs in exig.values())


def _fermeture(racines):
    vus, pile = {}, list(racines)
    while pile:
        nom = pile.pop()
        cle = nom.lower().replace("_", "-")
        if cle in vus:
            continue
        d = meta.distribution(nom)
        vus[cle] = d.version
        for r in d.requires or []:
            exigence, _, marqueur = r.partition(";")
            if "extra ==" in marqueur:
                continue
            if marqueur.strip():
                from packaging.markers import Marker
                if not Marker(marqueur).evaluate({"python_version": "3.11", "platform_system": "Linux",
                                                  "sys_platform": "linux"}):
                    continue
            pile.append(re.split(r"[<>=!~ \[(]", exigence.strip())[0])
    return vus


def test_les_bancs_jouent_les_versions_de_l_image():
    """La fermeture de fastapi + uvicorn installée ICI (où jouent les bancs) = requirements.txt,
    paquet pour paquet ET version pour version : sinon les bancs éprouvent une autre pile."""
    exig, _ = lire_exigences()
    ici = _fermeture(["fastapi", "uvicorn"])
    assert {n: v for n, (v, _) in exig.items()} == ici


# ── la copie vendorisée de marge-hote, et la porte qui la compose ────────────────────────────
MARGE = DEPLOY / "marge-hote"
VENDORISES = ("marge.awk", "creneau.awk", "marge-cas.tsv", "creneau-cas.tsv")


def test_marge_hote_provenance_recalculee():
    import hashlib
    lignes = [l for l in (MARGE / "PROVENANCE").read_text().splitlines() if l and not l.startswith("#")]
    assert re.fullmatch(r"source atelier-resources@[0-9a-f]{40} packages/marge-hote", lignes[0])
    declarees = dict(reversed(re.fullmatch(r"sha256 ([0-9a-f]{64})  (\S+)", l).groups()) for l in lignes[1:])
    assert set(declarees) == set(VENDORISES)
    for f in VENDORISES:
        assert hashlib.sha256((MARGE / f).read_bytes()).hexdigest() == declarees[f], \
            "%s retouché sans sa provenance : corriger la SOURCE (atelier-resources) puis revendoriser" % f
