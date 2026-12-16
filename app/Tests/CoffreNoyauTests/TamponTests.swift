// Le tampon du matériau : mlock, lecture bornée à 8 192 octets, effacement memset_s de la zone
// ENTIÈRE. L'effacement se prouve par un observateur appelé APRÈS memset_s (jamais par une lecture
// de mémoire libérée).

import Darwin
import Foundation
import Testing
@testable import CoffreNoyau

@Suite("Tampon verrouillé")
struct TamponTests {
    private func tampon(_ obs: ObservateurEffacement,
                        verrouiller: @escaping (UnsafeMutableRawPointer, Int) -> Int32 = { mlock($0, $1) })
        throws -> TamponVerrouille {
        try TamponVerrouille(capacite: TamponVerrouille.capaciteMateriau, observateurEffacement: obs.noter,
                             verrouiller: verrouiller)
    }

    /// Remplit le tampon avec `n` octets 0xAB passés par un vrai tube.
    private func remplir(_ t: TamponVerrouille, _ n: Int) throws -> Result<Int, ErreurTampon> {
        let tube = try Descripteurs.tube()
        let octets = [UInt8](repeating: 0xAB, count: n)
        let ecrivain = Thread {
            _ = octets.withUnsafeBytes { write(tube.ecriture.fd, $0.baseAddress!, n) }
            tube.ecriture.fermer()
        }
        ecrivain.start()
        do {
            while try !t.remplir(depuis: tube.lecture.fd) {}
            return .success(t.longueur)
        } catch {
            return .failure(error)
        }
    }

    @Test("effacer met la zone ENTIÈRE à zéro, après usage réel")
    func effacerMetToutAZero() throws {
        let obs = ObservateurEffacement()
        let t = try tampon(obs)
        #expect(try remplir(t, 1000) == .success(1000))
        t.effacer()
        let z = try #require(obs.zones.first)
        #expect(z.taille > TamponVerrouille.capaciteMateriau, "toute l'allocation, pas seulement le contenu")
        #expect(z.toutAZero, "memset_s a laissé des octets non nuls")
        #expect(t.longueur == 0)
        #expect(t.estEfface)
    }

    @Test("exactement 8 192 octets passent ; un de plus : effacé, dépassement")
    func lectureBornee() throws {
        let obs = ObservateurEffacement()
        let juste = try tampon(obs)
        #expect(try remplir(juste, 8192) == .success(8192))
        #expect(obs.zones.isEmpty, "rien n'est effacé tant que la borne tient")

        let obs2 = ObservateurEffacement()
        let trop = try tampon(obs2)
        #expect(try remplir(trop, 8193) == .failure(.depassement))
        #expect(trop.longueur == 0)
        #expect(obs2.zones.count == 1 && obs2.zones[0].toutAZero, "le dépassement efface ce qui est arrivé")
    }

    @Test("mlock refusé ⇒ pas de tampon (jamais une clé dans une page échangeable)")
    func refusSansMlock() {
        let obs = ObservateurEffacement()
        #expect(throws: ErreurTampon.verrouillage(EAGAIN)) {
            _ = try tampon(obs, verrouiller: { _, _ in errno = EAGAIN; return -1 })
        }
    }

    @Test("8 192 octets entrent d'un coup dans un tube vide non bloquant (hypothèse d'executerPerso)")
    func ecritureEnUneFois() throws {
        let t = try tampon(ObservateurEffacement())
        #expect(try remplir(t, 8192) == .success(8192))
        let tube = try Descripteurs.tube()
        try Descripteurs.nonBloquant(tube.ecriture.fd)
        try t.ecrireTout(vers: tube.ecriture.fd)
        tube.ecriture.fermer()
        var total = 0
        var lu = [UInt8](repeating: 0, count: 16384)
        while true {
            let n = read(tube.lecture.fd, &lu, lu.count)
            if n <= 0 { break }
            total += n
        }
        #expect(total == 8192)
    }

    @Test("un tampon effacé ne transmet plus rien")
    func effaceNeTransmetPlus() throws {
        let t = try tampon(ObservateurEffacement())
        _ = try remplir(t, 10)
        t.effacer()
        let tube = try Descripteurs.tube()
        #expect(throws: ErreurTampon.efface) { try t.ecrireTout(vers: tube.ecriture.fd) }
    }

    @Test("les descripteurs du noyau sont ≥ 10 et FD_CLOEXEC")
    func descripteursDurcis() throws {
        let tube = try Descripteurs.tube()
        for d in [tube.lecture, tube.ecriture] {
            #expect(d.fd >= Descripteurs.plancher)
            #expect(fcntl(d.fd, F_GETFD) & FD_CLOEXEC != 0)
        }
    }
}
