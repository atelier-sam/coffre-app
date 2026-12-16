// @ts-check
/// <reference path="commun.js" />
// La fenêtre du bouton : les comptes du site ouvert, ce qui attend d'être rangé, une clé à ranger à la main, les réglages.
// C'est d'ICI que Coffre remplit d'origine : la page garde le remplissage de Chrome, et rien ne s'ouvre par-dessus.
(async () => {
  document.documentElement.classList.toggle("sombre", matchMedia("(prefers-color-scheme: dark)").matches);
  const [onglet] = await chrome.tabs.query({ active: true, currentWindow: true });
  const tab = onglet?.id;
  const ROUE = '<span class="roue"></span>';
  let hote = "";

  // ── Les trois vues ─────────────────────────────────────────────────────────────────────────────────────────────────────

  const VUES = { site: "", cle: "Ranger une clé", reglages: "Réglages" };
  /** @param {keyof typeof VUES} nom */
  function aller(nom) {
    const racine = nom === "site";
    for (const v of Object.keys(VUES)) {
      $(`v-${v}`).style.setProperty("--sens", racine ? "-10px" : "10px");
      $(`v-${v}`).hidden = v !== nom;
    }
    $("retour").hidden = racine;
    $("outils").hidden = !racine;
    $("tuile").hidden = !racine || !hote;
    $("titre").textContent = VUES[nom] || hote || "Coffre";
  }
  $("retour").addEventListener("click", () => aller("site"));
  $("roue").addEventListener("click", () => aller("reglages"));
  $("plus").addEventListener("click", () => { aller("cle"); $($("service").value ? "champ" : "service").focus(); });
  const ouvrirLApp = async () => { if ((await demander("app")).ok) close(); };
  $("app").addEventListener("click", ouvrirLApp);
  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape" && $("v-site").hidden) { ev.preventDefault(); aller("site"); return; }
    if (ev.key !== "ArrowDown" && ev.key !== "ArrowUp") return;
    const l = /** @type {HTMLElement[]} */ ([...document.querySelectorAll("#v-site:not([hidden]) .compte:not(:disabled)")]);
    if (!l.length) return;
    const i = l.indexOf(/** @type {any} */ (document.activeElement));
    l[(i + (ev.key === "ArrowDown" ? 1 : l.length - (i < 0 ? 0 : 1))) % l.length]?.focus();
    ev.preventDefault();
  });

  // ── Les comptes du site ────────────────────────────────────────────────────────────────────────────────────────────────

  /** @param {HTMLElement} ou @param {string} texte @param {keyof typeof ICONES} signe @param {string} [genre] */
  function dire(ou, texte, signe, genre = "") {
    ou.hidden = !texte;
    ou.className = `note ${genre}`;
    ou.innerHTML = icone(signe, 14);
    ou.append(Object.assign(document.createElement("span"), { textContent: texte }));
  }

  /** @param {string} titre @param {string} sous @param {string} nom @param {string} signe */
  function ligne(titre, sous, nom, signe) {
    const b = document.createElement("button");
    b.className = "compte";
    b.innerHTML = `<span class="tuile p"></span><span class="g"><span class="t"></span><span class="s"></span></span>${signe}`;
    tuile(/** @type {HTMLElement} */ (b.querySelector(".tuile")), nom);
    /** @type {HTMLElement} */ (b.querySelector(".t")).textContent = titre;
    const s = /** @type {HTMLElement} */ (b.querySelector(".s"));
    s.textContent = sous;
    s.style.display = sous ? "" : "none";
    return b;
  }

  /** @param {keyof typeof ICONES} signe @param {string} titre @param {string} sous @param {string} [geste] @param {() => void} [faire] */
  function vide(signe, titre, sous, geste, faire) {
    $("comptes").hidden = true;
    $("vide").hidden = false;
    $("vide-signe").innerHTML = icone(signe, 19);
    $("vide-titre").textContent = titre;
    $("vide-sous").textContent = sous;
    $("vide-geste").hidden = !geste;
    $("vide-geste").textContent = geste || "";
    $("vide-geste").onclick = faire || null;
  }

  /** @param {any} r */
  function montrer(r) {
    if (r.hote) { hote = r.hote; tuile($("tuile"), hote); if (!$("v-site").hidden) aller("site"); }
    dire($("note-site"), "", "info");
    if (r.absente) { vide("alerte", "Coffre.app ne répond pas", "Ouvre l'application, puis reviens ici.", "Ouvrir", ouvrirLApp); return; }
    if (r.etat === "verrouille") { vide("cadenas", "Coffre verrouillé", "", "Déverrouiller", attendreLOuverture); return; }
    if (!r.comptes?.length) { vide("key", r.hote ? "Aucun compte pour ce site" : "Rien à remplir ici", ""); return; }
    $("vide").hidden = true;
    $("comptes").hidden = false;
    $("comptes").replaceChildren(...r.comptes.map((/** @type {any} */ c) => {
      const b = ligne(c.identifiant || "Sans identifiant", c.exact ? "" : `rangé pour ${c.hote}`, c.hote, !r.champs ? "" : icone(r.approuve ? "remplir" : "empreinte", 17));
      const qui = /** @type {HTMLElement} */ (b.querySelector(".tuile"));
      qui.classList.add("qui");
      qui.textContent = (c.identifiant || "?").slice(0, 1).toUpperCase();
      b.disabled = !r.champs;
      b.title = !r.champs ? "" : r.approuve ? "Remplir" : "Remplir, avec Touch ID la première fois";
      b.addEventListener("click", (ev) => { if (ev.isTrusted) remplir(b, r.jeton, c.id); });
      return b;
    }));
    if (!r.champs) dire($("note-site"), "Pas de champ de connexion sur cette page.", "info");
  }

  /** @param {HTMLButtonElement} b @param {string} jeton @param {string} id */
  async function remplir(b, jeton, id) {
    const tous = /** @type {HTMLButtonElement[]} */ ([...$("comptes").querySelectorAll("button")]);
    for (const x of tous) { x.disabled = true; x.classList.toggle("pale", x !== b); }
    const signe = /** @type {Element} */ (b.querySelector(":scope > svg"));
    signe.outerHTML = ROUE;
    // Touch ID prend la main et Chrome ferme cette fenêtre : le service de fond finit le remplissage sans elle.
    const r = await demander("remplir", { jeton, id, tab });
    if (r.ok) { close(); return; }
    for (const x of tous) { x.disabled = false; x.classList.remove("pale"); }
    const roue = b.querySelector(":scope > .roue");
    if (roue) roue.outerHTML = signe.outerHTML;
    if (r.etat === "verrouille") montrer({ etat: "verrouille" });
    else dire($("note-site"), r.absente ? "Coffre.app ne répond pas." : r.error, "alerte", "alerte");
  }

  async function attendreLOuverture() {
    demander("app");
    $("vide-geste").disabled = true;
    $("vide-sous").textContent = "Les comptes arrivent dès l'ouverture.";
    for (let i = 0; i < 80; i += 1) {
      await new Promise((f) => setTimeout(f, 1200));
      const n = await demander("site", { tab });
      if (n.etat !== "verrouille") { $("vide-geste").disabled = false; montrer(n); return; }
    }
    $("vide-geste").disabled = false;
  }

  demander("site", { tab }).then(montrer);

  // ── Ce qui attend, et les réglages ─────────────────────────────────────────────────────────────────────────────────────

  const e = await demander("etat", {});
  $("attente").hidden = !e.captures?.length && !e.perdues;
  $("captures").replaceChildren(...(e.captures || []).map((/** @type {any} */ c) => {
    const b = ligne(c.genre === "cle" ? `${c.service} / ${c.champ}` : c.identifiant || c.hote, c.hote, c.service || c.hote, icone("chevr", 14));
    b.addEventListener("click", async () => { await demander("reprendre", { id: c.id, tab }); close(); });
    return b;
  }));
  if (e.perdues) {
    const s = e.perdues > 1 ? "s" : "";
    dire($("perdues"), `${e.perdues} capture${s} en trop, retirée${s}.`, "alerte", "alerte");
    demander("lePerdues");
  }

  /** @param {{champs: boolean, comptes: boolean}} v */
  const expliquer = (v) => {
    $("s-champs").textContent = v.champs ? "Coffre s'ouvre au clic, à côté de Google" : "Google remplit, Coffre reste dans cette fenêtre";
    $("s-comptes").textContent = v.comptes ? "Coffre le propose, en plus de Google" : "Google s'en charge";
  };
  const choix = e.reglages || {};
  expliquer(choix);

  // ── Qui remplit ──
  /** @param {string} qui @param {any} etatChrome */
  function remplisseur(qui, etatChrome) {
    for (const b of document.querySelectorAll("[data-remplisseur]")) b.setAttribute("aria-checked", String(/** @type {HTMLElement} */ (b).dataset.remplisseur === qui));
    const coffre = qui === "coffre";
    $("t-remplisseur").textContent = coffre ? "Coffre remplit" : "Google remplit";
    $("s-remplisseur").textContent = coffre ? "Remplissage de Chrome coupé" : "Coffre reste dans cette fenêtre";
    for (const l of document.querySelectorAll("[data-google]")) /** @type {HTMLElement} */ (l).hidden = coffre;
    const tenus = Object.values(etatChrome || {}).filter((x) => /** @type {any} */ (x).tenu).length;
    const actifs = Object.values(etatChrome || {}).filter((x) => /** @type {any} */ (x).actif).length;
    const note = coffre && (tenus || actifs)
      ? "Chrome garde la main sur une partie de son remplissage (règle de l'entreprise ou autre extension)."
      : coffre ? "Ton iPhone ne reçoit plus les nouveaux mots de passe : ils vont dans Coffre." : "";
    $("note-remplisseur").hidden = !note;
    $("note-remplisseur").textContent = note;
  }
  remplisseur(choix.remplisseur || "google", e.chrome);
  for (const b of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-remplisseur]"))) {
    b.addEventListener("click", async () => {
      const qui = b.dataset.remplisseur;
      if (qui === choix.remplisseur) return;
      // Le geste de la personne est ICI : la demande de permission ne peut partir que de cette page.
      if (qui === "coffre" && !(await chrome.permissions.request({ permissions: ["privacy"] }))) return;
      const r = await demander("remplisseur", { valeur: qui });
      if (r.ok) { choix.remplisseur = qui; remplisseur(qui, r.chrome); }
    });
  }
  for (const b of /** @type {NodeListOf<HTMLInputElement>} */ (document.querySelectorAll("[data-reglage]"))) {
    const nom = /** @type {string} */ (b.dataset.reglage);
    b.checked = choix[nom] === true;
    b.addEventListener("change", async () => {
      choix[nom] = b.checked;
      expliquer(choix);
      if (!(await demander("reglage", { nom, valeur: b.checked })).ok) { b.checked = !b.checked; choix[nom] = b.checked; expliquer(choix); }
    });
  }

  let exclus = /** @type {string[]} */ (e.exclus || []);
  function ignores() {
    const lignes = exclus.map((h) => {
      const d = document.createElement("div");
      d.className = "reglage";
      d.innerHTML = `<span class="g t"></span><button class="icone" title="Retirer" aria-label="Retirer">${icone("x", 13)}</button>`;
      /** @type {HTMLElement} */ (d.querySelector(".t")).textContent = h;
      /** @type {HTMLElement} */ (d.querySelector("button")).addEventListener("click", () => ignorer(h, false));
      return d;
    });
    if (hote && !exclus.includes(hote)) {
      const b = document.createElement("button");
      b.className = "reglage";
      b.innerHTML = `<span class="g t"></span><span class="suite">${icone("plus", 14)}</span>`;
      /** @type {HTMLElement} */ (b.querySelector(".t")).textContent = `Ignorer ${hote}`;
      b.addEventListener("click", () => ignorer(hote, true));
      lignes.push(/** @type {any} */ (b));
    }
    if (!lignes.length) lignes.push(Object.assign(document.createElement("div"), { className: "reglage rien", textContent: "Aucun" }));
    $("ignores").replaceChildren(...lignes);
  }
  /** @param {string} h @param {boolean} oui */
  async function ignorer(h, oui) {
    await demander("exclusion", { hote: h, exclu: oui });
    exclus = oui ? [...exclus, h] : exclus.filter((x) => x !== h);
    ignores();
  }
  $("roue").addEventListener("click", ignores);

  $("point").classList.add(e.app ? "ok" : "ko");
  $("lien").textContent = e.app ? "Relié" : "Ne répond pas";
  $("lien").title = e.erreur || "";
  chrome.commands.getAll().then((l) => { $("touches").textContent = l.find((c) => c.name === "_execute_action")?.shortcut || "Aucun"; });
  $("raccourci").addEventListener("click", () => { chrome.tabs.create({ url: "chrome://extensions/shortcuts" }); close(); });

  // ── Une clé, à la main ─────────────────────────────────────────────────────────────────────────────────────────────────

  let existe = () => false;
  const maj = () => {
    $("ranger").disabled = !["service", "champ", "valeur"].every((x) => $(x).value.trim());
    dire($("note"), existe() ? "Remplace la valeur en place, gardée dans l'historique." : "", "historique");
  };
  $("valeur").addEventListener("input", maj);
  $("plus").addEventListener("click", () => { if (!$("service").value && hote) { $("service").value = /** @type {any} */ (globalThis).Detecteur.service(hote); maj(); } });
  const r = e.app ? await demander("services") : {};
  existe = brancherNoms(r.services || [], maj);
  maj(); // on a pu taper avant l'arrivée de la liste
  $("main").addEventListener("submit", async (/** @type {SubmitEvent} */ ev) => {
    ev.preventDefault();
    if ($("ranger").disabled) return;
    $("ranger").disabled = true;
    const s = await demander("main", { service: $("service").value.trim(), champ: $("champ").value.trim(), valeur: $("valeur").value, page: hote || "chrome" });
    if (s.ok) { $("valeur").value = ""; dire($("note"), `${$("service").value} / ${$("champ").value} rangé.`, "check", "ok"); }
    else { $("ranger").disabled = false; dire($("note"), s.error, "alerte", "alerte"); }
  });
})();
