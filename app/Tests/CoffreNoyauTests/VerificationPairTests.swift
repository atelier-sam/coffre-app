// Les vérifications RÉELLES (Security, noyau), dans leurs deux branches. La branche positive avec les
// exigences de PRODUCTION se prouve sur les binaires signés (construire.sh : le vrai hôte accepté, une
// copie re-signée ad hoc refusée) ; ici, contrôle positif avec l'exigence DÉSIGNÉE du processus même.

import AppKit
import Darwin
import Foundation
import Security
import Testing
@testable import CoffreRelais

@Suite("Relais : vérification réelle des pairs et du parent")
struct VerificationPairTests {
    /// L'exigence désignée d'un code en cours d'exécution (celle que sa signature déclare).
    static func exigenceDesignee(pid: pid_t) throws -> String {
        var code: SecCode?
        try #require(SecCodeCopyGuestWithAttributes(nil, [kSecGuestAttributePid: NSNumber(value: pid)] as CFDictionary,
                                                    [], &code) == errSecSuccess)
        var statique: SecStaticCode?
        try #require(SecCodeCopyStaticCode(try #require(code), [], &statique) == errSecSuccess)
        var r: SecRequirement?
        try #require(SecCodeCopyDesignatedRequirement(try #require(statique), [], &r) == errSecSuccess)
        var texte: CFString?
        try #require(SecRequirementCopyString(try #require(r), [], &texte) == errSecSuccess)
        return try #require(texte) as String
    }

    /// Le jeton d'audit que CE processus présente comme pair (client et serveur dans le processus).
    static func propreJeton() throws -> JetonAudit {
        let etat = BancRelais.etatCourt()
        defer { BancRelais.nettoyer(etat) }
        let ecoute = try SocketUnix.ecouter(etat: etat)
        defer { ecoute.fermer() }
        let client = try SocketUnix.connecter(CheminsRelais.socket(etat: etat).path)
        defer { client.fermer() }
        var p = pollfd(fd: ecoute.fd, events: Int16(POLLIN), revents: 0)
        _ = poll(&p, 1, 2000)
        let c = accept(ecoute.fd, nil, nil)
        try #require(c >= 0)
        defer { close(c) }
        #expect(IdentitePair.uid(c) == getuid())
        return try #require(IdentitePair.jeton(c))
    }

    @Test("jeton d'audit : il désigne bien le pair (pid, euid)")
    func jetonDesigneLePair() throws {
        let j = try Self.propreJeton()
        #expect(j.pid == getpid())
        #expect(j.euid == geteuid())
        #expect(j.donnees.count == MemoryLayout<audit_token_t>.size)
    }

    @Test("exigence de PRODUCTION de l'hôte : ce processus (non signé par le titulaire du certificat) est REFUSÉ")
    func exigenceProductionRefuse() throws {
        let v = VerificateurPairSec(exigence: IdentitesRelais.exigenceHote, chemin: nil)
        guard case .refuse(let m) = v.verifier(try Self.propreJeton()) else {
            Issue.record("un processus de banc satisfait l'exigence de l'hôte")
            return
        }
        #expect(m.contains("ne satisfait pas l'exigence"), "\(m)")
        #expect(IdentitesRelais.exigenceHote ==
            #"anchor apple generic and certificate leaf[subject.OU] = "YU42B35YS4" and identifier "com.atelier-sam.coffre.hote-natif""#,
            "l'exigence doit être celle de SESSION.md § 4, mot pour mot")
    }

    @Test("contrôle positif : l'exigence désignée du processus l'accepte ; un chemin étranger le refuse")
    func controlePositifEtChemin() throws {
        let j = try Self.propreJeton()
        let dr = try Self.exigenceDesignee(pid: getpid())
        #expect(VerificateurPairSec(exigence: dr, chemin: nil).verifier(j) == .accepte, "la garde refuserait toujours")
        let etranger = URL(fileURLWithPath: "/System/Applications/Calculator.app")
        guard case .refuse(let m) = VerificateurPairSec(exigence: dr, chemin: etranger).verifier(j) else {
            Issue.record("un pair hors du chemin épinglé est accepté")
            return
        }
        #expect(m.contains("hors de"), "\(m)")
        // Son propre chemin (celui que Security lui prête) : accepté.
        var code: SecCode?
        #expect(SecCodeCopySelf([], &code) == errSecSuccess)
        var statique: SecStaticCode?
        #expect(SecCodeCopyStaticCode(code!, [], &statique) == errSecSuccess)
        var url: CFURL?
        #expect(SecCodeCopyPath(statique!, [], &url) == errSecSuccess)
        #expect(VerificateurPairSec(exigence: dr, chemin: url! as URL).verifier(j) == .accepte)
    }

    @Test("un python3 qui se connecte est REFUSÉ par la vraie vérification, sans que rien soit lu ni servi")
    func python3Refuse() async throws {
        let etat = BancRelais.etatCourt()
        defer { BancRelais.nettoyer(etat) }
        let issues = Issues(), journal = JournalMemoire()
        let s = ServeurRelais(etat: etat, verificateur: VerificateurPairSec(exigence: IdentitesRelais.exigenceHote, chemin: nil),
                              journal: journal, lectureRequete: 2, surIssue: issues.surIssue) { q in
            issues.noterTraitement(q)
            return .resultats([ResultatRecherche(id: "x", name: "fuite", username: "fuite", url: "fuite")])
        }
        try s.demarrer()
        defer { s.arreter() }
        // Ce qu'un agent ferait : se connecter et demander une recherche, comme l'hôte.
        let script = """
        import socket, struct, sys
        s = socket.socket(socket.AF_UNIX)
        s.connect(sys.argv[1])
        m = b'{"action":"search","target":"perso","query":"banque"}'
        try:
            s.sendall(struct.pack("=I", len(m)) + m)
        except OSError:
            pass
        s.settimeout(5)
        try:
            recu = s.recv(65536)
        except OSError:
            recu = b""
        print(len(recu))
        """
        let sortie = try await Self.python(["-I", "-c", script, s.cheminSocket.path])
        #expect(sortie == "0", "python3 a reçu \(sortie) octets")
        let vues = await issues.attendre(1)
        guard case .refusee(let m)? = vues.first else {
            Issue.record("python3 n'a pas été refusé : \(vues)")
            return
        }
        #expect(m.contains("ne satisfait pas l'exigence"), "\(m)")
        #expect(issues.traitees.isEmpty)
        #expect(!journal.contient("requête lue"))
    }

    @Test("côté CLIENT, le jeton lu est celui du SERVEUR (l'hôte vérifie bien l'app, pas lui-même)")
    func jetonDuServeurCoteClient() async throws {
        let etat = BancRelais.etatCourt()
        defer { BancRelais.nettoyer(etat) }
        let chemin = CheminsRelais.socket(etat: etat).path
        let script = """
        import os, socket, sys, time
        s = socket.socket(socket.AF_UNIX)
        s.bind(sys.argv[1])
        s.listen(1)
        print(os.getpid(), flush=True)
        c, _ = s.accept()
        time.sleep(1)
        """
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
        p.arguments = ["-I", "-c", script, chemin]
        p.environment = ["PATH": "/usr/bin:/bin", "HOME": etat.path]
        let tube = Pipe()
        p.standardOutput = tube
        try p.run()
        defer { p.terminate(); p.waitUntilExit() }
        // Attendue hors du groupe coopératif : python3 peut mettre des secondes à démarrer sous charge.
        let lecture = tube.fileHandleForReading
        let premiere = await withCheckedContinuation { (c: CheckedContinuation<Data, Never>) in
            DispatchQueue.global().async { c.resume(returning: lecture.availableData) }
        }
        let ligne = try #require(String(data: premiere, encoding: .utf8))
        let pidServeur = try #require(pid_t(ligne.trimmingCharacters(in: .whitespacesAndNewlines)))
        let client = try SocketUnix.connecter(chemin)
        defer { client.fermer() }
        let j = try #require(IdentitePair.jeton(client.fd))
        #expect(j.pid == pidServeur && j.pid != getpid(), "le client lit un autre jeton que celui du serveur")
        // Et l'exigence de l'APP le refuse : un squatteur de la socket ne reçoit rien de l'hôte.
        guard case .refuse = VerificateurPairSec(exigence: IdentitesRelais.exigenceApp, chemin: nil).verifier(j) else {
            Issue.record("un serveur python3 satisfait l'exigence de l'app")
            return
        }
    }

    // MARK: - Parent

    @Test("parent RÉEL de ce banc : ce n'est pas Chrome ⇒ refusé, en nommant le parent")
    func parentPasChrome() {
        guard case .refuse(let m) = VerificateurParentChrome().verifier() else {
            Issue.record("le parent du banc passe pour Chrome")
            return
        }
        #expect(m.contains("hors de Chrome"), "\(m)")
    }

    @Test("contrôle positif du parent : son exigence désignée l'accepte ; un parent qui change est refusé")
    func parentPositifEtChangement() throws {
        let p = getppid()
        let dr = try Self.exigenceDesignee(pid: p)
        let v = VerificateurParentChrome(exigence: dr, parent: { p })
        let args = ArgumentsProcessus.lire(pid: p) ?? []
        if ArgumentsProcessus.optionInterdite(args) == nil {
            #expect(v.verifier() == .accepte, "la garde du parent refuserait toujours")
        }
        let bascule = Bascule(premier: p)
        let change = VerificateurParentChrome(exigence: dr, parent: { bascule.suivant() })
        guard case .refuse(let m) = change.verifier() else {
            Issue.record("un parent remplacé pendant le contrôle est accepté")
            return
        }
        #expect(m.contains("changé") || m.contains("aucun parent"), "\(m)")
        #expect(VerificateurParentChrome(exigence: dr, parent: { 1 }).verifier() != .accepte, "launchd n'est pas Chrome")
    }

    @Test("signature vue par le noyau : seul un Chrome Developer ID de Google, intact, passe ; un nom d'équipe usurpé non")
    func signatureDuNoyau() throws {
        let bon = SignatureNoyau(drapeaux: 0x2201_7b01, categorie: 6, identifiant: "com.google.Chrome", equipe: "EQHXZ8M8AV")
        let juge = { (change: (inout SignatureNoyau) -> Void) in
            var s = bon
            change(&s)
            return s.est(identifiant: "com.google.Chrome", equipe: "EQHXZ8M8AV")
        }
        #expect(juge { _ in })
        #expect(!juge { $0.categorie = 0 }, "équipe écrite par un certificat fabriqué")
        #expect(!juge { $0.categorie = 3 }, "signature de développement")
        #expect(!juge { $0.drapeaux &= ~1 }, "pages altérées")
        #expect(!juge { $0.drapeaux &= ~0x1_0000 }, "sans runtime renforcé")
        #expect(!juge { $0.drapeaux |= 0x1000_0000 }, "passé par un débogueur")
        #expect(!juge { $0.identifiant = "com.google.Chrome.canary" })
        #expect(!juge { $0.equipe = "YU42B35YS4" })
        #expect(SignatureNoyau.lire(pid: 1 << 30) == nil, "processus absent")
        // Le vrai Chrome de cette session, s'il tourne : mis à jour depuis son lancement ou non, il est accepté.
        for app in NSRunningApplication.runningApplications(withBundleIdentifier: "com.google.Chrome") {
            let p = app.processIdentifier
            guard let args = ArgumentsProcessus.lire(pid: p), ArgumentsProcessus.optionInterdite(args) == nil else { continue }
            #expect(VerificateurParentChrome(exigence: IdentitesRelais.exigenceChrome, parent: { p }).verifier() == .accepte)
        }
    }

    @Test("arguments d'un processus (KERN_PROCARGS2) : lus, et les options interdites reconnues par leur NOM")
    func argumentsProcessus() throws {
        let miens = try #require(ArgumentsProcessus.lire(pid: getpid()))
        #expect(miens == CommandLine.arguments)
        var brut: [UInt8] = withUnsafeBytes(of: Int32(3)) { Array($0) }
        brut += Array("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome".utf8) + [0, 0, 0, 0]
        for a in ["chrome", "--user-data-dir=/tmp/x", "--flag"] { brut += Array(a.utf8) + [0] }
        brut += Array("PATH=/usr/bin".utf8) + [0]
        let lus = try #require(ArgumentsProcessus.analyser(brut))
        #expect(lus == ["chrome", "--user-data-dir=/tmp/x", "--flag"])
        #expect(ArgumentsProcessus.optionInterdite(lus) == "--user-data-dir")
        #expect(ArgumentsProcessus.optionInterdite(["chrome", "--remote-debugging-port", "9222"]) == "--remote-debugging-port")
        #expect(ArgumentsProcessus.optionInterdite(["chrome", "--flag-switches-begin", "--flag-switches-end"]) == nil)
        #expect(ArgumentsProcessus.optionInterdite(["--user-data-dir"]) == nil, "argv[0] n'est pas une option")
        #expect(ArgumentsProcessus.analyser([1, 0]) == nil)
    }

    static func python(_ arguments: [String]) async throws -> String {
        try await withCheckedThrowingContinuation { suite in
            DispatchQueue.global().async {
                let p = Process()
                p.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
                p.arguments = arguments
                p.environment = ["PATH": "/usr/bin:/bin", "HOME": NSTemporaryDirectory()]
                let o = Pipe()
                p.standardOutput = o
                p.standardError = FileHandle.nullDevice
                do {
                    try p.run()
                } catch {
                    return suite.resume(throwing: error)
                }
                let d = o.fileHandleForReading.readDataToEndOfFile()
                p.waitUntilExit()
                suite.resume(returning: String(decoding: d, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines))
            }
        }
    }
}

private final class Bascule: @unchecked Sendable {
    private let verrou = NSLock()
    private var appels = 0
    let premier: pid_t
    init(premier: pid_t) { self.premier = premier }
    func suivant() -> pid_t {
        verrou.lock(); defer { verrou.unlock() }
        appels += 1
        return appels == 1 ? premier : 1
    }
}
