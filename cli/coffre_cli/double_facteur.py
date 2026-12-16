"""LES CODES 2FA : un agent active la double authentification d'un compte et s'y connecte seul, sans passer par l'utilisateur.

Pourquoi : les agents doivent pouvoir tout faire, y compris créer et lire des clés 2FA, pour ne pas solliciter le propriétaire
et pour mieux sécuriser le système. Faute de cet outil, les comptes tenus par les agents
restaient SANS 2FA.

Une graine est un secret d'infra ordinaire (`service` + un champ nommé `totp` ou `2fa`) : même chiffrement, même signature,
même historique, aucun changement de format. Sa valeur est une adresse `otpauth://totp/…` normalisée. La graine ne ressort
pas : `coffre 2fa <service>` rend le CODE du moment, et `coffre <service> totp` est refusé (--graine pour un transfert). Un
code vu dans un transcript ne vaut plus rien une minute après ; une graine, si.

RFC 6238 (TOTP) et 4226 ; éprouvé sur leurs vecteurs (`tests/test_double_facteur.py`)."""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import re
import time
from dataclasses import dataclass
from typing import List, Optional
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit

from .codes import USAGE, ErreurCoffre

SCHEMA = "otpauth://"
CHAMP_DEFAUT = "totp"
# `otp_code_secret`, `otp_token_secret` ne sont PAS des graines (les secrets d'un site qui ENVOIE des codes) : « otp » seul
# ne suffit donc pas.
CHAMP_GRAINE = re.compile(r"(^|[._-])(totp|2fa)([._-]|$)")
ALGOS = {"SHA1": hashlib.sha1, "SHA256": hashlib.sha256, "SHA512": hashlib.sha512}
OCTETS_MIN = 8
# Un code rendu doit encore servir le temps de le taper : en fin de période on attend le suivant.
RESTE_MIN = 5


@dataclass(frozen=True)
class Graine:
    secret: bytes
    algo: str = "SHA1"
    chiffres: int = 6
    periode: int = 30
    emetteur: str = ""
    compte: str = ""

    def code(self, t: float) -> str:
        h = hmac.new(self.secret, (int(t) // self.periode).to_bytes(8, "big"), ALGOS[self.algo]).digest()
        i = h[-1] & 15
        return str((int.from_bytes(h[i:i + 4], "big") & 0x7FFFFFFF) % 10 ** self.chiffres).zfill(self.chiffres)

    def reste(self, t: float) -> int:
        return self.periode - int(t) % self.periode

    def adresse(self) -> str:
        etiquette = quote(":".join(x for x in (self.emetteur, self.compte) if x), safe=":@")
        q = [("secret", base64.b32encode(self.secret).decode("ascii").rstrip("="))]
        if self.emetteur:
            q.append(("issuer", self.emetteur))
        q += [("algorithm", self.algo), ("digits", str(self.chiffres)), ("period", str(self.periode))]
        return SCHEMA + "totp/" + etiquette + "?" + urlencode(q, quote_via=quote)


def _refus(message: str) -> ErreurCoffre:
    return ErreurCoffre(USAGE, "2FA : " + message)  # jamais la valeur refusée : c'est peut-être une graine


def _base32(texte: str) -> bytes:
    nu = re.sub(r"[\s=-]", "", texte).upper()
    try:
        octets = base64.b32decode(nu + "=" * (-len(nu) % 8))
    except (binascii.Error, ValueError):
        raise _refus("graine illisible (base32 attendu : A-Z et 2-7, ou une adresse otpauth://totp/…)") from None
    if len(octets) < OCTETS_MIN:
        raise _refus("graine trop courte : ce n'est pas une clé de configuration (peut-être un code à 6 chiffres ?)")
    return octets


def analyser(texte: str) -> Graine:
    """Une clé de configuration (« JBSW Y3DP … ») ou une adresse `otpauth://totp/…` : ce que donne la page d'un service."""
    texte = texte.strip()
    if texte.lower().startswith("otpauth-migration:"):
        raise _refus("export groupé de Google Authenticator : donner la clé de chaque compte, une par une")
    if not texte.lower().startswith(SCHEMA):
        return Graine(_base32(texte))
    try:
        u = urlsplit(texte)
        q = {c.lower(): v for c, v in parse_qsl(u.query, keep_blank_values=True)}
    except ValueError:
        raise _refus("adresse otpauth illisible") from None
    if u.netloc.lower() != "totp":
        raise _refus("seuls les codes liés à l'heure (totp) sont pris en charge")
    algo = q.get("algorithm", "SHA1").upper().replace("-", "")
    chiffres, periode = q.get("digits", "6"), q.get("period", "30")
    if algo not in ALGOS or chiffres not in ("6", "7", "8") or not re.fullmatch(r"[0-9]{2,3}", periode) \
            or not 15 <= int(periode) <= 300:
        raise _refus("réglages otpauth non pris en charge (algorithme, chiffres ou période)")
    etiquette = unquote(u.path.lstrip("/"))
    emetteur, _, compte = etiquette.rpartition(":")
    propre = lambda s: re.sub(r"[\x00-\x1f\x7f:]", "", s).strip()[:128]  # noqa: E731
    return Graine(_base32(q.get("secret", "")), algo, int(chiffres), int(periode), propre(q.get("issuer", "") or emetteur),
                  propre(compte))


def est_graine(valeur: str, champ: str) -> bool:
    """Une adresse otpauth, où qu'elle soit ; ou une clé base32 nue dans un champ qui se dit graine (écrite avant cet outil)."""
    if valeur.lstrip().lower().startswith(SCHEMA):
        return True
    if not CHAMP_GRAINE.search(champ):
        return False
    try:
        analyser(valeur)
        return True
    except ErreurCoffre:
        return False


# ── la commande `coffre 2fa` ───────────────────────────────────────────────────────────────

USAGE_2FA = ("usage : coffre 2fa [<service> [<champ>]] [--json] | "
             "coffre 2fa add <service> [<champ>] --from-stdin [--force] (--auteur NOM --motif TEXTE | --par-moi)")


def _champs(ctx, service: Optional[str]) -> List[tuple]:
    from . import cache
    from .depot import Lecteur
    ctx.preparer_lecture()
    par = cache.services(cache.secrets(ctx, Lecteur(ctx)))
    return sorted((s, c) for s in par if service in (None, s) for c in par[s] if CHAMP_GRAINE.search(c))


def _rendre(graine: Graine, en_json: bool, attendre: bool, **plus) -> str:
    from . import commandes
    t = time.time()
    if attendre and graine.reste(t) < RESTE_MIN:
        time.sleep(graine.reste(t) + 0.1)
        t = time.time()
    code = graine.code(t)
    if en_json:
        commandes.ecrire_json(dict(plus, code=code, reste_s=graine.reste(t), periode_s=graine.periode))
    else:
        commandes.ecrire_stdout((code + "\n").encode("ascii"))
    return code


def main(opts, pos, lire_stdin, attribution) -> int:
    from . import commandes, lectures
    from .codes import ABSENT
    from .contexte import Contexte, avertir
    from .depot import Lecteur

    if pos[:1] == ["add"]:
        if len(pos) not in (2, 3) or "--from-stdin" not in opts or {"--tous", "--graine"} & set(opts):
            raise ErreurCoffre(USAGE, USAGE_2FA + " ; la clé de configuration passe par l'entrée standard")
        ctx = Contexte()
        s, c = commandes._canon(pos[1], pos[2] if len(pos) == 3 else CHAMP_DEFAUT)
        if not CHAMP_GRAINE.search(c):
            raise _refus("le champ d'une graine contient « totp » ou « 2fa » (ex. totp, admin.totp)")
        decl, par_moi = attribution(opts, ctx, perso=False)
        graine = analyser(lire_stdin())
        if not graine.emetteur and not graine.compte:
            graine = Graine(graine.secret, graine.algo, graine.chiffres, graine.periode, s)
        r = commandes.add(ctx, s, c, graine.adresse(), force="--force" in opts, decl=decl, par_moi=par_moi)
        if r == 0:  # le code tout de suite : c'est lui que le service demande pour confirmer l'activation
            _rendre(graine, "--json" in opts, True, service=s, champ=c)
        return r
    if set(opts) - {"--json", "--graine", "--tous"} or len(pos) > 2:
        raise ErreurCoffre(USAGE, USAGE_2FA)

    ctx = Contexte()
    if "--tous" in opts:  # Coffre.app : les codes à l'écran se renouvellent, ils ne comptent pas comme des lectures
        if pos or len(opts) > 1:
            raise ErreurCoffre(USAGE, USAGE_2FA)
        ctx.preparer_lecture()
        lecteur, rendus = Lecteur(ctx), []
        for s, c in _champs(ctx, None):
            id_, _, champs = lecteur.trouver_secret(s, c)
            try:
                g = analyser(champs["valeur"]) if champs else None
            except ErreurCoffre:
                g = None  # une graine illisible n'éteint pas les autres codes
            if g:
                rendus.append((id_, g))
        t = time.time()
        commandes.ecrire_json([{"id": i, "compte": g.compte, "code": g.code(t), "suivant": g.code(t + g.periode),
                                "reste_s": g.reste(t), "periode_s": g.periode} for i, g in rendus])
        return 0
    if not pos:
        commandes.ecrire_stdout("".join("%s %s\n" % x for x in _champs(ctx, None)).encode("utf-8"))
        return 0
    if len(pos) == 2:
        s, c = commandes._canon(pos[0], pos[1])
    else:
        s, _ = commandes._canon(pos[0], CHAMP_DEFAUT)
        trouves = _champs(ctx, s)
        if not trouves:
            avertir("%s : aucune graine 2FA dans le coffre (« coffre 2fa add %s --from-stdin » l'enregistre)" % (s, s))
            return ABSENT
        if len(trouves) > 1:
            raise _refus("%s a plusieurs graines, préciser le champ : %s" % (s, ", ".join(c for _, c in trouves)))
        c = trouves[0][1]
    ctx.preparer_lecture()
    id_, _, champs = Lecteur(ctx).trouver_secret(s, c)
    if champs is None:
        avertir("%s.%s absent" % (s, c))
        return ABSENT
    if "--graine" in opts:
        commandes.ecrire_stdout((champs["valeur"].strip() + "\n").encode("utf-8"))
        lectures.noter(ctx, id_)
        return 0
    code = _rendre(analyser(champs["valeur"]), "--json" in opts, True, service=s, champ=c)
    commandes._presse_papier(ctx, code)
    lectures.noter(ctx, id_, "code")
    return 0


# ── `coffre generer` : un mot de passe que personne n'a vu ─────────────────────────────────

SIGNES = "-_.!@#%+="
LONGUEUR_DEFAUT, LONGUEUR_MIN, LONGUEUR_MAX = 28, 12, 128


def mot_de_passe(longueur: int, signes: bool = True) -> str:
    """Au moins une minuscule, une majuscule, un chiffre (et un signe) : les règles des sites les exigent presque toutes. Le
    premier caractère est une lettre : un « - » en tête serait lu comme une option par un outil."""
    import secrets
    import string
    jeu = string.ascii_letters + string.digits + (SIGNES if signes else "")
    while True:
        m = "".join(secrets.choice(jeu) for _ in range(longueur))
        if m[0].isalpha() and any(c.islower() for c in m) and any(c.isupper() for c in m) and any(c.isdigit() for c in m) \
                and (not signes or any(c in SIGNES for c in m)):
            return m
