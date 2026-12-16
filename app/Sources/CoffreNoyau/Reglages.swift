import Foundation
import Observation

/// Durée maximale d'une session ouverte (SESSION.md § 3, défaut 8 h). « Jamais » est un CHOIX : le Mac est alors la seule serrure.
/// Sa valeur n'est pas 0 : c'est ce que `UserDefaults` rend pour une clé absente.
public enum DureeMaximale: Int, CaseIterable, Identifiable, Sendable {
    case quinzeMinutes = 900
    case uneHeure = 3600
    case quatreHeures = 14_400
    case huitHeures = 28_800
    case vingtQuatreHeures = 86_400
    case jamais = -1

    public static let parDefaut: DureeMaximale = .huitHeures

    public var id: Int { rawValue }

    /// L'heure de fermeture d'une session ouverte à `depuis`.
    public func echeance(depuis: Date) -> Date {
        self == .jamais ? .distantFuture : depuis.addingTimeInterval(TimeInterval(rawValue))
    }

    /// Étiquette du sélecteur (maquette : « 15 min · 1 h · 4 h · 8 h · 24 h · Jamais »).
    public var etiquette: String {
        switch self {
        case .quinzeMinutes: "15 min"
        case .uneHeure: "1 h"
        case .quatreHeures: "4 h"
        case .huitHeures: "8 h"
        case .vingtQuatreHeures: "24 h"
        case .jamais: "Jamais"
        }
    }

    /// En toutes lettres (« Ouvert ensuite 8 heures »).
    public var enLettres: String {
        switch self {
        case .quinzeMinutes: "15 minutes"
        case .uneHeure: "1 heure"
        case .quatreHeures: "4 heures"
        case .huitHeures: "8 heures"
        case .vingtQuatreHeures: "24 heures"
        case .jamais: "jusqu'à la fermeture de Coffre"
        }
    }
}

/// Les réglages du verrouillage. Ce sont des PRÉFÉRENCES, pas des secrets : `UserDefaults`.
/// Une valeur illisible (domaine modifié à la main) retombe sur le défaut, jamais sur « jamais ».
@MainActor
@Observable
public final class ReglagesVerrouillage {
    public static let cleDuree = "verrouillage.dureeMaximale"
    public static let cleVeille = "verrouillage.miseEnVeille"
    public static let cleEcran = "verrouillage.ecranVerrouille"

    public var duree: DureeMaximale {
        didSet {
            defaults.set(duree.rawValue, forKey: Self.cleDuree)
            surChangementDuree?()
        }
    }

    public var verrouillerEnVeille: Bool {
        didSet { defaults.set(verrouillerEnVeille, forKey: Self.cleVeille) }
    }

    public var verrouillerEcranVerrouille: Bool {
        didSet { defaults.set(verrouillerEcranVerrouille, forKey: Self.cleEcran) }
    }

    /// La session s'y abonne : raccourcir la durée d'une session déjà ouverte la raccourcit.
    @ObservationIgnored var surChangementDuree: (@MainActor () -> Void)?
    @ObservationIgnored private let defaults: UserDefaults

    public init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
        duree = DureeMaximale(rawValue: defaults.integer(forKey: Self.cleDuree)) ?? .parDefaut
        verrouillerEnVeille = defaults.object(forKey: Self.cleVeille) as? Bool ?? true
        verrouillerEcranVerrouille = defaults.object(forKey: Self.cleEcran) as? Bool ?? true
    }
}
