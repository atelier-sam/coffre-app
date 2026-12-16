# Confidentialité

*Coffre.app et l'extension Coffre pour Chrome.* [English below](#english)

Coffre n'a ni compte en ligne, ni serveur de l'éditeur, ni mesure d'audience, ni publicité. Tes données vont sur ton Mac,
ou sur le serveur que tu as choisi toi-même, et nulle part ailleurs.

## L'app

Le coffre est chiffré sur le disque. Coffre.app appelle un seul service extérieur, et seulement quand tu lances les
vérifications : [Have I Been Pwned](https://haveibeenpwned.com/Passwords), en k-anonymat. Pour chaque mot de passe, seuls
les cinq premiers caractères de son empreinte SHA-1 partent ; la comparaison se fait sur ton Mac. Le bouton « Changer »
ouvre la page de changement du site concerné dans ton navigateur.

## L'extension

L'extension lit, sur les pages que tu ouvres, les champs de connexion, les formulaires que tu envoies et les clés que tu
copies, dans le seul but de remplir une connexion ou de te proposer de la ranger. Ces données vont à Coffre.app, sur ton
Mac, par la messagerie native de Chrome, et à personne d'autre.

Ce que tu n'as pas encore rangé reste en mémoire jusqu'à la fermeture de Chrome. Sur le disque, Chrome ne garde que tes
réglages et des noms : les sites où tu as choisi « Jamais ici », les comptes déjà rangés et ceux que tu as laissés de côté.
Retirer l'extension efface tout cela.

## Contact

Une question : ouvre un ticket sur ce dépôt.

---

## English

Coffre has no online account, no publisher server, no analytics and no advertising. Your data stays on your Mac, or on the
server you chose yourself.

**The app** keeps the vault encrypted on disk. It calls one outside service, only when you run the checks: Have I Been
Pwned, with k-anonymity (only the first five characters of each password's SHA-1 hash leave the Mac).

**The extension** reads login fields, the forms you submit and the keys you copy on the pages you open, only to fill a login
or to offer to save it. That data goes to Coffre.app on your Mac through Chrome native messaging, and to no one else. Unsaved
captures stay in memory until Chrome closes. On disk, Chrome keeps only your settings and names (sites set to "Never here",
saved accounts, dismissed accounts). Removing the extension erases them.
