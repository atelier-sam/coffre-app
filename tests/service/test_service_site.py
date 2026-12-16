"""`cles/site.age` (P7b, FORMAT § 12) : le jumeau de `cles/secret.age` pour le magasin perso.

Il porte `k_site` pour les appareils SANS enclave. Le service ne déchiffre rien : il garde les FORMES, comme pour
`secret.age` — fichier age bien formé, stanzas qui suivent `perso/.age-recipients`, ré-enveloppé dans le MÊME lot que
tout changement de cette liste, présent seulement quand la cérémonie l'a posé (jamais exigé, jamais retiré).

Chaque refus a son contrôle positif (le lot conforme voisin passe), pour qu'un banc rouge ne soit pas un banc qui
refuse tout.
"""
from __future__ import annotations

import json

import pytest

from banc_service import A, B, TAG, b64, fabriquer_age
from coffre_service import admin, depot
from coffre_service.depot import (CHEMIN_CLE_SITE, CHEMINS_ADMIN, CHEMINS_V1, EtatInvalide, Depot, classer,
                                  est_chemin_admin, verifier_arbre)

SITE = "cles/site.age"
PERSO = "perso/.age-recipients"
SIG = b"-----BEGIN SSH SIGNATURE-----\nU1NIU0lHAAAAAQ==\n-----END SSH SIGNATURE-----\n"
AUTORITES = b'{"format":1,"autorites":[]}'
REGISTRE = b'{"format":1,"version":1,"precedent":null,"appareils":{}}'
TRANSITION = b'{"format":2,"n":1,"type":"ajout"}'
TRANSITION2 = b'{"format":2,"n":2,"type":"ajout"}'


def paquet(fichiers, versions=None):
    versions = versions or {}
    return json.dumps({"fichiers": {c: {"contenu_b64": b64(o), "version_attendue": versions.get(c, "absent")}
                                    for c, o in fichiers.items()}}).encode()


def ecrire(coffre, fichiers, versions=None):
    return admin.ecrire_cles(coffre.chemins, "mac-mini", paquet(fichiers, versions))


def liste(*destinataires):
    return ("# destinataires de banc\n" + "\n".join(destinataires) + "\n").encode()


def site_pour(n):
    """Un `site.age` de banc : n destinataires X25519 (la liste perso du banc en a UN)."""
    return fabriquer_age(["X25519"] * n)


def poser_site(coffre):
    """Le dépôt de banc APRÈS la cérémonie P7b : `site.age` posé pour l'unique destinataire perso."""
    ecrire(coffre, {SITE: site_pour(1)})
    return coffre.version(SITE)


# ── les chemins ──────────────────────────────────────────────────────────────────────────────
def test_site_age_est_un_fichier_de_cle_admis_mais_pas_un_des_cinq():
    assert classer(SITE) == ("cle", SITE) and CHEMIN_CLE_SITE == SITE
    assert est_chemin_admin(SITE) and SITE in CHEMINS_ADMIN
    assert SITE not in CHEMINS_V1 and len(CHEMINS_V1) == 5, \
        "présence CONDITIONNELLE : le mettre parmi les cinq ferait refuser tout dépôt d'avant la cérémonie"
    verifier_arbre({SITE: "a" * 40})


@pytest.mark.parametrize("chemin", ["cles/site.age.bak", "cles/Site.age", "cles/site.json", "site.age",
                                    "cles/sub/site.age", "/cles/site.age", "cles/site.age/x", "cles/site .age"])
def test_chemins_voisins_de_site_age_restent_interdits(chemin):
    assert classer(chemin) is None and not est_chemin_admin(chemin)
    with pytest.raises(EtatInvalide):
        verifier_arbre({chemin: "a" * 40})


# ── contrôle positif : un dépôt d'avant la cérémonie n'a pas de site.age et reste servi ────────
def test_un_depot_sans_site_age_est_sain_et_les_ecritures_de_cles_passent(coffre):
    assert coffre.version(SITE) is None
    assert admin.verifier_depot(coffre.chemins.depot) == []
    # la liste perso peut changer SANS site.age : il n'existe pas encore, rien à ré-envelopper
    ecrire(coffre, {PERSO: liste(A, B)}, {PERSO: coffre.version(PERSO)})
    assert coffre.version(SITE) is None
    assert coffre.log("--format=%s", "-1") == "coffre/v1 cles 1 fichier\n"


# ── la pose et la cohérence des stanzas ──────────────────────────────────────────────────────
def test_pose_de_site_age_pour_la_liste_perso(coffre):
    sortie = ecrire(coffre, {SITE: site_pour(1)})
    assert set(sortie["versions"]) == {SITE} and coffre.version(SITE) == sortie["versions"][SITE]
    assert coffre.log("--format=%s|%an", "-1") == "coffre/v1 cles 1 fichier|mac-mini\n"
    assert admin.verifier_depot(coffre.chemins.depot) == []
    coffre.fsck()
    assert coffre.journal()[-1]["action"] == "cles"


@pytest.mark.parametrize("types", [
    ["X25519", "X25519"],       # un destinataire de trop
    ["p256tag", "X25519"],      # un destinataire matériel que la liste perso n'a pas
    ["p256tag"],                # un autre type que celui de la liste perso (un X25519)
])
def test_site_age_dont_les_stanzas_ne_suivent_pas_la_liste_perso_est_refuse(coffre, types):
    avant = coffre.tete()
    with pytest.raises(admin.ErreurAdmin, match="cles/site.age ne correspond pas à perso/.age-recipients") as e:
        ecrire(coffre, {SITE: fabriquer_age(types)})
    assert e.value.code == 1 and coffre.tete() == avant and coffre.version(SITE) is None


@pytest.mark.parametrize("contenu", [b"pas du age", b"age-encryption.org/v1\n--- AAAA\n", b""])
def test_site_age_qui_n_est_pas_un_fichier_age_est_refuse_par_forme(coffre, contenu):
    avant = coffre.tete()
    with pytest.raises(admin.ErreurAdmin) as e:
        ecrire(coffre, {SITE: contenu})
    assert e.value.code == 2 and SITE in str(e.value) and coffre.tete() == avant


def test_site_age_et_liste_perso_dans_le_meme_lot_se_jugent_ensemble(coffre):
    """La liste APRÈS le lot décide : site.age à deux stanzas passe avec une liste perso à deux destinataires, jamais seul."""
    v = coffre.version(PERSO)
    ecrire(coffre, {PERSO: liste(A, B), SITE: site_pour(2)}, {PERSO: v})
    assert coffre.version(SITE) and coffre.version(PERSO) == depot.sha1_blob(liste(A, B))
    # contrôle négatif voisin : même lot avec UNE stanza → refusé
    coffre2 = coffre  # le dépôt courant porte déjà deux destinataires : une stanza ne suit plus
    avant = coffre2.tete()
    with pytest.raises(admin.ErreurAdmin, match="site.age ne correspond pas"):
        ecrire(coffre2, {SITE: site_pour(1)}, {SITE: coffre2.version(SITE)})
    assert coffre2.tete() == avant


# ── la liste perso ne change jamais sans site.age ré-enveloppé ───────────────────────────────
def test_la_liste_perso_change_sans_site_age_refus_puis_lot_conforme(coffre):
    poser_site(coffre)
    avant = coffre.tete()
    with pytest.raises(admin.ErreurAdmin, match="perso/.age-recipients change sans cles/site.age") as e:
        ecrire(coffre, {PERSO: liste(A, B)}, {PERSO: coffre.version(PERSO)})
    assert e.value.code == 1 and coffre.tete() == avant
    # contrôle positif : le MÊME changement avec site.age ré-enveloppé pour deux destinataires passe
    ecrire(coffre, {PERSO: liste(A, B), SITE: site_pour(2)}, {PERSO: coffre.version(PERSO), SITE: coffre.version(SITE)})
    assert coffre.log("--format=%s", "-1") == "coffre/v1 cles 2 fichiers\n"
    assert admin.verifier_depot(coffre.chemins.depot) == []


def test_la_liste_perso_change_avec_un_site_age_mal_enveloppe_refus(coffre):
    poser_site(coffre)
    avant = coffre.tete()
    with pytest.raises(admin.ErreurAdmin, match="site.age ne correspond pas à perso/.age-recipients"):
        ecrire(coffre, {PERSO: liste(A, B), SITE: site_pour(1)},
               {PERSO: coffre.version(PERSO), SITE: coffre.version(SITE)})
    assert coffre.tete() == avant


def test_site_age_seul_re_enveloppe_alors_que_la_liste_ne_change_pas(coffre):
    """Une ré-enveloppe sans changement de liste (même nombre de stanzas) est admise : un `site.age` rejoué ne bloque rien."""
    v = poser_site(coffre)
    ecrire(coffre, {SITE: site_pour(1)}, {SITE: v})
    assert coffre.version(SITE) != v


def test_une_liste_perso_reecrite_a_l_identique_sans_site_age_est_refusee_quand_site_age_existe(coffre):
    """Même règle que `infra` (admin.py) : présence de la liste dans le lot = changement, jugé sans comparer les octets."""
    poser_site(coffre)
    avant = coffre.tete()
    with pytest.raises(admin.ErreurAdmin, match="change sans cles/site.age"):
        ecrire(coffre, {PERSO: liste(A)}, {PERSO: coffre.version(PERSO)})
    assert coffre.tete() == avant


# ── le plafond de douze fichiers ─────────────────────────────────────────────────────────────
def test_la_ceremonie_complete_tient_en_onze_fichiers(coffre):
    """Cinq V1 + site.age + autorités + registre et sa signature + transition et sa signature = onze, un seul commit."""
    versions = {c: coffre.version(c) for c in CHEMINS_V1}
    lot = {
        "cles/perso.age": fabriquer_age(["p256tag", "X25519"]),
        "cles/secret.age": fabriquer_age(["X25519", "X25519"]),
        PERSO: liste(A), "infra/.age-recipients": liste(A, B), "serveur/.age-recipients": liste(TAG, A, B),
        SITE: site_pour(1), "cles/autorites.json": AUTORITES, "cles/registre.json": REGISTRE,
        "cles/registre.json.sig": SIG, "cles/transitions/1.json": TRANSITION, "cles/transitions/1.json.sig": SIG,
    }
    assert len(lot) == 11
    ecrire(coffre, lot, versions)
    assert coffre.log("--format=%s", "-1") == "coffre/v1 cles 11 fichiers\n"
    assert admin.verifier_depot(coffre.chemins.depot) == []
    coffre.fsck()


def test_douze_fichiers_passent_treize_non(coffre):
    base = {SITE: site_pour(1), "cles/registre.json": REGISTRE, "cles/registre.json.sig": SIG,
            "cles/transitions/1.json": TRANSITION, "cles/transitions/1.json.sig": SIG,
            "cles/transitions/2.json": TRANSITION2, "cles/transitions/2.json.sig": SIG}
    # 7 fichiers + les cinq V1 réécrits (les listes à l'identique, `site.age` du même lot les suit) = 12
    versions = {c: coffre.version(c) for c in CHEMINS_V1}
    douze = dict(base)
    douze.update({"cles/secret.age": fabriquer_age(["X25519", "X25519"]), "infra/.age-recipients": liste(A, B),
                  "serveur/.age-recipients": liste(TAG, A, B), "cles/perso.age": fabriquer_age(["p256tag", "X25519"]),
                  PERSO: liste(A)})
    assert len(douze) == 12
    ecrire(coffre, douze, versions)
    assert coffre.log("--format=%s", "-1") == "coffre/v1 cles 12 fichiers\n"
    # treize : six transitions et leurs signatures (douze) + les autorités ; le message n'a plus de grammaire pour lui
    treize = {"cles/autorites.json": AUTORITES}
    for n in range(3, 9):
        treize["cles/transitions/%d.json" % n] = TRANSITION
        treize["cles/transitions/%d.json.sig" % n] = SIG
    avant = coffre.tete()
    assert len(treize) == 13
    with pytest.raises(ValueError, match="grammaire close"):
        ecrire(coffre, treize)
    assert coffre.tete() == avant


# ── jamais retiré ────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("chemin", [SITE, "cles/perso.age", "cles/secret.age", PERSO, "cles/registre.json",
                                    "cles/transitions/1.json"])
def test_aucun_fichier_de_cles_ne_se_retire(coffre, chemin):
    """`Transaction.appliquer` est le SEUL constructeur de commit : un retrait de fichier de clés y est refusé, quels
    que soient l'appelant et l'état (un `site.age` retiré couperait tout appareil sans enclave du perso)."""
    ecrire(coffre, {SITE: site_pour(1), "cles/registre.json": REGISTRE, "cles/registre.json.sig": SIG,
                    "cles/transitions/1.json": TRANSITION, "cles/transitions/1.json.sig": SIG})
    avant = coffre.tete()
    d = Depot(coffre.chemins.depot, coffre.chemins.attente_verrou)
    with d.transaction() as tx:
        with pytest.raises(ValueError, match="retrait d'un fichier de clés interdit"):
            tx.appliquer({chemin: None}, "coffre/v1 cles 1 fichier", "mac-mini", 0)
    assert coffre.tete() == avant and coffre.version(chemin)


def test_une_entree_se_supprime_toujours(coffre):
    """Contrôle positif du banc précédent : le retrait n'est refusé que pour un fichier de clés, jamais pour une entrée."""
    from banc_service import entree_pour, ident
    chemin = "infra/%s/%s.age" % (ident(1)[:2], ident(1))
    d = Depot(coffre.chemins.depot, coffre.chemins.attente_verrou)
    with d.transaction() as tx:
        tx.appliquer({chemin: entree_pour("infra")}, "coffre/v1 ecrire infra/%s" % ident(1)[:8], "mac-mini", 0)
    with d.transaction() as tx:
        tx.appliquer({chemin: None}, "coffre/v1 supprimer infra/%s" % ident(1)[:8], "mac-mini", 0)
    assert coffre.version(chemin) is None


def test_l_api_ne_touche_pas_a_site_age(coffre, client):
    """Aucune route ne désigne un fichier de clés : un id hors forme est refusé, le dépôt ne bouge pas."""
    poser_site(coffre)
    avant = coffre.tete()
    for route in ("/v1/entrees/cles/site.age", "/v1/entrees/perso/site.age", "/v1/entrees/perso/../cles/site.age"):
        r = client.request("DELETE", route, content=json.dumps({"version_attendue": "a" * 40}))
        assert r.status_code in (400, 404, 405), (route, r.status_code)
    assert coffre.tete() == avant and coffre.version(SITE)
