// Raccourci global : le chemin d'enregistrement Carbon est éprouvé sur une combinaison que personne
// n'utilise (⌃⌥⌘F19) — jamais ⌥⌘C, que le banc volerait aux autres apps le temps de passer.

import Carbon.HIToolbox
import Testing
@testable import CoffreNoyau

@Suite("Raccourci global")
@MainActor
struct RaccourciTests {
    private let touche = UInt32(kVK_F19)
    private let modificateurs = UInt32(controlKey | optionKey | cmdKey)

    @Test("s'enregistre, refuse un doublon (la combinaison est prise), se retire")
    func cycle() {
        let a = RaccourciGlobal(touche: touche, modificateurs: modificateurs) {}
        #expect(a.enregistrer() == noErr)
        #expect(a.estEnregistre)
        let b = RaccourciGlobal(touche: touche, modificateurs: modificateurs) {}
        #expect(b.enregistrer() != noErr, "une combinaison déjà prise doit être refusée, et dite")
        #expect(!b.estEnregistre)
        a.retirer()
        #expect(!a.estEnregistre)
        #expect(b.enregistrer() == noErr, "retirée, la combinaison est de nouveau libre")
        b.retirer()
    }

    @Test("la combinaison de l'app est ⌃⌥⌘C, pas ⌥⌘C que Finder, Chrome et Safari utilisent")
    func combinaison() {
        #expect(RaccourciGlobal.toucheOuvrirCoffre == UInt32(kVK_ANSI_C))
        #expect(RaccourciGlobal.modificateursOuvrirCoffre == UInt32(controlKey | optionKey | cmdKey))
    }
}
