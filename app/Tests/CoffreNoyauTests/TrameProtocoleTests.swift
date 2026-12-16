// La trame de la messagerie native (4 octets d'ordre natif + JSON, 1 Mo au plus dans les deux sens) et
// l'analyse des messages, dans l'ORDRE des contrôles de l'hôte Python (cli/coffre_cli/hote_natif.py).

import Darwin
import Foundation
import Testing
@testable import CoffreRelais

@Suite("Relais : trame et protocole")
struct TrameProtocoleTests {
    // MARK: - Trame

    @Test("en-tête : 4 octets, ordre NATIF (celui de Chrome)")
    func enteteNatif() {
        let d = try! Trame.encoder(Data("{}".utf8))
        #expect(d.count == 6)
        #expect(Array(d.prefix(4)) == withUnsafeBytes(of: UInt32(2)) { Array($0) })
        #expect(Array(d.prefix(4)) == [2, 0, 0, 0], "ordre natif d'un Mac (petit-boutiste)")
    }

    @Test("aller-retour par un tube")
    func allerRetour() {
        let t = BancRelais.tube()
        defer { close(t.lecture); close(t.ecriture) }
        let corps = Data(#"{"action":"ping"}"#.utf8)
        #expect((try? Trame.ecrire(corps, fd: t.ecriture, delai: 1).get()) != nil)
        #expect((try? Trame.lire(fd: t.lecture, delai: 1).get()) == corps)
    }

    @Test("longueur au-delà d'1 Mo : refusée SANS lire le corps (il reste dans le tube)")
    func longueurHorsBorneNonLue() {
        let t = BancRelais.tube()
        defer { close(t.lecture); close(t.ecriture) }
        let n = BornesRelais.message + 1
        var entete = Trame.entete(n)
        #expect(write(t.ecriture, &entete, 4) == 4)
        var suite: [UInt8] = Array("CORPS".utf8)
        #expect(write(t.ecriture, &suite, suite.count) == suite.count)
        #expect(Trame.lire(fd: t.lecture, delai: 1) == .failure(.longueur(UInt32(n))))
        // Lecture NON bloquante : si le corps a été consommé, elle rend -1 (EAGAIN) au lieu d'attendre.
        #expect(fcntl(t.lecture, F_SETFL, fcntl(t.lecture, F_GETFL) | O_NONBLOCK) == 0)
        var reste = [UInt8](repeating: 0, count: 16)
        #expect(read(t.lecture, &reste, 16) == 5, "le corps a été lu malgré une longueur refusée")
    }

    @Test("longueur nulle refusée ; 1 Mo tout juste accepté")
    func bornesExactes() {
        let t = BancRelais.tube()
        defer { close(t.lecture); close(t.ecriture) }
        var zero = Trame.entete(0)
        #expect(write(t.ecriture, &zero, 4) == 4)
        #expect(Trame.lire(fd: t.lecture, delai: 1) == .failure(.longueur(0)))
        #expect((try? Trame.encoder(Data(count: BornesRelais.message))) != nil)
        #expect(throws: ErreurTrame.tropLong(BornesRelais.message + 1)) {
            try Trame.encoder(Data(count: BornesRelais.message + 1))
        }
    }

    @Test("fin de flux, en-tête incomplet, corps tronqué, délai : chacun nommé")
    func echecsNommes() {
        let a = BancRelais.tube()
        close(a.ecriture)
        #expect(Trame.lire(fd: a.lecture, delai: 1) == .failure(.finDeFlux))
        close(a.lecture)

        let b = BancRelais.tube()
        var deux: [UInt8] = [1, 0]
        _ = write(b.ecriture, &deux, 2)
        close(b.ecriture)
        #expect(Trame.lire(fd: b.lecture, delai: 1) == .failure(.enteteIncomplet))
        close(b.lecture)

        let c = BancRelais.tube()
        var e = Trame.entete(10)
        _ = write(c.ecriture, &e, 4)
        var trois: [UInt8] = [1, 2, 3]
        _ = write(c.ecriture, &trois, 3)
        close(c.ecriture)
        #expect(Trame.lire(fd: c.lecture, delai: 1) == .failure(.tronque(attendu: 10, recu: 3)))
        close(c.lecture)

        let d = BancRelais.tube()
        defer { close(d.lecture); close(d.ecriture) }
        let debut = ContinuousClock.now
        #expect(Trame.lire(fd: d.lecture, delai: 0.2) == .failure(.delai))
        #expect(debut.duration(to: .now) < .seconds(2))
    }

    // MARK: - Analyse

    private func analyser(_ o: [String: Any]) -> AnalyseRelais {
        AnalyseRelais.analyser(BancRelais.json(o)).analyse
    }

    @Test("recherche : pro refusée (R2), cible inconnue, requête courte — l'ordre de l'hôte Python")
    func recherche() {
        #expect(analyser(["action": "search", "target": "perso", "query": "  banque "]) == .requete(.chercher("banque")))
        #expect(analyser(["action": "search", "target": "pro", "query": "banque"]) == .refus(.erreur(MessagesRelais.refusPro)))
        // Python contrôle la cible AVANT la longueur : pro + requête courte ⇒ refus pro.
        #expect(analyser(["action": "search", "target": "pro", "query": "a"]) == .refus(.erreur(MessagesRelais.refusPro)))
        #expect(analyser(["action": "search", "query": "banque"]) == .refus(.erreur(MessagesRelais.cibleInconnue)))
        #expect(analyser(["action": "search", "target": "perso", "query": " a "]) == .refus(.erreur(MessagesRelais.requeteCourte)))
        #expect(analyser(["action": "search", "target": "perso"]) == .refus(.erreur(MessagesRelais.requeteCourte)))
        #expect(analyser(["action": "search", "target": "perso", "query": 42]) == .refus(.erreur(MessagesRelais.champInvalide)))
        let longue = String(repeating: "b", count: BornesRelais.requete + 1)
        #expect(analyser(["action": "search", "target": "perso", "query": longue]).estRefus)
    }

    @Test("enregistrement (action absente) : champs manquants AVANT la cible, puis pro, puis cible inconnue")
    func enregistrement() {
        let complet: [String: Any] = ["target": "perso", "url": " https://exemple.test/a ", "username": "alice",
                                      "password": "p w", "note": " n ", "name": "Titre"]
        #expect(analyser(complet) == .requete(.enregistrer(SaisieSite(url: "https://exemple.test/a", identifiant: "alice",
                                                                      motDePasse: "p w", note: "n"))))
        var pro = complet; pro["target"] = "pro"
        #expect(analyser(pro) == .refus(.erreur(MessagesRelais.refusPro)))
        var proSansMdp = pro; proSansMdp["password"] = ""
        #expect(analyser(proSansMdp) == .refus(.erreur(MessagesRelais.urlOuMotDePasseManquant)), "Python : champs d'abord")
        var sansUrl = complet; sansUrl["url"] = "   "
        #expect(analyser(sansUrl) == .refus(.erreur(MessagesRelais.urlOuMotDePasseManquant)))
        var inconnue = complet; inconnue["target"] = "off"
        #expect(analyser(inconnue) == .refus(.erreur(MessagesRelais.cibleInconnue)))
        var nul = complet; nul["username"] = NSNull()
        #expect(analyser(nul) == .requete(.enregistrer(SaisieSite(url: "https://exemple.test/a", identifiant: "",
                                                                  motDePasse: "p w", note: "n"))))
        var nombre = complet; nombre["password"] = 1234
        #expect(analyser(nombre) == .refus(.erreur(MessagesRelais.champInvalide)))
        var explicite = complet; explicite["action"] = "save"
        #expect(analyser(explicite) == analyser(complet))
    }

    @Test("actions : ping, open-dashboard ET open-app, épreuve ; une action inconnue n'écrit RIEN")
    func actions() {
        #expect(analyser(["action": "ping"]) == .requete(.ping))
        #expect(analyser(["action": "open-dashboard"]) == .requete(.ouvrirApp))
        #expect(analyser(["action": "open-app"]) == .requete(.ouvrirApp))
        #expect(analyser(["action": "epreuve-pair"]) == .requete(.epreuvePair))
        var capture: [String: Any] = ["target": "perso", "url": "https://x.test", "password": "p", "action": "export"]
        #expect(analyser(capture) == .refus(.erreur(MessagesRelais.actionInconnue)))
        capture["action"] = 3
        #expect(analyser(capture) == .refus(.erreur(MessagesRelais.actionInconnue)))
        #expect(AnalyseRelais.analyser(Data("[1]".utf8)).action == .illisible)
        #expect(AnalyseRelais.analyser(Data([0xff, 0xfe, 0x7b, 0x7d])).action == .illisible)
    }

    @Test("forme normalisée : l'hôte envoie ce que l'app relit à l'identique")
    func formeNormalisee() {
        let requetes: [RequeteRelais] = [
            .ping, .ouvrirApp, .epreuvePair, .chercher("banque"),
            .enregistrer(SaisieSite(url: "https://a.test/b?c=d", identifiant: "é", motDePasse: "\"\\\n", note: "")),
        ]
        for q in requetes {
            #expect(AnalyseRelais.analyser(q.corps()).analyse == .requete(q), "\(q.action)")
        }
    }

    @Test("réponses : formes fermées, relues à l'identique ; une forme inconnue est illisible")
    func reponses() {
        let toutes: [ReponseRelais] = [
            .ping(dashboard: true), .ok, .resultats([ResultatRecherche(id: "a", name: "n", username: "u", url: "l")]),
            .resultats([]), .enregistre(MessagesRelais.ajoute), .epreuve, .erreur("non"),
        ]
        for r in toutes { #expect(ReponseRelais.depuis(r.json()) == r) }
        #expect(ReponseRelais.depuis(BancRelais.json(["ok": true, "password": "x"])) == nil)
        #expect(ReponseRelais.depuis(BancRelais.json(["ok": 1])) == nil, "un nombre n'est pas un booléen")
        #expect(ReponseRelais.depuis(BancRelais.json(["ok": false, "error": "e", "results": []])) == nil)
        #expect(ReponseRelais.depuis(BancRelais.json(["ok": true, "results": [["id": "a", "name": "n", "username": "u",
                                                                              "url": "l", "password": "fuite"]]])) == nil,
                "un résultat ne porte JAMAIS un mot de passe")
        let enorme = ReponseRelais.erreur(String(repeating: "x", count: BornesRelais.message))
        #expect(ReponseRelais.depuis(enorme.json()) == .erreur(MessagesRelais.reponseTropLongue))
    }
}

extension AnalyseRelais {
    var estRefus: Bool {
        if case .refus = self { return true }
        return false
    }
}
