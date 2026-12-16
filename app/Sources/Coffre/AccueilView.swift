import Charts
import CoffreNoyau
import SwiftUI

// L'ACCUEIL : ce qui se passe dans le coffre, en direct : un résumé
// de tout ce qui se fait en temps réel.
//
// À gauche, ce qui attend un geste (rien n'attend : rien ne s'affiche), puis le fil : les clés que les agents LISENT et ce qui
// CHANGE, mêlés. À droite, quatorze jours d'activité, les projets de la semaine, l'état du coffre. Chaque ligne mène quelque
// part. Aucune donnée perso coffre verrouillé : l'inventaire et le journal sont alors ceux des services seuls.
struct AccueilView: View {
    let entrees: [EntreeInventaire]
    /// Tout ce que la page montre est lu. Avant, elle tient sa place : le fil, les lectures et les noms arrivent dans le désordre.
    let pret: Bool
    let aller: (Destination) -> Void

    @Environment(ModeleApp.self) private var modele
    @Environment(\.accessibilityReduceMotion) private var reduire
    @AppStorage(BilanFuites.cle) private var bilanFuites = ""

    private static let lignesDuFil = 12

    /// Deux colonnes quand la page les tient ; `ViewThatFits` se trompait, un libellé long suffisait à l'étroite.
    @State private var large = true

    private var journal: JournalEnDirect { modele.journal }

    var body: some View {
        let noms = Dictionary(entrees.map { ($0.id, $0.libelle) }, uniquingKeysWith: { a, _ in a })
        let tout = !pret ? [] : Activite.fil(journal.evenements ?? [], journal.lectures, noms: noms)
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                entete(tout).cascade(0)
                aFaire
                let disposition = large ? AnyLayout(HStackLayout(alignment: .top, spacing: 16)) : AnyLayout(VStackLayout(spacing: 16))
                disposition {
                    fil(Array(tout.prefix(Self.lignesDuFil))).cascade(2)
                    cote.frame(width: large ? 280 : nil)
                }
            }
            // Une ligne « à faire » qui vient ou qui s'en va déplace le reste : elle le fait glisser.
            .animation(Mouvement.remplacement, value: enAttente)
            .padding(24)
            .frame(maxWidth: 1080, alignment: .leading)
            .frame(maxWidth: .infinity, alignment: .leading)
            .task {
                // Les pages « Appareils » et « Mise en service » ne se lisent qu'ouvertes : l'état montré ici se relit lui-même.
                while !Task.isCancelled {
                    await modele.appareils.rafraichir()
                    try? await Task.sleep(for: .seconds(300))
                    await modele.miseEnService.relire()
                }
            }
            .onGeometryChange(for: Bool.self) { $0.size.width >= 760 } action: { large = $0 }
        }
    }

    // MARK: - En-tête

    private func entete(_ tout: [Activite.Geste]) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(Date().formatted(.dateTime.weekday(.wide).day().month(.wide).locale(Locale(identifier: "fr_FR"))).capitalizedPremiere)
                .font(.coffreTitre1)
            // Deux textes, pas un seul qui change : chiffre par chiffre, l'attente et le bilan se lisaient l'un sur l'autre.
            ZStack(alignment: .leading) {
                Text(resume(tout)).contentTransition(.numericText()).animation(Mouvement.remplacement, value: tout.count)
                    .id(pret).transition(.blurReplace)
            }
            .font(.coffreTexte).foregroundStyle(Color.coffreAttenue)
            .animation(Mouvement.remplacement, value: pret)
        }
    }

    /// « 17 changements, dont 15 par des agents. 42 clés lues par 5 projets. »
    private func resume(_ tout: [Activite.Geste]) -> String {
        guard pret else { return "Lecture du journal…" }
        let jour = tout.filter { Calendar.current.isDateInToday($0.date) }
        let changements = jour.filter { !$0.estLecture }
        let agents = changements.filter { !$0.parMoi }.count
        let lues = jour.filter { $0.estLecture && !$0.rempli }
        func n(_ k: Int, _ mot: String) -> String { "\(k) \(mot)\(k > 1 ? "s" : "")" }

        var s = changements.isEmpty ? "Rien n'a changé aujourd'hui" : n(changements.count, "changement")
        if !changements.isEmpty {
            s += agents == 0 ? " par toi" : agents == changements.count ? " par des agents" : ", dont \(agents) par des agents"
        }
        guard !lues.isEmpty else { return s + "." }
        let cles = Set(lues.map(\.idEntree)).count
        return s + ". \(n(cles, "clé")) \(cles > 1 ? "lues" : "lue") par \(n(Set(lues.map(\.qui)).count, "projet"))."
    }

    // MARK: - Ce qui attend un geste

    private struct EnAttente: Equatable {
        var verrouille: Bool, demandes: Int, etapes: Int, fuites: Int, chrome: Bool, aImporter: Int
        var rien: Bool { !verrouille && demandes + etapes + fuites + aImporter == 0 && !chrome }
    }

    private var enAttente: EnAttente {
        EnAttente(verrouille: !modele.session.estOuverte, demandes: modele.appareils.enAttente,
                  etapes: modele.miseEnService.visible ? modele.miseEnService.restantes : 0,
                  fuites: modele.verifications.rapport?.fuites ?? BilanFuites(bilanFuites)?.fuites ?? 0, chrome: modele.chrome.aAjouter,
                  aImporter: modele.verifications.manquants.count)
    }

    @ViewBuilder private var aFaire: some View {
        let a = enAttente
        let (demandes, etapes, fuites) = (a.demandes, a.etapes, a.fuites)
        if !a.rien {
            GroupeChamps {
                if !modele.session.estOuverte {
                    LigneAFaire(symbole: "lock.fill", texte: "Coffre verrouillé : tes comptes n'apparaissent pas", couleur: .coffreAttenue) {
                        Button("Déverrouiller") { Task { await modele.session.ouvrir() } }
                            .buttonStyle(BoutonPleinAccent()).disabled(modele.session.etat == .ouverture)
                    }
                }
                if demandes > 0 {
                    LigneAFaire(symbole: "laptopcomputer.and.iphone",
                                texte: demandes > 1 ? "\(demandes) appareils demandent l'accès" : "Un appareil demande l'accès",
                                couleur: .coffreAttention) { Button("Voir") { aller(.appareils) } }
                }
                if etapes > 0 {
                    LigneAFaire(symbole: "key.horizontal",
                                texte: etapes > 1 ? "Mise en service : \(etapes) étapes restent" : "Mise en service : une étape reste",
                                couleur: .coffreAttention) { Button("Continuer") { aller(.miseEnService) } }
                }
                if fuites > 0 {
                    LigneAFaire(symbole: "shield.lefthalf.filled.slash",
                                texte: fuites > 1 ? "\(fuites) mots de passe ont fuité" : "Un mot de passe a fuité",
                                couleur: .coffreAlerte) { Button("Voir") { aller(.verifications) } }
                }
                if a.aImporter > 0 {
                    LigneAFaire(symbole: "square.and.arrow.down",
                                texte: a.aImporter > 1 ? "\(a.aImporter.formatted()) comptes de Chrome manquent dans Coffre" : "Un compte de Chrome manque dans Coffre",
                                couleur: .coffreAccentTexte) {
                        Button("Voir") { aller(.verifications) }
                        BoutonImport(comptes: modele.verifications.manquants)
                    }
                }
                if a.chrome {
                    LigneAFaire(symbole: "puzzlepiece.extension", texte: "Coffre n'est pas encore dans Chrome", couleur: .coffreAccentTexte) {
                        Button("Ajouter") { aller(.chrome) }
                    }
                }
            }
            .cascade(1)
            .transition(.opacity)
        }
    }

    // MARK: - Le fil

    private func fil(_ gestes: [Activite.Geste]) -> some View {
        // Les durées (« il y a 4 min ») avancent seules.
        TimelineView(.periodic(from: .now, by: 30)) { t in
            GroupeChamps("En direct") {
                if let erreur = journal.erreur {
                    LigneAFaire(symbole: "exclamationmark.triangle.fill", texte: erreur, couleur: .coffreAlerte) {
                        Button("Réessayer") { Task { await journal.relire() } }
                    }
                }
                if pret, gestes.isEmpty, journal.erreur == nil {
                    Text("Aucun geste enregistré").font(.coffreTexte).foregroundStyle(Color.coffreAttenue).padding(12)
                }
                if !pret || !gestes.isEmpty {
                    ZStack(alignment: .top) {
                        if pret {
                            Tapis(gestes: gestes, maintenant: t.date, ouvrir: ouvrir)
                        } else {
                            VStack(spacing: 0) {
                                ForEach(0..<Self.lignesDuFil, id: \.self) { i in
                                    LigneAVenir(rang: i).frame(height: Tapis.hauteur).opacity(1 - Double(i) * 0.065)
                                }
                            }
                            .reflet().transition(.opacity)
                        }
                    }
                    .animation(Mouvement.remplacement, value: pret)
                }
            }
            .overlay(alignment: .topTrailing) {
                HStack(spacing: 4) {
                    PointDirect(ok: journal.erreur == nil)
                    BoutonIcone(symbole: "chevron.right", aide: "Tout le Journal", taille: 11) { aller(.journal) }
                }
                .padding(.trailing, 4).padding(.top, 2)
            }
        }
    }

    private func ouvrir(_ g: Activite.Geste) {
        if case .changement(let i) = g.genre, i.field == "suppression" { return aller(.journal) }
        NotificationCenter.default.post(name: .coffreOuvrirFiche, object: nil, userInfo: ["id": g.idEntree])
    }

    // MARK: - À côté

    private var cote: some View {
        VStack(spacing: 16) {
            QuatorzeJours(jours: Activite.parJour(journal.evenements ?? []), pret: pret).cascade(3)
            projets.cascade(5)
            EtatDuCoffre(bilanFuites: BilanFuites(bilanFuites), aller: aller).cascade(7)
        }
    }

    @ViewBuilder private var projets: some View {
        let p = Activite.projets(journal.evenements ?? [], journal.lectures).prefix(5)
        if !pret {
            GroupeChamps("Projets, 7 jours") {
                ForEach(0..<5, id: \.self) { LigneAVenir(rang: $0, pastille: 20, detail: false).frame(height: 32).reflet() }
            }
        } else if !p.isEmpty {
            GroupeChamps("Projets, 7 jours") {
                ForEach(Array(p.enumerated()), id: \.element.id) { i, projet in
                    LigneCliquable(aide: "Les changements de \(projet.nom)") {
                        journal.agentDemande = projet.nom
                        aller(.journal)
                    } contenu: {
                        TuileCompte(nom: projet.nom, taille: 20, estAgent: true)
                        Text(projet.nom).font(.coffreTexte).lineLimit(1).truncationMode(.middle)
                        Spacer(minLength: 6)
                        Compteur(symbole: "eye", nombre: projet.lectures, aide: "lectures")
                        Compteur(symbole: "square.and.pencil", nombre: projet.changements, aide: "changements")
                    }
                    .cascade(i)
                }
            }
        }
    }
}

// MARK: - Les lignes

private struct LigneAFaire<Geste: View>: View {
    let symbole: String
    let texte: String
    let couleur: Color
    @ViewBuilder let geste: () -> Geste

    var body: some View {
        HStack(spacing: 10) {
            Image(systemName: symbole).font(.system(size: 13)).foregroundStyle(couleur).frame(width: 22)
            Text(texte).font(.coffreTexte).lineLimit(3)
            Spacer(minLength: 8)
            geste().controlSize(.small)
        }
        .padding(.horizontal, 12).padding(.vertical, 8)
    }
}

/// Une ligne qui mène quelque part : survol et appui, comme dans la liste.
private struct LigneCliquable<Contenu: View>: View {
    let aide: String
    let action: () -> Void
    @ViewBuilder let contenu: () -> Contenu

    @State private var survol = false

    var body: some View {
        Button(action: action) {
            HStack(spacing: 8) { contenu() }
                .padding(.horizontal, 12).frame(minHeight: 32)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(Color.coffreAccent.opacity(survol ? 0.07 : 0))
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .onHover { survol = $0 }
        .help(aide)
    }
}

/// Les lignes du fil : un tapis qui descend d'un cran quand un geste arrive (`Activite.defiler`). Les hauteurs sont fixes et le
/// cadre rogne : la ligne neuve sort de sous le titre en poussant les autres, sans jamais passer par-dessus.
private struct Tapis: View {
    let gestes: [Activite.Geste]
    let maintenant: Date
    let ouvrir: (Activite.Geste) -> Void

    @Environment(\.accessibilityReduceMotion) private var reduire
    @State private var lignes: [Activite.Ligne] = []

    static let hauteur: CGFloat = 47

    var body: some View {
        VStack(spacing: 0) {
            ForEach(Array(lignes.enumerated()), id: \.element.id) { i, l in
                LigneGeste(geste: l.geste, maintenant: maintenant, neuve: l.neuve) { ouvrir(l.geste) }
                    .frame(height: Self.hauteur)
                    .overlay(alignment: .bottom) {
                        if l.id != lignes.last?.id { Rectangle().fill(Color.coffreFilet.opacity(0.6)).frame(height: 1) }
                    }
                    .cascade(i, active: !l.neuve)
                    .transition(.asymmetric(insertion: entree(l), removal: AnyTransition.opacity.animation(Mouvement.ralenti(.easeOut(duration: 0.14)))))
            }
        }
        .clipped()
        .onChange(of: gestes, initial: true) { _, g in
            let suite = Activite.defiler(lignes, vers: g)
            withAnimation(suite.contains(where: \.neuve) ? Mouvement.ralenti(.smooth(duration: 0.45)) : nil) { lignes = suite }
        }
    }

    private func entree(_ l: Activite.Ligne) -> AnyTransition {
        reduire || l.saut == 0 ? AnyTransition.opacity : AnyTransition.offset(y: -CGFloat(l.saut) * Self.hauteur)
    }
}

struct LigneGeste: View {
    let geste: Activite.Geste
    let maintenant: Date
    let ouvrir: () -> Void

    @Environment(\.accessibilityReduceMotion) private var reduire
    @State private var survol = false
    /// La lueur d'une ligne qui arrive, ou d'une clé relue : elle dit « c'est ici » puis s'éteint.
    @State private var lueur: Bool

    init(geste: Activite.Geste, maintenant: Date, neuve: Bool = false, ouvrir: @escaping () -> Void) {
        self.geste = geste
        self.maintenant = maintenant
        self.ouvrir = ouvrir
        _lueur = State(initialValue: neuve)
    }

    private var recent: Bool { maintenant.timeIntervalSince(geste.date) < 60 }

    var body: some View {
        Button(action: ouvrir) {
            HStack(spacing: 10) {
                ZStack(alignment: .bottomTrailing) {
                    if geste.parMoi {
                        Image(systemName: "person.fill").font(.system(size: 12)).foregroundStyle(Color.coffreAccentTexte)
                            .frame(width: 26, height: 26)
                            .background(Color.coffreAccent.opacity(0.2), in: RoundedRectangle(cornerRadius: 6, style: .continuous))
                    } else {
                        TuileCompte(nom: geste.qui.isEmpty ? geste.libelle : geste.qui, taille: 26, estAgent: !geste.qui.isEmpty)
                    }
                }
                VStack(alignment: .leading, spacing: 1) {
                    Text(geste.libelle).font(.coffreTexte.weight(.medium)).lineLimit(1).truncationMode(.middle)
                    Text(sous).font(.coffrePetit).foregroundStyle(Color.coffreAttenue).lineLimit(1).help(geste.motif ?? "")
                        .contentTransition(reduire ? .identity : .numericText())
                        .animation(.smooth(duration: 0.3), value: geste.genre)
                }
                Spacer(minLength: 8)
                Image(systemName: symbole).font(.system(size: 11))
                    .foregroundStyle(geste.estLecture ? Color.coffreAttenue.opacity(0.7) : Color.coffreAccentTexte)
                Text(Activite.ilYA(geste.date, maintenant: maintenant)).font(.coffrePetit.monospacedDigit())
                    .foregroundStyle(recent ? Color.coffreOk : Color.coffreAttenue)
                    .frame(width: 78, alignment: .trailing)
            }
            .padding(.horizontal, 12).padding(.vertical, 7)
            .background(Color.coffreAccent.opacity(survol ? 0.07 : 0))
            .background {
                LinearGradient(colors: [Color.coffreAccent.opacity(0.22), Color.coffreAccent.opacity(0.04)],
                               startPoint: .leading, endPoint: .trailing)
                    .opacity(lueur ? 1 : 0)
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .onHover { survol = $0 }
        .onAppear { eteindre() }
        .onChange(of: geste.date) { lueur = true; eteindre() }
    }

    private func eteindre() {
        guard lueur else { return }
        // La lueur se dessine d'abord, pleine ; allumée et éteinte dans le même tour, elle ne se verrait pas.
        Task { withAnimation(Mouvement.ralenti(.easeOut(duration: 1.4).delay(0.6))) { lueur = false } }
    }

    /// Qui a fait quoi, puis pourquoi.
    private var sous: String {
        let qui = geste.parMoi ? "toi" : geste.qui
        switch geste.genre {
        case .lecture(let n) where geste.rempli: return n > 1 ? "\(qui) · rempli dans Chrome, \(n) fois" : "\(qui) · rempli dans Chrome"
        case .lecture(let n) where geste.code2FA: return n > 1 ? "\(qui) · code 2FA, \(n) fois" : "\(qui) · code 2FA"
        case .lecture(let n): return n > 1 ? "\(qui) · lue \(n) fois" : "\(qui) · lue"
        case .changement(let i):
            let fait = i.phrase.prefix(1).lowercased() + i.phrase.dropFirst()
            return [qui, fait, geste.motif ?? ""].filter { !$0.isEmpty }.joined(separator: " · ")
        }
    }

    private var symbole: String {
        guard case .changement(let i) = geste.genre else {
            return geste.rempli ? "rectangle.and.pencil.and.ellipsis" : geste.code2FA ? "lock.rotation" : "eye"
        }
        return switch i.field {
        case "creation": "plus"
        case "suppression": "trash"
        default: "square.and.pencil"
        }
    }
}

private struct Compteur: View {
    let symbole: String
    let nombre: Int
    let aide: String

    var body: some View {
        if nombre > 0 {
            HStack(spacing: 3) {
                Image(systemName: symbole).font(.system(size: 9.5))
                Text("\(nombre)").font(.coffrePetit.monospacedDigit()).contentTransition(.numericText())
            }
            .foregroundStyle(Color.coffreAttenue)
            .help("\(nombre) \(aide)")
        }
    }
}

/// Le direct : un point vert ; rouge si la relecture échoue. FIXE : une onde en boucle (`repeatForever`) emportait aussi sa position,
/// et à chaque ligne arrivée un disque pâle traversait l'en-tête.
private struct PointDirect: View {
    let ok: Bool

    var body: some View {
        Circle().fill(ok ? Color.coffreOk : Color.coffreAlerte).frame(width: 7, height: 7)
            .help(ok ? "En direct" : "La relecture du journal échoue")
    }
}

// MARK: - Quatorze jours

/// Les changements par jour : les agents en indigo, toi en gris. Le survol dit le jour.
private struct QuatorzeJours: View {
    let jours: [Activite.Jour]
    let pret: Bool
    @State private var pointe: Date?
    /// De 0 à 1 : les barres poussent une fois le journal lu, sur une échelle déjà fixée.
    @State private var pousse = 0.0

    private var choisi: Activite.Jour? {
        pointe.flatMap { p in jours.first { Calendar.current.isDate($0.date, inSameDayAs: p) } }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 10) {
                Text(choisi.map { $0.date.formatted(.dateTime.day().month(.abbreviated).locale(Locale(identifier: "fr_FR"))) } ?? "Changements, 14 jours")
                    .font(.coffreMini).foregroundStyle(Color.coffreAttenue)
                Spacer(minLength: 4)
                legende("agents", .coffreAccent, choisi?.agents)
                legende("toi", Color.coffreAttenue.opacity(0.72), choisi?.toi)
            }
            Chart(jours) { j in
                BarMark(x: .value("Jour", j.date, unit: .day), y: .value("Agents", Double(j.agents) * pousse), width: .fixed(11))
                    .foregroundStyle(Color.coffreAccent)
                    .clipShape(RoundedRectangle(cornerRadius: 2))
                    .opacity(estompe(j))
                BarMark(x: .value("Jour", j.date, unit: .day), y: .value("Toi", Double(j.toi) * pousse), width: .fixed(11))
                    .foregroundStyle(Color.coffreAttenue.opacity(0.72))
                    .clipShape(RoundedRectangle(cornerRadius: 2))
                    .opacity(estompe(j))
                    .accessibilityLabel(j.date.formatted(date: .abbreviated, time: .omitted))
                    .accessibilityValue("\(j.agents) par des agents, \(j.toi) par toi")
            }
            .chartYAxis(.hidden)
            .chartYScale(domain: 0...Double(max(1, jours.map { $0.agents + $0.toi }.max() ?? 1)))
            .onChange(of: pret, initial: true) { _, p in
                if p { withAnimation(Mouvement.ralenti(.smooth(duration: 0.7).delay(0.1))) { pousse = 1 } }
            }
            .chartXAxis {
                AxisMarks(values: .stride(by: .day, count: 7)) { _ in
                    AxisValueLabel(format: .dateTime.day().month(.abbreviated).locale(Locale(identifier: "fr_FR")), centered: true)
                        .font(.system(size: 10))
                }
            }
            .chartXSelection(value: $pointe)
            .onContinuousHover { if case .ended = $0 { pointe = nil } }
            .frame(height: 74)
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .modifier(SurfaceGroupe())
    }

    private func estompe(_ j: Activite.Jour) -> Double { choisi == nil || choisi?.id == j.id ? 1 : 0.4 }

    private func legende(_ nom: String, _ couleur: Color, _ nombre: Int?) -> some View {
        HStack(spacing: 4) {
            RoundedRectangle(cornerRadius: 2).fill(couleur).frame(width: 8, height: 8)
            Text(nombre.map { "\($0) \(nom)" } ?? nom).font(.system(size: 11).monospacedDigit()).foregroundStyle(Color.coffreAttenue)
        }
    }
}

// MARK: - L'état du coffre

/// Le dernier contrôle des fuites, gardé d'une ouverture à l'autre (des nombres et une date, jamais une entrée).
struct BilanFuites {
    static let cle = "bilan-fuites"
    let fuites: Int
    let date: Date

    init?(_ s: String) {
        let m = s.split(separator: "|")
        guard m.count == 2, let f = Int(m[0]), let d = Double(m[1]) else { return nil }
        fuites = f
        date = Date(timeIntervalSince1970: d)
    }

    static func texte(fuites: Int) -> String { "\(fuites)|\(Date().timeIntervalSince1970)" }
}

private struct EtatDuCoffre: View {
    let bilanFuites: BilanFuites?
    let aller: (Destination) -> Void

    @Environment(ModeleApp.self) private var modele

    var body: some View {
        let etat = modele.miseEnService.etat
        GroupeChamps("État du coffre") {
            ligne("Serveur", "server.rack", etat.map { $0.hote.joignable ? "répond" : "injoignable" }, bon: etat?.hote.joignable, .appareils)
            // Une ligne attendue tient sa place tant qu'on ne sait pas ; elle ne part que si l'état dit qu'elle n'a pas lieu d'être.
            let bundle = etat.flatMap { $0.etapes.count == 5 && !$0.horsLigne ? $0.faitsServeur.bundle : nil }
            if etat == nil || bundle != nil {
                ligne("Sauvegarde", "externaldrive.badge.checkmark",
                      bundle.map { $0.date.flatMap(Journal.date).map { Activite.ilYA($0) } ?? "aucune" },
                      // Une sauvegarde par nuit : elle est bonne si elle a moins d'un jour et quelques heures. `frais` (elle porte la
                      // toute dernière écriture) serait faux presque toute la journée.
                      bon: bundle.map { $0.present && ($0.ageS ?? .max) < 26 * 3600 }, modele.miseEnService.visible ? .miseEnService : .appareils)
            }
            let vue = modele.appareils.vue
            if vue?.adopte ?? true {
                ligne("Appareils", "laptopcomputer.and.iphone", vue.map { "\($0.appareils.filter(\.actif).count) autorisés" },
                      bon: vue.map { _ in true }, .appareils)
            }
            ligne("Chrome", "puzzlepiece.extension", modele.refusRelais != nil ? "coupé" : modele.chrome.aAjouter ? "à ajouter" : "à l'écoute",
                  bon: modele.refusRelais == nil && !modele.chrome.aAjouter, .chrome)
            ligne("Fuites", "checkmark.shield", bilanFuites.map { $0.fuites == 0 ? "aucune, \(Activite.ilYA($0.date))" : "\($0.fuites) à changer" } ?? "jamais contrôlé",
                  bon: bilanFuites.map { $0.fuites == 0 }, .verifications)
        }
    }

    /// `bon` nil : on ne sait pas, ni vert ni ambre.
    private func ligne(_ nom: String, _ symbole: String, _ valeur: String?, bon: Bool?, _ d: Destination) -> some View {
        LigneCliquable(aide: nom) { aller(d) } contenu: {
            Image(systemName: symbole).font(.system(size: 12)).foregroundStyle(Color.coffreAttenue).frame(width: 20)
            Text(nom).font(.coffreTexte)
            Spacer(minLength: 6)
            ZStack(alignment: .trailing) {
                if let valeur {
                    Text(valeur).font(.coffrePetit).foregroundStyle(Color.coffreAttenue).lineLimit(1).transition(.blurReplace)
                } else {
                    Barre(largeur: 52, hauteur: 6).reflet().transition(.opacity)
                }
            }
            .animation(Mouvement.remplacement, value: valeur)
            Circle().fill(bon.map { $0 ? Color.coffreOk : Color.coffreAttention } ?? Color.coffreAttenue.opacity(0.4)).frame(width: 6, height: 6)
        }
    }
}

private extension String {
    var capitalizedPremiere: String { prefix(1).uppercased() + dropFirst() }
}
