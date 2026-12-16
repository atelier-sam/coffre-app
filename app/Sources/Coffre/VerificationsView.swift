import CoffreNoyau
import SwiftUI

/// La page VÉRIFICATIONS : le dernier résultat de chaque contrôle, toujours là, et le geste qui répare à côté de chaque compte.
struct VerificationsView: View {
    /// Ouvre la fiche d'un compte fuité.
    let voirFiche: (String) -> Void

    @Environment(ModeleApp.self) private var modele

    private var v: Verifications { modele.verifications }
    private var ouverte: Bool { modele.session.estOuverte }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                Text("Vérifications").font(.coffreTitre1).padding(.bottom, 2)
                if !ouverte {
                    Bandeau(icone: "lock", couleur: .coffreAttenue) {
                        HStack {
                            Text("Les résultats reviennent dès que le coffre est ouvert.")
                            Spacer()
                            Button("Déverrouiller") { Task { await modele.session.ouvrir() } }
                                .buttonStyle(BoutonPleinAccent()).disabled(modele.session.etat == .ouverture)
                        }
                    }
                }
                fuites
                chrome
            }
            .padding(24)
            .frame(maxWidth: 820, alignment: .leading)
            .frame(maxWidth: .infinity, alignment: .leading)
            .animation(Mouvement.remplacement, value: v.fuitesEnCours)
            .animation(Mouvement.remplacement, value: v.ecartsEnCours)
            .animation(Mouvement.remplacement, value: v.manquants.count + v.differents.count + v.fuites.count)
        }
        .task(id: ouverte) {
            await v.lireProfils()
            if ouverte { v.rafraichir() }
        }
    }

    // MARK: - Fuites

    private var fuites: some View {
        GroupeChamps {
            Entete(symbole: "shield.lefthalf.filled", titre: "Mots de passe fuités", etat: etatFuites, occupe: v.fuitesEnCours) {
                Button("Contrôler") { v.controler() }.disabled(!ouverte || v.fuitesEnCours)
                    .contextMenu { Button("Tout recontrôler") { v.controler(tout: true) } }
                    .help("Compare aux fuites connues. Cinq caractères d'une empreinte partent, jamais un mot de passe.")
            }
            if v.fuitesEnCours { ProgressView(value: v.avancement).progressViewStyle(.linear).padding(.horizontal, 12).padding(.vertical, 8) }
            if let d = v.defautFuites { Defaut(texte: d) }
            LignesRepliables(lignes: v.fuites) { e in
                LigneCompte(nom: e.name, identifiant: e.username, detail: "vu \((e.fuites ?? 0).formatted()) fois", alerte: true) {
                    Button("Changer") { changer(e) }.help("Ouvre la page de changement du site et la fiche du compte")
                } action: { voirFiche(e.id) }
            }
        }
    }

    private var etatFuites: String {
        guard let r = v.rapport, let d = v.fuitesLe else { return v.fuitesEnCours ? "Contrôle en cours" : "Compare aux fuites connues, sans envoyer un mot de passe" }
        let surs = r.total - r.fuites - r.erreurs
        return [r.fuites == 0 ? "Aucune fuite" : "\(r.fuites) à changer", "\(surs.formatted()) sûrs",
                r.erreurs > 0 ? "\(r.erreurs) non vérifiés" : nil, Activite.ilYA(d)].compactMap { $0 }.joined(separator: ", ")
    }

    private func changer(_ e: RapportFuites.Entree) {
        voirFiche(e.id)
        guard e.name.contains(".") else { return }
        Task { if let u = await PageDeChangement.trouver(e.name) { NSWorkspace.shared.open(u) } }
    }

    // MARK: - Chrome

    @ViewBuilder private var chrome: some View {
        if !v.profils.isEmpty {
            GroupeChamps {
                Entete(symbole: "arrow.left.arrow.right", titre: "Mots de passe de Chrome", etat: etatChrome, occupe: v.ecartsEnCours) {
                    if v.profils.count > 1 {
                        Picker("Profil", selection: Bindable(v).profil) { ForEach(v.profils) { Text($0.name).tag($0.dir) } }
                            .labelsHidden().fixedSize().disabled(v.ecartsEnCours)
                    }
                    Button("Comparer") { v.comparer() }.disabled(!ouverte || v.ecartsEnCours)
                        .contextMenu { if v.nombreIgnores > 0 { Button("Revoir les \(v.nombreIgnores) ignorés") { v.reprendreLesIgnores() } } }
                }
                if let d = v.defautChrome { Defaut(texte: d) }
                if !v.manquants.isEmpty {
                    SousTitre(texte: v.manquants.count > 1 ? "\(v.manquants.count.formatted()) comptes manquent dans Coffre" : "Un compte manque dans Coffre") {
                        BoutonImport(comptes: v.manquants)
                    }
                    LignesRepliables(lignes: v.manquants) { c in ligne(c, "Importer") }
                }
                if !v.differents.isEmpty {
                    SousTitre(texte: v.differents.count > 1 ? "\(v.differents.count.formatted()) mots de passe ne sont pas les mêmes" : "Un mot de passe n'est pas le même") { EmptyView() }
                    LignesRepliables(lignes: v.differents) { c in ligne(c, "Prendre celui de Chrome") }
                }
            }
        }
    }

    private func ligne(_ c: CoffreRef, _ geste: String) -> some View {
        LigneCompte(nom: URL(string: c.url)?.host() ?? c.name, identifiant: c.username, detail: nil, alerte: false) {
            Button(geste) { v.importer([c]) }.disabled(v.import_.occupe)
        } action: {}
        .contextMenu { Button("Ignorer ce compte", systemImage: "eye.slash") { v.ignorer([c]) } }
    }

    private var etatChrome: String {
        if case .enCours(let n) = v.import_ { return n > 1 ? "Import de \(n.formatted()) comptes" : "Import en cours" }
        guard let c = v.ecarts?.counts, let d = v.ecartsLe else { return v.ecartsEnCours ? "Comparaison en cours" : "Ce que Chrome a enregistré et que Coffre n'a pas" }
        if v.manquants.isEmpty, v.differents.isEmpty { return "Tout est dans Coffre, \(Activite.ilYA(d))" }
        return "\(c.identical.formatted()) identiques, \(Activite.ilYA(d))"
    }
}

extension Verifications.Import {
    var occupe: Bool { if case .enCours = self { true } else { false } }
}

/// « Importer », le même geste ici et sur l'Accueil.
struct BoutonImport: View {
    let comptes: [CoffreRef]
    @Environment(ModeleApp.self) private var modele

    var body: some View {
        let v = modele.verifications
        Button { v.importer(comptes) } label: {
            if v.import_.occupe { ProgressView().controlSize(.mini) } else { Text(comptes.count > 1 ? "Tout importer" : "Importer") }
        }
        .buttonStyle(BoutonPleinAccent()).disabled(v.import_.occupe)
        .help("Range ces comptes dans Coffre. Rien n'est retiré de Chrome.")
        .contextMenu { Button("Tout ignorer", systemImage: "eye.slash") { v.ignorer(comptes) } }
    }
}

// MARK: - Les lignes

private struct Entete<Gestes: View>: View {
    let symbole: String, titre: String, etat: String, occupe: Bool
    @ViewBuilder let gestes: () -> Gestes

    var body: some View {
        HStack(spacing: 12) {
            Image(systemName: symbole).font(.system(size: 15)).foregroundStyle(Color.coffreAccentTexte).frame(width: 22)
                .symbolEffect(.pulse, isActive: occupe)
            VStack(alignment: .leading, spacing: 1) {
                Text(titre).font(.coffreTexte.weight(.medium))
                Text(etat).font(.coffrePetit.monospacedDigit()).foregroundStyle(Color.coffreAttenue).contentTransition(.opacity)
            }
            Spacer(minLength: 8)
            gestes()
        }
        .padding(.horizontal, 12).padding(.vertical, 10)
    }
}

private struct SousTitre<Geste: View>: View {
    let texte: String
    @ViewBuilder let geste: () -> Geste

    var body: some View {
        HStack {
            Text(texte).font(.coffrePetit.weight(.medium)).foregroundStyle(Color.coffreAttenue)
            Spacer(minLength: 8)
            geste().controlSize(.small)
        }
        .padding(.horizontal, 12).padding(.top, 10).padding(.bottom, 6)
    }
}

private struct Defaut: View {
    let texte: String
    var body: some View {
        Label(texte, systemImage: "exclamationmark.triangle.fill").font(.coffrePetit).foregroundStyle(Color.coffreAttention)
            .fixedSize(horizontal: false, vertical: true).padding(.horizontal, 12).padding(.vertical, 8)
    }
}

private struct LigneCompte<Geste: View>: View {
    let nom: String, identifiant: String, detail: String?, alerte: Bool
    @ViewBuilder let geste: () -> Geste
    let action: () -> Void

    @State private var survol = false

    var body: some View {
        HStack(spacing: 10) {
            TuileCompte(nom: nom, taille: 24)
            VStack(alignment: .leading, spacing: 0) {
                Text(nom).font(.coffreTexte).lineLimit(1).truncationMode(.middle)
                if !identifiant.isEmpty { Text(identifiant).font(.coffrePetit).foregroundStyle(Color.coffreAttenue).lineLimit(1).truncationMode(.middle) }
            }
            Spacer(minLength: 8)
            if let detail { Text(detail).font(.coffrePetit.monospacedDigit()).foregroundStyle(alerte ? Color.coffreAlerte : .coffreAttenue).fixedSize() }
            geste().controlSize(.small)
        }
        .padding(.horizontal, 12).padding(.vertical, 6)
        .background(Color.coffreAccent.opacity(survol ? 0.07 : 0))
        .contentShape(.rect).onHover { survol = $0 }.onTapGesture(perform: action)
    }
}

/// Six lignes, puis le reste sur demande : une première comparaison peut en rendre des centaines.
private struct LignesRepliables<Element: Identifiable, Ligne: View>: View {
    let lignes: [Element]
    @ViewBuilder let ligne: (Element) -> Ligne

    @State private var montrees = 6

    var body: some View {
        ForEach(lignes.prefix(montrees)) { ligne($0) }
        if lignes.count > montrees {
            Button("Voir \(min(50, lignes.count - montrees)) de plus") { withAnimation(Mouvement.remplacement) { montrees += 50 } }
                .buttonStyle(.plain).font(.coffrePetit).foregroundStyle(Color.coffreAccentTexte)
                .padding(.horizontal, 12).padding(.vertical, 8)
        }
    }
}
