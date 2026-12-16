import AppKit
import SwiftUI

// THÈME GRAPHITE. Mêmes jetons, mêmes valeurs que la maquette
// (docs/maquette-complete/jetons-produit.css) : tout est dit en OKLCH, à partir de trois réglages.
//   fond    teinte 270°, chroma 0,008 (gris presque neutre, à peine froid)
//   accent  teinte 275°, chroma 0,14  (indigo)
//   contraste 0
// L'ACCENT marque la sélection, un lien, l'action principale ; jamais un état. Une erreur est ROUGE (`coffreAlerte`) :
// l'ancien terracotta servait aux deux, l'indigo ne le peut pas.

extension Color {
    // Surfaces
    static let coffreFond = adaptatif(clair: (0.995, 0.0024, 270), sombre: (0.19, 0.008, 270))
    static let coffreSurface = adaptatif(clair: (0.972, 0.008, 270), sombre: (0.215, 0.008, 270))
    static let coffreChamp = adaptatif(clair: (0.94, 0.008, 270), sombre: (0.245, 0.008, 270))
    static let coffreFilet = adaptatif(clair: (0.905, 0.008, 270), sombre: (0.265, 0.008, 270))
    static let coffreAttenue = adaptatif(clair: (0.5, 0.008, 270), sombre: (0.66, 0.008, 270))

    // Accent
    static let coffreAccent = adaptatif(clair: (0.55, 0.14, 275), sombre: (0.7, 0.14, 275))
    /// Texte d'accent (lien, compteur) : contraste tenu sur le fond de la fiche.
    static let coffreAccentTexte = adaptatif(clair: (0.5, 0.15, 275), sombre: (0.77, 0.12, 275))
    /// Texte posé SUR l'accent : blanc en clair, presque noir en sombre (l'indigo y est clair).
    static let coffreSurAccent = adaptatif(clair: (1, 0, 0), sombre: (0.16, 0.02, 275))

    // États : vert = à jour ou sûr, ambre = à vérifier, rouge = fuite, refus ou erreur
    static let coffreOk = adaptatif(clair: (0.52, 0.13, 150), sombre: (0.74, 0.15, 150))
    static let coffreAttention = adaptatif(clair: (0.56, 0.12, 70), sombre: (0.8, 0.13, 75))
    static let coffreAlerte = adaptatif(clair: (0.55, 0.2, 25), sombre: (0.7, 0.18, 25))

    /// Init hex `#RRGGBB` : les pastilles des comptes, seules couleurs hors de l'échelle.
    init(hex: String) {
        var v: UInt64 = 0
        Scanner(string: hex.trimmingCharacters(in: CharacterSet.alphanumerics.inverted)).scanHexInt64(&v)
        self.init(.sRGB, red: Double(v >> 16 & 0xFF) / 255, green: Double(v >> 8 & 0xFF) / 255, blue: Double(v & 0xFF) / 255)
    }

    private typealias Lch = (l: Double, c: Double, h: Double)

    private static func adaptatif(clair: Lch, sombre: Lch) -> Color {
        let c = NSColor(oklch: clair.l, clair.c, clair.h)
        let s = NSColor(oklch: sombre.l, sombre.c, sombre.h)
        return Color(nsColor: NSColor(name: nil) { apparence in
            apparence.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua ? s : c
        })
    }
}

private extension NSColor {
    /// OKLCH vers sRGB (matrices de Björn Ottosson), bornée au gamut.
    convenience init(oklch l: Double, _ c: Double, _ h: Double) {
        let (a, b) = (c * cos(h * .pi / 180), c * sin(h * .pi / 180))
        let lms = [l + 0.3963377774 * a + 0.2158037573 * b,
                   l - 0.1055613458 * a - 0.0638541728 * b,
                   l - 0.0894841775 * a - 1.2914855480 * b].map { $0 * $0 * $0 }
        let lineaire = [4.0767416621 * lms[0] - 3.3077115913 * lms[1] + 0.2309699292 * lms[2],
                        -1.2684380046 * lms[0] + 2.6097574011 * lms[1] - 0.3413193965 * lms[2],
                        -0.0041960863 * lms[0] - 0.7034186147 * lms[1] + 1.7076147010 * lms[2]]
        let srgb = lineaire.map { v -> CGFloat in
            let b = min(max(v, 0), 1)
            return CGFloat(b <= 0.0031308 ? 12.92 * b : 1.055 * pow(b, 1 / 2.4) - 0.055)
        }
        self.init(srgbRed: srgb[0], green: srgb[1], blue: srgb[2], alpha: 1)
    }
}

/// L'échelle de la maquette : un rayon ou un corps hors de cette liste est un défaut de dessin.
enum Mesure {
    static let rayonS: CGFloat = 5
    static let rayonM: CGFloat = 8
    static let rayonL: CGFloat = 12
    static let largeurListe: CGFloat = 300
    /// Lignes de la fiche et de la liste.
    static let hauteurChamp: CGFloat = 38
}

extension Font {
    static let coffreTitre1 = Font.system(size: 22, weight: .semibold)
    static let coffreTitre2 = Font.system(size: 18, weight: .semibold)
    static let coffreTexte = Font.system(size: 13)
    static let coffrePetit = Font.system(size: 12)
    static let coffreMini = Font.system(size: 11, weight: .semibold)
}
