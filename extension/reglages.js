// @ts-check
// Les réglages, lus par les pages, la fenêtre et le service de fond. Rien que des choix : aucune valeur du coffre ne passe ici.
//
// GOOGLE D'ABORD : d'origine, Coffre n'ouvre rien dans un champ et ne propose pas de ranger un compte. Le remplissage de Chrome
// (mots de passe, cartes, adresses) reste seul à l'écran, et Coffre se remplit depuis sa fenêtre. Deux listes sur le même champ,
// deux questions pour le même compte : c'est ce qui fait désinstaller un gestionnaire.
(() => {
  "use strict";
  /** @typedef {{champs: boolean, comptes: boolean, cles: boolean}} Choix */
  /** @type {Readonly<Choix>} */
  const DEFAUT = Object.freeze({ champs: false, comptes: false, cles: true });

  /** @param {any} v @returns {Choix} */
  const propre = (v) => ({
    champs: typeof v?.champs === "boolean" ? v.champs : DEFAUT.champs,
    comptes: typeof v?.comptes === "boolean" ? v.comptes : DEFAUT.comptes,
    cles: typeof v?.cles === "boolean" ? v.cles : DEFAUT.cles,
  });

  /** @returns {Promise<Choix>} */
  const lire = async () => propre((await chrome.storage.local.get("reglages")).reglages);
  /** @param {keyof Choix} nom @param {boolean} valeur */
  const poser = async (nom, valeur) => chrome.storage.local.set({ reglages: { ...(await lire()), [nom]: valeur } });

  /** Les réglages tenus à jour, pour un script de page qui doit répondre sans attendre. Tant qu'ils ne sont pas lus : ceux d'origine. */
  function suivre() {
    const vivant = { ...DEFAUT };
    lire().then((v) => Object.assign(vivant, v), () => undefined);
    chrome.storage.onChanged.addListener((c, zone) => {
      if (zone === "local" && c.reglages) Object.assign(vivant, propre(c.reglages.newValue));
    });
    return vivant;
  }

  /** @type {any} */ (globalThis).Reglages = Object.freeze({ DEFAUT, lire, poser, suivre });
})();
