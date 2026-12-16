import Foundation

/// Ce qu'un message demande, pour le JOURNAL : le nom de l'action, jamais son contenu.
public enum ActionRelais: String, Sendable, Equatable {
    case ping
    case ouvrirApp = "open-app"
    case chercher = "search"
    case enregistrer = "save"
    case etatCompte = "site-state"
    case services
    case rangerCle = "save-service"
    case cleConnue = "key-known"
    case comptesDuSite = "site-accounts"
    case remplir = "site-fill"
    case epreuvePair = "epreuve-pair"
    case inconnue
    case illisible
}

/// Une capture de connexion : l'URL et l'identifiant sont des NOMS (ils désignent l'entrée et partent
/// en arguments de `site-add`), le mot de passe et la note sont des VALEURS (entrée standard).
public struct SaisieSite: Sendable, Equatable {
    public let url: String
    public let identifiant: String
    public let motDePasse: String
    public let note: String

    public init(url: String, identifiant: String, motDePasse: String, note: String) {
        self.url = url
        self.identifiant = identifiant
        self.motDePasse = motDePasse
        self.note = note
    }
}

/// Une clé de SERVICE capturée sur une page (jeton d'API…). Le service et le champ sont des NOMS (arguments de `add`), la page
/// un hôte (motif de l'écriture) ; la valeur ne passe que par l'entrée standard.
public struct SaisieCle: Sendable, Equatable {
    public let service: String
    public let champ: String
    public let valeur: String
    public let page: String

    public init(service: String, champ: String, valeur: String, page: String) {
        self.service = service
        self.champ = champ
        self.valeur = valeur
        self.page = page
    }
}

/// Un service de l'infra et les noms de ses champs : de quoi proposer où ranger une clé. Jamais une valeur.
public struct ServiceConnu: Codable, Sendable, Equatable {
    public let service: String
    public let champs: [String]

    public init(service: String, champs: [String]) {
        self.service = service
        self.champs = champs
    }
}

/// Ce que le coffre sait d'un compte qui vient de servir sur une page : de quoi se taire quand il n'y a rien à ranger.
public enum EtatCompte: String, Sendable, Equatable {
    case identique, different, absent, verrouille
}

/// Une requête VALIDÉE. `chercher` et `enregistrer` visent toujours le coffre perso : la cible pro est
/// refusée à l'analyse (R2, comme l'hôte Python).
public enum RequeteRelais: Sendable, Equatable {
    case ping
    case ouvrirApp
    case chercher(String)
    case enregistrer(SaisieSite)
    case etatCompte(SaisieSite)
    case services
    case rangerCle(SaisieCle)
    /// Cette valeur, qui vient d'être copiée, est-elle déjà au coffre ? La réponse dit des noms.
    case cleConnue(String)
    case comptesDuSite(PageQuiDemande)
    case remplir(PageQuiDemande, id: String)
    /// Épreuve du pair (construire.sh) : l'app répond qu'elle a accepté l'hôte, sans rien servir.
    case epreuvePair

    public var action: ActionRelais {
        switch self {
        case .ping: .ping
        case .ouvrirApp: .ouvrirApp
        case .chercher: .chercher
        case .enregistrer: .enregistrer
        case .etatCompte: .etatCompte
        case .services: .services
        case .rangerCle: .rangerCle
        case .cleConnue: .cleConnue
        case .comptesDuSite: .comptesDuSite
        case .remplir: .remplir
        case .epreuvePair: .epreuvePair
        }
    }

    /// La forme NORMALISÉE que l'hôte envoie à l'app — relue par le même `AnalyseRelais.analyser`
    /// (une seule règle des deux côtés, jamais une jumelle).
    public func corps() -> Data {
        var o: [String: Any]
        switch self {
        case .ping: o = ["action": "ping"]
        case .ouvrirApp: o = ["action": "open-app"]
        case .epreuvePair: o = ["action": "epreuve-pair"]
        case .chercher(let q): o = ["action": "search", "target": "perso", "query": q]
        case .enregistrer(let s):
            o = ["action": "save", "target": "perso", "url": s.url, "username": s.identifiant,
                 "password": s.motDePasse, "note": s.note]
        case .etatCompte(let s):
            o = ["action": "site-state", "target": "perso", "url": s.url, "username": s.identifiant, "password": s.motDePasse]
        case .services: o = ["action": "services"]
        case .rangerCle(let s):
            o = ["action": "save-service", "service": s.service, "champ": s.champ, "value": s.valeur, "page": s.page]
        case .cleConnue(let v): o = ["action": "key-known", "value": v]
        case .comptesDuSite(let p): o = ["action": "site-accounts", "cadres": p.cadres]
        case .remplir(let p, let id): o = ["action": "site-fill", "cadres": p.cadres, "id": id]
        }
        // Des chaînes et des listes de chaînes se sérialisent toujours.
        return (try? JSONSerialization.data(withJSONObject: o, options: [.sortedKeys, .withoutEscapingSlashes])) ?? Data()
    }
}

/// Métadonnées d'un compte trouvé — JAMAIS un mot de passe (`site-find`, R2).
public struct ResultatRecherche: Codable, Sendable, Equatable {
    public let id: String
    public let name: String
    public let username: String
    public let url: String

    public init(id: String, name: String, username: String, url: String) {
        self.id = id
        self.name = name
        self.username = username
        self.url = url
    }
}

/// Les réponses, dans les FORMES de l'hôte Python (cli/coffre_cli/hote_natif.py) : l'extension les lit
/// telles quelles (`ok`, `error`, `results`, `message`, `dashboard`).
public enum ReponseRelais: Sendable, Equatable {
    case ping(dashboard: Bool)
    case ok
    case resultats([ResultatRecherche])
    case services([ServiceConnu])
    /// Où la clé est déjà rangée ; vide si nulle part.
    case connues([ServiceConnu])
    case enregistre(String)
    case etat(EtatCompte)
    /// `approuve` : L'utilisateur a déjà donné son accord pour ce site depuis l'ouverture ; sinon le premier remplissage le demande.
    case comptes(ComptesDuSite, approuve: Bool)
    case couple(CoupleARemplir)
    case epreuve
    case erreur(String)

    public var ok: Bool {
        if case .erreur = self { return false }
        return true
    }

    /// Le motif d'une erreur (nil sinon) — pour les bancs et l'écran, jamais pour un journal.
    public var motif: String? {
        if case .erreur(let m) = self { return m }
        return nil
    }

    public func objet() -> [String: Any] {
        switch self {
        case .ping(let d): ["ok": true, "dashboard": d]
        case .ok: ["ok": true]
        case .resultats(let r):
            ["ok": true, "results": r.map { ["id": $0.id, "name": $0.name, "username": $0.username, "url": $0.url] }]
        case .services(let s): ["ok": true, "services": Self.noms(s)]
        case .connues(let s): ["ok": true, "connues": Self.noms(s)]
        case .enregistre(let m): ["ok": true, "message": m]
        case .etat(let e): ["ok": true, "etat": e.rawValue]
        case .comptes(let c, let approuve):
            ["ok": true, "site": c.site, "approuve": approuve, "comptes": c.comptes.map {
                ["id": $0.id, "identifiant": $0.identifiant, "hote": $0.hote, "exact": $0.exact] as [String: Any]
            }]
        case .couple(let c): ["ok": true, "identifiant": c.identifiant, "mot_de_passe": c.motDePasse]
        case .epreuve: ["ok": true, "epreuve": MessagesRelais.epreuveAcceptee]
        case .erreur(let m): ["ok": false, "error": m]
        }
    }

    private static func noms(_ l: [ServiceConnu]) -> [[String: Any]] { l.map { ["service": $0.service, "champs": $0.champs] } }

    private static func noms(_ brut: Any?) -> [ServiceConnu]? {
        guard let liste = brut as? [[String: Any]] else { return nil }
        var r: [ServiceConnu] = []
        for d in liste {
            guard Set(d.keys) == ["service", "champs"], let s = d["service"] as? String, let c = d["champs"] as? [String] else { return nil }
            r.append(ServiceConnu(service: s, champs: c))
        }
        return r
    }

    /// Le JSON envoyé. Au-delà de la borne d'un message, une erreur qui le dit (elle, tient toujours).
    public func json(borne: Int = BornesRelais.message) -> Data {
        let options: JSONSerialization.WritingOptions = [.sortedKeys, .withoutEscapingSlashes]
        if let d = try? JSONSerialization.data(withJSONObject: objet(), options: options), d.count <= borne {
            return d
        }
        let repli: [String: Any] = ["ok": false, "error": MessagesRelais.reponseTropLongue]
        return (try? JSONSerialization.data(withJSONObject: repli, options: options)) ?? Data()
    }

    /// Relit une réponse de l'app, FORMES FERMÉES : l'hôte ne transmet à Chrome que ce qu'il sait
    /// réécrire lui-même (une app qui répondrait autre chose est traitée comme illisible).
    public static func depuis(_ donnees: Data) -> ReponseRelais? {
        guard let o = try? JSONSerialization.jsonObject(with: donnees) as? [String: Any],
              let okBrut = o["ok"], estBooleen(okBrut), let ok = okBrut as? Bool else { return nil }
        let cles = Set(o.keys)
        if !ok {
            guard cles == ["ok", "error"], let m = o["error"] as? String else { return nil }
            return .erreur(m)
        }
        switch cles {
        case ["ok"]:
            return .ok
        case ["ok", "dashboard"]:
            guard let d = o["dashboard"], estBooleen(d), let b = d as? Bool else { return nil }
            return .ping(dashboard: b)
        case ["ok", "message"]:
            return (o["message"] as? String).map { .enregistre($0) }
        case ["ok", "etat"]:
            return (o["etat"] as? String).flatMap(EtatCompte.init(rawValue:)).map { .etat($0) }
        case ["ok", "site", "approuve", "comptes"]:
            guard let site = o["site"] as? String, let a = o["approuve"], estBooleen(a), let approuve = a as? Bool,
                  let liste = o["comptes"] as? [Any] else { return nil }
            var r: [CompteDuSite] = []
            for e in liste {
                guard let d = e as? [String: Any], Set(d.keys) == ["id", "identifiant", "hote", "exact"],
                      let i = d["id"] as? String, let n = d["identifiant"] as? String, let h = d["hote"] as? String,
                      let x = d["exact"], estBooleen(x), let exact = x as? Bool else { return nil }
                r.append(CompteDuSite(id: i, identifiant: n, hote: h, exact: exact))
            }
            return .comptes(ComptesDuSite(site: site, comptes: r), approuve: approuve)
        case ["ok", "identifiant", "mot_de_passe"]:
            guard let i = o["identifiant"] as? String, let m = o["mot_de_passe"] as? String else { return nil }
            return .couple(CoupleARemplir(identifiant: i, motDePasse: m))
        case ["ok", "epreuve"]:
            return o["epreuve"] as? String == MessagesRelais.epreuveAcceptee ? .epreuve : nil
        case ["ok", "services"]:
            return noms(o["services"]).map { .services($0) }
        case ["ok", "connues"]:
            return noms(o["connues"]).map { .connues($0) }
        case ["ok", "results"]:
            guard let liste = o["results"] as? [Any] else { return nil }
            var r: [ResultatRecherche] = []
            for e in liste {
                guard let d = e as? [String: Any], Set(d.keys) == ["id", "name", "username", "url"],
                      let i = d["id"] as? String, let n = d["name"] as? String,
                      let u = d["username"] as? String, let l = d["url"] as? String else { return nil }
                r.append(ResultatRecherche(id: i, name: n, username: u, url: l))
            }
            return .resultats(r)
        default:
            return nil
        }
    }
}

/// Un VRAI booléen JSON (`true`/`false`), pas un nombre que Foundation convertirait.
func estBooleen(_ v: Any) -> Bool {
    CFGetTypeID(v as AnyObject) == CFBooleanGetTypeID()
}

/// Les mots des réponses. Ceux que l'hôte Python disait déjà sont repris mot pour mot.
public enum MessagesRelais {
    public static let refusPro = "cible « pro » coupée jusqu'à la phase 4 : une connexion de site va dans le "
        + "coffre perso (profil Chrome à régler sur « perso »)"
    public static let cibleInconnue = "cible inconnue (perso)"
    public static let requeteCourte = "requête trop courte (≥2 caractères)"
    public static let urlOuMotDePasseManquant = "URL ou mot de passe manquant"
    public static let nomDeCleInvalide = "nom de service ou de champ invalide (lettres, chiffres, « _ », « . », « - »)"
    public static let valeurManquante = "valeur manquante"
    public static func clePosee(_ s: SaisieCle) -> String { "\(s.service).\(s.champ) rangé dans le coffre" }
    public static func cleRemplacee(_ s: SaisieCle) -> String { "\(s.service).\(s.champ) remplacé, l'ancienne valeur reste dans l'historique" }
    public static let ajoute = "Ajouté au coffre perso"
    public static let misAJour = "Mis à jour dans le coffre perso"
    public static let enregistre = "Enregistré dans le coffre perso"
    /// Une entrée EXISTANTE (même site, même identifiant), remplacée APRÈS confirmation dans
    /// Coffre.app (task #9) — distinct de `misAJour` (une mise à jour que `site-add` a décidée seul,
    /// sans qu'une entrée existante ait été détectée AVANT l'écriture).
    public static let remplaceConfirme = "Remplacé dans le coffre perso (confirmé)"
    public static let remplacementRefuse = "Remplacement refusé : l'entrée n'a pas été modifiée"
    public static let remplacementExpire = "Remplacement non confirmé (délai dépassé) : l'entrée n'a pas été modifiée"
    public static let verrouille = "Coffre verrouillé : déverrouille-le dans l'application puis réessaie"
    public static let remplissageRefuse = "Remplissage annulé"
    public static let pageRefusee = "Page refusée : le coffre ne remplit qu'une page du site du compte, en https"
    public static let compteDUnAutreSite = "Ce compte n'est pas celui de ce site"
    public static let actionInconnue = "action inconnue"
    public static let messageIllisible = "message illisible (objet JSON UTF-8 attendu)"
    public static let champInvalide = "champ invalide (texte attendu)"
    public static let reponseTropLongue = "réponse trop longue pour Chrome (plus d'1 Mo)"
    public static let epreuveAcceptee = "pair accepté"
    public static func tropLong(_ champ: String, _ borne: Int) -> String { "\(champ) trop long (au plus \(borne) caractères)" }
}

public enum AnalyseRelais: Sendable, Equatable {
    case requete(RequeteRelais)
    case refus(ReponseRelais)

    /// Lit un message de Chrome (ou la forme normalisée de l'hôte), dans l'ORDRE des contrôles de
    /// l'hôte Python — un même message y reçoit donc le même refus. Écarts voulus, dits :
    ///   • une action inconnue est REFUSÉE (Python l'enregistrait comme une capture) : rien ne s'écrit
    ///     sur un message qu'on ne comprend pas ;
    ///   • `open-app` s'ajoute à `open-dashboard` (même geste : Coffre.app devant) ;
    ///   • un champ qui n'est pas du texte est refusé par son nom (Python levait une exception) ;
    ///   • des bornes de longueur (les noms partent en arguments de la CLI).
    public static func analyser(_ corps: Data) -> (action: ActionRelais, analyse: AnalyseRelais) {
        guard String(data: corps, encoding: .utf8) != nil,
              let o = try? JSONSerialization.jsonObject(with: corps) as? [String: Any] else {
            return (.illisible, .refus(.erreur(MessagesRelais.messageIllisible)))
        }
        let brute = o["action"]
        let action: ActionRelais
        switch brute {
        case nil, is NSNull: action = .enregistrer
        case let s as String:
            switch s {
            case "ping": action = .ping
            case "open-dashboard", "open-app": action = .ouvrirApp
            case "search": action = .chercher
            case "save": action = .enregistrer
            case "site-state": action = .etatCompte
            case "services": action = .services
            case "save-service": action = .rangerCle
            case "key-known": action = .cleConnue
            case "site-accounts": action = .comptesDuSite
            case "site-fill": action = .remplir
            case "epreuve-pair": action = .epreuvePair
            default: return (.inconnue, .refus(.erreur(MessagesRelais.actionInconnue)))
            }
        default:
            return (.inconnue, .refus(.erreur(MessagesRelais.actionInconnue)))
        }
        switch action {
        case .ping: return (action, .requete(.ping))
        case .ouvrirApp: return (action, .requete(.ouvrirApp))
        case .epreuvePair: return (action, .requete(.epreuvePair))
        case .chercher: return (action, chercher(o))
        case .enregistrer: return (action, enregistrer(o))
        case .etatCompte:
            // Les mêmes champs, les mêmes bornes qu'un enregistrement : c'est lui qui suivra peut-être.
            guard case .requete(.enregistrer(let s)) = enregistrer(o) else { return (action, enregistrer(o)) }
            return (action, .requete(.etatCompte(s)))
        case .services: return (action, .requete(.services))
        case .rangerCle: return (action, rangerCle(o))
        case .cleConnue:
            guard let v = texte(o, "value")?.trimmingCharacters(in: blancs), !v.isEmpty else { return (action, .refus(.erreur(MessagesRelais.valeurManquante))) }
            guard v.count <= BornesRelais.motDePasse else {
                return (action, .refus(.erreur(MessagesRelais.tropLong("valeur", BornesRelais.motDePasse))))
            }
            return (action, .requete(.cleConnue(v)))
        case .comptesDuSite, .remplir:
            // Formes seulement : c'est la CLI qui juge les origines.
            guard let cadres = o["cadres"] as? [String], (1...16).contains(cadres.count), cadres.allSatisfy({ $0.count <= BornesRelais.url })
            else { return (action, .refus(.erreur(MessagesRelais.pageRefusee))) }
            let page = PageQuiDemande(cadres: cadres)
            if action == .comptesDuSite { return (action, .requete(.comptesDuSite(page))) }
            guard let id = o["id"] as? String, id.wholeMatch(of: /[0-9a-f]{32}/) != nil else {
                return (action, .refus(.erreur(MessagesRelais.champInvalide)))
            }
            return (action, .requete(.remplir(page, id: id)))
        case .inconnue, .illisible: return (action, .refus(.erreur(MessagesRelais.actionInconnue)))
        }
    }

    /// `(msg.get(nom) or "")` de Python : absent ou nul ⇒ "" ; autre chose qu'un texte ⇒ nil (refus).
    private static func texte(_ o: [String: Any], _ nom: String) -> String? {
        switch o[nom] {
        case nil, is NSNull: return ""
        case let s as String: return s
        default: return nil
        }
    }

    private static let blancs = CharacterSet.whitespacesAndNewlines

    private static func chercher(_ o: [String: Any]) -> AnalyseRelais {
        guard let brute = texte(o, "query") else { return .refus(.erreur(MessagesRelais.champInvalide)) }
        let requete = brute.trimmingCharacters(in: blancs)
        switch o["target"] as? String {
        case "pro": return .refus(.erreur(MessagesRelais.refusPro))
        case "perso": break
        default: return .refus(.erreur(MessagesRelais.cibleInconnue))
        }
        if requete.count < 2 { return .refus(.erreur(MessagesRelais.requeteCourte)) }
        if requete.count > BornesRelais.requete {
            return .refus(.erreur(MessagesRelais.tropLong("requête", BornesRelais.requete)))
        }
        return .requete(.chercher(requete))
    }

    /// Plus stricte que la CLI (qui reste juge du nom) : un nom ne commence jamais par « - », il part en argument.
    static func nomDeCle(_ s: String) -> Bool { s.wholeMatch(of: /[A-Za-z0-9_][A-Za-z0-9_.\-]{0,63}/) != nil }

    private static func rangerCle(_ o: [String: Any]) -> AnalyseRelais {
        guard let service = texte(o, "service"), let champ = texte(o, "champ"), let brute = texte(o, "value"),
              let page = texte(o, "page") else { return .refus(.erreur(MessagesRelais.champInvalide)) }
        let valeur = brute.trimmingCharacters(in: blancs)
        guard nomDeCle(service), nomDeCle(champ) else { return .refus(.erreur(MessagesRelais.nomDeCleInvalide)) }
        guard !valeur.isEmpty else { return .refus(.erreur(MessagesRelais.valeurManquante)) }
        guard valeur.count <= BornesRelais.motDePasse else {
            return .refus(.erreur(MessagesRelais.tropLong("valeur", BornesRelais.motDePasse)))
        }
        // L'hôte seul : un chemin ou une requête peuvent porter un secret, et le motif est gardé pour toujours.
        guard page.wholeMatch(of: /[A-Za-z0-9.:\-\[\]]{1,253}/) != nil else { return .refus(.erreur(MessagesRelais.champInvalide)) }
        return .requete(.rangerCle(SaisieCle(service: service, champ: champ, valeur: valeur, page: page)))
    }

    private static func enregistrer(_ o: [String: Any]) -> AnalyseRelais {
        guard let urlBrute = texte(o, "url"), let identifiant = texte(o, "username"),
              let motDePasse = texte(o, "password"), let noteBrute = texte(o, "note") else {
            return .refus(.erreur(MessagesRelais.champInvalide))
        }
        let url = urlBrute.trimmingCharacters(in: blancs)
        let note = noteBrute.trimmingCharacters(in: blancs)
        if url.isEmpty || motDePasse.isEmpty { return .refus(.erreur(MessagesRelais.urlOuMotDePasseManquant)) }
        switch o["target"] as? String {
        case "pro": return .refus(.erreur(MessagesRelais.refusPro))
        case "perso": break
        default: return .refus(.erreur(MessagesRelais.cibleInconnue))
        }
        for (nom, valeur, borne) in [("URL", url, BornesRelais.url), ("identifiant", identifiant, BornesRelais.identifiant),
                                     ("note", note, BornesRelais.note), ("mot de passe", motDePasse, BornesRelais.motDePasse)]
            where valeur.count > borne {
            return .refus(.erreur(MessagesRelais.tropLong(nom, borne)))
        }
        return .requete(.enregistrer(SaisieSite(url: url, identifiant: identifiant, motDePasse: motDePasse, note: note)))
    }
}
