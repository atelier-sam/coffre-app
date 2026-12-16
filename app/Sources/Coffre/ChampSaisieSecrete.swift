import AppKit
import CoffreNoyau
import SwiftUI

/// LE champ où l'on TAPE un secret, partout dans l'app (changer la valeur, ajouter un compte, une clé) :
/// une seule source, un seul visage.
///
/// Pourquoi : en éditant un mot de passe, on ne pouvait ni voir ce qu'on écrit ni le copier ou le coller.
/// Un `SecureField` seul ne montre rien et macOS en interdit la copie.
/// - l'œil bascule entre masqué et lisible (même champ, même texte : rien n'est perdu) ;
/// - « Coller » prend le presse-papiers (le raccourci ⌘V marche aussi) ;
/// - « Copier » met la saisie au presse-papiers PAR le presse-papiers du coffre, effacé seul comme les autres
///   copies de secret (`PressePapiers`), jamais en clair dans l'historique du système.
struct ChampSaisieSecrete: View {
    let invite: String
    @Binding var texte: String
    /// Lisible au départ : on modifie une valeur qu'on veut voir (l'utilisateur). Un formulaire d'ajout peut partir masqué.
    var lisibleAuDepart = true
    /// Le curseur s'y pose à l'ouverture (changer la valeur) ; jamais dans un formulaire à plusieurs champs.
    var focusAuDepart = false
    var surValidation: () -> Void = {}

    @Environment(ModeleApp.self) private var modele
    @State private var lisible: Bool?
    @FocusState private var focus: Bool

    private var estLisible: Bool { lisible ?? lisibleAuDepart }

    var body: some View {
        HStack(spacing: 6) {
            Group {
                if estLisible {
                    TextField(invite, text: $texte).font(.system(size: 13, design: .monospaced))
                } else {
                    SecureField(invite, text: $texte)
                }
            }
            .textFieldStyle(.plain)
            .focused($focus)
            .onSubmit(surValidation)
            .padding(.horizontal, 9).frame(minWidth: 120).frame(height: 28)
            .background(Color.coffreChamp, in: RoundedRectangle(cornerRadius: Mesure.rayonS, style: .continuous))
            .overlay {
                RoundedRectangle(cornerRadius: Mesure.rayonS, style: .continuous)
                    .strokeBorder(focus ? Color.coffreAccent : Color.coffreFilet, lineWidth: focus ? 1.5 : 1)
            }
            BoutonIcone(symbole: estLisible ? "eye.slash" : "eye", aide: estLisible ? "Masquer" : "Afficher") {
                lisible = !estLisible
                focus = true
            }
            BoutonIcone(symbole: "doc.on.doc", aide: "Copier la saisie (effacée du presse-papiers après un délai)") {
                modele.copier(texte, secret: true)
            }
            .disabled(texte.isEmpty)
            // En TOUTES LETTRES : deux icônes de presse-papiers se confondaient (constaté sur une capture).
            Button("Coller") {
                if let s = NSPasteboard.general.string(forType: .string) {
                    texte = s.trimmingCharacters(in: .newlines)
                    focus = true
                }
            }
            .buttonStyle(.plain).font(.coffrePetit).foregroundStyle(Color.coffreAttenue).fixedSize()
            .help("Remplacer par le contenu du presse-papiers")
        }
        .onAppear { if focusAuDepart { focus = true } }
    }
}
