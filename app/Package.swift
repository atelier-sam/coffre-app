// swift-tools-version: 6.3
// Coffre.app — l'application Mac du coffre unique (docs/SESSION.md § 3 et § 4).
//
// Trois bibliothèques/exécutables (un noyau sans interface, l'app, l'hôte) :
//   • CoffreRelais : le relais Chrome ↔ app (trame de la messagerie native, protocole, socket Unix,
//     vérification des pairs par jeton d'audit, contrôle du parent). Foundation et Security SEULS :
//     l'hôte natif n'embarque ni AppKit ni le code de session.
//   • CoffreNoyau : la session (clé perso gardée en mémoire verrouillée), le lanceur de la CLI
//     embarquée, le verrouillage, l'auto-vérification de signature, le presse-papiers, et le service
//     du relais côté app. AUCUNE vue. Tout ce qui garde un secret vit ici, éprouvé par les bancs.
//   • Coffre : l'interface (fenêtre, barre des menus, réglages), mince, sur le noyau.
//   • coffre-hote-natif : l'hôte que Chrome lance (Coffre.app/Contents/Helpers/), mince, sur le relais.
//
// Aucune dépendance tierce : ce qui touche la clé perso ne tire rien qu'on n'ait pas lu.
import PackageDescription

let package = Package(
    name: "Coffre",
    platforms: [
        .macOS(.v26),
    ],
    products: [
        .executable(name: "Coffre", targets: ["Coffre"]),
        .executable(name: "coffre-hote-natif", targets: ["CoffreHoteNatif"]),
    ],
    targets: [
        .target(
            name: "CoffreRelais",
            path: "Sources/CoffreRelais"
        ),
        .target(
            name: "CoffreNoyau",
            dependencies: ["CoffreRelais"],
            path: "Sources/CoffreNoyau"
        ),
        .executableTarget(
            name: "Coffre",
            dependencies: ["CoffreNoyau", "CoffreRelais"],
            path: "Sources/Coffre"
        ),
        .executableTarget(
            name: "CoffreHoteNatif",
            dependencies: ["CoffreRelais"],
            path: "Sources/CoffreHoteNatif"
        ),
        .testTarget(
            name: "CoffreNoyauTests",
            dependencies: ["CoffreNoyau", "CoffreRelais"],
            path: "Tests/CoffreNoyauTests",
            // La doublure de la CLI : un script Python lancé comme la vraie (python3 -I), qui rend
            // des EMPREINTES de ce qu'il reçoit, jamais le contenu. Copiée telle quelle.
            resources: [.copy("Doublure")]
        ),
    ],
    swiftLanguageModes: [.v6]
)
