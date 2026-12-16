import CoffreNoyau
import SwiftUI

/// Réglages (maquette, écran 4) : durée (« Jamais » compris), deux interrupteurs, et ce que la session ne donne jamais.
struct ReglagesView: View {
    @Environment(ModeleApp.self) private var modele

    var body: some View {
        @Bindable var reglages = modele.reglages
        Form {
            Section {
                ChoixDeDuree()
                Toggle("Verrouiller à la mise en veille", isOn: $reglages.verrouillerEnVeille)
                Toggle("Verrouiller quand l'écran se verrouille", isOn: $reglages.verrouillerEcranVerrouille)
            } footer: {
                Text("Le terminal et les agents ne profitent jamais de cette ouverture : hors de l'app, lire un compte privé demande toujours ton mot de passe.")
                    .foregroundStyle(.secondary)
            }
            if modele.refusRelais != nil || modele.revision != nil {
                Section {
                    if let refus = modele.refusRelais {
                        Label("Extension Chrome déconnectée : \(refus)", systemImage: "exclamationmark.triangle.fill")
                            .foregroundStyle(Color.coffreAlerte)
                    }
                    if let r = modele.revision {
                        LabeledContent("Version") { Text(String(r.prefix(7))).monospaced().textSelection(.enabled) }
                    }
                }
            }
        }
        .formStyle(.grouped)
        .tint(Color.coffreAccent)
        .frame(width: 500)
        .fixedSize(horizontal: false, vertical: true)
    }
}
