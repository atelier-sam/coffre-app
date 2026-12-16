import Foundation

/// Qui a le droit de parler à qui, et combien de temps on attend (docs/SESSION.md § 4).
///
/// Trois processus, trois identités de signature :
///   • Chrome lance l'hôte (et lui seul : un hôte lancé par un autre parent ne relaie rien) ;
///   • l'hôte (`com.atelier-sam.coffre.hote-natif`) parle à l'app par la socket ;
///   • l'app (`com.atelier-sam.coffre`) ne sert que l'hôte de SON paquet, et l'hôte ne parle qu'à
///     l'app qui le CONTIENT.
/// Une exigence de signature seule ne suffit pas : n'importe quel processus de l'utilisateur peut
/// signer avec la clé Developer ID si `codesign` y accède sans invite (construire.sh le fait). D'où
/// l'épinglage par CHEMIN en plus de l'exigence, dans les deux sens.
public enum IdentitesRelais {
    public static let equipe = "YU42B35YS4"
    public static let identifiantApp = "com.atelier-sam.coffre"
    public static let identifiantHote = "com.atelier-sam.coffre.hote-natif"

    public static func exigence(identifiant: String) -> String {
        "anchor apple generic and certificate leaf[subject.OU] = \"\(equipe)\" and identifier \"\(identifiant)\""
    }

    /// Ce que l'app exige du pair (SESSION.md § 4, mot pour mot).
    public static let exigenceHote = exigence(identifiant: identifiantHote)
    /// Ce que l'hôte exige de l'app qui l'écoute.
    public static let exigenceApp = exigence(identifiant: identifiantApp)

    /// Le parent de l'hôte : Chrome STABLE, signé par Google. Les autres canaux (Beta, Dev, Canary)
    /// ont leur propre dossier NativeMessagingHosts, que `installer-hote-chrome.sh` ne remplit pas.
    static let chrome = (identifiant: "com.google.Chrome", equipe: "EQHXZ8M8AV")
    public static let exigenceChrome =
        "anchor apple generic and certificate leaf[subject.OU] = \"\(chrome.equipe)\" and identifier \"\(chrome.identifiant)\""

    /// Nom de l'hôte dans le manifeste de Chrome (celui que l'extension appelle, background.js `HOST`).
    public static let nomHoteChrome = "com.atelier.coffre"
    /// La seule origine admise : l'extension de capture (clé publique dans son manifest.json, donc
    /// identifiant stable). Chrome la passe en premier argument à l'hôte ; le manifeste la liste.
    public static let origineExtension = "chrome-extension://cjhheajljcaondfpolbpfihgpbeaffib/"
}

/// Bornes du relais. Chaque attente a une fin : une requête qui n'aboutit pas est refusée EN LE
/// DISANT, jamais laissée pendante.
public enum BornesRelais {
    /// Un message, dans chaque sens (Chrome ↔ hôte, hôte ↔ app) : la borne de l'hôte Python, reprise.
    public static let message = 1_000_000
    /// App verrouillée : la fenêtre vient devant, la requête attend au plus ceci (SESSION.md § 4).
    public static let attenteDeverrouillage: TimeInterval = 60
    /// Un remplacement détecté AVANT l'écriture (`site-find` trouve déjà le site + l'identifiant) :
    /// l'app affiche une confirmation (site et identifiant, deux boutons) et attend au plus ceci ;
    /// au-delà, refus lisible, rien n'est écrit (task #9).
    public static let attenteConfirmationRemplacement: TimeInterval = 60
    /// App non lancée : l'hôte la lance et attend sa socket au plus ceci.
    public static let attenteSocket: TimeInterval = 10
    /// L'app lit la requête de l'hôte (qui l'envoie aussitôt connecté) au plus ceci.
    public static let lectureRequete: TimeInterval = 10
    /// L'hôte attend la réponse au plus ceci : le déverrouillage, l'éventuelle confirmation d'un
    /// remplacement, puis la borne d'écriture de la CLI (BornesCLI.ecriture, 400 s), plus une marge.
    /// Chrome n'en pose aucune.
    public static let reponse: TimeInterval = 60 + attenteConfirmationRemplacement + 400 + 30
    /// Connexions servies en même temps ; au-delà, fermées sans être lues.
    public static let connexionsSimultanees = 8
    /// Champs d'une requête. L'URL et l'identifiant partent en ARGUMENTS de la CLI (ce sont des
    /// noms, API.md) : bornés pour que `posix_spawn` n'échoue jamais sur E2BIG.
    public static let url = 4096
    public static let identifiant = 1024
    public static let requete = 512
    public static let note = 16 * 1024
    public static let motDePasse = 64 * 1024
}
