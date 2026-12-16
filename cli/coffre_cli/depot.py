"""Lecture VÉRIFIÉE d'une entrée (FORMAT § 6), au commit résolu du contexte.

Chaque lecture : blob age valide, déchiffré avec l'identité de l'appareil pour ce magasin ;
`format`, `magasin`, `id` ; id RECALCULÉ depuis le canon ; sceau ; chaîne `precedent` et
anti-rejeu. Un échec quelconque ⇒ code 8, rien sur stdout, alarme (stderr + état).
"""
from __future__ import annotations

from typing import Dict, Optional, Tuple

import coffre_identite as ci

from . import chaine
from .codes import INTEGRITE, ErreurCoffre
from .contexte import ClesFamille, Contexte, magasins_secrets

MAGASINS_SECRETS = ("infra", "serveur")  # le jeu FERMÉ ; le périmètre du processus (`--magasin`) n'en retire que
TYPES_PAR_MAGASIN = {"infra": ("secret",), "serveur": ("secret",), "perso": ("site", "note")}


class Lecteur:
    def __init__(self, ctx: Contexte, objet_perso: str = "entrée perso", par_cle_perso: bool = False) -> None:
        self.ctx = ctx
        self.objet_perso = objet_perso
        # `rechiffrer` : la clé de coffre perso est destinataire de TOUS les magasins (FORMAT
        # § 2) ; c'est le seul chemin qui lit encore infra après la perte de la clé fichier.
        self.par_cle_perso = par_cle_perso
        if ctx.commit is None:
            raise ErreurCoffre(INTEGRITE, "lecteur sans commit résolu")
        self.commit = ctx.commit

    # ── clés et déchiffrement selon le magasin ─────────────────────────────────────────────

    def famille(self, magasin: str) -> ClesFamille:
        if magasin in MAGASINS_SECRETS:
            return self.ctx.cles_secret()
        return self.ctx.cles_perso(self.objet_perso).famille

    def dechiffrer(self, magasin: str, blob: bytes, ancienne: bool = False) -> bytes:
        """`ancienne` : une version de l'HISTORIQUE peut dater d'avant la bascule d'identité de ce Mac (`cle_archive`).
        La valeur courante, elle, ne s'ouvre que par la clé courante : sinon un rechiffrement oublié passerait inaperçu."""
        if magasin in MAGASINS_SECRETS and not self.par_cle_perso:
            cfg = self.ctx.config
            return self.ctx.age.dechiffrer_fichier(blob, cfg.cle_infra, archive=cfg.cle_archive if ancienne else None)
        return self.ctx.age.dechiffrer_memoire(blob, self.ctx.cles_perso(self.objet_perso).identite)

    # ── accès ──────────────────────────────────────────────────────────────────────────────

    def blob(self, magasin: str, id_: str) -> Tuple[Optional[str], Optional[Dict]]:
        """(empreinte de la version courante ou None, écriture en attente si elle s'applique)."""
        chemin = ci.chemin(magasin, id_)
        attente = self.ctx.en_attente(chemin)
        if attente is not None:
            return attente.get("version"), attente
        return self.ctx.git.blob(self.commit, chemin), None

    def magasin_de(self, id_: str, magasins=("infra", "serveur", "perso")) -> Optional[str]:
        for m in magasins:
            if self.blob(m, id_)[0] is not None:
                return m
        return None

    def lire(self, magasin: str, id_: str) -> Optional[Dict]:
        """Champs VÉRIFIÉS de la version courante (`valeur` décodée, `_blob` = son empreinte),
        ou None si l'entrée est absente. Lève ErreurCoffre(8) sur tout défaut d'intégrité."""
        sha, attente = self.blob(magasin, id_)
        if sha is None:
            return None
        return self.lire_version(magasin, id_, sha, attente=attente, chaine_complete=True)

    def lire_version(self, magasin: str, id_: str, sha: str, attente: Optional[Dict] = None,
                     chaine_complete: bool = False) -> Dict:
        chemin = ci.chemin(magasin, id_)
        try:
            donnees = self.ctx.git.lire(sha)
            clair = self.dechiffrer(magasin, donnees, ancienne=not chaine_complete)
            fam = self.famille(magasin)
            try:
                champs = ci.verifier(clair, magasin, id_, fam.k_id, fam.k_sceau)
            except ci.ErreurIntegrite as e:
                raise ErreurCoffre(INTEGRITE, str(e)) from None
            if champs.get("type") not in TYPES_PAR_MAGASIN[magasin]:
                raise ErreurCoffre(INTEGRITE, "type %r interdit dans le magasin %s" % (champs.get("type"), magasin))
            if chaine_complete:
                if attente is not None:
                    chaine.verifier_en_attente(self.ctx.git, self.commit, chemin, sha, champs)
                else:
                    chaine.verifier(self.ctx.git, self.commit, chemin, sha, champs)
        except ErreurCoffre as e:
            if e.code == INTEGRITE:
                self.ctx.etat.lever_seule("integrite", "%s/%s… : %s" % (magasin, id_[:8], e.message))
                raise ErreurCoffre(INTEGRITE, "intégrité : %s/%s… : %s" % (magasin, id_[:8], e.message)) from None
            raise
        champs["_blob"] = sha
        return champs

    # ── secrets par nom ────────────────────────────────────────────────────────────────────

    def id_secret(self, service: str, champ: str) -> str:
        canon = ci.canon_secret(service, champ)  # ErreurIdentite : l'appelant en fait un code 2
        return ci.identifiant(self.ctx.cles_secret().k_id, "secret", canon)

    def trouver_secret(self, service: str, champ: str) -> Tuple[str, Optional[str], Optional[Dict]]:
        """(id, magasin, champs vérifiés) — cherche `infra/` puis `serveur/` DANS LE PÉRIMÈTRE du processus (`--magasin`,
        revue AVAL R2 : un MCP restreint à infra ne lit ni ne déchiffre une entrée de serveur), JAMAIS `perso/`."""
        id_ = self.id_secret(service, champ)
        for m in magasins_secrets():
            champs = self.lire(m, id_)
            if champs is not None:
                return id_, m, champs
        return id_, None, None
