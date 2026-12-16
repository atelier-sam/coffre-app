// @ts-check
// Les réglages, lus par les pages, la fenêtre et le service de fond. Rien que des choix : aucune valeur du coffre ne passe ici.
//
// GOOGLE D'ABORD : d'origine, Coffre n'ouvre rien dans un champ et ne propose pas de ranger un compte. Le remplissage de Chrome
// (mots de passe, cartes, adresses) reste seul à l'écran, et Coffre se remplit depuis sa fenêtre. Deux listes sur le même champ,
// deux questions pour le même compte : c'est ce qui fait désinstaller un gestionnaire.
(() => {
  "use strict";
  // UN SEUL remplisseur : deux gestionnaires sur le même champ se gênent, il faut couper totalement l'un ou l'autre. En mode « coffre », Coffre
  // s'ouvre dans les champs et range les comptes, et Chrome a son propre remplissage coupé (fond.js) ; les deux réglages fins
  // gardent leur valeur pour le retour à Google.
  /** @typedef {{remplisseur: "google" | "coffre", champs: boolean, comptes: boolean, cles: boolean}} Choix */
  /** @type {Readonly<Choix>} */
  const DEFAUT = Object.freeze({ remplisseur: "google", champs: false, comptes: false, cles: true });

  /** @param {any} v @returns {Choix} */
  const propre = (v) => ({
    remplisseur: v?.remplisseur === "coffre" ? "coffre" : "google",
    champs: typeof v?.champs === "boolean" ? v.champs : DEFAUT.champs,
    comptes: typeof v?.comptes === "boolean" ? v.comptes : DEFAUT.comptes,
    cles: typeof v?.cles === "boolean" ? v.cles : DEFAUT.cles,
  });

  /** Ce qui s'applique : en mode « coffre », la liste et le rangement des comptes sont toujours là. @param {Choix} v @returns {Choix} */
  const effectif = (v) => (v.remplisseur === "coffre" ? { ...v, champs: true, comptes: true } : v);
  /** Ce qui est enregistré, sans le mode appliqué. @returns {Promise<Choix>} */
  const brut = async () => propre((await chrome.storage.local.get("reglages")).reglages);
  /** @returns {Promise<Choix>} */
  const lire = async () => effectif(await brut());
  /** @param {keyof Choix} nom @param {boolean | string} valeur */
  const poser = async (nom, valeur) => chrome.storage.local.set({ reglages: { ...(await brut()), [nom]: valeur } });

  /** Les réglages tenus à jour, pour un script de page qui doit répondre sans attendre. Tant qu'ils ne sont pas lus : ceux d'origine. */
  function suivre() {
    const vivant = { ...DEFAUT };
    lire().then((v) => Object.assign(vivant, v), () => undefined);
    chrome.storage.onChanged.addListener((c, zone) => {
      if (zone === "local" && c.reglages) Object.assign(vivant, effectif(propre(c.reglages.newValue)));
    });
    return vivant;
  }

  /** @type {any} */ (globalThis).Reglages = Object.freeze({ DEFAUT, lire, brut, poser, suivre });
})();
