"""Le synchroniseur (deploy/synchroniseur, API § 7.5) sur un FAUX HÔTE : des fichiers temporaires, jamais ssh.

Ce que ces bancs tiennent, dans l'ordre où l'hôte les ferait payer :
  · DORMANT : sans registre dans le dépôt, RIEN ne bouge (octets, dates, mode, voisins) ; avec des traces
    d'une synchronisation passée mais sans registre, c'est un recul (3), pas un dormant ;
  · un registre n'est appliqué que SIGNÉ par une autorité du même arbre, par le VRAI `ssh-keygen -Y verify`
    (espace `coffre-registre`) ; non signé, signé par un inconnu, signé dans un autre espace, modifié après
    signature, signé par le secours hors `reprise` : 3, rien n'est écrit ; vérificateur absent, lent ou
    menteur : 10, jamais « passe » ;
  · la MIGRATION se joue à blanc d'abord (différence montrée, rien écrit), l'application exige `--migrer`
    pour créer le bloc (le cron ne le fait pas), et reprend OCTET POUR OCTET les lignes déjà posées ;
  · la GARDE « jamais se couper » (4) : l'appareil protégé actif dans le registre, chaque ligne hors bloc
    retrouvée dans le même ordre, bloc mal formé refusé (5), clés illisibles refusées avant d'écrire ;
  · l'ÉCRITURE : verrou, fichier voisin éprouvé par `ssh-keygen -l`, état réel relu (une écriture
    concurrente fait REFUSER), `.precedent`, rename atomique, aucun reste ; les deux chemins de root doivent
    se résoudre au même fichier ;
  · ce qui est dérivé est ce que le service et le portier acceptent (relu par leur propre code).
"""
from __future__ import annotations

import fcntl
import importlib.machinery
import importlib.util
import json
import os
import re
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from banc_service import RACINE
from banc_synchroniseur import (PORTIER_HOTE, SYNC, Hote, Jeu, age, etat_signe, fiche, json_canon, ligne, registre,
                                sha256, sha_blob)

DEBUT = "# >>> coffre-synchroniseur : bloc derive du registre signe - NE PAS EDITER"
FIN = "# <<< coffre-synchroniseur"


@pytest.fixture(scope="module")
def jeu(tmp_path_factory):
    return Jeu(tmp_path_factory.mktemp("cles-synchroniseur"))


@pytest.fixture
def hote(tmp_path, jeu):
    return Hote(tmp_path, jeu)


@pytest.fixture
def pret(hote):
    """L'hôte d'aujourd'hui (deux clés d'admin, deux lignes coffre hors bloc) et un registre v1 signé dans le dépôt."""
    hote.poser_cles(hote.cles_avant_migration())
    hote.poser_appareils(b'{"appareils":{"mac-mini":{"actif":true},"portable":{"actif":true}}}')
    hote.registre = hote.etat_standard()
    return hote


@pytest.fixture
def migre(pret):
    r = pret.lancer("--migrer")
    assert r.returncode == 0, r.stdout + r.stderr
    return pret


def lignes(octets: bytes):
    return octets.decode().split("\n")[:-1]


def appareils_attendus(octets_registre: bytes, appareils: dict) -> bytes:
    """Le format 2 (API § 7.1), recalculé ICI, indépendamment du script."""
    return (json.dumps({"format": 2, "genere_par": "synchroniseur", "registre": sha256(octets_registre),
                        "appareils": {n: {"actif": f["actif"], "capacites": f["capacites"]} for n, f in appareils.items()}},
                       sort_keys=True, separators=(",", ":")) + "\n").encode()


def dormant(r) -> bool:
    return r.returncode == 0 and "dormant" in r.stdout


# ══ Dormant ═══════════════════════════════════════════════════════════════════════════════════
@pytest.mark.parametrize("args", [[], ["--a-blanc"], ["--verifier"]])
def test_dormant_depot_sans_commit_et_hote_intact(tmp_path, jeu, args):
    h = Hote(tmp_path, jeu)
    h.poser_cles(h.cles_avant_migration())
    h.poser_appareils(b'{"appareils":{"mac-mini":{"actif":true}}}', mode=0o640)
    avant = h.photo()
    r = h.lancer(*args)
    assert dormant(r), r.stdout + r.stderr
    assert h.photo() == avant, "dormant : octets, dates, modes et voisins identiques"


@pytest.mark.parametrize("args", [[], ["--a-blanc"], ["--verifier"]])
def test_dormant_depot_sans_registre_avec_les_cinq_fichiers_v1(hote, args):
    hote.poser_cles(hote.cles_avant_migration())
    hote.publier({"cles/perso.age": b"a", "cles/secret.age": b"b", "perso/.age-recipients": b"c",
                  "infra/.age-recipients": b"d", "serveur/.age-recipients": b"e"})
    avant = hote.photo()
    r = hote.lancer(*args)
    assert dormant(r), r.stdout + r.stderr
    assert hote.photo() == avant


def test_dormant_ne_cree_ni_bloc_vide_ni_precedent(hote):
    hote.poser_cles(hote.cles_avant_migration())
    avant = hote.lire_cles()
    assert dormant(hote.lancer())
    assert hote.lire_cles() == avant and DEBUT.encode() not in hote.lire_cles()
    assert hote.fichiers_voisins() == ["authorized_keys"]
    assert hote.lire_appareils() is None


def test_dormant_ne_demande_ni_ssh_keygen_ni_authorized_keys(hote):
    """Sans registre, il n'y a rien à vérifier : un vérificateur absent ou un fichier de clés absent n'y change rien."""
    r = hote.lancer(env_plus={"COFFRE_SYNC_SSH_KEYGEN": "/nulle/part/ssh-keygen"})
    assert dormant(r), r.stdout + r.stderr


def test_registre_disparu_apres_synchronisation_est_un_recul_pas_un_dormant(migre):
    migre.publier({"cles/perso.age": b"a"})
    avant = migre.photo()
    r = migre.lancer()
    assert r.returncode == 3 and "recul ou dépôt abîmé" in r.stderr, r.stdout + r.stderr
    assert migre.photo() == avant


def test_appareils_de_format_2_sans_registre_est_un_recul(hote):
    hote.poser_cles(hote.cles_avant_migration())
    hote.poser_appareils(b'{"format":2,"genere_par":"synchroniseur","registre":"' + b"0" * 64 + b'","appareils":{}}')
    avant = hote.photo()
    r = hote.lancer("--verifier")
    assert r.returncode == 3, r.stdout + r.stderr
    assert hote.photo() == avant


# ══ Vérification du registre ══════════════════════════════════════════════════════════════════
def test_registre_signe_a_blanc_montre_la_difference_sans_rien_ecrire(pret):
    avant = pret.photo()
    r = pret.lancer("--a-blanc")
    assert r.returncode == 6, r.stdout + r.stderr
    assert "à blanc" in r.stdout and "rien n'est écrit" in r.stdout
    assert "+" + DEBUT in r.stdout and "+" + FIN in r.stdout
    assert "lignes reprises à l'identique dans le bloc : 2" in r.stdout
    assert "l'application exigera --migrer" in r.stdout
    assert pret.photo() == avant, "à blanc : RIEN n'est écrit"


def test_verifier_dit_migration_en_attente_puis_a_jour(pret):
    avant = pret.photo()
    r = pret.lancer("--verifier")
    assert r.returncode == 8 and r.stdout.startswith("migration en attente"), r.stdout + r.stderr
    assert pret.photo() == avant
    assert pret.lancer("--migrer").returncode == 0
    r = pret.lancer("--verifier")
    assert r.returncode == 0 and r.stdout.startswith("à jour · registre v1 (signé par mac-se) · 2 appareil(s) actif(s)"), r.stdout


def test_sans_migrer_le_bloc_n_est_pas_cree(pret):
    avant = pret.photo()
    r = pret.lancer()
    assert r.returncode == 8 and "--migrer" in r.stderr, r.stdout + r.stderr
    assert pret.photo() == avant, "le cron (sans --migrer) ne réécrit JAMAIS le fichier de root pour la première fois"


def test_registre_signe_par_un_inconnu_est_refuse(pret):
    pret.etat_standard(signataire="intrus")
    avant = pret.photo()
    r = pret.lancer("--migrer")
    assert r.returncode == 3 and "signé par aucune des 2 autorité(s)" in r.stderr, r.stdout + r.stderr
    assert pret.photo() == avant


def test_registre_signe_dans_un_autre_espace_est_refuse(pret):
    for espace in ("coffre-transition", "coffre-demande", "coffre-secours"):
        pret.etat_standard(espace=espace)
        avant = pret.photo()
        r = pret.lancer("--migrer")
        assert r.returncode == 3, espace + r.stdout + r.stderr
        assert pret.photo() == avant


def test_registre_modifie_apres_signature_est_refuse(pret):
    """Le registre modifié est, lui, de forme valide : seule la signature le dénonce."""
    signe = etat_signe(pret.jeu, pret.registre)
    modifie = pret.registre.replace(b'"version":1', b'"version":2').replace(b'"precedent":null', b'"precedent":"' + b"a" * 64 + b'"')
    assert modifie != pret.registre
    pret.publier({**signe, "cles/registre.json": modifie})
    avant = pret.photo()
    r = pret.lancer("--migrer")
    assert r.returncode == 3, r.stdout + r.stderr
    assert pret.photo() == avant


def test_registre_sans_signature_ou_sans_autorites_est_refuse(pret):
    complet = etat_signe(pret.jeu, pret.registre)
    for manque in ("cles/registre.json.sig", "cles/autorites.json"):
        pret.publier({k: v for k, v in complet.items() if k != manque})
        avant = pret.photo()
        r = pret.lancer("--migrer")
        assert r.returncode == 3 and manque in r.stderr, r.stdout + r.stderr
        assert pret.photo() == avant


def test_signature_vide_ou_garbage_est_refusee(pret):
    complet = etat_signe(pret.jeu, pret.registre)
    for sig in (b"", b"pas une signature", b"-----BEGIN SSH SIGNATURE-----\nAAAA\n-----END SSH SIGNATURE-----\n"):
        pret.publier({**complet, "cles/registre.json.sig": sig})
        avant = pret.photo()
        r = pret.lancer("--migrer")
        assert r.returncode == 3, r.stdout + r.stderr
        assert pret.photo() == avant


def test_signature_par_une_autorite_ecdsa_est_acceptee(migre):
    """Le Secure Enclave signe en P-256 : la même vérification sert les deux algorithmes."""
    octets = registre(2, {"mac-mini": fiche(migre.jeu.pub("mac-mini"), 1, ["ecrire:perso", "lire:perso"]),
                          "portable": fiche(migre.jeu.pub("portable"), 2, ["lire:infra"])}, precedent=sha256(migre.registre))
    migre.publier(etat_signe(migre.jeu, octets, signataire="mac-p256", noms_autorites=("mac-p256", "secours")))
    r = migre.lancer()
    assert r.returncode == 0 and "signé par mac-p256" in r.stdout, r.stdout + r.stderr


def test_secours_ne_signe_le_registre_que_sous_reprise(pret):
    octets = pret.registre
    transition = {"format": 1, "n": 1, "type": "reprise", "precedent": None, "avant": {}, "apres": {"registre": sha_blob(octets)},
                  "rechiffrement": {}}
    cas = {
        "sans aucune transition": {},
        "dernière transition = ajout": {1: {**transition, "type": "ajout"}},
        "reprise mais registre différent": {1: {**transition, "apres": {"registre": "0" * 40}}},
        "reprise sans apres": {1: {k: v for k, v in transition.items() if k != "apres"}},
        "apres n'est pas un objet": {1: {**transition, "apres": "x"}},
    }
    for nom, transitions in cas.items():
        pret.publier(etat_signe(pret.jeu, octets, signataire="secours", transitions=transitions))
        avant = pret.photo()
        r = pret.lancer("--migrer")
        assert r.returncode == 3 and "portée limitée" in r.stderr, nom + r.stdout + r.stderr
        assert pret.photo() == avant, nom


CLE_PERSO = age(99)  # la clé de coffre perso (publique) : le seul destinataire qui n'est l'age d'aucun appareil (I9)


def _listes(octets_registre: bytes, cle_perso: str = CLE_PERSO, en_plus: dict = None) -> dict:
    """Les listes de destinataires que le registre promet (FORMAT § 11.6, I9) : les `age` des appareils actifs `lire:<m>`,
    puis la clé de coffre perso. `en_plus` : {chemin de liste: [destinataires ajoutés]}, pour fabriquer un gain."""
    appareils = json.loads(octets_registre)["appareils"]
    sortie = {}
    for m in ("perso", "infra", "serveur"):
        chemin = "%s/.age-recipients" % m
        ages = sorted({f["age"] for f in appareils.values() if f["actif"] and "lire:%s" % m in f["capacites"]} - {cle_perso})
        sortie[chemin] = ("\n".join(ages + [cle_perso] + list((en_plus or {}).get(chemin, []))) + "\n").encode()
    return sortie


def _etat(octets_registre: bytes, en_plus: dict = None) -> tuple:
    """L'état `avant` ou `apres` d'une transition (FORMAT § 11.4) pour ce registre, et les octets des listes à publier pour
    que l'hôte puisse les lire par empreinte."""
    blobs = {"cles/perso.age": "1" * 40, "cles/secret.age": "2" * 40}
    objets = {}
    for chemin, octets in _listes(octets_registre, en_plus=en_plus).items():
        blobs[chemin] = sha_blob(octets)
        objets["cles/_listes/" + sha_blob(octets)] = octets
    return {"blobs": blobs, "autorites": None, "registre": sha_blob(octets_registre)}, objets


def _transition(n: int, type_: str, avant: bytes, apres: bytes, precedente: dict = None, en_plus: dict = None) -> tuple:
    """La transition `n` de `avant` à `apres` (registres en octets) : (transition, objets à publier). `precedente` : la
    transition n-1, dont l'empreinte SHA-256 des octets est le `precedent` de celle-ci."""
    etat_avant, objets_avant = _etat(avant)
    etat_apres, objets_apres = _etat(apres, en_plus)
    t = {"format": 2, "n": n, "type": type_, "precedent": sha256(json_canon(precedente)) if precedente else None,
         "avant": etat_avant, "apres": etat_apres, "rechiffrement": {}}
    return t, {**objets_avant, **objets_apres}


def _reprise(hote, appareils, version=2, en_plus=None, sans_listes=False, **change):
    """Une reprise v`version` signée par le secours, APRÈS que l'hôte a appliqué le registre en place (`migre`) :
    `avant.registre` désigne ce registre-là, `precedent` en porte l'empreinte SHA-256. `en_plus` : des destinataires
    AJOUTÉS aux listes d'après (un gain que le registre ne montre pas, R3b) ; `sans_listes` : l'état d'après n'en parle pas."""
    avant = hote.registre
    octets = registre(version, appareils, precedent=sha256(avant))
    transition, objets = _transition(version, "reprise", avant, octets, en_plus=en_plus)
    if sans_listes:
        transition["apres"] = {c: v for c, v in transition["apres"].items() if c != "blobs"}
    transition.update(change)
    hote.publier(etat_signe(hote.jeu, octets, signataire="secours", transitions={version: transition}), autres=objets)
    return octets


def _fiches(hote, **retouche):
    base = {"mac-mini": fiche(hote.jeu.pub("mac-mini"), 1, ["ecrire:infra", "ecrire:perso", "journal", "lire:infra", "lire:perso"]),
            "portable": fiche(hote.jeu.pub("portable"), 2, ["ecrire:infra", "lire:infra"])}
    base.update(retouche)
    return base


def test_secours_sous_reprise_est_applique(migre):
    """La perte d'un appareil se reprend : le registre du secours RETIRE (positif de R3)."""
    _reprise(migre, _fiches(migre, portable=fiche(migre.jeu.pub("portable"), 2, ["ecrire:infra", "lire:infra"], actif=False)))
    r = migre.lancer()
    assert r.returncode == 0 and "signé par secours" in r.stdout, r.stdout + r.stderr
    assert json.loads(migre.lire_appareils())["appareils"]["portable"]["actif"] is False


def test_reprise_qui_ne_change_aucun_droit_est_appliquee_et_le_cron_repasse(migre):
    _reprise(migre, _fiches(migre))
    assert migre.lancer().returncode == 0
    r = migre.lancer()  # le registre est déjà appliqué : rien à prouver de plus (idempotence du cron)
    assert r.returncode == 0, r.stdout + r.stderr


def test_reprise_du_secours_ne_gagne_rien_cote_hote(migre):
    """R3 — FORMAT § 11.2 : le secours ne peut ni ajouter un appareil ni une capacité ni changer une clé. Chaque gain est
    refusé (3), RIEN n'est écrit, alors que la signature du secours est valide et que la dernière transition est une
    reprise (c'était le seul contrôle de l'hôte)."""
    portable = migre.jeu.pub("portable")
    gains = {
        "un appareil actif de plus": _fiches(migre, intrus=fiche(migre.jeu.pub("admin1"), 3, ["lire:infra"])),
        "une capacité de plus": _fiches(migre, portable=fiche(portable, 2, ["ecrire:infra", "lire:infra", "lire:perso"])),
        "une autre clé ssh": _fiches(migre, portable=fiche(migre.jeu.pub("admin2"), 2, ["ecrire:infra", "lire:infra"])),
        "une autre clé age": _fiches(migre, portable=fiche(portable, 9, ["ecrire:infra", "lire:infra"])),
    }
    for nom, appareils in gains.items():
        _reprise(migre, appareils)
        avant = migre.photo()
        r = migre.lancer()
        assert r.returncode == 3 and "FORMAT § 11.2" in r.stderr, nom + r.stdout + r.stderr
        assert migre.photo() == avant, nom


def test_reprise_sans_registre_precedent_verifie_est_refusee(pret):
    """Hôte jamais synchronisé (`appareils.json` ancien) : aucun précédent VÉRIFIÉ à comparer, donc aucune reprise ;
    et un `avant` qui n'est pas ce que l'hôte a appliqué (même registre valide) n'est pas cru non plus."""
    octets = pret.registre
    transition = {"format": 1, "n": 1, "type": "reprise", "precedent": None, "avant": {}, "apres": {"registre": sha_blob(octets)},
                  "rechiffrement": {}}
    pret.publier(etat_signe(pret.jeu, octets, signataire="secours", transitions={1: transition}))
    avant = pret.photo()
    r = pret.lancer("--migrer")
    assert r.returncode == 3 and "aucun registre précédent appliqué" in r.stderr, r.stdout + r.stderr
    assert pret.photo() == avant


def test_reprise_dont_l_avant_n_est_pas_ce_que_l_hote_a_applique(migre):
    """Un `avant` que RIEN ne relie à l'appliqué (aucune transition 1 pour y remonter) n'est pas cru : refus 3."""
    autre = registre(1, _fiches(migre, portable=fiche(migre.jeu.pub("portable"), 2, ["lire:infra"])))
    octets = registre(2, _fiches(migre), precedent=sha256(autre))
    transition, objets = _transition(2, "reprise", autre, octets)
    # `autre` doit exister dans le dépôt pour que le refus soit celui de la CHAÎNE, pas d'une lecture manquante
    migre.publier(etat_signe(migre.jeu, octets, signataire="secours", transitions={2: transition}),
                  autres={**objets, "cles/autre-registre.json": autre})
    avant = migre.photo()
    r = migre.lancer()
    assert r.returncode == 3 and "la chaîne de transitions est rompue" in r.stderr, r.stdout + r.stderr
    assert migre.photo() == avant


def test_reprise_gagnant_un_destinataire_que_le_registre_ne_montre_pas_est_refusee(migre):
    """R3b — FORMAT § 11.2 : « ni ajouter un appareil NI ajouter un destinataire ». Le registre de la reprise ne gagne rien
    (mêmes appareils, mêmes clés, mêmes capacités) mais une liste d'`apres` porte un destinataire de plus que celle d'`avant`
    (la clé de coffre perso de quelqu'un d'autre) : refus 3 pour chaque liste, RIEN n'est écrit. Le témoin (mêmes listes)
    est accepté par `test_reprise_qui_ne_change_aucun_droit_est_appliquee_et_le_cron_repasse`."""
    intrus = age(77)
    for chemin in ("perso/.age-recipients", "infra/.age-recipients", "serveur/.age-recipients"):
        _reprise(migre, _fiches(migre), en_plus={chemin: [intrus]})
        avant = migre.photo()
        r = migre.lancer()
        assert r.returncode == 3 and "y gagne un destinataire" in r.stderr and chemin in r.stderr, (chemin, r.stdout + r.stderr)
        assert migre.photo() == avant, chemin


def test_reprise_dont_la_transition_ne_designe_pas_ses_listes_est_refusee(migre):
    """La borne des listes ne se contourne pas en n'en parlant pas : une transition sans `blobs` n'est pas crue."""
    _reprise(migre, _fiches(migre), sans_listes=True)
    avant = migre.photo()
    r = migre.lancer()
    assert r.returncode == 3 and "ne désigne pas" in r.stderr, r.stdout + r.stderr
    assert migre.photo() == avant


def _version_manquee(hote, **retouche_v2):
    """L'hôte a appliqué la v1 (`migre`). Le dépôt reçoit la v2 — signée `*`, que l'hôte ne VOIT JAMAIS, le cron n'est pas
    passé — puis la reprise v3 du secours qui la prolonge. Rend (v1, v2, v3, t2, t3, objets 2, objets 3) ; `retouche_v2` : changements de la
    v2 (`portable=fiche(...)` pour la révoquer, `iphone=fiche(...)` pour y ajouter un appareil)."""
    v1 = hote.registre
    f2 = _fiches(hote, **retouche_v2)
    v2 = registre(2, f2, precedent=sha256(v1))
    t2, objets2 = _transition(2, "revocation", v1, v2)
    hote.publier(etat_signe(hote.jeu, v2, transitions={2: t2}), autres=objets2)  # publié, jamais appliqué
    v3 = registre(3, f2, precedent=sha256(v2))
    t3, objets3 = _transition(3, "reprise", v2, v3, precedente=t2)
    return v1, v2, v3, t2, t3, objets2, objets3


def test_reprise_apres_une_version_manquee_rejoue_les_etats_intermediaires(migre):
    """N1 — le cron a appliqué la v1, manque la v2 (qui révoque `portable`) et trouve la reprise v3 du secours. Refusée
    à chaque passage (son `avant` n'est pas ce que l'hôte a appliqué), la v1 restait ouverte, appareil révoqué compris.
    Rattachée par le rejeu des transitions manquées, elle s'applique : la clé de `portable` sort, la mémoire passe à 3."""
    revoque = fiche(migre.jeu.pub("portable"), 2, ["ecrire:infra", "lire:infra"], actif=False)
    v1, v2, v3, t2, t3, o2, o3 = _version_manquee(migre, portable=revoque)
    cle = migre.jeu.pub("portable").split()[1].encode()
    assert cle in migre.lire_cles() and _memoire(migre)["version"] == 1
    migre.publier(etat_signe(migre.jeu, v3, signataire="secours", transitions={2: t2, 3: t3}), autres={**o2, **o3})
    r = migre.lancer("--silencieux")
    assert r.returncode == 0 and "écrit" in r.stdout, r.stdout + r.stderr
    assert cle not in migre.lire_cles(), "l'appareil révoqué dans la v2 n'a plus d'accès"
    assert json.loads(migre.lire_appareils())["appareils"]["portable"]["actif"] is False
    assert _memoire(migre) == {"format": 1, "registre": sha256(v3), "version": 3}
    assert migre.lancer("--silencieux").returncode == 0, "le cron repasse : déjà appliqué"


def test_reprise_apres_une_version_manquee_ne_gagne_rien_sur_ce_que_l_hote_a_applique(migre):
    """N1, contrôle négatif : la v2 manquée AJOUTE un appareil (signée `*`, légitime) et la reprise v3 le garde. L'hôte n'a
    jamais vu la v2 et ne peut pas la juger : l'état final est borné contre ce qu'IL a appliqué, `iphone` y est un gain —
    refus 3, rien n'est écrit. (Un `*` qui republie remet l'hôte à jour : le secours ne peut rien ajouter, même par la chaîne.)"""
    iphone = fiche(migre.jeu.pub("iphone"), 5, ["lire:infra"])
    v1, v2, v3, t2, t3, o2, o3 = _version_manquee(migre, iphone=iphone)
    migre.publier(etat_signe(migre.jeu, v3, signataire="secours", transitions={2: t2, 3: t3}), autres={**o2, **o3})
    avant = migre.photo()
    r = migre.lancer("--silencieux")
    assert r.returncode == 3 and "« iphone » y gagne un accès" in r.stderr, r.stdout + r.stderr
    assert migre.photo() == avant and _memoire(migre)["version"] == 1


def test_reprise_apres_une_version_manquee_exige_une_chaine_continue(migre):
    """N1, contrôle négatif : le rejeu ne croit pas une chaîne qui se rompt. Transition 2 absente, `precedent` de la 3 qui
    ne porte pas l'empreinte de la 2, état APRÈS de la 2 qui n'est pas l'AVANT de la 3, registre qui ne suit pas le sien :
    chacun est un refus 3 sans écriture."""
    revoque = fiche(migre.jeu.pub("portable"), 2, ["ecrire:infra", "lire:infra"], actif=False)
    v1, v2, v3, t2, t3, o2, o3 = _version_manquee(migre, portable=revoque)
    autre_v2 = registre(2, _fiches(migre, portable=fiche(migre.jeu.pub("portable"), 2, ["lire:infra"], actif=False)),
                        precedent=sha256(v1))
    t2_autre, o2_autre = _transition(2, "revocation", v1, autre_v2)
    t3_hors_precedent = {**t3, "precedent": "0" * 64}
    t3_apres_autre, o3_apres_autre = _transition(3, "reprise", v2, v3, precedente=t2_autre)  # precedent juste, état d'avant ≠
    v3_hors_precedent = registre(3, json.loads(v3)["appareils"], precedent="0" * 64)
    t3_registre, o3_registre = _transition(3, "reprise", v2, v3_hors_precedent, precedente=t2)
    cas = {
        "la transition 2 manque": (v3, {3: t3}, "la chaîne de transitions est rompue", {**o2, **o3}),
        "precedent de la 3 faux": (v3, {2: t2, 3: t3_hors_precedent}, "ne se raccorde pas", {**o2, **o3}),
        "la 2 ne finit pas où la 3 commence": (v3, {2: t2_autre, 3: t3_apres_autre}, "ne se raccorde pas",
                                               {**o2, **o2_autre, **o3, **o3_apres_autre}),
        "le registre ne suit pas le sien": (v3_hors_precedent, {2: t2, 3: t3_registre}, "ne suit pas le précédent annoncé", {**o2, **o3_registre}),
    }
    for nom, (octets, transitions, message, objets) in cas.items():
        migre.publier(etat_signe(migre.jeu, octets, signataire="secours", transitions=transitions), autres=objets)
        avant = migre.photo()
        r = migre.lancer("--silencieux")
        assert r.returncode == 3 and message in r.stderr, (nom, r.stdout + r.stderr)
        assert migre.photo() == avant and _memoire(migre)["version"] == 1, nom


def test_reprise_trop_de_versions_apres_l_applique_est_refusee(migre):
    """Le rejeu est borné (MAX_REJEU) : une chaîne plus longue est refusée au lieu de lire sans fin ; un `*` qui republie
    remet l'hôte à jour. Chaîne de MAX_REJEU + 2 transitions, la première partant de l'appliqué."""
    mod = charger_module()
    appareils = _fiches(migre)
    registres, transitions, objets = [migre.registre], {}, {}
    for n in range(2, mod.MAX_REJEU + 4):
        suivant = registre(n, appareils, precedent=sha256(registres[-1]))
        t, o = _transition(n, "reprise", registres[-1], suivant, precedente=transitions.get(n - 1))
        registres.append(suivant)
        transitions[n] = t
        objets.update(o)
        objets["cles/_registres/%d.json" % n] = suivant  # le dépôt doit rendre chaque état intermédiaire par son empreinte
    migre.publier(etat_signe(migre.jeu, registres[-1], signataire="secours", transitions=transitions), autres=objets)
    avant = migre.photo()
    r = migre.lancer("--silencieux")
    assert r.returncode == 3 and "plus de %d transitions" % mod.MAX_REJEU in r.stderr, r.stdout + r.stderr
    assert migre.photo() == avant


def test_secours_c_est_la_derniere_transition_qui_compte(migre):
    """Une reprise ancienne ne couvre pas un registre plus récent : seule la DERNIÈRE transition est lue."""
    octets = _reprise(migre, _fiches(migre))
    reprise = json.loads(migre.travail.joinpath("cles/transitions/2.json").read_bytes())
    ajout = {**reprise, "n": 3, "type": "ajout"}
    migre.publier(etat_signe(migre.jeu, octets, signataire="secours", transitions={2: reprise, 3: ajout}))
    assert migre.lancer().returncode == 3
    # numéros comparés comme des ENTIERS (10 > 9), pas comme des chaînes
    t = {n: {**reprise, "n": n, "type": "ajout"} for n in range(2, 10)}
    t[10] = reprise
    migre.publier(etat_signe(migre.jeu, octets, signataire="secours", transitions=t))
    assert migre.lancer().returncode == 0


FORMES_REFUSEES = {
    "clé en trop": lambda r: {**r, "extra": 1},
    "clé manquante": lambda r: {k: v for k, v in r.items() if k != "precedent"},
    "format 2": lambda r: {**r, "format": 2},
    "format booléen": lambda r: {**r, "format": True},
    "version 0": lambda r: {**r, "version": 0},
    "version booléenne": lambda r: {**r, "version": True},
    "version 1 avec precedent": lambda r: {**r, "precedent": "a" * 64},
    "version 2 sans precedent": lambda r: {**r, "version": 2, "precedent": None},
    "precedent en majuscules": lambda r: {**r, "version": 2, "precedent": "A" * 64},
    "appareils liste": lambda r: {**r, "appareils": []},
    "nom réservé": lambda r: {**r, "appareils": {**r["appareils"], "synchroniseur": r["appareils"]["portable"]}},
    "nom majuscule": lambda r: {**r, "appareils": {**r["appareils"], "Iphone": r["appareils"]["portable"]}},
    "nom avec saut de ligne": lambda r: {**r, "appareils": {**r["appareils"], "iphone\n": r["appareils"]["portable"]}},
    "nom d'un seul caractère": lambda r: {**r, "appareils": {**r["appareils"], "x": r["appareils"]["portable"]}},
    "fiche avec clé en trop": lambda r: {**r, "appareils": {"mac-mini": {**r["appareils"]["mac-mini"], "commentaire": "x"}}},
    "fiche sans age": lambda r: {**r, "appareils": {"mac-mini": {k: v for k, v in r["appareils"]["mac-mini"].items() if k != "age"}}},
    "capacité inconnue": lambda r: {**r, "appareils": {"mac-mini": {**r["appareils"]["mac-mini"], "capacites": ["lire:tout"]}}},
    "capacités non triées": lambda r: {**r, "appareils": {"mac-mini": {**r["appareils"]["mac-mini"], "capacites": ["lire:perso", "journal"]}}},
    "capacités en double": lambda r: {**r, "appareils": {"mac-mini": {**r["appareils"]["mac-mini"], "capacites": ["journal", "journal"]}}},
    "capacités chaîne": lambda r: {**r, "appareils": {"mac-mini": {**r["appareils"]["mac-mini"], "capacites": "journal"}}},
    "actif chaîne": lambda r: {**r, "appareils": {"mac-mini": {**r["appareils"]["mac-mini"], "actif": "true"}}},
    "actif entier": lambda r: {**r, "appareils": {"mac-mini": {**r["appareils"]["mac-mini"], "actif": 1}}},
    "ssh d'un type inconnu": lambda r: {**r, "appareils": {"mac-mini": {**r["appareils"]["mac-mini"], "ssh": "ssh-rsa AAAA"}}},
    "ssh avec commentaire": lambda r: {**r, "appareils": {"mac-mini": {**r["appareils"]["mac-mini"], "ssh": r["appareils"]["mac-mini"]["ssh"] + " libre"}}},
    "ssh avec saut de ligne": lambda r: {**r, "appareils": {"mac-mini": {**r["appareils"]["mac-mini"], "ssh": r["appareils"]["mac-mini"]["ssh"] + "\n"}}},
    "ssh avec options injectées": lambda r: {**r, "appareils": {"mac-mini": {**r["appareils"]["mac-mini"], "ssh": 'ssh-ed25519 AAAA" command="id'}}},
    "age hors forme": lambda r: {**r, "appareils": {"mac-mini": {**r["appareils"]["mac-mini"], "age": "age1abc"}}},
    "age avec saut de ligne": lambda r: {**r, "appareils": {"mac-mini": {**r["appareils"]["mac-mini"], "age": r["appareils"]["mac-mini"]["age"] + "\n"}}},
    "33 appareils": lambda r: {**r, "appareils": {"appareil-%02d" % i: fiche(r["appareils"]["mac-mini"]["ssh"], i) for i in range(33)}},
}


@pytest.mark.parametrize("nom", sorted(FORMES_REFUSEES))
def test_registre_mal_forme_est_refuse_meme_signe(pret, nom):
    base = json.loads(pret.registre)
    octets = json_canon(FORMES_REFUSEES[nom](base))
    pret.publier(etat_signe(pret.jeu, octets))
    avant = pret.photo()
    r = pret.lancer("--migrer")
    assert r.returncode == 3, nom + "\n" + r.stdout + r.stderr
    assert pret.photo() == avant


def test_registre_avec_cle_en_double_est_refuse_meme_signe(pret):
    octets = pret.registre.replace(b'"format":1', b'"format":1,"format":1')
    pret.publier(etat_signe(pret.jeu, octets))
    avant = pret.photo()
    assert pret.lancer("--migrer").returncode == 3
    assert pret.photo() == avant


@pytest.mark.parametrize("octets", [b"", b"[]", b"null", b"{", b'{"a":NaN}', "\xef\xbb\xbf{}".encode(), b"\xff\xfe"])
def test_registre_illisible_est_refuse(pret, octets):
    pret.publier(etat_signe(pret.jeu, octets))
    avant = pret.photo()
    assert pret.lancer("--migrer").returncode == 3
    assert pret.photo() == avant


def test_registre_trop_gros_est_refuse_avant_lecture(pret):
    pret.publier(etat_signe(pret.jeu, b" " * (64 * 1024 + 1)))
    avant = pret.photo()
    r = pret.lancer("--migrer")
    assert r.returncode == 3 and "plus de 65536 octets" in r.stderr, r.stdout + r.stderr
    assert pret.photo() == avant


@pytest.mark.parametrize("autorites_json", [
    {"format": 1, "autorites": []},
    {"format": 2, "autorites": []},
    {"format": 1},
    {"format": 1, "autorites": [{"nom": "a-b", "cle": "ssh-ed25519 AAAA", "portee": "*"}] * 2},
    {"format": 1, "autorites": [{"nom": "a-b", "cle": "ssh-ed25519 AAAA", "portee": "tout"}]},
    {"format": 1, "autorites": [{"nom": "a-b", "cle": "ssh-ed25519 AAAA", "portee": []}]},
    {"format": 1, "autorites": [{"nom": "a-b", "cle": "ssh-ed25519 AAAA", "portee": ["reprise", "ajout"]}]},
    {"format": 1, "autorites": [{"nom": "a-b", "cle": "ssh-ed25519 AAAA", "portee": ["magie"]}]},
    {"format": 1, "autorites": [{"nom": "A", "cle": "ssh-ed25519 AAAA", "portee": "*"}]},
    {"format": 1, "autorites": [{"nom": "a-b", "cle": "ssh-ed25519 AAAA\n", "portee": "*"}]},
    {"format": 1, "autorites": [{"nom": "a-b", "cle": "ssh-ed25519 AAAA", "portee": "*", "x": 1}]},
])
def test_autorites_mal_formees_refusent_le_registre(pret, autorites_json):
    pret.publier({**etat_signe(pret.jeu, pret.registre), "cles/autorites.json": json_canon(autorites_json)})
    avant = pret.photo()
    r = pret.lancer("--migrer")
    assert r.returncode == 3 and "autorites.json" in r.stderr, r.stdout + r.stderr
    assert pret.photo() == avant


# ══ Le vérificateur ═══════════════════════════════════════════════════════════════════════════
def faux_verificateur(tmp: Path, corps: str) -> str:
    f = tmp / "faux-ssh-keygen"
    f.write_text("#!/bin/sh\n" + corps)
    f.chmod(0o755)
    return str(f)


@pytest.mark.parametrize("corps, env_plus", [
    ("exit 0\n", {}),                                  # rend 0 sans l'attestation d'OpenSSH
    ("exec sleep 30\n", {"COFFRE_SYNC_BORNE": "1"}),   # ne répond pas dans le délai
    ("exit 127\n", {}),                                # introuvable pour le shell
    ("kill -9 $$\n", {}),                              # tué par un signal
])
def test_verificateur_lent_mort_ou_menteur_refuse_avec_10(pret, corps, env_plus):
    avant = pret.photo()
    r = pret.lancer("--migrer", env_plus={"COFFRE_SYNC_SSH_KEYGEN": faux_verificateur(pret.tmp, corps), **env_plus})
    assert r.returncode == 10, r.stdout + r.stderr
    assert pret.photo() == avant


def test_verificateur_introuvable_refuse_avec_10(pret):
    avant = pret.photo()
    r = pret.lancer("--migrer", env_plus={"COFFRE_SYNC_SSH_KEYGEN": "/nulle/part/ssh-keygen"})
    assert r.returncode == 10 and "REFUS" in r.stderr, r.stdout + r.stderr
    assert pret.photo() == avant


def test_verificateur_qui_dit_non_est_une_signature_fausse_pas_un_succes(pret):
    avant = pret.photo()
    r = pret.lancer("--migrer", env_plus={"COFFRE_SYNC_SSH_KEYGEN": faux_verificateur(pret.tmp, "exit 1\n")})
    assert r.returncode == 3, r.stdout + r.stderr
    assert pret.photo() == avant


# ══ Migration octet pour octet ════════════════════════════════════════════════════════════════
def test_migration_reprend_les_lignes_existantes_a_l_identique(pret):
    avant = pret.lire_cles()
    anciennes = lignes(avant)
    r = pret.lancer("--migrer")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "lignes reprises à l'identique dans le bloc : 2" in r.stdout
    apres = lignes(pret.lire_cles())
    assert apres[:2] == anciennes[:2], "les deux clés d'admin : octets et ordre inchangés, hors bloc"
    assert apres[2] == DEBUT and apres[3] == "# registre sha256:" + sha256(pret.registre)
    assert apres[4:6] == anciennes[2:4], "mac-mini puis portable : les MÊMES octets, désormais dans le bloc"
    assert apres[6] == FIN and len(apres) == 7
    assert (pret.ssh / "authorized_keys.precedent").read_bytes() == avant, ".precedent = le fichier d'avant, octet pour octet"
    assert pret.lire_appareils() == appareils_attendus(pret.registre, json.loads(pret.registre)["appareils"])


def test_migration_les_acces_sont_les_memes_avant_et_apres(pret):
    """L'ensemble des lignes de clés actives est identique : la migration ne donne ni ne retire aucun accès."""
    avant = {l for l in lignes(pret.lire_cles())}
    assert pret.lancer("--migrer").returncode == 0
    apres = {l for l in lignes(pret.lire_cles()) if l and not l.startswith("#")}
    assert apres == avant


def test_a_blanc_apres_migration_est_vide(migre):
    r = migre.lancer("--a-blanc")
    assert r.returncode == 0 and "différence : aucune" in r.stdout, r.stdout + r.stderr


def test_application_repetee_ne_reecrit_rien(migre):
    avant = migre.photo()
    for _ in range(2):
        r = migre.lancer()
        assert r.returncode == 0 and r.stdout.startswith("à jour"), r.stdout + r.stderr
    assert migre.photo() == avant, "à jour : ni octets, ni dates, ni .precedent ne bougent"


def test_aucun_reste_apres_ecriture(migre):
    assert migre.fichiers_voisins() == ["appareils.json", "authorized_keys", "authorized_keys.precedent"]
    assert not any(".synchroniseur-" in n for n in migre.fichiers_voisins())


def test_lignes_hors_bloc_de_toutes_sortes_sont_preservees_a_l_octet(pret):
    admin1, admin2, mac_mini, portable = [l.encode() for l in pret.cles_avant_migration()]
    hors_bloc = [b"# commentaire de l'utilisateur\r", b"", b"   ", admin1, b"  # commentaire indente", b"ligne que personne ne comprend",
                 b"\t", admin2]
    # les deux lignes coffre sont au milieu, la dernière SANS saut de ligne final
    pret.cles.write_bytes(b"\n".join(hors_bloc[:4] + [mac_mini] + hors_bloc[4:] + [portable]))
    r = pret.lancer("--migrer")
    assert r.returncode == 0, r.stdout + r.stderr
    apres = pret.lire_cles().split(b"\n")
    debut, fin = apres.index(DEBUT.encode()), apres.index(FIN.encode())
    assert apres[:debut] + apres[fin + 1:-1] == hors_bloc, "ordre et octets des lignes hors bloc conservés (CR, espaces, tabulations)"
    assert apres[debut + 2:fin] == [mac_mini, portable]
    assert apres[-1] == b"" and apres[-2] != b"", "un saut de ligne final, un seul"


def test_ligne_coffre_hors_bloc_non_reconnue_reste_et_est_signalee(pret):
    etrangere = 'restrict,command="bash %s mac-mini" %s coffre-mac-mini-ancienne-cle' % (PORTIER_HOTE, pret.jeu.pub("mac-mini-bis"))
    pret.poser_cles(pret.cles_avant_migration() + [etrangere])
    r = pret.lancer("--a-blanc")
    assert "ligne(s) coffre HORS bloc non reconnue(s) pour : mac-mini" in r.stdout, r.stdout
    r = pret.lancer("--migrer")
    assert r.returncode == 7 and "elles restent" in r.stdout, r.stdout + r.stderr
    assert etrangere in lignes(pret.lire_cles()) and lignes(pret.lire_cles()).index(etrangere) < lignes(pret.lire_cles()).index(DEBUT)
    r = pret.lancer("--verifier")
    assert r.returncode == 7, r.stdout + r.stderr
    r = pret.lancer()
    assert r.returncode == 7, "le cron voit la même chose à chaque passage"


def test_revocation_retire_la_ligne_identique_restee_hors_bloc(pret):
    """Portable retiré du registre alors que sa ligne d'origine est encore hors bloc : sans ce retrait, la
    révocation ne couperait rien."""
    appareils = json.loads(pret.registre)["appareils"]
    appareils["portable"]["actif"] = False
    pret.etat_standard(appareils)
    r = pret.lancer("--migrer")
    assert r.returncode == 0 and "lignes retirées par révocation : portable" in r.stdout, r.stdout + r.stderr
    apres = pret.lire_cles()
    assert pret.jeu.pub("portable").split()[1].encode() not in apres, "la clé de portable n'est plus nulle part"
    assert ligne(pret.jeu.pub("mac-mini"), "mac-mini").encode() in apres
    assert json.loads(pret.lire_appareils())["appareils"]["portable"] == {"actif": False, "capacites": ["ecrire:infra", "lire:infra"]}


def test_revocation_apres_migration_retire_la_ligne_du_bloc(migre):
    appareils = json.loads(migre.registre)["appareils"]
    appareils["portable"]["actif"] = False
    octets = registre(2, appareils, precedent=sha256(migre.registre))
    migre.publier(etat_signe(migre.jeu, octets))
    r = migre.lancer()
    assert r.returncode == 0 and "écrit : appareils.json, authorized_keys" in r.stdout, r.stdout + r.stderr
    assert migre.jeu.pub("portable").split()[1].encode() not in migre.lire_cles()
    assert ligne(migre.jeu.pub("mac-mini"), "mac-mini") in lignes(migre.lire_cles())
    precedent = (migre.ssh / "authorized_keys.precedent").read_bytes()
    assert migre.jeu.pub("portable").split()[1].encode() in precedent, ".precedent = l'état d'avant cette écriture"


def test_ajout_d_un_appareil_ecrit_sa_ligne_dans_le_bloc_trie_par_nom(migre):
    appareils = json.loads(migre.registre)["appareils"]
    appareils["iphone"] = fiche(migre.jeu.pub("iphone"), 3, ["journal"])
    migre.publier(etat_signe(migre.jeu, registre(2, appareils, precedent=sha256(migre.registre))))
    assert migre.lancer().returncode == 0
    bloc = lignes(migre.lire_cles())
    entre = bloc[bloc.index(DEBUT) + 2:bloc.index(FIN)]
    assert [l.rsplit(" ", 1)[1] for l in entre] == ["coffre-iphone", "coffre-mac-mini", "coffre-portable"]
    assert entre[0] == ligne(migre.jeu.pub("iphone"), "iphone")


def test_bloc_modifie_a_la_main_est_regenere_sans_toucher_les_lignes_autour(migre):
    ancien = lignes(migre.lire_cles())
    intrus = ligne(migre.jeu.pub("intrus"), "intrus")
    d = ancien.index(DEBUT)
    modifie = ancien[:d] + ["# avant le bloc"] + ancien[d:d + 1] + [intrus] + ancien[d + 1:] + ["# après le bloc", "ssh-ed25519 %s apres" % migre.jeu.pub("admin1").split()[1]]
    migre.poser_cles(modifie)
    r = migre.lancer()
    assert r.returncode == 0, r.stdout + r.stderr
    apres = lignes(migre.lire_cles())
    assert intrus not in apres, "ce qui est écrit à la main DANS le bloc est effacé : le bloc est dérivé"
    assert apres[:d + 1] == ancien[:d] + ["# avant le bloc"], "les lignes AVANT le bloc : mêmes octets, même côté"
    assert apres[-2:] == modifie[-2:], "les lignes APRÈS le bloc aussi"
    assert apres.index("# avant le bloc") < apres.index(DEBUT) < apres.index(FIN) < apres.index("# après le bloc")
    assert apres[apres.index(DEBUT) + 2:apres.index(FIN)] == ancien[d + 2:d + 4], "le bloc est redevenu le dérivé"


@pytest.mark.parametrize("nom, fabrique", [
    ("début sans fin", lambda b: [DEBUT] + b),
    ("fin sans début", lambda b: b + [FIN]),
    ("deux débuts", lambda b: [DEBUT, FIN, DEBUT, FIN] + b),
    ("fin avant début", lambda b: [FIN, DEBUT] + b),
    ("deux fins", lambda b: [DEBUT, FIN, FIN] + b),
])
def test_bloc_mal_forme_est_refuse_et_rien_n_est_touche(pret, nom, fabrique):
    pret.poser_cles(fabrique(pret.cles_avant_migration()))
    avant = pret.photo()
    r = pret.lancer("--migrer")
    assert r.returncode == 5 and "mal formé" in r.stderr, nom + r.stdout + r.stderr
    assert pret.photo() == avant


def test_marqueur_modifie_n_est_pas_un_marqueur(pret):
    """Une ligne qui ressemble à un marqueur sans l'être est une ligne hors bloc comme une autre."""
    faux = DEBUT + " "
    pret.poser_cles(pret.cles_avant_migration() + [faux])
    assert pret.lancer("--migrer").returncode == 0
    assert faux in lignes(pret.lire_cles())


# ══ La garde « jamais se couper » ═════════════════════════════════════════════════════════════
def test_registre_sans_l_appareil_protege_est_refuse(pret):
    pret.etat_standard({"portable": fiche(pret.jeu.pub("portable"), 2, ["lire:infra"])})
    avant = pret.photo()
    r = pret.lancer("--migrer")
    assert r.returncode == 4 and "lire:perso ET ecrire:perso" in r.stderr, r.stdout + r.stderr
    assert pret.photo() == avant
    r = pret.lancer("--migrer", "--garde", "mac-mini")  # le nom explicite garde son message d'avant
    assert r.returncode == 4 and "« mac-mini » n'est pas ACTIF" in r.stderr, r.stdout + r.stderr


def test_un_mac_revoque_ne_bloque_pas_la_revocation_tant_qu_un_appareil_garde_le_perso(migre):
    """R7 : la garde n'est plus le NOM `mac-mini`. Mac volé = révoqué : tant qu'un AUTRE appareil actif porte lire:perso ET
    ecrire:perso, la révocation s'applique (la ligne du Mac sort du bloc) au lieu d'un code 4 à chaque passage du cron.
    Le dernier gardien, lui, reste intouchable (contrôle négatif)."""
    garde = migre.jeu.pub("portable")
    appareils = json.loads(migre.registre)["appareils"]
    appareils["portable"] = fiche(garde, 2, ["ecrire:infra", "ecrire:perso", "lire:infra", "lire:perso"])
    appareils["mac-mini"]["actif"] = False
    v2 = registre(2, appareils, precedent=sha256(migre.registre))
    migre.publier(etat_signe(migre.jeu, v2))
    r = migre.lancer("--silencieux")  # exactement la ligne du cron : aucun --garde
    assert r.returncode == 0 and "écrit" in r.stdout, r.stdout + r.stderr
    assert migre.jeu.pub("mac-mini").split()[1].encode() not in migre.lire_cles(), "la ligne du Mac volé est partie"
    assert garde.split()[1].encode() in migre.lire_cles()
    appareils["portable"] = dict(appareils["portable"], actif=False)
    migre.publier(etat_signe(migre.jeu, registre(3, appareils, precedent=sha256(v2))))
    avant = migre.photo()
    r = migre.lancer("--silencieux")
    assert r.returncode == 4 and "lire:perso ET ecrire:perso" in r.stderr, r.stdout + r.stderr
    assert migre.photo() == avant


def test_appareil_protege_inactif_est_refuse(pret):
    appareils = json.loads(pret.registre)["appareils"]
    appareils["mac-mini"]["actif"] = False
    pret.etat_standard(appareils)
    avant = pret.photo()
    for args in (["--migrer"], ["--a-blanc"], ["--verifier"]):
        r = pret.lancer(*args)
        assert r.returncode == 4, args and r.stdout + r.stderr
    assert pret.photo() == avant


def test_garde_se_nomme_et_change_l_appareil_protege(pret):
    """Après une reprise, le Mac remplaçant porte un autre nom : `--garde` le désigne (et il garde le perso, N7)."""
    appareils = json.loads(pret.registre)["appareils"]
    appareils["mac-mini"]["actif"] = False
    appareils["portable"] = fiche(pret.jeu.pub("portable"), 2, ["ecrire:infra", "ecrire:perso", "lire:infra", "lire:perso"])
    pret.etat_standard(appareils)
    r = pret.lancer("--migrer", "--garde", "mac-mini")             # le Mac d'avant n'est plus actif : il ne peut plus être le nom protégé
    assert r.returncode == 4 and "« mac-mini » n'est pas ACTIF" in r.stderr, r.stdout + r.stderr
    r = pret.lancer("--migrer", "--garde", "portable")
    assert r.returncode == 0, r.stdout + r.stderr


def test_garde_nommee_ne_remplace_pas_l_invariant_du_perso(pret):
    """N7 — `--garde NOM` REMPLAÇAIT l'invariant « un appareil actif garde le perso en lecture ET en écriture » : un nom
    protégé qui ne porte pas le perso suffisait à faire appliquer un registre où plus personne ne le tient. L'invariant est
    toujours vérifié, le nom s'y ajoute. Témoin : le même registre avec un appareil qui garde le perso passe."""
    appareils = json.loads(pret.registre)["appareils"]
    appareils["mac-mini"]["actif"] = False                         # plus personne ne porte lire:perso ET ecrire:perso
    pret.etat_standard(appareils)
    avant = pret.photo()
    r = pret.lancer("--migrer", "--garde", "portable")            # portable est actif (lire:infra) mais ne garde pas le perso
    assert r.returncode == 4 and "lire:perso ET ecrire:perso" in r.stderr, r.stdout + r.stderr
    assert pret.photo() == avant
    appareils["iphone"] = fiche(pret.jeu.pub("iphone"), 3, ["ecrire:perso", "lire:perso"])
    pret.etat_standard(appareils)
    r = pret.lancer("--migrer", "--garde", "portable")
    assert r.returncode == 0, r.stdout + r.stderr


def test_la_ligne_de_l_appareil_nomme_doit_aussi_figurer_au_bloc(pret):
    """N7, second chemin de code : la relecture du résultat exige la ligne de l'appareil NOMMÉ en plus de celle d'un gardien
    du perso (un bloc qui garde le perso mais perd le nom protégé est refusé)."""
    mod = charger_module()
    reg = mod.Reglages({"COFFRE_SYNC_RACINE": str(pret.racine)}, "portable")
    avant = pret.lire_cles()
    p = mod.deriver(reg, json.loads(pret.registre), pret.registre, avant, "mac-se")
    gardien = ligne(pret.jeu.pub("mac-mini"), "mac-mini").encode()
    nomme = ligne(pret.jeu.pub("portable"), "portable").encode()
    mod.verifier_resultat(reg, p, avant, gardien, nomme)           # le témoin passe : les deux lignes sont au bloc
    with pytest.raises(mod.Sortie) as e:
        mod.verifier_resultat(reg, p, avant, gardien, b"restrict,command=\"bash /x/portier absent\" ssh-ed25519 AAAA coffre-absent")
    assert e.value.code == 4 and "« portable »" in e.value.message


@pytest.mark.parametrize("garde", ["", "Mac", "mac mini", "-x", "a" * 33, "mac-mini\n"])
def test_garde_hors_forme_est_un_usage(pret, garde):
    r = pret.lancer("--garde", garde)
    assert r.returncode == 64, r.stdout + r.stderr


@pytest.mark.parametrize("args", [["--a-blanc", "--verifier"], ["--migrer", "--a-blanc"], ["--migrer", "--verifier"],
                                  ["--silencieux", "--a-blanc"], ["--silencieux", "--verifier"],
                                  ["--inconnu"], ["--garde"], ["argument"]])
def test_usage(hote, args):
    assert hote.lancer(*args).returncode == 64


# ══ L'anti-rejeu du registre (R6) ═════════════════════════════════════════════════════════════
def _memoire(hote):
    f = hote.racine / "synchroniseur.version"
    return json.loads(f.read_text()) if f.exists() else None


def test_la_version_appliquee_est_retenue_hors_du_depot(pret):
    assert _memoire(pret) is None
    assert pret.lancer("--migrer").returncode == 0
    assert _memoire(pret) == {"format": 1, "registre": sha256(pret.registre), "version": 1}


def test_un_ancien_registre_valide_remis_dans_main_est_un_recul(migre):
    """R6 : l'ancien `registre.json` et sa `.sig` sont VALIDES ; sans mémoire de la version appliquée ils rendaient son
    accès à un appareil révoqué. Refus 3 dans les trois modes, RIEN d'écrit ; la v3 qui suit la v2 s'applique (positif)."""
    appareils = json.loads(migre.registre)["appareils"]
    appareils["portable"]["actif"] = False
    v2 = registre(2, appareils, precedent=sha256(migre.registre))
    migre.publier(etat_signe(migre.jeu, v2))
    assert migre.lancer().returncode == 0
    cle = migre.jeu.pub("portable").split()[1].encode()
    assert cle not in migre.lire_cles()
    migre.publier(etat_signe(migre.jeu, migre.registre))  # le rejeu de la v1 : signature parfaitement valide
    avant = migre.photo()
    for args in ([], ["--silencieux"], ["--a-blanc"], ["--verifier"]):
        r = migre.lancer(*args)
        assert r.returncode == 3 and "recul" in r.stderr, (args, r.stdout + r.stderr)
    assert migre.photo() == avant and cle not in migre.lire_cles(), "l'appareil révoqué n'a pas retrouvé son accès"
    assert _memoire(migre)["version"] == 2
    appareils["mac-mini"] = dict(appareils["mac-mini"], capacites=["ecrire:perso", "lire:perso"])
    migre.publier(etat_signe(migre.jeu, registre(3, appareils, precedent=sha256(v2))))
    assert migre.lancer().returncode == 0 and _memoire(migre)["version"] == 3


def test_la_meme_version_d_autres_octets_est_une_bifurcation(migre):
    autre = registre(1, {"mac-mini": fiche(migre.jeu.pub("mac-mini"), 1, ["ecrire:perso", "lire:perso"])})
    assert autre != migre.registre
    migre.publier(etat_signe(migre.jeu, autre))
    avant = migre.photo()
    r = migre.lancer()
    assert r.returncode == 3 and "bifurcation" in r.stderr, r.stdout + r.stderr
    assert migre.photo() == avant
    migre.publier(etat_signe(migre.jeu, migre.registre))  # le MÊME registre : le cron repasse (positif)
    assert migre.lancer().returncode == 0


def test_une_memoire_illisible_arrete_tout(migre):
    (migre.racine / "synchroniseur.version").write_text("n'importe quoi")
    avant = migre.photo()
    r = migre.lancer()
    assert r.returncode == 3 and "synchroniseur.version" in r.stderr, r.stdout + r.stderr
    assert migre.photo() == avant


def _v2_revoquant_portable(hote, avec_transition=True):
    """Publie (et applique) la v2 qui révoque `portable`, signée `*`, avec la transition 2 qui l'établit. Rend (v1, v2, t2, objets)."""
    v1 = hote.registre
    v2 = registre(2, _fiches(hote, portable=fiche(hote.jeu.pub("portable"), 2, ["ecrire:infra", "lire:infra"], actif=False)),
                  precedent=sha256(v1))
    t2, objets = _transition(2, "revocation", v1, v2)
    hote.publier(etat_signe(hote.jeu, v2, transitions={2: t2} if avec_transition else None), autres=objets)
    return v1, v2, t2, objets


def test_sans_memoire_un_hote_deja_synchronise_ne_prend_pas_un_recul(migre):
    """R6b (fenêtre 1) — un hôte qui a déjà appliqué un registre mais n'a pas (ou plus) `synchroniseur.version` (déployé
    avant R6, ou mémoire supprimée) acceptait au premier passage N'IMPORTE quel registre signé : l'ancienne v1, valide,
    rendait sa clé à `portable` révoqué en v2. Il exige maintenant que le registre du dépôt soit celui qu'il a appliqué
    ou en descende : la v1 rejouée, avec ou sans la chaîne, est un recul (3), rien n'est écrit."""
    v1, v2, t2, objets = _v2_revoquant_portable(migre)
    assert migre.lancer().returncode == 0
    cle = migre.jeu.pub("portable").split()[1].encode()
    assert cle not in migre.lire_cles()
    for nom, fichiers, autres in (
            ("la v1 seule", etat_signe(migre.jeu, v1), None),
            ("la v1 avec les transitions de la v2", etat_signe(migre.jeu, v1, transitions={2: t2}), objets)):
        (migre.racine / "synchroniseur.version").unlink(missing_ok=True)  # un refus ne la recrée pas
        migre.publier(fichiers, autres=autres)
        avant = migre.photo()
        for args in ([], ["--silencieux"], ["--a-blanc"], ["--verifier"]):
            r = migre.lancer(*args)
            assert r.returncode == 3 and "recul possible" in r.stderr, (nom, args, r.stdout + r.stderr)
        assert migre.photo() == avant and cle not in migre.lire_cles(), nom
        assert not (migre.racine / "synchroniseur.version").exists(), "un refus ne retient rien : " + nom


def test_sans_memoire_le_registre_applique_et_ses_descendants_passent(migre):
    """R6b, contrôle positif : sans mémoire, le registre déjà appliqué repasse (la mémoire est refaite, jamais d'écriture
    inutile des accès) et un registre qui en DESCEND par la chaîne de transitions s'applique."""
    (migre.racine / "synchroniseur.version").unlink()
    avant = migre.photo()
    assert migre.lancer("--silencieux").returncode == 0
    assert migre.photo() == avant and _memoire(migre)["version"] == 1
    v1, v2, t2, objets = _v2_revoquant_portable(migre)
    (migre.racine / "synchroniseur.version").unlink()
    r = migre.lancer("--silencieux")
    assert r.returncode == 0 and "écrit" in r.stdout, r.stdout + r.stderr
    assert _memoire(migre) == {"format": 1, "registre": sha256(v2), "version": 2}
    assert migre.jeu.pub("portable").split()[1].encode() not in migre.lire_cles()


def test_sans_memoire_un_hote_jamais_synchronise_n_a_rien_a_comparer(pret):
    """R6b : sans registre appliqué (premier passage) il n'y a rien dont un registre pourrait être le recul : la version
    appliquée est retenue sans juger. C'est ce qui sépare ce cas de l'hôte déjà synchronisé."""
    assert not (pret.racine / "synchroniseur.version").exists() and pret.lire_appareils().find(b'"format":2') < 0
    assert pret.lancer("--migrer").returncode == 0
    assert _memoire(pret)["version"] == 1


def test_la_version_est_retenue_avant_d_exposer_les_acces(migre):
    """R6b (fenêtre 2) — la version était écrite APRÈS les accès : une coupure entre les deux laissait la mémoire à la v1
    alors que les accès de la v2 étaient posés, et l'ancienne v1 repassait comme « la même version ». Coupure simulée à la
    pose du premier fichier d'accès : la mémoire est déjà à la v2, la v1 rejouée est un recul, la v2 finit le travail."""
    mod = charger_module()
    v1 = migre.registre
    v2 = registre(2, _fiches(migre, portable=fiche(migre.jeu.pub("portable"), 2, ["ecrire:infra", "lire:infra"], actif=False)),
                  precedent=sha256(v1))
    migre.publier(etat_signe(migre.jeu, v2))
    cle = migre.jeu.pub("portable").split()[1].encode()
    poser = mod.Ecriture.poser

    def coupure(self):
        if self.cible.endswith("synchroniseur.version"):
            return poser(self)
        raise KeyboardInterrupt("coupure de courant entre la mémoire et les accès")

    ancien_umask = os.umask(0o022)
    mod.Ecriture.poser = coupure
    try:
        with pytest.raises(KeyboardInterrupt):
            mod.principal(["--silencieux"], migre.env())
    finally:
        mod.Ecriture.poser = poser
        os.umask(ancien_umask)
    assert _memoire(migre) == {"format": 1, "registre": sha256(v2), "version": 2}, "la version est retenue avant les accès"
    assert cle in migre.lire_cles(), "la coupure est tombée avant que les accès soient posés"
    migre.publier(etat_signe(migre.jeu, v1))
    r = migre.lancer("--silencieux")
    assert r.returncode == 3 and "recul" in r.stderr, "la v1 n'est plus rejouable : " + r.stdout + r.stderr
    assert cle in migre.lire_cles()
    migre.publier(etat_signe(migre.jeu, v2))  # le cron reprend le MÊME registre et finit le travail
    r = migre.lancer("--silencieux")
    assert r.returncode == 0 and "écrit" in r.stdout and cle not in migre.lire_cles(), r.stdout + r.stderr


def test_silencieux_ne_dit_rien_quand_dormant(hote):
    r = hote.lancer("--silencieux")
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")


def test_silencieux_ne_dit_rien_quand_a_jour(migre):
    r = migre.lancer("--silencieux")
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")


def test_silencieux_applique_comme_le_mode_normal_et_parle_de_ce_qui_change(migre):
    appareils = json.loads(migre.registre)["appareils"]
    appareils["portable"]["actif"] = False
    migre.publier(etat_signe(migre.jeu, registre(2, appareils, precedent=sha256(migre.registre))))
    r = migre.lancer("--silencieux")
    assert r.returncode == 0 and "écrit" in r.stdout, r.stdout + r.stderr
    assert migre.jeu.pub("portable").split()[1].encode() not in migre.lire_cles()
    assert migre.lancer("--a-blanc").returncode == 0


def test_silencieux_parle_quand_ca_va_mal(pret):
    """Un bloc pas encore migré n'est pas créé par le cron : le code 8 et son message restent visibles."""
    r = pret.lancer("--silencieux")
    assert r.returncode == 8
    assert r.stdout + r.stderr != ""


def test_verifier_resultat_refuse_une_ligne_hors_bloc_perdue_ajoutee_ou_une_garde_absente(pret):
    mod = charger_module()
    reg = mod.Reglages({"COFFRE_SYNC_RACINE": str(pret.racine)}, "mac-mini")
    avant = pret.lire_cles()
    registre_json = json.loads(pret.registre)
    p = mod.deriver(reg, registre_json, pret.registre, avant, "mac-se")
    mod.verifier_resultat(reg, p, avant, ligne(pret.jeu.pub("mac-mini"), "mac-mini").encode())   # le témoin passe
    garde = ligne(pret.jeu.pub("mac-mini"), "mac-mini").encode()

    def refuse(octets: bytes, ligne_garde: bytes = garde):
        faux = type("P", (), dict(p.__dict__))()
        faux.cles_octets = octets
        with pytest.raises(mod.Sortie) as e:
            mod.verifier_resultat(reg, faux, avant, ligne_garde)
        assert e.value.code == 4

    sortie = p.cles_octets.split(b"\n")
    refuse(b"\n".join(sortie[1:]))                                       # la 1re clé d'admin a disparu
    refuse(b"\n".join(sortie[:-1]) + b"\n# ajout\n")                     # une ligne a été AJOUTÉE hors bloc
    refuse(p.cles_octets.replace(sortie[0], sortie[0] + b" x", 1))       # une ligne hors bloc a été modifiée
    refuse(b"\n".join([sortie[1], sortie[0]] + sortie[2:]))              # l'ordre hors bloc a changé
    refuse(b"\n".join(l for l in sortie if l != garde))                  # la ligne protégée manque au bloc
    refuse(p.cles_octets.replace(b"# registre", b"# autre", 1))          # le bloc relu diffère du dérivé
    refuse(b"\n".join(l for l in sortie if l not in (DEBUT.encode(), FIN.encode())))   # plus de bloc


# ══ L'écriture ════════════════════════════════════════════════════════════════════════════════
def wrapper(tmp: Path, corps: str) -> str:
    f = tmp / "ssh-keygen-espion"
    f.write_text("#!/bin/sh\n" + corps + '\nexec /usr/bin/ssh-keygen "$@"\n')
    f.chmod(0o755)
    return str(f)


def test_ecriture_concurrente_fait_refuser_sans_ecraser(pret):
    """L'interface du serveur écrit aussi ce fichier : si l'état réel change entre la préparation et le rename,
    on refuse, et ce que l'autre a écrit survit."""
    espion = wrapper(pret.tmp, 'case " $* " in *" -l "*) echo "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIconcurrent ajout-ui" >> "%s";; esac' % pret.cles)
    avant_appareils = pret.lire_appareils()
    r = pret.lancer("--migrer", env_plus={"COFFRE_SYNC_SSH_KEYGEN": espion})
    assert r.returncode == 5 and "a changé pendant la préparation" in r.stderr, r.stdout + r.stderr
    assert b"ajout-ui" in pret.lire_cles() and DEBUT.encode() not in pret.lire_cles(), "l'écriture de l'autre est intacte"
    assert not any(".synchroniseur-" in n for n in pret.fichiers_voisins()), "aucun fichier temporaire ne reste"
    assert "appareils.json est DÉJÀ à jour" in r.stderr
    assert pret.lire_appareils() != avant_appareils


def test_cles_illisibles_dans_le_registre_sont_refusees_avant_d_ecrire(pret):
    """Une clé de FORME valide mais qui n'est pas une clé : `ssh-keygen -l` la SAUTE en silence, c'est le décompte qui la voit."""
    appareils = json.loads(pret.registre)["appareils"]
    appareils["iphone"] = fiche("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIpasUneVraieCle", 3, ["journal"])
    pret.etat_standard(appareils)
    avant = pret.photo()
    r = pret.lancer("--migrer")
    assert r.returncode == 4 and "ne lit que" in r.stderr, r.stdout + r.stderr
    assert pret.photo() == avant


def test_fichier_prepare_refuse_par_ssh_keygen_n_est_pas_pose(pret):
    refus = wrapper(pret.tmp, 'case "$*" in *synchroniseur-*) exit 255;; esac')
    avant = pret.photo()
    r = pret.lancer("--migrer", env_plus={"COFFRE_SYNC_SSH_KEYGEN": refus})
    assert r.returncode == 4 and "dans le fichier préparé" in r.stderr, r.stdout + r.stderr
    assert pret.photo() == avant and not any(".synchroniseur-" in n for n in pret.fichiers_voisins())


def test_les_deux_chemins_de_root_doivent_etre_le_meme_fichier(pret, tmp_path):
    for nom, prepare in {
        "copie distincte": lambda: (pret.vues.parent.unlink(), pret.vues.parent.mkdir(), pret.vues.write_bytes(pret.lire_cles())),
        "lien en dur": lambda: (pret.vues.parent.unlink(), pret.vues.parent.mkdir(), os.link(pret.cles, pret.vues)),
        "fichier vu absent": lambda: (pret.vues.parent.unlink(), pret.vues.parent.mkdir()),
    }.items():
        prepare()
        avant = pret.photo()
        r = pret.lancer("--migrer")
        assert r.returncode == 5, nom + r.stdout + r.stderr
        assert pret.photo() == avant, nom
        import shutil
        shutil.rmtree(pret.vues.parent)
        os.symlink(pret.ssh, pret.vues.parent)


def test_fichier_de_cles_absent_n_est_pas_cree(pret):
    pret.cles.unlink()
    r = pret.lancer("--migrer")
    assert r.returncode == 5 and not pret.cles.exists(), r.stdout + r.stderr


def test_authorized_keys_avec_octet_nul_est_refuse(pret):
    pret.cles.write_bytes(pret.lire_cles() + b"\0")
    avant = pret.photo()
    assert pret.lancer("--migrer").returncode == 5
    assert pret.photo() == avant


def test_verrou_tenu_fait_refuser_apres_l_attente(pret):
    fd = os.open(pret.racine / "synchroniseur.verrou", os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX)
    try:
        avant = pret.photo()
        r = pret.lancer("--migrer", env_plus={"COFFRE_SYNC_ATTENTE_VERROU": "1"})
        assert r.returncode == 5 and "un autre synchroniseur travaille" in r.stderr, r.stdout + r.stderr
        assert pret.photo() == avant
    finally:
        os.close(fd)


def test_verrou_libere_a_la_fin(migre):
    assert migre.lancer().returncode == 0 and migre.lancer("--verifier").returncode == 0


def test_appareils_json_garde_son_mode(pret):
    pret.poser_appareils(pret.lire_appareils(), mode=0o640)
    assert pret.lancer("--migrer").returncode == 0
    assert stat.S_IMODE((pret.config / "appareils.json").stat().st_mode) == 0o640


def test_appareils_json_absent_est_cree_en_0644(pret):
    (pret.config / "appareils.json").unlink()
    assert pret.lancer("--migrer").returncode == 0
    assert stat.S_IMODE((pret.config / "appareils.json").stat().st_mode) == 0o644


def test_precedent_est_toujours_l_etat_d_avant_la_derniere_ecriture(migre):
    premier = migre.lire_cles()
    appareils = json.loads(migre.registre)["appareils"]
    appareils["iphone"] = fiche(migre.jeu.pub("iphone"), 3, ["journal"])
    migre.publier(etat_signe(migre.jeu, registre(2, appareils, precedent=sha256(migre.registre))))
    assert migre.lancer().returncode == 0
    assert (migre.ssh / "authorized_keys.precedent").read_bytes() == premier


# ══ Ce qui est dérivé est ce que le service et le portier acceptent ═══════════════════════════
def charger_module():
    """Le script (sans extension) importé comme un module, sans laisser d'octets compilés dans deploy/."""
    ancien = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        chargeur = importlib.machinery.SourceFileLoader("synchroniseur_banc", str(SYNC))
        spec = importlib.util.spec_from_loader("synchroniseur_banc", chargeur)
        module = importlib.util.module_from_spec(spec)
        chargeur.exec_module(module)
        return module
    finally:
        sys.dont_write_bytecode = ancien


def test_le_service_lit_ce_que_le_synchroniseur_derive(migre):
    from coffre_service.appareils import droits
    chemin = migre.config / "appareils.json"
    assert droits("mac-mini", chemin) == frozenset({"ecrire:infra", "ecrire:perso", "journal", "lire:infra", "lire:perso"})
    assert droits("portable", chemin) == frozenset({"ecrire:infra", "lire:infra"})
    assert droits("inconnu", chemin) is None


def test_le_service_ferme_un_appareil_revoque(migre):
    from coffre_service.appareils import droits
    appareils = json.loads(migre.registre)["appareils"]
    appareils["portable"]["actif"] = False
    migre.publier(etat_signe(migre.jeu, registre(2, appareils, precedent=sha256(migre.registre))))
    assert migre.lancer().returncode == 0
    assert droits("portable", migre.config / "appareils.json") is None
    assert droits("mac-mini", migre.config / "appareils.json") is not None


def portier_sert(hote, appareil: str) -> bool:
    env = {"PATH": "/usr/bin:/bin", "COFFRE_PORTIER_RACINE": str(hote.racine),
           "SSH_ORIGINAL_COMMAND": "git-upload-pack '/coffre/depot.git'"}
    r = subprocess.run(["/bin/bash", str(RACINE / "deploy" / "portier"), appareil], input=b"", capture_output=True, env=env, timeout=60)
    return r.returncode != 77 and b"refs/heads/main" in r.stdout


def test_le_portier_lit_ce_que_le_synchroniseur_derive(migre):
    assert portier_sert(migre, "mac-mini") and portier_sert(migre, "portable")
    assert not portier_sert(migre, "inconnu")
    appareils = json.loads(migre.registre)["appareils"]
    appareils["iphone"] = fiche(migre.jeu.pub("iphone"), 3, ["journal"])       # actif, mais aucune capacité lire:*
    appareils["portable"]["actif"] = False
    migre.publier(etat_signe(migre.jeu, registre(2, appareils, precedent=sha256(migre.registre))))
    assert migre.lancer().returncode == 0
    assert portier_sert(migre, "mac-mini")
    assert not portier_sert(migre, "portable"), "révoqué : le portier lui retire le dépôt"
    assert not portier_sert(migre, "iphone"), "actif sans lire:* : le portier ne le sert pas"


def test_la_ligne_derivee_est_celle_que_le_portier_attend(migre):
    """`bash <portier> <nom>` : le nom passé au portier est celui du registre, forme close comprise."""
    forme = re.compile(r'restrict,command="bash %s ([a-z0-9][a-z0-9-]*)" (ssh-ed25519|ecdsa-sha2-nistp256) [A-Za-z0-9+/=]+ coffre-\1'
                       % re.escape(PORTIER_HOTE))
    commandes = [l for l in lignes(migre.lire_cles()) if "command=" in l]
    assert len(commandes) == 2 and all(forme.fullmatch(l) for l in commandes), commandes


def test_toutes_les_regexes_du_script_sont_fermees():
    mod = charger_module()
    for rx in (mod.RX_NOM_PORTIER, mod.RX_NOM, mod.RX_CLE, mod.RX_AGE, mod.RX_SHA256, mod.RX_SHA1, mod.RX_CHEMIN):
        assert not rx.fullmatch("a\n") and not rx.fullmatch("") and not rx.fullmatch(" ")
    assert mod.RX_NOM_PORTIER.fullmatch("mac-mini") and not mod.RX_NOM_PORTIER.fullmatch("mac-mini\n")
    assert mod.RX_NOM.fullmatch("mac-mini") and not mod.RX_NOM.fullmatch("m") and not mod.RX_NOM.fullmatch("-mac")
    assert mod.RX_CLE.fullmatch("ssh-ed25519 AAAA") and not mod.RX_CLE.fullmatch("ssh-ed25519 AAAA commentaire")
    assert not mod.RX_CLE.fullmatch("ssh-rsa AAAA") and not mod.RX_CLE.fullmatch('ssh-ed25519 AAAA"')


def test_le_script_ne_laisse_pas_d_octets_compiles_dans_deploy():
    charger_module()
    assert not (RACINE / "deploy" / "__pycache__").exists()
