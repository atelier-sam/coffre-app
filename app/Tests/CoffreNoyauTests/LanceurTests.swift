// Le lanceur : ce que l'enfant reçoit (descripteurs, environnement, argv, entrée standard), ce que
// ses codes deviennent, et la borne de temps. Tout est lu dans le JOURNAL de la doublure — ce que
// l'enfant a réellement vu, pas ce que le parent croit avoir fait.

import Darwin
import Foundation
import Testing
@testable import CoffreNoyau

@Suite("Lanceur de la CLI")
struct LanceurTests {
    @Test("commande pro : 0, 1, 2 seulement — le 3 n'existe pas chez l'enfant, pas d'option de session")
    func proSansDescripteur3() async throws {
        let etat = Banc.etatTemporaire()
        let r = await Banc.lanceur(etat: etat).executer(["logins", "--target", "pro"], borne: 30)
        #expect(r.code == .succes)
        let appel = try #require(Banc.journal(etat).last)
        #expect(Banc.fds(appel) == [0, 1, 2])
        #expect((appel["argv"] as? [String]) == ["logins", "--target", "pro"])
    }

    /// Ce que le RELAIS `/usr/bin/python3` (xcrun) ajoute lui-même avant d'exécuter l'interpréteur de
    /// Xcode — mesuré avec `env -i … /usr/bin/python3 -I -c 'print(sorted(os.environ))'`. Ce ne sont
    /// pas des variables de l'application (des chemins du SDK et l'encodage de CoreFoundation).
    static let ajoutsDuRelaisPython: Set<String> = ["CPATH", "LIBRARY_PATH", "MANPATH", "SDKROOT", "__CF_USER_TEXT_ENCODING"]

    @Test("environnement ENTIER fourni : HOME, PATH=/usr/bin:/bin, LANG (+ l'état du banc), python -I ; rien de l'app")
    func environnementMinimal() async throws {
        // Une variable de l'APPLICATION (du processus de banc) : elle ne doit jamais arriver chez l'enfant.
        setenv("COFFRE_BANC_SENTINELLE", "ne-doit-pas-passer", 1)
        let etat = Banc.etatTemporaire()
        _ = await Banc.lanceur(etat: etat).executer(["logins", "--target", "pro"], borne: 30)
        let appel = try #require(Banc.journal(etat).last)
        let cles = Set((appel["env_cles"] as? [String]) ?? [])
        #expect(!cles.contains("COFFRE_BANC_SENTINELLE"), "l'environnement de l'application a fui chez l'enfant")
        #expect(cles.subtracting(Self.ajoutsDuRelaisPython) == ["COFFRE_ETAT", "HOME", "LANG", "PATH"])
        let env = try #require(appel["env"] as? [String: String])
        #expect(env["PATH"] == "/usr/bin:/bin")
        #expect(appel["isole"] as? Int == 1, "l'interpréteur doit tourner en mode isolé (-I)")
    }

    @Test("la configuration de production ne passe QUE HOME, PATH, LANG et la demande de suivi, et vise la CLI du paquet")
    func configurationPaquet() {
        let faux = Bundle(path: "/tmp/Coffre-inexistant.app") ?? Bundle.main
        let c = ConfigurationCLI.paquet(faux)
        #expect(c.interpreteur == "/usr/bin/python3")
        #expect(c.script.hasSuffix("/Contents/Resources/coffre/cli/coffre") || c.script.hasSuffix("/coffre/cli/coffre"))
        #expect(Set(c.environnement.keys) == ["HOME", "PATH", "LANG", "COFFRE_PROGRESSION"])
        #expect(c.environnement["COFFRE_PROGRESSION"] == "1", "une constante (suivi du rechiffrement), rien d'hérité")
        #expect(c.environnement["PATH"] == "/usr/bin:/bin")
        #expect(ConfigurationCLI.environnementMinimal(environnementApp: [:])["LANG"] == "fr_FR.UTF-8")
        #expect(ConfigurationCLI.environnementMinimal(environnementApp: ["LANG": "en_GB.UTF-8"])["LANG"] == "en_GB.UTF-8")
        let argv = LanceurCLI(configuration: c).argv(["logins"], fd3: .aucun)
        #expect(Array(argv.prefix(3)) == ["/usr/bin/python3", "-I", c.script])
    }

    @Test("chaque code de sortie est typé, un code inconnu n'est jamais assimilé", arguments: [
        (Int32(1), CodeSortie.absent), (2, .usage), (3, .connexion), (5, .inconnue), (6, .conflit),
        (7, .refuse), (8, .integrite), (9, .sessionPerimee), (4, .autre(4)), (42, .autre(42)),
    ])
    func codesTypes(brut: Int32, attendu: CodeSortie) async {
        let etat = Banc.etatTemporaire()
        Banc.scenario(etat, ["codes": ["logins": brut]])
        let r = await Banc.lanceur(etat: etat).executer(["logins", "--target", "pro"], borne: 30)
        #expect(r.issue == .termine(attendu))
        #expect(CodeSortie(brut: brut) == attendu && attendu.brut == brut)
        #expect(r.messageErreur.contains("code \(brut)"))
    }

    @Test("borne de temps : l'enfant est ARRÊTÉ, pas abandonné")
    func borneDeTemps() async throws {
        let etat = Banc.etatTemporaire()
        Banc.scenario(etat, ["attente": ["logins": 30]])
        let debut = Date()
        // 5 s, pas 1 : la doublure doit avoir DÉMARRÉ (et noté son pid) avant d'être arrêtée. Mesuré le
        // 2026-09-28 : sous charge (deux suites en parallèle), le démarrage de python3 par le relais xcrun
        // dépasse 1 s — le banc échouait 8 fois sur 8 sur `debuts` vide, sans rien dire de la borne.
        let r = await Banc.lanceur(etat: etat).executer(["logins", "--target", "pro"], borne: 5)
        #expect(r.issue == .delaiDepasse)
        #expect(Date().timeIntervalSince(debut) < 20)
        let pid = try #require(Banc.debuts(etat).last?["pid"] as? Int)
        #expect(kill(pid_t(pid), 0) == -1 && errno == ESRCH, "le processus de la doublure vit encore")
        #expect(Banc.journal(etat).isEmpty, "l'enfant n'a pas pu finir : il a été tué")
    }

    @Test("supprimer est une écriture de l'utilisateur (revue AVAL R8) : --par-moi sans session, la session sinon")
    @MainActor
    func supprimerPorteLaPreuveDuProprietaire() async throws {
        let b = BancSession()
        let id = String(repeating: "c3", count: 16)
        let sans = await b.client.supprimer(.pro, id: id)
        #expect((try? sans.get()) != nil)
        try await b.ouvrir()
        let avec = await b.client.supprimer(.pro, id: id)
        #expect((try? avec.get()) != nil)
        let appels = b.journal.filter { ($0["commande"] as? String) == "delete" }
        #expect(appels.count == 2)
        let argvSans = try #require(appels.first?["argv"] as? [String])
        let argvAvec = try #require(appels.last?["argv"] as? [String])
        #expect(argvSans.contains("--par-moi"), "sans session, la CLI exige --auteur/--motif ou la preuve de l'utilisateur")
        #expect(!argvAvec.contains("--par-moi"), "la session prouve déjà l'utilisateur : pas d'invite en plus")
    }

    @Test("une valeur passe par l'entrée standard, jamais en argument")
    @MainActor
    func valeurJamaisEnArgument() async throws {
        let b = BancSession()
        let secret = "VALEUR-SECRETE-BANC-\(UUID().uuidString)"
        let pro = await b.client.modifier(.pro, id: String(repeating: "f6", count: 16), champs: ["value": secret])
        #expect((try? pro.get())?.deplace == false)
        let ajout = await b.client.ajouterSecret(service: "banc", champ: "jeton", valeur: secret, force: false)
        #expect((try? ajout.get()) != nil)
        try await b.ouvrir()
        let site = await b.client.ajouterSite(url: "https://site.exemple", identifiant: "alice", motDePasse: secret,
                                              note: "note du banc")
        #expect((try? site.get()) != nil)
        let perso = await b.client.modifier(.perso, id: String(repeating: "a1", count: 16),
                                            champs: ["password": secret, "username": "sam2"])
        #expect((try? perso.get())?.deplace == true, "changer l'identifiant d'un site le DÉPLACE")

        let ecritures = b.journal.filter { ["set", "add", "site-add"].contains($0["commande"] as? String ?? "") }
        #expect(ecritures.count == 4)
        for appel in ecritures {
            let argv = try #require(appel["argv"] as? [String])
            #expect(!argv.contains { $0.contains(secret) }, "valeur dans argv : \(appel["commande"] ?? "?")")
            let stdin = try #require(appel["stdin"] as? [String: Any], "rien reçu sur l'entrée standard")
            #expect((stdin["longueur"] as? Int ?? 0) > 0)
        }
        // L'empreinte reçue est celle de CE QUI A ÉTÉ ENVOYÉ, pas seulement « quelque chose ».
        let add = try #require(ecritures.first { $0["commande"] as? String == "add" })
        #expect((add["stdin"] as? [String: Any])?["sha256"] as? String == Banc.sha256(Data(secret.utf8)))
        let setPerso = try #require(ecritures.last { $0["commande"] as? String == "set" })
        #expect((setPerso["cles_champs"] as? [String]) == ["password", "username"], "tous les champs en UN appel")
    }

    @Test("reveal : seul le dernier « \\n » est retiré")
    @MainActor
    func revelerRetireUnSeulSautDeLigne() async throws {
        let b = BancSession()
        let v = try await b.client.reveler(.pro, id: String(repeating: "f6", count: 16)).get()
        #expect(v == "valeur-de-test-f6f6f6")
    }

    @Test("les formes JSON de la CLI se décodent (logins, history, reconcile)")
    @MainActor
    func formesJSON() async throws {
        let b = BancSession()
        let pro = try await b.client.logins(.pro).get()
        #expect(pro.map(\.name) == ["gitea / admin", "ovh / api_key"])
        let h = try await b.client.historique(.pro, id: pro[0].id).get()
        #expect(h.count == 2 && h[0].old.isEmpty && h[0].field == "password")
        try await b.ouvrir()
        let perso = try await b.client.logins(.perso).get()
        #expect(perso.count == 5)
        #expect(perso.contains { $0.updatedAt == nil }, "updated_at peut être null")
        let audit = await b.client.auditChrome(profil: "Default")
        #expect(audit.ok && audit.counts?.identical == 41)
        let manquants = try #require(audit.onlyChrome)
        let range = try await b.client.importerDeChrome(profil: "Default", manquants).get()
        #expect(range.importes == 3 && range.refuses.isEmpty)
    }
}
