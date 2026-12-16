# Sécurité

## Signaler une faille

Par un [avis de sécurité privé](../../security/advisories/new) sur ce dépôt, jamais par un ticket public. Décris ce que tu as
observé et comment le reproduire.

## Ce que Coffre protège, et comment

- **Chiffrement.** Chaque entrée est un fichier [age](https://age-encryption.org) dans un dépôt git. Le coffre perso est
  chiffré pour une clé qui ne s'ouvre qu'avec le Secure Enclave du Mac (Touch ID ou mot de passe de la session) ou avec la
  clé papier. Les clés des services (infra) sont chiffrées pour une clé de fichier de l'appareil, lisibles sans invite par
  les agents de ce Mac.
- **Intégrité.** Chaque entrée porte un sceau (HMAC) et le lien vers sa version précédente ; une version rejouée ou
  modifiée est refusée à la lecture (code 8). Les fichiers de clés sont épinglés par empreinte sur chaque appareil.
- **Pas de valeur en argument.** Une valeur passe par l'entrée standard ou un descripteur, jamais dans la ligne de
  commande, où d'autres programmes la verraient.
- **Remplissage dans Chrome.** Un mot de passe ne quitte le coffre que pour la page du site du compte, en https, après
  Touch ID, dans le cadre principal ou un cadre du même site. Les règles complètes :
  [docs/securite/remplissage-chrome.md](./docs/securite/remplissage-chrome.md).
- **Hôte natif.** L'app ne parle qu'à l'hôte de son propre paquet signé, lancé par Chrome pour l'extension Coffre ; chaque
  côté vérifie la signature de l'autre.

## Ce que Coffre ne protège pas

- Un programme qui tourne sous ton compte pendant que le coffre est ouvert peut demander une clé d'infra, comme un agent.
  Le journal le montre, il ne l'empêche pas.
- En mode « sur ce Mac », un programme sous ton compte peut effacer le dépôt chiffré. Les valeurs restent chiffrées ; garde
  une sauvegarde (Time Machine suffit).
- Les clés d'age sont classiques (X25519 et P-256). Le passage aux clés post-quantiques d'age 1.4 est prévu.
