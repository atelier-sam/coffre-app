import Darwin
import Foundation

/// Ce dont l'hôte a besoin, injectable : les bancs le font tourner en processus, avec des tubes, une
/// socket temporaire et des vérifications factices ; `main.swift` y met les vraies.
public struct DependancesHote: Sendable {
    /// Dossier d'état : la socket est `<etat>/app.sock`.
    public var etat: URL
    /// Le paquet Coffre.app qui CONTIENT l'hôte (nil : l'hôte n'est pas dans un paquet reconnu).
    public var paquetApp: URL?
    /// Premier argument que Chrome passe à l'hôte : l'origine de l'appelant.
    public var origine: String?
    public var verificateurParent: VerificateurParent
    /// Ce que l'hôte exige de l'app à l'autre bout de la socket, AVANT d'y écrire un octet.
    public var verificateurServeur: VerificateurPair
    public var uidAttendu: uid_t
    /// Lance l'app de SON paquet (par chemin). Rend vrai si le lancement a été accepté.
    public var lancerApp: @Sendable (URL) -> Bool
    public var journal: JournalRelais
    public var attenteSocket: TimeInterval
    public var delaiReponse: TimeInterval

    public init(etat: URL, paquetApp: URL?, origine: String?, verificateurParent: VerificateurParent,
                verificateurServeur: VerificateurPair, uidAttendu: uid_t = getuid(),
                lancerApp: @escaping @Sendable (URL) -> Bool, journal: JournalRelais,
                attenteSocket: TimeInterval = BornesRelais.attenteSocket,
                delaiReponse: TimeInterval = BornesRelais.reponse) {
        self.etat = etat
        self.paquetApp = paquetApp
        self.origine = origine
        self.verificateurParent = verificateurParent
        self.verificateurServeur = verificateurServeur
        self.uidAttendu = uidAttendu
        self.lancerApp = lancerApp
        self.journal = journal
        self.attenteSocket = attenteSocket
        self.delaiReponse = delaiReponse
    }
}

/// L'hôte de messagerie native : UN message par lancement (`chrome.runtime.sendNativeMessage`), une
/// réponse, puis sortie. Sa sortie standard est le canal de Chrome : RIEN d'autre n'y est écrit.
public enum HoteNatif {
    public static let motifsDeRefus = (
        origine: "hôte appelé par une autre origine que l'extension de capture",
        paquet: "Coffre.app introuvable autour de l'hôte (il doit vivre dans Coffre.app/Contents/Helpers)",
        lancement: "Coffre.app n'a pas pu être lancée",
        absente: "Coffre.app ne répond pas (aucune socket après le délai)",
        sansReponse: "Coffre.app a fermé la connexion sans répondre (cet hôte n'est pas celui de son paquet ?)",
        illisible: "réponse illisible de Coffre.app"
    )

    /// Lit un message sur `entree`, écrit la réponse sur `sortie`. Rend le code de sortie du processus.
    @discardableResult
    public static func executer(entree: Int32, sortie: Int32, dependances d: DependancesHote) -> Int32 {
        let corps: Data
        switch Trame.lire(fd: entree, delai: nil) {
        case .success(let c):
            corps = c
        case .failure(.finDeFlux), .failure(.enteteIncomplet):
            // Rien à quoi répondre (comme l'hôte Python).
            d.journal.noter(LigneJournal("aucun message"))
            return 0
        case .failure(let e):
            // Longueur hors borne : le corps n'a pas été lu ; on le dit à Chrome.
            d.journal.noter(LigneJournal("message refusé", motif: "\(e)"))
            repondre(.erreur(MessagesRelais.messageIllisible), sortie: sortie, action: .illisible, journal: d.journal)
            return 0
        }
        let (action, analyse) = AnalyseRelais.analyser(corps)
        d.journal.noter(LigneJournal("message reçu", action: action, nombres: ["octets": corps.count]))
        let reponse = traiter(analyse, d)
        repondre(reponse, sortie: sortie, action: action, journal: d.journal)
        return 0
    }

    private static func repondre(_ r: ReponseRelais, sortie: Int32, action: ActionRelais, journal: JournalRelais) {
        let json = r.json()
        let e = Trame.ecrire(json, fd: sortie, delai: 30)
        var nombres = ["octets": json.count, "ok": r.ok ? 1 : 0]
        if case .failure = e { nombres["ecrit"] = 0 }
        journal.noter(LigneJournal("réponse", action: action, nombres: nombres))
    }

    static func traiter(_ analyse: AnalyseRelais, _ d: DependancesHote) -> ReponseRelais {
        let q: RequeteRelais
        switch analyse {
        case .refus(let r): return r
        case .requete(let r): q = r
        }
        switch q {
        case .ping:
            // La forme de l'hôte Python ; `dashboard` dit désormais : Coffre.app est là.
            return .ping(dashboard: d.paquetApp.map { FileManager.default.fileExists(atPath: $0.path) } ?? false)
        case .epreuvePair:
            // Épreuve du pair : sans contrôle du parent (construire.sh la joue depuis bash), SANS lancer
            // l'app ; l'app n'y répond que « pair accepté », sans rien servir.
            return relayer(q, d, lancer: false)
        case .ouvrirApp, .chercher, .enregistrer, .etatCompte, .services, .rangerCle, .cleConnue, .comptesDuSite, .remplir:
            guard d.origine == IdentitesRelais.origineExtension else {
                d.journal.noter(LigneJournal("hôte refusé", action: q.action, motif: "origine"))
                return .erreur(motifsDeRefus.origine)
            }
            if case .refuse(let m) = d.verificateurParent.verifier() {
                d.journal.noter(LigneJournal("hôte refusé", action: q.action, motif: m))
                return .erreur("Hôte refusé : \(m)")
            }
            // Ouvrir une page ou copier une clé ne lance pas Coffre.app ; un geste dans l'extension, si.
            return relayer(q, d, lancer: q.action != .comptesDuSite && q.action != .cleConnue)
        }
    }

    static func relayer(_ q: RequeteRelais, _ d: DependancesHote, lancer: Bool) -> ReponseRelais {
        guard let paquet = d.paquetApp else { return .erreur(motifsDeRefus.paquet) }
        let chemin = CheminsRelais.socket(etat: d.etat).path
        var socket = try? SocketUnix.connecter(chemin)
        if socket == nil {
            guard lancer else { return .erreur(motifsDeRefus.absente) }
            d.journal.noter(LigneJournal("lancement de Coffre.app", action: q.action))
            guard d.lancerApp(paquet) else { return .erreur(motifsDeRefus.lancement) }
            let fin = ContinuousClock.now.advanced(by: .milliseconds(Int64(d.attenteSocket * 1000)))
            while socket == nil && ContinuousClock.now < fin {
                usleep(100_000)
                socket = try? SocketUnix.connecter(chemin)
            }
        }
        guard let s = socket else { return .erreur(motifsDeRefus.absente) }
        defer { s.fermer() }

        // Le SERVEUR d'abord : une socket à ce chemin peut être tenue par n'importe quel processus de
        // l'utilisateur. Rien — surtout pas un mot de passe — n'est écrit avant qu'il soit établi.
        guard let uid = IdentitePair.uid(s.fd), uid == d.uidAttendu else {
            return refusServeur("uid du serveur", d, q)
        }
        guard let jeton = IdentitePair.jeton(s.fd) else { return refusServeur("jeton d'audit du serveur illisible", d, q) }
        if case .refuse(let m) = d.verificateurServeur.verifier(jeton) { return refusServeur(m, d, q) }

        let corps = q.corps()
        if case .failure(let e) = Trame.ecrire(corps, fd: s.fd, delai: 10) {
            // L'app qui refuse un pair ferme SANS lire : l'écriture rend alors EPIPE (mesuré sur les
            // binaires signés). C'est un refus de l'app, pas une panne d'envoi : dit comme tel.
            if e == .ecriture(EPIPE) || e == .ecriture(ECONNRESET) { return .erreur(motifsDeRefus.sansReponse) }
            return .erreur("envoi à Coffre.app impossible (\(e))")
        }
        d.journal.noter(LigneJournal("requête relayée", action: q.action, nombres: ["octets": corps.count]))
        switch Trame.lire(fd: s.fd, delai: d.delaiReponse) {
        case .success(let r):
            return ReponseRelais.depuis(r) ?? .erreur(motifsDeRefus.illisible)
        case .failure(.finDeFlux), .failure(.lecture(ECONNRESET)):
            return .erreur(motifsDeRefus.sansReponse)
        case .failure(.delai):
            return .erreur("Coffre.app n'a pas répondu en \(Int(d.delaiReponse)) s")
        case .failure(let e):
            return .erreur("\(motifsDeRefus.illisible) (\(e))")
        }
    }

    private static func refusServeur(_ m: String, _ d: DependancesHote, _ q: RequeteRelais) -> ReponseRelais {
        d.journal.noter(LigneJournal("serveur refusé", action: q.action, motif: m))
        return .erreur("La socket de Coffre est tenue par un autre programme que Coffre.app : rien n'a été envoyé (\(m))")
    }

    // MARK: - Le paquet de l'hôte

    /// `<X>.app/Contents/Helpers/<hôte>` ⇒ `<X>.app`, si son Info.plist dit `com.atelier-sam.coffre`.
    public static func paquetEnglobant(executable: URL) -> URL? {
        let exe = URL(fileURLWithPath: cheminReel(executable))
        let helpers = exe.deletingLastPathComponent()
        let contents = helpers.deletingLastPathComponent()
        let paquet = contents.deletingLastPathComponent()
        guard helpers.lastPathComponent == "Helpers", contents.lastPathComponent == "Contents",
              paquet.pathExtension == "app",
              let plist = NSDictionary(contentsOf: contents.appendingPathComponent("Info.plist")),
              plist["CFBundleIdentifier"] as? String == IdentitesRelais.identifiantApp else { return nil }
        return paquet
    }

    /// Le chemin de l'exécutable en cours (dyld), liens résolus.
    public static func executableEnCours() -> URL? {
        var taille: UInt32 = 0
        _ = _NSGetExecutablePath(nil, &taille)
        var tampon = [CChar](repeating: 0, count: Int(taille) + 1)
        guard _NSGetExecutablePath(&tampon, &taille) == 0 else { return nil }
        let chemin = tampon.withUnsafeBufferPointer { String(cString: $0.baseAddress!) }
        return URL(fileURLWithPath: chemin)
    }

    /// Lance l'app PAR SON CHEMIN (`open -g <paquet>` : sans la mettre devant ; elle vient devant
    /// d'elle-même si elle doit demander le déverrouillage). Entrée et sorties sur /dev/null : la sortie
    /// standard de l'hôte est le canal de Chrome, un enfant ne doit jamais y écrire.
    public static func lancerParChemin(_ paquet: URL) -> Bool {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/open")
        p.arguments = ["-g", paquet.path]
        p.environment = ["PATH": "/usr/bin:/bin", "HOME": CheminsRelais.maison()]
        p.standardInput = FileHandle.nullDevice
        p.standardOutput = FileHandle.nullDevice
        p.standardError = FileHandle.nullDevice
        do {
            try p.run()
        } catch {
            return false
        }
        p.waitUntilExit()
        return p.terminationStatus == 0
    }
}
