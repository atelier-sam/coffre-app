"""L'en-tête age et les `.age-recipients` (API § 2) — contre les fichiers du VRAI binaire age.

Le témoin d'abord : les fichiers de fixtures/ (age 1.3.1, cf PROVENANCE) sont acceptés avec le
multi-ensemble de leurs destinataires, et refusés avec un autre. Sans ce témoin, un analyseur
qui refuserait TOUT passerait les bancs de refus. Le fabricant synthétique des autres bancs est
ensuite comparé forme pour forme aux vrais fichiers.
"""
from __future__ import annotations

import base64
import shutil
import subprocess
from collections import Counter

import pytest

from banc_service import A, B, FIXTURES, TAG, fabriquer_age
from coffre_service import age, bech32

X = age.X25519
T = age.P256TAG


def vrai(nom):
    return (FIXTURES / nom).read_bytes()


# ── témoins : les fichiers du vrai age ────────────────────────────────────────────────────────
@pytest.mark.parametrize("nom, attendus", [
    ("x25519-1.age", Counter({X: 1})),
    ("x25519-2.age", Counter({X: 2})),
    ("tag-x25519.age", Counter({X: 1, T: 1})),
])
def test_vrais_fichiers_acceptes(nom, attendus):
    stanzas = age.verifier_fichier(vrai(nom), attendus)
    assert Counter(s.type for s in stanzas) == attendus


@pytest.mark.parametrize("nom, faux", [
    ("x25519-1.age", Counter({X: 2})), ("x25519-2.age", Counter({X: 1})),
    ("tag-x25519.age", Counter({X: 2})), ("tag-x25519.age", Counter({T: 2})),
])
def test_vrais_fichiers_refuses_pour_une_autre_liste(nom, faux):
    with pytest.raises(age.AgeInvalide, match="stanzas"):
        age.verifier_fichier(vrai(nom), faux)


def test_armure_et_taille_refusees():
    with pytest.raises(age.AgeInvalide, match="première ligne"):
        age.verifier_fichier(vrai("x25519-1-armure.age"), Counter({X: 1}))
    with pytest.raises(age.AgeInvalide, match="au-delà"):
        age.verifier_fichier(vrai("x25519-1-70k.age"), Counter({X: 1}))


def test_le_fabricant_ecrit_la_grammaire_du_vrai_age():
    """Forme pour forme : arité, longueurs d'arguments et de corps, longueur de la ligne MAC."""
    def formes(donnees):
        stanzas, debut = age.lire_entete(donnees)
        return [(s.type, tuple(len(a) for a in s.arguments), len(s.corps)) for s in stanzas]
    assert formes(vrai("tag-x25519.age")) == formes(fabriquer_age([T, X]))
    assert formes(vrai("x25519-2.age")) == formes(fabriquer_age([X, X]))


@pytest.mark.skipif(shutil.which("age") is None or shutil.which("age-keygen") is None,
                    reason="binaire age absent : les fixtures COMMITÉES restent le témoin")
def test_age_vivant_chiffre_puis_accepte(tmp_path):
    """Si `age` est là (le Mac de l'utilisateur) : un fichier NEUF, pour trois destinataires dont un matériel."""
    r = subprocess.run(["age", "-r", A, "-r", TAG, "-r", B], input=b"x" * 256, capture_output=True, check=True)
    age.verifier_fichier(r.stdout, Counter({X: 2, T: 1}))


# ── grammaire ─────────────────────────────────────────────────────────────────────────────────
def remplacer(donnees, avant, apres):
    assert donnees.count(avant) >= 1, "mutation de banc inopérante"
    return donnees.replace(avant, apres, 1)


def stanza_x25519(arg=b"A" * 43, corps=b"A" * 43):
    return b"-> X25519 " + arg + b"\n" + corps + b"\n"


def fichier(stanzas, mac=b"A" * 43, charge=32):
    return b"age-encryption.org/v1\n" + b"".join(stanzas) + b"--- " + mac + b"\n" + b"\0" * charge


def _point_decale() -> bytes:
    from banc_service import point_p256
    p = point_p256()
    y = (int.from_bytes(p[33:], "big") + 1) % (2**256 - 2**224 + 2**192 + 2**96 - 1)
    return p[:33] + y.to_bytes(32, "big")


def test_un_point_p256_valide_passe():
    """Contrôle positif du refus « hors de la courbe » : le même fichier avec le VRAI point passe."""
    from banc_service import point_p256
    donnees = fichier([b"-> p256tag AAAAAA " + base64.b64encode(point_p256()).rstrip(b"=") + b"\n" + b"A" * 43 + b"\n"])
    age.verifier_fichier(donnees, Counter({"p256tag": 1}))


@pytest.mark.parametrize("donnees, motif", [
    (fichier([stanza_x25519()]), None),
    (b"age-encryption.org/v2\n" + fichier([stanza_x25519()])[22:], "première ligne"),
    (fichier([]), "aucune stanza"),
    (fichier([stanza_x25519()], charge=31), "charge utile"),
    (fichier([stanza_x25519()], mac=b"A" * 42), "MAC"),
    (fichier([stanza_x25519()], mac=b"A" * 42 + b"B"), "non canonique"),
    (fichier([stanza_x25519(arg=b"A" * 42 + b"B")]), "non canonique"),
    (fichier([stanza_x25519(arg=b"A" * 43 + b"=")]), "alphabet"),
    (fichier([stanza_x25519(corps=b"A" * 42)]), "corps de 31"),
    (fichier([b"-> X25519  " + b"A" * 43 + b"\n" + b"A" * 43 + b"\n"]), "argument vide"),
    (fichier([b"-> X25519 " + b"A" * 43 + b" \n" + b"A" * 43 + b"\n"]), "argument vide"),
    (fichier([b"-> X25519 " + b"A" * 43 + b" " + b"A" * 43 + b"\n" + b"A" * 43 + b"\n"]), "2 argument"),
    (fichier([b"-> X25519 " + b"A" * 43 + b"\n" + b"A" * 65 + b"\n"]), "64 colonnes"),
    (fichier([b"-> p256tag AAAAAA " + b"C" + b"A" * 86 + b"\n" + b"A" * 43 + b"\n"]), "0x04"),
    (fichier([b"-> p256tag AAAAAA\n" + b"A" * 43 + b"\n"]), "1 argument"),
    # 0x04 ‖ x ‖ y de la bonne taille, mais y = y_valide + 1 : hors de la courbe (revue Codex du 28/09)
    (fichier([b"-> p256tag AAAAAA " + base64.b64encode(_point_decale()).rstrip(b"=") + b"\n" + b"A" * 43 + b"\n"]),
     "hors de la courbe"),
    (fichier([b"-> scrypt AAAAAAAAAAAAAAAAAAAAAA 18\n" + b"A" * 43 + b"\n"]), "non admis"),
    (b"age-encryption.org/v1\r\n" + fichier([stanza_x25519()])[22:], "première ligne"),
    (fichier([stanza_x25519()]).replace(b"--- ", b"---", 1), "inattendue"),
    (b"age-encryption.org/v1\n-> X25519 " + b"A" * 43, "tronqué"),
])
def test_grammaire(donnees, motif):
    if motif is None:
        age.verifier_fichier(donnees, Counter({X: 1}))
        return
    with pytest.raises(age.AgeInvalide) as e:
        age.verifier_fichier(donnees, None)
    assert motif in e.value.detail, e.value.detail


def test_corps_de_48_octets_finit_par_une_ligne_vide():
    """Un corps multiple de 48 octets remplit ses lignes : la dernière (courte) est VIDE."""
    corps = base64.b64encode(b"\1" * 48).rstrip(b"=")
    assert len(corps) == 64
    stanzas, _ = age.lire_entete(b"age-encryption.org/v1\n-> inconnu A\n" + corps + b"\n\n--- " + b"A" * 43 + b"\n")
    assert stanzas[0].corps == b"\1" * 48
    with pytest.raises(age.AgeInvalide):  # sans la ligne vide, la ligne MAC serait lue comme du corps
        age.lire_entete(b"age-encryption.org/v1\n-> inconnu A\n" + corps + b"\n--- " + b"A" * 43 + b"\n")


# ── destinataires ─────────────────────────────────────────────────────────────────────────────
def test_destinataires_reels():
    assert age.lire_destinataires(("# commentaire\n\n%s\r\n%s\n%s" % (A, TAG, B)).encode()) == [X, T, X]
    assert age.lire_destinataires(A.upper().encode()) == [X], "Bech32 : tout en majuscules est admis"


@pytest.mark.parametrize("ligne, motif", [
    (A[:-1] + ("q" if A[-1] != "q" else "p"), "somme de contrôle"),
    (A[:10] + A[10:].upper(), "casse mêlée"),
    (" " + A, "imprimable"),
    (A + " ", "imprimable"),
    ("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl", "ssh"),
    (bech32.encoder("age1pq", b"\1" * 1216), "post-quantique"),
    (bech32.encoder("age1tagpq", b"\1" * 1249), "post-quantique"),
    (bech32.encoder("age1se", b"\2" * 33), "greffon"),
    (bech32.encoder("age1yubikey", b"\2" * 33), "greffon"),
    (bech32.encoder("age", b"\1" * 31), "31 octets"),
    (bech32.encoder("age1tag", b"\4" + b"\1" * 32), "point P-256"),
    (bech32.encoder("age1tag", b"\2" + b"\xff" * 32), "point P-256"),
    (bech32.encoder("autre", b"\1" * 32), "forme de destinataire inconnue"),
])
def test_destinataires_refuses(ligne, motif):
    with pytest.raises(age.DestinatairesInvalides) as e:
        age.lire_destinataires(ligne.encode())
    assert motif in e.value.detail, e.value.detail


def test_destinataires_vides_doublons_non_ascii():
    for contenu, motif in ((b"# rien\n\n", "aucun"), (("%s\n%s\n" % (A, A)).encode(), "double"),
                           (("%s\n%s\n" % (A, A.upper())).encode(), "double"), ("é\n".encode(), "ASCII")):
        with pytest.raises(age.DestinatairesInvalides, match=motif):
            age.lire_destinataires(contenu)


def test_un_point_p256_valide_est_reconnu():
    """Contrôle positif du test « sur la courbe » : le destinataire matériel des fixtures (un vrai
    point, tiré par `cryptography`) passe ; ses 33 octets à un bit près ne passent plus toujours."""
    hrp, octets = bech32.decoder(TAG)
    assert hrp == "age1tag" and age._sur_p256(octets)
    faux = [octets[:1] + bytes([octets[1] ^ (1 << k)]) + octets[2:] for k in range(8)]
    assert not all(age._sur_p256(f) for f in faux), "le test de courbe accepte tout : il ne mesure rien"


def test_bech32_contre_le_vrai_age_keygen():
    assert bech32.decoder(A)[0] == "age" and len(bech32.decoder(A)[1]) == 32
    assert bech32.encoder(*bech32.decoder(A)) == A
