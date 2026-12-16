import AppKit
import CoffreNoyau
import CryptoKit
import SwiftUI

// L'assistant « Mise en service » dans la fenêtre du coffre (PLAN § 9.12, maquette « mise-en-service.html »).
//
// Mince, comme `AppareilsView` : tout ce qui décide vit dans `AssistantMiseEnService` (noyau, éprouvé par les bancs).
// Cette vue lit son état, dit au noyau ce qui est à l'écran (garde des 3 s) et transmet les clics.
//
// Mise en page de la maquette : à gauche les cinq étapes (coche verte, rond accent numéroté, rond alerte), à droite la fiche
// de l'étape à faire, UNE à la fois. Codes de la catégorie : police système, un accent, boutons à symboles, actions
// secondaires au clic droit.

extension Notification.Name {
    /// Le bouton « Mettre en service » de l'écran Appareils (état vide) : la fenêtre du coffre passe sur l'assistant.
    static let coffreAllerALaMiseEnService = Notification.Name("com.atelier-sam.coffre.aller-a-la-mise-en-service")
}

struct MiseEnServiceView: View {
    @Environment(ModeleApp.self) private var modele
    @Environment(\.controlActiveState) private var etatControle

    private var assistant: AssistantMiseEnService { modele.miseEnService }
    private var ecran: EcranAppareils { modele.appareils }

    /// Ce qui est à l'écran et compte pour la garde des 3 s (revue M6) : le plan à signer, les demandes à approuver.
    private var affichees: Set<String> {
        var ids = Set<String>()
        guard let n = assistant.etapeCourante else { return ids }
        if n == 3, let p = ecran.planChoisi { ids.insert(p.plan.idAffichage) }
        if n == 5 { ids.formUnion(ecran.demandes.filter { $0.valide && !assistant.ecartees.contains($0.id) }.map(\.id)) }
        return ids
    }

    #if DEBUG
    @Environment(\.scenarioBanc) private var scenarioBanc
    #endif

    private var premierPlan: Bool {
        #if DEBUG
        // Captures hors écran : la fenêtre n'est jamais montrée ; la scène dit si elle compte comme au premier plan.
        if scenarioBanc?.premierPlan == true { return true }
        #endif
        // La fenêtre RÉELLE qui porte la vue, et non `controlActiveState` : dans la fenêtre du coffre (colonnes), il ne
        // rendait jamais `.key`, si bien que « Fonder » restait grisé dans l'app, fenêtre pourtant au premier plan.
        return NSApp.isActive && (fenetre?.isKeyWindow ?? false)
    }

    @State private var fenetre: NSWindow?

    /// Ce qui relance les gestes de lecture automatiques (plan, diff à blanc) : l'étape, le retour du serveur, un refus levé.
    private struct DeclencheurAuto: Hashable {
        let etape: Int?
        let horsLigne: Bool
        let bloque: Bool
        let planPret: Bool
        let aBlancPret: Bool
    }

    private var declencheur: DeclencheurAuto {
        DeclencheurAuto(etape: assistant.etapeCourante, horsLigne: assistant.horsLigne, bloque: assistant.blocage != nil,
                        planPret: ecran.planChoisi != nil, aBlancPret: assistant.aBlanc != nil)
    }

    var body: some View {
        Group {
            switch assistant.lecture {
            case .inconnue, .enCours:
                etatChargement
            case .echec(let motif):
                etatErreurDeLecture(motif)
            case .prete:
                if let etat = assistant.etat { contenu(etat) } else { etatChargement }
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .tint(Color.coffreAccent)
        .background(LecteurFenetre { fenetre = $0 })
        .task {
            await assistant.relire()
            // Le serveur absent revient seul ; le temps R avance sous les yeux ; une demande neuve apparaît.
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(assistant.geste == .rechiffrement ? 3 : 10))
                await assistant.releve()
            }
        }
        .task {
            // La garde des 3 s se rapporte à chaque seconde : idempotent, et ça referme tout trou laissé par une
            // autre fenêtre qui aurait remis le compte à zéro.
            while !Task.isCancelled {
                ecran.observer(affichees: affichees, premierPlan: premierPlan)
                try? await Task.sleep(for: .seconds(1))
            }
        }
        .task(id: declencheur) { await lectureAutomatique() }
        .onChange(of: affichees) { _, a in ecran.observer(affichees: a, premierPlan: premierPlan) }
        .onChange(of: etatControle) { _, _ in ecran.observer(affichees: affichees, premierPlan: premierPlan) }
    }

    /// Les gestes de LECTURE que l'étape appelle d'elle-même : le plan (étape 3) et ce que le synchroniseur écrirait
    /// (étape 4). Aucune signature, aucune écriture sur l'hôte ; un refus s'arrête là (rond alerte), sans boucle.
    private func lectureAutomatique() async {
        guard assistant.blocage == nil, assistant.geste == nil, let etat = assistant.etat, etat.gestePossible else { return }
        switch etat.etapeCourante {
        case 3?:
            let f = etat.faitsFondation
            if ecran.planChoisi == nil, !f.chaine.adoptee, !f.chaine.depotFonde { await assistant.preparerPlan() }
        case 4?:
            if assistant.aBlanc == nil { await assistant.lireABlanc() }
        default:
            break
        }
    }

    // MARK: - États

    /// Chargement (maquette) : l'app relit le Mac, puis le serveur.
    private var etatChargement: some View {
        HStack(spacing: 14) {
            ProgressView().controlSize(.regular)
            VStack(alignment: .leading, spacing: 2) {
                Text("Lecture de l'état").font(.headline)
                Text("ce Mac, puis le serveur").font(.callout).foregroundStyle(.secondary)
            }
        }
        .padding(28)
    }

    private func etatErreurDeLecture(_ motif: String) -> some View {
        VStack(alignment: .leading, spacing: 14) {
            Label(motif, systemImage: "exclamationmark.triangle.fill")
                .font(.callout).foregroundStyle(Color.coffreAlerte)
                .fixedSize(horizontal: false, vertical: true)
                .textSelection(.enabled)
            Button { Task { await assistant.relire() } } label: { Label("Relire", systemImage: "arrow.clockwise") }
        }
        .padding(28)
    }

    // MARK: - Contenu

    private func contenu(_ etat: EtatMiseEnService) -> some View {
        HStack(spacing: 0) {
            colonneEtapes(etat)
                .frame(width: Mesure.largeurListe)
            ScrollView {
                fiche(etat)
                    .padding(24)
                    .frame(maxWidth: 820, alignment: .leading)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
            .modifier(SousLaBarre())
            .modifier(VoileFiche())
        }
    }

    private func colonneEtapes(_ etat: EtatMiseEnService) -> some View {
        VStack(alignment: .leading, spacing: 1) {
            Text("Mise en service").font(.coffreMini).foregroundStyle(Color.coffreAttenue)
                .padding(.horizontal, 8).padding(.top, 8).padding(.bottom, 4)
            ForEach(etat.etapes) { e in
                HStack(spacing: 10) {
                    RondView(rond: etat.rond(e.n, bloquee: assistant.blocage?.etape))
                    VStack(alignment: .leading, spacing: 1) {
                        Text(e.nom.titre).font(.coffreTexte.weight(.medium)).lineLimit(1)
                        Text(etat.sousTitre(e.n)).font(.coffrePetit).foregroundStyle(Color.coffreAttenue).lineLimit(1)
                    }
                    Spacer(minLength: 0)
                }
                .padding(.horizontal, 8).padding(.vertical, 6)
                .background(e.n == etat.etapeCourante ? Color.coffreAccent.opacity(0.22) : .clear,
                            in: RoundedRectangle(cornerRadius: 7, style: .continuous))
                .opacity(e.etat == .faite || e.n == etat.etapeCourante ? 1 : 0.7)
            }
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 8)
    }

    @ViewBuilder
    private func fiche(_ etat: EtatMiseEnService) -> some View {
        VStack(alignment: .leading, spacing: 18) {
            if let n = etat.etapeCourante {
                if etat.horsLigne, etat.demandeLHote(n) { bandeauHorsLigne(etat, n) }
                if let b = assistant.blocage { bandeauBlocage(b) }
                if let e = assistant.erreurRelecture { bandeauLecture(e) }
                switch etat.etape(n).nom {
                case .cleDuMac: FicheCleMac(assistant: assistant, etat: etat)
                case .clePapier: FicheClePapier(assistant: assistant, etat: etat)
                case .fondation: FicheFondation(assistant: assistant, etat: etat)
                case .serveur: FicheServeur(assistant: assistant, etat: etat)
                case .inscription: FicheInscription(assistant: assistant, etat: etat)
                }
            } else {
                miseEnServiceTerminee
            }
        }
    }

    /// Hors ligne (maquette) : l'étape attend et le dit. Le coffre reste lisible sur ce Mac.
    private func bandeauHorsLigne(_ etat: EtatMiseEnService, _ n: Int) -> some View {
        Bandeau(icone: "wifi.slash", couleur: .secondary) {
            Text("Le serveur du coffre ne répond pas. "
                 + (n > 1 ? (n == 2 ? "L'étape 1 est faite" : "Les étapes 1 à \(n - 1) sont faites") + " ; " : "")
                 + "celle-ci reprend seule à son retour.")
        }
    }

    /// Erreur (maquette) : le motif nomme un champ, jamais une valeur. On recommence l'étape après relecture.
    private func bandeauBlocage(_ b: AssistantMiseEnService.Blocage) -> some View {
        Bandeau(icone: "exclamationmark.triangle.fill", couleur: .coffreAlerte) {
            Text(b.motif).textSelection(.enabled)
        }
    }

    private func bandeauLecture(_ e: String) -> some View {
        Bandeau(icone: "arrow.clockwise.circle", couleur: .secondary) {
            Text("Relecture impossible : \(e)")
        }
    }

    /// À la fin l'assistant s'efface : « Mise en service » quitte la barre latérale, l'écran Appareils prend le relais.
    private var miseEnServiceTerminee: some View {
        VStack(alignment: .leading, spacing: 14) {
            Label("Mise en service terminée", systemImage: "checkmark.circle.fill")
                .font(.title3.weight(.semibold)).foregroundStyle(Color.coffreOk)
            Text("Ajouter ou retirer un appareil se fait depuis l'écran Appareils.")
                .font(.callout).foregroundStyle(.secondary)
            Button { modele.montrerAppareils() } label: { Label("Appareils", systemImage: "laptopcomputer.and.iphone") }
        }
    }
}

// MARK: - Briques

/// Le rond d'une étape : coche verte, rond accent numéroté, rond alerte, rond atténué.
private struct RondView: View {
    let rond: RondEtape

    var body: some View {
        ZStack {
            switch rond {
            case .faite:
                Circle().fill(Color.coffreOk)
                Image(systemName: "checkmark").font(.system(size: 11, weight: .bold)).foregroundStyle(.white)
            case .enCours(let n):
                Circle().fill(Color.coffreAccent)
                Text("\(n)").font(.system(size: 12, weight: .semibold).monospacedDigit()).foregroundStyle(Color.coffreSurAccent)
            case .enAttente(let n):
                Circle().strokeBorder(Color.coffreAccent, lineWidth: 1.5)
                Text("\(n)").font(.system(size: 12, weight: .semibold).monospacedDigit()).foregroundStyle(Color.coffreAccent)
            case .aFaire(let n):
                Circle().fill(Color.primary.opacity(0.1))
                Text("\(n)").font(.system(size: 12, weight: .medium).monospacedDigit()).foregroundStyle(.secondary)
            case .bloquee:
                Circle().fill(Color.coffreAlerte)
                Image(systemName: "exclamationmark").font(.system(size: 12, weight: .bold)).foregroundStyle(.white)
            }
        }
        .frame(width: 24, height: 24)
        .accessibilityLabel(libelleAccessible)
    }

    private var libelleAccessible: String {
        switch rond {
        case .faite: "faite"
        case .enCours: "en cours"
        case .enAttente: "en attente du serveur"
        case .aFaire: "à faire"
        case .bloquee: "refusée"
        }
    }
}

/// Une ligne de fait : un libellé, sa valeur, un pastille d'état.
private struct LigneFait: View {
    let libelle: String
    let valeur: String
    var ok: Bool?

    var body: some View {
        HStack(spacing: 8) {
            Text(libelle).foregroundStyle(.secondary)
            Spacer(minLength: 8)
            Text(valeur).lineLimit(1).truncationMode(.middle).textSelection(.enabled)
            if let ok {
                Image(systemName: ok ? "checkmark.circle.fill" : "circle.dotted")
                    .foregroundStyle(ok ? Color.coffreOk : .secondary)
            }
        }
        .font(.callout)
    }
}

private extension View {
    func carte() -> some View {
        padding(14)
            .frame(maxWidth: .infinity, alignment: .leading)
            .modifier(SurfaceGroupe())
    }
}

/// Le champ de la clé papier : un `SecureField` (jamais le composant des autres secrets, qui copie et révèle). La saisie est
/// REMISE À VIDE dès qu'elle est confiée au noyau, qui la garde en mémoire verrouillée.
private struct SaisieClePapier: View {
    let assistant: AssistantMiseEnService
    let libelle: String
    let apresDepot: () -> Void
    @State private var saisie = ""

    var body: some View {
        HStack(spacing: 10) {
            SecureField("AGE-SECRET-KEY-1…", text: $saisie)
                .textFieldStyle(.roundedBorder)
                .font(.body.monospaced())
                .privacySensitive()
                .onSubmit(valider)
            Button(action: valider) { Label(libelle, systemImage: "checkmark") }
                .buttonStyle(BoutonPleinAccent())
                .disabled(saisie.isEmpty || assistant.geste != nil)
        }
    }

    private func valider() {
        // Un geste en cours : la saisie est GARDÉE (elle était vidée sans un mot par la touche Entrée).
        guard assistant.geste == nil, !saisie.isEmpty else { return }
        var copie = saisie
        saisie = ""
        if assistant.confierClePapier(&copie) { apresDepot() }
    }
}

// MARK: - Étape 1 : clé de ce Mac

private struct FicheCleMac: View {
    let assistant: AssistantMiseEnService
    let etat: EtatMiseEnService
    @Environment(ModeleApp.self) private var modele

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            EnTeteFiche(icone: "key.horizontal", titre: "Clé de ce Mac", sousTitre: "Étape 1 sur 5 · environ 1 min")
            Text("Le coffre crée une clé qui ne quitte jamais la puce de sécurité de ce Mac. C'est elle qui signera chaque appareil ajouté ou retiré, à chaque fois après ton Touch ID.")
                .font(.callout).fixedSize(horizontal: false, vertical: true)
            VStack(spacing: 8) {
                LigneFait(libelle: "Puce Secure Enclave", valeur: SecureEnclave.isAvailable ? "disponible" : "indisponible",
                          ok: SecureEnclave.isAvailable)
                LigneFait(libelle: "Nom", valeur: etat.faitsCleDuMac.autorite.nom)
                if case .illisible(let m) = modele.appareils.autorite {
                    Label(m, systemImage: "exclamationmark.triangle.fill").font(.callout).foregroundStyle(Color.coffreAlerte)
                }
            }
            .carte()
            HStack {
                if assistant.geste == .cleDuMac { ProgressView().controlSize(.small) }
                Button { Task { await assistant.creerCleDuMac() } } label: { Label("Créer la clé", systemImage: "key.horizontal") }
                    .buttonStyle(BoutonPleinAccent())
                    .disabled(assistant.geste != nil || !SecureEnclave.isAvailable)
                    .help("Crée la clé dans le Secure Enclave de ce Mac. Elle ne signera qu'une fois inscrite à la fondation.")
            }
        }
    }
}

// MARK: - Étape 2 : clé papier

private struct FicheClePapier: View {
    let assistant: AssistantMiseEnService
    let etat: EtatMiseEnService

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            EnTeteFiche(icone: "doc.text", titre: "Clé papier", sousTitre: "Étape 2 sur 5 · tu la tapes une seule fois")
            Text("La preuve avant de rien changer : l'app dérive de la clé papier la clé publique de secours, restaure en essai la sauvegarde de cette nuit et y relit une entrée de chaque coffre. On ne fonde rien tant que la clé papier ne sait pas tout rouvrir.")
                .font(.callout).fixedSize(horizontal: false, vertical: true)
            if assistant.clePapierGardee {
                HStack(spacing: 10) {
                    Image(systemName: "lock.fill").foregroundStyle(Color.coffreOk)
                    Text("Clé papier gardée en mémoire protégée").font(.callout)
                    Spacer(minLength: 0)
                    if assistant.geste == .clePapier { ProgressView().controlSize(.small) }
                    Button { Task { await assistant.essayerClePapier() } } label: {
                        Label("Essayer", systemImage: "checkmark")
                    }
                    .buttonStyle(BoutonPleinAccent())
                    .disabled(assistant.geste != nil || !etat.gestePossible)
                }
                .carte()
            } else {
                SaisieClePapier(assistant: assistant, libelle: "Essayer") {
                    Task { await assistant.essayerClePapier() }
                }
                .disabled(!etat.gestePossible)
            }
            if let e = assistant.essai { resultat(e) }
            Label("Gardée en mémoire protégée jusqu'au dernier essai de l'étape 4, puis effacée. Si l'app se ferme avant, elle te la redemande.",
                  systemImage: "lock")
                .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        }
        .contextMenu {
            Button("Effacer la clé papier de la mémoire", systemImage: "xmark.circle") { assistant.effacerClePapier() }
                .disabled(!assistant.clePapierGardee)
        }
    }

    private func resultat(_ e: ResultatClePapier) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            LigneFait(libelle: "Secours", valeur: e.secours, ok: true)
            ForEach(Array(e.essai.lignes.enumerated()), id: \.offset) { _, l in
                LigneFait(libelle: "Essai", valeur: l, ok: true)
            }
        }
        .carte()
    }
}

// MARK: - Étape 3 : fondation et temps R

private struct FicheFondation: View {
    let assistant: AssistantMiseEnService
    let etat: EtatMiseEnService
    @Environment(ModeleApp.self) private var modele
    @State private var detail = false

    private var f: FaitsFondation { etat.faitsFondation }
    private var ecran: EcranAppareils { modele.appareils }

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            if f.chaine.ancreAAdopter != nil {
                adoption
            } else if f.chaine.adoptee {
                suiviRechiffrement
            } else {
                planAFonder
            }
        }
    }

    // La fondation a publié, le processus est mort avant l'adoption.
    private var adoption: some View {
        VStack(alignment: .leading, spacing: 18) {
            EnTeteFiche(icone: "checkmark.shield", titre: "Fondation à adopter", sousTitre: "Étape 3 sur 5 · la chaîne est publiée")
            Text("La fondation a publié mais ce Mac ne l'a pas encore adoptée. L'app compare l'ancre au plan qu'elle a lu avant d'adopter.")
                .font(.callout).fixedSize(horizontal: false, vertical: true)
            if let a = f.chaine.ancreAAdopter {
                Text(a).font(.system(.title3, design: .monospaced).weight(.semibold)).textSelection(.enabled).carte()
            }
            HStack {
                if assistant.geste == .adoption { ProgressView().controlSize(.small) }
                Button { Task { await assistant.adopterLaChaine() } } label: { Label("Adopter", systemImage: "checkmark.seal") }
                    .buttonStyle(BoutonPleinAccent()).disabled(assistant.geste != nil)
            }
        }
    }

    // Temps R (maquette) : une barre par coffre, alimentée par `etat`.
    private var suiviRechiffrement: some View {
        VStack(alignment: .leading, spacing: 18) {
            EnTeteFiche(icone: "checkmark.shield", titre: "Chaîne fondée",
                        sousTitre: "ancre \(f.chaine.ancre ?? "—") · transition \(f.chaine.transition)")
            VStack(alignment: .leading, spacing: 12) {
                Text("Rechiffrement").font(.headline)
                ForEach(f.magasins, id: \.nom) { m in
                    VStack(alignment: .leading, spacing: 4) {
                        HStack {
                            Text(nomMagasin(m.nom)).font(.callout)
                            Spacer()
                            Text("\(m.compteur.faits) / \(m.compteur.total)").font(.callout.monospacedDigit()).foregroundStyle(.secondary)
                        }
                        ProgressView(value: m.compteur.fraction)
                            .tint(m.compteur.complet ? Color.coffreOk : Color.coffreAccent)
                    }
                }
            }
            .carte()
            Label("Tu peux fermer la fenêtre ou verrouiller le Mac : le rechiffrement reprend où il en est, et le coffre reste lisible pendant ce temps.",
                  systemImage: "info.circle")
                .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            if !f.magasinsIncomplets.isEmpty {
                HStack(spacing: 10) {
                    if assistant.geste == .rechiffrement {
                        SuiviGeste(suivi: assistant.suivi, debut: assistant.debutGeste, attente: "Lecture du coffre…")
                    }
                    Button { Task { await assistant.reprendreRechiffrement() } } label: {
                        Label("Reprendre", systemImage: "arrow.triangle.2.circlepath")
                    }
                    .buttonStyle(BoutonPleinAccent())
                    .disabled(assistant.geste != nil || !modele.session.estOuverte || !etat.gestePossible)
                    if !modele.session.estOuverte {
                        Text("Déverrouille le coffre : le rechiffrement le lit.").font(.callout).foregroundStyle(.secondary)
                    }
                }
            }
        }
    }

    private func nomMagasin(_ m: String) -> String {
        switch m {
        case "perso": "Privé"
        case "infra": "Infra"
        case "serveur": "Serveur"
        default: m.capitalized
        }
    }

    // Le plan fabriqué par l'app, relu par l'utilisateur.
    @ViewBuilder
    private var planAFonder: some View {
        EnTeteFiche(icone: "checkmark.shield", titre: "Fonder la chaîne", sousTitre: "Étape 3 sur 5 · plan préparé par l'app")
        if let choisi = ecran.planChoisi {
            cartePlan(choisi)
        } else {
            HStack(spacing: 10) {
                if assistant.geste == .plan { ProgressView().controlSize(.small) }
                Text(assistant.geste == .plan ? "Préparation du plan…"
                     : "L'app lit les appareils déjà connus du serveur, crée une identité neuve pour ce Mac et calcule l'ancre.")
                    .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 0)
                if assistant.geste != .plan {
                    Button { Task { await assistant.preparerPlan() } } label: { Label("Préparer le plan", systemImage: "doc.badge.gearshape") }
                        .disabled(assistant.geste != nil || !etat.gestePossible)
                }
            }
            .carte()
        }
    }

    private func cartePlan(_ choisi: EcranAppareils.PlanChoisi) -> some View {
        let plan = choisi.plan
        return VStack(alignment: .leading, spacing: 16) {
            VStack(alignment: .leading, spacing: 4) {
                // « Ancre de la flotte » ne disait rien à l'utilisateur : c'est l'empreinte qu'un nouvel appareil affiche.
                Text("Empreinte du coffre").font(.caption).foregroundStyle(.secondary)
                Text(plan.ancreGroupee).font(.system(.title3, design: .monospaced).weight(.semibold)).textSelection(.enabled)
                    .help("Rien à noter : un nouvel appareil l'affichera, et l'app vérifie elle-même qu'elle est identique.")
            }
            VStack(alignment: .leading, spacing: 6) {
                Text("Appareils").font(.caption).foregroundStyle(.secondary)
                ForEach(plan.appareils) { a in
                    HStack(spacing: 8) {
                        Text(a.nom).fontWeight(.medium)
                        Text(resume(a)).font(.callout).foregroundStyle(.secondary)
                        Spacer(minLength: 0)
                    }
                }
            }
            if let r = assistant.plan?.rechiffre, !r.isEmpty {
                VStack(alignment: .leading, spacing: 6) {
                    Text("Rechiffrés").font(.caption).foregroundStyle(.secondary)
                    ForEach(r.keys.sorted(), id: \.self) { m in
                        HStack { Text(nomMagasin(m)); Spacer(); Text("\(r[m] ?? 0) entrées").foregroundStyle(.secondary) }.font(.callout)
                    }
                }
            }
            if detail { detailDuPlan(plan) }
            Divider()
            HStack(spacing: 10) {
                if !modele.session.estOuverte {
                    Label("Déverrouille le coffre : la fondation lit le perso.", systemImage: "lock")
                        .font(.callout).foregroundStyle(.secondary)
                    Button("Déverrouiller") { Task { await modele.session.ouvrir() } }
                }
                Spacer(minLength: 0)
                if assistant.geste == .fondation {
                    SuiviGeste(suivi: assistant.suivi, debut: assistant.debutGeste, attente: "En attente de ton mot de passe…")
                } else {
                    boutonFonder(plan)
                }
            }
        }
        .carte()
        .contextMenu {
            Button("Fonder sans rechiffrer", systemImage: "clock.arrow.circlepath") {
                Task { await assistant.fonder(rechiffrer: false) }
            }
            .disabled((ecran.reste(plan.idAffichage) ?? 1) > 0 || assistant.geste != nil)
            Button(detail ? "Masquer le plan" : "Voir le plan", systemImage: "list.bullet.rectangle") { detail.toggle() }
            Divider()
            Button("Préparer à nouveau", systemImage: "arrow.clockwise") {
                ecran.retirerPlan()
                Task { await assistant.preparerPlan() }
            }
            .disabled(assistant.geste != nil)
        }
    }

    /// « Fonder (3) » : le bouton s'ouvre après 3 s au premier plan (garde d'affichage, revue M6).
    private func boutonFonder(_ plan: PlanFondation) -> some View {
        TimelineView(.periodic(from: .now, by: 0.25)) { _ in
            let reste = ecran.reste(plan.idAffichage)
            // Le bouton restait grisé sans rien dire quand le Privé était verrouillé :
            // il le déverrouille maintenant lui-même (une invite), puis fonde.
            Button {
                Task {
                    if !modele.session.estOuverte { await modele.session.ouvrir() }
                    guard modele.session.estOuverte else { return }
                    await assistant.fonder()
                }
            } label: {
                Label(reste.map { $0 > 0 ? "Fonder (\(Int($0.rounded(.up))))" : "Fonder" } ?? "Fonder", systemImage: "touchid")
                    .monospacedDigit()
            }
            .buttonStyle(BoutonPleinAccent())
            .disabled((reste ?? 1) > 0 || assistant.geste != nil)
            .help(reste == nil ? "Clique dans la fenêtre de Coffre : le bouton s'ouvre après 3 s au premier plan."
                               : "Déverrouille le coffre si besoin, fonde, puis rechiffre")
        }
    }

    private func resume(_ a: PlanFondation.Appareil) -> String {
        var morceaux: [String] = []
        if Set(Capacites.accordees).isSubset(of: a.capacites) { morceaux.append("accès complet") }
        else if a.capacites == ["lire:infra"] { morceaux.append("lecture de l'infra") }
        else { morceaux.append(Capacites.ordonner(a.capacites).map(Capacites.libelle).joined(separator: " · ")) }
        if let neuve = f.identiteNeuve.age, a.age == neuve { morceaux.append("identité neuve · ce Mac") }
        return morceaux.joined(separator: " · ")
    }

    private func detailDuPlan(_ plan: PlanFondation) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Divider()
            Text("Autorités").font(.caption).foregroundStyle(.secondary)
            ForEach(plan.autorites, id: \.nom) { a in
                Text({ () -> String in
                    switch a.portee {
                    case .tout: "\(a.nom) · tout"
                    case .types(let t): "\(a.nom) · \(t.joined(separator: ", "))"
                    }
                }()).font(.callout)
            }
            Text("Capacités").font(.caption).foregroundStyle(.secondary).padding(.top, 4)
            ForEach(plan.appareils) { a in
                Text("\(a.nom) : \(Capacites.ordonner(a.capacites).map(Capacites.libelle).joined(separator: " · "))")
                    .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
        }
    }
}

// MARK: - Étape 4 : serveur

private struct FicheServeur: View {
    let assistant: AssistantMiseEnService
    let etat: EtatMiseEnService

    private var f: FaitsServeur { etat.faitsServeur }

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            EnTeteFiche(icone: "server.rack", titre: "Serveur du coffre",
                        sousTitre: "Étape 4 sur 5 · accès ssh du serveur, relus avant d'être écrits")
            if assistant.besoinClePapier {
                VStack(alignment: .leading, spacing: 8) {
                    Text("Colle ta clé de secours : le dernier essai rouvre la sauvegarde avec elle.")
                        .font(.callout).foregroundStyle(.secondary)
                    SaisieClePapier(assistant: assistant, libelle: "Valider") {}
                }
                .carte()
            }
            accesQuiSeront
            etapesSuivantes
            HStack(spacing: 10) {
                Button { Task { await assistant.appliquerServeur() } } label: { Label("Appliquer", systemImage: "checkmark") }
                    .buttonStyle(BoutonPleinAccent())
                    .disabled(assistant.geste != nil || assistant.aBlanc == nil || assistant.besoinClePapier || !etat.gestePossible)
                    .help("Écrit les accès, refait la sauvegarde, puis rejoue l'essai de la clé papier")
            }
        }
        .contextMenu {
            Button("Relire le passage à blanc", systemImage: "arrow.clockwise") { Task { await assistant.lireABlanc() } }
                .disabled(assistant.geste != nil || !etat.gestePossible)
            Button("Effacer la clé papier de la mémoire", systemImage: "xmark.circle") { assistant.effacerClePapier() }
                .disabled(!assistant.clePapierGardee)
        }
    }

    /// Rien n'est écrit sur le serveur sans être lu d'abord : le passage à blanc du synchroniseur, ligne par ligne.
    @ViewBuilder
    private var accesQuiSeront: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Accès qui seront écrits").font(.caption).foregroundStyle(.secondary)
            if let a = assistant.aBlanc {
                ForEach(a.acces) { x in
                    HStack(alignment: .firstTextBaseline, spacing: 8) {
                        Text(x.op).font(.callout.monospaced().weight(.semibold)).foregroundStyle(couleur(x.op)).frame(width: 14)
                        Text("coffre-\(x.nom)").font(.callout.monospaced())
                        Text(commentaire(x)).font(.callout).foregroundStyle(.secondary)
                        Spacer(minLength: 0)
                    }
                }
                DisclosureGroup("Les lignes (\(a.lignes.count))") {
                    VStack(alignment: .leading, spacing: 3) {
                        ForEach(Array(a.lignes.enumerated()), id: \.offset) { _, l in
                            HStack(alignment: .firstTextBaseline, spacing: 6) {
                                Text(l.op).foregroundStyle(couleur(l.op)).frame(width: 12)
                                Text(l.texte).lineLimit(2).truncationMode(.middle)
                            }
                            .font(.caption.monospaced())
                            .textSelection(.enabled)
                        }
                    }
                    .padding(.top, 4)
                }
                .font(.callout)
            } else if assistant.geste == .aBlanc {
                HStack(spacing: 8) { ProgressView().controlSize(.small); Text("Passage à blanc du synchroniseur…").font(.callout) }
            } else {
                Text("Pas encore lu.").font(.callout).foregroundStyle(.secondary)
            }
        }
        .carte()
    }

    /// Ce qui suit « Appliquer » (maquette) : sauvegarde fraîche, puis dernier essai. Cochés d'après les FAITS.
    private var etapesSuivantes: some View {
        VStack(alignment: .leading, spacing: 8) {
            ligne("Accès appliqués sur le serveur", fait: f.accesAJour, phase: .acces)
            ligne("Sauvegarde refaite après la fondation", fait: f.sauvegardePorteLaChaine && f.bundle?.frais == true, phase: .sauvegarde)
            ligne("Clé papier : dernier essai, sur la chaîne fondée", fait: f.essai.chaine, phase: .essai)
        }
        .carte()
    }

    private func ligne(_ texte: String, fait: Bool, phase: AssistantMiseEnService.PhaseServeur) -> some View {
        HStack(spacing: 8) {
            if assistant.geste == .serveur(phase) {
                ProgressView().controlSize(.small).frame(width: 16)
            } else {
                Image(systemName: fait ? "checkmark.circle.fill" : "circle.dotted")
                    .foregroundStyle(fait ? Color.coffreOk : .secondary).frame(width: 16)
            }
            Text(texte).font(.callout)
            if assistant.geste == .serveur(phase), let debut = assistant.debutGeste { TempsEcoule(debut: debut) }
            Spacer(minLength: 0)
        }
    }

    private func couleur(_ op: String) -> Color {
        switch op {
        case "+": Color.coffreOk
        case "-": Color.coffreAlerte
        default: .secondary
        }
    }

    private func commentaire(_ x: ABlanc.Acces) -> String {
        var s: [String] = []
        if x.moi { s.append("ce Mac") }
        switch x.op {
        case "+": s.append("ajouté")
        case "-": s.append("retiré")
        case "absent": s.append("absent")
        default: s.append("inchangé")
        }
        return s.joined(separator: ", ")
    }
}

// MARK: - Étape 5 : inscription

private struct FicheInscription: View {
    let assistant: AssistantMiseEnService
    let etat: EtatMiseEnService
    @Environment(ModeleApp.self) private var modele
    @State private var nomNeuf = ""
    @State private var copie = false

    private var ecran: EcranAppareils { modele.appareils }
    private var demandes: [DemandeAcces] { ecran.demandes.filter { $0.valide && !assistant.ecartees.contains($0.id) } }

    /// UNE chose à la fois (proposer de basculer et, en même temps, de nommer un appareil en plus d'une commande est
    /// illisible) : une demande à juger, sinon ce Mac à terminer, sinon « prêt ». L'ajout d'un
    /// autre appareil est replié, et n'existe pas tant que ce Mac n'a pas fini.
    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            if !demandes.isEmpty {
                EnTeteFiche(icone: "laptopcomputer.and.iphone", titre: "Un appareil demande l'accès",
                            sousTitre: "Compare le code avec celui qu'il affiche")
                ForEach(demandes) { d in carte(d) }
            } else if let i = assistant.identiteDuMac, i.possible {
                EnTeteFiche(icone: "laptopcomputer", titre: "Terminer sur ce Mac", sousTitre: "Étape 5 sur 5 · un seul clic")
                terminer
            } else {
                EnTeteFiche(icone: "checkmark.circle", titre: "Ce Mac est prêt", sousTitre: "Il n'y a plus rien à régler ici")
                    .contextMenu { retour }
                    .help(assistant.derniereBascule?.preuveApres == nil ? "" : "Vérifié : la nouvelle clé de ce Mac ouvre le coffre")
                DisclosureGroup("Ajouter un autre appareil") { commande.padding(.top, 8) }
                    .font(.callout)
                    .carte()
            }
        }
    }

    /// La bascule d'identité (`identite_du_mac`). La CLI fait la preuve AVANT de déplacer quoi que ce soit ; l'app n'ajoute
    /// aucune confirmation. Ordre réel (PLAN § 9.11-9.12) : avant le RETRAIT de l'appareil qui partageait la clé de ce Mac.
    private var terminer: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("Ce Mac a maintenant sa propre clé. L'app vérifie qu'elle ouvre le coffre, puis l'utilise. L'ancienne est gardée de côté.")
                .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            if assistant.geste == .bascule {
                SuiviGeste(suivi: assistant.suivi, debut: assistant.debutGeste, attente: "Vérification de la nouvelle clé…")
            } else {
                Button { Task { await assistant.basculer() } } label: { Label("Terminer", systemImage: "checkmark") }
                    .buttonStyle(BoutonPleinAccent())
                    .disabled(assistant.geste != nil)
            }
        }
        .carte()
    }

    /// Le retour arrière, au clic droit, tant que l'ancienne clé existe et lit encore l'infra.
    @ViewBuilder
    private var retour: some View {
        if assistant.identiteDuMac?.retourPossible == true {
            Button("Revenir à l'ancienne clé de ce Mac", systemImage: "arrow.uturn.backward") {
                Task { await assistant.retourDeBascule() }
            }
            .disabled(assistant.geste != nil)
        }
    }

    private func carte(_ d: DemandeAcces) -> some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack(alignment: .firstTextBaseline) {
                Text(d.nom ?? "—").font(.headline)
                Text("demande reçue il y a \(duree(d.depuisS)) · valable \(max(0, 15 - d.depuisS / 60)) min")
                    .font(.caption).foregroundStyle(.secondary)
            }
            VStack(alignment: .leading, spacing: 4) {
                Text("Code affiché sur l'appareil").font(.caption).foregroundStyle(.secondary)
                Text(d.codeAffiche ?? "—").font(.system(size: 28, weight: .semibold, design: .monospaced)).textSelection(.enabled)
            }
            VStack(alignment: .leading, spacing: 4) {
                LigneFait(libelle: "Accès", valeur: "complet : perso, infra, serveur · \(Capacites.accordees.count) capacités")
                LigneFait(libelle: "Origine", valeur: d.origine)
            }
            HStack {
                Spacer()
                if assistant.geste == .approbation {
                    SuiviGeste(suivi: assistant.suivi, debut: assistant.debutGeste, attente: "En attente de ton mot de passe…")
                } else {
                    TimelineView(.periodic(from: .now, by: 0.25)) { _ in
                        let reste = ecran.reste(d.id)
                        Button { Task { await assistant.approuver(d.id) } } label: {
                            Label(reste.map { $0 > 0 ? "Approuver (\(Int($0.rounded(.up))))" : "Approuver" } ?? "Approuver",
                                  systemImage: "touchid").monospacedDigit()
                        }
                        .buttonStyle(BoutonPleinAccent())
                        .disabled((reste ?? 1) > 0 || assistant.geste != nil)
                        .help(reste == nil ? "Fenêtre au premier plan pour approuver" : "Compare le code avec celui de l'appareil, puis approuve")
                    }
                }
            }
        }
        .carte()
        .contextMenu {
            Button("Refuser", systemImage: "xmark.circle", role: .destructive) { assistant.ecarter(d.id) }
                .help("Écarte la demande de l'écran ; elle expire seule au bout de 15 minutes")
        }
    }

    /// Pour un autre appareil : la commande à lancer sur lui (il affiche un code, la demande arrive ici).
    @ViewBuilder
    private var commande: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Donne-lui un nom, puis lance la commande sur lui. Il affiche un code et sa demande arrive ici.")
                .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            if let c = ecran.vue?.commandeAjout(nom: nomNeuf) {
                TextField("Nom de l'appareil", text: $nomNeuf).textFieldStyle(.roundedBorder).frame(maxWidth: 260)
                HStack(spacing: 10) {
                    Text(c).font(.callout.monospaced()).textSelection(.enabled).lineLimit(2)
                    Spacer(minLength: 0)
                    Button {
                        // Rien de secret (commande, ancre publique) : le presse-papiers ordinaire.
                        NSPasteboard.general.clearContents()
                        NSPasteboard.general.setString(c, forType: .string)
                        copie = true
                        Task { try? await Task.sleep(for: .seconds(2)); copie = false }
                    } label: { Image(systemName: copie ? "checkmark" : "doc.on.doc") }
                        .buttonStyle(.borderless).help("Copier la commande, à lancer sur l'appareil neuf")
                }
                .padding(.horizontal, 10).padding(.vertical, 8)
                .background(.quaternary.opacity(0.4), in: RoundedRectangle(cornerRadius: 8))
            }
        }
        .task { if ecran.vue == nil { await ecran.rafraichir() } }
    }

    private func duree(_ s: Int) -> String { s < 60 ? "\(s) s" : "\(s / 60) min" }
}

/// Donne à la vue la fenêtre AppKit qui la porte (pour la garde des 3 s : fenêtre clé ET app active).
struct LecteurFenetre: NSViewRepresentable {
    let rendre: (NSWindow?) -> Void

    func makeNSView(context: Context) -> NSView {
        let v = NSView()
        DispatchQueue.main.async { rendre(v.window) }
        return v
    }

    func updateNSView(_ nsView: NSView, context: Context) {
        DispatchQueue.main.async { rendre(nsView.window) }
    }
}
