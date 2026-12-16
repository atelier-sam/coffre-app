import Darwin
import Foundation

/// Où vit la socket : `<COFFRE_ETAT>/app.sock`, le dossier d'état de la CLI (config.py). DÉRIVÉE de
/// l'état, pour que les bancs n'utilisent qu'un état temporaire.
public enum CheminsRelais {
    public static let nomSocket = "app.sock"

    /// `~/Library/Application Support/Coffre`, la maison lue dans la base des comptes (comme le
    /// lanceur de la CLI), pas dans une variable d'environnement.
    public static func etatParDefaut() -> URL {
        URL(fileURLWithPath: maison()).appendingPathComponent("Library/Application Support/Coffre", isDirectory: true)
    }

    /// La maison de l'utilisateur, lue dans la base des comptes.
    public static func maison() -> String {
        if let pw = getpwuid(getuid()), let dir = pw.pointee.pw_dir { return String(cString: dir) }
        return NSHomeDirectory()
    }

    /// La règle de config.py (`_reel`) : `COFFRE_ETAT` s'il est posé et non vide, sinon le défaut.
    public static func etat(environnement: [String: String]) -> URL {
        if let e = environnement["COFFRE_ETAT"], !e.isEmpty { return URL(fileURLWithPath: e, isDirectory: true) }
        return etatParDefaut()
    }

    public static func socket(etat: URL) -> URL {
        etat.appendingPathComponent(nomSocket)
    }
}

public enum ErreurSocket: Error, Equatable, Sendable, CustomStringConvertible {
    case cheminTropLong(Int)
    case dossier(String)
    case occupe(String)
    case appel(String, Int32)

    public var description: String {
        switch self {
        case .cheminTropLong(let n): "chemin de socket trop long (\(n) octets, 103 au plus)"
        case .dossier(let m): "dossier d'état refusé : \(m)"
        case .occupe(let m): "chemin de socket occupé : \(m)"
        case .appel(let f, let e): "\(f) : errno \(e) (\(String(cString: strerror(e))))"
        }
    }
}

/// Un descripteur de socket possédé : fermé une fois.
public final class SocketPossedee: @unchecked Sendable {
    private let verrou = NSLock()
    private var _fd: Int32

    public init(adopter fd: Int32) { _fd = fd }

    public var fd: Int32 {
        verrou.lock(); defer { verrou.unlock() }
        return _fd
    }

    public func fermer() {
        verrou.lock(); defer { verrou.unlock() }
        if _fd >= 0 {
            close(_fd)
            _fd = -1
        }
    }

    deinit { if _fd >= 0 { close(_fd) } }
}

public enum SocketUnix {
    static func adresse(_ chemin: String) throws(ErreurSocket) -> sockaddr_un {
        var a = sockaddr_un()
        let octets = Array(chemin.utf8)
        let capacite = MemoryLayout.size(ofValue: a.sun_path)
        // Jamais tronqué : un chemin coupé désignerait une AUTRE socket.
        guard octets.count < capacite else { throw .cheminTropLong(octets.count) }
        a.sun_family = sa_family_t(AF_UNIX)
        a.sun_len = UInt8(MemoryLayout<sockaddr_un>.size)
        withUnsafeMutableBytes(of: &a.sun_path) { p in
            for (i, o) in octets.enumerated() { p[i] = o }
            p[octets.count] = 0
        }
        return a
    }

    /// Une socket de flux, `FD_CLOEXEC` (aucun enfant ne l'hérite) et `SO_NOSIGPIPE` (écrire vers un
    /// pair parti rend EPIPE, jamais un SIGPIPE qui tuerait l'app qui tient la clé).
    static func creer() throws(ErreurSocket) -> SocketPossedee {
        let fd = socket(AF_UNIX, SOCK_STREAM, 0)
        guard fd >= 0 else { throw .appel("socket", errno) }
        var un: Int32 = 1
        guard fcntl(fd, F_SETFD, FD_CLOEXEC) == 0,
              setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &un, socklen_t(MemoryLayout<Int32>.size)) == 0 else {
            let e = errno
            close(fd)
            throw .appel("réglage de la socket", e)
        }
        return SocketPossedee(adopter: fd)
    }

    /// Le dossier d'état : créé 0700 s'il manque, ramené à 0700 s'il est plus ouvert (la règle
    /// d'`assurer_dossier` de la CLI). Refusé s'il n'est pas un VRAI dossier à l'utilisateur (un lien
    /// symbolique enverrait la socket ailleurs).
    public static func preparerDossier(_ dossier: URL) throws(ErreurSocket) {
        let p = dossier.path
        if mkdir(p, 0o700) != 0 && errno != EEXIST { throw .appel("mkdir \(p)", errno) }
        var st = stat()
        guard lstat(p, &st) == 0 else { throw .appel("lstat \(p)", errno) }
        guard st.st_mode & S_IFMT == S_IFDIR else { throw .dossier("\(p) n'est pas un dossier (lien ?)") }
        guard st.st_uid == getuid() else { throw .dossier("\(p) appartient à l'uid \(st.st_uid)") }
        if st.st_mode & 0o077 != 0 {
            guard chmod(p, 0o700) == 0 else { throw .appel("chmod 0700 \(p)", errno) }
        }
    }

    /// Écoute sur `<etat>/app.sock` (0600, dans un dossier 0700). Une socket périmée (ou un lien) à cet
    /// endroit est retirée ; tout autre fichier fait refuser — on ne supprime pas ce qu'on ne connaît pas.
    public static func ecouter(etat: URL) throws(ErreurSocket) -> SocketPossedee {
        try preparerDossier(etat)
        let chemin = CheminsRelais.socket(etat: etat).path
        var a = try adresse(chemin)
        var st = stat()
        if lstat(chemin, &st) == 0 {
            let type = st.st_mode & S_IFMT
            guard type == S_IFSOCK || type == S_IFLNK else { throw .occupe("\(chemin) existe et n'est pas une socket") }
            guard unlink(chemin) == 0 else { throw .appel("unlink \(chemin)", errno) }
        }
        let s = try creer()
        let r = withUnsafePointer(to: &a) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { bind(s.fd, $0, socklen_t(MemoryLayout<sockaddr_un>.size)) }
        }
        guard r == 0 else { throw .appel("bind \(chemin)", errno) }
        guard chmod(chemin, 0o600) == 0 else { throw .appel("chmod 0600 \(chemin)", errno) }
        let drapeaux = fcntl(s.fd, F_GETFL)
        guard drapeaux >= 0, fcntl(s.fd, F_SETFL, drapeaux | O_NONBLOCK) == 0 else { throw .appel("O_NONBLOCK", errno) }
        guard listen(s.fd, 16) == 0 else { throw .appel("listen", errno) }
        return s
    }

    public static func connecter(_ chemin: String) throws(ErreurSocket) -> SocketPossedee {
        var a = try adresse(chemin)
        let s = try creer()
        let r = withUnsafePointer(to: &a) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { connect(s.fd, $0, socklen_t(MemoryLayout<sockaddr_un>.size)) }
        }
        guard r == 0 else { throw .appel("connect", errno) }
        return s
    }
}
