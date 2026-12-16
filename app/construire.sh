#!/bin/bash
# construire.sh <révision> — construit Coffre.app depuis une RÉVISION du dépôt, jamais l'arbre de travail.
#
#   1. `git archive <révision>` (app/, cli/, lib/identite/) dans un dossier temporaire ;
#   2. bancs de l'app joués SUR CET INSTANTANÉ (sans .git) : une révision rouge n'est pas construite ;
#   3. construction release (l'app ET l'hôte natif), assemblage du paquet : Info.plist
#      (com.atelier-sam.coffre, vraie app à fenêtre ET barre des menus : LSUIElement NON, terminaison
#      automatique/soudaine NON) ; la CLI de CETTE révision (cli/ et lib/identite/, sans bancs) sous
#      Contents/Resources/coffre/ ; l'hôte natif sous Contents/Helpers/coffre-hote-natif ;
#   4. signature Developer ID (YU42B35YS4), runtime renforcé, SANS droits, horodatée, de l'intérieur vers
#      l'extérieur : l'hôte (com.atelier-sam.coffre.hote-natif) PUIS le paquet, qui le scelle — et SANS
#      repli ad hoc : une signature qui échoue fait échouer le script ;
#   5. vérifications : codesign --verify --strict --deep, exigences désignées, aucun droit, drapeau
#      runtime, aucune trace du code de banc dans les binaires, auto-vérification de l'app (même code que
#      l'ouverture de session) sur le paquet → valide, puis sur une copie ALTÉRÉE → refusée ;
#   6. épreuve du pair (SESSION.md § 4), sur les binaires signés et un état TEMPORAIRE : l'app en mode
#      `--epreuve-relais` (vraie vérification, rien de servi) accepte le vrai hôte, refuse une copie
#      re-signée ad hoc au même chemin ; le vrai hôte n'écrit RIEN à une socket tenue par un python3 ;
#   7. dépôt hors du dépôt git : ~/Library/Caches/coffre-app/<sha>/Coffre.app.
#
# N'installe RIEN : ni /Applications, ni ~/.local/bin, ni le manifeste de Chrome. N'exécute ni la CLI ni
# l'app (hors `--auto-verification` et `--epreuve-relais`, qui sortent avant toute interface, toute
# session et toute CLI ; l'épreuve refuse l'état réel).
set -euo pipefail

IDENTITE_NOM="Developer ID Application: L'ATELIER DE SAM (YU42B35YS4)"
EQUIPE="YU42B35YS4"
IDENTIFIANT="com.atelier-sam.coffre"
EXIGENCE='anchor apple generic and certificate leaf[subject.OU] = "YU42B35YS4" and identifier "com.atelier-sam.coffre"'
IDENTIFIANT_HOTE="com.atelier-sam.coffre.hote-natif"
EXIGENCE_HOTE='anchor apple generic and certificate leaf[subject.OU] = "YU42B35YS4" and identifier "com.atelier-sam.coffre.hote-natif"'
ORIGINE_EXTENSION="chrome-extension://cjhheajljcaondfpolbpfihgpbeaffib/"

echec() { printf '✗ %s\n' "$*" >&2; exit 1; }
etape() { printf '▸ %s\n' "$*"; }

REV="${1:-}"
[ -n "$REV" ] || { echo "usage : app/construire.sh <révision>" >&2; exit 2; }
ICI="$(cd "$(dirname "$0")" && pwd)"
DEPOT="$(git -C "$ICI" rev-parse --show-toplevel)"
SHA="$(git -C "$DEPOT" rev-parse --verify --quiet "$REV^{commit}")" || { echo "révision inconnue : $REV" >&2; exit 2; }
BASE_SORTIE="${COFFRE_APP_SORTIE:-$HOME/Library/Caches/coffre-app}"
SORTIE="$BASE_SORTIE/$SHA"
case "$SORTIE/" in "$DEPOT"/*) echo "la sortie ne peut pas être dans le dépôt : $SORTIE" >&2; exit 2 ;; esac

TMP="$(mktemp -d "${TMPDIR:-/tmp}/coffre-app.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT
etape "révision $SHA → instantané $TMP/src"
mkdir -p "$TMP/src"
git -C "$DEPOT" archive "$SHA" -- app cli lib/identite | tar -x -C "$TMP/src"
[ -f "$TMP/src/app/Package.swift" ] || echec "la révision $SHA ne contient pas app/"
[ ! -e "$TMP/src/.git" ] || echec "l'instantané contient un .git"

# L'identité par son EMPREINTE, et une seule : le nom contient une apostrophe, et deux certificats du
# même nom (renouvellement) rendraient le choix implicite.
EMPREINTES="$(security find-identity -v -p codesigning | awk -v n="\"$IDENTITE_NOM\"" 'index($0, n) { print $2 }')"
[ -n "$EMPREINTES" ] || echec "identité absente du trousseau : $IDENTITE_NOM"
[ "$(printf '%s\n' "$EMPREINTES" | wc -l | tr -d ' ')" = "1" ] || echec "plusieurs identités « $IDENTITE_NOM » : choisir"
EMPREINTE="$EMPREINTES"

etape "bancs de l'app sur l'instantané"
swift test --package-path "$TMP/src/app" --scratch-path "$TMP/build-bancs" >"$TMP/bancs.log" 2>&1 \
    || { grep -E "✘|error:" -A2 "$TMP/bancs.log" >&2; tail -5 "$TMP/bancs.log" >&2; echec "bancs rouges : rien n'est construit"; }
grep -E "^✔ Test run with [0-9]+ tests" "$TMP/bancs.log" || echec "bancs : bilan introuvable (aucun test joué ?)"

etape "construction release (app et hôte natif)"
for produit in Coffre coffre-hote-natif; do
    swift build -c release --package-path "$TMP/src/app" --scratch-path "$TMP/build" --product "$produit" >"$TMP/build-$produit.log" 2>&1 \
        || { tail -40 "$TMP/build-$produit.log" >&2; echec "construction en échec : $produit"; }
done
BINS="$(swift build -c release --package-path "$TMP/src/app" --scratch-path "$TMP/build" --show-bin-path)"
BIN="$BINS/Coffre"
BIN_HOTE="$BINS/coffre-hote-natif"
[ -x "$BIN" ] || echec "binaire absent : $BIN"
[ -x "$BIN_HOTE" ] || echec "binaire absent : $BIN_HOTE"
# Le code de banc (#if DEBUG) ne doit pas exister en production.
for b in "$BIN" "$BIN_HOTE"; do
    # « Coffre --captures » : la phrase d'usage du mode de captures (CapturesHorsEcran.swift, DEBUG). Pas le nom
    # du fichier : le nom de son .o reste dans la table de débogage du binaire même quand le code est absent
    # (faux positif du 27/11). RangementBancApp : le rangement d'autorité de banc de l'écran Appareils (ModeleApp, DEBUG).
    for trace in COFFRE_APP_DOUBLURE COFFRE_APP_BANC_SCENE VerificateurBanc RangementBancApp PairFactice ParentFactice "Coffre --captures"; do
        if grep -a -q "$trace" "$b"; then echec "$(basename "$b") contient « $trace » (code de banc)"; fi
    done
done
# L'hôte n'embarque ni la session ni l'interface : il ne relaie que des octets vers l'app.
for trace in SessionCoffre TamponVerrouille LanceurCLI SwiftUI; do
    if grep -a -q "$trace" "$BIN_HOTE"; then echec "l'hôte natif contient « $trace »"; fi
done

etape "assemblage du paquet"
APP="$TMP/paquet/Coffre.app"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources/coffre" "$APP/Contents/Helpers"
cp "$BIN" "$APP/Contents/MacOS/Coffre"
cp "$BIN_HOTE" "$APP/Contents/Helpers/coffre-hote-natif"
# La CLI de CETTE révision, tirée du dépôt lui-même (jamais de l'arbre de travail), sans bancs.
git -C "$DEPOT" archive "$SHA" -- cli lib/identite service/coffre_service ':(exclude)cli/tests' ':(exclude)lib/identite/tests' \
    | tar -x -C "$APP/Contents/Resources/coffre"
[ -f "$APP/Contents/Resources/coffre/cli/coffre" ] || echec "CLI absente du paquet"
[ -d "$APP/Contents/Resources/coffre/lib/identite/coffre_identite" ] || echec "lib/identite absente du paquet"
[ -f "$APP/Contents/Resources/coffre/service/coffre_service/metier.py" ] || echec "le moteur du mode « seul » est absent du paquet"
if find "$APP/Contents/Resources/coffre" \( -name tests -o -name __pycache__ -o -name '*.pyc' \) | grep -q .; then
    echec "bancs ou caches dans la CLI embarquée"
fi
# L'extension Chrome de CETTE révision, sans son banc : Chrome la charge depuis le paquet signé, elle suit donc l'app.
git -C "$DEPOT" archive "$SHA" -- extension ':(exclude)extension/banc' | tar -x -C "$APP/Contents/Resources"
mv "$APP/Contents/Resources/extension" "$APP/Contents/Resources/Coffre pour Chrome"
[ -f "$APP/Contents/Resources/Coffre pour Chrome/manifest.json" ] || echec "extension Chrome absente du paquet"
[ ! -e "$APP/Contents/Resources/Coffre pour Chrome/banc" ] || echec "banc de l'extension dans le paquet"
# age, age-keygen et le greffon de l'enclave : un Mac neuf n'a pas Homebrew. Archives épinglées (app/outils-age.txt), gardées
# en cache hors du dépôt ; age est rendu universel (arm64 + x86_64) comme le greffon.
OUTILS="$BASE_SORTIE/outils"
mkdir -p "$OUTILS" "$TMP/outils"
while read -r nom adresse empreinte; do
    case "$nom" in ''|'#'*) continue ;; esac
    archive="$OUTILS/$(basename "$adresse")"
    [ -f "$archive" ] || curl -fsSL --retry 3 -o "$archive.part" "$adresse" && { [ -f "$archive" ] || mv "$archive.part" "$archive"; } \
        || echec "téléchargement de $nom"
    [ "$(shasum -a 256 "$archive" | cut -d' ' -f1)" = "$empreinte" ] || echec "$nom : empreinte inattendue ($archive)"
    mkdir -p "$TMP/outils/$nom"
    case "$archive" in *.zip) unzip -q -o "$archive" -d "$TMP/outils/$nom" ;; *) tar -xzf "$archive" -C "$TMP/outils/$nom" ;; esac
done < "$TMP/src/app/outils-age.txt"
for b in age age-keygen; do
    lipo -create "$TMP/outils/age-arm64/age/$b" "$TMP/outils/age-amd64/age/$b" -output "$APP/Contents/Helpers/$b" || echec "lipo $b"
done
cp "$TMP/outils/age-plugin-se/age-plugin-se" "$APP/Contents/Helpers/age-plugin-se"
mkdir -p "$APP/Contents/Resources/Licences"
cp "$TMP/outils/age-arm64/age/LICENSE" "$APP/Contents/Resources/Licences/age.txt"
cp "$TMP/src/app/licences/age-plugin-se.txt" "$APP/Contents/Resources/Licences/age-plugin-se.txt"
for b in age age-keygen age-plugin-se; do
    [ "$(lipo -archs "$APP/Contents/Helpers/$b")" = "x86_64 arm64" ] || echec "$b n'est pas universel"
done
"$APP/Contents/Helpers/age" --version | grep -qx "v1.3.1" || echec "age embarqué : version inattendue"

# L'icône en calques (Icon Composer) de CETTE révision : macOS en tire lui-même les versions claire, sombre, transparente et teintée.
xcrun actool "$TMP/src/app/icone/AppIcon.icon" --compile "$APP/Contents/Resources" --app-icon AppIcon --platform macosx \
    --target-device mac --minimum-deployment-target 26.0 --output-partial-info-plist "$TMP/icone.plist" >/dev/null || echec "icône : actool"
[ -f "$APP/Contents/Resources/Assets.car" ] && [ -f "$APP/Contents/Resources/AppIcon.icns" ] || echec "icône absente du paquet"
NUMERO="$(git -C "$DEPOT" rev-list --count "$SHA")"
cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>Coffre</string>
  <key>CFBundleDisplayName</key><string>Coffre</string>
  <key>CFBundleIdentifier</key><string>$IDENTIFIANT</string>
  <key>CFBundleExecutable</key><string>Coffre</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundleIconName</key><string>AppIcon</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0.$NUMERO</string>
  <key>CFBundleVersion</key><string>$NUMERO</string>
  <key>CoffreRevision</key><string>$SHA</string>
  <key>LSMinimumSystemVersion</key><string>26.0</string>
  <key>LSApplicationCategoryType</key><string>public.app-category.utilities</string>
  <key>LSUIElement</key><false/>
  <key>NSSupportsAutomaticTermination</key><false/>
  <key>NSSupportsSuddenTermination</key><false/>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSPrincipalClass</key><string>NSApplication</string>
  <key>NSHumanReadableCopyright</key><string>L'Atelier de Sam</string>
</dict></plist>
PLIST
plutil -lint "$APP/Contents/Info.plist" >/dev/null || echec "Info.plist invalide"

etape "signature Developer ID ($EMPREINTE), runtime renforcé, sans droits — l'hôte, puis le paquet"
# Horodatée : sans horodatage sécurisé, la signature deviendrait invalide à l'expiration du certificat,
# et l'app refuserait alors toute ouverture de session.
# De l'intérieur vers l'extérieur : le paquet scelle l'hôte tel qu'il est signé (--deep ne signe pas).
HOTE="$APP/Contents/Helpers/coffre-hote-natif"
for b in age age-keygen age-plugin-se; do
    codesign --force --options runtime --timestamp --identifier "com.atelier-sam.coffre.$b" --sign "$EMPREINTE" "$APP/Contents/Helpers/$b" \
        || echec "signature de $b en échec"
done
codesign --force --options runtime --timestamp --identifier "$IDENTIFIANT_HOTE" --sign "$EMPREINTE" "$HOTE" \
    || echec "signature de l'hôte en échec (aucun repli ad hoc)"
codesign --force --options runtime --timestamp --identifier "$IDENTIFIANT" --sign "$EMPREINTE" "$APP" \
    || echec "signature en échec (aucun repli ad hoc)"

etape "vérifications"
codesign --verify --strict --deep --verbose=2 "$APP" || echec "codesign --verify --strict --deep"
codesign --verify --strict --test-requirement "=$EXIGENCE" "$APP" || echec "exigence non satisfaite : $EXIGENCE"
DETAILS="$(codesign -dvv "$APP" 2>&1)"
printf '%s\n' "$DETAILS" | grep -q "^Identifier=$IDENTIFIANT$" || echec "identifiant de signature"
printf '%s\n' "$DETAILS" | grep -q "^TeamIdentifier=$EQUIPE$" || echec "équipe de signature"
printf '%s\n' "$DETAILS" | grep -q "flags=0x10000(runtime)" || echec "runtime renforcé absent (ou autres drapeaux)"
printf '%s\n' "$DETAILS" | grep -q "^Authority=$IDENTITE_NOM$" || echec "autorité de signature"
printf '%s\n' "$DETAILS" | grep -q "^Timestamp=" || echec "horodatage sécurisé absent"
DROITS="$(codesign -d --entitlements - "$APP" 2>/dev/null || true)"
[ -z "$DROITS" ] || { printf '%s\n' "$DROITS" >&2; echec "des droits sont présents (attendu : aucun)"; }
printf '%s\n' "$DETAILS" | grep -E "^(Identifier|Format|CodeDirectory|Authority|Timestamp|TeamIdentifier)"
echo "  exigence désignée : $(codesign -d -r- "$APP" 2>&1 | sed -n 's/^designated => //p')"

# L'hôte : mêmes contrôles, sa propre exigence (celle que l'app impose à son pair).
codesign --verify --strict --verbose=2 "$HOTE" || echec "hôte : codesign --verify --strict"
codesign --verify --strict --test-requirement "=$EXIGENCE_HOTE" "$HOTE" || echec "hôte : exigence non satisfaite : $EXIGENCE_HOTE"
DETAILS_HOTE="$(codesign -dvv "$HOTE" 2>&1)"
printf '%s\n' "$DETAILS_HOTE" | grep -q "^Identifier=$IDENTIFIANT_HOTE$" || echec "hôte : identifiant de signature"
printf '%s\n' "$DETAILS_HOTE" | grep -q "^TeamIdentifier=$EQUIPE$" || echec "hôte : équipe de signature"
printf '%s\n' "$DETAILS_HOTE" | grep -q "flags=0x10000(runtime)" || echec "hôte : runtime renforcé absent (ou autres drapeaux)"
printf '%s\n' "$DETAILS_HOTE" | grep -q "^Authority=$IDENTITE_NOM$" || echec "hôte : autorité de signature"
printf '%s\n' "$DETAILS_HOTE" | grep -q "^Timestamp=" || echec "hôte : horodatage sécurisé absent"
DROITS_HOTE="$(codesign -d --entitlements - "$HOTE" 2>/dev/null || true)"
[ -z "$DROITS_HOTE" ] || { printf '%s\n' "$DROITS_HOTE" >&2; echec "hôte : des droits sont présents (attendu : aucun)"; }
printf '%s\n' "$DETAILS_HOTE" | grep -E "^(Identifier|CodeDirectory|TeamIdentifier)" | sed 's/^/  hôte : /'
echo "  hôte : droits : aucun ; exigence désignée : $(codesign -d -r- "$HOTE" 2>&1 | sed -n 's/^designated => //p')"

# L'auto-vérification de l'app, par le code même qui précède chaque ouverture de session : oui sur le
# paquet signé, NON sur une copie altérée (sinon la garde refuserait toujours, ou jamais).
VERDICT="$("$APP/Contents/MacOS/Coffre" --auto-verification)" || echec "auto-vérification du paquet signé : $VERDICT"
[ "$VERDICT" = "valide" ] || echec "auto-vérification inattendue : $VERDICT"
echo "  auto-vérification (paquet signé) : $VERDICT"
ALTERE="$TMP/altere/Coffre.app"
mkdir -p "$(dirname "$ALTERE")"
ditto "$APP" "$ALTERE"
printf '\n# altéré par construire.sh (témoin)\n' >> "$ALTERE/Contents/Resources/coffre/cli/coffre"
if VERDICT_ALTERE="$("$ALTERE/Contents/MacOS/Coffre" --auto-verification)"; then
    echec "une copie altérée est acceptée : $VERDICT_ALTERE"
fi
case "$VERDICT_ALTERE" in refusée*) ;; *) echec "copie altérée : verdict illisible : $VERDICT_ALTERE" ;; esac
echo "  auto-vérification (copie altérée) : $VERDICT_ALTERE"

etape "épreuve du pair (binaires signés, état temporaire)"
# Une trame de la messagerie native, et sa lecture (4 octets d'ordre natif + JSON).
trame() { /usr/bin/python3 -I -c 'import struct,sys; b=sys.argv[1].encode(); sys.stdout.buffer.write(struct.pack("=I",len(b))+b)' "$1"; }
lire_trame() {
    /usr/bin/python3 -I -c 'import struct,sys
d = sys.stdin.buffer.read()
n = struct.unpack("=I", d[:4])[0] if len(d) >= 4 else -1
sys.stdout.write(d[4:].decode("utf-8") if n == len(d) - 4 else "TRAME-INVALIDE(%d octets)" % len(d))'
}
borne() { perl -e 'alarm shift; exec @ARGV' "$@"; }
EPR="$TMP/epreuve"
mkdir -p "$EPR/etat" "$EPR/squat"
chmod 700 "$EPR/etat" "$EPR/squat"
ditto "$APP" "$EPR/Coffre.app"
HOTE_EPR="$EPR/Coffre.app/Contents/Helpers/coffre-hote-natif"
borne 90 "$EPR/Coffre.app/Contents/MacOS/Coffre" --epreuve-relais "$EPR/etat" --connexions 2 --secondes 60 >"$EPR/serveur.log" 2>&1 &
SERVEUR=$!
for _ in $(seq 1 100); do [ -S "$EPR/etat/app.sock" ] && break; sleep 0.1; done
[ -S "$EPR/etat/app.sock" ] || { cat "$EPR/serveur.log" >&2; echec "épreuve : l'app n'écoute pas"; }

# a. le VRAI hôte signé : accepté.
R1="$(trame '{"action":"epreuve-pair"}' | COFFRE_ETAT="$EPR/etat" borne 30 "$HOTE_EPR" "$ORIGINE_EXTENSION" | lire_trame)"
[ "$R1" = '{"epreuve":"pair accepté","ok":true}' ] || { cat "$EPR/serveur.log" >&2; echec "épreuve : le vrai hôte signé n'est pas accepté : $R1"; }
echo "  vrai hôte signé → $R1"
# b. le MÊME binaire, re-signé ad hoc au même chemin (seule la signature change) : refusé par l'app.
codesign --force --sign - --identifier "$IDENTIFIANT_HOTE" "$HOTE_EPR" 2>/dev/null || echec "épreuve : re-signature ad hoc"
R2="$(trame '{"action":"epreuve-pair"}' | COFFRE_ETAT="$EPR/etat" borne 30 "$HOTE_EPR" "$ORIGINE_EXTENSION" | lire_trame)"
case "$R2" in *'"ok":false'*) ;; *) cat "$EPR/serveur.log" >&2; echec "épreuve : une copie re-signée ad hoc est acceptée : $R2" ;; esac
echo "  copie ad hoc → $R2"
wait "$SERVEUR" || { cat "$EPR/serveur.log" >&2; echec "épreuve : l'app n'a pas vu ses deux connexions"; }
[ "$(grep -c '^VERDICT servi action=epreuve-pair ok=true$' "$EPR/serveur.log")" = 1 ] \
    || { cat "$EPR/serveur.log" >&2; echec "épreuve : verdict « servi » attendu une fois"; }
grep -q "^VERDICT refusé — .*$IDENTIFIANT_HOTE.*ne satisfait pas l'exigence" "$EPR/serveur.log" \
    || { cat "$EPR/serveur.log" >&2; echec "épreuve : la copie ad hoc n'est pas refusée PAR SA SIGNATURE"; }
grep '^VERDICT' "$EPR/serveur.log" | sed 's/^/  app : /'
# c. une socket tenue par un python3 à la place de l'app : le vrai hôte n'y écrit RIEN.
/usr/bin/python3 -I -c 'import socket,sys
s = socket.socket(socket.AF_UNIX); s.bind(sys.argv[1]); s.listen(1)
open(sys.argv[2], "w").write("pret")
c, _ = s.accept(); c.settimeout(3); n = 0
try:
    while True:
        d = c.recv(65536)
        if not d: break
        n += len(d)
except OSError:
    pass
print(n)' "$EPR/squat/app.sock" "$EPR/squat/pret" >"$EPR/squat/recu" &
SQUAT=$!
for _ in $(seq 1 100); do [ -f "$EPR/squat/pret" ] && break; sleep 0.1; done
R3="$(trame '{"action":"epreuve-pair"}' | COFFRE_ETAT="$EPR/squat" borne 30 "$HOTE" "$ORIGINE_EXTENSION" | lire_trame)"
wait "$SQUAT" || true
[ "$(cat "$EPR/squat/recu")" = "0" ] || echec "épreuve : l'hôte a écrit $(cat "$EPR/squat/recu") octets à un serveur python3"
case "$R3" in *"tenue par un autre programme"*) ;; *) echec "épreuve : refus du serveur illisible : $R3" ;; esac
echo "  socket tenue par python3 → 0 octet reçu ; $R3"

etape "dépôt : $SORTIE/Coffre.app"
mkdir -p "$SORTIE"
rm -rf "$SORTIE/Coffre.app"
ditto "$APP" "$SORTIE/Coffre.app"
codesign --verify --strict --deep "$SORTIE/Coffre.app" || echec "signature altérée après copie"
echo "✓ $SORTIE/Coffre.app"
