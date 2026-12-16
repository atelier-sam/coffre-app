<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/apercu/entete-sombre.png">
  <source media="(prefers-color-scheme: light)" srcset="docs/apercu/entete-clair.png">
  <img src="docs/apercu/entete-sombre.png" alt="Coffre, gestionnaire de mots de passe et de clés pour macOS" width="100%">
</picture>

<br/>

[![Dernière version](https://img.shields.io/github/v/release/atelier-sam/coffre-app?label=version&color=6f78d8)](https://github.com/atelier-sam/coffre-app/releases/latest)
[![macOS 26+](https://img.shields.io/badge/macOS-26%2B-111111?logo=apple&logoColor=white)](#-installer)
[![Notarisée par Apple](https://img.shields.io/badge/notaris%C3%A9e-Apple-6f78d8?logo=apple&logoColor=white)](#-installer)
[![Chrome](https://img.shields.io/badge/Chrome-Manifest_V3-6f78d8?logo=googlechrome&logoColor=white)](#-dans-chrome)
[![Licence MIT](https://img.shields.io/badge/licence-MIT-blue.svg)](LICENSE)

**[Installer](#-installer)** · **[Ce qu'il fait](#-ce-quil-fait)** · **[Chrome](#-dans-chrome)** · **[Agents](#-pour-tes-agents)** · **[Sécurité](#-comment-cest-protégé)** · **[English](README.en.md)**

</div>

<br/>

> [!TIP]
> **Coffre est gratuit, sans compte en ligne, sans publicité, sans mesure d'audience.** Ton coffre vit sur ton Mac, ou sur
> un serveur à toi. Personne d'autre ne le voit.

<br/>

## 🔐 Pourquoi Coffre

Un gestionnaire de mots de passe range tes comptes. Coffre range aussi ce que les autres oublient : les **clés d'API**,
les **jetons** et les **codes 2FA** dont tes projets ont besoin. Et il les donne à tes **agents** (Claude Code, Codex,
tes scripts) sans qu'ils voient les valeurs quand ils n'en ont pas besoin. Chaque lecture et chaque modification est gardée
au journal, avec qui l'a faite et pourquoi.

<br/>

## ✨ Ce qu'il fait

<table>
<tr>
<td width="50%"><img src="docs/apercu/app-accueil.png" alt="L'accueil de Coffre"></td>
<td width="50%"><img src="docs/apercu/app-fiche.png" alt="Une fiche de compte et son activité"></td>
</tr>
<tr>
<td><b>L'accueil</b> dit ce qui demande ton attention : un mot de passe fuité, un compte de Chrome qui manque, ce que
les agents ont lu et changé aujourd'hui.</td>
<td><b>Chaque fiche</b> garde son histoire : qui a changé le mot de passe, quand, et pourquoi. Rien ne s'efface, chaque
version reste lisible.</td>
</tr>
<tr>
<td><img src="docs/apercu/app-codes.png" alt="Les codes 2FA"></td>
<td><img src="docs/apercu/app-verifications.png" alt="Les vérifications"></td>
</tr>
<tr>
<td><b>Les codes 2FA</b> s'ajoutent par leur QR code ou leur clé en texte. Coffre affiche le code du moment.</td>
<td><b>Les vérifications</b> repèrent les mots de passe fuités (Have I Been Pwned, en k-anonymat) et ouvrent la page de
changement du site. Les comptes que Chrome connaît et pas Coffre s'importent d'un clic.</td>
</tr>
</table>

<br/>

## 🧩 Dans Chrome

<table>
<tr>
<td width="50%"><img src="docs/apercu/chrome-cle.png" alt="Une clé d'API copiée, rangée en un clic"></td>
<td width="50%"><img src="docs/apercu/chrome-remplir.png" alt="Les comptes du site, dans le champ"></td>
</tr>
<tr>
<td><b>Une clé copiée</b> sur la page de son fournisseur se range en un clic. Coffre se tait quand il l'a déjà, même
sous un autre nom.</td>
<td><b>Le remplissage</b> propose les comptes du site et remplit après Touch ID, seulement sur le site du compte, en https.</td>
</tr>
</table>

<table>
<tr>
<td width="34%"><img src="docs/apercu/chrome-qui-remplit.png" alt="Qui remplit : Google ou Coffre"></td>
<td>

**Google ou Coffre, jamais les deux.** Deux gestionnaires sur le même champ, c'est deux listes et deux questions pour le
même compte. Un seul réglage décide qui remplit :

- **Google** (d'origine) : le remplissage de Chrome reste devant, Coffre range tes clés et remplit depuis son bouton ;
- **Coffre** : Coffre coupe lui-même le remplissage de Chrome (mots de passe, adresses, cartes) et prend la main. Revenir
  à Google le rend tel qu'il était.

L'extension se pose depuis l'app, d'un glisser, et suit ses mises à jour.

</td>
</tr>
</table>

<br/>

## 🤖 Pour tes agents

```sh
coffre github token                          # lit une clé (Touch ID inutile pour les clés de services)
coffre executer GH_TOKEN=github/token -- gh repo list    # lance un programme avec sa clé, sans la montrer
coffre generer stripe webhook_secret --auteur claude/boutique --motif "nouveau point d'entrée"
coffre 2fa github                            # le code 2FA du moment
```

Un serveur **MCP** donne les mêmes gestes aux agents sans terminal, chaque outil lié à une autorisation de l'appareil.
Un agent **signe** chaque écriture (`--auteur`, `--motif`) ; il ne peut pas se faire passer pour toi.

<br/>

## 📦 Installer

1. Télécharge `Coffre-<version>.dmg` dans la **[dernière version](https://github.com/atelier-sam/coffre-app/releases/latest)**,
   ouvre-le et glisse Coffre dans Applications. L'app est signée et **notarisée par Apple**.
2. Ouvre Coffre. Au premier lancement, il te demande **où vit ton coffre** :
   - **sur ce Mac** : Coffre crée la clé de ce Mac dans le Secure Enclave, te montre ta **clé papier** (à noter ou à
     imprimer, c'est ton secours) et crée le coffre ;
   - **sur un serveur** : tu donnes son adresse ssh, puis tu demandes l'accès depuis la page Appareils.
3. Si les outils de ligne de commande d'Apple manquent, Coffre ouvre l'installation d'Apple et continue seul.

macOS 26 ou plus récent, sur un Mac avec Secure Enclave (Apple Silicon ou puce T2).

<br/>

## 🛡️ Comment c'est protégé

- **Chaque entrée est un fichier chiffré** par [age](https://age-encryption.org), versionné dans git. Rien ne s'efface.
- **Le coffre perso s'ouvre** avec le Secure Enclave de ton Mac (Touch ID) ou avec ta clé papier. Rien d'autre.
- **Pas de doublon possible** : le nom d'une entrée est calculé à partir d'une clé du coffre, un même compte donne
  toujours le même fichier.
- **Une valeur ne passe jamais en argument** d'une commande, où d'autres programmes la verraient.
- **Une version rejouée ou modifiée est refusée** à la lecture : chaque entrée porte un sceau et le lien vers sa version
  précédente.

Le détail, et ce que Coffre ne protège pas : **[SECURITY.md](SECURITY.md)**. Ce qui sort de ton Mac (presque rien) :
**[PRIVACY.md](PRIVACY.md)**.

<br/>

## 🛠️ Développer

[docs/DEVELOPPER.md](docs/DEVELOPPER.md) : les dossiers, les bancs, la construction de l'app signée.
Le format du dépôt chiffré : [docs/FORMAT.md](docs/FORMAT.md). Les commandes : [docs/API.md](docs/API.md).

<br/>

## 📄 Licence

[MIT](LICENSE). Coffre embarque [age](https://github.com/FiloSottile/age) (BSD 3 clauses) et
[age-plugin-se](https://github.com/remko/age-plugin-se) (MIT).
