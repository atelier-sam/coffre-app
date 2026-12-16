// Presse-papiers : marqueur org.nspasteboard.ConcealedType et effacement à 45 s si inchangé.
// Chaque banc a son presse-papiers NOMMÉ : le presse-papiers général de l'utilisateur n'est jamais touché.

import AppKit
import Foundation
import Testing
@testable import CoffreNoyau

@Suite("Presse-papiers")
@MainActor
struct PressePapiersTests {
    private func banc() -> (PressePapiersCoffre, NSPasteboard, HorlogeFactice) {
        let p = NSPasteboard(name: NSPasteboard.Name("coffre-banc-\(UUID().uuidString)"))
        let h = HorlogeFactice()
        return (PressePapiersCoffre(presse: p, horloge: h), p, h)
    }

    @Test("un secret est marqué dissimulé, puis effacé à 45 s — pas avant")
    func secretDissimuleEtEfface() {
        let (pp, p, h) = banc()
        defer { p.releaseGlobally() }
        pp.copier("valeur-du-banc", secret: true)
        #expect(p.types?.contains(PressePapiersCoffre.typeDissimule) == true)
        #expect(p.string(forType: .string) == "valeur-du-banc")
        h.avancer(de: 44)
        #expect(p.string(forType: .string) == "valeur-du-banc")
        h.avancer(de: 1)
        #expect(p.string(forType: .string) == nil)
        #expect(p.types?.isEmpty ?? true)
    }

    @Test("si le presse-papiers a changé entre-temps, on n'efface pas ce qui a été copié ailleurs")
    func changeEntreTemps() {
        let (pp, p, h) = banc()
        defer { p.releaseGlobally() }
        pp.copier("valeur-du-banc", secret: true)
        p.clearContents()
        p.setString("autre chose", forType: .string)
        h.avancer(de: 60)
        #expect(p.string(forType: .string) == "autre chose")
    }

    @Test("un identifiant (non secret) n'est ni marqué ni effacé")
    func nonSecret() {
        let (pp, p, h) = banc()
        defer { p.releaseGlobally() }
        pp.copier("alice@exemple.test", secret: false)
        #expect(p.types?.contains(PressePapiersCoffre.typeDissimule) != true)
        h.avancer(de: 60)
        #expect(p.string(forType: .string) == "alice@exemple.test")
        #expect(h.programmesActifs == 0)
    }
}
