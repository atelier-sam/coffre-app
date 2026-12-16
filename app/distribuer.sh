#!/usr/bin/env bash
# distribuer.sh <Coffre.app construite> <dossier de sortie> — ce qu'on télécharge : Coffre.app NOTARISÉE et agrafée, dans une
# image disque elle-même signée, notarisée et agrafée.
#
# Pourquoi les deux : une app téléchargée porte l'attribut de quarantaine, et Gatekeeper bloque une app Developer ID qui n'est pas
# notarisée. L'agrafe colle le ticket d'Apple DANS l'app (elle s'ouvre hors ligne) et dans l'image (elle se monte sans question).
#
# Travaille sur une COPIE : l'app construite (construire.sh) n'est jamais modifiée. Recette reprise de Tangerine
# (scripts/notariser.sh), avec les exécutables de Contents/Helpers (hôte natif, age, greffon de l'enclave) jugés comme l'app.
#
# IDENTIFIANTS : un profil du trousseau (`xcrun notarytool store-credentials <profil> --key <AuthKey.p8> --key-id <ID>
# --issuer <UUID>`), celui du compte développeur, déjà posé sur ce Mac. Jamais de clé ni de mot de passe ici, ni en argument.
#   COFFRE_NOTARY_PROFILE   le profil (défaut : rosace-notary, le profil du compte)
#   COFFRE_NOTARY_DELAI     l'attente maximale d'Apple (défaut : 30m)
#
# CODES : 0 prête · 64 usage · 65 signature non notarisable · 69 outil ou profil manquant · 70 refus d'Apple ou agrafe qui ne se
#         prouve pas · 75 Apple injoignable ou délai dépassé.
set -uo pipefail

dire()  { printf '▸ %s\n' "$*"; }
echec() { local c="$1"; shift; printf '✗ %s\n' "$*" >&2; exit "$c"; }

[ "$#" = 2 ] || { echo "usage : $0 <Coffre.app> <dossier de sortie>" >&2; exit 64; }
SOURCE="${1%/}"
SORTIE="$2"
[ -d "$SOURCE/Contents/MacOS" ] || echec 64 "$SOURCE n'est pas une app"
PROFIL="${COFFRE_NOTARY_PROFILE:-rosace-notary}"
DELAI="${COFFRE_NOTARY_DELAI:-30m}"
IDENTITE_NOM="Developer ID Application: L'ATELIER DE SAM (YU42B35YS4)"
EMPREINTE="$(security find-identity -v -p codesigning | awk -v n="\"$IDENTITE_NOM\"" 'index($0, n) { print $2 }' | head -1)"
[ -n "$EMPREINTE" ] || echec 69 "identité absente du trousseau : $IDENTITE_NOM"

TMP="$(mktemp -d "${TMPDIR:-/tmp}/coffre-distribuer.XXXXXX")" || exit 73
trap 'rm -rf "$TMP"' EXIT
mkdir -p "$TMP/image" "$SORTIE"
ditto "$SOURCE" "$TMP/image/Coffre.app"
APP="$TMP/image/Coffre.app"
VERSION="$(/usr/libexec/PlistBuddy -c 'Print CFBundleShortVersionString' "$APP/Contents/Info.plist")"

# ── 1. la signature doit être notarisable, l'app ET chaque exécutable imbriqué ─────────────────
codesign --verify --deep --strict "$APP" 2>"$TMP/v.err" || echec 65 "signature invalide : $(head -c 200 "$TMP/v.err")"
for exe in "$APP" "$APP"/Contents/MacOS/* "$APP"/Contents/Helpers/*; do
    info="$(codesign -dvv "$exe" 2>&1)" || echec 65 "$(basename "$exe") : codesign ne le relit pas"
    case "$info" in *"Signature=adhoc"*) echec 65 "$(basename "$exe") : signature ad hoc" ;; esac
    case "$(printf '%s\n' "$info" | grep -m1 '^CodeDirectory')" in *flags=*runtime*) ;; *) echec 65 "$(basename "$exe") sans exécution durcie" ;; esac
    case "$info" in *"Timestamp="*) ;; *) echec 65 "$(basename "$exe") sans horodatage d'Apple" ;; esac
done

# soumettre <fichier> : notarise, juge la réponse, agrafe, relit l'agrafe.
soumettre() {
    local f="$1" envoi="$1" nom
    nom="$(basename "$f")"
    if [ -d "$f" ]; then
        envoi="$TMP/soumission.zip"
        ditto -c -k --keepParent --norsrc --noextattr --noqtn "$f" "$envoi" || echec 70 "ditto n'a pas zippé $nom"
    fi
    dire "$nom : soumission à Apple (profil « $PROFIL », au plus $DELAI)"
    xcrun notarytool submit "$envoi" --keychain-profile "$PROFIL" --wait --timeout "$DELAI" --output-format json \
        >"$TMP/r.json" 2>"$TMP/r.err"
    grep -qi 'no keychain password item' "$TMP/r.err" "$TMP/r.json" 2>/dev/null && echec 69 "profil « $PROFIL » absent du trousseau"
    local statut id
    statut="$(plutil -extract status raw -o - "$TMP/r.json" 2>/dev/null || true)"
    id="$(plutil -extract id raw -o - "$TMP/r.json" 2>/dev/null || true)"
    case "$statut" in
        Accepted) dire "$nom : acceptée (soumission $id)" ;;
        "") echec 75 "Apple n'a pas répondu : $(head -c 300 "$TMP/r.err")" ;;
        "In Progress") echec 75 "délai dépassé : xcrun notarytool wait $id --keychain-profile $PROFIL" ;;
        *) xcrun notarytool log "$id" "$TMP/journal.json" --keychain-profile "$PROFIL" >/dev/null 2>&1 \
               && head -c 1500 "$TMP/journal.json" >&2
           echec 70 "$nom refusée par Apple (statut « $statut », soumission $id)" ;;
    esac
    xcrun stapler staple "$f" >"$TMP/s.out" 2>&1 || echec 70 "$nom : agrafe impossible : $(head -c 300 "$TMP/s.out")"
    xcrun stapler validate "$f" >"$TMP/s.out" 2>&1 || echec 70 "$nom : l'agrafe ne se relit pas"
}

# ── 2. l'app ──────────────────────────────────────────────────────────────────────────────────
soumettre "$APP"
codesign --verify --deep --strict "$APP" || echec 70 "l'agrafe a cassé la signature de l'app"
/usr/sbin/spctl --assess --type execute -vv "$APP" >"$TMP/g.out" 2>&1 && grep -q 'Notarized Developer ID' "$TMP/g.out" \
    || echec 70 "Gatekeeper ne la dit pas notarisée : $(head -c 300 "$TMP/g.out")"

# ── 3. l'image disque : l'app et un raccourci vers Applications, à glisser ─────────────────────
ln -s /Applications "$TMP/image/Applications"
IMAGE="$SORTIE/Coffre-$VERSION.dmg"
[ ! -e "$IMAGE" ] || echec 64 "$IMAGE existe déjà : rien n'est écrasé"
hdiutil create -volname "Coffre" -srcfolder "$TMP/image" -fs HFS+ -format UDZO -ov "$TMP/Coffre.dmg" >/dev/null || echec 70 "hdiutil create"
codesign --force --timestamp --sign "$EMPREINTE" "$TMP/Coffre.dmg" || echec 65 "signature de l'image"
soumettre "$TMP/Coffre.dmg"
/usr/sbin/spctl --assess --type open --context context:primary-signature -vv "$TMP/Coffre.dmg" >"$TMP/g.out" 2>&1 \
    || echec 70 "Gatekeeper refuse l'image : $(head -c 300 "$TMP/g.out")"
mv "$TMP/Coffre.dmg" "$IMAGE"
shasum -a 256 "$IMAGE" | tee "$IMAGE.sha256"
printf '✓ %s\n' "$IMAGE"
