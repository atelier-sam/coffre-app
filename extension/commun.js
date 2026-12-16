// @ts-check
// Partagé par le cadre et la fenêtre : icônes (tracés de la maquette), tuile (même lettre et même teinte que Coffre.app), messages.
const ICONES = {
  x: '<path d="M6 6l12 12M18 6 6 18"/>', check: '<path d="m5 12.5 4.5 4.5L19 7"/>', plus: '<path d="M12 5v14M5 12h14"/>',
  eye: '<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
  historique: '<path d="M3.5 12a8.5 8.5 0 1 0 2.5-6"/><path d="M3.5 4.5v4h4"/><path d="M12 8v4.5l3 1.8"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5"/><path d="M12 7.8h.01"/>',
  alerte: '<path d="M10.3 3.4 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.4a2 2 0 0 0-3.4 0Z"/><path d="M12 9v4.5"/><path d="M12 17.2h.01"/>',
  app: '<path d="M14 4h6v6M20 4l-8.5 8.5"/><path d="M18 14v4.5a1.5 1.5 0 0 1-1.5 1.5h-11A1.5 1.5 0 0 1 4 18.5v-11A1.5 1.5 0 0 1 5.5 6H10"/>',
  key: '<circle cx="8" cy="15" r="4.5"/><path d="m11.2 11.8 8.3-8.3M16.5 6.5l2.5 2.5M14 9l2 2"/>',
  cadenas: '<rect x="5" y="11" width="14" height="9" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/>',
  empreinte: '<path d="M6.5 18c.8-1.8 1-3.6 1-6a4.5 4.5 0 0 1 9 0c0 1.200 0 2.400-.2 3.600"/><path d="M12 12c0 3.600-.5 6.300-1.700 8.700"/><path d="M15.700 18.300c-.2.900-.4 1.700-.7 2.500"/><path d="M3.800 15.500c.4-1.100.5-2.200.5-3.500a7.700 7.700 0 0 1 12.600-6"/><path d="M19.200 9.300c.4.900.5 1.800.5 2.700 0 1.800-.1 3.300-.4 4.700"/>',
  reglages: '<path d="M4 7.5h9M17.500 7.500H20M4 16.500h2.500M11 16.500h9"/><circle cx="15.200" cy="7.500" r="2.300"/><circle cx="8.800" cy="16.500" r="2.300"/>',
  remplir: '<path d="M4 5.500h16M4 18.500h16"/><path d="M4 12h10"/><path d="m11 8.800 3.200 3.200-3.200 3.200"/>',
  chevr: '<path d="m9 6 6 6-6 6"/>', chevl: '<path d="m15 6-6 6 6 6"/>',
};
/** @param {keyof typeof ICONES} nom @param {number} [taille] */
const icone = (nom, taille = 15) => `<svg width="${taille}" height="${taille}" viewBox="0 0 24 24" aria-hidden="true">${ICONES[nom]}</svg>`;

const TEINTES = ["#4A6FA5", "#4F7A6B", "#8A6D4A", "#7A5A8A", "#3F7D8C", "#A8663A", "#5B6B8A", "#7A6A3A"]; // TuileCompte.teintes
/** Monogramme.pour (Coffre.app) : FNV-1a 32 bits de la racine du nom. @param {HTMLElement} e @param {string} nom */
function tuile(e, nom) {
  const base = /** @type {any} */ (globalThis).Detecteur.racine(nom) || nom;
  let h = 2166136261;
  for (const o of new TextEncoder().encode(base)) h = Math.imul(h ^ o, 16777619) >>> 0;
  e.style.setProperty("--c", /** @type {string} */ (TEINTES[h % 8]));
  e.textContent = (base.match(/[\p{L}\p{N}]/u)?.[0] || "?").toUpperCase();
}

/** @param {string} id @returns {any} */
const $ = (id) => document.getElementById(id);
/** @param {string} type @param {object} [donnees] @returns {Promise<any>} */
const demander = (type, donnees = {}) => chrome.runtime.sendMessage({ type, ...donnees })
  .then((r) => r || { ok: false, error: "L'extension n'a pas répondu." }, (e) => ({ ok: false, error: String(e?.message || e) }));

for (const e of document.querySelectorAll("[data-i]")) {
  e.insertAdjacentHTML("afterbegin", icone(/** @type {any} */ (e.getAttribute("data-i")), Number(e.getAttribute("data-s")) || 15));
}

/**
 * Service et champ : les noms du coffre en suggestion, et ce que le rangement va faire (créer, ou remplacer).
 * @param {{service: string, champs: string[]}[]} connus @param {() => void} change
 */
function brancherNoms(connus, change) {
  const s = $("service"), c = $("champ");
  $("services").replaceChildren(...connus.map((x) => new Option(x.service)));
  const maj = () => {
    const k = connus.find((x) => x.service === s.value.trim());
    $("champs").replaceChildren(...(k ? k.champs : []).map((x) => new Option(x)));
    $("neuf").hidden = !s.value.trim() || !!k || !connus.length;
    change();
  };
  s.addEventListener("input", maj);
  c.addEventListener("input", maj);
  maj();
  return () => !!connus.find((x) => x.service === s.value.trim())?.champs.includes(c.value.trim());
}
