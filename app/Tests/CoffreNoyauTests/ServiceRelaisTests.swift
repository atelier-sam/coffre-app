// Le service du relais côté app : ce qu'une requête AUTHENTIFIÉE devient, par la session et la doublure
// de la CLI. Coffre verrouillé ⇒ la fenêtre vient devant, l'attente est BORNÉE, rien n'est lancé.

import Foundation
import Testing
@testable import CoffreNoyau
@testable import CoffreRelais

@Suite("Relais : service côté app")
@MainActor
struct ServiceRelaisTests {
    final class Montrer {
        var fois = 0
    }

    private func service(_ b: BancSession, attente: TimeInterval = 0.3, attenteConfirmation: TimeInterval = 20,
                         journal: JournalMemoire = JournalMemoire(), montrer: Montrer = Montrer()) -> ServiceRelais {
        ServiceRelais(client: b.client, attenteDeverrouillage: attente, attenteConfirmationRemplacement: attenteConfirmation,
                     journal: journal, montrer: { montrer.fois += 1 })
    }

    @Test("recherche, coffre ouvert : `site-find` par la SESSION (clé en 3), métadonnées seules")
    func recherche() async throws {
        let b = BancSession()
        try await b.ouvrir()
        let r = await service(b).traiter(.chercher("banque"))
        guard case .resultats(let liste) = r else {
            Issue.record("\(r)")
            return
        }
        #expect(liste.map(\.name) == ["banque-exemple.test"])
        let appel = try #require(b.journal.last)
        #expect((appel["argv"] as? [String]) == ["--cles-perso-fd", "3", "site-find", "--requete-stdin"])
        #expect((appel["stdin"] as? [String: Any])?["sha256"] as? String == Banc.sha256(Data("banque".utf8)),
                "la requête part sur l'entrée standard, jamais dans argv (ps)")
        #expect(appel["fd3_conforme"] as? Bool == true)
    }

    @Test("enregistrement : `site-add`, le mot de passe et la note sur l'entrée standard, jamais en argument")
    func enregistrement() async throws {
        let b = BancSession()
        try await b.ouvrir()
        let t = BancRelais.temoins
        let s = SaisieSite(url: t.url, identifiant: t.identifiant, motDePasse: t.motDePasse, note: t.note)
        #expect(await service(b).traiter(.enregistrer(s)) == .enregistre(MessagesRelais.ajoute))
        let appel = try #require(b.journal.last)
        let argv = try #require(appel["argv"] as? [String])
        #expect(argv == ["--cles-perso-fd", "3", "site-add", "--url", t.url, "--user", t.identifiant, "--champs-stdin"])
        #expect(!argv.contains { $0.contains(t.motDePasse) || $0.contains(t.note) })
        #expect((appel["cles_champs"] as? [String]) == ["note", "password"])
        let attendu = try JSONSerialization.data(withJSONObject: ["note": t.note, "password": t.motDePasse], options: [.sortedKeys])
        #expect((appel["stdin"] as? [String: Any])?["sha256"] as? String == Banc.sha256(attendu))
    }

    @Test("« mis à jour » quand la CLI le dit")
    func misAJour() async throws {
        let b = BancSession(scenario: ["site_add": "maj"])
        try await b.ouvrir()
        let s = SaisieSite(url: "https://a.test", identifiant: "u", motDePasse: "p", note: "")
        #expect(await service(b).traiter(.enregistrer(s)) == .enregistre(MessagesRelais.misAJour))
        #expect((b.journal.last?["cles_champs"] as? [String]) == ["password"], "note vide : pas envoyée")
    }

    @Test("coffre VERROUILLÉ : fenêtre devant, attente BORNÉE, refus qui le dit, RIEN n'est lancé")
    func verrouilleBorne() async throws {
        let b = BancSession()
        let montrer = Montrer()
        let svc = service(b, attente: 0.3, montrer: montrer)
        let debut = ContinuousClock.now
        // `avecDelai` coupe une attente sans borne (nil) ; la durée n'est bornée que par lui : les suites
        // @MainActor se partagent le fil principal, et une borne serrée mesurerait la charge.
        let r = await avecDelai(8) { await svc.traiter(.chercher("banque")) }
        #expect(r == .erreur(MessagesRelais.verrouille), "attente non bornée, ou mauvais refus : \(String(describing: r))")
        #expect(debut.duration(to: .now) >= .milliseconds(300), "refusé sans avoir attendu le déverrouillage")
        #expect(montrer.fois == 1, "la fenêtre n'est pas venue devant")
        #expect(Banc.debuts(b.etat).isEmpty, "une commande perso a été lancée coffre verrouillé (invite du Mac !)")
        #expect(svc.demandeEnAttente == nil, "l'attente reste affichée après le refus")
    }

    @Test("déverrouillé PENDANT l'attente : la requête repart et aboutit")
    func deverrouillePendantLAttente() async throws {
        let b = BancSession()
        let svc = service(b, attente: 10)
        let requete = Task { await svc.traiter(.enregistrer(SaisieSite(url: "https://a.test", identifiant: "u",
                                                                      motDePasse: "p", note: ""))) }
        while svc.demandeEnAttente == nil { try await Task.sleep(for: .milliseconds(20)) }
        #expect(svc.demandeEnAttente?.contains("enregistrement") == true)
        try await b.ouvrir()
        #expect(await requete.value == .enregistre(MessagesRelais.ajoute))
        #expect(svc.demandeEnAttente == nil)
    }

    @Test("échec de la CLI : dit, avec son sens (code 3 : rien n'est parti)")
    func echecCLI() async throws {
        let b = BancSession(scenario: ["codes": ["site-find": 3, "site-add": 5]])
        try await b.ouvrir()
        let svc = service(b)
        let r1 = await svc.traiter(.chercher("banque"))
        #expect(r1.motif?.contains("rien n'a été envoyé") == true, "\(r1)")
        let r2 = await svc.traiter(.enregistrer(SaisieSite(url: "https://a.test", identifiant: "u", motDePasse: "p", note: "")))
        #expect(r2.motif?.lowercased().contains("issue inconnue") == true, "\(r2)")
    }

    @Test("open-app : la fenêtre vient devant ; épreuve et ping ne touchent pas la session")
    func ouvrirEtDivers() async {
        let b = BancSession()
        let montrer = Montrer()
        let svc = service(b, montrer: montrer)
        #expect(await svc.traiter(.ouvrirApp) == .ok)
        #expect(montrer.fois == 1)
        #expect(await svc.traiter(.epreuvePair) == .epreuve)
        #expect(await svc.traiter(.ping) == .ping(dashboard: true))
        #expect(Banc.debuts(b.etat).isEmpty)
    }

    @Test("JOURNAL : aucun témoin (mot de passe, requête, URL, identifiant, note) sur toute la chaîne")
    func journalSansCorps() async throws {
        let b = BancSession()
        try await b.ouvrir()
        let etat = BancRelais.etatCourt()
        defer { BancRelais.nettoyer(etat) }
        let jApp = JournalMemoire(), jHote = JournalMemoire()
        let svc = service(b, journal: jApp)
        let s = ServeurRelais(etat: etat, verificateur: PairFactice(.accepte), journal: jApp) { q in await svc.traiter(q) }
        try s.demarrer()
        defer { s.arreter() }
        let t = BancRelais.temoins
        let messages = [
            BancRelais.json(["action": "search", "target": "perso", "query": t.requete]),
            BancRelais.json(["target": "perso", "url": t.url, "username": t.identifiant, "password": t.motDePasse, "note": t.note]),
            BancRelais.json(["target": "pro", "url": t.url, "username": t.identifiant, "password": t.motDePasse, "note": t.note]),
            BancRelais.json(["action": t.motDePasse]),
        ]
        for m in messages {
            _ = await BancRelais.hote(message: m, BancRelais.dependances(
                etat: etat, paquet: BancRelais.fauxPaquet(dans: etat), journal: jHote))
        }
        let lignes = jApp.textes + jHote.textes
        #expect(lignes.count >= 8, "le journal est muet : le banc ne prouverait rien (\(lignes.count) lignes)")
        for l in lignes {
            for temoin in BancRelais.tousLesTemoins {
                #expect(!l.contains(temoin), "le journal porte un contenu de message : \(l)")
            }
        }
    }

    // MARK: - Remplacement : détection AVANT écriture, confirmation (task #9)
    //
    // Le jeu de données de la doublure (LOGINS_PERSO) porte une entrée réelle : site
    // « banque-exemple.test », identifiant « alice@exemple.test » (et une SECONDE entrée,
    // « velo-club.exemple », avec le MÊME identifiant — de quoi éprouver que le filtre d'hôte,
    // pas seulement l'identifiant, décide).

    @Test("hôte « à la façon de la CLI » (hoteNaif) : schéma implicite, port/chemin ignorés, « www. » retiré si ≥3 étiquettes")
    func hoteNaif() {
        #expect(ServiceRelais.hoteNaif("https://Exemple.TEST/connexion") == "exemple.test", "minuscules, chemin ignoré")
        #expect(ServiceRelais.hoteNaif("exemple.test/chemin") == "exemple.test", "schéma implicite https, comme la CLI")
        #expect(ServiceRelais.hoteNaif("https://www.exemple.test") == "exemple.test", "« www. » retiré : ≥3 étiquettes")
        #expect(ServiceRelais.hoteNaif("https://www.test") == "www.test", "« www. » GARDÉ : seulement 2 étiquettes (règle de la CLI)")
        #expect(ServiceRelais.hoteNaif("https://exemple.test:8443/chemin?x=1") == "exemple.test", "port et requête ignorés")
        #expect(ServiceRelais.hoteNaif("pas une url") == nil)
        #expect(ServiceRelais.hoteNaif("") == nil)
    }

    @Test("identifiant normalisé (ServiceRelais.normalise) : espaces aux bords retirés, minuscules")
    func normaliseIdentifiant() {
        #expect(ServiceRelais.normalise("  Alice@Exemple.test  ") == "alice@exemple.test")
        #expect(ServiceRelais.normalise("Déjà") == "déjà")
    }

    @Test("remplacement détecté (même site, même identifiant) : CONFIRMÉ → écrit, répond « remplacé (confirmé) »")
    func remplacementConfirme() async throws {
        // `site_add: "maj"` : la CLI (doublure) elle-même dit « mis à jour » pour cette écriture —
        // sans ça la réponse de `site-add` serait `cree:true`, quoi que la détection AVANT écriture
        // ait trouvé (c'est bien la CLI qui écrit, la détection ne fait que demander confirmation).
        let b = BancSession(scenario: ["site_add": "maj"])
        try await b.ouvrir()
        let jApp = JournalMemoire()
        let montrer = Montrer()
        let svc = service(b, journal: jApp, montrer: montrer)
        let s = SaisieSite(url: "https://banque-exemple.test/connexion", identifiant: "alice@exemple.test",
                           motDePasse: "mdp-temoin-remplace-9f21", note: "")
        let requete = Task { await svc.traiter(.enregistrer(s)) }
        while svc.confirmationRemplacement == nil { try await Task.sleep(for: .milliseconds(20)) }
        let confirmation = try #require(svc.confirmationRemplacement)
        #expect(confirmation.site == "banque-exemple.test")
        #expect(confirmation.identifiant == "alice@exemple.test")
        #expect(montrer.fois == 1, "la fenêtre vient devant pour la confirmation")
        #expect(!Banc.journal(b.etat).contains { ($0["argv"] as? [String])?.contains("site-add") == true },
               "RIEN n'est écrit AVANT la confirmation")

        svc.confirmerRemplacement(confirmation.id)
        #expect(await requete.value == .enregistre(MessagesRelais.remplaceConfirme))
        #expect(svc.confirmationRemplacement == nil, "la confirmation ne reste pas affichée une fois tranchée")
        let argv = try #require(Banc.journal(b.etat).last?["argv"] as? [String])
        #expect(argv == ["--cles-perso-fd", "3", "site-add", "--url", s.url, "--user", s.identifiant, "--champs-stdin"],
               "la confirmation accordée écrit bien par site-add")
        #expect(!jApp.textes.contains { $0.contains("mdp-temoin-remplace-9f21") }, "jamais une VALEUR dans le journal")
        #expect(jApp.textes.contains { $0.contains("banque-exemple.test") && $0.contains("alice@exemple.test") },
               "les NOMS (site, identifiant) d'un remplacement CONFIRMÉ sont journalisés")
    }

    @Test("remplacement détecté : REFUSÉ → rien n'est écrit, répond « remplacement refusé »")
    func remplacementRefuse() async throws {
        let b = BancSession()
        try await b.ouvrir()
        let jApp = JournalMemoire()
        let svc = service(b, journal: jApp)
        let s = SaisieSite(url: "https://banque-exemple.test/connexion", identifiant: "alice@exemple.test",
                           motDePasse: "p", note: "")
        let requete = Task { await svc.traiter(.enregistrer(s)) }
        while svc.confirmationRemplacement == nil { try await Task.sleep(for: .milliseconds(20)) }
        let id = try #require(svc.confirmationRemplacement?.id)
        svc.refuserRemplacement(id)
        #expect(await requete.value == .erreur(MessagesRelais.remplacementRefuse))
        #expect(!Banc.journal(b.etat).contains { ($0["argv"] as? [String])?.contains("site-add") == true },
               "refusé : site-add n'est JAMAIS appelé")
        #expect(jApp.textes.contains { $0.contains("remplacement refusé") })
    }

    @Test("remplacement détecté : délai dépassé SANS réponse → expiré, rien n'est écrit")
    func remplacementExpire() async throws {
        let b = BancSession()
        try await b.ouvrir()
        let svc = service(b, attenteConfirmation: 0.2)
        let s = SaisieSite(url: "https://banque-exemple.test/connexion", identifiant: "alice@exemple.test",
                           motDePasse: "p", note: "")
        let r = await avecDelai(8) { await svc.traiter(.enregistrer(s)) }
        #expect(r == .erreur(MessagesRelais.remplacementExpire), "\(String(describing: r))")
        #expect(!Banc.journal(b.etat).contains { ($0["argv"] as? [String])?.contains("site-add") == true })
        #expect(svc.confirmationRemplacement == nil, "la confirmation ne reste pas affichée après expiration")
    }

    @Test("une réponse donnée avant l'échéance compte, même lue après elle")
    func reponseALaLimite() async throws {
        let b = BancSession()
        try await b.ouvrir()
        let svc = service(b, attenteConfirmation: 0.05)
        let s = SaisieSite(url: "https://banque-exemple.test/connexion", identifiant: "alice@exemple.test", motDePasse: "p", note: "")
        let requete = Task { await svc.traiter(.enregistrer(s)) }
        while svc.confirmationRemplacement == nil { await Task.yield() }
        svc.refuserRemplacement(try #require(svc.confirmationRemplacement?.id))
        #expect(await requete.value == .erreur(MessagesRelais.remplacementRefuse))
    }

    @Test("double réponse sur la MÊME confirmation : la première gagne, jamais écrasée")
    func doubleReponseConfirmation() async throws {
        let b = BancSession(scenario: ["site_add": "maj"])
        try await b.ouvrir()
        let svc = service(b)
        let s = SaisieSite(url: "https://banque-exemple.test/connexion", identifiant: "alice@exemple.test",
                           motDePasse: "p", note: "")
        let requete = Task { await svc.traiter(.enregistrer(s)) }
        while svc.confirmationRemplacement == nil { try await Task.sleep(for: .milliseconds(20)) }
        let id = try #require(svc.confirmationRemplacement?.id)
        svc.confirmerRemplacement(id)
        svc.refuserRemplacement(id)  // trop tard : ignoré
        #expect(await requete.value == .enregistre(MessagesRelais.remplaceConfirme))
    }

    @Test("même identifiant, AUTRE site : aucune confirmation (une création reste immédiate)")
    func pasDeConfirmationSiteDifferent() async throws {
        let b = BancSession()
        try await b.ouvrir()
        let svc = service(b)
        let s = SaisieSite(url: "https://completement-different.test/login", identifiant: "alice@exemple.test",
                           motDePasse: "p", note: "")
        #expect(await svc.traiter(.enregistrer(s)) == .enregistre(MessagesRelais.ajoute))
        #expect(svc.confirmationRemplacement == nil)
    }

    @Test("même site, AUTRE identifiant : aucune confirmation")
    func pasDeConfirmationIdentifiantDifferent() async throws {
        let b = BancSession()
        try await b.ouvrir()
        let svc = service(b)
        let s = SaisieSite(url: "https://banque-exemple.test/connexion", identifiant: "quelqu-un-d-autre@exemple.test",
                           motDePasse: "p", note: "")
        #expect(await svc.traiter(.enregistrer(s)) == .enregistre(MessagesRelais.ajoute))
        #expect(svc.confirmationRemplacement == nil)
    }

    // MARK: - Clés de service et état d'un compte (extension v2)

    private let cle = SaisieCle(service: "nordvpn", champ: "token_api", valeur: "e9c4-temoin-7f21", page: "my.nordaccount.com")

    @Test("clé neuve : `add` sans --force, la valeur sur l'entrée standard, la page en motif, aucune question")
    func cleNeuve() async throws {
        let b = BancSession()
        try await b.ouvrir()
        let svc = service(b)
        #expect(await svc.traiter(.rangerCle(cle)) == .enregistre(MessagesRelais.clePosee(cle)))
        let appel = try #require(b.journal.last { ($0["argv"] as? [String])?.contains("add") == true })
        let argv = try #require(appel["argv"] as? [String])
        #expect(argv.contains("rangée depuis Chrome (my.nordaccount.com)"))
        #expect(!argv.contains("--force") && !argv.contains { $0.contains(cle.valeur) })
        #expect((appel["stdin"] as? [String: Any])?["sha256"] as? String == Banc.sha256(Data(cle.valeur.utf8)))
    }

    @Test("clé existante : rien n'est remplacé sans confirmation dans l'app", arguments: [true, false])
    func cleExistante(accepte: Bool) async throws {
        let b = BancSession(scenario: ["add": "existe"])
        try await b.ouvrir()
        let svc = service(b)
        let requete = Task { await svc.traiter(.rangerCle(cle)) }
        while svc.confirmationRemplacement == nil { try await Task.sleep(for: .milliseconds(20)) }
        let c = try #require(svc.confirmationRemplacement)
        #expect(c.site == "nordvpn" && c.identifiant == "token_api")
        if accepte { svc.confirmerRemplacement(c.id) } else { svc.refuserRemplacement(c.id) }
        #expect(await requete.value == (accepte ? .enregistre(MessagesRelais.cleRemplacee(cle)) : .erreur(MessagesRelais.remplacementRefuse)))
        #expect(b.journal.contains { ($0["argv"] as? [String])?.contains("--force") == true } == accepte)
    }

    @Test("clé déjà au coffre sous un autre nom : on dit où, coffre verrouillé compris, et rien ne s'écrit")
    func cleDejaRangee() async throws {
        let b = BancSession(scenario: ["connue": [["service": "nord", "champ": "jeton"]]])
        let montrer = Montrer()
        let svc = service(b, montrer: montrer)
        let connue = ReponseRelais.connues([ServiceConnu(service: "nord", champs: ["jeton"])])
        #expect(await svc.traiter(.cleConnue(cle.valeur)) == connue)
        #expect(await svc.traiter(.rangerCle(cle)) == connue)
        #expect(montrer.fois == 0)
        #expect(!b.journal.contains { ($0["argv"] as? [String])?.contains("add") == true })
        #expect(!b.journal.contains { ($0["argv"] as? [String])?.contains { $0.contains(cle.valeur) } == true })
    }

    @Test("services : des NOMS, coffre verrouillé compris, sans faire venir la fenêtre")
    func servicesConnus() async throws {
        let b = BancSession()
        let montrer = Montrer()
        guard case .services(let l) = await service(b, montrer: montrer).traiter(.services) else {
            Issue.record("pas une liste de services")
            return
        }
        #expect(!l.isEmpty && l.allSatisfy { !$0.service.isEmpty && !$0.champs.isEmpty })
        #expect(montrer.fois == 0)
    }

    @Test("état d'un compte : absent, différent, identique ; verrouillé, il le dit sans rien lancer")
    func etatDUnCompte() async throws {
        let b = BancSession()
        let montrer = Montrer()
        let svc = service(b, montrer: montrer)
        func etat(_ hote: String, _ mdp: String) async -> ReponseRelais {
            await svc.traiter(.etatCompte(SaisieSite(url: "https://\(hote)/login", identifiant: "alice@exemple.test", motDePasse: mdp, note: "")))
        }
        #expect(await etat("banque-exemple.test", "x") == .etat(.verrouille))
        #expect(montrer.fois == 0 && Banc.debuts(b.etat).isEmpty)
        try await b.ouvrir()
        #expect(await etat("inconnu.test", "x") == .etat(.absent))
        #expect(await etat("banque-exemple.test", "x") == .etat(.different))
        let argv = try #require(b.journal.last?["argv"] as? [String])
        let id = try #require(argv.firstIndex(of: "--id").map { argv[$0 + 1] })
        #expect(await etat("banque-exemple.test", "valeur-de-test-" + id.prefix(6)) == .etat(.identique))
    }

    @Test("messages de l'extension v2 : refus des noms et des pages qui pourraient glisser en argument ou porter un secret")
    func messagesV2() {
        func a(_ o: [String: Any]) -> AnalyseRelais { AnalyseRelais.analyser(BancRelais.json(o)).analyse }
        let bon = ["action": "save-service", "service": "nordvpn", "champ": "token_api", "value": " v ", "page": "my.nordaccount.com"]
        #expect(a(bon) == .requete(.rangerCle(SaisieCle(service: "nordvpn", champ: "token_api", valeur: "v", page: "my.nordaccount.com"))))
        for (k, v) in [("service", "--force"), ("champ", "a b"), ("value", "  "), ("page", "x.test/?token=1")] {
            #expect(a(bon.merging([k: v]) { $1 }).estRefus, "\(k) = \(v)")
        }
        for q: RequeteRelais in [.services, .cleConnue(cle.valeur), .rangerCle(cle), .etatCompte(SaisieSite(url: "https://a.test", identifiant: "u", motDePasse: "p", note: ""))] {
            #expect(AnalyseRelais.analyser(q.corps()).analyse == .requete(q), "la forme de l'hôte est relue par la même règle")
        }
        for r: ReponseRelais in [.services([ServiceConnu(service: "a", champs: ["b"])]), .etat(.different)] {
            #expect(ReponseRelais.depuis(r.json()) == r)
        }
    }
}
