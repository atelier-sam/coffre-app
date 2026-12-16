"""Les commandes de la CLI (hors cérémonie, diagnostic, rechiffrement, deposer).

Règle de sortie (API.md § 4) : une LECTURE écrit la valeur privée de ses fins de ligne finales
puis un seul `\\n`, et rien d'autre, sur stdout ; tout message va sur stderr. Les commandes du
Dashboard rendent du JSON sur stdout. Aucune commande ne rend plusieurs valeurs secrètes d'un
coup : `find`/`site-find` rendent des métadonnées (R2), l'historique des empreintes.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, List, Optional, Tuple

import coffre_identite as ci

from . import attribution, cache, chaine, ecriture, entrees, fuites, historique, processus
from .codes import ABSENT, CONFLIT, USAGE, ErreurCoffre
from .contexte import Contexte, avertir, magasins_secrets
from .depot import MAGASINS_SECRETS, Lecteur
from .etat import ecrire_atomique, maintenant_iso
from .ecriture import Plan, construire_put

ID_OPAQUE = re.compile(r"[0-9a-f]{32}")

# Heuristique « champ secret » de l'ancienne `logins --target pro` (trois correctifs dans son
# historique) : PORTÉE telle quelle, jamais réinventée (PLAN, « Existant réutilisé »).
_SECRET = re.compile(r"pass|secret|token|key|api|auth|bearer|oauth|jwt|dsn|webhook|cred|passphrase|passkey|^bot$|_bot$|pat", re.I)
_CONFIG = re.compile(r"_url$|^url$|_user$|^user$|_username$|^username$|^email$|_email$|_id$|^id$|^note$|_note$|^host$|^port$|^region$|^endpoint|_status$|^url_|_url_", re.I)


def ecrire_stdout(donnees: bytes) -> None:
    sys.stdout.buffer.write(donnees)
    sys.stdout.buffer.flush()


def ecrire_json(obj) -> None:
    ecrire_stdout((json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))


def _cle_tri(texte: str) -> str:
    """`ascii_downcase` de jq : seules les capitales ASCII sont abaissées (ordre de l'ancienne CLI)."""
    return "".join(chr(ord(c) + 32) if "A" <= c <= "Z" else c for c in texte)


# Lectures vérifiées simultanées au plus (`sante-fuites`) : chacune lance ses propres sous-processus.
LECTURES_PARALLELES = 8


def _magasins(cible: str) -> Tuple[str, ...]:
    if cible == "pro":
        return magasins_secrets()  # le périmètre du processus (`--magasin`, R2), sinon infra et serveur
    if cible == "perso":
        return ("perso",)
    raise ErreurCoffre(USAGE, "cible attendue : pro ou perso")


def _id(valeur: Optional[str]) -> str:
    if not valeur or not ID_OPAQUE.fullmatch(valeur):
        raise ErreurCoffre(USAGE, "--id : identifiant opaque attendu (32 caractères hexadécimaux, rendu par logins)")
    return valeur


def _canon(service: str, champ: str) -> Tuple[str, str]:
    try:
        s, c = ci.canon_secret(service, champ).split("|", 1)
    except ci.ErreurIdentite as e:
        raise ErreurCoffre(USAGE, "nom refusé : %s" % e) from None
    return s, c


# ── lecture d'une valeur ───────────────────────────────────────────────────────────────────

def lire(ctx: Contexte, service: str, champ: str) -> int:
    s, c = _canon(service, champ)
    ctx.preparer_lecture()
    lecteur = Lecteur(ctx)
    id_, _, champs = lecteur.trouver_secret(s, c)
    if champs is None:
        # Une absence affirme quelque chose : « jamais existé » et « supprimé » appellent deux
        # gestes différents (créer, ou relire l'historique). Le code reste 1, stdout reste vide.
        supprime = supprime_au(ctx, lecteur.commit, id_)
        if supprime:
            avertir("%s.%s absent — a existé, supprimé au commit %s ; l'historique garde ses versions"
                    % (s, c, supprime[:12]))
        else:
            avertir("%s.%s absent" % (s, c))
        return ABSENT
    valeur = champs["valeur"]
    from . import double_facteur
    if double_facteur.est_graine(valeur, c):  # un appelant veut le CODE ; la graine n'a rien à faire dans un transcript
        raise ErreurCoffre(USAGE, "%s.%s est une graine 2FA : « coffre 2fa %s %s » rend le code du moment" % (s, c, s, c))
    ecrire_stdout(ci.sortie_lecture(valeur))
    _presse_papier(ctx, valeur.rstrip("\r\n"))
    from . import lectures
    lectures.noter(ctx, id_)
    return 0


def supprime_au(ctx: Contexte, commit: str, id_: str) -> Optional[str]:
    """Le commit qui a supprimé ce secret — s'il a existé dans infra/ ou serveur/ et que le dernier
    événement de son historique y est une suppression. À n'appeler que pour une entrée ABSENTE de
    la tête : un déplacement infra → serveur laisse une suppression dans infra, mais l'entrée vit
    à destination (la lecture l'a trouvée). Déplacée puis supprimée : la suppression la plus
    récente, celle qui l'a fait disparaître.

    Une suppression ACQUITTÉE que le clone n'a pas encore reçue (fetch d'après écriture en échec)
    vit dans les écritures en attente, pas encore dans l'historique : elle est nommée d'abord
    (re-revue Codex du 2026-09-28)."""
    for m in magasins_secrets():
        attente = ctx.en_attente(ci.chemin(m, id_))
        if attente is not None and attente.get("version") is None:
            return attente["commit"]
    suppressions = []
    for m in magasins_secrets():
        hist = ctx.git.historique(commit, ci.chemin(m, id_))
        if hist and hist[0].statut == "D":
            suppressions.append(hist[0].commit)
    plus_recente = None
    for s in suppressions:
        if plus_recente is None or ctx.git.est_ancetre(plus_recente, s):
            plus_recente = s
    return plus_recente


def _presse_papier(ctx: Contexte, valeur: str) -> None:
    """Seulement en usage interactif (stdout = terminal) : un agent qui capture stdout n'a que
    faire du presse-papier, et l'écraserait des milliers de fois (règle de l'ancienne CLI)."""
    if os.environ.get("COFFRE_NO_CLIP") == "1":
        return
    if not (sys.stdout.isatty() or os.environ.get("COFFRE_CLIP") == "1"):
        return
    if not os.path.exists(ctx.config.pbcopy):
        return
    r = processus.lancer([ctx.config.pbcopy], entree=valeur.encode("utf-8"), borne=5)
    if r.ok:
        avertir("(copié dans le presse-papier)")


# ── noms ───────────────────────────────────────────────────────────────────────────────────

def lister_services(ctx: Contexte) -> int:
    ctx.preparer_lecture()
    meta = cache.secrets(ctx, Lecteur(ctx))
    noms = sorted(cache.services(meta))
    ecrire_stdout("".join(n + "\n" for n in noms).encode("utf-8"))
    return 0


def lister_champs(ctx: Contexte, service: str) -> int:
    try:
        s = ci.norm(service)
    except ci.ErreurIdentite as e:
        raise ErreurCoffre(USAGE, "nom refusé : %s" % e) from None
    ctx.preparer_lecture()
    parservice = cache.services(cache.secrets(ctx, Lecteur(ctx)))
    if s not in parservice:
        avertir("service « %s » absent" % s)
        return ABSENT
    ecrire_stdout("".join(c + "\n" for c in sorted(parservice[s])).encode("utf-8"))
    return 0


# ── Dashboard : logins, reveal, history ────────────────────────────────────────────────────

# Où chercher le compagnon d'un secret `<label>_password`. Les noms PROPRES au label passent
# d'abord (un service qui a `admin_user` et `login_username` porte deux comptes distincts), puis
# les noms du service entier. Tous doivent être reconnus par `cache.COMPAGNON`, sinon le cache
# ne garde pas la valeur. Cas vécu : `caisse_suivi` range son compte sous `login_username`,
# que l'ancienne liste (`<label>_user`, `email`, `user`, `username`) ignorait, si bien que Coffre.app
# montrait le mot de passe de la caisse sans identifiant.
_SUFFIXES_IDENTIFIANT = ("_user", "_username", "_email")
_GENERIQUES_IDENTIFIANT = ("email", "user", "username")
_SUFFIXES_URL = ("_url",)
_GENERIQUES_URL = ("url",)


def _premier_compagnon(compagnon, label: str, suffixes: Tuple[str, ...], generiques: Tuple[str, ...]) -> str:
    """Le premier compagnon NON VIDE : `<label><suffixe>` d'abord (seulement si le secret a un
    label : `password` seul n'en a pas, et `_user` n'est pas un nom), puis les noms génériques.
    Un compagnon présent mais vide ne masque plus un suivant rempli."""
    noms = tuple(label + s for s in suffixes) if label else ()
    for nom in noms + generiques:
        v = compagnon(nom)
        if v:
            return v
    return ""


# Ce que l'INVENTAIRE range comme simple réglage : `_CONFIG`, sauf une adresse qui porte elle-même un accès (base, webhook,
# agenda privé). Tout le reste se montre : le 15/12, la liste cachait de vrais secrets aux noms libres (`cles`, `env_file`,
# mots de passe MariaDB rangés au nom de leur base). L'oubli est pire que le bruit.
_URL_SECRETE = re.compile(r"(^|_)(db|database|redis|webhook|ical|push|veilleur)(_.*)?_url$", re.I)


def _a_montrer(champ: str) -> bool:
    return bool(_URL_SECRETE.search(champ)) or not _CONFIG.search(champ)


def _logins_pro_detail(meta: Dict[str, Dict], tout: bool = False) -> List[Tuple[Dict, str, str]]:
    """Les comptes de l'infra, chacun avec son SERVICE et son CHAMP à part : `inventaire` en a
    besoin pour ranger un service sans URL sous son nom. Ils ne vont PAS dans le dictionnaire du
    compte : `logins --target pro` a un contrat fermé (lu par le Dashboard)."""
    # `tout` = l'inventaire, sans le filtre par nom de `logins`.
    sortie = []
    for service, champs in cache.services(meta).items():
        def compagnon(nom: str, champs=champs) -> Optional[str]:
            e = champs.get(nom)
            return e[1].get("compagnon", "") if e is not None else None

        for champ, (id_, m) in champs.items():
            if not m.get("a_valeur"):
                continue
            if not (_a_montrer(champ) if tout else _SECRET.search(champ) and not _CONFIG.search(champ)):
                continue
            label = re.sub(r"_?password$", "", champ)
            username = _premier_compagnon(compagnon, label, _SUFFIXES_IDENTIFIANT, _GENERIQUES_IDENTIFIANT)
            url = _premier_compagnon(compagnon, label, _SUFFIXES_URL, _GENERIQUES_URL)
            sortie.append(({"id": id_, "name": service if label == "" else "%s / %s" % (service, label),
                            "username": username, "url": url,
                            "updated_at": m.get("modifie") or m.get("ecrit"), "has_password": True},
                           service, label))
    return sorted(sortie, key=lambda x: _cle_tri(x[0]["name"]))


def _logins_pro(meta: Dict[str, Dict]) -> List[Dict]:
    return [login for login, _, _ in _logins_pro_detail(meta)]


def _logins_perso(meta: Dict[str, Dict]) -> List[Dict]:
    sortie = []
    for cle, m in meta.items():
        id_ = cle.split("/", 1)[1]
        if m.get("type") == "site":
            sortie.append({"id": id_, "name": m["site"], "username": m.get("login_original", ""),
                           "url": m.get("url", ""), "updated_at": m.get("modifie") or m.get("ecrit"),
                           "has_password": bool(m.get("a_valeur"))})
        else:
            sortie.append({"id": id_, "name": m.get("nom_original", ""), "username": "", "url": "",
                           "updated_at": m.get("modifie") or m.get("ecrit"),
                           "has_password": bool(m.get("a_valeur"))})
    return sorted(sortie, key=lambda x: _cle_tri(x["name"]))


def logins(ctx: Contexte, cible: str) -> int:
    _magasins(cible)
    ctx.preparer_lecture()
    if cible == "pro":
        ecrire_json(_logins_pro(cache.secrets(ctx, Lecteur(ctx))))
    else:
        lecteur = Lecteur(ctx, objet_perso="liste des comptes (logins)")
        ecrire_json(_logins_perso(cache.perso(ctx, lecteur)))
    return 0


# ── inventaire : UNE seule liste (perso + infra), rattachée à l'hôte ─────────────────────────

_SANS_USERINFO = re.compile(r"^([A-Za-z][A-Za-z0-9+.-]*://)[^/@\s]*@")


def _inventaire_ligne(login: Dict, perimetre: str, service: str = "", champ: str = "") -> Dict:
    """Une ligne de la liste unique. L'hôte se dérive de l'URL par la MÊME règle que tout le coffre
    (`ci.hote_canonique`, jamais une seconde). Le `groupe` est la clé sous laquelle la ligne se
    range dans la liste : l'HÔTE s'il y en a un, SINON le nom du SERVICE (infra sans URL, comme
    `agent_pilote` et ses ~30 clés — une seule ligne, pas trente). Seule une entrée qui n'a NI
    hôte NI service (une note perso) reste « à ranger » (`groupe` vide).
    `url` est l'adresse RÉELLE de l'entrée (schéma et chemin compris) : l'écran ouvre CELLE-LÀ, jamais
    « https:// » + l'hôte (un outil local en http sur un port cassait le lien). Le cache la garde
    déjà sans userinfo ; on le retire encore ici, par défense : un identifiant ou un mot de passe
    glissé dans une URL ne sort jamais de la CLI.
    Clés FERMÉES : {id, hote, groupe, service, champ, url, libelle, identifiant, perimetre, has_password}."""
    url = login.get("url") or ""
    hote = ""
    if url:
        try:
            hote = ci.hote_canonique(url)
        except ci.ErreurIdentite:
            hote = ""
    return {"id": login["id"], "hote": hote, "groupe": hote or service,
            "service": service, "champ": champ, "url": _SANS_USERINFO.sub(r"\1", url.strip()),
            "libelle": login["name"],
            "identifiant": login["username"], "perimetre": perimetre,
            "has_password": login["has_password"]}


def inventaire(ctx: Contexte, perimetre: Optional[str]) -> int:
    """UNE liste de TOUTES les entrées du coffre (perso + infra/serveur), chacune rangée sous son
    GROUPE — l'hôte, ou le nom de service pour l'infra sans URL. Pour Coffre.app (une seule liste,
    plus d'onglets Pro/Privé). Réunit `_logins_pro` et `_logins_perso` — pas de règle jumelle. Tri :
    groupes par ordre alpha (capitales ASCII abaissées), les entrées sans groupe (« à ranger ») en DERNIER.

    `--perimetre infra` rend l'infra SEULE, lisible sans la clé perso : les secrets que les agents
    utilisent restent visibles coffre verrouillé (l'écran s'en sert pour l'état verrouillé). Sans
    drapeau — ou `--perimetre perso` — exige la clé perso (session Coffre.app, ou enclave)."""
    if perimetre not in (None, "perso", "infra"):
        raise ErreurCoffre(USAGE, "usage : coffre inventaire [--perimetre perso|infra]")
    ctx.preparer_lecture()
    lignes: List[Dict] = []
    if perimetre in (None, "infra"):
        for login, service, champ in _logins_pro_detail(cache.secrets(ctx, Lecteur(ctx)), tout=True):
            lignes.append(_inventaire_ligne(login, "infra", service, champ))
    if perimetre in (None, "perso"):
        lecteur = Lecteur(ctx, objet_perso="inventaire du coffre (liste des comptes)")
        ctx.cles_perso(lecteur.objet_perso)
        for login in _logins_perso(cache.perso(ctx, lecteur)):
            lignes.append(_inventaire_ligne(login, "perso"))
    lignes.sort(key=lambda x: (x["groupe"] == "", _cle_tri(x["groupe"]), _cle_tri(x["libelle"])))
    ecrire_json(lignes)
    return 0


def reconnaitre(ctx: Contexte, valeur: str) -> int:
    """Où cette valeur est-elle déjà rangée ? Des NOMS (`[{"service", "champ"}]`, vide si nulle part), jamais la valeur. Infra
    seulement : lisible sans la clé perso, donc coffre verrouillé. Appelée par l'extension Chrome avant de proposer une clé."""
    ctx.preparer_lecture()
    ecrire_json([{"service": s, "champ": c} for s, c in cache.meme_valeur(ctx, Lecteur(ctx), "", valeur)])
    return 0


def _refuser_doublon(ctx: Contexte, lecteur: Lecteur, service: str, champ: str, valeur: str) -> None:
    try:
        ailleurs = cache.meme_valeur(ctx, lecteur, champ, valeur)
    except ErreurCoffre:
        return  # une AUTRE entrée illisible n'empêche pas d'écrire celle-ci ; sa propre lecture le dira
    if ailleurs:
        raise ErreurCoffre(USAGE, "cette valeur est déjà rangée sous %s : utilise-la, ou --force pour la ranger aussi sous %s.%s"
                           % (", ".join("%s.%s" % x for x in ailleurs[:3]), service, champ))


def _trouver(lecteur: Lecteur, cible: str, id_: str) -> Optional[str]:
    return lecteur.magasin_de(id_, _magasins(cible))


def reveal(ctx: Contexte, cible: str, id_: Optional[str], version: Optional[str]) -> int:
    id_ = _id(id_)
    ctx.preparer_lecture()
    lecteur = Lecteur(ctx, objet_perso="mot de passe du compte %s…" % id_[:8])
    if cible == "perso":
        ctx.cles_perso(lecteur.objet_perso)
    magasin = _trouver(lecteur, cible, id_)
    if magasin is None:
        avertir("entrée %s… absente" % id_[:8])
        return ABSENT
    if version:
        vs = historique.versions(lecteur, magasin, id_)
        choisie = [v for v in vs if v.sha == version]
        if not choisie:
            avertir("version %s absente de l'historique de cette entrée" % version[:12])
            return ABSENT
        valeur = choisie[0].champs["valeur"]
    else:
        champs = lecteur.lire(magasin, id_)
        if champs is None:
            return ABSENT
        valeur = champs["valeur"]
    ecrire_stdout(ci.sortie_lecture(valeur))
    return 0


def history(ctx: Contexte, cible: str, id_: Optional[str]) -> int:
    id_ = _id(id_)
    ctx.preparer_lecture()
    lecteur = Lecteur(ctx, objet_perso="historique du compte %s…" % id_[:8])
    if cible == "perso":
        ctx.cles_perso(lecteur.objet_perso)
    magasin = _trouver(lecteur, cible, id_)
    if magasin is None:
        avertir("entrée %s… absente" % id_[:8])
        return ABSENT
    ecrire_json(historique.elements(historique.versions(lecteur, magasin, id_), ctx.config.auteur))
    return 0


# ── santé : mots de passe fuités (Have I Been Pwned, k-anonymat) ─────────────────────────────

def sante_fuites(ctx: Contexte, cible: str, en_json: bool, tout: bool = False,
                 progression: bool = False) -> int:
    """Confronte chaque mot de passe d'un magasin à Have I Been Pwned, EN K-ANONYMAT (fuites.py) :
    aucun mot de passe, aucun hash complet ne quitte le Mac. Chaque valeur est lue par le MÊME
    chemin vérifié que `reveal` (sceau, chaîne, anti-rejeu) — en perso, exige donc la session ou
    l'enclave. Rend, par entrée : nombre de fuites (0 si absent) et un statut d'erreur réseau
    DISTINCT de « 0 fuite » (jamais « sûr » sur un échec). JSON à clés fermées pour Coffre.app.

    Incrémental : un résultat MÉMORISÉ (fuites.py) est repris sans relecture ni appel réseau si la
    version vérifiée de l'entrée (empreinte du blob, lue dans le cache) n'a pas changé, qu'aucune
    écriture n'est en attente pour elle et que son contrôle a moins de 30 jours. `tout` recontrôle
    tout. `progression` annonce l'avancement sur stderr (des nombres seulement)."""
    magasins = _magasins(cible)
    ctx.preparer_lecture()
    lecteur = Lecteur(ctx, objet_perso="contrôle des fuites de mots de passe (Have I Been Pwned)")
    if cible == "perso":
        ctx.cles_perso(lecteur.objet_perso)
        meta = cache.perso(ctx, lecteur)
        comptes = _logins_perso(meta)
        ident = ctx.cles_perso(lecteur.objet_perso).identite
        chiffrer = lambda b: ctx.age.chiffrer_pour_identite(b, ident)  # noqa: E731
        dechiffrer = lambda b: ctx.age.dechiffrer_memoire(b, ident)  # noqa: E731
    else:
        meta = cache.secrets(ctx, lecteur)
        comptes = _logins_pro(meta)
        cle = ctx.config.cle_infra
        chiffrer = lambda b: ctx.age.chiffrer_pour_fichier_identite(b, cle)  # noqa: E731
        dechiffrer = lambda b: ctx.age.dechiffrer_fichier(b, cle)  # noqa: E731
    fichier_memoire = ctx.config.chemin_etat("fuites-%s.age" % ("perso" if cible == "perso" else "infra"))

    # La version VÉRIFIÉE de chaque entrée vient du cache (clé « <magasin>/<id> », champ `blob`,
    # posé par une lecture à chaîne complète) : la connaître ne coûte aucun sous-processus. Le
    # premier magasin de `magasins` gagne, comme `magasin_de`.
    version_de: Dict[str, Tuple[str, Optional[str]]] = {}
    for cle_meta, m in meta.items():
        mag, id_ = cle_meta.split("/", 1)
        if id_ not in version_de or magasins.index(mag) < magasins.index(version_de[id_][0]):
            version_de[id_] = (mag, m.get("blob"))
    en_attente = set(ctx.etat.lire()["en_attente"])  # chemins dont la valeur n'est pas celle du cache
    memoire = fuites.charger_memoire(fichier_memoire, dechiffrer)
    maintenant = time.time()

    repris: Dict[str, Dict] = {}
    a_lire: List[Dict] = []
    for c in comptes:
        if not c["has_password"]:
            continue
        mag, version = version_de.get(c["id"], (None, None))
        memo = memoire.get("%s/%s" % (mag, c["id"])) if mag else None
        if (not tout and mag and ci.chemin(mag, c["id"]) not in en_attente
                and fuites.reprenable(memo, version, maintenant)):
            repris[c["id"]] = memo
        else:
            a_lire.append(c)

    # Lecture VÉRIFIÉE de chaque valeur à contrôler (le chemin de reveal), jamais depuis le cache :
    # le cache ne porte que des métadonnées, pas la valeur secrète (cache.py). Le mot de passe est
    # `valeur` privée de ses fins de ligne finales — ce que la lecture (`sortie_lecture`) traite
    # comme la valeur, donc ce que l'utilisateur utilise réellement.
    #
    # EN PARALLÈLE : chaque lecture lance cinq sous-processus (git ×4, age), ~0,18 s l'une ; en
    # série, un coffre privé de ~1 400 comptes en demandait ~4 min (mesuré le 30/09, profil à
    # l'appui) et Coffre.app coupait avant la fin. La vérification est INCHANGÉE — même
    # `lecteur.lire` par entrée —, seules les attentes se recouvrent. Les clés sont chargées ICI,
    # avant les fils : leur chargement paresseux (`Contexte._secret`, `_perso`) n'est pas gardé
    # contre deux fils qui le déclencheraient ensemble.
    for m in magasins:
        lecteur.famille(m)
    if progression:  # d'abord ce qui est repris de la mémoire, pour que l'écran le dise tout de suite
        fuites.annoncer("repris", len(repris), len(repris) + len(a_lire))
    progres = fuites.Progres("lecture", len(a_lire), progression)

    def lire_un(c: Dict) -> Optional[Tuple[Dict, str, str, str]]:
        try:
            magasin = lecteur.magasin_de(c["id"], magasins)
            champs = lecteur.lire(magasin, c["id"]) if magasin else None
        finally:
            progres.un()
        if champs is None:
            return None
        mot = champs["valeur"].rstrip("\r\n")
        return (c, mot, magasin, champs["_blob"]) if mot != "" else None

    # Un défaut d'intégrité (code 8) lève dans `map` : les lectures pas encore commencées sont
    # ANNULÉES (`cancel_futures`), celles en vol finissent, puis l'erreur remonte telle quelle —
    # la commande échoue comme en série, sans lire le reste du magasin ni toucher à la mémoire.
    pool = ThreadPoolExecutor(max_workers=LECTURES_PARALLELES)
    try:
        lus = list(pool.map(lire_un, a_lire))
    finally:
        pool.shutdown(wait=True, cancel_futures=True)
    a_verifier = [x for x in lus if x is not None]

    resultats = fuites.compter_fuites(ctx.config.hibp_base, ctx.config.borne_hibp,
                                      [(c["id"], mot) for c, mot, _m, _v in a_verifier],
                                      progression=progression)
    horodatage = maintenant_iso()
    controles: Dict[str, Tuple[fuites.Fuite, str, str]] = {}
    for c, _mot, mag, version in a_verifier:  # `_mot` reste local : jamais rendu, jamais journalisé
        controles[c["id"]] = (resultats[c["id"]], mag, version)

    # La mémoire suivante : les résultats repris, les contrôles aboutis (jamais un échec réseau,
    # qui n'est pas un résultat), et rien d'une entrée qui n'est plus au coffre.
    nouvelle: Dict[str, Dict] = {}
    entrees_sortie: List[Dict] = []
    fuitees = erreurs = 0
    for c in comptes:
        cle_memo = "%s/%s" % (version_de.get(c["id"], ("", None))[0], c["id"])
        if c["id"] in repris:
            memo = repris[c["id"]]
            nouvelle[cle_memo] = memo
            entrees_sortie.append({"id": c["id"], "name": c["name"], "username": c.get("username", ""),
                                   "fuites": memo["fuites"], "statut": "verifie", "verifie_le": memo["le"]})
            fuitees += memo["fuites"] > 0
            continue
        if c["id"] not in controles:
            continue  # sans mot de passe, ou valeur vide : pas contrôlée (comme avant)
        r, mag, version = controles[c["id"]]
        if not r.erreur:
            nouvelle["%s/%s" % (mag, c["id"])] = {"version": version, "fuites": r.fuites, "le": horodatage}
        entrees_sortie.append({"id": c["id"], "name": c["name"], "username": c.get("username", ""),
                               "fuites": (None if r.erreur else r.fuites),
                               "statut": ("erreur_reseau" if r.erreur else "verifie"),
                               "verifie_le": (None if r.erreur else horodatage)})
        if r.erreur:
            erreurs += 1
        elif r.fuites > 0:
            fuitees += 1
    fuites.enregistrer_memoire(fichier_memoire, chiffrer, nouvelle, ecrire_atomique)

    rapport = {"cible": cible, "total": len(entrees_sortie), "fuites": fuitees, "erreurs": erreurs,
               "repris": len(repris), "entrees": entrees_sortie}
    if en_json:
        ecrire_json(rapport)
    else:
        _rapport_fuites_texte(rapport)
    return 0


def _rapport_fuites_texte(rapport: Dict) -> None:
    """Résumé + une ligne par entrée FUITÉE ou en erreur (jamais une valeur, jamais un hash)."""
    cible = "privé" if rapport["cible"] == "perso" else "pro"
    ecrire_stdout(("coffre %s : %d mot(s) de passe contrôlé(s), %d fuité(s), %d contrôle(s) impossible(s)\n"
                   % (cible, rapport["total"], rapport["fuites"], rapport["erreurs"])).encode("utf-8"))
    lignes = []
    for e in rapport["entrees"]:
        nom = e["name"] or e["id"][:8]
        if e["statut"] == "erreur_reseau":
            lignes.append("  ? %s — contrôle impossible (réseau)" % nom)
        elif e["fuites"]:
            qui = (" — " + e["username"]) if e["username"] else ""
            lignes.append("  ⚠ %s — vu %d fois dans des fuites%s" % (nom, e["fuites"], qui))
    if lignes:
        ecrire_stdout(("\n".join(lignes) + "\n").encode("utf-8"))


# ── recherche : métadonnées seulement (R2) ─────────────────────────────────────────────────

def find(ctx: Contexte, requete: str) -> int:
    if len(requete) < 2:
        raise ErreurCoffre(USAGE, "usage : coffre find <requête ≥ 2 caractères>")
    ctx.preparer_lecture()
    q = _cle_tri(requete)
    sortie = [{k: l[k] for k in ("id", "name", "username", "url")}
              for l in _logins_pro(cache.secrets(ctx, Lecteur(ctx)))
              if q in _cle_tri(l["name"])]
    ecrire_json(sortie[:25])
    return 0


def recherche_perso(ctx: Contexte, requete: str) -> List[Dict]:
    """Métadonnées des comptes perso qui contiennent la requête — JAMAIS un mot de passe (R2).
    Servie à `site-find` et à l'hôte natif Chrome."""
    if len(requete) < 2:
        raise ErreurCoffre(USAGE, "usage : coffre site-find <requête ≥ 2 caractères>")
    ctx.preparer_lecture()
    # Le libellé de l'invite est dit sur stderr (R18) : il nomme l'ACTE, jamais la requête — une
    # recherche porte souvent un nom de site ou un identifiant (revue Codex de d5838c8).
    lecteur = Lecteur(ctx, objet_perso="recherche de comptes")
    q = _cle_tri(requete)
    return [{k: l[k] for k in ("id", "name", "username", "url")}
            for l in _logins_perso(cache.perso(ctx, lecteur))
            if q in _cle_tri("%s %s %s" % (l["name"], l["url"], l["username"]))][:25]


def site_find(ctx: Contexte, requete: str) -> int:
    ecrire_json(recherche_perso(ctx, requete))
    return 0


# ── écritures ──────────────────────────────────────────────────────────────────────────────

def add(ctx: Contexte, service: str, champ: str, valeur: str, force: bool,
        decl: Optional[attribution.Attribution] = None, par_moi: bool = False) -> int:
    s, c = _canon(service, champ)
    qui = attribution.resoudre(ctx, decl, par_moi, "%s.%s" % (s, c))
    auteur, motif, lieu = qui.auteur, qui.motif, qui.lieu

    def planifier(lecteur: Lecteur) -> Plan:
        famille = ctx.cles_secret()
        id_, magasin, champs = lecteur.trouver_secret(s, c)
        if champs is not None:
            if champs["valeur"] == valeur:
                return Plan(deja_fait=True)
            if not force:
                raise ErreurCoffre(ABSENT, "%s.%s existe déjà — --force pour écraser" % (s, c))
            e = entrees.version(dict(entrees.reprendre(champs), valeur=valeur), auteur, champs["_blob"],
                                valeur_saisie=True, motif=motif, lieu=lieu)
            return Plan([construire_put(ctx, magasin, id_, e, famille, champs["_blob"])])
        # R2 : une entrée créée ici naît dans `infra`. Si le périmètre de CE processus (`--magasin`) ne couvre pas infra,
        # ou si l'identité vit déjà dans un magasin HORS périmètre (la recherche ne le voit pas : sans ce contrôle
        # l'ajout créerait un doublon dans infra), rien ne s'écrit — jamais un contournement du périmètre par `add`.
        if "infra" not in magasins_secrets():
            raise ErreurCoffre(USAGE, "--magasin %s : « add » écrit dans infra, hors de ce périmètre" % "+".join(magasins_secrets()))
        ailleurs = [m for m in MAGASINS_SECRETS if m not in magasins_secrets() and lecteur.blob(m, id_)[0] is not None]
        if ailleurs:
            raise ErreurCoffre(USAGE, "%s.%s vit dans le magasin « %s », hors du périmètre de ce processus (--magasin %s) : "
                                      "refusé, rien n'a été écrit" % (s, c, ailleurs[0], "+".join(magasins_secrets())))
        if not force:
            _refuser_doublon(ctx, lecteur, s, c, valeur)
        prec = chaine.precedent_pour_ecriture(ctx.git, lecteur.commit, ci.chemin("infra", id_))
        e = entrees.version({"type": "secret", "service": s, "champ": c, "valeur": valeur}, auteur, prec,
                            valeur_saisie=True, motif=motif, lieu=lieu)
        return Plan([construire_put(ctx, "infra", id_, e, famille, "absent")])

    plan = ecriture.ecrire(ctx, planifier)
    avertir("✓ %s.%s %s" % (s, c, "déjà à jour" if plan.deja_fait else "enregistré dans le coffre"))
    return 0


CHAMPS_PRO = ("value", "valeur", "password")
CHAMPS_PERSO = ("username", "url", "password", "note")


def set_(ctx: Contexte, cible: str, id_: Optional[str], changements: Dict[str, str],
         decl: Optional[attribution.Attribution] = None, par_moi: bool = False) -> int:
    """Tous les champs en UN appel (R11). Changer l'identité d'un compte = DÉPLACER : un lot
    {suppression de l'ancien id, écriture du nouveau} dont le clair porte `precedent_id`.
    Rend {"id": <id après>, "deplace": bool} sur stdout."""
    id_ = _id(id_)
    _magasins(cible)
    permis = CHAMPS_PRO if cible == "pro" else CHAMPS_PERSO
    inconnus = [k for k in changements if k not in permis]
    if inconnus or not changements:
        raise ErreurCoffre(USAGE, "champs attendus pour %s : %s" % (cible, ", ".join(permis)))
    objet = "modification du compte %s…" % id_[:8]
    qui = attribution.resoudre(ctx, decl, par_moi, objet)
    auteur, motif, lieu = qui.auteur, qui.motif, qui.lieu

    def planifier(lecteur: Lecteur) -> Plan:
        magasin = _trouver(lecteur, cible, id_)
        champs = lecteur.lire(magasin, id_) if magasin else None
        if champs is None:
            raise ErreurCoffre(ABSENT, "entrée %s… absente" % id_[:8])
        famille = lecteur.famille(magasin)
        if cible == "pro":
            nv = next(changements[k] for k in CHAMPS_PRO if k in changements)
            if nv == champs["valeur"]:
                return Plan(deja_fait=True, resultat={"id": id_, "deplace": False})
            e = entrees.version(dict(entrees.reprendre(champs), valeur=nv), auteur, champs["_blob"], valeur_saisie=True,
                                motif=motif, lieu=lieu)
            return Plan([construire_put(ctx, magasin, id_, e, famille, champs["_blob"])],
                        resultat={"id": id_, "deplace": False})
        base = entrees.reprendre(champs)
        nouvelle = dict(base)
        valeur_saisie = False
        if "password" in changements:
            nouvelle["valeur"] = changements["password"]
            valeur_saisie = changements["password"] != champs["valeur"]
        if "note" in changements:
            if changements["note"]:
                nouvelle["note"] = changements["note"]
            else:
                nouvelle.pop("note", None)
        if champs["type"] == "site":
            nouvelle, id_neuf = _site_modifie(nouvelle, champs, changements, famille)
        elif "username" in changements or "url" in changements:
            raise ErreurCoffre(USAGE, "une note n'a ni identifiant ni URL")
        else:
            id_neuf = id_
        if id_neuf == id_:
            if nouvelle == base:
                return Plan(deja_fait=True, resultat={"id": id_, "deplace": False})
            e = entrees.version(nouvelle, auteur, champs["_blob"], valeur_saisie=valeur_saisie, motif=motif, lieu=lieu)
            return Plan([construire_put(ctx, magasin, id_, e, famille, champs["_blob"])],
                        resultat={"id": id_, "deplace": False})
        if lecteur.blob(magasin, id_neuf)[0] is not None:
            raise ErreurCoffre(ABSENT, "l'identité cible existe déjà (%s…) : conflit à trancher" % id_neuf[:8])
        e = entrees.version(nouvelle, auteur, champs["_blob"], valeur_saisie=valeur_saisie, precedent_id=id_,
                            motif=motif, lieu=lieu)
        suppression = ecriture.Operation("delete", magasin, id_, champs["_blob"])
        ecriture_neuve = construire_put(ctx, magasin, id_neuf, e, famille, "absent")
        return Plan([suppression, ecriture_neuve], resultat={"id": id_neuf, "deplace": True})

    if cible == "perso":
        ctx.cles_perso(objet)
    plan = ecriture.ecrire(ctx, planifier, objet_perso=objet)
    ecrire_json(plan.resultat)
    avertir("✓ entrée %s" % ("inchangée" if plan.deja_fait else ("déplacée vers %s…" % plan.resultat["id"][:8]
                                                                  if plan.resultat.get("deplace") else "mise à jour")))
    return 0


def _site_modifie(nouvelle: Dict, champs: Dict, changements: Dict[str, str], famille) -> Tuple[Dict, str]:
    login_saisi = changements.get("username")
    url = changements.get("url")
    hote = champs["site"]
    if url is not None:
        try:
            hote = ci.hote_canonique(url)
        except ci.ErreurIdentite as e:
            raise ErreurCoffre(USAGE, "URL refusée : %s" % e) from None
        anciennes = list(champs.get("url") or [])
        nouvelle["url"] = [url] + [u for u in anciennes[1:] if u != url]
        nouvelle["site"] = hote
    if login_saisi is not None:
        try:
            login = ci.norm(login_saisi)
        except ci.ErreurIdentite as e:
            raise ErreurCoffre(USAGE, "identifiant refusé : %s" % e) from None
        nouvelle["login"] = login
        if login_saisi != login:
            nouvelle["login-original"] = login_saisi
        else:
            nouvelle.pop("login-original", None)
    id_neuf = ci.identifiant(famille.k_id, "site", nouvelle["site"] + "|" + nouvelle.get("login", ""))
    return nouvelle, id_neuf


def delete(ctx: Contexte, cible: str, id_: Optional[str], decl: Optional[attribution.Attribution] = None,
           par_moi: bool = False) -> int:
    """Supprimer est une écriture comme `add`/`set` : QUI et POURQUOI (revue AVAL R8). Sans `--auteur`/`--motif`, la preuve
    est celle de l'utilisateur (session, enclave) — jamais la porte appareil (R1). L'auteur n'entre pas dans le commit : FORMAT § 8
    pose l'APPAREIL comme auteur et ferme le message ; il est dit à l'écran, avec le motif, et c'est tout ce que la
    suppression peut porter (la valeur supprimée, elle, reste dans l'historique git)."""
    id_ = _id(id_)
    _magasins(cible)
    objet = "suppression du compte %s…" % id_[:8]
    if cible == "perso":
        ctx.cles_perso(objet)  # supprimer un compte perso reste un geste de l'utilisateur (Touch ID)
    qui = attribution.resoudre(ctx, decl, par_moi, objet)

    def planifier(lecteur: Lecteur) -> Plan:
        magasin = _trouver(lecteur, cible, id_)
        if magasin is None:
            raise ErreurCoffre(ABSENT, "entrée %s… absente" % id_[:8])
        sha = lecteur.blob(magasin, id_)[0]
        return Plan([ecriture.Operation("delete", magasin, id_, sha)])

    ecriture.ecrire(ctx, planifier, objet_perso=objet)
    avertir("✓ entrée %s… supprimée (ses versions restent dans l'historique) · par %s%s"
            % (id_[:8], "toi" if qui.par_proprietaire else qui.auteur, "" if qui.motif is None else " · motif : %s" % qui.motif))
    return 0


def _ranger_site(ctx: Contexte, lecteur: Lecteur, famille, qui: attribution.Attribution, url: str, identifiant: str,
                 mot_de_passe: str, note: str) -> Tuple[Optional[ecriture.Operation], Dict]:
    """L'opération qui range UN compte, ou None s'il y est déjà à l'identique. Cherche d'abord « une entrée couvre-t-elle déjà
    cet hôte + ce login ? » (FORMAT § 4.3) : identité exacte, puis alias (lignes `url:` d'une autre entrée)."""
    hote, login, canon = ci.canon_site(url, identifiant)
    auteur, motif, lieu = qui.auteur, qui.motif, qui.lieu
    id_ = ci.identifiant(famille.k_id, "site", canon)
    champs = lecteur.lire("perso", id_)
    if champs is None:
        alias = [cle.split("/", 1)[1] for cle, m in cache.perso(ctx, lecteur).items()
                 if m.get("type") == "site" and m.get("login") == login and hote in (m.get("hotes") or [])]
        if len(alias) > 1:
            raise ErreurCoffre(CONFLIT, "plusieurs entrées couvrent %s pour cet identifiant : à trancher" % hote)
        if alias:
            id_ = alias[0]
            champs = lecteur.lire("perso", id_)
    if champs is not None:
        e = entrees.reprendre(champs)
        if url not in e["url"]:
            e["url"] = e["url"] + [url]
        e["valeur"] = mot_de_passe
        if note:
            e["note"] = note
        if e == entrees.reprendre(champs):
            return None, {"id": id_, "cree": False}
        e = entrees.version(e, auteur, champs["_blob"], valeur_saisie=mot_de_passe != champs["valeur"],
                            motif=motif, lieu=lieu)
        return construire_put(ctx, "perso", id_, e, famille, champs["_blob"]), {"id": id_, "cree": False}
    e = {"type": "site", "site": hote, "login": login, "url": [url], "valeur": mot_de_passe}
    if identifiant != login:
        e["login-original"] = identifiant
    if note:
        e["note"] = note
    prec = chaine.precedent_pour_ecriture(ctx.git, lecteur.commit, ci.chemin("perso", id_))
    e = entrees.version(e, auteur, prec, valeur_saisie=True, motif=motif, lieu=lieu)
    return construire_put(ctx, "perso", id_, e, famille, "absent"), {"id": id_, "cree": True}


def ajouter_site(ctx: Contexte, url: str, identifiant: str, mot_de_passe: str, note: str = "",
                 decl: Optional[attribution.Attribution] = None) -> Dict:
    """Capture d'un identifiant de site (hôte natif, `site-add`). Rend {"id", "cree"}."""
    try:
        hote = ci.canon_site(url, identifiant)[0]
    except ci.ErreurIdentite as e:
        raise ErreurCoffre(USAGE, "URL ou identifiant refusé : %s" % e) from None
    objet = "nouvel identifiant pour %s" % hote
    cles = ctx.cles_perso(objet)
    # La capture passe par la porte perso (session ou enclave) : sans déclaration, c'est l'utilisateur.
    qui = attribution.resoudre(ctx, decl, False, objet)

    def planifier(lecteur: Lecteur) -> Plan:
        op, resultat = _ranger_site(ctx, lecteur, cles.famille, qui, url, identifiant, mot_de_passe, note)
        return Plan([op], resultat=resultat) if op else Plan(deja_fait=True, resultat=resultat)

    return ecriture.ecrire(ctx, planifier, objet_perso=objet).resultat


IMPORT_MAX = 1000  # un lot du service (API § 2) : un import est UNE écriture, entière ou refusée


def importer_sites(ctx: Contexte, comptes: List[Dict]) -> Dict:
    """Plusieurs comptes ({url, username, password}) en UNE écriture. Rend {"importes", "inchanges", "refuses": [{url, username,
    error}]} : un compte refusé (adresse illisible, ambigu) n'empêche pas les autres, et il est nommé."""
    if len(comptes) > IMPORT_MAX:
        raise ErreurCoffre(USAGE, "import : %d comptes au plus à la fois" % IMPORT_MAX)
    objet = "import de %d compte(s) de Chrome" % len(comptes)
    cles = ctx.cles_perso(objet)
    qui = attribution.resoudre(ctx, None, False, objet)

    def planifier(lecteur: Lecteur) -> Plan:
        operations: Dict[str, ecriture.Operation] = {}
        inchanges, refuses = 0, []
        for c in comptes:
            refus = {"url": c["url"], "username": c["username"]}
            try:
                op, resultat = _ranger_site(ctx, lecteur, cles.famille, qui, c["url"], c["username"], c["password"], "")
            except ci.ErreurIdentite as e:
                refuses.append(dict(refus, error="adresse ou identifiant illisible (%s)" % e))
                continue
            except ErreurCoffre as e:
                if e.code != CONFLIT:
                    raise
                refuses.append(dict(refus, error=e.message))
                continue
            if op is None:
                inchanges += 1
            elif resultat["id"] in operations:  # deux adresses du même site : une seule version par lot (R15)
                refuses.append(dict(refus, error="un autre compte choisi désigne la même fiche"))
            else:
                operations[resultat["id"]] = op
        return Plan(list(operations.values()), deja_fait=not operations,
                    resultat={"importes": len(operations), "inchanges": inchanges, "refuses": refuses})

    return ecriture.ecrire(ctx, planifier, objet_perso=objet).resultat
