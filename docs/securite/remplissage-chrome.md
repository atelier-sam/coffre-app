# Remplir dans Chrome : quand un mot de passe quitte le coffre

Avant le remplissage, la règle R2 était absolue : Chrome ne recevait que des métadonnées. Le remplissage la lève pour UN
cas, écrit ici. Tout ce qui n'est pas dans ce cas reste interdit.

## La règle

Un couple {identifiant, mot de passe} part vers Chrome si, et seulement si, toutes ces conditions tiennent :

1. **Le coffre est ouvert.** Verrouillé, l'extension le dit et n'obtient rien, pas même les noms des comptes.
2. **Un clic réel** dans la fenêtre du bouton Coffre, ou dans la liste posée au champ, qui vit dans son propre cadre. Cette liste
   est ÉTEINTE par défaut (le remplissage de Google garde la place) et se tait sur un champ déjà rempli par Chrome. Seule suite sans clic : le deuxième écran
   d'une connexion commencée par un clic (même onglet, même site, deux minutes).
3. **L'origine est celle du compte.** Elle vient de Chrome (`sender`), jamais de la page. La CLI juge : `coffre_identite.sites`,
   une seule règle pour tout le coffre, avec la liste publique des suffixes. La CLI rejuge au moment de rendre la valeur :
   un identifiant de compte envoyé seul ne vaut rien.
4. **L'utilisateur a approuvé ce site** par Touch ID ou le mot de passe du Mac depuis l'ouverture du coffre. Le verrouillage oublie
   toutes les approbations ; une absence (veille, écran verrouillé) aussi, même si le coffre reste ouvert.
5. **Un compte à la fois**, du coffre perso. Les clés de service ne se remplissent jamais ; la cible `pro` reste refusée.

La valeur va du service de fond au document exact qui a demandé (`documentId`) : une navigation entre-temps la perd, elle
ne la donne pas à la page suivante. Elle n'est écrite ni sur le disque, ni dans `chrome.storage`, ni dans un journal.

## Ce qu'est « le même site »

| Page | Compte proposé |
|---|---|
| `https`, nom public | même domaine enregistrable (`accounts.exemple.fr` et `www.exemple.fr`) ; l'hôte exact d'abord, l'autre nommé |
| `https`, hébergeur partagé (`x.github.io`, `x.vercel.app`) | l'hôte exact : la liste des suffixes les sépare |
| adresse IP, nom sans point, `.local`, `.lan`, `.internal`, `.home.arpa` | hôte ET port exacts ; `http` admis, sauf si le compte est rangé en `https` |
| `http`, nom public | rien : un réseau hostile peut servir cette page |

## Les six attaques, et ce qui les arrête

| Attaque | Parade | Prouvée par |
|---|---|---|
| **Faux site** (`exemp1e.fr`, `exemple.fr.mechant.com`) | Domaine comparé sur la forme canonique (punycode), jamais une ressemblance ni une sous-chaîne | `test_sites.py` |
| **Liste détournée** : la page la couvre, la rend transparente ou clique à notre place | Cadre d'une autre origine, racine fermée ; le clic doit être réel (`isTrusted`) ; Chrome certifie que la liste est visible et découverte (`IntersectionObserver` v2) depuis 250 ms | `parcours.mjs` |
| **Cadre étranger** : une page piégée contient le vrai site, ou l'inverse | Toute la chaîne des cadres, jusqu'à la page, doit être du même site ; sinon l'extension se tait | `test_sites.py`, `parcours.mjs` |
| **Agent qui pilote Chrome** | Touch ID au premier remplissage de chaque site ; l'hôte refuse un Chrome lancé avec un port de pilotage | `ServiceRelaisTests` |
| **Presse-papiers** lu par un autre programme | Le remplissage n'y passe jamais | lecture du code |
| **Compte éditeur volé** : une mise à jour piégée de l'extension | Livrée dans Coffre.app, signée, elle ne se met pas à jour seule. Celle du Chrome Web Store, si : activer les « importations CRX validées » AVANT la première publication, pour qu'un compte volé ne suffise pas à publier | — |

## Ce que ça ne couvre pas

- **Une page du vrai site, compromise**, lit le mot de passe qu'on y remplit, comme celui qu'on y tape. Aucun gestionnaire
  ne l'empêche.
- **Un agent qui pilote le Chrome de l'utilisateur après l'approbation d'un site** peut remplir ce site-là jusqu'au verrouillage.
- **Un sous-domaine confié à un tiers** (`boutique.exemple.fr` hébergé ailleurs) est du même site. Le compte d'un autre
  hôte est donc affiché avec son hôte, et jamais rempli sans clic.

## La trace

Chaque remplissage laisse une ligne dans le relevé des lectures (`lectures.jsonl`, geste `remplissage`), visible dans
« En direct » quand le coffre est ouvert. Les refus vont au journal du Mac (`com.atelier-sam.coffre`), sans valeur.
