import AppKit
import CoffreNoyau
import SwiftUI

/// Menu de la barre des menus (maquette « Coffre, un seul mot de passe », écran 3) : l'état, ouvrir la
/// fenêtre, verrouiller ou déverrouiller sans l'ouvrir, réglages, quitter.
struct MenuCoffre: View {
    @Environment(ModeleApp.self) private var modele
    @Environment(\.openWindow) private var openWindow

    private var session: SessionCoffre { modele.session }

    var body: some View {
        Text(ligneEtat)
        Divider()
        // ⌃⌥⌘C est aussi un raccourci GLOBAL (RaccourciGlobal) : affiché ici pour être connu.
        Button("Ouvrir Coffre") { ouvrirFenetre() }
            .keyboardShortcut("c", modifiers: [.control, .option, .command])
        Button("Journal du coffre") { modele.montrerJournal() }
        switch session.etat {
        case .ouverte:
            Button("Verrouiller maintenant") { session.verrouiller(.bouton) }
            ChoixDeDuree()
        case .ouverture:
            Button("Déverrouillage en cours…") {}.disabled(true)
        case .verrouillee:
            Button("Déverrouiller…") {
                ouvrirFenetre()
                Task { await session.ouvrir() }
            }
        }
        Divider()
        let n = modele.appareils.enAttente
        Button(n > 0 ? "Appareils… (\(n) demande\(n > 1 ? "s" : ""))" : "Appareils…") {
            modele.ouvrirFenetre = openWindow
            modele.montrerAppareils()
        }
        SettingsLink { Text("Réglages…") }
            .keyboardShortcut(",")
        Button("Quitter Coffre") { NSApp.terminate(nil) }
            .keyboardShortcut("q")
    }

    private var ligneEtat: String {
        switch session.etat {
        case .ouverte(let o) where o.sansEcheance: "Coffre ouvert"
        case .ouverte(let o): "Coffre ouvert jusqu'à \(Heure.echeance(o.echeance))"
        case .ouverture: "Coffre : ouverture…"
        case .verrouillee: "Coffre verrouillé"
        }
    }

    private func ouvrirFenetre() {
        modele.ouvrirFenetre = openWindow
        modele.montrerFenetre()
    }
}
