// Remplir dans Chrome, côté app : qui obtient le couple, et après quelle preuve (docs/securite/remplissage-chrome.md). La règle
// « même site » est celle de la CLI, éprouvée dans cli/tests/test_remplissage.py et lib/identite/tests/test_sites.py.

import Foundation
import Testing
@testable import CoffreNoyau
@testable import CoffreRelais

@Suite("Relais : remplir dans Chrome")
@MainActor
struct RemplissageTests {
    static let page = PageQuiDemande(cadres: ["https://banque-exemple.test"])
    static let id = String(repeating: "a", count: 32)

    /// Répond ce qu'on lui dit et garde les raisons affichées.
    final class FaussePresence: @unchecked Sendable {
        private let verrou = NSLock()
        private var lues: [String] = []
        private let reponse: Bool
        private let pendant: (@Sendable () async -> Void)?
        init(_ r: Bool, pendant: (@Sendable () async -> Void)? = nil) { reponse = r; self.pendant = pendant }
        var raisons: [String] { verrou.withLock { lues } }
        var demander: Presence {
            { raison in
                self.verrou.withLock { self.lues.append(raison) }
                await self.pendant?()
                return self.reponse
            }
        }
    }

    private func service(_ b: BancSession, _ p: FaussePresence, _ j: JournalMemoire = JournalMemoire()) -> ServiceRelais {
        ServiceRelais(client: b.client, journal: j, presence: p.demander, montrer: {})
    }

    private func lancees(_ b: BancSession, _ commande: String) -> Int {
        Banc.journal(b.etat).count { ($0["argv"] as? [String])?.contains(commande) == true }
    }

    @Test("une empreinte par site et par ouverture ; verrouiller l'oublie")
    func uneEmpreinteParOuverture() async throws {
        let b = BancSession()
        try await b.ouvrir()
        let p = FaussePresence(true), j = JournalMemoire()
        let svc = service(b, p, j)
        guard case .comptes(let c, approuve: false) = await svc.traiter(.comptesDuSite(Self.page)) else { Issue.record("liste"); return }
        #expect(c.comptes.map(\.identifiant) == ["alice@exemple.test"])
        #expect(p.raisons.isEmpty, "lister ne demande rien")
        let attendu = ReponseRelais.couple(CoupleARemplir(identifiant: "alice@exemple.test", motDePasse: "valeur-remplie-de-test"))
        #expect(await svc.traiter(.remplir(Self.page, id: Self.id)) == attendu)
        #expect(await svc.traiter(.remplir(Self.page, id: Self.id)) == attendu)
        #expect(p.raisons.count == 1)
        #expect(p.raisons.first?.contains("banque-exemple.test") == true, "la question nomme le site")
        guard case .comptes(_, approuve: true) = await svc.traiter(.comptesDuSite(Self.page)) else { Issue.record("approuvé"); return }
        #expect(lancees(b, "site-comptes") == 1, "la liste est gardée le temps de choisir")

        b.session.verrouiller(.bouton)
        #expect(await svc.traiter(.remplir(Self.page, id: Self.id)) == .etat(.verrouille))
        #expect(await svc.traiter(.comptesDuSite(Self.page)) == .etat(.verrouille))
        try await b.ouvrir()
        _ = await svc.traiter(.remplir(Self.page, id: Self.id))
        #expect(p.raisons.count == 2, "rouvert : l'accord se redemande")
        #expect(!j.textes.contains { $0.contains("valeur-remplie") || $0.contains("alice@") })
    }

    @Test("refusé, autre page, autre compte, verrouillé pendant la question : rien ne sort")
    func refus() async throws {
        let b = BancSession()
        try await b.ouvrir()
        let non = FaussePresence(false)
        let svc = service(b, non)
        #expect(await svc.traiter(.remplir(Self.page, id: Self.id)) == .erreur(MessagesRelais.remplissageRefuse))
        let etrangere = PageQuiDemande(cadres: ["https://banque-exemple.test", "https://mechant.test"])
        #expect(await svc.traiter(.remplir(etrangere, id: Self.id)) == .erreur(MessagesRelais.pageRefusee))
        #expect(await svc.traiter(.remplir(Self.page, id: String(repeating: "b", count: 32))) == .erreur(MessagesRelais.compteDUnAutreSite))
        #expect(non.raisons.count == 1, "une page ou un compte refusés ne posent aucune question")

        let session = b.session
        let tard = FaussePresence(true, pendant: { await session.verrouiller(.bouton) })
        #expect(await service(b, tard).traiter(.remplir(Self.page, id: Self.id)) == .etat(.verrouille))
        #expect(lancees(b, "site-remplir") == 0)
    }

    @Test("protocole : aller et retour, formes fermées, le couple ne s'écrit pas en clair dans un journal")
    func protocole() {
        for q in [RequeteRelais.comptesDuSite(Self.page), .remplir(Self.page, id: Self.id)] {
            #expect(AnalyseRelais.analyser(q.corps()).analyse == .requete(q))
        }
        for m in [#"{"action":"site-fill","cadres":["https://a.test"],"id":"x"}"#, #"{"action":"site-accounts","cadres":[]}"#,
                  #"{"action":"site-accounts","cadres":"https://a.test"}"#, #"{"action":"site-accounts"}"#] {
            guard case .refus = AnalyseRelais.analyser(Data(m.utf8)).analyse else { Issue.record("accepté : \(m)"); continue }
        }
        let comptes = ComptesDuSite(site: "a.test", comptes: [CompteDuSite(id: Self.id, identifiant: "u", hote: "b.a.test", exact: false)])
        let couple = CoupleARemplir(identifiant: "u", motDePasse: "temoin-9f21")
        for r in [ReponseRelais.comptes(comptes, approuve: true), .couple(couple)] { #expect(ReponseRelais.depuis(r.json()) == r) }
        #expect(!"\(ReponseRelais.couple(couple))".contains("temoin-9f21"))
        #expect(!String(reflecting: couple).contains("temoin-9f21"))
    }
}
