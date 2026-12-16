import AppKit
import CoffreNoyau
import SwiftUI

/// Les gestes sur UNE entrée : lire (à la demande, jamais d'avance), révéler, copier, changer, supprimer, et son
/// historique. La fiche d'un compte et chaque ligne d'un service emploient le même objet, donc les mêmes gestes.
@MainActor @Observable
final class ControleSecret: Identifiable {
    let entree: EntreeInventaire
    private(set) var valeur: String?
    private(set) var visible = false
    private(set) var travail = false
    /// Une erreur à montrer sous la ligne ; nil dès que le geste suivant réussit.
    private(set) var erreur: String?
    var edition = false
    var saisie = ""

    private(set) var historique: [HistoryItem]?
    private(set) var erreurHistorique: String?

    @ObservationIgnored private let modele: ModeleApp
    nonisolated var id: String { entree.id }

    init(_ entree: EntreeInventaire, modele: ModeleApp) {
        self.entree = entree
        self.modele = modele
    }

    /// Le nom du secret : un mot de passe pour un compte, une valeur pour une clé.
    var nomValeur: String { entree.cible == .perso ? "Mot de passe" : "Valeur" }

    // MARK: - Lire

    private func lire() async -> String? {
        if let valeur { return valeur }
        travail = true
        defer { travail = false }
        switch await modele.client.reveler(entree.cible, id: entree.id) {
        case .success(let v):
            valeur = v
            erreur = nil
            return v
        case .failure(let e):
            erreur = "Lecture impossible : \(e)"
            return nil
        }
    }

    func basculer() async {
        if visible {
            withAnimation(.smooth(duration: 0.2)) { visible = false }
        } else if await lire() != nil {
            withAnimation(.smooth(duration: 0.2)) { visible = true }
        }
    }

    func copier() async {
        // D'une graine, ce qu'on colle est le code du moment.
        if entree.estGraine2FA {
            await modele.codes.relire()
            if let c = modele.codes.codes[entree.id] { modele.copier(c.code, secret: true) }
            return
        }
        guard entree.hasPassword, let v = await lire(), !v.isEmpty else { return }
        modele.copier(v, secret: true)
    }

    func copierIdentifiant() {
        guard !entree.identifiant.isEmpty else { return }
        modele.copier(entree.identifiant, secret: false)
    }

    /// Le coffre se verrouille, ou la fiche change : plus aucune valeur en mémoire de la vue.
    func oublier() {
        valeur = nil
        visible = false
        edition = false
        saisie = ""
    }

    // MARK: - Changer

    /// L'édition part de la valeur ACTUELLE : on corrige un caractère au lieu de tout retaper.
    func commencerEdition() async {
        erreur = nil
        if entree.hasPassword { saisie = await lire() ?? "" }
        edition = true
    }

    func annulerEdition() {
        edition = false
        saisie = ""
    }

    /// `true` si une nouvelle valeur a été écrite.
    func enregistrer() async -> Bool {
        guard !saisie.isEmpty, !travail else { return false }
        if saisie == valeur { annulerEdition(); return false }
        // On ne change QUE la valeur du secret (jamais l'identité : ça déplacerait l'entrée).
        let champs = entree.cible == .pro ? ["value": saisie] : ["password": saisie]
        travail = true
        let r = await modele.client.modifier(entree.cible, id: entree.id, champs: champs)
        travail = false
        switch r {
        case .success:
            oublier()
            erreur = nil
            await relireHistorique()
            return true
        case .failure(let e):
            erreur = "Échec de l'écriture : \(e)"
            return false
        }
    }

    // MARK: - Historique

    func relireHistorique() async {
        switch await modele.client.historique(entree.cible, id: entree.id) {
        case .success(let h):
            // Un rechiffrement ne change pas la valeur : il n'a rien à dire ici.
            historique = h.filter { !$0.estRechiffrement }
            erreurHistorique = nil
        case .failure(let e):
            erreurHistorique = "\(e)"
        }
    }
}

/// La ligne de la valeur secrète : masquée, l'œil la révèle, l'icône la copie ; en édition, le champ de saisie.
struct LigneSecret: View {
    @Bindable var controle: ControleSecret
    var nom: String?
    var largeurNom: CGFloat = 116
    var choisie = false
    /// Le crayon dans la ligne : seulement dans une fiche à plusieurs clés (ailleurs, il est dans l'en-tête).
    var crayon = false
    let surEcriture: () -> Void

    private var entree: EntreeInventaire { controle.entree }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            if controle.edition {
                edition
            } else if entree.estGraine2FA {
                EmptyView()  // montrée en grand par CarteCode2FA ; ici, seulement l'édition et l'erreur
            } else {
                LigneChamp(nom: nom ?? controle.nomValeur, largeurNom: largeurNom, choisie: choisie,
                           actionsFixes: controle.visible) {
                    valeur
                } actions: {
                    if controle.travail { ProgressView().controlSize(.small).frame(width: 26) }
                    if entree.hasPassword {
                        BoutonIcone(symbole: controle.visible ? "eye.slash" : "eye",
                                    aide: controle.visible ? "Masquer" : "Afficher") { Task { await controle.basculer() } }
                        BoutonIcone(symbole: "doc.on.doc", aide: "Copier") { Task { await controle.copier() } }
                    }
                    if crayon {
                        BoutonIcone(symbole: "pencil", aide: "Changer la valeur") { Task { await controle.commencerEdition() } }
                    }
                }
            }
            if let e = controle.erreur {
                Text(e).font(.coffrePetit).foregroundStyle(Color.coffreAlerte).textSelection(.enabled)
                    .padding(.horizontal, 12).padding(.bottom, 8)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
    }

    /// Révéler : les points s'effacent et la valeur sort du flou, sans que la ligne change de taille.
    private var valeur: some View {
        ZStack(alignment: .leading) {
            if controle.visible {
                Text(controle.valeur ?? "").font(.system(size: 13, design: .monospaced)).textSelection(.enabled)
                    .transition(.blurReplace)
            } else {
                Text(entree.hasPassword ? "••••••••••••" : "—").transition(.blurReplace)
            }
        }
    }

    /// Le champ prend toute la largeur, les deux gestes passent dessous : sur une seule ligne, la fiche débordait.
    private var edition: some View {
        HStack(alignment: .top, spacing: 10) {
            Text(nom ?? controle.nomValeur).foregroundStyle(Color.coffreAttenue).lineLimit(1).truncationMode(.middle)
                .frame(width: 116, height: 28, alignment: .leading)
            VStack(alignment: .trailing, spacing: 8) {
                ChampSaisieSecrete(invite: "", texte: $controle.saisie, lisibleAuDepart: true, focusAuDepart: true,
                                   surValidation: enregistrer)
                    .onExitCommand { controle.annulerEdition() }
                HStack(spacing: 8) {
                    if controle.travail { ProgressView().controlSize(.small) }
                    BoutonIcone(symbole: "xmark", aide: "Annuler (Échap)") { controle.annulerEdition() }
                    Button(action: enregistrer) { Image(systemName: "checkmark") }
                        .buttonStyle(BoutonPleinAccent()).help("Enregistrer (Entrée)").accessibilityLabel("Enregistrer")
                        .disabled(controle.saisie.isEmpty || controle.travail)
                }
            }
        }
        .font(.coffreTexte)
        .padding(.horizontal, 12).padding(.vertical, 8)
        .background(Color.coffreAccent.opacity(0.1))
    }

    private func enregistrer() {
        Task { if await controle.enregistrer() { surEcriture() } }
    }
}
