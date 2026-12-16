// L'autorité de Coffre.app (PLAN P5) : ce qu'elle signe, à quelles conditions, et comment le dialogue de
// signature passe par les descripteurs 4 et 5 de la CLI (API § 7.6).
//
// Le Secure Enclave n'est PAS éprouvé ici : son invite exige le mot de passe de l'utilisateur (épreuve à jouer avec lui,
// docs/spike-secure-enclave.md). Les bancs signent avec une clé P-256 LOGICIELLE de même forme ; la parité
// avec la vraie CLI (enveloppe SSHSIG jugée par ssh-keygen) prouve la forme de la clé publique et de `r‖s`.

import CryptoKit
import Foundation
import Testing
@testable import CoffreNoyau

/// Une autorité de banc : clé P-256 logicielle, qui compte ses invites et peut refuser comme l'utilisateur.
final class AutoriteLogicielle: SignataireAutorite, @unchecked Sendable {
    let nom: String
    let cle = P256.Signing.PrivateKey()
    let refuser: Bool
    private let verrou = NSLock()
    private var _raisons: [String] = []
    private var _lots: [[Data]] = []

    init(nom: String = "mac-se", refuser: Bool = false) {
        self.nom = nom
        self.refuser = refuser
    }

    var clePublique: String { CleSSH.ecdsaP256(x963: cle.publicKey.x963Representation) }
    var raisons: [String] { verrou.lock(); defer { verrou.unlock() }; return _raisons }
    var lots: [[Data]] { verrou.lock(); defer { verrou.unlock() }; return _lots }

    func signer(_ lot: [Data], raison: String) async throws(RefusAutorite) -> [Data] {
        verrou.withLock {
            _raisons.append(raison)
            _lots.append(lot)
        }
        if refuser { throw .annulee }
        var signatures: [Data] = []
        for d in lot {
            guard let s = try? cle.signature(for: d) else { throw .enclave("signature logicielle") }
            signatures.append(s.rawRepresentation)
        }
        return signatures
    }
}

/// Une demande de signature fabriquée comme `approbation.faire_signer`, avec UNE altération au choix.
enum FabriqueDemande {
    static func canon(_ o: [String: Any]) -> Data {
        (try! JSONSerialization.data(withJSONObject: o, options: [.sortedKeys])) + Data("\n".utf8)
    }

    static func ligne(operation: String = "ajout", nom: String = "iphone", capacites: [String] = ["lire:infra"],
                      code: String? = "ABCDEFGH", actif: Bool? = nil, autorites: [String] = ["mac-se"],
                      typeTransition: String? = nil, lien: String? = nil, donneeAlteree: Bool = false,
                      enTrop: Bool = false, format: Any = 1) -> Data {
        let registre = canon(["format": 1, "version": 2, "precedent": String(repeating: "0", count: 64),
                              "appareils": [nom: ["ssh": "ssh-ed25519 AAAA", "age": "age1" + String(repeating: "d", count: 58),
                                                  "capacites": capacites, "actif": actif ?? (operation == "ajout")]]])
        let transition = canon(["format": 1, "n": 2, "type": typeTransition ?? operation,
                                "precedent": String(repeating: "0", count: 64),
                                "avant": ["blobs": [String: String](), "autorites": "1", "registre": "2"],
                                "apres": ["blobs": [String: String](), "autorites": "1",
                                          "registre": lien ?? DemandeSignature.empreinteBlob(registre)],
                                "rechiffrement": [String: String]()])
        var aSigner: [[String: Any]] = []
        for (n, espace, octets) in [("registre", "coffre-registre", registre), ("transition", "coffre-transition", transition)] {
            let donnee = DemandeSignature.donneeSSHSIG(espace: espace,
                                                       message: octets + (donneeAlteree && n == "transition" ? Data("!".utf8) : Data()))
            aSigner.append(["nom": n, "espace": espace, "octets_b64": octets.base64EncodedString(),
                            "donnee_b64": donnee.base64EncodedString()])
        }
        var d: [String: Any] = ["format": format, "operation": operation, "libelle": "banc", "nom": nom,
                                "code": code as Any? ?? NSNull(), "autorites": autorites,
                                "rechiffrement": ["infra": 40], "a_signer": aSigner]
        if enTrop { d["en_trop"] = 1 }
        return try! JSONSerialization.data(withJSONObject: d)
    }
}

@Suite("Autorité : forme, jugement de la demande, garde d'affichage")
struct AutoritePureTests {
    let ajout = AttenteSignature.ajout(nom: "iphone", capacites: ["lire:infra"], code: "ABCDEFGH")

    @Test("clé publique OpenSSH : ecdsa-sha2-nistp256, courbe nistp256, point non compressé de 65 octets")
    func formeCleSSH() throws {
        let a = AutoriteLogicielle()
        let morceaux = a.clePublique.split(separator: " ")
        try #require(morceaux.count == 2)
        #expect(morceaux[0] == "ecdsa-sha2-nistp256")
        var blob = try #require(Data(base64Encoded: String(morceaux[1])))
        func chaine() -> Data {
            let n = Int(blob.prefix(4).reduce(UInt32(0)) { $0 << 8 | UInt32($1) })
            defer { blob = blob.dropFirst(4 + n) }
            return Data(blob.dropFirst(4).prefix(n))
        }
        #expect(String(decoding: chaine(), as: UTF8.self) == "ecdsa-sha2-nistp256")
        #expect(String(decoding: chaine(), as: UTF8.self) == "nistp256")
        let point = chaine()
        #expect(point.count == 65 && point.first == 0x04)
        #expect(blob.isEmpty, "rien après le point")
    }

    @Test("ajout nominal : le lot = les deux données RECALCULÉES, dans l'ordre ; libellé M6")
    func ajoutNominal() throws {
        let j = try DemandeSignature.juger(FabriqueDemande.ligne(), attendu: ajout, autorite: "mac-se").get()
        #expect(j.lot.count == 2)
        #expect(j.lot[0].starts(with: Data("SSHSIG".utf8)))
        #expect(j.raison == "approuver l'appareil « iphone » (code ABCD-EFGH, 1 capacité)")
        let deux = AttenteSignature.ajout(nom: "iphone", capacites: ["journal", "lire:infra"], code: "ABCDEFGH")
        let j2 = try DemandeSignature.juger(FabriqueDemande.ligne(capacites: ["journal", "lire:infra"]),
                                           attendu: deux, autorite: "mac-se").get()
        #expect(j2.raison.hasSuffix("2 capacités)"))
    }

    @Test("révocation nominale : registre qui désactive, code nul")
    func revocationNominale() throws {
        let j = try DemandeSignature.juger(FabriqueDemande.ligne(operation: "revocation", nom: "portable", code: nil),
                                           attendu: .revocation(nom: "portable"), autorite: "mac-se").get()
        #expect(j.raison == "révoquer l'appareil « portable »")
    }

    /// Chaque altération : refusée AVANT l'invite, avec un motif qui nomme ce qui ne va pas.
    static let alterations: [(String, Data, String)] = [
        ("opération", FabriqueDemande.ligne(operation: "revocation", actif: true), "opération"),
        ("appareil", FabriqueDemande.ligne(nom: "autre"), "appareil « autre »"),
        ("code", FabriqueDemande.ligne(code: "ZZZZZZZZ"), "code de comparaison"),
        ("autorité non admise", FabriqueDemande.ligne(autorites: ["autre-mac"]), "n'est pas admise"),
        ("donnée qui ne vient pas des octets", FabriqueDemande.ligne(donneeAlteree: true), "ne vient pas de ses octets"),
        ("capacités en plus", FabriqueDemande.ligne(capacites: ["journal", "lire:infra"]), "capacités"),
        ("ajout qui n'active pas", FabriqueDemande.ligne(actif: false), "n'active pas"),
        ("transition d'un autre type", FabriqueDemande.ligne(typeTransition: "rotation"), "pas liée"),
        ("transition liée à un autre registre", FabriqueDemande.ligne(lien: String(repeating: "0", count: 40)), "pas liée"),
        ("clé en trop", FabriqueDemande.ligne(enTrop: true), "forme fermée"),
        ("format inconnu", FabriqueDemande.ligne(format: 2), "format"),
        ("format booléen", FabriqueDemande.ligne(format: true), "format"),
        ("format chaîne", FabriqueDemande.ligne(format: "1"), "format"),
        ("vide", Data(), "pas un objet JSON"),
        ("deux objets JSON", FabriqueDemande.ligne() + Data("\n".utf8) + FabriqueDemande.ligne(), "pas un objet JSON"),
    ]

    @Test("chaque altération est refusée avant l'invite", arguments: 0..<alterations.count)
    func alteration(_ i: Int) {
        let (nom, ligne, fragment) = Self.alterations[i]
        guard case .failure(let refus) = DemandeSignature.juger(ligne, attendu: ajout, autorite: "mac-se") else {
            Issue.record("« \(nom) » a passé le jugement")
            return
        }
        #expect(refus.description.contains(fragment), "« \(nom) » : \(refus.description)")
    }

    @Test("révocation qui laisse l'appareil actif : refusée")
    func revocationActive() {
        let r = DemandeSignature.juger(FabriqueDemande.ligne(operation: "revocation", nom: "portable", code: nil, actif: true),
                                       attendu: .revocation(nom: "portable"), autorite: "mac-se")
        guard case .failure(let refus) = r else { Issue.record("passée"); return }
        #expect(refus.description.contains("laisse « portable » actif"))
    }

    @Test("une demande démesurée n'est pas même lue")
    func demesuree() {
        let r = DemandeSignature.juger(Data(count: DemandeSignature.tailleMax + 1), attendu: ajout, autorite: "mac-se")
        guard case .failure(.illisible(let m)) = r else { Issue.record("passée"); return }
        #expect(m.contains("octets"))
    }

    @Test("réponse : signatures brutes en base64 sous leur nom ; refus = {\"refus\":true}")
    func reponse() throws {
        let s = [Data(repeating: 1, count: 64), Data(repeating: 2, count: 64)]
        let o = try #require(try JSONSerialization.jsonObject(with: DemandeSignature.reponse(autorite: "mac-se", signatures: s))
                             as? [String: Any])
        #expect(Set(o.keys) == ["autorite", "signatures"])
        #expect(o["autorite"] as? String == "mac-se")
        #expect((o["signatures"] as? [String: String]) == ["registre": s[0].base64EncodedString(),
                                                           "transition": s[1].base64EncodedString()])
        for refus in [nil, [s[0]]] as [[Data]?] {
            let r = try JSONSerialization.jsonObject(with: DemandeSignature.reponse(autorite: "mac-se", signatures: refus))
            #expect((r as? [String: Bool]) == ["refus": true])
        }
    }

    @Test("garde d'affichage : 3 s au premier plan sans interruption ; arrière-plan ou disparition = remise à zéro")
    func gardeAffichage() {
        var g = GardeAffichage()
        let t0 = Date(timeIntervalSince1970: 1_000_000)
        #expect(!g.permet("a", maintenant: t0), "jamais vue : refusée")
        g.observer(affichees: ["a"], premierPlan: true, maintenant: t0)
        #expect(!g.permet("a", maintenant: t0.addingTimeInterval(2.9)))
        #expect(g.reste("a", maintenant: t0.addingTimeInterval(1)) == 2)
        #expect(g.permet("a", maintenant: t0.addingTimeInterval(3)))
        // Un nouvel affichage ne remet pas à zéro ce qui était déjà vu.
        g.observer(affichees: ["a", "b"], premierPlan: true, maintenant: t0.addingTimeInterval(3))
        #expect(g.permet("a", maintenant: t0.addingTimeInterval(3)))
        #expect(!g.permet("b", maintenant: t0.addingTimeInterval(5.9)))
        // Arrière-plan : tout repart de zéro au retour.
        g.observer(affichees: ["a", "b"], premierPlan: false, maintenant: t0.addingTimeInterval(4))
        #expect(!g.permet("a", maintenant: t0.addingTimeInterval(10)))
        g.observer(affichees: ["a", "b"], premierPlan: true, maintenant: t0.addingTimeInterval(10))
        #expect(!g.permet("a", maintenant: t0.addingTimeInterval(12.9)))
        #expect(g.permet("a", maintenant: t0.addingTimeInterval(13)))
        // Disparue de l'écran : remise à zéro.
        g.observer(affichees: ["b"], premierPlan: true, maintenant: t0.addingTimeInterval(14))
        g.observer(affichees: ["a", "b"], premierPlan: true, maintenant: t0.addingTimeInterval(15))
        #expect(!g.permet("a", maintenant: t0.addingTimeInterval(17)))
        #expect(g.reste("z", maintenant: t0) == nil)
    }

    @Test("la commande à coller porte l'ancre ; sans chaîne adoptée, aucune commande")
    func commandeAjout() throws {
        let adoptee = try JSONDecoder().decode(VueAppareils.self, from: Data(#"""
            {"adopte":true,"transition":1,"ancre":"ABCD-EFGH-JKMN-PQRS-TVWX","registre":{"version":1},
             "autorites":[{"nom":"mac-se","portee":"*"},{"nom":"secours","portee":["remplacer-autorite","reprise"]}],
             "appareils":[{"nom":"mac-mini","actif":true,"capacites":["lire:infra"],"age":"age1x"}],
             "rechiffrement":{"infra":{"faits":1,"total":2},"perso":null}}
            """#.utf8))
        #expect(adoptee.commandeAjout(nom: " iphone ") == "coffre demander-acces iphone --ancre ABCD-EFGH-JKMN-PQRS-TVWX")
        #expect(adoptee.commandeAjout(nom: "") == "coffre demander-acces <nom-de-l-appareil> --ancre ABCD-EFGH-JKMN-PQRS-TVWX")
        #expect(adoptee.autorites[1].portee == "remplacer-autorite, reprise")
        #expect(adoptee.rechiffrement["infra"] == .some(VueAppareils.Compteur(faits: 1, total: 2)))
        #expect(adoptee.rechiffrement["perso"] == .some(nil))
        let sans = try JSONDecoder().decode(VueAppareils.self, from: Data(#"{"adopte":false,"message":"aucune chaîne"}"#.utf8))
        #expect(sans.commandeAjout(nom: "iphone") == nil)
        #expect(sans.appareils.isEmpty && sans.message == "aucune chaîne")
    }
}

@Suite("Autorité : parité avec la vraie CLI (enveloppe SSHSIG jugée par ssh-keygen)")
struct AutoritePariteTests {
    static let script = #"""
    import base64, json, sys
    sys.path.insert(0, sys.argv[1])
    from coffre_cli import signatures as S
    from coffre_cli.gitoutil import empreinte_blob
    e = json.load(sys.stdin)
    msg = base64.b64decode(e["message"])
    brut = base64.b64decode(e["brut"])
    sortie = {"donnee": base64.b64encode(S.donnee_a_signer(e["espace"], msg)).decode(),
              "blob": empreinte_blob(msg)}
    S.enveloppe_verifiee(msg, e["cle"], e["espace"], brut)
    sortie["acceptee"] = True
    try:
        S.enveloppe_verifiee(msg + b"!", e["cle"], e["espace"], brut)
        sortie["alteree_refusee"] = False
    except S.SignatureFausse:
        sortie["alteree_refusee"] = True
    print(json.dumps(sortie))
    """#

    @Test("donnée SSHSIG et empreinte de blob identiques ; r‖s de CryptoKit accepté par ssh-keygen, message altéré refusé")
    @MainActor
    func pariteAvecLaCLI() async throws {
        let a = AutoriteLogicielle()
        let message = Data(#"{"format":1,"version":2}"#.utf8) + Data("\n".utf8)
        let donnee = DemandeSignature.donneeSSHSIG(espace: "coffre-registre", message: message)
        let brut = try await a.signer([donnee], raison: "banc")[0]
        #expect(brut.count == 64)
        let entree = try JSONSerialization.data(withJSONObject: [
            "message": message.base64EncodedString(), "brut": brut.base64EncodedString(),
            "cle": a.clePublique, "espace": "coffre-registre"])
        let dossier = PariteHotePythonTests.dossierCLI.path
        let script = Self.script
        let (code, sortie, erreurs) = try await withCheckedThrowingContinuation {
            (suite: CheckedContinuation<(Int32, Data, Data), Error>) in
            DispatchQueue.global().async {
                let p = Process()
                p.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
                p.arguments = ["-I", "-c", script, dossier]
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
        #expect(r["donnee"] as? String == donnee.base64EncodedString(), "donnée SSHSIG différente de FORMAT § 11.1")
        #expect(r["blob"] as? String == DemandeSignature.empreinteBlob(message), "empreinte de blob différente de git")
        #expect(r["acceptee"] as? Bool == true)
        #expect(r["alteree_refusee"] as? Bool == true)
    }
}

@Suite("Autorité : dialogue de signature par les descripteurs 4 et 5 (doublure)")
@MainActor
struct AutoriteDialogueTests {
    static let demande = DemandeAcces(id: String(repeating: "a", count: 16), depuisS: 42, origine: "10.0.0.50",
                                      valide: true, motif: nil, nom: "iphone", capacitesDemandees: ["lire:infra"],
                                      code: "ABCDEFGH")

    /// Les signatures que la doublure a reçues, vérifiées contre les données qu'elle a demandées.
    func signaturesValides(_ appel: [String: Any], _ a: AutoriteLogicielle) throws -> Bool {
        let rep = try #require(appel["reponse"] as? [String: Any])
        let sigs = try #require(rep["signatures"] as? [String: String])
        let aSigner = try #require(appel["a_signer"] as? [[String: String]])
        #expect(rep["autorite"] as? String == "mac-se")
        return try aSigner.allSatisfy { objet in
            let donnee = try #require(Data(base64Encoded: objet["donnee_b64"] ?? ""))
            let brut = try #require(Data(base64Encoded: sigs[objet["nom"] ?? ""] ?? ""))
            let s = try P256.Signing.ECDSASignature(rawRepresentation: brut)
            return a.cle.publicKey.isValidSignature(s, for: donnee)
        }
    }

    @Test("approuver : 4 et 5 sont des tubes chez l'enfant, options APRÈS la sous-commande, UNE invite, signatures valides")
    func approuverNominal() async throws {
        let b = BancSession()
        try await b.ouvrir()
        let a = AutoriteLogicielle()
        let r = await b.client.approuver(Self.demande, capacites: ["lire:infra"], signataire: a)
        #expect(try r.get().contains("transition 2 publiée et adoptée (ajout iphone)"))
        let appel = try #require(b.journal.last)
        #expect((appel["argv"] as? [String]) == ["--cles-perso-fd", "3", "approuver", Self.demande.id, "--capacites",
                                                 "lire:infra", "--demande-fd", "4", "--signature-fd", "5"])
        #expect(Banc.fds(appel) == [0, 1, 2, 3, 4, 5], "aucun autre descripteur ne passe chez l'enfant")
        #expect(Banc.typeFd(appel, 4) == "fifo" && Banc.typeFd(appel, 5) == "fifo")
        #expect(a.lots.count == 1 && a.lots[0].count == 2, "une seule invite pour les deux signatures")
        #expect(a.raisons == ["approuver l'appareil « iphone » (code ABCD-EFGH, 1 capacité)"])
        #expect(try signaturesValides(appel, a))
    }

    @Test("les capacités COCHÉES (pas celles demandées) vont à la CLI et doivent revenir au registre")
    func capacitesCochees() async throws {
        let b = BancSession()
        try await b.ouvrir()
        let a = AutoriteLogicielle()
        let r = await b.client.approuver(Self.demande, capacites: ["lire:infra", "journal"], signataire: a)
        #expect((try? r.get()) != nil)
        let appel = try #require(b.journal.last)
        #expect((appel["capacites"] as? [String]) == ["journal", "lire:infra"])
        #expect(a.raisons.first?.hasSuffix("2 capacités)") == true)
    }

    @Test("sans sélection, `approuver` envoie le JEU COMPLET (explicite en argv), la signature est jugée contre lui, l'invite dit « accès complet »")
    func jeuCompletParDefaut() async throws {
        let b = BancSession()
        try await b.ouvrir()
        let a = AutoriteLogicielle()
        let r = await b.client.approuver(Self.demande, signataire: a)
        #expect((try? r.get()) != nil, "\(r)")
        let appel = try #require(b.journal.last)
        let argv = try #require(appel["argv"] as? [String])
        let i = try #require(argv.firstIndex(of: "--capacites"))
        #expect(argv[i + 1] == Capacites.accordees.joined(separator: ","))
        #expect((appel["capacites"] as? [String]) == Capacites.accordees)
        #expect(a.raisons == ["approuver l'appareil « iphone » (code ABCD-EFGH, accès complet)"])
        #expect(try signaturesValides(appel, a))
    }

    @Test("un registre qui n'accorde PAS le jeu complet est refusé avant l'invite (une capacité de moins)")
    func registreMoinsLarge() async throws {
        let b = BancSession(scenario: ["falsifier": "capacites_en_moins"])
        try await b.ouvrir()
        let a = AutoriteLogicielle()
        let r = await b.client.approuver(Self.demande, signataire: a)
        guard case .failure(.autorite(let motif)) = r else {
            Issue.record("\(r)")
            return
        }
        #expect(motif.contains("capacités du registre"), "\(motif)")
        #expect(a.lots.isEmpty, "l'invite est partie")
        #expect(b.journal.last?["code"] as? Int == 7)
    }

    @Test("`Capacites.accordees` : sept capacités, jamais `autoriser`, toutes connues du registre, ordre de la CLI")
    func accordees() {
        #expect(Capacites.accordees.count == 7 && Set(Capacites.accordees).count == 7)
        #expect(!Capacites.accordees.contains("autoriser"))
        #expect(Set(Capacites.accordees).isSubset(of: Set(Capacites.toutes)))
        #expect(Capacites.accordees == Capacites.accordees.sorted(), "l'ordre qui voyage sur la ligne de commande est celui de la CLI")
    }

    /// falsification de la doublure → fragment du motif : chaque refus doit venir de SON contrôle (un banc qui
    /// ne regarde que « refusé » passait aussi quand toute demande était refusée pour « format inconnu »).
    nonisolated static let falsifications: [String: String] = [
        "operation": "opération", "nom": "appareil « autre »", "code": "code de comparaison",
        "autorites": "n'est pas admise", "donnee": "ne vient pas de ses octets", "capacites": "capacités du registre",
        "actif": "n'active pas", "type": "pas liée", "lien": "pas liée", "cle_en_trop": "forme fermée",
        "registre_nom": "ne décrit pas « iphone »", "rien": "pas un objet JSON"]

    @Test("demande falsifiée : AUCUNE invite, refus envoyé à la CLI (7), motif de SON contrôle",
          arguments: falsifications.keys.sorted())
    func falsifiee(_ falsifier: String) async throws {
        let b = BancSession(scenario: ["falsifier": falsifier])
        try await b.ouvrir()
        let a = AutoriteLogicielle()
        let r = await b.client.approuver(Self.demande, capacites: ["lire:infra"], signataire: a)
        guard case .failure(.autorite(let motif)) = r else {
            Issue.record("« \(falsifier) » : \(r)")
            return
        }
        #expect(motif.contains(Self.falsifications[falsifier]!), "« \(falsifier) » : \(motif)")
        #expect(a.lots.isEmpty, "« \(falsifier) » : l'invite est partie")
        let appel = try #require(b.journal.last)
        #expect((appel["reponse"] as? [String: Bool]) == ["refus": true])
        #expect(appel["code"] as? Int == 7)
    }

    @Test("L'utilisateur refuse l'invite : refus envoyé, rien de publié, le motif le dit")
    func inviteRefusee() async throws {
        let b = BancSession()
        try await b.ouvrir()
        let a = AutoriteLogicielle(refuser: true)
        let r = await b.client.approuver(Self.demande, capacites: ["lire:infra"], signataire: a)
        #expect(r == .failure(.autorite(RefusAutorite.annulee.description)))
        #expect(a.lots.count == 1)
        #expect((b.journal.last?["reponse"] as? [String: Bool]) == ["refus": true])
    }

    @Test("la CLI meurt avant d'écrire sa demande : aucune invite, le code de la CLI remonte")
    func enfantMort() async throws {
        let b = BancSession(scenario: ["falsifier": "mort"])
        try await b.ouvrir()
        let a = AutoriteLogicielle()
        let r = await b.client.approuver(Self.demande, capacites: ["lire:infra"], signataire: a)
        guard case .failure(.cli(.connexion, _)) = r else {
            Issue.record("\(r)")
            return
        }
        #expect(a.lots.isEmpty)
    }

    @Test("coffre verrouillé : rien n'est lancé (le rechiffrement lit le perso)")
    func verrouille() async throws {
        let b = BancSession()
        let a = AutoriteLogicielle()
        let r = await b.client.approuver(Self.demande, capacites: ["lire:infra"], signataire: a)
        #expect(r == .failure(.verrouillee))
        #expect(b.journal.isEmpty && a.lots.isEmpty)
    }

    @Test("demande invalide ou aucune capacité : refusé sans rien lancer")
    func gardesAvantLancement() async throws {
        let b = BancSession()
        try await b.ouvrir()
        let a = AutoriteLogicielle()
        let expiree = DemandeAcces(id: String(repeating: "b", count: 16), depuisS: 1000, origine: "x", valide: false,
                                   motif: "demande expirée (plus de 15 minutes)", nom: "vieux", capacitesDemandees: ["journal"],
                                   code: nil)
        #expect(await b.client.approuver(expiree, capacites: ["journal"], signataire: a)
                == .failure(.autorite("demande expirée (plus de 15 minutes)")))
        #expect(await b.client.approuver(Self.demande, capacites: [], signataire: a)
                == .failure(.autorite("au moins une capacité, parmi celles du registre")))
        #expect(await b.client.approuver(Self.demande, capacites: ["tout"], signataire: a)
                == .failure(.autorite("au moins une capacité, parmi celles du registre")))
        #expect(b.journal.filter { $0["commande"] as? String == "approuver" }.isEmpty)
    }

    @Test("révoquer : libellé de révocation, signatures valides ; un registre qui le laisse actif est refusé")
    func revoquer() async throws {
        let b = BancSession()
        try await b.ouvrir()
        let a = AutoriteLogicielle()
        let r = await b.client.revoquer("portable", signataire: a)
        #expect(try r.get().contains("(revocation portable)"))
        #expect(a.raisons == ["révoquer l'appareil « portable »"])
        #expect(try signaturesValides(try #require(b.journal.last), a))

        let b2 = BancSession(scenario: ["falsifier": "actif"])
        try await b2.ouvrir()
        let a2 = AutoriteLogicielle()
        guard case .failure(.autorite(let m)) = await b2.client.revoquer("portable", signataire: a2) else {
            Issue.record("révocation qui laisse actif : passée")
            return
        }
        #expect(m.contains("laisse « portable » actif") && a2.lots.isEmpty)
    }

    @Test("appareils et demandes : lus sans session, décodés")
    func lecture() async throws {
        let b = BancSession()
        let v = try await b.client.appareils().get()
        #expect(v.adopte && v.ancre == "ABCD-EFGH-JKMN-PQRS-TVWX")
        #expect(v.appareils.map(\.nom) == ["mac-mini", "portable"])
        let d = try await b.client.demandes().get()
        #expect(d.map(\.nom) == ["iphone", "vieux"])
        #expect(d[0].codeAffiche == "ABCD-EFGH" && d[1].codeAffiche == nil && !d[1].valide)
        #expect(b.journal.allSatisfy { !Banc.fds($0).contains(3) }, "aucune clé perso pour lire le registre")
    }
}
