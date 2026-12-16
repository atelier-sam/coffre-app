// @ts-check
// Le script de page (monde ISOLÉ) : il observe, il ne décide rien et n'affiche que le cadre de l'extension. Une valeur part au
// service de fond et ne revient jamais ici ; la page, elle, ne peut ni lire ni piloter le cadre (autre origine, racine fermée).
(() => {
  "use strict";
  const D = /** @type {any} */ (globalThis).Detecteur;
  const HOTE = location.host;
  const reglages = /** @type {any} */ (globalThis).Reglages.suivre();

  /** Le service de fond peut manquer (extension rechargée) : la page ne doit jamais s'en apercevoir. @param {object} m */
  const dire = (m) => { try { return chrome.runtime.sendMessage(m).catch(() => undefined); } catch { return Promise.resolve(undefined); } };

  /** @param {Element} e */
  const visible = (e) => e.isConnected && e.getClientRects().length > 0 && getComputedStyle(e).visibility !== "hidden";

  // ── Clés : copiées, ou affichées sur la page du fournisseur ────────────────────────────────────────────────────────────

  /** Le texte autour d'un élément, en remontant jusqu'à en avoir assez pour savoir de quoi la page parle. @param {Element | null} e */
  function autour(e) {
    let texte = "";
    for (let i = 0; e && i < 6 && texte.length < 240; i += 1, e = e.parentElement) {
      const champ = e instanceof HTMLInputElement || e instanceof HTMLTextAreaElement
        ? `${e.name} ${e.id} ${e.placeholder} ${[...(e.labels || [])].map((l) => l.textContent).join(" ")}` : "";
      texte = `${champ} ${e.getAttribute("aria-label") || ""} ${(/** @type {HTMLElement} */ (e).innerText || "").slice(0, 600)} ${texte}`;
    }
    return texte.slice(0, 1500);
  }

  const dites = new Set();
  /** @param {{service: string, champ: string, valeur: string, sure: boolean} | null} cle @param {boolean} geste */
  function proposerCle(cle, geste) {
    if (!cle || !reglages.cles || (!geste && dites.has(cle.valeur))) return;
    dites.add(cle.valeur);
    dire({ type: "cle", geste, ...cle });
  }

  /** @param {string} texte @param {Element | null} e */
  const copie = (texte, e) => proposerCle(D.copiee(texte, { hote: HOTE, chemin: location.pathname + location.hash, autour: autour(e) }), true);

  document.addEventListener("copy", () => {
    const a = document.activeElement;
    if ((a instanceof HTMLInputElement || a instanceof HTMLTextAreaElement) && a.type !== "password" && a.selectionStart !== null) {
      const t = a.value.slice(a.selectionStart, a.selectionEnd ?? undefined);
      if (t) { copie(t, a); return; }
    }
    const s = getSelection();
    const n = s && s.anchorNode;
    if (s && n) copie(s.toString(), n instanceof Element ? n : n.parentElement);
  }, true);

  // Un bouton « Copier » passe par navigator.clipboard, invisible d'ici : la valeur est cherchée tout près du bouton.
  const COPIER = /\b(copy|copi(er|é)|kopieren|clipboard|presse-papiers?)\b/i;

  /** @param {Element} bouton */
  function valeurPres(bouton) {
    const direct = ["data-clipboard-text", "data-copy", "data-value", "value"].map((a) => bouton.getAttribute(a) || "");
    for (const t of direct) if (t.length >= 16) return { t, e: bouton };
    /** @type {Element | null} */
    let zone = bouton;
    for (let i = 0; zone && i < 5; i += 1, zone = zone.parentElement) {
      for (const e of [...zone.querySelectorAll("input, textarea, code, pre, span, p, div, td")].slice(0, 200)) {
        const champ = e instanceof HTMLInputElement || e instanceof HTMLTextAreaElement;
        if (!champ && e.childElementCount) continue;
        const t = (champ ? e.value : e.textContent || "").trim();
        if (t.length >= 16 && D.copiee(t, { hote: HOTE, chemin: location.pathname, autour: autour(e) })) return { t, e };
      }
    }
    return null;
  }

  document.addEventListener("click", (ev) => {
    if (!ev.isTrusted) return;
    const cible = /** @type {Element | undefined} */ (ev.composedPath()[0]);
    const b = cible instanceof Element ? cible.closest("button, a, [role=button], [data-clipboard-text], clipboard-copy, summary") : null;
    if (b) {
      const nom = `${b.getAttribute("aria-label") || ""} ${b.getAttribute("title") || ""} ${b.className} ${b.id} ${(b.textContent || "").slice(0, 60)}`;
      if (COPIER.test(nom) || b.hasAttribute("data-clipboard-text")) {
        const v = valeurPres(b);
        if (v) copie(v.t, v.e);
      }
    }
    const envoi = cible instanceof Element ? cible.closest("a, button, input[type=submit], [role=button]") : null;
    if (envoi) tenter(envoi.closest("form"), envoi);
  }, true);

  // Sur la page du FOURNISSEUR seulement (github.com montre un jeton GitHub) : la clé est proposée dès qu'elle s'affiche. Ailleurs
  // (documentation, messagerie, dépôt de code), la même chaîne n'est qu'un texte, et il faut la copier.
  const service = D.service(HOTE);
  let attente = 0;
  function chercherAffichee() {
    attente = 0;
    const r = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    for (let i = 0; i < 6000 && r.nextNode(); i += 1) {
      const c = D.forme(r.currentNode.nodeValue || "");
      const e = r.currentNode.parentElement;
      if (c && c.service === service && e && visible(e)) { proposerCle(c, false); return; }
    }
    for (const e of document.querySelectorAll("input[readonly], textarea[readonly], input[type=text]")) {
      const c = D.forme(/** @type {HTMLInputElement} */ (e).value);
      if (c && c.service === service && visible(e)) { proposerCle(c, false); return; }
    }
  }
  if (window === top && D.fournisseur(service) && !/^(docs?|developers?|support|help|community|blog)\./.test(HOTE) && document.body) {
    const planifier = () => { attente ||= window.setTimeout(chercherAffichee, 400); };
    new MutationObserver(planifier).observe(document.body, { childList: true, subtree: true });
    planifier();
  }

  // ── Comptes : envoyés par un formulaire, puis proposés seulement si la connexion a réussi ──────────────────────────────

  /** @param {HTMLInputElement} e */
  const nomDe = (e) => `${e.name} ${e.id} ${e.placeholder} ${e.getAttribute("aria-label") || ""} ${[...(e.labels || [])].map((l) => l.textContent).join(" ")}`.slice(0, 300);
  /** @param {ParentNode} r */
  const mdps = (r) => /** @type {HTMLInputElement[]} */ ([...r.querySelectorAll("input[type=password]")]);

  let derniere = "";
  let guet = 0;
  /** « Mot de passe oublié » : rien n'a réussi, et ce qui a été tapé est justement faux. */
  function abandonner() { clearInterval(guet); derniere = ""; dire({ type: "abandon" }); }

  /** @param {HTMLFormElement | null} form @param {Element | null} [bouton] ce qui a été actionné, quand on le sait */
  function tenter(form, bouton = null) {
    // Google range déjà les comptes : sans demande de la personne, le mot de passe tapé ne quitte même pas la page.
    if (!reglages.comptes) return;
    const geste = bouton ? D.geste(`${bouton.textContent || ""} ${bouton.getAttribute("value") || ""} ${bouton.getAttribute("aria-label") || ""} ${bouton.getAttribute("href") || ""}`.slice(0, 300)) : "";
    if (bouton instanceof HTMLAnchorElement && geste !== "oubli") return; // un lien n'envoie pas de mot de passe
    const zone = form || document;
    const champs = mdps(zone).filter((e) => visible(e) || e.value);
    const textes = /** @type {HTMLInputElement[]} */ ([...zone.querySelectorAll("input")])
      .filter((e) => !["password", "submit", "button", "checkbox", "radio", "file"].includes(e.type));
    const id = D.identifiant(textes.map((e) => ({ valeur: e.value, type: e.type, autocomplete: e.autocomplete || "", nom: nomDe(e) })));
    if (!champs.length) {
      if (geste) { if (geste === "oubli") abandonner(); return; }
      // Connexion en deux écrans : l'identifiant d'abord, gardé en mémoire le temps que le mot de passe arrive.
      if (id && textes.some((e) => e.value && (/username|email/.test(e.autocomplete) || e.type === "email" || /login|identifi|user/i.test(nomDe(e))))) {
        dire({ type: "identifiant", valeur: id });
      }
      return;
    }
    const boutons = [...zone.querySelectorAll("button, input[type=submit]")].slice(0, 12)
      .map((b) => b.textContent || /** @type {HTMLInputElement} */ (b).value || "").join(" ");
    const v = D.formulaire(champs.map((e) => ({
      valeur: e.value, autocomplete: e.autocomplete || "", nom: nomDe(e), visible: visible(e),
      chiffres: e.inputMode === "numeric" || /^\\d/.test(e.pattern), max: e.maxLength,
    })), `${location.pathname} ${form ? boutons : boutons.slice(0, 200)}`);
    // Le même mot (« Réinitialiser ») envoie le NOUVEAU mot de passe sur la page d'après : celui-là est à ranger.
    if (geste === "oubli" && (!v || v.genre === "connexion")) { abandonner(); return; }
    if (!v || (geste === "autre" && v.genre === "connexion")) return;
    const cle = `${v.genre}\n${id}\n${v.motDePasse}`;
    if (cle === derniere) return;
    derniere = cle;
    dire({ type: "tentative", genre: v.genre, identifiant: id, motDePasse: v.motDePasse, chemin: v.genre === "connexion" ? location.pathname : "/" });
    guetter(champs[0]);
  }

  /** Une page sans rechargement : le champ qui disparaît dit que l'envoi a marché. Resté là, c'est un refus. @param {HTMLInputElement} e */
  function guetter(e) {
    let reste = 24;
    clearInterval(guet);
    guet = window.setInterval(() => {
      reste -= 1;
      if (!visible(e)) { clearInterval(guet); if (D.geste(location.pathname) !== "oubli") dire({ type: "reussite" }); } else if (reste <= 0) clearInterval(guet);
    }, 500);
  }

  document.addEventListener("submit", (ev) => { if (ev.target instanceof HTMLFormElement) tenter(ev.target, ev.submitter); }, true);
  document.addEventListener("keydown", (ev) => {
    const e = ev.composedPath()[0];
    if (ev.key === "Enter" && ev.isTrusted && e instanceof HTMLInputElement) tenter(e.form);
  }, true);

  // ── Le cadre ───────────────────────────────────────────────────────────────────────────────────────────────────────────

  if (window !== top) return;
  /** @type {any} */
  let vue = null;
  function fermer() { vue?.fermer(); vue = null; }

  /** @param {string} id @param {"haut" | "bas"} coin */
  function montrer(id, coin) {
    if (vue && vue.id === id) return;
    vue?.hote.remove();
    vue = { id, .../** @type {any} */ (globalThis).Incrustation.creer({ page: "cadre.html", id, largeur: 340,
      style: coin === "haut" ? ".b{right:16px;top:12px}" : ".b{right:16px;bottom:16px;transform:translateY(8px) scale(.98)}" }) };
  }

  chrome.runtime.onMessage.addListener((m, _, repondre) => {
    if (m.type === "hote") { repondre(HOTE); return; }
    if (m.type === "montrer") montrer(m.id, m.coin);
    else if (m.type === "fermer" && (!m.id || m.id === vue?.id)) fermer();
    else if (m.type === "taille" && vue && m.id === vue.id) vue.taille(Number(m.hauteur), 560);
  });

  const champVisible = () => mdps(document).some(visible);
  dire({ type: "page", connexion: champVisible(), oubli: D.geste(location.pathname) === "oubli" });
})();
