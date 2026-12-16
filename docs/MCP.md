# Coffre — serveur MCP par appareil (`coffre-mcp`)

Un agent qui n'a pas de terminal (une plateforme d'agents, un autre appareil) ou qui préfère un outil à une commande (Claude Code) lit et
écrit les secrets de l'INFRA, et, si l'appareil a le perso, les comptes du coffre PERSO, par un serveur MCP que cet appareil lance. Le contrat (outils, garanties, protocole) est à
`API.md` § 7.7 ; ce document dit comment le brancher, ce qu'il fait de ce que l'appareil a le droit de faire, et ce qu'il
ne fera jamais.

## 1. Ce que c'est, et ce que ce n'est pas

`cli/coffre-mcp` est un serveur MCP **stdio** (JSON-RPC 2.0, un message par ligne). Il ne contient aucune logique de coffre :
il lance la CLI `coffre` de l'appareil (`cli/coffre`) comme sous-processus et rend ce qu'elle rend. La clé de l'appareil, le
clone, la vérification des sceaux et des chaînes, le portier et le service sont ceux de la CLI. Pas d'HTTP : une liaison
réseau d'un serveur de secrets serait une surface de plus, et stdio suffit à tous les clients visés.

**Ce n'est pas une barrière de sécurité.** Ce que l'appareil peut faire, le PORTIER et le SERVICE le décident (`API.md`
§ 7.2). Le serveur MCP n'annonce que les outils que l'appareil a le droit d'employer, pour qu'un agent ne perde pas ses tours sur
des refus, et il ne l'élargit jamais. Qui peut lancer `coffre-mcp` peut déjà lancer `coffre` : donner ce serveur à un agent,
c'est lui donner les capacités de CET appareil — ni plus, ni moins. Pour lui en donner moins, on lui désigne un appareil moins
doté (une fiche à part dans le registre) ou on restreint avec `--capacites`.

Ce que le serveur ne fait **jamais** :

- approuver ou révoquer un appareil : cela exige la signature d'une autorité, qui vit dans Coffre.app. `coffre_autoriser`
  PRÉPARE un résumé (nom, code, capacités demandées) que l'utilisateur compare dans Coffre.app → Appareils ;
- écrire le magasin `serveur` (`ecrire:serveur` : aucun outil, aucun écrivain côté CLI) ; ni supprimer, ni rechiffrer, ni
  toucher aux clés, ni choisir la PORTE du perso (§ 6) ;
- mettre une valeur dans un argument de commande, un message d'erreur, le stderr ou un presse-papier ;
- relayer à l'agent un texte libre écrit par un tiers (nom ou motif d'une demande d'accès, champ du journal) : tout passe par
  une forme close.

## 2. Brancher un client

### Claude Code (sur le Mac)

```sh
claude mcp add coffre -- <paquet>/cli/coffre-mcp
# restreindre : ne garder que la lecture et le journal
claude mcp add coffre -- <paquet>/cli/coffre-mcp --capacites lire:infra,journal
```

`<paquet>` est le dossier du dépôt déployé sur le Mac (là où `cli/coffre` est épinglé). Le serveur trouve la CLI voisine ; `--coffre
CHEMIN` en désigne une autre. Vérifier : `/mcp` doit lister `coffre` avec ses outils, et l'outil `coffre_etat` dit qui est
l'appareil.

### Un conteneur d'agent (plateforme d'agents, autre appareil)

Le conteneur doit porter, comme tout appareil du coffre :

1. le paquet `cli/` (la CLI, `coffre_mcp/` et `lib/identite/`) et un `python3` ≥ 3.9 (`/usr/bin/python3` ; le lanceur s'en sert tel quel) ;
2. la clé ssh de l'appareil, et sa partie publique à côté (`<COFFRE_SSH_CLE>.pub`) : c'est elle que `coffre appareils moi` cherche dans
   le registre — pas un nom déclaré ;
3. sa configuration : `COFFRE_ETAT` (son dossier d'état : clone et épingles), `COFFRE_SSH_CLE`, `COFFRE_HOTE`, et si besoin
   `COFFRE_SSH`, `COFFRE_SSH_CONTROLE`. Le serveur ne transmet à la CLI que ces variables `COFFRE_*` (liste positive,
   `coffre_mcp/lanceur.py`) : le reste de l'environnement de l'agent n'est pas lu ;
4. l'adoption de la chaîne d'autorités, une fois : `coffre appareils adopter --ancre <ancre>` (l'ancre est lue dans Coffre.app, jamais
   dans le dépôt). Tant qu'elle manque, l'appareil est « avant adoption » (§ 3).

Déclaration côté client MCP, au format habituel (ici, JSON) :

```json
{"mcpServers": {"coffre": {"command": "/opt/coffre/cli/coffre-mcp", "args": ["--capacites", "lire:infra"],
                           "env": {"COFFRE_ETAT": "/data/coffre", "COFFRE_SSH_CLE": "/data/coffre/ssh/coffre-agent",
                                   "COFFRE_HOTE": "root@10.0.0.5"}}}}
```

Un appareil neuf se fait connaître par `coffre demander-acces <nom> --ancre <ancre>` ; l'utilisateur l'approuve dans Coffre.app. Le serveur MCP
n'a pas de rôle dans cette cérémonie (sauf `coffre_demandes` / `coffre_autoriser` pour un appareil qui a la capacité `autoriser`).

Vérification à la main, sans client :

```sh
printf '%s\n' \
  '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"main","version":"0"}}}' \
  '{"jsonrpc":"2.0","method":"notifications/initialized"}' \
  '{"jsonrpc":"2.0","id":2,"method":"tools/list"}' | <paquet>/cli/coffre-mcp
```

Deux réponses JSON (la liste des outils annoncés) ; `stdout` ne porte que du JSON-RPC, les diagnostics vont sur `stderr`.

## 3. Quelles capacités, d'où elles viennent

| État de l'appareil | Capacités effectives | `coffre_etat.source` |
|---|---|---|
| Chaîne NON adoptée (avant la cérémonie) | `--capacites` du lancement (défaut `lire:infra`) | `lancement` |
| Adoptée, clé ssh de l'appareil dans le registre, fiche active | celles du **registre vérifié**, restreintes par `--capacites` s'il est donné | `registre vérifié` |
| Adoptée, clé inconnue du registre, fiche révoquée, `.pub` illisible, ou lecture refusée par le portier | **aucune** : seul `coffre_etat` reste | `registre vérifié` |
| `coffre appareils moi` échoue (délai, code, sortie illisible) | **aucune** (fermé par défaut), motif dit | `indéterminée` |

`--capacites` après l'adoption ne fait que **restreindre** (intersection avec le registre) : un registre qui s'élargit n'élargit
pas ce que le lancement a posé. Un nom hors du jeu fermé refuse le lancement (code 2) : une faute de frappe ne doit pas passer
pour « aucune capacité ». Avant l'adoption, un `--capacites` donné EXPLICITEMENT borne aussi les lectures : `--capacites lire:infra`
ne lit que `infra` (sans `--capacites`, le défaut `lire:infra` n'est qu'une annonce et ne borne rien : l'ancien monde lisait
`infra` et `serveur` par les mêmes outils).

Les outils annoncés, par capacité : `lire:infra` → `coffre_services`, `coffre_champs`, `coffre_lire`, `coffre_2fa` ;
`ecrire:infra` → `coffre_ecrire`, `coffre_2fa_ecrire`, `coffre_generer` ; `lire:perso` → `coffre_perso_chercher`, `coffre_perso_lire` ; `ecrire:perso` → `coffre_perso_ecrire` ;
`journal` → `coffre_journal` ; `autoriser` → `coffre_demandes`, `coffre_autoriser` ; `coffre_etat` toujours. Un outil perso est
annoncé SI ET SEULEMENT SI sa capacité est effective ; `ecrire:serveur` n'a aucun outil (`coffre_etat.sans_outil` le dit), et
`lire:serveur` n'en a pas de propre.

**Rafraîchissement.** Paresseux, sans fil de fond : à chaque `tools/list`, à chaque `coffre_etat`, et avant tout autre appel dès que
l'état a plus de 60 s. Chaque rafraîchissement lance `coffre appareils moi --json --synchroniser`, qui fait au plus UN fetch par
`COFFRE_INTERVALLE_FETCH` (30 s par défaut) : une révocation est donc vue au plus tard de l'ordre d'une minute, et immédiatement
au `tools/list` suivant si le dernier fetch a plus de 30 s. Quand l'ensemble des outils change, le serveur envoie
`notifications/tools/list_changed` après sa réponse. Un client qui ne rappelle jamais `tools/list` garde sa vieille liste, mais
un appel d'un outil devenu interdit est refusé sans rien lancer (et, de toute façon, par le portier).

## 4. Les outils

| Outil | Entrées | Rend |
|---|---|---|
| `coffre_etat` | — | `appareil`, `actif`, `source`, `capacites`, `outils`, `sans_outil`, `motif` |
| `coffre_services` | — | `services` : les noms |
| `coffre_champs` | `service` | `service`, `champs` : les noms |
| `coffre_lire` | `service`, `champ` | le texte du résultat EST la valeur ; `structuredContent` : `service`, `champ`, `octets` |
| `coffre_ecrire` | `service`, `champ`, `valeur` (UTF-8, ≤ 64 Kio), `ecraser` (défaut non), `motif` (**obligatoire**, 3 à 300 caractères, une ligne) | `service`, `champ`, `octets` ; un champ existant n'est remplacé qu'avec `ecraser: true` ; écriture SIGNÉE (§ 4.1) |
| `coffre_2fa` | `service`, `champ` (si plusieurs graines) | le texte EST le code du moment ; `service`, `champ`, `reste_s`, `periode_s` |
| `coffre_2fa_ecrire` | `service`, `champ` (défaut `totp`), `graine` (base32 ou `otpauth://totp/…`), `ecraser`, `motif` | le texte EST le code à saisir pour confirmer l'activation |
| `coffre_generer` | `service`, `champ`, `longueur` (12 à 128, défaut 28), `ecraser`, `motif` | `service`, `champ` ; le mot de passe créé n'est pas affiché |
| `coffre_perso_chercher` | `requete` (2 à 200 caractères) | au plus 25 comptes perso : `id` (opaque, 32 hexadécimaux), `name`, `username`, `url` — des DONNÉES du coffre, jamais un mot de passe ; `total` |
| `coffre_perso_lire` | `id` (rendu par `coffre_perso_chercher`) | le texte du résultat EST le mot de passe ; `structuredContent` : `id`, `octets` |
| `coffre_perso_ecrire` | `url` (http ou https), `identifiant` (facultatif : un site sans identifiant), `valeur` (≤ 64 Kio), `note` (facultative, ≤ 16 Kio), `motif` (**obligatoire**, comme `coffre_ecrire`) | `id`, `cree`, `octets` ; crée le compte ou REMPLACE le mot de passe de celui qui existe pour cet hôte et cet identifiant (l'ancienne valeur reste dans l'historique du coffre) ; écriture SIGNÉE (§ 4.1) |
| `coffre_journal` | `depuis` (ISO 8601 AVEC fuseau, défaut : 24 h), `limite` (1 à 500, défaut 100) | les `limite` événements les plus récents : `ts`, `appareil`, `action`, `magasin`, `id8`, `version`, `commit`, `statut` — jamais un nom ni une valeur ; `total`, `affiches` |
| `coffre_demandes` | — | la file : `id`, `nom`, `capacites_demandees`, `code`, `valide`, `depuis_s`, `origine` |
| `coffre_autoriser` | `demande` (identifiant ou nom) | nom, code `XXXX-XXXX`, capacités demandées et l'instruction pour l'utilisateur. N'approuve RIEN |

Les noms de service et de champ suivent la règle du coffre (`[a-z0-9_.-]+`) ; un nom invalide, ou qui serait pris pour une
commande de la CLI (`add`, `journal`, `journal-service`…), est refusé AVANT tout lancement, sans être répété dans le message.

### 4.1 Les écritures sont signées

La CLI refuse toute écriture sans `--auteur` ET `--motif` (`API.md` § 4, `cli/coffre_cli/attribution.py`) : seul
L'utilisateur en est dispensé, en prouvant qu'il est l'utilisateur (session de Coffre.app, `--par-moi`). Un serveur MCP n'a aucune preuve de ce genre :
`coffre_ecrire` et `coffre_perso_ecrire` écrivent donc TOUJOURS comme un agent, signé, et l'utilisateur lit la signature dans le journal
de Coffre.app. Les deux moitiés ne viennent pas de la même main :

- **`motif`** vient de l'agent : paramètre OBLIGATOIRE de l'outil, la raison réelle de l'écriture (une phrase, 3 à 300
  caractères, une seule ligne, sans valeur secrète ; l'outil le lui dit). Jugé par la fonction de la CLI : un motif que la
  CLI refuserait est refusé ici, avant tout lancement.
- **`auteur`** n'est PAS demandé à l'agent, il est DÉRIVÉ : `<client>/<projet>`, où `<client>` est le `clientInfo.name` du
  handshake `initialize` (posé par l'application cliente, pas par le modèle), ramené à `[a-z0-9._-]` en 32 caractères au plus
  (`Claude Code` → `claude-code`), et `<projet>` le nom du dossier courant du serveur (celui où l'agent travaille, 40
  caractères au plus, `sans-projet` à la racine). Exemple : `claude-code/halo-web`. Sans `clientInfo` exploitable :
  `agent-mcp/<projet>`. Relu à chaque `initialize`.

Un agent ne peut donc ni se faire passer pour un autre écrivain ni signer « l'utilisateur » : ce qu'il tape n'entre jamais dans l'auteur. Si
la forme dérivée est refusée (un client qui porterait un nom du propriétaire…), l'outil rend un refus `signature refusée : …` — **rien n'a été
lancé**, jamais une écriture non signée, jamais un repli sur l'utilisateur. La grammaire n'est pas recopiée : `coffre_mcp/signature.py`
appelle `coffre_cli.attribution.declaree`, la fonction même de la CLI, avec le propriétaire lu par
`attribution.proprietaire_de` sur l'environnement que la CLI recevra (même état, même `COFFRE_AUTEUR`) ; c'est le SEUL import de la CLI que fait ce paquet (le
reste la pilote par sous-processus), et `tests/test_mcp_signature.py` rougit si un autre apparaît.

Le LIEU est scellé par la CLI (`contexte.lieu_de_l_ecrivain`) : le dossier du serveur, et la session d'agent qui l'a lancé, trouvée
en remontant les parents (CLI → `coffre-mcp` → `claude`) : la remontée traverse le serveur, qui n'est pas un agent, jusqu'au
premier `claude`, `codex` ou `hermes` (prouvé de bout en bout par `test_mcp_bout_en_bout.py`, `TestSignatureDeBoutEnBout`).

Une erreur d'outil est un résultat `isError: true` avec un message français du serveur (jamais le stderr brut de la CLI) :
un champ absent, un champ qui existe déjà (`ecraser=true` pour le remplacer), une capacité refusée (code 11 de la CLI), « connexion
impossible : rien n'a été envoyé » (3), « issue INCONNUE : relire avec coffre_lire avant toute réécriture » (5, ou un délai pendant
une écriture), un contrôle d'intégrité échoué (8 : le contenu du coffre ne doit pas être cru, prévenir l'utilisateur). Le code de sortie de
la CLI (`API.md` § 4) fait le choix du message ; le stderr de la CLI n'est jamais relayé.

## 5. Les valeurs

- **Lecture** : la valeur n'est QUE dans le résultat de `coffre_lire` ou `coffre_perso_lire`, une fois. L'agent doit l'employer là où elle sert et ne pas la
  répéter (le texte de l'outil le lui dit). Les fins de ligne FINALES ne sont pas conservées (la CLI les retire, `API.md` § 4) ; une
  valeur qui n'est pas de l'UTF-8, ou qui ne porte pas le `\n` final attendu, est refusée plutôt que rendue altérée.
- **Écriture** : la valeur voyage sur l'entrée standard de la CLI (`add --from-stdin`), jamais dans l'argv — on ne la voit ni dans
  `ps` ni dans un journal de commandes. Sans `ecraser`, un champ existant n'est pas touché. Le résultat ne rend pas la valeur.
  Pour le perso, le mot de passe et la note passent par `site-add --champs-stdin` (JSON `{"password", "note"?}`) ; l'adresse et
  l'identifiant de connexion sont dans l'argv (ce sont des métadonnées, que `coffre_perso_chercher` rend aussi) ; la REQUÊTE de
  `coffre_perso_chercher` passe par `site-find --requete-stdin` (un nom de site se lit dans `ps`, et un nom qui commence par « - »
  serait pris pour une option). Il n'y a pas de `ecraser` pour le perso : `site-add` met à jour le compte qui couvre déjà cet hôte et
  cet identifiant, et le résultat dit `cree: false`.
- **Texte venu du coffre perso.** Le nom, l'identifiant de connexion et l'adresse d'un compte ont pu être capturés depuis une page
  web : ce sont des données écrites par un tiers. Le serveur les relit selon une forme close (au plus 25 comptes, quatre clés
  exactement, `id` hexadécimal de 32 caractères, textes de 512 caractères au plus et sans caractère de contrôle ; tout le reste
  rend « sortie inattendue » sans rien relayer) et dit à l'agent que ce sont des données et non des instructions. La borne
  réduit le champ d'une injection, elle ne le supprime pas : un agent ne doit pas obéir à un nom de compte.
- Le serveur n'écrit rien sur disque, ne garde aucune valeur entre deux appels et force `COFFRE_NO_CLIP=1` chez la CLI.

## 6. Limites connues

- **Une requête à la fois.** Le serveur traite les requêtes dans l'ordre : une lecture lente (30 s au plus, 120 s en écriture)
  retient les suivantes, `ping` compris. `notifications/cancelled` est ignorée.
- **L'échéance atteint les petits-enfants** (revue AVAL R17). La borne d'un appel envoie SIGTERM au groupe de la CLI, puis
  SIGKILL une seconde plus tard ; la CLI met ses propres sous-processus (`git`, `age`, `ssh`) dans de NOUVEAUX groupes, que
  ce signal n'atteignait pas. Sur SIGTERM la CLI signale donc d'abord chacun de ses groupes enfants (grâce de 0,3 s, puis
  SIGKILL) avant de mourir elle-même de ce signal : rien ne survit au délai, même un `git` bloqué sur un verrou.
- **Écriture et arrêt brutal.** SIGTERM arrête proprement (le sous-processus d'écriture est tué avec le serveur, jamais
  orphelin). Un SIGKILL du serveur (OOM, conteneur arrêté sans délai) en plein envoi de la valeur — fenêtre étroite : la valeur
  tient dans le tube d'un seul coup, sauf si le tube est plus petit qu'elle — fermerait l'entrée de la CLI sur une valeur
  TRONQUÉE, et `coffre add` lit jusqu'à la fin de l'entrée sans pouvoir le savoir. Après un arrêt brutal pendant une écriture,
  relire le champ avant de croire qu'elle a eu lieu. Dette connue (`add` n'a pas de longueur annoncée), hors de cette phase.
- **La porte du perso est celle de la CLI, pas celle du serveur.** `coffre_perso_*` lancent `site-find`, `reveal --target perso`,
  `site-add`, qui ouvrent le perso par la porte que l'appareil a (`FORMAT.md` § 12) : sur un Mac, l'ENCLAVE si son fichier
  d'identité existe (le serveur ne transmet pas `COFFRE_IDENTITE_ENCLAVE` : c'est le chemin PAR DÉFAUT du dossier d'état qui
  décide — un Mac dont l'enclave est ailleurs, par cette variable, n'a donc pas d'enclave vue d'ici et tombe sur la porte
  appareil ; avec l'enclave au chemin par défaut, **Touch ID s'affiche** à chaque ouverture et attend l'utilisateur, 30 s en
  lecture au plus) ; sinon la
  PORTE APPAREIL (`cles/site.age`, ouvert par la clé de l'appareil), sans invite — celle d'un conteneur d'agent. Un refus ne se
  rattrape jamais par l'autre porte. Aucun outil n'ouvre, ne ferme ni ne choisit une session perso (`COFFRE_BORNE_SESSION`
  n'est pas transmis).
- **Révocation et `k_site`.** Révoquer un appareil ne tourne ni `k_site` ni `k_secret` (décision D5) : un appareil révoqué
  qui avait une copie de `cles/site.age` d'avant la révocation garde de quoi déchiffrer les entrées de cette époque ; ce que la
  révocation retire, c'est l'accès au dépôt et les destinataires des écritures suivantes. Le rapport de `revoquer` le dit.
- **Fenêtre d'approbation.** Entre l'approbation d'un appareil et le rechiffrement du perso à son intention (`coffre rechiffrer
  perso`), `coffre_perso_*` échoue sur lui avec le message « rechiffrement du perso pas encore fait pour cet appareil ? ».
- **Journal** : au plus 500 événements rendus (les plus récents) ; plus de 200 000 dans la fenêtre demandée est refusé par le
  service (réduire `depuis`).
- **Python** : 3.9 au moins (bibliothèque standard seule, plus `lib/identite`, partagée avec la CLI). Aucune dépendance tierce.

## 7. Livraison (geste de l'utilisateur)

`cli/installer --commit <sha40>` pose `coffre-mcp` comme `coffre` : exécutable dans le paquet en lecture seule, fumée
(`coffre-mcp --aide`, aucune CLI ni réseau) AVANT toute bascule, puis lien atomique `~/.local/bin/coffre-mcp` vers le MÊME paquet,
basculé juste avant `coffre`. Le journal `~/.local/share/coffre/installations.log` porte une ligne `mcp actif=… retour=…` (le
geste qui rétablit le lien précédent) avant celle de `coffre`. Activer un paquet d'avant P7 (sans `cli/coffre-mcp`) laisse le lien
`coffre-mcp` intact (ligne `mcp absent-du-paquet=…`) : ce serveur pilote la CLI voisine de son propre paquet, il reste cohérent.
Bancs : `cli/tests/test_installer.py` (lien, fumée en échec ⇒ rien basculé, paquet sans serveur).

## 8. Où est le code

- `cli/coffre-mcp` : le lanceur ; `cli/coffre_mcp/` : `protocole.py` (JSON-RPC, MCP), `outils.py` (catalogue et validation),
  `capacites.py` (qui est cet appareil), `lanceur.py` (le sous-processus borné), `schema.py` (validation des arguments),
  `signature.py` (l'auteur dérivé et le motif des écritures, § 4.1).
- La CLI qu'il pilote : `coffre appareils moi`, `coffre journal-service` (`cli/coffre_cli/appareils.py`, `journal_service.py`).
- Bancs : `cli/tests/test_mcp_*.py` (protocole, outils, capacités, lanceur, bout en bout contre la CLI d'un monde jetable),
  `test_mcp_signature.py` (la signature), `test_journal_service.py`, `test_appareils.py` (`TestMoi`).
