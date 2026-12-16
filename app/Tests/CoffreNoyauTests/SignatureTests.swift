// Auto-vérification : l'implémentation RÉELLE (SecStaticCode) éprouvée dans ses deux branches.
// La branche positive avec l'exigence de PRODUCTION se prouve sur l'app signée (construire.sh la
// joue : `Coffre --auto-verification`, puis sur une copie altérée qui doit être refusée).

import Foundation
import Security
import Testing
@testable import CoffreNoyau

@Suite("Auto-vérification de signature")
struct SignatureTests {
    private let calculatrice = URL(fileURLWithPath: "/System/Applications/Calculator.app")

    @Test("l'exigence de production se compile (une faute de frappe refuserait TOUJOURS)")
    func exigenceCompilee() {
        var e: SecRequirement?
        #expect(SecRequirementCreateWithString(VerificateurSignatureSec.exigenceProduction as CFString, [], &e)
            == errSecSuccess)
        #expect(e != nil)
        #expect(VerificateurSignatureSec.exigenceProduction.contains("\"YU42B35YS4\""))
        #expect(VerificateurSignatureSec.exigenceProduction.contains("identifier \"com.atelier-sam.coffre\""))
    }

    @Test("drapeaux : stricte, toutes architectures, code imbriqué")
    func drapeaux() {
        let d = VerificateurSignatureSec.drapeaux.rawValue
        #expect(d & kSecCSStrictValidate != 0)
        #expect(d & kSecCSCheckAllArchitectures != 0)
        #expect(d & kSecCSCheckNestedCode != 0)
    }

    @Test("la vérification réelle sait dire OUI (une app Apple contre « anchor apple »)")
    func brancheValide() async {
        #expect(await VerificateurSignatureSec(paquet: calculatrice, exigence: "anchor apple").verifier() == .valide)
    }

    @Test("la vérification réelle dit NON à ce qui n'est pas Coffre.app, et NON à ce qui n'est pas signé")
    func brancheRefusee() async throws {
        let v = await VerificateurSignatureSec(paquet: calculatrice).verifier()
        guard case .refusee(let motif) = v else { Issue.record("Calculatrice acceptée comme Coffre.app"); return }
        #expect(motif.contains("n'est pas Coffre.app"), "motif : \(motif)")
        let dossier = Banc.etatTemporaire().appendingPathComponent("Faux.app")
        try FileManager.default.createDirectory(at: dossier.appendingPathComponent("Contents/MacOS"),
                                                withIntermediateDirectories: true)
        let v2 = await VerificateurSignatureSec(paquet: dossier).verifier()
        guard case .refusee = v2 else { Issue.record("paquet non signé accepté"); return }
    }

    @Test("un fichier modifié dans le paquet est dit comme tel")
    func motifs() {
        #expect(VerificateurSignatureSec.motif(errSecCSBadResource).contains("modifié, ajouté ou retiré"))
        #expect(VerificateurSignatureSec.motif(errSecCSUnsigned).contains("pas signé"))
        #expect(VerificateurSignatureSec.motif(-1).contains("OSStatus -1"))
    }
}
