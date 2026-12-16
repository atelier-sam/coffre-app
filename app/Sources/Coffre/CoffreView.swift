import AppKit
import CoffreNoyau
import SwiftUI

// LA FENÊTRE DU COFFRE, en trois colonnes (thème Graphite, maquette v3.5) : les catégories, la liste, la fiche. Journal,
// Vérifications, Mise en service et Appareils prennent les deux colonnes de droite : ils n'ont pas de liste à côté.
//
// Les matières sont celles de macOS 26 : la barre latérale et la barre d'outils sont du verre posé par le système, et UNE
// seule matière court sous la barre latérale et la liste (fond de fenêtre, `MatiereFenetre`).
//
// La session (docs/SESSION.md) déverrouille le perso : un mot de passe par ouverture. L'infra reste lisible SANS session,
// donc coffre verrouillé la liste montre les services et invite à déverrouiller ; JAMAIS de donnée perso à l'écran verrou
// fermé. Aucun faux état : un squelette au premier chargement, « liste vide » seulement si la CLI en a rendu une.

/// Ce que la barre latérale choisit.
enum Destination: Hashable {
    case accueil
    case categorie(CategorieCoffre)
    case journal, verifications, miseEnService, appareils, chrome
}

struct CoffreView: View {
    @Environment(ModeleApp.self) private var modele

    @State private var destination: Destination? = .accueil
    @State private var selection: CibleFiche?
    @State private var requete = ""
    @FocusState private var rechercheActive: Bool

    @State private var entrees: [EntreeInventaire] = []
    /// Calculé UNE fois par lecture de l'inventaire : chaque frappe ne refait que la comparaison.
    @State private var index = IndexRecherche([])
    @State private var rangement = ListeCoffre.Rangement([])
    @State private var modifs: [String: Date] = [:]
    @State private var charge = false
    @State private var lecture = false
    @State private var relireApres = false
    @State private var erreur: String?

    @State private var ajout = false
    @State private var editionDemandee: String?
    @State private var cleVisee: String?
    @State private var aSupprimer: EntreeInventaire?
    /// L'assistant n'est proposé de lui-même qu'UNE fois par ouverture de la fenêtre.
    @State private var assistantPropose = false
    #if DEBUG
    @Environment(\.scenarioBanc) private var scenario
    @State private var scenarioPose = false
    #endif

    @Environment(\.accessibilityReduceMotion) private var reduire
    @AppStorage(Nouveautes.cle) private var nouveautesVues = ""

    private var session: SessionCoffre { modele.session }

    private var sections: [SectionListe] {
        guard case .categorie(let c)? = destination else { return [] }
        return ListeCoffre.sections(entrees, categorie: c, requete: requete, index: index, modifs: modifs)
    }

    var body: some View {
        // Lu ICI, pas dans la fermeture de l'alerte : c'est cette lecture qui abonne la vue à `@Observable`, donc une
        // confirmation qui arrive pendant que Chrome attend fait bien apparaître l'alerte.
        let confirmation = modele.relais.confirmationRemplacement
        fenetre
            .frame(minWidth: 920, minHeight: 560)
            .tint(Color.coffreAccent)
            .overlay { if nouveautesVues != Nouveautes.version { Nouveautes(allerAChrome: { aller(.chrome) }) { nouveautesVues = Nouveautes.version } } }
            .overlay(alignment: .bottomTrailing) { CapsuleCopie(signal: modele.signalCopie).padding(22) }
            .containerBackground(for: .window) { MatiereFenetre() }
            .alert("Remplacer la valeur existante ?",
                   isPresented: Binding(get: { confirmation != nil }, set: { _ in }), presenting: confirmation) { c in
                Button("Remplacer") { modele.relais.confirmerRemplacement(c.id) }
                Button("Annuler", role: .cancel) { modele.relais.refuserRemplacement(c.id) }
            } message: { c in
                Text("Chrome a une nouvelle valeur pour « \(c.site) » (\(c.identifiant)). L'ancienne reste dans l'historique.")
            }
            .confirmationDialog("Supprimer cette entrée du coffre ?",
                                isPresented: Binding(get: { aSupprimer != nil }, set: { if !$0 { aSupprimer = nil } }),
                                presenting: aSupprimer) { e in
                Button("Supprimer", role: .destructive) { Task { await supprimer(e) } }
                Button("Annuler", role: .cancel) {}
            } message: { e in Text(e.libelle.isEmpty ? e.identifiant : e.libelle) }
            .sheet(isPresented: $ajout) {
                CoffreAddView(genre: destination == .categorie(.codes2FA) ? .code2FA : .site, surAjout: { Task { await relire() } }).environment(modele)
            }
    }

    private var fenetre: some View {
        NavigationSplitView {
            BarreLaterale(destination: $destination, comptes: charge ? ListeCoffre.comptes(entrees) : [:])
                .navigationSplitViewColumnWidth(min: 190, ideal: 210, max: 240)
        } detail: {
            contenu
                .toolbar { barre }
                .toolbar(removing: .title)
                // La matière court jusqu'en haut : seuls les capsules de verre flottent dessus, pas une bande.
                .toolbarBackgroundVisibility(.hidden, for: .windowToolbar)
        }
        .task(id: session.estOuverte) { await relire() }
        .task { await proposerLAssistant() }
        .task {
            // Le journal date la liste : relu toutes les 20 s (sans écriture nouvelle, la relecture ne coûte rien).
            while !Task.isCancelled {
                await relireJournal()
                try? await Task.sleep(for: JournalView.periodeDirect)
            }
        }
        .task { await suivreLesLectures() }
        .task { await modele.chrome.suivre(toutesLes: 60) }
        .task(id: session.estOuverte) { await modele.verifications.suivreLaSession() }
        .onChange(of: destination) { avant, d in
            // De l'Accueil, taper dans la recherche mène à la liste : la requête y va avec.
            if avant != .accueil { requete = "" }
            if case .categorie = d { suivre() }
        }
        .onChange(of: selection) { _, s in
            // Une autre fiche ouverte à la main : la clé visée par l'Accueil ne la concerne plus.
            if let v = cleVisee, let e = entrees.first(where: { $0.id == v }), rangement.cible(de: e) != s { cleVisee = nil }
        }
        .onChange(of: requete) { _, q in
            if destination == .accueil, !q.isEmpty { destination = .categorie(.tous) }
            suivre()
        }
        .modifier(OrdresDeLApp(allerA: aller, ouvrirFiche: ouvrirFiche, ajouter: { ajout = true },
                               relire: { Task { await relire() } }))
    }

    // MARK: - Contenu

    @ViewBuilder private var contenu: some View {
        switch destination {
        case .accueil: AccueilView(entrees: entrees, pret: modele.journal.pret && (charge || erreur != nil), aller: aller).modifier(SousLaBarre()).modifier(VoileFiche())
        case .journal: JournalView(recherche: $requete, entrees: entrees).cascade(0).modifier(SousLaBarre()).modifier(VoileFiche())
        case .verifications: VerificationsView(voirFiche: ouvrirFiche).cascade(0).modifier(SousLaBarre()).modifier(VoileFiche())
        case .miseEnService: MiseEnServiceView()
        case .chrome: ChromeView().cascade(0).modifier(SousLaBarre()).modifier(VoileFiche())
        case .appareils: AppareilsView().cascade(0).modifier(SousLaBarre()).modifier(VoileFiche())
        case .categorie(.codes2FA):
            Codes2FAView(entrees: entrees, requete: requete, gestes: gestes, voirFiche: ouvrirFiche) { ajout = true }
                .task { await modele.codes.suivre() }
                .cascade(0)
                .modifier(SousLaBarre()).modifier(VoileFiche())
        case .categorie, nil:
            HStack(spacing: 0) {
                VStack(spacing: 0) {
                    if charge, let erreur { bandeauErreur(erreur) }
                    ZStack(alignment: .top) { colonneListe.transition(.opacity) }
                        .animation(Mouvement.remplacement, value: charge).modifier(SousLaBarre())
                }
                .frame(width: Mesure.largeurListe)
                // Au verrou, le contenu passe dans le flou et le cadenas se pose dessus (maquette, « Le coffre se verrouille »).
                fiche.transition(reduire ? .opacity : AnyTransition(.blurReplace))
                    .frame(maxWidth: .infinity, maxHeight: .infinity).modifier(SousLaBarre()).modifier(VoileFiche())
                    .animation(.smooth(duration: 0.35), value: session.estOuverte)
            }
        }
    }

    /// Une relecture ou un geste qui échoue ne vide pas la liste : elle reste, l'erreur se dit au-dessus.
    private func bandeauErreur(_ e: String) -> some View {
        Bandeau(icone: "exclamationmark.triangle.fill", couleur: .coffreAlerte) {
            HStack(alignment: .top) {
                Text(e).font(.coffrePetit).textSelection(.enabled)
                Spacer(minLength: 4)
                BoutonIcone(symbole: "xmark", aide: "Fermer", taille: 10) { erreur = nil }
            }
        }
        .padding(8)
    }

    @ViewBuilder private var colonneListe: some View {
        let s = sections
        if !charge, let erreur {
            ContentUnavailableView {
                Label("Coffre illisible", systemImage: "exclamationmark.triangle")
            } description: { Text(erreur) } actions: { Button("Réessayer") { Task { await relire() } } }
        } else if !charge {
            SqueletteListe()
        } else if s.isEmpty {
            listeVide
        } else {
            ColonneListe(sections: s, selection: $selection, verrouille: !session.estOuverte, gestes: gestes)
        }
    }

    @ViewBuilder private var listeVide: some View {
        if !requete.isEmpty {
            ContentUnavailableView.search(text: requete)
        } else if !session.estOuverte {
            // Rien d'inventé : sans session, on ne sait pas ce que la catégorie contient.
            ContentUnavailableView("Verrouillé", systemImage: "lock", description: Text("Déverrouille pour voir ces comptes."))
        } else {
            ContentUnavailableView(destination == .categorie(.aRanger) ? "Tout est rangé" : "Aucune entrée", systemImage: "tray")
        }
    }

    @ViewBuilder private var fiche: some View {
        if let s = selection, case let e = entreesDe(s), !e.isEmpty {
            Fiche(cible: s, entrees: e, editionDemandee: $editionDemandee, cleVisee: cleVisee, gestes: gestes) { Task { await relire() } }
                .id(s)
        } else if !session.estOuverte {
            VueVerrouillee()
        } else {
            Color.clear
        }
    }

    private func entreesDe(_ c: CibleFiche) -> [EntreeInventaire] { rangement.entrees(de: c, dans: entrees) }

    // MARK: - Barre d'outils

    @ToolbarContentBuilder private var barre: some ToolbarContent {
        if rechercheUtile {
            ToolbarItem(placement: .navigation) {
                ChampRecherche(texte: $requete, invite: destination == .journal ? "Rechercher dans le Journal" : "Rechercher",
                               actif: $rechercheActive,
                               valider: { selection = sections.first?.lignes.first?.cible ?? selection },
                               deplacer: { selection = ColonneListe.voisine(de: selection, pas: $0, dans: sections) })
            }
        }
        ToolbarSpacer(.flexible, placement: .primaryAction)
        ToolbarItem(placement: .primaryAction) { BoutonVerrou() }
        ToolbarSpacer(.fixed, placement: .primaryAction)
        ToolbarItem(placement: .primaryAction) {
            Button("Ajouter", systemImage: "plus") { ajout = true }.help("Ajouter au coffre (⌘N)")
        }
    }

    private var rechercheUtile: Bool {
        switch destination {
        case .accueil, .categorie, .journal, nil: true
        default: false
        }
    }

    // MARK: - Gestes

    private var gestes: GestesListe {
        GestesListe(copier: { e in Task { await copier(e) } },
                    copierIdentifiant: { modele.copier($0.identifiant, secret: false) },
                    changer: { e in selection = rangement.cible(de: e); editionDemandee = e.id },
                    supprimer: { aSupprimer = $0 })
    }

    private func copier(_ e: EntreeInventaire) async {
        let c = ControleSecret(e, modele: modele)
        await c.copier()
        if let m = c.erreur { erreur = m }
    }

    private func supprimer(_ e: EntreeInventaire) async {
        switch await modele.client.supprimer(e.cible, id: e.id) {
        case .success: await relire()
        case .failure(let x): erreur = "Échec de la suppression : \(x)"
        }
    }

    private func aller(_ d: Destination) {
        requete = ""
        destination = d
    }

    private func ouvrirFiche(_ id: String) {
        // Pas (encore) dans la liste chargée : on relit, la fiche s'ouvrira au clic suivant.
        guard let e = entrees.first(where: { $0.id == id }) else { Task { await relire() }; return }
        selection = rangement.cible(de: e)
        cleVisee = id
        aller(.categorie(.tous))
    }

    /// La fiche suit la liste : une fiche que la recherche ou la catégorie écarte laisse place à la première ligne, donc,
    /// pendant une recherche, au meilleur résultat. Coffre verrouillé, rien n'est choisi d'office : la fiche invite à ouvrir.
    private func suivre() {
        let cibles = sections.flatMap(\.lignes).map(\.cible)
        if let s = selection, cibles.contains(s) { return }
        selection = session.estOuverte || !requete.isEmpty ? cibles.first : nil
    }

    private func proposerLAssistant() async {
        await modele.miseEnService.relire()
        guard !assistantPropose else { return }
        assistantPropose = true
        if modele.miseEnService.menerALAssistant, destination == .accueil { destination = .miseEnService }
    }

    // MARK: - Lecture

    private func relireJournal() async {
        await modele.journal.relire()
        modifs = Journal.dernieresModifs(modele.journal.evenements ?? [])
    }

    /// Le relevé des lectures est un fichier de ce Mac : sa date se regarde toutes les deux secondes pour rien, et il n'est
    /// relu que s'il a bougé. Une clé demandée par un agent se voit donc aussitôt.
    private func suivreLesLectures() async {
        var vue: Date?
        while !Task.isCancelled {
            let d = modele.dateDesLectures()
            if d != vue || !modele.journal.lecturesLues { vue = d; await modele.journal.relireLectures() }
            try? await Task.sleep(for: .seconds(2))
        }
    }

    private func relire() async {
        // Une demande pendant une lecture n'est pas PERDUE : elle relance une lecture à la fin (la session s'ouvre souvent
        // pendant que la lecture « infra » court encore).
        guard !lecture else { relireApres = true; return }
        lecture = true
        let r = session.estOuverte ? await modele.client.inventaire() : await modele.client.inventaireInfra()
        lecture = false
        defer { if relireApres { relireApres = false; Task { await relire() } } }
        switch r {
        case .success(let l):
            if charge { Task { await relireJournal() } }
            entrees = l
            index = IndexRecherche(l)
            rangement = ListeCoffre.Rangement(l)
            charge = true
            erreur = nil
            suivre()
            #if DEBUG
            poserLaScene()
            #endif
        case .failure(.verrouillee):
            break  // la session vient de se refermer : la tâche relit dès que `estOuverte` bascule
        case .failure(let e):
            erreur = "\(e)"
        }
    }

    #if DEBUG
    /// Captures hors écran : la scène se pose UNE fois, sur la liste complète (session ouverte, aucune relecture en attente).
    private func poserLaScene() {
        if ["ouvert", "fuites"].contains(modele.sceneBanc), !session.estOuverte, session.etat != .ouverture, !scenarioPose {
            Task { await session.ouvrir() }
        }
        guard let s = scenario, !scenarioPose, session.estOuverte || s.verrouille == true, !relireApres else { return }
        scenarioPose = true
        switch s.destination {
        case "accueil": destination = .accueil
        case "journal": destination = .journal
        case "codes": destination = .categorie(.codes2FA)
        case "chrome": destination = .chrome
        case "lectures":
            modele.journal.agentDemande = "voix-presence"
            destination = .journal
        case "depuis-accueil":  // une ligne de l'Accueil cliquée : la fiche de `groupe`
            destination = .accueil
            let id = entrees.first { $0.groupe == s.groupe }?.id
            Task { try? await Task.sleep(for: .seconds(1)); if let id { ouvrirFiche(id) } }
            return
        case "verifications": destination = .verifications
        case "mise-en-service": destination = .miseEnService
        case "appareils": destination = .appareils
        case "services": destination = .categorie(.services)
        case "sites": destination = .categorie(.sites)
        default: destination = .categorie(.tous)
        }
        DispatchQueue.main.async {
            if let q = s.requete { requete = q }
            if let id = s.edition, let e = entrees.first(where: { $0.id == id }) { gestes.changer(e) }
            if s.ajout == true { ajout = true }
            if s.copie == true { modele.montrerCopieAuBanc() }
            if let g = s.groupe, let e = entrees.first(where: { $0.groupe == g }) { selection = rangement.cible(de: e) }
        }
    }
    #endif
}

// MARK: - Barre latérale

/// Les catégories. Des lignes dessinées plutôt qu'une `List` : le système y pose l'aplat bleu de l'accent du Mac, alors que
/// la sélection de l'app est le même voile indigo dans toutes ses colonnes.
private struct BarreLaterale: View {
    @Environment(ModeleApp.self) private var modele
    @Binding var destination: Destination?
    let comptes: [CategorieCoffre: Int]

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 1) {
                ligne("Accueil", "house", .accueil)
                titre("Coffre")
                ForEach(CategorieCoffre.allCases) { c in
                    ligne(c.titre, symbole(c), .categorie(c), compte: comptes[c] ?? 0)
                }
                titre("Suivi")
                ligne("Journal", "clock.arrow.circlepath", .journal, compte: modele.journal.duJour().count, aide: "Changements d'aujourd'hui")
                ligne("Vérifications", "checkmark.shield", .verifications)
                titre("Appareils")
                // L'assistant n'est là que tant qu'il reste une étape (ou qu'on est en train d'en lire la fin).
                if modele.miseEnService.visible || destination == .miseEnService {
                    ligne("Mise en service", "key.horizontal", .miseEnService, compte: modele.miseEnService.restantes,
                          aide: "Étapes qui restent", appel: true)
                }
                ligne("Appareils", "laptopcomputer.and.iphone", .appareils, compte: modele.appareils.enAttente,
                      aide: "Demandes d'accès en attente", appel: true)
                ligne("Chrome", "puzzlepiece.extension", .chrome, compte: modele.chrome.aAjouter ? 1 : 0, aide: "L'extension pour Chrome", appel: true)
            }
            .animation(Mouvement.remplacement, value: modele.miseEnService.visible)
            .padding(.horizontal, 10).padding(.top, 2).padding(.bottom, 10)
        }
        .scrollIndicators(.never)
        .background { MatiereFenetre() }
    }

    private func titre(_ t: String) -> some View {
        Text(t).font(.coffreMini).foregroundStyle(Color.coffreAttenue)
            .padding(.horizontal, 8).padding(.top, 16).padding(.bottom, 3)
            .accessibilityAddTraits(.isHeader)
    }

    /// `appel` : le compteur attend un geste, il se lit en indigo.
    private func ligne(_ nom: String, _ symbole: String, _ d: Destination, compte: Int = 0, aide: String = "", appel: Bool = false) -> some View {
        LigneLaterale(nom: nom, symbole: symbole, compte: compte, appel: appel, choisie: destination == d) { destination = d }
            .help(aide)
    }

    private func symbole(_ c: CategorieCoffre) -> String {
        switch c {
        case .tous: "list.bullet"
        case .sites: "globe"
        case .services: "server.rack"
        case .codes2FA: "lock.rotation"
        case .aRanger: "tray"
        }
    }
}

private struct LigneLaterale: View {
    let nom: String
    let symbole: String
    let compte: Int
    let appel: Bool
    let choisie: Bool
    let action: () -> Void

    @State private var survol = false

    var body: some View {
        Button(action: action) {
            HStack(spacing: 8) {
                Image(systemName: symbole).font(.system(size: 13)).frame(width: 20)
                    .foregroundStyle(choisie ? Color.coffreAccentTexte : Color.coffreAttenue)
                Text(nom).font(.coffreTexte).lineLimit(1)
                Spacer(minLength: 4)
                if compte > 0 {
                    Text("\(compte)").font(.system(size: 11, weight: appel ? .semibold : .regular).monospacedDigit())
                        .foregroundStyle(appel ? Color.coffreAccentTexte : Color.coffreAttenue)
                        .contentTransition(.numericText())
                        .transition(.opacity)
                }
            }
            .animation(Mouvement.remplacement, value: compte)
            .padding(.horizontal, 8).frame(height: 28)
            .background(choisie ? Color.coffreAccent.opacity(0.22) : Color.primary.opacity(survol ? 0.05 : 0),
                        in: RoundedRectangle(cornerRadius: 7, style: .continuous))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .onHover { survol = $0 }
        .accessibilityAddTraits(choisie ? .isSelected : [])
    }
}

// MARK: - Barre d'outils

/// La recherche, dans la barre d'outils au-dessus de la liste. ⌘K et ⌘F y mènent, Entrée ouvre le meilleur résultat, les
/// flèches parcourent la liste sans quitter le champ, Échap vide.
private struct ChampRecherche: View {
    @Binding var texte: String
    let invite: String
    @FocusState.Binding var actif: Bool
    let valider: () -> Void
    let deplacer: (Int) -> Void

    var body: some View {
        HStack(spacing: 6) {
            Image(systemName: "magnifyingglass").foregroundStyle(.secondary)
            TextField(invite, text: $texte).textFieldStyle(.plain).focused($actif)
                .onSubmit(valider)
                .onExitCommand { texte = ""; actif = false }
                .onKeyPress(.downArrow) { deplacer(1); return .handled }
                .onKeyPress(.upArrow) { deplacer(-1); return .handled }
            if texte.isEmpty {
                Text("⌘K").font(.system(size: 11)).foregroundStyle(.tertiary)
            } else {
                Button("Effacer la recherche", systemImage: "xmark.circle.fill") { texte = "" }
                    .labelStyle(.iconOnly).buttonStyle(.plain).foregroundStyle(.secondary)
            }
        }
        .padding(.horizontal, 10)
        .frame(width: Mesure.largeurListe - 40)
        .background {
            Group {
                Button("Rechercher") { actif = true }.keyboardShortcut("k")
                Button("Rechercher") { actif = true }.keyboardShortcut("f")
            }
            .opacity(0).accessibilityHidden(true)
        }
    }
}

/// Le verrou : l'état en un symbole, un clic ouvre ou referme.
private struct BoutonVerrou: View {
    @Environment(ModeleApp.self) private var modele

    var body: some View {
        bouton.contextMenu {
            ChoixDeDuree()
            Divider()
            SettingsLink { Text("Réglages…") }
        }
    }

    @ViewBuilder private var bouton: some View {
        switch modele.session.etat {
        case .ouverte(let o):
            Button("Verrouiller", systemImage: "lock.open") { modele.session.verrouiller(.bouton) }
                .help(o.sansEcheance ? "Ouvert. Cliquer pour verrouiller, clic droit pour la durée."
                    : "Ouvert jusqu'à \(Heure.echeance(o.echeance)). Cliquer pour verrouiller, clic droit pour la durée.")
        case .ouverture:
            ProgressView().controlSize(.small)
        case .verrouillee:
            Button("Déverrouiller", systemImage: "lock.fill") { Task { await modele.session.ouvrir() } }
                .help("Verrouillé. Cliquer pour déverrouiller, clic droit pour la durée.")
        }
    }
}

/// « Verrouiller après » : le même choix sur le cadenas, dans la barre des menus et dans les Réglages.
struct ChoixDeDuree: View {
    @Environment(ModeleApp.self) private var modele

    var body: some View {
        @Bindable var reglages = modele.reglages
        Picker("Verrouiller après", selection: $reglages.duree) {
            ForEach(DureeMaximale.allCases) { Text($0.etiquette).tag($0) }
        }
    }
}

// MARK: - Matières

/// Le fond de la fenêtre : la matière du système, couverte aux trois quarts par le gris Graphite. Le fond d'écran nuance
/// sans colorer (le fond ne doit pas non plus prendre trop de couleur).
struct MatiereFenetre: View {
    var body: some View {
        FlouDuBureau().overlay(Color.coffreFond.opacity(0.62)).ignoresSafeArea()
    }
}

/// Le flou du bureau derrière la fenêtre. La vue AppKit plutôt que `.ultraThinMaterial` : celle-ci devient un aplat dès
/// que la fenêtre passe derrière une autre, et le coffre reste souvent ouvert à côté du travail.
private struct FlouDuBureau: NSViewRepresentable {
    func makeNSView(context: Context) -> NSVisualEffectView {
        let v = NSVisualEffectView()
        v.material = .underWindowBackground
        v.blendingMode = .behindWindow
        v.state = .active
        return v
    }

    func updateNSView(_ nsView: NSVisualEffectView, context: Context) {}
}

/// Ce qui défile s'estompe AVANT la barre d'outils : elle n'a pas de bande opaque, et une ligne passait sinon en clair
/// derrière la capsule de recherche.
struct SousLaBarre: ViewModifier {
    func body(content: Content) -> some View {
        content
            .mask {
                VStack(spacing: 0) {
                    LinearGradient(colors: [.clear, .black], startPoint: .top, endPoint: .bottom).frame(height: 10)
                    Color.black
                }
            }
            // Un point d'écart détache la zone de la barre : sans lui, le système la prolonge dessous.
            .padding(.top, 1)
    }
}

/// La fiche : le même fond, d'un voile plus dense que la liste, et un filet pour la séparer.
struct VoileFiche: ViewModifier {
    func body(content: Content) -> some View {
        content.background {
            Color.coffreFond.opacity(0.45)
                .overlay(alignment: .leading) { Rectangle().fill(Color.coffreFilet.opacity(0.7)).frame(width: 1) }
                .ignoresSafeArea()
        }
    }
}

// MARK: - Ordres venus d'ailleurs

/// Ce que la barre des menus, le Journal, l'écran Appareils ou Chrome demandent à la fenêtre.
private struct OrdresDeLApp: ViewModifier {
    @Environment(ModeleApp.self) private var modele
    let allerA: (Destination) -> Void
    let ouvrirFiche: (String) -> Void
    let ajouter: () -> Void
    let relire: () -> Void

    private func recu(_ n: Notification.Name) -> NotificationCenter.Publisher { NotificationCenter.default.publisher(for: n) }

    func body(content: Content) -> some View {
        content
            .onReceive(recu(.coffreAllerAuJournal)) { _ in allerA(.journal) }
            .onReceive(recu(.coffreAllerALaMiseEnService)) { _ in allerA(.miseEnService) }
            .onReceive(recu(.coffreAllerAuxAppareils)) { _ in allerA(.appareils) }
            .onReceive(recu(.coffreDemandeDeverrouillage)) { _ in allerA(.categorie(.sites)) }
            .onReceive(recu(.coffreOuvrirFiche)) { n in if let id = n.userInfo?["id"] as? String { ouvrirFiche(id) } }
            .onReceive(recu(.coffreDemandeAjout)) { _ in ajouter() }
            .onReceive(recu(.coffreDemandeRelecture)) { _ in relire() }
            .onReceive(recu(NSApplication.didBecomeActiveNotification)) { _ in
                relire()
                Task { await modele.miseEnService.relire() }
            }
    }
}
