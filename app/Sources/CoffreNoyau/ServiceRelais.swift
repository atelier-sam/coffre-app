import CoffreRelais
import Foundation
import Observation

/// Une confirmation de remplacement affichée par Coffre.app : SITE et IDENTIFIANT (les mêmes
/// métadonnées qu'une recherche affiche déjà, R2) — jamais une valeur. L'écran la montre avec deux
/// boutons qui rappellent `ServiceRelais.confirmerRemplacement(id:)` / `refuserRemplacement(id:)`.
public struct ConfirmationRemplacement: Sendable, Equatable {
    public let id: UUID
    public let site: String
    public let identifiant: String
}

/// Le côté app du relais Chrome : ce qu'une requête de l'hôte (déjà AUTHENTIFIÉ par `ServeurRelais`)
/// devient. Tout passe par le `ClientCoffre` — donc par la session : aucune commande perso n'est
/// lancée coffre verrouillé (la CLI demanderait le mot de passe du Mac à la place).
///
/// Coffre verrouillé : la fenêtre vient devant (sur « Déverrouiller »), la requête attend au plus
/// `attenteDeverrouillage`, puis est refusée EN LE DISANT. Jamais d'invite déclenchée par Chrome :
/// c'est l'utilisateur qui clique.
///
/// Un enregistrement qui REMPLACERAIT une entrée existante (même site, même identifiant) demande en
/// plus une confirmation (task #9) : l'extension passe pour l'utilisateur, mais un agent qui pilote son Chrome
/// n'est pas distingué de lui (SESSION.md § 4) — une confirmation EXPLICITE ferme ce trou pour un
/// remplacement (une création, elle, reste immédiate : rien n'existait à perdre).
@MainActor
@Observable
public final class ServiceRelais {
    /// Ce que Chrome attend, pour l'écran verrouillé (nil : rien n'attend). Jamais un contenu.
    public private(set) var demandeEnAttente: String?
    /// La confirmation de remplacement EN TÊTE de file (nil : aucune n'attend). Plusieurs requêtes
    /// concurrentes sont mises en FILE : L'utilisateur n'en voit jamais deux à la fois, chacune garde sa propre
    /// borne de temps (elle commence à courir à son arrivée, pas à son affichage).
    public var confirmationRemplacement: ConfirmationRemplacement? {
        fileConfirmations.first.map { ConfirmationRemplacement(id: $0.id, site: $0.site, identifiant: $0.identifiant) }
    }

    @ObservationIgnored public let client: ClientCoffre
    @ObservationIgnored private let attenteDeverrouillage: TimeInterval
    @ObservationIgnored private let attenteConfirmationRemplacement: TimeInterval
    @ObservationIgnored private let journal: JournalRelais
    @ObservationIgnored private let montrer: @MainActor () -> Void
    @ObservationIgnored private let remplissage: ServiceRemplissage
    @ObservationIgnored private var attentes = 0
    private var fileConfirmations: [AttenteConfirmation] = []

    private struct AttenteConfirmation {
        let id: UUID
        let site: String
        let identifiant: String
        var reponse: Bool?
    }

    private enum IssueConfirmation: Sendable, Equatable {
        case confirmee, refusee, expiree
    }

    public init(client: ClientCoffre, attenteDeverrouillage: TimeInterval = BornesRelais.attenteDeverrouillage,
                attenteConfirmationRemplacement: TimeInterval = BornesRelais.attenteConfirmationRemplacement,
                journal: JournalRelais, presence: @escaping Presence = PresenceDuMac.demander,
                montrer: @escaping @MainActor () -> Void) {
        self.client = client
        remplissage = ServiceRemplissage(client: client, journal: journal, presence: presence)
        self.attenteDeverrouillage = attenteDeverrouillage
        self.attenteConfirmationRemplacement = attenteConfirmationRemplacement
        self.journal = journal
        self.montrer = montrer
    }

    public func traiter(_ q: RequeteRelais) async -> ReponseRelais {
        switch q {
        case .ping:
            return .ping(dashboard: true)
        case .epreuvePair:
            return .epreuve
        case .ouvrirApp:
            montrer()
            return .ok
        case .chercher(let requete):
            guard await attendreOuverture("une recherche de compte") else { return .erreur(MessagesRelais.verrouille) }
            switch await client.rechercherSites(requete) {
            case .success(let r):
                journal.noter(LigneJournal("recherche servie", action: .chercher, nombres: ["resultats": r.count]))
                return .resultats(r)
            case .failure(let e):
                return erreur(e, .chercher)
            }
        case .services:
            // L'infra se lit coffre verrouillé : des NOMS, comme l'écran les montre déjà.
            switch await client.inventaireInfra() {
            case .success(let l):
                let champs = Dictionary(grouping: l.filter { !$0.service.isEmpty }, by: \.service)
                    .mapValues { $0.map { $0.champ.isEmpty ? "password" : $0.champ }.sorted() }
                return .services(champs.keys.sorted().map { ServiceConnu(service: $0, champs: champs[$0] ?? []) })
            case .failure(let e):
                return erreur(e, .services)
            }
        case .rangerCle(let s):
            return await rangerCle(s)
        case .cleConnue(let v):
            switch await client.reconnaitre(v) {
            case .success(let l): return .connues(l)
            case .failure(let e): return erreur(e, .cleConnue)
            }
        case .etatCompte(let s):
            return await etatCompte(s)
        case .comptesDuSite(let p):
            return await remplissage.comptes(p)
        case .remplir(let p, let id):
            return await remplissage.remplir(p, id: id)
        case .enregistrer(let s):
            defer { remplissage.oublierLesComptes() }
            guard await attendreOuverture("l'enregistrement d'un identifiant") else { return .erreur(MessagesRelais.verrouille) }
            // AVANT d'écrire (task #9) : une entrée couvre-t-elle déjà ce site + cet identifiant ?
            // Trouvée ⇒ confirmation obligatoire ; rien trouvé ⇒ comportement d'avant (la CLI décide
            // seule, `site-add` peut quand même rendre `misAJour` par un alias que cette recherche
            // approchée n'aura pas vu — cf `entreeExistante`).
            let existante = await entreeExistante(s)
            if let existante {
                switch await attendreConfirmation(site: existante.name, identifiant: existante.username) {
                case .confirmee:
                    break
                case .refusee:
                    journal.noter(LigneJournal("remplacement refusé", action: .enregistrer,
                                               noms: [existante.name, existante.username]))
                    return .erreur(MessagesRelais.remplacementRefuse)
                case .expiree:
                    journal.noter(LigneJournal("remplacement non confirmé (délai dépassé)", action: .enregistrer,
                                               noms: [existante.name, existante.username]))
                    return .erreur(MessagesRelais.remplacementExpire)
                }
            }
            switch await client.ajouterSite(url: s.url, identifiant: s.identifiant, motDePasse: s.motDePasse, note: s.note) {
            case .success(let issue):
                switch issue {
                case .cree:
                    journal.noter(LigneJournal("enregistrement servi", action: .enregistrer))
                    return .enregistre(MessagesRelais.ajoute)
                case .misAJour:
                    guard let existante else {
                        journal.noter(LigneJournal("enregistrement servi", action: .enregistrer))
                        return .enregistre(MessagesRelais.misAJour)
                    }
                    journal.noter(LigneJournal("remplacement confirmé", action: .enregistrer,
                                               noms: [existante.name, existante.username]))
                    return .enregistre(MessagesRelais.remplaceConfirme)
                case .indeterminee:
                    journal.noter(LigneJournal("enregistrement servi", action: .enregistrer))
                    return .enregistre(MessagesRelais.enregistre)
                }
            case .failure(let e):
                return erreur(e, .enregistrer)
            }
        }
    }

    /// Chrome vient de se connecter avec ce compte : le coffre l'a-t-il déjà, avec ce mot de passe ? Jamais d'attente ni de fenêtre
    /// devant (l'utilisateur n'a rien demandé) : verrouillé, on le dit. La comparaison se fait ICI, aucune valeur ne repart.
    private func etatCompte(_ s: SaisieSite) async -> ReponseRelais {
        guard client.session.estOuverte else { return .etat(.verrouille) }
        guard let e = await entreeExistante(s) else { return .etat(.absent) }
        switch await client.reveler(.perso, id: e.id) {
        case .success(let v): return .etat(v == s.motDePasse ? .identique : .different)
        case .failure(let x): return erreur(x, .etatCompte)
        }
    }

    /// Une clé de service : `add` SANS `--force` d'abord. C'est la CLI qui dit si la clé existe (code 1), jamais une liste relue
    /// avant : rien ne s'écrase entre les deux. Un remplacement se confirme dans l'app, comme celui d'un compte.
    private func rangerCle(_ s: SaisieCle) async -> ReponseRelais {
        // La même valeur, ici ou sous un autre nom : rien à écrire, et rien à déverrouiller.
        if case .success(let l) = await client.reconnaitre(s.valeur), !l.isEmpty { return .connues(l) }
        guard await attendreOuverture("l'enregistrement d'une clé") else { return .erreur(MessagesRelais.verrouille) }
        let noms = [s.service, s.champ]
        let motif = "rangée depuis Chrome (\(s.page))"
        switch await client.ajouterSecret(service: s.service, champ: s.champ, valeur: s.valeur, force: false, motif: motif) {
        case .success:
            journal.noter(LigneJournal("clé rangée", action: .rangerCle, noms: noms))
            return .enregistre(MessagesRelais.clePosee(s))
        case .failure(.cli(let c, _)) where c.brut == 1:
            break
        case .failure(let e):
            return erreur(e, .rangerCle)
        }
        switch await attendreConfirmation(site: s.service, identifiant: s.champ) {
        case .confirmee: break
        case .refusee:
            journal.noter(LigneJournal("remplacement refusé", action: .rangerCle, noms: noms))
            return .erreur(MessagesRelais.remplacementRefuse)
        case .expiree:
            journal.noter(LigneJournal("remplacement non confirmé (délai dépassé)", action: .rangerCle, noms: noms))
            return .erreur(MessagesRelais.remplacementExpire)
        }
        switch await client.ajouterSecret(service: s.service, champ: s.champ, valeur: s.valeur, force: true, motif: motif) {
        case .success:
            journal.noter(LigneJournal("remplacement confirmé", action: .rangerCle, noms: noms))
            return .enregistre(MessagesRelais.cleRemplacee(s))
        case .failure(let e):
            return erreur(e, .rangerCle)
        }
    }

    // MARK: - Remplacement : détection AVANT écriture, confirmation (task #9)

    /// Cherche, par `site-find` (la CLI — JAMAIS une règle de canonicalisation jumelle de la sienne),
    /// une entrée qui couvre déjà le MÊME site et le MÊME identifiant que `s`. Approché à dessein :
    /// l'hôte est extrait de l'URL « à la façon de la CLI » (`ServiceRelais.hoteNaif`), pas par sa
    /// vraie canonicalisation (IDNA, IPv6, ports non standards — `coffre_identite.hote_canonique`,
    /// hors d'atteinte depuis Swift sans la dupliquer). Une recherche qui ÉCHOUE (CLI en erreur,
    /// coffre verrouillé entre-temps, délai…) ne bloque pas l'enregistrement : cette détection est un
    /// SURCROÎT de confirmation, jamais un nouveau point de panne de l'écriture — au pire elle rate un
    /// remplacement (qui se fera alors sans confirmation, exactement le comportement d'avant task #9).
    private func entreeExistante(_ s: SaisieSite) async -> ResultatRecherche? {
        let identifiant = s.identifiant.trimmingCharacters(in: .whitespacesAndNewlines)
        let hote = ServiceRelais.hoteNaif(s.url)
        // `site-find` exige ≥2 caractères : l'identifiant d'abord (une correspondance exacte dessus
        // est un signal fort), l'hôte en repli.
        let requete = identifiant.count >= 2 ? identifiant : hote
        guard let requete, requete.count >= 2 else { return nil }
        guard case .success(let resultats) = await client.rechercherSites(requete) else { return nil }
        let identifiantCible = ServiceRelais.normalise(identifiant)
        return resultats.first { candidat in
            ServiceRelais.normalise(candidat.username) == identifiantCible &&
                (hote == nil || candidat.name.caseInsensitiveCompare(hote!) == .orderedSame ||
                    candidat.url.lowercased().contains(hote!.lowercased()))
        }
    }

    /// Un identifiant, comparé comme la CLI compare les siens (`coffre_identite.norm`) : espaces
    /// retirés aux bords, minuscules. Approché (la CLI normalise aussi l'Unicode en NFC) — cette
    /// comparaison ne fait que PROPOSER une confirmation, jamais écrire.
    static func normalise(_ s: String) -> String {
        s.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
    }

    /// L'hôte d'une URL « à la façon de la CLI » (`coffre_identite.hote_canonique`, simplifié) :
    /// schéma implicite `https` si absent, port et chemin ignorés, « www. » retiré s'il reste au
    /// moins deux étiquettes derrière. N'échoue jamais bruyamment : une URL hors de sa portée (schéma
    /// d'appli, IPv6, hôte vide) rend nil, et `entreeExistante` s'en passe (repli sur l'identifiant
    /// seul, ou aucune détection si lui non plus n'est pas utilisable).
    static func hoteNaif(_ url: String) -> String? {
        var brut: String?
        if let c = URLComponents(string: url), let h = c.host, !h.isEmpty {
            brut = h
        } else if !url.contains("://"), let c = URLComponents(string: "https://" + url), let h = c.host, !h.isEmpty {
            brut = h
        }
        guard var hote = brut?.lowercased(), !hote.isEmpty else { return nil }
        let etiquettes = hote.split(separator: ".")
        if etiquettes.first == "www", etiquettes.count >= 3 {
            hote = etiquettes.dropFirst().joined(separator: ".")
        }
        return hote
    }

    /// Appelés par l'écran (les deux boutons de la confirmation). Premier appel gagnant : un second
    /// appel sur le MÊME id (double clic, ou le bouton « Annuler » après « Remplacer ») est un
    /// no-op — jamais une réponse écrasée par l'autre.
    public func confirmerRemplacement(_ id: UUID) { repondreConfirmation(id, true) }
    public func refuserRemplacement(_ id: UUID) { repondreConfirmation(id, false) }

    private func repondreConfirmation(_ id: UUID, _ accepte: Bool) {
        guard let i = fileConfirmations.firstIndex(where: { $0.id == id }), fileConfirmations[i].reponse == nil else { return }
        fileConfirmations[i].reponse = accepte
    }

    /// Met `site` + `identifiant` en FILE (jamais en remplacement d'une confirmation déjà affichée),
    /// fait venir la fenêtre devant si c'est la première, et attend AU PLUS `attenteConfirmationRemplacement`
    /// — bornée, comme `attendreOuverture`. Dépassée sans réponse : expirée, dite au journal, rien
    /// n'est écrit.
    private func attendreConfirmation(site: String, identifiant: String) async -> IssueConfirmation {
        let id = UUID()
        fileConfirmations.append(AttenteConfirmation(id: id, site: site, identifiant: identifiant, reponse: nil))
        if fileConfirmations.first?.id == id { montrer() }
        defer { fileConfirmations.removeAll { $0.id == id } }
        let fin = ContinuousClock.now.advanced(by: .milliseconds(Int64(attenteConfirmationRemplacement * 1000)))
        while true {
            // La réponse se lit AVANT l'heure : un clic donné juste avant l'échéance compte, même si la boucle se réveille après.
            if let i = fileConfirmations.firstIndex(where: { $0.id == id }), let reponse = fileConfirmations[i].reponse {
                return reponse ? .confirmee : .refusee
            }
            if ContinuousClock.now >= fin { return .expiree }
            do {
                try await Task.sleep(for: .milliseconds(100))
            } catch {
                return .refusee
            }
        }
    }

    private func erreur(_ e: ErreurCommande, _ action: ActionRelais) -> ReponseRelais {
        var nombres: [String: Int] = [:]
        if case .cli(let c, _) = e { nombres["code"] = Int(c.brut) }
        journal.noter(LigneJournal("commande en échec", action: action, nombres: nombres))
        if case .verrouillee = e { return .erreur(MessagesRelais.verrouille) }
        return .erreur(e.description)
    }

    /// Vrai si la session est (ou devient) ouverte dans le délai. Rend la main à l'annulation.
    private func attendreOuverture(_ objet: String) async -> Bool {
        if client.session.estOuverte { return true }
        attentes += 1
        demandeEnAttente = "Chrome attend \(objet)"
        montrer()
        defer {
            attentes -= 1
            if attentes == 0 { demandeEnAttente = nil }
        }
        let fin = ContinuousClock.now.advanced(by: .milliseconds(Int64(attenteDeverrouillage * 1000)))
        while ContinuousClock.now < fin {
            if client.session.estOuverte { return true }
            do {
                try await Task.sleep(for: .milliseconds(100))
            } catch {
                return false
            }
        }
        let ouverte = client.session.estOuverte
        if !ouverte { journal.noter(LigneJournal("attente de déverrouillage épuisée")) }
        return ouverte
    }
}
