import Foundation

/// Où changer le mot de passe d'un site : son adresse normalisée `/.well-known/change-password` (W3C), sinon sa page d'accueil.
public enum PageDeChangement {
    /// Le site répond-il vraiment à cette adresse ? Certains rendent 200 à tout : une adresse inventée sert de témoin (méthode du W3C).
    public static func trouver(_ hote: String) async -> URL? {
        guard let accueil = URL(string: "https://\(hote)"), accueil.host() != nil else { return nil }
        let connu = accueil.appending(path: ".well-known/change-password")
        async let bonne = repond(connu)
        async let temoin = repond(accueil.appending(path: ".well-known/resource-that-should-not-exist-whose-status-code-should-not-be-200"))
        let (b, t) = await (bonne, temoin)
        return b && !t ? connu : accueil
    }

    private static func repond(_ u: URL) async -> Bool {
        var q = URLRequest(url: u, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 4)
        q.httpShouldHandleCookies = false
        guard let (_, r) = try? await URLSession(configuration: .ephemeral).data(for: q) else { return false }
        return (r as? HTTPURLResponse).map { 200..<300 ~= $0.statusCode } ?? false
    }
}
