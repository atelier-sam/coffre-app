// @ts-check
// Ce que l'extension pose sur une page : un cadre de l'extension dans une racine fermée. La page ne le lit pas, ne le pilote pas et
// ne peut pas cliquer dedans. Partagé par la carte (contenu.js) et la liste des comptes (remplir.js).
(() => {
  "use strict";
  const sombre = () => matchMedia("(prefers-color-scheme: dark)").matches;

  /**
   * @param {{page: string, id: string, largeur: number, style: string, parent?: Element}} o
   * @returns {{hote: HTMLElement, boite: HTMLElement, cadre: HTMLIFrameElement, taille: (h: number, max: number) => void, fermer: () => void}}
   */
  function creer(o) {
    const s = sombre();
    const hote = document.createElement("div");
    hote.style.cssText = "all:initial;position:fixed;z-index:2147483647;top:0;left:0;width:0;height:0";
    const r = hote.attachShadow({ mode: "closed" });
    // Le flou doit vivre ICI : dans le cadre, il ne verrait que le cadre. Les calques : page, flou, exclusion, teinte ;
    // le grain est dans le cadre, car la politique d'images d'un site peut refuser un fond ajouté à sa page. Le flou est un FRÈRE du
    // cadre, jamais son parent : Chrome refuse de certifier visible (menu.js) un cadre pris dans un filtre.
    r.innerHTML = `<style>
      .b{position:fixed;width:${o.largeur}px;height:0;border-radius:12px;overflow:hidden;isolation:isolate;opacity:0;transform:translateY(-8px) scale(.98);
        transition:opacity .2s cubic-bezier(.05,.7,.1,1),transform .28s cubic-bezier(.05,.7,.1,1),height .2s cubic-bezier(.2,0,0,1);
        box-shadow:0 14px 34px -8px rgb(0 0 0/${s ? ".6" : ".28"}),0 0 0 .5px ${s ? "rgb(255 255 255/.14)" : "rgb(0 0 0/.16)"}}
      ${o.style}
      .b.la{opacity:1;transform:none}
      .verre{position:absolute;inset:0;border-radius:inherit;backdrop-filter:blur(30px) saturate(1.25)}
      .verre::before{content:"";position:absolute;inset:0;background:rgb(255 255 255/${s ? ".04" : ".1"});mix-blend-mode:exclusion}
      .verre::after{content:"";position:absolute;inset:0;background:${s ? "oklch(.19 .008 270/.94)" : "oklch(.995 .0024 270/.84)"}}
      iframe{position:absolute;inset:0;width:100%;height:100%;border:0;background:transparent;color-scheme:${s ? "dark" : "light"}}
      @media (prefers-reduced-motion:reduce){.b{transition:opacity .15s;transform:none!important}}
    </style><div class="b"><div class="verre"></div><iframe title="Coffre"></iframe></div>`;
    const boite = /** @type {HTMLElement} */ (r.querySelector(".b"));
    const cadre = /** @type {HTMLIFrameElement} */ (r.querySelector("iframe"));
    cadre.src = chrome.runtime.getURL(o.page) + `#${o.id}${s ? ",sombre" : ""}`;
    document.documentElement.append(hote);
    return {
      hote, boite, cadre,
      taille(h, max) { boite.style.height = `${Math.min(Math.max(h || 0, 40), max)}px`; boite.classList.add("la"); },
      fermer() { boite.classList.remove("la"); setTimeout(() => hote.remove(), 180); },
    };
  }
  /** @type {any} */ (globalThis).Incrustation = { creer };
})();
