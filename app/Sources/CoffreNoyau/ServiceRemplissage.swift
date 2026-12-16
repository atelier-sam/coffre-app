import CoffreRelais
import Foundation
import LocalAuthentication

/// Une preuve que l'utilisateur est là : Touch ID, ou le mot de passe du Mac. Remplacée par une doublure dans les essais.
public typealias Presence = @Sendable (_ raison: String) async -> Bool

public enum PresenceDuMac {
    public static let demander: Presence = { raison in
        let contexte = LAContext()
        contexte.localizedCancelTitle = "Annuler"
        return (try? await contexte.evaluatePolicy(.deviceOwnerAuthentication, localizedReason: raison)) ?? false
    }
}

/// REMPLIR DANS CHROME, côté app : la mémoire des sites approuvés et des comptes déjà trouvés. Tout y est lié à UNE ouverture du
/// coffre (`depuis`) : verrouiller l'oublie, sans avoir à y penser. Un coffre gardé ouvert pendant que l'écran se verrouille oublie
/// ses approbations : la personne a quitté le Mac. Les conditions sont dans docs/securite/remplissage-chrome.md.
@MainActor
final class ServiceRemplissage {
    /// Le temps de choisir dans la liste : la CLI met une demi-seconde à répondre, et l'extension redemande à chaque champ.
    static let fraicheur: TimeInterval = 120

    private let client: ClientCoffre
    private let journal: JournalRelais
    private let presence: Presence
    private var depuis: Date?
    private var absences = 0
    private var approuves: Set<String> = []
    private var connus: [PageQuiDemande: (comptes: ComptesDuSite, lu: ContinuousClock.Instant)] = [:]

    init(client: ClientCoffre, journal: JournalRelais, presence: @escaping Presence) {
        self.client = client
        self.journal = journal
        self.presence = presence
    }

    /// Un compte vient d'être rangé ou changé : la prochaine liste se relit.
    func oublierLesComptes() { connus = [:] }

    /// L'ouverture en cours, nil si le coffre est verrouillé. Une ouverture neuve repart de zéro.
    private func ouverture() -> Date? {
        let s = client.session.ouverture
        if s?.depuis != depuis {
            depuis = s?.depuis
            approuves = []
            connus = [:]
        }
        if let s, s.absences != absences {
            absences = s.absences
            approuves = []
        }
        return s?.depuis
    }

    /// Verrouillé : on le dit, sans attendre ni faire venir la fenêtre. L'utilisateur a cliqué dans un champ, pas sur le coffre.
    func comptes(_ page: PageQuiDemande) async -> ReponseRelais {
        guard ouverture() != nil else { return .etat(.verrouille) }
        switch await lire(page) {
        case .success(let c): return .comptes(c, approuve: approuves.contains(c.site))
        case .failure(let e): return refus(e, .comptesDuSite)
        }
    }

    func remplir(_ page: PageQuiDemande, id: String) async -> ReponseRelais {
        guard let o = ouverture() else { return .etat(.verrouille) }
        let site: String
        switch await lire(page) {
        case .success(let c):
            guard c.comptes.contains(where: { $0.id == id }) else {
                journal.noter(LigneJournal("remplissage refusé", action: .remplir, motif: "compte d'un autre site"))
                return .erreur(MessagesRelais.compteDUnAutreSite)
            }
            site = c.site
        case .failure(let e): return refus(e, .remplir)
        }
        if !approuves.contains(site) {
            guard await presence("remplir ton compte \(site) dans Chrome") else {
                journal.noter(LigneJournal("remplissage refusé", action: .remplir, motif: "présence non prouvée"))
                return .erreur(MessagesRelais.remplissageRefuse)
            }
            // Verrouillé pendant la question, peut-être rouvert : l'accord ne vaut plus.
            guard ouverture() == o else { return .etat(.verrouille) }
            approuves.insert(site)
        }
        switch await client.remplir(page, id: id) {
        case .success(let c):
            guard ouverture() == o else { return .etat(.verrouille) }
            journal.noter(LigneJournal("remplissage servi", action: .remplir))
            return .couple(c)
        case .failure(let e): return refus(e, .remplir)
        }
    }

    private func lire(_ page: PageQuiDemande) async -> Result<ComptesDuSite, ErreurCommande> {
        if let c = connus[page], c.lu.duration(to: .now) < .seconds(Self.fraicheur) { return .success(c.comptes) }
        let o = depuis
        let r = await client.comptesDuSite(page)
        if case .success(let c) = r, ouverture() == o { connus[page] = (c, .now) }
        return r
    }

    private func refus(_ e: ErreurCommande, _ action: ActionRelais) -> ReponseRelais {
        if case .verrouillee = e { return .etat(.verrouille) }
        guard case .cli(let c, _) = e, c.brut <= 2 else {
            journal.noter(LigneJournal("commande en échec", action: action))
            return .erreur(e.description)
        }
        // 1 : le compte n'est pas (ou plus) celui de ce site ; 2 : la page elle-même est refusée.
        let motif = c.brut == 1 ? MessagesRelais.compteDUnAutreSite : MessagesRelais.pageRefusee
        journal.noter(LigneJournal("page refusée", action: action, nombres: ["code": Int(c.brut)]))
        return .erreur(motif)
    }
}
