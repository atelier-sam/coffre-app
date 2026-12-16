// Le manifeste de Chrome et son installeur disent la même chose que l'hôte : même nom, même origine,
// même exigence. Trois copies d'une même règle divergent si rien ne les compare.

import Foundation
import Testing
@testable import CoffreRelais

@Suite("Relais : manifeste Chrome et installeur")
struct ManifesteChromeTests {
    static let dossierApp = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
        .deletingLastPathComponent()

    @Test("gabarit : nom, type stdio, UNE origine (l'extension de capture), chemin à remplir")
    func gabarit() throws {
        let d = try Data(contentsOf: Self.dossierApp.appendingPathComponent("chrome/com.atelier.coffre.json.gabarit"))
        let o = try #require(try JSONSerialization.jsonObject(with: d) as? [String: Any])
        #expect(o["name"] as? String == IdentitesRelais.nomHoteChrome)
        #expect(o["type"] as? String == "stdio")
        #expect(o["path"] as? String == "@CHEMIN_HOTE@")
        #expect(o["allowed_origins"] as? [String] == [IdentitesRelais.origineExtension])
        #expect(Set(o.keys) == ["name", "description", "path", "type", "allowed_origins"])
    }

    @Test("installeur : l'exigence qu'il vérifie est celle que l'app impose ; il vise Contents/Helpers")
    func installeur() throws {
        let s = try String(contentsOf: Self.dossierApp.appendingPathComponent("installer-hote-chrome.sh"), encoding: .utf8)
        #expect(s.contains("EXIGENCE='\(IdentitesRelais.exigenceHote)'"))
        #expect(s.contains(#"HOTE="$PAQUET/Contents/Helpers/coffre-hote-natif""#))
        #expect(s.contains(#"NOM="\#(IdentitesRelais.nomHoteChrome)""#))
        #expect(s.contains(".avant-$(date"), "l'ancien manifeste doit être gardé")
    }
}
