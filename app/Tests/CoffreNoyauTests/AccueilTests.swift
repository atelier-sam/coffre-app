// L'ACCUEIL et la liste : les tuiles des comptes calculées
// sur place (jamais un favicon téléchargé), les agents de la semaine, et le journal partagé qui ne lit
// la CLI qu'une fois pour deux demandes simultanées.

import Foundation
import Testing
@testable import CoffreNoyau

@Suite("Accueil : tuiles, agents de la semaine, journal partagé")
struct AccueilTests {
    @Test("tuile : l'initiale du nom qu'on reconnaît, une teinte stable de la palette fermée")
    func tuiles() {
        #expect(Monogramme.pour("www.m-electronique.fr").lettre == "M")
        #expect(Monogramme.pour("ai.exemple.fr") == Monogramme.pour("exemple.fr"),
                "les sous-domaines d'un même site partagent la tuile")
        #expect(Monogramme.pour("exemple.co.uk").lettre == "E")
        #expect(Monogramme.pour("agent_pilote").lettre == "A")
        #expect(Monogramme.pour("10.0.0.5:3200").genre == .reseau)
        #expect(Monogramme.pour("localhost:8080").genre == .reseau)
        #expect(Monogramme.pour("").genre == .note)
        for nom in ["git.exemple", "ovh", "boutique.exemple", "x"] {
            let m = Monogramme.pour(nom)
            #expect((0..<Monogramme.nombreDeTeintes).contains(m.teinte))
            #expect(m == Monogramme.pour(nom), "stable d'un appel à l'autre")
        }
        // Valeur figée : FNV-1a, jamais `hashValue` (qui change à chaque lancement).
        #expect(Monogramme.teinteStable("git") == Monogramme.teinteStable("git"))
        #expect(Monogramme.teinteStable("") == Int(2_166_136_261 % 8))
    }

    @Test("tuile d'agent : l'initiale du PROJET, pas du programme commun")
    func tuilesAgents() {
        #expect(Monogramme.pourAgent("claude/halo").lettre == "H")
        #expect(Monogramme.pourAgent("claude/nord").lettre == "N")
        #expect(Monogramme.pourAgent("portable").lettre == "P")
        #expect(Monogramme.pourAgent("/").genre == .note)
    }

    private func ev(_ ts: String, _ auteur: String, parMoi: Bool = false, libelle: String = "x") -> EvenementJournal {
        EvenementJournal(item: HistoryItem(ts: ts, field: "password", old: "", host: auteur, auteur: auteur,
                                           parMoi: parMoi, src: "coffre", version: "v" + ts, precedente: "p"),
                         idEntree: "i", cible: .perso, libelle: libelle)
    }

    @Test("agents de la semaine : groupés par auteur, dans l'ordre de leur dernière modification, sans l'utilisateur ni inconnu")
    func agentsRecents() {
        let maintenant = ISO8601DateFormatter().date(from: "2026-11-27T18:00:00Z")!
        let es = [
            ev("2026-11-27T14:00:00Z", "claude/halo", libelle: "dernier-halo"),
            ev("2026-11-27T12:00:00Z", "alice@mac-mini", parMoi: true),
            ev("2026-11-26T10:00:00Z", "portable"),
            ev("2026-11-25T10:00:00Z", "claude/halo"),
            ev("2026-11-24T10:00:00Z", ""),
            ev("2026-11-10T10:00:00Z", "claude/vieux"),  // hors des 7 jours
        ]
        let a = Journal.agentsRecents(es, maintenant: maintenant, jours: 7)
        #expect(a.map(\.auteur) == ["claude/halo", "portable"])
        #expect(a.map(\.nombre) == [2, 1])
        #expect(a.first?.dernier.libelle == "dernier-halo", "le dernier événement est le plus récent")
    }

    @Test("journal partagé : deux demandes simultanées, UNE lecture ; les modifications du jour")
    @MainActor
    func journalPartage() async {
        let compteur = Compteur()
        let maintenant = Date()
        let iso = ISO8601DateFormatter().string(from: maintenant)
        let j = JournalEnDirect(lire: {
            await compteur.plus()
            try? await Task.sleep(for: .milliseconds(150))
            return .success([self.ev(iso, "claude/halo"), self.ev("2020-01-01T00:00:00Z", "sage")])
        })
        async let a: Void = j.relire()
        async let b: Void = j.relire()
        _ = await (a, b)
        #expect(await compteur.n == 1, "la seconde demande rejoint la première")
        #expect(j.evenements?.count == 2 && j.erreur == nil && j.relu != nil && !j.lecture)
        #expect(j.duJour(maintenant: maintenant).count == 1)
        await j.relire()
        #expect(await compteur.n == 2, "une demande APRÈS relit")
    }

    @Test("journal partagé : un échec garde la dernière liste et dit l'erreur")
    @MainActor
    func journalEchec() async {
        var premier = true
        let j = JournalEnDirect(lire: {
            defer { premier = false }
            return premier ? .success([self.ev("2026-11-27T10:00:00Z", "a")]) : .failure(.verrouillee)
        })
        await j.relire()
        await j.relire()
        #expect(j.evenements?.count == 1, "la liste reste à l'écran")
        #expect(j.erreur != nil)
    }
}

private actor Compteur {
    var n = 0
    func plus() { n += 1 }
}
