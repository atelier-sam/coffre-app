import CoffreNoyau
import SwiftUI

/// LA valeur posée par un événement d'historique, partout où un événement s'affiche (fil d'une carte,
/// journal du coffre) : masquée, l'œil la lit par `reveal --version` (le même chemin vérifié que la
/// valeur actuelle) et la re-masque seule après 30 s ; la copie passe par le presse-papiers du coffre,
/// effacé après un délai. Une seule source, un seul visage.
struct PastilleValeur: View {
    let cible: Cible
    let idEntree: String
    let version: String
    /// Captures hors écran : la valeur montrée en clair d'emblée, comme après un clic sur l'œil.
    var revelerAuDepart = false

    @Environment(ModeleApp.self) private var modele
    @State private var valeur: String?
    @State private var visible = false
    @State private var enLecture = false
    @State private var echec: String?
    @State private var copiee = false

    var body: some View {
        HStack(spacing: 6) {
            Group {
                if let echec {
                    Text(echec).foregroundStyle(Color.coffreAlerte).lineLimit(1)
                } else if visible, let valeur {
                    Text(valeur).font(.caption.monospaced()).textSelection(.enabled).lineLimit(1).truncationMode(.middle)
                } else {
                    Text("••••••••").font(.caption.monospaced()).foregroundStyle(.secondary)
                }
            }
            .font(.caption)
            Spacer(minLength: 4)
            if enLecture { ProgressView().controlSize(.mini) }
            Button {
                Task { await basculer() }
            } label: {
                Image(systemName: visible ? "eye.slash" : "eye").font(.system(size: 11))
            }
            .buttonStyle(.borderless).foregroundStyle(.secondary)
            .help(visible ? "Masquer" : "Afficher cette valeur")
            Button {
                Task { await copier() }
            } label: {
                Image(systemName: copiee ? "checkmark" : "doc.on.doc").font(.system(size: 11))
                    .foregroundStyle(copiee ? Color.coffreOk : .secondary)
            }
            .buttonStyle(.borderless)
            .help("Copier cette valeur (effacée du presse-papiers après un délai)")
        }
        .padding(.horizontal, 8).padding(.vertical, 3)
        .background(Color.primary.opacity(0.06), in: RoundedRectangle(cornerRadius: 6, style: .continuous))
        .frame(maxWidth: 260, alignment: .leading)
        .task(id: version) { if revelerAuDepart { await basculer() } }
    }

    private func lire() async -> String? {
        if let valeur { return valeur }
        enLecture = true
        defer { enLecture = false }
        switch await modele.client.reveler(cible, id: idEntree, version: version) {
        case .success(let v):
            valeur = v
            echec = nil
            return v
        case .failure(let e):
            echec = e.description
            return nil
        }
    }

    private func basculer() async {
        if visible {
            visible = false
            return
        }
        guard await lire() != nil else { return }
        visible = true
        // Une ancienne valeur affichée se re-masque seule : elle ne reste pas à l'écran si l'utilisateur s'éloigne.
        DispatchQueue.main.asyncAfter(deadline: .now() + 30) { visible = false }
    }

    private func copier() async {
        guard let v = await lire(), !v.isEmpty else { return }
        modele.copier(v, secret: true)
        copiee = true
        DispatchQueue.main.asyncAfter(deadline: .now() + 1.1) { copiee = false }
    }
}
