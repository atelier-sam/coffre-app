// @ts-check
/// <reference path="fond.js" />
// Remplir, côté service de fond (chargé par fond.js). Il dit à Coffre.app QUELLE page demande, d'après Chrome et jamais d'après la
// page ; l'app et la CLI jugent. Le couple ne fait que passer : ni mémoire de session, ni disque. Règles : docs/securite.

/**
 * @typedef {{tab: number, hote: string, origine: string, premier: boolean, cadre: number, document: string}} Envoyeur
 * @typedef {{tab: number, hote: string, origine: string, cadre: number, document: string, ts: number, reponse?: any}} Demande
 * @typedef {Envoyeur & {rang: number}} Lieu
 */
const SUITE_MS = 2 * 60_000; // le deuxième écran d'une connexion
const LIEUX_MS = 700; // un cadre figé ne retient pas la fenêtre
/** Les cadres qui répondent à la fenêtre ouverte, par question posée. Le temps d'une question : jamais gardé. @type {Map<string, Lieu[]>} */
const lieux = new Map();

/** L'origine du document, puis celles de ses parents jusqu'à l'onglet. null : le document n'est plus là.
 * @param {{tab: number, cadre: number, document: string, origine: string}} o @returns {Promise<string[] | null>} */
async function cadresDe(o) {
  const tous = await chrome.webNavigation.getAllFrames({ tabId: o.tab }) || [];
  let f = tous.find((x) => x.frameId === o.cadre);
  if (!f || f.documentId !== o.document) return null;
  const cadres = [o.origine];
  while (f.parentFrameId >= 0) {
    const parent = /** @type {number} */ (f.parentFrameId);
    f = tous.find((x) => x.frameId === parent);
    if (!f) return null;
    cadres.push(new URL(f.url).origin);
  }
  return [...new Set(cadres)];
}

/** @param {{tab: number, cadre: number, document: string, origine: string}} o */
async function comptesDe(o) {
  const cadres = await cadresDe(o);
  return cadres ? natif({ action: "site-accounts", cadres }) : { ok: false };
}

/** Le couple part au DOCUMENT qui a demandé : une navigation entre-temps le perd, la page suivante ne le reçoit pas.
 * @param {{tab: number, hote: string, cadre: number, document: string, origine: string}} o @param {string} id */
async function servir(o, id) {
  const cadres = await cadresDe(o);
  if (!cadres) return { ok: false, error: "La page a changé" };
  const r = await natif({ action: "site-fill", cadres, id });
  if (!r.ok || typeof r.mot_de_passe !== "string") return r.etat ? { ok: false, etat: r.etat } : { ok: false, absente: r.absente, error: r.error };
  const fait = await chrome.tabs.sendMessage(o.tab, { type: "couple", identifiant: r.identifiant, motDePasse: r.mot_de_passe }, { documentId: o.document })
    .catch(() => null);
  if (!fait) return { ok: false, error: "La page a changé" };
  if (!fait.identifiant && !fait.motDePasse) return { ok: false, error: "Aucun champ à remplir ici" };
  await inscrire("connus", compte(o.hote, r.identifiant));
  if (!fait.motDePasse) await avecMemoire((m) => { m.suites[o.tab] = { id, ts: Date.now() }; });
  return { ok: true };
}

/** @param {Envoyeur} o */
async function servirLaSuite(o) {
  const s = await avecMemoire((m) => { const x = m.suites[o.tab]; delete m.suites[o.tab]; return x && Date.now() - x.ts < SUITE_MS ? x : null; });
  if (s) await servir(o, s.id);
  return !!s;
}

/** @type {Record<string, (msg: any, o: Envoyeur) => Promise<unknown>>} */
const REMPLIR_DES_PAGES = {
  /** Une page de connexion vient de s'ouvrir : sa suite si elle en attend une, sinon la liste est déjà prête au premier clic. */
  async connexion(msg, o) {
    if (msg.motDePasse && await servirLaSuite(o)) return;
    if ((await R.lire()).champs) await comptesDe(o);
  },
  async lieu(msg, o) { lieux.get(msg.jeton)?.push({ ...o, rang: Number(msg.rang) || 0 }); },
  async suite(_, o) { await servirLaSuite(o); },
  /** La page apprend qu'il y a quelque chose à montrer, jamais quoi. */
  async comptes(_, o) {
    if (!(await R.lire()).champs || (await liste("exclus")).includes(o.hote)) return undefined;
    const r = await comptesDe(o);
    if (!r.ok || (r.etat !== "verrouille" && !r.comptes?.length)) return undefined;
    const jeton = crypto.randomUUID();
    await avecMemoire((m) => {
      for (const [k, d] of Object.entries(m.demandes)) if (d.tab === o.tab) delete m.demandes[k];
      m.demandes[jeton] = { tab: o.tab, hote: o.hote, origine: o.origine, cadre: o.cadre, document: o.document, ts: Date.now(), reponse: r };
    });
    return { jeton };
  },
};

/** @param {any} msg @returns {Promise<Demande | undefined>} */
const demandeDe = (msg) => avecMemoire((m) => { const d = m.demandes[msg.jeton]; return d && d.tab === msg.tab ? d : undefined; });
/** @param {string} type @returns {(msg: any) => Promise<any>} */
const versLaPage = (type) => async (msg) => {
  const d = await demandeDe(msg);
  if (d) await chrome.tabs.sendMessage(d.tab, { type, jeton: msg.jeton, hauteur: msg.hauteur }, { documentId: d.document }).catch(() => undefined);
  return { ok: !!d };
};

/** @type {Record<string, (msg: any) => Promise<any>>} */
const REMPLIR_DU_MENU = {
  /** La fenêtre vient de s'ouvrir : les comptes de l'onglet, et l'endroit où ils iraient. Le champ de mot de passe d'abord, puis un
   * identifiant seul, puis la page. Un cadre étranger (publicité) est refusé par la CLI : on passe au suivant. */
  async site(msg) {
    if (!Number.isInteger(msg.tab)) return { ok: false };
    const jeton = crypto.randomUUID();
    lieux.set(jeton, []);
    const tous = await chrome.webNavigation.getAllFrames({ tabId: msg.tab }) || [];
    await Promise.race([new Promise((f) => setTimeout(f, LIEUX_MS)),
      Promise.all(tous.map((f) => chrome.tabs.sendMessage(msg.tab, { type: "ou", jeton }, { frameId: f.frameId }).catch(() => undefined)))]);
    const trouves = (lieux.get(jeton) || []).filter((l) => l.tab === msg.tab).sort((a, b) => b.rang - a.rang || a.cadre - b.cadre).slice(0, 4);
    lieux.delete(jeton);
    /** @type {any} */
    let dernier = { ok: false };
    for (const l of trouves) {
      const r = await comptesDe(l);
      const { rang, premier, ...d } = l;
      dernier = { ok: r.ok === true, jeton, hote: l.hote, champs: rang > 0, etat: r.etat, approuve: r.approuve === true, comptes: r.comptes || [],
        absente: r.absente, error: r.error };
      if (!r.ok) { if (r.absente) break; continue; }
      await avecMemoire((m) => { m.demandes[jeton] = { ...d, ts: Date.now() }; });
      break;
    }
    return dernier;
  },
  async menu(msg) {
    const d = await demandeDe(msg);
    if (!d) return { ok: false };
    const prete = await avecMemoire((m) => { const x = m.demandes[msg.jeton]; const r = x?.reponse; if (x) delete x.reponse; return r; });
    const r = prete || await comptesDe(d);
    return r.ok && r.etat !== "verrouille" ? { ok: true, approuve: r.approuve === true, comptes: r.comptes || [] } : { ok: r.ok, etat: r.etat };
  },
  async remplir(msg) {
    const d = await demandeDe(msg);
    return d ? servir(d, String(msg.id)) : { ok: false, error: "La page a changé" };
  },
  "menu-taille": versLaPage("menu-taille"),
  "menu-fermer": versLaPage("menu-fermer"),
};
