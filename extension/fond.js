// @ts-check
// Service de fond : la file des captures, et le seul endroit qui parle à Coffre.app (hôte natif signé).
//
// Les valeurs vivent ici, dans chrome.storage.session : en MÉMOIRE, effacées à la fermeture de Chrome, illisibles pour un script de
// page (niveau d'accès par défaut, jamais élargi). Une capture reste tant que la personne n'a pas tranché : ni une navigation, ni le
// redémarrage de ce service ne la perdent. Rien ne part au coffre sans un clic dans une page de l'extension.
importScripts("detecteur.js", "reglages.js", "fond-remplir.js");

const HOTE = "com.atelier.coffre";
const MAX = 20;
const ECHEC_MS = 3 * 60_000; // une tentative sans suite est un échec de connexion
const IDENTIFIANT_MS = 10 * 60_000;
const REDIRECTION_MS = 12_000; // la redirection qui suit une connexion emporte la carte : on la remontre. Après, c'est une autre page
const IGNORES_MAX = 2; // laissée de côté deux fois : la personne a répondu
const D = /** @type {any} */ (globalThis).Detecteur;
const R = /** @type {any} */ (globalThis).Reglages;

/**
 * @typedef {{id: string, genre: "cle" | "compte" | "changement", tab: number, hote: string, ts: number, tard?: boolean,
 *   service?: string, champ?: string, sure?: boolean, url?: string, identifiant?: string, valeur: string}} Capture
 * @typedef {{genre: string, hote: string, url: string, identifiant: string, motDePasse: string, ts: number}} Tentative
 * @typedef {{captures: Record<string, Capture>, tentatives: Record<string, Tentative>,
 *   identifiants: Record<string, {valeur: string, ts: number}>, tus: Record<string, 1>, perdues: number,
 *   demandes: Record<string, import("./fond-remplir.js").Demande>, suites: Record<string, {id: string, ts: number}>}} Memoire
 */

// Une seule écriture à la fois : deux messages simultanés liraient le même état et l'un effacerait l'autre.
/** @type {Promise<unknown>} */
let suite = Promise.resolve();
/** @template T @param {(m: Memoire) => T | Promise<T>} f @returns {Promise<T>} */
function avecMemoire(f) {
  const p = suite.then(async () => {
    const { m } = await chrome.storage.session.get("m");
    /** @type {Memoire} */
    const memoire = { captures: {}, tentatives: {}, identifiants: {}, tus: {}, perdues: 0, demandes: {}, suites: {}, ...(m || {}) };
    const r = await f(memoire);
    await chrome.storage.session.set({ m: memoire });
    const n = Object.keys(memoire.captures).length;
    chrome.action.setBadgeBackgroundColor({ color: "#6f78d8" });
    chrome.action.setBadgeText({ text: n ? String(n) : "" });
    return r;
  });
  suite = p.catch(() => undefined);
  return p;
}

/** @param {object} message @returns {Promise<any>} */
async function natif(message) {
  try {
    return (await chrome.runtime.sendNativeMessage(HOTE, message)) || { ok: false, error: "Coffre.app n'a rien répondu." };
  } catch (e) {
    return { ok: false, absente: true, error: e instanceof Error ? e.message : String(e) };
  }
}

/** @param {string} t */
async function empreinte(t) {
  const b = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(t));
  return [...new Uint8Array(b)].map((x) => x.toString(16).padStart(2, "0")).join("");
}

// ── Ce qui reste d'une session à l'autre : des NOMS de sites et d'identifiants, jamais une valeur ni son empreinte (une empreinte
//    de mot de passe sur le disque se devine hors ligne ; la v1 le faisait).
/** @param {"exclus" | "connus" | "ignores"} nom @returns {Promise<string[]>} */
const liste = async (nom) => (await chrome.storage.local.get(nom))[nom] || [];
/** @param {"exclus" | "connus" | "ignores"} nom @param {string} v */
async function inscrire(nom, v) {
  const l = (await liste(nom)).filter((x) => x !== v);
  await chrome.storage.local.set({ [nom]: [...l, v].slice(-2000) });
}
/** Une carte de plus montrée pour ce compte ; rangée, elle n'y compte plus. @param {string} nom */
async function compterIgnore(nom) {
  const l = await liste("ignores");
  await chrome.storage.local.set({ ignores: [...l, nom].slice(-2000) });
}
/** @param {string} nom */
const oublierIgnores = async (nom) => chrome.storage.local.set({ ignores: (await liste("ignores")).filter((x) => x !== nom) });
/** @param {string} hote @param {string} id */
const compte = (hote, id) => `${hote}\n${id.trim().toLowerCase()}`;

// ── Montrer ────────────────────────────────────────────────────────────────────────────────────────────────────────────

/** Une clé arrive en haut (là où on vient de la copier), un compte en BAS : la bulle « Enregistrer » de Chrome garde le haut.
 * @param {Capture} c */
const montrer = (c) => chrome.tabs.sendMessage(c.tab, { type: "montrer", id: c.id, coin: c.genre === "cle" ? "haut" : "bas" }, { frameId: 0 })
  .catch(() => undefined);

/** @param {Omit<Capture, "id" | "ts">} c */
const garder = (c) => avecMemoire((m) => {
  const capture = { ...c, id: crypto.randomUUID(), ts: Date.now() };
  // Le même compte, laissé de côté puis revenu : une seule ligne dans la fenêtre, la dernière.
  if (c.genre !== "cle") for (const x of Object.values(m.captures)) if (x.genre !== "cle" && x.hote === c.hote && x.identifiant === c.identifiant) delete m.captures[x.id];
  m.captures[capture.id] = capture;
  const l = Object.values(m.captures).sort((a, b) => a.ts - b.ts);
  while (l.length > MAX) { // la plus ancienne part, et la fenêtre le DIT
    const vieille = l.shift();
    if (vieille) delete m.captures[vieille.id];
    m.perdues += 1;
  }
  return capture;
});

// Posée depuis Coffre.app, l'extension vit dans le dossier de l'app : une mise à jour de l'app change les fichiers, pas ce que Chrome
// a déjà lu. `manifest.json` se relit sur le disque ; si la version a changé, on recharge, sauf si une capture attend.
let verifiee = 0;
async function seMettreAJour() {
  if (Date.now() - verifiee < 60_000) return;
  verifiee = Date.now();
  const m = await fetch(chrome.runtime.getURL("manifest.json"), { cache: "no-store" }).then((r) => r.json()).catch(() => null);
  if (!m?.version || m.version === chrome.runtime.getManifest().version) return;
  if (!await avecMemoire((x) => Object.keys(x.captures).length)) chrome.runtime.reload();
}

// ── Le remplissage de Chrome, coupé en mode « coffre » ─────────────────────────────────────────────────────────────────
// Les trois réglages que Chrome laisse à une extension. Retour à Google : `clear()`, jamais un « faux » laissé derrière (le reproche
// fait à d'autres gestionnaires). Une règle d'entreprise ou une autre extension peut garder la main : `etatDeChrome` le dit.
const CHROME = /** @type {const} */ (["passwordSavingEnabled", "autofillAddressEnabled", "autofillCreditCardEnabled"]);

async function appliquerRemplisseur() {
  if (!(await chrome.permissions.contains({ permissions: ["privacy"] }))) return;
  const coffre = (await R.brut()).remplisseur === "coffre";
  for (const k of CHROME) {
    const s = /** @type {any} */ (chrome.privacy.services)[k];
    await (coffre ? s.set({ value: false }) : s.clear({})).catch(() => undefined);
  }
}

/** Ce que Chrome fait vraiment : par réglage, sa valeur et qui la tient. null sans la permission. */
async function etatDeChrome() {
  if (!(await chrome.permissions.contains({ permissions: ["privacy"] }))) return null;
  /** @type {Record<string, {actif: boolean, tenu: boolean}>} */
  const e = {};
  for (const k of CHROME) {
    const d = await /** @type {any} */ (chrome.privacy.services)[k].get({}).catch(() => null);
    if (d) e[k] = { actif: d.value === true, tenu: d.levelOfControl === "controlled_by_other_extensions" || d.levelOfControl === "not_controllable" };
  }
  return e;
}
chrome.runtime.onStartup.addListener(() => { appliquerRemplisseur(); });

// ── Messages des pages ─────────────────────────────────────────────────────────────────────────────────────────────────

/** @type {Record<string, (msg: any, o: import("./fond-remplir.js").Envoyeur) => Promise<unknown>>} */
const DES_PAGES = {
  ...REMPLIR_DES_PAGES,
  async cle(msg, o) {
    if (typeof msg.valeur !== "string" || msg.valeur.length > 4096) return;
    if (!(await R.lire()).cles || (await liste("exclus")).includes(o.hote)) return;
    const e = await empreinte(msg.valeur);
    const deja = await avecMemoire((m) => {
      const c = Object.values(m.captures).find((x) => x.genre === "cle" && x.valeur === msg.valeur);
      if (c && msg.geste) { c.tab = o.tab; c.tard = false; }
      return c || (m.tus[e] ? "tue" : null);
    });
    if (deja === "tue") return;
    if (deja) { if (msg.geste) await montrer(deja); return; }
    // Déjà au coffre, sous ce nom ou un autre : rien à proposer. App fermée : on ne sait pas, et l'app revérifie en rangeant.
    const r = await natif({ action: "key-known", value: msg.valeur });
    if (r.connues?.length) { await avecMemoire((m) => { m.tus[e] = 1; }); return; }
    await montrer(await garder({ genre: "cle", tab: o.tab, hote: o.hote, service: D.nomDeCle(String(msg.service)),
      champ: D.nomDeCle(String(msg.champ)), sure: msg.sure === true, valeur: msg.valeur }));
  },
  identifiant: (msg, o) => avecMemoire((m) => { m.identifiants[o.tab] = { valeur: String(msg.valeur).slice(0, 320), ts: Date.now() }; }),
  async tentative(msg, o) {
    if (o.origine === "null" || !(await R.lire()).comptes) return;
    // La liste des exclus se lit DANS la file : lue avant, la page d'arrivée d'un site rapide passait devant et ne concluait rien.
    await avecMemoire(async (m) => {
      if ((await liste("exclus")).includes(o.hote)) return;
      const i = m.identifiants[o.tab];
      m.tentatives[o.tab] = { genre: String(msg.genre), hote: o.hote, url: o.origine + String(msg.chemin || "/").slice(0, 500), ts: Date.now(),
        identifiant: String(msg.identifiant || (i && Date.now() - i.ts < IDENTIFIANT_MS ? i.valeur : "")).slice(0, 320),
        motDePasse: String(msg.motDePasse).slice(0, 1024) };
    });
  },
  reussite: (_, o) => conclure(o.tab),
  abandon: (_, o) => avecMemoire((m) => { delete m.tentatives[o.tab]; }),
  async page(msg, o) {
    if (!o.premier) return;
    await seMettreAJour();
    // Arrivé sur « mot de passe oublié » : la connexion n'a pas marché.
    if (msg.oubli) await avecMemoire((m) => { if (m.tentatives[o.tab]?.genre === "connexion") delete m.tentatives[o.tab]; });
    // Le champ mot de passe est toujours là après l'envoi : mot de passe refusé, on n'a rien à ranger.
    if (!msg.connexion) await conclure(o.tab);
    const c = await avecMemoire((m) => Object.values(m.captures).filter((x) => x.tab === o.tab && !x.tard
      && Date.now() - x.ts < REDIRECTION_MS && D.racine(x.hote) === D.racine(o.hote)).sort((a, b) => b.ts - a.ts)[0]);
    if (c) await montrer(c);
  },
};

/** La connexion a marché : le compte est-il à ranger ? C'est l'app qui compare ; ici on ne garde rien de quoi le faire. @param {number} tab */
async function conclure(tab) {
  const t = await avecMemoire((m) => {
    const x = m.tentatives[tab];
    delete m.tentatives[tab];
    return x && Date.now() - x.ts < ECHEC_MS ? x : null;
  });
  if (!t) return;
  const nom = compte(t.hote, t.identifiant);
  let genre = /** @type {"compte" | "changement"} */ (t.genre === "changement" ? "changement" : "compte");
  const r = await natif({ action: "site-state", target: "perso", url: t.url, username: t.identifiant, password: t.motDePasse });
  if (r.etat === "identique") { await inscrire("connus", nom); return; }
  if (r.etat === "different") genre = "changement";
  // Coffre fermé : il ne peut pas comparer. Un compte déjà rangé d'ici se tait, sinon la question reviendrait à chaque connexion.
  if (r.etat !== "different" && r.etat !== "absent" && t.genre === "connexion" && (await liste("connus")).includes(nom)) return;
  if (await avecMemoire((m) => m.tus[nom] && t.genre === "connexion")) return;
  if (t.genre === "connexion") {
    if ((await liste("ignores")).filter((x) => x === nom).length >= IGNORES_MAX) return;
    await compterIgnore(nom);
  }
  await montrer(await garder({ genre, tab, hote: t.hote, url: t.url, identifiant: t.identifiant, valeur: t.motDePasse }));
}

// ── Messages des pages de l'extension (cadre et fenêtre) ───────────────────────────────────────────────────────────────

/** Ce qu'un cadre affiche : jamais la valeur entière, sauf demande explicite (`valeur`). @param {Capture} c */
const resume = (c) => ({ id: c.id, genre: c.genre, hote: c.hote, service: c.service, champ: c.champ, sure: c.sure, identifiant: c.identifiant,
  masque: c.genre === "cle" ? D.masque(c.valeur) : "••••••••••", longueur: c.valeur.length, ts: c.ts });

/** @param {string} id */
const lire = (id) => avecMemoire((m) => m.captures[id]);
/** @param {string} id */
const oublier = (id) => avecMemoire((m) => { const c = m.captures[id]; delete m.captures[id]; return c; });
/** @param {Capture} c */
const fermer = (c) => chrome.tabs.sendMessage(c.tab, { type: "fermer", id: c.id }, { frameId: 0 }).catch(() => undefined);

/** @type {Record<string, (msg: any) => Promise<any>>} */
const DE_L_EXTENSION = {
  ...REMPLIR_DU_MENU,
  async lire(msg) {
    const c = await lire(msg.id);
    return c ? { ok: true, ...resume(c) } : { ok: false, error: "Cette capture n'est plus en attente." };
  },
  async valeur(msg) { const c = await lire(msg.id); return { ok: !!c, valeur: c ? c.valeur : "" }; },
  services: () => natif({ action: "services" }),
  async ranger(msg) {
    const c = await lire(msg.id);
    if (!c) return { ok: false, error: "Cette capture n'est plus en attente." };
    const r = c.genre === "cle"
      ? await natif({ action: "save-service", service: msg.service, champ: msg.champ, value: c.valeur, page: c.hote })
      : await natif({ action: "save", target: "perso", url: c.url, username: msg.identifiant, password: c.valeur,
        note: `Rangé depuis Chrome le ${new Date().toLocaleDateString("fr-FR")}` });
    if (r.ok) {
      const e = c.genre === "cle" ? await empreinte(c.valeur) : compte(c.hote, msg.identifiant);
      if (c.genre !== "cle") { await inscrire("connus", e); await oublierIgnores(compte(c.hote, c.identifiant || "")); }
      await avecMemoire((m) => { delete m.captures[c.id]; m.tus[e] = 1; });
    }
    return r;
  },
  async tard(msg) {
    const c = await avecMemoire((m) => { const x = m.captures[msg.id]; if (x) x.tard = true; return x; });
    if (c) await fermer(c);
    return { ok: true };
  },
  async oublier(msg) {
    const c = await oublier(msg.id);
    if (!c) return { ok: true };
    const e = c.genre === "cle" ? await empreinte(c.valeur) : compte(c.hote, c.identifiant || "");
    await avecMemoire((m) => { m.tus[e] = 1; });
    await fermer(c);
    return { ok: true };
  },
  async jamais(msg) {
    const c = await oublier(msg.id);
    if (c) { await inscrire("exclus", c.hote); await fermer(c); }
    return { ok: true };
  },
  async taille(msg) {
    // Par l'onglet du cadre, pas par la capture : une fois rangée, elle n'existe plus, et la carte doit encore rétrécir.
    if (Number.isInteger(msg.tab)) await chrome.tabs.sendMessage(msg.tab, { type: "taille", id: msg.id, hauteur: msg.hauteur }, { frameId: 0 }).catch(() => undefined);
    return { ok: true };
  },
  async fini(msg) {
    if (Number.isInteger(msg.tab)) await chrome.tabs.sendMessage(msg.tab, { type: "fermer", id: msg.id }, { frameId: 0 }).catch(() => undefined);
    return { ok: true };
  },
  app: () => natif({ action: "open-app" }),
  async etat(msg) {
    const [r, exclus, reglages] = await Promise.all([natif({ action: "ping" }), liste("exclus"), R.lire()]);
    const m = await avecMemoire((x) => ({ captures: Object.values(x.captures).sort((a, b) => b.ts - a.ts).map(resume), perdues: x.perdues }));
    return { ok: true, app: r.ok === true, erreur: r.error, exclus, reglages: await R.brut(), chrome: await etatDeChrome(), ...m };
  },
  async reprendre(msg) {
    const c = await avecMemoire((m) => { const x = m.captures[msg.id]; if (x) { x.tard = false; x.tab = msg.tab; } return x; });
    if (c) await montrer(c);
    return { ok: !!c };
  },
  async exclusion(msg) {
    if (msg.exclu) await inscrire("exclus", msg.hote);
    else await chrome.storage.local.set({ exclus: (await liste("exclus")).filter((x) => x !== msg.hote) });
    return { ok: true };
  },
  /** Qui remplit. La permission « privacy » est demandée par la fenêtre (elle seule a le geste de la personne). */
  async remplisseur(msg) {
    if (msg.valeur !== "google" && msg.valeur !== "coffre") return { ok: false };
    if (msg.valeur === "coffre" && !(await chrome.permissions.contains({ permissions: ["privacy"] }))) return { ok: false, permission: true };
    await R.poser("remplisseur", msg.valeur);
    await appliquerRemplisseur();
    return { ok: true, chrome: await etatDeChrome() };
  },
  async reglage(msg) {
    if (msg.nom === "remplisseur" || !Object.hasOwn(R.DEFAUT, msg.nom) || typeof msg.valeur !== "boolean") return { ok: false };
    await R.poser(msg.nom, msg.valeur);
    return { ok: true };
  },
  async lePerdues() { await avecMemoire((m) => { m.perdues = 0; }); return { ok: true }; },
  /** Rangement à la main, depuis la fenêtre. */
  main: (msg) => natif({ action: "save-service", service: msg.service, champ: msg.champ, value: msg.valeur, page: msg.page }),
};

const NOUS = `chrome-extension://${chrome.runtime.id}`;
chrome.runtime.onMessage.addListener((msg, envoyeur, repondre) => {
  if (!msg || typeof msg.type !== "string" || envoyeur.id !== chrome.runtime.id) return false;
  // Qui parle se lit dans `envoyeur`, rempli par Chrome : une page compromise n'atteint jamais les actions du cadre.
  if (envoyeur.origin === NOUS) {
    if (!Object.hasOwn(DE_L_EXTENSION, msg.type)) return false;
    DE_L_EXTENSION[msg.type]({ ...msg, tab: msg.tab ?? envoyeur.tab?.id }).then(repondre, (e) => repondre({ ok: false, error: String(e) }));
    return true;
  }
  if (!envoyeur.tab || envoyeur.tab.id === undefined || !envoyeur.url || !Object.hasOwn(DES_PAGES, msg.type)) return false;
  const u = new URL(envoyeur.url);
  // Une page n'apprend qu'une chose : qu'une liste existe, par un jeton qui ne dit rien (`comptes`).
  DES_PAGES[msg.type](msg, { tab: envoyeur.tab.id, hote: u.host, origine: envoyeur.origin || "null", premier: envoyeur.frameId === 0,
    cadre: envoyeur.frameId ?? -1, document: envoyeur.documentId || "" })
    .then((r) => repondre(msg.type === "comptes" ? r : undefined), () => repondre(undefined));
  return true;
});

chrome.tabs.onRemoved.addListener((tab) => avecMemoire((m) => { delete m.tentatives[tab]; delete m.identifiants[tab]; delete m.suites[tab];
  for (const [k, d] of Object.entries(m.demandes)) if (d.tab === tab) delete m.demandes[k]; }));
