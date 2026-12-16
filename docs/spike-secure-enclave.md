# Épreuve Secure Enclave (P1) — à jouer AVEC l'utilisateur

Statut : écrite, non jouée. Elle exige le mot de passe du Mac (invite de présence) : aucun agent ne la joue seul.
L'outil est `scripts/spike-secure-enclave.swift` (typé par `swiftc -typecheck`, jamais exécuté avant ce jour).

## Ce qu'elle décide

L'autorité d'un appareil est une clé P-256 du Secure Enclave, gardée par `.userPresence` + `.privateKeyUsage` (mot de
passe du Mac : le Mac mini n'a pas de Touch ID). Coffre.app ne signe que des OCTETS (revue I12) ; la CLI fabrique
l'enveloppe (`coffre_cli.signatures.enveloppe_verifiee`) et `ssh-keygen -Y verify` juge. L'épreuve répond à cinq questions :

| # | Question | Décision qui en dépend |
|---|---|---|
| E1 | Une clé du Secure Enclave se crée-t-elle depuis un binaire signé comme Coffre.app (Developer ID `YU42B35YS4`, runtime renforcé, SANS droits) ? | Sinon : un droit `keychain-access-groups` + profil de provisionnement, ou une autre autorité. |
| E2 | Une signature de CryptoKit, mise en enveloppe SSHSIG par la CLI, est-elle acceptée par `ssh-keygen -Y verify` ? | Valide la chaîne entière (I12) sur une VRAIE clé, pas la fausse clé de banc. |
| E3 | La poignée survit-elle à une recompilation et une re-signature du binaire (M10) ? et à une signature par une AUTRE identité ? | Dit si une mise à jour de Coffre.app fait perdre l'autorité (et si un binaire étranger peut s'en servir). |
| E4 | L'invite exige-t-elle l'utilisateur à CHAQUE signature, et un refus ne laisse-t-il aucune signature ? | C'est la protection contre un agent du même compte macOS. |
| E5 | Qu'est-ce que l'utilisateur voit (forme et texte de l'invite, durée) ? | Le geste doit être compréhensible : « approuver tel appareil ». |

## Préparation (l'utilisateur devant le Mac, déverrouillé)

```sh
D="$(mktemp -d /tmp/spike-se.XXXXXX)"        # jetable ; la poignée n'est PAS un secret lisible mais reste hors du dépôt
cd <dossier du dépôt>
swiftc -O -o "$D/spike-se" scripts/spike-secure-enclave.swift
```

La donnée à signer est celle que la CLI donnera à l'app, fabriquée par le vrai code :

```sh
( cd cli && /usr/bin/python3 -I -c '
import sys; sys.path.insert(0, ".")
from coffre_cli import signatures as S
open(sys.argv[1], "wb").write(S.donnee_a_signer("coffre-registre", b"spike-secure-enclave-1"))' "$D/donnee.bin" )
```

## Déroulé et mesures

1. **E1, binaire non signé** : `"$D/spike-se" creer "$D/poignee.bin" "$D/cle.pub"`. Noter : succès, ou l'erreur exacte
   (un `-34018` / « missing entitlement » est la réponse attendue si le Secure Enclave exige un droit).
2. **E1, signé comme Coffre.app** : empreinte par `security find-identity -v -p codesigning` (une seule identité
   « Developer ID Application: <nom du titulaire> (<identifiant d'équipe>) », comme `app/construire.sh`), puis
   `codesign --force --options runtime --timestamp --sign <empreinte> -i com.atelier-sam.coffre.spike "$D/spike-se"`,
   et on rejoue `creer` dans un nouveau fichier (`poignee2.bin`, `cle2.pub`). La signature par le trousseau peut
   demander le mot de passe de l'utilisateur. Si seul l'un des deux réussit, noter lequel.
3. **E2, signature de bout en bout** : `"$D/spike-se" signer "$D/poignee.bin" "$D/donnee.bin" "$D/rs.bin"` (l'utilisateur donne
   sa présence), puis la CLI fabrique l'enveloppe et la fait juger par OpenSSH :
   ```sh
   ( cd cli && /usr/bin/python3 -I -c '
   import sys; sys.path.insert(0, ".")
   from coffre_cli import signatures as S
   d = sys.argv[1]
   cle = open(d + "/cle.pub").read().strip()
   env = S.enveloppe_verifiee(b"spike-secure-enclave-1", cle, "coffre-registre", open(d + "/rs.bin", "rb").read())
   print("OK enveloppe", len(env), "octets, ssh-keygen -Y verify a accepté")
   try:
       S.enveloppe_verifiee(b"spike-secure-enclave-2", cle, "coffre-registre", open(d + "/rs.bin", "rb").read())
   except S.SignatureFausse as e:
       print("OK refus du message altéré (code", e.code, ")")' "$D" )
   ```
   Attendu : deux `OK`. Un refus à la première étape n'est PAS un défaut de la clé avant d'avoir comparé `r‖s` à la
   forme de la CLI (mpint, `signature_faux_enclave` du banc) : c'est justement ce que cette épreuve tranche.
4. **E4, présence à chaque signature** : rejouer `signer` deux fois de suite. Noter si l'invite revient à chaque fois ou
   s'il y a une fenêtre de grâce (et sa durée). Puis `verifier-presence` en ANNULANT l'invite : doit échouer, et
   `signer … "$D/rs2.bin"` annulé ne doit laisser AUCUN fichier `rs2.bin`.
5. **E3, recompilation et re-signature (M10)** : recompiler (`swiftc … -o "$D/spike-se"` avec une modification triviale,
   par exemple un `print` de plus), re-signer avec la MÊME identité, puis `signer` avec l'ANCIENNE `poignee.bin`.
   Noter : fonctionne / refusée. Rejouer avec une signature ad hoc (`codesign --force --sign - "$D/spike-se"`) :
   noter si la poignée se recharge (si OUI, tout binaire du compte peut ouvrir l'invite avec la poignée — ce que
   l'invite de présence doit alors couvrir à elle seule).
6. **E4 bis, un autre processus** : copier `poignee.bin` ailleurs et la faire signer par le binaire ad hoc : l'invite
   doit apparaître et attendre l'utilisateur (un agent peut la DÉCLENCHER, jamais la RÉPONDRE).
7. **E5** : consigner une capture de l'invite (forme mot de passe ou Touch ID, libellé, mention de l'application) et la
   durée de `creer` et de `signer`.

## Nettoyage

La clé vit dans le Secure Enclave et n'en sort jamais ; sans `poignee.bin`, plus personne ne peut s'en servir.
Supprimer le dossier par son chemin ABSOLU en clair (`rm -r /tmp/spike-se.XXXXXX`, le chemin affiché par `echo "$D"`).

## Consigner

Les résultats (E1 à E5, erreurs exactes, captures) vont dans la note de session du chantier, pas dans ce fichier.
Décisions possibles : (a) tout passe → l'autorité Secure Enclave de PLAN § 2 est retenue ; (b) E1 échoue sans droit →
mesurer le droit et le profil nécessaires AVANT de continuer P3 ; (c) E3 échoue → une mise à jour de l'app perd
l'autorité : prévoir la ré-approbation par le secours (docs/secours.md) comme geste normal de mise à jour.
