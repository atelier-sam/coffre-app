import AppKit
import Foundation

/// Ce qui, dans la vie du Mac, peut verrouiller la session (SESSION.md § 3).
public enum EvenementSysteme: Equatable, Sendable {
    /// Le Mac va se mettre en veille (verrouille si le réglage est actif, oui par défaut).
    case miseEnVeille
    /// Le Mac se réveille : l'échéance est revérifiée (une minuterie ne tourne pas pendant la veille).
    case reveil
    /// L'écran vient d'être verrouillé (verrouille si le réglage est actif, oui par défaut).
    case ecranVerrouille
    /// La session macOS se ferme (déconnexion, extinction) ou passe à un autre utilisateur :
    /// verrouille TOUJOURS.
    case sessionMacOS
    /// L'application se termine : verrouille TOUJOURS (le tampon est effacé avant la sortie).
    case finApplication
}

/// Source des événements système, injectable.
@MainActor
public protocol SourceEvenementsSysteme: AnyObject {
    func demarrer(_ gestionnaire: @escaping @MainActor (EvenementSysteme) -> Void)
}

/// Les vraies notifications de macOS. Les trois centres sont injectables : un banc poste les VRAIS
/// noms sur des centres privés, ce qui éprouve la correspondance nom → événement sans diffuser une
/// fausse « écran verrouillé » à toutes les applications du Mac.
@MainActor
public final class SourceEvenementsMac: SourceEvenementsSysteme {
    /// Nom de la notification distribuée que la fenêtre de connexion émet au verrouillage de l'écran.
    public static let ecranVerrouilleNom = Notification.Name("com.apple.screenIsLocked")

    private let espaceTravail: NotificationCenter
    private let distribue: NotificationCenter
    private let application: NotificationCenter
    private var jetons: [(NotificationCenter, NSObjectProtocol)] = []

    public init(espaceTravail: NotificationCenter = NSWorkspace.shared.notificationCenter,
                distribue: NotificationCenter = DistributedNotificationCenter.default(),
                application: NotificationCenter = .default) {
        self.espaceTravail = espaceTravail
        self.distribue = distribue
        self.application = application
    }

    /// Correspondance nom → événement, lue par la source ET par le banc (une seule table).
    public static let correspondances: [(centre: Centre, nom: Notification.Name, evenement: EvenementSysteme)] = [
        (.espaceTravail, NSWorkspace.willSleepNotification, .miseEnVeille),
        (.espaceTravail, NSWorkspace.didWakeNotification, .reveil),
        (.espaceTravail, NSWorkspace.willPowerOffNotification, .sessionMacOS),
        (.espaceTravail, NSWorkspace.sessionDidResignActiveNotification, .sessionMacOS),
        (.distribue, ecranVerrouilleNom, .ecranVerrouille),
        (.application, NSApplication.willTerminateNotification, .finApplication),
    ]

    public enum Centre: Sendable { case espaceTravail, distribue, application }

    public func demarrer(_ gestionnaire: @escaping @MainActor (EvenementSysteme) -> Void) {
        arreter()
        for (centre, nom, evenement) in Self.correspondances {
            let c: NotificationCenter
            switch centre {
            case .espaceTravail: c = espaceTravail
            case .distribue: c = distribue
            case .application: c = application
            }
            let jeton = c.addObserver(forName: nom, object: nil, queue: .main) { _ in
                MainActor.assumeIsolated { gestionnaire(evenement) }
            }
            jetons.append((c, jeton))
        }
    }

    public func arreter() {
        for (c, j) in jetons { c.removeObserver(j) }
        jetons.removeAll()
    }
}
