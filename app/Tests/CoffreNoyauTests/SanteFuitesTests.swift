// `ClientCoffre.santeFuites` et le modèle `RapportFuites` : ce que la vue Santé lit.
//
// Aucun appel réseau réel : la doublure (Doublure/coffre) rend un rapport de TEST (un fuité, un
// sûr, un en erreur réseau). On prouve que la forme est décodée, et surtout qu'une erreur réseau
// ne se compte JAMAIS comme « sûr » (mémoire « jamais de faux état »).

import Foundation
import Testing
@testable import CoffreNoyau

@Suite("Santé — mots de passe fuités")
@MainActor
struct SanteFuitesTests {
    @Test("le rapport se décode, avec ses trois états (fuité, sûr, erreur réseau)")
    func decodeLesTroisEtats() async throws {
        let b = BancSession()
        let r = try #require(try? await b.client.santeFuites(.pro).get())
        #expect(r.cible == "pro")
        #expect(r.total == 3 && r.fuites == 1 && r.erreurs == 1)

        let parNom = Dictionary(uniqueKeysWithValues: r.entrees.map { ($0.name, $0) })
        let fuite = try #require(parNom["banque-exemple.test"])
        #expect(fuite.estFuite && fuite.fuites == 1523 && !fuite.enErreur)

        let sur = try #require(parNom["forum.exemple"])
        #expect(!sur.estFuite && !sur.enErreur && sur.fuites == 0)

        let erreur = try #require(parNom["impots.exemple.test"])
        #expect(erreur.enErreur && erreur.fuites == nil && !erreur.estFuite,
                "une erreur réseau n'est ni fuitée ni sûre")
    }

    @Test("une erreur réseau ne se compte jamais comme « sûr »")
    func erreurReseauJamaisSure() async throws {
        let b = BancSession()
        let r = try #require(try? await b.client.santeFuites(.pro).get())
        // Ce que la vue affiche comme « sûrs » : contrôlés, sans fuite, SANS erreur.
        let surs = r.total - r.fuites - r.erreurs
        #expect(surs == 1, "l'entrée en erreur réseau ne gonfle pas le compte des « sûrs »")
        #expect(r.entrees.filter { $0.enErreur }.allSatisfy { $0.fuites == nil })
    }

    @Test("la fusion privé + infra additionne les comptes de la CLI et réunit les entrées")
    func fusionDesDeuxMagasins() {
        let e = { (id: String, f: Int?, st: String) in
            RapportFuites.Entree(id: id, name: id, username: "", fuites: f, statut: st) }
        let prive = RapportFuites(cible: "perso", total: 3, fuites: 1, erreurs: 1,
                                  entrees: [e("a", 5, "verifie"), e("b", 0, "verifie"), e("c", nil, "erreur_reseau")])
        let infra = RapportFuites(cible: "pro", total: 2, fuites: 2, erreurs: 0,
                                  entrees: [e("d", 3, "verifie"), e("f", 9, "verifie")])
        let r = RapportFuites.fusion([prive, infra])
        // Mutation « ne garder que le premier rapport » tuée : l'infra compte.
        #expect(r.total == 5 && r.fuites == 3 && r.erreurs == 1)
        #expect(r.entrees.map(\.id) == ["a", "b", "c", "d", "f"])
        #expect(r.entrees.filter(\.estFuite).count == 3)
        #expect(r.cible == "perso+pro")
        // Un seul magasin : la fusion est l'identité (coffre privé verrouillé ⇒ l'infra seule).
        #expect(RapportFuites.fusion([infra]) == infra)
    }

    @Test("l'avancement arrive EN DIRECT, en lignes complètes, sans les avertissements")
    func avancementEnDirect() async throws {
        let b = BancSession()
        let recus = Recueil()
        let r = await b.client.santeFuites(.pro) { a in recus.ajouter(a) }
        let fin = Date()
        let rapport = try #require(try? r.get())
        #expect(rapport.repris == 1)
        let vus = recus.tous
        // Mutation « transmettre les lignes coupées » tuée : « progression lec » seul ne s'analyse pas,
        // et la ligne recollée doit arriver UNE fois.
        #expect(vus.map(\.0) == [AvancementFuites(phase: .repris, faits: 1, total: 3),
                                 AvancementFuites(phase: .lecture, faits: 2, total: 2),
                                 AvancementFuites(phase: .hibp, faits: 1, total: 2),
                                 AvancementFuites(phase: .hibp, faits: 2, total: 2)])
        // Mutation « lire stderr à la fin seulement » tuée : la doublure attend 0,6 s après sa
        // dernière ligne ; en direct, elle est reçue bien avant la fin de la commande.
        let derniere = try #require(vus.last?.1)
        #expect(fin.timeIntervalSince(derniere) > 0.3, "l'avancement doit arriver PENDANT la commande")
    }

    @Test("une ligne d'avancement s'analyse strictement ; toute autre ligne rend nil")
    func analyseStricte() {
        #expect(AvancementFuites.analyser("progression lecture 3 10") == AvancementFuites(phase: .lecture, faits: 3, total: 10))
        for mauvaise in ["progression lecture 3", "progression lecture 3 10 extra", "progression inconnue 1 2",
                         "progression hibp 5 4", "progression hibp -1 4", "avertissement : lecture 3 10",
                         "progression  hibp 1 2", "progression hibp 1 2 ", "progression hibp ١ 2"] {
            #expect(AvancementFuites.analyser(mauvaise) == nil, "« \(mauvaise) » ne doit pas devenir un avancement")
        }
    }

    @Test("le suivi d'un coffre : indéterminé sans total, monotone, complet quand tout est repris")
    func suiviDUnCoffre() {
        var s = SuiviFuites()
        #expect(s.fraction == nil, "pas de total : pas de pourcentage inventé")
        #expect(s.libelle == "préparation…")
        s.appliquer(AvancementFuites(phase: .repris, faits: 6, total: 10))
        #expect(s.fraction == 0.6)
        s.appliquer(AvancementFuites(phase: .lecture, faits: 2, total: 4))
        #expect(s.fraction == 0.7)                       // 6 + 4 × (0,5 + 0) / 2
        s.appliquer(AvancementFuites(phase: .lecture, faits: 1, total: 4))  // arrivée en retard
        #expect(s.fraction == 0.7, "une ligne plus ancienne ne fait jamais reculer la barre")
        s.appliquer(AvancementFuites(phase: .lecture, faits: 4, total: 4))
        s.appliquer(AvancementFuites(phase: .hibp, faits: 3, total: 3))
        #expect(s.fraction == 1)
        #expect(s.libelle.contains("6 repris") && s.libelle.contains("3 / 3"))
        var tout = SuiviFuites()
        tout.appliquer(AvancementFuites(phase: .repris, faits: 5, total: 5))
        #expect(tout.fraction == 1, "tout repris : fini tout de suite")
    }
}

/// Recueille des avancements reçus sur un fil de fond, avec leur instant d'arrivée.
final class Recueil: @unchecked Sendable {
    private let verrou = NSLock()
    private var elements: [(AvancementFuites, Date)] = []
    func ajouter(_ a: AvancementFuites) { verrou.lock(); elements.append((a, Date())); verrou.unlock() }
    var tous: [(AvancementFuites, Date)] { verrou.lock(); defer { verrou.unlock() }; return elements }
}
