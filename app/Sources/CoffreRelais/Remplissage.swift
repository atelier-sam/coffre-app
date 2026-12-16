import Foundation

/// Ce que Chrome certifie de la page qui demande : l'origine du document, puis celles de ses parents jusqu'à l'onglet.
/// Qui a droit à quoi se juge dans la CLI (`coffre_identite.sites`), jamais ici. Voir docs/securite/remplissage-chrome.md.
public struct PageQuiDemande: Sendable, Hashable {
    public let cadres: [String]
    public init(cadres: [String]) { self.cadres = cadres }
}

/// Un compte proposable sur une page : des noms, aucune valeur.
public struct CompteDuSite: Codable, Sendable, Equatable {
    public let id: String
    public let identifiant: String
    /// Le site où il est rangé ; affiché quand ce n'est pas exactement celui de la page.
    public let hote: String
    public let exact: Bool

    public init(id: String, identifiant: String, hote: String, exact: Bool) {
        self.id = id
        self.identifiant = identifiant
        self.hote = hote
        self.exact = exact
    }
}

public struct ComptesDuSite: Codable, Sendable, Equatable {
    /// Ce que l'utilisateur approuve : le domaine, ou l'hôte et son port sur le réseau de la maison.
    public let site: String
    public let comptes: [CompteDuSite]

    public init(site: String, comptes: [CompteDuSite]) {
        self.site = site
        self.comptes = comptes
    }
}

/// LE SEUL secret qui part vers Chrome. Sa description ne le montre pas : il ne doit finir dans aucun journal.
public struct CoupleARemplir: Codable, Sendable, Equatable, CustomStringConvertible, CustomDebugStringConvertible, CustomReflectable {
    public let identifiant: String
    public let motDePasse: String

    enum CodingKeys: String, CodingKey { case identifiant, motDePasse = "mot_de_passe" }

    public init(identifiant: String, motDePasse: String) {
        self.identifiant = identifiant
        self.motDePasse = motDePasse
    }

    public var description: String { "CoupleARemplir(masqué)" }
    public var debugDescription: String { description }
    public var customMirror: Mirror { Mirror(self, children: [:]) }
}
