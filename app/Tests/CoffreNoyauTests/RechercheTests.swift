// La recherche de la liste unique (Recherche.swift) — l'utilisateur, 27/11 : « si je cherche « M électronique », il faut
// absolument que je mette un trait entre les deux ». Chaque banc nomme le cas vécu qu'il garde.
import Testing
@testable import CoffreNoyau

@Suite("Recherche")
struct RechercheTests {
    private func site(_ id: String, _ groupe: String, identifiant: String = "alice", libelle: String = "") -> EntreeInventaire {
        EntreeInventaire(id: id, hote: groupe, libelle: libelle.isEmpty ? groupe : libelle, identifiant: identifiant,
                         perimetre: "perso", hasPassword: true)
    }

    private var tout: [EntreeInventaire] {
        [site("1", "m-electronique.fr"), site("2", "github.com"), site("3", "gitlab.com"),
         site("4", "electricite-de-france.fr", libelle: "EDF Électricité"), site("5", "boutique.fr", identifiant: "m.electronique@x.fr")]
    }

    private func ids(_ requete: String) -> [String] {
        Inventaire.filtrer(tout, requete: requete).map(\.id)
    }

    @Test("des mots séparés trouvent un nom à tirets, sans trait à taper (cas du 27/11)")
    func motsSepares() {
        #expect(ids("M électronique") == ["1", "5"])
        #expect(ids("m electronique") == ["1", "5"])
        #expect(ids("electronique m") == ["1", "5"], "l'ordre des mots ne compte pas")
    }

    @Test("mots collés et mots séparés se valent")
    func motsColles() {
        #expect(ids("melectronique").contains("1"))
        #expect(ids("m-electronique") == ["1", "5"])
    }

    @Test("accents et capitales ne comptent pas")
    func accents() {
        #expect(ids("electricite") == ["4"])
        #expect(ids("ÉLECTRICITÉ") == ["4"])
    }

    @Test("une faute de frappe est tolérée quand rien ne correspond exactement")
    func fauteDeFrappe() {
        #expect(ids("githb") == ["2"], "github à une lettre près, pas gitlab")
        #expect(ids("electroniqe") == ["1", "5"])
    }

    @Test("une approximation ne pollue jamais des résultats exacts")
    func pasDeBruit() {
        // « gitlab » existe exactement : « github » (à 2 lettres) ne doit pas s'y mêler.
        #expect(ids("gitlab") == ["3"])
        // Un mot court doit être exact : « gi » n'attrape pas « m-electronique » par approximation.
        #expect(Set(ids("gi")) == ["2", "3"])
    }

    @Test("un mot sans aucune correspondance ne rend rien")
    func rien() {
        #expect(ids("zzzz qqqq").isEmpty)
        #expect(ids("atelier-cm").isEmpty)
    }

    @Test("requête vide : tout, dans l'ordre")
    func vide() {
        #expect(ids("") == ["1", "2", "3", "4", "5"])
        #expect(ids("  - ") == ["1", "2", "3", "4", "5"], "que de la ponctuation = vide")
    }

    @Test("le nom de l'adresse passe avant un identifiant qui contient le mot")
    func classement() {
        let l = [site("a", "aaa-boutique.fr", identifiant: "nas"), site("b", "zz-nas.fr")]
        let r = Inventaire.rechercher(l, requete: "nas")
        #expect(r.groupes.map(\.hote) == ["zz-nas.fr", "aaa-boutique.fr"], "pertinence d'abord, l'alphabet ensuite")
        #expect(Inventaire.rechercher(l, requete: "").groupes.map(\.hote) == ["aaa-boutique.fr", "zz-nas.fr"],
                "sans requête : l'ordre alphabétique de classer")
    }

    @Test("un index calculé d'avance rend la même chose")
    func indexReutilise() {
        let index = IndexRecherche(tout)
        for q in ["M électronique", "githb", "", "gitlab"] {
            #expect(Inventaire.filtrer(tout, requete: q, index: index).map(\.id) == ids(q), "\(q)")
        }
    }

    @Test("distance d'édition bornée")
    func distance() {
        #expect(Recherche.distance("github", "githb", max: 1) == 1)
        #expect(Recherche.distance("gitlab", "github", max: 1) == 2, "au-delà de la borne : borne + 1")
        #expect(Recherche.distance("", "abc", max: 5) == 3)
    }

    @Test("les phrases de l'historique sont en français, la création comprise")
    func phrases() {
        func h(_ f: String) -> HistoryItem {
            HistoryItem(ts: "2026-09-28T12:11:14Z", field: f, old: "", host: nil, auteur: nil, parMoi: nil, src: nil,
                        version: nil, precedente: nil)
        }
        #expect(h("creation").phrase == "Créé")
        #expect(h("password").phrase == "Mot de passe modifié")
        #expect(h("admin_password").phrase == "Valeur modifiée", "un champ d'infra : sa valeur a changé")
    }
}
