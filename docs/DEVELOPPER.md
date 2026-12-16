# Coffre : développer

Le coffre unique de l'utilisateur : une seule source de mots de passe et de secrets, pour l'utilisateur et pour les
agents. Un service SEUL écrivain (sur le serveur), un stockage chiffré par entrée (age) versionné dans git,
des identifiants calculés sur les appareils de l'utilisateur : un même compte donne toujours le même fichier,
donc aucun doublon possible.

| Dossier | Contenu | Contrat |
|---|---|---|
| `docs/` | `FORMAT.md` (format du dépôt v1), `API.md` (portier ssh, service, codes), `EXPLOITATION.md` (ce que l'hôte fait tourner, sauvegarde, surveillance) | normatifs |
| `lib/identite/` | canon, identifiant, sceau, clair — `vecteurs.json` = spécification exécutable | FORMAT |
| `service/` | service FastAPI sur socket Unix, sans clé | API |
| `deploy/` | portier ssh, déploiement, sauvegarde, sonde de Kuma, programmation (`cron/`) | API, EXPLOITATION |
| `cli/` | la commande `coffre` du Mac (contrat de lecture tenu à l'octet) | API, FORMAT |
| `migration/` | fusion des anciennes sources, rapport de doublons | FORMAT |
| `app/` | Coffre.app : la session perso (un mot de passe, la clé gardée en mémoire verrouillée), la vue Coffre, et l'hôte natif signé qui relaie l'extension Chrome vers la session | SESSION |

Bancs de la bibliothèque (l'interpréteur épinglé du Mac est `/usr/bin/python3`) :

```bash
cd lib/identite && /usr/bin/python3 -m unittest -v tests.test_identite && python3.11 -m unittest tests.test_identite
```

Bancs du service et du déploiement (vrai bash, vrai curl, doublures de docker et de Kuma) :

```bash
python3.11 -m pytest tests/service -q -p no:cacheprovider
```

Bancs de l'app (Swift 6.3, macOS 26+) : ils ne lancent QUE la doublure de la CLI
(`app/Tests/CoffreNoyauTests/Doublure/coffre`, qui rend des empreintes de ce qu'elle reçoit) et un état
temporaire — jamais la vraie CLI, jamais l'état de `~/Library/Application Support/Coffre` :

```bash
cd app && swift test
```

La PORTE des bancs joue TOUS les bancs ci-dessus (bibliothèque sous les deux Python, service, migration et
CLI chacune en mode doublure puis en mode service réel, app Swift) sous garde-fous (`ulimit -u 2048`, environnement
vidé, HOME et TMPDIR jetables, délai dur, plafond de mémoire par banc, jamais de `pkill`) et compare le
résultat à `tests/base-attendue.json` : un rouge de plus que la base, moins de tests passés, plus de tests
sautés ou un banc qui ne se termine pas = échec. La base est aujourd'hui SANS rouge connu
(`echecs_attendus: []` partout) ; elle ne se relève que par une édition revue, jamais par la porte.
Durée mesurée le 12/11 : 54 minutes sur un Mac chargé (charge système de 50 à 180 ; les deux bancs CLI
durent 25 à 30 minutes chacun, la migration 13 à 29), deux bancs à la fois :

```bash
scripts/porte-bancs.sh                      # tout, dans l'arbre de travail
scripts/porte-bancs.sh --instantane index   # tout, sur ce qui est indexé (sans .git ni fichier non suivi)
scripts/porte-bancs.sh --bancs lib-py39,service   # un sous-ensemble, jugé contre la même base
scripts/porte-bancs.sh --releve             # ne juge pas : imprime la base observée, à relire avant de la reporter
scripts/porte-bancs.sh --autotest           # éprouve la porte elle-même (secondes) ; elle le fait aussi à chaque lancement
```

**Où la jouer** : pas sur le Mac de développement, sauf ce qui ne tourne que sur macOS. Les bancs Python se jouent
sur un serveur Linux, dans une image qui porte python 3.9 et 3.11, age et sops vérifiés par somme de contrôle, git et
ssh, et qui reproduit les chemins du Mac (`/opt/homebrew/bin/age`, `/usr/bin/python3`…). Le lanceur des mainteneurs
(`scripts/bancs/`, hors de l'arbre publié : il désigne leur serveur) extrait le commit par `git archive`, construit
l'image si besoin et joue la porte ou la campagne de mutations sur ce commit exact. Ailleurs, la même porte se joue
dans n'importe quel conteneur qui porte ces outils :

```bash
( cd cli && python3.11 -m pytest tests -q -p no:cacheprovider )   # la CLI et le serveur MCP, sur un commit extrait
python3.11 -m pytest tests/service -q -p no:cacheprovider           # le service et le déploiement
( cd app && swift test )                                            # le seul banc qui reste sur le Mac, un à la fois
```

Construire l'app signée d'une révision (instantané `git archive`, bancs rejoués dessus, signature
Developer ID sans repli, auto-vérification sur le paquet puis sur une copie altérée) ; sortie dans
`~/Library/Caches/coffre-app/<sha>/Coffre.app`, rien n'est installé :

```bash
app/construire.sh HEAD
```

Le relais Chrome (SESSION.md § 4) : `Coffre.app/Contents/Helpers/coffre-hote-natif` (bibliothèque
`CoffreRelais`, sans AppKit ni session) parle à l'app par `<état>/app.sock`. L'app ne sert que l'hôte de
son paquet (uid, jeton d'audit, exigence de signature, chemin) ; l'hôte ne relaie que pour l'extension,
lancé par Chrome, et vérifie l'app avant d'écrire. Les bancs ne l'éprouvent qu'en processus, avec des
sockets sous `/tmp/coffre-banc-*` et la doublure de la CLI ; `construire.sh` joue l'épreuve du pair sur
les binaires SIGNÉS (vrai hôte accepté, copie ad hoc refusée, socket tenue par `python3` : 0 octet).

La bascule de Chrome vers cet hôte (à faire UNE fois, l'app installée dans `/Applications`) :

```bash
app/installer-hote-chrome.sh --essai   # montre le manifeste qui serait écrit
app/installer-hote-chrome.sh           # garde l'ancien en .avant-<horodatage>, écrit le nouveau
```

Il refuse un hôte mal signé, un paquet altéré, et un manifeste actuel dont les `allowed_origins` diffèrent
du gabarit (`app/chrome/com.atelier.coffre.json.gabarit`). Retour arrière : remettre le `.avant-*`.

