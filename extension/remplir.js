// @ts-check
// Remplir une connexion. D'origine, le choix se fait dans la FENÊTRE de l'extension et rien ne s'ouvre ici (reglages.js) ; si la personne
// le demande, la liste des comptes s'ouvre au clic dans un champ, dans un cadre de l'extension. Ce script sait OÙ écrire ;
// il n'apprend ni les comptes ni le choix, et ne reçoit un couple qu'après ce choix et son accord. Règles : docs/securite.
(() => {
  "use strict";
  const D = /** @type {any} */ (globalThis).Detecteur;
  const reglages = /** @type {any} */ (globalThis).Reglages.suivre();
  const LARGEUR = 300, MARGE = 8, HAUTEUR = 300;
  /** @param {object} m @returns {Promise<any>} */
  const dire = (m) => { try { return chrome.runtime.sendMessage(m).catch(() => undefined); } catch { return Promise.resolve(undefined); } };
  /** @param {Element} e */
  const visible = (e) => { const r = e.getBoundingClientRect(); return e.isConnected && r.width > 20 && r.height > 8 && getComputedStyle(e).visibility !== "hidden" && Number(getComputedStyle(e).opacity) > 0.1; };

  /** Les champs de connexion autour d'un champ, ou de la page. @param {HTMLInputElement | null} autour */
  function connexion(autour) {
    const zone = autour?.form || document;
    const champs = /** @type {HTMLInputElement[]} */ ([...zone.querySelectorAll("input")]).filter((e) => !e.disabled && !e.readOnly).slice(0, 60);
    const texte = [document.title, ...[...zone.querySelectorAll("button, input[type=submit], h1, h2")].slice(0, 12)
      .map((b) => b.textContent || /** @type {HTMLInputElement} */ (b).value || "")].join(" ").slice(0, 600);
    const r = D.connexion(champs.map((e) => ({
      type: e.type, autocomplete: e.autocomplete || "", visible: visible(e), chiffres: e.inputMode === "numeric" || /^\\d/.test(e.pattern), max: e.maxLength,
      nom: `${e.name} ${e.id} ${e.placeholder} ${e.getAttribute("aria-label") || ""} ${[...(e.labels || [])].map((l) => l.textContent).join(" ")}`.slice(0, 300),
    })), { chemin: location.pathname, texte });
    return { id: champs[r.id] || null, mdp: champs[r.mdp] || null };
  }

  // ── La liste ───────────────────────────────────────────────────────────────────────────────────────────────────────────

  /** @type {any} */
  let vue = null;
  /** @type {HTMLInputElement | null} */
  let champ = null;
  let demande = 0;

  function fermer() { demande += 1; vue?.fermer(); vue = null; }

  /** À droite du champ s'il y a la place : dessous, c'est la liste de Chrome. Sinon au-dessus, et à défaut dessous. */
  function placer() {
    if (!vue || !champ) return;
    if (!visible(champ)) { fermer(); return; }
    const c = champ.getBoundingClientRect(), b = vue.boite.style, h = Math.min(vue.boite.offsetHeight || 60, HAUTEUR);
    if (c.right + MARGE + LARGEUR + 12 <= innerWidth) {
      b.left = `${c.right + MARGE}px`;
      b.top = `${Math.max(8, Math.min(c.top, innerHeight - h - 8))}px`;
    } else {
      b.left = `${Math.max(8, Math.min(c.left, innerWidth - LARGEUR - 8))}px`;
      b.top = `${c.top - h - MARGE >= 4 ? c.top - h - MARGE : c.bottom + MARGE}px`;
    }
  }

  /** @param {HTMLInputElement} e */
  async function proposer(e) {
    if (!reglages.champs || (vue && champ === e)) return;
    const { id, mdp } = connexion(e);
    if (e !== id && e !== mdp) return;
    // Chrome a déjà rempli : rien à proposer par-dessus.
    if (id?.matches(":autofill") || mdp?.matches(":autofill")) return;
    fermer();
    champ = e;
    const tour = demande;
    const r = await dire({ type: "comptes" });
    // Le champ a pu être quitté pendant la question.
    if (!r?.jeton || tour !== demande || vue || document.activeElement !== e) return;
    vue = { id: r.jeton, .../** @type {any} */ (globalThis).Incrustation.creer({ page: "menu.html", id: r.jeton, largeur: LARGEUR, style: ".b{transform:translateY(-4px)}" }) };
    placer();
  }

  const champDe = (/** @type {Event} */ ev) => { const e = ev.composedPath()[0]; return ev.isTrusted && e instanceof HTMLInputElement ? e : null; };
  document.addEventListener("click", (ev) => {
    const e = champDe(ev);
    if (e) proposer(e); else if (ev.isTrusted && vue && ev.composedPath()[0] !== vue.hote) fermer();
  }, true);
  document.addEventListener("keydown", (ev) => {
    if (!vue || !ev.isTrusted) return;
    if (ev.key === "Escape" || ev.key === "Tab") fermer();
    else if (ev.key === "ArrowDown") { ev.preventDefault(); ev.stopPropagation(); vue.cadre.focus(); }
  }, true);
  // Taper soi-même, c'est avoir choisi.
  document.addEventListener("input", (ev) => { if (ev.isTrusted && vue) fermer(); }, true);
  addEventListener("scroll", placer, { capture: true, passive: true });
  addEventListener("resize", placer, { passive: true });

  // ── Écrire ─────────────────────────────────────────────────────────────────────────────────────────────────────────────

  /** Comme une saisie : la valeur posée par l'accesseur d'origine, puis les événements que les cadres d'application écoutent.
   * @param {HTMLInputElement} e @param {string} v */
  function ecrire(e, v) {
    e.focus({ preventScroll: true });
    e.value = v;
    e.dispatchEvent(new InputEvent("input", { bubbles: true, composed: true, inputType: "insertReplacementText" }));
    e.dispatchEvent(new Event("change", { bubbles: true }));
    if (!matchMedia("(prefers-reduced-motion: reduce)").matches) {
      e.animate([{ boxShadow: "0 0 0 2px oklch(.62 .15 275/.9)" }, { boxShadow: "0 0 0 7px oklch(.62 .15 275/0)" }], { duration: 700, easing: "cubic-bezier(.05,.7,.1,1)" });
    }
  }

  /** @param {{identifiant: string, motDePasse: string}} c */
  function remplir(c) {
    const cible = champ && champ.isConnected ? champ : null;
    fermer();
    const { id, mdp } = connexion(cible);
    if (id && c.identifiant && id.value !== c.identifiant) ecrire(id, c.identifiant);
    if (mdp) ecrire(mdp, c.motDePasse);
    if (!mdp && id) attendreLeMotDePasse();
    return { identifiant: !!id, motDePasse: !!mdp };
  }

  // Connexion en deux temps : le deuxième écran se remplit seul, sur cette page ou la suivante. C'est le service de fond qui sait
  // quel compte vient d'être choisi ; cette page ne fait que dire « un champ de mot de passe est là ».
  function attendreLeMotDePasse() {
    const fin = Date.now() + 120_000;
    const o = new MutationObserver(() => {
      const pret = connexion(null).mdp;
      if (!pret && Date.now() < fin) return;
      o.disconnect();
      if (pret) dire({ type: "suite" });
    });
    o.observe(document.documentElement, { childList: true, subtree: true, attributes: true, attributeFilter: ["class", "style", "hidden", "type"] });
  }

  chrome.runtime.onMessage.addListener((m, _, repondre) => {
    if (m.type === "couple") repondre(remplir(m));
    else if (m.type === "ou") {
      // La fenêtre demande où se connecter dans cet onglet. La réponse passe par un message à part : c'est Chrome qui y dit l'origine.
      const c = connexion(null), rang = c.mdp ? 2 : c.id ? 1 : 0;
      if (!rang && window !== top) { repondre(true); return false; }
      dire({ type: "lieu", jeton: m.jeton, rang }).then(() => repondre(true));
      return true;
    }
    else if (m.type === "menu-taille" && vue?.id === m.jeton) { vue.taille(Number(m.hauteur), HAUTEUR); placer(); }
    else if (m.type === "menu-fermer" && vue?.id === m.jeton) { fermer(); champ?.focus(); }
    return false;
  });

  const ici = connexion(null);
  if (ici.id || ici.mdp) dire({ type: "connexion", motDePasse: !!ici.mdp });
})();
