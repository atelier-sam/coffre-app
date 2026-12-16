import CryptoKit
import Foundation

/// Ce que l'utilisateur a demandé en cliquant : la demande de signature que la CLI renvoie doit dire EXACTEMENT cela.
///
/// La CLI est celle du paquet, scellée par la signature de l'app ; ce contrôle ne la soupçonne pas, il lie
/// l'invite au clic. Sans lui, l'invite dirait ce que la CLI a préparé ; avec lui, l'utilisateur ne peut signer que le
/// geste qu'il a fait à l'écran (le bon appareil, l'accès complet, le bon code), et un écart arrête tout
/// AVANT l'invite.
public struct AttenteSignature: Equatable, Sendable {
    /// Le GESTE, tel que la demande de la CLI l'annonce (`"operation"`). Pour `ajout` et `revocation` c'est aussi le type
    /// de la transition ; la fondation signe une transition `ajout` (la transition 1 ajoute la confiance) mais s'annonce
    /// « fondation » : un juge d'approbation ne la prend jamais pour la sienne (`approbation.Preparation.operation`).
    public enum Operation: String, Sendable {
        case ajout
        case revocation
        case fondation
    }

    public let operation: Operation
    /// `ajout`, `revocation` : l'appareil ; `fondation` : « fondation » (le nom que la CLI met dans sa demande).
    public let nom: String
    /// `ajout` : les capacités accordées, aujourd'hui toujours `Capacites.accordees` (l'ordre ne compte pas) ;
    /// `revocation`, `fondation` : sans objet (la fondation porte les capacités de CHAQUE appareil dans `plan`).
    public let capacites: Set<String>
    /// `ajout` : le code de comparaison affiché dans la liste ; `revocation`, `fondation` : `nil`.
    public let code: String?
    /// `fondation` : le plan MONTRÉ à l'utilisateur (ancre, autorités, appareils et capacités) ; sinon `nil`.
    public let plan: PlanFondation?

    public static func ajout(nom: String, capacites: Set<String>, code: String) -> AttenteSignature {
        AttenteSignature(operation: .ajout, nom: nom, capacites: capacites, code: code, plan: nil)
    }

    public static func revocation(nom: String) -> AttenteSignature {
        AttenteSignature(operation: .revocation, nom: nom, capacites: [], code: nil, plan: nil)
    }

    public static func fondation(plan: PlanFondation) -> AttenteSignature {
        AttenteSignature(operation: .fondation, nom: "fondation", capacites: [], code: nil, plan: plan)
    }
}

/// Une demande de signature lue, jugée, prête pour l'invite (API § 7.6).
public struct DemandeJugee: Equatable, Sendable {
    /// Les DONNÉES SSHSIG à signer, dans l'ordre registre puis transition (recalculées ici, jamais reprises).
    public let lot: [Data]
    /// Le libellé de l'invite (revue M6) : l'appareil, le code, « accès complet » (ou le nombre de capacités si ce
    /// n'est pas le jeu complet) ; le détail est à l'écran.
    public let raison: String
}

/// Pourquoi une demande n'atteint pas l'invite. Les motifs nomment des champs, jamais une valeur secrète
/// (il n'y en a aucune dans une demande : registre et transition ne portent que des clés publiques).
public enum RefusDemande: Error, Equatable, Sendable, CustomStringConvertible {
    case illisible(String)
    case ecart(String)

    public var description: String {
        switch self {
        case .illisible(let m): "Demande de signature illisible : \(m)"
        case .ecart(let m): "La demande de signature ne correspond pas au geste : \(m)"
        }
    }
}

public enum DemandeSignature {
    /// Plafond d'une ligne de demande : registre ≤ 64 Kio et transition ≤ quelques Kio, en base64 (API § 7.6).
    public static let tailleMax = 1 << 20

    /// Les deux objets signés, chacun dans son espace (FORMAT § 11.1), dans cet ordre.
    static let attendus: [(nom: String, espace: String)] = [("registre", "coffre-registre"),
                                                            ("transition", "coffre-transition")]

    /// La donnée SSHSIG réellement signée (FORMAT § 11.1) :
    /// `"SSHSIG" ‖ chaîne(espace) ‖ chaîne("") ‖ chaîne("sha512") ‖ chaîne(SHA-512(message))`.
    public static func donneeSSHSIG(espace: String, message: Data) -> Data {
        Data("SSHSIG".utf8) + CleSSH.chaine(Data(espace.utf8)) + CleSSH.chaine(Data())
            + CleSSH.chaine(Data("sha512".utf8)) + CleSSH.chaine(Data(SHA512.hash(data: message)))
    }

    /// Empreinte de blob git (`sha1("blob <taille>\0" ‖ octets)`), celle des épingles et des transitions.
    public static func empreinteBlob(_ octets: Data) -> String {
        let entete = Data("blob \(octets.count)\u{0}".utf8)
        return Insecure.SHA1.hash(data: entete + octets).map { String(format: "%02x", $0) }.joined()
    }

    /// Groupes de 4 séparés par « - », comme `ancre.grouper` (affichage seulement).
    public static func grouper(_ code: String) -> String {
        stride(from: 0, to: code.count, by: 4).map { i -> String in
            let debut = code.index(code.startIndex, offsetBy: i)
            return String(code[debut..<code.index(debut, offsetBy: min(4, code.count - i))])
        }.joined(separator: "-")
    }

    /// Juge la ligne que la CLI a écrite sur `--demande-fd` contre le geste de l'utilisateur et l'autorité qui signera.
    public static func juger(_ ligne: Data, attendu: AttenteSignature, autorite: String)
        -> Result<DemandeJugee, RefusDemande> {
        guard ligne.count <= tailleMax else { return .failure(.illisible("plus de \(tailleMax) octets")) }
        guard let d = (try? JSONSerialization.jsonObject(with: ligne)) as? [String: Any] else {
            return .failure(.illisible("pas un objet JSON"))
        }
        let cles: Set<String> = ["format", "operation", "libelle", "nom", "code", "autorites", "rechiffrement", "a_signer"]
        guard Set(d.keys) == cles else { return .failure(.illisible("clés hors de la forme fermée")) }
        // `is Bool` ne distingue pas : sur Darwin un NSNumber 1 se convertit en Bool. Le type CF, lui, sépare
        // `true` (CFBoolean) de `1` (CFNumber), comme `type(v) is int` côté CLI.
        guard let format = d["format"] as? NSNumber, CFGetTypeID(format) != CFBooleanGetTypeID(),
              format.intValue == 1 else {
            return .failure(.illisible("format inconnu"))
        }
        guard let operation = d["operation"] as? String, let nom = d["nom"] as? String,
              let autorites = d["autorites"] as? [String], let aSigner = d["a_signer"] as? [[String: Any]]
        else { return .failure(.illisible("champ manquant ou mal typé")) }
        let code = d["code"] as? String
        guard d["code"] is NSNull || code != nil else { return .failure(.illisible("code mal typé")) }

        // 1. Le geste : opération, appareil, code.
        guard operation == attendu.operation.rawValue else {
            return .failure(.ecart("opération « \(operation) » au lieu de « \(attendu.operation.rawValue) »"))
        }
        guard nom == attendu.nom else { return .failure(.ecart("appareil « \(nom) » au lieu de « \(attendu.nom) »")) }
        guard code == attendu.code else { return .failure(.ecart("code de comparaison différent de celui affiché")) }
        guard autorites.contains(autorite) else {
            return .failure(.ecart("l'autorité « \(autorite) » n'est pas admise à signer cette transition"))
        }

        // 2. Les objets : exactement registre puis transition, chaque donnée RECALCULÉE depuis ses octets.
        guard aSigner.count == attendus.count else { return .failure(.illisible("a_signer : deux objets attendus")) }
        var octets: [Data] = []
        var lot: [Data] = []
        for (objet, attendu) in zip(aSigner, attendus) {
            guard Set(objet.keys) == ["nom", "espace", "octets_b64", "donnee_b64"],
                  objet["nom"] as? String == attendu.nom, objet["espace"] as? String == attendu.espace,
                  let o = (objet["octets_b64"] as? String).flatMap({ Data(base64Encoded: $0) }),
                  let donnee = (objet["donnee_b64"] as? String).flatMap({ Data(base64Encoded: $0) })
            else { return .failure(.illisible("a_signer : objet « \(attendu.nom) » hors de la forme")) }
            let recalculee = donneeSSHSIG(espace: attendu.espace, message: o)
            guard donnee == recalculee else {
                return .failure(.ecart("la donnée à signer pour « \(attendu.nom) » ne vient pas de ses octets"))
            }
            octets.append(o)
            lot.append(recalculee)
        }

        // 3. La fondation a son propre juge : tout le registre et toutes les autorités, contre le plan montré.
        if attendu.operation == .fondation {
            guard let plan = attendu.plan else { return .failure(.ecart("fondation sans plan montré")) }
            return jugerFondation(plan: plan, registre: octets[0], transition: octets[1],
                                  rechiffrementAnnonce: d["rechiffrement"]).map { DemandeJugee(lot: lot, raison: $0) }
        }

        // 3. Le registre dit le geste ; la transition est liée à CE registre.
        guard let registre = (try? JSONSerialization.jsonObject(with: octets[0])) as? [String: Any],
              let appareils = registre["appareils"] as? [String: Any],
              let appareil = appareils[nom] as? [String: Any],
              let actif = appareil["actif"] as? Bool,
              let capacites = appareil["capacites"] as? [String]
        else { return .failure(.ecart("le registre à signer ne décrit pas « \(nom) »")) }
        switch attendu.operation {
        case .ajout:
            guard actif else { return .failure(.ecart("le registre à signer n'active pas « \(nom) »")) }
            guard Set(capacites) == attendu.capacites, capacites.count == attendu.capacites.count else {
                return .failure(.ecart("les capacités du registre ne sont pas celles de l'accès accordé"))
            }
        case .revocation:
            guard !actif else { return .failure(.ecart("le registre à signer laisse « \(nom) » actif")) }
        case .fondation:
            return .failure(.ecart("fondation jugée hors de son juge"))  // inatteignable : retour plus haut
        }
        guard let transition = (try? JSONSerialization.jsonObject(with: octets[1])) as? [String: Any],
              transition["type"] as? String == operation,
              let apres = transition["apres"] as? [String: Any],
              apres["registre"] as? String == empreinteBlob(octets[0])
        else { return .failure(.ecart("la transition à signer n'est pas liée à ce registre")) }

        // 4. Le libellé de l'invite : « Coffre veut <raison> ».
        let raison: String
        switch attendu.operation {
        case .ajout:
            let n = capacites.count
            let portee = Set(capacites) == Set(Capacites.accordees) ? "accès complet" : "\(n) capacité\(n > 1 ? "s" : "")"
            raison = "approuver l'appareil « \(nom) » (code \(grouper(code ?? "")), \(portee))"
        case .revocation:
            raison = "révoquer l'appareil « \(nom) »"
        case .fondation:
            return .failure(.ecart("fondation jugée hors de son juge"))  // inatteignable : retour plus haut
        }
        return .success(DemandeJugee(lot: lot, raison: raison))
    }

    /// Les magasins dont la liste de destinataires peut changer (FORMAT § 11.4, `registre.MAGASINS`).
    static let magasins: Set<String> = ["perso", "infra", "serveur"]

    /// Le juge de la FONDATION (P7c) : la demande ne passe que si ce qui sera signé est EXACTEMENT le plan montré.
    ///
    /// - autorités : les octets que porte la transition 1 (`autorites_b64`) sont ceux que l'app a calculés du plan, donc
    ///   l'ancre signée est l'ancre affichée ; `apres.autorites` les désigne ;
    /// - registre : version 1, sans précédent, et ses appareils sont ceux du plan, ni plus ni moins, chacun avec la même
    ///   clé ssh, le même destinataire age, les mêmes capacités et le même état ;
    /// - transition : la 1, de type `ajout`, sans précédent ni état de confiance d'avant, liée à CE registre ;
    /// - magasins : ceux que la transition rechiffre sont ceux que la demande annonce (et que l'invite nomme). L'app ne
    ///   peut pas les prévoir (ils dépendent des listes d'avant, qu'elle ne lit pas) : elle les MONTRE dans l'invite,
    ///   depuis l'objet signé, et refuse une demande qui en cacherait ou en ajouterait un.
    ///
    /// Rend le libellé de l'invite, ou l'écart.
    static func jugerFondation(plan: PlanFondation, registre octetsRegistre: Data, transition octetsTransition: Data,
                               rechiffrementAnnonce: Any?) -> Result<String, RefusDemande> {
        func ecart(_ m: String) -> Result<String, RefusDemande> { .failure(.ecart(m)) }

        // Le registre v1, appareil par appareil.
        guard let registre = (try? JSONSerialization.jsonObject(with: octetsRegistre)) as? [String: Any],
              Set(registre.keys) == ["format", "version", "precedent", "appareils"],
              PlanFondation.entierUn(registre["format"]), PlanFondation.entierUn(registre["version"]),
              registre["precedent"] is NSNull,
              let fiches = registre["appareils"] as? [String: Any]
        else { return ecart("le registre à signer n'est pas un registre v1 sans précédent") }
        guard Set(fiches.keys) == Set(plan.appareils.map(\.nom)) else {
            return ecart("les appareils du registre ne sont pas ceux du plan")
        }
        for a in plan.appareils {
            guard let f = fiches[a.nom] as? [String: Any], Set(f.keys) == ["ssh", "age", "capacites", "actif"],
                  f["ssh"] as? String == a.ssh, f["age"] as? String == a.age,
                  PlanFondation.booleen(f["actif"]) == a.actif
            else { return ecart("la fiche de « \(a.nom) » n'est pas celle du plan") }
            guard let caps = f["capacites"] as? [String], caps.count == Set(caps).count, Set(caps) == Set(a.capacites) else {
                return ecart("les capacités de « \(a.nom) » ne sont pas celles du plan")
            }
        }

        // La transition 1, ses autorités (l'ancre) et son lien au registre.
        guard let t = (try? JSONSerialization.jsonObject(with: octetsTransition)) as? [String: Any],
              PlanFondation.entierUn(t["n"]), t["type"] as? String == "ajout", t["precedent"] is NSNull,
              let avant = t["avant"] as? [String: Any], avant["autorites"] is NSNull, avant["registre"] is NSNull,
              let apres = t["apres"] as? [String: Any]
        else { return ecart("la transition à signer n'est pas la transition 1 d'une fondation") }
        guard let b64 = t["autorites_b64"] as? String, let autorites = Data(base64Encoded: b64),
              autorites == plan.octetsAutorites
        else {
            return ecart("les autorités à signer ne sont pas celles du plan (ancre \(plan.ancreGroupee) attendue)")
        }
        guard apres["autorites"] as? String == empreinteBlob(plan.octetsAutorites) else {
            return ecart("la transition ne désigne pas les autorités du plan")
        }
        guard apres["registre"] as? String == empreinteBlob(octetsRegistre) else {
            return ecart("la transition à signer n'est pas liée à ce registre")
        }

        // Les magasins rechiffrés : ceux de l'objet signé, annoncés tels quels.
        guard let rechiffrement = t["rechiffrement"] as? [String: Any], Set(rechiffrement.keys).isSubset(of: magasins) else {
            return ecart("la transition rechiffre un magasin inconnu")
        }
        guard let annonce = rechiffrementAnnonce as? [String: Any], Set(annonce.keys) == Set(rechiffrement.keys) else {
            return ecart("les magasins annoncés ne sont pas ceux que la transition rechiffre")
        }

        let n = plan.appareils.count
        let liste = plan.appareils.map(\.nom).joined(separator: ", ")
        let rechiffre = rechiffrement.isEmpty ? "rien à rechiffrer" : "rechiffre " + rechiffrement.keys.sorted().joined(separator: ", ")
        return .success("fonder la chaîne (ancre \(plan.ancreGroupee) ; \(n) appareil\(n > 1 ? "s" : "") : \(liste) ; \(rechiffre))")
    }

    /// La ligne de réponse (sans « \n », le lanceur l'ajoute) : signatures brutes, ou refus.
    public static func reponse(autorite: String, signatures: [Data]?) -> Data {
        let objet: [String: Any]
        if let signatures, signatures.count == attendus.count {
            var s: [String: String] = [:]
            for (a, sig) in zip(attendus, signatures) { s[a.nom] = sig.base64EncodedString() }
            objet = ["autorite": autorite, "signatures": s]
        } else {
            objet = ["refus": true]
        }
        return (try? JSONSerialization.data(withJSONObject: objet, options: [.sortedKeys])) ?? Data(#"{"refus":true}"#.utf8)
    }

    /// Le dialogue complet, pour le lanceur : juger, faire signer (UNE invite), répondre. Tout échec avant
    /// la signature répond `{"refus":true}` (code 7 chez la CLI, rien n'est publié) et `surRefus` en dit le
    /// motif à l'écran.
    public static func dialogue(attendu: AttenteSignature, signataire: any SignataireAutorite,
                                surRefus: @escaping @Sendable (String) -> Void) -> DialogueAutorite {
        DialogueAutorite { ligne in
            switch juger(ligne, attendu: attendu, autorite: signataire.nom) {
            case .failure(let refus):
                surRefus(refus.description)
                return reponse(autorite: signataire.nom, signatures: nil)
            case .success(let jugee):
                do throws(RefusAutorite) {
                    let signatures = try await signataire.signer(jugee.lot, raison: jugee.raison)
                    return reponse(autorite: signataire.nom, signatures: signatures)
                } catch {
                    surRefus(error.description)
                    return reponse(autorite: signataire.nom, signatures: nil)
                }
            }
        }
    }
}
