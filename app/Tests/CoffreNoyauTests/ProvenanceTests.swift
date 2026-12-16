// Provenance d'une version dans l'historique : `HistoryItem.provenance` dit QUI l'a écrite —
// « par l'utilisateur » pour l'utilisateur courant, « par <agent> » sinon, rien si l'auteur est inconnu.
// La doublure (Doublure/coffre) rend un historique avec une version de l'utilisateur et une de l'agent « sage ».

import Foundation
import Testing
@testable import CoffreNoyau

@Suite("Provenance — qui a écrit une version")
struct ProvenanceTests {
    private func item(auteur: String?, parMoi: Bool?) -> HistoryItem {
        HistoryItem(ts: "2026-09-20T08:12:00Z", field: "password", old: "", host: auteur,
                    auteur: auteur, parMoi: parMoi, src: "saisie", version: "9", precedente: "8")
    }

    @Test("la provenance de l'utilisateur courant, « par <agent> » sinon, rien si inconnu")
    func libelleProvenance() {
        #expect(item(auteur: "alice@mac-mini", parMoi: true).provenance == "par toi")
        #expect(item(auteur: "sage", parMoi: false).provenance == "par sage")
        // « toi » vient de `par_moi` (la CLI compare à la signature du propriétaire), jamais du nom : l'app n'en connaît aucun.
        #expect(item(auteur: "une-ancienne-signature@mac", parMoi: true).provenance == HistoryItem.provenanceProprietaire)
        #expect(item(auteur: "alice@mac-mini", parMoi: false).provenance == "par alice@mac-mini")
        // Version d'avant ce contrat (auteur absent/vide) : rien, jamais « par  ».
        #expect(item(auteur: nil, parMoi: nil).provenance == nil)
        #expect(item(auteur: "", parMoi: false).provenance == nil)
    }

    @Test("le JSON de `history` porte auteur + par_moi, décodés et mappés")
    @MainActor func decodeDepuisLaDoublure() async throws {
        let b = BancSession()
        let h = try #require(try? await b.client.historique(.pro, id: String(repeating: "f6", count: 16)).get())
        // La doublure : une version par l'utilisateur (par_moi), une par l'agent « sage ».
        #expect(h.contains { $0.provenance == "par toi" })
        #expect(h.contains { $0.provenance == "par sage" })
        #expect(h.first { $0.auteur == "sage" }?.parMoi == false)
    }

    // L'utilisateur, 27/11 : l'auteur ET le motif de toute écriture d'agent, et les anciennes valeurs relisibles.
    @Test("le motif est décodé ; absent (version de l'utilisateur ou d'avant le contrat), il vaut nil")
    func motifDecode() throws {
        let json = Data("""
        [{"ts":"2026-11-27T09:40:00Z","field":"password","old":"","auteur":"claude/halo","par_moi":false,
          "motif":"Rotation après l'alerte","src":"saisie","version":"c","precedente":"b"},
         {"ts":"2026-11-26T09:40:00Z","field":"password","old":"","auteur":"alice@mac-mini","par_moi":true,
          "motif":null,"src":"saisie","version":"b","precedente":"a"},
         {"ts":"2026-03-01T09:40:00Z","field":"creation","old":"","version":"a","precedente":"absent"}]
        """.utf8)
        let h = try JSONDecoder().decode([HistoryItem].self, from: json)
        #expect(h.map(\.motif) == ["Rotation après l'alerte", nil, nil])
    }

    @Test("seuls les événements qui ont posé une valeur se relisent")
    func poseUneValeur() {
        func ev(_ f: String, version: String? = "v") -> HistoryItem {
            HistoryItem(ts: "", field: f, old: "", version: version)
        }
        #expect(ev("password").poseUneValeur)
        #expect(ev("creation").poseUneValeur)
        #expect(ev("admin_password").poseUneValeur, "un champ d'infra : c'est sa valeur qui a changé")
        for f in ["url", "username", "note", "nom", "version"] { #expect(!ev(f).poseUneValeur, "\(f)") }
        #expect(!ev("password", version: nil).poseUneValeur, "sans version, rien à relire")
    }

    @Test("une écriture sans session porte --par-moi, une seule fois, après la commande")
    func parMoi() {
        #expect(ClientCoffre.parMoi(["add", "s", "c", "--from-stdin"]) == ["add", "s", "c", "--from-stdin", "--par-moi"])
        #expect(ClientCoffre.parMoi(["set", "--par-moi"]) == ["set", "--par-moi"])
    }
}
