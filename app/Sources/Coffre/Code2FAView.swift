import AppKit
import CoffreNoyau
import ScreenCaptureKit
import SwiftUI
import UniformTypeIdentifiers

// Les codes 2FA à l'écran. Un code n'est pas un mot de passe : il tourne seul et ne vaut plus rien trente secondes après. Il se
// montre donc en grand et toujours vivant, coffre verrouillé compris (les agents le lisent sans déverrouillage, le masquer ne
// protégeait rien). Ce qui se garde, c'est la graine : elle ne s'affiche pas.

/// Le code du moment, en grand, avec les secondes qui lui restent. Un clic n'importe où le copie.
struct CarteCode2FA: View {
    let entree: EntreeInventaire
    /// Le titre, dans une fiche qui a plusieurs graines.
    var nom: String?
    /// Dans la page « Codes 2FA » : la carte dit de quel compte il s'agit.
    var enGrille = false

    @Environment(ModeleApp.self) private var modele
    @State private var survol = false

    private var code: Code2FA? { modele.codes.codes[entree.id] }

    var body: some View {
        Button { if let code { modele.copier(code.code, secret: true) } } label: {
            Group {
                if enGrille {
                    VStack(alignment: .leading, spacing: 10) {
                        HStack(spacing: 10) {
                            TuileCompte(nom: entree.service, taille: 28)
                            VStack(alignment: .leading, spacing: 1) {
                                Text(entree.service).font(.system(size: 13, weight: .semibold)).lineLimit(1)
                                if let compte = code?.compte, !compte.isEmpty {
                                    Text(compte).font(.coffrePetit).foregroundStyle(Color.coffreAttenue).lineLimit(1).truncationMode(.middle)
                                }
                            }
                            Spacer(minLength: 4)
                            copie
                        }
                        .frame(height: 32)
                        HStack { chiffres(30); Spacer(minLength: 8); anneau }
                    }
                } else {
                    HStack(spacing: 16) {
                        VStack(alignment: .leading, spacing: 3) {
                            Text(nom ?? "Code 2FA").font(.coffreMini).foregroundStyle(Color.coffreAttenue)
                            chiffres(34)
                        }
                        Spacer(minLength: 8)
                        copie
                        anneau
                    }
                }
            }
            .padding(.horizontal, 16).padding(.vertical, 13)
            .background(survol ? Color.coffreChamp : .coffreSurface, in: .rect(cornerRadius: 10))
            .overlay { RoundedRectangle(cornerRadius: 10).strokeBorder(Color.coffreFilet, lineWidth: 0.5) }
            .contentShape(.rect)
        }
        .buttonStyle(.plain).pointerStyle(.link)
        .onHover { survol = $0 }
        .animation(.easeOut(duration: 0.12), value: survol)
        .help("Copier le code")
        .accessibilityLabel("\(entree.service), code \(code?.code ?? "en cours"), copier")
    }

    private func chiffres(_ taille: CGFloat) -> some View {
        Text(code?.espace ?? "— — —").font(.system(size: taille, weight: .medium, design: .rounded).monospacedDigit())
            .foregroundStyle(code == nil ? Color.coffreAttenue : .primary).contentTransition(.numericText()).lineLimit(1)
    }

    private var copie: some View {
        Image(systemName: "doc.on.doc").font(.system(size: 13)).foregroundStyle(Color.coffreAttenue).opacity(survol ? 1 : 0)
    }

    @ViewBuilder private var anneau: some View {
        if let code, let fin = modele.codes.fins[entree.id] { CompteARebours(fin: fin, periode: code.periode) }
    }
}

/// L'anneau qui se vide, et les secondes en son centre ; ambre sur la fin.
private struct CompteARebours: View {
    let fin: Date
    let periode: Int

    var body: some View {
        TimelineView(.animation(minimumInterval: 0.05)) { t in
            let reste = max(0, fin.timeIntervalSince(t.date))
            let couleur: Color = reste < 6 ? .coffreAttention : .coffreAccent
            Circle().stroke(Color.coffreFilet, lineWidth: 3)
                .overlay {
                    Circle().trim(from: 0, to: min(1, reste / Double(periode)))
                        .stroke(couleur, style: .init(lineWidth: 3, lineCap: .round)).rotationEffect(.degrees(-90))
                }
                .overlay { Text("\(Int(reste.rounded(.up)))").font(.system(size: 12, weight: .semibold).monospacedDigit()).foregroundStyle(couleur) }
                .frame(width: 36, height: 36)
        }
    }
}

/// « Ajouter un code 2FA » : le QR code du site (une fenêtre à l'écran, une image collée ou déposée), sinon la clé en texte.
struct Formulaire2FA: View {
    @Binding var service: String
    @Binding var graine: String

    @State private var erreur: String?
    @State private var fichier = false
    @State private var vise = false
    @State private var fenetre = ChoixFenetre()

    private var lu: Bool { graine.lowercased().hasPrefix("otpauth") }

    var body: some View {
        Section("QR code du site") {
            VStack(spacing: 10) {
                Image(systemName: lu ? "checkmark.circle.fill" : "qrcode.viewfinder").font(.system(size: 30))
                    .foregroundStyle(lu ? Color.coffreOk : .coffreAccent).contentTransition(.symbolEffect(.replace))
                Text(lu ? resume : "Dépose l'image ici").font(.coffrePetit).foregroundStyle(Color.coffreAttenue)
                HStack(spacing: 8) {
                    Button("Lire une fenêtre", systemImage: "macwindow") { lireFenetre() }
                        .help("Choisis la fenêtre qui montre le QR code")
                    Button("Coller", systemImage: "doc.on.clipboard") { coller() }
                    Button("Image…", systemImage: "photo") { fichier = true }
                }
                .controlSize(.small)
                if let erreur { Text(erreur).font(.coffrePetit).foregroundStyle(Color.coffreAlerte) }
            }
            .frame(maxWidth: .infinity).padding(.vertical, 12)
            .overlay {
                RoundedRectangle(cornerRadius: 8)
                    .strokeBorder(vise ? Color.coffreAccent : .coffreFilet, style: .init(lineWidth: 1, dash: lu ? [] : [5, 4]))
            }
            .onDrop(of: [.image, .fileURL], isTargeted: $vise) { deposer($0) }
        }
        .fileImporter(isPresented: $fichier, allowedContentTypes: [.image]) { r in
            guard case .success(let u) = r else { return }
            let acces = u.startAccessingSecurityScopedResource()
            defer { if acces { u.stopAccessingSecurityScopedResource() } }
            lire(NSImage(contentsOf: u))
        }
        Section("Service") {
            TextField("ex. github, ovh", text: $service).textFieldStyle(.roundedBorder)
        }
        if !lu {
            Section("Ou la clé en texte") {
                ChampSaisieSecrete(invite: "Clé", texte: $graine, lisibleAuDepart: false)
            }
        }
    }

    private var resume: String {
        let e = LecteurQR.etiquette(graine)
        return ["QR code lu", e.emetteur, e.compte].filter { !$0.isEmpty }.joined(separator: " · ")
    }

    private func lire(_ image: NSImage?) { lire(image?.cgImage(forProposedRect: nil, context: nil, hints: nil)) }

    private func lire(_ image: CGImage?) {
        guard let image, let adresse = LecteurQR.adresse2FA(image) else {
            erreur = "Pas de QR code 2FA dans cette image"
            return
        }
        erreur = nil
        withAnimation(.smooth(duration: 0.25)) { graine = adresse }
        if service.isEmpty { service = LecteurQR.service(LecteurQR.etiquette(adresse).emetteur) }
    }

    private func coller() { lire(NSImage(pasteboard: .general)) }

    private func lireFenetre() {
        Task {
            switch await fenetre.choisir() {
            case .image(let i): lire(i)
            case .annule: break
            case .echec: erreur = "Fenêtre illisible : copie l'image du QR code puis « Coller »"
            }
        }
    }

    private func deposer(_ objets: [NSItemProvider]) -> Bool {
        guard let o = objets.first(where: { $0.canLoadObject(ofClass: NSImage.self) }) else { return false }
        _ = o.loadObject(ofClass: NSImage.self) { image, _ in
            let donnees = (image as? NSImage)?.tiffRepresentation
            Task { @MainActor in lire(donnees.flatMap(NSImage.init(data:))) }
        }
        return true
    }
}

/// Le sélecteur de fenêtres du SYSTÈME : L'utilisateur montre une fenêtre, l'app en reçoit une seule image. Pas d'autorisation
/// « Enregistrement de l'écran » à donner, et l'app ne voit rien d'autre.
@MainActor
final class ChoixFenetre: NSObject, SCContentSharingPickerObserver {
    enum Issue { case image(CGImage), annule, echec }

    private var attente: CheckedContinuation<Issue, Never>?

    func choisir() async -> Issue {
        rendre(.annule)
        let p = SCContentSharingPicker.shared
        var reglages = SCContentSharingPickerConfiguration()
        reglages.allowedPickerModes = [.singleWindow]
        p.defaultConfiguration = reglages
        p.add(self)
        p.isActive = true
        return await withCheckedContinuation { c in
            attente = c
            p.present()
        }
    }

    private func rendre(_ i: Issue) {
        guard let a = attente else { return }
        attente = nil
        SCContentSharingPicker.shared.remove(self)
        SCContentSharingPicker.shared.isActive = false
        a.resume(returning: i)
    }

    nonisolated func contentSharingPicker(_ picker: SCContentSharingPicker, didCancelFor stream: SCStream?) {
        Task { @MainActor in rendre(.annule) }
    }

    nonisolated func contentSharingPickerStartDidFailWithError(_ error: any Error) {
        Task { @MainActor in rendre(.echec) }
    }

    nonisolated func contentSharingPicker(_ picker: SCContentSharingPicker, didUpdateWith filter: SCContentFilter, for stream: SCStream?) {
        let reglages = SCStreamConfiguration()
        reglages.width = Int(filter.contentRect.width * CGFloat(filter.pointPixelScale))
        reglages.height = Int(filter.contentRect.height * CGFloat(filter.pointPixelScale))
        reglages.showsCursor = false
        SCScreenshotManager.captureImage(contentFilter: filter, configuration: reglages) { image, _ in
            Task { @MainActor in self.rendre(image.map(Issue.image) ?? .echec) }
        }
    }
}
