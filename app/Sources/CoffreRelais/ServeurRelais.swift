import Darwin
import Foundation

/// Ce qu'une connexion est devenue (pour l'épreuve de construire.sh et les bancs).
public enum IssueConnexion: Sendable, Equatable {
    /// Refusée AVANT toute lecture : uid, jeton illisible, signature, ou saturation.
    case refusee(String)
    /// Pair accepté, mais message illisible ou absent dans le délai.
    case illisible(ErreurTrame)
    /// Servie : l'action et si la réponse dit `ok`.
    case servie(ActionRelais, ok: Bool)
}

/// Le côté APP du relais : écoute `<etat>/app.sock` et ne sert qu'un pair qui passe, dans cet ordre,
/// AVANT qu'un seul octet soit lu :
///   1. même uid (`getpeereid`) ;
///   2. jeton d'audit lisible (`LOCAL_PEERTOKEN`) ;
///   3. `verificateur` : le code désigné par ce jeton (signature valide, exigence, chemin).
/// Un pair refusé voit sa connexion fermée sans lecture ni réponse.
public final class ServeurRelais: @unchecked Sendable {
    public typealias Traitement = @Sendable (RequeteRelais) async -> ReponseRelais

    public let etat: URL
    let verificateur: VerificateurPair
    let uidAttendu: uid_t
    let journal: JournalRelais
    let lectureRequete: TimeInterval
    let connexionsMax: Int
    let traitement: Traitement
    let surIssue: (@Sendable (IssueConnexion) -> Void)?

    private let verrou = NSLock()
    private var ecoute: SocketPossedee?
    private var inodeSocket: ino_t = 0
    private var arrete = false
    private var enCours = 0

    public init(etat: URL, verificateur: VerificateurPair, uidAttendu: uid_t = getuid(), journal: JournalRelais,
                lectureRequete: TimeInterval = BornesRelais.lectureRequete,
                connexionsMax: Int = BornesRelais.connexionsSimultanees,
                surIssue: (@Sendable (IssueConnexion) -> Void)? = nil,
                traitement: @escaping Traitement) {
        self.etat = etat
        self.verificateur = verificateur
        self.uidAttendu = uidAttendu
        self.journal = journal
        self.lectureRequete = lectureRequete
        self.connexionsMax = connexionsMax
        self.surIssue = surIssue
        self.traitement = traitement
    }

    public var cheminSocket: URL { CheminsRelais.socket(etat: etat) }

    /// Ouvre la socket et lance la boucle d'acceptation (un fil dédié, arrêté par `arreter`).
    public func demarrer() throws(ErreurSocket) {
        let s = try SocketUnix.ecouter(etat: etat)
        var st = stat()
        let inode: ino_t = lstat(cheminSocket.path, &st) == 0 ? st.st_ino : 0
        verrou.lock()
        ecoute = s
        inodeSocket = inode
        arrete = false
        verrou.unlock()
        journal.noter(LigneJournal("relais à l'écoute"))
        let fil = Thread { [self] in boucle(s) }
        fil.name = "coffre.relais.acceptation"
        fil.start()
    }

    /// Arrête d'accepter, ferme la socket d'écoute et retire son chemin — seulement s'il désigne
    /// encore NOTRE socket (une autre instance a pu le reprendre).
    public func arreter() {
        verrou.lock()
        arrete = true
        let s = ecoute
        ecoute = nil
        let inode = inodeSocket
        verrou.unlock()
        var st = stat()
        if inode != 0, lstat(cheminSocket.path, &st) == 0, st.st_ino == inode {
            unlink(cheminSocket.path)
        }
        s?.fermer()
    }

    private var doitArreter: Bool {
        verrou.lock(); defer { verrou.unlock() }
        return arrete
    }

    private func boucle(_ s: SocketPossedee) {
        while !doitArreter {
            var p = pollfd(fd: s.fd, events: Int16(POLLIN), revents: 0)
            let n = poll(&p, 1, 200)
            if n <= 0 || doitArreter { continue }
            let c = accept(s.fd, nil, nil)
            if c < 0 { continue }
            let client = SocketPossedee(adopter: c)
            var un: Int32 = 1
            _ = fcntl(c, F_SETFD, FD_CLOEXEC)
            _ = setsockopt(c, SOL_SOCKET, SO_NOSIGPIPE, &un, socklen_t(MemoryLayout<Int32>.size))
            verrou.lock()
            let sature = enCours >= connexionsMax
            if !sature { enCours += 1 }
            verrou.unlock()
            if sature {
                client.fermer()
                terminer(.refusee("saturé : \(connexionsMax) connexions déjà servies"))
                continue
            }
            Task.detached { [self] in
                await servir(client)
                connexionTerminee()
            }
        }
    }

    private func connexionTerminee() {
        verrou.lock(); defer { verrou.unlock() }
        enCours -= 1
    }

    private func terminer(_ issue: IssueConnexion) {
        switch issue {
        case .refusee(let m): journal.noter(LigneJournal("pair refusé", motif: m))
        case .illisible(let e): journal.noter(LigneJournal("message illisible", motif: "\(e)"))
        case .servie(let a, let ok): journal.noter(LigneJournal("servie", action: a, nombres: ["ok": ok ? 1 : 0]))
        }
        surIssue?(issue)
    }

    /// Les étapes bloquantes (contrôle du pair, lecture, écriture) tournent hors du groupe coopératif.
    private func hors<T: Sendable>(_ travail: @escaping @Sendable () -> T) async -> T {
        await withCheckedContinuation { suite in
            DispatchQueue.global(qos: .userInitiated).async { suite.resume(returning: travail()) }
        }
    }

    enum Lu: Sendable {
        case refus(String)
        case illisible(ErreurTrame)
        case corps(Data)
    }

    private func servir(_ client: SocketPossedee) async {
        defer { client.fermer() }
        let lu: Lu = await hors { [self] in controlerPuisLire(client.fd) }
        let corps: Data
        switch lu {
        case .refus(let m):
            terminer(.refusee(m))
            return
        case .illisible(let e):
            terminer(.illisible(e))
            return
        case .corps(let c):
            corps = c
        }
        let (action, analyse) = AnalyseRelais.analyser(corps)
        let reponse: ReponseRelais
        switch analyse {
        case .refus(let r): reponse = r
        case .requete(let q): reponse = await traitement(q)
        }
        let json = reponse.json()
        _ = await hors { Trame.ecrire(json, fd: client.fd, delai: 10) }
        journal.noter(LigneJournal("réponse envoyée", action: action, nombres: ["octets": json.count]))
        terminer(.servie(action, ok: reponse.ok))
    }

    /// Le cœur de la garde : AUCUNE lecture tant que le pair n'est pas établi.
    private func controlerPuisLire(_ fd: Int32) -> Lu {
        guard let uid = IdentitePair.uid(fd) else { return .refus("uid du pair illisible") }
        guard uid == uidAttendu else { return .refus("uid \(uid) (attendu \(uidAttendu))") }
        guard let jeton = IdentitePair.jeton(fd) else { return .refus("jeton d'audit du pair illisible") }
        if case .refuse(let m) = verificateur.verifier(jeton) { return .refus(m) }
        switch Trame.lire(fd: fd, delai: lectureRequete) {
        case .success(let c):
            journal.noter(LigneJournal("requête lue", nombres: ["octets": c.count, "pid": Int(jeton.pid)]))
            return .corps(c)
        case .failure(let e):
            return .illisible(e)
        }
    }
}
