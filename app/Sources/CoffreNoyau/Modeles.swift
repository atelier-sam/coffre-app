import Foundation

/// `coffre mode --json`.
public struct EmplacementCoffre: Decodable, Sendable, Equatable {
    public let mode: String?
    public let hote: String?
}

/// `coffre cles papier`. `cle` est le secret de secours : à montrer, jamais à garder.
public struct ClePapierNeuve: Decodable, Sendable {
    public let cle: String
    public let destinataire: String
}

// Formes JSON consommées, reprises de CoffreReader.swift (Dashboard) et tenues par la CLI
// (cli/coffre_cli/commandes.py, cli/tests/test_dashboard.py). Identifiants OPAQUES (32 hex).

/// MÉTADONNÉES d'un compte (sans mot de passe) — `coffre logins --target pro|perso`.
public struct CoffreLogin: Codable, Sendable, Identifiable, Equatable {
    public var id: String
    public var name: String
    public var username: String
    public var url: String
    public var updatedAt: String?
    public var hasPassword: Bool

    enum CodingKeys: String, CodingKey {
        case id, name, username, url
        case updatedAt = "updated_at"
        case hasPassword = "has_password"
    }

    public init(id: String, name: String, username: String, url: String, updatedAt: String?, hasPassword: Bool) {
        self.id = id
        self.name = name
        self.username = username
        self.url = url
        self.updatedAt = updatedAt
        self.hasPassword = hasPassword
    }
}

/// UNE entrée de la liste unique — `coffre inventaire [--perimetre perso|infra]`. Toutes les entrées
/// du coffre (perso sites + infra services), chacune rangée sous son `groupe` : l'HÔTE canonique s'il
/// y en a un, sinon le nom du SERVICE (infra sans URL — `agent_platform` et ses ~30 clés font UNE
/// ligne, pas trente). `groupe` vide = « à ranger » (ni adresse ni service : une note perso).
/// `perimetre` dit d'où elle vient — et donc la cible des commandes qui la lisent ou l'écrivent.
public struct EntreeInventaire: Codable, Sendable, Identifiable, Equatable {
    public var id: String
    public var hote: String
    /// La clé de rangement dans la liste (hôte, sinon service). Calculée par la CLI, jamais ici.
    public var groupe: String
    /// Le service infra (`agent_platform`) et son champ (`comms_token`) ; vides pour le perso.
    public var service: String
    public var champ: String
    /// L'adresse RÉELLE de l'entrée (schéma et chemin), sans userinfo ; "" si elle n'en a pas.
    public var url: String
    public var libelle: String
    public var identifiant: String
    public var perimetre: String
    public var hasPassword: Bool

    enum CodingKeys: String, CodingKey {
        case id, hote, groupe, service, champ, url, libelle, identifiant, perimetre
        case hasPassword = "has_password"
    }

    public init(id: String, hote: String, groupe: String? = nil, service: String = "", champ: String = "",
                url: String = "", libelle: String, identifiant: String, perimetre: String, hasPassword: Bool) {
        self.id = id
        self.hote = hote
        self.groupe = groupe ?? hote
        self.service = service
        self.champ = champ
        self.url = url
        self.libelle = libelle
        self.identifiant = identifiant
        self.perimetre = perimetre
        self.hasPassword = hasPassword
    }

    /// Une CLI d'avant `groupe` (ou une doublure) ne l'envoie pas : on retombe sur l'hôte, ce qui
    /// était le rangement d'avant — jamais sur une règle recalculée ici (elle divergerait de la CLI).
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        hote = try c.decode(String.self, forKey: .hote)
        groupe = try c.decodeIfPresent(String.self, forKey: .groupe) ?? hote
        service = try c.decodeIfPresent(String.self, forKey: .service) ?? ""
        champ = try c.decodeIfPresent(String.self, forKey: .champ) ?? ""
        url = try c.decodeIfPresent(String.self, forKey: .url) ?? ""
        libelle = try c.decode(String.self, forKey: .libelle)
        identifiant = try c.decode(String.self, forKey: .identifiant)
        perimetre = try c.decode(String.self, forKey: .perimetre)
        hasPassword = try c.decode(Bool.self, forKey: .hasPassword)
    }

    /// Le nom à montrer DANS la fiche d'un service : le champ seul (`comms_token`), la fiche portant
    /// déjà le nom du service. Sans champ (un mot de passe nu, ou le perso), le libellé entier.
    public var nomCourt: String { champ.isEmpty ? libelle : champ }

    /// Un secret d'infra : ce que les agents peuvent utiliser (le badge ne se pose QUE là-dessus).
    public var estInfra: Bool { perimetre == "infra" }
    /// La cible des commandes de lecture/écriture pour cette entrée (infra ⇒ pro, perso ⇒ perso).
    public var cible: Cible { estInfra ? .pro : .perso }
}

/// Une modification — `coffre history` (sans valeur : `old` est toujours vide, les versions sont
/// désignées par leur empreinte).
/// D'où un agent a écrit (cli/coffre_cli/contexte.py `lieu_de_l_ecrivain`) : son dossier de travail et la
/// session d'agent (pid du programme `claude`…) qui a lancé la CLI.
public struct LieuEcrivain: Codable, Sendable, Equatable {
    public var cwd: String?
    public var sessionPid: Int32?
    public var programme: String?
    /// Le dépôt de ce dossier, nommé par la CLI (« coffre » même depuis un arbre de travail) ; vide s'il ne dit rien.
    public var depot: String?

    public init(cwd: String?, sessionPid: Int32? = nil, programme: String? = nil, depot: String? = nil) {
        self.depot = depot
        self.cwd = cwd
        self.sessionPid = sessionPid
        self.programme = programme
    }

    /// « halo-web » : le dernier dossier, ce que l'utilisateur reconnaît d'un projet.
    public var projet: String? {
        guard let cwd, !cwd.isEmpty else { return nil }
        return (cwd as NSString).lastPathComponent
    }

    enum CodingKeys: String, CodingKey {
        case cwd, programme
        case depot = "projet"
        case sessionPid = "session_pid"
    }
}

/// Un événement du JOURNAL du coffre (`coffre journal`) : un `HistoryItem` et l'entrée qu'il concerne,
/// de quoi relire une valeur, la modifier ou ouvrir sa fiche sans autre lecture.
public struct EvenementJournal: Decodable, Sendable, Identifiable, Equatable {
    public var item: HistoryItem
    public var idEntree: String
    public var cible: Cible
    public var libelle: String
    public var groupe: String
    public var identifiant: String
    public var commit: String

    public var id: String { item.id + "\u{1}" + idEntree }

    public init(item: HistoryItem, idEntree: String, cible: Cible, libelle: String, groupe: String = "",
                identifiant: String = "", commit: String = "") {
        self.item = item
        self.idEntree = idEntree
        self.cible = cible
        self.libelle = libelle
        self.groupe = groupe
        self.identifiant = identifiant
        self.commit = commit
    }

    enum CodingKeys: String, CodingKey {
        case id, cible, libelle, groupe, identifiant, commit
    }

    public init(from decoder: Decoder) throws {
        item = try HistoryItem(from: decoder)
        let c = try decoder.container(keyedBy: CodingKeys.self)
        idEntree = try c.decode(String.self, forKey: .id)
        cible = Cible(rawValue: try c.decode(String.self, forKey: .cible)) ?? .pro
        libelle = try c.decodeIfPresent(String.self, forKey: .libelle) ?? ""
        groupe = try c.decodeIfPresent(String.self, forKey: .groupe) ?? ""
        identifiant = try c.decodeIfPresent(String.self, forKey: .identifiant) ?? ""
        commit = try c.decodeIfPresent(String.self, forKey: .commit) ?? ""
    }
}

public struct HistoryItem: Codable, Sendable, Identifiable, Equatable {
    public var ts: String
    public var field: String
    public var old: String
    public var host: String?
    /// QUI a écrit cette version (auteur scellé du contenu). `parMoi` : l'auteur de CETTE machine
    /// (l'utilisateur), pour afficher « par l'utilisateur » sans deviner son identité ; sinon l'id de l'agent.
    public var auteur: String?
    public var parMoi: Bool?
    public var src: String?
    public var version: String?
    public var precedente: String?
    /// POURQUOI la version a été écrite : obligatoire pour tout écrivain autre que l'utilisateur (attribution.py).
    public var motif: String?
    /// D'OÙ un agent a écrit (dossier, session) : de quoi retrouver la session pour lui écrire.
    public var lieu: LieuEcrivain?
    public var id: String { ts + "\u{1}" + field + "\u{1}" + (version ?? "") }

    /// L'événement a posé une VALEUR (mot de passe, clé) qu'on peut relire par `reveal --version` : un
    /// changement de valeur, ou la création. Un changement d'adresse ou de note n'en pose pas de nouvelle.
    public var poseUneValeur: Bool {
        guard version != nil else { return false }
        switch field {
        case "creation", "password", "valeur": return true
        case "username", "url", "note", "nom", "version", "suppression": return false
        default: return true  // un champ d'infra (`admin_password`…) : c'est sa valeur qui a changé
        }
    }

    enum CodingKeys: String, CodingKey {
        case ts, field, old, host, auteur, src, version, precedente, motif, lieu
        case parMoi = "par_moi"
    }

    /// Ce que l'historique écrit pour une version du propriétaire du coffre : `par_moi`, que la CLI calcule (sa signature,
    /// attribution.py). L'app ne connaît aucun nom : « toi » est celui qui regarde.
    public static let provenanceProprietaire = "par toi"

    /// « par toi » quand la version est du propriétaire du coffre, « par <agent> » sinon ; rien si
    /// l'auteur est inconnu (une version d'avant ce contrat). Pur, pour être éprouvé directement.
    public var provenance: String? {
        if parMoi == true { return Self.provenanceProprietaire }
        guard let a = auteur, !a.isEmpty else { return nil }
        return "par \(a)"
    }

    /// La ligne d'historique en français, sans la date : « Mot de passe modifié », « Créé »… Les noms de
    /// la CLI (`password`, `username`, `creation`…) ne s'affichent jamais bruts. Tout autre champ est le
    /// nom d'un champ d'infra dont la VALEUR a changé (historique.py `_changements`) : « Valeur modifiée »
    /// (le nom du champ est déjà dans le libellé, « gitea.admin » ; vu au banc du 27/11 : « admin modifié »).
    public var phrase: String {
        switch field {
        case "creation": return "Créé"
        case "version": return "Rechiffré, valeur inchangée"
        case "password": return "Mot de passe modifié"
        case "username": return "Identifiant modifié"
        case "url": return "Adresse modifiée"
        case "note": return "Note modifiée"
        case "nom": return "Nom modifié"
        case "suppression": return "Supprimé"
        default: return "Valeur modifiée"
        }
    }
}

/// `coffre set` rend l'identifiant APRÈS écriture : changer l'identifiant ou l'URL d'un site DÉPLACE
/// l'entrée (nouvel id).
public struct ResultatModification: Codable, Sendable, Equatable {
    public var id: String
    public var deplace: Bool
}

public struct CoffreRef: Codable, Sendable, Identifiable, Equatable {
    public var name: String
    public var username: String
    public var url: String
    public var id: String { "\(name)\u{1}\(username)\u{1}\(url)" }
}

/// `coffre reconcile --chrome-profile P --target perso` — jamais un mot de passe.
public struct ReconcileReport: Codable, Sendable, Equatable {
    public struct Counts: Codable, Sendable, Equatable {
        public var identical = 0, different = 0, onlyChrome = 0, onlyCoffre = 0
        public var chromeTotal = 0, coffreTotal = 0
    }
    public var ok: Bool
    public var error: String?
    public var counts: Counts?
    public var different: [CoffreRef]?
    public var onlyChrome: [CoffreRef]?
    public var onlyCoffre: [CoffreRef]?

    public init(ok: Bool, error: String? = nil) {
        self.ok = ok
        self.error = error
    }
}

/// `coffre reconcile … --importer-stdin` : ce qui est entré, ce qui y était déjà, et les comptes refusés, nommés.
public struct ResultatImport: Codable, Sendable, Equatable {
    public struct Refus: Codable, Sendable, Equatable { public var url: String, username: String, error: String }
    public var importes: Int
    public var inchanges: Int
    public var refuses: [Refus]
}

/// `coffre sante-fuites --target pro|perso --json` — contrôle Have I Been Pwned (k-anonymat).
/// JAMAIS un mot de passe ni un hash : par entrée, un NOMBRE de fuites et un statut.
public struct RapportFuites: Codable, Sendable, Equatable {
    /// Une entrée contrôlée. `fuites` est `nil` quand `statut` vaut `erreur_reseau` : un échec
    /// réseau n'est JAMAIS « 0 fuite » (jamais affiché comme « sûr »).
    public struct Entree: Codable, Sendable, Equatable, Identifiable {
        public var id: String
        public var name: String
        public var username: String
        public var fuites: Int?
        public var statut: String
        /// Quand ce résultat a été établi (ISO 8601, UTC) ; nil sur un échec réseau. Un résultat
        /// repris de la mémoire porte la date de son contrôle, pas celle de l'analyse en cours.
        public var verifieLe: String?

        enum CodingKeys: String, CodingKey {
            case id, name, username, fuites, statut
            case verifieLe = "verifie_le"
        }

        public init(id: String, name: String, username: String, fuites: Int?, statut: String, verifieLe: String? = nil) {
            self.id = id
            self.name = name
            self.username = username
            self.fuites = fuites
            self.statut = statut
            self.verifieLe = verifieLe
        }

        /// L'appel a abouti ET le mot de passe est vu dans des fuites.
        public var estFuite: Bool { statut == "verifie" && (fuites ?? 0) > 0 }
        /// L'appel réseau a échoué : ni fuité, ni sûr — on ne sait pas.
        public var enErreur: Bool { statut == "erreur_reseau" }
    }

    public var cible: String
    public var total: Int
    public var fuites: Int
    public var erreurs: Int
    /// Combien de résultats viennent de la mémoire (version inchangée, contrôle de moins de 30 j).
    /// Optionnel : une CLI d'avant la mémoire ne l'envoie pas.
    public var repris: Int?
    public var entrees: [Entree]

    public init(cible: String, total: Int, fuites: Int, erreurs: Int, repris: Int? = nil, entrees: [Entree]) {
        self.cible = cible
        self.total = total
        self.fuites = fuites
        self.erreurs = erreurs
        self.repris = repris
        self.entrees = entrees
    }

    /// Un seul rapport pour la liste UNIQUE : la CLI contrôle un magasin par appel (privé, infra) ;
    /// l'écran en montre la somme. Les comptes s'ADDITIONNENT tels que la CLI les a rendus — aucun
    /// n'est recalculé ici depuis les entrées (deux règles de comptage divergeraient).
    public static func fusion(_ rapports: [RapportFuites]) -> RapportFuites {
        RapportFuites(cible: rapports.map(\.cible).joined(separator: "+"),
                      total: rapports.reduce(0) { $0 + $1.total },
                      fuites: rapports.reduce(0) { $0 + $1.fuites },
                      erreurs: rapports.reduce(0) { $0 + $1.erreurs },
                      repris: rapports.contains { $0.repris != nil } ? rapports.reduce(0) { $0 + ($1.repris ?? 0) } : nil,
                      entrees: rapports.flatMap(\.entrees))
    }
}

/// Une ligne d'avancement de `sante-fuites --progression` : `progression <phase> <faits> <total>`.
/// Des NOMBRES seulement. Analyse STRICTE : toute autre ligne de stderr (avertissements de la CLI)
/// rend nil, jamais un avancement inventé.
public struct AvancementFuites: Sendable, Equatable {
    public enum Phase: String, Sendable { case repris, lecture, hibp }
    public var phase: Phase
    public var faits: Int
    public var total: Int

    public init(phase: Phase, faits: Int, total: Int) {
        self.phase = phase
        self.faits = faits
        self.total = total
    }

    public static func analyser(_ ligne: String) -> AvancementFuites? {
        let mots = ligne.split(separator: " ", omittingEmptySubsequences: false)
        guard mots.count == 4, mots[0] == "progression", let phase = Phase(rawValue: String(mots[1])),
              mots[2].allSatisfy(\.isASCII), mots[3].allSatisfy(\.isASCII),
              let faits = Int(mots[2]), let total = Int(mots[3]), faits >= 0, total >= 0, faits <= total
        else { return nil }
        return AvancementFuites(phase: phase, faits: faits, total: total)
    }
}

/// L'avancement d'UN coffre pendant `sante-fuites`, reconstruit des lignes `progression` — PUR, pour
/// être éprouvé sans écran. Trois temps : ce qui est REPRIS de la mémoire (annoncé d'abord, avec le
/// total), la RELECTURE vérifiée de ce qui a changé, puis les appels HIBP. Tant qu'aucun total n'est
/// connu (la CLI prépare encore son cache), `fraction` est nil : l'écran montre une barre
/// indéterminée, jamais un pourcentage inventé.
public struct SuiviFuites: Sendable, Equatable {
    public private(set) var repris = 0
    public private(set) var total: Int?
    public private(set) var lectureFaits = 0
    public private(set) var lectureTotal: Int?
    public private(set) var hibpFaits = 0
    public private(set) var hibpTotal: Int?

    public init() {}

    /// Monotone : les lignes sont relayées au fil principal par des tâches distinctes, dont l'ordre
    /// d'exécution n'est pas garanti ; une ligne plus ancienne arrivée en retard ne fait jamais
    /// reculer la barre (ce serait un faux état).
    public mutating func appliquer(_ a: AvancementFuites) {
        switch a.phase {
        case .repris: repris = a.faits; total = a.total
        case .lecture:
            lectureFaits = lectureTotal == a.total ? max(lectureFaits, a.faits) : a.faits
            lectureTotal = a.total
        case .hibp:
            hibpFaits = hibpTotal == a.total ? max(hibpFaits, a.faits) : a.faits
            hibpTotal = a.total
        }
    }

    /// 0…1 sur l'ensemble du coffre : une entrée reprise compte pleine ; une entrée à contrôler
    /// compte pour moitié à la relecture, pour moitié aux appels HIBP.
    public var fraction: Double? {
        guard let total else { return nil }
        let aControler = total - repris
        if total == 0 || aControler <= 0 { return 1 }
        let lecture = lectureTotal.map { $0 > 0 ? Double(lectureFaits) / Double($0) : 1 } ?? 0
        let hibp = hibpTotal.map { $0 > 0 ? Double(hibpFaits) / Double($0) : 1 } ?? 0
        return min(1, (Double(repris) + Double(aControler) * (lecture + hibp) / 2) / Double(total))
    }

    public var libelle: String {
        guard let total else { return "préparation…" }
        let r = repris > 0 ? "\(repris.formatted()) repris · " : ""
        if let t = hibpTotal { return r + "Have I Been Pwned \(hibpFaits.formatted()) / \(t.formatted())" }
        if let t = lectureTotal { return r + "relecture \(lectureFaits.formatted()) / \(t.formatted())" }
        return "\(repris.formatted()) repris sur \(total.formatted())"
    }
}

public enum Cible: String, Sendable, CaseIterable {
    /// Coffre privé (perso) : clé perso, donc session.
    case perso
    /// Coffre pro (infra) : clé fichier, lisible sans session ni invite.
    case pro
}
