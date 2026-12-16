# syntax=docker/dockerfile:1
# ═══════════════════════════════════════════════════════════════════════════════════════
# L'image du service du coffre. Construite par deploy/deployer-hote.sh depuis l'extraction
# `git archive` d'UN commit (contexte = la racine de l'extraction), jamais depuis un arbre de
# travail :   docker build -f deploy/Dockerfile --build-arg REVISION=<sha> -t coffre:<sha> <racine>
#
# Ce qu'elle porte : Python 3.11, le VRAI git (Debian trixie : 2.47), les dépendances ÉPINGLÉES
# ET HACHÉES de service/requirements.txt, le paquet service/coffre_service. Ce qu'elle ne porte
# PAS, et ne portera jamais : un secret, une clé de déchiffrement (le service n'en a aucune,
# FORMAT § 0.2), un port exposé (le service écoute un socket Unix), curl, un shell de connexion
# pour son utilisateur.
#
# L'utilisateur : `coffre`, uid:gid 20611:20611 — un identifiant fixe, qu'aucun autre conteneur
# ni dossier d'appdata n'emploie (relevé le 2026-09-27 : 0, 2, 33, 70, 99, 101, 501, 911, 977,
# 999, 1000, 10000, 65534). Pas 99:100 (nobody:users, l'identité par défaut du serveur) : tout
# conteneur qui tourne ainsi et voit /mnt/user/appdata pourrait écrire dans le dépôt.
# ═══════════════════════════════════════════════════════════════════════════════════════

# python:3.11.16-slim-trixie, index multi-architecture épinglé par empreinte (relevé sur le
# registre Docker Hub le 2026-09-27) : une étiquette qui bouge ne change pas l'image en silence.
FROM python:3.11.16-slim-trixie@sha256:e41613d42d4891e4930f79523f93f81bbc7632584ec65e36ab055f41a800b41e

ARG REVISION=inconnue
LABEL org.opencontainers.image.title="coffre" \
      org.opencontainers.image.description="Service seul écrivain du coffre (sans clé, socket Unix)" \
      org.opencontainers.image.source="https://github.com/atelier-sam/coffre" \
      org.opencontainers.image.revision="${REVISION}"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1

# git seul, sans recommandations. La version est CONTRÔLÉE (≥ 2.45 : `--ref-format`, et le refus
# « dubious ownership » d'upload-pack que le portier lève par safe.directory) : une image qui ne
# la tient pas ne se construit pas.
RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends git; \
    rm -rf /var/lib/apt/lists/*; \
    git --version; \
    python3 -c "import re, subprocess, sys; v = tuple(map(int, re.search(r'(\d+)\.(\d+)', subprocess.run(['git', '--version'], capture_output=True, text=True).stdout).groups())); sys.exit(0 if v >= (2, 45) else 'git %s.%s < 2.45' % v)"

# Sans `--system` : un compte « système » est borné à SYS_UID_MIN..SYS_UID_MAX (100-999), et
# 20611 est choisi hors de toute plage déjà employée sur l'hôte.
RUN groupadd --gid 20611 coffre \
 && useradd --uid 20611 --gid 20611 --no-create-home --home-dir /nonexistent \
            --shell /usr/sbin/nologin --no-log-init coffre

COPY service/requirements.txt /opt/coffre/requirements.txt
RUN pip install --no-deps --require-hashes --only-binary=:all: -r /opt/coffre/requirements.txt

COPY service/coffre_service /opt/coffre/coffre_service
RUN python3 -m compileall -q /opt/coffre/coffre_service \
 && printf '#!/bin/sh\nexec python3 -m coffre_service "$@"\n' > /usr/local/bin/coffre-service \
 && chmod 0755 /usr/local/bin/coffre-service \
 && echo "${REVISION}" > /opt/coffre/REVISION

# Les chemins du conteneur : le service n'a AUCUN défaut (coffre_service/config.py), ils sont
# posés ICI et nulle part ailleurs. Le compose monte les volumes exactement là.
ENV PYTHONPATH=/opt/coffre \
    COFFRE_DEPOT=/coffre/depot.git \
    COFFRE_SOCKET=/coffre/run/api.sock \
    COFFRE_CONFIG=/coffre/config \
    COFFRE_JOURNAL=/coffre/journal \
    COFFRE_REVISION=${REVISION}

USER 20611:20611
WORKDIR /

# La sonde parle au service PAR SON SOCKET, comme le portier : un service qui tourne sans
# répondre sur le socket n'est pas sain.
HEALTHCHECK --interval=30s --timeout=10s --start-period=20s --retries=3 CMD ["coffre-service", "sonde"]

ENTRYPOINT ["coffre-service"]
CMD ["servir"]
