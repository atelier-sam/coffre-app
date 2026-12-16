import Foundation

/// Un GROUPE de la liste unique et les entrées qui s'y rattachent : une ADRESSE (le compte de
/// connexion perso ET les clés du service infra au même endroit), ou un SERVICE sans adresse
/// (`agent_platform` et toutes ses clés). `hote` porte la clé du groupe (`EntreeInventaire.groupe`) :
/// une adresse, ou un nom de service. `id` = cette clé (une ligne par groupe).
public struct GroupeHote: Sendable, Equatable, Identifiable {
    public let hote: String
    public let entrees: [EntreeInventaire]
    public var id: String { hote }

    /// Le groupe est un SERVICE sans adresse (aucune de ses entrées n'a d'hôte) : la fiche montre
    /// le nom du service, pas un lien, et nomme chaque clé par son seul champ.
    public var estService: Bool { entrees.allSatisfy { $0.hote.isEmpty } }

    public init(hote: String, entrees: [EntreeInventaire]) {
        self.hote = hote
        self.entrees = entrees
    }

    /// L'hôte porte le badge « Utilisable par les agents » dès qu'UNE de ses entrées est infra.
    public var utilisableParAgents: Bool { entrees.contains { $0.estInfra } }
    /// L'identifiant à montrer sur la ligne : celui du compte de connexion (perso) d'abord.
    public var identifiantResume: String {
        (entrees.first { !$0.estInfra && !$0.identifiant.isEmpty }
         ?? entrees.first { !$0.identifiant.isEmpty })?.identifiant ?? ""
    }
}

/// Le classement de la liste unique — PUR (aucune vue), pour être éprouvé directement.
public enum Inventaire {
    /// `ascii_downcase` de jq, la MÊME clé de tri que la CLI (`_cle_tri`) : seules les capitales ASCII
    /// sont abaissées. Deux règles de tri divergeraient.
    static func cleTri(_ texte: String) -> String {
        String(texte.unicodeScalars.map { s -> Character in
            (s.value >= 65 && s.value <= 90) ? Character(Unicode.Scalar(s.value + 32)!) : Character(s)
        })
    }

    /// Sépare les entrées en (groupes par `groupe` — hôte, sinon service —, triés alpha ; entrées
    /// SANS groupe = « à ranger »). La clé vient de la CLI ; on ne la recalcule pas ici. Dans un
    /// groupe, le compte de connexion (perso) vient avant les clés du service (infra), puis par
    /// libellé. « À ranger » est trié par libellé.
    public static func classer(_ entrees: [EntreeInventaire]) -> (groupes: [GroupeHote], aRanger: [EntreeInventaire]) {
        var parHote: [String: [EntreeInventaire]] = [:]
        var aRanger: [EntreeInventaire] = []
        for e in entrees {
            if e.groupe.isEmpty {
                aRanger.append(e)
            } else {
                parHote[e.groupe, default: []].append(e)
            }
        }
        let groupes = parHote.keys.sorted { cleTri($0) < cleTri($1) }.map { hote in
            GroupeHote(hote: hote, entrees: parHote[hote]!.sorted(by: ordreDansLaFiche))
        }
        return (groupes, aRanger.sorted(by: ordreDansLaFiche))
    }

    /// L'adresse à OUVRIR pour un groupe : l'URL réelle d'une de ses entrées (schéma et chemin
    /// compris) — un outil local en http sur un port (Nginx Proxy Manager, http://10.0.0.1:81)
    /// ne s'ouvre pas en https. Sans URL http(s) connue, on la déduit de l'hôte : http pour une
    /// adresse locale (IP privée, localhost, .local), https sinon. nil pour ce qui n'est pas web
    /// (android:…, ftp:…, un service sans adresse).
    public static func adresseAOuvrir(hote: String, entrees: [EntreeInventaire]) -> URL? {
        let web = entrees.map(\.url).first { u in
            let bas = u.lowercased()
            return (bas.hasPrefix("http://") || bas.hasPrefix("https://")) && URL(string: u)?.host != nil
        }
        if let web, let url = URL(string: web) { return url }
        guard hote.range(of: "^[a-z0-9.-]+(:[0-9]+)?$", options: .regularExpression) != nil, hote.contains(".") || hote.hasPrefix("localhost")
        else { return nil }
        let nom = hote.split(separator: ":").first.map(String.init) ?? hote
        let local = nom == "localhost" || nom.hasSuffix(".local") || nom.hasPrefix("10.") || nom.hasPrefix("192.168.")
            || nom.range(of: "^172\\.(1[6-9]|2[0-9]|3[01])\\.", options: .regularExpression) != nil
        return URL(string: (local ? "http://" : "https://") + hote + "/")
    }

    /// Le filtre de la liste : la requête (casse ignorée, espaces de bord retirés) cherchée dans le
    /// groupe, le libellé, l'identifiant, l'HÔTE, l'ADRESSE et le service. Cas vécu : taper le
    /// domaine de la caisse ne sortait pas `caisse_suivi`, rangé sous son service et dont seule
    /// l'adresse portait le domaine. Requête vide → la liste entière, dans le même ordre.
    /// Les entrées retenues par la recherche (`Recherche.swift`), dans l'ordre d'entrée.
    public static func filtrer(_ entrees: [EntreeInventaire], requete: String,
                               index: IndexRecherche? = nil) -> [EntreeInventaire] {
        (index ?? IndexRecherche(entrees)).noter(entrees, requete: requete).map(\.entree)
    }

    /// La liste d'une recherche : mêmes groupes que `classer`, mais, requête non vide, rangés par
    /// PERTINENCE (le meilleur score d'une de leurs entrées), puis par ordre alphabétique à égalité.
    /// Requête vide : exactement `classer`.
    public static func rechercher(_ entrees: [EntreeInventaire], requete: String,
                                  index: IndexRecherche? = nil) -> (groupes: [GroupeHote], aRanger: [EntreeInventaire]) {
        let notees = (index ?? IndexRecherche(entrees)).noter(entrees, requete: requete)
        let c = classer(notees.map(\.entree))
        guard !Recherche.mots(of: [requete]).isEmpty else { return c }
        var score: [String: Int] = [:]
        for n in notees { score[n.entree.id] = n.score }
        func meilleur(_ l: [EntreeInventaire]) -> Int { l.map { score[$0.id] ?? 0 }.max() ?? 0 }
        let groupes = c.groupes.enumerated().sorted { a, b in
            let (sa, sb) = (meilleur(a.element.entrees), meilleur(b.element.entrees))
            return sa != sb ? sa > sb : a.offset < b.offset
        }.map(\.element)
        let aRanger = c.aRanger.enumerated().sorted { a, b in
            let (sa, sb) = (score[a.element.id] ?? 0, score[b.element.id] ?? 0)
            return sa != sb ? sa > sb : a.offset < b.offset
        }.map(\.element)
        return (groupes, aRanger)
    }

    /// Le badge « Utilisable par les agents » ne se pose QUE sur une entrée infra.
    public static func utilisableParAgents(_ e: EntreeInventaire) -> Bool { e.estInfra }

    /// Compte de connexion (perso) avant clés du service (infra), puis par libellé (clé de tri de la CLI).
    private static func ordreDansLaFiche(_ a: EntreeInventaire, _ b: EntreeInventaire) -> Bool {
        if a.estInfra != b.estInfra { return !a.estInfra }
        return cleTri(a.libelle) < cleTri(b.libelle)
    }
}
