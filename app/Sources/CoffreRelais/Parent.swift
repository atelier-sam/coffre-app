import Darwin
import Foundation
import Security

/// Qui a lancé l'hôte. Sans ce contrôle, la vérification du pair ne prouverait RIEN : n'importe quel
/// processus de l'utilisateur peut lancer l'hôte signé lui-même
/// (`/Applications/Coffre.app/Contents/Helpers/coffre-hote-natif`), écrire une requête sur son
/// entrée, et l'app servirait « l'hôte » — donc lui. L'hôte ne relaie que si son PARENT est Chrome.
public protocol VerificateurParent: Sendable {
    func verifier() -> VerdictPair
}

/// Chrome stable signé par Google, lancé sur le profil de l'utilisateur (sans les options qui ouvrent un autre
/// profil ou une porte de pilotage), et toujours parent à la fin du contrôle.
///
/// Le parent est désigné par son pid (`getppid`) ; la course du pid recyclé est fermée par la
/// relecture finale : tant que le parent vit, `getppid` rend son pid, et s'il meurt l'hôte est
/// rattaché à launchd (1) — un parent remplacé pendant le contrôle ne passe donc pas.
public struct VerificateurParentChrome: VerificateurParent {
    public let exigence: String
    let parent: @Sendable () -> pid_t

    public init(exigence: String = IdentitesRelais.exigenceChrome) {
        self.exigence = exigence
        parent = { getppid() }
    }

    /// Bancs : un parent désigné.
    init(exigence: String, parent: @escaping @Sendable () -> pid_t) {
        self.exigence = exigence
        self.parent = parent
    }

    public func verifier() -> VerdictPair {
        let p = parent()
        guard p > 1 else { return .refuse("aucun parent (lancé puis abandonné)") }
        var code: SecCode?
        let attributs = [kSecGuestAttributePid: NSNumber(value: p)] as CFDictionary
        let s = SecCodeCopyGuestWithAttributes(nil, attributs, [], &code)
        guard s == errSecSuccess, let code else { return .refuse("parent illisible (pid \(p), OSStatus \(s))") }
        if case .refuse(let m) = SignatureDynamique.verifier(code, exigence: exigence, chemin: nil, pid: p) {
            // Chrome mis à jour sous ses propres pieds : le disque ne dit plus rien de ce qui tourne, le noyau si.
            guard exigence == IdentitesRelais.exigenceChrome, SecCodeCheckValidity(code, [], nil) == errSecCSStaticCodeChanged,
                  SignatureNoyau.lire(pid: p)?.est(identifiant: IdentitesRelais.chrome.identifiant, equipe: IdentitesRelais.chrome.equipe) == true
            else { return .refuse("hôte lancé hors de Chrome : \(m)") }
        }
        guard let args = ArgumentsProcessus.lire(pid: p) else { return .refuse("arguments du parent illisibles (pid \(p))") }
        if let option = ArgumentsProcessus.optionInterdite(args) {
            return .refuse("Chrome lancé avec \(option) : ce n'est pas le profil de l'utilisateur")
        }
        guard parent() == p else { return .refuse("parent changé pendant le contrôle") }
        return .accepte
    }
}

/// Les arguments d'un processus de l'utilisateur (`KERN_PROCARGS2`).
public enum ArgumentsProcessus {
    /// Options qui font de Chrome AUTRE CHOSE que le navigateur de l'utilisateur : un autre profil (où une
    /// extension de même identifiant peut être chargée — sa clé publique est dans son manifest.json),
    /// ou une porte de pilotage. Comparées par leur NOM, jamais par leur valeur (non lue).
    public static let optionsInterdites = [
        "--user-data-dir", "--load-extension", "--remote-debugging-port", "--remote-debugging-pipe",
    ]

    public static func optionInterdite(_ args: [String]) -> String? {
        for a in args.dropFirst() {
            let nom = a.split(separator: "=", maxSplits: 1).first.map(String.init) ?? a
            if optionsInterdites.contains(nom) { return nom }
        }
        return nil
    }

    public static func lire(pid: pid_t) -> [String]? {
        var mib: [Int32] = [CTL_KERN, KERN_PROCARGS2, pid]
        var taille = 0
        guard sysctl(&mib, 3, nil, &taille, nil, 0) == 0, taille > 0 else { return nil }
        var tampon = [UInt8](repeating: 0, count: taille)
        guard sysctl(&mib, 3, &tampon, &taille, nil, 0) == 0 else { return nil }
        return analyser(Array(tampon.prefix(taille)))
    }

    /// `argc` (32 bits, ordre natif), le chemin exécuté, des NUL de remplissage, puis `argc`
    /// arguments terminés par NUL (l'environnement suit : jamais lu).
    public static func analyser(_ o: [UInt8]) -> [String]? {
        guard o.count >= 4 else { return nil }
        let argc = Int(o.withUnsafeBytes { $0.loadUnaligned(as: Int32.self) })
        guard argc >= 0 else { return nil }
        var i = 4
        while i < o.count && o[i] != 0 { i += 1 }
        while i < o.count && o[i] == 0 { i += 1 }
        var args: [String] = []
        while args.count < argc && i < o.count {
            let debut = i
            while i < o.count && o[i] != 0 { i += 1 }
            args.append(String(decoding: o[debut..<i], as: UTF8.self))
            i += 1
        }
        return args.count == argc ? args : nil
    }
}
