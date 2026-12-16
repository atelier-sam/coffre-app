import SwiftUI

/// Ce qui a changé dans l'app, montré UNE fois par version marquante au-dessus de la fenêtre (une mise à
/// jour se voit DANS l'app). Changer `version` et `lignes` ensemble ; le menu Aide le rouvre.
struct Nouveautes: View {
    static let version = "2026-12-sans-doublon"
    static let cle = "nouveautes-vues"

    let allerAChrome: () -> Void
    let fermer: () -> Void

    @State private var la = false
    @Environment(\.accessibilityReduceMotion) private var reduire

    private static let lignes: [(symbole: String, titre: String, texte: String)] = [
        ("key.horizontal", "Une clé ne se range plus deux fois", "Coffre reconnaît une clé qu'il a déjà, même sous un autre nom. Il se tait dans Chrome, et les agents sont renvoyés vers la bonne."),
        ("hand.raised", "Une question, une seule fois", "Un compte laissé de côté ne revient plus de page en page. Deux fois de suite, Coffre a compris."),
        ("arrow.triangle.2.circlepath", "L'extension est à glisser une dernière fois", "Chrome lisait une copie figée. Reprends-la dans la page Chrome : elle suivra ensuite l'app toute seule."),
    ]

    var body: some View {
        ZStack {
            Color.black.opacity(la ? 0.35 : 0).ignoresSafeArea().onTapGesture(perform: partir)
            if la {
                VStack(alignment: .leading, spacing: 18) {
                    Text("Du nouveau dans Coffre").font(.coffreTitre1)
                    ForEach(Self.lignes, id: \.titre) { l in
                        HStack(alignment: .top, spacing: 12) {
                            Image(systemName: l.symbole).font(.system(size: 16)).foregroundStyle(Color.coffreAccentTexte).frame(width: 26)
                            VStack(alignment: .leading, spacing: 2) {
                                Text(l.titre).font(.coffreTexte.weight(.semibold))
                                Text(l.texte).font(.coffreTexte).foregroundStyle(Color.coffreAttenue).fixedSize(horizontal: false, vertical: true)
                            }
                        }
                    }
                    HStack {
                        Spacer()
                        Button("Plus tard", action: partir).buttonStyle(.plain).foregroundStyle(Color.coffreAttenue).padding(.trailing, 8)
                        Button("Ouvrir la page Chrome") { allerAChrome(); partir() }.buttonStyle(BoutonPleinAccent()).keyboardShortcut(.defaultAction)
                    }
                }
                .padding(24).frame(width: 440)
                .glassEffect(.regular.tint(Color.coffreFond.opacity(0.55)), in: .rect(cornerRadius: 22))
                .transition(reduire ? .opacity : .opacity.combined(with: .scale(scale: 0.96)))
            }
        }
        .onAppear { withAnimation(.smooth(duration: 0.45).delay(0.9)) { la = true } }
    }

    private func partir() {
        withAnimation(.smooth(duration: 0.2)) { la = false } completion: { fermer() }
    }
}
