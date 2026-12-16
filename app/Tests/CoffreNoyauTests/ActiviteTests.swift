import Foundation
import Testing
@testable import CoffreNoyau

/// L'Accueil : lectures et changements dans un seul fil, sans qu'un script bavard ne le remplisse.
@Suite struct ActiviteTests {
    private let maintenant = Journal.date("2026-12-15T12:00:00Z")!

    private func evenement(_ ts: String, _ auteur: String, moi: Bool = false, depot: String? = nil) -> EvenementJournal {
        var i = HistoryItem(ts: ts, field: "valeur", old: "", host: auteur, auteur: auteur, parMoi: moi, src: "coffre")
        i.lieu = depot.map { LieuEcrivain(cwd: "/x", depot: $0) }
        return EvenementJournal(item: i, idEntree: "e", cible: .pro, libelle: "gitea.jeton")
    }

    @Test func unScriptQuiRelitSaCleFaitUneSeuleLigne() {
        let l = ["2026-12-15T11:50:00Z", "2026-12-15T11:30:00Z", "2026-12-15T11:10:00Z", "2026-12-15T08:00:00Z"]
            .map { LectureCoffre(ts: $0, id: "a", projet: "kiwi") } + [LectureCoffre(ts: "2026-12-15T07:00:00Z", id: "inconnue", projet: "kiwi")]
        let fil = Activite.fil([evenement("2026-12-15T11:40:00Z", "halo")], l, noms: ["a": "resend.cle"])
        #expect(fil.map(\.genre.estTrois) == [true, false, false])
        #expect(fil.map(\.qui) == ["kiwi", "halo", "kiwi"])
        // Une lecture de plus met la ligne à jour : même identité.
        let apres = Activite.fil([], [LectureCoffre(ts: "2026-12-15T11:58:00Z", id: "a", projet: "kiwi")] + l, noms: ["a": "resend.cle"])
        #expect(apres.first?.id == fil.first?.id)
        #expect(apres.first?.genre == .lecture(4))
    }

    @Test func unCode2FASeDistingueDUneLecture() throws {
        let l = [LectureCoffre(ts: "2026-12-15T11:50:00Z", id: "a", projet: "kiwi", geste: "code"),
                 LectureCoffre(ts: "2026-12-15T11:49:00Z", id: "a", projet: "kiwi")]
        #expect(Activite.fil([], l, noms: ["a": "github.totp"]).map(\.code2FA) == [true, false])
        let c = try JSONDecoder().decode(Code2FA.self, from: Data(#"{"id":"a","compte":"","suivant":"000000","code":"012345","reste_s":12,"periode_s":30}"#.utf8))
        #expect(c.espace == "012 345")
    }

    @Test func leFilDefileSansCroisement() {
        func g(_ id: String) -> Activite.Geste {
            Activite.Geste(id: id, genre: .lecture(1), qui: "kiwi", parMoi: false, libelle: id, idEntree: id, date: maintenant)
        }
        let un = Activite.defiler([], vers: ["a", "b", "c"].map(g))
        #expect(un.allSatisfy { !$0.neuve })  // le premier affichage n'est pas une arrivée
        // Deux arrivées : elles descendent ensemble de deux crans, les autres gardent leur identité.
        let deux = Activite.defiler(un, vers: ["e", "d", "a", "b"].map(g))
        #expect(deux.map(\.saut) == [2, 2, 0, 0])
        #expect(deux.suffix(2).map(\.id) == un.prefix(2).map(\.id))
        // « b » relue remonte en tête : c'est une ligne neuve, et « e », « d », « a » ne bougent que d'un cran.
        let trois = Activite.defiler(deux, vers: ["b", "e", "d", "a"].map(g))
        #expect(trois.map(\.neuve) == [true, false, false, false])
        #expect(trois[0].id != deux[3].id && trois.dropFirst().map(\.id) == deux.prefix(3).map(\.id))
        // Un chargement n'est pas une arrivée.
        #expect(Activite.defiler(trois, vers: ["1", "2", "3", "4", "5", "b"].map(g)).allSatisfy { !$0.neuve && $0.saut == 0 })
    }

    @Test func unProjetReunitSesLecturesEtSesChangements() {
        let p = Activite.projets([evenement("2026-12-15T10:00:00Z", "orchestrateur-kiwi", depot: "kiwi"),
                                  evenement("2026-12-15T11:00:00Z", "alice@mac-mini", moi: true),
                                  evenement("2026-12-01T10:00:00Z", "vieux")],
                                 [LectureCoffre(ts: "2026-12-15T09:00:00Z", id: "a", projet: "kiwi")], maintenant: maintenant)
        #expect(p.map(\.nom) == ["kiwi"])
        #expect(p.first?.lectures == 1 && p.first?.changements == 1)
    }

    @Test func lesJoursCalmesRestentAZero() {
        let j = Activite.parJour([evenement("2026-12-15T10:00:00Z", "halo"), evenement("2026-12-13T10:00:00Z", "alice", moi: true)],
                                 maintenant: maintenant, jours: 3)
        #expect(j.map(\.agents) == [0, 0, 1])
        #expect(j.map(\.toi) == [1, 0, 0])
    }
}

private extension Activite.Geste.Genre {
    var estTrois: Bool { self == .lecture(3) }
}
