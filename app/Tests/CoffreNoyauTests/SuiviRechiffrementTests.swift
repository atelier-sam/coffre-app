@testable import CoffreNoyau
import Testing

@Suite("Suivi du rechiffrement")
@MainActor
struct SuiviRechiffrementTests {
    @Test("seules les lignes du contrat comptent ; la barre ne recule pas ; une commande finie ne la rallume pas")
    func suivi() throws {
        #expect(AvancementRechiffrement.analyser("progression lecture 1 2") == nil)
        #expect(AvancementRechiffrement.analyser("progression prepare:autre 1 2") == nil)
        #expect(AvancementRechiffrement.analyser("progression recu:infra 3 2") == nil)
        let s = SuiviRechiffrement()
        _ = s.commencer()
        for l in ["progression prepare:infra 100 200", "progression prepare:infra 40 200", "progression recu:infra 100 200"] {
            s.appliquer(try #require(AvancementRechiffrement.analyser(l)), generation: 1)
        }
        #expect(s.magasins.map(\.prepares) == [100])
        #expect(s.magasins.first?.fraction == 0.5)
        s.finir()
        s.appliquer(try #require(AvancementRechiffrement.analyser("progression recu:infra 200 200")), generation: 1)
        #expect(s.magasins.isEmpty)
    }
}
