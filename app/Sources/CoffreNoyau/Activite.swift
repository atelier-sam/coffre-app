import Foundation

/// Une LECTURE de clé sur ce Mac (`coffre lectures`) : quel projet a demandé quelle entrée, et quand. L'entrée n'est donnée
/// que par son identifiant opaque ; son nom vient de l'inventaire.
public struct LectureCoffre: Decodable, Equatable, Sendable {
    public var ts: String
    public var id: String
    public var projet: String
    public var programme: String
    /// « code » : l'agent a demandé un code 2FA, pas une valeur. Absent des premières lignes du relevé.
    public var geste: String?

    public init(ts: String, id: String, projet: String, programme: String = "", geste: String? = nil) {
        self.geste = geste
        self.ts = ts
        self.id = id
        self.projet = projet
        self.programme = programme
    }

    /// Le couple est parti dans une page de Chrome, après l'accord de l'utilisateur.
    public var estRemplissage: Bool { geste == "remplissage" }

    /// Le projet ; à défaut l'agent (« claude ») ; à défaut un script lancé à la main ou par le Mac.
    public var qui: String { !projet.isEmpty ? projet : !programme.isEmpty ? programme : "script" }
}

/// CE QUI SE PASSE DANS LE COFFRE, pour l'Accueil : lectures et changements mêlés, les projets actifs, les jours. Pur, donc
/// éprouvé (ActiviteTests).
public enum Activite {
    public struct Geste: Identifiable, Equatable, Sendable {
        public enum Genre: Equatable, Sendable {
            /// Le nombre de lectures de la même clé par le même projet, regroupées.
            case lecture(Int)
            case changement(HistoryItem)
        }

        public var id: String
        public var genre: Genre
        public var qui: String
        public var parMoi: Bool
        public var libelle: String
        public var idEntree: String
        public var date: Date
        public var motif: String?
        /// Un code 2FA rendu, plutôt qu'une valeur lue.
        public var code2FA = false
        /// Remplie dans Chrome : c'est l'utilisateur qui se connecte, pas un agent qui lit.
        public var rempli = false

        public var estLecture: Bool { if case .lecture = genre { true } else { false } }
    }

    public struct Projet: Identifiable, Equatable, Sendable {
        public var nom: String
        public var lectures = 0
        public var changements = 0
        public var dernier: Date
        public var id: String { nom }
    }

    public struct Jour: Identifiable, Equatable, Sendable {
        public var date: Date
        public var toi = 0
        public var agents = 0
        public var id: Date { date }
        public var total: Int { toi + agents }
    }

    /// Deux lectures d'une même clé par un même projet à moins de ça l'une de l'autre sont UN geste : un script qui relit son
    /// jeton à chaque appel remplirait la page à lui seul.
    static let regroupement: TimeInterval = 30 * 60

    /// Les gestes, du plus récent au plus ancien. Une lecture dont l'entrée n'est plus dans l'inventaire n'a pas de nom : elle
    /// n'est pas montrée.
    public static func fil(_ evenements: [EvenementJournal], _ lectures: [LectureCoffre], noms: [String: String],
                           limite: Int = .max) -> [Geste] {
        var gestes = evenements.compactMap { e -> Geste? in
            guard let d = Journal.date(e.item.ts) else { return nil }
            return Geste(id: e.id, genre: .changement(e.item), qui: e.item.auteur ?? "", parMoi: e.item.parMoi == true,
                         libelle: e.libelle, idEntree: e.idEntree, date: d, motif: e.item.motif)
        }
        // Reçues de la plus récente à la plus ancienne : le groupe garde l'heure de sa dernière lecture, et son identité
        // vient de la PREMIÈRE, pour qu'une lecture de plus mette la ligne à jour au lieu d'en créer une.
        var ouverts: [String: (place: Int, plusAncienne: Date)] = [:]
        for l in lectures {
            guard let nom = noms[l.id], let d = Journal.date(l.ts) else { continue }
            let cle = l.qui + "\u{1}" + l.id + (l.geste == "code" ? "\u{1}code" : "")
            if let o = ouverts[cle], o.plusAncienne.timeIntervalSince(d) < regroupement, case .lecture(let n) = gestes[o.place].genre {
                gestes[o.place].genre = .lecture(n + 1)
                gestes[o.place].id = cle + l.ts
                ouverts[cle] = (o.place, d)
            } else {
                ouverts[cle] = (gestes.count, d)
                gestes.append(Geste(id: cle + l.ts, genre: .lecture(1), qui: l.qui, parMoi: l.estRemplissage, libelle: nom, idEntree: l.id,
                                    date: d, motif: nil, code2FA: l.geste == "code", rempli: l.estRemplissage))
            }
        }
        return Array(gestes.sorted { $0.date > $1.date }.prefix(limite))
    }

    /// Une ligne du fil À L'ÉCRAN : le geste, et de quoi l'animer proprement.
    public struct Ligne: Identifiable, Equatable, Sendable {
        public var geste: Geste
        /// Combien de fois ce geste est remonté en tête (une clé relue) : il change alors d'identité, voir `defiler`.
        var remontees = 0
        /// Elle vient d'arriver : elle s'allume un instant.
        public var neuve = false
        /// De combien de lignes elle descend en entrant par le haut ; 0 : elle apparaît sur place.
        public var saut = 0
        public var id: String { "\(geste.id)#\(remontees)" }
    }

    /// Au-delà, ce n'est plus une arrivée mais un chargement (le journal enfin lu, le coffre ouvert) : rien ne défile.
    static let arriveesMax = 4

    /// Le fil affiché, puis le fil neuf : un TAPIS qui descend d'un cran. Les lignes gardées ne se croisent jamais. Une clé
    /// relue plus bas ne remonte donc pas à travers les autres : son ancienne ligne s'efface, une neuve entre par le haut.
    public static func defiler(_ avant: [Ligne], vers gestes: [Geste]) -> [Ligne] {
        let places = Dictionary(avant.enumerated().map { ($1.geste.id, $0) }, uniquingKeysWith: { a, _ in a })
        // De bas en haut : une ligne qui passe au-dessus d'une autre, restée devant elle jusque-là, est une remontée.
        var plusHaute = Int.max
        var sortie: [Ligne] = []
        for g in gestes.reversed() {
            guard let i = places[g.id] else { sortie.append(Ligne(geste: g, neuve: true)); continue }
            let remonte = i > plusHaute
            if !remonte { plusHaute = i }
            sortie.append(Ligne(geste: g, remontees: avant[i].remontees + (remonte ? 1 : 0), neuve: remonte))
        }
        sortie.reverse()
        let arrivees = sortie.count(where: \.neuve)
        guard !avant.isEmpty, arrivees <= arriveesMax else { return sortie.map { Ligne(geste: $0.geste, remontees: $0.remontees) } }
        let enTete = sortie.prefix(while: \.neuve).count
        for i in 0..<enTete { sortie[i].saut = enTete }
        return sortie
    }

    /// Les projets des `jours` derniers jours, le plus récemment actif d'abord. Les changements de l'utilisateur n'y sont pas, ni ceux
    /// qui n'ont pas d'auteur (une suppression).
    public static func projets(_ evenements: [EvenementJournal], _ lectures: [LectureCoffre], maintenant: Date = Date(),
                               jours: Int = 7) -> [Projet] {
        let limite = maintenant.addingTimeInterval(-Double(jours) * 86_400)
        var par: [String: Projet] = [:]
        func compter(_ nom: String, _ ts: String, _ champ: WritableKeyPath<Projet, Int>) {
            guard !nom.isEmpty, let d = Journal.date(ts), d >= limite else { return }
            var p = par[nom] ?? Projet(nom: nom, dernier: d)
            p[keyPath: champ] += 1
            p.dernier = max(p.dernier, d)
            par[nom] = p
        }
        for e in evenements where e.item.parMoi != true && !(e.item.auteur ?? "").isEmpty { compter(e.projet, e.item.ts, \.changements) }
        for l in lectures where !l.estRemplissage { compter(l.qui, l.ts, \.lectures) }
        return par.values.sorted { ($0.dernier, $1.nom) > ($1.dernier, $0.nom) }
    }

    /// Les changements des `jours` derniers jours, un élément par jour, le plus ancien d'abord ; un jour calme y est, à zéro.
    public static func parJour(_ evenements: [EvenementJournal], maintenant: Date = Date(), jours: Int = 14,
                               calendrier cal: Calendar = .current) -> [Jour] {
        let aujourdhui = cal.startOfDay(for: maintenant)
        var sortie = (0..<jours).reversed().compactMap { cal.date(byAdding: .day, value: -$0, to: aujourdhui) }.map { Jour(date: $0) }
        for e in evenements {
            guard let d = Journal.date(e.item.ts), let i = sortie.firstIndex(where: { cal.isDate($0.date, inSameDayAs: d) }) else { continue }
            if e.item.parMoi == true { sortie[i].toi += 1 } else { sortie[i].agents += 1 }
        }
        return sortie
    }

    /// Qui lit ces entrées (la fiche, « Utilisé par ») : un projet par ligne, le plus récent d'abord.
    public static func lecteurs(de ids: Set<String>, _ lectures: [LectureCoffre]) -> [Projet] {
        projets([], lectures.filter { ids.contains($0.id) }, jours: 3650)
    }

    /// « à l'instant », « il y a 4 min », puis l'heure, « hier », le jour.
    public static func ilYA(_ d: Date, maintenant: Date = Date(), calendrier: Calendar = .current) -> String {
        let s = maintenant.timeIntervalSince(d)
        if s < 60 { return "à l'instant" }
        if s < 3600 { return "il y a \(Int(s / 60)) min" }
        return Journal.dateCourte(d, maintenant: maintenant, calendrier: calendrier)
    }
}

extension EvenementJournal {
    /// Le projet d'où l'agent a écrit, pour réunir ses lectures et ses changements ; à défaut la signature.
    public var projet: String {
        if let p = item.lieu?.depot, !p.isEmpty { return p }
        return item.auteur ?? ""
    }
}
