"""`coffre rechiffrer <magasin>` (R20) : chaque entrée du magasin, rechiffrée pour les
destinataires ÉPINGLÉS, en lots (≤ 1 000 opérations, ≤ 16 Mio chacun).

Quand : après une cérémonie qui a changé les destinataires d'un magasin et déplacé l'épingle
(perte de la clé fichier, retrait d'un appareil). Déchiffre avec la clé de coffre perso (UNE
invite Touch ID) : elle est destinataire de tous les magasins (FORMAT § 2), c'est le seul chemin
qui marche encore si la clé fichier infra est perdue.

Chaque entrée devient une NOUVELLE version (même valeur, même identité, `precedent` = la
version remplacée, motif « rechiffrement ») : la chaîne reste continue. ⚠ Les versions
ANCIENNES restent chiffrées pour les anciens destinataires dans l'historique : après une fuite
de clé, rechiffrer ne suffit pas, il faut changer les secrets eux-mêmes (docs, tableau des coûts).

Reprise : `<état>/rechiffrer-<magasin>.json` retient, pour la version épinglée des
destinataires, l'empreinte posée pour chaque id ; une relance saute ce qui est fait.

Acquittement : chaque lot passe par `ecriture._acquitter`, comme toute écriture — commit lisible,
empreintes RENDUES = empreintes ENVOYÉES (sinon 8 et alarme `version_inattendue`), écritures
notées en attente, fetch. Le journal de reprise n'est écrit qu'APRÈS : il ne retient jamais une
version que le service n'a pas confirmée (revue Codex de d5838c8 : c'était le seul écrivain qui
ne vérifiait pas ce que le service rend).
"""
from __future__ import annotations

import json
import os
import sys
from typing import Dict

from . import attribution, ecriture, entrees
from .chaine import id_du_chemin
from .codes import CONFLIT, USAGE, ErreurCoffre
from .contexte import Contexte, avertir
from .depot import Lecteur
from .etat import ecrire_atomique
from .fuites import Progres


LOT_RECHIFFREMENT = 100


def main(ctx: Contexte, magasin: str, tout: bool = False, decl: "attribution.Attribution | None" = None) -> int:
    """`decl` : l'attribution DÉCLARÉE (`--auteur`/`--motif`). Sans elle, la clé perso doit venir de la session ou de
    l'enclave (l'utilisateur) ; par la porte appareil, une écriture au nom de l'utilisateur serait un faux (revue AVAL R1) : refus."""
    if magasin not in ("perso", "infra", "serveur"):
        raise ErreurCoffre(USAGE, "magasin attendu : perso, infra ou serveur")
    objet = "rechiffrement du magasin %s" % magasin
    ctx.cles_perso(objet)
    qui = attribution.resoudre(ctx, decl, False, objet)
    # Pour l'utilisateur le motif reste « rechiffrement » ; un agent donne SA raison, scellée avec son nom et son lieu.
    motif = qui.motif or "rechiffrement"
    base = ctx.preparer_ecriture()
    lecteur = Lecteur(ctx, objet_perso=objet, par_cle_perso=True)
    famille = lecteur.famille(magasin)
    _, dest_sha = ctx.destinataires(magasin)
    fichier = ctx.config.chemin_etat("rechiffrer-%s.json" % magasin)
    journal = _charger(fichier)
    if journal.get("destinataires") != dest_sha:
        journal = {"format": 1, "destinataires": dest_sha, "faits": {}}
    a_faire = []
    for chemin, sha in sorted(ctx.git.arbre(base, [magasin + "/"]).items()):
        id_ = id_du_chemin(chemin)
        if id_ is not None and (tout or journal["faits"].get(id_) != sha):
            a_faire.append((id_, sha))
    # Deux compteurs, des NOMBRES seulement : ce que ce Mac a préparé, ce que le service a reçu. Coffre.app les demande
    # (COFFRE_PROGRESSION=1) pour les trois commandes qui rechiffrent ; au terminal, rien de plus ne s'écrit.
    suivi = os.environ.get("COFFRE_PROGRESSION") == "1"
    prepares = Progres("prepare:" + magasin, len(a_faire), suivi)
    recus = Progres("recu:" + magasin, len(a_faire), suivi)
    # Lots de 100, pas 1 000 : sur le serveur chargé, un lot de 1 000 dépassait le délai de 120 s du service
    # (`git hash-object`), puis tenait son verrou ; le temps R de l'utilisateur n'avançait jamais. Chaque paquet part
    # dès qu'il est PRÊT : préparer les 2 582 entrées d'abord laissait l'écran à zéro cinq minutes, et une coupure
    # perdait tout ce travail. La reprise (journal par entrée) repart du dernier lot reçu.
    faites = nb_lots = 0
    for debut in range(0, len(a_faire), LOT_RECHIFFREMENT):
        operations = []
        for id_, sha in a_faire[debut:debut + LOT_RECHIFFREMENT]:
            champs = lecteur.lire(magasin, id_)
            if champs is not None:
                e = entrees.version(entrees.reprendre(champs), qui.auteur, sha, motif=motif, lieu=qui.lieu)
                operations.append(ecriture.construire_put(ctx, magasin, id_, e, famille, sha))
            prepares.un()
            if champs is None:  # rien à envoyer pour elle : elle compte comme passée, sinon la barre n'arrive jamais au bout
                recus.un()
        for lot in ecriture.decouper_lots(operations, max_ops=LOT_RECHIFFREMENT):  # 16 Mio : un paquet peut en faire deux
            nb_lots += 1
            rep = ecriture.envoyer(ctx, lot)
            if rep.statut == 409:
                raise ErreurCoffre(CONFLIT, "lot %d en conflit (écriture concurrente) : relancer, ce qui est fait est "
                                            "retenu" % nb_lots)
            if rep.statut not in (200, 201):
                raise ecriture._refus(rep, ctx)
            # base = ce que le clone porte À CET INSTANT (le fetch du lot précédent a pu l'avancer) :
            # c'est sur lui qu'une lecture superposera ces écritures tant qu'elles ne sont pas reçues.
            ecriture._acquitter(ctx, ecriture.Plan(lot), rep, ctx.git.resoudre() or base)
            for o in lot:
                journal["faits"][o.id] = o.version
                recus.un()
            faites += len(lot)
            ecrire_atomique(fichier, json.dumps(journal, indent=1).encode("utf-8"))
    sys.stdout.write("rechiffrement %s : %d entrée(s) rechiffrée(s) en %d lot(s)\n" % (magasin, faites, nb_lots))
    if not faites:
        avertir("rien à rechiffrer pour la version épinglée des destinataires (--tout pour forcer)")
    return 0


def _charger(fichier: str) -> Dict:
    try:
        with open(fichier, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) and isinstance(d.get("faits"), dict) else {}
    except (OSError, ValueError):
        return {}

