import CoreImage
import Testing
@testable import CoffreNoyau

@Suite("Lecteur de QR code 2FA")
struct LecteurQRTests {
    private func qr(_ texte: String) throws -> CGImage {
        let f = try #require(CIFilter(name: "CIQRCodeGenerator", parameters: ["inputMessage": Data(texte.utf8)]))
        let i = try #require(f.outputImage).transformed(by: .init(scaleX: 8, y: 8))
        return try #require(CIContext().createCGImage(i, from: i.extent))
    }

    @Test("lit l'adresse d'un QR 2FA, ignore un QR ordinaire")
    func lecture() throws {
        let a = "otpauth://totp/Proton%20Mail:alice%40exemple.test?secret=GEZDGNBVGY3TQOJQ&issuer=Proton%20Mail"
        #expect(LecteurQR.adresse2FA(try qr(a)) == a)
        #expect(LecteurQR.adresse2FA(try qr("https://exemple.test/wifi")) == nil)
    }

    @Test("propose le service d'après l'émetteur")
    func etiquette() {
        let e = LecteurQR.etiquette("otpauth://totp/Proton%20Mail:alice%40exemple.test?secret=A&issuer=Proton%20Mail")
        #expect(e.emetteur == "Proton Mail" && e.compte == "alice@exemple.test")
        #expect(LecteurQR.etiquette("otpauth://totp/OVH:x?secret=A").emetteur == "OVH")
        #expect(LecteurQR.service("Proton Mail") == "proton_mail" && LecteurQR.service("Électricité-1") == "electricite_1")
    }
}

@Suite("Code 2FA à l'écran")
struct Code2FATests {
    @Test("la fin est calée sur l'horloge, même si la réponse arrive après le changement")
    func fin() throws {
        func c(_ reste: Int) throws -> Code2FA {
            try JSONDecoder().decode(Code2FA.self, from: Data(#"{"id":"a","compte":"","code":"123456","suivant":"654321","reste_s":\#(reste),"periode_s":30}"#.utf8))
        }
        #expect(try c(12).fin(Date(timeIntervalSince1970: 3018.9)).timeIntervalSince1970 == 3030)
        #expect(try c(1).fin(Date(timeIntervalSince1970: 3030.6)).timeIntervalSince1970 == 3030, "déjà périmé : on bascule aussitôt")
        #expect(try c(12).espace == "123 456")
    }
}
