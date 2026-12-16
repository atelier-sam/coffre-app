// Le côté app du relais : un pair n'est servi qu'après uid ET jeton d'audit ET signature, et un pair
// refusé voit sa connexion fermée SANS qu'un octet soit lu. Vraies sockets Unix, état temporaire.

import Darwin
import Foundation
import Testing
@testable import CoffreRelais

@Suite("Relais : serveur (côté app)")
struct ServeurRelaisTests {
    private func serveur(_ etat: URL, verificateur: VerificateurPair, uid: uid_t = getuid(), issues: Issues,
                         journal: JournalMemoire, lecture: TimeInterval = 2, max: Int = 8) -> ServeurRelais {
        ServeurRelais(etat: etat, verificateur: verificateur, uidAttendu: uid, journal: journal,
                      lectureRequete: lecture, connexionsMax: max, surIssue: issues.surIssue,
                      traitement: { q in
                          issues.noterTraitement(q)
                          return q == .epreuvePair ? .epreuve : .resultats([])
                      })
    }

    private let requete = try! Trame.encoder(RequeteRelais.chercher("banque").corps())

    @Test("pair accepté : la requête est lue, traitée, la réponse revient")
    func pairAccepte() async throws {
        let etat = BancRelais.etatCourt()
        defer { BancRelais.nettoyer(etat) }
        let issues = Issues(), journal = JournalMemoire()
        let s = serveur(etat, verificateur: PairFactice(.accepte), issues: issues, journal: journal)
        try s.demarrer()
        defer { s.arreter() }
        let e = try #require(await ClientBrut.echanger(s.cheminSocket, octets: requete))
        #expect(ReponseRelais.depuis(try e.lecture.get()) == .resultats([]))
        #expect(await issues.attendre(1) == [.servie(.chercher, ok: true)])
        #expect(issues.traitees == [.chercher("banque")])
        #expect(journal.contient("requête lue"))
    }

    @Test("pair REFUSÉ par la signature : fermé sans réponse, RIEN lu, rien traité")
    func pairRefuse() async throws {
        let etat = BancRelais.etatCourt()
        defer { BancRelais.nettoyer(etat) }
        let issues = Issues(), journal = JournalMemoire()
        let s = serveur(etat, verificateur: PairFactice(.refuse("banc : signature étrangère")), issues: issues, journal: journal)
        try s.demarrer()
        defer { s.arreter() }
        let e = try #require(await ClientBrut.echanger(s.cheminSocket, octets: requete))
        #expect((try? e.lecture.get()) == nil, "un pair refusé a reçu une réponse")
        #expect(await issues.attendre(1) == [.refusee("banc : signature étrangère")])
        #expect(issues.traitees.isEmpty, "la requête d'un pair refusé a été traitée")
        #expect(!journal.contient("requête lue"), "la requête d'un pair refusé a été LUE")
    }

    @Test("uid différent : refusé AVANT la signature (même une signature acceptée n'y change rien)")
    func uidDifferent() async throws {
        let etat = BancRelais.etatCourt()
        defer { BancRelais.nettoyer(etat) }
        let issues = Issues(), journal = JournalMemoire()
        let s = serveur(etat, verificateur: PairFactice(.accepte), uid: getuid() &+ 1, issues: issues, journal: journal)
        try s.demarrer()
        defer { s.arreter() }
        let e = try #require(await ClientBrut.echanger(s.cheminSocket, octets: requete))
        #expect((try? e.lecture.get()) == nil)
        let vues = await issues.attendre(1)
        #expect(vues.count == 1)
        if case .refusee(let m)? = vues.first { #expect(m.contains("uid \(getuid())")) } else { Issue.record("pas de refus : \(vues)") }
        #expect(issues.traitees.isEmpty)
        #expect(!journal.contient("requête lue"))
    }

    @Test("message au-delà d'1 Mo, ou absent dans le délai : illisible, rien traité")
    func messageIllisible() async throws {
        let etat = BancRelais.etatCourt()
        defer { BancRelais.nettoyer(etat) }
        let issues = Issues(), journal = JournalMemoire()
        let s = serveur(etat, verificateur: PairFactice(.accepte), issues: issues, journal: journal, lecture: 0.3)
        try s.demarrer()
        defer { s.arreter() }
        _ = await ClientBrut.echanger(s.cheminSocket, octets: Data(Trame.entete(BornesRelais.message + 1)), delai: 2)
        _ = await ClientBrut.echanger(s.cheminSocket, octets: Data(), delai: 2)
        let vues = await issues.attendre(2)
        #expect(vues.contains(.illisible(.longueur(UInt32(BornesRelais.message + 1)))))
        #expect(vues.contains(.illisible(.delai)))
        #expect(issues.traitees.isEmpty)
    }

    @Test("une requête refusée à l'analyse (cible pro) ne va jamais au traitement")
    func refusAnalyse() async throws {
        let etat = BancRelais.etatCourt()
        defer { BancRelais.nettoyer(etat) }
        let issues = Issues(), journal = JournalMemoire()
        let s = serveur(etat, verificateur: PairFactice(.accepte), issues: issues, journal: journal)
        try s.demarrer()
        defer { s.arreter() }
        let pro = try Trame.encoder(BancRelais.json(["action": "search", "target": "pro", "query": "banque"]))
        let e = try #require(await ClientBrut.echanger(s.cheminSocket, octets: pro))
        #expect(ReponseRelais.depuis(try e.lecture.get()) == .erreur(MessagesRelais.refusPro))
        _ = await issues.attendre(1)
        #expect(issues.traitees.isEmpty)
    }

    @Test("dossier 0700 (ramené), socket 0600 ; une socket périmée est remplacée ; un fichier inconnu fait refuser")
    func permissionsEtPeremption() throws {
        let etat = BancRelais.etatCourt()
        defer { BancRelais.nettoyer(etat) }
        #expect(chmod(etat.path, 0o755) == 0)
        let s1 = ServeurRelais(etat: etat, verificateur: PairFactice(.accepte), journal: JournalMemoire()) { _ in .ok }
        try s1.demarrer()
        var st = stat()
        #expect(lstat(etat.path, &st) == 0 && st.st_mode & 0o777 == 0o700, "dossier d'état : 0700")
        #expect(lstat(s1.cheminSocket.path, &st) == 0 && st.st_mode & 0o777 == 0o600, "socket : 0600")
        // Une instance morte sans nettoyage : la suivante reprend le chemin.
        let s2 = ServeurRelais(etat: etat, verificateur: PairFactice(.accepte), journal: JournalMemoire()) { _ in .ok }
        try s2.demarrer()
        s1.arreter()  // n'efface PAS la socket de s2 (autre inode)
        #expect(lstat(s2.cheminSocket.path, &st) == 0 && st.st_mode & S_IFMT == S_IFSOCK)
        s2.arreter()
        #expect(lstat(s2.cheminSocket.path, &st) != 0, "la socket est retirée à l'arrêt")

        FileManager.default.createFile(atPath: CheminsRelais.socket(etat: etat).path, contents: Data("x".utf8))
        let s3 = ServeurRelais(etat: etat, verificateur: PairFactice(.accepte), journal: JournalMemoire()) { _ in .ok }
        #expect(throws: ErreurSocket.self) { try s3.demarrer() }
    }

    @Test("un lien symbolique à la place du dossier d'état est refusé")
    func dossierLien() throws {
        let base = BancRelais.etatCourt()
        defer { BancRelais.nettoyer(base) }
        let vrai = base.appendingPathComponent("vrai")
        try FileManager.default.createDirectory(at: vrai, withIntermediateDirectories: false)
        let lien = base.appendingPathComponent("lien")
        try FileManager.default.createSymbolicLink(at: lien, withDestinationURL: vrai)
        let s = ServeurRelais(etat: lien, verificateur: PairFactice(.accepte), journal: JournalMemoire()) { _ in .ok }
        #expect(throws: ErreurSocket.self) { try s.demarrer() }
    }

    @Test("chemin de socket trop long : refusé, jamais tronqué")
    func cheminTropLong() {
        let long = URL(fileURLWithPath: "/tmp/coffre-banc-" + String(repeating: "x", count: 120))
        #expect(throws: ErreurSocket.cheminTropLong(long.appendingPathComponent("app.sock").path.utf8.count)) {
            _ = try SocketUnix.adresse(long.appendingPathComponent("app.sock").path)
        }
    }

    @Test("saturation : au-delà du maximum, fermé sans être lu")
    func saturation() async throws {
        let etat = BancRelais.etatCourt()
        defer { BancRelais.nettoyer(etat) }
        let issues = Issues(), journal = JournalMemoire()
        // Un traitement qui ne rend pas la main tant qu'on ne l'a pas libéré.
        let verrou = DispatchSemaphore(value: 0)
        let s = ServeurRelais(etat: etat, verificateur: PairFactice(.accepte), journal: journal, lectureRequete: 2,
                              connexionsMax: 1, surIssue: issues.surIssue) { q in
            issues.noterTraitement(q)
            await withCheckedContinuation { (c: CheckedContinuation<Void, Never>) in
                DispatchQueue.global().async { verrou.wait(); c.resume() }
            }
            return .ok
        }
        try s.demarrer()
        defer { s.arreter() }
        async let premier = ClientBrut.echanger(s.cheminSocket, octets: requete, delai: 5)
        while issues.traitees.isEmpty { try await Task.sleep(for: .milliseconds(20)) }
        let second = try #require(await ClientBrut.echanger(s.cheminSocket, octets: requete, delai: 2))
        #expect((try? second.lecture.get()) == nil)
        verrou.signal()
        _ = await premier
        let vues = await issues.attendre(2)
        #expect(vues.contains { if case .refusee(let m) = $0 { m.hasPrefix("saturé") } else { false } })
        #expect(issues.traitees.count == 1)
    }
}
