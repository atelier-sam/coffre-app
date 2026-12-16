/// Codes de sortie de la CLI (docs/API.md § 4, SESSION.md § 2.3), TYPÉS.
///
/// Un code est une promesse faite à l'appelant : 3 dit « rien n'est parti », 5 dit « on ne sait pas,
/// relis ». Les confondre ferait croire qu'une écriture a échoué alors qu'elle a eu lieu. D'où un type
/// fermé plutôt qu'un entier : chaque `switch` de l'interface doit décider pour CHAQUE sens.
public enum CodeSortie: Equatable, Hashable, Sendable {
    case succes          // 0
    case absent          // 1 — absent, ou existe déjà sans --force (add)
    case usage           // 2 — dont valeur en argument, forme refusée, nom hors du jeu canonique
    case connexion       // 3 — connexion impossible : RIEN n'a été envoyé
    case inconnue        // 5 — la requête est partie, la réponse manque : relire
    case conflit         // 6 — conflit persistant après une relecture
    case refuse          // 7 — appareil refusé
    case integrite       // 8 — contrôle d'intégrité échoué ; cette clé n'ouvre pas ce coffre
    case sessionPerimee  // 9 — la clé perso a changé depuis l'ouverture : rouvrir
    case autre(Int32)    // tout autre code : jamais assimilé à un code connu

    public init(brut: Int32) {
        switch brut {
        case 0: self = .succes
        case 1: self = .absent
        case 2: self = .usage
        case 3: self = .connexion
        case 5: self = .inconnue
        case 6: self = .conflit
        case 7: self = .refuse
        case 8: self = .integrite
        case 9: self = .sessionPerimee
        default: self = .autre(brut)
        }
    }

    public var brut: Int32 {
        switch self {
        case .succes: 0
        case .absent: 1
        case .usage: 2
        case .connexion: 3
        case .inconnue: 5
        case .conflit: 6
        case .refuse: 7
        case .integrite: 8
        case .sessionPerimee: 9
        case .autre(let c): c
        }
    }

    /// Le sens, dans les mots d'API.md § 4, pour l'écran.
    public var sens: String {
        switch self {
        case .succes: "succès"
        case .absent: "absent"
        case .usage: "demande refusée par la CLI"
        case .connexion: "connexion impossible — rien n'a été envoyé"
        case .inconnue: "issue inconnue — la demande est partie, relire avant de refaire"
        case .conflit: "conflit persistant"
        case .refuse: "appareil refusé"
        case .integrite: "contrôle d'intégrité échoué"
        case .sessionPerimee: "session périmée : la clé perso a changé — déverrouiller à nouveau"
        case .autre(let c): "code de sortie inattendu (\(c))"
        }
    }
}
