#!/usr/bin/env bash
# ═══════════════════════════════════════════════════════════════════════════════════════
# deployer-hote.sh — déployer le service du coffre sur le serveur, depuis UN commit.
#
#   deploy/deployer-hote.sh [--essai] [--premier-deploiement] <empreinte du commit, 40 hex>
#
# Il tourne SUR L'HÔTE, depuis l'extraction `git archive` du commit ; scripts/deployer.sh (sur le
# Mac) l'extrait et l'appelle. Repris du patron d'un autre projet du propriétaire (troisième
# copie du patron), ADAPTÉ :
#
#   0. l'extraction est celle du commit demandé (.empreinte), le verrou est pris ;
#   1. PORTE DE L'HÔTE (porte-hote.sh + marge-hote vendorisé : charge, mémoire, créneau 02-06,
#      relevé illisible ⇒ refus) — code 75, rien n'est touché ;
#   2. le conteneur en service : il doit exister (sauf --premier-deploiement, où il ne doit PAS
#      exister) — son image et sa révision sont le chemin de retour ;
#   3. la configuration candidate : `docker compose config` (variables exigées), et SES
#      INVARIANTS, vérifiés sur la configuration RÉSOLUE, pas sur le texte : image = le commit,
#      conteneur `coffre`, AUCUN port, AUCUN réseau (`network_mode: none`), init, racine en
#      lecture seule, utilisateur 20611, aucun docker.sock ; les dossiers de l'hôte présents,
#      au bon propriétaire ; le portier, le crochet et la sonde candidats lisibles par bash, le
#      portier refusant `git-receive-pack` (77) ; le synchroniseur et le guichet d'enrôlement
#      lisibles par python3, le guichet refusant une session interactive (77) ;
#      ── `--essai` s'arrête ici : il a tout vérifié, il n'a rien écrit ni construit ──
#   4. l'image en service reçoit l'étiquette `coffre:retour-<horodatage>` AVANT tout geste ;
#   5. CONSTRUCTION depuis l'extraction (`docker build -f deploy/Dockerfile`), étiquette = le
#      commit, révision posée et relue ; ratée ⇒ code 2, production INTACTE ;
#   6. le CANDIDAT RELIT le dépôt en service (`docker run --rm … verifier`, dépôt monté en
#      lecture seule, sans réseau) : une image qui ne sait pas lire l'état de la production ne
#      remplace pas celle qui le sait — code 4, production intacte. Au premier déploiement, le
#      candidat INITIALISE d'abord le dépôt (idempotent, jamais sur un dossier étranger) ;
#   7. PORTE DE L'HÔTE rejouée juste avant de toucher au conteneur ;
#   8. BASCULE SANS SUPPRESSION : l'ancien conteneur est ARRÊTÉ puis RENOMMÉ
#      `coffre-avant-<horodatage>` (jamais `docker rm`, jamais `--force-recreate`, jamais
#      `--remove-orphans` : règle de l'utilisateur), puis le neuf est créé par le compose DU COMMIT, sous un
#      projet PROPRE à cette tentative (`coffre-<sha12>-<horodatage>`) — compose ne voit donc ni
#      l'ancien ni un candidat refusé, et ne peut pas les « recréer » (c'est-à-dire les supprimer) ;
#   9. SANTÉ, N fois de suite : le conteneur tourne, sans redémarrage, sur l'image du commit
#      (label de révision) ; `coffre-service sonde` DANS le conteneur ; `/sante` rend {"ok":true}
#      par le socket depuis L'HÔTE (le chemin même du portier) ; `upload-pack` servi par le
#      portier candidat, à un appareil actif (le « dubious ownership » de git se voit ICI, pas au
#      premier fetch), et son refus d'un appareil INCONNU ;
#  10. sinon RETOUR : le neuf est arrêté et renommé `coffre-refuse-<horodatage>`, l'ancien
#      reprend son nom et redémarre — SA configuration à lui, intacte ; sa santé est vérifiée ;
#  11. seulement ALORS le portier, le crochet, la sonde de Kuma, le synchroniseur et le guichet
#      d'enrôlement sont posés dans
#      /boot/config/coffre (le précédent gardé en `.precedent`), et la PROGRAMMATION
#      (deploy/cron/*.cron) dans /boot/config/plugins/dynamix, relue par update_cron puis
#      cherchée ligne à ligne dans la table effective : un retour n'a jamais à les défaire.
#      Le synchroniseur posé est éprouvé en LECTURE SEULE (`--verifier`) : dormant tant que le dépôt
#      n'a pas de registre signé ; il ne crée le bloc coffre d'authorized_keys qu'avec `--migrer`.
#      Le guichet posé est éprouvé de même (`autorites`, lecture seule) : fermé tant que le dépôt
#      ne porte pas de chaîne d'autorités. Aucune clé ssh n'y mène tant que la cérémonie ne l'a pas posée.
#
# Codes : 0 déployé et sain · 2 construction ratée (production intacte) · 3 déployé puis
# REVENU (l'ancien sert) · 4 configuration ou candidat refusé (production intacte) · 5 RETOUR
# ÉCHOUÉ ou premier déploiement en échec (intervention) · 6 préconditions · 64 usage ou réglage
# · 75 porte de l'hôte (production intacte).
#
# Un script qui continue seul si la session ssh se ferme : c'est voulu (il lit lui-même la
# preuve et revient seul en arrière) ; son journal durable dit ce qu'il a fait.
#
# Réglages (production par défaut ; les bancs les remplacent) : COFFRE_RACINE,
# COFFRE_CONTENEUR, COFFRE_IMAGE, COFFRE_PORTIER_DEST, COFFRE_CRON_DEST, COFFRE_MAJ_CRON,
# COFFRE_CRON_EFFECTIF, COFFRE_JOURNAUX, COFFRE_VERROU,
# COFFRE_UID, COFFRE_GID (propriétaire des dossiers de l'hôte ; l'uid de l'IMAGE, lui, est fixé),
# COFFRE_DELAI_SANTE (s), COFFRE_PAS_SANTE (s), COFFRE_SANTE_CONSECUTIVES,
# COFFRE_PROC, COFFRE_HOTE=force (passe la porte, TRACÉ), et ceux de la porte
# (COFFRE_HOTE_CHARGE_MAX, _MEMOIRE_MIN, _CRENEAU).
# Compatible bash 3.2 (le Mac, où jouent ses bancs) et bash 5 (le serveur).
# ═══════════════════════════════════════════════════════════════════════════════════════
set -uo pipefail

usage() { echo "usage : deployer-hote.sh [--essai] [--premier-deploiement] <empreinte du commit, 40 hex>" >&2; exit 64; }
ESSAI=0; PREMIER=0; SHA=""
while [ $# -gt 0 ]; do
  case "$1" in
    --essai) ESSAI=1; shift ;;
    --premier-deploiement) PREMIER=1; shift ;;
    -h|--help) sed -n '2,60p' "$0"; exit 0 ;;
    -*) echo "option inconnue : $1" >&2; usage ;;
    *) [ -z "$SHA" ] || usage; SHA="$1"; shift ;;
  esac
done
[[ "$SHA" =~ ^[0-9a-f]{40}$ ]] || { echo "empreinte invalide : « $SHA » (40 caractères hexadécimaux)" >&2; usage; }
COURT="${SHA:0:12}"

ICI="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RACINE_EXTRACTION="$(cd "$ICI/.." && pwd)"
# shellcheck source=porte-hote.sh
. "$ICI/porte-hote.sh"

RACINE="${COFFRE_RACINE:-/mnt/cache/appdata/coffre}"
CONTENEUR="${COFFRE_CONTENEUR:-coffre}"
DEPOT_IMAGE="${COFFRE_IMAGE:-coffre}"
PORTIER_DEST="${COFFRE_PORTIER_DEST:-/boot/config/coffre}"
CRON_DEST="${COFFRE_CRON_DEST:-/boot/config/plugins/dynamix}"   # update_cron y lit les *.cron
MAJ_CRON="${COFFRE_MAJ_CRON:-/usr/local/sbin/update_cron}"
CRON_EFFECTIF="${COFFRE_CRON_EFFECTIF:-/etc/cron.d/root}"      # la table que crond lit vraiment
VERROU="${COFFRE_VERROU:-/tmp/coffre-deployer.verrou}"
UID_SERVICE="${COFFRE_UID:-20611}"      # propriétaire des dossiers de l'hôte
GID_SERVICE="${COFFRE_GID:-$UID_SERVICE}"
UID_IMAGE=20611                          # l'utilisateur de l'IMAGE (deploy/Dockerfile) : pas un réglage
DELAI_SANTE="${COFFRE_DELAI_SANTE:-60}"
PAS_SANTE="${COFFRE_PAS_SANTE:-2}"
CONSECUTIVES="${COFFRE_SANTE_CONSECUTIVES:-3}"
HOTE_FORCE="${COFFRE_HOTE:-}"
if [ "$ESSAI" = 1 ]; then JOURNAUX="${COFFRE_JOURNAUX:-${TMPDIR:-/tmp}/coffre-essais}"
else JOURNAUX="${COFFRE_JOURNAUX:-/mnt/cache/appdata/coffre-deploiements/journaux}"; fi

case "$HOTE_FORCE" in ""|force) ;; *) echo "COFFRE_HOTE ne connaît que « force » (lu : « $HOTE_FORCE »)" >&2; exit 64 ;; esac
for n in DELAI_SANTE CONSECUTIVES UID_SERVICE GID_SERVICE; do
  eval "v=\$$n"
  [[ "$v" =~ ^[0-9]+$ ]] && [ "$v" -gt 0 ] || { echo "COFFRE_${n} : un entier positif (lu : « $v »)" >&2; exit 64; }
done
[[ "$PAS_SANTE" =~ ^[0-9]+([.][0-9]+)?$ ]] || { echo "COFFRE_PAS_SANTE : un nombre (lu : « $PAS_SANTE »)" >&2; exit 64; }
reglages_hote_valides || exit $?

HORODATAGE="$(date +%Y%m%d-%H%M%S)"
RETOUR="$DEPOT_IMAGE:retour-$HORODATAGE"
CANDIDAT="$DEPOT_IMAGE:$SHA"
# Un projet compose UNIQUE par tentative : redéployer le même commit après un retour ne doit pas
# laisser compose retrouver (et redémarrer, ou recréer) le candidat refusé par ses labels.
PROJET="coffre-$COURT-$HORODATAGE"
AVANT="$CONTENEUR-avant-$HORODATAGE"
REFUSE="$CONTENEUR-refuse-$HORODATAGE"
SOCKET_HOTE="$RACINE/run/api.sock"
TRAVAIL="$(mktemp -d "${TMPDIR:-/tmp}/coffre-deployer.XXXXXX")" || { echo "dossier temporaire impossible" >&2; exit 6; }

mkdir -p "$JOURNAUX" || { echo "journal impossible dans $JOURNAUX" >&2; exit 6; }
JOURNAL="$JOURNAUX/$HORODATAGE-$COURT$([ "$ESSAI" = 1 ] && echo -essai).log"
exec > >(tee -a "$JOURNAL") 2>&1

etape()   { printf '\n── %s\n' "$*"; }
ok()      { printf '  ✓ %s\n' "$*"; }
note()    { printf '  · %s\n' "$*"; }
avertir() { printf '  ⚠ %s\n' "$*"; }
VERROU_PRIS=0
nettoyer() { [ "$VERROU_PRIS" = 1 ] && rm -rf "$VERROU"; rm -rf "$TRAVAIL"; }
trap nettoyer EXIT
sortir() { local code="$1"; shift; printf '\n✗ %s\n  (code %s · journal : %s)\n' "$*" "$code" "$JOURNAL"; exit "$code"; }

echo "déploiement du coffre · commit $SHA · $([ "$ESSAI" = 1 ] && echo ESSAI || echo RÉEL)$([ "$PREMIER" = 1 ] && echo ' · PREMIER') · $(date '+%Y-%m-%d %H:%M:%S %Z')"

# ── 0. L'extraction et le verrou ───────────────────────────────────────────────────────
etape "0 — extraction et verrou"
[ "$(cat "$RACINE_EXTRACTION/.empreinte" 2>/dev/null)" = "$SHA" ] \
  || sortir 6 "$RACINE_EXTRACTION n'est pas l'extraction du commit $SHA (.empreinte absente ou différente) : scripts/deployer.sh l'écrit"
for f in deploy/Dockerfile deploy/docker-compose.yml deploy/porte-hote.sh deploy/portier deploy/crochet-borgmatic \
         deploy/sonde-kuma deploy/synchroniseur deploy/enrolement deploy/cron/coffre-sauvegarde.cron deploy/cron/coffre-sonde.cron deploy/cron/coffre-synchroniseur.cron \
         deploy/marge-hote/marge.awk deploy/marge-hote/creneau.awk service/requirements.txt service/coffre_service/__main__.py; do
  [ -r "$RACINE_EXTRACTION/$f" ] || sortir 6 "$f absent de l'extraction $RACINE_EXTRACTION"
done
ok "extraction de $COURT : $RACINE_EXTRACTION"
if mkdir "$VERROU" 2>/dev/null; then
  VERROU_PRIS=1; echo $$ > "$VERROU/pid"
else
  AUTRE="$(cat "$VERROU/pid" 2>/dev/null)"
  if [ -n "$AUTRE" ] && kill -0 "$AUTRE" 2>/dev/null; then
    sortir 6 "un autre déploiement tourne (PID $AUTRE, verrou $VERROU) — un seul à la fois"
  fi
  rm -rf "$VERROU"
  mkdir "$VERROU" 2>/dev/null || sortir 6 "verrou $VERROU impossible à prendre"
  VERROU_PRIS=1; echo $$ > "$VERROU/pid"
  avertir "verrou périmé repris (PID ${AUTRE:-inconnu}, plus vivant)"
fi
ok "verrou pris ($VERROU)"

# ── La porte de l'hôte : mesurée ICI (lecture seule de /proc et de l'horloge) ─────────────
mesurer_hote() {
  local p="${COFFRE_PROC:-/proc}"
  printf 'coeurs %s\n' "$(grep -c '^processor' "$p/cpuinfo" 2>/dev/null)"
  printf 'charge %s\n' "$(cut -d' ' -f1 "$p/loadavg" 2>/dev/null)"
  awk '$1 == "MemTotal:" || $1 == "MemAvailable:" || $1 == "SwapTotal:" || $1 == "SwapFree:" { sub(/:$/, "", $1); print $1, $2 }' "$p/meminfo" 2>/dev/null
  printf 'heure %s\n' "$(date +%H:%M)"
}
porte() {  # $1 = le moment ; $2 = ce qui est vrai à ce moment, et le geste de reprise
  local releve verdict v valeurs raisons
  releve="$(mesurer_hote)"
  verdict="$(printf '%s\n' "$releve" | juger_hote)"; v=$?
  valeurs="$(printf '%s\n' "$verdict" | sed -n 's/^VALEURS //p')"
  raisons="$(printf '%s\n' "$verdict" | sed -n 's/^RAISON //p' | awk 'NR > 1 { printf " ; " } { printf "%s", $0 }')"
  if [ "$v" = 0 ]; then ok "le serveur peut encaisser ($1) : $valeurs"; return 0; fi
  if [ "$HOTE_FORCE" = force ]; then
    avertir "porte de l'hôte CONTOURNÉE ($1, COFFRE_HOTE=force) — $raisons — relevé : $valeurs"
    return 0
  fi
  sortir 75 "le serveur ne peut pas encaisser le déploiement ($1) : $raisons.
  Relevé : $valeurs.
  $2"
}

etape "1 — porte de l'hôte (préconditions)"
porte "préconditions" "Rien n'a été touché. Relancer quand l'hôte le permet — ou COFFRE_HOTE=force (tracé)."

# ── 2. Le conteneur en service : le chemin de retour ────────────────────────────────────
etape "2 — conteneur en service"
ETAT="$(docker inspect "$CONTENEUR" --format '{{json .}}' 2>/dev/null)"
if [ "$PREMIER" = 1 ]; then
  [ -z "$ETAT" ] || sortir 6 "--premier-deploiement alors qu'un conteneur « $CONTENEUR » existe : ce n'est pas un premier déploiement"
  I0=""; R0=""; REV0=""
  ok "aucun conteneur « $CONTENEUR » : premier déploiement (aucun chemin de retour : un échec s'arrête, sans rien supprimer)"
else
  [ -n "$ETAT" ] || sortir 6 "conteneur « $CONTENEUR » introuvable : sans lui, aucun chemin de retour (premier déploiement ? --premier-deploiement)"
  I0="$(jq -r '.Image // ""' <<<"$ETAT")"
  R0="$(jq -r '.Config.Image // ""' <<<"$ETAT")"
  REV0="$(jq -r '.Config.Labels["org.opencontainers.image.revision"] // ""' <<<"$ETAT")"
  EN_MARCHE="$(jq -r '.State.Running // false' <<<"$ETAT")"
  [[ "$I0" =~ ^sha256:[0-9a-f]{64}$ ]] || sortir 6 "image du conteneur en service illisible (« $I0 »)"
  ok "en service : image ${I0:7:12}… (« $R0 »), révision « ${REV0:-inconnue} », en marche : $EN_MARCHE"
  [ "$REV0" != "$SHA" ] || avertir "le conteneur en service porte DÉJÀ la révision $COURT : redéploiement"
fi

# ── 3. La configuration candidate ──────────────────────────────────────────────────────
etape "3 — configuration candidate"
DOSSIERS_SERVICE="depot.git run journal sauvegarde"
if [ "$PREMIER" = 1 ]; then
  for d in $DOSSIERS_SERVICE config; do
    [ -e "$RACINE/$d" ] && note "$RACINE/$d existe déjà (gardé tel quel)" || note "créerait $RACINE/$d"
  done
fi
if [ "$PREMIER" = 1 ] && [ "$ESSAI" = 0 ]; then
  install -d -m 0755 "$RACINE" || sortir 6 "impossible de créer $RACINE"
  for d in $DOSSIERS_SERVICE; do
    [ -e "$RACINE/$d" ] || install -d -m 0700 -o "$UID_SERVICE" -g "$GID_SERVICE" "$RACINE/$d" \
      || sortir 6 "impossible de créer $RACINE/$d"
  done
  [ -e "$RACINE/config" ] || install -d -m 0755 "$RACINE/config" || sortir 6 "impossible de créer $RACINE/config"
  if [ ! -e "$RACINE/config/appareils.json" ]; then
    # Aucun appareil : fermé par défaut (403 partout). La cérémonie y ajoute le Mac.
    printf '{"appareils": {}}\n' > "$RACINE/config/appareils.json" && chmod 0644 "$RACINE/config/appareils.json" \
      || sortir 6 "impossible d'écrire $RACINE/config/appareils.json"
  fi
  ok "dossiers de l'hôte en place sous $RACINE"
fi
if [ "$ESSAI" = 0 ] || [ "$PREMIER" = 0 ]; then
  # appareils.json appartient à root (le service ne peut pas s'accorder un appareil) : il doit
  # rester LISIBLE par l'uid du service — sinon le service refuse de démarrer. Root, lui, lit tout :
  # `-r` ne prouverait rien ici, on lit les droits.
  lisible_par_le_service() {  # $1 = chemin ; $2 = le bit « autres » exigé (4 lecture, 1 traversée)
    local droits proprietaire
    droits="$(stat -c '%a' "$1" 2>/dev/null || stat -f '%Lp' "$1" 2>/dev/null)" || return 1
    proprietaire="$(stat -c '%u' "$1" 2>/dev/null || stat -f '%u' "$1" 2>/dev/null)" || return 1
    [ "$proprietaire" = "$UID_SERVICE" ] || [ $(( 0$droits & $2 )) -ne 0 ]
  }
  [ -f "$RACINE/config/appareils.json" ] && lisible_par_le_service "$RACINE/config" 1 \
    && lisible_par_le_service "$RACINE/config/appareils.json" 4 \
    || sortir 4 "$RACINE/config/appareils.json absent ou illisible par l'uid $UID_SERVICE (attendu : root 0644 dans un dossier 0755) : le service refuserait de démarrer"
  for d in $DOSSIERS_SERVICE; do
    [ -d "$RACINE/$d" ] || sortir 4 "dossier $RACINE/$d absent — docker ne le créera pas (montage long) et on ne le crée qu'au premier déploiement"
    PROP="$(stat -c '%u' "$RACINE/$d" 2>/dev/null || stat -f '%u' "$RACINE/$d")"
    [ "$PROP" = "$UID_SERVICE" ] || sortir 4 "$RACINE/$d appartient à l'uid $PROP, pas à $UID_SERVICE : le service n'y écrirait pas (l'outil de permissions du serveur ?)"
  done
  ok "dossiers de l'hôte présents, au propriétaire $UID_SERVICE ; appareils.json lisible par le service"
fi

compose_neuf() { COFFRE_TAG="$SHA" COFFRE_RACINE="$RACINE" docker compose -p "$PROJET" -f "$RACINE_EXTRACTION/deploy/docker-compose.yml" "$@"; }
if ! compose_neuf config --format json > "$TRAVAIL/config.json" 2> "$TRAVAIL/config.err"; then
  sortir 4 "configuration refusée par compose — production intacte :
$(sed 's/^/    /' "$TRAVAIL/config.err")"
fi
# Les invariants, sur la configuration RÉSOLUE : ce que compose créerait vraiment.
ECARTS="$(jq -r --arg img "$CANDIDAT" --arg nom "$CONTENEUR" --arg uid "$UID_IMAGE:$UID_IMAGE" '
  .services.coffre as $s
  | [ (if $s == null then "service « coffre » absent" else empty end),
      (if $s.image != $img then "image « \($s.image) » au lieu de « \($img) »" else empty end),
      (if $s.container_name != $nom then "conteneur « \($s.container_name) » au lieu de « \($nom) »" else empty end),
      (if (($s.ports // []) | length) > 0 then "des ports sont publiés" else empty end),
      (if ($s.network_mode // "") != "none" then "network_mode « \($s.network_mode) » au lieu de « none »" else empty end),
      (if ($s.init // false) != true then "init absent" else empty end),
      (if ($s.read_only // false) != true then "racine inscriptible (read_only absent)" else empty end),
      (if ($s.user // "") != $uid then "utilisateur « \($s.user) » au lieu de « \($uid) »" else empty end),
      (if ($s.privileged // false) then "conteneur privilégié" else empty end),
      (if ([($s.volumes // [])[] | select((.source // "") | test("docker\\.sock"))] | length) > 0 then "docker.sock monté" else empty end),
      (if ($s.restart // "") != "unless-stopped" then "restart « \($s.restart) »" else empty end)
    ] | .[]' "$TRAVAIL/config.json")"
[ -z "$ECARTS" ] || sortir 4 "le compose du commit viole les invariants du coffre — production intacte :
$(printf '%s\n' "$ECARTS" | sed 's/^/    /')"
MANQUANTES=""
while IFS= read -r source; do
  [ -z "$source" ] && continue
  [ -e "$source" ] || MANQUANTES="$MANQUANTES $source"
done < <(jq -r '.services.coffre.volumes[]? | select(.type == "bind") | .source' "$TRAVAIL/config.json")
if [ -n "$MANQUANTES" ] && ! { [ "$ESSAI" = 1 ] && [ "$PREMIER" = 1 ]; }; then
  sortir 4 "sources de montage absentes sur l'hôte :$MANQUANTES"
fi
ok "compose valide : image $CANDIDAT, aucun port, aucun réseau, init, lecture seule, uid $UID_IMAGE"

for f in portier crochet-borgmatic sonde-kuma porte-hote.sh deployer-hote.sh; do
  bash -n "$RACINE_EXTRACTION/deploy/$f" || sortir 4 "deploy/$f : bash refuse sa syntaxe"
done
# Le synchroniseur et le guichet sont du Python (3.11 sur l'hôte) : leur syntaxe se lit SANS les exécuter ni
# écrire de .pyc.
for f in synchroniseur enrolement; do
  python3 -I -c 'import ast, sys; ast.parse(open(sys.argv[1], encoding="utf-8").read())' "$RACINE_EXTRACTION/deploy/$f" 2> "$TRAVAIL/$f-syntaxe.err" \
    || sortir 4 "deploy/$f : python3 refuse sa syntaxe ($(head -c 200 "$TRAVAIL/$f-syntaxe.err"))"
done
# Le guichet candidat refuse une session sans commande (une clé d'enrôlement n'ouvre jamais un shell) : 77, et il
# n'écrit rien pour le dire (le refus vient avant tout accès au spool).
env -u SSH_ORIGINAL_COMMAND COFFRE_ENROLEMENT_RACINE="$RACINE" \
  python3 -I "$RACINE_EXTRACTION/deploy/enrolement" guichet < /dev/null > /dev/null 2>&1
[ $? = 77 ] || sortir 4 "le guichet d'enrôlement candidat n'a pas refusé une session interactive par 77 : il ne sera pas posé"
SSH_ORIGINAL_COMMAND="git-receive-pack '/coffre/depot.git'" COFFRE_PORTIER_RACINE="$RACINE" \
  bash "$RACINE_EXTRACTION/deploy/portier" deploiement < /dev/null > /dev/null 2>&1
[ $? = 77 ] || sortir 4 "le portier candidat n'a pas refusé git-receive-pack par 77 : il ne sera pas posé"
ok "portier candidat : syntaxe, et écriture git directe refusée (77)"

if [ "$ESSAI" = 1 ]; then
  etape "ESSAI — rien n'a été écrit, construit ni recréé"
  note "construirait $CANDIDAT depuis $RACINE_EXTRACTION (REVISION=$SHA)"
  if [ "$PREMIER" = 1 ]; then
    note "créerait les dossiers de $RACINE, initialiserait le dépôt, créerait « $CONTENEUR » (projet $PROJET)"
  else
    note "étiquetterait l'image en service ${I0:7:12}… en $RETOUR"
    note "ferait relire le dépôt en service par le candidat, puis arrêterait « $CONTENEUR » et le RENOMMERAIT $AVANT"
    note "créerait le neuf (projet $PROJET) ; en cas d'échec : neuf → $REFUSE, $AVANT → $CONTENEUR, redémarré"
  fi
  note "poserait ensuite portier, crochet, sonde, synchroniseur et guichet d'enrôlement dans $PORTIER_DEST (les précédents en .precedent),"
  note "et la programmation ($(cd "$RACINE_EXTRACTION/deploy/cron" && echo *.cron)) dans $CRON_DEST"
  printf '\n✓ essai : tout est prêt pour déployer %s (journal : %s)\n' "$COURT" "$JOURNAL"
  exit 0
fi

# ── 4. L'étiquette de retour, AVANT tout geste ─────────────────────────────────────────
if [ "$PREMIER" = 0 ]; then
  etape "4 — étiquette de retour"
  docker tag "$I0" "$RETOUR" || sortir 6 "étiquette de retour impossible sur ${I0:7:12}… — rien n'a été touché"
  ok "$RETOUR = ${I0:7:12}… (l'image en service)"
fi

# ── 5. La construction, depuis l'extraction du commit ──────────────────────────────────
etape "5 — construction de $CANDIDAT"
CONSTRUCTION="$JOURNAUX/$HORODATAGE-$COURT-construction.log"
DEBUT=$(date +%s)
if ! docker build --progress=plain -f "$RACINE_EXTRACTION/deploy/Dockerfile" -t "$CANDIDAT" \
      --build-arg "REVISION=$SHA" --label "org.opencontainers.image.created=$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
      "$RACINE_EXTRACTION" > "$CONSTRUCTION" 2>&1; then
  tail -n 25 "$CONSTRUCTION" | sed 's/^/    /'
  sortir 2 "construction ratée — production INTACTE (aucun conteneur touché). Journal de construction : $CONSTRUCTION"
fi
REV_IMAGE="$(docker image inspect "$CANDIDAT" --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' 2>/dev/null)"
[ "$REV_IMAGE" = "$SHA" ] || sortir 2 "l'image construite dit la révision « $REV_IMAGE », pas $SHA — production intacte"
ok "construite en $(( $(date +%s) - DEBUT )) s, révision $COURT (journal : $CONSTRUCTION)"

# ── 6. Le candidat relit (ou, la première fois, initialise) le dépôt ───────────────────
etape "6 — le candidat face au dépôt"
lancer_candidat() {  # $1 = mode de montage du dépôt (ro|rw) ; le reste = la commande
  local mode="$1"; shift
  docker run --rm --network none --read-only --user "$UID_SERVICE:$GID_SERVICE" --cap-drop ALL \
    --security-opt no-new-privileges:true --tmpfs /tmp:rw,noexec,nosuid,size=16m \
    --mount "type=bind,source=$RACINE/depot.git,target=/coffre/depot.git$([ "$mode" = ro ] && echo ,readonly)" \
    "$CANDIDAT" "$@"
}
if [ "$PREMIER" = 1 ]; then
  lancer_candidat rw initialiser /coffre/depot.git || sortir 5 "initialisation du dépôt refusée par le candidat — aucun conteneur créé ; voir ci-dessus"
  ok "dépôt initialisé (ou déjà un dépôt du coffre sain : laissé tel quel)"
fi
if ! lancer_candidat ro verifier > "$TRAVAIL/verifier.json" 2> "$TRAVAIL/verifier.err"; then
  sed 's/^/    /' "$TRAVAIL/verifier.json" "$TRAVAIL/verifier.err"
  sortir 4 "le candidat ne reconnaît pas le dépôt en service comme sain — production intacte"
fi
ok "le candidat relit le dépôt : $(cat "$TRAVAIL/verifier.json")"

# ── 7. La porte, rejouée juste avant de toucher au conteneur ───────────────────────────
etape "7 — porte de l'hôte (avant la bascule)"
porte "avant la bascule" "L'image $CANDIDAT est construite ; rien n'est basculé, la production tourne la version d'avant. Relancer quand l'hôte le permet."

# ── La santé ───────────────────────────────────────────────────────────────────────────
sain_une_fois() {  # $1 = « revision:<sha> » ou « image:<sha256:…> »
  local attendu="$1" etat sortie
  etat="$(docker inspect "$CONTENEUR" --format '{{.State.Running}} {{.RestartCount}} {{.Image}} {{index .Config.Labels "org.opencontainers.image.revision"}}' 2>/dev/null)" \
    || { MOTIF="conteneur introuvable"; return 1; }
  set -- $etat
  [ "${1:-}" = true ] || { MOTIF="conteneur arrêté"; return 1; }
  [ "${2:-}" = 0 ] || { MOTIF="conteneur redémarré ${2:-?} fois"; return 1; }
  case "$attendu" in
    revision:*) [ "${4:-}" = "${attendu#revision:}" ] || { MOTIF="révision « ${4:-} » au lieu de ${attendu#revision:}"; return 1; } ;;
    image:*) [ "${3:-}" = "${attendu#image:}" ] || { MOTIF="image ${3:-} au lieu de ${attendu#image:}"; return 1; } ;;
  esac
  docker exec "$CONTENEUR" coffre-service sonde > /dev/null 2>&1 || { MOTIF="la sonde DANS le conteneur ne répond pas"; return 1; }
  sortie="$(curl -sS --unix-socket "$SOCKET_HOTE" --max-time 5 http://coffre/sante 2>/dev/null)"
  [ "$sortie" = '{"ok":true}' ] || { MOTIF="/sante par le socket de l'hôte rend « $sortie »"; return 1; }
  return 0
}
attendre_sante() {
  local debut fin suite=0
  debut=$(date +%s); fin=$(( debut + DELAI_SANTE )); MOTIF="aucune mesure"
  while [ "$(date +%s)" -le "$fin" ]; do
    if sain_une_fois "$1"; then
      suite=$(( suite + 1 ))
      [ "$suite" -ge "$CONSECUTIVES" ] && { ok "sain $suite fois de suite, en $(( $(date +%s) - debut )) s"; return 0; }
    else
      suite=0
    fi
    sleep "$PAS_SANTE"
  done
  return 1
}
# Le premier appareil ACTIF de config/appareils.json (vide s'il n'y en a aucun, ou si le fichier
# est illisible) : le portier ne sert le dépôt qu'à un appareil actif.
appareil_actif_de_la_config() {
  python3 -I -c 'import json, re, sys
try:
    with open(sys.argv[1], encoding="utf-8") as f:
        d = json.load(f)["appareils"]
    noms = sorted(n for n, v in d.items() if isinstance(v, dict) and v.get("actif") is True
                  and re.fullmatch(r"[a-z0-9]([a-z0-9-]{0,30}[a-z0-9])?", n))
    print(noms[0] if noms else "")
except Exception:
    print("")' "$RACINE/config/appareils.json" 2>/dev/null
}

# Le portier CANDIDAT : il refuse la lecture à un appareil inconnu (sa garde d'appareil est
# vivante), et il sert le dépôt à un appareil actif, s'il y en a un. Pose PORTIER_VERDICT.
portier_sert_le_depot() {
  SSH_ORIGINAL_COMMAND="git-upload-pack '/coffre/depot.git'" COFFRE_PORTIER_RACINE="$RACINE" \
    bash "$RACINE_EXTRACTION/deploy/portier" appareil-inconnu-du-deploiement < /dev/null > /dev/null 2>&1
  [ $? = 77 ] || { MOTIF="le portier candidat sert le dépôt à un appareil INCONNU (garde d'appareil absente)"; return 1; }
  local actif
  actif="$(appareil_actif_de_la_config)"
  if [ -z "$actif" ]; then
    PORTIER_VERDICT="refuse un appareil inconnu ; aucun appareil actif dans appareils.json : le service du dépôt sera éprouvé au premier appareil (cérémonie)"
    return 0
  fi
  # L'annonce d'upload-pack porte un octet NUL (avant ses capacités) : elle va dans un FICHIER lu
  # par `grep -a`, jamais dans une substitution de commande — bash y jetterait l'octet en
  # avertissant « ignored null byte » (vécu au premier déploiement, le 2026-09-27).
  SSH_ORIGINAL_COMMAND="git-upload-pack '/coffre/depot.git'" COFFRE_PORTIER_RACINE="$RACINE" \
    bash "$RACINE_EXTRACTION/deploy/portier" "$actif" < /dev/null > "$TRAVAIL/portier.out" 2> "$TRAVAIL/portier.err"
  if LC_ALL=C grep -aq -e capabilities -e refs/heads/main "$TRAVAIL/portier.out"; then
    PORTIER_VERDICT="sert le dépôt à « $actif » (upload-pack, en root, safe.directory), refuse un appareil inconnu"
    return 0
  fi
  MOTIF="le portier ne sert pas le dépôt à « $actif » : $(head -c 300 "$TRAVAIL/portier.err")"
  return 1
}

# ── 10. Le retour : l'ANCIEN conteneur, tel qu'il était ───────────────────────────────────
revenir() {  # $1 = la raison
  avertir "RETOUR ARRIÈRE : $1"
  docker stop -t 30 "$CONTENEUR" > /dev/null 2>&1
  if docker inspect "$CONTENEUR" > /dev/null 2>&1; then
    docker rename "$CONTENEUR" "$REFUSE" || sortir 5 "RETOUR ÉCHOUÉ : le candidat arrêté ne se renomme pas en $REFUSE. Intervention : docker rename $CONTENEUR $REFUSE && docker rename $AVANT $CONTENEUR && docker start $CONTENEUR"
    note "candidat arrêté et renommé $REFUSE (gardé pour l'analyse, jamais supprimé)"
  fi
  if [ "$PREMIER" = 1 ]; then
    sortir 5 "PREMIER DÉPLOIEMENT EN ÉCHEC : rien ne sert. Cause : $1. Le candidat est $REFUSE ; le dépôt et les dossiers restent."
  fi
  docker rename "$AVANT" "$CONTENEUR" || sortir 5 "RETOUR ÉCHOUÉ : $AVANT ne reprend pas le nom $CONTENEUR. Intervention : docker rename $AVANT $CONTENEUR && docker start $CONTENEUR"
  docker start "$CONTENEUR" > /dev/null || sortir 5 "RETOUR ÉCHOUÉ : l'ancien conteneur ne redémarre pas. Intervention : docker start $CONTENEUR (image d'avant : $RETOUR)"
  if attendre_sante "image:$I0"; then
    sortir 3 "déployé puis REVENU — la version d'avant (${I0:7:12}…, révision ${REV0:-inconnue}) sert de nouveau, saine. Cause : $1. Le candidat reste : $REFUSE."
  fi
  sortir 5 "RETOUR ÉCHOUÉ : la version d'avant n'est pas saine non plus ($MOTIF). Intervention requise — image d'avant : $RETOUR."
}

# ── 8. La bascule, sans suppression ─────────────────────────────────────────────────────
etape "8 — bascule : $([ "$PREMIER" = 1 ] && echo "création de $CONTENEUR" || echo "$CONTENEUR arrêté et renommé $AVANT, puis le neuf")"
if [ "$PREMIER" = 0 ]; then
  docker stop -t 30 "$CONTENEUR" > /dev/null || sortir 6 "l'ancien conteneur ne s'arrête pas — rien n'est basculé"
  if ! docker rename "$CONTENEUR" "$AVANT"; then
    docker start "$CONTENEUR" > /dev/null
    sortir 6 "l'ancien conteneur ne se renomme pas : redémarré tel quel, rien n'est basculé"
  fi
  ok "ancien conteneur arrêté et renommé $AVANT (jamais supprimé)"
fi
if ! compose_neuf up -d --no-build --no-deps coffre; then
  revenir "la création par le compose du commit a échoué"
fi
ok "créé sur $CANDIDAT (projet $PROJET)"

# ── 9. La santé ────────────────────────────────────────────────────────────────────────
etape "9 — santé (jusqu'à ${DELAI_SANTE} s, $CONSECUTIVES fois de suite) et portier candidat"
attendre_sante "revision:$SHA" || revenir "santé absente en ${DELAI_SANTE} s : $MOTIF"
portier_sert_le_depot || revenir "$MOTIF"
ok "portier candidat : $PORTIER_VERDICT"

# ── 11. Portier et crochet posés, seulement maintenant ──────────────────────────────────
etape "11 — portier, crochet, sonde, synchroniseur et guichet dans $PORTIER_DEST ; programmation dans $CRON_DEST"
mkdir -p "$PORTIER_DEST" || avertir "dossier $PORTIER_DEST impossible à créer"
for f in portier crochet-borgmatic sonde-kuma synchroniseur enrolement; do
  if [ -e "$PORTIER_DEST/$f" ]; then cp -p "$PORTIER_DEST/$f" "$PORTIER_DEST/$f.precedent" || avertir "copie de $f.precedent impossible"; fi
  if cp "$RACINE_EXTRACTION/deploy/$f" "$PORTIER_DEST/.$f.neuf" && mv -f "$PORTIER_DEST/.$f.neuf" "$PORTIER_DEST/$f"; then
    ok "$PORTIER_DEST/$f posé"
  else
    avertir "$f NON posé dans $PORTIER_DEST : le service tourne, mais l'ancien $f reste — à reposer à la main"
  fi
done

# Le synchroniseur posé est éprouvé en LECTURE SEULE (`--verifier` n'écrit rien) : avant la cérémonie il doit
# se dire dormant ; il ne gouverne authorized_keys qu'après une migration à blanc lue par un humain (--migrer).
if [ -r "$PORTIER_DEST/synchroniseur" ]; then
  SYNC_DIT="$(COFFRE_SYNC_RACINE="$RACINE" python3 -I "$PORTIER_DEST/synchroniseur" --verifier 2>&1 | head -n 1)"
  case "$SYNC_DIT" in
    dormant*) ok "synchroniseur posé : $SYNC_DIT" ;;
    *) avertir "synchroniseur : $SYNC_DIT" ;;
  esac
fi

# Le guichet posé, éprouvé en LECTURE SEULE : `autorites` ne lit que le dépôt (aucun accès au spool). Avant la
# cérémonie il se dit fermé (77) ; ouvert (0) quand la chaîne d'autorités est publiée ; tout autre code est un défaut.
if [ -r "$PORTIER_DEST/enrolement" ]; then
  SSH_ORIGINAL_COMMAND=autorites COFFRE_ENROLEMENT_RACINE="$RACINE" \
    python3 -I "$PORTIER_DEST/enrolement" guichet < /dev/null > /dev/null 2> "$TRAVAIL/enrolement.err"
  case $? in
    0) ok "guichet d'enrôlement posé : ouvert (chaîne d'autorités publiée)" ;;
    77) ok "guichet d'enrôlement posé : fermé tant qu'aucune chaîne d'autorités n'est publiée" ;;
    *) avertir "guichet d'enrôlement : $(head -n 1 "$TRAVAIL/enrolement.err")" ;;
  esac
fi

# La PROGRAMMATION, un fichier par tâche : update_cron recompose la table de crond depuis
# /boot/config/plugins/*/*.cron. Un fichier n'est reposé que s'il a CHANGÉ (update_cron n'est
# relancé que dans ce cas) ; la table EFFECTIVE est relue ensuite, ligne à ligne, dans tous les
# cas : une programmation posée sur le disque que crond ne lit pas n'existe pas.
mkdir -p "$CRON_DEST" || avertir "dossier $CRON_DEST impossible à créer"
CRON_CHANGE=0
for c in "$RACINE_EXTRACTION"/deploy/cron/*.cron; do
  n="$(basename "$c")"
  if cmp -s "$c" "$CRON_DEST/$n"; then
    note "$n inchangé"
  elif cp "$c" "$CRON_DEST/.$n.neuf" && mv -f "$CRON_DEST/.$n.neuf" "$CRON_DEST/$n"; then
    ok "$CRON_DEST/$n posé"; CRON_CHANGE=1
  else
    avertir "$n NON posé dans $CRON_DEST — à reposer à la main"
  fi
done
if [ "$CRON_CHANGE" = 1 ]; then
  if bash "$MAJ_CRON" > "$TRAVAIL/maj-cron.out" 2>&1; then
    ok "table de crond recomposée ($MAJ_CRON)"
  else
    avertir "$MAJ_CRON en échec — crond n'a peut-être PAS la programmation du coffre : $(head -c 300 "$TRAVAIL/maj-cron.out")"
  fi
fi
MANQUE=""
for c in "$RACINE_EXTRACTION"/deploy/cron/*.cron; do
  while IFS= read -r ligne || [ -n "$ligne" ]; do
    case "$ligne" in ""|"#"*) continue ;; esac
    grep -Fxq -- "$ligne" "$CRON_EFFECTIF" 2>/dev/null || MANQUE="$MANQUE
    $ligne"
  done < "$c"
done
if [ -z "$MANQUE" ]; then
  ok "table effective ($CRON_EFFECTIF) : chaque ligne de deploy/cron/ y est"
else
  avertir "lignes ABSENTES de $CRON_EFFECTIF (crond ne les lancera pas) :$MANQUE"
fi

printf '\n✓ déployé : %s sert, sain.%s\n  journal : %s\n' "$COURT" \
  "$([ "$PREMIER" = 1 ] && echo " (premier déploiement : aucun appareil n'est encore admis — la cérémonie les ajoute)" || echo "
  L'ancien est ARRÊTÉ et renommé $AVANT (jamais supprimé). Retour à la main :
    docker stop $CONTENEUR && docker rename $CONTENEUR $REFUSE && docker rename $AVANT $CONTENEUR && docker start $CONTENEUR")" \
  "$JOURNAL"
exit 0
