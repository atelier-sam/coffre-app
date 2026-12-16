import CoreGraphics
import CoreImage
import Foundation

/// Le QR code qu'un site montre pour activer la double authentification : il contient l'adresse `otpauth://…`, rien d'autre.
public enum LecteurQR {
    /// La première adresse 2FA lue dans l'image (une capture de fenêtre peut contenir d'autres QR codes) ; nil s'il n'y en a pas.
    public static func adresse2FA(_ image: CGImage) -> String? {
        let detecteur = CIDetector(ofType: CIDetectorTypeQRCode, context: nil, options: [CIDetectorAccuracy: CIDetectorAccuracyHigh])
        let traits = detecteur?.features(in: CIImage(cgImage: image)) ?? []
        return traits.compactMap { ($0 as? CIQRCodeFeature)?.messageString }.first { $0.lowercased().hasPrefix("otpauth") }
    }

    /// Ce que l'adresse dit d'elle-même, pour PROPOSER un nom de service. La CLI reste seule juge de la graine.
    public static func etiquette(_ adresse: String) -> (emetteur: String, compte: String) {
        guard let u = URLComponents(string: adresse) else { return ("", "") }
        let morceaux = u.path.drop { $0 == "/" }.split(separator: ":", maxSplits: 1).map { $0.trimmingCharacters(in: .whitespaces) }
        let emetteur = u.queryItems?.first { $0.name.lowercased() == "issuer" }?.value ?? (morceaux.count == 2 ? morceaux[0] : "")
        return (emetteur, morceaux.last ?? "")
    }

    /// « Proton Mail » → « proton_mail » : la forme des services du coffre.
    public static func service(_ emetteur: String) -> String {
        emetteur.folding(options: [.diacriticInsensitive, .caseInsensitive], locale: nil).lowercased()
            .split { !($0.isASCII && ($0.isLetter || $0.isNumber)) }.joined(separator: "_")
    }
}
