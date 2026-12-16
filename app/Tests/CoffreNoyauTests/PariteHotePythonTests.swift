// Parité de FORME avec l'hôte Python (cli/coffre_cli/hote_natif.py) : pour chaque message que
// l'extension envoie, les deux hôtes rendent les MÊMES clés, avec les MÊMES types (pas les mêmes
// valeurs). L'extension (background.js, popup.js, content.js) lit `ok`, `error`, `results`, `message`,
// `dashboard` : une clé renommée la casserait sans bruit.
//
// Côté Python, SEUL `hote_natif` est importé, avec `commandes` et `contexte` REMPLACÉS par des doublures
// dans `sys.modules` avant l'import (aucun état réel, aucune enclave, aucun coffre) ; HOME est un dossier
// temporaire (l'hôte Python y écrit son journal et son drapeau) et `subprocess.run` ne lance rien.
// Côté Swift, la chaîne ENTIÈRE : hôte en processus → socket → serveur → service → doublure de la CLI.

import Foundation
import Testing
@testable import CoffreNoyau
@testable import CoffreRelais

@Suite("Relais : parité de forme avec l'hôte Python")
@MainActor
struct PariteHotePythonTests {
    struct Cas {
        let nom: String
        let message: [String: Any]
        var echec = false
    }

    static let capture: [String: Any] = ["target": "perso", "url": "https://exemple.test/connexion", "username": "alice",
                                         "password": "mot-de-passe-de-banc", "note": "Capturé via Chrome", "name": "Titre"]

    static var cas: [Cas] {
        var pro = capture; pro["target"] = "pro"
        var sansMdp = capture; sansMdp["password"] = ""
        var inconnue = capture; inconnue["target"] = "off"
        return [
            Cas(nom: "ping", message: ["action": "ping"]),
            Cas(nom: "ouvrir", message: ["action": "open-dashboard"]),
            Cas(nom: "recherche", message: ["action": "search", "target": "perso", "query": "banque"]),
            Cas(nom: "recherche_vide", message: ["action": "search", "target": "perso", "query": "zzzz"]),
            Cas(nom: "recherche_pro", message: ["action": "search", "target": "pro", "query": "banque"]),
            Cas(nom: "recherche_courte", message: ["action": "search", "target": "perso", "query": " a "]),
            Cas(nom: "recherche_sans_cible", message: ["action": "search", "query": "banque"]),
            Cas(nom: "recherche_echec", message: ["action": "search", "target": "perso", "query": "banque"], echec: true),
            Cas(nom: "enregistrement", message: capture),
            Cas(nom: "enregistrement_pro", message: pro),
            Cas(nom: "enregistrement_sans_mdp", message: sansMdp),
            Cas(nom: "enregistrement_cible_inconnue", message: inconnue),
            Cas(nom: "enregistrement_echec", message: capture, echec: true),
        ]
    }

    /// La FORME d'une valeur JSON : ses clés et les types de ses feuilles, jamais ses valeurs.
    static func forme(_ v: Any) -> String {
        switch v {
        case let d as [String: Any]:
            return "{" + d.keys.sorted().map { "\($0):\(forme(d[$0]!))" }.joined(separator: ",") + "}"
        case let a as [Any]:
            return "[" + Set(a.map(forme)).sorted().joined(separator: "|") + "]"
        case is String: return "texte"
        case is NSNull: return "nul"
        default:
            return estBooleen(v) ? "booléen" : "nombre"
        }
    }

    nonisolated static let scriptPython = #"""
    import json, os, sys, types
    sys.path.insert(0, sys.argv[1])
    CAS = json.load(sys.stdin)
    ECHEC = {"actif": False}

    from coffre_cli.codes import ErreurCoffre, CONNEXION

    contexte = types.ModuleType("coffre_cli.contexte")
    contexte.Contexte = lambda: object()
    commandes = types.ModuleType("coffre_cli.commandes")
    def recherche_perso(ctx, q):
        if ECHEC["actif"]:
            raise ErreurCoffre(CONNEXION, "connexion impossible (doublure)")
        return [] if q == "zzzz" else [{"id": "a" * 32, "name": "n", "username": "u", "url": "https://x.test"}]
    def ajouter_site(ctx, url, ident, mdp, note=""):
        if ECHEC["actif"]:
            raise ErreurCoffre(CONNEXION, "connexion impossible (doublure)")
        return {"id": "b" * 32, "cree": True}
    commandes.recherche_perso = recherche_perso
    commandes.ajouter_site = ajouter_site
    sys.modules["coffre_cli.contexte"] = contexte
    sys.modules["coffre_cli.commandes"] = commandes

    import subprocess
    subprocess.run = lambda *a, **k: None
    from coffre_cli import hote_natif as h
    h.log = lambda m: None

    sortie = []
    for c in CAS:
        ECHEC["actif"] = c.get("echec", False)
        try:
            sortie.append(h.traiter(c["message"]))
        except Exception:
            sortie.append({"ok": False, "error": "erreur interne de l'hôte"})
    print(json.dumps(sortie))
    """#

    static var dossierCLI: URL {
        // app/Tests/CoffreNoyauTests/<ce fichier> → racine du dépôt → cli/
        URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
            .deletingLastPathComponent().deletingLastPathComponent().appendingPathComponent("cli")
    }

    /// Les réponses de l'hôte Python. Le processus est attendu HORS du fil principal : cette suite est
    /// @MainActor, et une attente synchrone y affamerait les autres suites qui le partagent (mesuré :
    /// une attente de 0,3 s devenue plus de 8 s sous charge).
    static func reponsesPython(_ cas: [Cas]) async throws -> [[String: Any]] {
        let hote = dossierCLI.appendingPathComponent("coffre_cli/hote_natif.py")
        try #require(FileManager.default.fileExists(atPath: hote.path), "hôte Python introuvable : \(hote.path)")
        let maison = Banc.etatTemporaire()
        let entree = try JSONSerialization.data(withJSONObject: cas.map { ["message": $0.message, "echec": $0.echec] })
        let dossier = dossierCLI.path
        let (code, sortie, erreurs) = try await withCheckedThrowingContinuation {
            (suite: CheckedContinuation<(Int32, Data, Data), Error>) in
            DispatchQueue.global().async {
                let p = Process()
                p.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
                p.arguments = ["-I", "-c", scriptPython, dossier]
                p.environment = ["PATH": "/usr/bin:/bin", "HOME": maison.path,
                                 "COFFRE_ETAT": maison.appendingPathComponent("etat").path]
                let e = Pipe(), o = Pipe(), r = Pipe()
                p.standardInput = e
                p.standardOutput = o
                p.standardError = r
                do {
                    try p.run()
                } catch {
                    return suite.resume(throwing: error)
                }
                e.fileHandleForWriting.write(entree)
                try? e.fileHandleForWriting.close()
                let sortie = o.fileHandleForReading.readDataToEndOfFile()
                let erreurs = r.fileHandleForReading.readDataToEndOfFile()
                p.waitUntilExit()
                suite.resume(returning: (p.terminationStatus, sortie, erreurs))
            }
        }
        try #require(code == 0, "hôte Python : \(String(decoding: erreurs.suffix(2000), as: UTF8.self))")
        return try #require(try JSONSerialization.jsonObject(with: sortie) as? [[String: Any]])
    }

    @Test("chaque message de l'extension : mêmes clés, mêmes types que l'hôte Python")
    func pariteDeForme() async throws {
        let cas = Self.cas
        let python = try await Self.reponsesPython(cas)
        try #require(python.count == cas.count)

        let normal = BancSession()
        try await normal.ouvrir()
        let enEchec = BancSession(scenario: ["codes": ["site-find": 3, "site-add": 3]])
        try await enEchec.ouvrir()
        var formesPython: [String: String] = [:]
        for (c, r) in zip(cas, python) { formesPython[c.nom] = Self.forme(r) }

        for c in cas {
            let b = c.echec ? enEchec : normal
            let etat = BancRelais.etatCourt()
            defer { BancRelais.nettoyer(etat) }
            let svc = ServiceRelais(client: b.client, attenteDeverrouillage: 1, journal: JournalMemoire(), montrer: {})
            let s = ServeurRelais(etat: etat, verificateur: PairFactice(.accepte), journal: JournalMemoire()) { q in
                await svc.traiter(q)
            }
            try s.demarrer()
            let sortie = await BancRelais.hote(message: BancRelais.json(c.message), BancRelais.dependances(
                etat: etat, paquet: BancRelais.fauxPaquet(dans: etat), journal: JournalMemoire()))
            s.arreter()
            let swift = try #require(BancRelais.objet(sortie), "\(c.nom) : pas de réponse")
            #expect(Self.forme(swift) == formesPython[c.nom], "\(c.nom) : Swift \(Self.forme(swift)) ≠ Python \(formesPython[c.nom] ?? "?")")
            // Et la même issue (ok / refus) : une parité de forme qui dirait oui là où Python dit non
            // ne serait pas une parité.
            #expect(swift["ok"] as? Bool == python[cas.firstIndex { $0.nom == c.nom }!]["ok"] as? Bool, "\(c.nom) : ok diffère")
        }
        // Le banc n'est pas vide de sens : les formes attendues sont bien variées.
        #expect(Set(formesPython.values).count >= 5, "\(formesPython)")
        #expect(formesPython["recherche"] == "{ok:booléen,results:[{id:texte,name:texte,url:texte,username:texte}]}")
        #expect(formesPython["enregistrement"] == "{message:texte,ok:booléen}")
        #expect(formesPython["recherche_pro"] == "{error:texte,ok:booléen}")
        #expect(formesPython["ping"] == "{dashboard:booléen,ok:booléen}")
    }

    @Test("les refus que l'hôte Python formulait sont repris MOT POUR MOT")
    func refusMotPourMot() async throws {
        let cas = Self.cas.filter { ["recherche_pro", "recherche_courte", "recherche_sans_cible", "enregistrement_pro",
                                     "enregistrement_sans_mdp", "enregistrement_cible_inconnue"].contains($0.nom) }
        let python = try await Self.reponsesPython(cas)
        for (c, r) in zip(cas, python) {
            let (_, a) = AnalyseRelais.analyser(BancRelais.json(c.message))
            #expect(a == .refus(.erreur(try #require(r["error"] as? String))), "\(c.nom)")
        }
    }
}
