#!/usr/bin/env node
// Doublure de coffre-hote-natif : même trame (longueur sur 4 octets, JSON), réponses dans les formes du relais. Note tout.
import { appendFileSync, readFileSync } from "node:fs";
const D = process.env.BANC_DOSSIER || "/tmp/banc";
let b = Buffer.alloc(0);
// La règle du site est celle de la CLI (lib/identite) ; ici, une chaîne de cadres sans étranger suffit.
const COMPTES = [["a", "alice@exemple.fr", "comptes.exemple", true], ["b", "atelier", "boutique.comptes.exemple", false]];
function duSite(m, mode) {
  if (mode === "verrouille") return { ok: true, etat: "verrouille" };
  if (!m.cadres.every((c) => /^https:\/\/([a-z]+\.)?(comptes|temps)\.exemple$/.test(c))) return { ok: false, error: "Page refusée" };
  if (m.action === "site-accounts") return { ok: true, site: "comptes.exemple", approuve: mode === "approuve",
    comptes: COMPTES.map(([i, identifiant, hote, exact]) => ({ id: i.repeat(32), identifiant, hote, exact })) };
  if (mode === "annule") return { ok: false, error: "Remplissage annulé" };
  return { ok: true, identifiant: m.id[0] === "a" ? "alice@exemple.fr" : "atelier", mot_de_passe: "motdepasse-rempli-9" };
}
process.stdin.on("data", (d) => {
  b = Buffer.concat([b, d]);
  if (b.length < 4 || b.length < 4 + b.readUInt32LE(0)) return;
  const m = JSON.parse(b.subarray(4, 4 + b.readUInt32LE(0)).toString());
  appendFileSync(`${D}/recus.jsonl`, JSON.stringify(m) + "\n");
  const mode = readFileSync(`${D}/mode`, "utf8").trim();
  const r = mode === "ferme" && m.action !== "services" && m.action !== "ping" ? { ok: false, error: "Coffre verrouillé : déverrouille-le dans l'application puis réessaie" }
    : m.action === "ping" ? { ok: true, dashboard: true }
    : m.action === "site-accounts" || m.action === "site-fill" ? duSite(m, mode)
    : m.action === "services" ? { ok: true, services: [{ service: "cloudflare", champs: ["api_token", "global_api_key"] }, { service: "nordvpn", champs: ["token"] }] }
    : m.action === "key-known" ? { ok: true, connues: mode === "connue" ? [{ service: "nord", champs: ["jeton"] }] : [] }
    : m.action === "site-state" ? { ok: true, etat: { connu: "identique", change: "different" }[m.username] || (mode === "verrouille" ? "verrouille" : "absent") }
    : { ok: true, message: "rangé" };
  setTimeout(() => {
    const t = Buffer.from(JSON.stringify(r));
    const l = Buffer.alloc(4);
    l.writeUInt32LE(t.length);
    process.stdout.write(Buffer.concat([l, t]), () => process.exit(0));
  }, m.action.startsWith("save") ? 150 : m.action === "site-fill" ? 500 : 0);
});
