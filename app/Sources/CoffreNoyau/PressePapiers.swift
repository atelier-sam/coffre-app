import AppKit
import Foundation

/// Presse-papiers du coffre (SESSION.md § 3).
///
/// Une valeur SECRÈTE copiée est :
///   • marquée `org.nspasteboard.ConcealedType` (nspasteboard.org) : les gestionnaires d'historique
///     du presse-papiers ne la gardent pas ;
///   • effacée après 45 s si le presse-papiers n'a pas changé entre-temps (compteur `changeCount` :
///     on n'efface jamais ce que l'utilisateur a copié ailleurs depuis, et on n'a pas à relire le contenu).
/// Une valeur non secrète (identifiant, URL) est copiée comme n'importe quel texte.
@MainActor
public final class PressePapiersCoffre {
    public static let typeDissimule = NSPasteboard.PasteboardType("org.nspasteboard.ConcealedType")
    public static let delaiEffacement: TimeInterval = 45

    private let presse: NSPasteboard
    private let horloge: Horloge
    private var effacement: ActionProgrammee?

    public init(presse: NSPasteboard = .general, horloge: Horloge) {
        self.presse = presse
        self.horloge = horloge
    }

    public func copier(_ valeur: String, secret: Bool) {
        effacement?.annuler()
        effacement = nil
        presse.clearContents()
        if secret {
            presse.declareTypes([.string, Self.typeDissimule], owner: nil)
            presse.setString(valeur, forType: .string)
            // Le marqueur n'a pas besoin de porter la valeur : sa PRÉSENCE suffit. On n'en fait pas
            // une seconde copie.
            presse.setData(Data(), forType: Self.typeDissimule)
            let compteur = presse.changeCount
            effacement = horloge.programmer(a: horloge.maintenant().addingTimeInterval(Self.delaiEffacement)) {
                [weak self] in
                guard let self else { return }
                if self.presse.changeCount == compteur { self.presse.clearContents() }
                self.effacement = nil
            }
        } else {
            presse.setString(valeur, forType: .string)
        }
    }
}
