import Foundation
import Security

/// Verdict de l'auto-vérification.
public enum VerdictSignature: Equatable, Sendable {
    case valide
    /// Motif lisible, dit à l'écran. Ne porte aucun secret (un statut Security et son texte).
    case refusee(String)
}

/// L'app vérifie sa propre signature avant chaque ouverture de session (SESSION.md § 3) : un paquet
/// modifié (CLI embarquée remplacée, ressource ajoutée) ne reçoit JAMAIS la clé. Injectable pour que
/// les bancs éprouvent les deux branches ; l'implémentation réelle est `VerificateurSignatureSec`.
public protocol VerificateurSignature: Sendable {
    func verifier() async -> VerdictSignature
}

/// Vérification statique, stricte, code imbriqué compris, contre l'exigence désignée du paquet.
public struct VerificateurSignatureSec: VerificateurSignature {
    /// Développeur (OU du certificat Developer ID) et identifiant du paquet.
    public static let exigenceProduction =
        "anchor apple generic and certificate leaf[subject.OU] = \"YU42B35YS4\" and identifier \"com.atelier-sam.coffre\""

    public static let drapeaux = SecCSFlags(rawValue:
        kSecCSStrictValidate | kSecCSCheckAllArchitectures | kSecCSCheckNestedCode)

    public let paquet: URL
    public let exigence: String

    public init(paquet: URL = Bundle.main.bundleURL, exigence: String = VerificateurSignatureSec.exigenceProduction) {
        self.paquet = paquet
        self.exigence = exigence
    }

    public func verifier() async -> VerdictSignature {
        let paquet = self.paquet
        let exigence = self.exigence
        // Hors de l'acteur principal : la vérification relit et hache tout le paquet.
        return await withCheckedContinuation { suite in
            DispatchQueue.global(qos: .userInitiated).async {
                suite.resume(returning: Self.verifierBloquant(paquet: paquet, exigence: exigence))
            }
        }
    }

    public static func verifierBloquant(paquet: URL, exigence: String) -> VerdictSignature {
        var code: SecStaticCode?
        var s = SecStaticCodeCreateWithPath(paquet as CFURL, [], &code)
        guard s == errSecSuccess, let code else {
            return .refusee("signature illisible (\(texte(s)))")
        }
        var exigenceCompilee: SecRequirement?
        s = SecRequirementCreateWithString(exigence as CFString, [], &exigenceCompilee)
        guard s == errSecSuccess, let exigenceCompilee else {
            return .refusee("exigence de signature invalide (\(texte(s)))")
        }
        var erreur: Unmanaged<CFError>?
        s = SecStaticCodeCheckValidityWithErrors(code, drapeaux, exigenceCompilee, &erreur)
        erreur?.release()
        guard s == errSecSuccess else { return .refusee(motif(s)) }
        return .valide
    }

    /// Le motif dit à l'écran, en clair, avec le statut pour qui veut chercher plus loin.
    static func motif(_ s: OSStatus) -> String {
        let sens: String
        switch s {
        case errSecCSUnsigned:
            sens = "le paquet n'est pas signé"
        case errSecCSBadResource, errSecCSResourcesInvalid, errSecCSResourcesNotFound, errSecCSResourcesNotSealed:
            sens = "un fichier du paquet a été modifié, ajouté ou retiré (CLI embarquée comprise)"
        case errSecCSSignatureFailed:
            sens = "la signature ne correspond plus au programme"
        case errSecCSReqFailed:
            sens = "ce paquet n'est pas Coffre.app signé par son éditeur (équipe YU42B35YS4)"
        default:
            sens = "signature invalide : \(texte(s))"
        }
        return "\(sens) (OSStatus \(s))"
    }

    private static func texte(_ s: OSStatus) -> String {
        (SecCopyErrorMessageString(s, nil) as String?) ?? "OSStatus \(s)"
    }
}
