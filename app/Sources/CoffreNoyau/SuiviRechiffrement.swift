import Foundation
import Observation

/// Une ligne `progression <prepare|recu>:<magasin> <faits> <total>` de `rechiffrer.py`. Des NOMBRES seulement. Analyse
/// STRICTE, comme `AvancementFuites` : toute autre ligne de stderr rend nil, jamais un avancement inventé.
public struct AvancementRechiffrement: Equatable, Sendable {
    public enum Phase: String, Sendable { case prepare, recu }
    public let phase: Phase
    public let magasin: String
    public let faits: Int
    public let total: Int

    public static func analyser(_ ligne: String) -> AvancementRechiffrement? {
        let mots = ligne.split(separator: " ", omittingEmptySubsequences: false)
        guard mots.count == 4, mots[0] == "progression" else { return nil }
        let cle = mots[1].split(separator: ":", omittingEmptySubsequences: false)
        guard cle.count == 2, let phase = Phase(rawValue: String(cle[0])),
              ["perso", "infra", "serveur"].contains(String(cle[1])),
              let faits = Int(mots[2]), let total = Int(mots[3]), faits >= 0, faits <= total else { return nil }
        return AvancementRechiffrement(phase: phase, magasin: String(cle[1]), faits: faits, total: total)
    }
}

/// Le rechiffrement EN COURS, quel que soit l'écran qui l'a lancé (assistant, approbation, révocation). Sans progression visible,
/// on a l'impression que ça bloque. Affichage seulement : ce qui est
/// FAIT se lit dans `etat`, jamais ici.
@MainActor
@Observable
public final class SuiviRechiffrement {
    public struct Magasin: Equatable, Sendable, Identifiable {
        public let nom: String
        public internal(set) var prepares = 0
        public internal(set) var recus = 0
        public internal(set) var total: Int
        public var id: String { nom }

        /// Une entrée préparée compte pour moitié, reçue par le serveur pour entière : la barre bouge dès la première.
        public var fraction: Double { total == 0 ? 1 : Double(prepares + recus) / Double(2 * total) }
    }

    /// Dans l'ordre où la CLI les a entamés ; vide hors d'un rechiffrement.
    public private(set) var magasins: [Magasin] = []
    /// Une ligne en retard d'une commande FINIE ne doit pas rallumer la barre.
    @ObservationIgnored private var generation = 0

    public init() {}

    func commencer() -> @Sendable (String) -> Void {
        generation += 1
        magasins = []
        let g = generation
        return { [weak self] ligne in
            guard let a = AvancementRechiffrement.analyser(ligne) else { return }
            Task { @MainActor in self?.appliquer(a, generation: g) }
        }
    }

    func finir() {
        generation += 1
        magasins = []
    }

    /// Monotone : les lignes passent au fil principal par des tâches dont l'ordre n'est pas garanti.
    func appliquer(_ a: AvancementRechiffrement, generation g: Int) {
        guard g == generation else { return }
        let i = magasins.firstIndex { $0.nom == a.magasin } ?? {
            magasins.append(Magasin(nom: a.magasin, total: a.total))
            return magasins.count - 1
        }()
        switch a.phase {
        case .prepare: magasins[i].prepares = max(magasins[i].prepares, a.faits)
        case .recu: magasins[i].recus = max(magasins[i].recus, a.faits)
        }
    }
}
