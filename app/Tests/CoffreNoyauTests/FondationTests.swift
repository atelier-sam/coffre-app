// Le geste « Fonder la chaîne » (P7c, PLAN § 9.11) : le plan que l'utilisateur voit, l'ancre que l'app calcule elle-même, et le
// juge `fondation` qui refuse AVANT l'invite de l'autorité toute demande dont l'objet signé n'est pas ce plan.
//
// Chaque refus a son contrôle positif : la MÊME altération passe quand le plan montré la porte. Ce qui est éprouvé est donc
// l'écart entre ce qui est montré et ce qui est signé, jamais la valeur altérée elle-même.

import CryptoKit
import Foundation
import Testing
@testable import CoffreNoyau

/// Des plans et des demandes de fondation fabriqués comme `fondation.lire_plan` et `approbation.faire_signer`.
enum FabriqueFondation {
    static let cleMac = "ecdsa-sha2-nistp256 AAAAE2VjZHNhLXNoYTItbmlzdHAyNTYAAAAIbmlzdHAyNTYAAABBBBANCRE"
    static let cleSecours = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIBALGnJe+9U9b5ZAYPwy5IynihfPG7Uo2ARMR0hUzrra"
    static let ageNeuf = "age1" + String(repeating: "n", count: 58)
    static let agePartage = "age1" + String(repeating: "p", count: 58)

    /// Les appareils du plan de P6 (ceremonie-p6 § 2.1) : `mac-mini` avec l'âge neuf et le jeu complet, l'ancien
    /// `portable` avec l'âge partagé et `lire:infra` seul.
    static func appareils(ageMac: String = ageNeuf, capsMac: [String] = Capacites.accordees) -> [String: [String: Any]] {
        ["mac-mini": ["ssh": "ssh-ed25519 AAAAMACMINI", "age": ageMac, "capacites": capsMac, "actif": true],
         "portable": ["ssh": "ssh-ed25519 AAAAPORTABLE", "age": agePartage, "capacites": ["lire:infra"], "actif": true]]
    }

    static func autorites(cleMac: String = cleMac, inverse: Bool = false) -> [[String: Any]] {
        let l: [[String: Any]] = [["nom": "mac-se", "cle": cleMac, "portee": "*"],
                                  ["nom": "secours", "cle": cleSecours, "portee": ["remplacer-autorite", "reprise"]]]
        return inverse ? l.reversed() : l
    }

    static func planJSON(autorites: [[String: Any]] = autorites(), appareils: [String: [String: Any]] = appareils()) -> Data {
        try! JSONSerialization.data(withJSONObject: ["format": 1, "autorites": autorites, "appareils": appareils])
    }

    static func plan(autorites: [[String: Any]] = autorites(), appareils: [String: [String: Any]] = appareils()) -> PlanFondation {
        try! PlanFondation.lire(planJSON(autorites: autorites, appareils: appareils)).get()
    }

    /// La ligne que la CLI écrirait pour `plan`, avec au choix : d'autres appareils au registre, d'autres octets
    /// d'autorités, d'autres magasins signés ou annoncés, un autre geste.
    static func ligne(_ plan: PlanFondation, registre: [String: [String: Any]]? = nil, autorites: Data? = nil,
                      lienAutorites: String? = nil, lienRegistre: String? = nil,
                      signes: [String] = ["infra", "perso"], annonces: [String]? = nil,
                      operation: String = "fondation", n: Int = 1, version: Int = 1) -> Data {
        let fiches: [String: Any] = registre ?? Dictionary(uniqueKeysWithValues: plan.appareils.map {
            ($0.nom, ["ssh": $0.ssh, "age": $0.age, "capacites": $0.capacites, "actif": $0.actif] as [String: Any])
        })
        let octetsRegistre = FabriqueDemande.canon(["format": 1, "version": version, "precedent": NSNull(), "appareils": fiches])
        let aut = autorites ?? plan.octetsAutorites
        let transition = FabriqueDemande.canon([
            "format": 2, "n": n, "type": "ajout", "precedent": NSNull(),
            "avant": ["blobs": [String: String](), "autorites": NSNull(), "registre": NSNull(), "site": NSNull()],
            "apres": ["blobs": [String: String](), "autorites": lienAutorites ?? DemandeSignature.empreinteBlob(aut),
                      "registre": lienRegistre ?? DemandeSignature.empreinteBlob(octetsRegistre),
                      "site": String(repeating: "5", count: 40)],
            "rechiffrement": Dictionary(uniqueKeysWithValues: signes.map { ($0, String(repeating: "6", count: 40)) }),
            "autorites_b64": aut.base64EncodedString()])
        var aSigner: [[String: Any]] = []
        for (nom, espace, octets) in [("registre", "coffre-registre", octetsRegistre), ("transition", "coffre-transition", transition)] {
            aSigner.append(["nom": nom, "espace": espace, "octets_b64": octets.base64EncodedString(),
                            "donnee_b64": DemandeSignature.donneeSSHSIG(espace: espace, message: octets).base64EncodedString()])
        }
        let d: [String: Any] = ["format": 1, "operation": operation, "libelle": "banc", "nom": "fondation", "code": NSNull(),
                                "autorites": ["mac-se"],
                                "rechiffrement": Dictionary(uniqueKeysWithValues: (annonces ?? signes).map { ($0, 10) }),
                                "a_signer": aSigner]
        return try! JSONSerialization.data(withJSONObject: d)
    }

    static func juger(_ ligne: Data, _ plan: PlanFondation) -> Result<DemandeJugee, RefusDemande> {
        DemandeSignature.juger(ligne, attendu: .fondation(plan: plan), autorite: "mac-se")
    }
}

@Suite("Fondation : ancre, plan montré")
struct PlanFondationTests {
    @Test("ancre : le vecteur figé de cli/tests/test_ancre.py (FORMAT § 11.6)")
    func ancreFigee() {
        let ssh = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIBALGnJe+9U9b5ZAYPwy5IynihfPG7Uo2ARMR0hUzrra"
        let autorites = Data(("{\"format\":1,\"autorites\":[{\"nom\":\"mac-se\",\"cle\":\"ecdsa-sha2-nistp256 "
            + "AAAAE2VjZHNhLXNoYTItbmlzdHAyNTYAAAAIbmlzdHAyNTYAAABBBBANCRE\",\"portee\":\"*\"},"
            + "{\"nom\":\"secours\",\"cle\":\"" + ssh + "\",\"portee\":[\"remplacer-autorite\",\"reprise\"]}]}\n").utf8)
        #expect(Ancre.calculer(autorites) == "9VXQSVD2MEQR390STB4H")
        var autre = autorites
        autre[10] ^= 1
        #expect(Ancre.calculer(autre) != "9VXQSVD2MEQR390STB4H", "un octet de plus ou de moins change l'ancre")
    }

    @Test("plan nominal : appareils triés, capacités triées sans doublon, autorités dans l'ordre du plan, ancre de ses octets")
    func nominal() throws {
        var apps = FabriqueFondation.appareils()
        apps["mac-mini"]?["capacites"] = ["lire:perso", "journal", "lire:perso"]
        let p = FabriqueFondation.plan(appareils: apps)
        #expect(p.appareils.map(\.nom) == ["mac-mini", "portable"])
        #expect(p.appareils[0].capacites == ["journal", "lire:perso"])
        #expect(p.autorites.map(\.nom) == ["mac-se", "secours"])
        #expect(p.ancre == Ancre.calculer(p.octetsAutorites) && p.ancre.count == 20)
        #expect(p.ancreGroupee.count == 24)
        let inverse = FabriqueFondation.plan(autorites: FabriqueFondation.autorites(inverse: true))
        #expect(inverse.ancre != p.ancre, "l'ordre des autorités fait partie des octets, donc de l'ancre")
    }

    static let refus: [(String, Data, String)] = {
        func avec(_ f: (inout [String: Any]) -> Void) -> Data {
            var d = try! JSONSerialization.jsonObject(with: FabriqueFondation.planJSON()) as! [String: Any]
            f(&d)
            return try! JSONSerialization.data(withJSONObject: d)
        }
        func appareil(_ cle: String, _ v: Any) -> Data {
            avec { d in
                var a = d["appareils"] as! [String: [String: Any]]
                a["mac-mini"]?[cle] = v
                d["appareils"] = a
            }
        }
        return [
            ("clé en trop", avec { $0["extra"] = 1 }, "forme fermée"),
            ("format 2", avec { $0["format"] = 2 }, "format"),
            ("format booléen", avec { $0["format"] = true }, "format"),
            ("format flottant", avec { $0["format"] = 1.5 }, "format"),
            ("aucune autorité « * »", avec { $0["autorites"] = [["nom": "secours", "cle": FabriqueFondation.cleSecours,
                                                                 "portee": ["reprise"]]] }, "portée « * »"),
            ("portée non triée", avec { $0["autorites"] = [["nom": "mac-se", "cle": FabriqueFondation.cleMac, "portee": "*"],
                                                           ["nom": "secours", "cle": FabriqueFondation.cleSecours,
                                                            "portee": ["reprise", "remplacer-autorite"]]] }, "trié"),
            ("capacité inconnue", appareil("capacites", ["tout"]), "capacités"),
            ("age hors forme", appareil("age", "age1court"), "destinataire age"),
            ("ssh hors forme", appareil("ssh", "ssh-rsa AAAA"), "clé ssh"),
            ("actif entier", appareil("actif", 1), "booléen"),
            ("nom d'appareil invalide", avec { d in
                var a = d["appareils"] as! [String: [String: Any]]
                a["Mac Mini"] = a.removeValue(forKey: "mac-mini")
                d["appareils"] = a
            }, "nom d'appareil"),
            ("pas un objet", Data("[]".utf8), "pas un objet JSON"),
            ("démesuré", Data(count: PlanFondation.tailleMax + 1), "octets"),
        ]
    }()

    @Test("plan refusé, motif qui nomme le champ", arguments: 0..<refus.count)
    func plansRefuses(_ i: Int) {
        let (nom, octets, fragment) = Self.refus[i]
        guard case .failure(let r) = PlanFondation.lire(octets) else { Issue.record("« \(nom) » accepté"); return }
        #expect(r.description.contains(fragment), "« \(nom) » : \(r.description)")
    }

    @Test("le plan n'admet le signataire que sous son nom, avec sa clé, en portée « * »")
    func admet() {
        let a = AutoriteLogicielle()
        #expect(FabriqueFondation.plan(autorites: FabriqueFondation.autorites(cleMac: a.clePublique)).admet(a))
        #expect(!FabriqueFondation.plan().admet(a), "une autre clé sous le même nom")
        let limitee: [[String: Any]] = [["nom": "secours", "cle": FabriqueFondation.cleSecours, "portee": "*"],
                                        ["nom": "mac-se", "cle": a.clePublique, "portee": ["reprise"]]]
        #expect(!FabriqueFondation.plan(autorites: limitee).admet(a), "la bonne clé, mais en portée limitée")
    }
}

@Suite("Fondation : parité avec la vraie CLI (octets de cles/autorites.json, ancre, échappement JSON)")
struct PlanFondationPariteTests {
    /// La même correspondance plan → autorités que `fondation.lire_plan`, puis `registre.octets_autorites` et `ancre.ancre`.
    static let script = #"""
    import base64, json, sys
    sys.path.insert(0, sys.argv[1])
    from coffre_cli import ancre as A
    from coffre_cli import registre as R
    with open(sys.argv[2], "rb") as f:
        plan = json.load(f)
    aut = R.octets_autorites([R.Autorite(a["nom"], a["cle"], "*" if a["portee"] == "*" else tuple(a["portee"]))
                              for a in plan["autorites"]])
    chaines = json.load(sys.stdin)
    print(json.dumps({"autorites": base64.b64encode(aut).decode(), "ancre": A.ancre(aut),
                      "chaines": [json.dumps(s, ensure_ascii=True) for s in chaines]}))
    """#

    static let chaines = ["mac-se", "a\"b\\c", "tab\tret\nfin\r", "\u{08}\u{0C}\u{01}\u{7F}", "é ü €", "😀/x"]

    @Test("octets d'autorités et ancre identiques à la CLI ; chaînes échappées comme json.dumps(ensure_ascii=True)")
    @MainActor
    func pariteAvecLaCLI() async throws {
        let dossierPlan = Banc.etatTemporaire()
        let fichier = dossierPlan.appendingPathComponent("plan.json")
        // Une VRAIE clé P-256 : la CLI décode le blob de chaque clé (`registre._cle_ssh`), pas seulement sa forme.
        let autorites = FabriqueFondation.autorites(cleMac: AutoriteLogicielle().clePublique)
        try FabriqueFondation.planJSON(autorites: autorites).write(to: fichier)
        let plan = FabriqueFondation.plan(autorites: autorites)
        let entree = try JSONSerialization.data(withJSONObject: Self.chaines)
        let dossier = PariteHotePythonTests.dossierCLI.path
        let script = Self.script
        let (code, sortie, erreurs) = try await withCheckedThrowingContinuation {
            (suite: CheckedContinuation<(Int32, Data, Data), Error>) in
            DispatchQueue.global().async {
                let p = Process()
                p.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
                p.arguments = ["-I", "-c", script, dossier, fichier.path]
                p.environment = ["PATH": "/usr/bin:/bin", "HOME": Banc.etatTemporaire().path]
                let e = Pipe(), o = Pipe(), r = Pipe()
                p.standardInput = e
                p.standardOutput = o
                p.standardError = r
                do { try p.run() } catch { return suite.resume(throwing: error) }
                e.fileHandleForWriting.write(entree)
                try? e.fileHandleForWriting.close()
                let sortie = o.fileHandleForReading.readDataToEndOfFile()
                let erreurs = r.fileHandleForReading.readDataToEndOfFile()
                p.waitUntilExit()
                suite.resume(returning: (p.terminationStatus, sortie, erreurs))
            }
        }
        try #require(code == 0, "CLI : \(String(decoding: erreurs.suffix(2000), as: UTF8.self))")
        let r = try #require(try JSONSerialization.jsonObject(with: sortie) as? [String: Any])
        #expect(r["autorites"] as? String == plan.octetsAutorites.base64EncodedString(),
                "octets de cles/autorites.json différents de registre.octets_autorites")
        #expect(r["ancre"] as? String == plan.ancre, "ancre différente de ancre.ancre")
        #expect((r["chaines"] as? [String]) == Self.chaines.map(PlanFondation.chaineJSON))
    }
}

@Suite("Fondation : le juge refuse avant l'invite tout écart entre le plan montré et ce qui est signé")
struct JugeFondationTests {
    let plan = FabriqueFondation.plan()

    @Test("acceptation exacte : le lot = les deux données recalculées ; l'invite nomme l'ancre, les appareils, les magasins")
    func acceptation() throws {
        let j = try FabriqueFondation.juger(FabriqueFondation.ligne(plan), plan).get()
        #expect(j.lot.count == 2 && j.lot.allSatisfy { $0.starts(with: Data("SSHSIG".utf8)) })
        #expect(j.raison == "fonder la chaîne (ancre \(plan.ancreGroupee) ; 2 appareils : mac-mini, portable ; rechiffre infra, perso)")
        let rien = try FabriqueFondation.juger(FabriqueFondation.ligne(plan, signes: []), plan).get()
        #expect(rien.raison.hasSuffix("; rien à rechiffrer)"))
    }

    /// (nom, plan montré, ligne altérée, fragment du motif, plan montré qui PORTE l'altération : la même ligne y passe).
    static let cas: [(String, Data, String, PlanFondation)] = {
        let plan = FabriqueFondation.plan()
        let base = FabriqueFondation.appareils()
        var avecIntrus = base
        avecIntrus["intrus"] = ["ssh": "ssh-ed25519 AAAAINTRUS", "age": "age1" + String(repeating: "x", count: 58),
                                "capacites": ["lire:perso"], "actif": true]
        let planIntrus = FabriqueFondation.plan(appareils: avecIntrus)
        let capsChangees = (Capacites.accordees + ["autoriser"]).sorted()
        let planCaps = FabriqueFondation.plan(appareils: FabriqueFondation.appareils(capsMac: capsChangees))
        let planPartage = FabriqueFondation.plan(appareils: FabriqueFondation.appareils(ageMac: FabriqueFondation.agePartage))
        var inactif = base
        inactif["portable"]?["actif"] = false
        let planInactif = FabriqueFondation.plan(appareils: inactif)
        var autreSSH = base
        autreSSH["mac-mini"]?["ssh"] = "ssh-ed25519 AAAAAUTREMAC"
        let planSSH = FabriqueFondation.plan(appareils: autreSSH)
        let planInverse = FabriqueFondation.plan(autorites: FabriqueFondation.autorites(inverse: true))
        let planAutreCle = FabriqueFondation.plan(autorites: FabriqueFondation.autorites(cleMac: "ssh-ed25519 AAAAAUTRE"))
        func fiches(_ p: PlanFondation) -> [String: [String: Any]] {
            Dictionary(uniqueKeysWithValues: p.appareils.map {
                ($0.nom, ["ssh": $0.ssh, "age": $0.age, "capacites": $0.capacites, "actif": $0.actif] as [String: Any])
            })
        }
        return [
            ("appareil ajouté au registre", FabriqueFondation.ligne(plan, registre: fiches(planIntrus)),
             "appareils du registre ne sont pas ceux du plan", planIntrus),
            ("capacité changée", FabriqueFondation.ligne(plan, registre: fiches(planCaps)),
             "capacités de « mac-mini »", planCaps),
            ("âge du Mac changé (l'âge partagé à la place du neuf)", FabriqueFondation.ligne(plan, registre: fiches(planPartage)),
             "fiche de « mac-mini »", planPartage),
            ("clé ssh du Mac changée", FabriqueFondation.ligne(plan, registre: fiches(planSSH)),
             "fiche de « mac-mini »", planSSH),
            ("appareil inactif au lieu d'actif", FabriqueFondation.ligne(plan, registre: fiches(planInactif)),
             "fiche de « portable »", planInactif),
            ("ancre différente (autorités dans un autre ordre)",
             FabriqueFondation.ligne(plan, autorites: planInverse.octetsAutorites), "ancre", planInverse),
            ("ancre différente (une autre clé d'autorité)",
             FabriqueFondation.ligne(plan, autorites: planAutreCle.octetsAutorites), "ancre", planAutreCle),
        ]
    }()

    @Test("refus d'un écart au plan, et contrôle positif : la même ligne passe contre le plan qui la porte",
          arguments: 0..<cas.count)
    func ecartAuPlan(_ i: Int) throws {
        let (nom, ligne, fragment, planQuiPorte) = Self.cas[i]
        guard case .failure(let r) = FabriqueFondation.juger(ligne, plan) else {
            Issue.record("« \(nom) » a passé le jugement")
            return
        }
        #expect(r.description.contains(fragment), "« \(nom) » : \(r.description)")
        let j = try FabriqueFondation.juger(ligne, planQuiPorte).get()  // contrôle positif
        #expect(j.raison.contains(planQuiPorte.ancreGroupee))
    }

    @Test("magasin en plus, signé mais pas annoncé (ou l'inverse) : refusé ; annoncé ET signé : accepté, et l'invite le nomme")
    func magasinEnPlus() throws {
        let cache = FabriqueFondation.ligne(plan, signes: ["infra", "perso", "serveur"], annonces: ["infra", "perso"])
        let annonceSeul = FabriqueFondation.ligne(plan, signes: ["infra", "perso"], annonces: ["infra", "perso", "serveur"])
        let inconnu = FabriqueFondation.ligne(plan, signes: ["infra", "perso", "autre"])
        for (nom, ligne, fragment) in [("signé, caché", cache, "magasins annoncés"),
                                       ("annoncé, pas signé", annonceSeul, "magasins annoncés"),
                                       ("magasin inconnu", inconnu, "magasin inconnu")] {
            guard case .failure(let r) = FabriqueFondation.juger(ligne, plan) else { Issue.record("« \(nom) » passé"); continue }
            #expect(r.description.contains(fragment), "« \(nom) » : \(r.description)")
        }
        let j = try FabriqueFondation.juger(FabriqueFondation.ligne(plan, signes: ["infra", "perso", "serveur"]), plan).get()
        #expect(j.raison.hasSuffix("rechiffre infra, perso, serveur)"), "serveur est dit à l'utilisateur (ceremonie-p6 § 2.2)")
    }

    @Test("la transition doit être la 1 d'une fondation, liée au registre et aux autorités du plan ; registre v1")
    func formeDeLaTransition() throws {
        for (nom, ligne, fragment) in [
            ("transition 2", FabriqueFondation.ligne(plan, n: 2), "transition 1"),
            ("registre v2", FabriqueFondation.ligne(plan, version: 2), "registre v1"),
            ("autorités désignées par un autre blob", FabriqueFondation.ligne(plan, lienAutorites: String(repeating: "0", count: 40)),
             "ne désigne pas les autorités"),
            ("transition liée à un autre registre", FabriqueFondation.ligne(plan, lienRegistre: String(repeating: "0", count: 40)),
             "pas liée à ce registre"),
        ] {
            guard case .failure(let r) = FabriqueFondation.juger(ligne, plan) else { Issue.record("« \(nom) » passé"); continue }
            #expect(r.description.contains(fragment), "« \(nom) » : \(r.description)")
        }
        _ = try FabriqueFondation.juger(FabriqueFondation.ligne(plan), plan).get()  // contrôle positif
    }

    @Test("une fondation n'est jamais prise pour une approbation, ni l'inverse")
    func gesteDistinct() throws {
        guard case .failure(let r) = FabriqueFondation.juger(FabriqueFondation.ligne(plan, operation: "ajout"), plan) else {
            Issue.record("une demande « ajout » a passé le juge de fondation")
            return
        }
        #expect(r.description.contains("opération"))
        let approbation = AttenteSignature.ajout(nom: "fondation", capacites: Set(Capacites.accordees), code: "ABCDEFGH")
        guard case .failure = DemandeSignature.juger(FabriqueFondation.ligne(plan), attendu: approbation, autorite: "mac-se") else {
            Issue.record("une demande de fondation a passé un juge d'approbation")
            return
        }
        _ = try FabriqueFondation.juger(FabriqueFondation.ligne(plan), plan).get()  // contrôle positif
    }
}

@Suite("Fondation : le geste de l'écran Appareils (doublure)")
@MainActor
struct GesteFondationTests {
    /// Un écran sans chaîne adoptée, un plan qui inscrit l'autorité rangée, écrit sur disque.
    func monter(_ b: BancSession, _ a: AutoriteLogicielle?, plan: Data? = nil) async throws -> (EcranAppareils, URL) {
        try await b.ouvrir()
        let e = EcranAppareils(client: b.client, rangement: RangementBanc(a), horloge: b.horloge)
        await e.rafraichir()
        let url = Banc.etatTemporaire().appendingPathComponent("plan-fondation.json")
        try (plan ?? FabriqueFondation.planJSON(autorites: FabriqueFondation.autorites(cleMac: a?.clePublique ?? "ssh-ed25519 AAAAX")))
            .write(to: url)
        return (e, url)
    }

    func montrer(_ e: EcranAppareils, _ b: BancSession, secondes: TimeInterval = 3) {
        e.observer(affichees: Set([e.planChoisi?.plan.idAffichage].compactMap { $0 }), premierPlan: true)
        b.horloge.avancer(de: secondes, declencher: false)
    }

    func fondations(_ b: BancSession) -> [[String: Any]] {
        b.journal.filter { ($0["argv"] as? [String])?.contains("fonder") == true }
    }

    func signaturesValides(_ appel: [String: Any], _ a: AutoriteLogicielle) throws -> Bool {
        let rep = try #require(appel["reponse"] as? [String: Any])
        let sigs = try #require(rep["signatures"] as? [String: String])
        let aSigner = try #require(appel["a_signer"] as? [[String: String]])
        return try aSigner.allSatisfy { objet in
            let donnee = try #require(Data(base64Encoded: objet["donnee_b64"] ?? ""))
            let brut = try #require(Data(base64Encoded: sigs[objet["nom"] ?? ""] ?? ""))
            return a.cle.publicKey.isValidSignature(try P256.Signing.ECDSASignature(rawRepresentation: brut), for: donnee)
        }
    }

    @Test("fonder : plan montré 3 s, UNE invite qui nomme l'ancre du plan, argv de la CLI, signatures valides, plan retiré")
    func nominal() async throws {
        let b = BancSession(scenario: ["appareils": ["adopte": false]])
        let a = AutoriteLogicielle()
        let (e, url) = try await monter(b, a)
        #expect(e.fondationPossible)
        e.choisirPlan(url)
        let plan = try #require(e.planChoisi?.plan)
        montrer(e, b)
        await e.fonder()
        #expect(e.bilan?.reussi == true, "\(e.bilan?.message ?? "")")
        let appel = try #require(fondations(b).last)
        #expect((appel["argv"] as? [String]) == ["--cles-perso-fd", "3", "appareils", "fonder", "--plan", url.path,
                                                 "--demande-fd", "4", "--signature-fd", "5"])
        #expect(a.raisons == ["fonder la chaîne (ancre \(plan.ancreGroupee) ; 2 appareils : mac-mini, portable ; rechiffre infra, perso)"])
        #expect(try signaturesValides(appel, a))
        #expect(e.planChoisi == nil && e.geste == nil)
    }

    @Test("« sans rechiffrer » (menu contextuel) : l'option va à la CLI, APRÈS la sous-commande et avant les descripteurs")
    func sansRechiffrer() async throws {
        let b = BancSession(scenario: ["appareils": ["adopte": false]])
        let a = AutoriteLogicielle()
        let (e, url) = try await monter(b, a)
        e.choisirPlan(url)
        montrer(e, b)
        await e.fonder(rechiffrer: false)
        let argv = try #require(fondations(b).last?["argv"] as? [String])
        #expect(argv == ["--cles-perso-fd", "3", "appareils", "fonder", "--plan", url.path, "--sans-rechiffrer",
                         "--demande-fd", "4", "--signature-fd", "5"])
    }

    @Test("la CLI fait signer autre chose que le plan montré : AUCUNE invite, refus envoyé (7), motif du juge",
          arguments: ["appareil_en_plus", "capacite_changee", "ancre", "magasin_en_plus"])
    func falsifiee(_ falsifier: String) async throws {
        let b = BancSession(scenario: ["appareils": ["adopte": false], "falsifier": falsifier])
        let a = AutoriteLogicielle()
        let (e, url) = try await monter(b, a)
        e.choisirPlan(url)
        montrer(e, b)
        await e.fonder()
        #expect(a.raisons.isEmpty, "une invite est partie pour une demande falsifiée (\(falsifier))")
        #expect(e.bilan?.reussi == false)
        #expect(e.bilan?.message.contains("ne correspond pas au geste") == true, "\(e.bilan?.message ?? "")")
        #expect((fondations(b).last?["reponse"] as? [String: Bool]) == ["refus": true])
        #expect(e.planChoisi != nil, "le plan reste à l'écran après un refus")
    }

    @Test("gardes AVANT la CLI : plan pas encore lu 3 s, plan sans la clé de ce Mac, aucune autorité rangée")
    func gardes() async throws {
        let b = BancSession(scenario: ["appareils": ["adopte": false]])
        let a = AutoriteLogicielle()
        let (e, url) = try await monter(b, a)
        await e.fonder()
        #expect(e.bilan?.message.contains("Choisis d'abord") == true)
        e.choisirPlan(url)
        montrer(e, b, secondes: 2)
        await e.fonder()
        #expect(e.bilan?.message.contains("Lis le plan") == true)

        let autre = Banc.etatTemporaire().appendingPathComponent("autre.json")
        try FabriqueFondation.planJSON().write(to: autre)  // mac-se y porte une AUTRE clé
        e.choisirPlan(autre)
        montrer(e, b)
        await e.fonder()
        #expect(e.bilan?.message.contains("n'inscrit pas la clé de ce Mac") == true, "\(e.bilan?.message ?? "")")

        let b2 = BancSession(scenario: ["appareils": ["adopte": false]])
        let (e2, url2) = try await monter(b2, nil)
        e2.choisirPlan(url2)
        montrer(e2, b2)
        await e2.fonder()
        #expect(e2.bilan?.message.contains("Aucune clé d'autorité") == true)
        #expect(fondations(b).isEmpty && fondations(b2).isEmpty, "rien n'a été lancé")

        // contrôle positif : le même écran, plan lu 3 s et qui inscrit la clé, fonde
        e.choisirPlan(url)
        montrer(e, b)
        await e.fonder()
        #expect(e.bilan?.reussi == true, "\(e.bilan?.message ?? "")")
    }

    @Test("chaîne déjà adoptée : aucun geste de fondation, aucun plan lu, rien de lancé")
    func dejaAdoptee() async throws {
        let b = BancSession()  // scénario par défaut : la chaîne est adoptée
        let a = AutoriteLogicielle()
        let (e, url) = try await monter(b, a)
        #expect(!e.fondationPossible)
        e.choisirPlan(url)
        #expect(e.planChoisi == nil)
        await e.fonder()
        #expect(e.bilan?.message.contains("déjà adoptée") == true)
        #expect(fondations(b).isEmpty)
    }

    @Test("plan illisible ou hors forme : refusé à la lecture, rien à l'écran")
    func planRefuse() async throws {
        let b = BancSession(scenario: ["appareils": ["adopte": false]])
        let (e, url) = try await monter(b, AutoriteLogicielle(), plan: Data(#"{"format":2}"#.utf8))
        e.choisirPlan(url)
        #expect(e.planChoisi == nil)
        #expect(e.bilan?.message.contains("Plan de fondation refusé") == true)
        e.choisirPlan(url.deletingLastPathComponent().appendingPathComponent("absent.json"))
        #expect(e.bilan?.message.contains("illisible") == true)
    }
}
