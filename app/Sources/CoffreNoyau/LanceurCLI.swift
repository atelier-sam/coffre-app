import Darwin
import Foundation

/// Où est la CLI, et avec quel environnement on la lance.
///
/// Le défaut est le PAQUET : `/usr/bin/python3 -I <Coffre.app>/Contents/Resources/coffre/cli/coffre`,
/// la CLI du même commit que l'app, scellée par sa signature (SESSION.md § 3). Jamais `coffre` du
/// PATH ni celui qu'`installer` pose : ce n'est pas à eux que l'app confie la clé.
public struct ConfigurationCLI: Sendable, Equatable {
    /// Interpréteur épinglé, binaire Apple au runtime renforcé (SESSION.md § 5).
    public static let interpreteurEpingle = "/usr/bin/python3"
    /// PATH donné à la CLI : rien de l'utilisateur, rien de Homebrew.
    public static let pathMinimal = "/usr/bin:/bin"

    public let interpreteur: String
    public let script: String
    /// L'environnement ENTIER de l'enfant. Rien n'est hérité de l'application.
    public let environnement: [String: String]

    public init(interpreteur: String = ConfigurationCLI.interpreteurEpingle, script: String,
                environnement: [String: String]) {
        self.interpreteur = interpreteur
        self.script = script
        self.environnement = environnement
    }

    /// La CLI embarquée dans `paquet` (par défaut l'application en cours).
    public static func paquet(_ paquet: Bundle = .main) -> ConfigurationCLI {
        let ressources = paquet.resourceURL ?? paquet.bundleURL.appendingPathComponent("Contents/Resources")
        let script = ressources.appendingPathComponent("coffre/cli/coffre").path
        return ConfigurationCLI(script: script, environnement: environnementMinimal()
            .merging(["COFFRE_PROGRESSION": "1"]) { _, neuf in neuf })
    }

    /// HOME, PATH=/usr/bin:/bin, LANG — et RIEN d'autre (SESSION.md § 3). HOME vient de la base des
    /// comptes, pas de la variable d'environnement de l'app ; LANG est repris s'il est posé (une app
    /// lancée par le Finder n'en a souvent pas), sinon le français en UTF-8.
    public static func environnementMinimal(
        environnementApp: [String: String] = ProcessInfo.processInfo.environment
    ) -> [String: String] {
        let home: String
        if let pw = getpwuid(getuid()), let dir = pw.pointee.pw_dir {
            home = String(cString: dir)
        } else {
            home = NSHomeDirectory()
        }
        let lang = environnementApp["LANG"].flatMap { $0.isEmpty ? nil : $0 } ?? "fr_FR.UTF-8"
        return ["HOME": home, "PATH": pathMinimal, "LANG": lang]
    }
}

/// Une valeur partagée entre fils, sous verrou (le résultat d'une invite rendu au fil du lanceur).
final class Boite<T: Sendable>: @unchecked Sendable {
    private let verrou = NSLock()
    private var _valeur: T

    init(_ valeur: T) { _valeur = valeur }

    var valeur: T {
        verrou.lock(); defer { verrou.unlock() }
        return _valeur
    }

    func poser(_ v: T) {
        verrou.lock(); defer { verrou.unlock() }
        _valeur = v
    }
}

/// Le dialogue de signature avec l'autorité (API § 7.6) : l'enfant reçoit `--demande-fd 4 --signature-fd 5`.
/// Il écrit UNE ligne sur le 4 puis le ferme ; à la fin de ce flux, `repondre` reçoit la ligne (sans « \n ») et
/// rend la ligne de réponse (sans « \n »), que le lanceur écrit sur le 5 avant de le fermer. `repondre` peut
/// attendre l'utilisateur (l'invite) : la commande, elle, reste bornée par la borne du lancement.
public struct DialogueAutorite: Sendable {
    public static let fdDemande: Int32 = 4
    public static let fdSignature: Int32 = 5

    public let repondre: @Sendable (Data) async -> Data

    public init(repondre: @escaping @Sendable (Data) async -> Data) {
        self.repondre = repondre
    }
}

/// Ce que l'enfant reçoit comme descripteur 3.
public enum Descripteur3: Sendable {
    /// Rien : commandes pro (infra), qui n'ont pas besoin de la clé perso. Le 3 est FERMÉ chez l'enfant.
    case aucun
    /// Bout LECTURE d'un tube que la session a déjà rempli et dont elle a fermé l'écriture : l'enfant
    /// le lit via `--cles-perso-fd 3` (SESSION.md § 2.2). Le lanceur ajoute l'option lui-même.
    case materiauPourEnfant(DescripteurPossede)
    /// `session ouvrir --vers-fd 3` : l'enfant ÉCRIT sur le 3 ; le parent lit `retour` DANS le tampon
    /// verrouillé, sans jamais passer par une `Data`.
    case materiauDeLEnfant(versEnfant: DescripteurPossede, retour: DescripteurPossede, tampon: TamponVerrouille)
}

public enum IssueCLI: Equatable, Sendable {
    case termine(CodeSortie)
    case signal(Int32)
    /// Borne de temps atteinte : le groupe de processus a été arrêté.
    case delaiDepasse
    /// `posix_spawn` ou la préparation des tubes a échoué (errno) : rien n'a été lancé.
    case lancementImpossible(Int32)
    /// La sortie a dépassé sa borne : arrêtée, rien n'est interprété.
    case sortieTropLongue
}

/// Ce que le matériau reçu (ouverture) est devenu.
public enum ReceptionMateriau: Equatable, Sendable {
    case sansObjet
    case recu(octets: Int)
    /// Plus de 8 192 octets : effacé, lecture arrêtée.
    case depassement
    case erreur(Int32)
}

public struct ResultatCLI: Sendable {
    public let issue: IssueCLI
    public let sortie: Data
    public let erreurs: Data
    public let materiau: ReceptionMateriau

    public var code: CodeSortie? {
        if case .termine(let c) = issue { return c }
        return nil
    }

    /// La dernière ligne non vide de stderr : la CLI y met son message d'échec, qui ne porte JAMAIS
    /// une valeur du coffre (codes.py) — des noms, des identifiants, des empreintes.
    public var messageErreur: String {
        let texte = String(decoding: erreurs, as: UTF8.self)
        return texte.split(whereSeparator: \.isNewline).last { !$0.hasPrefix("progression ") }.map(String.init)?
            .trimmingCharacters(in: .whitespaces) ?? ""
    }
}

/// Bornes de temps par nature de commande. Généreuses : une borne atteinte ARRÊTE la commande, et
/// une écriture arrêtée en vol est une issue inconnue. Chaque valeur couvre la borne interne de la
/// CLI qu'elle enveloppe (config.py), plus une marge.
public enum BornesCLI {
    /// `session ouvrir` : l'invite de l'enclave attend l'utilisateur (age borné à 30 s par la CLI).
    public static let ouverture: TimeInterval = 120
    /// logins, reveal, history : fetch (2 s) + déchiffrements ; la première liste perso reconstruit
    /// son cache.
    public static let lecture: TimeInterval = 300
    /// set, delete, add, site-add : le lot peut attendre 320 s chez le service (COFFRE_BORNE_LOT).
    public static let ecriture: TimeInterval = 400
    /// reconcile : le trousseau de Chrome peut demander une autorisation.
    public static let audit: TimeInterval = 300
    /// sante-fuites : la lecture vérifiée du magasin PUIS un appel réseau par préfixe distinct
    /// (HIBP borné à 10 s côté CLI). Lectures et appels sont parallèles depuis le 30/09 (infra :
    /// 285 entrées en ~21 s, contre 114 s en série) ; la borne reste large pour un gros coffre
    /// privé sur une machine chargée — c'est un plafond de sûreté, pas une durée attendue.
    public static let fuites: TimeInterval = 600
    /// approuver, revoquer : l'invite attend l'utilisateur (300 s chez la CLI, BORNE_SIGNATURE), puis la publication
    /// (temps T), le synchroniseur de l'hôte (120 s) et le rechiffrement (temps R, en lots). Une borne
    /// atteinte pendant le temps R ne perd rien : la CLI retient ce qui est fait (« coffre rechiffrer »).
    /// Deux heures : 2 582 entrées du Privé ont pris 25 min le 15/12 ; couper à 30 min ressemblait à une panne.
    public static let approbation: TimeInterval = 7200
    /// appareils, demandes : lecture du clone et de la file de l'hôte (ssh).
    public static let appareils: TimeInterval = 120
    /// `mise-en-service etat` : un aller-retour ssh borné à ~1 s quand l'hôte répond ; l'hôte absent se dit en
    /// `hote.joignable: false`, pas en attente (la CLI borne ses faits, hote.BORNE_FAITS).
    public static let etatMiseEnService: TimeInterval = 90
    /// Un geste de l'assistant : l'essai de la clé papier (téléchargement et restauration du bundle), le synchroniseur de
    /// l'hôte (120 s chacun), le bundle frais. Une borne atteinte arrête la commande ; les gestes sont idempotents.
    public static let geste: TimeInterval = 900
}

/// Lance la CLI par `posix_spawn`, jamais par `Process` : `Process` ne permet pas de choisir QUEL
/// descripteur l'enfant reçoit en 3 sans laisser passer les autres. Ici :
///   • `POSIX_SPAWN_CLOEXEC_DEFAULT` : tout descripteur de l'application est FERMÉ chez l'enfant,
///     sauf les quatre que les actions de fichier nomment (0, 1, 2 et, pour le perso, 3) ;
///   • environnement ENTIER fourni (`ConfigurationCLI.environnement`), rien d'hérité ;
///   • nouveau groupe de processus : une borne dépassée arrête aussi les petits-enfants (git, ssh,
///     age) ;
///   • signaux remis par défaut, masque vide.
/// Une valeur passe par l'entrée standard, JAMAIS en argument (`--value-stdin`, `--champs-stdin`,
/// `--pass-stdin`, `--from-stdin`).
public struct LanceurCLI: Sendable {
    public let configuration: ConfigurationCLI
    /// Borne de la sortie standard (une liste de 3 000 comptes fait ~1 Mo).
    public var maxSortie: Int = 64 << 20
    /// Au-delà, stderr est lu puis jeté (seule la fin sert).
    public var maxErreurs: Int = 1 << 20

    public init(configuration: ConfigurationCLI) {
        self.configuration = configuration
    }

    /// Le descripteur que l'enfant reçoit pour la CLÉ PAPIER (`mise-en-service cle-papier --cle-papier-fd 6`, API § 8.4) :
    /// ni 3 (la clé perso), ni 4 et 5 (le dialogue de signature). Le numéro est le seul élément de la clé qui apparaît
    /// dans l'argv ; les octets, eux, ne passent que par le tube de `ClePapier.ouvrirTube`.
    public static let fdClePapier: Int32 = 6

    /// Argv complet de l'enfant (exposé pour les bancs : ce qui est lancé doit se lire tel quel).
    public func argv(_ arguments: [String], fd3: Descripteur3, dialogue: Bool = false) -> [String] {
        var a = [configuration.interpreteur, "-I", configuration.script]
        if case .materiauPourEnfant = fd3 {
            a += ["--cles-perso-fd", "3"]
        }
        a += arguments
        // Options de la SOUS-COMMANDE (approuver, revoquer) : après elle, jamais devant.
        if dialogue {
            a += ["--demande-fd", String(DialogueAutorite.fdDemande),
                  "--signature-fd", String(DialogueAutorite.fdSignature)]
        }
        return a
    }

    /// `surLigneErreur` : appelé pour chaque ligne COMPLÈTE de stderr dès qu'elle arrive (sur un fil
    /// de fond), pendant que la commande tourne — c'est par là que `sante-fuites --progression`
    /// annonce son avancement. stderr reste aussi accumulé dans `ResultatCLI.erreurs`, comme avant.
    /// `dialogue` : la commande fait signer l'autorité (approuver, revoquer) ; voir `DialogueAutorite`.
    /// `clePapier` : le bout de LECTURE d'un tube que `ClePapier.ouvrirTube` a rempli et dont l'écriture est fermée ; il
    /// devient le descripteur `fdClePapier` de l'enfant (l'appelant ajoute `--cle-papier-fd 6` à ses arguments). Le
    /// lanceur le ferme chez le parent dans tous les cas (lancement réussi ou non).
    public func executer(_ arguments: [String], entree: Data? = nil, fd3: Descripteur3 = .aucun,
                         borne: TimeInterval, surLigneErreur: (@Sendable (String) -> Void)? = nil,
                         dialogue: DialogueAutorite? = nil, clePapier: DescripteurPossede? = nil) async -> ResultatCLI {
        let argv = argv(arguments, fd3: fd3, dialogue: dialogue != nil)
        let lanceur = self
        return await withCheckedContinuation { (suite: CheckedContinuation<ResultatCLI, Never>) in
            DispatchQueue.global(qos: .userInitiated).async {
                suite.resume(returning: lanceur.executerBloquant(argv: argv, entree: entree, fd3: fd3, borne: borne,
                                                                 surLigneErreur: surLigneErreur, dialogue: dialogue,
                                                                 clePapier: clePapier))
            }
        }
    }

    // MARK: - Lancement

    /// Les bouts du dialogue de signature que garde le PARENT (non bloquants).
    struct BoutsDialogue {
        let demande: DescripteurPossede    // lecture de ce que l'enfant écrit sur son 4
        let signature: DescripteurPossede  // écriture de ce que l'enfant lit sur son 5
        let dialogue: DialogueAutorite
    }

    private func executerBloquant(argv: [String], entree: Data?, fd3: Descripteur3,
                                  borne: TimeInterval, surLigneErreur: (@Sendable (String) -> Void)?,
                                  dialogue: DialogueAutorite?, clePapier: DescripteurPossede?) -> ResultatCLI {
        func echec(_ e: Int32) -> ResultatCLI {
            if case .materiauDeLEnfant(_, _, let tampon) = fd3 { tampon.effacer() }
            clePapier?.fermer()
            return ResultatCLI(issue: .lancementImpossible(e), sortie: Data(), erreurs: Data(), materiau: .sansObjet)
        }
        // Tubes de l'enfant. Le parent garde : écriture de stdin (s'il y a une entrée), lecture de
        // stdout/stderr. Les bouts de l'enfant sont fermés chez le parent juste après le lancement.
        let entreeEnfant: DescripteurPossede
        var entreeParent: DescripteurPossede?
        let sortieTube: (lecture: DescripteurPossede, ecriture: DescripteurPossede)
        let erreursTube: (lecture: DescripteurPossede, ecriture: DescripteurPossede)
        var demandeTube: (lecture: DescripteurPossede, ecriture: DescripteurPossede)?
        var signatureTube: (lecture: DescripteurPossede, ecriture: DescripteurPossede)?
        do {
            if dialogue != nil {
                let d = try Descripteurs.tube()
                let s = try Descripteurs.tube()
                try Descripteurs.nonBloquant(d.lecture.fd)
                try Descripteurs.nonBloquant(s.ecriture.fd)
                demandeTube = d
                signatureTube = s
            }
            if entree != nil {
                let t = try Descripteurs.tube()
                entreeEnfant = t.lecture
                entreeParent = t.ecriture
                try Descripteurs.nonBloquant(t.ecriture.fd)
            } else {
                entreeEnfant = try Descripteurs.nulEnLecture()
            }
            sortieTube = try Descripteurs.tube()
            erreursTube = try Descripteurs.tube()
            try Descripteurs.nonBloquant(sortieTube.lecture.fd)
            try Descripteurs.nonBloquant(erreursTube.lecture.fd)
            if case .materiauDeLEnfant(_, let retour, _) = fd3 {
                try Descripteurs.nonBloquant(retour.fd)
            }
        } catch {
            switch error {
            case .tube(let c), .duplication(let c), .reglage(let c): return echec(c)
            }
        }

        let fdEnfant3: DescripteurPossede?
        switch fd3 {
        case .aucun: fdEnfant3 = nil
        case .materiauPourEnfant(let l): fdEnfant3 = l
        case .materiauDeLEnfant(let versEnfant, _, _): fdEnfant3 = versEnfant
        }

        let pid: pid_t
        let dialogueEnfant = demandeTube.flatMap { d in signatureTube.map { s in (d.ecriture.fd, s.lecture.fd) } }
        switch lancer(argv: argv, entree: entreeEnfant.fd, sortie: sortieTube.ecriture.fd,
                      erreurs: erreursTube.ecriture.fd, trois: fdEnfant3?.fd, dialogue: dialogueEnfant,
                      clePapier: clePapier?.fd) {
        case .success(let p): pid = p
        case .failure(let e):
            fdEnfant3?.fermer()
            return echec(e.code)
        }
        // La clé papier quitte le parent dès que l'enfant la tient : le tube n'a plus de lecteur chez nous.
        clePapier?.fermer()
        // Les bouts de l'enfant quittent le parent : sinon la fin de flux n'arrive jamais, et le
        // matériau resterait lisible par ce processus plus longtemps que nécessaire.
        entreeEnfant.fermer()
        sortieTube.ecriture.fermer()
        erreursTube.ecriture.fermer()
        fdEnfant3?.fermer()
        demandeTube?.ecriture.fermer()
        signatureTube?.lecture.fermer()

        var retour: (DescripteurPossede, TamponVerrouille)?
        if case .materiauDeLEnfant(_, let r, let t) = fd3 { retour = (r, t) }
        var bouts: BoutsDialogue?
        if let dialogue, let d = demandeTube, let s = signatureTube {
            bouts = BoutsDialogue(demande: d.lecture, signature: s.ecriture, dialogue: dialogue)
        }
        return boucle(pid: pid, entreeParent: entreeParent, entree: entree ?? Data(),
                      sortie: sortieTube.lecture, erreurs: erreursTube.lecture, retour: retour, borne: borne,
                      surLigneErreur: surLigneErreur, dialogue: bouts)
    }

    private struct ErreurLancement: Error { let code: Int32 }

    private func lancer(argv: [String], entree: Int32, sortie: Int32, erreurs: Int32,
                        trois: Int32?, dialogue: (demande: Int32, signature: Int32)?,
                        clePapier: Int32?) -> Result<pid_t, ErreurLancement> {
        var actions: posix_spawn_file_actions_t?
        guard posix_spawn_file_actions_init(&actions) == 0 else { return .failure(.init(code: errno)) }
        defer { posix_spawn_file_actions_destroy(&actions) }
        var attributs: posix_spawnattr_t?
        guard posix_spawnattr_init(&attributs) == 0 else { return .failure(.init(code: errno)) }
        defer { posix_spawnattr_destroy(&attributs) }

        // Les sources sont toutes ≥ 10 (Descripteurs.plancher) : chaque dup2 CRÉE la cible, sans
        // FD_CLOEXEC, donc elle survit au CLOEXEC_DEFAULT ; tout le reste est fermé.
        var r = posix_spawn_file_actions_adddup2(&actions, entree, 0)
        if r == 0 { r = posix_spawn_file_actions_adddup2(&actions, sortie, 1) }
        if r == 0 { r = posix_spawn_file_actions_adddup2(&actions, erreurs, 2) }
        if r == 0, let trois { r = posix_spawn_file_actions_adddup2(&actions, trois, 3) }
        if r == 0, let dialogue {
            r = posix_spawn_file_actions_adddup2(&actions, dialogue.demande, DialogueAutorite.fdDemande)
            if r == 0 { r = posix_spawn_file_actions_adddup2(&actions, dialogue.signature, DialogueAutorite.fdSignature) }
        }
        if r == 0, let clePapier { r = posix_spawn_file_actions_adddup2(&actions, clePapier, Self.fdClePapier) }
        guard r == 0 else { return .failure(.init(code: r)) }

        let drapeaux = POSIX_SPAWN_CLOEXEC_DEFAULT | POSIX_SPAWN_SETSIGMASK | POSIX_SPAWN_SETSIGDEF
            | POSIX_SPAWN_SETPGROUP
        r = posix_spawnattr_setflags(&attributs, Int16(drapeaux))
        var masque = sigset_t()
        sigemptyset(&masque)
        if r == 0 { r = posix_spawnattr_setsigmask(&attributs, &masque) }
        var parDefaut = sigset_t()
        sigfillset(&parDefaut)
        if r == 0 { r = posix_spawnattr_setsigdefault(&attributs, &parDefaut) }
        if r == 0 { r = posix_spawnattr_setpgroup(&attributs, 0) }
        guard r == 0 else { return .failure(.init(code: r)) }

        let env = configuration.environnement.sorted { $0.key < $1.key }.map { "\($0.key)=\($0.value)" }
        var cArgv: [UnsafeMutablePointer<CChar>?] = argv.map { strdup($0) } + [nil]
        var cEnv: [UnsafeMutablePointer<CChar>?] = env.map { strdup($0) } + [nil]
        defer {
            for p in cArgv { free(p) }
            for p in cEnv { free(p) }
        }
        var pid: pid_t = 0
        r = posix_spawn(&pid, configuration.interpreteur, &actions, &attributs, &cArgv, &cEnv)
        guard r == 0 else { return .failure(.init(code: r)) }
        return .success(pid)
    }

    // MARK: - Entrées-sorties

    private func boucle(pid: pid_t, entreeParent: DescripteurPossede?, entree: Data,
                        sortie: DescripteurPossede, erreurs: DescripteurPossede,
                        retour: (DescripteurPossede, TamponVerrouille)?, borne: TimeInterval,
                        surLigneErreur: (@Sendable (String) -> Void)? = nil,
                        dialogue: BoutsDialogue? = nil) -> ResultatCLI {
        let horloge = ContinuousClock()
        let echeance = horloge.now.advanced(by: .milliseconds(Int64(borne * 1000)))
        var bufSortie = Data()
        var bufErreurs = Data()
        var debutLigne = 0  // début de la ligne de stderr pas encore transmise à `surLigneErreur`
        var ecritEntree = 0
        var statut: Int32?
        var graceApresFin: ContinuousClock.Instant?
        var reception: ReceptionMateriau = retour == nil ? .sansObjet : .recu(octets: 0)
        var morceau = [UInt8](repeating: 0, count: 64 << 10)
        // Dialogue de signature : la demande s'accumule jusqu'à la fin de son flux, puis UNE tâche attend
        // la réponse de l'autorité (l'invite) pendant que la boucle continue de lire stdout et stderr.
        var bufDemande = Data()
        let reponse = Boite<Data?>(nil)
        var tache: Task<Void, Never>?
        var ecritReponse = 0
        defer { tache?.cancel() }

        if entree.isEmpty { entreeParent?.fermer() }

        func arreterGroupe() -> Int32 {
            // Le groupe d'abord (petits-enfants compris), puis l'enfant s'il a changé de groupe.
            kill(-pid, SIGTERM)
            kill(pid, SIGTERM)
            let limite = horloge.now.advanced(by: .seconds(2))
            var s: Int32 = 0
            while horloge.now < limite {
                if waitpid(pid, &s, WNOHANG) == pid { return s }
                usleep(20_000)
            }
            kill(-pid, SIGKILL)
            kill(pid, SIGKILL)
            while waitpid(pid, &s, 0) < 0 && errno == EINTR {}
            return s
        }

        func toutFermer() {
            entreeParent?.fermer()
            sortie.fermer()
            erreurs.fermer()
            retour?.0.fermer()
            dialogue?.demande.fermer()
            dialogue?.signature.fermer()
        }

        while true {
            var pfd: [pollfd] = []
            var roles: [Int] = []  // 0 entrée, 1 sortie, 2 erreurs, 3 matériau, 4 demande, 5 signature
            if let e = entreeParent, e.estOuvert { pfd.append(pollfd(fd: e.fd, events: Int16(POLLOUT), revents: 0)); roles.append(0) }
            if sortie.estOuvert { pfd.append(pollfd(fd: sortie.fd, events: Int16(POLLIN), revents: 0)); roles.append(1) }
            if erreurs.estOuvert { pfd.append(pollfd(fd: erreurs.fd, events: Int16(POLLIN), revents: 0)); roles.append(2) }
            if let (r, _) = retour, r.estOuvert { pfd.append(pollfd(fd: r.fd, events: Int16(POLLIN), revents: 0)); roles.append(3) }
            if let d = dialogue, d.demande.estOuvert {
                pfd.append(pollfd(fd: d.demande.fd, events: Int16(POLLIN), revents: 0)); roles.append(4)
            }
            // La signature n'est attendue en écriture qu'une fois la réponse prête (sinon poll rendrait aussitôt).
            if let d = dialogue, d.signature.estOuvert, reponse.valeur != nil {
                pfd.append(pollfd(fd: d.signature.fd, events: Int16(POLLOUT), revents: 0)); roles.append(5)
            }

            let sortiesFermees = !sortie.estOuvert && !erreurs.estOuvert && !(retour?.0.estOuvert ?? false)
                && !(dialogue?.demande.estOuvert ?? false)
            if statut != nil, sortiesFermees { break }
            if let g = graceApresFin, horloge.now >= g { break }  // un petit-enfant garde un tube : on n'attend pas
            if horloge.now >= echeance {
                _ = arreterGroupe()
                retour?.1.effacer()
                toutFermer()
                return ResultatCLI(issue: .delaiDepasse, sortie: Data(), erreurs: bufErreurs,
                                   materiau: retour == nil ? .sansObjet : .erreur(ETIMEDOUT))
            }

            if !pfd.isEmpty {
                let n = poll(&pfd, nfds_t(pfd.count), 100)
                if n < 0 && errno != EINTR {
                    let e = errno
                    _ = arreterGroupe()
                    retour?.1.effacer()
                    toutFermer()
                    return ResultatCLI(issue: .lancementImpossible(e), sortie: Data(), erreurs: bufErreurs,
                                       materiau: .sansObjet)
                }
                if n > 0 {
                    for (i, p) in pfd.enumerated() where p.revents != 0 {
                        switch roles[i] {
                        case 0:
                            guard let e = entreeParent else { break }
                            let w = entree.withUnsafeBytes { octets in
                                write(e.fd, octets.baseAddress!.advanced(by: ecritEntree), octets.count - ecritEntree)
                            }
                            if w > 0 { ecritEntree += w }
                            if (w < 0 && errno != EAGAIN && errno != EINTR) || ecritEntree >= entree.count {
                                e.fermer()  // fin de l'entrée (ou l'enfant ne lit plus : EPIPE)
                            }
                        case 1, 2:
                            let d = roles[i] == 1 ? sortie : erreurs
                            let lu = read(d.fd, &morceau, morceau.count)
                            if lu > 0 {
                                if roles[i] == 1 {
                                    bufSortie.append(contentsOf: morceau[0..<lu])
                                    if bufSortie.count > maxSortie {
                                        _ = arreterGroupe()
                                        retour?.1.effacer()
                                        toutFermer()
                                        return ResultatCLI(issue: .sortieTropLongue, sortie: Data(), erreurs: bufErreurs,
                                                           materiau: .sansObjet)
                                    }
                                } else if bufErreurs.count < maxErreurs {
                                    bufErreurs.append(contentsOf: morceau[0..<min(lu, maxErreurs - bufErreurs.count)])
                                    if let rappel = surLigneErreur {
                                        // Les lignes COMPLÈTES seulement : une ligne coupée entre deux
                                        // lectures attend sa fin (jamais un nombre tronqué à l'écran).
                                        while let fin = bufErreurs[debutLigne...].firstIndex(of: 0x0A) {
                                            rappel(String(decoding: bufErreurs[debutLigne..<fin], as: UTF8.self))
                                            debutLigne = fin + 1
                                        }
                                    }
                                }
                            } else if lu == 0 || (errno != EAGAIN && errno != EINTR) {
                                d.fermer()
                            }
                        case 4:
                            guard let d = dialogue else { break }
                            let lu = read(d.demande.fd, &morceau, morceau.count)
                            if lu > 0 {
                                bufDemande.append(contentsOf: morceau[0..<lu])
                                if bufDemande.count > DemandeSignature.tailleMax {
                                    // Démesurée : personne ne la lira ; fermer les deux bouts fait échouer la
                                    // CLI (« fermeture sans réponse »), rien n'est signé ni publié.
                                    d.demande.fermer()
                                    d.signature.fermer()
                                    bufDemande = Data()
                                }
                            } else if lu == 0 {
                                d.demande.fermer()
                                // Fin du flux = demande complète (API § 7.6). Un enfant déjà mort n'a plus
                                // personne pour lire la réponse : pas d'invite pour lui.
                                if statut == nil, d.signature.estOuvert {
                                    var ligne = bufDemande
                                    if ligne.last == 0x0A { ligne.removeLast() }
                                    let repondre = d.dialogue.repondre
                                    tache = Task {
                                        var r = await repondre(ligne)
                                        r.append(0x0A)
                                        reponse.poser(r)
                                    }
                                }
                            } else if errno != EAGAIN && errno != EINTR {
                                d.demande.fermer()
                                d.signature.fermer()
                            }
                        case 5:
                            guard let d = dialogue, let octets = reponse.valeur else { break }
                            let w = octets.withUnsafeBytes { o in
                                write(d.signature.fd, o.baseAddress!.advanced(by: ecritReponse), o.count - ecritReponse)
                            }
                            if w > 0 { ecritReponse += w }
                            if (w < 0 && errno != EAGAIN && errno != EINTR) || ecritReponse >= octets.count {
                                d.signature.fermer()  // la fin de la ligne ; ou la CLI ne lit plus (EPIPE)
                            }
                        default:
                            guard let (r, tampon) = retour else { break }
                            do {
                                if try tampon.remplir(depuis: r.fd) {
                                    r.fermer()
                                    reception = .recu(octets: tampon.longueur)
                                } else {
                                    reception = .recu(octets: tampon.longueur)
                                }
                            } catch ErreurTampon.depassement {
                                // Tampon déjà effacé ; fermer notre bout fait échouer l'écriture de
                                // l'enfant (EPIPE) : il n'y a plus personne pour recevoir la clé.
                                r.fermer()
                                reception = .depassement
                            } catch let ErreurTampon.entreeSortie(c) {
                                tampon.effacer()
                                r.fermer()
                                reception = .erreur(c)
                            } catch {
                                tampon.effacer()
                                r.fermer()
                                reception = .erreur(EIO)
                            }
                        }
                    }
                }
            } else {
                usleep(20_000)
            }

            if statut == nil {
                var s: Int32 = 0
                let w = waitpid(pid, &s, WNOHANG)
                if w == pid {
                    statut = s
                    graceApresFin = horloge.now.advanced(by: .milliseconds(500))
                }
            }
        }

        toutFermer()
        guard let s = statut else {
            // Inatteignable : on ne sort de la boucle qu'après avoir recueilli le statut.
            return ResultatCLI(issue: .lancementImpossible(ECHILD), sortie: Data(), erreurs: bufErreurs,
                               materiau: reception)
        }
        let issue: IssueCLI
        if s & 0x7f == 0 {
            issue = .termine(CodeSortie(brut: (s >> 8) & 0xff))
        } else {
            issue = .signal(s & 0x7f)
        }
        return ResultatCLI(issue: issue, sortie: bufSortie, erreurs: bufErreurs, materiau: reception)
    }
}
