import CoffreRelais
import Foundation

/// Un profil Chrome qui a une base de mots de passe (sélecteur de l'audit). Repris de CoffreReader.swift.
public struct ProfilChrome: Sendable, Identifiable, Equatable {
    public var dir: String
    public var name: String
    /// L'extension Coffre est chargée dans ce profil.
    public var extensionPosee = false
    public var derniereUtilisation: Date?
    /// Le dossier d'où Chrome la lit, quand elle a été posée à la main ; nil quand elle vient du Chrome Web Store.
    public var dossierExtension: String?

    public init(dir: String, name: String, extensionPosee: Bool = false, derniereUtilisation: Date? = nil, dossierExtension: String? = nil) {
        (self.dir, self.name, self.extensionPosee) = (dir, name, extensionPosee)
        (self.derniereUtilisation, self.dossierExtension) = (derniereUtilisation, dossierExtension)
    }

    /// Chrome lit une COPIE : elle ne suivra aucune mise à jour de l'app, et peut disparaître (dossier temporaire du glisser).
    public func copieFigee(_ livree: URL?) -> Bool {
        guard let d = dossierExtension, let livree else { return false }
        return URL(fileURLWithPath: d).resolvingSymlinksInPath().path != livree.resolvingSymlinksInPath().path
    }

    /// Un profil qui sert encore : ouvert depuis trente jours, ou qui porte déjà l'extension.
    public func sertEncore(_ maintenant: Date = .now) -> Bool {
        extensionPosee || derniereUtilisation.map { maintenant.timeIntervalSince($0) < 30 * 86_400 } ?? false
    }
    public var id: String { dir }
}

public enum ProfilsChrome {
    public static var baseParDefaut: URL {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Application Support/Google/Chrome")
    }

    /// Les deux bases d'un profil (08/10) : `Login Data` (local) et `Login Data For Account` (compte Google, où
    /// Chrome range désormais les nouveaux mots de passe). Le profil pro n'a RIEN en local et 1 780 entrées au
    /// compte : n'exiger que `Login Data` le faisait disparaître du sélecteur. La CLI lit les deux
    /// (`cli/coffre_cli/chrome.py`, `BASES`).
    public static let bases = ["Login Data For Account", "Login Data"]

    /// Chrome range ses extensions dans `Secure Preferences`, par identifiant. Une LECTURE : ce fichier est scellé par Chrome, y
    /// écrire une extension la ferait retirer.
    static func fiche(_ profil: URL) -> [String: Any]? {
        let id = IdentitesRelais.origineExtension.split(separator: "/").last.map(String.init) ?? ""
        return ["Secure Preferences", "Preferences"].lazy.compactMap { f -> [String: Any]? in
            guard let d = try? Data(contentsOf: profil.appendingPathComponent(f)),
                  let j = try? JSONSerialization.jsonObject(with: d) as? [String: Any],
                  let e = (j["extensions"] as? [String: Any])?["settings"] as? [String: Any] else { return nil }
            return e[id] as? [String: Any]
        }.first
    }

    /// Lit les NOMS des profils (fichier Preferences), jamais un identifiant ni un mot de passe.
    public static func lister(base: URL = baseParDefaut) -> [ProfilChrome] {
        let fm = FileManager.default
        guard let entrees = try? fm.contentsOfDirectory(atPath: base.path) else { return [] }
        // `Local State` porte les noms que Chrome MONTRE ; celui de `Preferences` reste souvent « Votre Chrome ».
        let etat = (try? Data(contentsOf: base.appendingPathComponent("Local State")))
            .flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }
        let fiches = (etat?["profile"] as? [String: Any])?["info_cache"] as? [String: [String: Any]] ?? [:]
        var sortie: [ProfilChrome] = []
        for dir in entrees {
            let p = base.appendingPathComponent(dir)
            guard bases.contains(where: { fm.fileExists(atPath: p.appendingPathComponent($0).path) }) else { continue }
            var nom = dir
            if let data = try? Data(contentsOf: p.appendingPathComponent("Preferences")),
               let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
               let prof = json["profile"] as? [String: Any],
               let n = prof["name"] as? String { nom = n }
            if let n = fiches[dir]?["name"] as? String, !n.isEmpty { nom = n }
            let vu = (fiches[dir]?["active_time"] as? Double).map { Date(timeIntervalSince1970: $0) }
            let fiche = fiche(p)
            // Posée à la main : un chemin absolu. Venue du Web Store : un chemin relatif au profil.
            let dossier = (fiche?["path"] as? String).flatMap { $0.hasPrefix("/") ? $0 : nil }
            sortie.append(ProfilChrome(dir: dir, name: nom, extensionPosee: fiche != nil, derniereUtilisation: vu, dossierExtension: dossier))
        }
        return sortie.sorted { $0.name.localizedCaseInsensitiveCompare($1.name) == .orderedAscending }
    }
}
