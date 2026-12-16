"""Un JEU de chaîne d'autorités pour les bancs : des clés jetables, un registre, des listes, des transitions SIGNÉES.

Rien ici n'est réel : chaque clé est tirée d'une étiquette (graine = SHA-256), chaque signature est faite à la
main (ed25519 de `coffre_cli.ed25519_secours`) puis JUGÉE par `ssh-keygen -Y verify` à la fabrication
(`enveloppe_verifiee`) : le jeu ne peut pas produire une signature que le vérificateur refuserait par accident.

`Jeu` tient l'état courant (empreintes, registre, autorités) et fabrique la transition suivante ; tout ce qu'un
banc veut FORGER (mauvais précédent, mauvaise version, liste incohérente, mauvais signataire…) se passe en argument,
si bien que le chemin sain et le chemin forgé partent du même code.
"""
from __future__ import annotations

import base64
import hashlib
import struct
from typing import Dict, List, Optional, Sequence, Tuple

from coffre_cli import ed25519_secours as ed
from coffre_cli import registre as R
from coffre_cli import signatures
from coffre_cli.gitoutil import empreinte_blob
from coffre_cli.transitions import ChaineDepot
from tests.test_ceremonie import _bech32

CHEMINS_V1 = ("cles/perso.age", "cles/secret.age", "perso/.age-recipients", "infra/.age-recipients",
              "serveur/.age-recipients")


def _chaine(octets: bytes) -> bytes:
    return struct.pack(">I", len(octets)) + octets


class Cle:
    """Une clé ed25519 jetable, tirée d'une étiquette."""

    def __init__(self, etiquette: str) -> None:
        self.graine = hashlib.sha256(b"coffre/banc/cle/" + etiquette.encode()).digest()
        blob = _chaine(b"ssh-ed25519") + _chaine(ed.cle_publique(self.graine))
        self.ssh = "ssh-ed25519 " + base64.b64encode(blob).decode("ascii")

    def brut(self, message: bytes, espace: str) -> bytes:
        return ed.signer(self.graine, signatures.donnee_a_signer(espace, message))

    def signer(self, message: bytes, espace: str) -> bytes:
        return signatures.enveloppe_verifiee(message, self.ssh, espace, self.brut(message, espace))


def age_factice(etiquette: str) -> str:
    """Un destinataire X25519 de forme valide (`age1` + 58 caractères), sans clé privée derrière."""
    return _bech32("age", hashlib.sha256(b"coffre/banc/age/" + etiquette.encode()).digest())


def appareil(nom: str, capacites: Sequence[str], actif: bool = True, age: Optional[str] = None) -> R.Appareil:
    return R.Appareil(nom, Cle(nom).ssh, age or age_factice(nom), tuple(sorted(set(capacites))), actif)


CAPS_MAC = ("autoriser", "ecrire:infra", "ecrire:perso", "journal", "lire:infra", "lire:perso", "lire:serveur")


class Jeu:
    def __init__(self) -> None:
        self.objets: Dict[str, bytes] = {}
        self.cles = {"mac-se": Cle("mac-se"), "secours": Cle("secours"), "mac-se-2": Cle("mac-se-2")}
        self.cle_perso = age_factice("perso")
        self.autorites: Optional[R.Autorites] = None
        self.registre: Optional[R.Registre] = None
        self.sig_registre = b""
        self.transitions: List[Tuple[bytes, bytes]] = []
        self.blobs = {c: self.stocker(("ceremonie:" + c).encode()) for c in CHEMINS_V1}
        self.etat = R.EtatCles(dict(self.blobs), None, None)

    # ── objets ─────────────────────────────────────────────────────────────────────────────────

    def stocker(self, octets: bytes) -> str:
        sha = empreinte_blob(octets)
        self.objets[sha] = bytes(octets)
        return sha

    def lecteur(self, sha: str) -> bytes:
        if sha not in self.objets:
            raise KeyError(sha)
        return self.objets[sha]

    # ── fabrication ────────────────────────────────────────────────────────────────────────────

    def listes(self, appareils: Dict[str, R.Appareil], cle_perso: Optional[str] = None) -> Dict[str, bytes]:
        """Les listes de destinataires que le registre PROMET (I9)."""
        cle_perso = cle_perso or self.cle_perso
        sortie = {}
        for m in R.MAGASINS:
            ages = sorted({a.age for a in appareils.values() if a.actif and "lire:%s" % m in a.capacites})
            sortie[m] = ("\n".join(ages + [cle_perso]) + "\n").encode("ascii")
        return sortie

    def autorites_par_defaut(self, noms: Sequence[str] = ("mac-se", "secours")) -> bytes:
        liste = []
        if "mac-se" in noms:
            liste.append(R.Autorite("mac-se", self.cles["mac-se"].ssh, "*"))
        if "mac-se-2" in noms:
            liste.append(R.Autorite("mac-se-2", self.cles["mac-se-2"].ssh, "*"))
        if "secours" in noms:
            liste.append(R.Autorite("secours", self.cles["secours"].ssh, ("remplacer-autorite", "reprise")))
        return R.octets_autorites(liste)

    def avancer(self, type_: str, appareils: Dict[str, R.Appareil], *, signataire: str = "mac-se",
                espace: Optional[str] = None, nouvelles_autorites: Optional[bytes] = None,
                listes: Optional[Dict[str, bytes]] = None, version: Optional[int] = None,
                precedent_registre: Optional[str] = "calcule", n: Optional[int] = None,
                precedent: Optional[str] = "calcule", avant: Optional[R.EtatCles] = None,
                rechiffrement: Optional[Dict[str, str]] = "calcule", secret: Optional[bytes] = None,
                sig_de: Optional[str] = None, cle_perso: Optional[str] = None, site: Optional[str] = "calcule",
                format_: int = R.FORMAT_TRANSITION) -> Tuple[bytes, bytes]:
        """La transition suivante, signée, et l'état du jeu avancé. Les paramètres FORGENT ; par défaut, tout est sain.

        `site` : « calcule » = la règle du format (posé à la fondation, ré-enveloppé SI ET SEULEMENT SI la liste perso
        change, sinon inchangé) ; `None` ou une empreinte forge. `format_` 1 forge une transition sans clé `site`."""
        avant_reel = self.etat
        autorites_avant = self.autorites
        if nouvelles_autorites is None and autorites_avant is None:
            nouvelles_autorites = self.autorites_par_defaut()
        autorites_apres = R.analyser_autorites(nouvelles_autorites) if nouvelles_autorites is not None else autorites_avant
        # registre
        v = version if version is not None else (self.registre.version + 1 if self.registre else 1)
        p_calc = R.sha256_hex(self.registre.octets) if self.registre else None
        prec_reg = p_calc if precedent_registre == "calcule" else precedent_registre
        octets_reg = R._canon({"format": 1, "version": v, "precedent": prec_reg, "appareils": {
            nom: {"ssh": a.ssh, "age": a.age, "capacites": sorted(set(a.capacites)), "actif": a.actif}
            for nom, a in sorted(appareils.items())}})
        # listes
        contenus = listes if listes is not None else self.listes(appareils, cle_perso)
        blobs = dict(avant_reel.blobs)
        for m in R.MAGASINS:
            blobs["%s/.age-recipients" % m] = self.stocker(contenus[m])
        if blobs["infra/.age-recipients"] != avant_reel.blobs["infra/.age-recipients"] or secret is not None:
            blobs["cles/secret.age"] = self.stocker(secret or (b"secret.age:" + octets_reg))
        if format_ < 2:
            site = None  # une transition de format 1 n'a pas la clé : l'état qu'elle décrit n'a pas de `site.age`
        elif site == "calcule":
            perso = "perso/.age-recipients"
            if avant_reel.site is None or blobs[perso] != avant_reel.blobs[perso]:
                site = self.stocker(b"site.age:" + contenus["perso"])  # fondation ou liste perso changée : fichier neuf
            else:
                site = avant_reel.site
        apres = R.EtatCles(blobs, empreinte_blob(autorites_apres.octets), self.stocker(octets_reg), site)
        self.stocker(autorites_apres.octets)
        rech = ({m: blobs["%s/.age-recipients" % m] for m in R.MAGASINS
                 if blobs["%s/.age-recipients" % m] != avant_reel.blobs["%s/.age-recipients" % m]}
                if rechiffrement == "calcule" else rechiffrement)
        numero = n if n is not None else len(self.transitions) + 1
        prec_t = (R.sha256_hex(self.transitions[-1][0]) if self.transitions else None) if precedent == "calcule" else precedent
        octets = R.octets_transition(numero, type_, prec_t, avant or avant_reel, apres, rech,
                                     autorites_apres.octets if apres.autorites != avant_reel.autorites else None, format_)
        # signature : une autorité de l'état AVANT (ou, pour la première, de l'état APRÈS : elle n'a pas d'avant)
        parmi = autorites_avant or autorites_apres
        a = parmi.par_nom(signataire) if parmi.par_nom(signataire) else None
        cle = self.cles[sig_de or signataire]
        sig = cle.signer(octets, espace or (a.espace if a else "coffre-transition"))
        self.transitions.append((octets, sig))
        self.autorites, self.registre, self.etat = autorites_apres, R.analyser_registre(octets_reg), apres
        self.sig_registre = b""
        return octets, sig

    def signer_registre(self, signataire: str = "mac-se", espace: str = "coffre-registre") -> bytes:
        self.sig_registre = self.cles[signataire].signer(self.registre.octets, espace)
        return self.sig_registre

    def chaine(self) -> ChaineDepot:
        if not self.sig_registre:
            self.signer_registre()
        blobs = {c: self.etat.blobs[c] for c in CHEMINS_V1}
        if self.etat.site is not None:
            blobs[R.CHEMIN_SITE] = self.etat.site
        return ChaineDepot(self.autorites.octets, self.registre.octets, self.sig_registre, blobs, list(self.transitions))
