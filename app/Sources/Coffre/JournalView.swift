import AppKit
import CoffreNoyau
import SwiftUI

/// LE JOURNAL DU COFFRE : toutes les modifications, tous comptes confondus, en direct (relu toutes les 20 s).
///
/// Un groupe par jour ; une ligne dit ce qui a changé, qui, pourquoi et quand. Un clic ouvre la fiche ; l'œil montre la
/// valeur posée ce jour-là ; « Modifier », « Ouvrir la fiche » et « Seulement cet agent » sont au clic droit.
/// La recherche est celle de la barre d'outils. Les rechiffrements (valeur inchangée) n'y sont pas.
struct JournalView: View {
    @Binding var recherche: String
    let entrees: [EntreeInventaire]

    @Environment(ModeleApp.self) private var modele
    @State private var filtre = Journal.Filtre.tout
    @State private var agent: String?
    @State private var edition: EvenementJournal?

    static let periodeDirect: Duration = .seconds(20)

    private var journal: JournalEnDirect { modele.journal }

    var body: some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 14) {
                entete
                if !modele.session.estOuverte {
                    Bandeau(icone: "lock", couleur: .coffreAttenue) { Text("Coffre verrouillé : seuls les services sont montrés.") }
                }
                contenu
            }
            .padding(24)
            .frame(maxWidth: 900, alignment: .leading)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .onAppear {
            // Un projet cliqué sur l'Accueil : le journal s'ouvre sur lui.
            guard let a = journal.agentDemande else { return }
            agent = a
            journal.agentDemande = nil
            // Un projet qui n'a fait que lire : le montrer, pas une page vide.
            if Journal.deLAgent(journal.evenements ?? [], a).isEmpty { filtre = .lectures }
        }
        .onChange(of: modele.session.estOuverte) { _, _ in Task { await journal.relire() } }
        .sheet(item: $edition) { e in
            EditionDepuisJournal(evenement: e) { Task { await journal.relire() } }.environment(modele)
        }
    }

    private var entete: some View {
        HStack(spacing: 10) {
            Text("Journal").font(.coffreTitre1)
            // Un point fixe, jamais animé : vert à jour, rouge si la relecture échoue.
            Circle().fill(journal.erreur == nil ? Color.coffreOk : Color.coffreAlerte).frame(width: 7, height: 7).help(etatDirect)
            Spacer()
            if let agent {
                // Le filtre d'agent reste visible et se retire d'un clic : jamais un filtre caché.
                Button { self.agent = nil } label: { Pastille(texte: agent, symbole: "xmark", couleur: .coffreAccentTexte) }
                    .buttonStyle(.plain).help("Retirer ce filtre")
            }
            Picker("Qui", selection: $filtre) { ForEach(Journal.Filtre.allCases) { Text($0.rawValue).tag($0) } }
                .pickerStyle(.segmented).labelsHidden().fixedSize()
        }
    }

    private var etatDirect: String {
        if let e = journal.erreur { return "Relecture impossible : \(e)" }
        guard let r = journal.relu else { return "Lecture…" }
        return "En direct, relu à \(r.formatted(date: .omitted, time: .shortened))"
    }

    @ViewBuilder private var lectures: some View {
        let mots = Recherche.mots(of: [recherche])
        let noms = Dictionary(entrees.map { ($0.id, $0.libelle) }, uniquingKeysWith: { a, _ in a })
        let gestes = Activite.fil([], journal.lectures.filter { agent == nil || $0.qui == agent }, noms: noms).filter { g in
            let texte = Recherche.mots(of: [g.libelle, g.qui])
            return mots.allSatisfy { m in texte.contains { $0.hasPrefix(m) } }
        }
        if gestes.isEmpty {
            ContentUnavailableView(journal.lectures.isEmpty ? "Aucune lecture relevée" : "Rien ne correspond", systemImage: "eye",
                                   description: Text("Les clés demandées par les agents sur ce Mac, depuis le 15 décembre 2026."))
                .padding(.top, 80)
        }
        ForEach(Dictionary(grouping: gestes) { Calendar.current.startOfDay(for: $0.date) }.sorted { $0.key > $1.key }, id: \.key) { jour in
            GroupeChamps(Journal.titreJour(ISO8601DateFormatter().string(from: jour.key))) {
                ForEach(jour.value) { g in
                    LigneGeste(geste: g, maintenant: Date()) {
                        NotificationCenter.default.post(name: .coffreOuvrirFiche, object: nil, userInfo: ["id": g.idEntree])
                    }
                }
            }
        }
    }

    @ViewBuilder private var contenu: some View {
        if filtre == .lectures {
            lectures
        } else if let es = journal.evenements {
            let jours = Journal.parJour(Journal.filtrer(Journal.deLAgent(es, agent), filtre: filtre, recherche: recherche))
            if jours.isEmpty {
                ContentUnavailableView(es.isEmpty ? "Aucun changement enregistré" : "Rien ne correspond", systemImage: "clock")
                    .padding(.top, 80)
            }
            ForEach(jours, id: \.titre) { jour in
                GroupeChamps(jour.titre) {
                    ForEach(jour.evenements) { e in
                        LigneJournal(evenement: e, revelerAuDepart: aRevelerAuBanc(e), ouvrir: { ouvrirFiche(e) })
                            .contextMenu { menu(e) }
                    }
                }
            }
        } else if let erreur = journal.erreur {
            ContentUnavailableView {
                Label("Journal illisible", systemImage: "exclamationmark.triangle")
            } description: { Text(erreur) } actions: { Button("Réessayer") { Task { await journal.relire() } } }
        } else {
            ProgressView().frame(maxWidth: .infinity).padding(.top, 80)
        }
    }

    @ViewBuilder private func menu(_ e: EvenementJournal) -> some View {
        if e.item.field != "suppression" {
            Button("Ouvrir la fiche", systemImage: "sidebar.right") { ouvrirFiche(e) }
            Button("Modifier la valeur actuelle…", systemImage: "pencil") { edition = e }
        }
        if let a = e.item.auteur, !a.isEmpty, e.item.parMoi != true {
            Button("Seulement \(a)", systemImage: "line.3.horizontal.decrease") { agent = a; filtre = .tout }
        }
    }

    private func ouvrirFiche(_ e: EvenementJournal) {
        guard e.item.field != "suppression" else { return }
        NotificationCenter.default.post(name: .coffreOuvrirFiche, object: nil, userInfo: ["groupe": e.groupe, "id": e.idEntree])
    }

    #if DEBUG
    @Environment(\.scenarioBanc) private var scenario
    #endif

    /// Captures hors écran : la n-ième valeur posée du journal montrée en clair (`revelerFil`).
    private func aRevelerAuBanc(_ e: EvenementJournal) -> Bool {
        #if DEBUG
        guard let n = scenario?.revelerFil, let es = journal.evenements else { return false }
        let posees = es.filter { $0.item.poseUneValeur && $0.item.version != nil }
        return posees.indices.contains(n) && posees[n].id == e.id
        #else
        return false
        #endif
    }
}

private struct LigneJournal: View {
    let evenement: EvenementJournal
    let revelerAuDepart: Bool
    let ouvrir: () -> Void

    @State private var survol = false
    @State private var valeurMontree = false

    private var item: HistoryItem { evenement.item }
    private var suppression: Bool { item.field == "suppression" }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 10) {
                Image(systemName: symbole).font(.system(size: 14)).frame(width: 22)
                    .foregroundStyle(suppression ? Color.coffreAlerte : Color.coffreAttenue)
                VStack(alignment: .leading, spacing: 1) {
                    Text("\(Text(evenement.libelle).fontWeight(.medium))  \(Text(item.phrase).foregroundStyle(Color.coffreAttenue))")
                        .font(.coffreTexte).lineLimit(1)
                    if !sous.isEmpty {
                        Text(sous).font(.coffrePetit).foregroundStyle(Color.coffreAttenue).lineLimit(2)
                            .fixedSize(horizontal: false, vertical: true).help(sous)
                    }
                }
                Spacer(minLength: 8)
                if item.poseUneValeur, survol || valeurMontree {
                    BoutonIcone(symbole: valeurMontree ? "eye.slash" : "eye", aide: valeurMontree ? "Masquer" : "Voir la valeur posée") {
                        withAnimation(.smooth(duration: 0.2)) { valeurMontree.toggle() }
                    }
                }
                Text(Journal.heure(item.ts)).font(.coffrePetit.monospacedDigit()).foregroundStyle(Color.coffreAttenue)
            }
            if valeurMontree, let v = item.version {
                PastilleValeur(cible: evenement.cible, idEntree: evenement.idEntree, version: v, revelerAuDepart: true)
                    .padding(.leading, 32)
            }
        }
        .padding(.horizontal, 12).padding(.vertical, 7)
        .background(Color.coffreAccent.opacity(survol ? 0.07 : 0))
        .contentShape(Rectangle())
        .onTapGesture(perform: ouvrir)
        .accessibilityAction(named: "Ouvrir la fiche", ouvrir)
        .onHover { survol = $0 }
        .onAppear { if revelerAuDepart { valeurMontree = true } }
    }

    /// Qui, puis pourquoi : « claude/halo · rotation du jeton ».
    private var sous: String {
        var m: [String] = []
        if item.parMoi == true { m.append("toi") } else if let a = item.auteur, !a.isEmpty { m.append(a) }
        if let motif = item.motif, !motif.isEmpty { m.append(motif) } else if !evenement.identifiant.isEmpty { m.append(evenement.identifiant) }
        return m.joined(separator: " · ")
    }

    private var symbole: String {
        switch item.field {
        case "creation": "plus.circle"
        case "suppression": "trash"
        case "username": "person"
        case "url": "globe"
        case "note", "nom": "text.alignleft"
        default: "key"
        }
    }
}

extension Notification.Name {
    /// Le journal demande d'ouvrir la fiche d'un compte (userInfo : groupe, id).
    static let coffreOuvrirFiche = Notification.Name("com.atelier-sam.coffre.ouvrir-fiche")
    /// Montrer la page Journal dans la fenêtre du coffre (menu de la barre des menus, ⇧⌘J).
    static let coffreAllerAuJournal = Notification.Name("com.atelier-sam.coffre.aller-au-journal")
    /// Montrer la page Appareils (menu de la barre des menus, fin de la mise en service).
    static let coffreAllerAuxAppareils = Notification.Name("com.atelier-sam.coffre.aller-aux-appareils")
    /// Relire le coffre (⌘R).
    static let coffreDemandeRelecture = Notification.Name("com.atelier-sam.coffre.demande-relecture")
}

// MARK: - Modifier depuis le journal

/// Change la valeur ACTUELLE du compte d'un événement : le même champ que la fiche (ChampSaisieSecrete), pré-rempli avec la
/// valeur actuelle, Entrée enregistre, Échap annule.
private struct EditionDepuisJournal: View {
    let evenement: EvenementJournal
    let surEcriture: () -> Void

    @Environment(ModeleApp.self) private var modele
    @Environment(\.dismiss) private var dismiss
    @State private var texte = ""
    @State private var initiale: String?
    @State private var travail = false
    @State private var message: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("Modifier \(evenement.libelle)").font(.headline)
            if !evenement.identifiant.isEmpty {
                Text(evenement.identifiant).font(.callout).foregroundStyle(.secondary)
            }
            if initiale == nil, message == nil {
                ProgressView().controlSize(.small)
            } else {
                ChampSaisieSecrete(invite: evenement.cible == .perso ? "Mot de passe" : "Valeur", texte: $texte,
                                   focusAuDepart: true, surValidation: { Task { await enregistrer() } })
            }
            if let message {
                Text(message).font(.callout).foregroundStyle(Color.coffreAlerte)
            }
            HStack {
                Spacer()
                Button("Annuler") { dismiss() }.keyboardShortcut(.cancelAction)
                Button("Enregistrer") { Task { await enregistrer() } }
                    .keyboardShortcut(.defaultAction)
                    .disabled(travail || texte.isEmpty || texte == initiale)
            }
        }
        .padding(20)
        .frame(width: 460)
        .task {
            switch await modele.client.reveler(evenement.cible, id: evenement.idEntree) {
            case .success(let v):
                initiale = v
                texte = v
            case .failure(let e):
                message = "Valeur actuelle illisible : \(e.description)"
                initiale = ""
            }
        }
    }

    private func enregistrer() async {
        guard !travail, !texte.isEmpty, texte != initiale else { return }
        travail = true
        defer { travail = false }
        let champs = evenement.cible == .perso ? ["password": texte] : ["value": texte]
        switch await modele.client.modifier(evenement.cible, id: evenement.idEntree, champs: champs) {
        case .success:
            surEcriture()
            dismiss()
        case .failure(let e):
            message = e.description
        }
    }
}
