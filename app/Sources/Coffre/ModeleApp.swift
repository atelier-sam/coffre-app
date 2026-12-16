import AppKit
import CoffreNoyau
import CoffreRelais
#if DEBUG
import CryptoKit
#endif
import Foundation
import Observation
import SwiftUI

/// L'objet unique de l'application : UNE session, observée par la fenêtre ET par la barre des menus
/// (décision : la source de l'état de session est cet objet, créé une fois, passé aux trois scènes par
/// l'environnement ; aucune scène n'en crée une seconde).
@MainActor
@Observable
final class ModeleApp {
    static let partage = ModeleApp()

    let session: SessionCoffre
    let client: ClientCoffre
    let pressePapiers: PressePapiersCoffre
    /// Le journal du coffre, partagé par l'Accueil, la barre latérale et la page Journal.
    let journal: JournalEnDirect
    let codes: CodesVivants
    let chrome = EtatChrome()
    /// Les contrôles et leur dernier résultat, lus par la page Vérifications et par l'Accueil.
    let verifications: Verifications
    /// Le relais Chrome côté app (docs/SESSION.md § 4) : ce que les requêtes de l'hôte deviennent.
    let relais: ServiceRelais
    /// L'écran Appareils (PLAN P5) : UN seul, lu par sa fenêtre ET par le badge de la barre des menus.
    let appareils: EcranAppareils
    /// L'assistant « Mise en service » (PLAN § 9.12) : UN seul, lu par la barre latérale ET par sa vue. Il tient la clé
    /// papier en mémoire verrouillée jusqu'au dernier essai de l'étape 4 ; `arreterRelais` (fin de l'app) l'efface.
    let miseEnService: AssistantMiseEnService
    @ObservationIgnored private var releveDemandes: Task<Void, Never>?
    /// Le relais ne démarre qu'en production (paquet signé) : une construction de banc n'a pas d'hôte signé.
    private let relaisActif: Bool
    /// Pourquoi le relais n'écoute pas (dit dans les Réglages) ; nil s'il écoute ou s'il est inactif.
    private(set) var refusRelais: String?
    @ObservationIgnored private var serveurRelais: ServeurRelais?
    let titre: String
    /// Révision du dépôt dont l'app est construite (Info.plist, posé par construire.sh).
    let revision: String?
    /// BANC SEULEMENT (débogage) : « ouvert » ouvre la session au lancement et choisit la première
    /// entrée ; « reverrouille » l'ouvre puis la referme comme une mise en veille. Pour les captures de
    /// contrôle. Toujours nil en production.
    let sceneBanc: String?

    private init() {
        let horloge = HorlogeSysteme()
        revision = Bundle.main.object(forInfoDictionaryKey: "CoffreRevision") as? String
        #if DEBUG
        // BANC SEULEMENT (construction de débogage) : une doublure de la CLI et un état temporaire,
        // pour les captures de contrôle. Ce code n'existe pas dans la construction de production
        // (construire.sh vérifie que le nom de la variable est absent du binaire).
        if let dossier = ProcessInfo.processInfo.environment["COFFRE_APP_DOUBLURE"], !dossier.isEmpty {
            var env = ConfigurationCLI.environnementMinimal()
            env["COFFRE_ETAT"] = (dossier as NSString).appendingPathComponent("etat")
            let lanceur = LanceurCLI(configuration: ConfigurationCLI(
                script: (dossier as NSString).appendingPathComponent("coffre"), environnement: env))
            let reglages = ReglagesVerrouillage(defaults: UserDefaults(suiteName: "com.atelier-sam.coffre.banc-reglages") ?? .standard)
            session = SessionCoffre(lanceur: lanceur, verificateur: VerificateurBanc(), horloge: horloge,
                                    evenements: SourceEvenementsMac(), reglages: reglages)
            client = ClientCoffre(session: session, lanceur: lanceur)
            pressePapiers = PressePapiersCoffre(horloge: horloge)
            relais = ServiceRelais(client: client, journal: JournalSysteme(categorie: "relais-app"),
                                   montrer: { ModeleApp.partage.montrerPourDeverrouiller() })
            appareils = EcranAppareils(client: client, rangement: RangementBancApp.partage, horloge: horloge)
            miseEnService = AssistantMiseEnService(client: client, appareils: appareils)
            relaisActif = false
            journal = JournalEnDirect(client: client)
            codes = CodesVivants(client: client)
            verifications = Verifications(client: client, reglages: UserDefaults(suiteName: "com.atelier-sam.coffre.banc-reglages") ?? .standard, auBanc: true)
            titre = "Coffre — banc (doublure)"
            sceneBanc = ProcessInfo.processInfo.environment["COFFRE_APP_BANC_SCENE"]
            return
        }
        #endif
        let lanceur = LanceurCLI(configuration: .paquet())
        session = SessionCoffre(lanceur: lanceur, verificateur: VerificateurSignatureSec(), horloge: horloge,
                                evenements: SourceEvenementsMac(), reglages: ReglagesVerrouillage())
        client = ClientCoffre(session: session, lanceur: lanceur)
        pressePapiers = PressePapiersCoffre(horloge: horloge)
        // `partage` n'est lu qu'à l'appel (une requête de Chrome), jamais pendant cette construction.
        relais = ServiceRelais(client: client, journal: JournalSysteme(categorie: "relais-app"),
                               montrer: { ModeleApp.partage.montrerPourDeverrouiller() })
        appareils = EcranAppareils(client: client, rangement: RangementEnclave(), horloge: horloge)
        miseEnService = AssistantMiseEnService(client: client, appareils: appareils)
        relaisActif = true
        journal = JournalEnDirect(client: client)
        codes = CodesVivants(client: client)
        verifications = Verifications(client: client)
        titre = "Coffre"
        sceneBanc = nil
    }

    /// La date du relevé des lectures ; nil tant que personne n'a rien lu.
    func dateDesLectures() -> Date? {
        var etat = CheminsRelais.etatParDefaut()
        #if DEBUG
        if let d = ProcessInfo.processInfo.environment["COFFRE_APP_DOUBLURE"], !d.isEmpty { etat = URL(fileURLWithPath: d).appendingPathComponent("etat") }
        #endif
        return (try? FileManager.default.attributesOfItem(atPath: etat.appendingPathComponent("lectures.jsonl").path))?[.modificationDate] as? Date
    }

    var reglages: ReglagesVerrouillage { session.reglages }

    /// L'ouverture de fenêtre de SwiftUI, prise à une vue qui existe toujours (l'icône de la barre des
    /// menus) : le raccourci global et le menu passent par elle, que la fenêtre soit ouverte ou fermée.
    @ObservationIgnored var ouvrirFenetre: OpenWindowAction?
    @ObservationIgnored private(set) var raccourci: RaccourciGlobal?

    func montrerFenetre() {
        ouvrirFenetre?(id: FenetreCoffre.identifiant)
        NSApp.activate(ignoringOtherApps: true)
    }

    /// La fenêtre devant, sur la page Journal (menu de la barre des menus, ⇧⌘J). La notification part au
    /// tour suivant : une fenêtre qui vient d'être rouverte doit d'abord exister pour la recevoir.
    func montrerJournal() {
        montrerFenetre()
        DispatchQueue.main.async { NotificationCenter.default.post(name: .coffreAllerAuJournal, object: nil) }
    }

    /// La fenêtre devant, sur le coffre PRIVÉ (où est « Déverrouiller ») : une requête de Chrome attend.
    func montrerPourDeverrouiller() {
        montrerFenetre()
        NotificationCenter.default.post(name: .coffreDemandeDeverrouillage, object: nil)
    }

    /// Écoute `<état>/app.sock`. N'accepte que l'hôte de CE paquet (Contents/Helpers/coffre-hote-natif),
    /// signé par le titulaire du certificat de l'app : exigence de SESSION.md § 4 et chemin épinglé.
    func demarrerRelais() {
        guard relaisActif, serveurRelais == nil else { return }
        let hote = Bundle.main.bundleURL.appendingPathComponent("Contents/Helpers/coffre-hote-natif")
        let relais = self.relais
        let serveur = ServeurRelais(
            etat: CheminsRelais.etatParDefaut(),
            verificateur: VerificateurPairSec(exigence: IdentitesRelais.exigenceHote, chemin: hote),
            journal: JournalSysteme(categorie: "relais-app"),
            traitement: { q in await relais.traiter(q) })
        do {
            try serveur.demarrer()
            serveurRelais = serveur
            refusRelais = nil
        } catch {
            refusRelais = "\(error)"
            NSLog("Coffre : relais Chrome non démarré — %@", "\(error)")
        }
    }

    /// Fin de l'app : la clé papier tapée ne survit pas (elle est redemandée à la prochaine ouverture).
    func effacerSecretsDeLAssistant() {
        miseEnService.effacerClePapier()
    }

    func arreterRelais() {
        serveurRelais?.arreter()
        serveurRelais = nil
    }

    /// Le badge de la barre des menus : la file relue toutes les 2 min, fenêtre Appareils fermée ou non.
    /// L'utilisateur est aussi prévenu sur Telegram par le guichet de l'hôte ; ce badge sert le Mac déjà allumé.
    /// Une relève qui échoue (Mac hors du réseau) garde la dernière file connue, sans bruit.
    func demarrerReleveDemandes() {
        guard releveDemandes == nil else { return }
        let ecran = appareils
        releveDemandes = Task { @MainActor in
            while !Task.isCancelled {
                await ecran.rafraichirDemandes()
                try? await Task.sleep(for: .seconds(120))
            }
        }
    }

    /// La fenêtre du coffre devant, sur l'assistant « Mise en service » (bouton de l'écran Appareils sans chaîne). La
    /// notification part au tour suivant : une fenêtre qui vient d'être rouverte doit d'abord exister pour la recevoir.
    func montrerMiseEnService() {
        montrerFenetre()
        DispatchQueue.main.async { NotificationCenter.default.post(name: .coffreAllerALaMiseEnService, object: nil) }
    }

    func montrerAppareils() {
        montrerFenetre()
        DispatchQueue.main.async { NotificationCenter.default.post(name: .coffreAllerAuxAppareils, object: nil) }
    }

    /// La dernière copie, pour la capsule « Copié » de la fenêtre ; nil quand elle a été assez vue.
    private(set) var signalCopie: SignalCopie?

    /// LA copie de l'app : le presse-papiers du coffre (un secret s'y efface seul), et la capsule qui le dit.
    func copier(_ valeur: String, secret: Bool) {
        pressePapiers.copier(valeur, secret: secret)
        let s = SignalCopie(secret: secret)
        signalCopie = s
        Task { @MainActor in
            try? await Task.sleep(for: .seconds(secret ? PressePapiersCoffre.delaiEffacement : 2.4))
            if signalCopie == s { signalCopie = nil }
        }
    }

    #if DEBUG
    func montrerCopieAuBanc() { signalCopie = SignalCopie(secret: true) }
    #endif

    /// ⌃⌥⌘C, partout (RegisterEventHotKey : aucune autorisation d'accessibilité).
    func enregistrerRaccourci() {
        let r = RaccourciGlobal(touche: RaccourciGlobal.toucheOuvrirCoffre,
                                modificateurs: RaccourciGlobal.modificateursOuvrirCoffre) { [weak self] in
            self?.montrerFenetre()
        }
        let statut = r.enregistrer()
        if statut == noErr { raccourci = r } else {
            NSLog("Coffre : raccourci ⌃⌥⌘C non enregistré (statut %d) — déjà pris par une autre app ?", statut)
        }
    }
}

#if DEBUG
private struct VerificateurBanc: VerificateurSignature {
    func verifier() async -> VerdictSignature { .valide }
}

/// BANC SEULEMENT : une autorité « mac-se » LOGICIELLE (la doublure l'inscrit parmi les autorités), pour les
/// captures de l'écran Appareils sans Secure Enclave ni mot de passe. Absente de la construction de production
/// (construire.sh vérifie que son nom n'est pas dans le binaire).
final class RangementBancApp: RangementAutorite {
    /// UNE seule autorité par processus de banc : les captures écrivent sa clé publique là où la doublure la lit
    /// (`autorite/mac-se.pub`), pour que le plan de fondation montré soit signable par elle.
    static let partage = RangementBancApp()

    var clePublique: String { cle.clePublique }

    private struct Logicielle: SignataireAutorite {
        let nom = "mac-se"
        let cle = P256.Signing.PrivateKey()
        var clePublique: String { CleSSH.ecdsaP256(x963: cle.publicKey.x963Representation) }

        func signer(_ lot: [Data], raison: String) async throws(RefusAutorite) -> [Data] {
            var s: [Data] = []
            for d in lot {
                guard let sig = try? cle.signature(for: d) else { throw .enclave("signature logicielle") }
                s.append(sig.rawRepresentation)
            }
            return s
        }
    }

    private let cle = Logicielle()
    func charger() throws(RefusAutorite) -> (any SignataireAutorite)? { cle }
    func creer() throws(RefusAutorite) -> any SignataireAutorite { throw .rangement("banc : autorité déjà rangée") }
}
#endif

/// Heures et durées affichées (« 23:40 »).
enum Heure {
    private static let format: DateFormatter = {
        let f = DateFormatter()
        f.locale = Locale(identifier: "fr_FR")
        f.dateFormat = "HH:mm"
        return f
    }()

    static func texte(_ d: Date) -> String { format.string(from: d) }

    /// « 23:40 », ou « demain 07:10 » quand l'échéance tombe un autre jour.
    static func echeance(_ d: Date, depuis maintenant: Date = Date()) -> String {
        let cal = Calendar.current
        if cal.isDate(d, inSameDayAs: maintenant) { return texte(d) }
        if let demain = cal.date(byAdding: .day, value: 1, to: maintenant), cal.isDate(d, inSameDayAs: demain) {
            return "demain \(texte(d))"
        }
        let f = DateFormatter()
        f.locale = Locale(identifier: "fr_FR")
        f.dateFormat = "EEEE HH:mm"
        return f.string(from: d)
    }
}
