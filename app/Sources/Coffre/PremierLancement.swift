import AppKit
import CoffreNoyau
import SwiftUI

/// Ce que la fenêtre montre : le coffre, ou sa création quand ce Mac n'en a pas encore.
struct Racine: View {
    @Environment(ModeleApp.self) private var modele
    @State private var aCreer: Bool?

    var body: some View {
        Group {
            switch aCreer {
            case true?: PremierLancement { withAnimation(Mouvement.remplacement) { aCreer = false } }
            case false?: CoffreView()
            case nil: Color.clear.containerBackground(for: .window) { MatiereFenetre() }
            }
        }
        .task {
            // Seul un « rien n'est créé » certain mène à la création. Une lecture en échec ouvre le coffre comme avant, sauf
            // quand les outils d'Apple manquent : la CLI ne peut alors rien dire, et c'est ici qu'on sait le réparer.
            switch await modele.client.emplacement() {
            case .success(let e): aCreer = e.mode == nil
            case .failure: aCreer = !OutilsApple.presents
            }
        }
    }
}

/// Le premier lancement : les outils d'Apple s'il en manque, le choix de l'endroit où vit le coffre, puis sa création.
/// Sans terminal : tout ce qu'une commande ferait passe par un bouton.
struct PremierLancement: View {
    let fini: () -> Void

    @Environment(ModeleApp.self) private var modele
    @Environment(\.accessibilityReduceMotion) private var reduire

    private enum Etape: Equatable { case outils, ou, papier, verification, creation, serveur, pret(String) }

    @State private var etape: Etape = OutilsApple.presents ? .ou : .outils
    @State private var cle: ClePapierNeuve?
    @State private var demandes: [Int] = []
    @State private var saisies = ["", ""]
    @State private var erreur: String?
    @State private var occupe = false
    @State private var hote = ""

    var body: some View {
        VStack(spacing: 0) {
            Spacer(minLength: 24)
            VStack(alignment: .leading, spacing: 18) { contenu }
                .padding(28)
                .frame(width: 560, alignment: .leading)
                .glassEffect(.regular.tint(Color.coffreFond.opacity(0.5)), in: .rect(cornerRadius: 22))
                .id(etapeNom)
                .transition(reduire ? .opacity : .opacity.combined(with: .offset(y: 8)))
            Spacer(minLength: 24)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .frame(minWidth: 920, minHeight: 560)
        .animation(Mouvement.remplacement, value: etapeNom)
        .containerBackground(for: .window) { MatiereFenetre() }
    }

    private var etapeNom: String { "\(etape)" }

    @ViewBuilder private var contenu: some View {
        switch etape {
        case .outils: outils
        case .ou: ou
        case .papier: papier
        case .verification: verification
        case .creation: creation
        case .serveur: serveur
        case .pret(let texte): pret(texte)
        }
        if let erreur {
            Label(erreur, systemImage: "exclamationmark.triangle.fill")
                .font(.coffrePetit).foregroundStyle(Color.coffreAlerte).fixedSize(horizontal: false, vertical: true)
        }
    }

    // MARK: - Étapes

    private var outils: some View {
        Group {
            titre("Coffre a besoin des outils d'Apple", "Python et git, fournis par Apple. Une fenêtre d'Apple s'ouvre ; l'installation prend quelques minutes, puis Coffre continue seul.")
            HStack {
                Spacer()
                Button("Installer les outils") { OutilsApple.installer() }.buttonStyle(BoutonPleinAccent())
            }
        }
        .task {
            while !Task.isCancelled && !OutilsApple.presents { try? await Task.sleep(for: .seconds(3)) }
            if OutilsApple.presents { etape = .ou }
        }
    }

    private var ou: some View {
        Group {
            titre("Où vit ton coffre ?", "Sur ce Mac, il sert ce Mac. Sur un serveur, il sert tous tes appareils.")
            choix("laptopcomputer", "Sur ce Mac", "Tes mots de passe restent ici, chiffrés. Rien d'autre à installer.") {
                Task { await tirerClePapier() }
            }
            choix("server.rack", "Sur un serveur", "Un NAS ou un autre ordinateur sert le coffre à tous tes appareils. Il te faut son adresse ssh.") {
                erreur = nil
                etape = .serveur
            }
        }
    }

    private var papier: some View {
        Group {
            titre("Ta clé papier", "La seule façon de rouvrir ton coffre si ce Mac disparaît. Écris-la ou imprime-la, et range-la loin de ce Mac. Coffre ne la garde pas ; les espaces ne font pas partie de la clé.")
            if let cle {
                Text(groupes(cle.cle).joined(separator: " "))
                    .font(.system(size: 15, weight: .medium, design: .monospaced))
                    .textSelection(.disabled)
                    .lineSpacing(6)
                    .padding(16)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .modifier(SurfaceGroupe())
                    .accessibilityLabel("Clé papier")
            }
            HStack {
                Button("Imprimer", systemImage: "printer") { if let cle { Impression.imprimer(groupes(cle.cle)) } }
                    .buttonStyle(.plain).foregroundStyle(Color.coffreAccentTexte)
                Spacer()
                Button("Retour") { cle = nil; etape = .ou }.buttonStyle(.plain).foregroundStyle(Color.coffreAttenue).padding(.trailing, 8)
                Button("Je l'ai notée") { demander() }.buttonStyle(BoutonPleinAccent()).keyboardShortcut(.defaultAction)
            }
        }
    }

    private var verification: some View {
        Group {
            titre("Vérifions ta copie", "Recopie les groupes \(demandes.map { String($0 + 1) }.joined(separator: " et ")) de ta clé papier, tels que tu les as écrits.")
            HStack(spacing: 12) {
                ForEach(demandes.indices, id: \.self) { i in
                    VStack(alignment: .leading, spacing: 4) {
                        Text("Groupe \(demandes[i] + 1)").font(.coffreMini).foregroundStyle(Color.coffreAttenue)
                        TextField("", text: $saisies[i])
                            .font(.system(size: 15, weight: .medium, design: .monospaced))
                            .textFieldStyle(.roundedBorder)
                            .autocorrectionDisabled()
                    }
                }
            }
            HStack {
                Spacer()
                Button("Revoir la clé") { erreur = nil; etape = .papier }.buttonStyle(.plain).foregroundStyle(Color.coffreAttenue).padding(.trailing, 8)
                Button("Créer mon coffre") { verifier() }.buttonStyle(BoutonPleinAccent()).keyboardShortcut(.defaultAction)
                    .disabled(saisies.contains { $0.trimmingCharacters(in: .whitespaces).isEmpty })
            }
        }
    }

    private var creation: some View {
        Group {
            titre("Création du coffre", "Touch ID va t'être demandé une fois : la clé de ce Mac s'essaie sur le coffre qui vient de naître.")
            HStack(spacing: 10) {
                if occupe { ProgressView().controlSize(.small) }
                Text(occupe ? "Clés tirées, coffre en cours d'écriture…" : "").font(.coffreTexte).foregroundStyle(Color.coffreAttenue)
                Spacer()
                if !occupe { Button("Réessayer") { Task { await creer() } }.buttonStyle(BoutonPleinAccent()) }
            }
        }
        .task { await creer() }
    }

    private var serveur: some View {
        Group {
            titre("Le serveur de ton coffre", "Son adresse ssh, par exemple « coffre@nas.local ». Le serveur doit déjà faire tourner Coffre ; ce Mac y demandera ensuite son accès.")
            TextField("compte@serveur", text: $hote)
                .font(.coffreTexte).textFieldStyle(.roundedBorder).autocorrectionDisabled()
                .onSubmit { Task { await relier() } }
            HStack {
                Spacer()
                Button("Retour") { erreur = nil; etape = .ou }.buttonStyle(.plain).foregroundStyle(Color.coffreAttenue).padding(.trailing, 8)
                Button("Relier ce Mac") { Task { await relier() } }.buttonStyle(BoutonPleinAccent())
                    .disabled(occupe || hote.trimmingCharacters(in: .whitespaces).isEmpty)
            }
        }
    }

    private func pret(_ texte: String) -> some View {
        Group {
            HStack(spacing: 10) {
                Image(systemName: "checkmark.seal.fill").font(.system(size: 22)).foregroundStyle(Color.coffreOk)
                Text("Ton coffre est prêt").font(.coffreTitre1)
            }
            Text(texte).font(.coffreTexte).foregroundStyle(Color.coffreAttenue).fixedSize(horizontal: false, vertical: true)
            HStack {
                Spacer()
                Button("Ouvrir Coffre", action: fini).buttonStyle(BoutonPleinAccent()).keyboardShortcut(.defaultAction)
            }
        }
    }

    // MARK: - Gestes

    private func tirerClePapier() async {
        erreur = nil
        switch await modele.client.clePapierNeuve() {
        case .success(let c): cle = c; etape = .papier
        case .failure(let e): erreur = e.description
        }
    }

    /// Deux groupes au hasard, jamais le premier : le préfixe « AGE-SECRET-KEY-1 » est le même pour tout le monde.
    private func demander() {
        guard let cle else { return }
        let n = groupes(cle.cle).count
        demandes = Array((1..<n).shuffled().prefix(2)).sorted()
        saisies = ["", ""]
        erreur = nil
        etape = .verification
    }

    private func verifier() {
        guard let cle else { return }
        let g = groupes(cle.cle)
        let justes = zip(demandes, saisies).allSatisfy { i, s in
            s.filter { !$0.isWhitespace }.uppercased() == g[i]
        }
        guard justes else { erreur = "Ce n'est pas ce qui est écrit sur la clé. Reprends ta copie, ou revois la clé."; return }
        erreur = nil
        etape = .creation
    }

    private func creer() async {
        guard let destinataire = cle?.destinataire, !occupe else { return }
        occupe = true
        erreur = nil
        defer { occupe = false }
        switch await modele.client.creerCoffre(destinatairePapier: destinataire) {
        case .success:
            cle = nil // le secret de secours quitte la mémoire de l'écran
            etape = .pret("Il vit sur ce Mac. Pour l'ouvrir : Touch ID. Ta clé papier ne sert qu'en secours.")
        case .failure(let e):
            erreur = e.description
        }
    }

    private func relier() async {
        let h = hote.trimmingCharacters(in: .whitespaces)
        guard !h.isEmpty, !occupe else { return }
        occupe = true
        erreur = nil
        defer { occupe = false }
        switch await modele.client.devenirClient(h) {
        case .success: etape = .pret("Ce Mac est relié à \(h). Demande ton accès depuis la page Appareils, puis approuve-le depuis un appareil déjà admis.")
        case .failure(let e): erreur = e.description
        }
    }

    // MARK: - Morceaux

    private func titre(_ t: String, _ sous: String) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(t).font(.coffreTitre1)
            Text(sous).font(.coffreTexte).foregroundStyle(Color.coffreAttenue).fixedSize(horizontal: false, vertical: true)
        }
    }

    private func choix(_ symbole: String, _ t: String, _ sous: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            HStack(spacing: 14) {
                Image(systemName: symbole).font(.system(size: 20)).foregroundStyle(Color.coffreAccentTexte).frame(width: 30)
                VStack(alignment: .leading, spacing: 2) {
                    Text(t).font(.coffreTexte.weight(.semibold))
                    Text(sous).font(.coffrePetit).foregroundStyle(Color.coffreAttenue).fixedSize(horizontal: false, vertical: true)
                }
                Spacer(minLength: 0)
                Image(systemName: "chevron.right").font(.coffrePetit).foregroundStyle(Color.coffreAttenue)
            }
            .padding(14)
            .contentShape(.rect)
            .modifier(SurfaceGroupe())
        }
        .buttonStyle(.plain)
    }

    /// La clé en groupes de six, le préfixe d'abord : plus facile à recopier et à relire.
    private func groupes(_ c: String) -> [String] {
        let prefixe = "AGE-SECRET-KEY-1"
        guard c.hasPrefix(prefixe) else { return [c] }
        var reste = Substring(c.dropFirst(prefixe.count))
        var g = [prefixe]
        while !reste.isEmpty { g.append(String(reste.prefix(6))); reste = reste.dropFirst(6) }
        return g
    }
}

/// Les outils de ligne de commande d'Apple (python3 et git) : la CLI du coffre en a besoin, et un Mac neuf ne les a pas.
enum OutilsApple {
    /// Lu sur le disque, sans lancer `xcode-select` : un processus attendu dans une vue fait tourner la boucle d'événements en
    /// pleine mise à jour de SwiftUI (plantage du 16/12). Le dossier choisi (`/var/db/xcode_select_link`, Xcode ou les seuls
    /// outils) doit porter python3 et git.
    static var presents: Bool {
        let fm = FileManager.default
        let choisi = (try? fm.destinationOfSymbolicLink(atPath: "/var/db/xcode_select_link")) ?? "/Library/Developer/CommandLineTools"
        return ["python3", "git"].allSatisfy { fm.isExecutableFile(atPath: "\(choisi)/usr/bin/\($0)") }
    }

    /// La fenêtre d'installation d'Apple ; elle seule installe, Coffre ne télécharge rien.
    static func installer() {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/xcode-select")
        p.arguments = ["--install"]
        try? p.run()
    }
}

/// La clé papier sur une feuille, par l'impression de macOS (aperçu, PDF ou imprimante).
enum Impression {
    @MainActor static func imprimer(_ groupes: [String]) {
        let texte = "Coffre — clé papier\n\nÀ garder loin de ce Mac. Elle rouvre le coffre si ce Mac disparaît.\n\n"
            + stride(from: 0, to: groupes.count, by: 4).map { groupes[$0..<min($0 + 4, groupes.count)].joined(separator: "  ") }.joined(separator: "\n")
        let vue = NSTextView(frame: NSRect(x: 0, y: 0, width: 480, height: 300))
        vue.string = texte
        vue.font = .monospacedSystemFont(ofSize: 14, weight: .regular)
        NSPrintOperation(view: vue).run()
    }
}
