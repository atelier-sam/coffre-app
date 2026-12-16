import Foundation

/// Les capacités du registre (FORMAT § 11.3), ensemble FERMÉ, dans l'ordre de la CLI (`registre.CAPACITES`).
public enum Capacites {
    public static let toutes = ["autoriser", "ecrire:infra", "ecrire:perso", "ecrire:serveur", "journal",
                                "lire:infra", "lire:perso", "lire:serveur"]

    /// L'ordre de l'ÉCRAN : une ligne par magasin, lire à gauche et écrire à droite, puis le reste. Même
    /// ensemble que `toutes` (un banc le vérifie), seul l'ordre change.
    public static let affichage = ["lire:infra", "ecrire:infra", "lire:serveur", "ecrire:serveur",
                                   "lire:perso", "ecrire:perso", "journal", "autoriser"]

    /// Ce que l'approbation ACCORDE (tout agent autorisé a accès au
    /// coffre : il n'y a qu'un seul coffre) : toutes les capacités du registre SANS `autoriser`, qui reste à l'autorité
    /// de l'utilisateur. Même ensemble que `CAPACITES_APPROBATION` (cli/coffre_cli/registre.py) : un banc lit ce fichier et compare.
    /// Ordre de la CLI, pas de l'écran : c'est ce qui voyage sur la ligne de commande et dans la signature.
    public static let accordees = ["ecrire:infra", "ecrire:perso", "ecrire:serveur", "journal", "lire:infra",
                                   "lire:perso", "lire:serveur"]

    /// Ce que l'utilisateur lit pour une capacité : le geste, pas le nom technique (liste des appareils).
    public static func libelle(_ c: String) -> String {
        switch c {
        case "lire:infra": "Lire l'infra (secrets des agents)"
        case "ecrire:infra": "Écrire dans l'infra"
        case "lire:serveur": "Lire le serveur"
        case "ecrire:serveur": "Écrire dans le serveur"
        case "lire:perso": "Lire le coffre privé"
        case "ecrire:perso": "Écrire dans le coffre privé"
        case "journal": "Lire le journal du service"
        case "autoriser": "Préparer des autorisations"
        default: c
        }
    }

    /// `liste` dans l'ordre de l'écran ; une capacité inconnue (registre plus récent que l'app) reste, à la fin.
    public static func ordonner(_ liste: [String]) -> [String] {
        affichage.filter(liste.contains) + liste.filter { !affichage.contains($0) }
    }
}

/// `coffre appareils --json` (API § 7.6).
public struct VueAppareils: Decodable, Equatable, Sendable {
    public struct Autorite: Decodable, Equatable, Sendable {
        public let nom: String
        /// `"*"`, ou les types de transition admis, joints par « , ».
        public let portee: String

        enum Cles: String, CodingKey { case nom, portee }

        public init(nom: String, portee: String) {
            self.nom = nom
            self.portee = portee
        }

        public init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: Cles.self)
            nom = try c.decode(String.self, forKey: .nom)
            if let p = try? c.decode(String.self, forKey: .portee) {
                portee = p
            } else {
                portee = try c.decode([String].self, forKey: .portee).joined(separator: ", ")
            }
        }
    }

    public struct Appareil: Decodable, Equatable, Sendable, Identifiable {
        public let nom: String
        public let actif: Bool
        public let capacites: [String]
        public var id: String { nom }
    }

    public struct Compteur: Decodable, Equatable, Sendable {
        public let faits: Int
        public let total: Int
    }

    public let adopte: Bool
    /// Sans chaîne adoptée : ce que la CLI dit de faire.
    public let message: String?
    public let transition: Int?
    /// L'ancre groupée des autorités ÉPINGLÉES (celle de la commande à coller).
    public let ancre: String?
    public let autorites: [Autorite]
    public let appareils: [Appareil]
    /// magasin → compteur, `nil` quand cet appareil ne suit pas le temps R de ce magasin.
    public let rechiffrement: [String: Compteur?]

    enum Cles: String, CodingKey { case adopte, message, transition, ancre, autorites, appareils, rechiffrement }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: Cles.self)
        adopte = try c.decode(Bool.self, forKey: .adopte)
        message = try c.decodeIfPresent(String.self, forKey: .message)
        transition = try c.decodeIfPresent(Int.self, forKey: .transition)
        ancre = try c.decodeIfPresent(String.self, forKey: .ancre)
        autorites = try c.decodeIfPresent([Autorite].self, forKey: .autorites) ?? []
        appareils = try c.decodeIfPresent([Appareil].self, forKey: .appareils) ?? []
        rechiffrement = try c.decodeIfPresent([String: Compteur?].self, forKey: .rechiffrement) ?? [:]
    }

    /// La commande que l'utilisateur colle sur l'appareil neuf (nom choisi là-bas, ou ici).
    public func commandeAjout(nom: String) -> String? {
        guard let ancre else { return nil }
        let n = nom.trimmingCharacters(in: .whitespaces)
        return "coffre demander-acces \(n.isEmpty ? "<nom-de-l-appareil>" : n) --ancre \(ancre)"
    }
}

/// `coffre demandes --json` : `{"demandes": [...]}`.
public struct FileDemandes: Decodable, Equatable, Sendable {
    public let demandes: [DemandeAcces]
}

/// Une demande d'accès en attente, JUGÉE par la CLI (preuve de possession, nom libre, ≤ 15 min).
public struct DemandeAcces: Decodable, Equatable, Sendable, Identifiable {
    public let id: String
    public let depuisS: Int
    public let origine: String
    public let valide: Bool
    public let motif: String?
    public let nom: String?
    public let capacitesDemandees: [String]?
    public let code: String?

    enum CodingKeys: String, CodingKey {
        case id, origine, valide, motif, nom, code
        case depuisS = "depuis_s"
        case capacitesDemandees = "capacites_demandees"
    }

    /// Le code de comparaison tel que l'appareil neuf l'affiche (`XXXX-XXXX`).
    public var codeAffiche: String? { code.map(DemandeSignature.grouper) }
}

/// La garde d'affichage (revue M6) : l'invite d'approbation ne part que pour une demande VUE au premier plan
/// depuis au moins 3 s, sans interruption. Ce n'est pas une barrière (le mot de passe de l'utilisateur l'est) : c'est ce
/// qui empêche un agent qui pilote l'interface de faire surgir une demande ET l'invite dans la même seconde, en
/// comptant sur le réflexe de l'utilisateur devant une invite.
///
/// Horloge injectée : les bancs avancent le temps sans attendre.
public struct GardeAffichage: Sendable {
    public static let delai: TimeInterval = 3

    /// demande → instant depuis lequel elle est vue sans interruption.
    private var vues: [String: Date] = [:]

    public init() {}

    /// À chaque changement de ce qui est à l'écran : les demandes affichées, et si l'app est au premier plan
    /// (fenêtre clé, app active). Une demande qui quitte l'écran, ou une app qui passe à l'arrière-plan,
    /// remet son compte à zéro.
    public mutating func observer(affichees: Set<String>, premierPlan: Bool, maintenant: Date) {
        guard premierPlan else {
            vues = [:]
            return
        }
        vues = vues.filter { affichees.contains($0.key) }
        for id in affichees where vues[id] == nil {
            vues[id] = maintenant
        }
    }

    public func permet(_ id: String, maintenant: Date) -> Bool {
        guard let depuis = vues[id] else { return false }
        return maintenant.timeIntervalSince(depuis) >= Self.delai
    }

    /// Le temps qui reste avant que l'approbation de `id` soit permise (`nil` : pas affichée au premier plan).
    public func reste(_ id: String, maintenant: Date) -> TimeInterval? {
        guard let depuis = vues[id] else { return nil }
        return max(0, Self.delai - maintenant.timeIntervalSince(depuis))
    }
}
