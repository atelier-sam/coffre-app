import CoffreNoyau
import SwiftUI

/// Tous les codes 2FA, vivants. UNE commande les calcule ensemble, puis on dort jusqu'au prochain changement ; rien ne tourne
/// quand aucun code n'est à l'écran.
@MainActor
@Observable
final class CodesVivants {
    private(set) var codes: [String: Code2FA] = [:]
    private(set) var fins: [String: Date] = [:]
    private(set) var erreur: String?

    @ObservationIgnored private let client: ClientCoffre

    init(client: ClientCoffre) { self.client = client }

    /// Jouée par chaque vue qui montre un code (`.task`) ; s'arrête avec elle.
    func suivre() async {
        while !Task.isCancelled {
            await relire()
            let prochain = fins.values.min().map { max(0.05, $0.timeIntervalSinceNow) } ?? 30
            try? await Task.sleep(for: .seconds(erreur == nil ? prochain : 5), tolerance: .zero)
            basculer()
        }
    }

    /// L'heure est passée : le code suivant prend la place, la CLI confirme juste après.
    private func basculer() {
        let maintenant = Date()
        withAnimation(.smooth(duration: 0.35)) {
            for (id, fin) in fins where fin <= maintenant.addingTimeInterval(0.05) {
                guard var c = codes[id], !c.suivant.isEmpty else { continue }
                c.code = c.suivant
                c.suivant = ""
                codes[id] = c
                fins[id] = fin.addingTimeInterval(Double(c.periode))
            }
        }
    }

    func relire() async {
        switch await client.codes2FA() {
        case .success(let l):
            let maintenant = Date()
            fins = Dictionary(l.map { ($0.id, $0.fin(maintenant)) }, uniquingKeysWith: { a, _ in a })
            withAnimation(.smooth(duration: 0.35)) {
                codes = Dictionary(l.map { ($0.id, $0) }, uniquingKeysWith: { a, _ in a })
            }
            erreur = nil
        case .failure(let e):
            erreur = "Codes indisponibles : \(e)"
        }
    }
}

/// La page « Codes 2FA » : un authentificateur. Chaque compte montre son code sans qu'on ait à l'ouvrir ; un clic le copie.
struct Codes2FAView: View {
    let entrees: [EntreeInventaire]
    let requete: String
    let gestes: GestesListe
    let voirFiche: (String) -> Void
    let ajouter: () -> Void

    @Environment(ModeleApp.self) private var modele

    private var graines: [EntreeInventaire] {
        entrees.filter { $0.estGraine2FA && (requete.isEmpty || $0.service.localizedCaseInsensitiveContains(requete)) }
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                HStack(alignment: .firstTextBaseline) {
                    Text("Codes 2FA").font(.coffreTitre1)
                    Spacer()
                    Button("Ajouter", systemImage: "qrcode.viewfinder", action: ajouter).buttonStyle(.glass)
                }
                if let e = modele.codes.erreur {
                    Text(e).font(.coffrePetit).foregroundStyle(Color.coffreAlerte).textSelection(.enabled)
                }
                if graines.isEmpty {
                    vide.frame(maxWidth: .infinity).padding(.top, 90)
                } else {
                    LazyVGrid(columns: [GridItem(.adaptive(minimum: 250), spacing: 12)], spacing: 12) {
                        ForEach(graines) { e in
                            CarteCode2FA(entree: e, enGrille: true).contextMenu {
                                Button("Voir la fiche", systemImage: "list.bullet.rectangle") { voirFiche(e.id) }
                                MenuEntree(entree: e, gestes: gestes)
                            }
                        }
                    }
                }
            }
            .padding(24)
        }
    }

    @ViewBuilder private var vide: some View {
        if requete.isEmpty {
            ContentUnavailableView {
                Label("Aucun code", systemImage: "qrcode.viewfinder")
            } description: {
                Text("Montre au coffre le QR code d'un site : il donnera ses codes ici, et aux agents.")
            } actions: { Button("Ajouter un code", action: ajouter) }
        } else {
            ContentUnavailableView.search(text: requete)
        }
    }
}
