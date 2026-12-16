import Foundation
import Observation

/// Où l'autorité de ce Mac est rangée. Injecté : les bancs rangent une clé logicielle, l'app le Secure
/// Enclave. Ni `charger` ni `creer` ne demandent la présence de l'utilisateur : seule la SIGNATURE le fait.
@MainActor
public protocol RangementAutorite: AnyObject {
    func charger() throws(RefusAutorite) -> (any SignataireAutorite)?
    func creer() throws(RefusAutorite) -> any SignataireAutorite
}

/// Le rangement réel : la clé du Secure Enclave sous `~/Library/Application Support/Coffre/autorite/`.
@MainActor
public final class RangementEnclave: RangementAutorite {
    let dossier: URL
    let nom: String

    public init(dossier: URL = AutoriteEnclave.dossierParDefaut(), nom: String = AutoriteEnclave.nomParDefaut) {
        self.dossier = dossier
        self.nom = nom
    }

    public func charger() throws(RefusAutorite) -> (any SignataireAutorite)? {
        try AutoriteEnclave.charger(dossier: dossier, nom: nom)
    }

    public func creer() throws(RefusAutorite) -> any SignataireAutorite {
        try AutoriteEnclave.creer(dossier: dossier, nom: nom)
    }
}

/// L'écran Appareils (PLAN P5), sans vue : ce qu'il montre, et les gestes signés (approuver, révoquer ; et, tant
/// qu'aucune chaîne n'est adoptée, fonder la chaîne depuis un plan, P7c).
///
/// Tout ce qui décide vit ici pour être éprouvé par les bancs ; la vue SwiftUI ne fait que lire cet état,
/// rapporter ce qui est à l'écran (`observer`) et transmettre les clics.
///
/// Gardes, dans l'ordre, AVANT que la CLI soit lancée (rien ne part si l'une manque) :
/// 1. un seul geste à la fois ;
/// 2. la demande est valide (jugée par la CLI au dernier rafraîchissement) ;
/// 3. elle est affichée au premier plan depuis 3 s (revue M6, `GardeAffichage`) ;
/// 4. une autorité est rangée sur ce Mac ET inscrite parmi les autorités épinglées ;
/// 5. le coffre perso est ouvert (le rechiffrement le lit ; le client le vérifie aussi).
///
/// Il n'y a plus de cases à cocher (tout agent autorisé a
/// accès au coffre) : une approbation accorde `Capacites.accordees`, toujours. Ce que l'appareil a DEMANDÉ n'est plus
/// qu'une indication, ignorée à l'approbation (PLAN § 9.4, D3).
@MainActor
@Observable
public final class EcranAppareils {
    public enum EtatAutorite: Equatable, Sendable {
        /// Pas encore regardé.
        case inconnue
        /// Aucune clé rangée sur ce Mac (avant la cérémonie, P6).
        case absente
        case prete(nom: String, clePublique: String)
        /// Rangement altéré, enclave indisponible : le motif, jamais une valeur secrète (il n'y en a pas).
        case illisible(String)
    }

    public enum Geste: Equatable, Sendable {
        case approbation(id: String)
        case revocation(nom: String)
        case fondation
    }

    /// Le plan de fondation choisi par l'utilisateur, lu par l'app, et le fichier d'où il vient (la CLI le relit).
    public struct PlanChoisi: Equatable, Sendable {
        public let plan: PlanFondation
        public let chemin: URL
    }

    /// Ce que le dernier geste a donné, à l'écran jusqu'au suivant.
    public struct Bilan: Equatable, Sendable {
        public let reussi: Bool
        public let message: String
    }

    public private(set) var vue: VueAppareils?
    public private(set) var demandes: [DemandeAcces] = []
    /// Pourquoi la dernière lecture a échoué (hôte injoignable…) ; l'état précédent reste affiché.
    public private(set) var erreurLecture: String?
    public private(set) var lectureEnCours = false
    public private(set) var autorite: EtatAutorite = .inconnue
    public private(set) var geste: Geste? { didSet { if geste != oldValue { debutGeste = geste == nil ? nil : Date() } } }
    public private(set) var debutGeste: Date?
    public var suivi: SuiviRechiffrement { client.suivi }
    public private(set) var bilan: Bilan?
    /// Le plan de fondation à l'écran (P7c), jusqu'à la fondation réussie ou à son retrait.
    public private(set) var planChoisi: PlanChoisi?

    @ObservationIgnored private var garde = GardeAffichage()
    @ObservationIgnored private var signataire: (any SignataireAutorite)?
    @ObservationIgnored private let client: ClientCoffre
    @ObservationIgnored private let rangement: RangementAutorite
    @ObservationIgnored private let horloge: Horloge

    public init(client: ClientCoffre, rangement: RangementAutorite, horloge: Horloge) {
        self.client = client
        self.rangement = rangement
        self.horloge = horloge
    }

    // MARK: - Lecture

    /// Le nombre de demandes VALIDES en attente : le badge de la barre des menus.
    public var enAttente: Int { demandes.filter(\.valide).count }

    /// L'autorité de ce Mac figure-t-elle parmi les autorités épinglées ? `nil` : on ne sait pas encore.
    public var autoriteInscrite: Bool? {
        guard case .prete(let nom, _) = autorite, let vue, vue.adopte else { return nil }
        return vue.autorites.contains { $0.nom == nom }
    }

    /// Relit le registre, la file et l'autorité rangée. Une lecture qui échoue garde l'état précédent.
    public func rafraichir() async {
        chargerAutorite()
        lectureEnCours = true
        defer { lectureEnCours = false }
        async let v = client.appareils()
        async let d = client.demandes()
        let (rv, rd) = await (v, d)
        var erreurs: [String] = []
        switch rv {
        case .success(let x): vue = x
        case .failure(let e): erreurs.append(e.description)
        }
        switch rd {
        case .success(let x): poserDemandes(x)
        case .failure(let e): erreurs.append(e.description)
        }
        erreurLecture = erreurs.isEmpty ? nil : erreurs.joined(separator: " — ")
    }

    /// La file seule (badge, relève périodique) : une demande neuve apparaît sans relire le registre.
    public func rafraichirDemandes() async {
        if case .success(let x) = await client.demandes() { poserDemandes(x) }
    }

    private func poserDemandes(_ nouvelles: [DemandeAcces]) {
        demandes = nouvelles
    }

    private func chargerAutorite() {
        do {
            if let s = try rangement.charger() {
                signataire = s
                autorite = .prete(nom: s.nom, clePublique: s.clePublique)
            } else {
                signataire = nil
                autorite = .absente
            }
        } catch {
            signataire = nil
            autorite = .illisible(error.description)
        }
    }

    // MARK: - Écran

    /// La vue rapporte ce qui est à l'écran à chaque changement (demandes affichées, fenêtre clé et app active).
    public func observer(affichees: Set<String>, premierPlan: Bool) {
        garde.observer(affichees: affichees, premierPlan: premierPlan, maintenant: horloge.maintenant())
    }

    /// Secondes avant que « Approuver » soit permis pour `id` (`nil` : pas affichée au premier plan).
    public func reste(_ id: String) -> TimeInterval? {
        garde.reste(id, maintenant: horloge.maintenant())
    }

    public func effacerBilan() { bilan = nil }

    // MARK: - Gestes

    /// Crée la clé d'autorité de ce Mac (cérémonie, P6). Refusé s'il en existe déjà une.
    public func creerAutorite() {
        do {
            let s = try rangement.creer()
            signataire = s
            autorite = .prete(nom: s.nom, clePublique: s.clePublique)
            bilan = Bilan(reussi: true, message: "Clé d'autorité « \(s.nom) » créée dans le Secure Enclave. Elle signera une fois inscrite parmi les autorités (cérémonie).")
        } catch {
            bilan = Bilan(reussi: false, message: error.description)
        }
    }

    public func approuver(_ id: String) async {
        guard geste == nil else { return }
        guard let demande = demandes.first(where: { $0.id == id }) else {
            return refuser("Cette demande n'est plus dans la file.")
        }
        guard demande.valide else { return refuser(demande.motif ?? "Demande invalide : rien n'est signé.") }
        guard garde.permet(id, maintenant: horloge.maintenant()) else {
            return refuser("Lis la demande avant de l'approuver : le bouton s'ouvre après \(Int(GardeAffichage.delai)) secondes à l'écran, fenêtre au premier plan.")
        }
        guard let s = signataireInscrit() else { return }
        geste = .approbation(id: id)
        let r = await client.approuver(demande, signataire: s)
        geste = nil
        conclure(r, succes: "« \(demande.nom ?? id) » approuvé.")
        await rafraichir()
    }

    public func revoquer(_ nom: String) async {
        guard geste == nil else { return }
        guard vue?.appareils.contains(where: { $0.nom == nom && $0.actif }) == true else {
            return refuser("« \(nom) » n'est pas un appareil actif.")
        }
        guard let s = signataireInscrit() else { return }
        geste = .revocation(nom: nom)
        let r = await client.revoquer(nom, signataire: s)
        geste = nil
        conclure(r, succes: "« \(nom) » révoqué.")
        await rafraichir()
    }

    // MARK: - Fondation (P7c)

    /// Le geste « Fonder la chaîne » n'existe que si le registre a été lu ET qu'aucune chaîne n'est adoptée : une
    /// fondation ne se rejoue pas (la CLI le refuserait, mais l'écran ne propose pas un geste voué au refus).
    public var fondationPossible: Bool { vue?.adopte == false }

    /// Lit le plan que l'utilisateur a choisi et le met à l'écran (le compte des 3 s repart de zéro : nouvel identifiant).
    /// Rien n'est lancé.
    public func choisirPlan(_ url: URL) {
        guard fondationPossible else { return refuser("Une chaîne est déjà adoptée : rien à fonder.") }
        let octets: Data
        do {
            let poignee = try FileHandle(forReadingFrom: url)
            defer { try? poignee.close() }
            octets = try poignee.read(upToCount: PlanFondation.tailleMax + 1) ?? Data()
        } catch {
            return refuser("Plan de fondation illisible.")
        }
        switch PlanFondation.lire(octets) {
        case .success(let plan):
            planChoisi = PlanChoisi(plan: plan, chemin: url)
            bilan = nil
        case .failure(let refus):
            planChoisi = nil
            refuser(refus.description)
        }
    }

    public func retirerPlan() {
        guard geste != .fondation else { return }
        planChoisi = nil
    }

    /// Fonde la chaîne depuis le plan à l'écran. Gardes, dans l'ordre, AVANT que la CLI soit lancée :
    /// 1. un seul geste à la fois ;
    /// 2. aucune chaîne adoptée, un plan à l'écran ;
    /// 3. le plan est affiché au premier plan depuis 3 s (revue M6, même garde que l'approbation) ;
    /// 4. une autorité est rangée sur ce Mac, et le plan l'inscrit sous son nom, avec sa clé, en portée « * » (elle n'est
    ///    évidemment pas encore inscrite parmi des autorités ÉPINGLÉES : c'est ce geste qui les pose).
    /// Le coffre perso ouvert est vérifié par le client (le temps R le lit).
    public func fonder(rechiffrer: Bool = true) async {
        guard geste == nil else { return }
        guard fondationPossible else { return refuser("Une chaîne est déjà adoptée : rien à fonder.") }
        guard let choisi = planChoisi else { return refuser("Choisis d'abord un plan de fondation.") }
        guard garde.permet(choisi.plan.idAffichage, maintenant: horloge.maintenant()) else {
            return refuser("Lis le plan avant de fonder : le bouton s'ouvre après \(Int(GardeAffichage.delai)) secondes à l'écran, fenêtre au premier plan.")
        }
        guard let s = signataire, case .prete = autorite else {
            return refuser("Aucune clé d'autorité sur ce Mac : crée-la d'abord, puis inscris sa clé publique dans le plan.")
        }
        guard choisi.plan.admet(s) else {
            return refuser("Le plan n'inscrit pas la clé de ce Mac (« \(s.nom) », portée « * ») : la signature serait refusée.")
        }
        geste = .fondation
        let r = await client.fonder(plan: choisi.plan, chemin: choisi.chemin, rechiffrer: rechiffrer, signataire: s)
        geste = nil
        conclure(r, succes: "Chaîne fondée, ancre \(choisi.plan.ancreGroupee).")
        if case .success = r { planChoisi = nil }
        await rafraichir()
    }

    private func signataireInscrit() -> (any SignataireAutorite)? {
        guard let signataire, case .prete = autorite else {
            refuser("Aucune clé d'autorité sur ce Mac : elle se crée pendant la cérémonie.")
            return nil
        }
        guard autoriteInscrite == true else {
            refuser("La clé de ce Mac (« \(signataire.nom) ») n'est pas inscrite parmi les autorités : la CLI refuserait sa signature.")
            return nil
        }
        return signataire
    }

    private func refuser(_ message: String) {
        bilan = Bilan(reussi: false, message: message)
    }

    private func conclure(_ r: Result<String, ErreurCommande>, succes: String) {
        switch r {
        case .success(let sortie):
            bilan = Bilan(reussi: true, message: sortie.isEmpty ? succes : "\(succes) \(sortie)")
        case .failure(.verrouillee):
            refuser("Déverrouille le coffre perso d'abord : le geste rechiffre aussi les secrets pour l'appareil.")
        case .failure(let e):
            refuser(e.description)
        }
    }
}
