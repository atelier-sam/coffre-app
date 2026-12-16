"""Écrit lib/identite/vecteurs.json depuis l'implémentation de référence.

Les attentes marquées « VÉRIFIÉ » ont été établies HORS de ce code le 2026-09-27 (Punycode connu,
RFC 5869, HMAC et HKDF recalculés par `openssl`) : le générateur refuse d'écrire si l'implémentation
s'en écarte. Le reste (identifiants, clair scellé) fige l'implémentation pour Swift et JS.

Lancer avec /usr/bin/python3 (l'interpréteur épinglé), depuis lib/identite.
"""
import hashlib
import json
import sys

sys.path.insert(0, ".")
import coffre_identite as ci  # noqa: E402

VERIFIE_HOTES = {
    "https://WWW.Example.COM./login": "example.com",
    "https://user@host:443/": "host",
    "http://host:80/x": "host",
    "https://host:8443/": "host:8443",
    "http://[::1]:8080/": "[::1]:8080",
    "http://[0:0:0:0:0:0:0:1]/": "[::1]",
    "https://straße.de": "xn--strae-oqa.de",
    "https://münchen.de": "xn--mnchen-3ya.de",
    "https://example。com": "example.com",
    "https://ΣΑΣ.gr": "xn--mxa9ab.gr",
    "https://i❤.ws": "xn--i-7iq.ws",
    "android://AbC123==@com.Example.App/": "android:com.example.app",
    "androidapp://com.x.y": "android:com.x.y",
    "iosapp://fr.Exemple.Chat": "ios:fr.exemple.chat",
    "example.com/login": "example.com",
    "https://www.com": "www.com",
    "https://www.a.b": "a.b",
    "https://ai.exemple.fr": "ai.exemple.fr",
    "https://vault.exemple.fr/#/login": "vault.exemple.fr",
    "http://10.0.0.5:3200/gitea": "10.0.0.5:3200",
    "ftp://Files.Example.org:21/": "ftp:files.example.org:21",
    "https://xn--mnchen-3ya.de": "xn--mnchen-3ya.de",
}
ERREURS_HOTES = ["https://a..b", "", "https://[::1", "https://host:99999/", "https://host:8x/"]
VERIFIE_NORM = {
    "  Alice.Martin@Example.COM ": "alice.martin@example.com",
    "﻿abc﻿": "abc",
    "İ": "i̇",
    "ΣΑΣ": "σας",
    "Å": "å",
    "é": "é",
    "ẞ": "ß",
    "": "",
}
ERREURS_NORM = ["͸x", "ࡰ"]  # non attribués en Unicode 13.0 (U+0870 l'est en 14.0)
RFC5869 = {"ikm": "0b" * 22, "sel": "000102030405060708090a0b0c", "info": "f0f1f2f3f4f5f6f7f8f9",
           "longueur": 42,
           "okm": "3cb25f25faacd57a90434f64d0362f2a2d2d0a90cf1a5a4c5db02d56ecc4c5bf34007208d5b887185865"}
K_TEST = bytes(range(32)).hex()
VERIFIE_KID = "30d6a89a846c38244ef8a0ffae4c5f88ce4bfc2adb16e133b69b9c27305be5e7"   # openssl kdf HKDF
VERIFIE_ID = ("secret", "nord|postgres_password", "50025641756b77eddac31ae4af81579f")  # openssl HMAC


def main() -> None:
    for url, attendu in VERIFIE_HOTES.items():
        assert ci.hote_canonique(url) == attendu, (url, ci.hote_canonique(url), attendu)
    for url in ERREURS_HOTES:
        try:
            ci.hote_canonique(url)
        except ci.ErreurIdentite:
            continue
        raise AssertionError("aurait dû refuser : %r" % url)
    for s, attendu in VERIFIE_NORM.items():
        assert ci.norm(s) == attendu, (s, ci.norm(s), attendu)
    okm = ci.hkdf_sha256(bytes.fromhex(RFC5869["ikm"]), bytes.fromhex(RFC5869["info"]),
                         RFC5869["longueur"], sel=bytes.fromhex(RFC5869["sel"]))
    assert okm.hex() == RFC5869["okm"]
    k_id, k_sceau = ci.deriver(bytes.fromhex(K_TEST))
    assert k_id.hex() == VERIFIE_KID
    assert ci.identifiant(k_id, VERIFIE_ID[0], VERIFIE_ID[1]) == VERIFIE_ID[2]

    ids = []
    for type_, canon in [("secret", "nord|postgres_password"), ("secret", "caisse_suivi|enablebanking.client_id"),
                         ("site", "example.com|alice.martin@example.com"), ("site", "android:com.example.app|"),
                         ("site", "xn--strae-oqa.de|ß"), ("note", "codes wifi maison")]:
        ids.append({"type": type_, "canon": canon, "id": ci.identifiant(k_id, type_, canon)})

    entree = {"type": "secret", "magasin": "infra", "id": ids[0]["id"], "service": "nord",
              "champ": "postgres_password", "valeur": "s3cret-de-test\n", "modifie": "2026-09-08T14:00:41Z",
              "modifie-provenance": "git", "ecrit": "2026-09-27T20:00:00Z", "auteur": "migration",
              "precedent": "absent", "motif": "fusion de test"}
    clair = ci.serialiser(entree, k_sceau)
    assert len(clair) % 256 == 0
    ci.verifier(clair, "infra", ids[0]["id"], k_id, k_sceau)

    vecteurs = {
        "format": 1,
        "note": "Généré par outils/generer_vecteurs.py sous /usr/bin/python3 ; attentes VÉRIFIÉES hors du code.",
        "norm": [{"entree": s, "sortie": v} for s, v in VERIFIE_NORM.items()],
        "norm_erreurs": ERREURS_NORM,
        "hote": [{"url": u, "hote": h} for u, h in VERIFIE_HOTES.items()],
        "hote_erreurs": ERREURS_HOTES,
        "secret_erreurs": [["Nord", "a b"], ["nord", ""], ["no/rd", "x"]],
        "hkdf_rfc5869_cas1": RFC5869,
        "cle_test": K_TEST,
        "k_id": k_id.hex(),
        "k_sceau": k_sceau.hex(),
        "identifiants": ids,
        "clair": {"entree": entree, "longueur": len(clair),
                  "sha256": hashlib.sha256(clair).hexdigest(),
                  "texte": clair.decode("utf-8")},
        "sortie_lecture": [{"valeur": "abc", "sortie": "abc\n"}, {"valeur": "abc\n", "sortie": "abc\n"},
                           {"valeur": "abc\r\n\n", "sortie": "abc\n"}, {"valeur": "a\nb", "sortie": "a\nb\n"},
                           {"valeur": "", "sortie": "\n"}],
    }
    with open("vecteurs.json", "w", encoding="utf-8") as f:
        json.dump(vecteurs, f, ensure_ascii=False, indent=1)
        f.write("\n")
    print("vecteurs.json écrit :", len(ids), "identifiants, clair de", len(clair), "octets")


if __name__ == "__main__":
    main()
