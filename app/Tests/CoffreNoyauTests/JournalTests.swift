// Le JOURNAL du coffre :
// décodage de `coffre journal`, filtres (qui, recherche, un agent), regroupement par jour.

import Foundation
import Testing
@testable import CoffreNoyau

@Suite("Journal du coffre")
struct JournalTests {
    private static let ligneCLI = """
    [{"ts":"2026-11-27T14:32:05Z","field":"valeur","old":"","host":"claude/halo","auteur":"claude/halo",
      "par_moi":false,"motif":"rotation de la clé","lieu":{"cwd":"/Users/alice/projets/halo-web",
      "session_pid":4242,"programme":"claude"},"src":"coffre","version":"aa11","precedente":"bb22",
      "id":"0123456789abcdef0123456789abcdef","cible":"pro","magasin":"infra","libelle":"api.token",
      "groupe":"api","identifiant":"","commit":"c0ffee"},
     {"ts":"2026-11-26T09:00:00Z","field":"creation","old":"","host":"alice@mac-mini","auteur":"alice@mac-mini",
      "par_moi":true,"motif":null,"lieu":null,"src":"coffre","version":"cc33","precedente":"absent",
      "id":"fedcba9876543210fedcba9876543210","cible":"perso","magasin":"perso","libelle":"ex.fr",
      "groupe":"ex.fr","identifiant":"alice@ex.fr","commit":"beef"},
     {"ts":"2026-11-20T09:00:00Z","field":"suppression","old":"","host":"","auteur":"","par_moi":false,
      "motif":null,"lieu":null,"src":"coffre","version":null,"precedente":"dd44",
      "id":"11111111111111111111111111111111","cible":"perso","magasin":"perso","libelle":"vieux.fr",
      "groupe":"vieux.fr","identifiant":"a","commit":"f00d"}]
    """

    private func journal() throws -> [EvenementJournal] {
        try JSONDecoder().decode([EvenementJournal].self, from: Data(Self.ligneCLI.utf8))
    }

    @Test("la sortie de `coffre journal` se décode : entrée, cible, auteur, motif, lieu")
    func decodage() throws {
        let j = try journal()
        #expect(j.count == 3)
        #expect(j[0].idEntree == "0123456789abcdef0123456789abcdef")
        #expect(j[0].cible == .pro && j[1].cible == .perso)
        #expect(j[0].item.motif == "rotation de la clé")
        #expect(j[0].item.lieu == LieuEcrivain(cwd: "/Users/alice/projets/halo-web", sessionPid: 4242, programme: "claude"))
        #expect(j[0].item.lieu?.projet == "halo-web")
        #expect(j[0].item.poseUneValeur && j[1].item.poseUneValeur)
        #expect(!j[2].item.poseUneValeur, "une suppression ne pose aucune valeur")
        #expect(j[2].item.phrase == "Supprimé")
        #expect(Set(j.map(\.id)).count == 3, "identifiants distincts pour la liste")
    }

    @Test("filtre Agents / Toi, et recherche par compte, agent ou motif (mots préfixes, sans accents)")
    func filtre() throws {
        let j = try journal()
        #expect(Journal.filtrer(j, filtre: .agents, recherche: "").map(\.libelle) == ["api.token"],
                "une suppression sans auteur n'est pas « d'un agent »")
        #expect(Journal.filtrer(j, filtre: .moi, recherche: "").map(\.libelle) == ["ex.fr"])
        #expect(Journal.filtrer(j, filtre: .tout, recherche: "halo").map(\.libelle) == ["api.token"])
        #expect(Journal.filtrer(j, filtre: .tout, recherche: "cle").map(\.libelle) == ["api.token"], "motif, sans accent")
        #expect(Journal.filtrer(j, filtre: .tout, recherche: "vieux").map(\.libelle) == ["vieux.fr"])
        #expect(Journal.filtrer(j, filtre: .tout, recherche: "zzz").isEmpty)
    }

    @Test("regroupé par jour local : Aujourd'hui, Hier, puis la date")
    func parJour() throws {
        var cal = Calendar(identifier: .gregorian)
        cal.timeZone = TimeZone(identifier: "Europe/Paris")!
        let maintenant = ISO8601DateFormatter().date(from: "2026-11-27T18:00:00Z")!
        let jours = Journal.parJour(try journal(), maintenant: maintenant, calendrier: cal)
        #expect(jours.map(\.titre) == ["Aujourd'hui", "Hier", "Vendredi 20 novembre"])
        #expect(jours.map(\.evenements.count) == [1, 1, 1])
        #expect(Journal.heure("2026-11-27T14:32:05Z", calendrier: cal) == "15:32")
        #expect(Journal.titreJour("pas une date") == "Date inconnue")
    }

    @Test("« Ses modifications » : le nom EXACT de l'agent, jamais l'utilisateur, nil = tout")
    func deLAgent() throws {
        let j = try journal()
        #expect(Journal.deLAgent(j, "claude/halo").map(\.libelle) == ["api.token"])
        #expect(Journal.deLAgent(j, "claude").isEmpty, "pas un préfixe : claude/halo n'est pas « claude »")
        #expect(Journal.deLAgent(j, "alice@mac-mini").isEmpty, "les écritures de l'utilisateur ne sont pas celles d'un agent")
        #expect(Journal.deLAgent(j, nil).count == 3)
    }
}
