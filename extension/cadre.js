// @ts-check
/// <reference path="commun.js" />
// La carte posée sur la page. Elle vit dans l'origine de l'extension : la page ne la lit pas et ne clique pas dedans.
(async () => {
  const [id, theme] = location.hash.slice(1).split(",");
  document.documentElement.classList.toggle("sombre", theme === "sombre");
  const c = await demander("lire", { id });
  if (!c.ok) return; // cadre ouvert par une page, ou capture déjà tranchée : rien à montrer

  const cle = c.genre === "cle";
  const changement = c.genre === "changement";
  for (const e of document.querySelectorAll(cle ? ".compte" : ".cle")) /** @type {HTMLElement} */ (e).hidden = true;
  tuile($("tuile"), (cle && c.service) || c.hote);
  $("titre").textContent = cle ? (c.sure ? "Clé détectée" : "Ranger cette clé ?") : changement ? "Mettre à jour le mot de passe ?" : "Ranger ce compte ?";
  $("sous").textContent = c.hote;
  $("service").value = c.service || "";
  $("champ").value = c.champ || "";
  $("identifiant").value = c.identifiant || "";
  $("valeur").textContent = c.masque;
  $("ranger").textContent = changement ? "Mettre à jour" : "Ranger";
  // « Jamais ici » vaut pour un site où l'on se connecte ; une clé, elle, s'oublie une par une.
  $("second").textContent = cle || changement ? "Oublier" : "Jamais ici";

  /** @param {string} texte @param {keyof typeof ICONES | "roue" | ""} [signe] @param {string} [genre] */
  function dire(texte, signe = "info", genre = "") {
    $("note").hidden = !texte;
    $("note").className = `note ${genre}`;
    $("note").innerHTML = signe === "roue" ? '<span class="roue"></span>' : signe ? icone(signe, 14) : "";
    $("note").append(Object.assign(document.createElement("span"), { textContent: texte }));
  }

  let existe = () => false;
  let occupe = false;
  function etat() {
    if (occupe) return;
    $("ranger").disabled = cle ? !$("service").value.trim() || !$("champ").value.trim() : false;
    if (cle && existe()) dire("Remplace la valeur en place, gardée dans l'historique. Coffre te demandera de confirmer.", "historique");
    else if (changement) dire("L'ancien mot de passe reste dans l'historique de la fiche.", "historique");
    else dire("");
  }

  // Taille d'abord, sans attendre le coffre : la carte apparaît aussitôt.
  const taille = () => demander("taille", { id, hauteur: Math.ceil($("carte").getBoundingClientRect().height) });
  $("carte").hidden = false;
  etat();
  new ResizeObserver(taille).observe($("carte"));
  if (cle) {
    demander("services").then((r) => { existe = brancherNoms(r.services || [], etat); etat(); });
  }

  $("voir").addEventListener("click", async () => {
    const montre = $("voir").getAttribute("aria-pressed") !== "true";
    $("voir").setAttribute("aria-pressed", String(montre));
    $("valeur").textContent = montre ? (await demander("valeur", { id })).valeur : c.masque;
  });
  $("fermer").addEventListener("click", () => demander("tard", { id }));
  $("second").addEventListener("click", () => demander(cle || changement ? "oublier" : "jamais", { id }));

  // Un compte qu'on laisse de côté s'en va seul ; il reste dans la fenêtre de Coffre. Une clé, montrée une seule fois par son site, attend.
  if (!cle) {
    const t = setTimeout(() => demander("tard", { id }), 20_000);
    for (const g of ["pointerenter", "focusin"]) document.documentElement.addEventListener(g, () => clearTimeout(t), { once: true });
  }

  async function ranger() {
    if (occupe || $("ranger").disabled) return;
    occupe = true;
    $("ranger").disabled = true;
    $("second").hidden = true;
    dire("Coffre range…", "roue");
    // Verrouillé, ou valeur à remplacer : l'app est passée devant et attend un geste. Le dire, sinon la roue a l'air bloquée.
    const t = setTimeout(() => dire("Coffre.app attend ta réponse.", "roue"), 2500);
    const r = await demander("ranger", { id, service: $("service").value.trim(), champ: $("champ").value.trim(), identifiant: $("identifiant").value.trim() });
    clearTimeout(t);
    occupe = false;
    if (r.ok) {
      $("corps").style.display = "none";
      $("actions").hidden = true;
      if (r.connues) {
        $("titre").textContent = "Déjà dans le coffre";
        dire(r.connues.map((/** @type {any} */ x) => `${x.service} / ${x.champs.join(", ")}`).join(" · "), "check", "ok");
        setTimeout(() => demander("fini", { id }), 4000);
        return;
      }
      $("titre").textContent = cle ? "Clé rangée" : changement ? "Mot de passe à jour" : "Compte rangé";
      dire(cle ? `${$("service").value} / ${$("champ").value}` : $("identifiant").value || c.hote, "check", "ok");
      setTimeout(() => demander("fini", { id }), 2200);
      return;
    }
    $("second").hidden = false;
    $("ranger").disabled = false;
    $("ranger").textContent = "Réessayer";
    dire(r.absente ? "Coffre.app ne répond pas. La valeur attend ici, en mémoire." : r.error, "alerte", "alerte");
  }
  $("ranger").addEventListener("click", ranger);
  $("carte").addEventListener("keydown", (/** @type {KeyboardEvent} */ e) => {
    if (e.key === "Enter" && e.target instanceof HTMLInputElement) ranger();
    if (e.key === "Escape") demander("tard", { id });
  });
})();
