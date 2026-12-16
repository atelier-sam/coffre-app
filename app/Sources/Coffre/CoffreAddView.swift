import AppKit
import CoffreNoyau
import SwiftUI

// Formulaire « Ajouter un identifiant au coffre » — repris de l'ancienne app de barre des menus.
// UI MINCE : elle n'appelle que la CLI, qui chiffre. Aucun secret ne touche le disque en clair, ni
// @AppStorage, ni journal ; une valeur passe par l'entrée standard, jamais en argument ; les champs
// sont vidés après écriture.
//
// On choisit CE QU'ON AJOUTE, pas où le ranger (un seul coffre à l'écran) ; le magasin en découle :
//   • Site web : un compte de site → `site-add --url … --user … --champs-stdin` (magasin perso, clé perso : session).
//   • Service, mode « Identifiant » : service + identifiant + mot de passe → deux `add` (magasin infra).
//   • Service, mode « Champ libre » : service + nom du champ + valeur → un `add` (clés API, jetons…).
//
// Aucun contrôle de nom en Swift : la CLI est la seule à connaître le jeu canonique ; son refus
// (« nom refusé : … ») est affiché tel quel. Deux règles jumelles divergeraient.
struct CoffreAddView: View {
    private enum Mode: String, CaseIterable, Identifiable {
        case identifiant, champLibre
        var id: String { rawValue }
        var label: String { self == .identifiant ? "Identifiant" : "Champ libre" }
    }

    enum Genre: Hashable { case site, service, code2FA }

    @State var genre: Genre
    let surAjout: () -> Void

    @Environment(ModeleApp.self) private var modele
    @Environment(\.dismiss) private var dismiss
    @State private var mode: Mode = .identifiant
    @State private var url = ""
    @State private var note = ""
    @State private var service = ""
    @State private var identifiant = ""
    @State private var password = ""
    @State private var fieldName = ""
    @State private var fieldValue = ""

    @State private var busy = false
    @State private var status: (ok: Bool, text: String)?

    @State private var graine = ""
    /// Après l'enregistrement d'une graine : son code, que le site demande pour confirmer l'activation.
    @State private var confirmation: EntreeInventaire?

    private let accent = Color.coffreAccent
    private var target: Cible { genre == .site ? .perso : .pro }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            header
            Divider()
            Form {
                Picker("", selection: $genre) {
                    Text("Site web").tag(Genre.site)
                    Text("Service ou clé").tag(Genre.service)
                    Text("Code 2FA").tag(Genre.code2FA)
                }
                .pickerStyle(.segmented)
                .labelsHidden()
                .onChange(of: genre) { _, _ in status = nil; confirmation = nil }

                switch genre {
                case .site: formulairePerso
                case .service: formulairePro
                case .code2FA:
                    if let confirmation {
                        Section("Tape ce code sur le site pour confirmer") {
                            CarteCode2FA(entree: confirmation).task { await modele.codes.suivre() }
                        }
                    } else {
                        Formulaire2FA(service: $service, graine: $graine)
                    }
                }
            }
            .formStyle(.grouped)

            Divider()
            footer
        }
        .frame(width: 420, height: genre == .code2FA ? 590 : 500)
        .tint(accent)
    }

    @ViewBuilder private var formulairePerso: some View {
        if modele.session.estOuverte {
            Section("Site") {
                TextField("https://exemple.fr", text: $url).textFieldStyle(.roundedBorder)
            }
            Section("Identifiants") {
                TextField("Email / identifiant", text: $identifiant).textFieldStyle(.roundedBorder)
                ChampSaisieSecrete(invite: "Mot de passe", texte: $password, lisibleAuDepart: false)
            }
            Section("Note (facultative)") {
                TextField("", text: $note).textFieldStyle(.roundedBorder)
            }
        } else {
            Section {
                HStack {
                    Label("Coffre verrouillé", systemImage: "lock").foregroundStyle(.secondary)
                    Spacer()
                    Button("Déverrouiller") { Task { await modele.session.ouvrir() } }
                        .disabled(modele.session.etat == .ouverture)
                }
            }
        }
    }

    @ViewBuilder private var formulairePro: some View {
        Picker("", selection: $mode) {
            ForEach(Mode.allCases) { Text($0.label).tag($0) }
        }
        .pickerStyle(.segmented)
        .labelsHidden()
        .padding(.bottom, 4)
        .onChange(of: mode) { _, _ in status = nil }

        Section("Service") {
            TextField("ex. github, ovh, ma_banque", text: $service)
                .textFieldStyle(.roundedBorder)
        }

        if mode == .identifiant {
            Section("Identifiants") {
                TextField("Email / identifiant", text: $identifiant)
                    .textFieldStyle(.roundedBorder)
                ChampSaisieSecrete(invite: "Mot de passe", texte: $password, lisibleAuDepart: false)
            }
        } else {
            Section("Champ") {
                TextField("Nom du champ (ex. api_key, token)", text: $fieldName)
                    .textFieldStyle(.roundedBorder)
                ChampSaisieSecrete(invite: "Valeur", texte: $fieldValue, lisibleAuDepart: false)
            }
        }
    }

    private var header: some View {
        HStack(spacing: 12) {
            Image(systemName: "key.fill")
                .font(.system(size: 18))
                .foregroundStyle(accent)
            VStack(alignment: .leading, spacing: 2) {
                Text(genre == .code2FA ? "Ajouter un code 2FA" : "Ajouter un identifiant").font(.headline)
                Text("Chiffré dans le coffre. Rien n'est écrit en clair.")
                    .font(.caption).foregroundStyle(.secondary)
            }
            Spacer()
        }
        .padding(.horizontal, 16).padding(.vertical, 12)
    }

    private var footer: some View {
        HStack(spacing: 10) {
            if let status {
                Label(status.text, systemImage: status.ok ? "checkmark.circle.fill" : "xmark.octagon.fill")
                    .font(.caption)
                    .foregroundStyle(status.ok ? Color.coffreOk : Color.coffreAlerte)
                    .lineLimit(3)
            }
            Spacer()
            if busy { ProgressView().controlSize(.small) }
            Button("Fermer") { dismiss() }
            Button("Enregistrer") { save() }
                .keyboardShortcut(.defaultAction)
                .disabled(!canSave || busy)
        }
        .padding(.horizontal, 16).padding(.vertical, 12)
    }

    // MARK: - Validation (présence seulement : le jeu canonique est celui de la CLI)

    private var canSave: Bool {
        if genre == .code2FA { return confirmation == nil && !service.isEmpty && !graine.isEmpty }
        switch target {
        case .perso:
            return modele.session.estOuverte && !url.isEmpty && !identifiant.isEmpty && !password.isEmpty
        case .pro:
            guard !service.isEmpty else { return false }
            switch mode {
            case .identifiant: return !identifiant.isEmpty || !password.isEmpty
            case .champLibre: return !fieldName.isEmpty && !fieldValue.isEmpty
            }
        }
    }

    // MARK: - Écriture (par la CLI, jamais de secret journalisé)

    private func save() {
        guard canSave else { return }
        busy = true; status = nil
        let client = modele.client
        if genre == .code2FA {
            Task { await enregistrerCode(client) }
            return
        }
        Task {
            var echecs: [String] = []
            var nom = ""
            switch target {
            case .perso:
                nom = url
                if case .failure(let e) = await client.ajouterSite(url: url, identifiant: identifiant,
                                                                   motDePasse: password, note: note) {
                    echecs.append("\(e)")
                }
            case .pro:
                nom = service
                var champs: [(String, String)] = []
                switch mode {
                case .identifiant:
                    if !identifiant.isEmpty { champs.append(("email", identifiant)) }
                    if !password.isEmpty { champs.append(("password", password)) }
                case .champLibre:
                    champs.append((fieldName, fieldValue))
                }
                for (f, v) in champs {
                    if case .success(let l) = await client.reconnaitre(v), let d = l.first {
                        echecs.append("\(f) : déjà rangé sous \(d.service) / \(d.champs.joined(separator: ", "))")
                        continue
                    }
                    if case .failure(let e) = await client.ajouterSecret(service: service, champ: f, valeur: v, force: false) {
                        echecs.append("\(f) : \(e)")
                    }
                }
            }
            busy = false
            if echecs.isEmpty {
                status = (true, "Enregistré dans « \(nom) »")
                clearFields()   // le mot de passe quitte la mémoire de la vue
                surAjout()
            } else {
                status = (false, echecs.joined(separator: " · "))
            }
        }
    }

    private func enregistrerCode(_ client: ClientCoffre) async {
        defer { busy = false }
        if case .failure(let e) = await client.ajouterCode2FA(service: service, graine: graine) {
            status = (false, "\(e)")
            return
        }
        // Les noms sont mis en forme par la CLI : l'entrée se retrouve dans la liste, jamais par une règle d'ici.
        if case .success(let l) = await client.inventaireInfra(),
           let e = l.first(where: { $0.estGraine2FA && $0.service.caseInsensitiveCompare(service) == .orderedSame }) {
            confirmation = e
        }
        status = (true, "Code de « \(service) » dans le coffre")
        clearFields()
        surAjout()
    }

    private func clearFields() {
        graine = ""
        url = ""; note = ""; service = ""; identifiant = ""; password = ""; fieldName = ""; fieldValue = ""
    }
}
