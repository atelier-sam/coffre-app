import CoffreNoyau
import SwiftUI

// Les composants communs de Coffre.app (maquette, onglet « Le système ») : un groupe de champs, une ligne de champ, un
// bouton à symbole, l'en-tête d'une fiche. Toutes les pages les emploient, pour que la même chose ait le même visage.

/// Un bloc de la fiche : verre léger, filet clair, lignes séparées par un trait.
struct GroupeChamps<Contenu: View>: View {
    var titre: String?
    @ViewBuilder let contenu: () -> Contenu

    init(_ titre: String? = nil, @ViewBuilder contenu: @escaping () -> Contenu) {
        self.titre = titre
        self.contenu = contenu
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            if let titre {
                Text(titre).font(.coffreMini).foregroundStyle(Color.coffreAttenue)
                    .padding(.horizontal, 12).padding(.top, 9).padding(.bottom, 2)
            }
            // Les traits se posent ENTRE les lignes, d'où qu'elles viennent (conditions et boucles comprises).
            Group(subviews: contenu()) { lignes in
                ForEach(lignes) { ligne in
                    if ligne.id != lignes.first?.id {
                        Rectangle().fill(Color.coffreFilet.opacity(0.6)).frame(height: 1)
                    }
                    ligne
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .modifier(SurfaceGroupe())
    }
}

/// La surface d'un groupe, seule : voile translucide et liseré plus vif en haut, comme un bord de verre.
struct SurfaceGroupe: ViewModifier {
    @Environment(\.colorScheme) private var theme

    func body(content: Content) -> some View {
        let forme = RoundedRectangle(cornerRadius: Mesure.rayonM, style: .continuous)
        content
            .background(Color.coffreSurface.opacity(0.55), in: forme)
            .clipShape(forme)
            .overlay {
                forme.strokeBorder(LinearGradient(colors: theme == .dark
                                                  ? [.white.opacity(0.17), .white.opacity(0.07)]
                                                  : [.white, .black.opacity(0.1)],
                                                  startPoint: .top, endPoint: .bottom), lineWidth: 1)
            }
            .shadow(color: .black.opacity(0.1), radius: 1, y: 1)
    }
}

/// Une ligne de la fiche : le nom à gauche, la valeur, puis les actions, qui apparaissent au survol.
struct LigneChamp<Valeur: View, Actions: View>: View {
    let nom: String
    var largeurNom: CGFloat = 116
    var choisie = false
    /// Garder les actions à l'écran sans survol (édition en cours, valeur révélée).
    var actionsFixes = false
    @ViewBuilder let valeur: () -> Valeur
    @ViewBuilder let actions: () -> Actions

    @State private var survol = false

    var body: some View {
        HStack(spacing: 10) {
            Text(nom).foregroundStyle(Color.coffreAttenue).lineLimit(1).truncationMode(.middle)
                .frame(width: largeurNom, alignment: .leading)
                .help(nom)
            valeur().fontWeight(.medium).lineLimit(1).truncationMode(.middle)
                .frame(maxWidth: .infinity, alignment: .leading)
            HStack(spacing: 2) { actions() }
                .opacity(survol || choisie || actionsFixes ? 1 : 0.35)
        }
        .font(.coffreTexte)
        .padding(.leading, 12).padding(.trailing, 8)
        .frame(minHeight: Mesure.hauteurChamp)
        .background(Color.coffreAccent.opacity(choisie ? 0.16 : survol ? 0.07 : 0))
        .contentShape(Rectangle())
        .onHover { survol = $0 }
        .animation(.easeOut(duration: 0.1), value: survol)
    }
}

extension LigneChamp where Actions == EmptyView {
    init(nom: String, largeurNom: CGFloat = 116, @ViewBuilder valeur: @escaping () -> Valeur) {
        self.init(nom: nom, largeurNom: largeurNom, valeur: valeur, actions: { EmptyView() })
    }
}

/// Un bouton à symbole : le nom du geste est dans l'infobulle et pour VoiceOver.
struct BoutonIcone: View {
    let symbole: String
    let aide: String
    var taille: CGFloat = 13
    var accent = false
    let action: () -> Void

    @State private var survol = false
    @Environment(\.isEnabled) private var actif

    var body: some View {
        Button(action: action) {
            Image(systemName: symbole).font(.system(size: taille))
                .contentTransition(.symbolEffect(.replace))
                .foregroundStyle(accent ? Color.coffreAccentTexte : survol ? Color.primary : Color.coffreAttenue)
                .frame(width: 26, height: 26)
                .background(Color.primary.opacity(survol && actif ? 0.08 : 0), in: RoundedRectangle(cornerRadius: Mesure.rayonS))
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .opacity(actif ? 1 : 0.4)
        .onHover { survol = $0 }
        .help(aide)
        .accessibilityLabel(aide)
    }
}

/// L'en-tête d'une fiche : la pastille, le nom, ce que c'est, et les actions à droite.
struct EnTeteFiche<Actions: View>: View {
    enum Genre { case compte(String), symbole(String) }

    let image: Genre
    let titre: String
    let sousTitre: String
    @ViewBuilder let actions: () -> Actions

    var body: some View {
        HStack(spacing: 12) {
            switch image {
            case .compte(let nom): TuileCompte(nom: nom, taille: 40)
            case .symbole(let s):
                Image(systemName: s).font(.system(size: 18, weight: .medium)).foregroundStyle(.white)
                    .frame(width: 40, height: 40)
                    .background(Color(hex: "5A5FCF"), in: RoundedRectangle(cornerRadius: 9, style: .continuous))
            }
            VStack(alignment: .leading, spacing: 1) {
                Text(titre).font(.coffreTitre2).lineLimit(1).truncationMode(.middle).textSelection(.enabled)
                if !sousTitre.isEmpty {
                    Text(sousTitre).font(.coffrePetit).foregroundStyle(Color.coffreAttenue).lineLimit(2)
                }
            }
            Spacer(minLength: 8)
            actions()
        }
    }
}

extension EnTeteFiche where Actions == EmptyView {
    init(icone: String, titre: String, sousTitre: String) {
        self.init(image: .symbole(icone), titre: titre, sousTitre: sousTitre, actions: { EmptyView() })
    }
}

/// Un message d'état dans une page : une erreur, une attente. Le motif reste sélectionnable.
struct Bandeau<Contenu: View>: View {
    let icone: String
    let couleur: Color
    @ViewBuilder let contenu: () -> Contenu

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 10) {
            Image(systemName: icone).foregroundStyle(couleur)
            contenu().font(.coffreTexte).fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 12).padding(.vertical, 10)
        .background(couleur.opacity(0.1), in: RoundedRectangle(cornerRadius: Mesure.rayonM, style: .continuous))
    }
}

/// Une pastille : un mot court et son symbole.
struct Pastille: View {
    let texte: String
    var symbole: String?
    var couleur = Color.coffreAttenue

    var body: some View {
        HStack(spacing: 4) {
            if let symbole { Image(systemName: symbole).font(.system(size: 9.5, weight: .semibold)) }
            Text(texte).lineLimit(1)
        }
        .font(.system(size: 11, weight: .medium)).foregroundStyle(couleur)
        .padding(.horizontal, 7).padding(.vertical, 2)
        .background(couleur.opacity(0.14), in: Capsule())
        .fixedSize()
    }
}

/// Bouton plein indigo : l'action principale de la page, une seule à l'écran.
struct BoutonPleinAccent: ButtonStyle {
    @Environment(\.isEnabled) private var actif

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.system(size: 13, weight: .semibold))
            .foregroundStyle(Color.coffreSurAccent)
            .padding(.horizontal, 14).padding(.vertical, 5)
            .background(Color.coffreAccent, in: Capsule())
            .opacity(!actif ? 0.45 : configuration.isPressed ? 0.8 : 1)
            .contentShape(Capsule())
    }
}

/// « Copié » : la capsule de verre qui confirme la copie. Pour un secret, elle se resserre ensuite en un anneau qui se vide
/// jusqu'à l'effacement du presse-papiers (maquette, « Copier : le verre s'étire » et « Le presse-papiers s'efface »).
struct CapsuleCopie: View {
    let signal: SignalCopie?

    @State private var etendue = true
    @Environment(\.accessibilityReduceMotion) private var reduire

    var body: some View {
        ZStack {
            if let signal {
                HStack(spacing: 8) {
                    if signal.secret {
                        Anneau(debut: signal.date, duree: PressePapiersCoffre.delaiEffacement).frame(width: 16, height: 16)
                    } else {
                        Image(systemName: "checkmark").foregroundStyle(Color.coffreOk).fontWeight(.semibold)
                    }
                    if etendue {
                        Text(signal.secret ? "Copié · effacé dans \(Int(PressePapiersCoffre.delaiEffacement)) s" : "Copié")
                            .font(.coffreTexte).fixedSize().transition(.opacity)
                    }
                }
                .padding(.horizontal, etendue ? 16 : 10).frame(height: 36)
                .glassEffect(.regular, in: .capsule)
                .help("Le presse-papiers s'efface quand l'anneau est vide")
                .transition(reduire ? .opacity : .opacity.combined(with: .scale(scale: 0.85)).combined(with: .move(edge: .bottom)))
            }
        }
        .animation(.smooth(duration: 0.28), value: signal)
        .task(id: signal?.id) {
            etendue = true
            try? await Task.sleep(for: .seconds(2.4))
            guard !Task.isCancelled else { return }
            withAnimation(reduire ? nil : .smooth(duration: 0.28)) { etendue = false }
        }
    }
}

/// Un anneau qui se vide en `duree` secondes.
private struct Anneau: View {
    let debut: Date
    let duree: Double

    var body: some View {
        TimelineView(.periodic(from: debut, by: 0.5)) { t in
            let reste = max(0, 1 - t.date.timeIntervalSince(debut) / duree)
            ZStack {
                Circle().stroke(Color.coffreAttenue.opacity(0.3), lineWidth: 2)
                Circle().trim(from: 0, to: reste).stroke(Color.coffreAccentTexte, style: StrokeStyle(lineWidth: 2, lineCap: .round))
                    .rotationEffect(.degrees(-90))
                    .animation(.linear(duration: 0.5), value: reste)
            }
        }
        .accessibilityHidden(true)
    }
}

/// Une copie vient d'être faite (jamais ce qui a été copié).
struct SignalCopie: Equatable {
    let id = UUID()
    let date = Date()
    let secret: Bool
}
