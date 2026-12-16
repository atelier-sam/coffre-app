// L'hôte natif, en processus : un message sur son entrée, une réponse sur sa sortie. Ce qu'il fait
// SANS l'app (ping, refus), ce qu'il exige avant d'écrire (origine, parent Chrome, SERVEUR établi), et
// le lancement de l'app quand sa socket manque.

import Darwin
import Foundation
import Testing
@testable import CoffreRelais

@Suite("Relais : hôte natif")
struct HoteNatifTests {
    private func demarrer(_ etat: URL, issues: Issues, journal: JournalMemoire = JournalMemoire()) throws -> ServeurRelais {
        let s = ServeurRelais(etat: etat, verificateur: PairFactice(.accepte), journal: journal, lectureRequete: 2,
                              surIssue: issues.surIssue) { q in
            issues.noterTraitement(q)
            switch q {
            case .chercher: return .resultats([ResultatRecherche(id: "a1", name: "n", username: "u", url: "l")])
            case .enregistrer: return .enregistre(MessagesRelais.ajoute)
            case .epreuvePair: return .epreuve
            default: return .ok
            }
        }
        try s.demarrer()
        return s
    }

    private let recherche = BancRelais.json(["action": "search", "target": "perso", "query": "banque"])

    @Test("ping : répondu par l'hôte seul, sans app ni socket (forme de l'hôte Python)")
    func ping() async throws {
        let etat = BancRelais.etatCourt()
        defer { BancRelais.nettoyer(etat) }
        let lancements = Compte()
        let journal = JournalMemoire()
        let paquet = BancRelais.fauxPaquet(dans: etat)
        let sortie = await BancRelais.hote(message: BancRelais.json(["action": "ping"]),
                                            BancRelais.dependances(etat: etat, paquet: paquet, journal: journal,
                                                                   lancer: { _ in lancements.plus() }))
        let o = try #require(BancRelais.objet(sortie))
        #expect(Set(o.keys) == ["ok", "dashboard"])
        #expect(BancRelais.reponse(sortie) == .ping(dashboard: true))
        #expect(lancements.valeur == 0)
    }

    @Test("cible pro : refusée par l'hôte, l'app n'est ni lancée ni contactée")
    func proRefuseeSansApp() async throws {
        let etat = BancRelais.etatCourt()
        defer { BancRelais.nettoyer(etat) }
        let issues = Issues(), lancements = Compte()
        let s = try demarrer(etat, issues: issues)
        defer { s.arreter() }
        for m in [BancRelais.json(["action": "search", "target": "pro", "query": "banque"]),
                  BancRelais.json(["target": "pro", "url": "https://a.test", "username": "u", "password": "p"])] {
            let sortie = await BancRelais.hote(message: m, BancRelais.dependances(
                etat: etat, paquet: BancRelais.fauxPaquet(dans: etat), journal: JournalMemoire(),
                lancer: { _ in lancements.plus() }))
            #expect(BancRelais.reponse(sortie) == .erreur(MessagesRelais.refusPro))
        }
        try await Task.sleep(for: .milliseconds(200))
        #expect(issues.vues.isEmpty, "l'app a été contactée pour une cible pro")
        #expect(lancements.valeur == 0)
    }

    @Test("parent qui n'est pas Chrome : refusé, RIEN n'est envoyé ni lancé")
    func parentRefuse() async throws {
        let etat = BancRelais.etatCourt()
        defer { BancRelais.nettoyer(etat) }
        let issues = Issues(), lancements = Compte()
        let s = try demarrer(etat, issues: issues)
        defer { s.arreter() }
        let sortie = await BancRelais.hote(message: recherche, BancRelais.dependances(
            etat: etat, paquet: BancRelais.fauxPaquet(dans: etat), parent: .refuse("lancé par bash (banc)"),
            journal: JournalMemoire(), lancer: { _ in lancements.plus() }))
        let r = try #require(BancRelais.reponse(sortie))
        #expect(r.motif?.contains("lancé par bash (banc)") == true, "\(r)")
        try await Task.sleep(for: .milliseconds(200))
        #expect(issues.vues.isEmpty, "un hôte lancé hors de Chrome a parlé à l'app")
        #expect(lancements.valeur == 0)
    }

    @Test("origine qui n'est pas l'extension : refusée")
    func origineRefusee() async throws {
        let etat = BancRelais.etatCourt()
        defer { BancRelais.nettoyer(etat) }
        let issues = Issues()
        let s = try demarrer(etat, issues: issues)
        defer { s.arreter() }
        for origine in [nil, "chrome-extension://aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa/"] {
            let sortie = await BancRelais.hote(message: recherche, BancRelais.dependances(
                etat: etat, paquet: BancRelais.fauxPaquet(dans: etat), origine: origine, journal: JournalMemoire()))
            #expect(BancRelais.reponse(sortie) == .erreur(HoteNatif.motifsDeRefus.origine))
        }
        try await Task.sleep(for: .milliseconds(200))
        #expect(issues.vues.isEmpty)
    }

    @Test("relais complet : la requête normalisée arrive à l'app, sa réponse revient à Chrome")
    func relaisComplet() async throws {
        let etat = BancRelais.etatCourt()
        defer { BancRelais.nettoyer(etat) }
        let issues = Issues()
        let s = try demarrer(etat, issues: issues)
        defer { s.arreter() }
        let sortie = await BancRelais.hote(message: recherche, BancRelais.dependances(
            etat: etat, paquet: BancRelais.fauxPaquet(dans: etat), journal: JournalMemoire()))
        #expect(BancRelais.reponse(sortie) == .resultats([ResultatRecherche(id: "a1", name: "n", username: "u", url: "l")]))
        #expect(issues.traitees == [.chercher("banque")])
    }

    @Test("l'app REFUSE l'hôte : Chrome lit qu'elle a fermé sans répondre, pas une panne d'envoi")
    func appRefuseLHote() async throws {
        let etat = BancRelais.etatCourt()
        defer { BancRelais.nettoyer(etat) }
        let issues = Issues()
        let s = ServeurRelais(etat: etat, verificateur: PairFactice(.refuse("banc : hôte étranger")), journal: JournalMemoire(),
                              surIssue: issues.surIssue) { q in issues.noterTraitement(q); return .ok }
        try s.demarrer()
        defer { s.arreter() }
        let sortie = await BancRelais.hote(message: recherche, BancRelais.dependances(
            etat: etat, paquet: BancRelais.fauxPaquet(dans: etat), journal: JournalMemoire()))
        #expect(BancRelais.reponse(sortie) == .erreur(HoteNatif.motifsDeRefus.sansReponse))
        #expect(await issues.attendre(1) == [.refusee("banc : hôte étranger")])
        #expect(issues.traitees.isEmpty)
    }

    @Test("app non lancée : l'hôte lance SON paquet, attend la socket, puis relaie")
    func lanceLApp() async throws {
        let etat = BancRelais.etatCourt()
        defer { BancRelais.nettoyer(etat) }
        let issues = Issues()
        let paquet = BancRelais.fauxPaquet(dans: etat)
        let lance = Boite<ServeurRelais>()
        let sortie = await BancRelais.hote(message: recherche, BancRelais.dependances(
            etat: etat, paquet: paquet, journal: JournalMemoire(),
            lancer: { p in
                // « L'app » démarre un peu plus tard, comme une vraie.
                guard p == paquet else { return false }
                DispatchQueue.global().asyncAfter(deadline: .now() + 0.3) {
                    let s = ServeurRelais(etat: etat, verificateur: PairFactice(.accepte), journal: JournalMemoire(),
                                          surIssue: issues.surIssue) { q in issues.noterTraitement(q); return .resultats([]) }
                    try? s.demarrer()
                    lance.poser(s)
                }
                return true
            }, attenteSocket: 5))
        defer { lance.valeur?.arreter() }
        #expect(BancRelais.reponse(sortie) == .resultats([]))
        #expect(issues.traitees == [.chercher("banque")])
    }

    @Test("app lancée mais muette : l'attente de la socket est BORNÉE, et le refus le dit")
    func appMuette() async throws {
        let etat = BancRelais.etatCourt()
        defer { BancRelais.nettoyer(etat) }
        let debut = ContinuousClock.now
        let sortie = await BancRelais.hote(message: recherche, BancRelais.dependances(
            etat: etat, paquet: BancRelais.fauxPaquet(dans: etat), journal: JournalMemoire(),
            lancer: { _ in true }, attenteSocket: 0.5))
        #expect(BancRelais.reponse(sortie) == .erreur(HoteNatif.motifsDeRefus.absente))
        #expect(debut.duration(to: .now) >= .milliseconds(500), "refusé sans avoir attendu la socket")
        #expect(debut.duration(to: .now) < .seconds(10))
    }

    @Test("socket tenue par un AUTRE programme : l'hôte le voit et n'écrit RIEN (le mot de passe ne part pas)")
    func squatteur() async throws {
        let etat = BancRelais.etatCourt()
        defer { BancRelais.nettoyer(etat) }
        // Le squatteur : écoute le chemin de l'app et compte ce qu'il reçoit.
        let ecoute = try SocketUnix.ecouter(etat: etat)
        let recus = Compte()
        let fini = DispatchSemaphore(value: 0)
        DispatchQueue.global().async {
            var p = pollfd(fd: ecoute.fd, events: Int16(POLLIN), revents: 0)
            if poll(&p, 1, 5000) > 0 {
                let c = accept(ecoute.fd, nil, nil)
                var t = [UInt8](repeating: 0, count: 65536)
                var q = pollfd(fd: c, events: Int16(POLLIN), revents: 0)
                while poll(&q, 1, 1000) > 0 {
                    let n = read(c, &t, t.count)
                    if n <= 0 { break }
                    for _ in 0..<n { recus.plus() }
                }
                close(c)
            }
            fini.signal()
        }
        let capture = BancRelais.json(["target": "perso", "url": BancRelais.temoins.url, "username": "u",
                                       "password": BancRelais.temoins.motDePasse])
        let sortie = await BancRelais.hote(message: capture, BancRelais.dependances(
            etat: etat, paquet: BancRelais.fauxPaquet(dans: etat), serveur: PairFactice(.refuse("banc : pas Coffre.app")),
            journal: JournalMemoire()))
        await withCheckedContinuation { (c: CheckedContinuation<Void, Never>) in
            DispatchQueue.global().async { fini.wait(); c.resume() }
        }
        ecoute.fermer()
        let r = try #require(BancRelais.reponse(sortie))
        #expect(r.motif?.contains("rien n'a été envoyé") == true, "\(r)")
        #expect(recus.valeur == 0, "l'hôte a écrit \(recus.valeur) octets à un serveur refusé")
    }

    @Test("message de plus d'1 Mo : refusé SANS être lu ni relayé")
    func messageTropLong() async throws {
        let etat = BancRelais.etatCourt()
        defer { BancRelais.nettoyer(etat) }
        let issues = Issues()
        let s = try demarrer(etat, issues: issues)
        defer { s.arreter() }
        // Un ping valide, bourré d'espaces jusqu'à dépasser la borne : lu, il serait servi.
        var corps = Data(#"{"action":"ping"}"#.utf8)
        corps.append(Data(repeating: 0x20, count: BornesRelais.message + 1 - corps.count))
        var octets = Data(Trame.entete(corps.count))
        octets.append(corps)
        let sortie = await BancRelais.hote(octets: octets, BancRelais.dependances(
            etat: etat, paquet: BancRelais.fauxPaquet(dans: etat), journal: JournalMemoire()))
        #expect(BancRelais.reponse(sortie) == .erreur(MessagesRelais.messageIllisible))
        #expect(issues.vues.isEmpty)
    }

    @Test("rien sur l'entrée : aucune réponse (comme l'hôte Python)")
    func entreeVide() async {
        let etat = BancRelais.etatCourt()
        defer { BancRelais.nettoyer(etat) }
        let sortie = await BancRelais.hote(octets: Data(), BancRelais.dependances(etat: etat, journal: JournalMemoire()))
        #expect(sortie.isEmpty)
    }

    @Test("épreuve du pair : sans contrôle du parent, mais SANS lancer l'app")
    func epreuvePair() async throws {
        let etat = BancRelais.etatCourt()
        defer { BancRelais.nettoyer(etat) }
        let lancements = Compte()
        let m = BancRelais.json(["action": "epreuve-pair"])
        let absente = await BancRelais.hote(message: m, BancRelais.dependances(
            etat: etat, paquet: BancRelais.fauxPaquet(dans: etat), parent: .refuse("bash"), journal: JournalMemoire(),
            lancer: { _ in lancements.plus() }))
        #expect(BancRelais.reponse(absente) == .erreur(HoteNatif.motifsDeRefus.absente))
        #expect(lancements.valeur == 0)
        let issues = Issues()
        let s = try demarrer(etat, issues: issues)
        defer { s.arreter() }
        let servie = await BancRelais.hote(message: m, BancRelais.dependances(
            etat: etat, paquet: BancRelais.fauxPaquet(dans: etat), parent: .refuse("bash"), journal: JournalMemoire()))
        #expect(BancRelais.reponse(servie) == .epreuve)
    }

    @Test("paquet englobant : Contents/Helpers d'un Coffre.app, et rien d'autre")
    func paquetEnglobant() throws {
        let etat = BancRelais.etatCourt()
        defer { BancRelais.nettoyer(etat) }
        let paquet = BancRelais.fauxPaquet(dans: etat)
        let hote = paquet.appendingPathComponent("Contents/Helpers/coffre-hote-natif")
        FileManager.default.createFile(atPath: hote.path, contents: Data())
        #expect(HoteNatif.paquetEnglobant(executable: hote).map(cheminReel) == cheminReel(paquet))
        #expect(HoteNatif.paquetEnglobant(executable: etat.appendingPathComponent("coffre-hote-natif")) == nil)
        let plist: NSDictionary = ["CFBundleIdentifier": "com.exemple.autre"]
        #expect(plist.write(to: paquet.appendingPathComponent("Contents/Info.plist"), atomically: true))
        #expect(HoteNatif.paquetEnglobant(executable: hote) == nil, "un autre paquet n'est pas Coffre.app")
    }
}

final class Compte: @unchecked Sendable {
    private let verrou = NSLock()
    private var n = 0
    @discardableResult func plus() -> Bool {
        verrou.lock(); n += 1; verrou.unlock()
        return true
    }
    var valeur: Int {
        verrou.lock(); defer { verrou.unlock() }
        return n
    }
}

final class Boite<T>: @unchecked Sendable {
    private let verrou = NSLock()
    private var _v: T?
    func poser(_ v: T) { verrou.lock(); _v = v; verrou.unlock() }
    var valeur: T? {
        verrou.lock(); defer { verrou.unlock() }
        return _v
    }
}
