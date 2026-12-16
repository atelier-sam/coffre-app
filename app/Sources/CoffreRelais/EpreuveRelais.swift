import Foundation

/// L'épreuve du pair que construire.sh joue sur les binaires SIGNÉS : l'app écoute une socket
/// TEMPORAIRE avec la VRAIE vérification, ne sert que `epreuve-pair` (« pair accepté », rien d'autre),
/// écrit chaque verdict sur sa sortie, et s'arrête après `connexions` issues ou `secondes`.
///
/// Rien n'y est servi : pas de session, pas de CLI, pas de coffre. L'état RÉEL est refusé (l'épreuve ne
/// prend jamais la socket de l'app de l'utilisateur).
public enum EpreuveRelais {
    public static let refusMode = "mode épreuve : rien n'est servi"

    public struct Arguments: Equatable, Sendable {
        public let etat: URL
        public let connexions: Int
        public let secondes: Int
    }

    public static func lire(_ args: [String]) -> Arguments? {
        guard let etat = args.first, !etat.hasPrefix("-") else { return nil }
        var connexions = 1
        var secondes = 30
        var i = 1
        while i + 1 < args.count {
            switch args[i] {
            case "--connexions": connexions = Int(args[i + 1]) ?? -1
            case "--secondes": secondes = Int(args[i + 1]) ?? -1
            default: return nil
            }
            i += 2
        }
        guard i == args.count, (1...16).contains(connexions), (1...600).contains(secondes) else { return nil }
        return Arguments(etat: URL(fileURLWithPath: etat, isDirectory: true), connexions: connexions, secondes: secondes)
    }

    /// Rend 0 si `connexions` issues ont été vues dans le délai, 3 sinon, 2 sur un usage refusé.
    public static func servir(_ a: Arguments, verificateur: VerificateurPair,
                              ecrire: @escaping @Sendable (String) -> Void) -> Int32 {
        if cheminReel(a.etat) == cheminReel(CheminsRelais.etatParDefaut()) {
            ecrire("refus : l'épreuve ne prend jamais l'état réel (\(a.etat.path))")
            return 2
        }
        let fini = DispatchSemaphore(value: 0)
        let compte = Compteur()
        let serveur = ServeurRelais(
            etat: a.etat, verificateur: verificateur, journal: JournalEcrit(ecrire: ecrire),
            surIssue: { issue in
                switch issue {
                case .refusee(let m): ecrire("VERDICT refusé — \(m)")
                case .illisible(let e): ecrire("VERDICT illisible — \(e)")
                case .servie(let action, let ok): ecrire("VERDICT servi action=\(action.rawValue) ok=\(ok)")
                }
                if compte.incrementer() >= a.connexions { fini.signal() }
            },
            traitement: { q in q == .epreuvePair ? .epreuve : .erreur(refusMode) })
        do {
            try serveur.demarrer()
        } catch {
            ecrire("refus : \(error)")
            return 2
        }
        ecrire("écoute \(serveur.cheminSocket.path)")
        let r = fini.wait(timeout: .now() + .seconds(a.secondes))
        serveur.arreter()
        return r == .success ? 0 : 3
    }
}

private final class Compteur: @unchecked Sendable {
    private let verrou = NSLock()
    private var n = 0
    func incrementer() -> Int {
        verrou.lock(); defer { verrou.unlock() }
        n += 1
        return n
    }
}

/// Un journal qui écrit ses lignes (l'épreuve les montre ; aucune ne porte de contenu).
public struct JournalEcrit: JournalRelais {
    let ecrire: @Sendable (String) -> Void
    public init(ecrire: @escaping @Sendable (String) -> Void) { self.ecrire = ecrire }
    public func noter(_ ligne: LigneJournal) { ecrire(ligne.texte) }
}
