#!/bin/bash
# Joue l'extension sur un serveur (jamais sur le Mac) : détecteur, puis parcours dans Chromium. Captures dans le dossier donné.
# Usage : COFFRE_BANC_HOTE=<hôte ssh> extension/banc/jouer.sh [dossier des captures]
#   (CAS=… pour un seul parcours, THEME=light pour le clair, MAGASIN=1 pour les captures du Web Store)
# COFFRE_BANC_HOTE : l'hôte ssh qui a docker (obligatoire : aucun défaut ne désigne la machine de quelqu'un).
# COFFRE_BANC_DOSSIER : où l'hôte garde la copie de l'extension, playwright et les captures (un disque, pas un tmpfs).
set -euo pipefail
ici="$(cd "$(dirname "$0")/.." && pwd)"
sortie="${1:-${TMPDIR:-/tmp}/coffre-extension}"
hote="${COFFRE_BANC_HOTE:?COFFRE_BANC_HOTE manquant : l’hôte ssh (avec docker) qui joue le banc}"
loin="${COFFRE_BANC_DOSSIER:-/mnt/cache/appdata/coffre-bancs/extension}"
image=mcr.microsoft.com/playwright:v1.60.0-noble
mkdir -p "$sortie"
ssh "$hote" "mkdir -p $loin/src $loin/sortie $loin/p && rm -f $loin/sortie/*.png && test -d $loin/p/node_modules/playwright || docker run --rm -v $loin/p:/p -w /p $image npm i --no-audit --no-fund --silent playwright@1.60.0"
rsync -a --delete "$ici/" "$hote:$loin/src/"
code=0
ssh "$hote" "docker run --rm --init --cpus 4 -m 3g --shm-size 512m --network none -e CAS='${CAS:-}' -e THEME='${THEME:-dark}' -e MAGASIN='${MAGASIN:-}' \
  -v $loin/src:/e:ro -v $loin/p:/p:ro -v $loin/sortie:/sortie $image bash -c 'node --test --test-reporter=dot /e/banc/detecteur.test.mjs && node /e/banc/parcours.mjs'" || code=$?
rsync -a "$hote:$loin/sortie/" "$sortie/"
exit $code
