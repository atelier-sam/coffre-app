import CoffreRelais
import Darwin
import Foundation

// coffre-hote-natif — l'hôte de messagerie native que Chrome lance pour l'extension de capture
// (docs/SESSION.md § 4). Un message sur l'entrée standard, une réponse sur la sortie standard, puis
// sortie. Toute la logique vit dans CoffreRelais.HoteNatif (éprouvée par les bancs) ; ici, seulement
// les VRAIES dépendances :
//   • le paquet est celui qui CONTIENT cet exécutable (jamais un nom d'app résolu ailleurs) ;
//   • l'app à l'autre bout de la socket doit être Coffre.app signée ET être ce paquet-là ;
//   • le parent doit être Chrome (sinon n'importe quel processus lancerait l'hôte lui-même).
//
// Rien n'est écrit sur la sortie standard hors du protocole : le journal va au journal unifié.
signal(SIGPIPE, SIG_IGN)

let executable = HoteNatif.executableEnCours()
let paquet = executable.flatMap { HoteNatif.paquetEnglobant(executable: $0) }
let dependances = DependancesHote(
    etat: CheminsRelais.etat(environnement: ProcessInfo.processInfo.environment),
    paquetApp: paquet,
    origine: CommandLine.arguments.dropFirst().first,
    verificateurParent: VerificateurParentChrome(),
    verificateurServeur: VerificateurPairSec(exigence: IdentitesRelais.exigenceApp, chemin: paquet),
    lancerApp: { HoteNatif.lancerParChemin($0) },
    journal: JournalSysteme(categorie: "hote-natif"))
exit(HoteNatif.executer(entree: STDIN_FILENO, sortie: STDOUT_FILENO, dependances: dependances))
