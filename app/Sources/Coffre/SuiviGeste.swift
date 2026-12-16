import CoffreNoyau
import SwiftUI

/// Le temps depuis le début du geste, à la seconde : la preuve que ça tourne quand aucun compte n'est possible.
struct TempsEcoule: View {
    let debut: Date

    var body: some View {
        TimelineView(.periodic(from: debut, by: 1)) { t in
            let s = max(0, Int(t.date.timeIntervalSince(debut)))
            Text(String(format: "%d:%02d", s / 60, s % 60))
                .font(.callout.monospacedDigit()).foregroundStyle(.secondary)
        }
        .help("Temps écoulé")
    }
}

/// Ce que fait le geste en cours : une barre et un compte par coffre dès que la CLI rechiffre, sinon la roue, `attente` et
/// le temps écoulé. Un seul composant pour l'assistant, l'approbation et la révocation.
struct SuiviGeste: View {
    let suivi: SuiviRechiffrement
    let debut: Date?
    let attente: String

    var body: some View {
        if let m = suivi.magasins.last {
            HStack(spacing: 10) {
                ProgressView(value: m.fraction).frame(width: 140).tint(Color.coffreAccent)
                Text("\(nom(m.nom)) \(m.recus) / \(m.total)").font(.callout.monospacedDigit()).foregroundStyle(.secondary)
                    .help("\(m.prepares) préparés sur ce Mac, \(m.recus) reçus par le serveur, sur \(m.total)")
                if let debut { TempsEcoule(debut: debut) }
            }
        } else {
            HStack(spacing: 10) {
                ProgressView().controlSize(.small)
                Text(attente).font(.callout).foregroundStyle(.secondary)
                if let debut { TempsEcoule(debut: debut) }
            }
        }
    }

    private func nom(_ m: String) -> String {
        switch m {
        case "perso": "Privé"
        case "infra": "Infra"
        default: "Serveur"
        }
    }
}
