import Foundation

/// Ce que la page Journal calcule de ses événements, sans vue : le filtre, le regroupement par jour,
/// les libellés de date. Pur, donc éprouvé (JournalTests).
public enum Journal {
    public enum Filtre: String, CaseIterable, Identifiable, Sendable {
        case tout = "Tout"
        case agents = "Agents"
        /// Le propriétaire du coffre : `par_moi` (la CLI), jamais un nom.
        case moi = "Toi"
        /// Qui a demandé quelle clé : un autre relevé (`Activite`), dans la même page.
        case lectures = "Lectures"
        public var id: String { rawValue }
    }

    public struct Jour: Equatable, Sendable {
        public var titre: String
        public var evenements: [EvenementJournal]
    }

    /// « Agents » : tout ce qui n'est pas de l'utilisateur ET dont l'auteur est connu (une suppression n'a pas
    /// d'auteur). La recherche porte sur le compte, l'identifiant, l'auteur, le motif et l'action ;
    /// chaque mot tapé doit commencer un mot de l'événement.
    public static func filtrer(_ es: [EvenementJournal], filtre: Filtre, recherche: String) -> [EvenementJournal] {
        let mots = Recherche.mots(of: [recherche])
        return es.filter { e in
            switch filtre {
            case .tout: break
            case .lectures: return false
            case .agents: if e.item.parMoi == true || (e.item.auteur ?? "").isEmpty { return false }
            case .moi: if e.item.parMoi != true { return false }
            }
            guard !mots.isEmpty else { return true }
            let texte = Recherche.mots(of: [e.libelle, e.identifiant, e.item.auteur ?? "", e.item.motif ?? "",
                                            e.item.phrase])
            return mots.allSatisfy { m in texte.contains { $0.hasPrefix(m) } }
        }
    }

    /// Regroupe par jour LOCAL, dans l'ordre reçu (du plus récent au plus ancien).
    public static func parJour(_ es: [EvenementJournal], maintenant: Date = Date(),
                               calendrier: Calendar = .current) -> [Jour] {
        var sortie: [Jour] = []
        for e in es {
            let t = titreJour(e.item.ts, maintenant: maintenant, calendrier: calendrier)
            if sortie.last?.titre == t {
                sortie[sortie.count - 1].evenements.append(e)
            } else {
                sortie.append(Jour(titre: t, evenements: [e]))
            }
        }
        return sortie
    }

    /// « Aujourd'hui », « Hier », « Lundi 24 novembre » (l'année au-delà de l'année en cours).
    public static func titreJour(_ iso: String, maintenant: Date = Date(), calendrier cal: Calendar = .current) -> String {
        guard let d = date(iso) else { return "Date inconnue" }
        if cal.isDate(d, inSameDayAs: maintenant) { return "Aujourd'hui" }
        if let hier = cal.date(byAdding: .day, value: -1, to: maintenant), cal.isDate(d, inSameDayAs: hier) { return "Hier" }
        let f = DateFormatter()
        f.locale = Locale(identifier: "fr_FR")
        f.calendar = cal
        f.timeZone = cal.timeZone
        f.setLocalizedDateFormatFromTemplate(cal.isDate(d, equalTo: maintenant, toGranularity: .year) ? "EEEEdMMMM" : "EEEEdMMMMy")
        let s = f.string(from: d)
        return s.prefix(1).uppercased() + s.dropFirst()
    }

    /// « 14:32 » (heure locale).
    public static func heure(_ iso: String, calendrier cal: Calendar = .current) -> String {
        guard let d = date(iso) else { return "" }
        let f = DateFormatter()
        f.locale = Locale(identifier: "fr_FR")
        f.timeZone = cal.timeZone
        f.dateFormat = "HH:mm"
        return f.string(from: d)
    }

    /// Les dates du coffre : ISO 8601, avec ou sans fractions de seconde, en Z ou avec décalage.
    public static func date(_ iso: String) -> Date? {
        let f = ISO8601DateFormatter()
        if let d = f.date(from: iso) { return d }
        f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return f.date(from: iso)
    }

    /// Les modifications d'UN agent, par son nom exact (« claude/halo » ne prend pas « claude/nord », ce que
    /// la recherche par mots ferait dès qu'un motif cite le projet), ou par son projet. nil : tout.
    public static func deLAgent(_ es: [EvenementJournal], _ auteur: String?) -> [EvenementJournal] {
        guard let auteur else { return es }
        return es.filter { $0.item.parMoi != true && ($0.item.auteur == auteur || $0.projet == auteur) }
    }
}
