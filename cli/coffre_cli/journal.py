"""Le JOURNAL du coffre : toutes les modifications, tous comptes confondus, du plus récent au plus ancien.

Pourquoi : une page qui porte l'historique de toutes les modifications du coffre permet, en direct, de voir les mots
de passe, de les modifier et d'interagir avec l'agent qui les a modifiés. `history` répond pour UN compte ; le journal répond pour le coffre entier.

Ce qu'il rend (`coffre journal`, JSON) : pour chaque événement, les clés de `history` (ts, field,
auteur, par_moi, motif, lieu, src, version, precedente) PLUS de quoi agir sans autre lecture : `id`,
`cible` (pro|perso), `magasin`, `libelle`, `groupe`, `identifiant`, `commit`. Jamais une valeur : une
valeur se lit une par une, sur demande, par `reveal --version` (comme dans la fiche).

Comment, et pourquoi c'est rapide :
- les N derniers commits qui touchent les magasins (`git log --raw`), chaque version lue par
  `Lecteur.lire_version` (sceau et identifiant VÉRIFIÉS ; la chaîne complète se vérifie dans la fiche) ;
- un commit est IMMUABLE, donc ses événements aussi : ils sont gardés dans un cache chiffré par commit
  (`journal-infra.age` par la clé fichier, `journal-perso.age` par la clé perso), et seuls les commits
  nouveaux sont lus. Un journal rouvert sans écriture nouvelle ne déchiffre rien.

Un déplacement (renommage, `precedent_id`) est UN événement : la suppression de l'origine dans le même
commit n'est pas montrée à part. Une suppression réelle est un événement `suppression`, sans auteur
connu (aucune version ne la porte), daté du commit."""
from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Dict, List, Optional, Tuple

from .codes import ErreurCoffre
from .contexte import Contexte
from .depot import Lecteur
from .etat import ecrire_atomique
from .gitoutil import Enregistrement
from .lectures import projet_de
from . import historique

_CHEMIN = re.compile(r"(perso|infra|serveur)/([0-9a-f]{2})/([0-9a-f]{32})\.age")
ZERO = "0" * 40
FORMAT_CACHE = 1
LIMITE_DEFAUT = 150
LIMITE_MAX = 2000
PARALLELISME = 8


def _cible(magasin: str) -> str:
    return "perso" if magasin == "perso" else "pro"


def _nommer(champs: Dict) -> Tuple[str, str, str]:
    """(libellé, groupe, identifiant) d'une version, comme la liste de Coffre.app."""
    t = champs.get("type")
    if t == "site":
        login = champs.get("login-original") or champs.get("login", "")
        return champs["site"], champs["site"], login
    if t == "secret":
        return "%s.%s" % (champs["service"], champs["champ"]), champs["service"], ""
    nom = champs.get("nom-original") or champs.get("nom", "")
    return nom, "", ""


def _evenements_du_commit(lecteur: Lecteur, commit: str, date: str, lignes: List[Enregistrement],
                          moi: str) -> List[Dict]:
    """Les événements d'UN commit (déterministe : ne dépend que du commit, d'où le cache)."""
    a_lire = []
    for e in lignes:
        m = _CHEMIN.fullmatch(e.chemin)
        if m:
            a_lire.append((e, m.group(1), m.group(3)))
    lues: Dict[Tuple[str, str], Dict] = {}

    def lire(magasin: str, id_: str, sha: str) -> Dict:
        cle = (magasin, sha)
        if cle not in lues:
            lues[cle] = lecteur.lire_version(magasin, id_, sha)
        return lues[cle]

    # Les origines des déplacements de CE commit : leur suppression n'est pas un événement à part.
    nouvelles = {}
    for e, magasin, id_ in a_lire:
        if e.statut in ("A", "M"):
            nouvelles[(magasin, id_)] = lire(magasin, id_, e.nouveau)
    origines = {nv.get("precedent_id") for nv in nouvelles.values() if nv.get("precedent_id")}
    supprimes = {id_: (magasin, e) for e, magasin, id_ in a_lire if e.statut == "D"}

    sortie: List[Dict] = []
    for e, magasin, id_ in a_lire:
        if e.statut == "D":
            if id_ in origines:
                continue
            av = lire(magasin, id_, e.ancien)
            libelle, groupe, ident = _nommer(av)
            sortie.append(_ligne(date, "suppression", None, moi, None, None, "coffre", None, e.ancien,
                                 id_, magasin, libelle, groupe, ident, commit))
            continue
        if e.statut not in ("A", "M"):
            continue
        nv = nouvelles[(magasin, id_)]
        av: Optional[Dict] = None
        precedente = "absent"
        if e.statut == "M":
            av = lire(magasin, id_, e.ancien)
            precedente = e.ancien
        elif nv.get("precedent_id") in supprimes:  # déplacement : comparé à l'origine supprimée
            m_orig, e_orig = supprimes[nv["precedent_id"]]
            av = lire(m_orig, nv["precedent_id"], e_orig.ancien)
            precedente = e_orig.ancien
        libelle, groupe, ident = _nommer(nv)
        auteur = nv.get("auteur") or ""
        if av is None:
            champs = ["creation"]
        else:
            champs = historique._changements(nv, av)
        valeur_changee = av is not None and nv.get("valeur") != av.get("valeur")
        for champ in champs:
            de_valeur = champ == "creation" or (valeur_changee and champ not in ("username", "url", "note", "nom",
                                                                                   "version"))
            ts = (nv.get("modifie") if de_valeur and champ != "creation" else None) or nv.get("ecrit") or date
            src = (nv.get("modifie-provenance") if de_valeur else None) or "coffre"
            sortie.append(_ligne(ts, champ, auteur, moi, nv.get("motif"), historique.lieu(nv), src, e.nouveau,
                                 precedente, id_, magasin, libelle, groupe, ident, commit))
    return sortie


def _ligne(ts: str, champ: str, auteur: Optional[str], moi: str, motif: Optional[str], lieu: Optional[Dict],
           src: str, version: Optional[str], precedente: Optional[str], id_: str, magasin: str, libelle: str,
           groupe: str, identifiant: str, commit: str) -> Dict:
    return {"ts": ts, "field": champ, "old": "", "host": auteur or "", "auteur": auteur or "",
            "par_moi": bool(moi) and bool(auteur) and auteur == moi, "motif": motif, "lieu": lieu, "src": src,
            "version": version, "precedente": precedente, "id": id_, "cible": _cible(magasin), "magasin": magasin,
            "libelle": libelle, "groupe": groupe, "identifiant": identifiant, "commit": commit}


class _Cache:
    """Événements par commit, chiffrés. Un cache illisible ou d'un autre format est reconstruit."""

    def __init__(self, fichier: str, chiffrer: Callable[[bytes], bytes], dechiffrer: Callable[[bytes], bytes]):
        self.fichier, self.chiffrer, self.dechiffrer = fichier, chiffrer, dechiffrer

    def charger(self) -> Dict[str, List[Dict]]:
        try:
            with open(self.fichier, "rb") as f:
                d = json.loads(self.dechiffrer(f.read()).decode("utf-8"))
            if d.get("format") == FORMAT_CACHE and isinstance(d.get("commits"), dict):
                return d["commits"]
        except (OSError, ValueError, ErreurCoffre):
            pass
        return {}

    def ecrire(self, commits: Dict[str, List[Dict]]) -> None:
        ecrire_atomique(self.fichier, self.chiffrer(json.dumps({"format": FORMAT_CACHE, "commits": commits},
                                                               sort_keys=True).encode("utf-8")))


def _journal_des(ctx: Contexte, lecteur: Lecteur, magasins: Tuple[str, ...], limite: int, cache: _Cache) -> List[Dict]:
    enregistrements, dates = ctx.git.journal(lecteur.commit, [m + "/" for m in magasins], limite)
    par_commit: Dict[str, List[Enregistrement]] = {}
    ordre: List[str] = []
    for e in enregistrements:
        if e.commit not in par_commit:
            par_commit[e.commit] = []
            ordre.append(e.commit)
        par_commit[e.commit].append(e)
    connus = cache.charger()
    # Le `par_moi` dépend de l'auteur de CETTE machine : recalculé à la sortie, pas figé dans le cache.
    manquants = [c for c in ordre if c not in connus]
    if manquants:
        for m in magasins:  # clés chargées AVANT les fils d'exécution (une seule invite, jamais concurrente)
            lecteur.famille(m)
        with ThreadPoolExecutor(max_workers=PARALLELISME) as pool:
            for c, evs in zip(manquants, pool.map(
                    lambda c: _evenements_du_commit(lecteur, c, dates.get(c, ""), par_commit[c], ""), manquants)):
                connus[c] = evs
        # La fenêtre demandée, et ce qui était déjà connu tant que le cache reste borné : une demande courte (`--limite 5`)
        # ne doit pas vider ce que Coffre.app relit toutes les 20 s.
        cache.ecrire(connus if len(connus) <= LIMITE_MAX else {c: connus[c] for c in ordre if c in connus})
    sortie = []
    moi = ctx.config.auteur
    for c in ordre:
        for ev in connus.get(c, []):
            ev = dict(ev)
            ev["par_moi"] = bool(moi) and bool(ev.get("auteur")) and ev["auteur"] == moi
            if isinstance(ev.get("lieu"), dict) and ev["lieu"].get("cwd"):  # comme `par_moi` : déduit, jamais figé
                ev["lieu"] = dict(ev["lieu"], projet=projet_de(str(ev["lieu"]["cwd"])))
            sortie.append(ev)
    return sortie


def evenements(ctx: Contexte, perimetre: Optional[str], limite: int = LIMITE_DEFAUT) -> List[Dict]:
    """Le journal, du plus récent au plus ancien. `perimetre` « infra » : sans la clé perso (coffre
    verrouillé) ; sinon tout le coffre (session de Coffre.app, ou enclave)."""
    limite = max(1, min(limite, LIMITE_MAX))
    ctx.preparer_lecture()
    sortie: List[Dict] = []
    if perimetre in (None, "infra"):
        cle = ctx.config.cle_infra
        lecteur = Lecteur(ctx)
        sortie += _journal_des(ctx, lecteur, ("infra", "serveur"), limite, _Cache(
            ctx.config.chemin_etat("journal-infra.age"),
            lambda b: ctx.age.chiffrer_pour_fichier_identite(b, cle),
            lambda b: ctx.age.dechiffrer_fichier(b, cle)))
    if perimetre in (None, "perso"):
        lecteur = Lecteur(ctx, objet_perso="journal du coffre")
        ident = ctx.cles_perso(lecteur.objet_perso).identite
        sortie += _journal_des(ctx, lecteur, ("perso",), limite, _Cache(
            ctx.config.chemin_etat("journal-perso.age"),
            lambda b: ctx.age.chiffrer_pour_identite(b, ident),
            lambda b: ctx.age.dechiffrer_memoire(b, ident)))
    # Les deux journaux fusionnés par date d'événement (tri stable : l'ordre git départage).
    sortie.sort(key=lambda ev: ev.get("ts") or "", reverse=True)
    return sortie
