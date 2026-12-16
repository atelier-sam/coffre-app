<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/apercu/entete-sombre.png">
  <source media="(prefers-color-scheme: light)" srcset="docs/apercu/entete-clair.png">
  <img src="docs/apercu/entete-sombre.png" alt="Coffre, a password and key manager for macOS" width="100%">
</picture>

<br/>

[![Latest release](https://img.shields.io/github/v/release/atelier-sam/coffre-app?label=version&color=6f78d8)](https://github.com/atelier-sam/coffre-app/releases/latest)
[![macOS 26+](https://img.shields.io/badge/macOS-26%2B-111111?logo=apple&logoColor=white)](#-install)
[![Notarized by Apple](https://img.shields.io/badge/notarized-Apple-6f78d8?logo=apple&logoColor=white)](#-install)
[![Chrome](https://img.shields.io/badge/Chrome-Manifest_V3-6f78d8?logo=googlechrome&logoColor=white)](#-in-chrome)
[![MIT License](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

**[Install](#-install)** · **[Features](#-features)** · **[Chrome](#-in-chrome)** · **[Agents](#-for-your-agents)** · **[Security](#-how-it-is-protected)** · **[Français](README.md)**

</div>

<br/>

> [!TIP]
> **Coffre is free, with no online account, no ads and no analytics.** Your vault lives on your Mac, or on a server of
> your own. Nobody else sees it. The interface is in French.

<br/>

## 🔐 Why Coffre

A password manager keeps your logins. Coffre also keeps what the others forget: the **API keys**, **tokens** and **2FA
codes** your projects need. And it hands them to your **agents** (Claude Code, Codex, your scripts) without showing them
values they don't need. Every read and every change is logged, with who did it and why.

<br/>

## ✨ Features

<table>
<tr>
<td width="50%"><img src="docs/apercu/app-accueil.png" alt="Home"></td>
<td width="50%"><img src="docs/apercu/app-fiche.png" alt="An account and its history"></td>
</tr>
<tr>
<td><b>Home</b> shows what needs you: a leaked password, an account Chrome has and Coffre doesn't, what agents read and
changed today.</td>
<td><b>Every entry</b> keeps its history: who changed the password, when and why. Nothing is erased.</td>
</tr>
<tr>
<td><img src="docs/apercu/app-codes.png" alt="2FA codes"></td>
<td><img src="docs/apercu/app-verifications.png" alt="Checks"></td>
</tr>
<tr>
<td><b>2FA codes</b> are added from their QR code or text key; Coffre shows the current code.</td>
<td><b>Checks</b> find leaked passwords (Have I Been Pwned, k-anonymity) and open the site's change-password page.
Accounts Chrome knows and Coffre doesn't are imported in one click.</td>
</tr>
</table>

<br/>

## 🧩 In Chrome

<table>
<tr>
<td width="50%"><img src="docs/apercu/chrome-cle.png" alt="A copied API key, saved in one click"></td>
<td width="50%"><img src="docs/apercu/chrome-remplir.png" alt="The site's accounts, in the field"></td>
</tr>
<tr>
<td><b>A key copied</b> on its provider's page is saved in one click. Coffre stays quiet when it already has it, even
under another name.</td>
<td><b>Filling</b> offers the site's accounts and fills after Touch ID, only on the account's own site, over https.</td>
</tr>
</table>

**Google or Coffre, never both.** One setting decides who fills. With **Google** (the default), Chrome's autofill stays in
front and Coffre fills from its button. With **Coffre**, the extension turns Chrome's autofill off itself (passwords,
addresses, cards) and takes over; switching back gives it back as it was.

<br/>

## 🤖 For your agents

```sh
coffre github token                                      # read a key
coffre executer GH_TOKEN=github/token -- gh repo list    # run a program with its key, without showing it
coffre generer stripe webhook_secret --auteur claude/shop --motif "new endpoint"
coffre 2fa github                                        # the current 2FA code
```

An **MCP** server gives agents the same actions without a terminal, each tool tied to a permission of the device. Agents
**sign** every write (`--auteur`, `--motif`) and cannot pass themselves off as you.

<br/>

## 📦 Install

1. Download `Coffre-<version>.dmg` from the **[latest release](https://github.com/atelier-sam/coffre-app/releases/latest)**,
   open it and drag Coffre into Applications. The app is signed and **notarized by Apple**.
2. Open Coffre. On first launch it asks **where your vault lives**: **on this Mac** (it creates this Mac's key in the
   Secure Enclave, shows your **paper key** to write down or print, and creates the vault) or **on a server** (its ssh
   address, then you request access from the Devices page).
3. If Apple's command line tools are missing, Coffre opens Apple's installer and carries on.

macOS 26 or later, on a Mac with a Secure Enclave (Apple silicon or T2 chip).

<br/>

## 🛡️ How it is protected

Each entry is an [age](https://age-encryption.org)-encrypted file in a git repository; nothing is erased. The personal
vault opens only with your Mac's Secure Enclave (Touch ID) or your paper key. Entry names are derived from a vault key, so
the same account always maps to the same file. A value never goes on a command line. A replayed or altered version is
refused on read. Details and limits: **[SECURITY.md](SECURITY.md)** · **[PRIVACY.md](PRIVACY.md)**.

<br/>

## 📄 License

[MIT](LICENSE). Coffre bundles [age](https://github.com/FiloSottile/age) (BSD 3-Clause) and
[age-plugin-se](https://github.com/remko/age-plugin-se) (MIT).
