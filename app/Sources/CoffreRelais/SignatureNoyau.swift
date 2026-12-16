import Darwin

/// Ce que le NOYAU sait du code chargé par un processus, sans relire le disque.
///
/// Chrome se met à jour en remplaçant ses fichiers pendant qu'il tourne. `SecCodeCheckValidity` compare alors la mémoire au
/// disque et refuse un Chrome parfaitement sain (errSecCSStaticCodeChanged, -67034) jusqu'à sa relance. Le noyau, lui, a jugé
/// la signature au lancement et surveille les pages chargées : ses réponses valent pour ce qui s'exécute vraiment.
struct SignatureNoyau: Equatable, Sendable {
    var drapeaux: UInt32
    /// Qui a validé la chaîne de certificats (`ES_CS_VALIDATION_CATEGORY_*`). C'est elle qui donne sa valeur à `equipe` : un
    /// certificat fabriqué peut porter le nom d'équipe de Google, jamais la catégorie Developer ID, réservée aux chaînes d'Apple.
    var categorie: UInt32
    var identifiant: String
    var equipe: String

    private static let valide: UInt32 = 0x1, renforce: UInt32 = 0x1_0000, debogue: UInt32 = 0x1000_0000
    private static let developerID: UInt32 = 6

    /// Intact, en runtime renforcé (donc sans code injecté), jamais ouvert par un débogueur, signé Developer ID par cette équipe.
    func est(identifiant voulu: String, equipe voulue: String) -> Bool {
        drapeaux & (Self.valide | Self.renforce) == Self.valide | Self.renforce && drapeaux & Self.debogue == 0
            && categorie == Self.developerID && identifiant == voulu && equipe == voulue
    }

    /// nil dès qu'une réponse manque : l'appelant refuse, il ne devine pas.
    static func lire(pid: pid_t) -> SignatureNoyau? {
        guard let d = entier(pid, 0), let c = entier(pid, 17), let i = texte(pid, 11), let e = texte(pid, 14) else { return nil }
        return SignatureNoyau(drapeaux: d, categorie: c, identifiant: i, equipe: e)
    }

    // `csops` (bsd/sys/codesign.h) : exportée par le système, absente des en-têtes du SDK. Introuvable un jour : lecture nil, refus.
    private typealias Csops = @convention(c) (pid_t, UInt32, UnsafeMutableRawPointer?, Int) -> Int32
    private static let csops: Csops? = dlsym(UnsafeMutableRawPointer(bitPattern: -2), "csops").map { unsafeBitCast($0, to: Csops.self) }

    private static func entier(_ pid: pid_t, _ question: UInt32) -> UInt32? {
        var v: UInt32 = 0
        return csops?(pid, question, &v, 4) == 0 ? v : nil
    }

    /// Réponse : 4 octets de type, 4 de longueur totale (gros-boutiste), puis le texte terminé par NUL.
    private static func texte(_ pid: pid_t, _ question: UInt32) -> String? {
        var o = [UInt8](repeating: 0, count: 1024)
        guard csops?(pid, question, &o, o.count) == 0 else { return nil }
        let n = o[4..<8].reduce(0) { $0 << 8 | Int($1) }
        guard n > 9, n <= o.count else { return nil }
        return String(validating: o[8..<(n - 1)], as: UTF8.self)
    }
}
