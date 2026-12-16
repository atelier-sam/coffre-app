import SwiftUI

// CE QUI ARRIVE À L'ÉCRAN. Sans cela, au début on ne voit rien, puis tout vient sauter d'un seul coup.
// Trois règles : la place est réservée dès la première image (squelettes à la taille finale), le contenu prend cette place en
// cascade, et rien ne pousse ce qui est déjà lu.

/// Au banc, `COFFRE_APP_LENTEUR=10` étire les animations : une capture peut alors en montrer le milieu.
enum Mouvement {
    private static let lenteur = ProcessInfo.processInfo.environment["COFFRE_APP_LENTEUR"].flatMap(Double.init) ?? 1
    static func ralenti(_ a: Animation) -> Animation { lenteur > 1 ? a.speed(1 / lenteur) : a }
    static let remplacement = ralenti(.smooth(duration: 0.4))
}

/// Une apparition : du flou au net, en montant de quelques points. `rang` la décale de ses voisines.
struct Cascade: ViewModifier {
    let rang: Int
    /// Faux : la vue est posée d'emblée (une ligne qui a déjà sa propre entrée).
    var active = true

    @Environment(\.accessibilityReduceMotion) private var reduire
    @State private var vue = false

    func body(content: Content) -> some View {
        let posee = vue || !active
        content
            .opacity(posee ? 1 : 0)
            .offset(y: posee || reduire ? 0 : 10)
            .blur(radius: posee || reduire ? 0 : 5)
            .onAppear { withAnimation(Mouvement.ralenti(.smooth(duration: 0.45).delay(Double(rang) * 0.035))) { vue = true } }
    }
}

extension View {
    func cascade(_ rang: Int, active: Bool = true) -> some View { modifier(Cascade(rang: rang, active: active)) }
    /// Une place réservée : un reflet la traverse, le même pour toute la page (il suit l'horloge, pas la vue).
    func reflet() -> some View { modifier(Reflet()) }
}

private struct Reflet: ViewModifier {
    @Environment(\.accessibilityReduceMotion) private var reduire
    @Environment(\.colorScheme) private var theme

    func body(content: Content) -> some View {
        content.overlay {
            if !reduire {
                TimelineView(.animation) { t in
                    GeometryReader { g in
                        let p = (t.date.timeIntervalSinceReferenceDate / 1.5).truncatingRemainder(dividingBy: 1)
                        LinearGradient(colors: [.clear, .white.opacity(theme == .dark ? 0.16 : 0.7), .clear], startPoint: .leading, endPoint: .trailing)
                            .frame(width: g.size.width * 0.7)
                            .offset(x: g.size.width * (1.7 * p - 0.7))
                    }
                }
                .mask(content)
                .allowsHitTesting(false)
            }
        }
        .accessibilityHidden(true)
    }
}

/// Une barre de texte à venir.
struct Barre: View {
    var largeur: CGFloat
    var hauteur: CGFloat = 8
    var body: some View { RoundedRectangle(cornerRadius: hauteur / 2, style: .continuous).fill(Color.primary.opacity(0.09)).frame(width: largeur, height: hauteur) }
}

/// La place d'une ligne : pastille, libellé, détail. Largeurs variées mais fixes, pour qu'elle ne scintille pas d'un dessin à l'autre.
struct LigneAVenir: View {
    let rang: Int
    var pastille: CGFloat = 26
    var detail = true

    var body: some View {
        HStack(spacing: 10) {
            RoundedRectangle(cornerRadius: pastille * 0.23, style: .continuous).fill(Color.primary.opacity(0.09)).frame(width: pastille, height: pastille)
            VStack(alignment: .leading, spacing: 6) {
                Barre(largeur: [150, 112, 170, 128][rang % 4])
                if detail { Barre(largeur: [86, 120, 96, 74][rang % 4], hauteur: 6) }
            }
            Spacer(minLength: 0)
            if detail { Barre(largeur: 44, hauteur: 6) }
        }
        .padding(.horizontal, 12)
    }
}
