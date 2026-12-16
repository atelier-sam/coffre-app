import Foundation

/// La recherche de la liste unique — PURE (aucune vue), éprouvée directement.
///
/// Pourquoi : chercher « M électronique » devait aussi trouver « m-electronique ». L'ancien filtre cherchait la requête ENTIÈRE comme sous-chaîne :
/// une espace, un accent ou un point de différence et l'entrée disparaissait. Ici :
/// - accents, casse et ponctuation ne comptent pas (`é` = `e`, `m-electronique.fr` = `m electronique fr`) ;
/// - chaque mot de la requête est cherché séparément, dans n'importe quel ordre ; tous doivent se trouver ;
/// - les mots collés valent les mots séparés (`melectronique` trouve `m-electronique`, et l'inverse) ;
/// - une faute de frappe par mot est tolérée, mais SEULEMENT quand rien ne correspond exactement : une
///   approximation ne vient jamais polluer des résultats justes (« des suggestions qui ne sont pas bonnes ») ;
/// - les résultats se classent : le nom de l'adresse ou du service d'abord, un mot entier avant un début de mot,
///   un début de mot avant un morceau.
/// L'index se calcule UNE fois par lecture de l'inventaire ; chaque frappe ne refait que la comparaison.
public struct IndexRecherche: Sendable {
    struct Fiche: Sendable {
        /// Les mots du nom (groupe, hôte, libellé) : ils pèsent double.
        let principaux: [String]
        /// Les mots du reste (identifiant, adresse, service, champ).
        let secondaires: [String]
        /// Tout le texte normalisé, mots séparés par une espace (« morceau de mot »).
        let joint: String
        /// Tout le texte sans aucun séparateur (« mots collés »).
        let colle: String
    }

    private let fiches: [String: Fiche]

    public init(_ entrees: [EntreeInventaire]) {
        var f: [String: Fiche] = [:]
        f.reserveCapacity(entrees.count)
        for e in entrees {
            let principaux = Recherche.mots(of: [e.groupe, e.hote, e.libelle])
            let secondaires = Recherche.mots(of: [e.identifiant, e.url, e.service, e.champ])
            let tous = principaux + secondaires
            f[e.id] = Fiche(principaux: principaux, secondaires: secondaires,
                            joint: tous.joined(separator: " "), colle: tous.joined())
        }
        fiches = f
    }

    /// Les entrées retenues avec leur score (plus haut = plus pertinent), dans l'ordre d'ENTRÉE.
    /// Requête vide : tout, score 0. Exacts d'abord ; à défaut seulement, les approchés.
    public func noter(_ entrees: [EntreeInventaire], requete: String) -> [(entree: EntreeInventaire, score: Int)] {
        let jetons = Recherche.mots(of: [requete])
        guard !jetons.isEmpty else { return entrees.map { ($0, 0) } }
        let colle = jetons.joined()
        var exacts: [(EntreeInventaire, Int)] = []
        var approches: [(EntreeInventaire, Int)] = []
        for e in entrees {
            guard let fiche = fiches[e.id] ?? IndexRecherche([e]).fiches[e.id] else { continue }
            if let s = Self.scoreExact(fiche, jetons: jetons, colle: colle) {
                exacts.append((e, s))
            } else if exacts.isEmpty, let s = Self.scoreApproche(fiche, jetons: jetons) {
                approches.append((e, s))
            }
        }
        return exacts.isEmpty ? approches : exacts
    }

    // Barème : mot entier 100, début de mot 80, morceau 40 ; ×2 dans le nom. Mots collés : 60 pour l'ensemble.
    static func scoreExact(_ f: Fiche, jetons: [String], colle: String) -> Int? {
        var total = 0
        for j in jetons {
            let p = meilleur(j, f.principaux)
            let s = meilleur(j, f.secondaires)
            var score = max(p * 2, s)
            if score == 0, f.joint.contains(j) { score = 40 }
            if score == 0 { total = -1; break }
            total += score
        }
        if total > 0 { return total }
        // « melectronique » contre « m-electronique », ou « m electronique » contre « melectronique.fr ».
        if colle.count >= 3, f.colle.contains(colle) { return 60 }
        return nil
    }

    static func meilleur(_ j: String, _ mots: [String]) -> Int {
        var m = 0
        for w in mots {
            if w == j { return 100 }
            if m < 80, w.hasPrefix(j) { m = 80 }
            else if m < 40, w.contains(j) { m = 40 }
        }
        return m
    }

    /// Une faute par mot de 4 lettres ou plus, deux à partir de 8 ; un mot plus court doit être exact.
    static func scoreApproche(_ f: Fiche, jetons: [String]) -> Int? {
        var total = 0
        for j in jetons {
            let tolere = j.count >= 8 ? 2 : (j.count >= 4 ? 1 : 0)
            var trouve = false
            for w in f.principaux + f.secondaires {
                if w.hasPrefix(j) || (tolere > 0 && (Recherche.distance(j, w, max: tolere) <= tolere
                    || (w.count > j.count && Recherche.distance(j, String(w.prefix(j.count)), max: tolere) <= tolere))) {
                    trouve = true
                    break
                }
            }
            if !trouve { return nil }
            total += 10
        }
        return total
    }
}

public enum Recherche {
    /// Minuscules sans accents, ponctuation → séparateur ; les mots non vides, dans l'ordre.
    public static func mots(of textes: [String]) -> [String] {
        var sortie: [String] = []
        for t in textes where !t.isEmpty {
            let plie = t.folding(options: [.diacriticInsensitive, .caseInsensitive, .widthInsensitive],
                                 locale: Locale(identifier: "fr_FR")).lowercased()
            var courant = ""
            for c in plie {
                if c.isLetter || c.isNumber { courant.append(c) } else if !courant.isEmpty {
                    sortie.append(courant)
                    courant = ""
                }
            }
            if !courant.isEmpty { sortie.append(courant) }
        }
        return sortie
    }

    /// Distance d'édition (Levenshtein) bornée : rend `max + 1` dès qu'elle est dépassée.
    static func distance(_ a: String, _ b: String, max borne: Int) -> Int {
        let x = Array(a), y = Array(b)
        if abs(x.count - y.count) > borne { return borne + 1 }
        if x.isEmpty { return y.count }
        if y.isEmpty { return x.count }
        var prec = Array(0...y.count)
        var cour = [Int](repeating: 0, count: y.count + 1)
        for i in 1...x.count {
            cour[0] = i
            var minimum = cour[0]
            for k in 1...y.count {
                cour[k] = Swift.min(prec[k] + 1, cour[k - 1] + 1, prec[k - 1] + (x[i - 1] == y[k - 1] ? 0 : 1))
                minimum = Swift.min(minimum, cour[k])
            }
            if minimum > borne { return borne + 1 }
            swap(&prec, &cour)
        }
        return prec[y.count]
    }
}
