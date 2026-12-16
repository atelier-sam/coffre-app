import Foundation

/// Un code 2FA calculé par la CLI (`coffre 2fa --tous`), et le temps qu'il lui reste.
public struct Code2FA: Decodable, Equatable, Sendable {
    public var id: String
    /// Le compte écrit dans le QR code (« alice@exemple.fr »), vide s'il n'y en a pas.
    public var compte: String
    public var code: String
    /// Le code de la période d'après : l'écran bascule à l'heure, sans attendre la CLI.
    public var suivant: String
    public var reste: Int
    public var periode: Int

    enum CodingKeys: String, CodingKey {
        case id, compte, code, suivant, reste = "reste_s", periode = "periode_s"
    }

    /// Quand ce code cesse de valoir. Les périodes sont calées sur l'heure universelle : la vraie fin est le multiple de la
    /// période le plus proche, pas « reçu + reste » (en retard de l'arrondi et du temps de la commande).
    public func fin(_ recu: Date) -> Date {
        let p = Double(periode)
        return Date(timeIntervalSince1970: ((recu.timeIntervalSince1970 + Double(reste)) / p).rounded() * p)
    }

    /// « 123 456 », « 1234 5678 » : la forme dont on le recopie.
    public var espace: String {
        let moitie = code.index(code.startIndex, offsetBy: code.count / 2)
        return code[..<moitie] + " " + code[moitie...]
    }
}

extension EntreeInventaire {
    /// Une clé d'infra dont le champ dit « totp » ou « 2fa » : la règle de la CLI (`double_facteur.CHAMP_GRAINE`).
    public var estGraine2FA: Bool {
        estInfra && champ.lowercased().split(whereSeparator: { "._-".contains($0) }).contains { $0 == "totp" || $0 == "2fa" }
    }
}
