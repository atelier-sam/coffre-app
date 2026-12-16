import CoffreNoyau
import Observation
import SwiftUI

/// Où l'extension est posée, lu dans les dossiers de Chrome (jamais écrit).
@MainActor @Observable
final class EtatChrome {
    private(set) var profils: [ProfilChrome]?

    /// Le dossier de l'extension, livré dans l'app ; nil dans une construction qui ne l'a pas.
    let dossier: URL?
    /// Au banc, les profils de ce Mac n'ont rien à faire dans une capture.
    private let auBanc: Bool

    init() {
        #if DEBUG
        let env = ProcessInfo.processInfo.environment
        auBanc = env["COFFRE_APP_DOUBLURE"] != nil
        if let d = env["COFFRE_APP_EXTENSION"] { dossier = URL(fileURLWithPath: d); return }
        #else
        auBanc = false
        #endif
        dossier = Bundle.main.resourceURL.map { $0.appendingPathComponent("Coffre pour Chrome") }
            .flatMap { FileManager.default.fileExists(atPath: $0.path) ? $0 : nil }
    }

    /// Un geste attend l'utilisateur : Chrome sert, et l'extension n'est dans aucun profil.
    var aAjouter: Bool {
        guard dossier != nil, let profils, !profils.isEmpty else { return false }
        return !profils.contains(where: \.extensionPosee) || profils.contains { $0.copieFigee(dossier) }
    }

    func relire() async {
        if auBanc { profils = [ProfilChrome(dir: "a", name: "Travail"), ProfilChrome(dir: "b", name: "Perso")]; return }
        let l = await Task.detached { ProfilsChrome.lister().filter { $0.sertEncore() } }.value
        if l != profils { withAnimation(Mouvement.remplacement) { profils = l } }
    }

    func suivre(toutesLes secondes: Double) async {
        while !Task.isCancelled {
            await relire()
            try? await Task.sleep(for: .seconds(secondes))
        }
    }

    /// Dans la dernière fenêtre de Chrome utilisée, donc dans son profil.
    func ouvrirExtensions() {
        guard let chrome = NSWorkspace.shared.urlForApplication(withBundleIdentifier: "com.google.Chrome"),
              let page = URL(string: "chrome://extensions") else { return }
        NSWorkspace.shared.open([page], withApplicationAt: chrome, configuration: NSWorkspace.OpenConfiguration())
    }
}

/// La page « Chrome » : l'extension à glisser, les trois gestes, et les profils qui l'ont.
/// Chrome n'accepte aucune installation faite par une autre app : le glisser est le geste le plus court qu'il laisse.
struct ChromeView: View {
    @Environment(ModeleApp.self) private var modele

    private var chrome: EtatChrome { modele.chrome }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                VStack(alignment: .leading, spacing: 3) {
                    Text("Chrome").font(.coffreTitre1)
                    Text("Google remplit d'abord. Coffre remplit depuis son bouton, et range les clés que tu copies.")
                        .font(.coffreTexte).foregroundStyle(Color.coffreAttenue)
                }
                if let d = chrome.dossier { poser(d).cascade(1) }
                profils.cascade(2)
            }
            .padding(24)
            .frame(maxWidth: 760, alignment: .leading)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .task { await chrome.suivre(toutesLes: 2) }
    }

    private func poser(_ dossier: URL) -> some View {
        HStack(spacing: 28) {
            DossierExtension(url: dossier)
            VStack(alignment: .leading, spacing: 14) {
                etape(1) { Button("Ouvrir la page Extensions") { chrome.ouvrirExtensions() }.buttonStyle(BoutonPleinAccent()) }
                etape(2) { Text("Dans Chrome, active « Mode développeur », en haut à droite.") }
                etape(3) { Text("Glisse l'icône de gauche sur cette page.") }
            }
            Spacer(minLength: 0)
        }
        .padding(20)
        .modifier(SurfaceGroupe())
    }

    private func etape(_ n: Int, @ViewBuilder _ contenu: () -> some View) -> some View {
        HStack(spacing: 10) {
            Text("\(n)").font(.coffreMini.monospacedDigit()).foregroundStyle(Color.coffreAccentTexte)
                .frame(width: 22, height: 22).background(Color.coffreAccent.opacity(0.18), in: Circle())
            contenu().font(.coffreTexte).fixedSize(horizontal: false, vertical: true)
        }
        .frame(minHeight: 28)
    }

    @ViewBuilder private var profils: some View {
        if let l = chrome.profils, !l.isEmpty {
            GroupeChamps("Profils") {
                ForEach(l) { p in
                    HStack(spacing: 10) {
                        TuileCompte(nom: p.name, taille: 22, estAgent: true)
                        Text(p.name).font(.coffreTexte)
                        Spacer()
                        let figee = p.copieFigee(chrome.dossier)
                        Text(figee ? "Ancienne copie, à glisser de nouveau" : p.extensionPosee ? "Posée" : "À ajouter").font(.coffrePetit).foregroundStyle(Color.coffreAttenue)
                            .contentTransition(.opacity)
                        Image(systemName: figee ? "arrow.triangle.2.circlepath" : p.extensionPosee ? "checkmark.circle.fill" : "circle.dashed")
                            .foregroundStyle(figee ? Color.coffreAccentTexte : p.extensionPosee ? Color.coffreOk : Color.coffreAttenue)
                            .contentTransition(.symbolEffect(.replace))
                    }
                    .padding(.horizontal, 12).frame(height: 38)
                }
            }
        }
    }
}

/// L'extension elle-même, à prendre à la souris.
private struct DossierExtension: View {
    let url: URL
    @State private var survol = false

    private var icone: NSImage? { NSImage(contentsOf: url.appendingPathComponent("icons/128.png")) }

    var body: some View {
        Group {
            if let icone { Image(nsImage: icone).resizable().interpolation(.high) } else { Image(systemName: "puzzlepiece.extension.fill").resizable().scaledToFit() }
        }
        .frame(width: 96, height: 96)
        .shadow(color: .black.opacity(survol ? 0.4 : 0.2), radius: survol ? 14 : 6, y: survol ? 8 : 3)
        .scaleEffect(survol ? 1.05 : 1)
        .padding(16)
        .overlay { RoundedRectangle(cornerRadius: 18, style: .continuous).strokeBorder(Color.coffreAccent.opacity(survol ? 0.7 : 0.35), style: StrokeStyle(lineWidth: 1.2, dash: [5, 4])) }
        .contentShape(.rect)
        .animation(.smooth(duration: 0.2), value: survol)
        .onHover { survol = $0 }
        .pointerStyle(.grabIdle)
        .overlay { PriseDeFichier(url: url, image: icone) }
        .contextMenu { Button("Montrer dans le Finder", systemImage: "folder") { NSWorkspace.shared.activateFileViewerSelecting([url]) } }
        .help("À glisser dans Chrome")
        .accessibilityLabel("L'extension, à glisser dans Chrome")
    }
}

/// Le glisser d'AppKit, avec l'adresse du VRAI dossier. `onDrag` de SwiftUI en pose une copie dans un dossier temporaire : Chrome
/// gardait cette copie-là, jamais mise à jour (vu le 15/12 dans deux profils).
private struct PriseDeFichier: NSViewRepresentable {
    let url: URL
    let image: NSImage?

    func makeNSView(context: Context) -> Prise { Prise() }
    func updateNSView(_ v: Prise, context: Context) { (v.url, v.image) = (url, image) }

    final class Prise: NSView, NSDraggingSource {
        var url: URL?
        var image: NSImage?

        override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
        override var mouseDownCanMoveWindow: Bool { false }
        override func mouseDown(with event: NSEvent) {}
        override func mouseDragged(with event: NSEvent) {
            guard let url else { return }
            let objet = NSDraggingItem(pasteboardWriter: url as NSURL)
            objet.setDraggingFrame(bounds.insetBy(dx: 16, dy: 16), contents: image)
            beginDraggingSession(with: [objet], event: event, source: self)
        }

        func draggingSession(_ session: NSDraggingSession, sourceOperationMaskFor context: NSDraggingContext) -> NSDragOperation { [.copy, .link, .generic] }
    }
}
