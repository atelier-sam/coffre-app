# Coffre — session perso et application Mac, version 1 (normatif)

L'utilisateur n'a pas de Touch ID : chaque déballage de `cles/perso.age` par l'enclave lui fait taper le mot
de passe du Mac. En phase 1, UNE invite par commande perso : c'est supportable au terminal, pas
pour une fenêtre qui relit la liste à chaque retour au premier plan, ni pour une extension qui
enregistre une connexion à chaque site. La session règle ça : un mot de passe, puis la clé perso
reste ouverte dans UN processus, pour une durée bornée.

## 0. Invariants

1. **La session vit dans Coffre.app, et nulle part ailleurs.** Aucun démon, aucune socket
   qu'un processus quelconque de l'utilisateur pourrait interroger. Les agents (sessions Claude,
   scripts) tournent sous le même compte que l'utilisateur : une session servie à « tout processus de
   l'utilisateur » leur donnerait le coffre perso EN SILENCE pendant toute sa durée. C'est
   exactement ce que la phase 1 empêche (chaque lecture perso passe par une invite que l'utilisateur voit).
2. **La CLI n'est PAS cliente de la session.** `/usr/bin/python3` lancé par l'utilisateur et
   `/usr/bin/python3` lancé par un agent sont indiscernables. `coffre` au terminal garde son invite
   par commande. Seul un processus que l'app lance ELLE-MÊME reçoit la clé (§ 2).
3. **La clé ouverte ne touche jamais** un argument de commande, une variable d'environnement, un
   fichier, stdout ou stderr, un journal. Elle passe par un tube anonyme, et seulement par lui.
4. **Sur l'appareil de l'autorité, l'enclave reste la seule porte.** La session ne crée aucun
   nouveau moyen d'obtenir la clé : `session ouvrir` déballe par l'enclave, avec l'invite, comme
   toute commande perso. (Un appareil APPROUVÉ sans enclave a, lui, la porte appareil de
   FORMAT § 12 : `cles/site.age`, ouvert par sa clé fichier ; elle ne donne que `k_site`, jamais la
   clé de coffre perso, et ne sert jamais une session — `session ouvrir` n'en a pas besoin, il
   exige l'enclave.) Les portes s'essaient dans cet ordre, SANS repli de l'une sur l'autre :
   session, puis enclave (si son fichier d'identité existe), puis appareil. Une enclave qui existe
   et échoue (mot de passe refusé) n'est JAMAIS remplacée par la porte appareil.
5. **Rien n'est déduit en silence.** Une session dont la clé ne correspond plus au coffre (clé
   tournée) est refusée par un code dédié (9), jamais « réessayée » par l'enclave NI par la porte
   appareil derrière le dos de l'appelant.

## 1. Le matériau de session

Le clair VÉRIFIÉ de `cles/perso.age` (FORMAT § 2), accompagné de l'épingle d'où il vient :

```json
{"format":1,"epingle":"<empreinte git de cles/perso.age, 40 hex>","cle_coffre_perso":"AGE-SECRET-KEY-1…","k_site":"<base64 de 32 octets>"}
```

Une seule ligne, terminée par `\n`, au plus 8 192 octets. Clés FERMÉES : une clé en plus ou en
moins est refusée.

## 2. La CLI

### 2.1 `coffre session ouvrir --vers-fd N`

1. `N` ≥ 3, ouvert, et un TUBE ou une socket (`fstat` : `S_ISFIFO` ou `S_ISSOCK`). Sinon code 2,
   AVANT toute invite. Un fichier ordinaire est refusé en le disant : la clé y serait sur disque.
   Un terminal aussi : elle s'afficherait.
2. Synchronise comme une lecture (fetch borné), vérifie l'épingle de `cles/perso.age`.
3. Déballe par l'enclave. Sur stderr, AVANT l'invite (R18) :
   `lecture perso demandée : ouverture de session, par <parent> (pid P)`.
4. Écrit le matériau (§ 1) sur `N`, puis ferme `N`. Un échec d'écriture (l'appelant a fermé son
   bout) ⇒ code 2, et la clé déballée est oubliée.
5. stdout : `{"ouverte":true,"epingle":"<12 premiers hex>"}`. Code 0.

### 2.2 Option globale `--cles-perso-fd N`

Acceptée devant n'importe quelle commande (`coffre --cles-perso-fd 3 logins --target perso`), sauf
`session` (code 2) : `session ouvrir` déballe TOUJOURS par l'enclave (invariant 4). Une session
passée devant elle n'y servirait à rien, et ne doit jamais pouvoir en rouvrir une — ce serait
se prolonger sans le mot de passe de l'utilisateur ni la durée maximale.
Avant la commande :

1. Même contrôle du descripteur qu'en 2.1.1 (code 2).
2. Lecture jusqu'à la fin, 8 192 octets au plus (au-delà : code 2), puis fermeture de `N`.
3. Forme du § 1 (code 2 si elle n'y est pas).
4. `epingle` ≠ épingle actuelle de `cles/perso.age` ⇒ **code 9** (session périmée : la clé perso a
   changé depuis l'ouverture ; rouvrir).
5. La clé publique de `cle_coffre_perso` (dérivée par `age-keygen -y`, la clé passée sur stdin)
   n'est pas dans `perso/.age-recipients` épinglé ⇒ **code 8** (cette clé n'ouvre pas ce coffre).
5 bis. `k_site` : la première entrée perso de l'arbre (ordre des chemins) est déchiffrée par la clé
   reçue, et son id et son sceau sont vérifiés par les clés dérivées du `k_site` reçu ; échec ⇒
   **code 8** (« ce k_site ne scelle pas les entrées de ce coffre »), rien n'est envoyé, et AUCUNE
   alarme d'intégrité n'est levée : c'est la session qui est fausse, pas le coffre. Magasin perso
   vide : rien à comparer, la garde se tait.
6. Le contexte est alors chargé avec ces clés : `cles_perso()` ne passe plus par l'enclave. La
   notice R18 devient `lecture perso par session : <objet>, par <parent> (pid P)`, sans invite.

Tout le reste est inchangé : chaîne, sceau, anti-rejeu, épingles, écritures, codes. Un `k_site`
faux ne peut rien écrire, pas même une identité NEUVE (étape 5 bis) ; avant cette étape, seule la
relecture d'une entrée existante l'attrapait, et une création partait sous un id et un sceau faux.

### 2.3 Code de sortie ajouté (API § 4)

| Code | Sens |
|---|---|
| 9 | session périmée : `epingle` ne désigne plus `cles/perso.age` — rouvrir la session |

## 3. Coffre.app

- Paquet `Coffre.app`, identifiant `com.atelier-sam.coffre`, signé Developer ID
  (`YU42B35YS4`), runtime renforcé, SANS `get-task-allow` : un autre processus de l'utilisateur
  ne peut pas lire sa mémoire. Pas de restauration d'état de fenêtre.
- **CLI embarquée** : `Contents/Resources/coffre/{cli,lib}` du MÊME commit que l'app, scellés par
  la signature. Avant chaque `session ouvrir`, l'app vérifie sa propre signature (statique,
  stricte, code imbriqué compris) et refuse de s'ouvrir si elle a été modifiée. Le fichier
  installé par `installer` n'est jamais celui à qui l'app confie la clé.
- **Lancer la CLI** : `/usr/bin/python3 -I <paquet>/Contents/Resources/coffre/cli/coffre
  --cles-perso-fd 3 …`, environnement minimal (`HOME`, `PATH=/usr/bin:/bin`, `LANG`), tout
  descripteur fermé sauf 0, 1, 2 et le bout lecture du tube en 3. L'app écrit le matériau, ferme
  son bout, lit stdout et stderr.
- **En mémoire** : le matériau dans un tampon verrouillé (`mlock`), effacé (`memset_s`) au
  verrouillage. Jamais converti en `String`, jamais journalisé.
- **Verrouillage** (réglages visibles dans l'app, défauts entre parenthèses) : durée maximale
  (8 h ; « Jamais » possible), mise en veille (oui), écran verrouillé (oui), fermeture de session macOS et fin de l'app
  (toujours), bouton « Verrouiller » (toujours), code 9 reçu de la CLI (toujours). Une veille ou un écran
  verrouillé qui ne ferme pas le coffre compte comme une ABSENCE : les sites approuvés dans Chrome
  redemandent Touch ID.
- **Presse-papiers** : une valeur copiée est marquée `org.nspasteboard.ConcealedType` (les
  gestionnaires d'historique l'ignorent) et effacée après 45 s si elle n'a pas changé.
- **Pas d'export en masse.** L'app montre une valeur à la demande, une à la fois.

## 4. Relais Chrome

L'extension de capture parle à un hôte natif SIGNÉ (`com.atelier-sam.coffre.hote-natif`, binaire Swift
dans `Coffre.app/Contents/Helpers/coffre-hote-natif`, runtime renforcé, sans droits), qui relaie à l'app
par `<COFFRE_ETAT>/app.sock` (défaut `~/Library/Application Support/Coffre/app.sock` ; dossier 0700,
ramené à 0700 comme le fait la CLI ; socket 0600). Protocole de la messagerie native de Chrome dans les
deux sens : longueur sur 4 octets d'ordre natif + JSON UTF-8, 1 000 000 d'octets au plus ; un message
par lancement de l'hôte. Formes de réponse : celles de l'hôte Python (`ok`, `error`, `results`,
`message`, `dashboard`), tenues par un banc de parité ; la cible `pro` est refusée, comme lui.

**L'app** n'accepte un pair qu'après, dans cet ordre et AVANT d'en lire un octet : même uid
(`getpeereid`) ; jeton d'audit (`LOCAL_PEERTOKEN`) désignant un code valide
(`SecCodeCopyGuestWithAttributes` + `SecCodeCheckValidity`) qui satisfait
`anchor apple generic and certificate leaf[subject.OU] = "YU42B35YS4" and identifier
"com.atelier-sam.coffre.hote-natif"` ; et dont le chemin est l'hôte de SON paquet
(`Contents/Helpers/coffre-hote-natif`). Un pair refusé voit sa connexion fermée sans lecture ni
réponse. Un `python3` ne satisfait jamais l'exigence : un agent ne passe pas par là (banc réel).

**L'hôte**, de son côté :

1. ne relaie que si l'origine que Chrome lui passe est l'extension de capture ET si son PARENT est
   Chrome stable signé par Google (`identifier "com.google.Chrome"`, équipe `EQHXZ8M8AV`), lancé sans
   `--user-data-dir`, `--load-extension`, `--remote-debugging-port|pipe` (un autre profil pourrait
   charger une extension du même identifiant : sa clé publique est dans son manifest.json). Sans ce
   contrôle, la vérification du pair ne prouverait rien : n'importe quel processus de l'utilisateur
   peut lancer l'hôte signé lui-même et écrire une requête sur son entrée ;
2. vérifie le SERVEUR avant d'écrire un octet (même uid, même mécanisme, exigence de
   `com.atelier-sam.coffre`, chemin = le paquet qui le contient) : un processus qui tiendrait la socket
   à la place de l'app ne reçoit rien, surtout pas un mot de passe ;
3. app non lancée : lance SON paquet par son chemin (`open -g <paquet>`) et attend la socket 10 s au plus.

Seule exception, sans parent Chrome : `epreuve-pair`, à laquelle l'app répond « pair accepté » sans rien
servir ; l'hôte ne lance pas l'app pour elle. Elle existe pour l'épreuve de `app/construire.sh` (vrai
hôte signé accepté, même binaire re-signé ad hoc au même chemin refusé, socket tenue par un `python3` :
zéro octet reçu).

App verrouillée ⇒ la fenêtre vient devant, sur le coffre Privé et son « Déverrouiller », avec « Chrome
attend … » ; la requête attend 60 s au plus, puis est refusée en le disant (« Coffre verrouillé :
déverrouille-le dans l'application puis réessaie »). Chrome ne déclenche jamais l'invite du Mac : c'est
l'utilisateur qui clique. Journaux (journal unifié, sous-système `com.atelier-sam.coffre`) : l'action, des
tailles, des codes, des motifs de signature — jamais un corps de message (banc à témoins).

Ce que l'extension fait d'un refus (lu dans `content.js`) : la bannière affiche
« ✗ » et le motif, « Enregistrer » redevient cliquable pour réessayer. **Elle ne perd plus JAMAIS la
capture.** Avant ce correctif, deux cas l'oubliaient en silence : l'utilisateur qui déverrouille tard (l'attente
de 60 s pouvait dépasser la bannière, fermée au bout de 90 s — la réponse arrivait à une bannière
fermée, sans rien dire) et une page qui navigue juste après la soumission (cas NORMAL d'une connexion
ou d'une inscription) — le mot de passe vivait dans une fermeture JS de `content.js`, détruite par la
navigation. La capture (mot de passe compris) part désormais du script de contenu DÈS la soumission
vers le service d'arrière-plan (`background.js`), qui la garde dans `chrome.storage.session` (mémoire,
jamais sur disque, survit à un redémarrage du service worker, vidée à la fermeture du navigateur), au
niveau d'accès PAR DÉFAUT (« contextes de confiance » — le script de contenu ne peut structurellement
PAS la relire ensuite). La bannière, elle, ne reçoit qu'un ID, un site et un identifiant. Elle se
repropose au chargement suivant d'une page du MÊME ONGLET ou de la MÊME ORIGINE, tant qu'elle n'est ni
enregistrée avec succès, ni refusée explicitement (« Ignorer ») — la minuterie de 90 s ne fait plus que
replier la bannière à l'écran, jamais oublier la capture. Un badge sur l'icône de l'extension
(`chrome.action.setBadgeText`) dit le nombre de captures en attente ; au-delà de 20, la plus ancienne
est retirée et c'est DIT (jamais en silence) dans le popup (notice acquittée à la main par l'utilisateur).

Ce que le relais ne protège pas, dit :

- **Le relais Chrome** ne distingue pas l'utilisateur d'un agent qui PILOTE le Chrome de l'utilisateur (extension de
  pilotage, clavier et souris) : pour lui, c'est l'extension. Session ouverte, un tel agent peut
  toujours chercher des métadonnées et CRÉER une entrée sans invite (rien n'existait à perdre). **Un
  REMPLACEMENT, lui, ne passe plus sans confirmation** (task #9, 2026-10-05) : `ServiceRelais`
  (`CoffreNoyau`) cherche par `site-find`, AVANT d'écrire, une entrée qui couvre déjà le même site et
  le même identifiant (approché : host « à la façon de la CLI », jamais une règle de canonicalisation
  jumelle de la sienne) ; trouvée, une alerte dans Coffre.app nomme le site et l'identifiant (jamais
  une valeur) et attend AU PLUS 60 s une confirmation de l'utilisateur — refusée ou expirée, rien n'est écrit, et
  la réponse à l'extension le dit (« remplacement refusé/expiré », distinct de « ajouté » et « remplacé
  (confirmé) »). En phase 1 (avant même ce relais), chaque enregistrement demandait le mot de passe du
  Mac.
- **La clé Developer ID est utilisable par `codesign` sans invite** (mesuré le 2026-09-28 :
  `app/construire.sh`, lancé par un agent, a signé l'hôte et l'app sans que l'utilisateur intervienne) : un
  processus de l'utilisateur peut donc signer un binaire qui satisfait les exigences. L'épinglage par chemin (dans les deux sens) oblige en plus à écrire DANS
  `/Applications/Coffre.app` — qui appartient à l'utilisateur, donc à ses agents. Ce qui fermerait cela :
  une clé de signature derrière une confirmation (réglage du trousseau), décision de l'utilisateur.
- Le parent de l'hôte est désigné par son pid : la course du pid recyclé est fermée par une relecture de
  `getppid` après le contrôle (un parent mort fait passer l'hôte sous launchd).

## 5. Ce que la session ne protège pas, dit

- Un processus de l'utilisateur peut toujours DEMANDER un déballage (lancer `coffre session
  ouvrir`, ou `age` avec `enclave.identite`) : l'invite s'affiche, et c'est l'utilisateur qui dit oui ou
  non. La notice R18 nomme le demandeur ; l'invite macOS, elle, ne le nomme pas.
- Pendant une session, la clé est dans la mémoire de l'app et, le temps d'une commande, dans
  celle du `python3` qu'elle a lancé. Ce `python3` n'est PAS renforcé (mesuré le 2026-09-28) :
  `/usr/bin/python3` est un relais `xcrun` vers le `python3.9` de Xcode, signé par Apple
  (`com.apple.python3`, équipe 59GAB85EFG) avec `flags=0x0`. Ce qui borne le risque : mode
  développeur désactivé et SIP actif, donc s'attacher à ce processus pour lire sa mémoire exige
  une autorisation d'administrateur, qu'aucun agent n'a sans l'utilisateur. Le relais ajoute aussi à
  l'environnement de l'enfant `CPATH`, `LIBRARY_PATH`, `MANPATH`, `SDKROOT` et
  `__CF_USER_TEXT_ENCODING` (aucun secret, énumérés par les bancs de l'app).
