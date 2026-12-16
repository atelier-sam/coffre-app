import AppKit
import CoffreNoyau
import CoffreRelais
import Foundation

// `--auto-verification` : joué par construire.sh sur l'app SIGNÉE (et sur une copie altérée, qui doit
// être refusée). Même fonction, mêmes paramètres que la vérification qui précède chaque ouverture de
// session : paquet en cours, exigence de production. Aucune session, aucune CLI, aucune fenêtre.
if CommandLine.arguments.dropFirst().first == "--auto-verification" {
    let v = VerificateurSignatureSec()
    switch VerificateurSignatureSec.verifierBloquant(paquet: v.paquet, exigence: v.exigence) {
    case .valide:
        print("valide")
        exit(0)
    case .refusee(let motif):
        print("refusée : \(motif)")
        exit(1)
    }
}

// `--epreuve-relais <état temporaire> [--connexions N] [--secondes S]` : joué par construire.sh sur l'app
// SIGNÉE. Écoute une socket temporaire avec la VRAIE vérification du pair (exigence de SESSION.md § 4,
// hôte de CE paquet), ne sert que « pair accepté », écrit ses verdicts. Aucune session, aucune CLI,
// aucune fenêtre ; l'état réel est refusé.
if CommandLine.arguments.dropFirst().first == "--epreuve-relais" {
    guard let a = EpreuveRelais.lire(Array(CommandLine.arguments.dropFirst(2))) else {
        print("usage : Coffre --epreuve-relais <état temporaire> [--connexions N] [--secondes S]")
        exit(2)
    }
    let hote = Bundle.main.bundleURL.appendingPathComponent("Contents/Helpers/coffre-hote-natif")
    let code = EpreuveRelais.servir(a, verificateur: VerificateurPairSec(exigence: IdentitesRelais.exigenceHote, chemin: hote),
                                    ecrire: { ligne in
                                        FileHandle.standardOutput.write(Data((ligne + "\n").utf8))
                                    })
    exit(code)
}

#if DEBUG
// `--captures` : les écrans rendus HORS ÉCRAN sur la doublure, sans jamais prendre le premier plan
// (CapturesHorsEcran.swift). Débogage seulement.
if CommandLine.arguments.dropFirst().first == "--captures" {
    MainActor.assumeIsolated { CapturesHorsEcran.lancer(Array(CommandLine.arguments.dropFirst(2))) }
}
#endif

// Pas de restauration d'état de fenêtre (SESSION.md § 3) : rien de ce qu'une fenêtre a montré ne doit
// être réécrit sur le disque par AppKit.
UserDefaults.standard.register(defaults: ["NSQuitAlwaysKeepsWindows": false])

CoffreApp.main()
