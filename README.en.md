# Coffre

*Password and key manager for macOS.* [Version française](./README.md)

Coffre keeps your website passwords, API keys and two-factor codes in an encrypted vault that lives on your Mac, or on a
server of your own. It opens with Touch ID. A Chrome extension fills your logins and saves the keys you copy. Agents
(Claude Code, Codex, your scripts) use it too, through a command and an MCP server, without seeing values they don't need.

The interface is in French.

## Install

1. Download `Coffre-<version>.dmg` from the [latest release](../../releases/latest), open it and drag Coffre into
   Applications. The app is signed and notarized by Apple.
2. Open Coffre. On first launch it asks where your vault lives:
   - **on this Mac**: Coffre creates this Mac's key in the Secure Enclave, shows your paper key (write it down or print
     it, it is your backup) and creates the vault. Nothing else to install;
   - **on a server**: you give its ssh address, then request access from the Devices page.
3. If Apple's command line tools are missing, Coffre opens Apple's installer and carries on afterwards.

Requires macOS 26 or later and a Mac with a Secure Enclave (Apple silicon or T2 chip).

## What it does

- **Passwords, keys and 2FA codes.** Add a 2FA code from its QR code or text key; Coffre shows the current code.
- **Chrome.** The Coffre button fills the open page after Touch ID. An API key copied on its provider's page is saved in one
  click, and Coffre stays quiet when it already has it, even under another name. Google's autofill stays in front: Coffre
  only shows up in fields if you turn that on in the extension settings.
- **Checks.** Leaked passwords are found through Have I Been Pwned with k-anonymity, with a button that opens the site's
  change-password page. Accounts Chrome knows and Coffre doesn't can be imported in one click.
- **Log.** Every change, and every read by an agent, is kept with who did it and why.
- **Agents.** `coffre <service> <field>` reads a key, `coffre executer` runs a program with its keys without showing them,
  `coffre generer` creates a password without displaying it. Agents sign every write (`--auteur`, `--motif`).

## Security and privacy

See [SECURITY.md](./SECURITY.md) and [PRIVACY.md](./PRIVACY.md).

## License

[MIT](./LICENSE). Coffre bundles [age](https://github.com/FiloSottile/age) (BSD 3-Clause) and
[age-plugin-se](https://github.com/remko/age-plugin-se) (MIT).
