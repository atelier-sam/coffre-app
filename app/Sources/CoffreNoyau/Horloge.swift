import Foundation

/// Une action programmée, annulable. Libérée = annulée.
@MainActor
public protocol ActionProgrammee: AnyObject {
    func annuler()
}

/// L'heure et les rendez-vous de la session, injectables pour que chaque déclencheur de
/// verrouillage s'éprouve par sa BASCULE (ouvert → temps qui passe → verrouillé), sans attendre.
@MainActor
public protocol Horloge: AnyObject {
    func maintenant() -> Date
    func programmer(a date: Date, _ action: @escaping @MainActor () -> Void) -> ActionProgrammee
}

/// L'horloge réelle. Minuterie sur l'heure MURALE (`DispatchWallTime`) : une minuterie sur l'horloge
/// monotone ne compte pas le temps de veille, et une session de 8 h ouverte avant une nuit de veille
/// se réveillerait avec 8 h devant elle. (La session revérifie aussi l'échéance au réveil et avant
/// chaque commande : la minuterie n'est pas la seule garde.)
@MainActor
public final class HorlogeSysteme: Horloge {
    public init() {}

    public func maintenant() -> Date { Date() }

    public func programmer(a date: Date, _ action: @escaping @MainActor () -> Void) -> ActionProgrammee {
        MinuterieMurale(date: date, action: action)
    }
}

@MainActor
private final class MinuterieMurale: ActionProgrammee {
    private var source: DispatchSourceTimer?

    init(date: Date, action: @escaping @MainActor () -> Void) {
        let s = DispatchSource.makeTimerSource(queue: .main)
        let delai = max(0, date.timeIntervalSinceNow)
        s.schedule(wallDeadline: .now() + delai, leeway: .seconds(1))
        s.setEventHandler {
            MainActor.assumeIsolated { action() }
        }
        s.resume()
        source = s
    }

    func annuler() {
        source?.cancel()
        source = nil
    }

    // `deinit` n'est pas isolé : la source elle-même s'annule quand elle est libérée ; on ne garde
    // aucune référence forte vers l'action au-delà de la source.
}
