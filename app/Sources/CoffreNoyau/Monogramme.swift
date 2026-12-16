import Foundation

/// La TUILE d'un compte dans la liste : une initiale sur une teinte stable, calculées SUR PLACE.
///
/// Pourquoi pas les favicons des sites : les télécharger enverrait la liste des sites du coffre à un
/// service tiers (ou à chaque site), à chaque ouverture. Une initiale et une teinte dérivées du nom
/// donnent le même repère visuel sans rien laisser sortir.
///
/// La teinte est prise dans une palette FERMÉE de huit couleurs sourdes, accordées au terracotta, à la
/// mousse et à l'ambre de l'atelier : un même site a toujours la même couleur, et la liste reste calme.
public struct Monogramme: Equatable, Sendable {
    public enum Genre: Equatable, Sendable {
        /// Une initiale (site, service).
        case lettre
        /// Une adresse IP ou un hôte local : pas d'initiale parlante, un pictogramme réseau.
        case reseau
        /// Une entrée sans adresse (« à ranger »).
        case note
    }

    public var genre: Genre
    public var lettre: String
    /// Indice dans la palette (0 ..< Monogramme.nombreDeTeintes).
    public var teinte: Int

    public static let nombreDeTeintes = 8

    /// `nom` : l'hôte d'une adresse, le nom d'un service, ou vide pour une entrée à ranger.
    public static func pour(_ nom: String) -> Monogramme {
        let n = nom.trimmingCharacters(in: .whitespaces).lowercased()
        guard !n.isEmpty else { return Monogramme(genre: .note, lettre: "", teinte: 0) }
        let sansPort = n.split(separator: ":").first.map(String.init) ?? n
        if sansPort.allSatisfy({ $0.isNumber || $0 == "." }) || sansPort == "localhost" || sansPort.hasSuffix(".local") {
            return Monogramme(genre: .reseau, lettre: "", teinte: teinteStable(sansPort.hasSuffix(".local") ? sansPort : "reseau"))
        }
        let base = racine(sansPort)
        let lettre = base.first(where: { $0.isLetter || $0.isNumber }).map { String($0).uppercased() } ?? "?"
        return Monogramme(genre: .lettre, lettre: lettre, teinte: teinteStable(base))
    }

    /// La tuile d'un AGENT : « claude/halo » → H, « claude/nord » → N (le projet distingue deux sessions du
    /// même programme : sinon deux « C » identiques), « portable » → P. La teinte vient du
    /// nom complet : deux agents différents ne partagent une couleur que par hasard de palette.
    public static func pourAgent(_ auteur: String) -> Monogramme {
        let a = auteur.trimmingCharacters(in: .whitespaces).lowercased()
        let dernier = a.split(separator: "/").last.map(String.init) ?? a
        guard let l = dernier.first(where: { $0.isLetter || $0.isNumber }) else {
            return Monogramme(genre: .note, lettre: "", teinte: 0)
        }
        return Monogramme(genre: .lettre, lettre: String(l).uppercased(), teinte: teinteStable("agent:" + a))
    }

    /// « www.m-electronique.fr » → « m-electronique » ; « ai.exemple.fr » → « exemple » (le nom
    /// qu'on reconnaît : sous-domaines d'un même site, même tuile) ; « agent_pilote » → tel quel.
    static func racine(_ hote: String) -> String {
        var morceaux = hote.split(separator: ".").map(String.init)
        if morceaux.first == "www" { morceaux.removeFirst() }
        guard morceaux.count >= 2 else { return morceaux.first ?? hote }
        // Suffixes composés courants : « exemple.co.uk », « exemple.com.au ».
        let composes: Set<String> = ["co", "com", "org", "net", "gouv", "ac"]
        if morceaux.count >= 3, composes.contains(morceaux[morceaux.count - 2]) {
            return morceaux[morceaux.count - 3]
        }
        return morceaux[morceaux.count - 2]
    }

    /// FNV-1a 32 bits : stable d'une version à l'autre (jamais `hashValue`, qui change à chaque lancement).
    static func teinteStable(_ texte: String) -> Int {
        var h: UInt32 = 2_166_136_261
        for o in texte.utf8 {
            h ^= UInt32(o)
            h = h &* 16_777_619
        }
        return Int(h % UInt32(nombreDeTeintes))
    }
}
