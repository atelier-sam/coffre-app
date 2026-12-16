// La session : ouverture (signature, tube, borne de 8 192 octets), transmission à la CLI par le seul
// descripteur 3, et CHAQUE déclencheur de verrouillage éprouvé par sa BASCULE — ouvert → événement →
// verrouillé, et un événement non concerné qui NE verrouille PAS.

import AppKit
import Darwin
import Foundation
import Testing
@testable import CoffreNoyau

@Suite("Session perso")
@MainActor
struct SessionTests {
    // MARK: - Ouverture

    @Test("signature refusée ⇒ aucune ouverture, RIEN n'est lancé, le motif est dit")
    func signatureRefusee() async {
        let b = BancSession(verdict: .refusee("paquet modifié (banc)"))
        await b.session.ouvrir()
        #expect(b.session.etat == .verrouillee)
        #expect(b.session.dernierRefus?.contains("paquet modifié (banc)") == true)
        #expect(Banc.debuts(b.etat).isEmpty, "la CLI a été lancée malgré une signature refusée")
    }

    @Test("signature RÉELLE refusée (paquet qui n'est pas Coffre.app) ⇒ rien n'est lancé")
    func signatureReelleRefusee() async {
        let b = BancSession(verificateur: VerificateurSignatureSec(
            paquet: URL(fileURLWithPath: "/System/Applications/Calculator.app")))
        await b.session.ouvrir()
        #expect(b.session.etat == .verrouillee)
        #expect(b.session.dernierRefus?.contains("n'est pas Coffre.app") == true, "\(b.session.dernierRefus ?? "nil")")
        #expect(Banc.debuts(b.etat).isEmpty)
    }

    @Test("ouverture : session ouvrir --vers-fd 3 sur un TUBE, puis le même matériau revient en 3")
    func ouvertureEtTransmission() async throws {
        let b = BancSession()
        try await b.ouvrir()
        let o = try #require(b.session.ouverture)
        #expect(o.epingle.count == 12)
        #expect(o.echeance == o.depuis.addingTimeInterval(8 * 3600), "défaut : 8 h")

        let ouvrir = try #require(b.journal.first)
        #expect((ouvrir["argv"] as? [String]) == ["session", "ouvrir", "--vers-fd", "3"])
        #expect(Banc.fds(ouvrir) == [0, 1, 2, 3])
        #expect(Banc.typeFd(ouvrir, 3) == "fifo")

        let r = try await b.session.executerPerso(["logins", "--target", "perso"], borne: 30)
        #expect(r.code == .succes)
        let lecture = try #require(b.journal.last)
        #expect((lecture["argv"] as? [String])?.prefix(2) == ["--cles-perso-fd", "3"])
        #expect(Banc.typeFd(lecture, 3) == "fifo")
        let ecrit = (ouvrir["ecrit"] as? [String: Any])?["sha256"] as? String
        let recu = (lecture["fd3"] as? [String: Any])?["sha256"] as? String
        #expect(ecrit != nil && ecrit == recu, "le matériau transmis n'est pas celui reçu à l'ouverture")
        #expect(lecture["fd3_conforme"] as? Bool == true)
    }

    @Test("SEULS 0, 1, 2 et 3 sont hérités, même quand l'application a d'autres descripteurs ouverts")
    func seulsQuatreDescripteurs() async throws {
        // Des descripteurs SANS FD_CLOEXEC, comme en laisserait n'importe quelle bibliothèque.
        let fichier = open("/dev/null", O_RDONLY)
        var tube: [Int32] = [-1, -1]
        #expect(pipe(&tube) == 0)
        defer { close(fichier); close(tube[0]); close(tube[1]) }
        #expect(fichier >= 0 && fcntl(fichier, F_GETFD) & FD_CLOEXEC == 0)

        let b = BancSession()
        try await b.ouvrir()
        _ = try await b.session.executerPerso(["logins", "--target", "perso"], borne: 30)
        _ = await b.client.logins(.pro)
        let appels = b.journal
        #expect(appels.count == 3)
        #expect(Banc.fds(appels[0]) == [0, 1, 2, 3], "ouverture")
        #expect(Banc.fds(appels[1]) == [0, 1, 2, 3], "commande perso")
        #expect(Banc.fds(appels[2]) == [0, 1, 2], "commande pro")
    }

    @Test("plus de 8 192 octets à l'ouverture ⇒ refus, tampon effacé")
    func ouvertureTropLongue() async {
        let b = BancSession(scenario: ["ouvrir": ["materiau": "trop_long"]])
        await b.session.ouvrir()
        #expect(b.session.etat == .verrouillee)
        #expect(b.session.dernierRefus?.contains("8 192") == true)
        #expect(!b.observateur.zones.isEmpty && b.observateur.zones.allSatisfy(\.toutAZero))
    }

    enum OuvertureRatee: String, CaseIterable, Sendable {
        case materiauVide, aucunMateriau, code7, code8
        var scenario: [String: Any] {
            switch self {
            case .materiauVide: ["materiau": "vide"]
            case .aucunMateriau: ["materiau": "aucun"]
            case .code7: ["code": 7]
            case .code8: ["code": 8]
            }
        }
    }

    @Test("ouverture sans matériau, ou code non nul ⇒ refus lisible, jamais « ouvert »",
          arguments: OuvertureRatee.allCases)
    func ouvertureRatee(cas: OuvertureRatee) async {
        let b = BancSession(scenario: ["ouvrir": cas.scenario])
        await b.session.ouvrir()
        #expect(b.session.etat == .verrouillee)
        #expect(b.session.dernierRefus != nil)
    }

    @Test("verrouillé ⇒ une commande perso ne lance RIEN (sinon la CLI demanderait le mot de passe)")
    func persoVerrouilleNeLanceRien() async {
        let b = BancSession()
        await #expect(throws: RefusSession.verrouillee) {
            _ = try await b.session.executerPerso(["logins", "--target", "perso"], borne: 30)
        }
        #expect(await b.client.logins(.perso) == .failure(.verrouillee))
        #expect(await b.client.auditChrome(profil: "Default").ok == false)
        #expect(Banc.debuts(b.etat).isEmpty)
        // Le pro, lui, reste lisible sans session.
        #expect((try? await b.client.logins(.pro).get())?.count == 2)
    }

    // MARK: - Déclencheurs de verrouillage

    private func verrouilleSurCode9() async throws -> BancSession {
        let b = BancSession(scenario: ["codes": ["history": 9]])
        try await b.ouvrir()
        return b
    }

    @Test("code 9 de la CLI ⇒ verrouillé, tampon effacé")
    func code9Verrouille() async throws {
        let b = try await verrouilleSurCode9()
        let r = await b.client.historique(.perso, id: String(repeating: "a1", count: 16))
        #expect(r == .failure(.cli(.sessionPerimee, message: "échec simulé (doublure) : code 9")))
        #expect(b.session.etat == .verrouillee)
        #expect(b.session.dernierVerrouillage?.raison == .sessionPerimee)
        #expect(b.observateur.zones.last?.toutAZero == true)
    }

    @Test("un autre code d'échec ne verrouille pas")
    func autreCodeNeVerrouillePas() async throws {
        let b = BancSession(scenario: ["codes": ["history": 8]])
        try await b.ouvrir()
        _ = await b.client.historique(.perso, id: String(repeating: "a1", count: 16))
        #expect(b.session.estOuverte)
    }

    @Test("durée maximale : ouvert une seconde avant, verrouillé à l'échéance")
    func dureeMaximale() async throws {
        let b = BancSession()
        try await b.ouvrir()
        b.horloge.avancer(de: 8 * 3600 - 1)
        #expect(b.session.estOuverte)
        b.horloge.avancer(de: 1)
        #expect(b.session.etat == .verrouillee)
        #expect(b.session.dernierVerrouillage?.raison == .dureeMaximale)
        #expect(b.observateur.zones.last?.toutAZero == true)
    }

    @Test("réveil : avant l'échéance rien ne change ; après une veille qui l'a dépassée, verrouillé")
    func reveil() async throws {
        let b = BancSession()
        b.session.reglages.verrouillerEnVeille = false  // on éprouve le réveil seul
        try await b.ouvrir()
        b.horloge.avancer(de: 3600, declencher: false)
        b.source.emettre(.reveil)
        #expect(b.session.estOuverte)
        b.horloge.avancer(de: 8 * 3600, declencher: false)  // la minuterie n'a pas tourné pendant la veille
        #expect(b.session.estOuverte)
        b.source.emettre(.reveil)
        #expect(b.session.dernierVerrouillage?.raison == .dureeMaximale)
        #expect(b.session.etat == .verrouillee)
    }

    @Test("une commande après l'échéance verrouille au lieu de partir")
    func commandeApresEcheance() async throws {
        let b = BancSession()
        try await b.ouvrir()
        b.horloge.avancer(de: 9 * 3600, declencher: false)
        #expect(await b.client.logins(.perso) == .failure(.verrouillee))
        #expect(b.session.etat == .verrouillee)
        #expect(b.journal.count == 1, "seule l'ouverture a été lancée")
    }

    @Test("mise en veille : verrouille si le réglage est actif (défaut), pas sinon")
    func miseEnVeille() async throws {
        let actif = BancSession()
        #expect(actif.session.reglages.verrouillerEnVeille)
        try await actif.ouvrir()
        actif.source.emettre(.miseEnVeille)
        #expect(actif.session.etat == .verrouillee)
        #expect(actif.session.dernierVerrouillage?.raison == .miseEnVeille)

        let inactif = BancSession()
        inactif.session.reglages.verrouillerEnVeille = false
        try await inactif.ouvrir()
        inactif.source.emettre(.miseEnVeille)
        #expect(inactif.session.estOuverte)
    }

    @Test("écran verrouillé : verrouille si le réglage est actif (défaut), pas sinon")
    func ecranVerrouille() async throws {
        let actif = BancSession()
        #expect(actif.session.reglages.verrouillerEcranVerrouille)
        try await actif.ouvrir()
        actif.source.emettre(.ecranVerrouille)
        #expect(actif.session.etat == .verrouillee)
        #expect(actif.session.dernierVerrouillage?.raison == .ecranVerrouille)

        let inactif = BancSession()
        inactif.session.reglages.verrouillerEcranVerrouille = false
        try await inactif.ouvrir()
        inactif.source.emettre(.ecranVerrouille)
        #expect(inactif.session.estOuverte)
    }

    @Test("session macOS fermée et fin de l'application verrouillent TOUJOURS, réglages coupés compris",
          arguments: [(EvenementSysteme.sessionMacOS, RaisonVerrouillage.sessionMacOS),
                      (.finApplication, .finApplication)])
    func toujours(evenement: EvenementSysteme, raison: RaisonVerrouillage) async throws {
        let b = BancSession()
        b.session.reglages.verrouillerEnVeille = false
        b.session.reglages.verrouillerEcranVerrouille = false
        try await b.ouvrir()
        b.source.emettre(evenement)
        #expect(b.session.etat == .verrouillee)
        #expect(b.session.dernierVerrouillage?.raison == raison)
        #expect(b.observateur.zones.last?.toutAZero == true)
    }

    @Test("au premier lancement il n'y a pas de raison (pas de pastille) ; les mots sont ceux de la maquette")
    func raisons() {
        let b = BancSession()
        #expect(b.session.dernierVerrouillage == nil)
        #expect(RaisonVerrouillage.miseEnVeille.texte == "mise en veille du Mac")
        #expect(RaisonVerrouillage.ecranVerrouille.texte == "écran verrouillé")
        #expect(RaisonVerrouillage.dureeMaximale.texte == "durée écoulée")
        #expect(RaisonVerrouillage.bouton.texte == "verrouillé à la main")
        #expect(RaisonVerrouillage.sessionPerimee.texte == "clé du coffre changée")
    }

    @Test("bouton « Verrouiller » : efface et verrouille ; sur une session déjà verrouillée, ne change pas la raison")
    func bouton() async throws {
        let b = BancSession()
        try await b.ouvrir()
        b.session.verrouiller(.bouton)
        #expect(b.session.etat == .verrouillee)
        #expect(b.session.dernierVerrouillage?.raison == .bouton)
        #expect(b.observateur.zones.last?.toutAZero == true)
        b.source.emettre(.ecranVerrouille)
        #expect(b.session.dernierVerrouillage?.raison == .bouton, "la raison reste celle du dernier verrouillage réel")
        #expect(b.horloge.programmesActifs == 0, "plus aucun rendez-vous après verrouillage")
    }

    @Test("verrouillé PENDANT l'invite ⇒ ce qui arrive ensuite est effacé, la session reste fermée")
    func verrouillePendantOuverture() async {
        let b = BancSession(scenario: ["ouvrir": ["attente": 1]])
        let ouverture = Task { await b.session.ouvrir() }
        while b.session.etat != .ouverture { await Task.yield() }
        b.source.emettre(.ecranVerrouille)
        await ouverture.value
        #expect(b.session.etat == .verrouillee)
        #expect(b.session.dernierVerrouillage?.raison == .ecranVerrouille)
        #expect(!b.observateur.zones.isEmpty && b.observateur.zones.allSatisfy(\.toutAZero),
                "le matériau reçu après le verrouillage n'a pas été effacé")
    }

    @Test("« Jamais » : ni le temps, ni la veille, ni l'écran ne referment ; la main et la fin de session macOS, oui")
    func jamais() async throws {
        let b = BancSession()
        b.session.reglages.duree = .jamais
        b.session.reglages.verrouillerEnVeille = false
        b.session.reglages.verrouillerEcranVerrouille = false
        try await b.ouvrir()
        b.horloge.avancer(de: 40 * 86_400)
        b.source.emettre(.miseEnVeille)
        b.source.emettre(.reveil)
        b.source.emettre(.ecranVerrouille)
        #expect(b.session.estOuverte && b.session.ouverture?.sansEcheance == true)
        #expect(b.session.ouverture?.absences == 2, "un site approuvé redemande Touch ID après une absence")
        b.session.reglages.duree = .huitHeures
        #expect(b.session.etat == .verrouillee, "reprendre une durée déjà écoulée referme")
        b.session.reglages.duree = .jamais
        try await b.ouvrir()
        b.source.emettre(.sessionMacOS)
        #expect(b.session.etat == .verrouillee)
    }

    @Test("raccourcir la durée d'une session ouverte la recalcule, et peut verrouiller aussitôt")
    func dureeRaccourcie() async throws {
        let b = BancSession()
        try await b.ouvrir()
        b.horloge.avancer(de: 2 * 3600)
        b.session.reglages.duree = .quatreHeures
        #expect(b.session.estOuverte)
        #expect(b.session.ouverture?.echeance == b.session.ouverture?.depuis.addingTimeInterval(4 * 3600))
        b.session.reglages.duree = .uneHeure
        #expect(b.session.etat == .verrouillee)
        #expect(b.session.dernierVerrouillage?.raison == .dureeMaximale)
    }
}

@Suite("Réglages et événements")
@MainActor
struct ReglagesTests {
    @Test("défauts : 8 h, veille oui, écran oui ; persistés dans les préférences")
    func persistance() {
        let nom = "coffre-banc-\(UUID().uuidString)"
        let d = UserDefaults(suiteName: nom)!
        defer { d.removePersistentDomain(forName: nom) }
        let r = ReglagesVerrouillage(defaults: d)
        #expect(r.duree == .huitHeures && r.verrouillerEnVeille && r.verrouillerEcranVerrouille)
        r.duree = .quinzeMinutes
        r.verrouillerEnVeille = false
        let relu = ReglagesVerrouillage(defaults: d)
        #expect(relu.duree == .quinzeMinutes && !relu.verrouillerEnVeille && relu.verrouillerEcranVerrouille)
        d.set(1234, forKey: ReglagesVerrouillage.cleDuree)
        #expect(ReglagesVerrouillage(defaults: d).duree == .huitHeures, "une valeur illisible retombe sur le défaut")
        #expect(DureeMaximale.allCases.map(\.etiquette) == ["15 min", "1 h", "4 h", "8 h", "24 h", "Jamais"])
    }

    @Test("les VRAIS noms de notifications donnent les bons événements (centres privés, rien de diffusé)")
    func correspondances() {
        let travail = NotificationCenter()
        let distribue = NotificationCenter()
        let application = NotificationCenter()
        let source = SourceEvenementsMac(espaceTravail: travail, distribue: distribue, application: application)
        var recus: [EvenementSysteme] = []
        source.demarrer { recus.append($0) }
        travail.post(name: NSWorkspace.willSleepNotification, object: nil)
        travail.post(name: NSWorkspace.didWakeNotification, object: nil)
        travail.post(name: NSWorkspace.willPowerOffNotification, object: nil)
        travail.post(name: NSWorkspace.sessionDidResignActiveNotification, object: nil)
        distribue.post(name: Notification.Name("com.apple.screenIsLocked"), object: nil)
        application.post(name: NSApplication.willTerminateNotification, object: nil)
        // Un événement NON concerné : rien.
        distribue.post(name: Notification.Name("com.apple.screenIsUnlocked"), object: nil)
        travail.post(name: NSWorkspace.screensDidWakeNotification, object: nil)
        #expect(recus == [.miseEnVeille, .reveil, .sessionMacOS, .sessionMacOS, .ecranVerrouille, .finApplication])
        source.arreter()
    }
}
