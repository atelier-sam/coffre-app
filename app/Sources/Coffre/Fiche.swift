import CoffreNoyau
import SwiftUI

/// La fiche de droite : un compte (identifiant, mot de passe, site) ou un service et ses clés, puis son activité.
/// Un seul gabarit pour les deux : l'en-tête, des groupes de champs, et les actions rares derrière « ⋯ ».
struct Fiche: View {
    let cible: CibleFiche
    /// Les entrées montrées : une seule pour un compte, toutes les clés pour un service.
    let entrees: [EntreeInventaire]
    /// L'entrée à ouvrir directement en édition (« Changer… » au clic droit de la liste), consommée à l'ouverture.
    @Binding var editionDemandee: String?
    /// La clé que l'on vient voir (une ligne de l'Accueil ou du Journal), choisie d'office parmi celles du service.
    var cleVisee: String?
    let gestes: GestesListe
    let surEcriture: () -> Void

    @Environment(ModeleApp.self) private var modele
    @Environment(\.openURL) private var ouvrir
    @State private var controles: [String: ControleSecret] = [:]
    /// Dans un service à plusieurs clés : celle dont l'activité est montrée.
    @State private var cleChoisie: String?

    private var nomService: String? { if case .service(let s) = cible { s } else { nil } }
    private var principale: EntreeInventaire? { entrees.first { $0.id == cleChoisie } ?? entrees.first }
    private var plusieurs: Bool { entrees.count > 1 }
    private var graines: [EntreeInventaire] { entrees.filter(\.estGraine2FA) }
    private var site: URL? {
        guard let e = principale else { return nil }
        return Inventaire.adresseAOuvrir(hote: e.hote, entrees: [e])
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                entete.padding(.bottom, 2)
                ForEach(graines) { e in
                    CarteCode2FA(entree: e, nom: graines.count > 1 ? e.nomCourt : nil)
                        .contextMenu { MenuEntree(entree: e, gestes: gestes) }
                }
                if plusieurs { cles } else if let e = principale { champs(e) }
                if let e = principale, e.estInfra { lecteurs(e) }
                if let e = principale, let c = controles[e.id] {
                    GroupeActivite(titre: plusieurs ? "Activité · \(e.nomCourt)" : "Activité", controle: c).id(e.id)
                }
            }
            .padding(24)
            .frame(maxWidth: 820, alignment: .leading)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .onAppear { cleChoisie = cleVisee; preparer() }
        .onChange(of: cleVisee) { _, c in if let c { cleChoisie = c } }
        .onChange(of: entrees) { _, _ in preparer() }
        .onChange(of: editionDemandee) { _, _ in ouvrirEdition() }
        .onChange(of: modele.session.estOuverte) { _, o in if !o { controles.values.forEach { $0.oublier() } } }
        .task(id: graines.isEmpty) { if !graines.isEmpty { await modele.codes.suivre() } }
        .onDisappear { controles.values.forEach { $0.oublier() } }
        .focusedSceneValue(\.actionsFiche, actions)
    }

    /// Un contrôle par entrée, gardé tant que la fiche est là : relire la liste ne referme pas une édition en cours.
    private func preparer() {
        for e in entrees where controles[e.id]?.entree != e { controles[e.id] = ControleSecret(e, modele: modele) }
        ouvrirEdition()
    }

    private func ouvrirEdition() {
        guard let id = editionDemandee, let c = controles[id] else { return }
        editionDemandee = nil
        cleChoisie = id
        Task { await c.commencerEdition() }
    }

    // MARK: - En-tête

    @ViewBuilder private var entete: some View {
        if let e = principale {
            let nom = nomService ?? (e.hote.isEmpty ? e.libelle : e.hote)
            EnTeteFiche(image: .compte(nomService ?? e.hote), titre: nom.isEmpty ? "Sans nom" : nom, sousTitre: sousTitre(e)) {
                if !plusieurs {
                    BoutonIcone(symbole: "pencil", aide: controles[e.id]?.nomValeur == "Valeur" ? "Changer la valeur" : "Changer le mot de passe",
                                taille: 15, accent: true) { gestes.changer(e) }
                }
                Menu { MenuEntree(entree: e, gestes: gestes) } label: {
                    Image(systemName: "ellipsis").font(.system(size: 14)).frame(width: 26, height: 26).contentShape(Rectangle())
                }
                .menuStyle(.button).buttonStyle(.plain).menuIndicator(.hidden).fixedSize()
                .foregroundStyle(Color.coffreAttenue)
                .help("Plus d'actions").accessibilityLabel("Plus d'actions")
            }
        }
    }

    private func sousTitre(_ e: EntreeInventaire) -> String {
        if nomService != nil {
            let hote = entrees.first { !$0.hote.isEmpty }?.hote
            return ["Service", plusieurs ? "\(entrees.count) clés" : nil, hote].compactMap { $0 }.joined(separator: " · ")
        }
        return e.hote.isEmpty ? "À ranger · sans adresse" : "Compte de connexion"
    }

    // MARK: - Champs

    private func champs(_ e: EntreeInventaire) -> some View {
        GroupeChamps {
            if !e.service.isEmpty, nomService == nil { LigneChamp(nom: "Service") { Text(e.service) } }
            if !e.champ.isEmpty { LigneChamp(nom: "Champ") { Text(e.champ).textSelection(.enabled) } }
            if !e.identifiant.isEmpty {
                LigneChamp(nom: "Identifiant") {
                    Text(e.identifiant).textSelection(.enabled)
                } actions: {
                    BoutonIcone(symbole: "doc.on.doc", aide: "Copier l'identifiant") { gestes.copierIdentifiant(e) }
                }
            }
            if let c = controles[e.id] {
                LigneSecret(controle: c, surEcriture: surEcriture).contextMenu { MenuEntree(entree: e, gestes: gestes) }
            }
            if let site {
                LigneChamp(nom: e.estInfra ? "Page" : "Site") {
                    Button { ouvrir(site) } label: { Text(adresse(site)).foregroundStyle(Color.coffreAccentTexte) }
                        .buttonStyle(.plain).help("Ouvrir \(site.absoluteString)").pointerStyle(.link)
                }
            }
        }
    }

    /// L'adresse réelle sans son schéma : « my.nordaccount.com/jetons ».
    private func adresse(_ u: URL) -> String {
        var s = u.absoluteString
        if let schema = s.range(of: "://") { s = String(s[schema.upperBound...]) }
        if s.hasSuffix("/") { s.removeLast() }
        return s
    }

    /// Un service à plusieurs clés : une ligne par clé ; un clic montre l'activité de celle-là, dessous.
    private var cles: some View {
        GroupeChamps("Clés") {
            ForEach(entrees) { e in
                if let c = controles[e.id], !e.estGraine2FA || c.edition || c.erreur != nil {
                    LigneSecret(controle: c, nom: e.nomCourt, largeurNom: 200, choisie: principale?.id == e.id, crayon: true,
                                surEcriture: surEcriture)
                        .onTapGesture { cleChoisie = e.id }
                        .accessibilityAction(named: "Voir l'activité") { cleChoisie = e.id }
                        .contextMenu { MenuEntree(entree: e, gestes: gestes) }
                }
            }
        }
    }

    /// Les projets qui ont demandé cette clé sur ce Mac : ce qui cassera si on la change.
    @ViewBuilder private func lecteurs(_ e: EntreeInventaire) -> some View {
        let l = Activite.lecteurs(de: [e.id], modele.journal.lectures)
        if !l.isEmpty {
            GroupeChamps(plusieurs ? "Utilisé par · \(e.nomCourt)" : "Utilisé par") {
                ForEach(l.prefix(8)) { p in
                    HStack(spacing: 8) {
                        TuileCompte(nom: p.nom, taille: 20, estAgent: true)
                        Text(p.nom).lineLimit(1).truncationMode(.middle)
                        Spacer(minLength: 8)
                        Text("\(p.lectures) lecture\(p.lectures > 1 ? "s" : "") · \(Activite.ilYA(p.dernier))")
                            .font(.coffrePetit.monospacedDigit()).foregroundStyle(Color.coffreAttenue)
                    }
                    .font(.coffreTexte).padding(.horizontal, 12).frame(minHeight: 34)
                }
            }
        }
    }

    // MARK: - Menu « Compte » de la barre des menus

    private var actions: ActionsFiche? {
        guard let e = principale else { return nil }
        return ActionsFiche(perso: e.cible == .perso, copier: { gestes.copier(e) },
                            copierIdentifiant: e.identifiant.isEmpty ? nil : { gestes.copierIdentifiant(e) },
                            ouvrir: site.map { u in { ouvrir(u) } },
                            changer: { gestes.changer(e) }, supprimer: { gestes.supprimer(e) })
    }
}

/// Ce que la fiche affichée offre au menu « Compte » et à ses raccourcis.
struct ActionsFiche {
    let perso: Bool
    let copier: () -> Void
    let copierIdentifiant: (() -> Void)?
    let ouvrir: (() -> Void)?
    let changer: () -> Void
    let supprimer: () -> Void
}

extension FocusedValues {
    @Entry var actionsFiche: ActionsFiche?
}

struct MenuCompte: Commands {
    @FocusedValue(\.actionsFiche) private var actions

    var body: some Commands {
        CommandMenu("Compte") {
            Button(actions?.perso == false ? "Copier la valeur" : "Copier le mot de passe") { actions?.copier() }
                .keyboardShortcut("c", modifiers: [.command, .shift]).disabled(actions == nil)
            Button("Copier l'identifiant") { actions?.copierIdentifiant?() }
                .keyboardShortcut("b", modifiers: [.command, .shift]).disabled(actions?.copierIdentifiant == nil)
            Button("Ouvrir le site") { actions?.ouvrir?() }
                .keyboardShortcut("o").disabled(actions?.ouvrir == nil)
            Divider()
            Button(actions?.perso == false ? "Changer la valeur" : "Changer le mot de passe") { actions?.changer() }
                .keyboardShortcut("e").disabled(actions == nil)
            Divider()
            Button("Supprimer…", role: .destructive) { actions?.supprimer() }
                .keyboardShortcut(.delete).disabled(actions == nil)
        }
    }
}
