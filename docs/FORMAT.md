# Coffre — format du dépôt, version 1 (normatif)

Ce document est le CONTRAT entre tout ce qui écrit ou lit le coffre : la CLI et la fusion (Python,
phase 1), l'appli Mac et l'appli iPhone (Swift, phases 2 et 4), la page web (JS, phase 2), le
service (Python, phase 1). Une implémentation qui s'en écarte d'un octet crée des doublons ou des
alarmes d'intégrité. Les vecteurs de `lib/identite/vecteurs.json` en sont la preuve exécutable.

Mots clés : DOIT, NE DOIT PAS, PEUT (au sens de la RFC 2119).

## 0. Invariants

1. **Les clés d'identifiant et de sceau ne quittent JAMAIS les appareils de l'utilisateur.** `k_site`,
   `k_secret` et tout ce qui en dérive (`k_id`, `k_sceau`) n'existent qu'en mémoire sur un appareil
   de l'utilisateur. Le service ne les reçoit jamais, en aucune phase. Une entrée déposée par un agent (phase 3)
   est une entrée EN ATTENTE que le Mac adopte ; elle ne porte ni identifiant réel ni sceau.
2. **Le service ne déchiffre rien en phase 1.** Il ordonne, versionne, authentifie, journalise et
   refuse les doublons sur des identifiants opaques.
3. **Même identité ⇒ même identifiant ⇒ même fichier.** Réécrire une identité crée TOUJOURS une
   nouvelle version du même fichier, jamais une seconde entrée.
4. **Aucun nom en clair** hors des fichiers chiffrés : ni dans les chemins, ni dans les messages de
   commit, ni dans le journal du service.

## 1. Disposition

Le § 11 ajoute `cles/autorites.json`, `cles/registre.json(.sig)` et `cles/transitions/<n>.json(.sig)` (chantier
« Appareils et capacités », inactif tant que la cérémonie n'a pas eu lieu) ; les cinq fichiers de clés ci-dessous
restent TOUJOURS présents. Le § 12 ajoute `cles/site.age` (`k_site` pour un appareil sans enclave), de présence
CONDITIONNELLE : posé par la cérémonie, jamais exigé avant elle, jamais retiré ensuite.

```
cles/perso.age                 clé de coffre perso + k_site
cles/site.age                  k_site seul (§ 12), pour les appareils approuvés sans enclave
cles/secret.age                k_secret
perso/.age-recipients          destinataires du magasin perso
infra/.age-recipients          destinataires du magasin infra
serveur/.age-recipients        destinataires du magasin serveur
perso/<id[0:2]>/<id>.age       entrées site et note
infra/<id[0:2]>/<id>.age       entrées secret, lisibles par le Mac sans interaction
serveur/<id[0:2]>/<id>.age     entrées secret résolubles par le service (vide en phase 1)
```

Branche unique `main`, historique linéaire. Aucun autre fichier n'est admis par le service.

## 2. Magasins, clés et destinataires

| Magasin | Contenu | Destinataires (`.age-recipients`) | Qui déchiffre |
|---|---|---|---|
| `perso` | types `site`, `note` | clé de coffre perso | appareils de l'utilisateur, après Touch ID / Face ID / passkey |
| `infra` | type `secret` | clé fichier infra du Mac + clé de coffre perso | le Mac sans interaction ; les appareils de l'utilisateur |
| `serveur` | type `secret` | (phase 3 : clé du service) + clé fichier infra du Mac + clé de coffre perso | idem, plus le service en phase 3 |

- `.age-recipients` : un destinataire age par ligne (`age1…` X25519, `age1tag1…` matériel), lignes
  vides et `#` ignorés — le format de `age -R`.
- `cles/perso.age` : fichier age dont le clair est le JSON UTF-8
  `{"format":1,"cle_coffre_perso":"AGE-SECRET-KEY-1…","k_site":"<base64 de 32 octets>"}`,
  chiffré pour : l'enclave du Mac (`age1tag1…`), la clé papier (`age1…`), puis l'iPhone et la passkey
  web (phases 2 et 4).
- `cles/secret.age` : clair `{"format":1,"k_secret":"<base64 de 32 octets>"}`, chiffré pour les
  destinataires d'`infra`.
- `cles/site.age` (§ 12) : clair `{"format":1,"k_site":"<base64 de 32 octets>"}`, chiffré pour EXACTEMENT les
  destinataires de `perso/.age-recipients` (clé de coffre perso comprise) : il suit la liste perso comme `secret.age`
  suit la liste infra. C'est le même `k_site` que celui de `cles/perso.age`, sans la clé de coffre perso.
- `k_site` et `k_secret` : 32 octets aléatoires tirés à la cérémonie.

## 3. Épingles

Le dépôt vient du serveur : un serveur compromis pourrait changer une liste de destinataires ou
une clé et lire toutes les écritures suivantes, sans erreur. Donc :

- Chaque appareil garde, HORS du dépôt, un fichier `epingles.json` :
  `{"format":1,"blobs":{"cles/perso.age":"<sha>","cles/secret.age":"<sha>","perso/.age-recipients":"<sha>","infra/.age-recipients":"<sha>","serveur/.age-recipients":"<sha>"}}`
  (empreintes de blob git, 40 hex). C'est le format 1 ; les formats 2 et 3 (§ 11.5 et § 12.2) ajoutent des chemins
  épinglés (autorités, registre, `cles/site.age`) et le numéro de la transition adoptée.
- Un appareil lit ces cinq fichiers **par l'empreinte épinglée** (`git cat-file blob <sha>`), JAMAIS au
  chemin courant.
- Si l'empreinte actuelle d'un de ces chemins diffère de l'épingle : les écritures sont REFUSÉES
  (code 8) et une alarme est levée ; les lectures continuent avec les blobs épinglés (les entrées
  restent vérifiées par leur sceau, § 6).
- Un changement légitime (ajout d'un appareil, rotation) est une CÉRÉMONIE sur le Mac, qui écrit les
  nouveaux fichiers puis déplace l'épingle. Au-delà d'un appareil, la transition d'épingle est scellée
  avec la clé précédente (phase 2).

## 4. Identité canonique et identifiant

### 4.1 Dérivations

```
k_id    = HKDF-SHA256(IKM = K, sel = 32 octets nuls, info = "coffre/v1/id",    L = 32)
k_sceau = HKDF-SHA256(IKM = K, sel = 32 octets nuls, info = "coffre/v1/sceau", L = 32)
id      = hex(HMAC-SHA256(k_id, UTF-8("coffre/v1|" + type + "|" + canon)))[0:32]
```

`K = k_site` pour `site` et `note` ; `K = k_secret` pour `secret`. `id` : 32 caractères
hexadécimaux minuscules. La même clé sert `infra` et `serveur` : un même secret a le même `id` dans
les deux, et le service refuse qu'un `id` existe dans deux magasins.

### 4.2 Normalisation de texte `norm(s)`

1. Retirer en tête et en queue tout caractère de cet ensemble (et SEULEMENT celui-ci) :
   U+0009–U+000D, U+0020, U+0085, U+00A0, U+1680, U+2000–U+200A, U+2028, U+2029, U+202F, U+205F,
   U+3000, U+FEFF.
2. Minuscule Unicode COMPLÈTE (mapping par défaut, avec le sigma final), puis NFC.
3. Refuser (erreur d'usage) tout point de code non attribué dans **Unicode 13.0** : les
   implémentations sur des versions d'Unicode différentes doivent produire le même identifiant.

### 4.3 Canon par type

- **`secret`** : `canon = service + "|" + champ`, chacun passé par `norm` puis contrôlé contre
  `^[a-z0-9_.-]+$` (refus sinon). Une sous-section s'aplatit par `.` (`enablebanking.client_id`).
- **`site`** : `canon = hote + "|" + login`.
  - `hote` depuis l'URL, selon l'analyse d'URL WHATWG :
    - `http`/`https` : hôte converti par **UTS 46 non transitionnel** (UseSTD3ASCIIRules = faux,
      CheckHyphens = faux), en ASCII minuscule ; point final retiré ; `www.` de tête retiré s'il
      reste au moins deux étiquettes ; `userinfo` ignoré ; IPv6 entre crochets, forme compressée ;
      port gardé seulement s'il n'est pas le port par défaut du schéma (`:80` en http, `:443` en
      https) ;
    - `android://<empreinte>@<paquet>/…` ⇒ `android:<paquet>` ;
    - autre schéma ⇒ `<schéma>:<hôte>[:<port>]` avec les mêmes règles d'hôte ;
    - URL absente, vide ou illisible ⇒ l'élément n'est pas un `site` : il devient une `note` (§ 4.3).
  - `login = norm(identifiant)` ; vide admis (`hote|`).
  - Le canon est l'hôte EXACT, pas le domaine enregistrable : `ai.exemple.fr` et
    `vault.exemple.fr` sont deux comptes. Les alias d'un même compte (`accounts.google.com`,
    `google.com`) vivent dans ses lignes `url:` ; toute écriture passe d'abord par la recherche
    « une entrée couvre-t-elle déjà cet hôte et ce login ? » (bibliothèque commune).
- **`note`** : `canon = norm(nom)`.

## 5. Contenu d'une entrée (clair, avant chiffrement)

UTF-8, lignes terminées par `\n`. Ligne 0 : la valeur si elle ne contient ni `\n` ni `\r`, sinon
vide (compatibilité gopass ; FAIT FOI : `valeur64`). Puis des lignes `clé: valeur`, dans CET ordre
pour les écrivains (les lecteurs acceptent tout ordre, sauf `sceau` qui DOIT être la dernière ligne) :

| Clé | Présence | Contenu |
|---|---|---|
| `format` | toujours | `1` |
| `type` | toujours | `site`, `secret` ou `note` |
| `magasin` | toujours | `perso`, `infra` ou `serveur` |
| `id` | toujours | l'identifiant (§ 4.1) |
| `service`, `champ` | `secret` | canon de chaque partie |
| `site`, `login` | `site` | `hote` et `login` canoniques |
| `nom` | `note` | canon |
| `valeur64` | toujours | valeur exacte, base64 standard sans retour à la ligne ; valeur vide = chaîne vide |
| `url` | `site`, 0..n | une ligne par URL, telle que saisie (pas canonique) |
| `login-original64` / `nom-original64` | si différent du canon | forme saisie |
| `modifie` | facultatif | date RÉELLE de la valeur à sa source, RFC 3339 UTC (`Z`) |
| `modifie-provenance` | si `modifie` | `saisie`, `chrome`, `vaultwarden`, `git`, `coffre` |
| `ecrit` | toujours | date de cette écriture, RFC 3339 UTC |
| `auteur` | toujours | acteur (`alice@mac-mini`, `migration`, …) |
| `precedent` | toujours | empreinte de blob de la version remplacée, ou `absent` |
| `precedent_id` | déplacement | `id` de l'entrée d'origine (§ 7) |
| `note64` | facultatif | note libre, base64 |
| `motif64` | facultatif | motif de l'écriture, base64 ; obligatoire pour tout écrivain autre que l'utilisateur |
| `lieu64` | facultatif | d'où un agent a écrit : JSON d'une ligne `{"cwd", "session_pid"?, "programme"?}`, base64 |
| `bourrage` | toujours | `0` répétés : longueur TOTALE du clair ≡ 0 (mod 256) |
| `sceau` | toujours, dernière | § 5.1 |

### 5.1 Sceau

```
sceau = hex(HMAC-SHA256(k_sceau, UTF-8("coffre/v1/sceau\n") ‖ octets du clair jusqu'à la ligne « sceau: » exclue))
```

`magasin`, `id` et `precedent` étant dans le clair, ils sont couverts. La ligne `sceau: <64 hex>\n`
fait 72 octets ; le bourrage est calculé pour que la longueur totale, sceau compris, soit un
multiple de 256.

## 6. Vérification à la lecture (DOIT, à chaque lecture)

1. Le blob est un fichier age valide ; déchiffré avec l'identité de l'appareil pour ce magasin.
2. `format` = 1 ; `magasin` = le dossier ; `id` = le nom du fichier.
3. `id` recalculé depuis `type` + canon (§ 4) = `id`.
4. `sceau` recalculé = `sceau`.
5. Chaîne : `precedent` = l'empreinte du blob que ce chemin portait au commit précédent qui l'a
   touché (ou `absent` si c'est sa première version ; après suppression puis recréation : la dernière
   empreinte avant la suppression ; après déplacement : le dernier blob de `precedent_id`).
6. Un échec quelconque ⇒ code 8, RIEN sur la sortie standard, alarme (message sur stderr et
   drapeau d'état de l'appareil).

Invariant exigé de TOUT écrivain : les champs d'identité stockés sont des points fixes de leur
canonicalisation (`canon(stocké) = stocké`). La lecture Python le vérifie pour `secret` et `note` ;
pour `site`, seulement en partie (minuscules, sans espace). Tant qu'un seul écrivain existe (la
bibliothèque Python), le `site` stocké EST `hote_canonique(url)` par construction. Le contrôle
complet (reconstruire l'URL depuis le `site` stocké, y compris les formes `android:`, `ios:` et
`<schéma>:`, et exiger le même `site`) est à poser AVANT la première implémentation d'écriture hors
Python (appli Swift, extension JS : phase 2 et au-delà), avec ses vecteurs — sans lui, deux
implémentations en désaccord créeraient des doublons en silence (revue Codex du 2026-09-28).

## 7. Suppression, recréation, déplacement

- **Suppression** : le fichier sort de l'arbre (un commit) ; ses versions restent dans l'historique.
- **Recréation** d'une identité supprimée : même `id`, `precedent` = dernière empreinte avant la
  suppression.
- **Déplacement** (changer d'identité, ou de magasin) : un LOT {suppression de l'ancien `id` avec sa
  version attendue, écriture du nouvel `id` avec `absent`} ; le nouveau clair porte
  `precedent` = empreinte de l'ancienne version et `precedent_id` = ancien `id`. Refus si la
  nouvelle identité existe déjà : conflit à trancher.

## 8. Commits

- Message : `coffre/v1 <action> <magasin>/<id[0:8]>` (`ecrire`, `supprimer`), `coffre/v1 deplacer
  <magasin>/<id[0:8]>` pour un lot de deux opérations {suppression, écriture `absent`} (le magasin et
  l'id de la DESTINATION), `coffre/v1 lot <n> op` pour tout autre lot, `coffre/v1 cles <n> fichier(s)`
  pour l'écriture des clés et destinataires (cérémonie, `<n>` de 1 à 12 : les cinq fichiers V1, `cles/site.age`,
  autorités, registre et sa signature, transition et sa signature) ; AUCUN nom de site, de service ou de champ.
- Auteur et committeur : `<appareil> <appareil@coffre.invalid>`, posés par le SERVICE depuis
  l'identité d'appareil (jamais depuis la requête), date du service en UTC.

## 9. Secours

Sans le service ni la CLI :
- **infra** : `age -d -i <clé fichier infra> infra/ab/<id>.age`, puis décoder `valeur64`.
- **perso** : `age -d -i <clé papier> cles/perso.age` → JSON → `cle_coffre_perso` ; puis
  `age -d -i <(printf '%s\n' "$cle")` sur l'entrée (jamais de fichier).
- **Trouver une entrée par son nom** : déchiffrer toutes les entrées du magasin et chercher les lignes
  `service:`/`site:` (pas à pas, `age` et `git` seuls : `docs/secours.md` § 3).
- gopass ≥ 1.17 PEUT monter un magasin (ligne 0 = valeur quand elle tient sur une ligne).

## 10. Versions

Tout changement de canon, de dérivation ou de sceau incrémente `format` et le préfixe `coffre/vN`.
Une version N+1 DOIT savoir lire N ; la migration d'un dépôt entier est un lot par rang de version.
Le § 11 AJOUTE des fichiers de clés et un format d'épingles (2) sans toucher au canon, aux dérivations
ni au sceau : les entrées restent `format` 1, le préfixe de commit reste `coffre/v1`. Le § 12 fait de même (un
fichier de clés, un format d'épingles 3, un format de transition 2) : mêmes entrées, même préfixe.

## 11. Appareils, autorités, registre, transitions (chantier « Appareils et capacités »)

**Statut.** Normatif pour le code du chantier ; INACTIF en production tant que la cérémonie n'a pas posé
`cles/autorites.json` et `cles/registre.json`. Sans ces fichiers tout se comporte comme aux § 1 à 10 :
épingles format 1, `appareils.json` format 1 (`docs/API.md` § 7). Aucun fichier de ce paragraphe n'est
écrit par une route de l'API : ils passent par l'opération d'administration (`docs/API.md` § 2).

### 11.1 Signatures

- Toute signature du coffre est une signature **SSHSIG** (`PROTOCOL.sshsig` d'OpenSSH) vérifiée par
  `ssh-keygen -Y verify`. Aucun autre vérificateur, aucune arithmétique de courbe dans le code de production ;
  le service ne vérifie AUCUNE signature (il applique `appareils.json`). Un vérificateur absent, inutilisable
  ou qui dépasse son délai fait REFUSER (code 10), jamais passer.
- Algorithmes : `ecdsa-sha2-nistp256` (Secure Enclave de Coffre.app) et `ssh-ed25519` (secours, appareils).
  Une clé publique est écrite au format OpenSSH SANS commentaire, `<type> <base64>`, forme fermée
  `^(ssh-ed25519|ecdsa-sha2-nistp256) [A-Za-z0-9+/]+={0,2}$` : la même ligne sert d'`allowed_signers`.
- **Les octets signés sont les octets du fichier stocké**, jamais une canonisation recalculée. La signature
  est un fichier voisin `<fichier>.sig` (enveloppe armée `-----BEGIN SSH SIGNATURE-----`).
- **Espace de noms** (`-n`), ensemble fermé, un par usage ; une signature n'est jamais valable dans un autre :

  | Espace | Signe | Par |
  |---|---|---|
  | `coffre-demande` | la demande d'accès (§ 11.7) | la clé ssh proposée (preuve de possession) |
  | `coffre-registre` | `cles/registre.json` | une autorité (§ 11.3) |
  | `coffre-transition` | `cles/transitions/<n>.json` | une autorité de portée `*` |
  | `coffre-secours` | `cles/transitions/<n>.json` | une autorité de portée limitée (le secours) |

- **Enveloppe** : `"SSHSIG"`, version 1, clé publique, espace de noms, réservé vide, algorithme de hachage
  `sha512`, signature. La donnée réellement signée est `"SSHSIG" ‖ chaîne(espace) ‖ chaîne("") ‖ chaîne("sha512")
  ‖ chaîne(SHA-512(message))` (`chaîne(x)` = longueur sur 4 octets grand-boutiste ‖ x). Coffre.app NE signe que
  des octets : elle reçoit cette donnée de la CLI et rend la signature BRUTE (P-256 : `r‖s`, 64 octets) ; la CLI
  fabrique l'enveloppe (`mpint r`, `mpint s` : grand-boutiste minimal, octet 0 devant si le bit de poids fort
  est levé), puis la VÉRIFIE avant toute utilisation. Une seule implémentation d'enveloppe : `cli/coffre_cli/signatures.py`.
- Vérification d'une signature d'autorité : essayer chaque autorité admise (une ligne `allowed_signers` à une
  seule clé, `namespaces="<espace>"`, `-n <espace>`, `-I <nom>`), le nom de l'autorité qui vérifie est le signataire.

### 11.2 `cles/autorites.json`

```json
{"format":1,"autorites":[
  {"nom":"mac-se","cle":"ecdsa-sha2-nistp256 AAAA…","portee":"*"},
  {"nom":"secours","cle":"ssh-ed25519 AAAA…","portee":["remplacer-autorite","reprise"]}]}
```

Clés FERMÉES. `nom` : `^[a-z][a-z0-9-]{0,30}[a-z0-9]$`, unique. `cle` : § 11.1. `portee` : `"*"` ou un tableau trié sans
doublon de types de transition (§ 11.4). Taille ≤ 4 Kio. **Le secours ne peut ni ajouter un appareil ni ajouter
un destinataire** : sa portée ne contient ni `ajout` ni `rotation`. La liste des autorités n'est jamais vide.
Le secours est DÉRIVÉ de la clé papier et jamais rangé dans `cles/perso.age` (`docs/secours.md` § 4).

### 11.3 `cles/registre.json` + `cles/registre.json.sig`

```json
{"format":1,"version":3,"precedent":"<sha256 hex des octets du registre 2>",
 "appareils":{"mac-mini":{"ssh":"ssh-ed25519 AAAA…","age":"age1…",
   "capacites":["ecrire:infra","journal","lire:infra","lire:perso"],"actif":true}}}
```

- Clés FERMÉES. `version` : entier ≥ 1, strictement croissant d'un registre au suivant ; `precedent` :
  `null` pour la version 1, sinon SHA-256 (64 hexadécimaux minuscules) des octets EXACTS du registre précédent.
- `appareils` : nom (`^[a-z][a-z0-9-]{0,30}[a-z0-9]$`, hors noms réservés `enrolement`, `synchroniseur`,
  `service`, `secours`, `autorite`, `coffre`, `root`, `admin`) → `ssh` (§ 11.1), `age` (destinataire X25519
  `^age1[023456789acdefghjklmnpqrstuvwxyz]{58}$`), `capacites`, `actif`. Un appareil retiré reste inscrit avec
  `"actif":false` (l'historique ne se réécrit pas). Taille ≤ 64 Kio, ≤ 32 appareils.
- **Capacités**, ensemble FERMÉ, tableau trié (ordre des octets) sans doublon :
  `autoriser`, `ecrire:infra`, `ecrire:perso`, `ecrire:serveur`, `journal`, `lire:infra`, `lire:perso`, `lire:serveur`.
  Une capacité inconnue fait refuser le registre. Le « dernier passage » n'entre JAMAIS dans le registre (il vient du journal).
- Signature (`coffre-registre`) par une autorité de `cles/autorites.json` du MÊME arbre. Si son signataire est de
  portée `*`, rien de plus. S'il est de portée limitée (le secours), le registre n'est appliqué que si la dernière
  transition de l'arbre est de type `reprise` et que son `apres.registre` est l'empreinte de CE registre : le secours ne
  peut donc pas ajouter un appareil par le registre. Le synchroniseur de l'hôte ne vérifie, de signature, que celle du
  registre ; il borne en plus une `reprise` contre l'état qu'il a lui-même appliqué (appareils ET listes de destinataires
  que la transition désigne, remontée des versions manquées par la chaîne `precedent`, API § 7.5) ; les appareils
  vérifient en plus les signatures de la chaîne (§ 11.4).

### 11.4 `cles/transitions/<n>.json` + `.sig`

```json
{"format":1,"n":4,"type":"ajout","precedent":"<sha256 hex des octets de la transition 3>",
 "avant":{"blobs":{"cles/perso.age":"<sha>",…cinq…},"autorites":"<sha>","registre":"<sha>"},
 "apres":{"blobs":{…cinq…},"autorites":"<sha>","registre":"<sha>"},
 "rechiffrement":{"infra":"<sha de infra/.age-recipients APRÈS>"}}
```

- Clés FERMÉES. `n` entier ≥ 1, le fichier s'appelle `<n>.json` ; `precedent` : `null` pour `n` = 1, sinon SHA-256
  des octets EXACTS de la transition `n-1`. Les empreintes `avant`/`apres` sont des empreintes de blob git (40 hex,
  comme les épingles) ; `autorites` et `registre` valent `null` quand le fichier n'existe pas dans cet état ;
  `apres` d'une transition = `avant` de la suivante.
- `type` : `ajout` (appareil ou capacité de plus, destinataire de plus), `revocation`, `rotation` (clé ssh ou age
  d'un appareil, clé infra), `remplacer-autorite` (autorités changées sans perte du Mac), `reprise` (perte du Mac :
  secours qui remplace l'autorité, ré-enveloppe `cles/perso.age`, et fait tourner la clé infra si besoin).
- `rechiffrement` : les magasins dont les ENTRÉES doivent être rechiffrées vers la liste APRÈS ; chaque valeur
  est l'empreinte de `<magasin>/.age-recipients` dans `apres.blobs`. Vide `{}` si aucune liste ne change.
- Si `avant.autorites` ≠ `apres.autorites`, la transition PORTE les octets du nouveau fichier : `"autorites_b64"`
  (base64), dont l'empreinte de blob DOIT être `apres.autorites`. Un appareil resté hors ligne pendant N
  transitions les rejoue ainsi sans historique git.
- **Signature** : une autorité de l'état AVANT, dans la portée du `type`, jamais une autorité de l'état APRÈS :
  une transition ne peut pas s'auto-autoriser. Espace `coffre-transition` pour une autorité de portée `*`,
  `coffre-secours` pour une autorité de portée limitée. Taille ≤ 16 Kio (autorités comprises).
- Le registre produit par une transition (`apres.registre`) DOIT porter `version` = celle d'`avant` + 1 et
  `precedent` = SHA-256 des octets de l'`avant`.

Le format 1 ci-dessus est celui de la phase P3 ; la transition ÉCRITE aujourd'hui est de format 2 (§ 12 : `avant` et
`apres` portent en plus `site`). Un lecteur lit les deux ; le format 1 ne sert plus que de jeu de test.

### 11.5 Épingles format 2

```json
{"format":2,"blobs":{…les cinq chemins V1…,"cles/autorites.json":"<sha>","cles/registre.json":"<sha>"},
 "transition":4,"empreinte_transition":"<sha256 hex des octets de la transition 4>"}
```

`CHEMINS_V1` (§ 3) est inchangé ; `CHEMINS_V2` = V1 + `cles/autorites.json` + `cles/registre.json`. `transition` : 0 et
`empreinte_transition` : `null` tant qu'aucune transition n'a été adoptée. Un lecteur accepte les formats 1, 2 et 3
(le format 3, § 12.2, ajoute `cles/site.age`). L'adoption n'écrit plus que le format 3 ; des épingles de format 2 déjà
posées restent lues, mais n'avancent plus (aucune migration : la chaîne de format 2 se refonde, § 12.2).
Deux alarmes BLOQUANTES s'ajoutent à `recul` et `epingle` : `recul-transition` (le dépôt présente un `n` plus petit
que l'épingle) et `bifurcation` (une transition `n` d'empreinte différente de celle déjà adoptée). L'épingle
naît par la seule voie `adopter(ancre, chaîne)` (§ 11.6) ; ensuite elle n'avance que par une transition vérifiée.

### 11.6 Cohérence, ancre, code

- **Cohérence (I9)**, vérifiée par chaque appareil sur l'état courant à chaque avance :
  `destinataires(m) = {age des appareils actifs ayant lire:m} ∪ {clé de coffre perso}` pour `m` ∈ {perso, infra, serveur}.
  Un écart fait REFUSER l'avance. `cles/site.age` (§ 12.1) suit la liste perso : s'il existe, ses stanzas sont celles de
  `perso/.age-recipients`, et il change dans la même transition que cette liste, ni avant ni après.
- **Ancre** : `A = base32(SHA-256("coffre/v1/ancre" ‖ octets de cles/autorites.json))[0:20]` (100 bits). Obtenue HORS BANDE
  depuis Coffre.app (jamais fournie par le guichet du serveur, qui est ce que le modèle de menace dit compromis).
  L'appareil neuf REFUSE d'adopter toute autre liste d'autorités ; sans ancre, `demander-acces` s'arrête avant tout dépôt.
- **Code de comparaison** : `C = base32(SHA-256("coffre/v1/code" ‖ ssh ‖ age ‖ nonce ‖ SHA-256(octets de autorites.json reçus)))[0:8]`
  (40 bits) ; `ssh`, `age`, `nonce` sont les chaînes ASCII de la demande, SHA-256 y est le condensat BRUT (32 octets).
  Calculé indépendamment par l'appareil (avec les autorités qu'il a reçues) et par Coffre.app (avec les siennes) : un
  écart d'autorités fait un écart de code. C'est une aide contre la confusion entre demandes simultanées, PAS une ancre.
  Les trois champs sont de forme fermée (`ssh` § 11.1, `age` § 11.3, `nonce` § 11.7) : leur concaténation est
  donc sans ambiguïté, et le code refuse toute entrée qui s'en écarte.
- **base32** : alphabet de Crockford `0123456789ABCDEFGHJKMNPQRSTVWXYZ`, majuscules, sans remplissage, sur le condensat
  (bits de poids fort d'abord), tronqué au nombre de caractères voulu. Affichage par groupes de 4 séparés par `-` ; la
  saisie ignore la casse, les espaces et les `-`, et lit `O` comme `0`, `I` et `L` comme `1`.

### 11.7 Demande d'accès

Document JSON (clés fermées) `{"format":1,"nom":…,"ssh":…,"age":…,"capacites_demandees":[…],"nonce":"<32 hex minuscules>"}`,
signé en SSHSIG (`coffre-demande`) par la clé `ssh` qu'il propose : preuve de possession de la clé, rien d'autre. `nonce` :
16 octets aléatoires. Le transport et les limites (taille, plafond, débit, expiration à 15 min mesurée par l'HÔTE) sont à
`docs/API.md` § 7.4. Une demande ne vaut JAMAIS approbation : l'approbation est une transition (§ 11.4).

## 12. `cles/site.age` : le perso pour un appareil sans enclave (chantier « tout pour tout appareil autorisé »)

Décision de conception : un appareil approuvé reçoit TOUTES les capacités, perso comprise ; il n'y a qu'un seul coffre.
Lire le perso exige `k_site` (identifiant et sceau, § 4.1 et § 6) : sans lui, lire serait lire sans vérifier. `k_site`
n'existait que dans `cles/perso.age`, ouvert par l'enclave du Mac ou la clé papier. Ce paragraphe le met à la portée d'un
appareil par un fichier de clés neuf, sans donner à cet appareil la clé de coffre perso (qui ouvre les trois magasins et
sert au secours).

### 12.1 Le fichier

`cles/site.age` : clair JSON UTF-8 `{"format":1,"k_site":"<base64 canonique de 32 octets>"}` (clés fermées, même
validation de `k_site` que `cles/perso.age`), chiffré pour EXACTEMENT les destinataires de `perso/.age-recipients`.
Il suit cette liste comme `cles/secret.age` suit `infra/.age-recipients` : à chaque changement de la liste perso, il est
ré-enveloppé vers la nouvelle liste (`k_site` inchangé : jamais tourné). Le service ne déchiffre rien : il ne vérifie
que les stanzas (nombre et types, API § 2).

Présence CONDITIONNELLE : il n'entre pas dans les cinq fichiers V1 (un dépôt d'avant la cérémonie reste valide) ; la
fondation de la chaîne le pose ; une fois posé il ne disparaît plus (aucune voie ne retire un fichier de clés).

### 12.2 Épingles format 3

```json
{"format":3,"blobs":{…les sept chemins du format 2…,"cles/site.age":"<sha>"},
 "transition":4,"empreinte_transition":"<sha256 hex des octets de la transition 4>"}
```

`CHEMINS_V3` = `CHEMINS_V2` + `cles/site.age`. Le numéro porte une propriété de sécurité : **format ≥ 3 ⇒ `site.age` est
épinglé ET obligatoire**. Réutiliser le numéro 2 ferait lire `site.age` comme « absent, donc facultatif » par un lecteur
ancien, et ouvrirait un déclassement. Un lecteur accepte les formats 1, 2 et 3 ; seul le 3 est écrit, seul le 3 avance
par une chaîne. Les formats 1 et 2 ne reçoivent JAMAIS de migration : un appareil de format 2 reste lisible mais n'avance
plus, et `adopter` REFUSE (a) de remplacer des épingles de format 2 ou 3, (b) une chaîne dont la tête n'épingle pas
`cles/site.age`. Le chemin de production est UNE cérémonie : épingles format 1 → 3, transition 1 de format 2 qui pose
`site.age`. Un client d'avant ce chapitre ne compte que les chemins qu'il a épinglés : `site.age` lui est invisible, une
liste de destinataires qui change lève l'alarme `epingle` (écritures REFUSÉES, § 3), et des épingles de format 3 sont
refusées « format inconnu » : un client ancien ne peut qu'être refusé ou lire ce qu'il vérifie, jamais lire faux.

### 12.3 Transition format 2

Même forme que le § 11.4, avec `"format":2` et une clé de plus, `site`, dans `avant` ET dans `apres` : l'empreinte de
blob de `cles/site.age`, ou `null` quand il n'existe pas dans cet état. Les clés restent FERMÉES et la forme dépend du
format : un lecteur de format 1 refuse la clé `site`, un lecteur de format 2 refuse son absence. Les transitions de
format 1 restent lisibles (`site` y vaut toujours `null`) pour les jeux de test ; une telle transition ne fait pas avancer
un état qui a un `site` (son `avant` n'est pas celui adopté).

Règles de `site`, jouées par chaque appareil à chaque avance, en plus de celles du § 11.4 :
1. `site` ne repasse JAMAIS à `null` ;
2. `site` ne passe de `null` à une empreinte qu'à la transition de FONDATION (`avant.autorites` est `null`) ;
3. `site` change SI ET SEULEMENT SI `perso/.age-recipients` change (la liste est son jeu de destinataires).

### 12.4 Capacités

La garde de registre est complétée : `lire:serveur` exige `lire:infra` (le serveur se lit par le cache d'infra, avec
`k_secret`, § 2). I9 (§ 11.6) est INCHANGÉE : elle fixe la liste perso, `site.age` en dérive. Aucune capacité n'est
ajoutée au registre ; le jeu complet est un défaut de l'approbation, pas une règle de format.

### 12.5 La porte appareil

Un appareil approuvé SANS enclave lit et écrit le perso par `cles/site.age`. Les portes perso d'une commande, dans cet
ordre, SANS repli de l'une sur l'autre : (1) la session de Coffre.app si le processus en a reçu une ; (2) l'enclave, si
son fichier d'identité EXISTE (échouer ne fait pas passer à la suivante) ; (3) l'appareil, sinon. La porte 3, chaque
étape un refus nommé (code 8) :

1. les épingles sont de format 3 (sinon « aucune porte perso sur cet appareil » : l'état d'un appareil que la cérémonie
   n'a pas atteint) ;
2. l'identité de l'appareil (sa clé fichier, lue en mémoire pour la commande, jamais réécrite ni affichée) figure dans
   `perso/.age-recipients` ÉPINGLÉ ;
3. `cles/site.age`, lu PAR SON ÉPINGLE (jamais au chemin : un serveur qui le remplace n'est pas lu), s'ouvre avec cette
   identité, et son clair a la forme du § 12.1 ;
4. TÉMOIN : une entrée perso déjà commitée doit se vérifier (id et sceau) avec les clés dérivées de ce `k_site`. Sans lui,
   un fichier qui porterait un autre `k_site` ferait écrire des identités sous un id et un sceau faux.

L'identité rendue aux commandes est celle de l'APPAREIL, destinataire des entrées perso (I9) : l'appareil ne tient JAMAIS
la clé de coffre perso, seulement `k_site`. **Fenêtre T → R** : entre la transition qui ajoute l'appareil (T) et le
rechiffrement des magasins (R), ses entrées perso ne sont pas encore chiffrées pour lui ; le témoin le dit en toutes
lettres (« rechiffrement du perso pas encore fait pour cet appareil ») au lieu d'une alarme d'intégrité.

### 12.6 Fondation, essai de restauration, révocation

- **Fondation** (`coffre appareils fonder --plan`, API § 7.6) : la transition 1 (format 2, `avant.autorites` = `null`) pose
  `cles/autorites.json`, `cles/registre.json` (version 1) ET `cles/site.age`, chiffré pour la liste perso de l'état d'APRÈS
  (celle que le registre produit), avec le `k_site` de `cles/perso.age`. Les épingles passent de 1 à 3 par `adopter`, avec
  l'ancre calculée sur les autorités du plan, jamais lue au dépôt.
- **Essai de restauration (T12, `docs/secours.md` § 2)** : la clé papier ouvre `cles/perso.age` ; si `cles/site.age` existe à
  la tête, il DOIT s'ouvrir par la clé de coffre perso que la clé papier vient de rendre ET porter le même `k_site`. Un
  `site.age` d'un autre `k_site` ne se voit que là : le Mac passe par `perso.age`, seul un appareil sans enclave lirait
  sous des ids et des sceaux faux.
- **Révocation sans rotation** : `k_site` et `k_secret` ne sont JAMAIS tournés (rotation = ré-identifier et resceller toutes
  les entrées perso, hors de ce chapitre). Un appareil révoqué n'ouvre plus la tête (ses fichiers de clés sont ré-enveloppés
  sans lui) mais a pu COPIER ces deux clés tant qu'il était inscrit : la révocation ferme la porte, elle ne rend pas la clé.
  La CLI le dit à la révocation (`k_site` si l'appareil avait `lire:perso`, `k_secret` s'il avait `lire:infra`).
