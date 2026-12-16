// L'assistant « Mise en service » (PLAN § 9.12) sans vue : la machine d'état (chaque forme de `etat` donne la bonne étape
// en cours et les bons ronds), la reprise (rien n'est gardé côté app), la clé papier (jamais dans argv ni l'environnement,
// jamais sur disque, octets effacés après usage, contrôle positif que le descripteur la reçoit), le refus du juge (rien
// n'est lancé) et le serveur absent (l'étape attend).
//
// RÈGLE des bancs : aucun ne lance la vraie CLI. Tout passe par la doublure (Doublure/coffre), qui DÉDUIT `etat` de faits
// qu'elle tient, comme la vraie, et produit les formes du contrat (API § 8). Chaque refus a son contrôle positif.

import CryptoKit
import Darwin
import Foundation
import Testing
@testable import CoffreNoyau

/// Une clé papier de banc, de la FORME de la vraie (`AGE-SECRET-KEY-1` + 58 caractères), tirée au hasard : un banc qui la
/// cherche sur le disque, dans argv ou l'environnement ne peut pas la trouver par hasard.
enum CleDeBanc {
    static let alphabet = Array("023456789ACDEFGHJKLMNPQRSTUVWXYZ")

    static func cle() -> String {
        "AGE-SECRET-KEY-1" + String((0..<58).map { _ in alphabet.randomElement()! })
    }
}

/// Le rangement d'autorité de banc : une clé logicielle, mais — comme `AutoriteEnclave` — les deux FICHIERS que la CLI lit pour
/// savoir que l'étape 1 est faite (`<état>/autorite/mac-se.poignee` et `.pub`).
@MainActor
final class RangementFichiersBanc: RangementAutorite {
    let signataire: AutoriteLogicielle
    private let dossier: URL
    private(set) var cle: AutoriteLogicielle?
    private(set) var creations = 0

    init(etat: URL, signataire: AutoriteLogicielle, dejaCreee: Bool) {
        self.signataire = signataire
        dossier = etat.appendingPathComponent("autorite", isDirectory: true)
        if dejaCreee { poser() }
    }

    private func poser() {
        try! FileManager.default.createDirectory(at: dossier, withIntermediateDirectories: true)
        try! Data("poignee-de-banc".utf8).write(to: dossier.appendingPathComponent("mac-se.poignee"))
        try! Data((signataire.clePublique + "\n").utf8).write(to: dossier.appendingPathComponent("mac-se.pub"))
        cle = signataire
    }

    func charger() throws(RefusAutorite) -> (any SignataireAutorite)? { cle }

    func creer() throws(RefusAutorite) -> any SignataireAutorite {
        if cle != nil { throw .rangement("une autorité existe déjà : jamais d'écrasement") }
        creations += 1
        poser()
        return signataire
    }
}

/// Faits de départ de la doublure (les clés de `MES_DEFAUT`).
enum Faits {
    /// Réglages d'administration posés, secours connu, essai fait AVANT la fondation : l'étape 3 est la suivante.
    static var avantFondation: [String: Any] { ["admin_pose": true, "secours_connue": true, "essai": "avant"] }
    /// Fondée et adoptée, temps R fini ; la preuve d'essai n'est plus valable sur la chaîne (elle portait sur les épingles
    /// d'avant) : l'étape 4 est la suivante.
    static var fondee: [String: Any] { ["admin_pose": true, "secours_connue": true, "essai": "avant", "depot_fonde": true,
                                        "adoptee": true, "ancre": "7K2Q-M4XD-9FRT-2LBN-H6WC"] }
}

@MainActor
struct BancAssistant {
    let b: BancSession
    let signataire: AutoriteLogicielle
    let rangement: RangementFichiersBanc
    let ecran: EcranAppareils
    let assistant: AssistantMiseEnService
    let mes: [String: Any]

    init(mes: [String: Any] = [:], extra: [String: Any] = [:], cleCreee: Bool = false) {
        self.mes = mes
        var scenario = extra
        scenario["mes"] = mes
        b = BancSession(scenario: scenario)
        signataire = AutoriteLogicielle()
        rangement = RangementFichiersBanc(etat: b.etat, signataire: signataire, dejaCreee: cleCreee)
        ecran = EcranAppareils(client: b.client, rangement: rangement, horloge: b.horloge)
        assistant = AssistantMiseEnService(client: b.client, appareils: ecran)
    }

    /// Remplace le scénario (hôte absent, falsification…) en gardant les faits de départ.
    func scenario(_ extra: [String: Any]) {
        var s = extra
        s["mes"] = mes
        Banc.scenario(b.etat, s)
    }

    /// Les gestes de mise en service reçus par la doublure, dans l'ordre, sans les lectures d'état.
    var gestes: [String] {
        b.journal.compactMap { Self.nomDuGeste($0) }.filter { $0 != "etat" }
    }

    /// « cle-papier », « serveur migrer »… d'après l'argv que la doublure a REÇU ; nil si ce n'est pas la mise en service.
    static func nomDuGeste(_ appel: [String: Any]) -> String? {
        guard let argv = appel["argv"] as? [String], argv.first == "mise-en-service", argv.count > 1 else { return nil }
        return argv[1] == "serveur" && argv.count > 2 ? "serveur \(argv[2])" : argv[1]
    }

    /// Les appels `mise-en-service <geste>` reçus.
    func appels(_ geste: String) -> [[String: Any]] {
        b.journal.filter { Self.nomDuGeste($0) == geste }
    }

    /// Les appels `rechiffrer <magasin>` reçus (par la session du coffre).
    var rechiffrements: [[String: Any]] {
        b.journal.filter { ($0["argv"] as? [String])?.contains("rechiffrer") == true }
    }

    /// Les magasins rechiffrés, dans l'ordre. Une commande de session porte `--cles-perso-fd 3` AVANT son nom.
    var magasinsRechiffres: [String] {
        rechiffrements.compactMap { a in
            guard let argv = a["argv"] as? [String], let i = argv.firstIndex(of: "rechiffrer"), i + 1 < argv.count else { return nil }
            return argv[i + 1]
        }
    }

    /// Le coffre perso ouvert, un écran rafraîchi et le plan à l'écran depuis `vue` secondes au premier plan.
    func lirePlanPuisAttendre(vue: TimeInterval = 3.1) {
        ecran.observer(affichees: ecran.planChoisi.map { [$0.plan.idAffichage] } ?? [], premierPlan: true)
        b.horloge.avancer(de: vue, declencher: false)
    }

    /// Octets de tous les fichiers de l'état du banc (journal de la doublure compris).
    func contenuDuDisque() -> [Data] {
        let it = FileManager.default.enumerator(at: b.etat, includingPropertiesForKeys: [.isRegularFileKey])
        return (it?.allObjects as? [URL] ?? []).compactMap { try? Data(contentsOf: $0) }
    }
}

// MARK: - La machine d'état : chaque forme de `etat`

@Suite("Mise en service : la machine d'état déduit tout de `etat`")
@MainActor
struct MachineEtatTests {
    func etat(_ t: BancAssistant) async throws -> EtatMiseEnService {
        try await t.b.client.etatMiseEnService().get()
    }

    @Test("rien de fait : l'étape 1 est en cours, les autres attendent, cinq restantes, l'assistant est visible et mène à lui")
    func rienDeFait() async throws {
        let t = BancAssistant()
        let e = try await etat(t)
        #expect(e.etapeCourante == 1 && e.restantes == 5 && !e.terminee && e.sansChaine)
        #expect((1...5).map { e.rond($0) } == [.enCours(1), .aFaire(2), .aFaire(3), .aFaire(4), .aFaire(5)])
        await t.assistant.relire()
        #expect(t.assistant.visible && t.assistant.menerALAssistant && t.assistant.restantes == 5)
        #expect(t.assistant.lecture == .prete)
    }

    @Test("clé du Mac créée : l'étape 2 est en cours")
    func cleCreee() async throws {
        let t = BancAssistant(cleCreee: true)
        let e = try await etat(t)
        #expect(e.etapeCourante == 2 && e.restantes == 4)
        #expect((1...5).map { e.rond($0) } == [.faite, .enCours(2), .aFaire(3), .aFaire(4), .aFaire(5)])
        #expect(e.sousTitre(1) == "mac-se")
        #expect(e.faitsCleDuMac.autorite.presente && e.faitsCleDuMac.autorite.cle == t.signataire.clePublique)
    }

    @Test("essai fait avant la fondation : l'étape 3 est en cours")
    func essaiFait() async throws {
        let t = BancAssistant(mes: Faits.avantFondation, cleCreee: true)
        let e = try await etat(t)
        #expect(e.etapeCourante == 3 && e.restantes == 3)
        #expect((1...5).map { e.rond($0) } == [.faite, .faite, .enCours(3), .aFaire(4), .aFaire(5)])
        #expect(e.sousTitre(2) == "essai réussi")
        #expect(e.faitsClePapier.essai.avantFondation && !e.faitsClePapier.essai.chaine)
    }

    @Test("temps R en cours : l'étape 3 reste en cours, une barre par magasin, le pourcentage vient des compteurs")
    func tempsR() async throws {
        var faits = Faits.fondee
        faits["rech"] = ["perso": [1840, 2582], "infra": [668, 668], "serveur": [5, 5]]
        let t = BancAssistant(mes: faits, cleCreee: true)
        let e = try await etat(t)
        #expect(e.etapeCourante == 3 && e.etape(3).etat == .enCours)
        #expect(e.rond(3) == .enCours(3))
        #expect(e.faitsFondation.magasins.map(\.nom) == ["perso", "infra", "serveur"])
        #expect(e.faitsFondation.magasinsIncomplets == ["perso"])
        #expect(e.pourcentRechiffrement == 77, "\(String(describing: e.pourcentRechiffrement))")
        #expect(e.sousTitre(3) == "rechiffrement · 77 %")
        #expect(!e.sansChaine, "une chaîne adoptée : l'ouverture ne mène plus à l'assistant")
    }

    @Test("jamais 100 % tant qu'un magasin n'est pas fini : l'arrondi ne ment pas")
    func pourcentJamaisCent() async throws {
        var faits = Faits.fondee
        faits["rech"] = ["perso": [9999, 10000], "infra": [0, 0], "serveur": [0, 0]]
        let e = try await etat(BancAssistant(mes: faits, cleCreee: true))
        #expect(e.pourcentRechiffrement == 99)
    }

    @Test("chaîne fondée, temps R fini : l'étape 4 est en cours ; le dernier essai manque")
    func serveurAFaire() async throws {
        let t = BancAssistant(mes: Faits.fondee, cleCreee: true)
        let e = try await etat(t)
        #expect(e.etapeCourante == 4 && e.restantes == 2)
        #expect((1...5).map { e.rond($0) } == [.faite, .faite, .faite, .enCours(4), .aFaire(5)])
        #expect(e.sousTitre(3) == "ancre 7K2Q-…-H6WC")
        #expect(!e.faitsServeur.essai.chaine && !e.faitsServeur.accesAJour)
        await t.assistant.relire()
        #expect(t.assistant.besoinClePapier, "le dernier essai demande la clé papier, que l'app ne tient pas")
    }

    @Test("serveur absent, étape 4 : rond « en attente » (numéroté), hors ligne dit, les gestes d'hôte ne sont pas possibles")
    func serveurAbsent() async throws {
        let t = BancAssistant(mes: Faits.fondee, extra: ["hote_absent": true], cleCreee: true)
        let e = try await etat(t)
        #expect(e.etapeCourante == 4 && e.etape(4).etat == .attenteHote && e.horsLigne)
        #expect(e.rond(4) == .enAttente(4) && e.rond(5) == .aFaire(5))
        #expect(e.sousTitre(4) == "en attente du serveur")
        #expect(e.faitsServeur.synchroniseur == nil && e.faitsServeur.bundle == nil, "les faits d'hôte sont null (§ 8.2)")
        #expect(!e.gestePossible)
        await t.assistant.relire()
        #expect(t.assistant.horsLigne)
    }

    @Test("serveur absent à l'étape 1 : l'étape ne demande pas l'hôte, le geste reste possible")
    func etape1SansHote() async throws {
        let t = BancAssistant(extra: ["hote_absent": true])
        let e = try await etat(t)
        #expect(e.etapeCourante == 1 && e.horsLigne && e.gestePossible)
        await t.assistant.relire()
        #expect(!t.assistant.horsLigne, "hors ligne ne se dit que pour une étape qui demande le serveur")
    }

    @Test("étape 4 faite : l'étape 5 est en cours, sa file de demandes est lue")
    func inscriptionAFaire() async throws {
        var faits = Faits.fondee
        faits["essai"] = "chaine"; faits["sync"] = "a-jour"; faits["enrol"] = true; faits["bundle_porte"] = true; faits["bundle_frais"] = true
        let t = BancAssistant(mes: faits, cleCreee: true)
        let e = try await etat(t)
        #expect(e.etapeCourante == 5 && e.restantes == 1)
        #expect((1...5).map { e.rond($0) } == [.faite, .faite, .faite, .faite, .enCours(5)])
        #expect(e.sousTitre(4).hasPrefix("sauvegarde de "))
        #expect(e.faitsInscription.demandes?.map(\.nom) == ["iphone"], "seules les demandes valides")
        #expect(e.sousTitre(5) == "1 demande")
    }

    @Test("tout fait : plus d'étape courante, l'assistant n'est plus visible")
    func toutFait() async throws {
        var faits = Faits.fondee
        faits["essai"] = "chaine"; faits["sync"] = "a-jour"; faits["enrol"] = true; faits["bundle_porte"] = true
        faits["bundle_frais"] = true; faits["inscrits"] = ["iphone"]
        let t = BancAssistant(mes: faits, cleCreee: true)
        let e = try await etat(t)
        #expect(e.etapeCourante == nil && e.terminee && e.restantes == 0)
        #expect((1...5).allSatisfy { e.rond($0) == .faite })
        await t.assistant.relire()
        #expect(!t.assistant.visible && !t.assistant.menerALAssistant)
    }

    @Test("un refus de geste met le rond de CETTE étape en alerte ; il ne change ni l'étape courante ni les autres ronds")
    func rondAlerte() async throws {
        let e = try await etat(BancAssistant(mes: Faits.avantFondation, cleCreee: true))
        #expect(e.rond(3, bloquee: 3) == .bloquee(3))
        #expect(e.rond(2, bloquee: 3) == .faite, "une étape faite n'est jamais rebloquée")
        #expect(e.rond(4, bloquee: 3) == .aFaire(4))
        #expect(e.etapeCourante == 3)
    }

    // MARK: le contrat est strict sur ce qui décide

    /// L'`etat` de la doublure, en objet, pour le mutiler.
    func brut(_ t: BancAssistant) async throws -> [String: Any] {
        let r = await t.b.client.lanceur.executer(["mise-en-service", "etat"], borne: 30)
        #expect(r.code == .succes)
        return try #require(try JSONSerialization.jsonObject(with: r.sortie) as? [String: Any])
    }

    func lire(_ o: [String: Any]) throws -> Result<EtatMiseEnService, RefusEtat> {
        EtatMiseEnService.lire(try JSONSerialization.data(withJSONObject: o))
    }

    @Test("contrôle positif : l'état intact de la doublure se lit")
    func intactSeLit() async throws {
        let o = try await brut(BancAssistant(cleCreee: true))
        #expect((try? lire(o).get()) != nil)
    }

    @Test("format inconnu, étape manquante, hors ordre, étape courante incohérente, état ou nom inconnu : refusés, le champ nommé")
    func contratStrict() async throws {
        let base = try await brut(BancAssistant(cleCreee: true))
        func refus(_ modif: (inout [String: Any]) -> Void) throws -> String {
            var o = base
            modif(&o)
            guard case .failure(let r) = try lire(o) else { return "" }
            return r.motif
        }
        #expect(try refus { $0["format"] = 2 }.contains("format"))
        #expect(try refus { var e = $0["etapes"] as! [[String: Any]]; e.removeLast(); $0["etapes"] = e }.contains("au lieu de 5"))
        #expect(try refus { var e = $0["etapes"] as! [[String: Any]]; e.swapAt(0, 1); $0["etapes"] = e }.contains("ordre"))
        #expect(try refus { $0["etape_courante"] = 4 }.contains("etape_courante"))
        #expect(try refus { $0["etape_courante"] = NSNull() }.contains("etape_courante"), "tout n'est pas fait")
        #expect(try refus { var e = $0["etapes"] as! [[String: Any]]; e[0]["etat"] = "perdue"; $0["etapes"] = e }.contains("etat"))
        #expect(try refus { var e = $0["etapes"] as! [[String: Any]]; e[2]["nom"] = "autre"; $0["etapes"] = e }.contains("nom"))
        #expect(try refus { var e = $0["etapes"] as! [[String: Any]]; e[1]["faits"] = [String: Any](); $0["etapes"] = e }.contains("secours"),
                "des faits sans la forme du contrat")
        // Le motif nomme un champ ; il ne cite pas la donnée.
        let m = try refus { var e = $0["etapes"] as! [[String: Any]]; e[0]["faits"] = ["autorite": ["nom": 7]]; $0["etapes"] = e }
        #expect(!m.isEmpty && !m.contains("7"), "\(m)")
    }

    @Test("un `etat` hors contrat arrive à l'écran comme « hors contrat », jamais deviné")
    func horsContrat() async {
        let t = BancAssistant()
        #expect((try? await t.b.client.etatMiseEnService().get()) != nil, "contrôle positif : la forme du contrat se lit")
        t.scenario(["etat_casse": true])
        switch await t.b.client.etatMiseEnService() {
        case .success: Issue.record("un état hors contrat a été lu")
        case .failure(let e):
            if case .horsContrat(let m) = e { #expect(m.contains("forme inattendue"), "\(m)") } else { Issue.record("autre erreur : \(e)") }
        }
        // L'écran : une lecture en échec, jamais une étape devinée.
        await t.assistant.relire()
        if case .echec = t.assistant.lecture {} else { Issue.record("lecture : \(t.assistant.lecture)") }
        #expect(t.assistant.etat == nil && !t.assistant.visible)
    }
}

// MARK: - La clé papier

@Suite("Mise en service : la clé papier")
@MainActor
struct ClePapierTests {
    @Test("saisie : la forme d'une clé est acceptée (espaces autour retirés), la saisie est REMISE À VIDE")
    func saisieAcceptee() throws {
        let k = CleDeBanc.cle()
        var texte = "  \(k)\n"
        let cle = try ClePapier.saisir(&texte).get()
        #expect(texte.isEmpty, "le champ ne garde pas la clé")
        #expect(!cle.estEffacee)
    }

    @Test("saisie collée d'une note : insécables, invisibles, retour à la ligne ou texte autour ; la CLI reçoit la clé EXACTE")
    func saisieCollee() throws {
        let k = CleDeBanc.cle()
        let coupee = k.prefix(40) + "\n" + k.dropFirst(40)
        for c in ["\u{00A0}\(k)\u{200B}", "\u{FEFF}\(k)\u{2028}", "Secours : \(k)\n# public key: age1xyz", String(coupee)] {
            var texte = c
            let tube = try ClePapier.saisir(&texte).get().ouvrirTube().get()
            var octets = [UInt8](repeating: 0, count: 256)
            let n = read(tube.fd, &octets, octets.count)
            #expect(n >= 74)
            let recue = String(decoding: octets.prefix(max(0, n)), as: UTF8.self).trimmingCharacters(in: .newlines)
            #expect(recue == k, "la clé transmise diffère de la clé collée")
        }
        var doublee = k + k
        if case .success = ClePapier.saisir(&doublee) { Issue.record("une clé collée deux fois ne doit pas être coupée") }
    }

    @Test("saisie : forme refusée (longueur, préfixe, alphabet, minuscules), saisie vidée, le message ne cite JAMAIS la saisie")
    func saisieRefusee() {
        let bonne = CleDeBanc.cle()
        let cas = [String(bonne.dropLast()), bonne + "A", "AGE-SECRET-KEY-2" + bonne.dropFirst(16), bonne.lowercased(),
                   String(bonne.prefix(30)) + "B" + String(bonne.dropFirst(31)), "", "   "]
        for c in cas {
            var texte = c
            switch ClePapier.saisir(&texte) {
            case .success: Issue.record("acceptée à tort : longueur \(c.count)")
            case .failure(let refus):
                #expect(texte.isEmpty)
                let m = refus.description
                if c.count >= 12 { #expect(!m.contains(String(c.dropFirst(16).prefix(8))), "le refus cite la saisie : \(m)") }
            }
        }
    }

    @Test("effacement : à l'effacement la zone ENTIÈRE du tampon est à zéro ; après, plus de tube")
    func effacement() throws {
        let obs = ObservateurEffacement()
        var texte = CleDeBanc.cle()
        let cle = try ClePapier.saisir(&texte, observateurEffacement: obs.noter).get()
        #expect(obs.zones.isEmpty, "contrôle : rien n'est effacé tant qu'on s'en sert")
        cle.effacer()
        #expect(cle.estEffacee)
        #expect(obs.zones.count == 1 && obs.zones[0].toutAZero && obs.zones[0].taille >= ClePapier.longueur)
        if case .success = cle.ouvrirTube() { Issue.record("un tube a été ouvert depuis une clé effacée") }
    }

    @Test("libération sans effacement explicite : le tampon est effacé quand même")
    func effacementALaLiberation() throws {
        let obs = ObservateurEffacement()
        do {
            var texte = CleDeBanc.cle()
            _ = try ClePapier.saisir(&texte, observateurEffacement: obs.noter).get()
        }
        // L'effacement est idempotent : la libération de la clé puis celle du tampon peuvent l'observer deux fois.
        #expect(!obs.zones.isEmpty && obs.zones.allSatisfy { $0.toutAZero })
    }

    /// Un assistant prêt pour l'essai de l'étape 2 : clé du Mac faite, hôte joignable, réglages d'administration posés.
    func pret(extra: [String: Any] = [:]) async -> BancAssistant {
        let t = BancAssistant(mes: ["admin_pose": true], extra: extra, cleCreee: true)
        await t.assistant.relire()
        return t
    }

    @Test("le descripteur REÇOIT la clé (contrôle positif) ; elle n'est ni dans argv, ni dans l'environnement, ni sur l'entrée standard")
    func descripteurSeul() async throws {
        let t = await pret()
        let k = CleDeBanc.cle()
        var texte = k
        #expect(t.assistant.confierClePapier(&texte))
        await t.assistant.essayerClePapier()
        #expect(t.assistant.blocage == nil, "\(String(describing: t.assistant.blocage))")
        let appel = try #require(t.appels("cle-papier").last)
        // Contrôle positif : l'enfant a lu exactement les octets de la clé.
        let recu = try #require(appel["cle_papier"] as? [String: Any])
        #expect(recu["sha256"] as? String == Banc.sha256(Data(k.utf8)) && recu["longueur"] as? Int == 74)
        #expect(appel["fd_cle_papier_type"] as? String == "fifo")
        // Puis les négatifs, vus PAR l'enfant et par le journal de ce qui a été lancé.
        #expect(appel["cle_dans_argv"] as? Bool == false && appel["cle_dans_env"] as? Bool == false)
        let argv = try #require(appel["argv"] as? [String])
        #expect(argv == ["mise-en-service", "cle-papier", "--cle-papier-fd", "6"], "\(argv)")
        #expect(!argv.contains { $0.contains(k) })
        let cles = Set((appel["env_cles"] as? [String]) ?? []).subtracting(LanceurTests.ajoutsDuRelaisPython)
        #expect(cles == ["COFFRE_ETAT", "HOME", "LANG", "PATH"], "l'environnement est minimal")
        #expect(appel["stdin"] == nil, "la doublure n'a rien lu sur l'entrée standard : la clé n'y est pas")
        // Descripteurs ouverts chez l'enfant : 0, 1, 2 et 6 ; ni 3 (perso), ni 4, 5 (signature).
        #expect(Banc.fds(appel) == [0, 1, 2, 6], "\(Banc.fds(appel))")
    }

    @Test("la clé n'est ÉCRITE nulle part : aucun fichier de l'état (journal compris) ne la contient, avant comme après l'essai")
    func jamaisSurDisque() async throws {
        let t = await pret()
        let k = CleDeBanc.cle()
        var texte = k
        _ = t.assistant.confierClePapier(&texte)
        await t.assistant.essayerClePapier()
        #expect(t.assistant.etat?.faitsClePapier.secours.connue == true, "contrôle : l'essai a bien eu lieu")
        let octets = Data(k.utf8)
        #expect(t.contenuDuDisque().count > 3, "contrôle : il y a des fichiers à fouiller")
        #expect(!t.contenuDuDisque().contains { $0.range(of: octets) != nil }, "la clé papier est sur le disque")
        // Hors de l'état du banc aussi : le dossier temporaire (fichiers du premier niveau) et les préférences de l'app.
        let tmp = FileManager.default.temporaryDirectory
        let voisins = ((try? FileManager.default.contentsOfDirectory(at: tmp, includingPropertiesForKeys: [.fileSizeKey])) ?? [])
            .filter { ((try? $0.resourceValues(forKeys: [.fileSizeKey]).fileSize) ?? .max) < 1_000_000 }
            .compactMap { try? Data(contentsOf: $0) }
        #expect(!voisins.contains { $0.range(of: octets) != nil }, "la clé papier est dans le dossier temporaire")
        let prefs = UserDefaults.standard.dictionaryRepresentation().description
        #expect(!prefs.contains(k), "la clé papier est dans les préférences")
        // Ce qui s'affiche non plus : essai, blocage.
        let affiche = String(describing: t.assistant.essai) + (t.assistant.blocage?.motif ?? "")
        #expect(!affiche.contains(k))
    }

    @Test("la saisie est vidée dès le dépôt, la clé est gardée jusqu'à l'effacement, redemandée ensuite")
    func gardeEtRedemande() async throws {
        let t = await pret()
        var texte = CleDeBanc.cle()
        #expect(t.assistant.confierClePapier(&texte) && texte.isEmpty && t.assistant.clePapierGardee)
        t.assistant.effacerClePapier()
        #expect(!t.assistant.clePapierGardee && t.assistant.besoinClePapier, "à l'étape 2, sans clé, l'app la redemande")
        await t.assistant.essayerClePapier()
        #expect(t.appels("cle-papier").isEmpty && t.appels("admin").isEmpty, "sans clé, rien n'est lancé")
        #expect(t.assistant.blocage?.etape == 2)
    }

    @Test("une clé de forme fausse est refusée AVANT toute commande, et n'est pas gardée")
    func formeFausse() async {
        let t = await pret()
        var texte = "pas-une-cle-papier"
        #expect(!t.assistant.confierClePapier(&texte) && texte.isEmpty && !t.assistant.clePapierGardee)
        #expect(t.assistant.blocage?.etape == 2)
        #expect(t.gestes.isEmpty)
    }

    @Test("les réglages d'administration sont posés AVANT l'essai, une seule fois, d'après les faits")
    func adminAvantEssai() async throws {
        let t = BancAssistant(cleCreee: true)  // admin_pose = false
        await t.assistant.relire()
        var texte = CleDeBanc.cle()
        _ = t.assistant.confierClePapier(&texte)
        await t.assistant.essayerClePapier()
        #expect(t.gestes == ["admin", "cle-papier"], "\(t.gestes)")
        #expect(t.assistant.etat?.etapeCourante == 3)
    }

    @Test("clé refusée par la CLI (code 8) : effacée de la mémoire, le refus s'affiche sur l'étape sans citer la clé")
    func refusDeLaCle() async throws {
        let t = await pret(extra: ["cle_refusee": true])
        let k = CleDeBanc.cle()
        var texte = k
        _ = t.assistant.confierClePapier(&texte)
        await t.assistant.essayerClePapier()
        #expect(!t.assistant.clePapierGardee, "une clé mal tapée ne reste pas en mémoire")
        let b = try #require(t.assistant.blocage)
        #expect(b.etape == 2 && !b.motif.contains(k) && b.motif.contains("intégrité"), "\(b.motif)")
        #expect(t.assistant.rond(2) == .bloquee(2) && t.assistant.etat?.etapeCourante == 2)
    }

    @Test("serveur injoignable pendant l'essai (code 3) : la clé est GARDÉE, on peut relancer sans la retaper")
    func hoteCoupeEnRoute() async throws {
        let t = await pret(extra: ["mes_codes": ["cle-papier": 3]])
        var texte = CleDeBanc.cle()
        _ = t.assistant.confierClePapier(&texte)
        await t.assistant.essayerClePapier()
        #expect(t.assistant.clePapierGardee && t.assistant.blocage?.etape == 2)
        t.scenario([:])  // le serveur revient
        await t.assistant.essayerClePapier()
        #expect(t.assistant.blocage == nil && t.assistant.etat?.etapeCourante == 3)
    }
}

// MARK: - Le parcours, la reprise, le juge, l'hôte absent

@Suite("Mise en service : parcours, reprise, refus du juge, hôte absent")
@MainActor
struct ParcoursMiseEnServiceTests {
    func ouvrirEtLirePlan(_ t: BancAssistant) async throws {
        try await t.b.ouvrir()
        await t.assistant.relire()
        await t.assistant.preparerPlan()
        try #require(t.ecran.planChoisi != nil, "\(String(describing: t.assistant.blocage))")
        t.lirePlanPuisAttendre()
    }

    @Test("parcours complet : clé du Mac, clé papier, plan, fondation, serveur, inscription ; l'état seul dit où on en est")
    func parcours() async throws {
        let t = BancAssistant()
        try await t.b.ouvrir()
        await t.assistant.relire()
        #expect(t.assistant.etapeCourante == 1)

        await t.assistant.creerCleDuMac()
        #expect(t.rangement.creations == 1 && t.assistant.etapeCourante == 2 && t.assistant.blocage == nil)

        let k = CleDeBanc.cle()
        var texte = k
        _ = t.assistant.confierClePapier(&texte)
        await t.assistant.essayerClePapier()
        #expect(t.assistant.etapeCourante == 3, "\(String(describing: t.assistant.blocage))")
        #expect(t.assistant.essai?.essai.lignes.isEmpty == false)

        await t.assistant.preparerPlan()
        let choisi = try #require(t.ecran.planChoisi, "\(String(describing: t.assistant.blocage))")
        #expect(PlanPrepare.normaliser(t.assistant.plan?.ancre ?? "") == choisi.plan.ancre, "l'ancre de la CLI = celle de l'app")
        #expect(t.assistant.plan?.rechiffre == ["perso": 3, "infra": 40])
        #expect(choisi.plan.admet(t.signataire))
        t.lirePlanPuisAttendre()
        await t.assistant.fonder()
        #expect(t.assistant.blocage == nil && t.signataire.lots.count == 1, "\(String(describing: t.assistant.blocage))")
        #expect(t.assistant.etapeCourante == 4, "temps R fini : l'étape 4")
        #expect(t.ecran.planChoisi == nil && t.assistant.plan == nil)

        await t.assistant.lireABlanc()
        let blanc = try #require(t.assistant.aBlanc)
        #expect(blanc.acces.last?.nom == "enrolement" && blanc.acces.last?.op == "+" && blanc.changements)
        #expect(blanc.lignes.contains { $0.op == "+" && $0.texte.contains("coffre-enrolement") })
        #expect(t.assistant.besoinClePapier == false, "la clé de l'étape 2 est encore tenue : pas de ressaisie")
        await t.assistant.appliquerServeur()
        #expect(t.assistant.blocage == nil, "\(String(describing: t.assistant.blocage))")
        #expect(t.assistant.etapeCourante == 5)
        #expect(!t.assistant.clePapierGardee, "gardée jusqu'au dernier essai de l'étape 4, puis effacée")
        #expect(t.gestes == ["admin", "cle-papier", "plan", "serveur a-blanc", "serveur migrer", "serveur enrolement",
                             "serveur bundle", "cle-papier"], "\(t.gestes)")
        // Deux essais, DEUX tubes : la même clé, des octets identiques des deux côtés.
        let essais = t.appels("cle-papier")
        let empreintes = essais.compactMap { ($0["cle_papier"] as? [String: Any])?["sha256"] as? String }
        #expect(empreintes == [Banc.sha256(Data(k.utf8)), Banc.sha256(Data(k.utf8))])

        await t.ecran.rafraichir()
        t.ecran.observer(affichees: Set(t.ecran.demandes.filter(\.valide).map(\.id)), premierPlan: true)
        t.b.horloge.avancer(de: 3.1, declencher: false)
        await t.assistant.approuver(String(repeating: "a", count: 16))
        #expect(t.assistant.blocage == nil, "\(String(describing: t.assistant.blocage))")
        #expect(t.assistant.etat?.terminee == true && !t.assistant.visible)
    }

    @Test("reprise : une app neuve relit `etat` et retombe sur la même étape, sans journal ; la clé papier est redemandée")
    func reprise() async throws {
        let t = BancAssistant()
        try await t.b.ouvrir()
        await t.assistant.relire()
        await t.assistant.creerCleDuMac()
        var texte = CleDeBanc.cle()
        _ = t.assistant.confierClePapier(&texte)
        await t.assistant.essayerClePapier()
        #expect(t.assistant.etapeCourante == 3)
        // « L'app se ferme » : un assistant et un écran neufs sur le MÊME état de disque.
        let ecran2 = EcranAppareils(client: t.b.client, rangement: t.rangement, horloge: t.b.horloge)
        let neuf = AssistantMiseEnService(client: t.b.client, appareils: ecran2)
        #expect(neuf.etat == nil && neuf.lecture == .inconnue)
        await neuf.relire()
        #expect(neuf.etapeCourante == 3 && neuf.etat == t.assistant.etat)
        #expect((1...5).map { neuf.rond($0) } == (1...5).map { t.assistant.rond($0) })
        #expect(!neuf.clePapierGardee, "la clé papier ne survit pas à l'app")
    }

    @Test("reprise du temps R : fonder sans rechiffrer laisse l'étape 3 en cours ; reprendre l'achève, un magasin après l'autre")
    func repriseTempsR() async throws {
        let t = BancAssistant(mes: Faits.avantFondation, cleCreee: true)
        try await ouvrirEtLirePlan(t)
        await t.assistant.fonder(rechiffrer: false)
        #expect(t.assistant.blocage == nil, "\(String(describing: t.assistant.blocage))")
        #expect(t.assistant.etapeCourante == 3 && t.assistant.etat?.faitsFondation.chaine.adoptee == true)
        #expect(t.assistant.etat?.faitsFondation.magasinsIncomplets == ["perso", "infra", "serveur"])
        #expect(t.assistant.etat?.pourcentRechiffrement == 0)
        // Une app neuve, coffre verrouillé : « reprendre » ne lance rien et le dit.
        t.b.session.verrouiller(.bouton)
        await t.assistant.reprendreRechiffrement()
        #expect(t.rechiffrements.isEmpty)
        #expect(t.assistant.blocage?.motif.contains("Déverrouille") == true)
        try await t.b.ouvrir()
        await t.assistant.reprendreRechiffrement()
        #expect(t.assistant.blocage == nil)
        #expect(t.magasinsRechiffres == ["perso", "infra", "serveur"])
        #expect(t.assistant.etapeCourante == 4)
    }

    @Test("adoption : la fondation a publié et l'app est morte avant l'adoption ; l'ancre à adopter est celle du PLAN lu par l'app")
    func adoptionApresCoupure() async throws {
        let t = BancAssistant(mes: Faits.avantFondation, cleCreee: true)
        try await t.b.ouvrir()
        await t.assistant.relire()
        await t.assistant.preparerPlan()
        let plan = try #require(t.ecran.planChoisi?.plan)
        // La coupure : le dépôt est fondé, le Mac n'a pas adopté.
        var faits = Faits.avantFondation
        faits["depot_fonde"] = true
        faits["plan"] = true
        try JSONSerialization.data(withJSONObject: faits).write(to: t.b.etat.appendingPathComponent("mes-faits.json"))
        await t.assistant.relire()
        let f = try #require(t.assistant.etat?.faitsFondation)
        #expect(f.chaine.ancreAAdopter.map(PlanPrepare.normaliser) == plan.ancre && !f.chaine.adoptee)
        await t.assistant.adopterLaChaine()
        #expect(t.assistant.blocage == nil, "\(String(describing: t.assistant.blocage))")
        #expect(t.assistant.etat?.faitsFondation.chaine.adoptee == true && t.assistant.etapeCourante == 4)
    }

    @Test("plan : si la CLI annonce une autre ancre que celle que l'app calcule, rien n'est montré à signer")
    func ancreDifferente() async throws {
        let t = BancAssistant(mes: Faits.avantFondation, extra: ["ancre_fausse": true], cleCreee: true)
        try await t.b.ouvrir()
        await t.assistant.relire()
        await t.assistant.preparerPlan()
        #expect(t.ecran.planChoisi == nil && t.assistant.plan == nil)
        #expect(t.assistant.blocage?.etape == 3 && t.assistant.blocage?.motif.contains("ancre") == true)
        // Contrôle positif : la même chose sans le défaut.
        t.scenario([:])
        await t.assistant.preparerPlan()
        #expect(t.ecran.planChoisi != nil && t.assistant.blocage == nil)
    }

    @Test("refus du juge : la fondation s'arrête AVANT l'invite, rien n'est signé ni rechiffré, le rond passe en alerte ; la même demande non falsifiée passe")
    func refusDuJuge() async throws {
        for falsifier in ["capacite_changee", "appareil_en_plus", "ancre", "magasin_en_plus"] {
            let t = BancAssistant(mes: Faits.avantFondation, extra: ["falsifier": falsifier], cleCreee: true)
            try await ouvrirEtLirePlan(t)
            await t.assistant.fonder()
            let b = try #require(t.assistant.blocage, "\(falsifier) : aucun refus")
            #expect(b.etape == 3 && !b.motif.isEmpty, "\(falsifier) : \(b.motif)")
            #expect(!b.motif.contains("ssh-") && !b.motif.contains("age1"), "le motif nomme un champ, jamais une valeur : \(b.motif)")
            #expect(t.signataire.lots.isEmpty && t.signataire.raisons.isEmpty, "\(falsifier) : une invite est partie")
            #expect(t.rechiffrements.isEmpty)
            #expect(t.assistant.rond(3) == .bloquee(3) && t.assistant.etapeCourante == 3)
            #expect(t.assistant.etat?.faitsFondation.chaine.adoptee == false && t.assistant.etat?.faitsFondation.chaine.depotFonde == false,
                    "rien n'a été publié")
        }
        // Contrôle positif : sans falsification, la même chaîne de gestes aboutit.
        let t = BancAssistant(mes: Faits.avantFondation, cleCreee: true)
        try await ouvrirEtLirePlan(t)
        await t.assistant.fonder()
        #expect(t.assistant.blocage == nil && t.signataire.lots.count == 1 && t.assistant.etapeCourante == 4)
    }

    @Test("garde des 3 s : avant 3 s au premier plan, « Fonder » est refusé et AUCUNE CLI de fondation n'est lancée")
    func gardeDesTroisSecondes() async throws {
        let t = BancAssistant(mes: Faits.avantFondation, cleCreee: true)
        try await t.b.ouvrir()
        await t.assistant.relire()
        await t.assistant.preparerPlan()
        t.lirePlanPuisAttendre(vue: 2.9)
        await t.assistant.fonder()
        #expect(t.assistant.blocage?.motif.contains("3 secondes") == true)
        let fondations = t.b.journal.filter { ($0["argv"] as? [String])?.contains("fonder") == true }
        #expect(fondations.isEmpty)
        t.b.horloge.avancer(de: 0.2, declencher: false)
        await t.assistant.fonder()
        #expect(t.assistant.blocage == nil && t.assistant.etapeCourante == 4)
    }

    @Test("serveur absent : l'étape attend, AUCUN geste d'hôte n'est lancé ; au retour du serveur, la relecture la reprend seule")
    func horsLigne() async throws {
        let t = BancAssistant(mes: Faits.fondee, extra: ["hote_absent": true], cleCreee: true)
        try await t.b.ouvrir()
        await t.assistant.relire()
        #expect(t.assistant.horsLigne && t.assistant.etapeCourante == 4 && t.assistant.rond(4) == .enAttente(4))
        var texte = CleDeBanc.cle()
        _ = t.assistant.confierClePapier(&texte)
        await t.assistant.lireABlanc()
        await t.assistant.appliquerServeur()
        await t.assistant.essayerClePapier()
        await t.assistant.approuver("x")
        #expect(t.gestes.isEmpty, "des commandes sont parties vers un hôte absent : \(t.gestes)")
        #expect(t.assistant.aBlanc == nil && t.assistant.blocage == nil, "attendre n'est pas un échec")

        t.scenario([:])  // le serveur revient
        await t.assistant.relire()
        #expect(!t.assistant.horsLigne && t.assistant.etat?.etape(4).etat == .aFaire)
        #expect(t.assistant.rond(4) == .enCours(4))
        await t.assistant.lireABlanc()
        #expect(t.assistant.aBlanc != nil && t.gestes == ["serveur a-blanc"], "\(t.gestes)")
    }

    @Test("serveur : « Appliquer » ne part pas sans passage à blanc lu, ni sans la clé papier du dernier essai")
    func appliquerSesGardes() async throws {
        let t = BancAssistant(mes: Faits.fondee, cleCreee: true)
        await t.assistant.relire()
        await t.assistant.appliquerServeur()
        #expect(t.assistant.blocage?.motif.contains("passage à blanc") == true)
        await t.assistant.lireABlanc()
        await t.assistant.appliquerServeur()
        #expect(t.assistant.blocage?.motif.contains("clé papier") == true, "le dernier essai en a besoin : rien n'est écrit")
        #expect(t.gestes == ["admin"] || t.gestes.allSatisfy { $0 == "admin" || $0 == "serveur a-blanc" }, "\(t.gestes)")
        #expect(!t.gestes.contains("serveur migrer") && !t.gestes.contains("serveur enrolement"))
    }

    @Test("inscription : « Refuser » écarte la demande de l'écran sans lancer de commande")
    func refuserEcarte() async throws {
        let t = BancAssistant(mes: Faits.fondee, cleCreee: true)
        await t.assistant.relire()
        let avant = t.b.journal.count
        t.assistant.ecarter(String(repeating: "a", count: 16))
        #expect(t.assistant.ecartees == [String(repeating: "a", count: 16)] && t.b.journal.count == avant)
    }

    @Test("un geste refusé par la CLI (code 2, 7…) : rond en alerte sur l'étape, motif de la CLI sans valeur ; le geste suivant le lève")
    func refusDeLaCli() async throws {
        let t = BancAssistant(mes: Faits.avantFondation, extra: ["mes_codes": ["plan": 2]], cleCreee: true)
        try await t.b.ouvrir()
        await t.assistant.relire()
        await t.assistant.preparerPlan()
        #expect(t.assistant.blocage?.etape == 3 && t.assistant.rond(3) == .bloquee(3))
        #expect(t.ecran.planChoisi == nil)
        t.scenario([:])
        await t.assistant.preparerPlan()
        #expect(t.assistant.blocage == nil && t.assistant.rond(3) == .enCours(3) && t.ecran.planChoisi != nil)
    }
}

// MARK: - La bascule de l'identité du Mac

@Suite("Mise en service : la bascule de l'identité age du Mac")
@MainActor
struct BasculeTests {
    /// Étape 4 faite : l'étape 5 est en cours et le temps R d'infra et de serveur est fini.
    static func faitsEtape5(_ en_plus: [String: Any] = [:]) -> [String: Any] {
        var f = Faits.fondee
        f["essai"] = "chaine"; f["sync"] = "a-jour"; f["enrol"] = true; f["bundle_porte"] = true; f["bundle_frais"] = true
        f.merge(en_plus) { $1 }
        return f
    }

    @Test("le fait vient de `etat` : possible, ni basculée ni retour (contrôle positif) ; ensuite basculée, retour possible")
    func faitDeduit() async throws {
        let t = BancAssistant(mes: Self.faitsEtape5(), cleCreee: true)
        await t.assistant.relire()
        #expect(t.assistant.etapeCourante == 5)
        let avant = try #require(t.assistant.identiteDuMac)
        #expect(avant.possible && !avant.basculee && !avant.retourPossible && !avant.anciennePresente)
        let t2 = BancAssistant(mes: Self.faitsEtape5(["basculee": true]), cleCreee: true)
        await t2.assistant.relire()
        let apres = try #require(t2.assistant.identiteDuMac)
        #expect(apres.basculee && !apres.possible && apres.retourPossible && apres.anciennePresente)
    }

    @Test("négatif : temps R d'infra pas fini = pas possible, et l'assistant ne lance RIEN")
    func tempsRPasFini() async throws {
        var faits = Faits.fondee
        faits["rech"] = ["perso": [3, 3], "infra": [10, 40], "serveur": [5, 5]]
        let t = BancAssistant(mes: faits, cleCreee: true)
        await t.assistant.relire()
        #expect(t.assistant.etapeCourante == 3 && t.assistant.identiteDuMac?.possible == false)
        await t.assistant.basculer()
        #expect(t.gestes.isEmpty && t.assistant.blocage == nil)
    }

    @Test("négatif : tant que l'étape 4 n'est pas faite, le geste ne part pas, même si la CLI dit « possible »")
    func etape4PasFaite() async throws {
        let t = BancAssistant(mes: Faits.fondee, cleCreee: true)  // essai « avant » : l'étape 4 reste à faire
        await t.assistant.relire()
        #expect(t.assistant.etapeCourante == 4 && t.assistant.identiteDuMac?.possible == true)
        await t.assistant.basculer()
        #expect(t.gestes.isEmpty)
    }

    @Test("basculer : UN geste, la preuve avant est celle de la CLI, aucune signature ni invite, le fait suit `etat`")
    func basculer() async throws {
        let t = BancAssistant(mes: Self.faitsEtape5(), cleCreee: true)
        await t.assistant.relire()
        await t.assistant.basculer()
        #expect(t.gestes == ["bascule"], "\(t.gestes)")
        #expect(t.assistant.blocage == nil)
        let r = try #require(t.assistant.derniereBascule)
        #expect(r.bascule == "faite" && r.preuveAvant?.secretAge == true && r.preuveAvant?.entree == "infra/0a1b2c3d")
        #expect(r.preuveApres?.secretAge == true)
        #expect(t.signataire.raisons.isEmpty && t.signataire.lots.isEmpty, "une invite de plus que la CLI n'exige")
        let i = try #require(t.assistant.identiteDuMac)
        #expect(i.basculee && !i.possible && i.retourPossible)
        #expect(t.assistant.etapeCourante == 5, "la bascule ne fait pas avancer les étapes : elle n'en est pas une")
        // Idempotent : déjà basculé, un second appel ne relance rien.
        await t.assistant.basculer()
        #expect(t.gestes == ["bascule"])
    }

    @Test("retour arrière : proposé tant que l'ancienne identité existe, rétablit l'état ; refusé une fois l'ancien Portable révoqué")
    func retour() async throws {
        let t = BancAssistant(mes: Self.faitsEtape5(["basculee": true]), cleCreee: true)
        await t.assistant.relire()
        await t.assistant.retourDeBascule()
        #expect(t.gestes == ["bascule"] && t.appels("bascule").first.flatMap { ($0["argv"] as? [String])?.contains("--retour") } == true)
        #expect(t.assistant.derniereBascule?.bascule == "retour" && t.assistant.blocage == nil)
        let i = try #require(t.assistant.identiteDuMac)
        #expect(!i.basculee && i.possible && !i.retourPossible)
        // Négatif : l'ancienne identité n'est plus destinataire d'infra, rien ne part.
        let r = BancAssistant(mes: Self.faitsEtape5(["basculee": true, "ancienne_revoquee": true]), cleCreee: true)
        await r.assistant.relire()
        #expect(r.assistant.identiteDuMac?.retourPossible == false)
        await r.assistant.retourDeBascule()
        #expect(r.gestes.isEmpty)
    }

    @Test("reprise : une app neuve relit `etat` et retrouve le fait ; elle ne refait pas la bascule, elle propose toujours le retour")
    func reprise() async throws {
        let t = BancAssistant(mes: Self.faitsEtape5(), cleCreee: true)
        await t.assistant.relire()
        await t.assistant.basculer()
        let ecran2 = EcranAppareils(client: t.b.client, rangement: t.rangement, horloge: t.b.horloge)
        let neuf = AssistantMiseEnService(client: t.b.client, appareils: ecran2)
        await neuf.relire()
        #expect(neuf.identiteDuMac?.basculee == true && neuf.identiteDuMac?.retourPossible == true)
        #expect(neuf.derniereBascule == nil, "aucun journal côté app : la preuve d'avant n'est pas gardée")
        await neuf.basculer()
        #expect(t.gestes == ["bascule"], "une bascule déjà faite ne repart pas : \(t.gestes)")
    }

    @Test("refus de la CLI : rond en alerte sur l'étape 5, rien n'a bougé ; le geste suivant lève le refus")
    func refusDeLaCli() async throws {
        let t = BancAssistant(mes: Self.faitsEtape5(), extra: ["mes_codes": ["bascule": 8]], cleCreee: true)
        await t.assistant.relire()
        await t.assistant.basculer()
        #expect(t.assistant.blocage?.etape == 5 && t.assistant.rond(5) == .bloquee(5))
        #expect(t.assistant.identiteDuMac?.basculee == false && t.assistant.derniereBascule == nil)
        t.scenario([:])
        await t.assistant.basculer()
        #expect(t.assistant.blocage == nil && t.assistant.identiteDuMac?.basculee == true)
    }
}
