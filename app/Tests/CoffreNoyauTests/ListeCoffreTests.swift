import Foundation
import Testing
@testable import CoffreNoyau

/// La colonne du milieu : une ligne par compte, une ligne par service, rangées par lettre, et les dates du journal.
@Suite struct ListeCoffreTests {
    private func e(_ id: String, hote: String = "", groupe: String = "", champ: String = "", identifiant: String = "",
                   perso: Bool = true, libelle: String = "") -> EntreeInventaire {
        let d: [String: Any] = ["id": id, "hote": hote, "groupe": groupe.isEmpty ? hote : groupe, "service": perso ? "" : groupe,
                                "champ": champ, "libelle": libelle.isEmpty ? hote : libelle, "identifiant": identifiant,
                                "perimetre": perso ? "perso" : "infra", "has_password": true]
        return try! JSONDecoder().decode(EntreeInventaire.self, from: JSONSerialization.data(withJSONObject: d))
    }

    private var entrees: [EntreeInventaire] {
        [e("1", hote: "github.com", identifiant: "camille"), e("2", hote: "github.com", identifiant: "atelier"),
         e("3", groupe: "openai", champ: "api_key", perso: false), e("4", groupe: "openai", champ: "org", perso: false),
         e("5", hote: "ebay.fr", identifiant: "camille"), e("6", libelle: "Écran du wifi")]
    }

    @Test("deux comptes d'un site = deux lignes ; un service = une ligne ; « É » se range avec « E »")
    func sections() {
        let s = ListeCoffre.sections(entrees, categorie: .tous, requete: "", index: IndexRecherche(entrees), modifs: [:])
        #expect(s.map(\.titre) == ["E", "G", "O"])
        #expect(s.map(\.lignes.count) == [2, 2, 1])
        #expect(s[2].lignes[0].cible == .service("openai"))
        let c = ListeCoffre.comptes(entrees)
        #expect(c == [.tous: 5, .sites: 3, .services: 1, .codes2FA: 0, .aRanger: 1], "le compteur dit le nombre de lignes montrées")
    }

    @Test("une clé d'infra se range sous son service, pas sous son adresse ; un carnet d'adresses reste en sites")
    func infraParService() {
        let l = [e("1", hote: "10.0.0.1:3200", groupe: "gitea", champ: "token_mac", perso: false),
                 e("2", groupe: "gitea", champ: "admin", perso: false),
                 e("3", hote: "a.fr", groupe: "fournisseurs", champ: "a", perso: false),
                 e("4", hote: "b.fr", groupe: "fournisseurs", champ: "b", perso: false),
                 e("5", hote: "c.fr", groupe: "fournisseurs", champ: "c", perso: false)]
        #expect(ListeCoffre.comptes(l) == [.tous: 4, .sites: 3, .services: 1, .codes2FA: 0, .aRanger: 0])
        let r = ListeCoffre.Rangement(l)
        #expect(r.entrees(de: .service("gitea"), dans: l).map(\.id) == ["2", "1"])
        #expect(ListeCoffre.sections(l, categorie: .sites, requete: "").flatMap(\.lignes).map(\.titre) == ["a.fr", "b.fr", "c.fr"])
    }

    @Test("la date d'une entrée ignore les rechiffrements et les suppressions")
    func dates() throws {
        func ev(_ ts: String, _ champ: String) throws -> EvenementJournal {
            try JSONDecoder().decode(EvenementJournal.self, from: JSONSerialization.data(withJSONObject: [
                "ts": ts, "field": champ, "old": "", "host": "mac", "auteur": "alice", "par_moi": true, "src": "saisie",
                "version": String(repeating: "a", count: 40), "id": "1", "cible": "perso", "libelle": "x", "groupe": "x",
                "identifiant": "", "commit": "c"]))
        }
        let d = Journal.dernieresModifs([try ev("2026-12-15T10:00:00Z", "version"), try ev("2026-12-01T10:00:00Z", "password"),
                                         try ev("2026-11-01T10:00:00Z", "creation")])
        #expect(d["1"] == ISO8601DateFormatter().date(from: "2026-12-01T10:00:00Z"))
    }
}
