import AppKit
import CoffreNoyau
import SwiftUI

struct CoffreApp: App {
    @NSApplicationDelegateAdaptor(DelegueApp.self) private var delegue
    @State private var modele = ModeleApp.partage

    var body: some Scene {
        Window(modele.titre, id: FenetreCoffre.identifiant) {
            Racine()
                .environment(modele)
                .background(FenetreNonRestauree())
                #if DEBUG
                .environment(\.scenarioBanc, ScenarioBanc.deLEnvironnement)
                #endif
        }
        .defaultSize(width: 1120, height: 720)
        .commands {
            CommandGroup(replacing: .newItem) {
                BoutonAjout().environment(modele)
            }
            // Le Journal est une page de la fenêtre du coffre (barre latérale) ; ⇧⌘J y mène d'où qu'on soit.
            CommandGroup(after: .sidebar) {
                Button("Journal du coffre") { modele.montrerJournal() }
                    .keyboardShortcut("j", modifiers: [.command, .shift])
                Button("Relire le coffre") { NotificationCenter.default.post(name: .coffreDemandeRelecture, object: nil) }
                    .keyboardShortcut("r")
            }
            MenuCompte()
            CommandGroup(replacing: .help) {
                Button("Nouveautés") {
                    UserDefaults.standard.removeObject(forKey: Nouveautes.cle)
                    modele.montrerFenetre()
                }
            }
        }

        MenuBarExtra {
            MenuCoffre().environment(modele)
        } label: {
            IconeBarre().environment(modele)
        }
        .menuBarExtraStyle(.menu)

        Settings {
            ReglagesView().environment(modele)
        }
    }
}

enum FenetreCoffre {
    static let identifiant = "coffre"
}

final class DelegueApp: NSObject, NSApplicationDelegate {
    /// Fermer la fenêtre ne quitte pas : l'icône de la barre des menus reste (et la session avec).
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }

    func applicationSupportsSecureRestorableState(_ app: NSApplication) -> Bool { true }

    /// Clic sur l'icône (Dock, Finder, Launchpad) alors que l'app tourne sans fenêtre : la scène `Window` (unique)
    /// n'est PAS rouverte par SwiftUI, et comme l'app survit à la fermeture de sa fenêtre (ci-dessus), rien
    /// n'apparaissait. Il fallait la forcer à quitter puis la relancer. On rouvre donc la fenêtre du
    /// coffre ici, par l'ouverture de SwiftUI que l'icône de la barre des menus garde toujours prête.
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if !flag { MainActor.assumeIsolated { ModeleApp.partage.montrerFenetre() } }
        return true
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        // La fin de l'app doit passer par willTerminate (qui efface le tampon) : ni terminaison
        // automatique, ni soudaine (aussi posé dans Info.plist).
        ProcessInfo.processInfo.disableAutomaticTermination("session du coffre")
        ProcessInfo.processInfo.disableSuddenTermination()
        MainActor.assumeIsolated {
            ModeleApp.partage.enregistrerRaccourci()
            ModeleApp.partage.demarrerRelais()
            ModeleApp.partage.demarrerReleveDemandes()
        }
    }

    func applicationWillTerminate(_ notification: Notification) {
        MainActor.assumeIsolated {
            ModeleApp.partage.effacerSecretsDeLAssistant()
            ModeleApp.partage.arreterRelais()
        }
    }
}

/// Retire la fenêtre du mécanisme de restauration d'AppKit, et cache son titre dans la barre
/// (maquette : le sélecteur Privé/Pro en tête ; le titre reste pour le menu Fenêtre et Mission Control).
private struct FenetreNonRestauree: NSViewRepresentable {
    /// `false` pour une fenêtre sans en-tête propre (Appareils) : le titre de la barre dit où l'on est.
    var cacherTitre = true

    func makeNSView(context: Context) -> NSView {
        let v = NSView()
        let cacher = cacherTitre
        DispatchQueue.main.async { Self.regler(v.window, cacherTitre: cacher) }
        return v
    }

    func updateNSView(_ nsView: NSView, context: Context) {
        Self.regler(nsView.window, cacherTitre: cacherTitre)
    }

    private static func regler(_ w: NSWindow?, cacherTitre: Bool) {
        w?.isRestorable = false
        w?.titleVisibility = cacherTitre ? .hidden : .visible
        agrandirUneFois(w)
    }

    /// Les trois colonnes demandent plus large que l'ancienne fenêtre, dont la taille est retenue par macOS : une fenêtre
    /// restée étroite est agrandie UNE fois, puis la taille choisie par la personne est respectée.
    private static func agrandirUneFois(_ w: NSWindow?) {
        let cle = "fenetre-trois-colonnes"
        guard let w, let ecran = w.screen, !UserDefaults.standard.bool(forKey: cle) else { return }
        UserDefaults.standard.set(true, forKey: cle)
        let visible = ecran.visibleFrame
        let l = min(1120, visible.width), h = min(720, visible.height)
        guard w.frame.width < l || w.frame.height < h else { return }
        let taille = CGSize(width: max(w.frame.width, l), height: max(w.frame.height, h))
        let x = min(max(w.frame.midX - taille.width / 2, visible.minX), visible.maxX - taille.width)
        let y = min(max(w.frame.midY - taille.height / 2, visible.minY), visible.maxY - taille.height)
        w.setFrame(NSRect(origin: CGPoint(x: x, y: y), size: taille), display: true)
    }
}

/// Icône de la barre des menus : une clé, pleine quand le coffre perso est ouvert.
struct IconeBarre: View {
    @Environment(ModeleApp.self) private var modele
    @Environment(\.openWindow) private var openWindow

    var body: some View {
        let n = modele.appareils.enAttente
        HStack(spacing: 2) {
            Image(systemName: modele.session.estOuverte ? "key.fill" : "key")
            // Le badge : une demande d'accès attend l'utilisateur (PLAN P5).
            if n > 0 { Text("\(n)") }
        }
        .accessibilityLabel((modele.session.estOuverte ? "Coffre ouvert" : "Coffre verrouillé")
                            + (n > 0 ? ", \(n) demande\(n > 1 ? "s" : "") d'accès" : ""))
        .onAppear { modele.ouvrirFenetre = openWindow }
    }
}

/// « Ajouter un identifiant… » (⌘N) dans le menu Fichier.
struct BoutonAjout: View {
    @Environment(ModeleApp.self) private var modele
    @Environment(\.openWindow) private var openWindow

    var body: some View {
        Button("Ajouter un identifiant…") {
            openWindow(id: FenetreCoffre.identifiant)
            NSApp.activate(ignoringOtherApps: true)
            NotificationCenter.default.post(name: .coffreDemandeAjout, object: nil)
        }
        .keyboardShortcut("n")
    }
}

extension Notification.Name {
    static let coffreDemandeAjout = Notification.Name("com.atelier-sam.coffre.demande-ajout")
    /// Une requête de Chrome attend le déverrouillage : la fenêtre passe sur le coffre Privé.
    static let coffreDemandeDeverrouillage = Notification.Name("com.atelier-sam.coffre.demande-deverrouillage")
}
