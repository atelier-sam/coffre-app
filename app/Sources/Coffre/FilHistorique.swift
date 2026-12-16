import CoffreNoyau
import SwiftUI

/// L'ACTIVITÉ d'une entrée : ce qui a changé, par qui, pourquoi, quand ; la plus récente en tête, en indigo.
///
/// Ce que l'écran doit tenir : un fil chronologique, l'auteur et son motif, et chaque ancienne valeur
/// lisible (l'œil de la ligne). Au-delà de `bornes` lignes, le reste se déplie : un compte très modifié n'allonge pas la page.
struct GroupeActivite: View {
    let titre: String
    let controle: ControleSecret

    @State private var toutMontrer = false
    private static let bornes = 6

    #if DEBUG
    @Environment(\.scenarioBanc) private var scenario
    #endif

    var body: some View {
        GroupeChamps(titre) {
            if let e = controle.erreurHistorique {
                Label("Historique illisible : \(e)", systemImage: "exclamationmark.triangle.fill")
                    .font(.coffrePetit).foregroundStyle(Color.coffreAlerte)
                    .padding(.horizontal, 12).padding(.vertical, 9)
            } else if let h = controle.historique {
                if h.isEmpty {
                    Text("Aucun changement enregistré").font(.coffreTexte).foregroundStyle(Color.coffreAttenue)
                        .padding(.horizontal, 12).padding(.vertical, 9)
                } else {
                    VStack(alignment: .leading, spacing: 0) {
                        let montres = toutMontrer ? h : Array(h.prefix(Self.bornes))
                        ForEach(Array(montres.enumerated()), id: \.element.id) { i, e in
                            LigneActivite(item: e, cible: controle.entree.cible, idEntree: controle.entree.id,
                                          recent: i == 0, revelerAuDepart: rangRevele == i)
                        }
                        if h.count > Self.bornes {
                            Button(toutMontrer ? "Réduire" : "\(h.count - Self.bornes) de plus") {
                                withAnimation(.smooth(duration: 0.2)) { toutMontrer.toggle() }
                            }
                            .buttonStyle(.plain).font(.coffrePetit).foregroundStyle(Color.coffreAccentTexte)
                            .padding(.leading, 34).padding(.vertical, 5)
                        }
                    }
                    .padding(.vertical, 4)
                }
            } else {
                ProgressView().controlSize(.small).padding(.horizontal, 12).padding(.vertical, 10)
            }
        }
        .task(id: controle.id) { if controle.historique == nil { await controle.relireHistorique() } }
    }

    private var rangRevele: Int? {
        #if DEBUG
        return scenario?.revelerFil
        #else
        return nil
        #endif
    }
}

private struct LigneActivite: View {
    let item: HistoryItem
    let cible: Cible
    let idEntree: String
    let recent: Bool
    let revelerAuDepart: Bool

    @State private var survol = false
    @State private var valeurMontree = false

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                PointDuFil(item: item, recent: recent).frame(width: 14)
                Text("\(Text(item.phrase).fontWeight(.semibold))\(Text(qui).foregroundStyle(Color.coffreAttenue))").lineLimit(1)
                Spacer(minLength: 8)
                if item.poseUneValeur, survol || valeurMontree {
                    Button { withAnimation(.smooth(duration: 0.2)) { valeurMontree.toggle() } } label: {
                        Image(systemName: valeurMontree ? "eye.slash" : "eye").font(.system(size: 12))
                            .foregroundStyle(Color.coffreAttenue)
                    }
                    .buttonStyle(.plain).help(valeurMontree ? "Masquer cette valeur" : "Voir la valeur posée ce jour-là")
                }
                Text(Journal.dateCourte(iso: item.ts)).font(.coffrePetit.monospacedDigit()).foregroundStyle(Color.coffreAttenue)
            }
            if let m = item.motif, !m.isEmpty {
                Text(m).font(.coffrePetit).foregroundStyle(Color.coffreAttenue).lineLimit(3)
                    .fixedSize(horizontal: false, vertical: true).padding(.leading, 22)
            }
            if valeurMontree, let v = item.version {
                PastilleValeur(cible: cible, idEntree: idEntree, version: v, revelerAuDepart: true).padding(.leading, 22)
            }
        }
        .font(.coffreTexte)
        .padding(.horizontal, 12).padding(.vertical, 5)
        .contentShape(Rectangle())
        .onHover { survol = $0 }
        .onAppear { if revelerAuDepart { valeurMontree = true } }
    }

    /// « par claude/halo, via chrome » ; « via saisie » dirait seulement « tapé à la main ».
    private var qui: String {
        var s = item.provenance.map { " " + $0 } ?? ""
        if let src = item.src, !["coffre", "saisie"].contains(src) { s += ", via \(src)" }
        return s
    }
}

/// Le point d'un événement : indigo pour le plus récent, gris ensuite ; un anneau pour la création, une croix rouge pour
/// une suppression. L'auteur est écrit en toutes lettres : la couleur ne le code plus.
struct PointDuFil: View {
    let item: HistoryItem
    var recent = false

    var body: some View {
        let teinte = recent ? Color.coffreAccent : Color.coffreAttenue
        Group {
            switch item.field {
            case "creation": Circle().strokeBorder(teinte, lineWidth: 1.5)
            case "suppression": Image(systemName: "xmark").font(.system(size: 8, weight: .bold)).foregroundStyle(Color.coffreAlerte)
            default: Circle().fill(teinte)
            }
        }
        .frame(width: 7, height: 7)
    }
}
