import Darwin
import Foundation

/// Échecs d'un tampon verrouillé. Aucun ne porte d'octet du contenu.
public enum ErreurTampon: Error, Equatable, Sendable {
    /// `mmap` a refusé l'allocation (errno).
    case allocation(Int32)
    /// `mlock` a refusé : la mémoire pourrait partir dans l'échange disque. On REFUSE plutôt que
    /// de garder la clé perso dans une page qui peut être écrite sur le disque (SESSION.md § 3).
    case verrouillage(Int32)
    /// Plus d'octets que la capacité : le contenu est effacé, rien n'est gardé.
    case depassement
    /// `read`/`write` en échec (errno).
    case entreeSortie(Int32)
    /// Le tube n'a pas tout pris d'un coup (écriture non bloquante partielle) : refus, pas d'attente.
    case tubePlein
    /// Le tampon a été effacé (verrouillage) : il n'y a plus rien à transmettre.
    case efface
}

/// Tampon du matériau de session : pages `mlock`ées, jamais converties en `String`/`Data`/`[UInt8]`,
/// effacées par `memset_s` (que le compilateur n'a pas le droit de supprimer, contrairement à un
/// `memset` sur une zone qu'on libère juste après).
///
/// Le contenu n'entre et ne sort que par des descripteurs (`remplir(depuis:)`, `ecrireTout(vers:)`) :
/// il n'existe AUCUN accesseur qui rende les octets à du code Swift. C'est ce qui garantit, par
/// construction, que la clé ne finit ni dans un journal, ni dans une chaîne, ni dans un argument.
///
/// Concurrence : l'ouverture remplit le tampon depuis le fil d'entrées-sorties du lanceur pendant que
/// la session (acteur principal) peut demander un verrouillage. Chaque accès passe par un verrou.
public final class TamponVerrouille: @unchecked Sendable {
    /// SESSION.md § 1 : une ligne, au plus 8 192 octets.
    public static let capaciteMateriau = 8192

    public let capacite: Int
    private let base: UnsafeMutableRawPointer
    /// Taille réellement allouée (pages entières) : c'est TOUTE cette zone qui est effacée.
    private let taille: Int
    private let verrou = NSLock()
    private var _longueur = 0
    private var _efface = false
    private let observateurEffacement: (@Sendable (UnsafeRawBufferPointer) -> Void)?

    /// - Parameters:
    ///   - capacite: nombre maximal d'octets de contenu.
    ///   - observateurEffacement: BANC SEULEMENT — appelé juste APRÈS `memset_s`, AVANT `munlock`,
    ///     avec la zone entière. Permet de prouver l'effacement sans lecture hasardeuse de mémoire.
    ///   - verrouiller: `mlock` par défaut ; injectable pour éprouver le refus.
    init(capacite: Int,
         observateurEffacement: (@Sendable (UnsafeRawBufferPointer) -> Void)?,
         verrouiller: (UnsafeMutableRawPointer, Int) -> Int32) throws(ErreurTampon) {
        precondition(capacite > 0)
        let page = Int(getpagesize())
        // +1 : un octet de plus que la capacité doit pouvoir ARRIVER pour que le dépassement se
        // voie (sinon « exactement 8 192 » et « 9 000 tronqués à 8 192 » seraient identiques).
        let taille = ((capacite + 1 + page - 1) / page) * page
        let p = mmap(nil, taille, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANON, -1, 0)
        guard let p, p != MAP_FAILED else { throw .allocation(errno) }
        if verrouiller(p, taille) != 0 {
            let e = errno
            munmap(p, taille)
            throw .verrouillage(e)
        }
        // Un enfant créé par fork n'hérite pas de ces pages (posix_spawn n'en fait pas, mais
        // n'importe quelle bibliothèque du processus pourrait).
        _ = minherit(p, taille, Int32(VM_INHERIT_NONE))
        self.base = p
        self.taille = taille
        self.capacite = capacite
        self.observateurEffacement = observateurEffacement
    }

    /// Tampon de production pour le matériau de session (8 192 octets, `mlock`).
    public convenience init() throws(ErreurTampon) {
        try self.init(capacite: Self.capaciteMateriau, observateurEffacement: nil,
                      verrouiller: { mlock($0, $1) })
    }

    deinit {
        effacer()
        munlock(base, taille)
        munmap(base, taille)
    }

    public var longueur: Int {
        verrou.lock(); defer { verrou.unlock() }
        return _longueur
    }

    public var estEfface: Bool {
        verrou.lock(); defer { verrou.unlock() }
        return _efface
    }

    /// Lit ce qui est disponible sur `fd` à la suite du contenu. Rend `true` à la fin du flux.
    /// Au-delà de la capacité : tout est effacé et `.depassement` est levée.
    public func remplir(depuis fd: Int32) throws(ErreurTampon) -> Bool {
        verrou.lock(); defer { verrou.unlock() }
        guard !_efface else { throw .efface }
        let reste = capacite + 1 - _longueur
        let n = read(fd, base.advanced(by: _longueur), reste)
        if n < 0 {
            let e = errno
            if e == EAGAIN || e == EINTR { return false }
            throw .entreeSortie(e)
        }
        if n == 0 { return true }
        _longueur += n
        if _longueur > capacite {
            effacerSansVerrou()
            throw .depassement
        }
        return false
    }

    /// Pose `octets` à la suite du contenu : la seule entrée qui ne vienne pas d'un descripteur, pour la clé papier que
    /// L'utilisateur TAPE dans l'app (elle n'a pas de processus enfant d'où arriver). Comme `remplir`, un dépassement efface
    /// tout. Rien ne sort par là : le tampon n'a toujours aucun accesseur qui rende ses octets.
    public func ajouter(_ octets: UnsafeRawBufferPointer) throws(ErreurTampon) {
        verrou.lock(); defer { verrou.unlock() }
        guard !_efface else { throw .efface }
        guard _longueur + octets.count <= capacite else {
            effacerSansVerrou()
            throw .depassement
        }
        if let source = octets.baseAddress, octets.count > 0 {
            memcpy(base.advanced(by: _longueur), source, octets.count)
            _longueur += octets.count
        }
    }

    /// Écrit tout le contenu sur `fd` (un tube NON bloquant), en une fois. Une écriture partielle
    /// est un refus : on n'attend jamais qu'un lecteur vide le tube pendant qu'on tient la clé.
    public func ecrireTout(vers fd: Int32) throws(ErreurTampon) {
        verrou.lock(); defer { verrou.unlock() }
        guard !_efface else { throw .efface }
        var ecrit = 0
        while ecrit < _longueur {
            let n = write(fd, base.advanced(by: ecrit), _longueur - ecrit)
            if n < 0 {
                let e = errno
                if e == EINTR { continue }
                if e == EAGAIN { throw .tubePlein }
                throw .entreeSortie(e)
            }
            ecrit += n
        }
    }

    /// Efface la zone ENTIÈRE (`memset_s`). Idempotent. Après effacement, le tampon est inutilisable.
    public func effacer() {
        verrou.lock(); defer { verrou.unlock() }
        effacerSansVerrou()
    }

    private func effacerSansVerrou() {
        _ = memset_s(base, taille, 0, taille)
        _longueur = 0
        _efface = true
        observateurEffacement?(UnsafeRawBufferPointer(start: base, count: taille))
    }
}
