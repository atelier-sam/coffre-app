import CoffreNoyau
import SwiftUI

/// La colonne du milieu : les comptes et les services, rangés par lettre, avec la date du dernier changement à droite
/// (le point indigo marque ce qui a bougé aujourd'hui). Les gestes secondaires sont au clic droit.
///
/// Une pile paresseuse plutôt qu'une `List` : la sélection de la maquette est un voile indigo discret, et `List` impose
/// l'aplat d'accent du système. Les flèches du clavier parcourent la liste comme dans une `List`.
struct ColonneListe: View {
    let sections: [SectionListe]
    @Binding var selection: CibleFiche?
    let verrouille: Bool
    let gestes: GestesListe

    @Environment(ModeleApp.self) private var modele
    @FocusState private var focus: Bool

    var body: some View {
        ScrollViewReader { defilement in
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 1) {
                    ForEach(rangees) { r in
                        switch r {
                        case .titre(let t):
                            Text(t).font(.coffreMini).foregroundStyle(Color.coffreAttenue)
                                .padding(.horizontal, 8).padding(.top, 8).padding(.bottom, 2)
                                .accessibilityAddTraits(.isHeader)
                        case .ligne(let l):
                            LigneDeListe(ligne: l, choisie: selection == l.cible)
                                .onTapGesture { selection = l.cible; focus = true }
                                .accessibilityAction { selection = l.cible }
                                .contextMenu { menu(l) }
                        }
                    }
                }
                .padding(.horizontal, 8).padding(.bottom, 10)
            }
            .scrollIndicators(.never)
            .focusable().focusEffectDisabled().focused($focus)
            .onKeyPress(.downArrow) { deplacer(1); return .handled }
            .onKeyPress(.upArrow) { deplacer(-1); return .handled }
            .onChange(of: selection) { _, s in if let s { defilement.scrollTo(Rangee.Cle.ligne(s)) } }
            .onAppear {
                // La liste arrive avec une fiche déjà choisie (venue de l'Accueil ou du Journal) : sa ligne se montre aussi.
                guard let s = selection else { return }
                DispatchQueue.main.async { defilement.scrollTo(Rangee.Cle.ligne(s), anchor: .center) }
            }
        }
        .safeAreaInset(edge: .top, spacing: 0) { if verrouille { bandeauVerrou } }
    }

    /// Titres et lignes à PLAT : avec deux `ForEach` imbriqués, une ligne passée de « D » à « Résultats » gardait son ancien
    /// contenu (date absente, sélection non marquée ; vu au banc le 15/12).
    private enum Rangee: Identifiable {
        enum Cle: Hashable { case titre(String), ligne(CibleFiche) }
        case titre(String), ligne(LigneListe)

        var id: Cle {
            switch self {
            case .titre(let t): .titre(t)
            case .ligne(let l): .ligne(l.cible)
            }
        }
    }

    private var rangees: [Rangee] { sections.flatMap { [.titre($0.titre)] + $0.lignes.map(Rangee.ligne) } }

    /// Coffre verrouillé : les services restent lisibles, les comptes de sites attendent.
    private var bandeauVerrou: some View {
        HStack(spacing: 8) {
            Image(systemName: "lock.fill").font(.system(size: 11)).foregroundStyle(Color.coffreAttenue)
            Text("Sites verrouillés").font(.coffrePetit).foregroundStyle(Color.coffreAttenue)
            Spacer(minLength: 4)
            if modele.session.etat == .ouverture {
                ProgressView().controlSize(.small)
            } else {
                Button("Déverrouiller") { Task { await modele.session.ouvrir() } }
                    .buttonStyle(.plain).font(.coffrePetit.weight(.semibold)).foregroundStyle(Color.coffreAccentTexte)
            }
        }
        .padding(.horizontal, 12).frame(height: 30)
        .background(Color.coffreAccent.opacity(0.1), in: RoundedRectangle(cornerRadius: Mesure.rayonM, style: .continuous))
        .padding(.horizontal, 8).padding(.top, 4)
    }

    private func deplacer(_ pas: Int) {
        selection = ColonneListe.voisine(de: selection, pas: pas, dans: sections)
    }

    /// La ligne suivante ou précédente, dans l'ordre affiché ; aux bords, on reste.
    static func voisine(de cible: CibleFiche?, pas: Int, dans sections: [SectionListe]) -> CibleFiche? {
        let toutes = sections.flatMap(\.lignes).map(\.cible)
        guard !toutes.isEmpty else { return cible }
        guard let cible, let i = toutes.firstIndex(of: cible) else { return toutes.first }
        return toutes[min(max(i + pas, 0), toutes.count - 1)]
    }

    @ViewBuilder private func menu(_ l: LigneListe) -> some View {
        if l.entrees.count == 1, let e = l.entrees.first {
            MenuEntree(entree: e, gestes: gestes)
        } else {
            Menu("Copier") {
                ForEach(l.entrees.filter(\.hasPassword)) { e in Button(e.nomCourt) { gestes.copier(e) } }
            }
        }
    }
}

/// Les gestes d'une entrée offerts hors de sa fiche. `changer` et `supprimer` passent par la fenêtre : la fiche s'ouvre
/// en édition, la suppression demande confirmation.
struct GestesListe {
    let copier: (EntreeInventaire) -> Void
    let copierIdentifiant: (EntreeInventaire) -> Void
    let changer: (EntreeInventaire) -> Void
    let supprimer: (EntreeInventaire) -> Void
}

/// Le menu du clic droit d'une entrée : le même dans la liste et dans la fiche.
struct MenuEntree: View {
    let entree: EntreeInventaire
    let gestes: GestesListe
    @Environment(\.openURL) private var ouvrir

    var body: some View {
        if !entree.identifiant.isEmpty {
            Button("Copier l'identifiant", systemImage: "person") { gestes.copierIdentifiant(entree) }
        }
        Button(entree.cible == .perso ? "Copier le mot de passe" : "Copier la valeur", systemImage: "doc.on.doc") { gestes.copier(entree) }
            .disabled(!entree.hasPassword)
        if let u = Inventaire.adresseAOuvrir(hote: entree.hote, entrees: [entree]) {
            Button("Ouvrir le site", systemImage: "safari") { ouvrir(u) }
        }
        Divider()
        Button(entree.cible == .perso ? "Changer le mot de passe" : "Changer la valeur", systemImage: "pencil") { gestes.changer(entree) }
        Divider()
        Button("Supprimer…", systemImage: "trash", role: .destructive) { gestes.supprimer(entree) }
    }
}

private struct LigneDeListe: View {
    let ligne: LigneListe
    let choisie: Bool

    @State private var survol = false
    /// « Rangé à l'instant » : la ligne qui vient de changer s'allume puis s'éteint (maquette).
    @State private var eclat = false

    private var agents: Bool { ligne.entrees.contains(where: Inventaire.utilisableParAgents) }
    private var aujourdhui: Bool { ligne.modifie.map(Calendar.current.isDateInToday) ?? false }

    var body: some View {
        HStack(spacing: 9) {
            TuileCompte(nom: ligne.nomTuile)
            VStack(alignment: .leading, spacing: 1) {
                Text(ligne.titre).font(.coffreTexte.weight(.medium)).lineLimit(1).truncationMode(.middle)
                HStack(spacing: 4) {
                    Text(ligne.sousTitre).lineLimit(1).truncationMode(.middle)
                    // Dans un site, la puce distingue la clé des agents du compte de connexion.
                    if agents, case .entree = ligne.cible {
                        Image(systemName: "cpu").font(.system(size: 9.5)).help("Utilisable par les agents")
                            .accessibilityLabel("Utilisable par les agents")
                    }
                }
                .font(.coffrePetit).foregroundStyle(Color.coffreAttenue)
            }
            Spacer(minLength: 6)
            if let d = ligne.modifie {
                HStack(spacing: 5) {
                    if aujourdhui { Circle().fill(Color.coffreAccent).frame(width: 6, height: 6) }
                    Text(Journal.dateCourte(d)).font(.coffrePetit.monospacedDigit()).foregroundStyle(Color.coffreAttenue)
                }
                .fixedSize()
            }
        }
        .padding(.horizontal, 8).padding(.vertical, 5)
        .background(choisie ? Color.coffreAccent.opacity(0.22) : Color.primary.opacity(survol ? 0.05 : 0),
                    in: RoundedRectangle(cornerRadius: 7, style: .continuous))
        .background(Color.coffreAccent.opacity(eclat ? 0.35 : 0), in: RoundedRectangle(cornerRadius: 7, style: .continuous))
        .contentShape(Rectangle())
        .onHover { survol = $0 }
        .onChange(of: ligne.modifie, initial: true) { _, d in
            guard let d, abs(d.timeIntervalSinceNow) < 30 else { return }
            eclat = true
            withAnimation(.easeOut(duration: 1.6)) { eclat = false }
        }
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(choisie ? [.isButton, .isSelected] : .isButton)
    }
}

/// Lignes grises pendant le PREMIER chargement (jamais « 0 entrée » ni une liste vide).
struct SqueletteListe: View {
    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            ForEach(0..<9, id: \.self) { i in
                HStack(spacing: 9) {
                    RoundedRectangle(cornerRadius: 6).frame(width: 26, height: 26)
                    VStack(alignment: .leading, spacing: 5) {
                        RoundedRectangle(cornerRadius: 3).frame(width: i.isMultiple(of: 2) ? 150 : 120, height: 8)
                        RoundedRectangle(cornerRadius: 3).frame(width: 90, height: 6)
                    }
                }
            }
            Spacer()
        }
        .foregroundStyle(Color.primary.opacity(0.09))
        .reflet()
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .accessibilityLabel("Chargement de la liste")
    }
}
