import Darwin
import Foundation
import Security

/// Le jeton d'audit d'un processus : son identité NOYAU (pid ET version du pid), pas un pid seul. Un
/// pid se recycle ; un jeton désigne une exécution précise, et `SecCodeCopyGuestWithAttributes`
/// refuse un jeton dont le processus a disparu.
public struct JetonAudit: Sendable, Equatable {
    public let valeurs: [UInt32]

    public init(_ t: audit_token_t) {
        valeurs = [t.val.0, t.val.1, t.val.2, t.val.3, t.val.4, t.val.5, t.val.6, t.val.7]
    }

    /// Indices de `audit_token_to_pid` / `audit_token_to_euid` (bsm/libbsm.h).
    public var pid: pid_t { pid_t(bitPattern: valeurs[5]) }
    public var euid: uid_t { valeurs[1] }

    public var donnees: Data {
        var t = audit_token_t(val: (valeurs[0], valeurs[1], valeurs[2], valeurs[3],
                                    valeurs[4], valeurs[5], valeurs[6], valeurs[7]))
        return Data(bytes: &t, count: MemoryLayout<audit_token_t>.size)
    }
}

/// Ce que le noyau dit du processus à l'autre bout d'une socket Unix connectée.
public enum IdentitePair {
    /// `getpeereid` : l'uid du pair (nil si illisible).
    public static func uid(_ fd: Int32) -> uid_t? {
        var u = uid_t()
        var g = gid_t()
        return getpeereid(fd, &u, &g) == 0 ? u : nil
    }

    /// `LOCAL_PEERTOKEN` : le jeton d'audit du pair (nil si illisible).
    public static func jeton(_ fd: Int32) -> JetonAudit? {
        var t = audit_token_t()
        var n = socklen_t(MemoryLayout<audit_token_t>.size)
        guard getsockopt(fd, SOL_LOCAL, LOCAL_PEERTOKEN, &t, &n) == 0,
              Int(n) == MemoryLayout<audit_token_t>.size else { return nil }
        return JetonAudit(t)
    }
}

public enum VerdictPair: Sendable, Equatable {
    case accepte
    /// Le motif : un statut de signature, un identifiant, un chemin — jamais un contenu de message.
    case refuse(String)
}

/// Qui a le droit d'être à l'autre bout. Injectable : les bancs éprouvent le serveur et l'hôte avec
/// une vérification factice ; l'implémentation réelle (`VerificateurPairSec`) est éprouvée à part,
/// dans ses deux branches, et sur les binaires SIGNÉS par construire.sh.
public protocol VerificateurPair: Sendable {
    func verifier(_ jeton: JetonAudit) -> VerdictPair
}

/// Le code du pair, désigné par son jeton d'audit, doit être VALIDE, satisfaire `exigence`, et —
/// si `chemin` est posé — être exactement ce fichier (l'exécutable de l'hôte, ou le paquet de l'app).
public struct VerificateurPairSec: VerificateurPair {
    public let exigence: String
    public let chemin: URL?

    public init(exigence: String, chemin: URL?) {
        self.exigence = exigence
        self.chemin = chemin
    }

    public func verifier(_ jeton: JetonAudit) -> VerdictPair {
        var code: SecCode?
        let attributs = [kSecGuestAttributeAudit: jeton.donnees] as CFDictionary
        let s = SecCodeCopyGuestWithAttributes(nil, attributs, [], &code)
        guard s == errSecSuccess, let code else {
            return .refuse("code du pair introuvable (pid \(jeton.pid), OSStatus \(s))")
        }
        return SignatureDynamique.verifier(code, exigence: exigence, chemin: chemin, pid: jeton.pid)
    }
}

/// Vérification d'un code EN COURS D'EXÉCUTION (partagée par le pair et le parent).
enum SignatureDynamique {
    static func verifier(_ code: SecCode, exigence: String, chemin: URL?, pid: pid_t) -> VerdictPair {
        var requise: SecRequirement?
        var s = SecRequirementCreateWithString(exigence as CFString, [], &requise)
        guard s == errSecSuccess, let requise else { return .refuse("exigence invalide (OSStatus \(s))") }
        s = SecCodeCheckValidity(code, [], requise)
        guard s == errSecSuccess else {
            return .refuse("« \(identifiant(code) ?? "non signé") » (pid \(pid)) ne satisfait pas l'exigence (OSStatus \(s))")
        }
        if let chemin {
            var statique: SecStaticCode?
            s = SecCodeCopyStaticCode(code, [], &statique)
            guard s == errSecSuccess, let statique else { return .refuse("code statique du pair illisible (OSStatus \(s))") }
            var url: CFURL?
            s = SecCodeCopyPath(statique, [], &url)
            guard s == errSecSuccess, let url else { return .refuse("chemin du pair illisible (OSStatus \(s))") }
            let vu = cheminReel(url as URL)
            let attendu = cheminReel(chemin)
            guard vu == attendu else { return .refuse("pair signé mais hors de \(attendu) : \(vu)") }
        }
        return .accepte
    }

    /// L'identifiant de signature d'un code (pour le motif d'un refus), nil s'il n'est pas signé.
    static func identifiant(_ code: SecCode) -> String? {
        var statique: SecStaticCode?
        guard SecCodeCopyStaticCode(code, [], &statique) == errSecSuccess, let statique else { return nil }
        var info: CFDictionary?
        guard SecCodeCopySigningInformation(statique, SecCSFlags(rawValue: kSecCSSigningInformation), &info) == errSecSuccess,
              let d = info as? [String: Any] else { return nil }
        return d[kSecCodeInfoIdentifier as String] as? String
    }
}

/// Le chemin physique (liens résolus : /var → /private/var, /tmp → /private/tmp).
public func cheminReel(_ u: URL) -> String {
    guard let r = realpath(u.path, nil) else { return u.standardizedFileURL.path }
    defer { free(r) }
    return String(cString: r)
}
