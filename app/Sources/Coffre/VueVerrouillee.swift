import CoffreNoyau
import SwiftUI

/// La fenêtre verrouillée (maquette, écran 1) : AUCUNE donnée perso. Le cadenas, « Déverrouiller »,
/// la durée choisie rappelée (« Ouvert ensuite 8 heures, jusqu'à 23:40 ») et la raison du dernier
/// verrouillage. Pendant l'ouverture, un état « ouverture… » — jamais une liste vide.
struct VueVerrouillee: View {
    @Environment(ModeleApp.self) private var modele

    private var session: SessionCoffre { modele.session }
    private var enOuverture: Bool { session.etat == .ouverture }

    var body: some View {
        VStack(spacing: 14) {
            Image(systemName: "lock")
                .font(.system(size: 26, weight: .medium))
                .foregroundStyle(Color.coffreAccentTexte)
                .frame(width: 72, height: 72)
                .glassEffect(.regular, in: .circle)
            Text("Coffre verrouillé")
                .font(.coffreTitre2)
            Button("Déverrouiller") {
                Task { await session.ouvrir() }
            }
            .buttonStyle(BoutonPleinAccent())
            .keyboardShortcut(.defaultAction)
            .disabled(enOuverture)

            if enOuverture {
                HStack(spacing: 8) {
                    ProgressView().controlSize(.small)
                    Text("Ouverture… le Mac demande son mot de passe")
                        .font(.callout)
                        .foregroundStyle(.secondary)
                }
            } else {
                TimelineView(.periodic(from: .now, by: 30)) { contexte in
                    let duree = modele.reglages.duree
                    let fin = duree == .jamais ? "" : ", jusqu'à \(Heure.echeance(duree.echeance(depuis: contexte.date), depuis: contexte.date))"
                    Text("Ouvert ensuite \(duree.enLettres)\(fin)")
                        .font(.callout)
                        .foregroundStyle(.secondary)
                }
            }

            // Une requête de l'extension attend (au plus 60 s) : dit, sans son contenu.
            if let attente = modele.relais.demandeEnAttente {
                Label(attente, systemImage: "puzzlepiece.extension")
                    .font(.callout)
                    .foregroundStyle(Color.coffreOk)
            }

            // Au premier lancement, rien n'a été verrouillé : pas de pastille (jamais une raison inventée).
            if let v = session.dernierVerrouillage {
                Text("Verrouillé à \(Heure.texte(v.date)) : \(v.raison.texte)")
                    .font(.system(size: 12))
                    .foregroundStyle(.secondary)
                    .padding(.horizontal, 10)
                    .padding(.vertical, 3)
                    .background(Color.coffreChamp, in: RoundedRectangle(cornerRadius: 6))
            }

            if let refus = session.dernierRefus {
                Label(refus, systemImage: "exclamationmark.triangle.fill")
                    .font(.callout)
                    .foregroundStyle(Color.coffreAlerte)
                    .multilineTextAlignment(.center)
                    .frame(maxWidth: 460)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(.horizontal, 24)
        .padding(.top, 64)
        .padding(.bottom, 72)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}
