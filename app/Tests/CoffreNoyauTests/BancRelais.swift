// Outillage des bancs du relais Chrome ↔ app.
//
// RÈGLE (celle de Banc.swift) : aucun banc ne lance la vraie CLI, l'app construite, ni ne touche l'état
// de `~/Library/Application Support/Coffre`. Les sockets vivent dans un état TEMPORAIRE court sous
// /tmp : l'adresse d'une socket Unix tient en 104 octets, et le dossier temporaire de l'utilisateur
// (/var/folders/…) plus un UUID la dépasse.

import Darwin
import Foundation
@testable import CoffreRelais

enum BancRelais {
    /// `/private/tmp/coffre-banc-XXXXXXXX`, 0700, jamais l'état réel.
    static func etatCourt() -> URL {
        var gabarit = Array("/tmp/coffre-banc-XXXXXXXX".utf8CString)
        guard let p = mkdtemp(&gabarit) else { fatalError("mkdtemp : errno \(errno)") }
        let chemin = cheminReel(URL(fileURLWithPath: String(cString: p)))
        precondition(chemin.contains("coffre-banc-"), "un banc n'utilise qu'un état temporaire")
        precondition(cheminReel(URL(fileURLWithPath: chemin)) != cheminReel(CheminsRelais.etatParDefaut()))
        return URL(fileURLWithPath: chemin, isDirectory: true)
    }

    static func nettoyer(_ etat: URL) {
        precondition(etat.path.contains("coffre-banc-"))
        try? FileManager.default.removeItem(at: etat)
    }

    /// Les témoins : chaque champ d'une requête porte le sien. Aucun ne doit ressortir d'un journal.
    static let temoins = (
        motDePasse: "MDP-TEMOIN-7f3a9c",
        requete: "requete-temoin-51b2",
        url: "https://url-temoin-88d1.test/connexion",
        identifiant: "identifiant-temoin-4e0f",
        note: "note-temoin-c6a7"
    )
    static var tousLesTemoins: [String] {
        [temoins.motDePasse, temoins.requete, temoins.url, temoins.identifiant, temoins.note, "url-temoin-88d1"]
    }

    static func json(_ o: [String: Any]) -> Data {
        try! JSONSerialization.data(withJSONObject: o, options: [.sortedKeys])
    }

    /// Un tube dont l'écriture ne lève jamais SIGPIPE.
    static func tube() -> (lecture: Int32, ecriture: Int32) {
        var fds: [Int32] = [-1, -1]
        precondition(pipe(&fds) == 0)
        _ = fcntl(fds[1], F_SETNOSIGPIPE, 1)
        return (fds[0], fds[1])
    }

    /// Fait tourner l'hôte EN PROCESSUS : `octets` sur son entrée (écrits par un fil à part : un corps
    /// plus grand que le tube ne bloque pas le banc), sa sortie lue en entier.
    static func hote(octets: Data, _ d: DependancesHote) async -> Data {
        let entree = tube()
        let sortie = tube()
        let ecrivain = DispatchQueue(label: "banc.hote.entree")
        ecrivain.async {
            _ = octets.withUnsafeBytes { p -> Int in
                var fait = 0
                while fait < p.count {
                    let w = write(entree.ecriture, p.baseAddress!.advanced(by: fait), p.count - fait)
                    if w <= 0 { break }
                    fait += w
                }
                return fait
            }
            close(entree.ecriture)
        }
        await withCheckedContinuation { (suite: CheckedContinuation<Void, Never>) in
            DispatchQueue.global().async {
                HoteNatif.executer(entree: entree.lecture, sortie: sortie.ecriture, dependances: d)
                close(sortie.ecriture)
                close(entree.lecture)  // un écrivain encore bloqué reçoit EPIPE
                suite.resume()
            }
        }
        var tout = Data()
        var morceau = [UInt8](repeating: 0, count: 65536)
        while true {
            let n = read(sortie.lecture, &morceau, morceau.count)
            if n <= 0 { break }
            tout.append(contentsOf: morceau[0..<n])
        }
        close(sortie.lecture)
        return tout
    }

    static func hote(message: Data, _ d: DependancesHote) async -> Data {
        await hote(octets: try! Trame.encoder(message), d)
    }

    /// La réponse de l'hôte, relue comme Chrome la lit (une trame, un objet JSON).
    static func reponse(_ sortie: Data) -> ReponseRelais? {
        guard sortie.count >= 4 else { return nil }
        let n = sortie.prefix(4).withUnsafeBytes { $0.loadUnaligned(as: UInt32.self) }
        guard Int(n) == sortie.count - 4 else { return nil }
        return ReponseRelais.depuis(sortie.dropFirst(4))
    }

    static func objet(_ sortie: Data) -> [String: Any]? {
        guard sortie.count >= 4 else { return nil }
        return try? JSONSerialization.jsonObject(with: sortie.dropFirst(4)) as? [String: Any]
    }

    static func dependances(etat: URL, paquet: URL? = nil, origine: String? = IdentitesRelais.origineExtension,
                            parent: VerdictPair = .accepte, serveur: VerificateurPair = PairFactice(.accepte),
                            journal: JournalMemoire, lancer: @escaping @Sendable (URL) -> Bool = { _ in false },
                            attenteSocket: TimeInterval = 0.5, delaiReponse: TimeInterval = 20) -> DependancesHote {
        DependancesHote(etat: etat, paquetApp: paquet, origine: origine, verificateurParent: ParentFactice(parent),
                        verificateurServeur: serveur, lancerApp: lancer, journal: journal,
                        attenteSocket: attenteSocket, delaiReponse: delaiReponse)
    }

    /// Un faux Coffre.app minimal (Info.plist seul) pour que l'hôte ait un paquet.
    static func fauxPaquet(dans dossier: URL) -> URL {
        let paquet = dossier.appendingPathComponent("Coffre.app")
        let contents = paquet.appendingPathComponent("Contents")
        try! FileManager.default.createDirectory(at: contents.appendingPathComponent("Helpers"), withIntermediateDirectories: true)
        let plist: NSDictionary = ["CFBundleIdentifier": IdentitesRelais.identifiantApp]
        precondition(plist.write(to: contents.appendingPathComponent("Info.plist"), atomically: true))
        return paquet
    }
}

/// Le journal, en mémoire.
final class JournalMemoire: JournalRelais, @unchecked Sendable {
    private let verrou = NSLock()
    private var _lignes: [LigneJournal] = []

    func noter(_ ligne: LigneJournal) {
        verrou.lock(); _lignes.append(ligne); verrou.unlock()
    }

    var lignes: [LigneJournal] {
        verrou.lock(); defer { verrou.unlock() }
        return _lignes
    }

    var textes: [String] { lignes.map(\.texte) }

    func contient(_ evenement: String) -> Bool { lignes.contains { $0.evenement == evenement } }
}

struct PairFactice: VerificateurPair {
    let verdict: VerdictPair
    init(_ v: VerdictPair) { verdict = v }
    func verifier(_ jeton: JetonAudit) -> VerdictPair { verdict }
}

struct ParentFactice: VerificateurParent {
    let verdict: VerdictPair
    init(_ v: VerdictPair) { verdict = v }
    func verifier() -> VerdictPair { verdict }
}

/// Compte ce que le serveur a fait, et attend ses issues sans dormir au hasard.
final class Issues: @unchecked Sendable {
    private let verrou = NSLock()
    private var _vues: [IssueConnexion] = []
    private var _traitees: [RequeteRelais] = []

    var surIssue: @Sendable (IssueConnexion) -> Void {
        { [self] i in verrou.lock(); _vues.append(i); verrou.unlock() }
    }

    func noterTraitement(_ q: RequeteRelais) {
        verrou.lock(); _traitees.append(q); verrou.unlock()
    }

    var vues: [IssueConnexion] {
        verrou.lock(); defer { verrou.unlock() }
        return _vues
    }

    var traitees: [RequeteRelais] {
        verrou.lock(); defer { verrou.unlock() }
        return _traitees
    }

    /// Attend `n` issues au plus `delai` secondes.
    func attendre(_ n: Int, delai: TimeInterval = 10) async -> [IssueConnexion] {
        let fin = ContinuousClock.now.advanced(by: .milliseconds(Int64(delai * 1000)))
        while vues.count < n && ContinuousClock.now < fin {
            try? await Task.sleep(for: .milliseconds(20))
        }
        return vues
    }
}

/// Un client brut : connecte, écrit `octets`, lit ce qui revient (une trame, ou la fermeture).
enum ClientBrut {
    struct Echange {
        let ecriture: Result<Void, ErreurTrame>
        let lecture: Result<Data, ErreurTrame>
    }

    static func echanger(_ chemin: URL, octets: Data, delai: TimeInterval = 5) async -> Echange? {
        await withCheckedContinuation { suite in
            DispatchQueue.global().async {
                guard let s = try? SocketUnix.connecter(chemin.path) else { return suite.resume(returning: nil) }
                defer { s.fermer() }
                let e = Flux.ecrireTout(fd: s.fd, octets, echeance: ContinuousClock.now.advanced(by: .seconds(2)))
                let l = Trame.lire(fd: s.fd, delai: delai)
                suite.resume(returning: Echange(ecriture: e, lecture: l))
            }
        }
    }
}

/// Coupe une attente : rend nil si `operation` ne finit pas dans `secondes` (et l'annule).
func avecDelai<T: Sendable>(_ secondes: TimeInterval, _ operation: @escaping @Sendable () async -> T) async -> T? {
    await withTaskGroup(of: T?.self) { g in
        g.addTask { await operation() }
        g.addTask {
            try? await Task.sleep(for: .milliseconds(Int64(secondes * 1000)))
            return nil
        }
        let premier = await g.next() ?? nil
        g.cancelAll()
        return premier
    }
}
