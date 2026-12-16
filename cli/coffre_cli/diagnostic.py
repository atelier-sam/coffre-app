"""`coffre diagnostic` : ce que la CLI sait d'elle-même, sans jamais une valeur.

Tête du clone, âge du dernier fetch réussi, épingles contre la tête, alarmes, écritures en
attente, présence des clés (pas leur contenu), interpréteur, manifeste du paquet installé.
Code de sortie : 8 si une alarme tient ou si les épingles manquent, 3 si le fetch demandé a
échoué, 0 sinon — une sonde (Kuma) peut s'en servir telle quelle (R6).

`--accepter-recul` : après une restauration du serveur, l'utilisateur décide que la tête du serveur fait
foi ; c'est le SEUL endroit où la référence locale est déplacée en arrière (refspec `+`).
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from typing import Dict, List

from . import RACINE_PAQUET
from . import epingles as epingles_mod
from .codes import CONNEXION, INTEGRITE, REFUSE, USAGE, ErreurCoffre
from .config import resume
from .contexte import Contexte
from .gitoutil import REF_SUIVI

ALARMES_ACQUITTABLES = ("integrite", "ecriture_perdue", "version_inattendue", "age_refuse")


def verifier_manifeste(racine: str) -> Dict:
    chemin = os.path.join(racine, "MANIFESTE.json")
    if not os.path.exists(chemin):
        return {"etat": "absent (arbre de développement ?)"}
    try:
        with open(chemin, encoding="utf-8") as f:
            m = json.load(f)
        attendus = m["fichiers"]
    except (OSError, ValueError, KeyError):
        return {"etat": "illisible"}
    ecarts: List[str] = []
    for rel, sha in sorted(attendus.items()):
        p = os.path.join(racine, rel)
        try:
            with open(p, "rb") as f:
                if hashlib.sha256(f.read()).hexdigest() != sha:
                    ecarts.append("modifié : " + rel)
        except OSError:
            ecarts.append("absent : " + rel)
    for dossier in ("cli", "lib"):
        for base, _, fichiers in os.walk(os.path.join(racine, dossier)):
            for f in fichiers:
                rel = os.path.relpath(os.path.join(base, f), racine)
                if rel not in attendus and "__pycache__" not in rel:
                    ecarts.append("en trop : " + rel)
    return {"etat": "conforme" if not ecarts else "%d écart(s)" % len(ecarts), "commit": m.get("commit"),
            "fichiers": len(attendus), "ecarts": ecarts[:20]}


def _accepter_recul(ctx: Contexte) -> str:
    with ctx.etat.verrou(borne=ctx.config.borne_fetch_ecriture) as tenu:
        if not tenu:
            raise ErreurCoffre(CONNEXION, "verrou de l'appareil occupé")
        avant = ctx.git.resoudre()
        r = ctx.git.lancer(["fetch", "--porcelain", "--no-tags", "--no-write-fetch-head", ctx.git.url_distante(),
                            "+refs/heads/main:" + REF_SUIVI], borne=ctx.config.borne_fetch_ecriture)
        if not r.ok:
            raise ErreurCoffre(CONNEXION, "fetch impossible : recul non accepté")
        apres = ctx.git.resoudre()
        ctx.etat.modifier(lambda d: (ctx.etat.baisser(d, "recul"), d.update(dernier_fetch_reussi=time.time(),
                                                                              a_rafraichir=False)),
                          verrou_tenu=True)
    return "recul accepté : %s → %s" % ((avant or "∅")[:12], (apres or "∅")[:12])


def main(ctx: Contexte, opts: Dict[str, str]) -> int:
    messages: List[str] = []
    if "--accepter-recul" in opts:
        messages.append(_accepter_recul(ctx))
    if "--acquitter" in opts:
        type_ = opts["--acquitter"]
        if type_ not in ALARMES_ACQUITTABLES:
            raise ErreurCoffre(USAGE, "--acquitter : %s (les alarmes bloquantes se lèvent seules)" % ", ".join(ALARMES_ACQUITTABLES))

        def f(d: Dict) -> None:
            ctx.etat.baisser(d, type_)
            if type_ == "ecriture_perdue":
                d["en_attente"] = {}
        ctx.etat.modifier(f)
        messages.append("alarme « %s » acquittée" % type_)
    fetch_ok = None
    if "--hors-ligne" not in opts:
        try:
            fetch_ok = ctx.synchroniser(force=True, borne=ctx.config.borne_fetch)
        except ErreurCoffre as e:
            messages.append("fetch : %s" % e.message)
            fetch_ok = False
    d = ctx.etat.lire()
    tete = ctx.git.resoudre() if ctx.git.existe() else None
    rapport: Dict = {
        "interpreteur": "%s %s" % (sys.executable, sys.version.split()[0]),
        "paquet": RACINE_PAQUET,
        "manifeste": verifier_manifeste(RACINE_PAQUET),
        "configuration": resume(ctx.config),
        "clone": {
            "existe": ctx.git.existe(),
            "tete": tete,
            "dernier_fetch_reussi": _date(d.get("dernier_fetch_reussi")),
            "age_dernier_fetch_s": int(time.time() - d["dernier_fetch_reussi"]) if d.get("dernier_fetch_reussi") else None,
            "derniere_tentative": _date(d.get("derniere_tentative_fetch")),
            "derniere_erreur": d.get("derniere_erreur_fetch") or None,
            "fetch_de_ce_diagnostic": fetch_ok,
        },
        "cles": {"cle_infra": os.path.exists(ctx.config.cle_infra),
                 "identite_enclave": os.path.exists(ctx.config.identite_enclave)},
        "alarmes": d.get("alarmes", {}),
        "journal_alarmes": ctx.etat.dernieres_lignes(10),
        "en_attente": len(d.get("en_attente", {})),
        "messages": messages,
    }
    try:
        ep = ctx.epingles()
        a_la_tete = ctx.git.arbre(tete, list(epingles_mod.CHEMINS_V3)) if tete else {}
        rapport["epingles"] = {c: {"epingle": ep[c], "tete": a_la_tete.get(c), "egal": a_la_tete.get(c) == ep[c]}
                               for c in ctx.chemins_epingles()}
    except ErreurCoffre as e:
        rapport["epingles"] = {"erreur": e.message}
    if "--json" in opts:
        sys.stdout.write(json.dumps(rapport, ensure_ascii=False, indent=1) + "\n")
    else:
        _texte(rapport)
    if rapport["alarmes"] or "erreur" in rapport["epingles"]:
        return INTEGRITE  # une alarme, ou un appareil sans épingles : rien ne peut être vérifié
    if fetch_ok is False:
        return REFUSE if ctx.fetch_refuse else CONNEXION
    return 0


def _date(t) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(float(t))) if t else None


def _texte(r: Dict) -> None:
    w = sys.stdout.write
    w("interpréteur   %s\n" % r["interpreteur"])
    w("paquet         %s — manifeste : %s\n" % (r["paquet"], r["manifeste"].get("etat")))
    for e in r["manifeste"].get("ecarts", []):
        w("                 %s\n" % e)
    c = r["clone"]
    w("clone          %s — tête %s\n" % ("présent" if c["existe"] else "ABSENT", (c["tete"] or "∅")[:12]))
    w("dernier fetch  %s (il y a %s s)%s\n" % (c["dernier_fetch_reussi"] or "jamais", c["age_dernier_fetch_s"],
                                               "" if not c["derniere_erreur"] else " — dernière erreur : " + c["derniere_erreur"]))
    ep = r["epingles"]
    if "erreur" in ep:
        w("épingles       %s\n" % ep["erreur"])
    else:
        for chemin, v in ep.items():
            w("épingle        %-26s %s %s\n" % (chemin, v["epingle"][:12], "= tête" if v["egal"] else "≠ tête (%s)" % (v["tete"] or "absente")[:12]))
    w("clés           infra : %s · enclave : %s\n" % ("présente" if r["cles"]["cle_infra"] else "ABSENTE",
                                                       "configurée" if r["cles"]["identite_enclave"] else "absente"))
    w("en attente     %d écriture(s) acquittée(s) non encore reçue(s)\n" % r["en_attente"])
    if r["alarmes"]:
        for t, a in r["alarmes"].items():
            w("ALARME         %s : %s (depuis %s)\n" % (t, a.get("detail"), a.get("depuis")))
    else:
        w("alarmes        aucune\n")
    for m in r["messages"]:
        w("               %s\n" % m)
