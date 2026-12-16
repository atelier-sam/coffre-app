// `EntreeInventaire`, le classement `Inventaire.classer`, le badge `Inventaire.utilisableParAgents`
// et `ClientCoffre.inventaire` / `inventaireInfra` : ce que la liste UNIQUE de Coffre.app lit.
//
// Aucun appel réel : la doublure (Doublure/coffre) rend une liste de TEST — deux entrées d'un même
// hôte (la clé infra ET le compte perso, que la fiche réunit), un autre hôte, deux « à ranger ». On
// prouve : le décodage, le groupement par hôte, « à ranger » séparé, le badge posé sur l'infra
// SEULEMENT, et le fait que l'infra reste lisible verrou fermé quand le tout ne l'est pas.

import Foundation
import Testing
@testable import CoffreNoyau

@Suite("Inventaire — la liste unique")
@MainActor
struct InventaireTests {

    @Test("la liste unique se décode et réunit perso + infra (session ouverte)")
    func decodeToutOuverte() async throws {
        let b = BancSession()
        try await b.ouvrir()
        let entrees = try #require(try? await b.client.inventaire().get())
        #expect(!entrees.isEmpty)
        #expect(Set(entrees.map { $0.perimetre }) == Set(["perso", "infra"]),
                "la liste unique mêle les deux périmètres")
        // Deux entrées d'un même hôte y figurent (git.exemple) : le cœur de la fiche par adresse.
        #expect(entrees.filter { $0.hote == "git.exemple" }.count == 2)
    }

    @Test("classer groupe par hôte, « à ranger » à part, compte de connexion avant clés du service")
    func classement() throws {
        let e = [
            EntreeInventaire(id: "1", hote: "git.exemple", libelle: "gitea / admin", identifiant: "alice", perimetre: "infra", hasPassword: true),
            EntreeInventaire(id: "2", hote: "git.exemple", libelle: "git.exemple", identifiant: "alice-perso", perimetre: "perso", hasPassword: true),
            EntreeInventaire(id: "3", hote: "aaa.exemple", libelle: "aaa", identifiant: "x", perimetre: "perso", hasPassword: true),
            EntreeInventaire(id: "4", hote: "", groupe: "", libelle: "Note", identifiant: "", perimetre: "perso", hasPassword: true),
            EntreeInventaire(id: "5", hote: "", groupe: "ovh", service: "ovh", champ: "api_key", libelle: "ovh / api_key", identifiant: "", perimetre: "infra", hasPassword: true),
        ]
        let c = Inventaire.classer(e)
        // Mutation « ne pas grouper par hôte » tuée : git.exemple réunit 2 entrées en UN groupe.
        let git = try #require(c.groupes.first { $0.hote == "git.exemple" })
        #expect(git.entrees.count == 2)
        // Dans le groupe, le compte de connexion (perso) vient AVANT la clé du service (infra).
        #expect(git.entrees.first?.perimetre == "perso")
        // Hôtes triés alpha, « à ranger » (hôte vide) hors des groupes.
        #expect(c.groupes.map { $0.hote } == ["aaa.exemple", "git.exemple", "ovh"])
        #expect(c.groupes.allSatisfy { !$0.hote.isEmpty })
        #expect(c.aRanger.map { $0.id } == ["4"])
    }

    @Test("un service sans adresse fait UN groupe, dont les clés s'appellent par leur champ")
    func serviceSansAdresse() async throws {
        // Par la doublure : la liste réelle telle que l'app la lit (agent_pilote, six clés, sans URL).
        let b = BancSession()
        try await b.ouvrir()
        let entrees = try #require(try? await b.client.inventaire().get())
        let c = Inventaire.classer(entrees)
        // Mutation « grouper par hôte » (l'ancien rangement) tuée ici : agent_pilote éclaterait dans
        // « à ranger », six lignes au lieu d'une.
        let ap = try #require(c.groupes.first { $0.hote == "agent_pilote" })
        #expect(ap.entrees.count == 6)
        #expect(ap.estService)
        #expect(ap.utilisableParAgents)
        #expect(!c.aRanger.contains { $0.service == "agent_pilote" })
        #expect(ap.entrees.allSatisfy { $0.nomCourt == $0.champ && !$0.champ.contains("/") })
        // Une adresse n'est PAS un service, même quand une clé infra y est rattachée.
        let git = try #require(c.groupes.first { $0.hote == "git.exemple" })
        #expect(!git.estService)
        // Seule la note (ni adresse ni service) reste « à ranger ».
        #expect(c.aRanger.map { $0.libelle } == ["Note d'essai"])
    }

    @Test("une ligne sans `groupe` (CLI d'avant) retombe sur l'hôte, jamais sur une règle recalculée")
    func decodageSansGroupe() throws {
        let json = #"[{"id":"x","hote":"h.exemple","libelle":"l","identifiant":"","perimetre":"perso","has_password":true}]"#
        let e = try JSONDecoder().decode([EntreeInventaire].self, from: Data(json.utf8))
        #expect(e.first?.groupe == "h.exemple")
        #expect(e.first?.service == "" && e.first?.champ == "")
    }

    @Test("le badge « Utilisable par les agents » ne se pose que sur l'infra")
    func badgeInfraSeulement() {
        let infra = EntreeInventaire(id: "1", hote: "h.exemple", libelle: "l", identifiant: "", perimetre: "infra", hasPassword: true)
        let perso = EntreeInventaire(id: "2", hote: "h.exemple", libelle: "l", identifiant: "", perimetre: "perso", hasPassword: true)
        // Mutation « badge mis sur perso » tuée ici.
        #expect(Inventaire.utilisableParAgents(infra))
        #expect(!Inventaire.utilisableParAgents(perso))
        #expect(infra.estInfra && !perso.estInfra)
        #expect(infra.cible == .pro && perso.cible == .perso)
        // Un groupe porte le badge dès qu'UNE entrée est infra ; un groupe tout-perso ne le porte pas.
        #expect(GroupeHote(hote: "h.exemple", entrees: [infra, perso]).utilisableParAgents)
        #expect(!GroupeHote(hote: "h.exemple", entrees: [perso]).utilisableParAgents)
    }

    @Test("verrou fermé : l'infra reste lisible sans session, le tout ne l'est pas")
    func verrouFerme() async throws {
        let b = BancSession()  // session verrouillée
        #expect(!b.session.estOuverte)
        // L'infra se lit SANS session (les secrets que les agents utilisent), et n'expose aucune
        // entrée perso — la doublure s'arrêterait en 97 si le chemin infra tentait de lire le perso.
        let infra = try #require(try? await b.client.inventaireInfra().get())
        #expect(!infra.isEmpty)
        #expect(infra.allSatisfy { $0.perimetre == "infra" })
        // La liste COMPLÈTE exige la session : verrouillée ⇒ rien n'est lancé.
        let tout = await b.client.inventaire()
        #expect(tout == .failure(.verrouillee))
    }

    @Test("le lien ouvre l'URL RÉELLE d'une entrée, sinon http en local et https ailleurs")
    func adresseAOuvrir() {
        let e = { (u: String) in EntreeInventaire(id: "x", hote: "h", url: u, libelle: "l", identifiant: "", perimetre: "infra", hasPassword: true) }
        // Mutation « toujours https:// + hôte » tuée : NPM ne parle que http sur son port.
        #expect(Inventaire.adresseAOuvrir(hote: "10.0.0.1:81", entrees: [e("http://10.0.0.1:81/login")])?.absoluteString
                == "http://10.0.0.1:81/login")
        #expect(Inventaire.adresseAOuvrir(hote: "travels.exemple.fr", entrees: [e("https://travels.exemple.fr/carnets")])?.absoluteString
                == "https://travels.exemple.fr/carnets")
        // Sans URL web connue : déduite de l'hôte.
        #expect(Inventaire.adresseAOuvrir(hote: "10.0.0.5:3200", entrees: [e("")])?.absoluteString == "http://10.0.0.5:3200/")
        #expect(Inventaire.adresseAOuvrir(hote: "cloud.exemple.fr", entrees: [e("")])?.absoluteString == "https://cloud.exemple.fr/")
        // Ce qui n'est pas web ne s'ouvre pas.
        #expect(Inventaire.adresseAOuvrir(hote: "android:com.app", entrees: [e("android://x@com.app")]) == nil)
        #expect(Inventaire.adresseAOuvrir(hote: "agent_pilote", entrees: [e("")]) == nil)
        #expect(Inventaire.adresseAOuvrir(hote: "livebox", entrees: [e("")]) == nil)
    }

    @Test("le filtre cherche aussi dans l'hôte et l'adresse (cas caisse du 12/11)")
    func filtreAdresse() {
        // `caisse_suivi` : rangé sous son SERVICE (groupe), le domaine n'est QUE dans hôte et url.
        let infra = EntreeInventaire(id: "1", hote: "caisse.exemple", groupe: "caisse_suivi", service: "caisse_suivi",
                                     champ: "login", url: "https://caisse.exemple/", libelle: "caisse_suivi / login",
                                     identifiant: "alice", perimetre: "infra", hasPassword: true)
        let autre = EntreeInventaire(id: "2", hote: "git.exemple", libelle: "gitea / admin", identifiant: "x",
                                     perimetre: "infra", hasPassword: true)
        let tout = [infra, autre]
        #expect(Inventaire.filtrer(tout, requete: "caisse.exemple").map(\.id) == ["1"], "domaine trouvé par l'hôte")
        #expect(Inventaire.filtrer(tout, requete: "  HTTPS://CAISSE ").map(\.id) == ["1"], "casse et espaces ignorés, adresse lue")
        #expect(Inventaire.filtrer(tout, requete: "gitea").map(\.id) == ["2"], "le libellé reste cherché")
        #expect(Inventaire.filtrer(tout, requete: "").map(\.id) == ["1", "2"], "requête vide : tout, même ordre")
        #expect(Inventaire.filtrer(tout, requete: "atelier-cm").isEmpty)
    }
}
