# Coffre

*Gestionnaire de mots de passe et de clés pour macOS.* [English version](./README.en.md)

Coffre range tes mots de passe de sites, tes clés d'API et tes codes à deux facteurs dans un coffre chiffré qui vit sur ton
Mac, ou sur un serveur à toi. Il s'ouvre avec Touch ID. Une extension Chrome remplit tes connexions et range les clés que
tu copies. Les agents (Claude Code, Codex, tes scripts) s'en servent aussi, par une commande et un serveur MCP, sans voir
les valeurs quand ils n'en ont pas besoin.

## Installer

1. Télécharge `Coffre-<version>.dmg` dans la [dernière version](../../releases/latest), ouvre-le et glisse Coffre dans
   Applications. L'app est signée et notarisée par Apple.
2. Ouvre Coffre. Au premier lancement, il te demande où vit ton coffre :
   - **sur ce Mac** : Coffre crée la clé de ce Mac dans le Secure Enclave, te montre ta clé papier (à noter ou imprimer,
     c'est ton secours) et crée le coffre. Rien d'autre à installer ;
   - **sur un serveur** : tu donnes son adresse ssh, puis tu demandes l'accès depuis la page Appareils.
3. Si les outils de ligne de commande d'Apple manquent, Coffre ouvre l'installation d'Apple et continue seul ensuite.

macOS 26 ou plus récent, Mac avec Secure Enclave (Apple Silicon ou puce T2).

## Ce que fait Coffre

- **Mots de passe, clés et codes 2FA.** Un code 2FA s'ajoute par son QR code ou sa clé en texte ; Coffre affiche le code
  du moment.
- **Chrome.** Le bouton Coffre remplit la page ouverte après Touch ID. Une clé d'API copiée sur la page de son fournisseur
  se range en un clic, et Coffre se tait quand il l'a déjà, même sous un autre nom. Le remplissage de Google reste devant :
  Coffre ne se superpose à lui que si tu l'allumes dans les réglages de l'extension.
- **Vérifications.** Les mots de passe fuités sont repérés par [Have I Been Pwned](https://haveibeenpwned.com/Passwords)
  en k-anonymat (seuls cinq caractères d'une empreinte quittent le Mac), avec un bouton qui ouvre la page de changement du
  site. Les comptes que Chrome connaît et pas Coffre s'importent d'un clic.
- **Journal.** Chaque modification et chaque lecture par un agent est gardée, avec qui l'a faite et pourquoi.
- **Agents.** `coffre <service> <champ>` lit une clé, `coffre executer` lance un programme avec ses clés sans les montrer,
  `coffre generer` crée un mot de passe sans l'afficher. Un agent signe chaque écriture (`--auteur`, `--motif`).

## Comment c'est protégé

Chaque entrée est un fichier chiffré par [age](https://age-encryption.org), versionné dans git : rien ne s'efface, chaque
version reste lisible dans l'historique. Le nom d'une entrée est calculé à partir d'une clé du coffre, si bien qu'un même
compte donne toujours le même fichier, sans doublon. La clé de ton coffre perso ne s'ouvre qu'avec le Secure Enclave de
ton Mac (Touch ID) ou ta clé papier. Une valeur ne passe jamais en argument d'une commande. Détails :
[SECURITY.md](./SECURITY.md) et [docs/FORMAT.md](./docs/FORMAT.md).

## Confidentialité

Coffre n'a ni compte en ligne, ni mesure d'audience, ni publicité. Voir [PRIVACY.md](./PRIVACY.md).

## Développer

[docs/DEVELOPPER.md](./docs/DEVELOPPER.md) : les dossiers, les bancs, la construction de l'app signée.

## Licence

[MIT](./LICENSE). Coffre embarque [age](https://github.com/FiloSottile/age) (BSD 3 clauses) et
[age-plugin-se](https://github.com/remko/age-plugin-se) (MIT).
