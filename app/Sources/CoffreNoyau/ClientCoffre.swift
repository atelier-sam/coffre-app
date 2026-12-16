import CoffreRelais
import Foundation

/// Échec d'une commande, dit à l'écran. Aucun cas ne porte une valeur du coffre.
public enum ErreurCommande: Error, Equatable, Sendable, CustomStringConvertible {
    /// Coffre perso verrouillé : RIEN n'a été lancé.
    case verrouillee
    case cli(CodeSortie, message: String)
    case delai
    case lancement(String)
    case illisible
    /// L'autorité n'a pas signé (demande qui ne correspond pas au geste, invite refusée, enclave) : rien n'est publié.
    case autorite(String)
    /// La CLI a répondu, mais pas dans la forme du contrat (API § 8) : le motif nomme le CHAMP en cause, jamais une valeur.
    case horsContrat(String)

    public var description: String {
        switch self {
        case .horsContrat(let m): m
        case .verrouillee: "Coffre verrouillé"
        case .cli(let c, let m): m.isEmpty ? c.sens.prefix(1).uppercased() + c.sens.dropFirst()
            : "\(c.sens.prefix(1).uppercased() + c.sens.dropFirst()) — \(m)"
        case .delai: "La CLI n'a pas répondu à temps : commande arrêtée"
        case .lancement(let m): "Impossible de lancer la CLI embarquée (\(m))"
        case .illisible: "Réponse illisible de la CLI"
        case .autorite(let m): m
        }
    }
}

/// Ce que `site-add` a fait. La CLI le rend sur stdout, `{"id", "cree"}` (depuis le 2026-10-01) :
/// lu là d'abord. La phrase humaine de stderr (`coffre : ✓ site ajouté` / `… mis à jour`) n'est
/// plus qu'un repli, et « indéterminée » si ni l'une ni l'autre ne parle — jamais deviné.
public enum IssueAjoutSite: Equatable, Sendable {
    case cree
    case misAJour
    case indeterminee

    init(sortieCLI: Data, messageCLI: String) {
        if let objet = try? JSONSerialization.jsonObject(with: sortieCLI) as? [String: Any],
           let cree = objet["cree"] as? Bool {
            self = cree ? .cree : .misAJour
        } else {
            self.init(messageCLI: messageCLI)
        }
    }

    init(messageCLI m: String) {
        if m.hasSuffix("✓ site ajouté") {
            self = .cree
        } else if m.hasSuffix("✓ site mis à jour") {
            self = .misAJour
        } else {
            self = .indeterminee
        }
    }
}

/// Les commandes que l'interface emploie, dans leurs formes JSON (commandes.py).
///
/// Aiguillage : `.perso` passe par la SESSION (clé en 3, aucune invite ; verrouillée ⇒ rien n'est
/// lancé) ; `.pro` passe par le lanceur SANS descripteur 3 (la CLI lit l'infra par la clé fichier).
/// Une VALEUR passe par l'entrée standard, jamais en argument : `--champs-stdin`, `--pass-stdin`,
/// `--from-stdin`.
@MainActor
public final class ClientCoffre {
    public let session: SessionCoffre
    public let lanceur: LanceurCLI
    /// Le rechiffrement en cours, alimenté par les trois commandes qui rechiffrent (`signer`, `rechiffrer`).
    public let suivi = SuiviRechiffrement()

    public init(session: SessionCoffre, lanceur: LanceurCLI) {
        self.session = session
        self.lanceur = lanceur
    }

    func executer(_ cible: Cible, _ arguments: [String], entree: Data? = nil,
                  borne: TimeInterval, surLigneErreur: (@Sendable (String) -> Void)? = nil,
                  dialogue: DialogueAutorite? = nil,
                  clePapier: DescripteurPossede? = nil) async -> Result<ResultatCLI, ErreurCommande> {
        let r: ResultatCLI
        switch cible {
        case .pro:
            // `clePapier` : la commande de l'assistant qui lit la clé papier (jamais une commande perso : la session
            // ne la reçoit pas, et le descripteur serait resté ouvert chez nous si on l'ignorait).
            r = await lanceur.executer(arguments, entree: entree, borne: borne, surLigneErreur: surLigneErreur,
                                       dialogue: dialogue, clePapier: clePapier)
        case .perso:
            clePapier?.fermer()  // jamais transmise par la session : ne pas la laisser ouverte
            do {
                r = try await session.executerPerso(arguments, entree: entree, borne: borne,
                                                    surLigneErreur: surLigneErreur, dialogue: dialogue)
            } catch {
                switch error {
                case .verrouillee: return .failure(.verrouillee)
                case .tube(let e): return .failure(.lancement("tube : errno \(e)"))
                }
            }
        }
        switch r.issue {
        case .termine(.succes): return .success(r)
        case .termine(let c): return .failure(.cli(c, message: r.messageErreur))
        case .delaiDepasse: return .failure(.delai)
        case .lancementImpossible(let e): return .failure(.lancement("errno \(e)"))
        case .signal(let s): return .failure(.lancement("signal \(s)"))
        case .sortieTropLongue: return .failure(.illisible)
        }
    }

    /// Une ÉCRITURE de l'utilisateur. La CLI exige de tout écrivain un auteur et un motif, sauf de l'utilisateur qui prouve
    /// qu'il est l'utilisateur (cli/coffre_cli/attribution.py) : par la session (ouverte par l'enclave)
    /// quand elle l'est, sinon par `--par-moi`, une invite de l'enclave lancée par la CLI. Le perso passe
    /// toujours par la session : il n'a pas d'autre porte.
    func executerEcriture(_ cible: Cible, _ arguments: [String], entree: Data? = nil,
                          borne: TimeInterval) async -> Result<ResultatCLI, ErreurCommande> {
        if cible == .perso || session.estOuverte {
            return await executer(.perso, arguments, entree: entree, borne: borne)
        }
        return await executer(.pro, ClientCoffre.parMoi(arguments), entree: entree, borne: borne)
    }

    /// `--par-moi` ajouté à une commande d'écriture (option de la commande : après elle). Pur, éprouvé.
    nonisolated static func parMoi(_ arguments: [String]) -> [String] {
        arguments.contains("--par-moi") ? arguments : arguments + ["--par-moi"]
    }

    private func json<T: Decodable>(_ type: T.Type, _ r: Result<ResultatCLI, ErreurCommande>) -> Result<T, ErreurCommande> {
        r.flatMap { res in
            guard let v = try? JSONDecoder().decode(T.self, from: res.sortie) else { return .failure(.illisible) }
            return .success(v)
        }
    }

    // MARK: - Lecture

    public func logins(_ cible: Cible) async -> Result<[CoffreLogin], ErreurCommande> {
        json([CoffreLogin].self, await executer(cible, ["logins", "--target", cible.rawValue], borne: BornesCLI.lecture))
    }

    /// La liste UNIQUE, coffre perso OUVERT : toutes les entrées (perso + infra), rattachées à leur
    /// hôte. Passe par la session (lit le perso) : verrouillé ⇒ `.verrouillee`, rien n'est lancé.
    public func inventaire() async -> Result<[EntreeInventaire], ErreurCommande> {
        json([EntreeInventaire].self, await executer(.perso, ["inventaire"], borne: BornesCLI.lecture))
    }

    /// La liste unique RÉDUITE à l'infra, coffre perso VERROUILLÉ : les secrets que les agents
    /// utilisent restent visibles sans session (la CLI les lit par la clé fichier, sans invite).
    public func inventaireInfra() async -> Result<[EntreeInventaire], ErreurCommande> {
        json([EntreeInventaire].self, await executer(.pro, ["inventaire", "--perimetre", "infra"], borne: BornesCLI.lecture))
    }

    /// UNE valeur, à la demande. La CLI écrit la valeur privée de ses fins de ligne puis exactement
    /// un « \n » (API.md § 4) : on retire CE « \n », rien d'autre (des espaces font partie d'une valeur).
    public func reveler(_ cible: Cible, id: String, version: String? = nil) async -> Result<String, ErreurCommande> {
        var a = ["reveal", "--target", cible.rawValue, "--id", id]
        if let version { a += ["--version", version] }
        return await executer(cible, a, borne: BornesCLI.lecture).flatMap { r in
            var d = r.sortie
            guard d.last == UInt8(ascii: "\n") else { return .failure(.illisible) }
            d.removeLast()
            guard let s = String(data: d, encoding: .utf8) else { return .failure(.illisible) }
            return .success(s)
        }
    }

    /// Les codes 2FA du moment, toutes les graines d'infra en une fois. Les graines ne sortent pas de la CLI.
    public func codes2FA() async -> Result<[Code2FA], ErreurCommande> {
        json([Code2FA].self, await executer(.pro, ["2fa", "--tous"], borne: BornesCLI.lecture))
    }

    /// Le JOURNAL du coffre (`coffre journal`) : toutes les modifications, du plus récent au plus ancien.
    /// Coffre ouvert : tout (par la session) ; verrouillé : l'infra seule (clé fichier, sans invite).
    public func journal(limite: Int = 200) async -> Result<[EvenementJournal], ErreurCommande> {
        if session.estOuverte {
            return json([EvenementJournal].self, await executer(.perso, ["journal", "--limite", String(limite)],
                                                                borne: BornesCLI.lecture))
        }
        return json([EvenementJournal].self, await executer(.pro, ["journal", "--perimetre", "infra",
                                                                   "--limite", String(limite)], borne: BornesCLI.lecture))
    }

    /// Qui a lu quoi sur ce Mac. Rien n'est déchiffré : permis coffre verrouillé.
    public func lectures() async -> Result<[LectureCoffre], ErreurCommande> {
        json([LectureCoffre].self, await executer(.pro, ["lectures"], borne: BornesCLI.lecture))
    }

    public func historique(_ cible: Cible, id: String) async -> Result<[HistoryItem], ErreurCommande> {
        json([HistoryItem].self, await executer(cible, ["history", "--target", cible.rawValue, "--id", id],
                                                borne: BornesCLI.lecture))
    }

    /// Contrôle Have I Been Pwned (k-anonymat) des mots de passe du magasin. La CLI lit chaque
    /// valeur par le chemin vérifié (perso : session), calcule le SHA-1 et n'expédie QUE 5
    /// caractères ; aucun mot de passe ni hash complet ne quitte le Mac (cli/coffre_cli/fuites.py).
    /// `tout` : recontrôle tout (sinon les résultats mémorisés d'une version inchangée sont repris).
    /// `avancement` : appelé à chaque ligne `progression …` de la CLI, sur un fil de fond.
    public func santeFuites(_ cible: Cible, tout: Bool = false,
                            avancement: (@Sendable (AvancementFuites) -> Void)? = nil) async -> Result<RapportFuites, ErreurCommande> {
        var args = ["sante-fuites", "--target", cible.rawValue, "--json", "--progression"]
        if tout { args.append("--tout") }
        var rappel: (@Sendable (String) -> Void)?
        if let avancement {
            rappel = { @Sendable ligne in
                if let p = AvancementFuites.analyser(ligne) { avancement(p) }
            }
        }
        return json(RapportFuites.self, await executer(cible, args, borne: BornesCLI.fuites, surLigneErreur: rappel))
    }

    // MARK: - Écriture

    /// Tous les champs en UN appel (`--champs-stdin`) : changer l'identifiant d'un site le DÉPLACE ;
    /// un second appel avec l'ancien id trouverait une entrée absente.
    /// Perso : username, url, password, note. Pro : value.
    public func modifier(_ cible: Cible, id: String, champs: [String: String]) async -> Result<ResultatModification, ErreurCommande> {
        guard let entree = try? JSONSerialization.data(withJSONObject: champs, options: [.sortedKeys]) else {
            return .failure(.illisible)
        }
        return json(ResultatModification.self,
                    await executerEcriture(cible, ["set", "--target", cible.rawValue, "--id", id, "--champs-stdin"],
                                           entree: entree, borne: BornesCLI.ecriture))
    }

    /// Supprimer est une ÉCRITURE de l'utilisateur comme `modifier` : la CLI y exige désormais l'attribution (revue AVAL R8), que
    /// la session ou `--par-moi` fournit.
    public func supprimer(_ cible: Cible, id: String) async -> Result<Void, ErreurCommande> {
        await executerEcriture(cible, ["delete", "--target", cible.rawValue, "--id", id], borne: BornesCLI.ecriture)
            .map { _ in () }
    }

    /// Un identifiant de site (perso) : `site-add --url U --user I --champs-stdin` ({"password", "note"?}).
    /// L'URL et l'identifiant sont des NOMS (ils désignent l'entrée) ; le mot de passe et la note sont
    /// des valeurs, sur l'entrée standard.
    public func ajouterSite(url: String, identifiant: String, motDePasse: String, note: String) async -> Result<IssueAjoutSite, ErreurCommande> {
        var champs = ["password": motDePasse]
        if !note.isEmpty { champs["note"] = note }
        guard let entree = try? JSONSerialization.data(withJSONObject: champs, options: [.sortedKeys]) else {
            return .failure(.illisible)
        }
        return await executer(.perso, ["site-add", "--url", url, "--user", identifiant, "--champs-stdin"],
                              entree: entree, borne: BornesCLI.ecriture)
            .map { IssueAjoutSite(sortieCLI: $0.sortie, messageCLI: $0.messageErreur) }
    }

    /// Recherche de comptes perso (`site-find --requete-stdin`) : métadonnées seules, jamais un mot de
    /// passe (R2), 25 au plus — la règle de recherche est celle de la CLI (`recherche_perso`), pas une
    /// jumelle. La requête part sur l'ENTRÉE STANDARD (depuis le 2026-10-01) : en argument elle se
    /// lisait dans `ps`, et une requête commençant par « - » était prise pour une option.
    public func rechercherSites(_ requete: String) async -> Result<[ResultatRecherche], ErreurCommande> {
        json([ResultatRecherche].self, await executer(.perso, ["site-find", "--requete-stdin"],
                                                      entree: Data(requete.utf8), borne: BornesCLI.lecture))
    }

    /// Les comptes du site d'une page de Chrome (`site-comptes`) : des noms, aucune valeur.
    public func comptesDuSite(_ p: PageQuiDemande) async -> Result<ComptesDuSite, ErreurCommande> {
        json(ComptesDuSite.self, await executer(.perso, ["site-comptes", "--from-stdin"], entree: Self.demande(["cadres": p.cadres]),
                                                borne: BornesCLI.lecture))
    }

    /// Le couple d'UN compte (`site-remplir`) : la CLI rejuge que ce compte est bien celui du site, puis le note au relevé.
    public func remplir(_ p: PageQuiDemande, id: String) async -> Result<CoupleARemplir, ErreurCommande> {
        json(CoupleARemplir.self, await executer(.perso, ["site-remplir", "--from-stdin"],
                                                 entree: Self.demande(["cadres": p.cadres, "id": id]), borne: BornesCLI.lecture))
    }

    private static func demande(_ o: [String: Any]) -> Data { (try? JSONSerialization.data(withJSONObject: o)) ?? Data() }

    /// Un secret pro : `add <service> <champ> --from-stdin [--force]`.
    public func ajouterSecret(service: String, champ: String, valeur: String, force: Bool, motif: String? = nil) async -> Result<Void, ErreurCommande> {
        var a = ["add", service, champ, "--from-stdin"]
        if force { a.append("--force") }
        if let motif { a += ["--motif", motif] }
        return await executerEcriture(.pro, a, entree: Data(valeur.utf8), borne: BornesCLI.ecriture).map { _ in () }
    }

    // MARK: - Premier lancement

    /// Où vit le coffre de ce Mac : `seul`, `client` (avec son hôte), ou nil quand rien n'est encore créé.
    public func emplacement() async -> Result<EmplacementCoffre, ErreurCommande> {
        json(EmplacementCoffre.self, await executer(.pro, ["mode", "--json"], borne: BornesCLI.lecture))
    }

    /// Une clé papier neuve, en mémoire seulement : la CLI ne l'écrit nulle part.
    public func clePapierNeuve() async -> Result<ClePapierNeuve, ErreurCommande> {
        json(ClePapierNeuve.self, await executer(.pro, ["cles", "papier"], borne: BornesCLI.lecture))
    }

    /// Le coffre de ce Mac, d'un geste : clé de l'enclave, moteur local, cérémonie. Une invite Touch ID.
    public func creerCoffre(destinatairePapier: String) async -> Result<Void, ErreurCommande> {
        await executer(.pro, ["cles", "creer", "--papier", destinatairePapier], borne: BornesCLI.geste).map { _ in () }
    }

    /// Ce Mac devient client d'un serveur qui sert déjà un coffre.
    public func devenirClient(_ hote: String) async -> Result<Void, ErreurCommande> {
        await executer(.pro, ["mode", "client", hote], borne: BornesCLI.lecture).map { _ in () }
    }

    /// Où cette valeur est déjà rangée (des noms). Infra seulement : répond coffre verrouillé.
    public func reconnaitre(_ valeur: String) async -> Result<[ServiceConnu], ErreurCommande> {
        struct Lieu: Decodable { let service: String, champ: String }
        return json([Lieu].self, await executer(.pro, ["reconnaitre", "--from-stdin"], entree: Data(valeur.utf8), borne: BornesCLI.lecture)).map { l in
            Dictionary(grouping: l, by: \.service).map { ServiceConnu(service: $0.key, champs: $0.value.map(\.champ)) }.sorted { $0.service < $1.service }
        }
    }

    /// Une graine 2FA (adresse `otpauth://` d'un QR code, ou clé en texte) : `2fa add`, la graine sur l'entrée standard.
    public func ajouterCode2FA(service: String, graine: String) async -> Result<Void, ErreurCommande> {
        await executerEcriture(.pro, ["2fa", "add", service, "--from-stdin", "--json"], entree: Data(graine.utf8),
                               borne: BornesCLI.ecriture).map { _ in () }
    }

    // MARK: - Audit Chrome

    /// Chrome EN DIRECT contre le coffre perso (lecture seule). La CLI rend son JSON même en échec
    /// (`{"ok": false, "error": …}`) : on le lit quel que soit le code, sauf verrouillage.
    public func auditChrome(profil: String) async -> ReconcileReport {
        let r: ResultatCLI
        do {
            r = try await session.executerPerso(["reconcile", "--chrome-profile", profil, "--target", "perso"],
                                                borne: BornesCLI.audit)
        } catch {
            return ReconcileReport(ok: false, error: "Coffre verrouillé")
        }
        if let rapport = try? JSONDecoder().decode(ReconcileReport.self, from: r.sortie) { return rapport }
        switch r.issue {
        case .termine(let c): return ReconcileReport(ok: false, error: r.messageErreur.isEmpty ? c.sens : r.messageErreur)
        case .delaiDepasse: return ReconcileReport(ok: false, error: ErreurCommande.delai.description)
        default: return ReconcileReport(ok: false, error: "Réponse illisible de la CLI")
        }
    }

    /// Range des comptes de Chrome dans le coffre, en UNE écriture. Seuls des noms partent d'ici : la CLI lit les valeurs dans Chrome.
    public func importerDeChrome(profil: String, _ comptes: [CoffreRef]) async -> Result<ResultatImport, ErreurCommande> {
        guard let entree = try? JSONEncoder().encode(["comptes": comptes.map { ["url": $0.url, "username": $0.username] }]) else {
            return .failure(.illisible)
        }
        return json(ResultatImport.self,
                    await executer(.perso, ["reconcile", "--chrome-profile", profil, "--target", "perso", "--importer-stdin"],
                                   entree: entree, borne: BornesCLI.ecriture))
    }

    // MARK: - Appareils (API § 7.6, PLAN P5)

    /// Le registre VÉRIFIÉ, l'ancre et les compteurs. Sans session : rien de perso n'y est lu.
    public func appareils() async -> Result<VueAppareils, ErreurCommande> {
        json(VueAppareils.self, await executer(.pro, ["appareils", "--json"], borne: BornesCLI.appareils))
    }

    /// La file des demandes d'accès, chacune jugée par la CLI (preuve de possession, nom libre, ≤ 15 min).
    public func demandes() async -> Result<[DemandeAcces], ErreurCommande> {
        json(FileDemandes.self, await executer(.pro, ["demandes", "--json"], borne: BornesCLI.appareils)).map(\.demandes)
    }

    /// Approuve `demande` avec l'accès complet (`Capacites.accordees`, ce que l'écran accorde toujours) : la CLI
    /// prépare, l'autorité signe (UNE invite), la CLI publie, fait appliquer par l'hôte puis rechiffre. Passe par la
    /// SESSION : le rechiffrement lit le perso (verrouillé ⇒ rien n'est lancé). Rend ce que la CLI a dit sur stdout
    /// (transition publiée…).
    ///
    /// `capacites` ne sert qu'à restreindre À LA MAIN (bancs, usage futur) ; la valeur par défaut est le jeu complet,
    /// envoyé EXPLICITEMENT à la CLI pour que la signature soit jugée contre ce que l'écran a voulu, jamais contre
    /// le défaut que la CLI aurait choisi.
    public func approuver(_ demande: DemandeAcces, capacites: Set<String> = Set(Capacites.accordees),
                          signataire: any SignataireAutorite) async -> Result<String, ErreurCommande> {
        guard demande.valide, let nom = demande.nom, let code = demande.code else {
            return .failure(.autorite(demande.motif ?? "demande invalide : rien n'est signé"))
        }
        guard !capacites.isEmpty, capacites.isSubset(of: Capacites.toutes) else {
            return .failure(.autorite("au moins une capacité, parmi celles du registre"))
        }
        let ordonnees = Capacites.toutes.filter(capacites.contains)
        return await signer(["approuver", demande.id, "--capacites", ordonnees.joined(separator: ",")],
                            attendu: .ajout(nom: nom, capacites: capacites, code: code), signataire: signataire)
    }

    /// Révoque `nom` : il reste inscrit, inactif (son nom n'est jamais réattribué).
    public func revoquer(_ nom: String, signataire: any SignataireAutorite) async -> Result<String, ErreurCommande> {
        await signer(["revoquer", nom], attendu: .revocation(nom: nom), signataire: signataire)
    }

    /// Fonde la chaîne d'autorités (`coffre appareils fonder`, P7c) depuis le plan que l'utilisateur a choisi et VU : la CLI lit
    /// `perso.age` par l'enclave (première invite, `k_site`), prépare autorités, registre v1 et transition 1, puis demande la
    /// signature ; `AttenteSignature.fondation` la juge contre `plan` (ancre, appareils, capacités) AVANT la seconde
    /// invite, celle de l'autorité. Passe par la SESSION, comme `approuver` : le temps R lit le perso.
    ///
    /// `chemin` est le fichier que l'app a lu pour obtenir `plan`. La CLI le relit : s'il a changé entre-temps, ce qu'elle
    /// fait signer n'est plus ce qui a été montré, et le juge refuse avant l'invite.
    public func fonder(plan: PlanFondation, chemin: URL, rechiffrer: Bool = true,
                       signataire: any SignataireAutorite) async -> Result<String, ErreurCommande> {
        guard plan.admet(signataire) else {
            return .failure(.autorite("le plan n'inscrit pas la clé de ce Mac (« \(signataire.nom) », portée « * ») : "
                                      + "la CLI refuserait sa signature"))
        }
        let arguments = ["appareils", "fonder", "--plan", chemin.path] + (rechiffrer ? [] : ["--sans-rechiffrer"])
        return await signer(arguments, attendu: .fondation(plan: plan), signataire: signataire)
    }

    private func signer(_ arguments: [String], attendu: AttenteSignature,
                        signataire: any SignataireAutorite) async -> Result<String, ErreurCommande> {
        let motif = Boite<String?>(nil)
        let dialogue = DemandeSignature.dialogue(attendu: attendu, signataire: signataire) { motif.poser($0) }
        defer { suivi.finir() }
        let r = await executer(.perso, arguments, borne: BornesCLI.approbation, surLigneErreur: suivi.commencer(),
                               dialogue: dialogue)
        // Un refus de l'autorité dit SON motif (l'écart, l'invite annulée), plus parlant que le code 7 de la CLI.
        if case .failure(.cli(.refuse, _)) = r, let m = motif.valeur {
            return .failure(.autorite(m))
        }
        return r.map { String(decoding: $0.sortie, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines) }
    }
}
