"""Un monde de banc dont la chaîne d'autorités est COHÉRENTE avec ses VRAIES clés, et une autorité de banc.

`jeu_chaine.Jeu` fabrique des chaînes sur des fichiers de clés factices (« ceremonie:… ») : assez pour juger une
chaîne, pas pour l'approbation, qui DÉCHIFFRE `cles/secret.age` (avec la clé infra de l'appareil) pour le
ré-envelopper, et la fait publier par l'opération d'administration (qui juge les stanzas de `secret.age` contre
`infra/.age-recipients`). Ici :

- les cinq fichiers V1 sont ceux de la cérémonie du monde (vraies clés age) ;
- `mac-mini` porte la VRAIE clé infra de l'appareil du banc (D), la clé de coffre perso (P) termine chaque liste ;
- la première transition (ajout de `mac-mini` et `portable`) change la liste d'infra : `secret.age` y est
  ré-enveloppé pour de vrai, comme le fera la cérémonie de P6.

`AutoriteDeBanc` tient le rôle de Coffre.app (FORMAT § 11.4, API § 7.5) : elle lit la demande de signature sur
un descripteur, signe chaque `octets` dans son espace avec une clé du jeu, et répond sur l'autre. Ce qu'elle
répond se FORGE (refus, autre clé, autre nom), pour que les chemins de refus partent du même code que le nominal.
"""
from __future__ import annotations

import base64
import json
import os
import threading
from typing import Callable, Dict, Optional

from coffre_cli import ancre as ancre_mod
from coffre_cli import epingles as epingles_mod
from coffre_cli import registre as R
from coffre_cli import signatures
from coffre_cli.ageoutil import lire_destinataires
from tests.jeu_chaine import CAPS_MAC, CHEMINS_V1, Cle, Jeu, appareil
from tests.test_avance import fichiers_de
from tests.test_chaine_autorites import PORTABLE

GUICHET = os.path.join(os.path.dirname(os.path.abspath(__file__)), "doublure", "guichet.py")
PYTHON_GUICHET = "/usr/bin/python3"


def ctx_de(m, **env):
    return m.contexte(COFFRE_INTERVALLE_FETCH="0.001", **env)


def jeu_du_monde(m, k_site_du_fichier: Optional[bytes] = None) -> Jeu:
    """La chaîne d'un jour d'adoption, publiée au dépôt du monde par un commit direct (ce que fera la cérémonie).

    `k_site_du_fichier` FORGE un `cles/site.age` qui porte un autre `k_site` que celui de `cles/perso.age` (le témoin
    de la porte appareil doit alors le refuser) ; par défaut, les deux sont le même."""
    ctx = ctx_de(m)
    ctx.synchroniser(force=True, borne=60)
    pins = ctx.pins()
    j = Jeu()
    j.blobs = {c: j.stocker(ctx.git.lire(pins.blobs[c])) for c in CHEMINS_V1}
    j.etat = R.EtatCles(dict(j.blobs), None, None)
    j.cle_perso = ctx.destinataires("perso")[0][0]
    appareils = {"mac-mini": appareil("mac-mini", CAPS_MAC, age=m.public(ctx.config.cle_infra)),
                 "portable": appareil("portable", PORTABLE)}
    listes = j.listes(appareils)
    infra = lire_destinataires(listes["infra"].decode("ascii"))
    # `cles/site.age` (FORMAT § 12) : un VRAI fichier age, pour les destinataires de la liste perso, qui porte le `k_site`
    # de `cles/perso.age`. Une approbation passe par l'opération d'administration, qui juge ses stanzas contre la liste
    # perso à chaque lot : un fichier factice la ferait refuser (code 1) dès qu'un lot arrive après la fondation.
    _, _, k_site = ctx.deballer_perso("banc : fondation du monde")
    site_age = ctx.age.chiffrer(json.dumps({"format": 1, "k_site": base64.b64encode(k_site_du_fichier or k_site).decode("ascii")},
                                           separators=(",", ":")).encode("ascii"),
                                lire_destinataires(listes["perso"].decode("ascii")))
    j.avancer("ajout", appareils, secret=ctx.age.chiffrer(ctx.clair_secret_age(), infra), site=j.stocker(site_age))
    m.commit_serveur(fichiers_de(j), "coffre/v1 cles banc")
    return j


def adopter(m, j: Jeu, **env):
    """Un contexte d'appareil qui vient d'adopter la chaîne du jeu par son ancre (ce que fait `appareils adopter`)."""
    ctx = ctx_de(m, **env)
    ctx.synchroniser(force=True, borne=60)
    epingles_mod.adopter(ctx.config.epingles, ancre_mod.ancre(j.autorites.octets), j.chaine(), ctx.git.lire)
    ctx.invalider_epingles()
    ctx.synchroniser(force=True, borne=60)
    return ctx


# ── demandes d'accès ───────────────────────────────────────────────────────────────────────────────


def env_guichet(dossier: str) -> Dict[str, str]:
    """Le guichet et la file de la doublure, désignés comme la configuration les désigne (API § 7.4)."""
    os.makedirs(dossier, exist_ok=True)
    prefixe = "%s %s %s" % (PYTHON_GUICHET, GUICHET, dossier)
    return {"COFFRE_ENROLEMENT": prefixe, "COFFRE_ADMIN_DEMANDES": prefixe + " file"}


def demande_signee(nom: str, capacites=("journal",), *, cle: Optional[str] = None, signe_par: Optional[str] = None,
                   nonce: str = "0" * 31 + "1", age: Optional[str] = None) -> Dict[str, str]:
    """Une ligne de dépôt {demande_b64, signature} : la demande de `nom`, signée (preuve de possession) par la clé
    qu'elle propose — ou, pour forger, par une AUTRE (`signe_par`)."""
    proposee = Cle(cle or nom)
    octets = R.octets_demande(nom, proposee.ssh, age or appareil(nom, capacites).age, capacites, nonce)
    signataire = Cle(signe_par) if signe_par else proposee
    signature = signataire.signer(octets, "coffre-demande")  # enveloppe vérifiée pour la clé du SIGNATAIRE
    return {"demande_b64": base64.b64encode(octets).decode("ascii"), "signature": signature.decode("ascii")}


def deposer(dossier: str, *lignes: Dict[str, str]) -> None:
    with open(os.path.join(dossier, "depots.jsonl"), "ab") as f:
        for ligne in lignes:
            f.write((json.dumps(ligne, separators=(",", ":")) + "\n").encode("ascii"))


# ── l'autorité qui signe (Coffre.app) ──────────────────────────────────────────────────────────────


def reponse_signee(j: Jeu, demande: Dict, nom: str = "mac-se", cle: Optional[str] = None) -> Dict:
    """La réponse de l'autorité `nom` : chaque `octets` signé dans son espace par la clé `cle` du jeu (par défaut
    celle de `nom` ; une AUTRE pour forger une signature sous un nom qui n'est pas le sien)."""
    sigs = {}
    for item in demande["a_signer"]:
        octets = base64.b64decode(item["octets_b64"])
        # Ce que l'app signe vraiment : la donnée SSHSIG que la CLI lui a calculée. Elle doit être celle des octets.
        assert base64.b64decode(item["donnee_b64"]) == signatures.donnee_a_signer(item["espace"], octets)
        sigs[item["nom"]] = base64.b64encode(j.cles[cle or nom].brut(octets, item["espace"])).decode("ascii")
    return {"autorite": nom, "signatures": sigs}


class AutoriteDeBanc:
    """Deux tubes et un fil : la CLI écrit sa demande sur `fd_demande` puis le ferme ; l'autorité répond UNE ligne
    sur `fd_signature`. `repondre(demande) -> dict` forge la réponse ; par défaut, la vraie clé `mac-se` du jeu."""

    def __init__(self, j: Jeu, repondre: Optional[Callable[[Dict], Dict]] = None) -> None:
        self.j = j
        self.repondre = repondre or (lambda d: self.signer(d))
        self.demande: Optional[Dict] = None
        lecture_dem, self.fd_demande = os.pipe()
        self.fd_signature, ecriture_sig = os.pipe()
        self._fil = threading.Thread(target=self._jouer, args=(lecture_dem, ecriture_sig), daemon=True)
        self._fil.start()

    def signer(self, demande: Dict, nom: str = "mac-se", cle: Optional[str] = None) -> Dict:
        return reponse_signee(self.j, demande, nom, cle)

    def _jouer(self, lecture: int, ecriture: int) -> None:
        try:
            morceaux = []
            while True:
                b = os.read(lecture, 65536)
                if not b:
                    break
                morceaux.append(b)
            self.demande = json.loads(b"".join(morceaux).decode("utf-8"))
            reponse = self.repondre(self.demande)
            os.write(ecriture, (json.dumps(reponse) + "\n").encode("utf-8"))
        finally:
            os.close(lecture)
            os.close(ecriture)

    def attendre(self) -> None:
        self._fil.join(30)
