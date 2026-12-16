// L'écran Appareils sans vue (PLAN P5) : ce qu'il lit, et chacune de ses gardes AVANT la CLI.
// La doublure joue `appareils`, `demandes`, `approuver`, `revoquer` ; l'autorité est une clé logicielle.

import Foundation
import Testing
@testable import CoffreNoyau

/// Un rangement de banc : vide, plein, ou altéré ; `creer` y range une clé logicielle.
@MainActor
final class RangementBanc: RangementAutorite {
    var cle: AutoriteLogicielle?
    var altere: String?
    private(set) var creations = 0

    init(_ cle: AutoriteLogicielle? = nil, altere: String? = nil) {
        self.cle = cle
        self.altere = altere
    }

    func charger() throws(RefusAutorite) -> (any SignataireAutorite)? {
        if let altere { throw .rangement(altere) }
        return cle
    }

    func creer() throws(RefusAutorite) -> any SignataireAutorite {
        if cle != nil { throw .rangement("une autorité existe déjà : jamais d'écrasement") }
        creations += 1
        let c = AutoriteLogicielle()
        cle = c
        return c
    }
}

@Suite("Écran Appareils : lecture, garde d'affichage, gestes signés")
@MainActor
struct EcranAppareilsTests {
    static let iphone = String(repeating: "a", count: 16)
    static let vieux = String(repeating: "b", count: 16)

    /// Un écran rafraîchi, la demande « iphone » affichée au premier plan depuis `vue` secondes.
    func ecran(_ b: BancSession, _ r: RangementBanc, vue: TimeInterval = 3) async -> EcranAppareils {
        let e = EcranAppareils(client: b.client, rangement: r, horloge: b.horloge)
        await e.rafraichir()
        e.observer(affichees: Set(e.demandes.map(\.id)), premierPlan: true)
        b.horloge.avancer(de: vue, declencher: false)
        return e
    }

    func approbations(_ b: BancSession) -> [[String: Any]] {
        b.journal.filter { ($0["argv"] as? [String])?.contains("approuver") == true }
    }

    @Test("lecture : registre, file, badge (demandes VALIDES seulement), ce que l'appareil a demandé reste une indication")
    func lecture() async {
        let b = BancSession()
        let e = await ecran(b, RangementBanc(AutoriteLogicielle()))
        #expect(e.vue?.ancre == "ABCD-EFGH-JKMN-PQRS-TVWX")
        #expect(e.demandes.map(\.nom) == ["iphone", "vieux"])
        #expect(e.enAttente == 1)
        #expect(e.demandes.first?.capacitesDemandees == ["lire:infra"])
        #expect(e.erreurLecture == nil && !e.lectureEnCours)
        #expect(e.autoriteInscrite == true)
    }

    @Test("hôte injoignable : le motif est dit, l'état précédent reste")
    func injoignable() async throws {
        let b = BancSession()
        let e = await ecran(b, RangementBanc(AutoriteLogicielle()))
        Banc.scenario(b.etat, ["injoignable": ["appareils", "demandes"]])
        await e.rafraichir()
        let erreur = try #require(e.erreurLecture)
        #expect(erreur.contains("hôte injoignable") || erreur.contains("connexion"), "\(erreur)")
        #expect(e.vue?.appareils.count == 2 && e.demandes.count == 2, "rien n'est effacé par un échec de lecture")
    }

    @Test("approuver nominal : UNE invite, signée par l'autorité rangée, ACCÈS COMPLET même si l'appareil n'a demandé que lire:infra, bilan réussi, relu")
    func approuverNominal() async throws {
        let b = BancSession()
        try await b.ouvrir()
        let a = AutoriteLogicielle()
        let e = await ecran(b, RangementBanc(a))
        #expect(e.demandes.first?.capacitesDemandees == ["lire:infra"], "contrôle : la demande est bien plus étroite")
        await e.approuver(Self.iphone)
        #expect(e.bilan?.reussi == true, "\(String(describing: e.bilan))")
        #expect(e.bilan?.message.contains("« iphone » approuvé") == true)
        #expect(e.geste == nil)
        #expect(a.lots.count == 1)
        #expect((approbations(b).last?["capacites"] as? [String]) == Capacites.accordees)
        #expect(a.raisons == ["approuver l'appareil « iphone » (code ABCD-EFGH, accès complet)"])
        // `rafraichir` lance `appareils` et `demandes` ENSEMBLE (async let) : leur ordre dans le journal n'est pas fixé.
        let relus = Set(b.journal.suffix(2).compactMap { $0["commande"] as? String })
        #expect(relus == ["appareils", "demandes"], "l'écran se relit après le geste : \(relus)")
    }

    @Test("garde d'affichage : avant 3 s, en arrière-plan ou jamais vue, AUCUNE CLI lancée")
    func gardeAffichage() async throws {
        let b = BancSession()
        try await b.ouvrir()
        let a = AutoriteLogicielle()
        let e = await ecran(b, RangementBanc(a), vue: 2.9)
        #expect(e.reste(Self.iphone).map { $0 > 0 && $0 <= 0.11 } == true)
        await e.approuver(Self.iphone)
        #expect(e.bilan?.reussi == false && e.bilan?.message.contains("3 secondes") == true)

        b.horloge.avancer(de: 1, declencher: false)
        e.observer(affichees: [Self.iphone], premierPlan: false)
        await e.approuver(Self.iphone)
        #expect(e.bilan?.message.contains("3 secondes") == true, "l'arrière-plan remet le compte à zéro")

        e.observer(affichees: [], premierPlan: true)
        b.horloge.avancer(de: 10, declencher: false)
        await e.approuver(Self.iphone)
        #expect(e.bilan?.message.contains("3 secondes") == true, "une demande qui n'est pas à l'écran ne s'approuve pas")
        #expect(approbations(b).isEmpty && a.lots.isEmpty)
    }

    @Test("gardes avant la CLI : demande invalide, inconnue")
    func gardesDemande() async throws {
        let b = BancSession()
        try await b.ouvrir()
        let a = AutoriteLogicielle()
        let e = await ecran(b, RangementBanc(a))
        await e.approuver(Self.vieux)
        #expect(e.bilan == .init(reussi: false, message: "demande expirée (plus de 15 minutes)"))
        await e.approuver("inconnue")
        #expect(e.bilan?.message == "Cette demande n'est plus dans la file.")
        #expect(approbations(b).isEmpty && a.lots.isEmpty)
    }

    @Test("autorité absente, altérée ou NON inscrite : rien n'est lancé, le motif le dit")
    func gardesAutorite() async throws {
        let b = BancSession()
        try await b.ouvrir()
        let absente = await ecran(b, RangementBanc())
        #expect(absente.autorite == .absente && absente.autoriteInscrite == nil)
        await absente.approuver(Self.iphone)
        #expect(absente.bilan?.message.contains("Aucune clé d'autorité") == true)

        let alteree = await ecran(b, RangementBanc(altere: "la clé publique rangée ne correspond pas à la poignée"))
        guard case .illisible(let m) = alteree.autorite else { Issue.record("\(alteree.autorite)"); return }
        #expect(m.contains("ne correspond pas"))
        await alteree.revoquer("portable")
        #expect(alteree.bilan?.message.contains("Aucune clé d'autorité") == true)

        let etrangere = await ecran(b, RangementBanc(AutoriteLogicielle(nom: "autre-mac")))
        #expect(etrangere.autoriteInscrite == false)
        await etrangere.approuver(Self.iphone)
        #expect(etrangere.bilan?.message.contains("n'est pas inscrite parmi les autorités") == true)
        #expect(b.journal.filter { ["approuver", "revoquer"].contains($0["commande"] as? String ?? "") }.isEmpty)
    }

    @Test("coffre verrouillé : le bilan dit de déverrouiller, aucune invite")
    func verrouille() async {
        let b = BancSession()
        let a = AutoriteLogicielle()
        let e = await ecran(b, RangementBanc(a))
        await e.approuver(Self.iphone)
        #expect(e.bilan?.message.hasPrefix("Déverrouille le coffre perso") == true)
        #expect(a.lots.isEmpty && approbations(b).isEmpty)
    }

    @Test("L'utilisateur annule l'invite : bilan d'échec, rien de publié")
    func inviteAnnulee() async throws {
        let b = BancSession()
        try await b.ouvrir()
        let a = AutoriteLogicielle(refuser: true)
        let e = await ecran(b, RangementBanc(a))
        await e.approuver(Self.iphone)
        #expect(e.bilan == .init(reussi: false, message: RefusAutorite.annulee.description))
        #expect(e.geste == nil)
    }

    @Test("révoquer : seulement un appareil ACTIF du registre, une invite, bilan réussi")
    func revoquer() async throws {
        let b = BancSession()
        try await b.ouvrir()
        let a = AutoriteLogicielle()
        let e = await ecran(b, RangementBanc(a))
        await e.revoquer("inconnu")
        #expect(e.bilan?.message == "« inconnu » n'est pas un appareil actif.")
        #expect(a.lots.isEmpty)
        await e.revoquer("portable")
        #expect(e.bilan?.reussi == true && e.bilan?.message.contains("« portable » révoqué") == true)
        #expect(a.raisons == ["révoquer l'appareil « portable »"])
    }

    @Test("ordre de l'écran : le même ensemble que la CLI ; une capacité inconnue reste visible, à la fin")
    func ordreAffichage() {
        #expect(Capacites.affichage.sorted() == Capacites.toutes.sorted())
        #expect(Set(Capacites.affichage).count == Capacites.affichage.count)
        #expect(Capacites.ordonner(["journal", "lire:infra", "futur"]) == ["lire:infra", "journal", "futur"])
        #expect(Capacites.toutes.allSatisfy { Capacites.libelle($0) != $0 }, "chaque capacité a un libellé")
    }

    /// Le banc INTER-LANGAGES (PLAN § 9.5, P7b-7) : l'écran n'a plus de cases, il envoie `Capacites.accordees`, et la CLI ré-enveloppe
    /// `site.age` pour `CAPACITES_APPROBATION` (cli/coffre_cli/registre.py). Deux littéraux, deux langages : ce banc lit le
    /// fichier Python et compare. Le tuple Python ne porte que des chaînes sur ses lignes (consigne écrite à côté).
    @Test("parité : Capacites.accordees = CAPACITES_APPROBATION de la CLI, Capacites.toutes = CAPACITES, accordées = toutes moins autoriser")
    func pariteAvecLaCLI() throws {
        let racine = ManifesteChromeTests.dossierApp.deletingLastPathComponent()
        let source = try String(contentsOf: racine.appendingPathComponent("cli/coffre_cli/registre.py"), encoding: .utf8)
        func tuplePython(_ nom: String) throws -> [String] {
            let debut = try #require(source.range(of: "\n\(nom) = ("), "« \(nom) » est introuvable dans registre.py")
            let fin = try #require(source.range(of: ")", range: debut.upperBound..<source.endIndex))
            // components(separatedBy:) garde les vides : les littéraux sont aux rangs impairs
            return source[debut.upperBound..<fin.lowerBound].components(separatedBy: "\"").enumerated()
                .filter { $0.offset % 2 == 1 }.map(\.element)
        }
        let approbation = try tuplePython("CAPACITES_APPROBATION")
        #expect(approbation.count == 7, "le littéral Python a changé de forme : ce banc ne le lit plus")
        #expect(Capacites.accordees == approbation, "ce que l'écran envoie ≠ ce que la CLI ré-enveloppe")
        #expect(Capacites.toutes == (try tuplePython("CAPACITES")))
        #expect(Capacites.accordees == Capacites.toutes.filter { $0 != "autoriser" })
    }

    /// La doublure tient `appareils fonder` (P7b-8 : « toute commande neuve est ajoutée à la doublure »). Ce banc lance la
    /// commande par la session et joue l'autorité à la main, pour prouver que la branche existe, lit le plan, rend la
    /// demande de signature de la fondation (geste « fondation », nom « fondation », SANS code ; P7c) et refuse une chaîne
    /// déjà fondée. Le geste de l'écran est éprouvé dans `FondationTests`.
    @Test("doublure : `appareils fonder` fait signer une fondation sur une chaîne pas encore fondée, et refuse une chaîne déjà fondée")
    func doublureFonder() async throws {
        let b = BancSession(scenario: ["appareils": ["adopte": false]])
        try await b.ouvrir()
        let plan = Banc.etatTemporaire().appendingPathComponent("plan-de-banc.json")
        try FabriqueFondation.planJSON().write(to: plan)
        let vue = Boite<String>()
        let dialogue = DialogueAutorite { ligne in
            vue.poser(String(decoding: ligne, as: UTF8.self))
            return DemandeSignature.reponse(autorite: "mac-se", signatures: nil)  // l'autorité refuse : rien à publier
        }
        let r = await b.client.executer(.perso, ["appareils", "fonder", "--plan", plan.path], borne: 30,
                                        dialogue: dialogue)
        guard case .failure(.cli(let code, _)) = r else { Issue.record("\(r)"); return }
        #expect(code == .refuse, "l'autorité a refusé de signer : code 7")
        let demande = try #require(JSONSerialization.jsonObject(with: Data((vue.valeur ?? "").utf8)) as? [String: Any])
        #expect(demande["operation"] as? String == "fondation", "la demande annonce le geste, la transition reste « ajout »")
        #expect(demande["nom"] as? String == "fondation")
        #expect(demande["code"] is NSNull, "une fondation n'a pas de code de comparaison")
        #expect((demande["a_signer"] as? [[String: Any]])?.count == 2, "le registre ET la transition")

        let fondee = BancSession()  // scénario par défaut : la chaîne est adoptée
        try await fondee.ouvrir()
        let deja = await fondee.client.executer(.perso, ["appareils", "fonder", "--plan", plan.path], borne: 30,
                                                dialogue: dialogue)
        guard case .failure(.cli(let codeDeja, _)) = deja else { Issue.record("\(deja)"); return }
        #expect(codeDeja == .usage, "une fondation ne se rejoue pas")
    }

    @Test("créer l'autorité : rangée une fois, jamais écrasée")
    func creer() async {
        let b = BancSession()
        let r = RangementBanc()
        let e = await ecran(b, r)
        e.creerAutorite()
        guard case .prete(let nom, let pub) = e.autorite else { Issue.record("\(e.autorite)"); return }
        #expect(nom == "mac-se" && pub.hasPrefix("ecdsa-sha2-nistp256 "))
        #expect(e.bilan?.reussi == true)
        e.creerAutorite()
        #expect(e.bilan?.reussi == false && e.bilan?.message.contains("jamais d'écrasement") == true)
        #expect(r.creations == 1)
    }
}
