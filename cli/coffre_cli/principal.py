"""Point d'entrée : analyse des arguments, routage, et UNE seule traduction erreur → code.

L'analyse est écrite à la main, pas avec argparse : argparse RÉPÈTE les arguments qu'il refuse
dans son message d'erreur (« unrecognized arguments: … »). Or l'argument refusé le plus probable
est justement une valeur passée en argument (`coffre add svc champ <valeur>`) : elle finirait
sur stderr, donc dans un journal ou un transcript. Ici, un argument refusé n'est jamais répété.
"""
from __future__ import annotations

import os
import sys
from typing import Dict, List, Optional, Tuple

import coffre_identite as ci

from . import commandes
from .codes import INCONNUE, USAGE, ErreurCoffre
from .contexte import MAGASINS_PERIMETRABLES, Contexte, avertir, installer_perimetre

AIDE = """coffre — un coffre de secrets unique (lecture locale vérifiée, écriture par le service).

  coffre <service> <champ>              la valeur (sans fins de ligne finales) + « \\n » sur stdout
  coffre                                les NOMS des services (jamais une valeur)
  coffre <service>                      les NOMS des champs du service
  coffre services                       les noms des services, un par ligne
  coffre add <svc> <champ> --from-stdin [--force] --auteur NOM --motif TEXTE
                                        écrit la valeur lue sur l'entrée standard ; refusé si elle est déjà rangée sous un
                                        autre nom (--force pour la garder aux deux endroits)
  coffre reconnaitre --from-stdin       où cette valeur est déjà rangée (JSON, des noms)
  coffre 2fa [<service> [<champ>]] [--json]   le CODE 2FA du moment (sans service : la liste des graines)
  coffre 2fa add <service> [<champ>] --from-stdin [--force] --auteur NOM --motif TEXTE
                                        enregistre la clé de configuration (base32 ou otpauth://) et rend le code à
                                        confirmer ; la graine ne s'affiche plus (--graine pour un transfert)
  coffre generer <svc> <champ> [--longueur N] [--sans-signes] [--force] --auteur NOM --motif TEXTE
                                        crée un mot de passe fort dans le coffre, SANS l'afficher
  coffre executer [--stdin <svc>/<champ>] [NOM=<svc>/<champ> …] -- <programme> [arguments]
                                        lance le programme avec ses clés (variables ou entrée standard) ; la CLI les pose
                                        elle-même et masque sa sortie. Une graine 2FA donne son code
  coffre deposer <correspondance> <hôte> <fichier> [--conteneur N] [--essai]
  coffre logins --target pro|perso      métadonnées (JSON)            perso : Touch ID
  coffre inventaire [--perimetre perso|infra]   UNE liste, tout le coffre rattaché à l'hôte (JSON)   perso : Touch ID
  coffre reveal --target T --id ID [--version V]   une valeur          perso : Touch ID
  coffre history --target T --id ID     versions (JSON, sans valeur)
  coffre journal [--perimetre perso|infra] [--limite N]   toutes les modifications du coffre (JSON, sans valeur)
  coffre lectures [--limite N]         qui a lu quoi sur cet appareil (JSON, identifiants opaques, sans nom ni valeur)
  coffre set --target T --id ID (--field F --value-stdin | --champs-stdin)   rend le nouvel id
  coffre delete --target T --id ID (--auteur NOM --motif TEXTE | --par-moi)
  coffre sante-fuites --target pro|perso [--json] [--tout] [--progression]
                                                  mots de passe vus dans des fuites (HIBP, k-anonymat)   perso : Touch ID
                                                  reprend les résultats mémorisés (même version, < 30 j) ; --tout recontrôle tout
  coffre find <requête> | site-find (<requête> | --requete-stdin)   métadonnées, jamais un mot de passe
  coffre site-comptes | site-remplir --from-stdin    réservés à Coffre.app : les comptes du site d'une page, puis un couple
  coffre site-add (--url U | url dans --champs-stdin) --user I (--pass-stdin | --champs-stdin)
                                                  champs : JSON {"password", "note"?, "url"?} ; l'adresse peut ne
                                                  pas passer en argument (ps, journaux) : "url" dans le JSON
                                                  rend {"id", "cree"} sur la sortie standard
  coffre reconcile --chrome-profile P --target perso [--importer-stdin]
                                                  compare Chrome au coffre ; l'import range les comptes choisis
                                                  (JSON {"comptes": [{"url", "username"}]}) en une écriture
  coffre diagnostic [--json] [--hors-ligne] [--accepter-recul] [--acquitter TYPE]
  coffre rechiffrer <magasin> [--tout]
  coffre appareils [--json]             le registre VÉRIFIÉ (appareils, capacités) et le rechiffrement en cours
  coffre appareils adopter --ancre A    adopte la chaîne d'autorités ; l'ancre vient de Coffre.app, hors bande
  coffre appareils fonder --plan F [--sans-rechiffrer] --demande-fd N --signature-fd M
                                                  FONDE la chaîne (autorités, registre v1, site.age, transition 1) ; réservé
                                                  à Coffre.app : l'autorité signe par descripteurs ; le plan dit les appareils
  coffre appareils moi [--json] [--synchroniser]
                                                  cet appareil dans le registre VÉRIFIÉ : nom, actif, capacités
                                                  (par sa clé ssh publique) ; --synchroniser : un fetch borné d'abord
  coffre journal-service [--depuis ISO8601] [--json]
                                                  le journal du SERVICE (capacité « journal ») ; sans --depuis : 24 h
  coffre demander-acces <nom> --ancre A [--capacites a,b]
                                                  appareil neuf : fabrique ses clés et DÉPOSE une demande (jamais une approbation)
  coffre demandes [--json]              la file des demandes d'accès, chacune vérifiée, avec son code de comparaison
  coffre approuver <id|nom> [--capacites a,b] [--sans-rechiffrer] --demande-fd N --signature-fd M
  coffre revoquer <nom> [--sans-rechiffrer] --demande-fd N --signature-fd M
                                                  réservés à Coffre.app : l'autorité signe par descripteurs (enclave)
  coffre cles papier                    une clé papier neuve (JSON), jamais écrite sur le disque
  coffre cles creer --papier <age1…>    un coffre neuf sur ce Mac : clé de l'enclave, moteur local, cérémonie (Touch ID)
  coffre cles initialiser --enclave <age1tag1…> --papier <age1…> [--serveur <age1…>] [--publier]
  coffre cles publier
  coffre secours restaurer <bundle> <dossier> [--epingle-racine <fichier|->] [--essai [--cle-infra F]]
                                                  rejoue le bundle nocturne dans un dossier NEUF (fsck, épingles) ;
                                                  --essai : relit une entrée infra et une entrée perso (clé papier
                                                  sur l'entrée standard), sans jamais afficher une valeur
  coffre secours autorite --publique    la clé publique SSH de l'autorité de secours (clé papier sur l'entrée standard)
  coffre mode [--json] | seul | client <compte@hôte>
                                                  où vit le coffre : sur ce Mac, ou sur un serveur joint par ssh
  coffre mise-en-service etat [--synchroniser] | admin [--remplacer] | cle-papier --cle-papier-fd N | plan
                         | serveur a-blanc|migrer|enrolement|bundle | bascule [--retour]
                                                  l'assistant de Coffre.app (docs/API.md § 8) : un état DÉDUIT des
                                                  faits du Mac et de l'hôte, des gestes idempotents, JSON sur stdout
  coffre session ouvrir --vers-fd N     déballe la clé perso (invite) et l'écrit sur le TUBE N
  coffre --cles-perso-fd N <commande>   la commande lit la clé perso sur le tube N, sans invite
  coffre --magasin infra|serveur <commande>   borne recherches, caches, lectures et écritures à ce magasin (ne FERME que) ;
                                        refusé pour une commande qui ne l'applique pas (rechiffrer, diagnostic, appareils…)

La session perso est réservée à Coffre.app (docs/SESSION.md) : N est un tube ou une socket, jamais
un fichier ni un terminal ; `coffre` lancé au terminal garde son invite par commande.

Codes : 0 succès · 1 absent (ou existe déjà sans --force) · 2 usage · 3 connexion impossible,
rien envoyé · 5 issue inconnue, relire · 6 conflit persistant · 7 appareil refusé · 8 intégrité ·
9 session périmée (la clé perso a changé depuis l'ouverture : rouvrir).
Une valeur ne passe JAMAIS en argument (une note non plus) : --from-stdin, --value-stdin,
--pass-stdin, --champs-stdin.

Toute écriture (add, set, site-add, delete, rechiffrer) dit QUI et POURQUOI : --auteur <agent ou personne> --motif <raison>,
scellés dans la version et montrés dans l'historique de Coffre.app (pour delete, dits à l'écran : le commit de
suppression porte l'appareil, FORMAT § 8). Le propriétaire du coffre en est dispensé en prouvant
qui il est : par Coffre.app, ou par --par-moi (Touch ID). Un nom qui ressemble au sien est refusé.
"""

COMMANDES = {
    "help", "-h", "--help", "services", "add", "deposer", "logins", "inventaire", "reveal", "history",
    "set", "delete", "find", "site-find", "site-add", "reconcile", "diagnostic", "rechiffrer", "cles",
    "edit", "chrome-read", "list", "ls", "all", "session", "sante-fuites", "secours",
    "appareils", "demandes", "demander-acces", "approuver", "revoquer",
    "mode",             # où vit le coffre : sur ce Mac, ou sur un serveur (modes.py)
    "mise-en-service",  # l'assistant de mise en service de Coffre.app (docs/API.md § 8)
    "journal",          # l'HISTORIQUE des modifications des entrées (lu par Coffre.app)
    "2fa",              # les codes 2FA (double_facteur.py)
    "site-comptes", "site-remplir",  # remplir dans Chrome (remplissage.py, lus par Coffre.app)
    "executer",         # lancer un programme avec ses clés, sans les voir (executer.py)
    "generer",          # un mot de passe créé sans être affiché
    "reconnaitre",      # cette valeur est-elle déjà rangée ? (des noms)
    "lectures",         # QUI LIT : le relevé local des clés demandées (lu par Coffre.app)
    "journal-service",  # le journal du SERVICE (capacité signée « journal », outil MCP coffre_journal)
}
OPTIONS_VALEUR_INTERDITES = ("--pass", "--value", "--valeur", "--password", "--secret")


def lire_stdin() -> str:
    """La valeur EXACTE de l'entrée standard (fins de ligne comprises), en UTF-8 strict."""
    donnees = sys.stdin.buffer.read()
    try:
        return donnees.decode("utf-8")
    except UnicodeDecodeError:
        raise ErreurCoffre(USAGE, "entrée standard : UTF-8 attendu") from None


def _options(args: List[str], avec_valeur: Tuple[str, ...], drapeaux: Tuple[str, ...],
             positionnels_max: int = 0) -> Tuple[Dict[str, str], List[str]]:
    opts: Dict[str, str] = {}
    pos: List[str] = []
    i = 0
    while i < len(args):
        a = args[i]
        base = a.split("=", 1)[0]
        if base in OPTIONS_VALEUR_INTERDITES:
            raise ErreurCoffre(USAGE, "%s refusé : une valeur ne passe jamais en argument (utiliser l'entrée standard)" % base)
        if a in drapeaux:
            opts[a] = "1"
        elif a in avec_valeur:
            if i + 1 >= len(args):
                raise ErreurCoffre(USAGE, "%s attend une valeur" % a)
            opts[a] = args[i + 1]
            i += 1
        elif a.startswith("-"):
            raise ErreurCoffre(USAGE, "option inconnue")  # jamais répétée : ce pourrait être une valeur
        else:
            pos.append(a)
        i += 1
    if len(pos) > positionnels_max:
        raise ErreurCoffre(USAGE, "argument(s) en trop — une valeur ne passe jamais en argument")
    return opts, pos


def _executer(args: List[str]) -> int:
    if not args:
        return commandes.lister_services(Contexte())
    cmd, reste = args[0], args[1:]
    if cmd in ("help", "-h", "--help"):
        sys.stdout.write(AIDE)
        return 0
    if cmd in ("edit", "chrome-read", "list", "ls", "all"):
        raise ErreurCoffre(USAGE, "« %s » est retiré : il exposait des valeurs en masse (voir « coffre help »)" % cmd)
    if cmd == "services":
        _options(reste, (), ())
        return commandes.lister_services(Contexte())
    if cmd == "add":
        opts, pos = _options(reste, OPTIONS_ATTRIBUTION, ("--force", "--from-stdin", "--par-moi"), positionnels_max=2)
        if len(pos) != 2:
            raise ErreurCoffre(USAGE, "usage : coffre add <service> <champ> --from-stdin [--force] " + USAGE_ATTRIBUTION)
        if "--from-stdin" not in opts:
            raise ErreurCoffre(USAGE, "coffre add : --from-stdin obligatoire (une valeur ne passe jamais en argument)")
        ctx = Contexte()
        commandes._canon(pos[0], pos[1])  # nom refusé AVANT de lire l'entrée standard
        decl, par_moi = _attribution(opts, ctx, perso=False)  # refus AVANT de lire l'entrée standard
        return commandes.add(ctx, pos[0], pos[1], lire_stdin(), force="--force" in opts, decl=decl, par_moi=par_moi)
    if cmd == "2fa":
        from . import double_facteur
        opts, pos = _options(reste, OPTIONS_ATTRIBUTION,
                             ("--from-stdin", "--force", "--json", "--graine", "--par-moi", "--tous"), positionnels_max=3)
        return double_facteur.main(opts, pos, lire_stdin, _attribution)
    if cmd == "reconnaitre":
        if "--from-stdin" not in _options(reste, (), ("--from-stdin",))[0]:
            raise ErreurCoffre(USAGE, "coffre reconnaitre : --from-stdin obligatoire (une valeur ne passe jamais en argument)")
        return commandes.reconnaitre(Contexte(), lire_stdin())
    if cmd == "executer":
        from . import executer
        return executer.main(reste)
    if cmd == "generer":
        from . import double_facteur as df
        opts, pos = _options(reste, ("--longueur",) + OPTIONS_ATTRIBUTION, ("--force", "--sans-signes", "--par-moi"),
                             positionnels_max=2)
        longueur = opts.get("--longueur", str(df.LONGUEUR_DEFAUT))
        if len(pos) != 2 or not longueur.isdigit() or not df.LONGUEUR_MIN <= int(longueur) <= df.LONGUEUR_MAX:
            raise ErreurCoffre(USAGE, "usage : coffre generer <service> <champ> [--longueur %d à %d] [--sans-signes] [--force] "
                               % (df.LONGUEUR_MIN, df.LONGUEUR_MAX) + USAGE_ATTRIBUTION)
        ctx = Contexte()
        commandes._canon(pos[0], pos[1])
        decl, par_moi = _attribution(opts, ctx, perso=False)
        return commandes.add(ctx, pos[0], pos[1], df.mot_de_passe(int(longueur), "--sans-signes" not in opts),
                             force="--force" in opts, decl=decl, par_moi=par_moi)
    if cmd == "deposer":
        from . import deposer
        return deposer.main(reste)
    if cmd in ("logins", "reveal", "history", "delete"):
        # Seul `delete` écrit : seul lui accepte --auteur/--motif/--par-moi (revue AVAL R8), comme add/set.
        opts, _ = _options(reste, ("--target", "--id", "--version") + (OPTIONS_ATTRIBUTION if cmd == "delete" else ()),
                           ("--par-moi",) if cmd == "delete" else ())
        cible = opts.get("--target", "")
        if cible not in ("pro", "perso"):
            raise ErreurCoffre(USAGE, "usage : coffre %s --target pro|perso%s" % (
                cmd, "" if cmd == "logins" else " --id <id>" + (" " + USAGE_ATTRIBUTION if cmd == "delete" else "")))
        ctx = Contexte()
        if cmd == "logins":
            return commandes.logins(ctx, cible)
        if cmd == "reveal":
            return commandes.reveal(ctx, cible, opts.get("--id"), opts.get("--version"))
        if cmd == "history":
            return commandes.history(ctx, cible, opts.get("--id"))
        decl, par_moi = _attribution(opts, ctx, perso=cible == "perso")  # refus AVANT toute invite
        return commandes.delete(ctx, cible, opts.get("--id"), decl=decl, par_moi=par_moi)
    if cmd == "inventaire":
        opts, _ = _options(reste, ("--perimetre",), ())
        return commandes.inventaire(Contexte(), opts.get("--perimetre"))
    if cmd == "journal":
        from . import journal
        opts, _ = _options(reste, ("--perimetre", "--limite"), ())
        perimetre = opts.get("--perimetre")
        limite = opts.get("--limite", str(journal.LIMITE_DEFAUT))
        if perimetre not in (None, "perso", "infra") or not limite.isdigit():
            raise ErreurCoffre(USAGE, "usage : coffre journal [--perimetre perso|infra] [--limite N]")
        commandes.ecrire_json(journal.evenements(Contexte(), perimetre, int(limite)))
        return 0
    if cmd == "lectures":
        from . import lectures
        opts, _ = _options(reste, ("--limite",), ())
        limite = opts.get("--limite", str(lectures.LIMITE_DEFAUT))
        if not limite.isdigit():
            raise ErreurCoffre(USAGE, "usage : coffre lectures [--limite N]")
        commandes.ecrire_json(lectures.lire(Contexte(), int(limite)))
        return 0
    if cmd == "set":
        opts, _ = _options(reste, ("--target", "--id", "--field") + OPTIONS_ATTRIBUTION,
                           ("--value-stdin", "--champs-stdin", "--par-moi"))
        cible = opts.get("--target", "")
        if cible not in ("pro", "perso"):
            raise ErreurCoffre(USAGE, "usage : coffre set --target pro|perso --id <id> (--field F --value-stdin | "
                                      "--champs-stdin) " + USAGE_ATTRIBUTION)
        ctx = Contexte()
        decl, par_moi = _attribution(opts, ctx, perso=cible == "perso")
        changements = _changements_set(opts, cible)
        return commandes.set_(ctx, cible, opts.get("--id"), changements, decl=decl, par_moi=par_moi)
    if cmd == "sante-fuites":
        opts, _ = _options(reste, ("--target",), ("--json", "--tout", "--progression"))
        cible = opts.get("--target", "")
        if cible not in ("pro", "perso"):
            raise ErreurCoffre(USAGE, "usage : coffre sante-fuites --target pro|perso [--json] [--tout] [--progression]")
        return commandes.sante_fuites(Contexte(), cible, en_json="--json" in opts, tout="--tout" in opts,
                                      progression="--progression" in opts)
    if cmd in ("find", "site-find"):
        # `--requete-stdin` : la requête par l'entrée standard, jamais dans argv. En argument elle se
        # lit dans `ps` le temps de la commande, et une requête qui commence par « - » est prise pour
        # une option. La forme positionnelle reste pour la main (et l'app d'avant cette version).
        opts, pos = _options(reste, (), ("--requete-stdin",), positionnels_max=1)
        if "--requete-stdin" in opts:
            if pos:
                raise ErreurCoffre(USAGE, "coffre %s : la requête vient de l'entrée standard OU d'un argument, pas des deux" % cmd)
            q = lire_stdin().strip()
        else:
            q = pos[0] if pos else ""
        ctx = Contexte()
        return commandes.find(ctx, q) if cmd == "find" else commandes.site_find(ctx, q)
    if cmd in ("site-comptes", "site-remplir"):
        from . import remplissage
        opts, _ = _options(reste, (), ("--from-stdin",))
        if not opts:
            raise ErreurCoffre(USAGE, "coffre %s : la demande vient de l'entrée standard (--from-stdin)" % cmd)
        return (remplissage.comptes if cmd == "site-comptes" else remplissage.remplir)(lire_stdin())
    if cmd == "site-add":
        # `--note <texte>` mettait un texte libre dans argv (ps, journaux) : retiré, et dit par son
        # nom — le refus générique « option inconnue » laisserait chercher la bonne forme.
        if any(a == "--note" or a.startswith("--note=") for a in reste):
            raise ErreurCoffre(USAGE, "coffre site-add : --note est retiré — une note est une valeur, elle ne passe "
                                      "jamais en argument : --champs-stdin, JSON {\"password\", \"note\"}")
        opts, _ = _options(reste, ("--url", "--user", "--name") + OPTIONS_ATTRIBUTION, ("--pass-stdin", "--champs-stdin"))
        ctx_site = Contexte()
        decl_site, _ = _attribution(opts, ctx_site, perso=True)
        # `--user ""` est une capture SANS identifiant (un site qui ne demande qu'un mot de passe) :
        # l'identité canonique l'accepte (canon_site) et l'ancien hôte natif l'enregistrait. On exige
        # l'OPTION, pas une valeur non vide — refuser le vide perdait ces captures (vu le 28/09).
        # R13 : l'adresse peut venir de `--url` OU de la clé `url` du JSON de `--champs-stdin` (le MCP la passe ainsi : une
        # adresse portant un jeton ne doit pas apparaître dans `ps`). Sans `--url`, il faut donc le JSON.
        if "--user" not in opts or (not opts.get("--url") and "--champs-stdin" not in opts):
            raise ErreurCoffre(USAGE, "usage : coffre site-add (--url <url> | \"url\" dans --champs-stdin) --user <id> "
                                      "(--pass-stdin | --champs-stdin)")
        if ("--pass-stdin" in opts) == ("--champs-stdin" in opts):
            raise ErreurCoffre(USAGE, "coffre site-add : --pass-stdin OU --champs-stdin (JSON {\"password\", \"note\"?, \"url\"?})")
        mdp, note, url_json = _champs_site_add(lire_stdin()) if "--champs-stdin" in opts else (lire_stdin(), "", None)
        if opts.get("--url") and url_json:
            raise ErreurCoffre(USAGE, "coffre site-add : l'adresse est donnée UNE fois (--url OU \"url\" dans --champs-stdin)")
        url = opts.get("--url") or url_json
        if not url:
            raise ErreurCoffre(USAGE, "coffre site-add : adresse absente (--url ou \"url\" dans --champs-stdin)")
        if not mdp:
            raise ErreurCoffre(USAGE, "coffre site-add : mot de passe vide")
        r = commandes.ajouter_site(ctx_site, url, opts["--user"], mdp, note, decl=decl_site)
        avertir("✓ site %s" % ("ajouté" if r.get("cree") else "mis à jour"))
        # Le résultat MACHINE sur la sortie standard : un appelant (Coffre.app, le relais Chrome)
        # lisait le message humain de stderr, avec un repli « indéterminé » quand la phrase changeait.
        commandes.ecrire_json({"id": r.get("id"), "cree": bool(r.get("cree"))})
        return 0
    if cmd == "reconcile":
        from . import reconcile
        return reconcile.main(reste)
    if cmd == "diagnostic":
        from . import diagnostic
        opts, _ = _options(reste, ("--acquitter",), ("--json", "--hors-ligne", "--accepter-recul"))
        return diagnostic.main(Contexte(), opts)
    if cmd == "rechiffrer":
        from . import rechiffrer
        opts, pos = _options(reste, OPTIONS_ATTRIBUTION, ("--tout",), positionnels_max=1)
        if len(pos) != 1:
            raise ErreurCoffre(USAGE, "usage : coffre rechiffrer <perso|infra|serveur> [--tout] [--auteur NOM --motif TEXTE]")
        ctx = Contexte()
        # Refus AVANT toute invite : le rechiffrement ouvre la clé perso (enclave : UNE invite), donc il compte comme une
        # commande perso ; par la porte appareil, sans --auteur ET --motif, il est refusé (R1).
        decl, _ = _attribution(opts, ctx, perso=True)
        return rechiffrer.main(ctx, pos[0], tout="--tout" in opts, decl=decl)
    if cmd == "appareils":
        from . import appareils
        return appareils.main(reste)
    if cmd == "journal-service":
        from . import journal_service
        return journal_service.main(reste)
    if cmd == "demandes":
        from . import enrolement
        return enrolement.main_demandes(reste)
    if cmd == "demander-acces":
        from . import enrolement
        return enrolement.main_demander_acces(reste)
    if cmd == "approuver":
        from . import approbation
        return approbation.main_approuver(reste)
    if cmd == "revoquer":
        from . import approbation
        return approbation.main_revoquer(reste)
    if cmd == "cles":
        from . import ceremonie
        return ceremonie.main(reste)
    if cmd == "secours":
        from . import secours
        return secours.main(reste)
    if cmd == "mode":
        from . import modes
        return modes.main(reste)
    if cmd == "mise-en-service":
        from . import mise_en_service
        return mise_en_service.main(reste)
    if cmd == "session":
        from . import session
        if not reste or reste[0] != "ouvrir":
            raise ErreurCoffre(USAGE, "usage : coffre session ouvrir --vers-fd N")
        opts, _ = _options(reste[1:], ("--vers-fd",), ())
        if "--vers-fd" not in opts:
            raise ErreurCoffre(USAGE, "usage : coffre session ouvrir --vers-fd N")
        return session.ouvrir(session.numero_de_descripteur(opts["--vers-fd"], "--vers-fd"))
    # coffre <service> [<champ>]
    if len(args) == 1:
        return commandes.lister_champs(Contexte(), args[0])
    if len(args) == 2:
        if any(a.startswith("-") for a in args):
            raise ErreurCoffre(USAGE, "option inattendue dans « coffre <service> <champ> »")
        return commandes.lire(Contexte(), args[0], args[1])
    raise ErreurCoffre(USAGE, "trop d'arguments — une valeur ne passe jamais en argument")


CHAMPS_SITE_ADD = ("password", "note", "url")


def _champs_site_add(texte: str) -> Tuple[str, str, Optional[str]]:
    """`site-add --champs-stdin` : {"password": …, "note"?: …, "url"?: …}, clés FERMÉES, textes seulement.
    Aucun refus ne répète ni une valeur ni une clé (une clé mal tapée peut être une valeur)."""
    import json
    try:
        d = json.loads(texte)
    except ValueError:
        raise ErreurCoffre(USAGE, "--champs-stdin : objet JSON {\"password\", \"note\"?, \"url\"?} attendu") from None
    if not isinstance(d, dict) or not set(d) <= set(CHAMPS_SITE_ADD) or "password" not in d \
            or not all(isinstance(v, str) for v in d.values()):
        raise ErreurCoffre(USAGE, "--champs-stdin : objet JSON {\"password\": texte, \"note\"?: texte, \"url\"?: texte} "
                                  "attendu, aucune autre clé")
    return d["password"], d.get("note", ""), d.get("url")


def _changements_set(opts: Dict[str, str], cible: str) -> Dict[str, str]:
    if "--champs-stdin" in opts:
        import json
        try:
            d = json.loads(lire_stdin())
        except ValueError:
            raise ErreurCoffre(USAGE, "--champs-stdin : objet JSON attendu") from None
        if not isinstance(d, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in d.items()):
            raise ErreurCoffre(USAGE, "--champs-stdin : objet JSON {champ: texte} attendu")
        return d
    if "--value-stdin" in opts:
        if cible == "pro":
            return {"value": lire_stdin()}  # l'ancienne CLI ignorait --field pour pro : contrat gardé
        if not opts.get("--field"):
            raise ErreurCoffre(USAGE, "coffre set : --field requis (perso)")
        return {opts["--field"]: lire_stdin()}
    raise ErreurCoffre(USAGE, "coffre set : --value-stdin ou --champs-stdin obligatoire")


OPTIONS_ATTRIBUTION = ("--auteur", "--motif")
USAGE_ATTRIBUTION = "(--auteur NOM --motif TEXTE | --par-moi)"


def _attribution(opts: Dict[str, str], ctx: Contexte, perso: bool):
    """QUI écrit (attribution.py) : déclaré et validé, ou à prouver plus loin (session, --par-moi,
    porte perso). Refuse AVANT que la commande lise l'entrée standard ou déclenche une invite."""
    from . import attribution
    decl = attribution.declaree(opts.get("--auteur"), opts.get("--motif"), ctx.config.proprio)
    par_moi = "--par-moi" in opts
    attribution.exiger_avant_lecture(decl, par_moi, ctx.porte_previsible(), perso)
    return decl, par_moi


OPTION_SESSION = "--cles-perso-fd"


def _prendre_session(args: List[str]) -> List[str]:
    """`coffre --cles-perso-fd N <commande>` (SESSION § 2.2) : les étapes 1 à 6, AVANT la
    commande ; rend la commande. Sans l'option, rien ne change : la CLI ne cherche jamais une
    session ailleurs que dans le descripteur qu'on lui désigne (invariant 2)."""
    if not args or args[0] != OPTION_SESSION:
        if OPTION_SESSION in args:
            raise ErreurCoffre(USAGE, "%s est une option globale : elle se place AVANT la commande" % OPTION_SESSION)
        return args
    from . import session
    from .config import charger
    if len(args) < 2:
        raise ErreurCoffre(USAGE, "%s attend un numéro de descripteur" % OPTION_SESSION)
    n = session.numero_de_descripteur(args[1], OPTION_SESSION)
    commande = args[2:]
    if OPTION_SESSION in commande or commande[:1] == ["session"]:
        session.fermer(n)
        # `session ouvrir` déballe TOUJOURS par l'enclave (invariant 4) : une session devant elle
        # ne sert à rien, et la refuser ici empêche qu'un jour une session en rouvre une autre —
        # se prolongeant sans le mot de passe de l'utilisateur ni la durée maximale.
        raise ErreurCoffre(USAGE, "%s : une seule fois, et jamais devant « session » (une session s'ouvre par "
                                  "l'enclave)" % OPTION_SESSION)
    config = charger()
    materiau = session.recevoir(n, config.borne_session)  # étapes 1 à 3 : code 2
    session.installer(Contexte(config), materiau)  # étapes 4 (code 9), 5 (code 8) et 6
    return commande


OPTION_MAGASIN = "--magasin"

# Les commandes qui NE passent PAS par les magasins secrets (infra/serveur) : elles ignoreraient `--magasin`, et un appelant
# qui croit s'être borné à infra se tromperait en silence (revue AVAL-2 N4 : `rechiffrer serveur` sous `--magasin infra`). Le
# refus est la seule issue honnête ; toute autre commande — dont `coffre <service> [<champ>]` — consulte le périmètre.
COMMANDES_SANS_PERIMETRE = (
    "help", "-h", "--help", "edit", "chrome-read", "list", "ls", "all",  # aide et commandes retirées
    "rechiffrer", "reconcile", "diagnostic", "journal", "journal-service", "lectures", "site-add",
    "site-comptes", "site-remplir",
    "appareils", "demandes", "demander-acces", "approuver", "revoquer", "cles", "secours", "session",
    "mise-en-service", "mode",
)


def _prendre_perimetre(args: List[str]) -> List[str]:
    """`coffre [--cles-perso-fd N] --magasin infra|serveur <commande>` (revue AVAL R2) : le périmètre de magasins secrets
    de CE processus — recherches, caches, lectures et écritures s'y bornent. Il ne FERME que : jamais il n'accorde un
    magasin que l'appareil n'a pas. Posé par le serveur MCP restreint à `ecrire:infra`, qui n'a aucune raison de voir ni
    de modifier une entrée `serveur` parce que l'appareil, lui, a `ecrire:serveur`."""
    if not args or args[0] != OPTION_MAGASIN:
        if OPTION_MAGASIN in args:
            raise ErreurCoffre(USAGE, "%s est une option globale : elle se place AVANT la commande" % OPTION_MAGASIN)
        return args
    if len(args) < 3 or args[1] not in MAGASINS_PERIMETRABLES:
        raise ErreurCoffre(USAGE, "usage : coffre %s infra|serveur <commande>" % OPTION_MAGASIN)
    if args[2] in COMMANDES_SANS_PERIMETRE:
        raise ErreurCoffre(USAGE, "%s ne s'applique pas à « %s » (il borne les secrets infra et serveur) : refusé plutôt "
                                  "qu'ignoré" % (OPTION_MAGASIN, args[2]))
    installer_perimetre((args[1],))
    return args[2:]


def main(argv: Optional[List[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    try:
        return _executer(_prendre_perimetre(_prendre_session(args)))
    except ErreurCoffre as e:
        avertir(e.message)
        return e.code
    except ci.ErreurIdentite as e:
        avertir("nom refusé : %s" % e)
        return USAGE
    except KeyboardInterrupt:
        return 130
    except BrokenPipeError:
        return 0
    except Exception as e:  # noqa: BLE001 — jamais une trace brute (elle peut citer une variable)
        if os.environ.get("COFFRE_TRACE") == "1":
            raise
        avertir("erreur interne (%s) : issue inconnue — « coffre diagnostic »" % type(e).__name__)
        return INCONNUE
