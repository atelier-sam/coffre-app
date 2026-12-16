import Foundation
import Testing
@testable import CoffreNoyau

/// Ce que `site-add` a fait, lu sur la SORTIE STANDARD d'abord (`{"id", "cree"}`, CLI du 2026-10-01).
/// La phrase de stderr n'est plus qu'un repli : c'était elle qui rendait « indéterminée » dès qu'un mot
/// changeait. MUTATION : ignorer `sortieCLI` → `laSortieStandardPrime` rougit.
@Suite("IssueAjoutSite")
struct IssueAjoutSiteTests {
    private func sortie(_ objet: [String: Any]) -> Data {
        (try? JSONSerialization.data(withJSONObject: objet)) ?? Data()
    }

    @Test("la sortie standard prime sur la phrase")
    func laSortieStandardPrime() {
        let issue = IssueAjoutSite(sortieCLI: sortie(["id": String(repeating: "a", count: 32), "cree": false]),
                                   messageCLI: "coffre : ✓ site ajouté")
        #expect(issue == .misAJour)
        #expect(IssueAjoutSite(sortieCLI: sortie(["id": "x", "cree": true]), messageCLI: "") == .cree)
    }

    @Test("sans JSON lisible, repli sur la phrase de stderr (CLI d'avant)")
    func repliSurLaPhrase() {
        #expect(IssueAjoutSite(sortieCLI: Data(), messageCLI: "coffre : ✓ site ajouté") == .cree)
        #expect(IssueAjoutSite(sortieCLI: Data("pas du json".utf8), messageCLI: "coffre : ✓ site mis à jour") == .misAJour)
    }

    @Test("ni l'un ni l'autre ne parle : indéterminée, jamais devinée")
    func indeterminee() {
        #expect(IssueAjoutSite(sortieCLI: sortie(["id": "x"]), messageCLI: "autre chose") == .indeterminee)
    }
}
