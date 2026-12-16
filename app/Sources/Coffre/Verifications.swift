import CoffreNoyau
import CryptoKit
import Foundation
import Observation

/// Les contrôles du coffre et leur DERNIER résultat, gardés par l'app et non par l'écran qui les montre : fermer une page ne les
/// perd plus. Un résultat nomme des comptes : il vit en mémoire, part au verrouillage et se refait seul à l'ouverture. Sur le
/// disque, seulement des nombres, des dates et l'empreinte des écarts ignorés.
@MainActor @Observable
final class Verifications {
    // Fuites
    private(set) var rapport: RapportFuites?
    private(set) var fuitesLe: Date?
    private(set) var fuitesEnCours = false
    private(set) var suivi: [String: SuiviFuites] = [:]
    /// Ce qui n'a pas pu être contrôlé : dit, jamais peint comme sûr.
    private(set) var defautFuites: String?

    // Chrome
    private(set) var profils: [ProfilChrome] = []
    private(set) var ecarts: ReconcileReport?
    private(set) var ecartsLe: Date?
    private(set) var ecartsEnCours = false
    private(set) var import_: Import = .repos
    private(set) var defautChrome: String?
    private var ignores: Set<String>
    var profil: String {
        didSet {
            guard profil != oldValue else { return }
            reglages.set(profil, forKey: Cle.profil)
            (ecarts, ecartsLe, import_) = (nil, nil, .repos)
            comparer()
        }
    }

    enum Import: Equatable { case repos, enCours(Int), fait(Int) }

    private enum Cle {
        static let profil = "verifications.chrome.profil", ignores = "verifications.chrome.ignores"
        /// Une première comparaison demandée à la main a abouti : le trousseau a donné son accord, les suivantes sont muettes.
        static let accorde = "verifications.chrome.accorde"
    }

    /// Un contrôle de plus d'un jour se refait seul.
    private static let peremption: TimeInterval = 20 * 3600

    @ObservationIgnored private let client: ClientCoffre
    @ObservationIgnored private let reglages: UserDefaults
    /// Au banc, les profils de ce Mac n'ont rien à faire dans une capture.
    @ObservationIgnored private let auBanc: Bool

    init(client: ClientCoffre, reglages: UserDefaults = .standard, auBanc: Bool = false) {
        (self.client, self.reglages, self.auBanc) = (client, reglages, auBanc)
        profil = reglages.string(forKey: Cle.profil) ?? ""
        ignores = Set(reglages.stringArray(forKey: Cle.ignores) ?? [])
    }

    private var ouvert: Bool { client.session.estOuverte }

    // MARK: - Quand

    /// À l'ouverture du coffre : les fuites se relisent de leur mémoire chiffrée, Chrome se compare s'il a déjà été autorisé.
    /// Verrouillé : plus un nom en mémoire.
    func suivreLaSession() async {
        guard ouvert else {
            (rapport, fuitesLe, defautFuites) = (nil, nil, nil)
            (ecarts, ecartsLe, defautChrome, import_) = (nil, nil, nil, .repos)
            return
        }
        // L'ouverture sert d'abord à lire une clé : les contrôles passent après.
        try? await Task.sleep(for: .seconds(auBanc ? 0 : 20))
        while !Task.isCancelled, ouvert {
            rafraichir()
            try? await Task.sleep(for: .seconds(1800))
        }
    }

    /// Ce qui manque ou date d'hier, et rien d'autre.
    func rafraichir() {
        let perime = { (d: Date?) in d.map { Date().timeIntervalSince($0) > Self.peremption } ?? true }
        if perime(fuitesLe) { controler() }
        if perime(ecartsLe), auBanc || reglages.bool(forKey: Cle.accorde) { comparer() }
    }

    // MARK: - Fuites

    var fuites: [RapportFuites.Entree] { (rapport?.entrees ?? []).filter(\.estFuite).sorted { ($0.fuites ?? 0) > ($1.fuites ?? 0) } }
    var avancement: Double? {
        let f = suivi.values.map(\.fraction)
        return f.isEmpty || f.contains(nil) ? nil : f.compactMap { $0 }.reduce(0, +) / Double(f.count)
    }

    /// Les sites (session) et les services, ensemble. Sans `tout`, la CLI reprend les résultats d'une version inchangée.
    func controler(tout: Bool = false) {
        guard !fuitesEnCours, ouvert else { return }
        fuitesEnCours = true
        suivi = ["Sites": SuiviFuites(), "Services": SuiviFuites()]
        let (versSites, versServices) = (rappel("Sites"), rappel("Services"))
        Task {
            async let infra = client.santeFuites(.pro, tout: tout, avancement: versServices)
            async let prive = client.santeFuites(.perso, tout: tout, avancement: versSites)
            var bons: [RapportFuites] = [], echecs: [String] = []
            for (nom, r) in [("sites", await prive), ("services", await infra)] {
                switch r {
                case .success(let x): bons.append(x)
                case .failure(let e): echecs.append("\(nom) : \(e)")
                }
            }
            fuitesEnCours = false
            guard ouvert else { return }
            defautFuites = echecs.isEmpty ? nil : "Non contrôlé, " + echecs.joined(separator: " ; ")
            guard !bons.isEmpty else { return }
            let r = RapportFuites.fusion(bons)
            (rapport, fuitesLe) = (r, Date())
            if bons.count == 2, r.erreurs == 0 { reglages.set(BilanFuites.texte(fuites: r.fuites), forKey: BilanFuites.cle) }
        }
    }

    private nonisolated func rappel(_ nom: String) -> @Sendable (AvancementFuites) -> Void {
        { [weak self] a in Task { @MainActor in self?.suivi[nom, default: SuiviFuites()].appliquer(a) } }
    }

    // MARK: - Chrome

    var manquants: [CoffreRef] { filtrer(ecarts?.onlyChrome) }
    var differents: [CoffreRef] { filtrer(ecarts?.different) }

    private func filtrer(_ l: [CoffreRef]?) -> [CoffreRef] {
        // Une adresse qui n'est pas celle d'un site (application Android) n'a pas de fiche à remplir.
        (l ?? []).filter { $0.url.hasPrefix("http") && !ignores.contains(Self.empreinte($0)) }
    }

    private static func empreinte(_ c: CoffreRef) -> String {
        SHA256.hash(data: Data("\(c.url)\u{1}\(c.username)".utf8)).prefix(12).map { String(format: "%02x", $0) }.joined()
    }

    func lireProfils() async {
        profils = auBanc ? [ProfilChrome(dir: "a", name: "Atelier"), ProfilChrome(dir: "b", name: "Perso")]
            : await Task.detached {
                let tous = ProfilsChrome.lister(), utiles = tous.filter { $0.sertEncore() }
                return utiles.isEmpty ? tous : utiles
            }.value
        if !profils.contains(where: { $0.dir == profil }) {
            // Le profil que la personne utilise vraiment, pas le premier de l'alphabet.
            profil = profils.max { ($0.derniereUtilisation ?? .distantPast) < ($1.derniereUtilisation ?? .distantPast) }?.dir ?? ""
        }
    }

    func comparer() {
        guard !ecartsEnCours, ouvert else { return }
        ecartsEnCours = true
        Task {
            if profils.isEmpty { await lireProfils() }
            let choisi = profil
            guard !choisi.isEmpty else { ecartsEnCours = false; return }
            let r = await client.auditChrome(profil: choisi)
            ecartsEnCours = false
            guard ouvert else { return }
            if choisi != profil { comparer(); return }
            defautChrome = r.ok ? nil : (r.error ?? "Comparaison impossible")
            if r.ok {
                (ecarts, ecartsLe) = (r, Date())
                reglages.set(true, forKey: Cle.accorde)
            }
        }
    }

    /// Range ces comptes avec le mot de passe de Chrome, en une écriture ; l'ancienne valeur d'une fiche reste dans son historique.
    func importer(_ comptes: [CoffreRef]) {
        guard ouvert, !comptes.isEmpty else { return }
        if case .enCours = import_ { return }
        import_ = .enCours(comptes.count)
        let choisi = profil
        Task {
            switch await client.importerDeChrome(profil: choisi, comptes) {
            case .success(let r):
                import_ = .fait(r.importes)
                defautChrome = r.refuses.isEmpty ? nil : "\(r.refuses.count) non importé\(r.refuses.count > 1 ? "s" : "") : \(r.refuses[0].error)"
                NotificationCenter.default.post(name: .coffreDemandeRelecture, object: nil)
                comparer()
            case .failure(let e):
                (import_, defautChrome) = (.repos, "Import impossible : \(e)")
            }
        }
    }

    func ignorer(_ comptes: [CoffreRef]) {
        ignores.formUnion(comptes.map(Self.empreinte))
        reglages.set(ignores.sorted(), forKey: Cle.ignores)
    }

    var nombreIgnores: Int { ignores.count }
    func reprendreLesIgnores() { ignores = []; reglages.removeObject(forKey: Cle.ignores) }
}
