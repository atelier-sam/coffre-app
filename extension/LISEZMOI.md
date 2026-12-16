# Coffre pour Chrome

Remplit une connexion depuis le coffre, et propose de ranger une clé qu'on vient de copier ou un compte dont la connexion
vient de réussir. JavaScript sans étape de construction ; elle est livrée DANS Coffre.app
(`Contents/Resources/Coffre pour Chrome`) et se pose depuis la page Chrome de l'app.

- `detecteur.js` : ce qui ressemble à une clé, à une connexion, sous quel nom (fonctions pures).
- `contenu.js` : regarde la page (copie, formulaires, réussite), montre la carte. `cadre.*` : la carte. `fenetre.*` : la fenêtre du bouton
  (comptes de la page, clé à ranger, réglages).
- `reglages.js` : ce qui est allumé. Par défaut, rien dans les champs ni après une connexion : Google d'abord.
- `remplir.js` : dit où est la connexion, écrit le couple reçu ; si le réglage est allumé, montre la liste (`menu.*`) au champ.
- `incrustation.js` : le cadre posé sur la page, commun à la carte et à la liste.
- `fond.js` : garde les captures en mémoire de session, parle à l'hôte natif. `fond-remplir.js` : le remplissage.

Ce qui ne bouge pas : aucune valeur ni empreinte sur le disque (`chrome.storage.local` ne garde que des noms de sites et
d'identifiants) ; un couple ne quitte le coffre que dans le cas écrit dans `docs/securite/remplissage-chrome.md`, et n'est
gardé nulle part ; la page ne voit ni la carte ni la liste ; la bulle de Chrome et les mots de passe d'Apple ne sont jamais
bloqués. Le flou d'une incrustation reste un FRÈRE de son cadre : dans un filtre, Chrome ne certifie plus la liste visible
et tous les clics sont refusés.

Essai : `COFFRE_BANC_HOTE=<hôte ssh avec docker> extension/banc/jouer.sh [dossier des captures]` (un vrai Chromium sur
ce serveur, hôte natif en doublure ; `COFFRE_BANC_DOSSIER` dit où il garde sa copie).
