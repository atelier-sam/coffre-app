import Foundation

// Les gestes de l'assistant « Mise en service » tels que la CLI les rend (API § 8.3). Chaque sortie est UN objet JSON
// sur stdout ; on n'en décode que ce que l'écran montre ou décide. Aucune ne porte une valeur du coffre.

/// `coffre mise-en-service admin`.
public struct ResultatAdmin: Decodable, Equatable, Sendable {
    /// « pose » ou « deja ».
    public let admin: String
}

/// `coffre mise-en-service cle-papier` : la clé PUBLIQUE de secours et ce que l'essai a relu.
public struct ResultatClePapier: Decodable, Equatable, Sendable {
    public struct Essai: Decodable, Equatable, Sendable {
        public let deja: Bool
        public let date: String?
        public let transition: Int?
        public let site: Bool?
        /// Ce que l'essai a relu, ligne par ligne : des noms d'entrées et des empreintes, jamais une valeur (API § 8.3).
        public let lignes: [String]
    }

    public let secours: String
    public let secoursEcrit: Bool
    public let essai: Essai

    enum CodingKeys: String, CodingKey {
        case secours, essai
        case secoursEcrit = "secours_ecrit"
    }
}

/// `coffre mise-en-service plan`.
public struct PlanPrepare: Decodable, Equatable, Sendable {
    public struct IdentiteNeuve: Decodable, Equatable, Sendable {
        public let chemin: String
        public let age: String
        public let creee: Bool
    }

    /// Le fichier que la CLI a écrit (600) et que `coffre appareils fonder --plan` relira.
    public let chemin: String
    public let sha256: String
    public let ecrit: Bool
    /// L'ancre telle que la CLI la calcule : l'app la RECALCULE depuis le plan et refuse tout écart.
    public let ancre: String
    public let identiteNeuve: IdentiteNeuve
    /// Entrées à rechiffrer, par magasin.
    public let rechiffre: [String: Int]

    enum CodingKeys: String, CodingKey {
        case chemin, sha256, ecrit, ancre, rechiffre
        case identiteNeuve = "identite_neuve"
    }

    /// L'ancre sans groupes ni casse, pour la comparer à celle de l'app.
    public static func normaliser(_ ancre: String) -> String {
        ancre.uppercased().filter { $0 != "-" && !$0.isWhitespace }
    }
}

/// `coffre mise-en-service bascule [--retour]` : le Mac passe sur sa nouvelle identité age (API § 8.3).
public struct ResultatBascule: Decodable, Equatable, Sendable {
    /// Ce que la CLI a PROUVÉ : l'identité ouvre `cles/secret.age` épinglé et une entrée infra tirée au hasard, sceau
    /// vérifié. Un identifiant court d'entrée, jamais une valeur.
    public struct Preuve: Decodable, Equatable, Sendable {
        public let secretAge: Bool
        public let entree: String?

        enum CodingKeys: String, CodingKey {
            case secretAge = "secret_age"
            case entree
        }
    }

    /// « faite », « deja », « retour » ou « retour-deja ».
    public let bascule: String
    public let age: String
    /// Faite AVANT de déplacer quoi que ce soit ; `nil` à la reprise d'une bascule coupée (déjà déplacée).
    public let preuveAvant: Preuve?
    public let preuveApres: Preuve?

    enum CodingKeys: String, CodingKey {
        case bascule, age
        case preuveAvant = "preuve_avant"
        case preuveApres = "preuve_apres"
    }

    public var estRetour: Bool { bascule == "retour" || bascule == "retour-deja" }
}

/// `coffre mise-en-service serveur a-blanc` : ce que le synchroniseur écrirait, sans rien écrire.
public struct ABlanc: Decodable, Equatable, Sendable {
    public struct Ligne: Decodable, Equatable, Sendable {
        public let fichier: String
        /// « + », « - » ou « = ».
        public let op: String
        public let texte: String
    }

    public struct Acces: Decodable, Equatable, Sendable, Identifiable {
        public let nom: String
        /// « + », « = », « - » ou « absent ».
        public let op: String
        public let actif: Bool
        public let moi: Bool
        public var id: String { nom }
    }

    public let resume: String?
    public let fichiers: [String]
    public let migration: Bool
    public let dormant: Bool
    public let lignes: [Ligne]
    public let codeSynchroniseur: Int
    public let acces: [Acces]

    enum CodingKeys: String, CodingKey {
        case resume, fichiers, migration, dormant, lignes, acces
        case codeSynchroniseur = "code_synchroniseur"
    }

    /// Y a-t-il quelque chose à écrire ? (« Appliquer » reste permis sans changement : les gestes sont idempotents.)
    public var changements: Bool { lignes.contains { $0.op != "=" } || acces.contains { $0.op == "+" || $0.op == "-" } }
}

extension ClientCoffre {
    /// Le décodeur des sorties de l'assistant : une sortie qui n'est pas un objet de la forme attendue est « illisible »,
    /// jamais devinée.
    private func decoder<T: Decodable>(_ type: T.Type, _ r: Result<ResultatCLI, ErreurCommande>) -> Result<T, ErreurCommande> {
        r.flatMap { res in
            guard let v = try? JSONDecoder().decode(T.self, from: res.sortie) else { return .failure(.illisible) }
            return .success(v)
        }
    }

    private func objet(_ r: Result<ResultatCLI, ErreurCommande>) -> Result<Void, ErreurCommande> {
        r.flatMap { res in
            guard (try? JSONSerialization.jsonObject(with: res.sortie)) is [String: Any] else { return .failure(.illisible) }
            return .success(())
        }
    }

    /// L'état de chaque étape, déduit des faits (API § 8.2). `synchroniser` : un fetch d'abord (sinon : l'état du clone).
    public func etatMiseEnService(synchroniser: Bool = false) async -> Result<EtatMiseEnService, ErreurCommande> {
        let args = ["mise-en-service", "etat"] + (synchroniser ? ["--synchroniser"] : [])
        switch await executer(.pro, args, borne: BornesCLI.etatMiseEnService) {
        case .failure(let e): return .failure(e)
        case .success(let r):
            switch EtatMiseEnService.lire(r.sortie) {
            case .success(let e): return .success(e)
            case .failure(let refus): return .failure(.horsContrat(refus.description))
            }
        }
    }

    public func miseEnServiceAdmin() async -> Result<ResultatAdmin, ErreurCommande> {
        decoder(ResultatAdmin.self, await executer(.pro, ["mise-en-service", "admin"], borne: BornesCLI.geste))
    }

    /// La clé papier part par un TUBE neuf (`ClePapier.ouvrirTube`), jamais par argv, environnement ni entrée standard.
    /// Le tampon reste à l'appelant : il décide de l'effacer (succès final, refus) ou de le garder (hôte absent).
    public func miseEnServiceClePapier(_ cle: ClePapier) async -> Result<ResultatClePapier, ErreurCommande> {
        let tube: DescripteurPossede
        switch cle.ouvrirTube() {
        case .success(let t): tube = t
        case .failure(let refus): return .failure(.autorite(refus.description))
        }
        let args = ["mise-en-service", "cle-papier", "--cle-papier-fd", String(LanceurCLI.fdClePapier)]
        return decoder(ResultatClePapier.self,
                       await executer(.pro, args, borne: BornesCLI.geste, clePapier: tube))
    }

    public func miseEnServicePlan() async -> Result<PlanPrepare, ErreurCommande> {
        decoder(PlanPrepare.self, await executer(.pro, ["mise-en-service", "plan"], borne: BornesCLI.geste))
    }

    public func miseEnServiceABlanc() async -> Result<ABlanc, ErreurCommande> {
        decoder(ABlanc.self, await executer(.pro, ["mise-en-service", "serveur", "a-blanc"], borne: BornesCLI.geste))
    }

    public func miseEnServiceMigrer() async -> Result<Void, ErreurCommande> {
        objet(await executer(.pro, ["mise-en-service", "serveur", "migrer"], borne: BornesCLI.geste))
    }

    public func miseEnServiceEnrolement() async -> Result<Void, ErreurCommande> {
        objet(await executer(.pro, ["mise-en-service", "serveur", "enrolement"], borne: BornesCLI.geste))
    }

    public func miseEnServiceBundle() async -> Result<Void, ErreurCommande> {
        objet(await executer(.pro, ["mise-en-service", "serveur", "bundle"], borne: BornesCLI.geste))
    }

    /// La bascule de l'identité du Mac, ou son retour (`--retour`). Locale (clé d'infra du Mac) : ni hôte ni session ; la
    /// CLI fait la PREUVE AVANT de déplacer le moindre fichier, et refuse (code ≠ 0) si elle échoue.
    public func miseEnServiceBascule(retour: Bool = false) async -> Result<ResultatBascule, ErreurCommande> {
        decoder(ResultatBascule.self,
                await executer(.pro, ["mise-en-service", "bascule"] + (retour ? ["--retour"] : []), borne: BornesCLI.geste))
    }

    /// La fondation a publié et le processus est mort avant l'adoption (`ancre_a_adopter`, API § 8.2) : adopte la chaîne
    /// par l'ancre que l'app a recalculée depuis le plan.
    public func adopterChaine(ancre: String) async -> Result<String, ErreurCommande> {
        await executer(.pro, ["appareils", "adopter", "--ancre", ancre], borne: BornesCLI.appareils)
            .map { String(decoding: $0.sortie, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines) }
    }

    /// Reprend le temps R d'un magasin (`coffre rechiffrer <magasin>`) : il lit le perso, donc par la SESSION (verrouillée :
    /// rien n'est lancé). La CLI retient ce qui est fait ; une reprise ne refait pas ce qui l'est.
    public func rechiffrer(_ magasin: String) async -> Result<String, ErreurCommande> {
        defer { suivi.finir() }
        return await executer(.perso, ["rechiffrer", magasin], borne: BornesCLI.approbation, surLigneErreur: suivi.commencer())
            .map { String(decoding: $0.sortie, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines) }
    }
}
