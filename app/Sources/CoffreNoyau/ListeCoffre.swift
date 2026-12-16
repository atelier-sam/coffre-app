import Foundation

/// Les catégories de la barre latérale (maquette « Graphite », trois colonnes). « Codes 2FA » n'y est pas : le coffre
/// n'en garde pas encore, une catégorie toujours vide promettrait une fonction qui n'existe pas.
public enum CategorieCoffre: String, CaseIterable, Identifiable, Sendable {
    case tous, sites, services, codes2FA, aRanger

    public var id: String { rawValue }

    public var titre: String {
        switch self {
        case .tous: "Tous"
        case .sites: "Sites"
        case .services: "Services"
        case .codes2FA: "Codes 2FA"
        case .aRanger: "À ranger"
        }
    }
}

/// Ce qu'une ligne de la liste ouvre : UNE entrée (un compte d'un site, une note), ou un SERVICE et toutes ses clés.
public enum CibleFiche: Hashable, Sendable {
    case entree(String)
    case service(String)
}

/// Une ligne de la liste. Deux comptes d'un même site font deux lignes ; un service et ses trente clés n'en font qu'une.
public struct LigneListe: Identifiable, Equatable, Sendable {
    public var cible: CibleFiche
    public var titre: String
    public var sousTitre: String
    /// Le nom dont la tuile tire son initiale et sa teinte ; vide pour une note.
    public var nomTuile: String
    /// Les entrées de la ligne (une seule, sauf pour un service).
    public var entrees: [EntreeInventaire]
    /// Le dernier vrai changement, si le journal le connaît.
    public var modifie: Date?

    public var id: CibleFiche { cible }
}

/// Une tranche de la liste : une lettre, ou « Résultats » pendant une recherche.
public struct SectionListe: Identifiable, Equatable, Sendable {
    public var titre: String
    public var lignes: [LigneListe]
    public var id: String { titre }
}

/// Le contenu de la colonne du milieu, PUR (aucune vue), pour être éprouvé directement.
public enum ListeCoffre {
    /// `modifs` : la date du dernier changement par id d'entrée (`Journal.dernieresModifs`).
    public static func sections(_ entrees: [EntreeInventaire], categorie: CategorieCoffre, requete: String,
                                index: IndexRecherche? = nil, modifs: [String: Date] = [:]) -> [SectionListe] {
        let c = Inventaire.rechercher(entrees, requete: requete, index: index)
        let rangement = Rangement(entrees)
        // L'ordre de `rechercher` est celui de la pertinence : un service prend la place de sa première clé trouvée.
        var ordre: [CibleFiche] = []
        var parCible: [CibleFiche: [EntreeInventaire]] = [:]
        for e in c.groupes.flatMap(\.entrees) + c.aRanger where rangement.montre(e, dans: categorie) {
            let cible = rangement.cible(de: e)
            if parCible[cible] == nil { ordre.append(cible) }
            parCible[cible, default: []].append(e)
        }
        let lignes = ordre.map { ligne($0, parCible[$0] ?? [], modifs) }
        guard !lignes.isEmpty else { return [] }
        // Une recherche garde l'ordre de PERTINENCE : le meilleur résultat est le premier.
        if !Recherche.mots(of: [requete]).isEmpty { return [SectionListe(titre: "Résultats", lignes: lignes)] }
        return parLettre(lignes)
    }

    /// Le compteur de chaque catégorie, dans la MÊME unité que la liste : une ligne compte pour un.
    public static func comptes(_ entrees: [EntreeInventaire]) -> [CategorieCoffre: Int] {
        let rangement = Rangement(entrees)
        var vues: Set<CibleFiche> = []
        var n: [CategorieCoffre: Int] = [.tous: 0, .sites: 0, .services: 0, .codes2FA: 0, .aRanger: 0]
        for e in entrees where vues.insert(rangement.cible(de: e)).inserted {
            n[.tous, default: 0] += 1
            n[rangement.categorie(de: e), default: 0] += 1
        }
        n[.codes2FA] = Set(entrees.filter(\.estGraine2FA).map(rangement.cible(de:))).count
        return n
    }

    /// Où se range chaque entrée. Un compte perso est un SITE. Une clé d'infra appartient à son SERVICE, même quand elle porte
    /// une adresse : rangée par adresse, « gitea » devenait huit lignes « 10.0.0.5:3200 » comptées comme des sites (vu sur
    /// le vrai coffre le 15/12). Seule exception, un CARNET : un service dont les clés visent plus de deux adresses
    /// (« fournisseurs_web », 41 sites) n'est pas un service, chacune de ses lignes est le compte d'un site.
    public struct Rangement: Sendable {
        private let carnets: Set<String>

        public init(_ entrees: [EntreeInventaire]) {
            var hotes: [String: Set<String>] = [:]
            for e in entrees where e.estInfra && !e.service.isEmpty && !e.hote.isEmpty { hotes[e.service, default: []].insert(e.hote) }
            carnets = Set(hotes.filter { $0.value.count > 2 }.keys)
        }

        public func cible(de e: EntreeInventaire) -> CibleFiche {
            if let s = service(de: e) { .service(s) } else { .entree(e.id) }
        }

        /// « Codes 2FA » RECOUPE les services : un service y est s'il a une graine, et il reste dans « Services ».
        func montre(_ e: EntreeInventaire, dans c: CategorieCoffre) -> Bool {
            switch c {
            case .tous: true
            case .codes2FA: e.estGraine2FA
            default: categorie(de: e) == c
            }
        }

        func categorie(de e: EntreeInventaire) -> CategorieCoffre {
            service(de: e) != nil ? .services : e.hote.isEmpty ? .aRanger : .sites
        }

        /// Le service d'une entrée ; nil pour un compte de site, une note, ou la ligne d'un carnet.
        private func service(de e: EntreeInventaire) -> String? {
            let nom = e.service.isEmpty && e.hote.isEmpty ? e.groupe : e.service
            guard !nom.isEmpty, e.hote.isEmpty || !carnets.contains(nom) else { return nil }
            return nom
        }

        /// Les entrées d'une fiche, les clés d'un service par ordre alphabétique.
        public func entrees(de cible: CibleFiche, dans toutes: [EntreeInventaire]) -> [EntreeInventaire] {
            let e = toutes.filter { self.cible(de: $0) == cible }
            return e.count < 2 ? e : e.sorted { $0.nomCourt.localizedStandardCompare($1.nomCourt) == .orderedAscending }
        }
    }

    // MARK: - Lignes

    private static func ligne(_ cible: CibleFiche, _ es: [EntreeInventaire], _ modifs: [String: Date]) -> LigneListe {
        let modifie = es.compactMap { modifs[$0.id] }.max()
        if case .service(let nom) = cible {
            let cles = es.map { $0.champ.isEmpty ? "1 clé" : $0.champ }
            return LigneListe(cible: cible, titre: nom, sousTitre: es.count > 2 ? "\(es.count) clés" : cles.joined(separator: " · "),
                              nomTuile: nom, entrees: es, modifie: modifie)
        }
        guard let e = es.first, !e.hote.isEmpty else { return ligneNote(es[0], modifs) }
        let nom = !e.identifiant.isEmpty ? e.identifiant : (e.estInfra ? e.nomCourt : "sans identifiant")
        return LigneListe(cible: cible, titre: e.hote, sousTitre: nom, nomTuile: e.hote, entrees: es, modifie: modifie)
    }

    private static func ligneNote(_ e: EntreeInventaire, _ modifs: [String: Date]) -> LigneListe {
        LigneListe(cible: .entree(e.id), titre: e.libelle.isEmpty ? "Sans nom" : e.libelle,
                   sousTitre: e.identifiant.isEmpty ? "sans adresse" : e.identifiant, nomTuile: "", entrees: [e],
                   modifie: modifs[e.id])
    }

    // MARK: - Tri par lettre

    /// « É » se range avec « E » ; ce qui ne commence pas par une lettre (une adresse IP) vient d'abord, sous « # ».
    private static func parLettre(_ lignes: [LigneListe]) -> [SectionListe] {
        let notees = lignes.enumerated().map { i, l -> (cle: String, lettre: String, rang: Int, ligne: LigneListe) in
            let cle = l.titre.folding(options: [.diacriticInsensitive, .caseInsensitive], locale: Locale(identifier: "fr_FR"))
            let premiere = cle.first.map { ("a"..."z").contains($0) ? String($0).uppercased() : "#" } ?? "#"
            return (cle, premiere, i, l)
        }.sorted { a, b in
            if a.lettre != b.lettre { return a.lettre < b.lettre }
            // À nom égal, l'ordre de `classer` : le compte de connexion avant les clés des agents.
            return a.cle != b.cle ? a.cle < b.cle : a.rang < b.rang
        }
        var sortie: [SectionListe] = []
        for n in notees {
            if sortie.last?.titre == n.lettre { sortie[sortie.count - 1].lignes.append(n.ligne) } else {
                sortie.append(SectionListe(titre: n.lettre, lignes: [n.ligne]))
            }
        }
        return sortie
    }
}

extension Journal {
    /// La date du dernier VRAI changement de chaque entrée. Une suppression n'en est pas un (l'entrée n'est plus là).
    public static func dernieresModifs(_ es: [EvenementJournal]) -> [String: Date] {
        var sortie: [String: Date] = [:]
        // UN formateur pour tout le journal : `Journal.date` en crée un par appel, trop lent sur des milliers de lignes.
        let iso = ISO8601DateFormatter()
        for e in es where !e.item.estRechiffrement && e.item.field != "suppression" {
            guard let d = iso.date(from: e.item.ts) ?? date(e.item.ts) else { continue }
            if let connue = sortie[e.idEntree], connue >= d { continue }
            sortie[e.idEntree] = d
        }
        return sortie
    }

    /// La date courte de la liste et des fils : « 14:05 » aujourd'hui, « hier », « 2 déc. », « déc. 2024 ».
    public static func dateCourte(_ d: Date, maintenant: Date = Date(), calendrier cal: Calendar = .current) -> String {
        let f = DateFormatter()
        f.locale = Locale(identifier: "fr_FR")
        f.calendar = cal
        f.timeZone = cal.timeZone
        if cal.isDate(d, inSameDayAs: maintenant) {
            f.dateFormat = "HH:mm"
        } else if let hier = cal.date(byAdding: .day, value: -1, to: maintenant), cal.isDate(d, inSameDayAs: hier) {
            return "hier"
        } else {
            f.dateFormat = cal.isDate(d, equalTo: maintenant, toGranularity: .year) ? "d MMM" : "MMM yyyy"
        }
        return f.string(from: d)
    }

    public static func dateCourte(iso: String, maintenant: Date = Date(), calendrier: Calendar = .current) -> String {
        date(iso).map { dateCourte($0, maintenant: maintenant, calendrier: calendrier) } ?? String(iso.prefix(10))
    }
}

extension HistoryItem {
    /// Une version réécrite pour de nouveaux destinataires, valeur inchangée. Un rechiffrement en produit une PAR secret
    /// (3 322 le 15/12/2026) : montrées, elles noyaient les vrais changements dans le journal.
    public var estRechiffrement: Bool { field == "version" }
}
