#!/bin/bash
# installer-hote-chrome.sh — LA BASCULE : fait pointer le manifeste de messagerie native de Chrome
# (com.atelier.coffre) vers l'hôte SIGNÉ de Coffre.app, au lieu de l'hôte Python.
#
#   app/installer-hote-chrome.sh [--paquet /Applications/Coffre.app] [--dossier <NativeMessagingHosts>] [--essai]
#
#   1. l'hôte du paquet doit être signé comme l'app l'exige (docs/SESSION.md § 4) — sinon l'app le
#      refuserait et chaque capture échouerait : on ne bascule pas vers un hôte refusé ;
#   2. le manifeste ACTUEL, s'il existe, doit avoir les MÊMES `allowed_origins` que le gabarit : la bascule
#      change QUI répond, jamais QUI peut appeler ;
#   3. l'ancien est gardé sous `<manifeste>.avant-<horodatage>` (retour arrière : le remettre) ;
#   4. le nouveau est écrit à côté puis renommé (jamais un manifeste à moitié écrit), 0644.
#
# `--essai` montre le manifeste qui serait écrit, sans rien écrire. Rien d'autre n'est touché : ni
# l'extension, ni Chrome (qui relit le manifeste au prochain message), ni le coffre.
set -euo pipefail

ICI="$(cd "$(dirname "$0")" && pwd)"
GABARIT="$ICI/chrome/com.atelier.coffre.json.gabarit"
NOM="com.atelier.coffre"
EXIGENCE='anchor apple generic and certificate leaf[subject.OU] = "YU42B35YS4" and identifier "com.atelier-sam.coffre.hote-natif"'
PAQUET="/Applications/Coffre.app"
DOSSIER="$HOME/Library/Application Support/Google/Chrome/NativeMessagingHosts"
ESSAI=0

echec() { printf '✗ %s\n' "$*" >&2; exit 1; }

while [ $# -gt 0 ]; do
    case "$1" in
        --paquet) PAQUET="${2:?--paquet attend un chemin}"; shift 2 ;;
        --dossier) DOSSIER="${2:?--dossier attend un chemin}"; shift 2 ;;
        --essai) ESSAI=1; shift ;;
        *) echo "usage : $0 [--paquet <Coffre.app>] [--dossier <NativeMessagingHosts>] [--essai]" >&2; exit 2 ;;
    esac
done

HOTE="$PAQUET/Contents/Helpers/coffre-hote-natif"
MANIFESTE="$DOSSIER/$NOM.json"
[ -f "$GABARIT" ] || echec "gabarit absent : $GABARIT"
[ -x "$HOTE" ] || echec "hôte absent ou non exécutable : $HOTE"
case "$HOTE" in *'"'*|*'\'*|*'|'*|*'&'*) echec "chemin de l'hôte inattendu (guillemet, barre oblique inverse, | ou &) : $HOTE" ;; esac

# 1. L'hôte, signé comme l'app l'exige (et le paquet entier intact).
codesign --verify --strict "$HOTE" || echec "signature de l'hôte invalide : $HOTE"
codesign --verify --strict --test-requirement "=$EXIGENCE" "$HOTE" || echec "l'hôte ne satisfait pas l'exigence de l'app"
codesign --verify --strict --deep "$PAQUET" || echec "paquet altéré : $PAQUET"

NOUVEAU="$(sed "s|@CHEMIN_HOTE@|$HOTE|" "$GABARIT")"
/usr/bin/python3 -I -c 'import json,sys; d=json.loads(sys.argv[1]); assert d["name"]==sys.argv[2] and d["type"]=="stdio" and d["path"].startswith("/")' \
    "$NOUVEAU" "$NOM" || echec "manifeste produit invalide"

# 2. Les mêmes origines que l'actuel.
if [ -f "$MANIFESTE" ]; then
    /usr/bin/python3 -I -c 'import json,sys
a = json.load(open(sys.argv[1]))["allowed_origins"]
n = json.loads(sys.argv[2])["allowed_origins"]
sys.exit(0 if sorted(a) == sorted(n) else 1)' "$MANIFESTE" "$NOUVEAU" \
        || echec "allowed_origins du manifeste actuel ≠ gabarit : la bascule ne change pas QUI peut appeler — trancher d'abord"
fi

if [ "$ESSAI" = 1 ]; then
    echo "── essai : manifeste qui serait écrit dans $MANIFESTE"
    printf '%s\n' "$NOUVEAU"
    [ -f "$MANIFESTE" ] && echo "── l'actuel serait gardé sous $MANIFESTE.avant-<horodatage>"
    exit 0
fi

# 3. et 4. Garder l'ancien, écrire le nouveau d'un coup.
mkdir -p "$DOSSIER"
if [ -f "$MANIFESTE" ]; then
    GARDE="$MANIFESTE.avant-$(date +%Y%m%d-%H%M%S)"
    cp -p "$MANIFESTE" "$GARDE"
    echo "✓ ancien manifeste gardé : $GARDE"
fi
TMP="$(mktemp "$DOSSIER/.$NOM.XXXXXX")"
printf '%s\n' "$NOUVEAU" > "$TMP"
chmod 644 "$TMP"
mv -f "$TMP" "$MANIFESTE"
echo "✓ $MANIFESTE → $HOTE"
echo "  retour arrière : remettre le fichier .avant-* (Chrome relit le manifeste au message suivant)"
