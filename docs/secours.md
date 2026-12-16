# Secours — restaurer le coffre, et l'autorité de secours

Ce document dit quoi faire le jour où le serveur, le Mac, ou les deux ne sont plus là, et ce que la
clé papier ouvre. Il complète `FORMAT.md` § 9 (qui donne le principe) et `EXPLOITATION.md` § 2
(qui dit d'où vient le bundle). Il remplace l'ancien script `docs/secours.sh`, qui n'a jamais
existé : chaque geste est ici, à la main, avec le binaire `age` et `git` seuls.

Périmètre de cette version : **restaurer un bundle** et **dériver l'autorité de secours** (sa clé
publique). `coffre secours signer` et `coffre secours reprendre` (reprise après la perte du Mac)
dépendent des formats de transition et de la chaîne signée, et viennent après ; ils ne sont pas
décrits ici parce qu'ils n'existent pas.

## 0. Ce qu'il faut avoir

| Quoi | Où | Sert à |
|---|---|---|
| le bundle nocturne `depot.bundle` | `appdata/coffre/sauvegarde/` sur le serveur, emporté par borgmatic (`EXPLOITATION.md` § 2) | tout le coffre, chiffré |
| la **clé papier** (`AGE-SECRET-KEY-1…`) | hors de tout appareil (note verrouillée, papier) | `cles/perso.age`, donc tout le perso ; et l'autorité de secours |
| `epingles.json` (les cinq épingles racine) | la sauvegarde de l'état du Mac ; **l'emplacement hors Mac se décide à l'exercice réel (phase P6)** | savoir que le bundle est celui d'un coffre non trafiqué |
| la clé fichier infra (`cle-infra.txt`) | l'état du Mac | lire l'infra sans la clé papier |

Sans les épingles racine, la restauration fonctionne mais **n'authentifie pas la tête** : un bundle
fabriqué par quelqu'un qui contrôlait le serveur serait restauré sans un mot. La commande le dit sur
stderr (`AUCUNE épingle racine fournie`).

## 1. Où mettre la clé papier

Jamais en argument (elle se lirait dans `ps`), jamais dans un fichier, jamais saisie dans un
terminal qui l'afficherait (le défilement la garde). `coffre secours` **refuse** une entrée
standard qui est un terminal. L'idiome :

```sh
read -rs CLE            # saisie sans écho (bash et zsh)
printf '%s\n' "$CLE" | coffre secours autorite --publique
unset CLE
```

`printf` est un mot interne du shell : la clé n'apparaît dans l'`argv` d'aucun processus.

## 2. `coffre secours restaurer`

```sh
coffre secours restaurer <bundle> <dossier> [--epingle-racine <fichier|->] [--essai [--cle-infra <fichier>]]
```

1. **Refus d'un dossier non vide** (code 2) : une restauration ne se mêle à rien.
2. `git clone --mirror` du bundle dans `<dossier>`, avec `transfer.fsckObjects=true`, dans un HOME
   vide et sans configuration de git ni d'age de l'utilisateur. Un bundle illisible ou tronqué : code 8.
3. `git fsck --full --strict` sur le clone. Un échec : code 8, le dossier est dit **NON FIABLE**.
4. Affichage de la tête : empreinte du commit, nombre de commits, date du dernier. C'est la fraîcheur
   du bundle ; à comparer à ce qu'on attend.
5. Avec `--epingle-racine` (un fichier `epingles.json`, format 1 ; `-` le lit sur l'entrée
   standard, impossible avec `--essai` qui y lit la clé papier) : les cinq blobs
   `cles/perso.age`, `cles/secret.age`, `perso|infra|serveur/.age-recipients` de la tête doivent
   avoir **exactement** les empreintes épinglées. Un écart : code 8, avec le nom des fichiers en écart.
   Aux formats 2 et 3 l'épingle porte aussi la **transition** (revue AVAL R16, FORMAT § 11.5) : la tête du bundle doit
   porter EXACTEMENT cette transition (même numéro, même SHA-256 des octets de la transition `n`). Une histoire plus
   courte (un bundle ancien), plus longue, ou dont la transition `n` diffère : code 8, dossier NON FIABLE.
6. Avec `--essai`, la preuve qu'on sait **relire** le coffre restauré, sans jamais l'afficher :
   - **infra** : `cles/secret.age` par la clé fichier infra (`--cle-infra`, par défaut celle de
     l'état), puis UNE entrée infra tirée au hasard, scellée et vérifiée ;
   - **perso** : `cles/perso.age` par la **seule clé papier** (lue sur l'entrée standard, dans un
     HOME vide), puis UNE entrée perso tirée au hasard par la clé de coffre perso qu'il contient ;
   - **site** (épreuve T12, P7b) : si la tête porte `cles/site.age` (le fichier de clé des appareils
     SANS enclave, `FORMAT.md` § 12), il doit s'ouvrir par cette même clé de coffre perso et porter le
     MÊME `k_site` que `cles/perso.age`. Un `site.age` d'un autre `k_site` ferait lire le perso à un appareil
     sans enclave sous des identifiants et des sceaux faux, sans que le Mac ne s'en aperçoive : c'est le
     jour d'essai qui le voit, avant qu'on en ait besoin (code 8, « dossier NON FIABLE »). Un coffre sans
     `site.age` (d'avant la fondation de la chaîne) le dit et n'échoue pas.

   Sorties, et rien d'autre :

   ```
   essai infra : déchiffrement OK (nord/jeton), empreinte 1a2b3c4d
   essai perso : déchiffrement OK (perso/ab12cd34), empreinte 5e6f7a8b
   essai site : cles/site.age ouvert par la clé de coffre perso, même k_site que cles/perso.age
   ```

   L'**empreinte** est les huit premiers hexadécimaux du sha256 de la valeur : de quoi la comparer
   à une valeur qu'on connaît, pas de quoi retrouver une valeur qu'on ignore. Huit hexadécimaux
   (32 bits) laissent pourtant confirmer une valeur FAIBLE devinée : ne pas coller cette sortie
   dans un lieu public. Le nom perso est `perso/` + les huit premiers de l'identifiant : ni site ni
   identifiant, qui sont des données personnelles.

Codes : `0` réussi ; `2` usage (dossier non vide, bundle absent, clé papier illisible ou mal
recopiée, entrée standard qui est un terminal) ; `8` intégrité (bundle illisible, fsck, épingle
racine, clé papier qui n'ouvre pas `cles/perso.age`, sceau ou identifiant d'une entrée faux).

**Ce que `--essai` ne prouve pas** : que toutes les entrées se déchiffrent (une seule par magasin
est tirée), que la chaîne `precedent` est intacte (FORMAT § 6, étape 5 : non rejouée), que le bundle est
le plus récent possible. Il prouve que les clés, les formats et le sceau d'au moins une entrée de chaque
magasin sont d'accord.

L'essai infra exige la clé fichier infra. Si le Mac est perdu avec elle, les entrées infra
restent lisibles par la clé de coffre perso (elle est destinataire d'infra) : voir § 3.

## 3. Restaurer avec `age` et `git` seuls

Aucune ligne de ce paragraphe n'appelle `coffre`. Les noms ci-dessous sont ceux de `FORMAT.md` § 1.

```sh
git clone --mirror depot.bundle restauration
git -C restauration fsck --full --strict
```

**Les épingles** (à comparer aux cinq valeurs de `epingles.json`) :

```sh
for c in cles/perso.age cles/secret.age perso/.age-recipients infra/.age-recipients serveur/.age-recipients; do
  printf '%-26s %s\n' "$c" "$(git -C restauration rev-parse "refs/heads/main:$c")"
done
```

**L'infra, par la clé fichier infra** (`cle-infra.txt`, un fichier d'identité age) :

```sh
# les NOMS d'abord (service: et champ:), sans afficher une valeur
for f in $(git -C restauration ls-tree -r --name-only refs/heads/main infra/ | grep '\.age$'); do
  printf '%s  ' "$f"
  git -C restauration show "refs/heads/main:$f" | age -d -i cle-infra.txt | grep -E '^(service|champ): ' | tr '\n' ' '
  echo
done

# UNE valeur, volontairement (la dernière ligne décode `valeur64`) :
git -C restauration show refs/heads/main:infra/ab/<id>.age | age -d -i cle-infra.txt | sed -n 's/^valeur64: //p' | base64 -d
```

**Le perso, par la seule clé papier** (jamais de fichier : le substitut de processus donne un
descripteur) :

```sh
read -rs CLE
CLE_PERSO=$(git -C restauration show refs/heads/main:cles/perso.age \
  | age -d -i <(printf '%s\n' "$CLE") \
  | sed -n 's/.*"cle_coffre_perso": *"\([^"]*\)".*/\1/p')
unset CLE

# les entrées perso : site et identifiant sont dans le clair de chaque entrée
for f in $(git -C restauration ls-tree -r --name-only refs/heads/main perso/ | grep '\.age$'); do
  git -C restauration show "refs/heads/main:$f" | age -d -i <(printf '%s\n' "$CLE_PERSO") | grep -E '^(site|login|nom): '
done

# UNE valeur : même commande, et `sed -n 's/^valeur64: //p' | base64 -d`
unset CLE_PERSO
```

**L'infra sans la clé fichier** (le Mac est perdu avec elle) : `infra/.age-recipients` contient la clé
de coffre perso. Les mêmes commandes avec `-i <(printf '%s\n' "$CLE_PERSO")` à la place de
`-i cle-infra.txt` ouvrent les entrées infra. Une entrée se retrouve **par son nom** en
déchiffrant tout le magasin et en cherchant les lignes `service:` / `champ:` ou `site:` : l'identifiant
est un HMAC, qu'on ne recalcule qu'avec `k_site` ou `k_secret`.

Le clair d'une entrée est décrit à `FORMAT.md` § 5 : ligne 0 = la valeur quand elle tient sur
une ligne, puis des lignes `clé: valeur`, `valeur64` = la valeur exacte.

## 4. L'autorité de secours

```sh
printf '%s\n' "$CLE" | coffre secours autorite --publique
ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAA… coffre-secours
```

C'est une clé **dérivée** de la clé papier, pas une clé stockée. La dérivation est figée :

```
ikm    = les 32 octets décodés de la clé papier (Bech32 d'origine, AGE-SECRET-KEY-1…)
graine = HKDF-SHA256 (RFC 5869) de ikm
         sel  = 32 octets nuls
         info = "coffre/v1/autorite-secours" (ASCII, sans octet nul final)
         L    = 32
clé    = Ed25519 (RFC 8032) de cette graine ; publique = 32 octets, écrite au format
         de clé publique OpenSSH (chaîne « ssh-ed25519 » puis chaîne de 32 octets, base64)
```

Un moyen de vérifier une seconde implémentation, avec une clé de TEST (les octets 0 à 31, jamais
utilisée pour autre chose) :

```
AGE-SECRET-KEY-1QQQSYQCYQ5RQWZQFPG9SCRGWPUGPZYSNZS23V9CCRYDPK8QARC0SWRYDWG
graine   025b963d0273b467074549739a8b73f6472ef2d6d2a97d06b72f94affa698f75
publique 6de3ed69a306551ee0be208adc0394892e8f88b8bd68ce85711a4ed935b88b9d
ssh      ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIG3j7WmjBlUe4L4gitwDlIkuj4i4vWjOhXEaTtk1uIud coffre-secours
```

Si la dérivation change un jour, l'autorité enregistrée dans un coffre change d'identité : c'est
pourquoi `info` porte une version (`coffre/v1/…`) et qu'un banc fige cette valeur.

**Pourquoi dérivée et non rangée dans `cles/perso.age`.** `cles/perso.age` est lisible par
l'enclave du Mac, donc, après une invite, par tout agent qui tourne sous le compte de l'utilisateur. Y ranger une clé
de signature en ferait une autorité que cet agent pourrait utiliser : la propriété « un agent du Mac
ne peut pas signer l'autorité de secours » tomberait. Le clair de `cles/perso.age` a donc **exactement**
les clés `format`, `cle_coffre_perso`, `k_site` (un banc le vérifie à chaque cérémonie).

**Limites, dites une fois.** L'Ed25519 de `cli/coffre_cli/ed25519_secours.py` est du Python pur
(`cryptography` n'est pas dans le Python 3.9 du système, et `ssh-keygen` exige une clé privée
posée sur disque, ce que la règle « la graine ne touche jamais le disque » interdit) :
- il est vérifié contre les cinq vecteurs de la RFC 8032 § 7.1 et par `ssh-keygen -Y verify`,
  mais n'est **pas à temps constant** : on l'emploie hors ligne, sur la machine de l'utilisateur, pour une
  opération manuelle ;
- la graine et la clé papier sont tenues en mémoire dans des `bytearray` remis à zéro dès qu'ils
  ne servent plus. C'est **au mieux** : Python garde des copies (chaînes, entiers, condensats) que
  rien n'efface. Ce n'est pas une garantie contre quelqu'un qui lit la mémoire du processus.
