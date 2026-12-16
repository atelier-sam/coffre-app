import Darwin
import Foundation

/// Échec de lecture ou d'écriture d'une trame. Aucun cas ne porte d'octet du message.
public enum ErreurTrame: Error, Equatable, Sendable {
    /// Aucun octet : l'autre bout a fermé sans rien envoyer.
    case finDeFlux
    /// Moins de 4 octets d'en-tête.
    case enteteIncomplet
    /// Longueur annoncée nulle ou au-delà de la borne : le corps n'est PAS lu.
    case longueur(UInt32)
    case tronque(attendu: Int, recu: Int)
    case delai
    case lecture(Int32)
    case ecriture(Int32)
    /// Corps à écrire au-delà de la borne : rien n'est écrit.
    case tropLong(Int)
}

/// La trame de la messagerie native de Chrome : longueur sur 4 octets dans l'ordre NATIF, puis le
/// corps (JSON UTF-8). La même trame sert entre l'hôte et l'app : un seul format, un seul lecteur.
public enum Trame {
    /// L'en-tête de `n` octets, ordre natif (ce que Chrome écrit et lit).
    public static func entete(_ n: Int) -> [UInt8] {
        withUnsafeBytes(of: UInt32(truncatingIfNeeded: n)) { Array($0) }
    }

    public static func encoder(_ corps: Data, borne: Int = BornesRelais.message) throws(ErreurTrame) -> Data {
        guard corps.count <= borne else { throw .tropLong(corps.count) }
        return Data(entete(corps.count)) + corps
    }

    /// Lit UNE trame. `delai` nil : attente sans borne (l'entrée standard que Chrome tient ouverte).
    /// Une longueur hors borne est refusée AVANT de lire le corps.
    public static func lire(fd: Int32, borne: Int = BornesRelais.message,
                            delai: TimeInterval?) -> Result<Data, ErreurTrame> {
        let echeance = delai.map { ContinuousClock.now.advanced(by: .milliseconds(Int64($0 * 1000))) }
        let tete: [UInt8]
        switch Flux.lireExactement(fd: fd, n: 4, echeance: echeance) {
        case .success(let o): tete = o
        case .failure(.tronque(_, 0)): return .failure(.finDeFlux)
        case .failure(.tronque): return .failure(.enteteIncomplet)
        case .failure(let e): return .failure(e)
        }
        let n = tete.withUnsafeBytes { $0.loadUnaligned(as: UInt32.self) }
        guard n > 0, Int(n) <= borne else { return .failure(.longueur(n)) }
        return Flux.lireExactement(fd: fd, n: Int(n), echeance: echeance).map { Data($0) }
    }

    public static func ecrire(_ corps: Data, fd: Int32, borne: Int = BornesRelais.message,
                              delai: TimeInterval?) -> Result<Void, ErreurTrame> {
        let trame: Data
        do {
            trame = try encoder(corps, borne: borne)
        } catch {
            return .failure(error)
        }
        let echeance = delai.map { ContinuousClock.now.advanced(by: .milliseconds(Int64($0 * 1000))) }
        return Flux.ecrireTout(fd: fd, trame, echeance: echeance)
    }
}

/// Lectures et écritures bornées dans le temps, par `poll` (le descripteur peut être bloquant ou non).
enum Flux {
    /// Millisecondes restantes pour `poll` (-1 : sans borne ; 0 : échéance passée).
    static func restant(_ echeance: ContinuousClock.Instant?) -> Int32 {
        guard let echeance else { return -1 }
        let d = ContinuousClock.now.duration(to: echeance)
        if d <= .zero { return 0 }
        let ms = d.components.seconds * 1000 + d.components.attoseconds / 1_000_000_000_000_000
        return Int32(clamping: max(1, ms))
    }

    static func attendre(fd: Int32, evenement: Int16, echeance: ContinuousClock.Instant?) -> Result<Void, ErreurTrame> {
        while true {
            let ms = restant(echeance)
            if ms == 0 { return .failure(.delai) }
            var p = pollfd(fd: fd, events: evenement, revents: 0)
            let n = poll(&p, 1, ms)
            if n > 0 { return .success(()) }  // prêt, ou fermé/erreur : la lecture/écriture le dira
            if n == 0 { return .failure(.delai) }
            if errno != EINTR { return .failure(.lecture(errno)) }
        }
    }

    static func lireExactement(fd: Int32, n: Int, echeance: ContinuousClock.Instant?) -> Result<[UInt8], ErreurTrame> {
        var tampon = [UInt8](repeating: 0, count: n)
        var lu = 0
        while lu < n {
            if case .failure(let e) = attendre(fd: fd, evenement: Int16(POLLIN), echeance: echeance) { return .failure(e) }
            let r = tampon.withUnsafeMutableBytes { read(fd, $0.baseAddress!.advanced(by: lu), n - lu) }
            if r > 0 {
                lu += r
            } else if r == 0 {
                return .failure(.tronque(attendu: n, recu: lu))
            } else if errno != EINTR && errno != EAGAIN {
                return .failure(.lecture(errno))
            }
        }
        return .success(tampon)
    }

    static func ecrireTout(fd: Int32, _ donnees: Data, echeance: ContinuousClock.Instant?) -> Result<Void, ErreurTrame> {
        var ecrit = 0
        while ecrit < donnees.count {
            if case .failure(let e) = attendre(fd: fd, evenement: Int16(POLLOUT), echeance: echeance) {
                return .failure(e == .delai ? .delai : .ecriture(EIO))
            }
            let w = donnees.withUnsafeBytes { write(fd, $0.baseAddress!.advanced(by: ecrit), donnees.count - ecrit) }
            if w > 0 {
                ecrit += w
            } else if w < 0 && errno != EINTR && errno != EAGAIN {
                return .failure(.ecriture(errno))
            }
        }
        return .success(())
    }
}
