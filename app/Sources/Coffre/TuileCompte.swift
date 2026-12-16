import CoffreNoyau
import SwiftUI

/// La tuile d'un compte : son initiale sur sa teinte (Monogramme, calculé sur place, jamais un favicon
/// téléchargé). Un point ambre dans le coin : utilisable par les agents (remplace l'icône grise qui se
/// répétait sur chaque ligne, vue au banc du 27/11).
struct TuileCompte: View {
    let nom: String
    var taille: CGFloat = 26
    var agents = false
    /// `nom` est un auteur (« claude/halo ») : l'initiale du projet, pas du programme.
    var estAgent = false

    /// Palette fermée de la maquette Graphite : huit teintes sourdes, aucune ne se confond avec l'accent ni un état.
    static let teintes = ["4A6FA5", "4F7A6B", "8A6D4A", "7A5A8A", "3F7D8C", "A8663A", "5B6B8A", "7A6A3A"].map { Color(hex: $0) }

    var body: some View {
        let m = estAgent ? Monogramme.pourAgent(nom) : Monogramme.pour(nom)
        ZStack {
            RoundedRectangle(cornerRadius: taille * 0.23, style: .continuous)
                .fill(m.genre == .note ? Color.primary.opacity(0.12) : TuileCompte.teintes[m.teinte % TuileCompte.teintes.count])
            switch m.genre {
            case .lettre:
                Text(m.lettre).font(.system(size: taille * 0.46, weight: .semibold, design: .default))
                    .foregroundStyle(.white.opacity(0.95))
            case .reseau:
                Image(systemName: "network").font(.system(size: taille * 0.46, weight: .medium))
                    .foregroundStyle(.white.opacity(0.92))
            case .note:
                Image(systemName: "note.text").font(.system(size: taille * 0.46))
                    .foregroundStyle(.secondary)
            }
        }
        .frame(width: taille, height: taille)
        .overlay(alignment: .bottomTrailing) {
            if agents {
                Circle().fill(Color.coffreAttention)
                    .frame(width: taille * 0.34, height: taille * 0.34)
                    .overlay(Circle().strokeBorder(Color(nsColor: .windowBackgroundColor), lineWidth: 1.5))
                    .offset(x: taille * 0.1, y: taille * 0.1)
                    .help("Utilisable par les agents")
                    .accessibilityLabel("Utilisable par les agents")
            }
        }
        .accessibilityHidden(!agents)
    }
}
