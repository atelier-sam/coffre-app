import Foundation
import Observation

/// L'assistant « Mise en service » (PLAN § 9.12), sans vue : ce qu'il montre et les gestes qu'il lance.
///
/// Tout ce qui décide vit ici pour être éprouvé par les bancs ; la vue SwiftUI lit cet état et transmet les clics.
///
/// Principes (PLAN § 9.12) :
///   • AUCUN journal d'étapes. L'état de chaque étape et l'étape en cours viennent de `coffre mise-en-service etat`
///     (`EtatMiseEnService`), relu à chaque ouverture et après CHAQUE geste. Ce que l'assistant garde en plus est
///     de l'écran, jamais de l'avancement : le dernier refus (`blocage`), le diff à blanc que l'utilisateur a sous les yeux,
///     la clé papier tapée (en mémoire verrouillée, jamais sur disque).
///   • Les gestes sont les commandes idempotentes de la CLI (API § 8.3), lancées par `LanceurCLI`. La signature de la
///     fondation et l'approbation d'un appareil sont celles de P7c/P5 (`EcranAppareils`, `DemandeSignature.juger*`) :
///     réutilisées, pas refaites. Un refus du juge arrête tout AVANT l'invite, rien ne part.
///   • Serveur absent : l'étape attend et le dit (`horsLigne`) ; aucune commande d'hôte n'est lancée, la lecture
///     périodique la reprend seule au retour.
@MainActor
@Observable
public final class AssistantMiseEnService {
    public enum Lecture: Equatable, Sendable {
        /// Pas encore regardé.
        case inconnue
        /// Première lecture en cours : l'écran « Lecture de l'état » (maquette, état Chargement).
        case enCours
        case prete
        /// La première lecture a échoué : le motif, jamais une valeur.
        case echec(String)
    }

    public enum PhaseServeur: Equatable, Sendable {
        case acces, sauvegarde, essai
    }

    public enum Geste: Equatable, Sendable {
        case cleDuMac
        case clePapier
        case plan
        case fondation
        case rechiffrement
        case adoption
        case aBlanc
        case serveur(PhaseServeur)
        case approbation
        case bascule
    }

    /// Le dernier geste refusé (juge de l'app, CLI) : rond alerte sur l'étape et motif dans la fiche. Le motif nomme
    /// un CHAMP, jamais une valeur. Tombe au geste suivant ou quand l'étape est faite.
    public struct Blocage: Equatable, Sendable {
        public let etape: Int
        public let motif: String
    }

    public private(set) var etat: EtatMiseEnService?
    public private(set) var lecture: Lecture = .inconnue
    public private(set) var geste: Geste? { didSet { if geste != oldValue { debutGeste = geste == nil ? nil : Date() } } }
    /// Quand le geste en cours (ou sa phase) a commencé : l'écran montre le temps qui passe, jamais une roue muette.
    public private(set) var debutGeste: Date?
    public var suivi: SuiviRechiffrement { client.suivi }
    public private(set) var blocage: Blocage?
    /// Pourquoi une relecture de rafraîchissement a échoué alors qu'un état est déjà à l'écran (il reste affiché).
    public private(set) var erreurRelecture: String?
    /// Ce que la CLI a rendu pour le plan (entrées à rechiffrer par magasin) ; le PLAN lui-même est celui que l'app a lu
    /// et recalculé (`EcranAppareils.planChoisi`).
    public private(set) var plan: PlanPrepare?
    /// Le diff à blanc du serveur, tel que l'utilisateur le valide.
    public private(set) var aBlanc: ABlanc?
    /// Ce que le dernier essai de la clé papier a relu.
    public private(set) var essai: ResultatClePapier?
    /// Ce que la CLI a prouvé au dernier geste de bascule (ou de retour) : à AFFICHER, jamais à décider avec. Le fait
    /// « le Mac est sur la nouvelle identité » se lit dans `etat` (`identiteDuMac`), pas ici.
    public private(set) var derniereBascule: ResultatBascule?
    /// Les demandes d'inscription que l'utilisateur a refusées : écartées de l'écran, la demande expire seule (15 min).
    public private(set) var ecartees: Set<String> = []
    @ObservationIgnored private var cle: ClePapier?
    @ObservationIgnored private var generation = 0
    /// `admin.json` déjà tenté par la relecture : un échec ne relance pas le geste à chaque relève.
    @ObservationIgnored private var adminTente = false
    /// BANC SEULEMENT : appelé juste après l'effacement du tampon de la clé papier (voir `TamponVerrouille`).
    @ObservationIgnored var observateurClePapier: (@Sendable (UnsafeRawBufferPointer) -> Void)?

    @ObservationIgnored public let client: ClientCoffre
    @ObservationIgnored public let appareils: EcranAppareils

    public init(client: ClientCoffre, appareils: EcranAppareils) {
        self.client = client
        self.appareils = appareils
    }

    // MARK: - Ce que l'écran lit

    /// « Mise en service » dans la barre latérale : tant que l'état dit que ce n'est pas fini.
    public var visible: Bool { etat.map { !$0.terminee } ?? false }

    public var restantes: Int { etat?.restantes ?? 0 }
    public var etapeCourante: Int? { etat?.etapeCourante }

    /// Un coffre sans chaîne mène à l'assistant à l'ouverture.
    public var menerALAssistant: Bool { etat.map { !$0.terminee && $0.sansChaine } ?? false }

    public var horsLigne: Bool {
        guard let e = etat, let n = e.etapeCourante else { return false }
        return e.horsLigne && e.demandeLHote(n)
    }

    public func rond(_ n: Int) -> RondEtape? { etat?.rond(n, bloquee: blocage?.etape) }

    public var clePapierGardee: Bool { cle.map { !$0.estEffacee } ?? false }

    /// Il faut la clé papier maintenant : à l'étape 2 (l'essai avant la fondation), ou à l'étape 4 (le dernier essai sur
    /// la chaîne fondée) quand la preuve n'est pas faite et que l'app ne la tient plus.
    public var besoinClePapier: Bool {
        guard let e = etat, let n = e.etapeCourante, !clePapierGardee else { return false }
        switch n {
        case 2: return true
        case 4: return !e.faitsServeur.essai.chaine
        default: return false
        }
    }

    // MARK: - Lecture

    /// Relit l'état (UN aller-retour ssh) : à l'ouverture, après chaque geste, et toutes les quelques secondes tant que
    /// l'écran est là. Une relecture plus ancienne qui finit après une plus récente est jetée.
    public func relire(synchroniser: Bool = false) async {
        generation += 1
        let g = generation
        if etat == nil { lecture = .enCours }
        let r = await client.etatMiseEnService(synchroniser: synchroniser)
        guard g == generation else { return }
        switch r {
        case .success(let e):
            etat = e
            lecture = .prete
            erreurRelecture = nil
            if let b = blocage, e.etape(b.etape).etat == .faite { blocage = nil }
            // « Gardée jusqu'au dernier essai de l'étape 4, puis effacée » : la preuve sur la chaîne fondée est faite.
            if e.etape(4).etat == .faite || e.terminee { effacerClePapier() }
            if e.terminee { aBlanc = nil; plan = nil }
            // Un Mac neuf n'a pas encore `admin.json` : l'hôte paraît alors « injoignable » alors qu'il n'est que non
            // configuré, et l'assistant affichait « le serveur ne répond pas » dès l'étape 2. On pose le
            // réglage UNE fois (geste idempotent), puis on relit ; un échec reste visible par la relecture suivante.
            if !e.hote.joignable, !e.faitsFondation.admin.pose, !adminTente, geste == nil {
                adminTente = true
                if case .success = await client.miseEnServiceAdmin() { await relire() }
            }
        case .failure(let erreur):
            if etat == nil {
                lecture = .echec(erreur.description)
            } else {
                erreurRelecture = erreur.description
            }
        }
    }

    /// La relève périodique de la vue : l'état (le serveur absent revient seul), et, à l'étape 5, la file des demandes.
    public func releve() async {
        guard geste == nil || geste == .rechiffrement else { return }
        await relire()
        if etat?.etapeCourante == 5, geste == nil { await appareils.rafraichirDemandes() }
    }

    // MARK: - Étape 1 : clé de ce Mac

    /// Crée la clé du Secure Enclave par le code existant (`AutoriteEnclave.creer`, via `EcranAppareils`). Ne demande rien :
    /// la clé ne signera qu'une fois inscrite à la fondation.
    public func creerCleDuMac() async {
        guard geste == nil, etat?.etapeCourante == 1 else { return }
        blocage = nil
        geste = .cleDuMac
        defer { geste = nil }
        appareils.effacerBilan()
        appareils.creerAutorite()
        if let b = appareils.bilan, !b.reussi { bloquer(1, b.message) }
        await relire()
    }

    // MARK: - Étape 2 : clé papier

    /// Garde la clé tapée (mémoire verrouillée) et REMET `saisie` à vide, réussite ou non. Rien n'est lancé ici.
    @discardableResult
    /// La clé papier reprise du coffre lui-même, quand l'utilisateur l'y a rangée (inutile de la recopier). Rien n'est deviné :
    ///   • seules les entrées dont un NOM évoque la clé sont révélées, au plus 12 (chaque révélation va au journal) ;
    ///   • la valeur doit avoir la forme `AGE-SECRET-KEY-1…` ;
    ///   • l'ESSAI de la CLI reste la preuve : une valeur qui n'ouvre pas la sauvegarde est refusée comme une saisie fausse.
    /// Limite connue : comme pour le `SecureField`, la `String` révélée ne peut pas être remise à zéro par Swift ; elle
    /// est vidée et la clé passe aussitôt au tampon verrouillé.
    public func prendreClePapierDuCoffre() async -> Bool {
        let etape = etat?.etapeCourante ?? 2
        guard geste == nil else { return false }
        if !client.session.estOuverte { await client.session.ouvrir() }
        guard client.session.estOuverte else {
            bloquer(etape, "Déverrouille le coffre Privé : c'est là que la clé papier est cherchée.")
            return false
        }
        geste = .clePapier
        guard case .success(let entrees) = await client.inventaire() else {
            geste = nil
            bloquer(etape, "L'inventaire du coffre est illisible : tape la clé depuis le papier.")
            return false
        }
        let indices = ["papier", "secours", "recup", "récup", "recovery", "age-secret", "clé age", "cle age", "coffre"]
        let candidates = entrees.filter { e in
            let t = [e.libelle, e.service, e.champ, e.identifiant, e.hote].joined(separator: " ").lowercased()
            return indices.contains { t.contains($0) }
        }.prefix(12)
        for e in candidates {
            guard case .success(var v) = await client.reveler(e.perimetre == "infra" ? .pro : .perso, id: e.id) else {
                continue
            }
            v = v.trimmingCharacters(in: .whitespacesAndNewlines)
            if v.hasPrefix("AGE-SECRET-KEY-1") {
                geste = nil
                return confierClePapier(&v)
            }
            v = ""
        }
        geste = nil
        bloquer(etape, "Aucune clé papier dans le coffre (entrées nommées « papier », « secours », « coffre »…) : "
                       + "tape-la depuis le papier.")
        return false
    }

    public func confierClePapier(_ saisie: inout String) -> Bool {
        let etape = etat?.etapeCourante ?? 2
        guard geste == nil else { saisie = ""; return false }
        effacerClePapier()
        switch ClePapier.saisir(&saisie, observateurEffacement: observateurClePapier) {
        case .success(let c):
            cle = c
            blocage = nil
            return true
        case .failure(let refus):
            bloquer(etape, refus.description)
            return false
        }
    }

    /// Efface la clé papier de la mémoire (fin de l'étape 4, fermeture, geste du clic droit). Idempotent.
    public func effacerClePapier() {
        cle?.effacer()
        cle = nil
    }

    /// L'étape 2 : dérive la clé publique de secours et restaure EN ESSAI la sauvegarde de la nuit.
    public func essayerClePapier() async {
        guard geste == nil, let e = etat, e.etapeCourante == 2, e.hote.joignable else { return }
        guard let cle = cleVivante() else { return bloquer(2, "Retape la clé papier : l'app ne la tient plus.") }
        blocage = nil
        geste = .clePapier
        defer { geste = nil }
        guard await assurerAdmin(etape: 2) else { return await relire() }
        await lancerEssai(cle, etape: 2)
        await relire()
    }

    /// Un essai de la clé papier ; les refus qui ne disent rien de la clé (hôte absent, délai) la gardent, les autres
    /// l'effacent : une clé mal tapée ne reste pas en mémoire.
    private func lancerEssai(_ cle: ClePapier, etape: Int) async {
        switch await client.miseEnServiceClePapier(cle) {
        case .success(let r):
            essai = r
        case .failure(let erreur):
            bloquer(etape, erreur.description)
            switch erreur {
            case .cli(.connexion, _), .delai: break
            default: effacerClePapier()
            }
        }
    }

    private func cleVivante() -> ClePapier? {
        guard let c = cle, !c.estEffacee else { return nil }
        return c
    }

    // MARK: - Étape 3 : fondation

    /// Prépare le plan : réglages d'administration (idempotent), puis le plan de la CLI, lu et RECALCULÉ par l'app
    /// (ancre, autorités, appareils, capacités) : c'est CE plan que l'utilisateur voit et que le juge compare ensuite à la demande
    /// de signature.
    public func preparerPlan() async {
        guard geste == nil, let e = etat, e.etapeCourante == 3, e.hote.joignable else { return }
        let f = e.faitsFondation
        guard !f.chaine.adoptee, !f.chaine.depotFonde else { return }
        blocage = nil
        geste = .plan
        defer { geste = nil }
        guard await assurerAdmin(etape: 3) else { return }
        switch await client.miseEnServicePlan() {
        case .failure(let erreur):
            bloquer(3, erreur.description)
        case .success(let p):
            let url = URL(fileURLWithPath: p.chemin)
            // Le registre d'abord : la fondation n'est « possible » que sur un registre lu sans chaîne adoptée.
            await appareils.rafraichir()
            appareils.effacerBilan()
            appareils.choisirPlan(url)
            guard let choisi = appareils.planChoisi, choisi.chemin == url else {
                bloquer(3, appareils.bilan?.message ?? "Plan de fondation illisible.")
                plan = nil
                return
            }
            guard PlanPrepare.normaliser(p.ancre) == choisi.plan.ancre else {
                appareils.retirerPlan()
                plan = nil
                bloquer(3, "L'ancre que l'app calcule et celle de la CLI diffèrent : rien n'est montré à signer.")
                return
            }
            plan = p
        }
        await relire()
    }

    /// Fonde la chaîne : le geste P7c (`EcranAppareils.fonder`), avec ses gardes (3 s au premier plan, autorité rangée et
    /// inscrite au plan, juge de la demande de signature). Un refus s'affiche sur l'étape et rien n'est envoyé.
    public func fonder(rechiffrer: Bool = true) async {
        guard geste == nil, let e = etat, e.etapeCourante == 3, e.hote.joignable else { return }
        guard appareils.planChoisi != nil else { return bloquer(3, "Aucun plan à signer : prépare-le d'abord.") }
        blocage = nil
        geste = .fondation
        defer { geste = nil }
        appareils.effacerBilan()
        await appareils.fonder(rechiffrer: rechiffrer)
        if let b = appareils.bilan, !b.reussi {
            bloquer(3, b.message)
        } else {
            plan = nil
        }
        await relire()
    }

    /// Reprend le temps R où il en est : un `rechiffrer` par magasin non fini. Lit le perso : coffre déverrouillé.
    public func reprendreRechiffrement() async {
        guard geste == nil, let e = etat, e.etapeCourante == 3, e.faitsFondation.chaine.adoptee, e.hote.joignable else { return }
        let magasins = e.faitsFondation.magasinsIncomplets
        guard !magasins.isEmpty else { return }
        blocage = nil
        geste = .rechiffrement
        defer { geste = nil }
        for m in magasins {
            switch await client.rechiffrer(m) {
            case .success: break
            case .failure(.verrouillee):
                bloquer(3, "Déverrouille le coffre perso d'abord : le rechiffrement le lit.")
                return await relire()
            case .failure(let erreur):
                bloquer(3, erreur.description)
                return await relire()
            }
            await relire()
        }
    }

    /// La fondation a publié et le processus est mort avant l'adoption (`ancre_a_adopter`) : adopte la chaîne par l'ancre
    /// que l'app recalcule depuis le plan, jamais par celle que l'hôte annonce.
    public func adopterLaChaine() async {
        guard geste == nil, let e = etat, e.etapeCourante == 3 else { return }
        let f = e.faitsFondation
        guard let annoncee = f.chaine.ancreAAdopter else { return }
        blocage = nil
        geste = .adoption
        defer { geste = nil }
        guard let chemin = f.plan.chemin, let octets = FileManager.default.contents(atPath: chemin),
              case .success(let planLu) = PlanFondation.lire(octets) else {
            return bloquer(3, "Plan de fondation illisible : l'ancre à adopter ne peut pas être recalculée.")
        }
        guard PlanPrepare.normaliser(annoncee) == planLu.ancre else {
            return bloquer(3, "L'ancre à adopter ne correspond pas au plan lu par l'app : rien n'est adopté.")
        }
        switch await client.adopterChaine(ancre: planLu.ancre) {
        case .success: break
        case .failure(let erreur): bloquer(3, erreur.description)
        }
        await relire()
    }

    // MARK: - Étape 4 : serveur

    /// Lit ce que le synchroniseur de l'hôte écrirait, sans rien écrire.
    public func lireABlanc() async {
        guard geste == nil, let e = etat, e.etapeCourante == 4, e.hote.joignable else { return }
        blocage = nil
        geste = .aBlanc
        defer { geste = nil }
        guard await assurerAdmin(etape: 4) else { return }
        switch await client.miseEnServiceABlanc() {
        case .success(let a): aBlanc = a
        case .failure(let erreur): bloquer(4, erreur.description)
        }
    }

    /// « Appliquer » : L'utilisateur a lu le diff à blanc. Accès (migration du synchroniseur, ligne d'enrôlement), sauvegarde
    /// fraîche, puis le dernier essai de la clé papier sur la chaîne fondée. Chaque geste est idempotent et ne part que
    /// si les FAITS disent qu'il reste à faire ; l'état est relu entre chaque.
    public func appliquerServeur() async {
        guard geste == nil, let e = etat, e.etapeCourante == 4, e.hote.joignable else { return }
        guard aBlanc != nil else { return bloquer(4, "Lis d'abord ce qui sera écrit sur le serveur (passage à blanc).") }
        let besoinEssai = !e.faitsServeur.essai.chaine
        if besoinEssai, cleVivante() == nil { return bloquer(4, "Retape la clé papier : le dernier essai en a besoin.") }
        blocage = nil
        defer { geste = nil }

        geste = .serveur(.acces)
        if let f = etat?.faitsServeur, !f.accesAJour {
            if f.synchroniseur?.etat != "a-jour" {
                if case .failure(let erreur) = await client.miseEnServiceMigrer() { return await echouer(4, erreur) }
            }
            if f.enrolement?.posee != true {
                if case .failure(let erreur) = await client.miseEnServiceEnrolement() { return await echouer(4, erreur) }
            }
        }
        await relire()

        geste = .serveur(.sauvegarde)
        if let f = etat?.faitsServeur, !(f.sauvegardePorteLaChaine && f.bundle?.frais == true) {
            if case .failure(let erreur) = await client.miseEnServiceBundle() { return await echouer(4, erreur) }
        }
        await relire()

        geste = .serveur(.essai)
        if let f = etat?.faitsServeur, !f.essai.chaine, let c = cleVivante() {
            await lancerEssai(c, etape: 4)
        }
        await relire()
        if etat?.etape(4).etat == .faite { aBlanc = nil }
    }

    // MARK: - Étape 5 : inscription

    /// Approuve une demande par le geste existant (`EcranAppareils.approuver` : 3 s au premier plan, juge, signature).
    public func approuver(_ id: String) async {
        guard geste == nil, let e = etat, e.etapeCourante == 5, e.hote.joignable else { return }
        blocage = nil
        geste = .approbation
        defer { geste = nil }
        appareils.effacerBilan()
        await appareils.approuver(id)
        if let b = appareils.bilan, !b.reussi { bloquer(5, b.message) }
        await relire()
    }

    /// L'identité age de ce Mac d'après `etat` (étape 5) : `nil` tant que la chaîne n'est pas adoptée.
    public var identiteDuMac: FaitsInscription.IdentiteDuMac? { etat?.faitsInscription.identiteDuMac }

    /// Le Mac passe sur sa nouvelle identité age : une fois l'étape 4 faite (l'étape en cours est la 5), quand la CLI dit
    /// `possible` (identité neuve = celle du registre, temps R d'infra et de serveur fini). La CLI fait la PREUVE AVANT ;
    /// l'app n'ajoute aucune invite, et affiche ce qu'elle a prouvé.
    public func basculer() async {
        guard geste == nil, let e = etat, e.etapeCourante == 5, identiteDuMac?.possible == true else { return }
        await lancerBascule(etape: 5, retour: false)
    }

    /// Le retour arrière (clic droit), tant que l'ancienne identité existe ET est encore destinataire d'infra.
    public func retourDeBascule() async {
        guard geste == nil, let e = etat, e.etapeCourante == 5, identiteDuMac?.retourPossible == true else { return }
        await lancerBascule(etape: 5, retour: true)
    }

    private func lancerBascule(etape: Int, retour: Bool) async {
        blocage = nil
        derniereBascule = nil
        geste = .bascule
        defer { geste = nil }
        switch await client.miseEnServiceBascule(retour: retour) {
        case .success(let r): derniereBascule = r
        case .failure(let erreur): bloquer(etape, erreur.description)
        }
        await relire()
    }

    /// « Refuser » : la demande quitte l'écran. Aucune commande ne la retire du serveur (elle expire seule, 15 min) :
    /// c'est dit à l'utilisateur, pas caché.
    public func ecarter(_ id: String) { ecartees.insert(id) }

    // MARK: - Outils

    /// Le réglage d'administration (`admin.json`) que l'essai, le plan et les gestes d'hôte exigent. Idempotent : posé
    /// d'après les FAITS (étape 3), jamais redemandé quand il y est.
    private func assurerAdmin(etape: Int) async -> Bool {
        guard let e = etat else { return false }
        if e.faitsFondation.admin.pose { return true }
        switch await client.miseEnServiceAdmin() {
        case .success:
            await relire()
            return true
        case .failure(let erreur):
            bloquer(etape, erreur.description)
            return false
        }
    }

    private func echouer(_ etape: Int, _ erreur: ErreurCommande) async {
        bloquer(etape, erreur.description)
        await relire()
    }

    private func bloquer(_ etape: Int, _ motif: String) {
        blocage = Blocage(etape: etape, motif: motif)
    }
}
