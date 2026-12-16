import Foundation
import Observation

/// LE journal du coffre tenu à jour pour toute l'app : l'accueil (dernières modifications, agents de la
/// semaine, compteur de la barre latérale) et la page Journal lisent LA MÊME liste — une seule lecture
/// de la CLI pour tous, jamais deux vues qui se contredisent.
///
/// « En direct » : chaque vue qui le montre demande `relire()` à son rythme ; deux demandes simultanées
/// n'en font qu'une (la seconde attend la première). Une relecture sans écriture nouvelle ne coûte
/// presque rien (cache par commit côté CLI, journal.py).
@MainActor @Observable
public final class JournalEnDirect {
    public private(set) var evenements: [EvenementJournal]?
    public private(set) var erreur: String?
    public private(set) var relu: Date?
    public private(set) var lecture = false
    /// L'agent dont l'accueil a demandé les modifications (« Ses modifications ») : la page Journal le
    /// prend en filtre en s'ouvrant, puis le remet à nil.
    public var agentDemande: String?
    /// Qui lit quoi sur ce Mac (`coffre lectures`), de la plus récente à la plus ancienne.
    public private(set) var lectures: [LectureCoffre] = []
    /// Le relevé des lectures a été demandé au moins une fois, réussi ou non.
    public private(set) var lecturesLues = false
    /// Les deux moitiés du fil sont là : montrées l'une après l'autre, la seconde pousserait la première.
    public var pret: Bool { (evenements != nil || erreur != nil) && lecturesLues }

    @ObservationIgnored private let lire: () async -> Result<[EvenementJournal], ErreurCommande>
    @ObservationIgnored private let lireLectures: () async -> Result<[LectureCoffre], ErreurCommande>
    @ObservationIgnored private var enCours: Task<Void, Never>?

    public init(lire: @escaping () async -> Result<[EvenementJournal], ErreurCommande>,
                lireLectures: @escaping () async -> Result<[LectureCoffre], ErreurCommande> = { .success([]) }) {
        self.lire = lire
        self.lireLectures = lireLectures
    }

    public convenience init(client: ClientCoffre) {
        self.init(lire: { await client.journal() }, lireLectures: { await client.lectures() })
    }

    /// Relit les lectures. Un échec garde les dernières connues, sans bruit : c'est un confort, l'état du journal se dit ailleurs.
    public func relireLectures() async {
        if case .success(let l) = await lireLectures(), l != lectures { lectures = l }
        if !lecturesLues { lecturesLues = true }
    }

    /// Relit le journal ; une relecture déjà en cours est rejointe, pas doublée.
    public func relire() async {
        if let enCours { return await enCours.value }
        let t = Task { @MainActor in
            lecture = true
            switch await lire() {
            case .success(let j):
                // Un rechiffrement réécrit chaque secret sans rien changer : hors du journal (voir `estRechiffrement`).
                evenements = j.filter { !$0.item.estRechiffrement }
                erreur = nil
                relu = Date()
            case .failure(let e):
                erreur = e.description
            }
            lecture = false
        }
        enCours = t
        await t.value
        enCours = nil
    }

    /// Les modifications du jour (heure locale) : le compteur de la barre latérale.
    public func duJour(maintenant: Date = Date(), calendrier: Calendar = .current) -> [EvenementJournal] {
        (evenements ?? []).filter { e in
            Journal.date(e.item.ts).map { calendrier.isDate($0, inSameDayAs: maintenant) } ?? false
        }
    }

    /// Les agents des 7 derniers jours, du plus récent au plus ancien : auteur, nombre, dernier événement.
    public func agentsRecents(maintenant: Date = Date(), jours: Int = 7) -> [Journal.AgentRecent] {
        Journal.agentsRecents(evenements ?? [], maintenant: maintenant, jours: jours)
    }
}

extension Journal {
    public struct AgentRecent: Equatable, Sendable, Identifiable {
        public var auteur: String
        public var nombre: Int
        public var dernier: EvenementJournal
        public var id: String { auteur }
    }

    /// Regroupe par auteur (agents seulement : ni l'utilisateur, ni auteur inconnu) sur les `jours` derniers jours,
    /// dans l'ordre de leur dernière modification. Pur.
    public static func agentsRecents(_ es: [EvenementJournal], maintenant: Date, jours: Int) -> [AgentRecent] {
        let limite = maintenant.addingTimeInterval(-Double(jours) * 86_400)
        var ordre: [String] = []
        var par: [String: AgentRecent] = [:]
        for e in es {
            guard e.item.parMoi != true, let a = e.item.auteur, !a.isEmpty,
                  let d = date(e.item.ts), d >= limite else { continue }
            if var r = par[a] {
                r.nombre += 1
                par[a] = r
            } else {
                par[a] = AgentRecent(auteur: a, nombre: 1, dernier: e)  // reçu du plus récent au plus ancien
                ordre.append(a)
            }
        }
        return ordre.compactMap { par[$0] }
    }
}
