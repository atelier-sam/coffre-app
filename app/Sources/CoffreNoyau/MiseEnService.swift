import Foundation

// L'assistant « Mise en service » (PLAN § 9.12), côté lecture : les formes JSON de `coffre mise-en-service etat`
// (API § 8.2) et ce qu'on en déduit pour l'écran.
//
// RÈGLE : l'app ne tient AUCUN journal d'étapes. Ce qui est fait, ce qui reste, l'étape en cours : tout vient de cet
// objet, relu à chaque ouverture et après chaque geste. Une coupure (app fermée, serveur absent, temps R) reprend donc
// au bon endroit, sur n'importe quel Mac.
//
// Décodage STRICT sur ce qui sert à décider (étapes dans l'ordre, noms, états, étape courante cohérente), tolérant sur
// le reste (une clé de plus dans `faits` ne casse rien) : un contrat qui dérive est un refus net, jamais une étape
// devinée.

/// Les cinq étapes, dans l'ordre du contrat.
public enum NomEtape: String, Sendable, CaseIterable, Equatable {
    case cleDuMac = "cle-du-mac"
    case clePapier = "cle-papier"
    case fondation
    case serveur
    case inscription

    public var numero: Int {
        switch self {
        case .cleDuMac: 1
        case .clePapier: 2
        case .fondation: 3
        case .serveur: 4
        case .inscription: 5
        }
    }

    public var titre: String {
        switch self {
        case .cleDuMac: "Clé de ce Mac"
        case .clePapier: "Clé papier"
        case .fondation: "Fonder la chaîne"
        case .serveur: "Serveur du coffre"
        case .inscription: "Inscrire un appareil"
        }
    }

    /// La ligne sous le titre quand l'étape n'a encore rien à dire de plus (maquette).
    public var resume: String {
        switch self {
        case .cleDuMac: "dans le Secure Enclave"
        case .clePapier: "secours et essai"
        case .fondation: "deux signatures"
        case .serveur: "accès, sauvegarde"
        case .inscription: "par son code"
        }
    }
}

public enum EtatEtape: String, Sendable, Equatable {
    case faite
    case aFaire = "a-faire"
    case enCours = "en-cours"
    case attenteHote = "attente-hote"
}

/// Pourquoi une réponse de `etat` n'est pas crue.
public struct RefusEtat: Error, Equatable, Sendable, CustomStringConvertible {
    public let motif: String
    public var description: String { "État de la mise en service illisible : \(motif)" }
}

/// Un compteur de rechiffrement d'un magasin (`rechiffrement.<magasin>`).
public struct CompteurRechiffrement: Decodable, Equatable, Sendable {
    public let faits: Int
    public let total: Int

    public var complet: Bool { faits >= total }
    public var fraction: Double { total <= 0 ? 1 : min(1, Double(faits) / Double(total)) }
}

/// La preuve d'essai de la clé papier (API § 8.2, étapes 2 et 4).
public struct PreuveEssai: Decodable, Equatable, Sendable {
    public let faite: Bool
    public let date: String?
    public let transition: Int?
    /// Elle porte sur les épingles de format 1 d'aujourd'hui (avant la fondation).
    public let avantFondation: Bool
    /// Elle porte sur la chaîne épinglée, `site.age` comparé (le dernier essai de l'étape 4).
    public let chaine: Bool
    public let aJour: Bool

    enum CodingKeys: String, CodingKey {
        case faite, date, transition, chaine
        case avantFondation = "avant_fondation"
        case aJour = "a_jour"
    }
}

public struct FaitsCleDuMac: Decodable, Equatable, Sendable {
    public struct Autorite: Decodable, Equatable, Sendable {
        public let nom: String
        public let presente: Bool
        public let cle: String?
        public let inscrite: Bool
    }

    public let autorite: Autorite
}

public struct FaitsClePapier: Decodable, Equatable, Sendable {
    public struct Secours: Decodable, Equatable, Sendable {
        public let connue: Bool
        public let cle: String?
        public let inscrite: Bool
    }

    public let secours: Secours
    public let essai: PreuveEssai
}

public struct FaitsFondation: Decodable, Equatable, Sendable {
    public struct Admin: Decodable, Equatable, Sendable {
        public let pose: Bool
        public let manque: [String]
        public let refus: String?
    }

    public struct IdentiteNeuve: Decodable, Equatable, Sendable {
        public let presente: Bool
        public let age: String?
        public let chemin: String?
    }

    public struct Plan: Decodable, Equatable, Sendable {
        public let present: Bool
        public let chemin: String?
        public let ancre: String?
        public let sha256: String?
        public let refus: String?
    }

    public struct Chaine: Decodable, Equatable, Sendable {
        public let adoptee: Bool
        public let format: Int
        public let transition: Int
        public let ancre: String?
        public let depotFonde: Bool
        /// La fondation a publié, le processus est mort avant l'adoption : `coffre appareils adopter --ancre`.
        public let ancreAAdopter: String?

        enum CodingKeys: String, CodingKey {
            case adoptee, format, transition, ancre
            case depotFonde = "depot_fonde"
            case ancreAAdopter = "ancre_a_adopter"
        }
    }

    public let admin: Admin
    public let identiteNeuve: IdentiteNeuve
    public let plan: Plan
    public let chaine: Chaine
    /// `nil` tant qu'aucune chaîne n'est adoptée (le temps R n'existe pas encore).
    public let rechiffrement: [String: CompteurRechiffrement]?

    enum CodingKeys: String, CodingKey {
        case admin, plan, chaine, rechiffrement
        case identiteNeuve = "identite_neuve"
    }

    /// Les magasins du temps R, dans l'ordre d'affichage, avec leur compteur.
    public var magasins: [(nom: String, compteur: CompteurRechiffrement)] {
        guard let r = rechiffrement else { return [] }
        return ["perso", "infra", "serveur"].compactMap { n in r[n].map { (n, $0) } }
    }

    /// Les magasins dont le rechiffrement n'est pas fini.
    public var magasinsIncomplets: [String] { magasins.filter { !$0.compteur.complet }.map(\.nom) }
}

public struct FaitsServeur: Decodable, Equatable, Sendable {
    public struct Synchroniseur: Decodable, Equatable, Sendable {
        /// « dormant », « migration-en-attente », « derive », « orphelines », « a-jour », « refus ».
        public let etat: String
        public let code: Int
        public let ligne: String
    }

    public struct Enrolement: Decodable, Equatable, Sendable {
        public let posee: Bool
        public let cleLocale: Bool
        public let lignes: Int

        enum CodingKeys: String, CodingKey {
            case posee, lignes
            case cleLocale = "cle_locale"
        }
    }

    public struct Bundle: Decodable, Equatable, Sendable {
        public let present: Bool
        public let date: String?
        public let ageS: Int?
        public let taille: Int?
        public let tete: String?
        public let frais: Bool
        /// `nil` : pas de chaîne, ou tête absente du clone.
        public let porteTransition: Bool?

        enum CodingKeys: String, CodingKey {
            case present, date, taille, tete, frais
            case ageS = "age_s"
            case porteTransition = "porte_transition"
        }
    }

    /// Les trois, `nil` quand l'hôte ne répond pas (API § 8.2).
    public let synchroniseur: Synchroniseur?
    public let enrolement: Enrolement?
    public let bundle: Bundle?
    public let essai: PreuveEssai

    /// Les accès sont à jour sur l'hôte : synchroniseur « a-jour » ET ligne d'enrôlement posée.
    public var accesAJour: Bool { synchroniseur?.etat == "a-jour" && enrolement?.posee == true }
    /// La sauvegarde de l'hôte porte la transition épinglée.
    public var sauvegardePorteLaChaine: Bool { bundle?.porteTransition == true }
}

public struct FaitsInscription: Decodable, Equatable, Sendable {
    public struct Appareil: Decodable, Equatable, Sendable, Identifiable {
        public let nom: String
        public let actif: Bool
        public let capacites: [String]
        public let moi: Bool
        public var id: String { nom }
    }

    public struct IdentiteDuMac: Decodable, Equatable, Sendable {
        public let basculee: Bool
        public let neuvePresente: Bool
        public let anciennePresente: Bool
        public let possible: Bool
        public let retourPossible: Bool

        enum CodingKeys: String, CodingKey {
            case basculee, possible
            case neuvePresente = "neuve_presente"
            case anciennePresente = "ancienne_presente"
            case retourPossible = "retour_possible"
        }
    }

    /// La file JUGÉE ; `nil` quand l'hôte ne répond pas ou qu'il n'y a pas de chaîne.
    public let demandes: [DemandeAcces]?
    public let appareils: [Appareil]
    public let inscrits: [String]
    public let identiteDuMac: IdentiteDuMac?

    enum CodingKeys: String, CodingKey {
        case demandes, appareils, inscrits
        case identiteDuMac = "identite_du_mac"
    }
}

public enum FaitsEtape: Equatable, Sendable {
    case cleDuMac(FaitsCleDuMac)
    case clePapier(FaitsClePapier)
    case fondation(FaitsFondation)
    case serveur(FaitsServeur)
    case inscription(FaitsInscription)
}

public struct EtapeMiseEnService: Equatable, Sendable, Identifiable {
    public let n: Int
    public let nom: NomEtape
    public let etat: EtatEtape
    public let faits: FaitsEtape
    public var id: Int { n }
}

/// La réponse de `coffre mise-en-service etat` (API § 8.2).
public struct EtatMiseEnService: Equatable, Sendable {
    public struct Hote: Decodable, Equatable, Sendable {
        public let joignable: Bool
        public let motif: String?
    }

    public let format: Int
    /// L'étape à faire, donnée par la CLI et recoupée avec les états : `nil` quand tout est fait.
    public let etapeCourante: Int?
    public let hote: Hote
    public let dureeMs: Int
    public let etapes: [EtapeMiseEnService]

    /// Décode et JUGE la réponse. Un écart (étape manquante, hors ordre, courante incohérente) est refusé.
    public static func lire(_ octets: Data) -> Result<EtatMiseEnService, RefusEtat> {
        do {
            let brut = try JSONDecoder().decode(Brut.self, from: octets)
            return brut.verifie()
        } catch {
            return .failure(RefusEtat(motif: "forme inattendue (\(Self.motif(error)))"))
        }
    }

    /// Le CHAMP en cause, jamais une valeur : un message de décodage peut citer la donnée, pas son chemin.
    private static func motif(_ e: Error) -> String {
        guard let d = e as? DecodingError else { return "JSON illisible" }
        func chemin(_ c: DecodingError.Context) -> String { c.codingPath.map { $0.stringValue }.joined(separator: ".") }
        switch d {
        case .keyNotFound(let k, let c): return "clé « \(k.stringValue) » absente de \(chemin(c))"
        case .typeMismatch(_, let c), .valueNotFound(_, let c): return "type inattendu à \(chemin(c))"
        case .dataCorrupted(let c): return "donnée corrompue à \(chemin(c))"
        @unknown default: return "décodage"
        }
    }

    // MARK: Lecture brute

    private struct Brut: Decodable {
        let format: Int
        let etapeCourante: Int?
        let hote: Hote
        let dureeMs: Int
        let etapes: [EtapeBrute]

        enum CodingKeys: String, CodingKey {
            case format, hote, etapes
            case etapeCourante = "etape_courante"
            case dureeMs = "duree_ms"
        }

        func verifie() -> Result<EtatMiseEnService, RefusEtat> {
            func refus(_ m: String) -> Result<EtatMiseEnService, RefusEtat> { .failure(RefusEtat(motif: m)) }
            guard format == 1 else { return refus("format \(format) au lieu de 1") }
            guard etapes.count == NomEtape.allCases.count else { return refus("\(etapes.count) étapes au lieu de 5") }
            for (i, e) in etapes.enumerated() {
                guard e.n == i + 1, e.nom == NomEtape.allCases[i] else { return refus("étape \(i + 1) hors de l'ordre du contrat") }
            }
            let premiere = etapes.first { $0.etat != .faite }?.n
            guard etapeCourante == premiere else { return refus("etape_courante incohérente avec les états des étapes") }
            return .success(EtatMiseEnService(format: format, etapeCourante: etapeCourante, hote: hote, dureeMs: dureeMs,
                                              etapes: etapes.map(\.etape)))
        }
    }

    private struct EtapeBrute: Decodable {
        let n: Int
        let nom: NomEtape
        let etat: EtatEtape
        let etape: EtapeMiseEnService

        enum CodingKeys: String, CodingKey { case n, nom, etat, faits }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            n = try c.decode(Int.self, forKey: .n)
            let nomBrut = try c.decode(String.self, forKey: .nom)
            guard let nom = NomEtape(rawValue: nomBrut) else {
                throw DecodingError.dataCorruptedError(forKey: .nom, in: c, debugDescription: "nom d'étape inconnu")
            }
            self.nom = nom
            let etatBrut = try c.decode(String.self, forKey: .etat)
            guard let etat = EtatEtape(rawValue: etatBrut) else {
                throw DecodingError.dataCorruptedError(forKey: .etat, in: c, debugDescription: "état d'étape inconnu")
            }
            self.etat = etat
            let faits: FaitsEtape
            switch nom {
            case .cleDuMac: faits = .cleDuMac(try c.decode(FaitsCleDuMac.self, forKey: .faits))
            case .clePapier: faits = .clePapier(try c.decode(FaitsClePapier.self, forKey: .faits))
            case .fondation: faits = .fondation(try c.decode(FaitsFondation.self, forKey: .faits))
            case .serveur: faits = .serveur(try c.decode(FaitsServeur.self, forKey: .faits))
            case .inscription: faits = .inscription(try c.decode(FaitsInscription.self, forKey: .faits))
            }
            etape = EtapeMiseEnService(n: n, nom: nom, etat: etat, faits: faits)
        }
    }

    // MARK: Ce qu'on en déduit

    public func etape(_ n: Int) -> EtapeMiseEnService { etapes[n - 1] }

    /// L'assistant n'a plus rien à faire : il quitte la barre latérale.
    public var terminee: Bool { etapeCourante == nil }

    /// Le compteur de la barre latérale.
    public var restantes: Int { etapes.filter { $0.etat != .faite }.count }

    public var horsLigne: Bool { !hote.joignable }

    public var faitsCleDuMac: FaitsCleDuMac {
        guard case .cleDuMac(let f) = etapes[0].faits else { preconditionFailure("étape 1 : faits d'une autre étape") }
        return f
    }

    public var faitsClePapier: FaitsClePapier {
        guard case .clePapier(let f) = etapes[1].faits else { preconditionFailure("étape 2 : faits d'une autre étape") }
        return f
    }

    public var faitsFondation: FaitsFondation {
        guard case .fondation(let f) = etapes[2].faits else { preconditionFailure("étape 3 : faits d'une autre étape") }
        return f
    }

    public var faitsServeur: FaitsServeur {
        guard case .serveur(let f) = etapes[3].faits else { preconditionFailure("étape 4 : faits d'une autre étape") }
        return f
    }

    public var faitsInscription: FaitsInscription {
        guard case .inscription(let f) = etapes[4].faits else { preconditionFailure("étape 5 : faits d'une autre étape") }
        return f
    }

    /// Aucune chaîne adoptée sur ce Mac : c'est le cas où l'ouverture de l'app mène à l'assistant.
    public var sansChaine: Bool { !faitsFondation.chaine.adoptee }

    /// L'étape à faire demande-t-elle l'hôte ? Tout sauf la clé du Mac (qui ne regarde que le Secure Enclave).
    public func demandeLHote(_ n: Int) -> Bool { n >= 2 }

    /// Un geste de l'étape courante peut partir : l'hôte répond, ou l'étape ne le demande pas.
    public var gestePossible: Bool {
        guard let n = etapeCourante else { return false }
        return !demandeLHote(n) || hote.joignable
    }

    /// Avancement du temps R, 0 à 100 (tous magasins confondus), `nil` sans chaîne adoptée.
    public var pourcentRechiffrement: Int? {
        let m = faitsFondation.magasins
        guard !m.isEmpty else { return nil }
        let total = m.reduce(0) { $0 + $1.compteur.total }
        guard total > 0 else { return 100 }
        let faits = m.reduce(0) { $0 + min($1.compteur.faits, $1.compteur.total) }
        // Jamais 100 tant qu'un magasin n'est pas fini (l'arrondi ne ment pas sur une barre presque pleine).
        let p = Int((Double(faits) / Double(total) * 100).rounded(.down))
        return min(p, m.allSatisfy { $0.compteur.complet } ? 100 : 99)
    }

    /// Le rond de l'étape `n` (maquette : coche, rond accent numéroté, rond alerte). `bloquee` : le numéro de
    /// l'étape dont le dernier geste a été refusé (le juge de l'app, la CLI) — c'est un fait de l'écran, pas de
    /// l'état, et il tombe au geste suivant.
    public func rond(_ n: Int, bloquee: Int? = nil) -> RondEtape {
        let e = etape(n)
        if e.etat == .faite { return .faite }
        if bloquee == n { return .bloquee(n) }
        if n == etapeCourante { return e.etat == .attenteHote ? .enAttente(n) : .enCours(n) }
        return .aFaire(n)
    }

    /// La ligne sous le titre d'une étape, tirée des faits (maquette).
    public func sousTitre(_ n: Int) -> String {
        let e = etape(n)
        switch (e.nom, e.etat) {
        case (.cleDuMac, .faite): return faitsCleDuMac.autorite.nom
        case (.clePapier, .faite): return "essai réussi"
        case (.fondation, .faite):
            return faitsFondation.chaine.ancre.map { "ancre \(Self.ancreCourte($0))" } ?? "chaîne fondée"
        case (.fondation, _):
            if faitsFondation.chaine.adoptee, let p = pourcentRechiffrement { return "rechiffrement · \(p) %" }
            return e.nom.resume
        case (.serveur, .faite):
            return faitsServeur.bundle?.date.map { "sauvegarde de \(Self.heure($0))" } ?? "à jour"
        case (.serveur, .attenteHote), (.inscription, .attenteHote): return "en attente du serveur"
        case (.inscription, .faite): return "inscrit"
        case (.inscription, _):
            let k = (faitsInscription.demandes ?? []).filter(\.valide).count
            return k > 0 ? "\(k) demande\(k > 1 ? "s" : "")" : e.nom.resume
        default: return e.nom.resume
        }
    }

    /// « 7K2Q-M4XD-9FRT-2LBN-H6WC » devient « 7K2Q-…-H6WC ».
    static func ancreCourte(_ ancre: String) -> String {
        let groupes = ancre.split(separator: "-")
        guard groupes.count >= 3, let a = groupes.first, let z = groupes.last else { return ancre }
        return "\(a)-…-\(z)"
    }

    /// « 10:42 » depuis un horodatage ISO de la CLI (UTC), en heure locale ; l'horodatage brut sinon.
    static func heure(_ iso: String) -> String {
        let f = ISO8601DateFormatter()
        guard let d = f.date(from: iso) else { return iso }
        let h = DateFormatter()
        h.locale = Locale(identifier: "fr_FR")
        h.dateFormat = "HH:mm"
        return h.string(from: d)
    }
}

/// Le rond d'une étape dans la liste de gauche.
public enum RondEtape: Equatable, Sendable {
    /// Coche verte.
    case faite
    /// Rond accent numéroté : l'étape à faire.
    case enCours(Int)
    /// Numéroté, atténué : plus tard.
    case aFaire(Int)
    /// L'étape courante attend le serveur : numérotée, avec le bandeau « hors ligne ».
    case enAttente(Int)
    /// Rond alerte : le dernier geste de cette étape a été refusé.
    case bloquee(Int)
}
