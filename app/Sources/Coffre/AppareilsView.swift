import AppKit
import CoffreNoyau
import SwiftUI
import UniformTypeIdentifiers

/// Page Appareils de la fenêtre du coffre (PLAN P5) : les demandes d'accès à approuver, la commande à coller sur un appareil
/// neuf, les appareils inscrits (révocation), l'autorité de ce Mac. Mince : tout ce qui décide est dans
/// `EcranAppareils` (noyau, éprouvé par les bancs) ; cette vue lit son état, lui dit ce qui est à
/// l'écran, et transmet les clics.
struct AppareilsView: View {
    @Environment(ModeleApp.self) private var modele
    @Environment(\.controlActiveState) private var etatControle
    @State private var nomNeuf = ""
    @State private var copie: String?
    @State private var aRevoquer: String?
    @State private var choixPlan = false

    private var ecran: EcranAppareils { modele.appareils }

    /// Les demandes VALIDES rendues à l'écran, et le plan de fondation s'il est montré : seuls ils comptent pour la
    /// garde des 3 s.
    private var affichees: Set<String> {
        var ids = Set(ecran.demandes.filter(\.valide).map(\.id))
        if ecran.fondationPossible, let p = ecran.planChoisi { ids.insert(p.plan.idAffichage) }
        return ids
    }
    /// La fenêtre RÉELLE : dans les colonnes, `controlActiveState` ne rend jamais `.key` (vu le 15/12, « Fonder » grisé).
    private var premierPlan: Bool { NSApp.isActive && (fenetre?.isKeyWindow ?? false) }
    @State private var fenetre: NSWindow?

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                entete
                if let e = ecran.erreurLecture {
                    Label(e, systemImage: "wifi.exclamationmark")
                        .font(.callout).foregroundStyle(Color.coffreAlerte)
                        .fixedSize(horizontal: false, vertical: true)
                }
                if let b = ecran.bilan { bandeau(b) }
                if ecran.vue?.adopte == false { chaineAbsente }
                demandes
                if ecran.fondationPossible { fondation }
                inscrits
                ajout
                autorite
            }
            .padding(24)
            .frame(maxWidth: 820, alignment: .leading)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .background(LecteurFenetre { fenetre = $0 })
        .task {
            await ecran.rafraichir()
            // Tant que la fenêtre est là, une demande neuve apparaît en quelques secondes (l'appareil neuf
            // attend devant son code). La tâche meurt avec la fenêtre.
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(10))
                await ecran.rafraichirDemandes()
            }
        }
        .task {
            // La garde des 3 s se rapporte à chaque seconde : idempotent, et l'ouverture de la page la fait partir.
            while !Task.isCancelled {
                ecran.observer(affichees: affichees, premierPlan: premierPlan)
                try? await Task.sleep(for: .seconds(1))
            }
        }
        .onAppear { ecran.observer(affichees: affichees, premierPlan: premierPlan) }
        .onChange(of: affichees) { _, a in ecran.observer(affichees: a, premierPlan: premierPlan) }
        .onChange(of: etatControle) { _, _ in ecran.observer(affichees: affichees, premierPlan: premierPlan) }
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didResignActiveNotification)) { _ in
            ecran.observer(affichees: affichees, premierPlan: false)
        }
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
            ecran.observer(affichees: affichees, premierPlan: premierPlan)
        }
        .confirmationDialog("Révoquer « \(aRevoquer ?? "") » ?",
                            isPresented: Binding(get: { aRevoquer != nil }, set: { if !$0 { aRevoquer = nil } }),
                            presenting: aRevoquer) { nom in
            Button("Révoquer", role: .destructive) { Task { await ecran.revoquer(nom) } }
            Button("Annuler", role: .cancel) {}
        } message: { _ in
            Text("L'appareil perd tout accès. Son nom n'est jamais réattribué ; pour le réinscrire, il refait une demande.")
        }
        .fileImporter(isPresented: $choixPlan, allowedContentTypes: [.json]) { resultat in
            guard case .success(let url) = resultat else { return }
            let acces = url.startAccessingSecurityScopedResource()
            defer { if acces { url.stopAccessingSecurityScopedResource() } }
            ecran.choisirPlan(url)
        }
    }

    private var entete: some View {
        HStack(spacing: 8) {
            Text("Appareils").font(.coffreTitre1)
            Spacer()
            if ecran.lectureEnCours { ProgressView().controlSize(.small) } else {
                BoutonIcone(symbole: "arrow.clockwise", aide: "Relire la liste et les demandes") { Task { await ecran.rafraichir() } }
            }
        }
    }

    // MARK: - Vide (maquette « Mise en service », état Vide)

    /// Pas encore de chaîne : l'écran dit pourquoi aucun appareil ne s'ajoute, et mène à l'assistant.
    private var chaineAbsente: some View {
        HStack(spacing: 14) {
            Image(systemName: "laptopcomputer.and.iphone").font(.system(size: 18)).foregroundStyle(Color.coffreAccentTexte)
                .frame(width: 30)
            VStack(alignment: .leading, spacing: 2) {
                Text("Aucune chaîne d'appareils").font(.headline)
                Text("Ce coffre n'est lisible que depuis ce Mac et l'ancien Paperclip.").font(.callout).foregroundStyle(.secondary)
            }
            Spacer(minLength: 0)
            Button { modele.montrerMiseEnService() } label: { Label("Mettre en service", systemImage: "key.horizontal") }
                .buttonStyle(BoutonPleinAccent())
        }
        .padding(14)
        .modifier(SurfaceGroupe())
    }

    // MARK: - Fondation (P7c)

    /// Tant qu'aucune chaîne n'est adoptée : choisir un plan, le lire (ancre, autorités, appareils et capacités), puis le
    /// signer. Le bouton de signature s'ouvre après 3 s à l'écran ; « sans rechiffrer », un autre plan et le retrait sont
    /// des actions secondaires, au clic droit sur la carte.
    @ViewBuilder
    private var fondation: some View {
        VStack(alignment: .leading, spacing: 10) {
            titreSection("Fonder la chaîne")
            if let choisi = ecran.planChoisi {
                CartePlan(choisi: choisi, ecran: ecran) { choixPlan = true }
            } else {
                HStack(spacing: 10) {
                    Text("Aucune chaîne adoptée.").font(.callout).foregroundStyle(.secondary)
                    Spacer(minLength: 0)
                    Button { choixPlan = true } label: { Image(systemName: "doc.badge.plus") }
                        .buttonStyle(.borderless)
                        .disabled(ecran.geste != nil)
                        .help("Choisir le plan de fondation (JSON)")
                }
            }
        }
    }

    // MARK: - Bilan

    private func bandeau(_ b: EcranAppareils.Bilan) -> some View {
        HStack(alignment: .top, spacing: 10) {
            Image(systemName: b.reussi ? "checkmark.circle.fill" : "exclamationmark.triangle.fill")
                .foregroundStyle(b.reussi ? Color.coffreOk : Color.coffreAlerte)
            Text(b.message).font(.callout).fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
            Spacer(minLength: 0)
            Button { ecran.effacerBilan() } label: { Image(systemName: "xmark") }
                .buttonStyle(.borderless).foregroundStyle(.secondary)
        }
        .padding(12)
        .modifier(SurfaceGroupe())
    }

    // MARK: - Demandes

    @ViewBuilder private var demandes: some View {
        // Rien à juger : rien à l'écran (une phrase « Aucune demande » n'apprend rien).
        ForEach(ecran.demandes) { d in CarteDemande(demande: d, ecran: ecran) }
    }

    // MARK: - Ajouter

    @ViewBuilder
    private var ajout: some View {
        if let vue = ecran.vue, let commande = vue.commandeAjout(nom: nomNeuf) {
            GroupeChamps("Ajouter un appareil") {
                LigneChamp(nom: "Son nom") {
                    TextField("macbook, iphone…", text: $nomNeuf).textFieldStyle(.plain)
                }
                LigneChamp(nom: "À lancer dessus") {
                    Text(commande).font(.system(size: 12, design: .monospaced)).textSelection(.enabled).help(commande)
                } actions: {
                    BoutonIcone(symbole: copie == "commande" ? "checkmark" : "doc.on.doc", aide: "Copier la commande") { copier(commande, "commande") }
                }
            }
            Text("L'appareil affiche un code ; sa demande arrive ici, tu compares et tu approuves.")
                .font(.coffrePetit).foregroundStyle(Color.coffreAttenue).padding(.horizontal, 12).padding(.top, -6)
        } else if let m = ecran.vue?.message {
            Text(m).font(.coffreTexte).foregroundStyle(Color.coffreAttenue)
        }
    }

    // MARK: - Inscrits

    @ViewBuilder private var inscrits: some View {
        if let vue = ecran.vue, !vue.appareils.isEmpty {
            GroupeChamps("Inscrits") {
                ForEach(vue.appareils) { a in inscrit(a) }
            }
            .help(compteurs(vue))
        } else if ecran.vue == nil, ecran.erreurLecture == nil {
            ProgressView().controlSize(.small).padding(12)
        }
    }

    private func inscrit(_ a: VueAppareils.Appareil) -> some View {
        HStack(spacing: 10) {
            Image(systemName: symbole(a.nom)).font(.system(size: 15)).foregroundStyle(Color.coffreAttenue).frame(width: 22)
            Text(a.nom).font(.coffreTexte.weight(.medium))
            Spacer(minLength: 8)
            if ecran.geste == .revocation(nom: a.nom) {
                SuiviGeste(suivi: ecran.suivi, debut: ecran.debutGeste, attente: "En attente de ton mot de passe…")
            } else if !a.actif {
                Pastille(texte: "Révoqué")
            } else {
                ForEach(AppareilsView.acces(a.capacites), id: \.texte) { p in
                    Pastille(texte: p.texte, symbole: p.symbole, couleur: p.complet ? .coffreOk : .coffreAttenue)
                }
                Menu { gestesInscrit(a) } label: {
                    Image(systemName: "ellipsis").frame(width: 26, height: 26).contentShape(Rectangle())
                }
                .menuStyle(.button).buttonStyle(.plain).menuIndicator(.hidden).fixedSize()
                .foregroundStyle(Color.coffreAttenue).help("Plus d'actions")
            }
        }
        .padding(.leading, 12).padding(.trailing, 8).frame(minHeight: 44)
        .opacity(a.actif ? 1 : 0.55)
        .contentShape(Rectangle())
        .contextMenu { if a.actif { gestesInscrit(a) } }
        .help(Capacites.ordonner(a.capacites).map(Capacites.libelle).joined(separator: "\n"))
    }

    @ViewBuilder private func gestesInscrit(_ a: VueAppareils.Appareil) -> some View {
        Button("Révoquer…", systemImage: "xmark.circle", role: .destructive) { aRevoquer = a.nom }.disabled(ecran.geste != nil)
    }

    /// Ce qu'un appareil peut faire, en pastilles ; le détail reste en infobulle.
    static func acces(_ c: [String]) -> [(texte: String, symbole: String, complet: Bool)] {
        if Set(Capacites.accordees).isSubset(of: c) { return [("Accès complet", "checkmark", true)] }
        let noms = [("perso", "Privé"), ("infra", "Services"), ("serveur", "Serveur")]
        return noms.compactMap { m, nom in
            c.contains("ecrire:\(m)") ? (nom, "pencil", false) : c.contains("lire:\(m)") ? (nom, "eye", false) : nil
        }
    }

    private func symbole(_ nom: String) -> String {
        let n = nom.lowercased()
        if n.contains("iphone") { return "iphone" }
        if n.contains("ipad") { return "ipad" }
        if n.contains("book") { return "laptopcomputer" }
        return n.contains("mac") ? "macmini" : "shippingbox"
    }

    private func compteurs(_ vue: VueAppareils) -> String {
        vue.rechiffrement.sorted { $0.key < $1.key }.compactMap { m, c in c.map { "\(m) : \($0.faits) / \($0.total) à jour" } }
            .joined(separator: "\n")
    }

    // MARK: - Autorité

    private var autorite: some View {
        GroupeChamps("Ce Mac signe les approbations") {
            switch ecran.autorite {
            case .inconnue:
                LigneChamp(nom: "Clé") { Text("…") }
            case .absente:
                LigneChamp(nom: "Clé") { Text("Aucune") } actions: {
                    Button("Créer…") { ecran.creerAutorite() }
                        .help("Clé du Secure Enclave, liée à ce Mac. Elle ne signera qu'une fois inscrite parmi les autorités.")
                }
            case .prete(let nom, let pub):
                LigneChamp(nom: "Clé", actionsFixes: true) { Text(nom).help(pub) } actions: {
                    switch ecran.autoriteInscrite {
                    case true?: Pastille(texte: "Inscrite", symbole: "checkmark", couleur: .coffreOk)
                    case false?: Pastille(texte: "Pas inscrite", couleur: .coffreAttention)
                    case nil: EmptyView()
                    }
                    BoutonIcone(symbole: copie == "cle" ? "checkmark" : "doc.on.doc", aide: "Copier la clé publique") { copier(pub, "cle") }
                }
            case .illisible(let m):
                Label(m, systemImage: "exclamationmark.triangle.fill").font(.coffreTexte).foregroundStyle(Color.coffreAlerte).padding(12)
            }
        }
        .help((ecran.vue?.autorites ?? []).map { "\($0.nom) : \($0.portee == "*" ? "tout" : $0.portee)" }.joined(separator: "\n"))
    }

    // MARK: - Outils

    private func titreSection(_ t: String) -> some View {
        Text(t).font(.coffreMini).foregroundStyle(Color.coffreAttenue)
    }

    private func copier(_ texte: String, _ quoi: String) {
        // Rien de secret ici (commande, clé publique) : le presse-papiers ordinaire, sans effacement.
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(texte, forType: .string)
        copie = quoi
        Task {
            try? await Task.sleep(for: .seconds(2))
            if copie == quoi { copie = nil }
        }
    }
}

/// Une demande : le code à comparer avec celui de l'appareil neuf, d'où elle vient, « Accès complet » (rien à
/// cocher), et « Approuver », ouvert après 3 s à l'écran (revue M6).
private struct CarteDemande: View {
    let demande: DemandeAcces
    let ecran: EcranAppareils

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(alignment: .firstTextBaseline, spacing: 12) {
                Text(demande.nom ?? "—").font(.headline)
                Text("\(demande.origine) · il y a \(duree(demande.depuisS))")
                    .font(.caption).foregroundStyle(.secondary)
                Spacer(minLength: 0)
                if let code = demande.codeAffiche {
                    Text(code)
                        .font(.system(.title3, design: .monospaced).weight(.semibold))
                        .textSelection(.enabled)
                        .help("Le même code doit s'afficher sur l'appareil neuf")
                }
            }
            if demande.valide {
                // Plus de cases : une approbation accorde l'accès complet. Le détail reste
                // à portée, en infobulle.
                Text("Accès complet")
                    .font(.callout)
                    .help(Capacites.ordonner(Capacites.accordees).map(Capacites.libelle).joined(separator: " · "))
                HStack {
                    Spacer()
                    if ecran.geste == .approbation(id: demande.id) {
                        SuiviGeste(suivi: ecran.suivi, debut: ecran.debutGeste, attente: "En attente de ton mot de passe…")
                    } else {
                        TimelineView(.periodic(from: .now, by: 0.25)) { _ in
                            // nil : la fenêtre n'est pas au premier plan, le compte n'a pas commencé.
                            let reste = ecran.reste(demande.id)
                            HStack(spacing: 10) {
                                if reste == nil {
                                    Text("Fenêtre au premier plan pour approuver")
                                        .font(.caption).foregroundStyle(.secondary)
                                }
                                Button(reste.map { $0 > 0 ? "Approuver (\(Int($0.rounded(.up))))" : "Approuver" } ?? "Approuver") {
                                    Task { await ecran.approuver(demande.id) }
                                }
                                .buttonStyle(BoutonPleinAccent())
                                .disabled((reste ?? 1) > 0 || ecran.geste != nil)
                            }
                        }
                    }
                }
            } else if let motif = demande.motif {
                Text(motif).font(.callout).foregroundStyle(.secondary)
            }
        }
        .padding(14)
        .modifier(SurfaceGroupe())
        .opacity(demande.valide ? 1 : 0.7)
    }

    private func duree(_ s: Int) -> String {
        s < 60 ? "\(s) s" : "\(s / 60) min"
    }
}

/// Le plan de fondation tel qu'il sera signé : l'ancre (la confiance de toute la flotte), les autorités, les appareils
/// et leurs capacités. Les magasins rechiffrés ne se savent qu'une fois la CLI prête : l'invite les nomme, depuis la
/// transition signée (`DemandeSignature.jugerFondation`).
private struct CartePlan: View {
    let choisi: EcranAppareils.PlanChoisi
    let ecran: EcranAppareils
    let autrePlan: () -> Void

    private var plan: PlanFondation { choisi.plan }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(alignment: .firstTextBaseline, spacing: 12) {
                Image(systemName: "anchor").foregroundStyle(.secondary)
                Text(plan.ancreGroupee)
                    .font(.system(.title3, design: .monospaced).weight(.semibold))
                    .textSelection(.enabled)
                    .help("L'ancre de toute la flotte : chaque appareil la compare à la sienne")
                Spacer(minLength: 0)
                Text(choisi.chemin.lastPathComponent).font(.caption).foregroundStyle(.tertiary).lineLimit(1)
            }
            Text(plan.autorites.map { a -> String in
                switch a.portee {
                case .tout: "\(a.nom) (tout)"
                case .types(let t): "\(a.nom) (\(t.joined(separator: ", ")))"
                }
            }.joined(separator: " · "))
                .font(.caption).foregroundStyle(.secondary)
                .help("Autorités et ce qu'elles peuvent signer")
            ForEach(plan.appareils) { a in
                VStack(alignment: .leading, spacing: 3) {
                    HStack(spacing: 8) {
                        Text(a.nom).font(.headline)
                        if !a.actif { Image(systemName: "pause.circle").foregroundStyle(.secondary).help("inactif") }
                        if a.capacites.contains("autoriser") {
                            Image(systemName: "key.horizontal").foregroundStyle(Color.coffreAttention)
                                .help(Capacites.libelle("autoriser"))
                        }
                    }
                    Text(Capacites.ordonner(a.capacites).filter { $0 != "autoriser" }.map(Capacites.libelle)
                        .joined(separator: " · "))
                        .font(.caption).foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
                .opacity(a.actif ? 1 : 0.55)
            }
            HStack {
                Spacer()
                if ecran.geste == .fondation {
                    SuiviGeste(suivi: ecran.suivi, debut: ecran.debutGeste, attente: "En attente de ton mot de passe…")
                } else {
                    TimelineView(.periodic(from: .now, by: 0.25)) { _ in
                        let reste = ecran.reste(plan.idAffichage)
                        Button { Task { await ecran.fonder() } } label: {
                            HStack(spacing: 6) {
                                Image(systemName: "signature")
                                if let r = reste, r > 0 { Text("\(Int(r.rounded(.up)))").monospacedDigit() }
                            }
                        }
                        .buttonStyle(BoutonPleinAccent())
                        .disabled((reste ?? 1) > 0 || ecran.geste != nil)
                        .help(reste == nil ? "Fenêtre au premier plan pour fonder" : "Fonder la chaîne (puis rechiffrer)")
                    }
                }
            }
        }
        .padding(14)
        .modifier(SurfaceGroupe())
        .contextMenu {
            Button("Fonder sans rechiffrer", systemImage: "clock.arrow.circlepath") { Task { await ecran.fonder(rechiffrer: false) } }
                .disabled((ecran.reste(plan.idAffichage) ?? 1) > 0 || ecran.geste != nil)
            Button("Choisir un autre plan…", systemImage: "doc.badge.plus") { autrePlan() }
                .disabled(ecran.geste != nil)
            Divider()
            Button("Retirer le plan", systemImage: "xmark", role: .destructive) { ecran.retirerPlan() }
                .disabled(ecran.geste != nil)
        }
    }
}
