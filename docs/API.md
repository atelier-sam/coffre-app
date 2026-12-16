# Coffre — API du service et transport, version 1 (normatif)

Contrat entre le service (`service/`, agent A), le déploiement (`deploy/`, agent A) et la CLI
(`cli/`, agent B). Le format des entrées est dans `FORMAT.md`.

## 1. Transport (phase 1)

`serveur.json` (dossier d'état, mode 600) dit où vit le coffre ; sans lui ni `COFFRE_HOTE`, rien n'est appelé :
`{"format":1,"mode":"seul"}` ou `{"format":1,"mode":"client","hote":"<compte@hôte>"}`. En mode **seul**, la même ligne `api`
va à `cli/coffre_cli/portier_local.py`, qui appelle le moteur sur `<état>/serveur/`, avec les mêmes codes de sortie.
Le reste de cette section décrit le mode **client**.

Aucun port publié. Le service écoute sur un **socket Unix** ; le Mac ne parle qu'à `/usr/bin/ssh`.

```
Mac : /usr/bin/ssh -i ~/.ssh/coffre-<appareil> -o IdentitiesOnly=yes -o BatchMode=yes \
                   -o ControlMaster=auto -o ControlPersist=60 \
                   -o ControlPath=<état>/cm-<empreinte hôte+clé, 16 hex> <hôte> <commande>

Sur le serveur, authorized_keys de root (persisté sous /boot/config/ssh/root/) :
  restrict,command="bash /boot/config/coffre/portier <appareil>" ssh-ed25519 AAAA… coffre-<appareil>

⚠ `bash` est OBLIGATOIRE : `/boot` est un vfat monté `fmask=0177` (mesuré le 2026-09-27), aucun
fichier n'y porte le bit d'exécution.
```

Le `ControlPath` nomme l'hôte ET l'identité (revue AVAL R18) : un socket de multiplexage est une session DÉJÀ
authentifiée, et qui s'y branche écrit sous l'identité de celui qui l'a ouverte. Le nom est `cm-` + 16 hexadécimaux : UNE
empreinte de l'hôte et de l'identité liés (type et blob de la clé PUBLIQUE voisine `<COFFRE_SSH_CLE>.pub`, commentaire
ignoré ; sans `.pub` lisible, le chemin de la clé privée). Deux clés locales ne partagent donc jamais de connexion, une même
clé garde la sienne, et le nom (19 octets) reste plus court qu'avant R18.

Un socket unix tient dans 104 octets (NUL compris, macOS) et ssh ajoute 17 octets de suffixe temporaire au `ControlPath`
(revue AVAL 2, N6) : le chemin COMPLET est contrôlé avant tout lancement de ssh. Un `COFFRE_SSH_CONTROLE` trop long est
REFUSÉ (code 2, la longueur de dossier permise est dite, rien n'est envoyé) ; il n'y a pas de repli silencieux sans
multiplexage. Le dossier par défaut (`~/.ssh`) tient toujours.

Le **portier** (`deploy/portier`, bash) lit `SSH_ORIGINAL_COMMAND` et n'admet que :

| Commande | Effet |
|---|---|
| `git-upload-pack '/coffre/depot.git'` | `git -c safe.directory=<dépôt> upload-pack <dépôt>` (lecture seule). Ce chemin EXACT est le seul admis ; il ne sert pas à localiser le dépôt (le portier sert LE dépôt). Seulement pour un appareil ACTIF de `config/appareils.json` (absent, inactif, fichier illisible ⇒ 77) : upload-pack ne passe pas par le service, c'est ici qu'un appareil retiré perd la lecture |
| `api <MÉTHODE> <route>` | relaie l'entrée standard (JSON, ≤ 16 Mio) vers le socket, avec l'en-tête `X-Coffre-Appareil: <appareil>` posé PAR LE PORTIER |

Tout le reste — `git-receive-pack`, un autre chemin, une autre commande, une route hors liste — est
refusé : message sur stderr, code de sortie **77**. Le client ne peut jamais choisir son appareil.

Sortie de `api` sur stdout : UNE ligne JSON `{"statut": <code HTTP>, "corps": <JSON>}`. Code de
sortie du portier : 0 si le relais a abouti (quel que soit le code HTTP), 75 si le socket est
injoignable (RIEN n'est parti), **76 si la requête est partie et que la réponse manque** (issue
inconnue : la CLI le lit comme son code 5, jamais comme 3), 77 si la commande est refusée.

Méthodes et routes admises par le portier : `GET /v1/etat`, `GET /v1/journal`,
`PUT /v1/entrees/<magasin>/<id>`, `DELETE /v1/entrees/<magasin>/<id>`, `POST /v1/lots`. `/sante`
n'est PAS relayée (elle sert la sonde du conteneur).

## 2. Service

FastAPI, uvicorn `--uds <socket>`, **un seul worker**, processus non root, AUCUNE clé de
déchiffrement. Identité : l'en-tête `X-Coffre-Appareil`, qui doit figurer dans
`config/appareils.json` (`{"appareils": {"mac-mini": {"actif": true}}}`) — sinon **403**.
Le socket n'est accessible qu'au portier (root) et au processus du service.

### Routes

- `GET /sante` → `200 {"ok": true}` — rien d'autre (pas de tête, pas de compte).
- `GET /v1/etat` → `200 {"tete": "<sha commit>", "compte": {"perso": n, "infra": n, "serveur": n}}`.
- `PUT /v1/entrees/{magasin}/{id}` — corps :
  ```json
  {"age_b64": "<fichier age complet, base64>",
   "version_attendue": "<sha blob actuel>" | "absent",
   "destinataires_version": "<sha blob du .age-recipients du magasin>"}
  ```
  → `201 {"version": "<sha blob>", "commit": "<sha>"}` (création) ou `200` (nouvelle version).
- `DELETE /v1/entrees/{magasin}/{id}` — corps `{"version_attendue": "<sha blob>"}` → `200 {"commit": "<sha>"}`.
- `POST /v1/lots` — corps `{"operations": [ {"op": "put"|"delete", "magasin", "id", "age_b64"?, "version_attendue", "destinataires_version"?}, … ]}`
  → `200 {"commit": "<sha>", "versions": {"<magasin>/<id>": "<sha blob>" | null}}`.
- `GET /v1/journal?depuis=<ISO8601>` → `200 {"evenements": [...]}` (§ 5).

### Corps d'erreur (servis par la construction du 2026-09-27)

| Cas | Corps |
|---|---|
| 403 | `{"erreur":"appareil_refuse"}` |
| 413 | `{"erreur":"trop_grand"}` |
| 404 / 405 | `{"erreur":"route_inconnue"}` / `{"erreur":"methode_non_admise"}` |
| 500 | `{"erreur":<code>}` : `verrou_indisponible`, `reference_concurrente`, `destinataires_illisibles`, `etat_invalide`, `arbre_incoherent`, `git`, `configuration_appareils`, `interne` |
| `age_invalide` | porte aussi `detail` — un client ne lit que `erreur` |

Ordre des contrôles : forme (400) → taille (413) → lot (400) → destinataires (409) → en-tête age
(400) → version (409) → magasin (409). Une opération `delete` n'admet que `{op, magasin, id,
version_attendue}` ; toute clé en trop est refusée, partout.

Précisions mesurées contre le service réel (banc de parité de la CLI, 2026-09-28), lues dans
`service/coffre_service/regles.py` :
- le base64 de `age_b64` se contrôle à l'étape FORME : illisible ou non canonique ⇒ 400
  `age_invalide` (`detail` « age_b64 : … »), AVANT la taille, le lot et les destinataires ; une
  chaîne plus longue que la borne ⇒ 413 avant tout décodage ;
- dans un lot, les étapes 1 à 3 portent sur le lot entier ; les étapes 4 à 7 (destinataires, en-tête
  age, version, magasin) se jouent OPÉRATION PAR OPÉRATION dans l'ordre des index : la première
  opération fautive répond, même si une opération suivante échouerait à une étape « antérieure » ;
- `destinataires_perimes.actuel` vaut `"absent"` quand le magasin n'a pas encore de
  `.age-recipients` (avant la cérémonie) ;
- `lot_invalide` / `doublon` : `operation` désigne la SECONDE occurrence de l'`id`. `DELETE` avec `absent` ⇒ 400 ; entrée
inexistante ⇒ 409 `version_actuelle: "absent"`. Réécrire EXACTEMENT les mêmes octets ⇒ 200 sans
nouveau commit (`commit` = la tête). `/v1/etat` avant la cérémonie ⇒ `tete: null`. `GET /v1/journal`
exige `depuis` (`Z`, ou `+` encodé `%2B`). Lot : au-delà de 16 Mio ⇒ `lot_invalide` / `trop_grand` ;
autres `detail` : `vide`, `trop_d_operations`, `doublon` (+ `operation`).

**Aucune stanza de « graisse »** : `rage`/`pyrage` en ajoutent une au hasard (~3 % des fichiers) ;
le contrôle strict du nombre de stanzas les refuserait. Les écrivains utilisent `age` (Go) ou une
implémentation qui n'en émet jamais (Swift, JS du coffre).

### Validations (toute écriture)

| Contrôle | Refus |
|---|---|
| `magasin ∈ {perso, infra, serveur}` ; `id ~ ^[0-9a-f]{32}$` | 400 `{"erreur":"requete_invalide"}` |
| `age_b64` = fichier age v1 : 1ʳᵉ ligne `age-encryption.org/v1`, stanzas `-> <type> …`, ligne `--- <mac>` ; le NOMBRE et les TYPES de stanzas correspondent au `.age-recipients` du magasin à la tête (`age1…` ⇒ `X25519`, `age1tag1…` ⇒ `p256tag`) | 400 `{"erreur":"age_invalide"}` |
| taille du fichier ≤ 64 Kio | 413 |
| `destinataires_version` = empreinte actuelle du `.age-recipients` du magasin | 409 `{"erreur":"destinataires_perimes","actuel":"<sha>"}` |
| `version_attendue` = empreinte actuelle du fichier (`absent` s'il n'existe pas) | 409 `{"erreur":"version","version_actuelle":"<sha>"|"absent"}` |
| l'`id` n'existe dans aucun AUTRE magasin (hors lot qui le déplace) | 409 `{"erreur":"magasin","magasin_existant":"<magasin>"}` |
| lot : ≤ 1 000 opérations, ≤ 16 Mio, chaque `magasin/id` au plus UNE fois, et chaque `id` au plus une fois tous magasins confondus, sauf un couple {delete magasin A, put magasin B} du même `id` (déplacement) | 400 `{"erreur":"lot_invalide","detail":…}` |
| chemins hors `perso|infra|serveur/<2>/<id>.age` ; tout autre fichier | refusé par construction (le service n'écrit que ces chemins) |

Un lot est TOUT OU RIEN : une seule opération refusée ⇒ aucun commit, et la réponse nomme
l'opération fautive (`{"erreur":…, "operation": <index>}`).

### Écriture (mécanisme, R7)

Dépôt NU `/mnt/cache/appdata/coffre/depot.git`. Sous `flock` exclusif sur `depot.git/coffre.lock` :
`hash-object -w` des blobs → index TEMPORAIRE (`GIT_INDEX_FILE`) initialisé par `read-tree <ancien>`
→ `update-index --add --cacheinfo` / `--force-remove` → `write-tree` → `commit-tree -p <ancien>` →
`update-ref refs/heads/main <neuf> <ancien>`. Un crash avant `update-ref` ne laisse que des objets
inatteignables. `core.fsync=committed`, `gc.auto=0`, `gc` programmé sous le même verrou. Git
toujours lancé avec un environnement minimal et `-c core.hooksPath=/dev/null`.

### Opération d'administration : les fichiers de clés (cérémonie)

Hors de l'API et du portier : `coffre-service ecrire-cles --appareil <n>` (dans le conteneur, par
`docker exec -i`), seul chemin qui écrit `cles/perso.age`, `cles/secret.age` et les trois
`.age-recipients` (FORMAT § 2-3). Entrée standard, clés FERMÉES :
`{"fichiers": {<chemin>: {"contenu_b64": …, "version_attendue": "<sha blob>" | "absent"}}}`.

| Refus | Code de sortie |
|---|---|
| appareil absent ou inactif dans `appareils.json` ; JSON illisible ; forme ou clé en trop ; chemin hors des cinq (et de `cles/site.age`, plus les chemins du § 7.3) ; `version_attendue` mal formée ; contenu qui n'est ni une liste de destinataires ni un fichier age | 2 (rien n'est lu du dépôt) |
| version actuelle ≠ `version_attendue` (comparaison-échange) ; un des cinq fichiers manquerait après le lot ; `infra/.age-recipients` change sans `cles/secret.age` dans le même lot ; `cles/secret.age` ne correspond pas (nombre et types de stanzas) à `infra/.age-recipients` ; `perso/.age-recipients` change alors que `cles/site.age` existe, sans `cles/site.age` dans le même lot ; `cles/site.age` ne correspond pas à `perso/.age-recipients` | 1 (rien n'est écrit) |

`cles/site.age` (`k_site` pour un appareil sans enclave) est un sixième fichier de clés, de présence CONDITIONNELLE :
un dépôt qui n'en a pas reste valide (la cérémonie le pose), mais une fois posé il n'est JAMAIS retiré (aucune voie
ne supprime un fichier de clés : le service refuse le retrait, l'API ne le désigne pas). Son rechiffrement suit celui
de `perso/.age-recipients`, comme `cles/secret.age` suit `infra/.age-recipients` : mêmes destinataires, même règle de
nombre et de types de stanzas, jamais de déchiffrement par le service.

Réussite : une ligne `{"commit", "versions": {<chemin>: <sha blob>}}`, un commit
`coffre/v1 cles <n> fichier(s)` (n de 1 à 12) et un événement `cles` par fichier au journal.

### Sauvegarde (R9)

`service` expose une commande `coffre-service bundle <chemin>` : sous le verrou, `git bundle create
<chemin> --all` puis `git bundle verify`. Ce n'est PAS un `before_backup` de borgmatic (conteneur
sans docker.sock) : `deploy/crochet-borgmatic` la lance depuis l'hôte à 01:30, avant borgmatic —
cf. `EXPLOITATION.md` (sauvegarde, programmation, surveillance par Uptime Kuma).

## 3. Côté Mac : clone et lecture

- Clone NU : `~/Library/Application Support/Coffre/depot.git`, remote `coffre` =
  `<hôte>:/coffre/depot.git` (le portier ignore le chemin et sert LE dépôt).
- Fetch : `git fetch coffre refs/heads/main:refs/remotes/coffre/main` — **sans `+`** ; un
  non-avance-rapide est refusé par git ⇒ alarme, l'état local est gardé.
- Borne : 2 s par défaut ; à l'échéance SIGTERM, puis SIGKILL 1 s plus tard, au GROUPE de
  processus ; verrous `*.lock` de plus de 60 s supprimés SOUS le verrou d'appareil (`flock`), seul
  chemin qui lance un git écrivain sur le clone. `gc.auto=0` et `maintenance.auto=false` : aucun git
  détaché ne survit à son appel. (Un git lancé À LA MAIN sur le clone n'est pas protégé : ne pas le
  faire.)
- Lecture : UNE résolution de `refs/remotes/coffre/main` par appel, puis `git cat-file` sur
  `<commit>:<chemin>` ; jamais d'arbre de travail.
- Fraîcheur : horodatage du dernier fetch réussi ; au-delà de 24 h, avertissement sur stderr (la
  lecture réussit quand même).
- Clé du magasin perso : déballée par l'enclave, UNE invite par commande ; ou, pour une commande
  lancée par Coffre.app seulement, reçue sur un tube hérité (`--cles-perso-fd N`, docs/SESSION.md
  § 2.2 : épingle comparée ⇒ 9, destinataire vérifié ⇒ 8). Le reste de la lecture est inchangé.
  Un appareil approuvé SANS enclave (conteneur d'agent) ouvre le perso par la PORTE APPAREIL (`docs/FORMAT.md` § 12) :
  `cles/site.age`, lu par son épingle (épingles de format 3 requises), déchiffré par la clé de l'appareil, `k_site` vérifié
  contre une entrée perso réelle (témoin) avant tout usage. Ordre des portes, SANS repli de l'une sur l'autre : session,
  enclave si son fichier d'identité existe, appareil sinon ; aucune porte ⇒ 8. Le serveur MCP ne choisit pas la porte.
- Attribution de toute écriture (`add`, `set`, `site-add`, `rechiffrer`, `cli/coffre_cli/attribution.py` ;
  `delete` depuis la revue AVAL R8) : l'auteur et le motif sont scellés dans la version (`auteur`, `motif`) et rendus par
  `history`. L'utilisateur prouve qu'il est l'utilisateur : session de Coffre.app, `--par-moi` (une invite de l'enclave), ou une
  commande perso qui déballe déjà par l'enclave ; l'auteur est alors la signature du propriétaire (`COFFRE_AUTEUR`, sinon
  l'`auteur` de `<état>/proprietaire.json`, sinon `proprietaire`), le motif facultatif.
  **La porte appareil ne prouve JAMAIS l'utilisateur** (revue AVAL R1) : elle prouve la présence d'un appareil approuvé, pas celle de
  l'utilisateur ; `--par-moi` n'y change rien (refus 2 avant toute lecture), et une commande perso y exige aussi `--auteur`/`--motif`.
  Tout autre écrivain passe `--auteur <nom> --motif <raison>` ; sans eux, refus 2 AVANT de lire l'entrée
  standard et sans invite. Un `--auteur` qui se lirait comme le propriétaire est refusé : il commence par un de ses noms
  réservés, ou son premier mot est un début (3 lettres ou plus) de son prénom. Les noms réservés sont l'UNION du compte du
  système (identifiant, mots du nom complet ; root et un compte sans nom complet n'en apportent aucun), de `<état>/proprietaire.json` et de la signature
  effective (entière et avant `@`), plus « moi », « toi », « me », « proprietaire », « owner ». L'environnement peut en
  ajouter, jamais en retirer. Le fichier, facultatif, est écrit par le propriétaire (mode 600, à lui, schéma fermé) :
  `{"format": 1, "auteur": "alice@mac", "noms": ["alice", "ali"]}` ; défectueux, il refuse toute écriture (2) au lieu
  d'être ignoré. Pour un compte « Alice Martin » avec ce fichier : « alice », « Ali (agent) », « alice@autre », « martin »,
  « toi » sont refusés ; « alicante-sync », « malice », « claude/halo » passent.
  Une suppression (`delete`) ne scelle rien : le commit de suppression porte l'appareil (`docs/FORMAT.md` § 8, message et
  auteur fermés) ; QUI et POURQUOI sont exigés (même règle) et dits sur la sortie d'erreur, la valeur supprimée restant dans
  l'historique git.
  L'écriture d'un agent scelle aussi son LIEU (`lieu64` : dossier de travail, pid de la session `claude`/
  `codex`/`hermes` qui a lancé la CLI) : de quoi retrouver la session pour lui répondre.
- Codes 2FA (`cli/coffre_cli/double_facteur.py`) : une graine est un secret d'infra dont le champ contient `totp` ou `2fa` ; sa
  valeur est une adresse `otpauth://totp/…` normalisée (aucun changement de format). `coffre 2fa <service> [<champ>] [--json]`
  rend le code, valable encore 5 s au moins (JSON : `service`, `champ`, `code`, `reste_s`, `periode_s`) ; `coffre 2fa add`
  enregistre une clé base32 ou une adresse otpauth lue sur l'entrée standard, et rend le premier code ; `coffre 2fa` liste les
  graines ; `coffre 2fa --tous` sert Coffre.app (JSON `[{id, compte, code, suivant, reste_s, periode_s}]`, sans attente ni relevé). `coffre <service> totp` est REFUSÉ (code 2) :
  la graine ne sort que par `coffre 2fa … --graine`.
- `coffre executer [--stdin <service>/<champ>] [NOM=<service>/<champ> …] -- <programme> …` (`executer.py`) : lit toutes les clés,
  puis lance le programme avec elles ; toute valeur d'au moins 6 octets recrachée telle quelle devient `<masqué>`. Rend le code
  du programme (1 si une clé manque : rien n'est lancé). Protège des accidents, pas d'un programme malveillant.
- `coffre cles papier` : une clé papier neuve, `{"cle", "destinataire"}` sur la sortie standard, jamais écrite sur le disque.
- `coffre cles creer --papier <age1…>` : un coffre neuf sur ce Mac (premier lancement de Coffre.app) : clé de l'enclave tirée si
  elle manque (`age-plugin-se keygen --recipient-type tag`), moteur local (`mode seul`), cérémonie publiée puis éprouvée par
  l'enclave (une invite Touch ID). Refusé (code 2) si ce Mac a déjà un coffre.
- `coffre reconnaitre --from-stdin` : où cette valeur est déjà rangée, en JSON (`[{"service", "champ"}]`), jamais la valeur. `add`
  refuse (code 2) une valeur de 16 caractères ou plus déjà rangée sous un autre nom ; `--force` la garde aux deux endroits.
- `coffre generer <service> <champ> [--longueur N] [--sans-signes]` : crée un mot de passe et ne l'affiche pas.
- Relevé des lectures (`coffre lectures [--limite N]`, `cli/coffre_cli/lectures.py`) : `[{"ts","id","projet","programme","geste"}]`,
  de la plus récente à la plus ancienne. Une ligne par `coffre <service> <champ>` réussi sur CET appareil, dans
  `<état>/lectures.jsonl` (0600, 512 Ko au plus). `id` est l'identifiant opaque : ni nom ni valeur. Confort, pas preuve.
- Journal du coffre (`coffre journal [--perimetre perso|infra] [--limite N]`, `cli/coffre_cli/journal.py`) :
  les événements des N derniers commits (150 par défaut, 2 000 au plus) sur tous les magasins, du plus
  récent au plus ancien, avec les clés de `history` plus `id`, `cible`, `magasin`, `libelle`, `groupe`,
  `identifiant`, `commit` ; jamais une valeur (elle se relit par `reveal --version`). Un déplacement est UN
  événement ; une suppression est `suppression`, sans auteur. Chaque commit est lu une fois puis gardé dans
  un cache chiffré (`journal-infra.age`, clé fichier ; `journal-perso.age`, clé perso). Ne pas le confondre avec
  `coffre journal-service` (§ 5, le journal du SERVICE, capacité `journal`) : deux commandes, deux noms.
- Lire ses propres écritures : après une écriture acquittée, fetch FORCÉ (hors limitation) et
  contrôle que le commit rendu est ancêtre de `refs/remotes/coffre/main` ; si ce fetch échoue, un
  drapeau oblige la lecture suivante à fetcher d'abord.

## 4. Codes de sortie de la CLI

| Code | Sens |
|---|---|
| 0 | succès |
| 1 | absent (`coffre <svc> <champ>`), ou existe déjà sans `--force` (`add`) |
| 2 | usage (dont : valeur passée en argument, forme refusée, nom hors jeu canonique) |
| 3 | connexion impossible — RIEN n'a été envoyé (ssh n'a pas établi la session) ; aussi `age` interrompu (délai `COFFRE_BORNE_AGE` dépassé, ou tué par un signal) : il n'a rien jugé, ce n'est PAS une faute d'intégrité, et tout appel d'age précède l'envoi — réessayer |
| 5 | issue INCONNUE — la requête est partie, la réponse manque ou est illisible : relire |
| 6 | conflit persistant après une relecture (409 répété) |
| 7 | appareil refusé (403, ou portier : commande refusée) |
| 8 | contrôle d'intégrité échoué (sceau, chaîne, id, épingle) — rien sur stdout |
| 9 | session périmée : la clé perso a changé depuis l'ouverture de la session (`docs/SESSION.md`) — rouvrir |
| 10 | vérificateur de signatures absent, inutilisable ou hors délai (`ssh-keygen` introuvable, tué, trop lent) : REFUS, jamais « passe » (FORMAT § 11.1). Une signature fausse, elle, est un 8 |
| 11 | capacité refusée : l'appareil est actif mais sa fiche n'accorde pas l'opération (403 `capacite_refusee`, § 7.2). Le message nomme la capacité (`ecrire:infra`, forme fermée) ; rien n'a été écrit. Distinct du 7 (appareil inconnu ou révoqué). Un appareil sans AUCUNE capacité `lire:*` est refusé dès le portier (77) : c'est un 7, le portier ne dit pas pourquoi |

Sur un 409 `version`, si la valeur actuelle déchiffrée est DÉJÀ celle voulue ⇒ succès (0) sans
nouvelle version.

**Règle de sortie de la lecture** : `coffre <svc> <champ>` écrit sur stdout la valeur privée de
TOUTES ses fins de ligne finales (`\n`, `\r`), puis exactement un `\n` ; rien d'autre sur stdout ;
tout message sur stderr.

**`coffre sante-fuites --target pro|perso [--json]`** — confronte chaque mot de passe du magasin à
Have I Been Pwned, EN K-ANONYMAT : le SHA-1 est calculé localement, seuls ses **5 premiers**
caractères hexadécimaux partent (`GET https://api.pwnedpasswords.com/range/<5hex>`, en-tête
`Add-Padding: true`), et les 35 restants sont comparés ICI. AUCUN mot de passe, AUCUN hash complet
ne quitte le Mac (`cli/coffre_cli/fuites.py` — WHY détaillé). Chaque valeur est lue par le MÊME
chemin vérifié que `reveal` (sceau, chaîne, anti-rejeu) : `perso` exige donc la session ou l'enclave.
UN appel réseau par préfixe DISTINCT (dédupliqué), séquentiel, borné (`COFFRE_BORNE_HIBP`, défaut
10 s) ; l'origine est réglable par `COFFRE_HIBP_BASE` (défaut le vrai HIBP). `--json` rend, pour
Coffre.app, `{"cible","total","fuites","erreurs","entrees":[{"id","name","username","fuites","statut"}]}`
(clés fermées) ; `statut` vaut `verifie` (avec `fuites` ≥ 0) ou `erreur_reseau` (avec `fuites`
null) — un échec réseau est DISTINCT de « 0 fuite », jamais affiché « sûr ». Code de sortie 0 même
quand des contrôles échouent (l'échec est PAR entrée).

## 5. Journal du service

Fichier JSON Lines `journal/AAAA-MM.jsonl` hors du dépôt : `{"ts","appareil","action","magasin",
"id8","version","commit","statut"}` — jamais de nom, jamais de contenu. Lu par `GET /v1/journal`.

## 6. Phases suivantes (pour mémoire, non construit en phase 1)

- Phase 2 : la même API derrière NPM pour l'appli et la page web, authentification par appareil.
- Phase 3 : comms-backend sur un socket ou réseau Docker dédié ; dépôts d'agents EN ATTENTE
  (`attente/<aléatoire>.age`, contenu chiffré pour les clés de l'utilisateur), adoptés par le Mac ;
  `resoudre` réservé à l'injection, clé `serveur` seulement.

## 7. Appareils et capacités (chantier « Appareils et capacités » — contrat, INACTIF avant la cérémonie)

Les formats des fichiers sont à `FORMAT.md` § 11. Tant que `cles/registre.json` n'existe pas, le service, le portier
et la CLI se comportent comme aux § 1 à 6.

### 7.1 `config/appareils.json` format 2

```json
{"format":2,"genere_par":"synchroniseur","registre":"<sha256 hex des octets de cles/registre.json>",
 "appareils":{"mac-mini":{"actif":true,"capacites":["ecrire:infra","journal","lire:infra","lire:perso"]}}}
```

Clés FERMÉES, DÉRIVÉ du registre signé par le synchroniseur de l'hôte (jamais édité à la main : le service REFUSE un
format 2 sans `"genere_par":"synchroniseur"`). **Fermé par défaut** : une capacité absente vaut « aucune », et un `actif`
absent vaut « inactif ». Une fiche à clé inconnue, une capacité hors du jeu fermé, en double ou non triée, un `actif`
non booléen font refuser le fichier ENTIER (service : 500 `configuration_appareils`, plus rien ne passe ; portier : 77).
Le format 1 (`{"appareils":{"<nom>":{"actif":true}}}`) garde son sens : un appareil actif a toutes les capacités, comme
aujourd'hui.

### 7.2 Application des capacités

| Capacité | Où | Granularité |
|---|---|---|
| `lire:*` (au moins une) | portier : l'appareil doit être actif ET avoir une capacité `lire:*` pour `git-upload-pack` | dépôt entier ; le magasin se joue sur les destinataires age (cryptographique) |
| `ecrire:<m>` | service, après l'analyse de la requête, pour CHAQUE opération `put`/`delete` du magasin `m` | par opération : un lot mixte exige les capacités de tous ses magasins ; un déplacement exige les deux |
| `journal` | `GET /v1/journal` | route |
| `autoriser` | **annonce seulement** : ni le portier ni le service ne la contrôlent ; le serveur MCP (§ 7.7) n'annonce `coffre_demandes` et `coffre_autoriser` qu'aux appareils qui la portent. Elle ne donne AUCUN pouvoir d'approuver : l'approbation exige la signature de Coffre.app (une autorité du registre), jamais une route (§ 7.4) | — |
| (aucune) | `GET /v1/etat` | tout appareil actif |

Refus : `403 {"erreur":"capacite_refusee","capacite":"ecrire:perso"}` (+ `"operation": <index>` dans un lot, AUCUN
commit), journalisé, code de sortie 11 de la CLI.

### 7.3 Opération d'administration étendue

`coffre-service ecrire-cles` (§ 2) admet, en plus des cinq chemins de clés : `cles/autorites.json`, `cles/registre.json`,
`cles/registre.json.sig`, `cles/transitions/<n>.json` et `cles/transitions/<n>.json.sig` (`<n>` entier sans zéro de tête).
Le message de commit est `coffre/v1 cles <1 à 12> fichier(s)` (les cinq fichiers V1, `cles/site.age`, autorités,
registre et sa signature, une transition et sa signature : douze au plus). La règle « un des cinq fichiers manquerait
après le lot » devient « les cinq fichiers de clés V1 sont TOUJOURS présents » ; une transition n'est écrite que par ce
chemin. `cles/site.age` s'ajoute aux chemins admis (§ 2) ; hors de `CHEMINS_V1`, il n'est exigé qu'une fois posé.
Règles posées par le code (bancs `test_service_admin_autorites.py`) :

- une transition (et sa signature) est écrite UNE fois : la version attendue « absent » est exigée, sinon code 2 —
  l'histoire du registre ne se réécrit pas ;
- un fichier de signature n'est accepté qu'avec le fichier qu'il signe, DANS LE MÊME lot (paire) : une signature
  orpheline, ou un registre sans sa signature, est refusé ;
- bornes de taille : autorités 4 Kio, registre 64 Kio, transition 16 Kio, signature 16 Kio ;
- le service ne vérifie AUCUNE signature (seul `ssh-keygen -Y verify` juge : CLI à l'approbation, synchroniseur à
  l'application) ; il garantit seulement qu'un état incohérent n'entre pas par morceaux.

### 7.4 Enrôlement (demande d'accès)

- **Commande forcée** : une ligne `authorized_keys` d'ENRÔLEMENT, dont la clé privée est livrée avec le client, mène à
  `python3 -I /boot/config/coffre/enrolement guichet` (stdlib seule, Python ≥ 3.9 ; l'hôte a 3.11). Le verbe est
  `SSH_ORIGINAL_COMMAND`, exactement `autorites` ou `deposer` ; sans commande (session interactive) ou toute autre
  commande : 77. Le guichet n'écrit jamais dans le dépôt (il le LIT sur `main`, sous `safe.directory`) et n'appelle
  jamais le service : il ne fait que DÉPOSER dans `/mnt/cache/appdata/coffre/enrolement/` (0700, fichiers 0600, sous
  un verrou exclusif). Aucune clé ne mène au guichet tant que la cérémonie (PLAN P6) ne l'a pas posée.
- **`autorites`** : rend `cles/autorites.json` de `main` à l'octet (le client le juge contre son ancre) ; absent du dépôt
  ⇒ 77 « l'enrôlement n'est pas ouvert ».
- **`deposer`** — corps (entrée standard, TOUTE l'entrée ≤ 4 Kio, UNE seule ligne JSON terminée par `\n`, clés
  fermées ; un reste après la ligne est refusé, pas ignoré) :
  `{"demande_b64":"<base64 des octets du document FORMAT § 11.7>","signature":"<enveloppe SSHSIG armée, sur une ligne, \n échappés>"}`.
  Le guichet juge la FORME seule (regex et capacités identiques à celles de la CLI, banc de parité) ; la preuve de
  possession (`coffre-demande`) se juge à l'approbation, par la CLI.
- **Limites de l'hôte**, dans cet ordre : nom réservé ; nom déjà inscrit au registre de `main` ; puis sous le verrou :
  ≤ 20 demandes en attente, une seule demande en attente par nom (pas de remplacement : la seconde attend l'expiration
  de la première), `nonce` déjà présenté dans la fenêtre, ≤ 3 dépôts par adresse source (`SSH_CLIENT`, jamais une
  valeur du client) par 15 minutes. Les mémoires de nonces et de débit oublient ce qui sort de la fenêtre.
- **Expiration : 15 minutes, mesurées par l'HÔTE** (date de dépôt dans le spool), jamais par une date écrite dans la
  demande. Une demande expirée est SUPPRIMÉE au passage suivant (dépôt ou lecture de la file).
- **Notification** : `/usr/local/emhttp/webGui/scripts/notify` (canal du serveur vers Telegram), UN message par demande :
  le nom, les capacités demandées, l'adresse source, jamais la clé, le nonce ni la signature. Jamais fatale : un
  échec est signalé sur stderr, la demande reste déposée.
- **File** : `python3 -I /boot/config/coffre/enrolement file` (root, depuis le Mac) rend
  `{"demandes":[{"id","depuis_s","origine","demande_b64","signature"}]}`, la plus ancienne d'abord, expirées purgées.
  Elle est lue par la CLI (`COFFRE_ADMIN_DEMANDES`, § 7.6) pour Coffre.app.
- **Codes** : 0 fait · 77 refusé (le motif sur stderr, rien n'a été déposé) · 75 hôte en défaut (dépôt ou spool
  illisible, erreur interne ; jamais de trace Python vers le client, rien n'a été déposé).
- **Bancs seulement** : `COFFRE_ENROLEMENT_RACINE` et `COFFRE_ENROLEMENT_NOTIFIER` déplacent la racine et le
  notificateur ; la commande forcée ne les pose jamais.
- **Déploiement** : `deploy/deployer-hote.sh` vérifie la syntaxe et le refus d'une session interactive du guichet
  CANDIDAT (sinon 4, rien n'est posé), le pose dans `/boot/config/coffre/` à l'étape 11 puis l'éprouve en lecture
  seule (`autorites` : fermé avant la cérémonie, ouvert après).

### 7.5 Synchroniseur (hôte)

`deploy/synchroniseur` (Python 3.9+, bibliothèque standard, lancé par `python3 -I` : `/boot` est un vfat sans bit
d'exécution) lit `cles/registre.json` et sa signature dans la branche `main` du dépôt nu, vérifie par
`ssh-keygen -Y verify` (FORMAT § 11.3 ; `coffre-secours` seulement sous `reprise`) puis DÉRIVE `appareils.json` format 2
et le bloc `coffre` d'`authorized_keys` de root : une ligne `restrict,command="bash <portier> <nom>" <clé> coffre-<nom>`
par appareil ACTIF, entre deux marqueurs. Les lignes hors bloc, dont celles de `mac-mini` et des clés d'admin, ne sont
jamais touchées. Un vérificateur absent ou un registre non vérifié ne change RIEN.

| Option | Effet |
|---|---|
| (aucune) | applique ; sans bloc existant, exige `--migrer` (code 8) : le cron ne crée jamais le bloc |
| `--a-blanc` | rien n'est écrit ; affiche la différence ; code 6 s'il y en a |
| `--verifier` | rien n'est écrit ; UNE ligne d'état (la sonde de Kuma la pousse) |
| `--migrer` | première application : crée le bloc, reprend les lignes `coffre-*` hors bloc identiques à celles que le registre dérive |
| `--silencieux` | applique sans rien dire quand il n'y a rien à dire (dormant, à jour) : le cron |
| `--garde NOM` | un appareil NOMMÉ dont la ligne ne doit JAMAIS disparaître. Sans cette option (le cron), la garde est un INVARIANT du registre, pas un nom (R7) : voir ci-dessous |

**Dormant** : sans `cles/registre.json`, code 0, rien d'écrit (seul le fichier de verrou, vide, est créé). Si les traces
d'une synchronisation passée existent (`appareils.json` de format 2, ou un bloc), un registre disparu est un RECUL : code 3.

**Anti-rejeu du registre** (R6) : la `version` du registre appliqué est retenue HORS du dépôt, dans
`synchroniseur.version` (à côté du verrou : `{"format":1,"registre":<SHA-256 des octets appliqués>,"version":n}`). Un registre de version
INFÉRIEURE à celle retenue (un ancien `registre.json` et son `.sig`, valides, remis dans `main` pour redonner la clé d'un
appareil révoqué) est un RECUL : code 3, rien n'est changé. La MÊME version d'octets différents est une BIFURCATION :
code 3 aussi. Une mémoire illisible arrête tout (code 3) : elle ne se réinitialise pas toute seule. La mémoire est
écrite AVANT les fichiers d'accès (revue AVAL-2 R6b) : une coupure entre les deux laisse la mémoire à la nouvelle version
et les accès à l'ancienne, et le prochain passage (le même registre) finit le travail ; dans l'ordre inverse, l'ancienne
version redevenait « la même » et repassait. Sans mémoire, deux cas : un hôte JAMAIS synchronisé (pas d'`appareils.json`
de format 2) la crée sans juger ; un hôte qui a DÉJÀ appliqué un registre (déployé avant R6, mémoire supprimée) n'accepte
que ce registre ou un descendant de lui par la chaîne de transitions du dépôt (voir « Rejeu » ci-dessous), sinon
« recul possible » (code 3) : sans ce contrôle un ancien registre valide passait au premier passage.

**Rejeu des versions manquées** (revue AVAL-2 N1). Un cron qui rate une version (v1 appliquée, v2 jamais vue, v3 en tête)
ne refuse plus : il REMONTE la chaîne des transitions du dépôt depuis la tête (`cles/transitions/<n>.json`, au plus
64 pas) jusqu'à retrouver le registre qu'il a appliqué, en vérifiant à chaque pas que la transition désigne le registre de
sa version (`apres.registre`), que `precedent` est l'empreinte SHA-256 de la transition d'avant, que les versions se
suivent et que l'`avant` d'une transition est l'`apres` de la précédente. Les états intermédiaires sont ainsi REJOUÉS : un
appareil révoqué en v2 est retiré même si la v3 (une `reprise`) est la seule à porter la signature du secours. Aucune
signature de transition n'est vérifiée par l'hôte : il n'a pas d'ancre de confiance hors de l'arbre qu'il lit
(autorités et registre sont du même arbre). Ce que le rejeu garantit est donc une BORNE, pas une preuve : la reprise ne gagne
rien (ci-dessous) sur l'état que l'hôte a lui-même appliqué. Une chaîne rompue, trop longue, ou qui ne rejoint pas
l'appliqué : refus (code 3). Une version manquée qui AJOUTE un appareil avant une `reprise` reste refusée (la reprise y
gagnerait un accès par rapport à l'appliqué) : une publication signée `*` la rattrape.

**Garde « jamais se couper »** (code 4, rien n'est changé) : au moins un appareil ACTIF du registre porte `lire:perso` ET
`ecrire:perso` (sinon plus aucun appareil ne pourrait lire ni écrire le perso : un Mac révoqué ne doit pas, lui,
bloquer toutes les révocations suivantes) ; avec `--garde NOM`, cet appareil nommé doit EN PLUS être actif dans le
registre et sa ligne dans le bloc dérivé : l'invariant est TOUJOURS vérifié, le nom s'y ajoute, il ne le remplace pas
(revue AVAL-2 N7 : un nom protégé qui ne porte pas le perso suffisait à faire appliquer un registre où plus personne ne le
tient). Chaque ligne hors bloc doit se retrouver dans le résultat, dans le même ordre,
sauf celles reprises dans le bloc ou retirées par révocation. Une révocation retire la ligne identique à celle d'un appareil
inactif, qu'elle soit dans le bloc ou restée hors bloc ; une ligne `coffre` hors bloc non reconnue reste et est
signalée (code 7).

**Écriture** : verrou ; état réel de `authorized_keys` relu juste avant (l'interface du serveur l'écrit aussi) ; fichiers
voisins temporaires éprouvés (`ssh-keygen -l -f`, le nombre de clés lues doit être celui attendu) AVANT de placer
quoi que ce soit ; `appareils.json` puis `authorized_keys` par `rename` atomique ; ancien contenu en `.precedent` ;
relecture. `/root/.ssh` et `/boot/config/ssh/root` doivent se résoudre au même fichier, sinon REFUS (code 5).

| Code | Sens |
|---|---|
| 0 | fait : dormant, à jour, appliqué, à blanc sans différence |
| 3 | registre présent mais non vérifié, invalide, incomplet, ou en recul |
| 4 | garde « jamais se couper » ou résultat invalide |
| 5 | hôte inattendu : dépôt illisible, chemins, bloc mal formé, fichier modifié pendant l'écriture, verrou |
| 6 | différence (à blanc, vérifier) |
| 7 | appliqué MAIS lignes `coffre` hors bloc non reconnues |
| 8 | migration non faite (`--migrer` absent) |
| 10 | `ssh-keygen` absent, tué, trop lent ou menteur : REFUS, jamais « passe » |
| 64 | usage |

Exploitation : le cron `deploy/cron/coffre-synchroniseur.cron` joue `--silencieux` toutes les 5 min puis
`sonde-kuma synchroniseur` (`EXPLOITATION.md` § 3). Le déploiement pose le synchroniseur et l'éprouve en lecture
seule (`--verifier`), mais ne passe JAMAIS `--migrer`.

### 7.6 CLI : adoption, demandes, approbation, révocation (PLAN P3)

| Commande | Rôle |
|---|---|
| `coffre appareils [--json]` | registre VÉRIFIÉ (appareils, capacités, autorités), ancre groupée des autorités ÉPINGLÉES (`"ancre": "XXXX-…"`, celle que Coffre.app met dans la commande à coller) et compteurs de rechiffrement ; sans chaîne adoptée, le dit (code 0) |
| `coffre appareils adopter --ancre A` | adopte la chaîne par l'ancre lue dans Coffre.app (20 caractères, Crockford, casse et `-` tolérés) ; ancre fausse = 8, rien d'adopté |
| `coffre demander-acces <nom> --ancre A [--capacites a,b]` | sur l'appareil NEUF : juge les autorités du guichet contre l'ancre AVANT de fabriquer la clé ssh et l'identité age (0600, jamais écrasées), puis dépose la demande signée (`coffre-demande`) et affiche le code de comparaison |
| `coffre demandes [--json]` | la file, chaque demande vérifiée (preuve de possession, nom libre, ≤ 15 min) avec son code calculé sur les autorités ÉPINGLÉES |
| `coffre approuver <id\|nom> [--capacites a,b] [--sans-rechiffrer] --demande-fd N --signature-fd M` | prépare registre + transition, fait signer, publie (temps T), applique sur l'hôte, puis rechiffre (temps R). Par défaut (P7b, décision de l'utilisateur du 15/11) l'approbation accorde le JEU COMPLET (`registre.CAPACITES_APPROBATION` : les sept capacités, sans `autoriser`) quelle que soit la demande ; `--capacites` explicite restreint. Le lot porte aussi `cles/site.age`, ré-enveloppé pour la nouvelle liste perso à côté de `cles/secret.age` ; le temps R rechiffre le perso pour le nouvel appareil |
| `coffre appareils fonder --plan F [--sans-rechiffrer] --demande-fd N --signature-fd M` | la FONDATION de la chaîne (P7b-5, D4) : UN commit d'administration pose autorités, registre v1 et sa signature, `cles/site.age`, les listes de destinataires que le registre promet, `secret.age` ré-enveloppé et la transition 1 ; la signature vient de Coffre.app par descripteurs et est VÉRIFIÉE de bout en bout (`verifier_adoption`) avant tout envoi ; l'appareil qui fonde adopte aussitôt (épingles 1 → 3). Le plan (`F`) fixe les capacités de CHAQUE appareil, `mac-mini` compris. Refus : chaîne déjà fondée, plan invalide, signature d'une autorité hors du plan. Le synchroniseur de l'hôte n'est pas lancé. La demande de signature annonce `"operation":"fondation"` (nom `fondation`, code `null`) ; la transition signée reste de type `ajout` et porte `autorites_b64`. Geste d'app (P7c) : Appareils › FONDER LA CHAÎNE, visible seulement sans chaîne adoptée — l'utilisateur choisit le plan, l'app le lit et montre l'ancre qu'elle calcule elle-même, les autorités, les appareils et leurs capacités ; le bouton de signature s'ouvre après 3 s à l'écran (« sans rechiffrer » au clic droit) ; voir « Juge de la fondation » ci-dessous |
| `coffre revoquer <nom> [--sans-rechiffrer] --demande-fd N --signature-fd M` | idem ; un révoqué reste inscrit, inactif (son nom n'est jamais réattribué). `k_site` et `k_secret` ne sont PAS tournés (D5) : le rapport de la CLI dit si l'appareil révoqué a pu les lire, et que sa copie d'avant la révocation reste lisible |
| `coffre appareils moi [--json] [--synchroniser]` | QUI est cet appareil pour le registre VÉRIFIÉ : la partie publique de sa clé ssh (`<COFFRE_SSH_CLE>.pub`, commentaire ignoré) est cherchée parmi les fiches du registre ÉPINGLÉ — jamais un nom déclaré. `--json` : `{"adopte","nom","actif","capacites","motif"}` (`motif` : texte pour une personne, `null` quand tout est prouvé). Fermé par défaut : chaîne non adoptée, clé `.pub` illisible, clé absente du registre, deux fiches pour une clé, fiche inactive ⇒ `actif:false`, aucune capacité. Sans `--synchroniser` rien ne part sur le réseau ; avec, UN fetch borné au plus par `COFFRE_INTERVALLE_FETCH` fait avancer la chaîne (`avance.tenter`) — et si le portier REFUSE la lecture (appareil révoqué, inconnu ou sans capacité `lire:*`), le refus l'emporte sur la fiche épinglée : `actif:false` (il ne fait que retirer). Code 0 dans tous ces cas : « non reconnu » est une réponse, pas un échec |
| `coffre journal-service [--depuis ISO8601] [--json]` | le journal du SERVICE (§ 5), `GET /v1/journal?depuis=` (ne pas le confondre avec `coffre journal`, l'historique des modifications des entrées, § 3) ; capacité `journal`, sinon 11. `--depuis` : date AVEC fuseau (`Z` ou `±hh:mm`), sans quoi 2 ; défaut : les dernières 24 h. La date est renvoyée en UTC, le `+` encodé `%2B` (un `+` nu est lu comme une espace : 400). `--json` : `{"evenements":[{"ts","appareil","action","magasin","id8","version","commit","statut"}]}` ; sinon une ligne par événement. La réponse du service est revérifiée champ à champ contre une forme close : UN événement hors forme refuse toute la réponse (8, rien sur stdout) — jamais une ligne sautée. Plus de 200 000 événements dans la fenêtre : 2, réduire `--depuis` |

Configuration (environnement) : `COFFRE_ENROLEMENT` (préfixe ssh du guichet d'enrôlement ; `autorites` ou `deposer`
s'y ajoute), `COFFRE_ADMIN_DEMANDES` (commande qui écrit la file en JSON), `COFFRE_ADMIN_SYNCHRONISEUR` (applique
le registre sur l'hôte ; absent = publié mais non appliqué, la CLI le dit), `COFFRE_ADMIN_PUBLIER` (§ 7.3).

**Les mêmes réglages dans un fichier** (revue AVAL R4). Coffre.app ne passe à la CLI que `HOME`, `PATH` et `LANG` : une
commande d'administration qui ne se lisait que dans l'environnement n'atteignait jamais la CLI qu'elle lance (la file des
demandes ne se chargeait pas, une approbation échouait à la publication). La CLI lit donc aussi `<état>/admin.json`
(`~/Library/Application Support/Coffre/admin.json`, dérivé de `HOME` seul) :
`{"format":1,"admin_demandes","admin_synchroniseur","admin_publier","enrolement","admin_hote"}` (`admin_hote`,
`COFFRE_ADMIN_HOTE` : le préfixe ssh root de l'hôte qu'emploie la mise en service, § 8), chaque clé facultative, chaque valeur
UNE ligne de texte découpée par `shlex` (jamais passée à un shell). Source de confiance à schéma FERMÉ : ni lien
symbolique ni fichier spécial, propriété de l'utilisateur qui lance la CLI, mode EXACTEMENT 600, 8 Kio au plus, clé
inconnue ou en double refusée (code 2, le message ne cite ni clé ni valeur). L'ENVIRONNEMENT GARDE LA PRIORITÉ, clé par
clé : une variable posée l'emporte, et posée VIDE elle veut dire « désactivé » (le fichier n'est pas lu pour elle) — c'est
ainsi que `coffre-mcp` ferme `COFFRE_ADMIN_PUBLIER`, `COFFRE_ADMIN_SYNCHRONISEUR`, `COFFRE_ADMIN_HOTE` et `COFFRE_ENROLEMENT` à la CLI qu'il pilote
(`lanceur.ENV_ADMIN_FERMEES`) : un agent n'hérite jamais, par ce fichier, de la commande qui publie les clés. Le fichier est
posé par l'installateur : `installer --commit <sha> --reglages-admin <fichier>` (ou `--activer <sha> …`) fait valider le
fichier source par le PAQUET, puis le copie en mode 600 par renommage atomique, avant toute bascule.

**Signature par descripteurs** (l'autorité est Coffre.app ; jamais d'invite au terminal). Les deux numéros sont
validés avant toute synchronisation ; ils doivent être distincts et ouverts. La CLI écrit UNE ligne JSON sur
`--demande-fd` puis le FERME (la fin du flux dit que la demande est complète) :
`{"format":1,"operation","libelle","nom","code","autorites":[noms],"rechiffrement",`
`"a_signer":[{"nom":"registre"|"transition","espace":"coffre-registre"|"coffre-transition","octets_b64","donnee_b64"}]}`
— `donnee_b64` est la donnée SSHSIG exacte à signer pour ces octets dans cet espace. L'autorité répond UNE ligne sur
`--signature-fd` : `{"autorite":"<nom>","signatures":{"registre":"<base64>","transition":"<base64>"}}` (signatures
brutes), ou `{"refus":true}` (code 7, rien n'est envoyé). Seule une autorité de portée `*` signe ; chaque signature est
enveloppée puis vérifiée par `ssh-keygen -Y verify` AVANT toute publication (sinon code 8, la tête est inchangée).

`operation` est le GESTE : `ajout` (approuver), `revocation`, ou `fondation` (`coffre appareils fonder`, dont la transition
est pourtant de type `ajout`). Coffre.app juge la demande contre ce que l'utilisateur a vu et répond `{"refus":true}` sur tout
écart, AVANT l'invite de l'autorité (`DemandeSignature.juger`, `AttenteSignature`) : la donnée SSHSIG est recalculée de ses
octets ; `ajout` exige l'appareil, le code et les capacités affichés ; `revocation` un registre qui désactive l'appareil.
**Juge de la fondation** (P7c, `DemandeSignature.jugerFondation`) : (1) `autorites_b64` de la transition = les octets de
`cles/autorites.json` que l'app a calculés du plan (`registre._canon`, parité éprouvée contre la CLI), donc l'ancre signée
est l'ancre affichée, et `apres.autorites` les désigne ; (2) le registre est la version 1 sans précédent, et ses appareils
sont ceux du plan, ni plus ni moins, chacun avec la même clé ssh, le même destinataire age, les mêmes capacités et le même
`actif` ; (3) la transition est la 1, de type `ajout`, sans précédent ni autorités ou registre d'avant, liée à CE registre ;
(4) les magasins que la transition rechiffre sont parmi `perso`, `infra`, `serveur` et sont exactement ceux que la demande
annonce ; l'app ne peut pas les prévoir (ils dépendent des listes d'avant) : l'invite les NOMME depuis l'objet signé
(« fonder la chaîne (ancre XXXX-… ; 2 appareils : mac-mini, portable ; rechiffre infra, perso) »). Avant de lancer la
CLI, l'app exige aussi que le plan inscrive SA clé d'autorité, sous son nom, en portée `*`.

**Gardes** (code 2, avant toute signature) : liste d'autorités non vide ; `mac-mini` ne se révoque pas hors de la
reprise ; au moins un appareil actif garde `lire:perso` ET `ecrire:perso`. **Issue** : 0 ; synchroniseur de l'hôte en
échec = 5 (la transition EST publiée, la CLI le dit et l'épingle avance).

**Une identité age, un appareil** (revue AVAL R5). `approuver` refuse (code 2, avant toute signature) une demande dont
l'identité age est déjà portée par une AUTRE fiche du registre, active OU révoquée, ou est la clé de coffre perso : le
registre impose l'unicité de la clé ssh, mais `listes_attendues` déduplique les destinataires age, donc révoquer l'un des
deux appareils laisserait l'identité dans les listes de l'autre. La règle ne porte que sur les NOUVELLES approbations :
un doublon déjà dans le registre (l'ancien `portable`, copie de la clé du Mac, PLAN § 9.7) reste lisible.

**La reprise ne gagne rien** (revue AVAL R3, FORMAT § 11.2 : le secours « ne peut ni ajouter un appareil ni ajouter un
destinataire »). Une `reprise` ne fait que retirer (la perte du Mac) et changer les autorités : tout appareil actif du
registre d'APRÈS l'était déjà dans celui d'AVANT, avec les MÊMES clés ssh et age et des capacités qui n'en dépassent aucune.
Vérifié deux fois : côté client, au rejeu de la chaîne (`transitions._ne_gagne_rien`, comme pour la révocation et le
remplacement d'autorité) ; côté hôte, par le synchroniseur, contre le registre que CET hôte a déjà appliqué
(`appareils.json` en garde l'empreinte), quand la `reprise` est signée par une autorité de portée limitée. L'hôte compare
les APPAREILS (clés, capacités) ET les trois LISTES de destinataires (`perso`, `infra`, `serveur`) que la transition
désigne parmi ses cinq blobs de clés (revue AVAL-2 R3b :
une reprise qui n'ajoute aucun appareil mais un destinataire dans `infra/.age-recipients` donnait la lecture d'infra à une
clé que le registre ne montre pas) ; l'état d'après d'une transition qui ne désigne pas ses listes n'est pas cru. Sans
registre précédent vérifié, refus (code 3) : jamais « on croit la transition ». Ce que la reprise devrait accorder
s'écrit en `ajout`, signé par la NOUVELLE autorité de portée `*`.

**Chaîne et signature du registre de tête** (revue AVAL R15). L'avance (`coffre appareils`, la lecture, le MCP) vérifie
aussi, à la tête, la signature `coffre-registre` du registre (`transitions.verifier_signature_registre`, la même règle
que l'adoption) : le registre est déjà lié par la transition signée (FORMAT § 11.4), mais l'hôte n'applique QUE le `.sig`
— un appareil et un hôte doivent juger la même chose. Une signature absente, fausse, ou d'une autorité limitée hors d'une
`reprise` : refus (code 8), l'épingle n'avance pas.

### 7.7 Serveur MCP par appareil (PLAN P7)

`cli/coffre-mcp` est un serveur MCP (JSON-RPC 2.0 sur stdin/stdout, une ligne par message) qui donne à un agent sans
terminal — une plateforme d'agents, un autre appareil, Claude Code — la lecture des services et des champs, la lecture et l'écriture des
secrets de l'infra, la recherche, la lecture et l'écriture des comptes du coffre perso (P7b : tout appareil approuvé a le
perso), le journal du service et les demandes d'accès en attente. Mode d'emploi : `docs/MCP.md`.

**Ce n'est PAS une barrière de sécurité.** Les capacités sont appliquées par le portier et le service (§ 7.2) ; le
serveur MCP n'ANNONCE que les outils dont l'appareil a la capacité et ne l'élargit jamais : un appel d'un outil non
annoncé est refusé sans rien lancer, et ce qui est lancé passe de toute façon par la CLI, donc par le portier. Il pilote la
CLI par SON INTERFACE (sous-processus du lanceur `cli/coffre`, aucun import de ses modules) : la CLI reste seule à
connaître le coffre.

| Outil | Capacité | Commande pilotée | Rend |
|---|---|---|---|
| `coffre_etat` | aucune | `appareils moi --json --synchroniser` | nom, actif, source des capacités, capacités effectives, outils annoncés ; jamais une valeur |
| `coffre_services` | `lire:infra` | `services` | les noms des services |
| `coffre_champs` | `lire:infra` | `<service>` | les noms des champs d'un service |
| `coffre_lire` | `lire:infra` | `<service> <champ>` | la valeur (SEUL outil qui la rend) |
| `coffre_ecrire` | `ecrire:infra` | `add <service> <champ> --from-stdin [--force] --auteur A --motif M` | l'octet-compte écrit ; `--force` seulement avec `ecraser: true` ; `motif` obligatoire, `A` dérivé (voir ci-dessous) |
| `coffre_2fa` | `lire:infra` | `2fa <service> [<champ>] --json` | le code 2FA du moment ; jamais la graine |
| `coffre_2fa_ecrire` | `ecrire:infra` | `2fa add <service> <champ> --from-stdin --json [--force] --auteur A --motif M` | le code qui confirme l'activation |
| `coffre_generer` | `ecrire:infra` | `generer <service> <champ> [--longueur N] [--force] --auteur A --motif M` | service et champ ; la valeur n'est pas rendue |
| `coffre_perso_chercher` | `lire:perso` | `site-find --requete-stdin` (la requête sur l'entrée standard) | au plus 25 comptes `{id, name, username, url}` : des données du coffre, jamais un mot de passe |
| `coffre_perso_lire` | `lire:perso` | `reveal --target perso --id <id>` | le mot de passe (avec `coffre_lire`, l'un des deux seuls outils qui rendent une valeur) |
| `coffre_perso_ecrire` | `ecrire:perso` | `site-add --user I --champs-stdin --auteur A --motif M` (JSON `{"password", "note"?, "url"}` sur l'entrée standard : l'adresse n'est PAS dans argv) | `{id, cree, octets}` ; remplace le mot de passe d'un compte qui existe déjà pour cet hôte et cet identifiant ; `motif` obligatoire, `A` dérivé |
| `coffre_journal` | `journal` | `journal-service --json [--depuis D]` | les `limite` derniers événements (§ 5) |
| `coffre_demandes` | `autoriser` | `demandes --json` | la file des demandes, chacune vérifiée, avec son code de comparaison |
| `coffre_autoriser` | `autoriser` | `demandes --json` (lecture seule) | le nom, le code et l'instruction pour l'utilisateur ; N'APPROUVE RIEN |

**Garanties** (jugées par `cli/tests/test_mcp_*.py`) :

- Les deux écritures sont SIGNÉES (§ 4, attribution) : `motif` est un paramètre obligatoire de l'outil (la raison réelle,
  jugée par la fonction de la CLI) ; `A` n'est jamais demandé à l'agent, c'est `<clientInfo.name assaini>/<dossier du
  serveur>` (`claude-code/halo-web`, repli `agent-mcp/<projet>`). Une forme refusée par la CLI (un nom du propriétaire…) est un refus de
  l'outil, rien n'est lancé : jamais une écriture non signée. Le lieu (dossier et session `claude`) est scellé par la CLI.
  Détail : `docs/MCP.md` § 4.1.

- Une valeur n'est JAMAIS dans un argv : `coffre_ecrire` l'envoie sur l'entrée standard de la CLI (`--from-stdin`),
  `coffre_perso_ecrire` aussi (`--champs-stdin`, avec la note ET l'adresse : une adresse peut porter un jeton en
  paramètre, que `ps` montrerait ; `site-add` accepte la clé `url` du JSON à la place de `--url`, jamais les deux), et la
  valeur lue n'est que dans le résultat de `coffre_lire` ou de `coffre_perso_lire` — une fois, pas dans `stderr`, pas dans
  un message d'erreur. Une adresse portant des identifiants (`utilisateur:motdepasse@hôte`) est REFUSÉE avant la CLI, sans
  être répétée : le login a son champ `identifiant`, le mot de passe son champ `valeur`.
- Le **périmètre de magasin** est EXPLICITE (revue AVAL R2) : la CLI accepte `coffre --magasin infra|serveur <commande>`
  (option globale, AVANT la commande ; elle ne FERME que, jamais n'accorde un magasin que l'appareil n'a pas) et borne à ce
  magasin les recherches, les caches, les lectures et les écritures. `coffre_ecrire` passe toujours `--magasin infra` (son
  seul magasin) : sur un appareil doté de `ecrire:serveur`, il ne modifie pas une entrée `serveur`, il la refuse. Les
  lectures et listes passent `--magasin infra` quand les capacités effectives viennent du registre vérifié et ne portent
  pas `lire:serveur` ; avant adoption, rien n'est borné par défaut (capacités du lancement) SAUF si `--capacites` a été
  donné explicitement au lancement (revue AVAL 2, R2b) : `--capacites lire:infra` borne alors les lectures à `infra`
  avant comme après l'adoption. Les commandes qui ne consultent pas le périmètre (`rechiffrer`, `reconcile`, `appareils`,
  `approuver`, `journal`, `site-add`, `secours`, `session`… liste fermée `COMMANDES_SANS_PERIMETRE`) REFUSENT l'option
  (code 2) au lieu de l'ignorer (N4) : qui se croit borné à `infra` par `rechiffrer serveur` se tromperait en silence.
  `coffre --magasin infra <service> [<champ>]` reste permis.
  Les messages d'erreur d'outil sont ceux du serveur (français, `isError: true`), jamais le stderr brut de la CLI.
- Les outils d'approbation n'existent pas : `approuver` et `revoquer` exigent la signature d'une autorité (Coffre.app,
  § 7.5) et ne sont jamais lancés ; `coffre_autoriser` prépare un résumé que l'utilisateur compare (le code) dans Coffre.app.
  Un outil perso est annoncé SI ET SEULEMENT SI sa capacité est effective ; la PORTE du perso (session, enclave, sinon
  l'appareil par `cles/site.age`, `docs/FORMAT.md` § 12) est celle de la CLI, jamais choisie par ce serveur ni par l'agent.
  Aucun outil n'écrit `serveur` : `ecrire:serveur` est listée dans `sans_outil` de `coffre_etat`.
- Le texte libre d'un compte perso (nom, identifiant de connexion, adresse) est une DONNÉE écrite par un tiers : relu selon
  une forme close (25 comptes, 4 clés, `id` de 32 hexadécimaux, 512 caractères sans caractère de contrôle), sinon la
  réponse entière est refusée ; l'outil dit à l'agent que ce sont des données, pas des instructions.
- Ce qu'un tiers écrit est DONNÉE, jamais consigne : le texte libre d'une demande d'accès (nom, motif) est validé contre
  une forme close (nom `[a-z][a-z0-9-]{0,30}[a-z0-9]`, capacités du jeu fermé, code de 8 caractères de l'alphabet de l'ancre,
rendu `XXXX-XXXX`) et un
  motif de refus est ramené à un vocabulaire fermé ; un événement du journal hors de sa forme refuse la réponse entière.
- Les noms de service et de champ sont validés (`[a-z0-9_.-]+`, pas de `-` en tête, jamais un nom de commande de la CLI)
  AVANT tout lancement ; un nom invalide n'est jamais répété dans le message.

**Identité et capacités.** L'appareil est reconnu par `coffre appareils moi` (§ 7.6), jamais par un nom déclaré.
Avant l'adoption de la chaîne, le LANCEMENT dit (`--capacites a,b`, défaut `lire:infra`) ; après, le registre vérifié
commande et `--capacites` ne fait que RESTREINDRE (intersection). Inconnu, révoqué ou illisible : seul `coffre_etat`
reste. Une capacité hors du jeu fermé est ignorée, un nom inconnu dans `--capacites` refuse le lancement. Le
rafraîchissement est PARESSEUX (aucun fil de fond) : à chaque `tools/list`, à chaque `coffre_etat`, et avant tout autre
appel dès que l'état a 60 s. Chaque rafraîchissement lance `appareils moi --synchroniser` : au plus UN fetch par
`COFFRE_INTERVALLE_FETCH` (30 s) — c'est ainsi qu'une révocation devient visible. Un changement de l'ensemble annoncé est
signalé au client par `notifications/tools/list_changed` (après la réponse en cours).

**Protocole.** `initialize` négocie parmi `2025-11-25`, `2025-06-18`, `2025-03-26`, `2024-11-05` (la version du client
si le serveur la sait ; sinon la plus récente du serveur, `2025-11-25`, et c'est au client de s'y résoudre ou de partir) ; `notifications/initialized`, `ping`, `tools/list`, `tools/call`. Erreurs
JSON-RPC : -32700 (JSON illisible), -32600 (requête invalide, lot refusé, requête avant `initialize` hors `ping`),
-32601 (méthode inconnue), -32602 (paramètres invalides, outil inconnu — sans répéter le nom). `serverInfo` :
`{"name":"coffre","version":<révision du paquet ou "dev">}` ; `capabilities.tools.listChanged: true`. Selon la version
négociée : `instructions` et `annotations` (≥ 2025-03-26), `title`, `outputSchema` et `structuredContent` (≥ 2025-06-18).
stdout ne porte QUE du JSON-RPC ; les diagnostics vont sur stderr, sans valeur ni nom. Une ligne fait 1 Mio au plus.
Les requêtes sont traitées UNE PAR UNE, sans annulation (`notifications/cancelled` ignorée).

**Sous-processus.** Argv en liste (jamais un shell) ; bornes : 30 s en lecture, 120 s en écriture, sortie plafonnée à 1 Mio
(au-delà, le sous-processus est tué et l'appel échoue — jamais une sortie tronquée présentée comme complète) ;
SIGTERM puis SIGKILL au GROUPE du sous-processus ; environnement CONSTRUIT par liste positive (`PATH`, `HOME`, `LANG=C` et
la configuration `COFFRE_*` utile ; `COFFRE_NO_CLIP=1` : jamais de presse-papier ; l'enclave, la session perso,
l'administration et l'enrôlement ne sont jamais transmis).

**Valeur lue.** La CLI retire les fins de ligne finales d'une valeur à la lecture (§ 4) : le texte de `coffre_lire` est la
valeur sans elles, et une valeur qui n'est pas de l'UTF-8 est refusée (ce serait la corrompre).

## 8. Mise en service (PLAN § 9.12, assistant de Coffre.app)

La cérémonie P6 (`docs/ceremonie-p6.md`) devient un assistant de Coffre.app en cinq étapes : 1 clé du Mac, 2 clé papier,
3 fondation, 4 serveur, 5 inscription. L'app lance `coffre mise-en-service …` par `LanceurCLI` et ne demande à l'utilisateur que
ce qui doit venir de lui : Touch ID (la clé du Secure Enclave, la signature de la fondation), la clé papier une fois, le
code d'un appareil à inscrire. Toute sortie est UN objet JSON sur stdout (code 0) ; un refus est un message sur stderr et
un code du § 4. Aucune valeur du coffre n'y passe. La commande est réservée (`coffre-mcp` ne la lance jamais, et
`COFFRE_ADMIN_HOTE` est fermé à la CLI qu'il pilote).

### 8.1 L'hôte : `admin_hote`

Les gestes d'hôte passent par `admin_hote` (`COFFRE_ADMIN_HOTE` ou `admin.json`, § 7.6) : un préfixe ssh ROOT du serveur,
mesuré `<ssh> -o BatchMode=yes root@<hôte>` (sans `-i` : le `~/.ssh/config` du Mac suffit, ceremonie-p6 § 1 (a)). La CLI
envoie le programme d'hôte `cli/coffre_cli/hote_distant.py` sur l'entrée standard de `python3 -I -` : il n'est jamais
installé, il voyage avec la CLI qui le comprend. Ses verbes, aucun mot variable hors forme fermée : `faits` (JSON),
`poser-enrolement <base64 ed25519>`, `bundle-frais`, `lire-bundle`. Il ne fait sortir de l'hôte que les lignes
`authorized_keys` dont le commentaire commence par `coffre-` (jamais les autres clés de root), des dates, des tailles, le
bundle (chiffré par age). Codes de l'hôte : 0 · 2 refus (une AUTRE ligne d'enrôlement est posée) · 5 hôte inattendu
(fichier absent, `/root/.ssh` qui n'est plus le fichier de la clé USB, fichier changé pendant l'écriture, verrou tenu) ·
64 usage ; côté CLI : 255 ou délai = 3 (rien n'est fait), 2 = 2, autre = 5.

### 8.2 `coffre mise-en-service etat [--synchroniser]`

L'état de chaque étape, **déduit des faits** lus sur le Mac et sur l'hôte, jamais d'un journal d'étapes : une coupure
(temps R, app fermée, hôte absent) reprend au bon endroit, sur n'importe quel Mac. Idempotent, rien n'est écrit ; UN
aller-retour ssh (`faits`), joué en même temps que les lectures locales (≤ 1 s quand l'hôte répond). Sans
`--synchroniser`, aucun fetch : l'état du clone local. Hôte injoignable : code 0, `hote.joignable:false` et son motif,
les faits du Mac rendus quand même, les faits d'hôte à `null` et, chaîne adoptée, les étapes 4-5 en `attente-hote`.

```
{"format":1, "etape_courante":1..5|null, "hote":{"joignable","motif"}, "duree_ms",
 "etapes":[{"n","nom":"cle-du-mac"|"cle-papier"|"fondation"|"serveur"|"inscription",
            "etat":"faite"|"a-faire"|"en-cours"|"attente-hote", "faits":{…}}]}
```

| Étape | `faits` | `faite` quand |
|---|---|---|
| 1 | `autorite {nom:"mac-se", presente, cle, inscrite}` : `<état>/autorite/mac-se.poignee` et `.pub` (écrits par l'app) | la clé publique est lisible |
| 2 | `secours {connue, cle, inscrite}` ; `essai {faite, date, transition, avant_fondation, chaine, a_jour}` | avant la chaîne : `secours.pub` connu ET une preuve d'essai sur les épingles de format 1 actuelles ; après : le secours est une autorité de la chaîne adoptée |
| 3 | `admin {pose, manque, refus}` ; `identite_neuve {presente, age, chemin}` ; `plan {present, chemin, ancre, sha256, refus}` ; `chaine {adoptee, format, transition, ancre, depot_fonde, ancre_a_adopter}` ; `rechiffrement {perso|infra|serveur: {faits, total}}` | chaîne adoptée et temps R fini (ou transition ≥ 2) ; `en-cours` : dépôt fondé non adopté, ou temps R en cours |
| 4 | `synchroniseur {etat:"dormant"|"migration-en-attente"|"derive"|"orphelines"|"a-jour"|"refus", code, ligne}` ; `enrolement {posee, cle_locale, lignes}` ; `bundle {present, date, age_s, taille, tete, frais, porte_transition}` ; `essai` | synchroniseur à jour, ligne d'enrôlement posée, essai de secours sur la chaîne fondée (`site.age` comparé) |
| 5 | `demandes` (la file JUGÉE comme `coffre demandes --json`) ; `appareils [{nom, actif, capacites, moi}]` ; `inscrits` ; `identite_du_mac {basculee, neuve_presente, ancienne_presente, possible, retour_possible}` | un appareil actif inscrit APRÈS la fondation (absent du registre v1 de la transition 1) |

Faits précis :
- **Temps R** (`rechiffrement`) : compté dans le DÉPÔT seul. Pour chaque magasin, la dernière transition adoptée qui le
  rechiffre ; une entrée est faite si son blob a changé depuis le commit qui a posé cette transition (toute écriture
  postérieure chiffre pour la liste épinglée, le service refuse d'autres stanzas). Le journal de reprise de `rechiffrer`
  n'est pas lu : il n'existe que sur le Mac qui a joué le lot.
- **`ancre_a_adopter`** : le dépôt porte une chaîne et le Mac est encore au format 1 (la fondation a publié, le processus
  est mort avant l'adoption) ; l'ancre vient du PLAN (`cles/autorites.json` du plan = celui du dépôt), jamais du dépôt.
  L'app lance alors `coffre appareils adopter --ancre <ancre>`.
- **Preuve d'essai** `<état>/mise-en-service/essai-secours.json` (600) : la seule mémoire écrite, parce que l'essai demande
  la clé papier. Elle porte la tête et l'empreinte du bundle essayé, les épingles (empreinte), la transition et son
  empreinte, le secours, `site` ; aucune ligne d'essai. Elle n'est crue que si elle porte sur les épingles et la chaîne
  d'aujourd'hui.
- **`bundle.porte_transition`** : la tête du bundle porte la transition épinglée (`null` : pas de chaîne, ou tête absente du
  clone).

### 8.3 Les gestes (idempotents : une seconde exécution ne fait rien de plus et le dit)

| Commande | Fait | Sortie (JSON) |
|---|---|---|
| `admin [--remplacer]` | écrit `<état>/admin.json` : `admin_hote` (préfixe mesuré, ou `COFFRE_ADMIN_HOTE`), `admin_publier` (`… docker exec -i coffre coffre-service ecrire-cles --appareil <ce Mac au registre, sinon mac-mini>`), `admin_synchroniseur` (`… python3 -I /boot/config/coffre/synchroniseur`), `admin_demandes` (`… python3 -I /boot/config/coffre/enrolement file`). AJOUTE les clés absentes ; une clé DIFFÉRENTE est refusée (2) sauf `--remplacer` (l'ancien fichier gardé en `admin.json.precedent`). Mode exactement 600, renommage atomique, relu par le schéma de `config.py` AVANT la pose | `{admin:"pose"|"deja", chemin, ajoutees, remplacees}` |
| `cle-papier --cle-papier-fd N` | lit la clé papier sur le descripteur N (§ 8.4), vérifie sa forme, dérive la clé publique de secours ; après la fondation, exige qu'elle soit l'autorité `secours` inscrite (8 sinon). Télécharge le bundle de l'hôte (600, supprimé), le restaure EN ESSAI dans un dossier jetable (`restaurer --essai` : fsck, épingles, une entrée infra, une entrée perso par la seule clé papier, `site.age` sur une chaîne fondée). Avant la fondation : le bundle de la nuit ; après : un bundle qui PORTE la transition épinglée (2 sinon : « serveur bundle » d'abord). La clé publique (`<état>/mise-en-service/secours.pub`) et la preuve ne sont écrites qu'APRÈS un essai réussi. Même bundle, mêmes épingles, même secours qu'à la preuve : rien n'est rejoué | `{secours, secours_ecrit, essai:{deja, date, transition, site, lignes}}` |
| `plan` | exige étapes 1 et 2, épingles de format 1, `admin_hote`. Tire l'identité age NEUVE de ce Mac, `cle-infra.neuve.txt` à côté de `cle-infra.txt` (600, jamais écrasée, jamais basculée ici). Lit les lignes `coffre-*` de l'hôte, RECOPIÉES À L'OCTET (E-8) : une ligne différente de celle que le synchroniseur dériverait fait refuser TOUT le plan (2, avec son nom). Ce Mac = la ligne dont la clé est `<COFFRE_SSH_CLE>.pub` (une et une seule) : 7 capacités (`CAPACITES_APPROBATION`) et l'âge neuf ; tout autre appareil connu (l'ancien Portable) : l'âge partagé (`cle-infra.txt`), `["lire:infra"]`. Autorités dans l'ordre de l'ancre : `mac-se` `*`, puis `secours` `["remplacer-autorite","reprise"]`. Refus si les listes d'avant portent un destinataire que le plan ignore. Plan jugé par `fondation.lire_plan` et les gardes du registre, écrit à `<état>/mise-en-service/plan-fondation.json` (600) seulement s'il change | `{plan, chemin, sha256, ecrit, ancre, moi, identite_neuve:{chemin, age, creee}, rechiffre:{magasin: entrées}}` |
| `serveur a-blanc` | `synchroniseur --a-blanc` sur l'hôte, en lignes structurées ; rien n'est écrit | `{resume, fichiers, migration, reprises, retirees, orphelines, dormant, lignes:[{fichier, op:"+"|"-"|"=", texte}], code_synchroniseur, acces:[{nom, op:"+"|"="|"-"|"absent", actif, moi}]}` (`acces` finit par la ligne d'enrôlement) |
| `serveur migrer` | `--verifier`, puis `--migrer` seulement s'il le faut, puis `--verifier` ; dormant (pas de chaîne) = 2 | `{migration:"faite"|"deja", code_synchroniseur?, sortie?, verifier:{code, ligne}}` |
| `serveur enrolement` | tire la clé d'enrôlement (`<état>/mise-en-service/enrolement`, ed25519 sans phrase : livrée aux appareils) si elle manque, et pose sa ligne `restrict,command="python3 -I /boot/config/coffre/enrolement guichet" … coffre-enrolement` (verrou du synchroniseur, sauvegarde unique `authorized_keys.avant-mise-en-service`, fichier voisin éprouvé par `ssh-keygen -l`, état relu avant le renommage). Une AUTRE ligne d'enrôlement : 2, rien n'est touché | `{enrolement:"faite"|"deja", cle, cle_creee, cle_privee}` |
| `serveur bundle` | fetch borné, puis `coffre-service bundle` dans le conteneur si la tête du bundle n'est pas celle du clone | `{bundle:"fait"|"deja", …faits du bundle}` |
| `bascule [--retour]` | l'ex-étape 12 : exige la chaîne adoptée, l'âge neuf = celui que le registre donne à ce Mac, le temps R d'`infra` et de `serveur` fini. PREUVE AVANT : l'identité neuve ouvre `cles/secret.age` épinglé et une entrée infra tirée au hasard (sceau vérifié). Puis `cle-infra.txt` → `cle-infra.ancienne.txt`, `cle-infra.neuve.txt` → `cle-infra.txt` (lien dur puis retrait : jamais un écrasement), preuve après. Déjà basculé : `deja`. `--retour` : tant que l'ancienne identité est encore destinataire d'infra (l'ancien Portable pas révoqué) | `{bascule:"faite"|"deja"|"retour"|"retour-deja", age, preuve_avant, preuve_apres, ancienne}` |

La signature reste hors de ces gestes : la fondation est `coffre appareils fonder --plan <état>/mise-en-service/plan-fondation.json
--demande-fd N --signature-fd M` (§ 7.6, P7c), que l'app juge contre le plan montré.

### 8.4 La clé papier : un descripteur

`--cle-papier-fd N` : N ≥ 3, un TUBE ou une socket que l'app écrit puis ferme (`session.controler_descripteur` : un
fichier ordinaire ou un terminal est refusé, code 2, rien n'est lu). Jamais en argument, dans l'environnement, à l'entrée
standard ni dans un fichier : la clé vit dans un `bytearray` effacé en sortie, va à `age` par un tube (`-i /dev/fd/N`),
n'apparaît dans aucun argv parti vers l'hôte. Ce que l'app passe à `LanceurCLI` : les descripteurs 4 et 5 pour la
signature (fondation), un troisième pour la clé papier.

### 8.5 Ce qui reste hors de l'assistant

La révocation de l'ancien Portable et le nettoyage de son volume (rattrapage unique, PLAN § 9.11), la rotation E-3.
