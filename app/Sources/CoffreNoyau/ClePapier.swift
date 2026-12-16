import Darwin
import Foundation

/// Pourquoi une saisie n'est pas gardée. Aucun cas ne porte un caractère de la saisie : on nomme la règle, jamais la valeur.
public enum RefusClePapier: Error, Equatable, Sendable, CustomStringConvertible {
    /// Pas la forme d'une clé papier (`AGE-SECRET-KEY-1` suivi de 58 caractères de l'alphabet de la clé).
    case forme(String)
    /// Le tampon verrouillé n'a pas pu être alloué (mlock refusé : on ne garde pas une clé dans une page échangeable).
    case memoire(ErreurTampon)
    /// Déjà effacée : plus rien à transmettre.
    case efface
    /// Le tube vers la CLI n'a pas pu être préparé (errno).
    case tube(Int32)

    public var description: String {
        switch self {
        case .forme(let m): "Clé papier refusée : \(m)"
        case .memoire: "Mémoire protégée indisponible : la clé papier n'est pas gardée"
        case .efface: "La clé papier a été effacée : retape-la"
        case .tube: "Impossible de préparer le canal vers la CLI : rien n'est parti"
        }
    }
}

/// La clé papier tapée par l'utilisateur, gardée en mémoire VERROUILLÉE jusqu'au dernier essai de l'étape 4 (PLAN § 9.12).
///
/// Ce que cette classe garantit PAR CONSTRUCTION :
///   • les octets vivent dans un `TamponVerrouille` (pages `mlock`ées, effacées par `memset_s`), qui n'a AUCUN accesseur
///     rendant ses octets : la clé ne devient jamais un `String`, un `Data` ou un `[UInt8]` côté app ;
///   • elle sort UNIQUEMENT par un tube (`ouvrirTube`), dont le bout de lecture devient le descripteur
///     `LanceurCLI.fdClePapier` de l'enfant. Jamais en argument, jamais dans l'environnement, jamais sur l'entrée
///     standard, jamais dans un fichier ni un journal : rien de ce que le lanceur construit ne la contient ;
///   • chaque lancement écrit dans un tube NEUF ; le tampon reste jusqu'à `effacer()` (ou la libération).
///
/// Ce qu'elle ne peut PAS garantir : le champ sécurisé de SwiftUI rend la frappe en `String`, que Swift ne sait pas
/// effacer. `saisir` en copie les octets dans le tampon, puis REMET LA SAISIE À VIDE, pour que la copie vivante la plus
/// courte possible soit celle de l'interface (limite assumée, dite dans le rapport de la carte).
public final class ClePapier: @unchecked Sendable {
    /// `AGE-SECRET-KEY-1` + 58 caractères = 74 octets (secours.py : `_FORME_CLE`).
    public static let longueur = 74
    private static let prefixe = Array("AGE-SECRET-KEY-1".utf8)
    /// Alphabet Bech32 en capitales, celui de `[02-9AC-HJ-NP-Z]` côté CLI.
    private static let alphabet = Set("023456789ACDEFGHJKLMNPQRSTUVWXYZ".utf8)

    private let tampon: TamponVerrouille

    init(tampon: TamponVerrouille) {
        self.tampon = tampon
    }

    /// Garde la clé tapée dans `texte` (espaces et fins de ligne autour retirés) et REMET `texte` À VIDE, réussite ou non.
    public static func saisir(_ texte: inout String) -> Result<ClePapier, RefusClePapier> {
        saisir(&texte, observateurEffacement: nil)
    }

    /// `observateurEffacement` : BANC SEULEMENT, voir `TamponVerrouille`.
    static func saisir(_ texte: inout String, observateurEffacement: (@Sendable (UnsafeRawBufferPointer) -> Void)?)
        -> Result<ClePapier, RefusClePapier> {
        defer { texte = "" }
        let tampon: TamponVerrouille
        do {
            // 74 octets de clé ; 128 de capacité : une saisie plus longue est un refus, pas une troncature.
            tampon = try TamponVerrouille(capacite: 128, observateurEffacement: observateurEffacement,
                                          verrouiller: { mlock($0, $1) })
        } catch let e as ErreurTampon {
            return .failure(.memoire(e))
        } catch {
            return .failure(.memoire(.allocation(ENOMEM)))
        }
        let verdict: Result<Void, RefusClePapier> = texte.withUTF8 { octets in
            // La clé est CHERCHÉE dans ce qui est collé : une note apporte un espace insécable, un caractère invisible, un
            // retour à la ligne ou un mot autour. Rien n'est deviné :
            // préfixe exact, puis 58 caractères de l'alphabet ; la somme de contrôle et l'essai de la CLI tranchent.
            let n = octets.count
            var debut = 0
            while debut + prefixe.count <= n, !octets[debut..<(debut + prefixe.count)].elementsEqual(prefixe) { debut += 1 }
            guard debut + prefixe.count <= n else {
                return .failure(.forme("elle doit commencer par AGE-SECRET-KEY-1"))
            }
            // Séparateurs tolérés ENTRE les caractères : blancs ASCII et octets non ASCII (insécables, invisibles).
            func separateur(_ o: UInt8) -> Bool { o == 0x20 || o == 0x09 || o == 0x0A || o == 0x0D || o >= 0x80 }
            let attendus = longueur - prefixe.count
            var i = debut + prefixe.count
            var lus = 0
            do {
                try tampon.ajouter(UnsafeRawBufferPointer(rebasing: UnsafeRawBufferPointer(octets)[debut..<i]))
                while i < n, lus < attendus {
                    if separateur(octets[i]) { i += 1; continue }
                    guard alphabet.contains(octets[i]) else {
                        return .failure(.forme("un caractère n'est pas de l'alphabet de la clé (capitales et chiffres, sans 1, B, I, O)"))
                    }
                    try tampon.ajouter(UnsafeRawBufferPointer(rebasing: UnsafeRawBufferPointer(octets)[i..<(i + 1)]))
                    lus += 1
                    i += 1
                }
                // Trop court, ou un caractère collé à la suite (clé doublée, faute de frappe) : refus, jamais une coupe.
                guard lus == attendus, i == n || !(octets[i] > 0x20 && octets[i] < 0x7F) else {
                    return .failure(.forme("\(longueur) caractères attendus, "
                                           + (lus < attendus ? "il en manque \(attendus - lus)" : "il y en a en trop à la fin")))
                }
            } catch let e as ErreurTampon {
                return .failure(.memoire(e))
            } catch {
                return .failure(.memoire(.allocation(EIO)))
            }
            return .success(())
        }
        if case .failure(let refus) = verdict {
            tampon.effacer()
            return .failure(refus)
        }
        return .success(ClePapier(tampon: tampon))
    }

    public var estEffacee: Bool { tampon.estEfface }

    /// Efface la zone entière. Idempotent ; après elle, `ouvrirTube` refuse.
    public func effacer() { tampon.effacer() }

    deinit { tampon.effacer() }

    /// Un tube NEUF qui porte la clé et dont l'écriture est déjà fermée : le bout de LECTURE est ce que le lanceur donne
    /// à l'enfant (descripteur `LanceurCLI.fdClePapier`). La clé tient dans le tampon du tube (74 octets) : aucune attente.
    func ouvrirTube() -> Result<DescripteurPossede, RefusClePapier> {
        guard !tampon.estEfface else { return .failure(.efface) }
        let t: (lecture: DescripteurPossede, ecriture: DescripteurPossede)
        do {
            t = try Descripteurs.tube()
        } catch {
            return .failure(.tube(Self.errno(de: error)))
        }
        do {
            try Descripteurs.nonBloquant(t.ecriture.fd)
        } catch {
            t.ecriture.fermer(); t.lecture.fermer()
            return .failure(.tube(Self.errno(de: error)))
        }
        do {
            try tampon.ecrireTout(vers: t.ecriture.fd)
        } catch let e as ErreurTampon {
            t.ecriture.fermer(); t.lecture.fermer()
            if case .entreeSortie(let c) = e { return .failure(.tube(c)) }
            return .failure(e == .efface ? .efface : .tube(EIO))
        } catch {
            t.ecriture.fermer(); t.lecture.fermer()
            return .failure(.tube(EIO))
        }
        t.ecriture.fermer()
        return .success(t.lecture)
    }

    private static func errno(de e: Error) -> Int32 {
        switch e as? ErreurDescripteur {
        case .tube(let c)?, .duplication(let c)?, .reglage(let c)?: c
        case nil: EIO
        }
    }
}
