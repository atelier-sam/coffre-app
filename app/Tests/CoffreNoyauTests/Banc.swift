// Outillage des bancs de CoffreNoyau.
//
// RÈGLE : aucun banc ne lance la vraie CLI, ni l'app construite, ni age-plugin-se — une invite
// réelle ferait taper son mot de passe à l'utilisateur. Tout lancement passe par `Banc.configuration`, qui
// n'accepte QUE la doublure (Doublure/coffre) et un dossier d'état temporaire.

import CryptoKit
import Darwin
import Foundation
@testable import CoffreNoyau

enum Banc {
    static var doublure: URL {
        guard let dossier = Bundle.module.url(forResource: "Doublure", withExtension: nil) else {
            fatalError("ressource Doublure absente du paquet de test")
        }
        return dossier.appendingPathComponent("coffre")
    }

    /// Un dossier d'état neuf, jamais celui de l'utilisateur.
    static func etatTemporaire() -> URL {
        let d = FileManager.default.temporaryDirectory
            .appendingPathComponent("coffre-banc-\(UUID().uuidString)", isDirectory: true)
        try! FileManager.default.createDirectory(at: d, withIntermediateDirectories: true)
        return d
    }

    static func configuration(etat: URL) -> ConfigurationCLI {
        let script = doublure.path
        precondition(script.hasSuffix("/Doublure/coffre"), "un banc ne lance que la doublure")
        precondition(etat.path.contains("coffre-banc-"), "un banc n'utilise qu'un état temporaire")
        var env = ConfigurationCLI.environnementMinimal()
        env["COFFRE_ETAT"] = etat.path
        return ConfigurationCLI(script: script, environnement: env)
    }

    static func lanceur(etat: URL) -> LanceurCLI {
        LanceurCLI(configuration: configuration(etat: etat))
    }

    static func scenario(_ etat: URL, _ contenu: [String: Any]) {
        let d = try! JSONSerialization.data(withJSONObject: contenu)
        try! d.write(to: etat.appendingPathComponent("scenario.json"))
    }

    /// Les appels reçus par la doublure, dans l'ordre.
    static func journal(_ etat: URL) -> [[String: Any]] {
        guard let texte = try? String(contentsOf: etat.appendingPathComponent("journal.jsonl"), encoding: .utf8) else {
            return []
        }
        return texte.split(separator: "\n").compactMap {
            try? JSONSerialization.jsonObject(with: Data($0.utf8)) as? [String: Any]
        }
    }

    static func debuts(_ etat: URL) -> [[String: Any]] {
        guard let texte = try? String(contentsOf: etat.appendingPathComponent("debuts.jsonl"), encoding: .utf8) else {
            return []
        }
        return texte.split(separator: "\n").compactMap {
            try? JSONSerialization.jsonObject(with: Data($0.utf8)) as? [String: Any]
        }
    }

    /// Numéros des descripteurs ouverts chez l'enfant.
    static func fds(_ appel: [String: Any]) -> [Int] {
        ((appel["fds"] as? [[String: Any]]) ?? []).compactMap { $0["fd"] as? Int }
    }

    static func typeFd(_ appel: [String: Any], _ n: Int) -> String? {
        ((appel["fds"] as? [[String: Any]]) ?? []).first { $0["fd"] as? Int == n }?["type"] as? String
    }

    static func sha256(_ d: Data) -> String {
        SHA256.hash(data: d).map { String(format: "%02x", $0) }.joined()
    }
}

/// Horloge de banc : le temps n'avance que quand on le dit. `avancer(declencher: false)` simule une
/// veille (le temps passe, aucune minuterie ne tourne).
@MainActor
final class HorlogeFactice: Horloge {
    private(set) var instant: Date
    private var rendezVous: [RendezVous] = []

    init(_ debut: Date = Date(timeIntervalSince1970: 1_790_000_000)) {
        instant = debut
    }

    func maintenant() -> Date { instant }

    func programmer(a date: Date, _ action: @escaping @MainActor () -> Void) -> ActionProgrammee {
        let r = RendezVous(date: date, action: action)
        rendezVous.append(r)
        return r
    }

    var programmesActifs: Int { rendezVous.filter { !$0.annule }.count }

    func avancer(de s: TimeInterval, declencher: Bool = true) {
        instant = instant.addingTimeInterval(s)
        guard declencher else { return }
        let dus = rendezVous.filter { !$0.annule && $0.date <= instant }
        rendezVous.removeAll { $0.annule || $0.date <= instant }
        for r in dus { r.action() }
    }

    final class RendezVous: ActionProgrammee {
        let date: Date
        let action: @MainActor () -> Void
        var annule = false
        init(date: Date, action: @escaping @MainActor () -> Void) {
            self.date = date
            self.action = action
        }
        func annuler() { annule = true }
    }
}

@MainActor
final class SourceFactice: SourceEvenementsSysteme {
    private var gestionnaire: (@MainActor (EvenementSysteme) -> Void)?
    func demarrer(_ g: @escaping @MainActor (EvenementSysteme) -> Void) { gestionnaire = g }
    func emettre(_ e: EvenementSysteme) { gestionnaire?(e) }
}

struct VerificateurFactice: VerificateurSignature {
    let verdict: VerdictSignature
    func verifier() async -> VerdictSignature { verdict }
}

/// Note chaque effacement : la zone ENTIÈRE était-elle à zéro, et de quelle taille.
final class ObservateurEffacement: @unchecked Sendable {
    private let verrou = NSLock()
    private var _zones: [(taille: Int, toutAZero: Bool)] = []

    var zones: [(taille: Int, toutAZero: Bool)] {
        verrou.lock(); defer { verrou.unlock() }
        return _zones
    }

    var noter: @Sendable (UnsafeRawBufferPointer) -> Void {
        { [self] zone in
            let nul = zone.allSatisfy { $0 == 0 }
            verrou.lock(); _zones.append((zone.count, nul)); verrou.unlock()
        }
    }
}

/// Une session de banc complète : doublure, horloge et événements factices, réglages isolés.
@MainActor
struct BancSession {
    let etat: URL
    let session: SessionCoffre
    let horloge: HorlogeFactice
    let source: SourceFactice
    let observateur: ObservateurEffacement
    let client: ClientCoffre
    let defaults: UserDefaults

    init(verdict: VerdictSignature = .valide, verificateur: VerificateurSignature? = nil,
         scenario: [String: Any]? = nil) {
        etat = Banc.etatTemporaire()
        if let scenario { Banc.scenario(etat, scenario) }
        horloge = HorlogeFactice()
        source = SourceFactice()
        let obs = ObservateurEffacement()
        observateur = obs
        let nomDomaine = "coffre-banc-\(UUID().uuidString)"
        defaults = UserDefaults(suiteName: nomDomaine)!
        defaults.removePersistentDomain(forName: nomDomaine)
        let reglages = ReglagesVerrouillage(defaults: defaults)
        let lanceur = Banc.lanceur(etat: etat)
        session = SessionCoffre(lanceur: lanceur, verificateur: verificateur ?? VerificateurFactice(verdict: verdict),
                                horloge: horloge, evenements: source, reglages: reglages,
                                fabriqueTampon: { () throws(ErreurTampon) in
                                    try TamponVerrouille(capacite: TamponVerrouille.capaciteMateriau,
                                                         observateurEffacement: obs.noter,
                                                         verrouiller: { mlock($0, $1) })
                                })
        client = ClientCoffre(session: session, lanceur: lanceur)
    }

    /// Ouvre et exige que ce soit ouvert (sinon le banc n'éprouverait rien).
    func ouvrir() async throws {
        await session.ouvrir()
        guard session.estOuverte else {
            throw ErreurBanc("la session de banc ne s'est pas ouverte : \(session.dernierRefus ?? "?")")
        }
    }

    var journal: [[String: Any]] { Banc.journal(etat) }
}

struct ErreurBanc: Error, CustomStringConvertible {
    let description: String
    init(_ d: String) { description = d }
}
