import AppKit
import CoffreNoyau
import SwiftUI

// CAPTURES HORS ÉCRAN — voir l'app sans jamais toucher l'écran de l'utilisateur.
//
// Pourquoi : tester l'application empêchait d'utiliser le Mac en même temps.
// Piloter la vraie fenêtre (clics synthétiques, saisie) volait le premier plan et le curseur. Ici :
//   • politique d'activation `.prohibited` : pas d'icône au Dock, jamais au premier plan, jamais la
//     fenêtre clé ; aucune barre des menus ;
//   • chaque scène est rendue dans une fenêtre JAMAIS montrée (hors de tout écran, jamais ordonnée),
//     puis photographiée par `cacheDisplay` ;
//   • l'état de la scène (recherche tapée, fiche choisie, édition ouverte) est INJECTÉ (`ScenarioBanc`)
//     au lieu d'être cliqué : rendu déterministe, rejouable par n'importe quel agent ;
//   • la CLI est la doublure des bancs (`COFFRE_APP_DOUBLURE`) : aucune donnée réelle, aucun secret.
//
// N'existe que dans la construction de DÉBOGAGE : construire.sh vérifie que sa phrase d'usage
// (« Coffre --captures ») est absente du binaire de production.
//
//   swift build && .build/debug/Coffre --captures <dossier doublure> <dossier de sortie> <scènes.json>
//
// scènes.json : [{"nom": "1-recherche", "requete": "M électronique", "groupe": "m-electronique.fr",
//                 "edition": "<id d'entrée>", "vue": "liste" | "ajout" | "reglages", "largeur": 900, "hauteur": 600}]
#if DEBUG

struct ScenarioBanc: Decodable, Sendable {
    var nom: String
    /// Le texte « tapé » dans la recherche.
    var requete: String?
    /// La fiche choisie (un groupe = une adresse ou un service). Sans elle, la recherche choisit.
    var groupe: String?
    /// L'id d'une entrée à ouvrir directement sur l'édition de sa valeur.
    var edition: String?
    /// « liste » (défaut) ou « ajout » (le formulaire d'ajout, rendu seul).
    var vue: String?
    var largeur: Double?
    var hauteur: Double?
    /// Secondes laissées à la doublure (session, inventaire, historique) avant la photo.
    var attente: Double?
    /// Rang (0 = le plus récent) d'un événement du fil dont la valeur posée est montrée en clair.
    var revelerFil: Int?
    /// « accueil » (défaut sans requête ni groupe) ou « journal » : la destination de la barre latérale.
    var destination: String?
    /// Avec la destination « journal » : l'agent dont on demande les modifications (« claude/halo »).
    var agent: String?
    /// L'état de la doublure de l'assistant « Mise en service » (`PresetsMiseEnService`), écrit AVANT la scène.
    var preset: String?
    /// La fenêtre est tenue pour au premier plan (la garde des 3 s compte) : sans elle, le bouton reste « Fonder ».
    var premierPlan: Bool?
    /// Un geste joué APRÈS l'apparition du plan : « plan » (attend le plan), « fonder » (attend 3 s puis fonde).
    var apres: String?
    /// Montrer la capsule « Copié » sans toucher au presse-papiers du Mac.
    var copie: Bool?
    /// La scène se pose coffre VERROUILLÉ.
    var verrouille: Bool?
    /// Ouvrir la feuille d'ajout.
    var ajout: Bool?
}

extension ScenarioBanc {
    /// Une scène dans la VRAIE fenêtre (`COFFRE_APP_SCENE`, JSON), pour juger les matières : hors écran, elles ne se peignent pas.
    static let deLEnvironnement: ScenarioBanc? = ProcessInfo.processInfo.environment["COFFRE_APP_SCENE"]
        .flatMap { try? JSONDecoder().decode(ScenarioBanc.self, from: Data($0.utf8)) }
}

private struct CleScenarioBanc: EnvironmentKey {
    static let defaultValue: ScenarioBanc? = nil
}

extension EnvironmentValues {
    var scenarioBanc: ScenarioBanc? {
        get { self[CleScenarioBanc.self] }
        set { self[CleScenarioBanc.self] = newValue }
    }
}

@MainActor
enum CapturesHorsEcran {
    static func lancer(_ args: [String]) -> Never {
        guard args.count == 3 else {
            FileHandle.standardError.write(Data("usage : Coffre --captures <dossier doublure> <sortie> <scènes.json>\n".utf8))
            exit(2)
        }
        let (doublure, sortie, fichier) = (args[0], args[1], args[2])
        guard let donnees = FileManager.default.contents(atPath: fichier),
              let scenes = try? JSONDecoder().decode([ScenarioBanc].self, from: donnees), !scenes.isEmpty else {
            FileHandle.standardError.write(Data("captures : \(fichier) illisible ou vide\n".utf8))
            exit(2)
        }
        // AVANT toute lecture de `ModeleApp.partage` : c'est elle qui branche la doublure.
        setenv("COFFRE_APP_DOUBLURE", doublure, 1)
        setenv("COFFRE_APP_BANC_SCENE", "ouvert", 1)
        try? FileManager.default.createDirectory(atPath: sortie, withIntermediateDirectories: true)

        let app = NSApplication.shared
        app.setActivationPolicy(.prohibited)
        // Garde-fou : une doublure qui ne répond pas ne laisse jamais un processus traîner.
        DispatchQueue.main.asyncAfter(deadline: .now() + 30 + Double(scenes.count) * 15) {
            FileHandle.standardError.write(Data("captures : délai global dépassé\n".utf8))
            exit(3)
        }
        Task { @MainActor in
            var code: Int32 = 0
            for s in scenes {
                if let chemin = await photographier(s, dans: sortie) {
                    print(chemin)
                } else {
                    FileHandle.standardError.write(Data("captures : « \(s.nom) » non rendue\n".utf8))
                    code = 1
                }
            }
            exit(code)
        }
        app.run()
        exit(0)
    }

    private static func photographier(_ s: ScenarioBanc, dans sortie: String) async -> String? {
        let taille = NSSize(width: s.largeur ?? 900, height: s.hauteur ?? 600)
        if let p = s.preset { PresetsMiseEnService.poser(p, doublure: ProcessInfo.processInfo.environment["COFFRE_APP_DOUBLURE"] ?? "") }
        let modele = ModeleApp.partage
        let racine: AnyView
        switch s.vue {
        case "reglages": racine = AnyView(ReglagesView().environment(modele))
        case "ajout": racine = AnyView(CoffreAddView(genre: .site, surAjout: {}).environment(modele))
        case "journal": racine = AnyView(JournalView(recherche: .constant(""), entrees: []).environment(modele))
        case "appareils": racine = AnyView(AppareilsView().environment(modele))
        default: racine = AnyView(CoffreView().environment(modele))
        }
        // `cacheDisplay` ne peint pas le fond de la fenêtre : le fond est posé sous la vue, et l'apparence est
        // celle du Mac de l'utilisateur (sombre), sinon un texte clair tombe sur du blanc .
        let hote = NSHostingView(rootView: racine
            .background(Color(nsColor: .windowBackgroundColor))
            .environment(\.scenarioBanc, s))
        hote.appearance = NSAppearance(named: .darkAqua)
        hote.frame = NSRect(origin: .zero, size: taille)
        // Hors de tout écran et JAMAIS ordonnée : ni montrée, ni clé, ni au premier plan.
        let fenetre = NSWindow(contentRect: NSRect(x: -40_000, y: -40_000, width: taille.width, height: taille.height),
                               styleMask: [.titled, .fullSizeContentView], backing: .buffered, defer: false)
        fenetre.isReleasedWhenClosed = false
        fenetre.appearance = NSAppearance(named: .darkAqua)
        fenetre.contentView = hote
        if let apres = s.apres {
            // Le plan de fondation n'apparaît qu'après la lecture de l'état et le geste « plan » de la CLI.
            let limite = Date().addingTimeInterval(20)
            while modele.appareils.planChoisi == nil, Date() < limite { try? await Task.sleep(for: .milliseconds(150)) }
            if apres == "fonder" {
                try? await Task.sleep(for: .seconds(GardeAffichage.delai + 0.4))
                await modele.miseEnService.fonder()
            }
        }
        try? await Task.sleep(for: .seconds(s.attente ?? 2.5))
        hote.layoutSubtreeIfNeeded()
        guard let rep = hote.bitmapImageRepForCachingDisplay(in: hote.bounds) else { return nil }
        hote.cacheDisplay(in: hote.bounds, to: rep)
        fenetre.contentView = nil
        fenetre.close()
        guard let png = rep.representation(using: .png, properties: [:]) else { return nil }
        let chemin = (sortie as NSString).appendingPathComponent(s.nom + ".png")
        return FileManager.default.createFile(atPath: chemin, contents: png) ? chemin : nil
    }
}

/// Les FAITS que la doublure rend à `coffre mise-en-service etat` pour chaque capture de l'assistant : les mêmes que ceux
/// des bancs (MiseEnServiceTests), écrits dans l'état de la doublure AVANT la scène. Une scène = un processus (l'assistant
/// garde son état d'une scène à l'autre : la scène « chargement » exige une première lecture).
@MainActor
enum PresetsMiseEnService {
    private static var avantFondation: [String: Any] { ["admin_pose": true, "secours_connue": true, "essai": "avant"] }
    private static var fondee: [String: Any] {
        avantFondation.merging(["depot_fonde": true, "adoptee": true, "ancre": "7K2Q-M4XD-9FRT-2LBN-H6WC"]) { $1 }
    }
    private static var etape5: [String: Any] {
        fondee.merging(["essai": "chaine", "sync": "a-jour", "enrol": true, "bundle_porte": true, "bundle_frais": true]) { $1 }
    }

    /// (faits, extras du scénario, clé du Mac créée)
    private static func definir(_ nom: String) -> (faits: [String: Any], extras: [String: Any], cle: Bool)? {
        switch nom {
        case "etape1": return ([:], [:], false)
        // Écran Appareils SANS chaîne : ni demande, ni appareil, ni autorité (la doublure y met `adopte: false`).
        case "vide":
            return ([:], ["demandes": [], "appareils": ["adopte": false, "transition": 0, "autorites": [], "appareils": []]], false)
        case "etape2": return ([:], [:], true)
        case "etape3": return (avantFondation, [:], true)
        // Temps R à 71 % : 1 885 entrées sur 2 627 (perso en cours ; infra et serveur finis).
        case "rechiffrement": return (fondee.merging(["rech": ["perso": [1840, 2582], "infra": [40, 40], "serveur": [5, 5]]]) { $1 }, [:], true)
        case "etape4": return (fondee, [:], true)
        case "etape5": return (etape5, [:], true)
        case "chargement": return (fondee, ["etat_lent": 12], true)
        case "erreur": return (avantFondation, ["falsifier": "capacite_changee"], true)
        case "horsligne": return (fondee, ["hote_absent": true], true)
        // Écran Appareils FINAL : chaîne adoptée, temps R fini, iphone inscrit, aucune demande en attente.
        case "final":
            let capacites = ["ecrire:infra", "ecrire:perso", "ecrire:serveur", "journal", "lire:infra", "lire:perso", "lire:serveur"]
            let vue: [String: Any] = [
                "adopte": true, "transition": 2, "ancre": "7K2Q-M4XD-9FRT-2LBN-H6WC", "registre": ["version": 2],
                "autorites": [["nom": "mac-se", "portee": "*"], ["nom": "secours", "portee": ["remplacer-autorite", "reprise"]]],
                "appareils": [["nom": "mac-mini", "actif": true, "age": "age1" + String(repeating: "n", count: 58), "capacites": capacites],
                              ["nom": "portable", "actif": true, "age": "age1" + String(repeating: "p", count: 58), "capacites": ["journal", "lire:infra"]],
                              ["nom": "iphone", "actif": true, "age": "age1" + String(repeating: "i", count: 58), "capacites": capacites]],
                "rechiffrement": ["infra": ["faits": 40, "total": 40], "perso": ["faits": 2582, "total": 2582], "serveur": ["faits": 5, "total": 5]]]
            return (etape5.merging(["inscrits": ["iphone"], "basculee": true]) { $1 }, ["demandes": [], "appareils": vue], true)
        default: return nil
        }
    }

    static func poser(_ nom: String, doublure: String) {
        guard let d = definir(nom), !doublure.isEmpty else { return }
        let etat = URL(fileURLWithPath: doublure).appendingPathComponent("etat", isDirectory: true)
        let fm = FileManager.default
        for reste in ["mes-faits.json", "mise-en-service", "autorite", "scenario.json", "journal.jsonl"] {
            try? fm.removeItem(at: etat.appendingPathComponent(reste))
        }
        try? fm.createDirectory(at: etat, withIntermediateDirectories: true)
        var scenario = d.extras
        scenario["mes"] = d.faits
        if let o = try? JSONSerialization.data(withJSONObject: scenario) { try? o.write(to: etat.appendingPathComponent("scenario.json")) }
        if d.cle {
            let dossier = etat.appendingPathComponent("autorite", isDirectory: true)
            try? fm.createDirectory(at: dossier, withIntermediateDirectories: true)
            try? Data((RangementBancApp.partage.clePublique + "\n").utf8).write(to: dossier.appendingPathComponent("mac-se.pub"))
            try? Data("poignee-de-banc".utf8).write(to: dossier.appendingPathComponent("mac-se.poignee"))
        }
    }
}
#endif
