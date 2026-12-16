import CryptoKit
import Foundation

/// L'ancre des autorités (FORMAT § 11.6) : `base32-Crockford(SHA-256("coffre/v1/ancre" ‖ octets de cles/autorites.json))[0:20]`.
///
/// Même formule que `cli/coffre_cli/ancre.py` ; un banc la confronte au vecteur figé de `cli/tests/test_ancre.py`. C'est la
/// CONFIANCE de toute la flotte (100 bits) : Coffre.app la calcule elle-même, depuis les octets qu'elle sait être ceux du
/// plan, jamais depuis ce que la CLI lui dirait.
public enum Ancre {
    static let alphabet = Array("0123456789ABCDEFGHJKMNPQRSTVWXYZ")
    static let domaine = Data("coffre/v1/ancre".utf8)
    public static let longueur = 20

    public static func calculer(_ autorites: Data) -> String {
        base32(Data(SHA256.hash(data: domaine + autorites)), caracteres: longueur)
    }

    /// Les `caracteres` premiers caractères Crockford, bits de poids fort d'abord, sans remplissage.
    static func base32(_ octets: Data, caracteres: Int) -> String {
        var sortie = ""
        var tampon: UInt32 = 0
        var bits = 0
        for octet in octets {
            tampon = (tampon << 8) | UInt32(octet)
            bits += 8
            while bits >= 5, sortie.count < caracteres {
                bits -= 5
                sortie.append(alphabet[Int((tampon >> UInt32(bits)) & 31)])
            }
            tampon &= (1 << UInt32(bits)) - 1
            if sortie.count == caracteres { break }
        }
        return sortie
    }
}

/// Pourquoi un plan de fondation n'est pas montré. Le motif nomme un champ, jamais une valeur (il n'y a d'ailleurs
/// que des clés publiques dans un plan).
public struct RefusPlan: Error, Equatable, Sendable, CustomStringConvertible {
    public let motif: String
    public var description: String { "Plan de fondation refusé : \(motif)" }
}

/// Le plan de fondation de la chaîne (`coffre appareils fonder --plan F`, `fondation.lire_plan`) tel que l'utilisateur le voit.
///
/// Lu par l'app AVANT de lancer la CLI, pour deux raisons : montrer à l'utilisateur ce qu'il s'apprête à signer (ancre,
/// autorités, appareils et leurs capacités), et JUGER ensuite la demande de signature contre ce qui a été montré
/// (`AttenteSignature.fondation`). Les formes sont celles de la CLI ; un plan que l'app accepte et que la CLI refuse ne
/// coûte qu'un refus d'usage, et l'inverse ne peut rien faire signer : le juge compare aux octets d'ICI.
public struct PlanFondation: Equatable, Sendable {
    public enum Portee: Equatable, Sendable {
        case tout
        case types([String])
    }

    public struct Autorite: Equatable, Sendable {
        public let nom: String
        public let cle: String
        public let portee: Portee
    }

    public struct Appareil: Equatable, Sendable, Identifiable {
        public let nom: String
        public let ssh: String
        public let age: String
        /// Triées, sans doublon (la CLI fait de même avant de poser le registre).
        public let capacites: [String]
        public let actif: Bool
        public var id: String { nom }
    }

    /// Dans l'ORDRE du plan : l'ordre fait partie des octets de `cles/autorites.json`, donc de l'ancre.
    public let autorites: [Autorite]
    /// Triés par nom (l'ordre du registre).
    public let appareils: [Appareil]
    /// Les octets EXACTS de `cles/autorites.json` que la CLI posera (`registre.octets_autorites`).
    public let octetsAutorites: Data
    public let ancre: String

    public var ancreGroupee: String { DemandeSignature.grouper(ancre) }

    /// L'identité de ce plan pour la garde d'affichage (revue M6) : un autre plan, une autre ancre, un compte remis à zéro.
    public var idAffichage: String { "fondation:\(ancre)" }

    /// Même plafond que la CLI (`fondation.TAILLE_PLAN`).
    public static let tailleMax = 64 * 1024

    public static func lire(_ octets: Data) -> Result<PlanFondation, RefusPlan> {
        func refus(_ m: String) -> Result<PlanFondation, RefusPlan> { .failure(RefusPlan(motif: m)) }
        guard octets.count <= tailleMax else { return refus("plus de \(tailleMax) octets") }
        guard let d = (try? JSONSerialization.jsonObject(with: octets)) as? [String: Any] else {
            return refus("pas un objet JSON")
        }
        guard Set(d.keys) == ["format", "autorites", "appareils"] else { return refus("clés hors de la forme fermée") }
        guard entierUn(d["format"]) else { return refus("format 1 attendu") }
        guard let brutes = d["autorites"] as? [Any], let fiches = d["appareils"] as? [String: Any] else {
            return refus("`autorites` est un tableau, `appareils` un objet")
        }
        var autorites: [Autorite] = []
        for brut in brutes {
            guard let a = brut as? [String: Any], Set(a.keys) == ["nom", "cle", "portee"],
                  let nom = a["nom"] as? String, let cle = a["cle"] as? String
            else { return refus("autorité hors de la forme fermée") }
            guard nomValide(nom) else { return refus("nom d'autorité invalide") }
            guard cleSSHValide(cle) else { return refus("clé de l'autorité « \(nom) » hors de la forme ssh") }
            guard !autorites.contains(where: { $0.nom == nom }) else { return refus("autorité « \(nom) » en double") }
            let portee: Portee
            if let p = a["portee"] as? String, p == "*" {
                portee = .tout
            } else if let p = a["portee"] as? [String], !p.isEmpty, p == Array(Set(p)).sorted() {
                portee = .types(p)
            } else {
                return refus("portée de « \(nom) » : « * » ou tableau trié, sans doublon")
            }
            autorites.append(Autorite(nom: nom, cle: cle, portee: portee))
        }
        guard autorites.contains(where: { $0.portee == .tout }) else {
            return refus("au moins une autorité de portée « * » (qui signera la transition 1)")
        }
        var appareils: [Appareil] = []
        for (nom, brut) in fiches {
            guard let a = brut as? [String: Any], Set(a.keys) == ["ssh", "age", "capacites", "actif"],
                  let ssh = a["ssh"] as? String, let age = a["age"] as? String,
                  let capacites = a["capacites"] as? [String]
            else { return refus("appareil « \(nom) » hors de la forme fermée") }
            guard nomValide(nom) else { return refus("nom d'appareil invalide") }
            guard cleSSHValide(ssh) else { return refus("clé ssh de « \(nom) » hors de la forme") }
            guard ageValide(age) else { return refus("destinataire age de « \(nom) » hors de la forme") }
            guard let actif = booleen(a["actif"]) else { return refus("`actif` de « \(nom) » n'est pas un booléen") }
            guard !capacites.isEmpty, Set(capacites).isSubset(of: Capacites.toutes) else {
                return refus("capacités de « \(nom) » hors de l'ensemble du registre")
            }
            appareils.append(Appareil(nom: nom, ssh: ssh, age: age, capacites: Array(Set(capacites)).sorted(), actif: actif))
        }
        guard !appareils.isEmpty else { return refus("aucun appareil") }
        let octetsAutorites = canonAutorites(autorites)
        return .success(PlanFondation(autorites: autorites, appareils: appareils.sorted { $0.nom < $1.nom },
                                      octetsAutorites: octetsAutorites, ancre: Ancre.calculer(octetsAutorites)))
    }

    /// L'autorité de portée « * » de ce plan qui porte la clé de `signataire`, sous son nom : sans elle, la CLI refuserait
    /// la signature APRÈS les deux invites (`approbation._verifier_reponse`). Mieux vaut le dire avant.
    public func admet(_ signataire: any SignataireAutorite) -> Bool {
        autorites.contains { $0.nom == signataire.nom && $0.cle == signataire.clePublique && $0.portee == .tout }
    }

    // MARK: - Octets canoniques

    /// `registre._canon` : `json.dumps(sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n"`. Les clés
    /// sont écrites dans l'ordre trié À LA MAIN (`autorites` < `format` ; `cle` < `nom` < `portee`) : JSONSerialization
    /// n'échappe pas comme Python, et une ancre ne se calcule pas « à peu près ». Un banc compare à la vraie CLI.
    static func canonAutorites(_ autorites: [Autorite]) -> Data {
        let liste = autorites.map { a -> String in
            let portee: String
            switch a.portee {
            case .tout: portee = chaineJSON("*")
            case .types(let t): portee = "[" + t.map(chaineJSON).joined(separator: ",") + "]"
            }
            return "{\"cle\":\(chaineJSON(a.cle)),\"nom\":\(chaineJSON(a.nom)),\"portee\":\(portee)}"
        }
        return Data(("{\"autorites\":[" + liste.joined(separator: ",") + "],\"format\":1}\n").utf8)
    }

    /// Une chaîne JSON comme `json.dumps(…, ensure_ascii=True)` : tout ce qui n'est pas entre l'espace et « ~ » est
    /// échappé (`\"`, `\\`, `\n`, `\r`, `\t`, `\b`, `\f`, sinon `\uXXXX` en minuscules, paires de substitution au-delà).
    static func chaineJSON(_ s: String) -> String {
        var sortie = "\""
        for u in s.utf16 {
            switch u {
            case 0x22: sortie += "\\\""
            case 0x5C: sortie += "\\\\"
            case 0x0A: sortie += "\\n"
            case 0x0D: sortie += "\\r"
            case 0x09: sortie += "\\t"
            case 0x08: sortie += "\\b"
            case 0x0C: sortie += "\\f"
            case 0x20...0x7E: sortie.unicodeScalars.append(Unicode.Scalar(u)!)
            default: sortie += String(format: "\\u%04x", u)
            }
        }
        return sortie + "\""
    }

    // MARK: - Formes (celles de `signatures.RX_NOM`, `RX_CLE_PUBLIQUE`, `ancre.RX_AGE`)

    static func nomValide(_ s: String) -> Bool {
        let c = Array(s.utf8)
        guard (2...32).contains(c.count), let premier = c.first, let dernier = c.last else { return false }
        func minuscule(_ o: UInt8) -> Bool { (0x61...0x7A).contains(o) }
        func chiffre(_ o: UInt8) -> Bool { (0x30...0x39).contains(o) }
        return minuscule(premier) && (minuscule(dernier) || chiffre(dernier))
            && c.allSatisfy { minuscule($0) || chiffre($0) || $0 == 0x2D }
    }

    static func cleSSHValide(_ s: String) -> Bool {
        let morceaux = s.split(separator: " ", omittingEmptySubsequences: false)
        guard morceaux.count == 2, ["ssh-ed25519", "ecdsa-sha2-nistp256"].contains(morceaux[0]) else { return false }
        let b = Array(morceaux[1].utf8)
        let egaux = b.reversed().prefix { $0 == 0x3D }.count
        let corps = b.dropLast(egaux)
        return egaux <= 2 && !corps.isEmpty && corps.allSatisfy { o in
            (0x41...0x5A).contains(o) || (0x61...0x7A).contains(o) || (0x30...0x39).contains(o) || o == 0x2B || o == 0x2F
        }
    }

    static func ageValide(_ s: String) -> Bool {
        let permis = Set("023456789acdefghjklmnpqrstuvwxyz")
        return s.count == 62 && s.hasPrefix("age1") && s.dropFirst(4).allSatisfy(permis.contains)
    }

    /// `1` entier, ni booléen ni flottant (`type(v) is int` côté CLI).
    static func entierUn(_ v: Any?) -> Bool {
        guard let n = v as? NSNumber, CFGetTypeID(n) != CFBooleanGetTypeID(), !CFNumberIsFloatType(n as CFNumber) else { return false }
        return n.intValue == 1
    }

    /// Un VRAI booléen JSON : sur Darwin `1` se convertit en Bool, le type CF les sépare.
    static func booleen(_ v: Any?) -> Bool? {
        guard let n = v as? NSNumber, CFGetTypeID(n) == CFBooleanGetTypeID() else { return nil }
        return n.boolValue
    }
}
