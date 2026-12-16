// Un profil Chrome apparaît dans le sélecteur de l'audit s'il a UNE des deux bases de mots de passe (08/10).
//
// Mesuré : le profil pro n'a rien dans `Login Data` (local) et 1 780 entrées dans `Login Data For Account`
// (compte Google). N'exiger que la première le faisait disparaître du sélecteur.
// MUTATION : remettre `Login Data` seul dans le garde ⇒ « un profil qui n'a que la base du compte » rougit.

import Foundation
import Testing
@testable import CoffreNoyau

@Suite("Profils Chrome : les deux bases")
struct ProfilsChromeTests {
    private func profil(_ base: URL, _ dossier: String, nom: String, fichiers: [String]) throws {
        let p = base.appendingPathComponent(dossier)
        try FileManager.default.createDirectory(at: p, withIntermediateDirectories: true)
        let prefs = try JSONSerialization.data(withJSONObject: ["profile": ["name": nom]])
        try prefs.write(to: p.appendingPathComponent("Preferences"))
        for f in fichiers { try Data().write(to: p.appendingPathComponent(f)) }
    }

    @Test("un profil qui n'a que la base du compte est listé ; un profil sans base ne l'est pas")
    func lesDeuxBases() throws {
        let base = FileManager.default.temporaryDirectory.appendingPathComponent("chrome-banc-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: base) }
        try profil(base, "Default", nom: "Zoe", fichiers: ["Login Data", "Login Data For Account"])
        try profil(base, "Profile 6", nom: "Lambda SASU", fichiers: ["Login Data For Account"])
        try profil(base, "Profile 7", nom: "Ancien", fichiers: ["Login Data"])
        try profil(base, "System Profile", nom: "Système", fichiers: [])
        let noms = ProfilsChrome.lister(base: base).map(\.name)
        #expect(noms == ["Ancien", "Lambda SASU", "Zoe"])
    }

    @Test("l'extension est vue là où Chrome l'a chargée, pas ailleurs")
    func extensionPosee() throws {
        let base = FileManager.default.temporaryDirectory.appendingPathComponent("chrome-banc-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: base) }
        try profil(base, "Default", nom: "Zoe", fichiers: ["Login Data"])
        try profil(base, "Profile 7", nom: "Ancien", fichiers: ["Login Data"])
        let e = ["extensions": ["settings": ["cjhheajljcaondfpolbpfihgpbeaffib": ["location": 4, "path": "/tmp/copie/Coffre pour Chrome"] as [String: Any]]]]
        try JSONSerialization.data(withJSONObject: e).write(to: base.appendingPathComponent("Default/Secure Preferences"))
        #expect(ProfilsChrome.lister(base: base).map(\.extensionPosee) == [false, true])
        let zoe = try #require(ProfilsChrome.lister(base: base).last)
        #expect(zoe.copieFigee(URL(fileURLWithPath: "/Applications/Coffre.app/Contents/Resources/Coffre pour Chrome")))
        #expect(!zoe.copieFigee(URL(fileURLWithPath: "/tmp/copie/Coffre pour Chrome")))
    }

    @Test("le nom montré par Chrome l'emporte ; un profil oublié ne sert plus, sauf s'il porte l'extension")
    func nomEtUsage() throws {
        let base = FileManager.default.temporaryDirectory.appendingPathComponent("chrome-banc-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: base) }
        try profil(base, "Default", nom: "Votre Chrome", fichiers: ["Login Data"])
        try profil(base, "Profile 1", nom: "Votre Chrome", fichiers: ["Login Data"])
        let t = Date.now.timeIntervalSince1970
        let etat = ["profile": ["info_cache": ["Default": ["name": "Atelier", "active_time": t],
                                               "Profile 1": ["name": "Oublié", "active_time": t - 90 * 86_400]]]]
        try JSONSerialization.data(withJSONObject: etat).write(to: base.appendingPathComponent("Local State"))
        var l = ProfilsChrome.lister(base: base)
        #expect(l.map(\.name) == ["Atelier", "Oublié"])
        #expect(l.map { $0.sertEncore() } == [true, false])
        l[1].extensionPosee = true
        #expect(l[1].sertEncore())
    }
}
