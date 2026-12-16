// spike-secure-enclave.swift — épreuve JOUÉE AVEC l'utilisateur, jamais par un agent seul (docs/spike-secure-enclave.md).
//
// Ce que cette épreuve mesure : une clé P-256 du Secure Enclave (CryptoKit), gardée par `.userPresence` +
// `.privateKeyUsage`, signe les OCTETS de `coffre_cli.signatures.donnee_a_signer(...)` ; la CLI en fait une
// enveloppe SSHSIG ; `ssh-keygen -Y verify` l'accepte. Le code de PRODUCTION n'est pas ici : c'est un outil
// d'essai à jeter, qui n'écrit que les fichiers qu'on lui nomme.
//
// Trois sous-commandes, aucune ne lit ni n'affiche de secret du coffre :
//   creer  <blob> <pub.ssh>      crée la clé (le Secure Enclave ne la rend jamais), écrit sa poignée opaque
//                                `dataRepresentation` (0600) et la clé publique au format OpenSSH
//   signer <blob> <donnee> <rs>  recharge la poignée, signe le fichier <donnee> (invite de présence), écrit
//                                les 64 octets bruts r‖s dans <rs>
//   verifier-presence <blob>     recharge la poignée et signe 1 octet : sert à voir si l'invite revient
//
// Compilation (jamais `swift run` : on veut le binaire signé, voir la procédure) :
//   swiftc -O -o /chemin/jetable/spike-se scripts/spike-secure-enclave.swift
import CryptoKit
import Foundation
import Security

func echec(_ message: String) -> Never {
    FileHandle.standardError.write(Data(("spike-se : " + message + "\n").utf8))
    exit(1)
}

func chaineSSH(_ octets: Data) -> Data {
    var n = UInt32(octets.count).bigEndian
    return Data(bytes: &n, count: 4) + octets
}

/// `ecdsa-sha2-nistp256 <base64>` depuis le point non compressé (04‖X‖Y, 65 octets) de CryptoKit.
func cleSSH(_ x963: Data) -> String {
    let blob = chaineSSH(Data("ecdsa-sha2-nistp256".utf8)) + chaineSSH(Data("nistp256".utf8)) + chaineSSH(x963)
    return "ecdsa-sha2-nistp256 " + blob.base64EncodedString()
}

func ecrirePrive(_ donnees: Data, _ chemin: String) {
    let fichier = open(chemin, O_WRONLY | O_CREAT | O_EXCL, 0o600)
    if fichier < 0 { echec("création impossible (le fichier existe-t-il déjà ?) : \(chemin)") }
    let ecrit = donnees.withUnsafeBytes { write(fichier, $0.baseAddress, donnees.count) }
    close(fichier)
    if ecrit != donnees.count { echec("écriture incomplète : \(chemin)") }
}

func charger(_ chemin: String) -> SecureEnclave.P256.Signing.PrivateKey {
    guard let blob = FileManager.default.contents(atPath: chemin) else { echec("poignée illisible : \(chemin)") }
    do { return try SecureEnclave.P256.Signing.PrivateKey(dataRepresentation: blob) }
    catch { echec("rechargement refusé par le Secure Enclave : \(error)") }
}

guard SecureEnclave.isAvailable else { echec("Secure Enclave indisponible sur cette machine") }
let args = CommandLine.arguments
guard args.count >= 3 else { echec("usage : creer <blob> <pub.ssh> | signer <blob> <donnee> <rs> | verifier-presence <blob>") }

switch args[1] {
case "creer" where args.count == 4:
    var erreurCF: Unmanaged<CFError>?
    // Accessible quand le Mac est déverrouillé, jamais sauvegardée ni migrée vers un autre appareil.
    guard let controle = SecAccessControlCreateWithFlags(
        nil, kSecAttrAccessibleWhenUnlockedThisDeviceOnly, [.privateKeyUsage, .userPresence], &erreurCF)
    else { echec("contrôle d'accès refusé : \(String(describing: erreurCF?.takeRetainedValue()))") }
    do {
        let cle = try SecureEnclave.P256.Signing.PrivateKey(accessControl: controle)
        ecrirePrive(cle.dataRepresentation, args[2])
        ecrirePrive(Data((cleSSH(cle.publicKey.x963Representation) + "\n").utf8), args[3])
        print("créée : poignée \(args[2]), clé publique \(args[3])")
    } catch { echec("création refusée : \(error) (voir la procédure : droits de la signature)") }

case "signer" where args.count == 5:
    guard let donnee = FileManager.default.contents(atPath: args[3]) else { echec("donnée illisible : \(args[3])") }
    do {
        // CryptoKit hache la donnée en SHA-256 puis signe : c'est ce que `ssh-keygen -Y verify` attend d'un ecdsa-nistp256.
        let signature = try charger(args[2]).signature(for: donnee)
        precondition(signature.rawRepresentation.count == 64, "r‖s doit faire 64 octets")
        ecrirePrive(signature.rawRepresentation, args[4])
        print("signée : \(args[4]) (64 octets bruts r‖s)")
    } catch { echec("signature refusée : \(error)") }

case "verifier-presence" where args.count == 3:
    do {
        _ = try charger(args[2]).signature(for: Data([0x00]))
        print("signature rendue : la présence a été donnée")
    } catch { echec("signature refusée : \(error)") }

default:
    echec("sous-commande inconnue ou arguments faux")
}
