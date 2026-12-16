#!/usr/bin/env bash
# ═══════════════════════════════════════════════════════════════════════════════════════
# porte-hote.sh — le serveur peut-il encaisser un déploiement du coffre ?
#
# Une BIBLIOTHÈQUE, sourcée par deploy/deployer-hote.sh ; jouable seule pour les bancs :
#   <relevé> | bash deploy/porte-hote.sh juger
#
# REPRISE TELLE QUELLE de la porte d'un autre projet du propriétaire, elle-même
# modelée sur son script de livraison ; seuls les noms des réglages
# changent (COFFRE_HOTE_*). LE VERDICT NE S'ÉCRIT PAS ICI : il vit dans le paquet partagé
# `marge-hote`, VENDORISÉ sous deploy/marge-hote/ avec sa PROVENANCE (copie
# octet pour octet de celle de l'autre projet ; tests/service/test_service_marge_hote.py recalcule
# chaque empreinte et rejoue les tables). Ses juges : `marge.awk` (charge sur une minute au-dessus
# de 1,5 × cœurs = 30 sur les 20 cœurs du serveur ; mémoire disponible sous 10 %) et
# `creneau.awk` (heure du serveur dans 02-06 : les traitements nocturnes d'un autre service). Ce fichier
# les COMPOSE : PAS_DE_MARGE ou DEDANS ⇒ REFUS (1) ; INCONNU de l'un ou l'autre ⇒ INCONNU (2) ;
# un juge absent, cassé, ou dont le code contredit le verdict ⇒ INCONNU, jamais OK. Un relevé
# illisible est un refus : on ne déploie pas sur une mesure qu'on n'a pas.
#
# JAMAIS l'échange (plein à 8191/8191 Mo depuis au moins le 24/09) : un stock, pas une pression.
#
# Réglages : COFFRE_HOTE_CHARGE_MAX (plafond absolu ; défaut 1,5 × cœurs),
# COFFRE_HOTE_MEMOIRE_MIN (% entier ; défaut 10), COFFRE_HOTE_CRENEAU (« HH-HH », heures de
# le serveur, fin exclue, ou « aucun » ; défaut 02-06). Un réglage mal écrit sort en 64.
#
# ⚠ La copie vendorisée ne se corrige JAMAIS sur place : corriger la source dans
#   le paquet partagé, puis revendoriser (et déclarer cette copie dans `vendoring.copies`).
# Compatible bash 3.2 (le Mac, où jouent les bancs) comme bash 5 (le serveur).
# ═══════════════════════════════════════════════════════════════════════════════════════

MARGE_HOTE="${MARGE_HOTE:-$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/marge-hote}"
HOTE_CHARGE_MAX="${COFFRE_HOTE_CHARGE_MAX:-}"
HOTE_MEMOIRE_MIN="${COFFRE_HOTE_MEMOIRE_MIN:-10}"
HOTE_CRENEAU="${COFFRE_HOTE_CRENEAU:-02-06}"

reglages_hote_valides() {
  local rx_nombre='^[0-9]+([.][0-9]+)?$' rx_entier='^[0-9]+$' rx_creneau='^([01][0-9]|2[0-3])-([01][0-9]|2[0-3])$'
  if [ -n "$HOTE_CHARGE_MAX" ] && ! [[ "$HOTE_CHARGE_MAX" =~ $rx_nombre ]]; then
    echo "COFFRE_HOTE_CHARGE_MAX : un nombre (lu : « $HOTE_CHARGE_MAX »)" >&2; return 64
  fi
  if ! [[ "$HOTE_MEMOIRE_MIN" =~ $rx_entier ]] || [ "$HOTE_MEMOIRE_MIN" -gt 100 ]; then
    echo "COFFRE_HOTE_MEMOIRE_MIN : un pourcentage entier (lu : « $HOTE_MEMOIRE_MIN »)" >&2; return 64
  fi
  if [ "$HOTE_CRENEAU" != aucun ]; then
    if ! [[ "$HOTE_CRENEAU" =~ $rx_creneau ]] || [ "${HOTE_CRENEAU%-*}" = "${HOTE_CRENEAU#*-}" ]; then
      echo "COFFRE_HOTE_CRENEAU : « HH-HH » (deux heures différentes, fin exclue) ou « aucun » (lu : « $HOTE_CRENEAU »)" >&2
      return 64
    fi
  fi
  return 0
}

releve_tel_quel() {
  LC_ALL=C awk '$1 == "coeurs" { c = $2 } $1 == "charge" { l = $2 } $1 == "MemTotal" { mt = $2 }
    $1 == "MemAvailable" { ma = $2 } $1 == "heure" { h = $2 }
    END { print "VALEURS cœurs « " c " » · charge « " l " » · mémoire disponible « " ma " » sur « " mt " » kB · heure « " h " »" }'
}

juge_en_panne() {  # $1 = le juge ; $2 = son code ; $3 = sa sortie ; le relevé sur l'entrée
  local motif
  if [ ! -r "$MARGE_HOTE/$1" ]; then motif="juge introuvable à $MARGE_HOTE/$1"
  else motif="$MARGE_HOTE/$1 rend le code $2 sans le verdict qui lui correspond : « $(printf '%s\n' "$3" | head -n 1) »"; fi
  printf 'VERDICT INCONNU\nRAISON %s\n' "$motif"
  releve_tel_quel
}

# Le relevé sur l'entrée ; sur la sortie, VALEURS / RAISON… / VERDICT (OK, REFUS, INCONNU) —
# le verdict EN DERNIER sauf pour INCONNU, où il vient en premier. Code 0 / 1 / 2.
juger_hote() {
  local releve m c cm cc vm vc liste
  releve="$(cat)"
  m="$(printf '%s\n' "$releve" | LC_ALL=C awk -v plafond="$HOTE_CHARGE_MAX" -v source_plafond=COFFRE_HOTE_CHARGE_MAX \
        -v plancher="$HOTE_MEMOIRE_MIN" -f "$MARGE_HOTE/marge.awk" 2>&1)"; cm=$?
  c="$(printf '%s\n' "$releve" | LC_ALL=C awk -v creneau="$HOTE_CRENEAU" -v 'libelle=heure de l’hôte' \
        -f "$MARGE_HOTE/creneau.awk" 2>&1)"; cc=$?
  vm="$(printf '%s\n' "$m" | LC_ALL=C sed -n 's/^VERDICT //p')"
  vc="$(printf '%s\n' "$c" | LC_ALL=C sed -n 's/^VERDICT //p')"
  case "$vm/$cm" in OK/0|PAS_DE_MARGE/1|INCONNU/2) ;; *) printf '%s\n' "$releve" | juge_en_panne marge.awk "$cm" "$m"; return 2 ;; esac
  case "$vc/$cc" in DEHORS/0|DEDANS/1|INCONNU/2) ;; *) printf '%s\n' "$releve" | juge_en_panne creneau.awk "$cc" "$c"; return 2 ;; esac
  if [ "$vm" = INCONNU ] || [ "$vc" = INCONNU ]; then
    liste=""
    [ "$vm" = INCONNU ] && liste="$liste$(printf '%s\n' "$m" | LC_ALL=C sed -n 's/^RAISON relevé illisible ://p')"
    [ "$vc" = INCONNU ] && liste="$liste$(printf '%s\n' "$c" | LC_ALL=C sed -n 's/^RAISON relevé illisible ://p')"
    printf 'VERDICT INCONNU\nRAISON relevé illisible :%s\n' "$liste"
    printf '%s\n' "$releve" | releve_tel_quel
    return 2
  fi
  printf 'VALEURS %s · %s\n' "$(printf '%s\n' "$m" | LC_ALL=C sed -n 's/^VALEURS //p')" "$(printf '%s\n' "$c" | LC_ALL=C sed -n 's/^VALEURS //p')"
  printf '%s\n' "$m" | LC_ALL=C sed -n '/^RAISON /p'
  printf '%s\n' "$c" | LC_ALL=C sed -n '/^RAISON /p'
  if [ "$vm" = PAS_DE_MARGE ] || [ "$vc" = DEDANS ]; then echo "VERDICT REFUS"; return 1; fi
  echo "VERDICT OK"; return 0
}

if [ "${BASH_SOURCE[0]}" = "$0" ] && [ "${1:-}" = juger ]; then
  reglages_hote_valides || exit $?
  juger_hote
  exit $?
fi
