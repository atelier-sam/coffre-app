import Foundation
import os

/// UNE ligne de journal du relais. Sa forme est l'interdit : un message porte des mots de passe, donc
/// une ligne ne connaît que des MOTS FIXES (`evenement`), le NOM d'une action, des NOMBRES (tailles,
/// codes, pids) et, pour un refus de pair, un motif de signature. Aucun champ ne reçoit un contenu de
/// message ; un banc fait passer des témoins par tous les chemins et vérifie qu'aucun n'en ressort.
///
/// Exception ÉCRITE, étroite (task #9) : `noms` porte le SITE et l'IDENTIFIANT d'un remplacement
/// confirmé ou refusé — jamais une VALEUR (mot de passe, note). Ce sont les mêmes métadonnées qu'une
/// recherche (`site-find`) affiche déjà à l'écran (R2) ; les tracer permet de relire après coup,
/// depuis le journal unifié, quels remplacements ont été acceptés ou refusés. Seul ce site les pose.
public struct LigneJournal: Sendable, Equatable {
    public let evenement: String
    public let action: ActionRelais?
    public let nombres: [String: Int]
    public let motif: String?
    public let noms: [String]

    public init(_ evenement: String, action: ActionRelais? = nil, nombres: [String: Int] = [:], motif: String? = nil,
                noms: [String] = []) {
        self.evenement = evenement
        self.action = action
        self.nombres = nombres
        self.motif = motif
        self.noms = noms
    }

    public var texte: String {
        var t = evenement
        if let action { t += " action=\(action.rawValue)" }
        for (k, v) in nombres.sorted(by: { $0.key < $1.key }) { t += " \(k)=\(v)" }
        if !noms.isEmpty { t += " noms=" + noms.joined(separator: "|") }
        if let motif { t += " — \(motif)" }
        return t
    }
}

public protocol JournalRelais: Sendable {
    func noter(_ ligne: LigneJournal)
}

/// Le journal unifié de macOS (`log show --predicate 'subsystem == "com.atelier-sam.coffre"'`).
/// Rien n'est écrit sur la sortie standard : pour l'hôte, c'est le canal du protocole de Chrome.
public struct JournalSysteme: JournalRelais {
    private let logger: Logger

    public init(categorie: String) {
        logger = Logger(subsystem: "com.atelier-sam.coffre", category: categorie)
    }

    public func noter(_ ligne: LigneJournal) {
        let t = ligne.texte
        logger.notice("\(t, privacy: .public)")
    }
}
