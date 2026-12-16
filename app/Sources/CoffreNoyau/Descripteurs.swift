import Darwin
import Foundation

/// Un descripteur possédé : fermé une fois, à la main ou à la libération.
///
/// Tous les descripteurs que le noyau crée sont :
///   • `FD_CLOEXEC` — aucun `exec` d'un autre composant du processus ne les emporte ;
///   • numérotés ≥ 10 — ils ne peuvent jamais coïncider avec 0, 1, 2 ou 3, les numéros que
///     `posix_spawn` leur donne chez l'enfant (un `dup2(3, 3)` ne retirerait pas `FD_CLOEXEC`,
///     et l'enfant ne recevrait rien : c'est le piège que ce plancher ferme) ;
///   • `F_SETNOSIGPIPE` — écrire dans un tube dont le lecteur est parti rend `EPIPE`, jamais un
///     SIGPIPE qui tuerait l'application qui tient la clé.
public final class DescripteurPossede: @unchecked Sendable {
    private let verrou = NSLock()
    private var _fd: Int32

    init(adopter fd: Int32) {
        _fd = fd
    }

    public var fd: Int32 {
        verrou.lock(); defer { verrou.unlock() }
        return _fd
    }

    public var estOuvert: Bool { fd >= 0 }

    public func fermer() {
        verrou.lock(); defer { verrou.unlock() }
        if _fd >= 0 {
            close(_fd)
            _fd = -1
        }
    }

    deinit {
        if _fd >= 0 { close(_fd) }
    }
}

public enum ErreurDescripteur: Error, Equatable, Sendable {
    case tube(Int32)
    case duplication(Int32)
    case reglage(Int32)
}

enum Descripteurs {
    /// Plancher des numéros de descripteurs du noyau (cf. `DescripteurPossede`).
    static let plancher: Int32 = 10

    /// Un tube anonyme, les deux bouts durcis.
    static func tube() throws(ErreurDescripteur) -> (lecture: DescripteurPossede, ecriture: DescripteurPossede) {
        var fds: [Int32] = [-1, -1]
        guard pipe(&fds) == 0 else { throw .tube(errno) }
        let l: Int32
        do {
            l = try durcir(fds[0])
        } catch {
            close(fds[1])
            throw error
        }
        let e: Int32
        do {
            e = try durcir(fds[1])
        } catch {
            close(l)
            throw error
        }
        return (DescripteurPossede(adopter: l), DescripteurPossede(adopter: e))
    }

    /// Déplace `fd` au-dessus du plancher avec `FD_CLOEXEC`, ferme l'original, pose `NOSIGPIPE`.
    /// Ferme `fd` dans tous les cas.
    private static func durcir(_ fd: Int32) throws(ErreurDescripteur) -> Int32 {
        let neuf = fcntl(fd, F_DUPFD_CLOEXEC, plancher)
        let e = errno
        close(fd)
        guard neuf >= 0 else { throw .duplication(e) }
        guard fcntl(neuf, F_SETNOSIGPIPE, 1) == 0 else {
            let e2 = errno
            close(neuf)
            throw .reglage(e2)
        }
        return neuf
    }

    /// Passe `fd` en non bloquant (le côté parent des tubes : la boucle d'entrées-sorties ne doit
    /// jamais s'arrêter sur un seul descripteur).
    static func nonBloquant(_ fd: Int32) throws(ErreurDescripteur) {
        let drapeaux = fcntl(fd, F_GETFL)
        guard drapeaux >= 0, fcntl(fd, F_SETFL, drapeaux | O_NONBLOCK) == 0 else { throw .reglage(errno) }
    }

    /// `/dev/null` en lecture, durci (entrée standard d'une commande qui ne lit rien).
    static func nulEnLecture() throws(ErreurDescripteur) -> DescripteurPossede {
        let fd = open("/dev/null", O_RDONLY | O_CLOEXEC)
        guard fd >= 0 else { throw .tube(errno) }
        let neuf = fcntl(fd, F_DUPFD_CLOEXEC, plancher)
        let e = errno
        close(fd)
        guard neuf >= 0 else { throw .duplication(e) }
        return DescripteurPossede(adopter: neuf)
    }
}
