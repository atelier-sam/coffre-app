// @ts-check
/// <reference path="commun.js" />
// La liste des comptes, posée près du champ. Un choix ici fait partir un mot de passe : il n'est entendu que d'un clic réel, sur une
// liste que Chrome certifie visible et découverte. Une page qui la couvre, l'efface ou la déplace sous la souris n'obtient rien.
(async () => {
  const VUE_MS = 250;
  const [jeton, theme] = location.hash.slice(1).split(",");
  document.documentElement.classList.toggle("sombre", theme === "sombre");
  const liste = $("liste");

  let vueDepuis = 0;
  new IntersectionObserver((l) => {
    const e = /** @type {any} */ (l.at(-1));
    vueDepuis = e.isVisible ? vueDepuis || performance.now() : 0;
  }, /** @type {any} */ ({ threshold: [0.9], trackVisibility: true, delay: 100 })).observe(liste);
  /** @param {Event} ev */
  const sur = (ev) => ev.isTrusted && vueDepuis > 0 && performance.now() - vueDepuis > VUE_MS;

  /** @param {string} titre @param {string} sous @param {string} signe @returns {HTMLButtonElement} */
  function ligne(titre, sous, signe) {
    const b = document.createElement("button");
    b.className = "opt";
    b.setAttribute("role", "menuitem");
    b.innerHTML = `<span class="tuile p"></span><span class="g"><span class="t"></span><span class="s"></span></span>${signe}`;
    /** @type {HTMLElement} */ (b.querySelector(".t")).textContent = titre;
    const s = /** @type {HTMLElement} */ (b.querySelector(".s"));
    s.textContent = sous;
    s.hidden = !sous;
    return b;
  }
  /** @param {HTMLButtonElement} b @param {string} texte @param {string} signe */
  function dire(b, texte, signe) {
    const s = /** @type {HTMLElement} */ (b.querySelector(".s"));
    s.hidden = false;
    s.textContent = texte;
    b.querySelector(":scope > svg, :scope > .roue")?.remove();
    b.insertAdjacentHTML("beforeend", signe);
  }
  const ROUE = '<span class="roue"></span>';

  /** @param {any} r */
  function montrer(r) {
    liste.replaceChildren();
    if (r.etat === "verrouille") {
      const b = ligne("Coffre verrouillé", "Ouvrir pour remplir", icone("app", 14));
      const t = /** @type {HTMLElement} */ (b.querySelector(".tuile"));
      t.classList.add("cle");
      t.innerHTML = icone("cadenas", 14);
      b.addEventListener("click", async (ev) => {
        if (!ev.isTrusted) return;
        dire(b, "Déverrouille-le, la liste arrive", ROUE);
        demander("app");
        // La liste se remplit seule dès l'ouverture, tant que ce cadre est là.
        for (let i = 0; i < 80; i += 1) {
          await new Promise((f) => setTimeout(f, 1500));
          const n = await demander("menu", { jeton });
          if (!n.ok) { demander("menu-fermer", { jeton }); return; }
          if (n.etat !== "verrouille") { montrer(n); return; }
        }
      });
      liste.append(b);
      return;
    }
    if (!r.comptes.length) { demander("menu-fermer", { jeton }); return; }
    for (const c of r.comptes) {
      const b = ligne(c.identifiant || "Sans identifiant", c.exact ? "" : `rangé pour ${c.hote}`, r.approuve ? "" : icone("empreinte", 16));
      if (!r.approuve) b.title = "Touch ID, une fois par site jusqu'au verrouillage";
      tuile(/** @type {HTMLElement} */ (b.querySelector(".tuile")), c.hote);
      b.addEventListener("click", async (ev) => {
        if (!sur(ev)) return;
        for (const x of liste.querySelectorAll("button")) x.disabled = true;
        b.classList.add("choisi");
        dire(b, r.approuve ? "Remplissage…" : "Touch ID ou mot de passe du Mac", ROUE);
        const s = await demander("remplir", { jeton, id: c.id });
        if (s.ok) return; // la page ferme la liste en écrivant
        if (s.etat === "verrouille") { montrer(s); return; }
        for (const x of liste.querySelectorAll("button")) x.disabled = false;
        b.classList.remove("choisi");
        dire(b, s.absente ? "Coffre.app ne répond pas" : s.error, icone("alerte", 14));
      });
      liste.append(b);
    }
  }

  const r = await demander("menu", { jeton });
  if (!r.ok) return; // cadre ouvert par une page : il n'y a pas de demande à ce nom
  montrer(r);
  new ResizeObserver(() => demander("menu-taille", { jeton, hauteur: Math.ceil(liste.getBoundingClientRect().height) })).observe(liste);

  addEventListener("focus", () => liste.querySelector("button")?.focus());
  addEventListener("keydown", (ev) => {
    const l = /** @type {HTMLElement[]} */ ([...liste.querySelectorAll("button")]), i = l.indexOf(/** @type {any} */ (document.activeElement));
    if (ev.key === "ArrowDown") l[(i + 1) % l.length]?.focus();
    else if (ev.key === "ArrowUp" && i > 0) l[i - 1]?.focus();
    else if (ev.key === "Escape" || ev.key === "ArrowUp") demander("menu-fermer", { jeton });
    else return;
    ev.preventDefault();
  });
})();
