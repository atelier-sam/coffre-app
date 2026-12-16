import Foundation
import Observation

/// Pourquoi la session a été verrouillée (dit à l'écran : « Verrouillé à 14:02 : mise en veille du Mac »).
/// Au premier lancement, rien n'a été verrouillé : il n'y a pas de raison, donc pas de pastille.
public enum RaisonVerrouillage: Equatable, Sendable {
    case bouton
    case dureeMaximale
    case miseEnVeille
    case ecranVerrouille
    case sessionMacOS
    case finApplication
    /// La CLI a rendu 9 : la clé perso a changé depuis l'ouverture.
    case sessionPerimee

    /// Les mots de la maquette « Coffre, un seul mot de passe ».
    public var texte: String {
        switch self {
        case .bouton: "verrouillé à la main"
        case .dureeMaximale: "durée écoulée"
        case .miseEnVeille: "mise en veille du Mac"
        case .ecranVerrouille: "écran verrouillé"
        case .sessionMacOS: "session macOS fermée"
        case .finApplication: "fermeture de Coffre"
        case .sessionPerimee: "clé du coffre changée"
        }
    }
}

public struct Verrouillage: Equatable, Sendable {
    public let raison: RaisonVerrouillage
    public let date: Date
}

public struct SessionOuverte: Equatable, Sendable {
    public let depuis: Date
    public let echeance: Date
    /// Les 12 premiers hex de l'épingle de `cles/perso.age`, tels que la CLI les a rendus.
    public let epingle: String
    /// Le Mac s'est mis en veille ou a verrouillé son écran SANS refermer le coffre (réglage) : combien de fois depuis l'ouverture.
    /// Ce qui demandait une présence (un site approuvé dans Chrome) la redemande.
    public var absences = 0

    /// Aucune durée : ouverte jusqu'à un verrouillage demandé ou la fermeture de l'app.
    public var sansEcheance: Bool { echeance == .distantFuture }
}

public enum EtatSession: Equatable, Sendable {
    case verrouillee
    /// `session ouvrir` tourne : l'invite du Mac attend peut-être l'utilisateur.
    case ouverture
    case ouverte(SessionOuverte)
}

/// Une commande perso refusée AVANT tout lancement.
public enum RefusSession: Error, Equatable, Sendable {
    /// Aucune session ouverte : rien n'est lancé (sinon la CLI demanderait le mot de passe du Mac).
    case verrouillee
    /// Le tube vers la CLI n'a pas pu être préparé (errno) : rien n'est lancé.
    case tube(Int32)
}

/// LA session : l'unique source de vérité, observée à la fois par la fenêtre et par la barre des
/// menus (un seul objet, créé par l'application et passé aux deux scènes).
///
/// Elle seule détient le matériau de session, dans un `TamponVerrouille`. Elle ne le donne à
/// personne : pour une commande perso, elle l'écrit dans un tube anonyme dont l'enfant reçoit le bout
/// lecture en 3 — l'ouvrir, l'écrire, fermer l'écriture, lancer, dans cet ordre, sans `await` entre
/// la vérification « ouverte » et l'écriture.
@MainActor
@Observable
public final class SessionCoffre {
    public private(set) var etat: EtatSession = .verrouillee
    /// Le dernier verrouillage RÉEL ; nil tant que rien n'a été ouvert puis refermé.
    public private(set) var dernierVerrouillage: Verrouillage?
    /// Pourquoi la dernière ouverture a échoué (signature, invite annulée, code de la CLI…).
    public private(set) var dernierRefus: String?
    public let reglages: ReglagesVerrouillage

    @ObservationIgnored private var tampon: TamponVerrouille?
    @ObservationIgnored private var rendezVous: ActionProgrammee?
    /// Incrémenté à chaque verrouillage : une ouverture en vol qui revient après un verrouillage
    /// (écran verrouillé PENDANT l'invite) jette ce qu'elle a reçu.
    @ObservationIgnored private var generation = 0
    @ObservationIgnored private let lanceur: LanceurCLI
    @ObservationIgnored private let verificateur: VerificateurSignature
    @ObservationIgnored private let horloge: Horloge
    @ObservationIgnored private let evenements: SourceEvenementsSysteme
    @ObservationIgnored private let fabriqueTampon: () throws(ErreurTampon) -> TamponVerrouille

    public convenience init(lanceur: LanceurCLI, verificateur: VerificateurSignature, horloge: Horloge,
                            evenements: SourceEvenementsSysteme, reglages: ReglagesVerrouillage) {
        self.init(lanceur: lanceur, verificateur: verificateur, horloge: horloge, evenements: evenements,
                  reglages: reglages, fabriqueTampon: { () throws(ErreurTampon) in try TamponVerrouille() })
    }

    /// `fabriqueTampon` : injectable pour qu'un banc observe l'effacement (et éprouve un refus de mlock).
    init(lanceur: LanceurCLI, verificateur: VerificateurSignature, horloge: Horloge,
         evenements: SourceEvenementsSysteme, reglages: ReglagesVerrouillage,
         fabriqueTampon: @escaping () throws(ErreurTampon) -> TamponVerrouille) {
        self.lanceur = lanceur
        self.verificateur = verificateur
        self.horloge = horloge
        self.evenements = evenements
        self.reglages = reglages
        self.fabriqueTampon = fabriqueTampon
        evenements.demarrer { [weak self] e in self?.recevoir(e) }
        reglages.surChangementDuree = { [weak self] in self?.dureeModifiee() }
    }

    public var estOuverte: Bool {
        if case .ouverte = etat { return true }
        return false
    }

    public var ouverture: SessionOuverte? {
        if case .ouverte(let o) = etat { return o }
        return nil
    }

    // MARK: - Ouvrir

    /// Vérifie la signature du paquet, puis lance `coffre session ouvrir --vers-fd 3` et lit le
    /// matériau dans un tampon verrouillé. Un seul mot de passe : celui que l'invite du Mac demande.
    public func ouvrir() async {
        guard case .verrouillee = etat else { return }
        let gen = generation
        dernierRefus = nil
        etat = .ouverture

        let verdict = await verificateur.verifier()
        guard gen == generation, case .ouverture = etat else { return }
        if case .refusee(let motif) = verdict {
            refuser("Ouverture refusée : \(motif).")
            return
        }

        let t: TamponVerrouille
        do {
            t = try fabriqueTampon()
        } catch {
            refuser("Ouverture refusée : mémoire verrouillée indisponible (\(error)) — la clé n'irait pas dans une page qui peut partir sur le disque.")
            return
        }
        let tube: (lecture: DescripteurPossede, ecriture: DescripteurPossede)
        do {
            tube = try Descripteurs.tube()
        } catch {
            t.effacer()
            refuser("Ouverture refusée : tube indisponible (\(error)).")
            return
        }

        let r = await lanceur.executer(["session", "ouvrir", "--vers-fd", "3"],
                                       fd3: .materiauDeLEnfant(versEnfant: tube.ecriture, retour: tube.lecture, tampon: t),
                                       borne: BornesCLI.ouverture)
        guard gen == generation, case .ouverture = etat else {
            // Verrouillé pendant l'invite : ce qui est arrivé est jeté.
            t.effacer()
            return
        }
        guard r.code == .succes, case .recu(let n) = r.materiau, n > 0, t.longueur == n,
              let epingle = Self.epingle(r.sortie) else {
            t.effacer()
            refuser(Self.motifEchecOuverture(r))
            return
        }
        let maintenant = horloge.maintenant()
        tampon = t
        etat = .ouverte(SessionOuverte(depuis: maintenant, echeance: reglages.duree.echeance(depuis: maintenant),
                                       epingle: epingle))
        programmerEcheance()
    }

    /// `{"ouverte":true,"epingle":"<12 hex>"}` — ce que la CLI AFFIRME ; la forme du matériau, elle,
    /// n'est vérifiée que par la CLI (une seule règle, jamais une jumelle en Swift).
    static func epingle(_ sortie: Data) -> String? {
        guard let o = try? JSONSerialization.jsonObject(with: sortie) as? [String: Any],
              o["ouverte"] as? Bool == true, let e = o["epingle"] as? String, !e.isEmpty else { return nil }
        return e
    }

    static func motifEchecOuverture(_ r: ResultatCLI) -> String {
        let detail = r.messageErreur.isEmpty ? "" : " — \(r.messageErreur)"
        switch (r.issue, r.materiau) {
        case (_, .depassement):
            return "Ouverture refusée : la CLI a rendu plus de 8 192 octets (effacés)."
        case (.delaiDepasse, _):
            return "Ouverture abandonnée : pas de réponse en \(Int(BornesCLI.ouverture)) s."
        case (.lancementImpossible(let e), _):
            return "Ouverture impossible : la CLI embarquée n'a pas pu être lancée (errno \(e))."
        case (.sortieTropLongue, _):
            return "Ouverture refusée : réponse de la CLI trop longue."
        case (.signal(let s), _):
            return "Ouverture interrompue (signal \(s))."
        case (.termine(.succes), _):
            return "Ouverture refusée : la CLI a dit oui sans transmettre de clé lisible."
        case (.termine(let c), _):
            return "Ouverture non faite : \(c.sens)\(detail)."
        }
    }

    private func refuser(_ motif: String) {
        etat = .verrouillee
        dernierRefus = motif
    }

    // MARK: - Verrouiller

    /// Efface le matériau (`memset_s`) et oublie le tampon. Sans effet si rien n'est ouvert ni en
    /// cours d'ouverture (la raison affichée reste celle du DERNIER verrouillage réel).
    public func verrouiller(_ raison: RaisonVerrouillage) {
        switch etat {
        case .verrouillee:
            return
        case .ouverture, .ouverte:
            generation &+= 1
            rendezVous?.annuler()
            rendezVous = nil
            tampon?.effacer()
            tampon = nil
            etat = .verrouillee
            dernierVerrouillage = Verrouillage(raison: raison, date: horloge.maintenant())
        }
    }

    func recevoir(_ e: EvenementSysteme) {
        switch e {
        case .miseEnVeille:
            if reglages.verrouillerEnVeille { verrouiller(.miseEnVeille) } else { absence() }
        case .ecranVerrouille:
            if reglages.verrouillerEcranVerrouille { verrouiller(.ecranVerrouille) } else { absence() }
        case .sessionMacOS:
            verrouiller(.sessionMacOS)
        case .finApplication:
            verrouiller(.finApplication)
        case .reveil:
            echeanceAtteinte()
        }
    }

    private func absence() {
        guard case .ouverte(var o) = etat else { return }
        o.absences += 1
        etat = .ouverte(o)
    }

    // MARK: - Échéance

    private func programmerEcheance() {
        rendezVous?.annuler()
        rendezVous = nil
        guard let o = ouverture, !o.sansEcheance else { return }
        rendezVous = horloge.programmer(a: o.echeance) { [weak self] in self?.echeanceAtteinte() }
    }

    /// Revérifiée au rendez-vous, au réveil, et avant CHAQUE commande perso.
    @discardableResult
    func echeanceAtteinte() -> Bool {
        guard let o = ouverture else { return false }
        if horloge.maintenant() >= o.echeance {
            verrouiller(.dureeMaximale)
            return true
        }
        return false
    }

    /// Changer la durée d'une session ouverte la recalcule depuis son ouverture (raccourcir peut donc
    /// verrouiller tout de suite).
    private func dureeModifiee() {
        guard let o = ouverture else { return }
        etat = .ouverte(SessionOuverte(depuis: o.depuis, echeance: reglages.duree.echeance(depuis: o.depuis),
                                       epingle: o.epingle, absences: o.absences))
        if !echeanceAtteinte() { programmerEcheance() }
    }

    // MARK: - Commandes perso

    /// Lance une commande perso avec la clé en 3. Rien n'est lancé si la session n'est pas ouverte
    /// (ou si son échéance est passée). Un code 9 verrouille.
    public func executerPerso(_ arguments: [String], entree: Data? = nil, borne: TimeInterval,
                              surLigneErreur: (@Sendable (String) -> Void)? = nil,
                              dialogue: DialogueAutorite? = nil) async throws(RefusSession) -> ResultatCLI {
        if echeanceAtteinte() { throw .verrouillee }
        guard estOuverte, let tampon else { throw .verrouillee }
        let tube: (lecture: DescripteurPossede, ecriture: DescripteurPossede)
        do {
            tube = try Descripteurs.tube()
            try Descripteurs.nonBloquant(tube.ecriture.fd)
            // ≤ 8 192 octets dans un tube vide (16 Kio) : l'écriture ne bloque pas ; si elle ne passe
            // pas en entier, refus (jamais d'attente en tenant la clé).
            try tampon.ecrireTout(vers: tube.ecriture.fd)
        } catch let e as ErreurDescripteur {
            switch e {
            case .tube(let c), .duplication(let c), .reglage(let c): throw .tube(c)
            }
        } catch ErreurTampon.efface {
            throw .verrouillee
        } catch ErreurTampon.tubePlein {
            throw .tube(EAGAIN)
        } catch let ErreurTampon.entreeSortie(c) {
            throw .tube(c)
        } catch {
            throw .tube(EIO)
        }
        tube.ecriture.fermer()
        let gen = generation
        let r = await lanceur.executer(arguments, entree: entree, fd3: .materiauPourEnfant(tube.lecture), borne: borne,
                                       surLigneErreur: surLigneErreur, dialogue: dialogue)
        if r.code == .sessionPerimee, gen == generation {
            verrouiller(.sessionPerimee)
        }
        return r
    }
}
