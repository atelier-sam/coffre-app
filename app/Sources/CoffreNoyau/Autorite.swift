import CryptoKit
import Darwin
import Foundation
import LocalAuthentication
import Security

/// Pourquoi l'autorité n'a rien signé. Aucun cas ne porte de secret : la clé ne sort jamais de l'enclave.
public enum RefusAutorite: Error, Equatable, Sendable, CustomStringConvertible {
    /// L'utilisateur a annulé l'invite (ou elle a expiré) : aucune signature n'existe.
    case annulee
    /// Le Secure Enclave est absent, ou a refusé la clé (poignée d'un autre Mac, droit manquant…).
    case enclave(String)
    /// La poignée ou la clé publique rangées sont illisibles ou ne vont pas ensemble.
    case rangement(String)

    public var description: String {
        switch self {
        case .annulee: "Signature refusée : rien n'a été envoyé"
        case .enclave(let m): "Secure Enclave : \(m)"
        case .rangement(let m): "Autorité de ce Mac : \(m)"
        }
    }
}

/// Ce qui signe une transition (FORMAT § 11.1) : une clé P-256 dont la signature brute est `r‖s` (64 octets).
///
/// L'app ne signe que des OCTETS (revue I12) : la CLI fabrique l'enveloppe SSHSIG et la fait juger par
/// `ssh-keygen -Y verify` avant toute publication. Un LOT est signé sous UNE présence de l'utilisateur (une invite) :
/// une transition demande deux signatures (registre et transition), deux invites pour un seul geste
/// apprendraient à l'utilisateur à taper son mot de passe sans lire.
public protocol SignataireAutorite: Sendable {
    /// Le nom de cette autorité dans `cles/autorites.json` (« mac-se »).
    var nom: String { get }
    /// `ecdsa-sha2-nistp256 <base64>` : la forme fermée de § 11.1, sans commentaire.
    var clePublique: String { get }
    /// Les signatures brutes (64 octets chacune), dans l'ordre du lot. `raison` est le libellé de l'invite.
    func signer(_ lot: [Data], raison: String) async throws(RefusAutorite) -> [Data]
}

/// Encodage OpenSSH d'une clé publique P-256 (RFC 5656 § 3.1), le même que `signatures.decomposer_cle_publique`.
public enum CleSSH {
    static func chaine(_ octets: Data) -> Data {
        var n = UInt32(octets.count).bigEndian
        return Data(bytes: &n, count: 4) + octets
    }

    /// `x963` : le point non compressé `04‖X‖Y` (65 octets) que CryptoKit rend.
    public static func ecdsaP256(x963: Data) -> String {
        let blob = chaine(Data("ecdsa-sha2-nistp256".utf8)) + chaine(Data("nistp256".utf8)) + chaine(x963)
        return "ecdsa-sha2-nistp256 " + blob.base64EncodedString()
    }
}

/// L'autorité de CE Mac : une clé P-256 née dans le Secure Enclave, qui n'en sort jamais.
///
/// Rangement (`~/Library/Application Support/Coffre/autorite/`, 0700) : `<nom>.poignee` est la
/// `dataRepresentation` de CryptoKit, une poignée OPAQUE que seul CE Secure Enclave sait employer (elle ne
/// révèle rien de la clé) ; `<nom>.pub` est la clé publique OpenSSH, recalculée et COMPARÉE au chargement.
/// Les deux fichiers naissent par `O_EXCL` : une autorité existante n'est jamais écrasée (la perdre, c'est
/// passer par le secours, `docs/secours.md`).
///
/// Garde : `.privateKeyUsage` + `.userPresence` — chaque lot signé demande le mot de passe du Mac (ou le
/// Touch ID là où il existe). Un agent du même compte peut DÉCLENCHER l'invite, jamais y répondre (spike E4,
/// `docs/spike-secure-enclave.md`, à jouer avec l'utilisateur : rien ici n'a encore été mesuré sur la vraie enclave).
public struct AutoriteEnclave: SignataireAutorite {
    public static let nomParDefaut = "mac-se"

    public let nom: String
    public let clePublique: String
    let poignee: Data

    /// Le dossier réel, sous la maison lue dans la base des comptes (comme `ConfigurationCLI`).
    public static func dossierParDefaut() -> URL {
        let maison: String
        if let pw = getpwuid(getuid()), let dir = pw.pointee.pw_dir {
            maison = String(cString: dir)
        } else {
            maison = NSHomeDirectory()
        }
        return URL(fileURLWithPath: maison)
            .appendingPathComponent("Library/Application Support/Coffre/autorite", isDirectory: true)
    }

    static func chemins(_ dossier: URL, _ nom: String) -> (poignee: URL, publique: URL) {
        (dossier.appendingPathComponent(nom + ".poignee"), dossier.appendingPathComponent(nom + ".pub"))
    }

    /// L'autorité rangée, ou `nil` s'il n'y en a pas encore (avant la cérémonie, P6).
    /// Ne déclenche AUCUNE invite : recharger la poignée ne signe rien.
    public static func charger(dossier: URL = dossierParDefaut(), nom: String = nomParDefaut)
        throws(RefusAutorite) -> AutoriteEnclave? {
        let (cheminPoignee, cheminPublique) = chemins(dossier, nom)
        let fm = FileManager.default
        let poigneeExiste = fm.fileExists(atPath: cheminPoignee.path)
        let publiqueExiste = fm.fileExists(atPath: cheminPublique.path)
        if !poigneeExiste && !publiqueExiste { return nil }
        guard poigneeExiste, publiqueExiste,
              let poignee = fm.contents(atPath: cheminPoignee.path),
              let texte = fm.contents(atPath: cheminPublique.path).flatMap({ String(data: $0, encoding: .utf8) })
        else { throw .rangement("poignée ou clé publique manquante ou illisible dans \(dossier.path)") }
        guard SecureEnclave.isAvailable else { throw .enclave("indisponible sur cette machine") }
        let cle: SecureEnclave.P256.Signing.PrivateKey
        do {
            cle = try SecureEnclave.P256.Signing.PrivateKey(dataRepresentation: poignee)
        } catch {
            throw .enclave("la poignée rangée n'est pas une clé de cet enclave (\(error))")
        }
        let publique = CleSSH.ecdsaP256(x963: cle.publicKey.x963Representation)
        // La clé publique rangée est celle que la cérémonie a inscrite : un écart = un rangement altéré.
        guard texte.trimmingCharacters(in: .whitespacesAndNewlines) == publique else {
            throw .rangement("la clé publique rangée ne correspond pas à la poignée")
        }
        return AutoriteEnclave(nom: nom, clePublique: publique, poignee: poignee)
    }

    /// Crée l'autorité (cérémonie, P6). Refuse s'il en existe déjà une : jamais d'écrasement.
    public static func creer(dossier: URL = dossierParDefaut(), nom: String = nomParDefaut)
        throws(RefusAutorite) -> AutoriteEnclave {
        guard SecureEnclave.isAvailable else { throw .enclave("indisponible sur cette machine") }
        let (cheminPoignee, cheminPublique) = chemins(dossier, nom)
        do {
            try FileManager.default.createDirectory(at: dossier, withIntermediateDirectories: true,
                                                    attributes: [.posixPermissions: 0o700])
        } catch {
            throw .rangement("dossier \(dossier.path) : \(error.localizedDescription)")
        }
        var erreurCF: Unmanaged<CFError>?
        // Utilisable Mac déverrouillé seulement, jamais sauvegardée ni migrée vers un autre appareil.
        guard let controle = SecAccessControlCreateWithFlags(
            nil, kSecAttrAccessibleWhenUnlockedThisDeviceOnly, [.privateKeyUsage, .userPresence], &erreurCF)
        else {
            let e = erreurCF?.takeRetainedValue()
            throw .enclave("contrôle d'accès refusé (\(e.map { String(describing: $0) } ?? "?"))")
        }
        let cle: SecureEnclave.P256.Signing.PrivateKey
        do {
            cle = try SecureEnclave.P256.Signing.PrivateKey(accessControl: controle)
        } catch {
            throw .enclave("création refusée (\(error))")
        }
        let publique = CleSSH.ecdsaP256(x963: cle.publicKey.x963Representation)
        try ecrireExclusif(cle.dataRepresentation, cheminPoignee)
        do {
            try ecrireExclusif(Data((publique + "\n").utf8), cheminPublique)
        } catch {
            // Une poignée sans sa clé publique ne se rechargerait pas : on ne laisse pas un demi-rangement.
            unlink(cheminPoignee.path)
            throw error
        }
        return AutoriteEnclave(nom: nom, clePublique: publique, poignee: cle.dataRepresentation)
    }

    static func ecrireExclusif(_ donnees: Data, _ chemin: URL) throws(RefusAutorite) {
        let fd = open(chemin.path, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, 0o600)
        guard fd >= 0 else {
            throw .rangement(errno == EEXIST ? "\(chemin.lastPathComponent) existe déjà : rien n'est écrasé"
                                             : "\(chemin.path) : errno \(errno)")
        }
        let ecrit = donnees.withUnsafeBytes { write(fd, $0.baseAddress, donnees.count) }
        let ok = ecrit == donnees.count && fsync(fd) == 0
        close(fd)
        guard ok else {
            unlink(chemin.path)
            throw .rangement("écriture incomplète de \(chemin.lastPathComponent)")
        }
    }

    public func signer(_ lot: [Data], raison: String) async throws(RefusAutorite) -> [Data] {
        let poignee = self.poignee
        // Hors de l'acteur principal : l'invite bloque le fil qui signe jusqu'à la réponse de l'utilisateur.
        let r: Result<[Data], RefusAutorite> = await withCheckedContinuation { suite in
            DispatchQueue.global(qos: .userInitiated).async {
                suite.resume(returning: Self.signerBloquant(poignee: poignee, lot: lot, raison: raison))
            }
        }
        return try r.get()
    }

    static func signerBloquant(poignee: Data, lot: [Data], raison: String) -> Result<[Data], RefusAutorite> {
        let contexte = LAContext()
        contexte.localizedCancelTitle = "Refuser"
        var erreurCF: Unmanaged<CFError>?
        guard let controle = SecAccessControlCreateWithFlags(
            nil, kSecAttrAccessibleWhenUnlockedThisDeviceOnly, [.privateKeyUsage, .userPresence], &erreurCF)
        else {
            erreurCF?.release()
            return .failure(.enclave("contrôle d'accès refusé"))
        }
        // UNE présence pour tout le lot : le contexte évalué une fois sert aux deux signatures.
        let semaphore = DispatchSemaphore(value: 0)
        let evaluation = Boite<Result<Void, RefusAutorite>>(.failure(.annulee))
        contexte.evaluateAccessControl(controle, operation: .useKeySign, localizedReason: raison) { ok, erreur in
            if ok {
                evaluation.poser(.success(()))
            } else if let e = erreur as? LAError, [.userCancel, .appCancel, .systemCancel, .authenticationFailed,
                                                     .notInteractive].contains(e.code) {
                evaluation.poser(.failure(.annulee))
            } else {
                evaluation.poser(.failure(.enclave(erreur.map { "présence refusée (\($0.localizedDescription))" }
                                                   ?? "présence refusée")))
            }
            semaphore.signal()
        }
        semaphore.wait()
        if case .failure(let e) = evaluation.valeur { return .failure(e) }
        do {
            let cle = try SecureEnclave.P256.Signing.PrivateKey(dataRepresentation: poignee,
                                                                 authenticationContext: contexte)
            var signatures: [Data] = []
            for donnee in lot {
                // CryptoKit hache en SHA-256 puis signe : ce qu'un vérificateur ecdsa-sha2-nistp256 attend.
                let brut = try cle.signature(for: donnee).rawRepresentation
                guard brut.count == 64 else { return .failure(.enclave("signature brute de \(brut.count) octets")) }
                signatures.append(brut)
            }
            return .success(signatures)
        } catch {
            return .failure(.enclave("signature refusée (\(error))"))
        }
    }
}
