"""Génère coffre_identite/_vendor/suffixes.txt depuis la liste publique des suffixes (publicsuffix.org, MPL 2.0).

    curl -s https://publicsuffix.org/list/public_suffix_list.dat | python3 generer_suffixes.py > …/_vendor/suffixes.txt

Les deux sections sont gardées : la section PRIVÉE sépare `a.github.io` de `b.github.io`. Les règles internationalisées sont
écrites en punycode, la forme que rend `hote_canonique`. Une liste périmée ne fait que RATER un suffixe neuf : la rejouer
de temps en temps (une fois l'an suffit), puis les bancs `test_sites.py`.
"""
import sys

version, regles = "", set()
for ligne in sys.stdin.buffer.read().decode("utf-8").splitlines():
    ligne = ligne.strip()
    if ligne.startswith("// VERSION:"):
        version = ligne[11:].strip()
    if not ligne or ligne.startswith("//"):
        continue
    regle = ligne.split()[0].lower()
    regles.add(".".join(e if e.isascii() else "xn--" + e.encode("punycode").decode("ascii") for e in regle.split(".")))
assert version and len(regles) > 8000, "liste illisible"
sys.stdout.write("# Liste publique des suffixes, %s. Source : https://publicsuffix.org/list/ (MPL 2.0).\n"
                 "# Généré par outils/generer_suffixes.py, ne pas éditer à la main.\n%s\n" % (version, "\n".join(sorted(regles))))
