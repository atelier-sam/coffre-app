// L'extension dans un vrai Chromium, sur des pages fabriquées, reliée à une doublure de l'hôte natif. Lancé par banc/jouer.sh.
// La moitié des cas vérifie qu'elle SE TAIT. Aucune valeur réelle.
import { strict as assert } from "node:assert";
import { chmodSync, cpSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
const { chromium } = createRequire("/p/")("playwright");

const D = "/tmp/banc", EXT = "/tmp/ext", ID = "cjhheajljcaondfpolbpfihgpbeaffib", SORTIE = process.env.SORTIE || "/sortie";
mkdirSync(`${D}/profil/NativeMessagingHosts`, { recursive: true });
cpSync("/e", EXT, { recursive: true });
{ // La permission « privacy » est optionnelle : Chrome la demanderait par une fenêtre que le banc ne sait pas cliquer. Accordée d'office ici.
  const m = JSON.parse(readFileSync(`${EXT}/manifest.json`, "utf8"));
  m.permissions.push("privacy");
  writeFileSync(`${EXT}/manifest.json`, JSON.stringify(m));
}
cpSync("/e/banc/faux-hote.mjs", `${D}/hote.mjs`);
chmodSync(`${D}/hote.mjs`, 0o755);
const manifeste = JSON.stringify({ name: "com.atelier.coffre", description: "banc", path: `${D}/hote.mjs`, type: "stdio", allowed_origins: [`chrome-extension://${ID}/`] });
for (const d of [`${D}/profil/NativeMessagingHosts`, "/etc/chromium/native-messaging-hosts", "/etc/opt/chrome/native-messaging-hosts", "/etc/opt/chrome_for_testing/native-messaging-hosts"]) {
  mkdirSync(d, { recursive: true });
  writeFileSync(`${d}/com.atelier.coffre.json`, manifeste);
}
const mode = (m) => writeFileSync(`${D}/mode`, m);
const recus = (action) => readFileSync(`${D}/recus.jsonl`, "utf8").split("\n").filter(Boolean).map((l) => JSON.parse(l)).filter((m) => !action || m.action === action);

const hexa = (n) => Array.from({ length: n }, (_, i) => "0123456789abcdef"[(i * 7 + (i >> 2) * 3) % 16]).join("");
const alea = (n) => Array.from({ length: n }, (_, i) => "aB3dE5fG7hJ9kLmN0pQrS2tUvW4xYz61"[(i * 7 + (i >> 3)) % 32]).join("");
const JETON = "e9c4" + hexa(56) + "7f21", GHP = "ghp_" + alea(36);

const STYLE = `<style>body{margin:0;font:15px/1.5 system-ui;background:#f6f7f9;color:#1f2328}header{background:linear-gradient(90deg,#1e4fd8,#3b2a8f 60%,#3ccf9b);height:150px}
main{max-width:560px;margin:-60px 0 0 60px;background:#fff;border-radius:12px;padding:28px;box-shadow:0 1px 4px #0002}input{display:block;width:100%;box-sizing:border-box;padding:9px;margin:4px 0 14px;border:1px solid #d0d7de;border-radius:6px;font:inherit}button{padding:9px 16px;border-radius:6px;border:0;background:#1f6feb;color:#fff;font:inherit}code{background:#eef;padding:6px;display:inline-block;font-size:12px}</style>`;
// MAGASIN=1 : les mêmes parcours au format des captures du Chrome Web Store (1 280 × 800), sur une page sobre.
const MAGASIN = !!process.env.MAGASIN;
const SOBRE = `<style>body{background:#eef0f4}header{height:0}main{margin:64px 0 0 56px;max-width:300px;padding:26px 28px}h2{margin:0 0 18px;font-size:21px}button{width:100%}</style>`;
const p = (titre, corps) => `<!doctype html><meta charset=utf-8><title>${titre}</title>${STYLE}${MAGASIN ? SOBRE : ""}<header></header><main><h2>${titre}</h2>${corps}</main>`;
const connexion = (action, o = "") => p("Connexion", `<form action="${action}"><label>Identifiant<input name=login autocomplete=username></label><label>Mot de passe<input type=password name=password ${o}></label><button>Se connecter</button></form>`);
const PAGES = {
  "https://my.nordaccount.com/jetons": p("Jeton d'accès", `<p>Votre nouveau jeton. Il ne sera plus affiché.</p><div><code>${JETON}</code> <button type=button id=c>Copier</button></div>`),
  "https://github.com/settings/tokens": p("Personal access tokens", `<div id=z>Generate new token</div><script>setTimeout(()=>{z.innerHTML='<code>${GHP}</code>'},300)</script>`),
  "https://docs.github.com/auth": p("Exemple", `<p>curl avec <code>${GHP}</code></p>`),
  "https://git.exemple.fr/atelier/depot/commits": p("Commits", `<div>commit <code>${hexa(40)}</code> <button type=button id=c title="Copier le SHA">Copier</button></div>`),
  "https://forum.exemple/connexion": connexion("/accueil"),
  "https://forum.exemple/accueil": p("Bienvenue", "<p>Vous êtes connecté.</p>"),
  "https://oubli.exemple/connexion": p("Connexion", `<form action="/accueil"><label>Identifiant<input name=login autocomplete=username></label><label>Mot de passe<input type=password name=password></label><button>Se connecter</button> <a href="/oubli" id=lien>Mot de passe oublié ?</a> <button type=button id=ici onclick="document.querySelector('form').outerHTML='<p>Adresse pour recevoir le lien</p>'">Mot de passe oublié</button></form>`),
  "https://oubli.exemple/oubli": p("Mot de passe oublié", `<form><label>Adresse<input type=email name=mail></label><button>Recevoir le lien</button></form>`),
  "https://oubli.exemple/accueil": p("Bienvenue", ""),
  "https://oubli.exemple/page2": p("Une autre page", ""),
  "https://refus.exemple/connexion": connexion("/connexion"),
  "https://spa.exemple/connexion": p("Connexion", `<div id=z><label>Adresse<input type=email name=mail></label><label>Mot de passe<input type=password></label><button type=button id=c>Se connecter</button></div><script>c.onclick=()=>setTimeout(()=>{z.innerHTML='Bonjour'},400)</script>`),
  "https://deux.exemple/connexion": p("Connexion", `<form action=/mdp><label>Identifiant<input name=login autocomplete=username></label><button>Suivant</button></form>`),
  "https://deux.exemple/mdp": p("Mot de passe", `<form action=/accueil><label>Mot de passe<input type=password name=password></label><button>Se connecter</button></form>`),
  "https://deux.exemple/accueil": p("Bienvenue", ""),
  "https://forum.exemple/securite": p("Changer de mot de passe", `<form action=/accueil><label>Actuel<input type=password autocomplete=current-password></label><label>Nouveau<input type=password autocomplete=new-password></label><label>Confirmer<input type=password autocomplete=new-password></label><button>Enregistrer</button></form>`),
  "https://comptes.exemple/connexion": connexion("/accueil"),
  "https://comptes.exemple/accueil": p("Bienvenue", ""),
  "https://comptes.exemple/inscription": p("Créer un compte", `<form><label>Adresse<input type=email name=mail></label><label>Mot de passe<input type=password autocomplete=new-password></label><button>Créer mon compte</button></form>`),
  "https://comptes.exemple/cadre": p("Espace client", `<iframe id=f src="https://sso.comptes.exemple/connexion" style="width:100%;height:330px;border:0"></iframe>`),
  "https://sso.comptes.exemple/connexion": connexion("/accueil"),
  "https://temps.exemple/connexion": p("Connexion", `<form action=/mdp><label>Identifiant<input name=login autocomplete=username></label><button>Suivant</button></form>`),
  "https://temps.exemple/mdp": p("Mot de passe", `<form action=/accueil><label>Mot de passe<input type=password name=password></label><button>Se connecter</button></form>`),
  "https://mechant.exemple/piege": p("Jeu gratuit", `<iframe id=f src="https://comptes.exemple/connexion" style="width:100%;height:330px;border:0"></iframe>`),
  "https://comptes.exemple/pub": p("Espace client", `<iframe id=f src="https://mechant.exemple/connexion" style="width:100%;height:330px;border:0"></iframe>`),
  "https://mechant.exemple/connexion": connexion("/accueil"),
};

mode("ouvert");
writeFileSync(`${D}/recus.jsonl`, "");
const ctx = await chromium.launchPersistentContext(`${D}/profil`, { channel: "chromium", headless: true, colorScheme: process.env.THEME || "dark",
  viewport: MAGASIN ? { width: 800, height: 500 } : { width: 1180, height: 640 }, deviceScaleFactor: MAGASIN ? 1.6 : 2, args: [`--disable-extensions-except=${EXT}`, `--load-extension=${EXT}`] });
await ctx.route(/^https:/, (r) => {
  const u = new URL(r.request().url());
  const corps = PAGES[u.origin + u.pathname];
  // La politique la plus dure : le cadre doit s'afficher sur un site qui n'autorise aucune iframe.
  return r.fulfill(corps ? { body: corps, contentType: "text/html", headers: corps.includes("<iframe") ? {} : { "content-security-policy": "frame-src 'none'; default-src 'self' 'unsafe-inline'" } } : { status: 404, body: "" });
});
const [sw] = ctx.serviceWorkers().length ? ctx.serviceWorkers() : [await ctx.waitForEvent("serviceworker")];
const erreurs = [];
sw.on("console", (m) => { if (m.type() === "error") erreurs.push(m.text()); });

const attendre = (ms) => new Promise((f) => setTimeout(f, ms));
async function ouvrir(url) {
  const page = await ctx.newPage();
  page.on("pageerror", (e) => erreurs.push(`${url} : ${e.message}`));
  page.on("console", (m) => { if (m.type() === "error" && !/favicon|404/.test(m.text())) erreurs.push(`${url} : ${m.text()}`); });
  await page.goto(url);
  return page;
}
async function carte(page, delai = 5000) {
  for (const fin = Date.now() + delai; Date.now() < fin; await attendre(100)) {
    const f = page.frames().find((x) => x.url().includes("cadre.html"));
    if (f && await f.locator("#carte").isVisible().catch(() => false)) { await attendre(450); return f; }
  }
  return null;
}
async function menu(page, delai = 4000) {
  for (const fin = Date.now() + delai; Date.now() < fin; await attendre(100)) {
    const f = page.frames().find((x) => x.url().includes("menu.html"));
    if (f && await f.locator(".opt").first().isVisible().catch(() => false)) { await attendre(700); return f; }
  }
  return null;
}
const muette = async (page, ms = 2500) => assert.equal(await carte(page, ms), null, "l'extension aurait dû se taire");
const vue = (page, nom) => page.screenshot({ path: `${SORTIE}/${nom}.png` });
const regler = async (r) => { await sw.evaluate(async (v) => { const a = (await chrome.storage.local.get("reglages")).reglages; await chrome.storage.local.set({ reglages: { ...a, ...v } }); }, r); await attendre(100); };
/** La fenêtre du bouton, posée sur `page`. Playwright ne la pilote pas : elle s'ouvre en onglet, et croit que l'onglet actif est `page`. */
async function fenetre(page) {
  const url = page ? page.url() : "";
  const tab = page ? await sw.evaluate(async () => (await chrome.tabs.query({ active: true, currentWindow: true }))[0]?.id ?? (await chrome.tabs.query({ active: true }))[0]?.id) : undefined;
  assert.ok(!page || tab !== undefined, url);
  const f = await ctx.newPage();
  await f.setViewportSize({ width: 340, height: 470 });
  await f.addInitScript((id) => { chrome.tabs.query = async () => (id === undefined || id === null ? [] : [{ id }]); window.close = () => {}; }, tab);
  f.on("pageerror", (e) => erreurs.push(`fenêtre : ${e.message}`));
  await f.goto(`chrome-extension://${ID}/fenetre.html`);
  await attendre(400);
  return f;
}
const titre = (f) => f.locator("#titre").textContent();
async function connecter(page, id, mdp) {
  await page.fill("input:not([type=password])", id);
  await page.fill("input[type=password]", mdp);
  await page.click("button");
}

const cas = {
  async "d'origine, Google d'abord : ni liste, ni carte de compte, et aucun mot de passe ne quitte la page"() {
    const page = await ouvrir("https://forum.exemple/connexion");
    await page.click("input[name=login]");
    assert.equal(await menu(page, 1200), null);
    await connecter(page, "alice", "motdepasse-essai-0");
    await muette(page);
    assert.equal(recus("site-accounts").length + recus("site-state").length, 0, "Coffre.app n'est même pas réveillée");
    assert.ok(!JSON.stringify(await sw.evaluate(() => chrome.storage.session.get())).includes("motdepasse-essai-0"));
    await page.close();
    // La suite éprouve ce que la personne peut allumer.
    await regler({ champs: true, comptes: true });
  },
  async "jeton copié au bouton : service, champ, puis rangé"() {
    const page = await ouvrir("https://my.nordaccount.com/jetons");
    await muette(page, 900); // affiché, pas copié, forme inconnue : rien
    await page.click("#c");
    const f = await carte(page);
    assert.ok(f, "aucune carte");
    assert.equal(await f.locator("#service").inputValue(), "nordvpn");
    assert.equal(await f.locator("#champ").inputValue(), "access_token");
    await f.fill("#champ", "token");
    await f.locator("#note").getByText("Remplace").waitFor();
    assert.ok(!(await f.locator("body").innerText()).includes(JETON), "valeur montrée sans demande");
    await f.locator("#champ").blur(); // ferme la liste de suggestions, qui avalerait le clic suivant
    await attendre(400);
    const bas = await f.evaluate(() => [document.getElementById("ranger").getBoundingClientRect().bottom, innerHeight]);
    assert.ok(bas[0] <= bas[1], `boutons hors de la carte : ${bas}`);
    await vue(page, "1-jeton");
    await f.click("#voir");
    await f.locator("#valeur", { hasText: JETON }).waitFor();
    await f.fill("#champ", "token_api");
    await f.click("#ranger");
    await f.locator("#titre", { hasText: "Clé rangée" }).waitFor();
    await attendre(300);
    assert.ok(await f.evaluate(() => innerHeight) < 120, "la carte ne rétrécit pas après le rangement");
    await vue(page, "2-jeton-range");
    assert.deepEqual(recus("save-service"), [{ action: "save-service", service: "nordvpn", champ: "token_api", value: JETON, page: "my.nordaccount.com" }]);
    await attendre(2600);
    assert.equal(page.frames().length, 1, "la carte reste affichée");
    await page.close();
  },
  async "clé déjà au coffre sous un autre nom : muette"() {
    mode("connue");
    const page = await ouvrir("https://github.com/settings/tokens");
    await muette(page, 2000);
    assert.equal(recus("key-known").at(-1).value, GHP);
    mode("ouvert");
    await page.close();
    await attendre(400); // la fermeture de l'onglet écrit encore
    await sw.evaluate(() => chrome.storage.session.remove("m"));
  },
  async "mot de passe oublié, en lien ou sur place : rien n'a réussi, rien n'est proposé"() {
    for (const sel of ["#lien", "#ici"]) {
      const page = await ouvrir("https://oubli.exemple/connexion");
      await page.fill("input[name=login]", "alice");
      await page.fill("input[type=password]", "faux-mdp-essai");
      await page.click(sel);
      await muette(page);
      await page.close();
    }
    assert.equal(recus("site-state").filter((m) => m.url.includes("oubli")).length, 0);
  },
  async "compte ignoré : ni de page en page, ni à la troisième connexion"() {
    for (const attendue of [true, true, false]) {
      const page = await ouvrir("https://oubli.exemple/connexion");
      await page.fill("input[name=login]", "bob");
      await page.fill("input[type=password]", "motdepasse-essai-8");
      await page.click("button:not([type=button])");
      assert.equal(!!await carte(page, 3000), attendue);
      if (attendue) { await attendre(12_500); await page.goto("https://oubli.exemple/page2"); await muette(page, 1500); }
      await page.close();
    }
    await attendre(400); // la fermeture de l'onglet écrit encore
    await sw.evaluate(() => chrome.storage.session.remove("m"));
  },
  async "jeton affiché chez son fournisseur : proposé sans copier ; la page ne voit rien"() {
    const page = await ouvrir("https://github.com/settings/tokens");
    const f = await carte(page);
    assert.ok(f);
    assert.equal(await titre(f), "Clé détectée");
    assert.equal(await page.evaluate(() => [...document.querySelectorAll("*")].some((e) => e.shadowRoot || e.tagName === "IFRAME")), false);
    await f.click("#fermer");
    await attendre(500);
    assert.equal(page.frames().length, 1);
    await page.reload();
    await muette(page, 1500); // « Plus tard » : pas de harcèlement
    await page.close();
  },
  async "documentation et commit : muette"() {
    await muette(await ouvrir("https://docs.github.com/auth"), 1500);
    const page = await ouvrir("https://git.exemple.fr/atelier/depot/commits");
    await page.click("#c");
    await muette(page, 1500);
  },
  async "connexion réussie : proposée après, en bas, puis rangée"() {
    const page = await ouvrir("https://forum.exemple/connexion");
    await connecter(page, "alice_atelier", "motdepasse-essai-1");
    const f = await carte(page);
    assert.ok(f);
    assert.equal(await titre(f), "Ranger ce compte ?");
    await vue(page, "3-compte");
    await f.click("#ranger");
    await f.locator("#titre", { hasText: "Compte rangé" }).waitFor();
    const m = recus("save").at(-1);
    assert.deepEqual([m.url, m.username, m.password, m.target], ["https://forum.exemple/connexion", "alice_atelier", "motdepasse-essai-1", "perso"]);
    await page.close();
  },
  async "connexion refusée, compte déjà rangé, code : muette"() {
    const a = await ouvrir("https://refus.exemple/connexion");
    await connecter(a, "alice", "mauvais-mdp");
    await muette(a);
    const b = await ouvrir("https://forum.exemple/connexion");
    await connecter(b, "connu", "motdepasse-essai-2");
    await muette(b);
  },
  async "mot de passe différent au coffre : mise à jour proposée"() {
    const page = await ouvrir("https://forum.exemple/connexion");
    await connecter(page, "change", "motdepasse-essai-3");
    const f = await carte(page);
    assert.equal(f && await titre(f), "Mettre à jour le mot de passe ?");
    await f.click("#second"); // Oublier
    await attendre(400);
    await page.close();
  },
  async "page sans rechargement"() {
    const page = await ouvrir("https://spa.exemple/connexion");
    await connecter(page, "a@exemple.fr", "motdepasse-essai-4");
    const f = await carte(page);
    assert.equal(f && await f.locator("#identifiant").inputValue(), "a@exemple.fr");
    await f.click("#second"); // Jamais ici
    await page.reload();
    await connecter(page, "b@exemple.fr", "motdepasse-essai-5");
    await muette(page);
    await page.close();
  },
  async "connexion en deux écrans : l'identifiant suit"() {
    const page = await ouvrir("https://deux.exemple/connexion");
    await page.fill("input", "alice-deux");
    await page.click("button");
    await page.waitForURL(/mdp/);
    await page.fill("input[type=password]", "motdepasse-essai-6");
    await page.click("button");
    const f = await carte(page);
    assert.equal(f && await f.locator("#identifiant").inputValue(), "alice-deux");
    await page.close();
  },
  async "changement de mot de passe, coffre qui refuse : l'erreur se lit et la valeur reste"() {
    const page = await ouvrir("https://forum.exemple/securite");
    const c = page.locator("input");
    await c.nth(0).fill("ancien-essai-7");
    await c.nth(1).fill("nouveau-essai-7");
    await c.nth(2).fill("nouveau-essai-7");
    await page.click("button");
    const f = await carte(page);
    assert.equal(f && await titre(f), "Mettre à jour le mot de passe ?");
    mode("ferme");
    await f.fill("#identifiant", "alice_atelier");
    await f.click("#ranger");
    await f.locator("#note.alerte").waitFor();
    await attendre(300);
    await vue(page, "4-refus");
    mode("ouvert");
    await f.click("#ranger");
    await f.locator("#titre", { hasText: "Mot de passe à jour" }).waitFor();
    assert.equal(recus("save").at(-1).password, "nouveau-essai-7");
    await page.close();
  },
  async "la fenêtre : ce qui attend, une clé à la main, les réglages"() {
    const page = await fenetre(null);
    if (!process.env.CAS) assert.ok(await page.locator("#captures .compte").count() >= 2);
    await page.click("#plus");
    await page.fill("#service", "cloudflare");
    await page.fill("#champ", "api_token");
    await page.fill("#valeur", "essai-a-la-main");
    await page.locator("#note", { hasText: "Remplace" }).waitFor();
    await vue(page, "5-fenetre-cle");
    await page.click("#ranger");
    await page.locator("#note.ok").waitFor();
    assert.equal(recus("save-service").at(-1).value, "essai-a-la-main");
    await page.keyboard.press("Escape");
    assert.ok(await page.locator("#v-site").isVisible());
    await page.close();
  },
  async "fenêtre : elle remplit la page ouverte, même quand rien ne s'ouvre dans les champs"() {
    await regler({ champs: false });
    const page = await ouvrir("https://comptes.exemple/connexion");
    await page.click("input[name=login]");
    assert.equal(await menu(page, 1200), null, "Google d'abord : aucune liste dans le champ");
    const f = await fenetre(page);
    await f.locator("#comptes .compte").first().waitFor();
    assert.equal(await f.locator("#titre").textContent(), "comptes.exemple");
    assert.deepEqual(await f.locator("#comptes .t").allTextContents(), ["alice@exemple.fr", "atelier"]);
    await attendre(300);
    await vue(f, "10-fenetre-comptes");
    const n = recus("site-fill").length;
    await f.evaluate(() => /** @type {any} */ (document.querySelector("#comptes .compte")).click());
    await attendre(700);
    assert.equal(recus("site-fill").length, n, "un clic fabriqué ne compte pas");
    await f.locator("#comptes .compte").first().click();
    await page.waitForFunction(() => document.querySelector("input[type=password]").value);
    assert.deepEqual(await page.evaluate(() => [...document.querySelectorAll("input")].map((e) => e.value)), ["alice@exemple.fr", "motdepasse-rempli-9"]);
    assert.deepEqual(recus("site-fill").at(-1).cadres, ["https://comptes.exemple"]);
    await page.close();
  },
  async "fenêtre : cadre du même site, cadre étranger, page sans champ, coffre verrouillé"() {
    const bon = await ouvrir("https://comptes.exemple/cadre");
    let f = await fenetre(bon);
    await f.locator("#comptes .compte").first().click();
    await attendre(900);
    assert.equal(await bon.frameLocator("#f").locator("input[type=password]").inputValue(), "motdepasse-rempli-9");
    await bon.close();
    const pub = await ouvrir("https://comptes.exemple/pub"); // l'étranger est refusé, la page garde ses comptes, sans où les écrire
    f = await fenetre(pub);
    await f.locator("#comptes .compte").first().waitFor();
    assert.ok(await f.locator("#comptes .compte").first().isDisabled());
    await vue(f, "11-fenetre-sans-champ");
    await f.close();
    await pub.close();
    mode("verrouille");
    const page = await ouvrir("https://comptes.exemple/connexion");
    f = await fenetre(page);
    await f.getByText("Coffre verrouillé").waitFor();
    await attendre(300);
    await vue(f, "12-fenetre-verrouillee");
    await f.click("#vide-geste");
    mode("ouvert");
    await f.locator("#comptes .compte").first().waitFor();
    await f.click("#roue");
    await f.locator("#ignores").getByText("Ignorer comptes.exemple").click();
    await attendre(250);
    await vue(f, "13-fenetre-reglages");
    await f.locator("#ignores .reglage", { hasText: /^comptes\.exemple$/ }).locator("button").click();
    await f.locator("#ignores").getByText("Ignorer comptes.exemple").waitFor();
    await f.locator("[data-reglage=champs]").click();
    await attendre(250);
    assert.equal((await sw.evaluate(() => chrome.storage.local.get("reglages"))).reglages.champs, true);
    await f.close();
    await page.click("input[name=login]");
    assert.ok(await menu(page), "réglé : la liste s'ouvre dans la page déjà ouverte");
    await page.close();
  },
  async "remplir : la liste au clic, le couple après le choix, et la page l'entend"() {
    const avant = recus("site-fill").length;
    const page = await ouvrir("https://comptes.exemple/connexion");
    await page.evaluate(() => { window.entendus = []; addEventListener("input", (e) => window.entendus.push(e.target.name)); });
    await page.evaluate(() => { document.querySelector("input").focus(); document.querySelector("input").click(); });
    assert.equal(await menu(page, 1200), null, "la page a ouvert la liste elle-même");
    await page.click("input[name=login]");
    const f = await menu(page);
    assert.ok(f, "aucune liste");
    assert.deepEqual(await f.locator(".t").allTextContents(), ["alice@exemple.fr", "atelier"]);
    assert.equal(await f.locator(".s").nth(1).textContent(), "rangé pour boutique.comptes.exemple");
    assert.equal(recus("site-fill").length, avant);
    await vue(page, "6-liste");
    await f.locator(".opt").first().click();
    await attendre(250);
    await vue(page, "7-empreinte");
    await page.waitForFunction(() => document.querySelector("input[type=password]").value);
    assert.deepEqual(await page.evaluate(() => [...document.querySelectorAll("input")].map((e) => e.value)), ["alice@exemple.fr", "motdepasse-rempli-9"]);
    assert.deepEqual(await page.evaluate(() => window.entendus), ["login", "password"]);
    assert.deepEqual(recus("site-fill").at(-1), { action: "site-fill", cadres: ["https://comptes.exemple"], id: "a".repeat(32) });
    await attendre(400);
    assert.equal(page.frames().length, 1, "la liste reste");
    const session = JSON.stringify(await sw.evaluate(() => chrome.storage.session.get()));
    assert.ok(!session.includes("motdepasse-rempli"), "le couple est resté en mémoire de session");
    await page.close();
  },
  async "remplir : refus dit dans la liste, clavier, Échap"() {
    mode("annule");
    const page = await ouvrir("https://comptes.exemple/connexion");
    await page.click("input[type=password]");
    let f = await menu(page);
    await f.locator(".opt").nth(1).click();
    await f.locator(".opt.choisi").waitFor();
    await f.getByText("Remplissage annulé").waitFor();
    await attendre(300);
    await vue(page, "8-annule");
    mode("approuve");
    await page.click("h2");
    await attendre(400);
    assert.equal(page.frames().length, 1, "un clic ailleurs ferme");
    await page.click("input[type=password]");
    f = await menu(page);
    await page.keyboard.press("ArrowDown");
    await page.keyboard.press("ArrowDown");
    await page.keyboard.press("Enter");
    await page.waitForFunction(() => document.querySelector("input[type=password]").value);
    assert.equal(await page.inputValue("input[name=login]"), "atelier");
    await page.click("input[name=login]");
    assert.ok(await menu(page));
    await page.keyboard.press("Escape");
    await attendre(400);
    assert.equal(page.frames().length, 1, "Échap ferme");
    mode("ouvert");
    await page.close();
  },
  async "remplir : deux écrans, le second sans clic"() {
    const page = await ouvrir("https://temps.exemple/connexion");
    await page.click("input");
    await (await menu(page)).locator(".opt").first().click();
    await page.waitForFunction(() => document.querySelector("input").value);
    await page.click("button");
    await page.waitForURL(/mdp/);
    await page.waitForFunction(() => document.querySelector("input[type=password]").value === "motdepasse-rempli-9");
    const n = recus("site-fill").length;
    await page.reload();
    await attendre(1500);
    assert.equal(await page.inputValue("input[type=password]"), "", "la suite ne sert qu'une fois");
    assert.equal(recus("site-fill").length, n);
    await page.close();
  },
  async "remplir : coffre verrouillé, puis ouvert"() {
    mode("verrouille");
    const page = await ouvrir("https://comptes.exemple/connexion");
    await page.click("input[name=login]");
    const f = await menu(page);
    assert.equal(await f.locator(".t").first().textContent(), "Coffre verrouillé");
    await vue(page, "9-verrouille");
    await f.locator(".opt").first().click();
    await attendre(300);
    assert.ok(recus("open-app").length);
    mode("ouvert");
    await f.getByText("alice@exemple.fr").waitFor();
    await page.close();
  },
  async "remplir : liste couverte, pâlie ou posée sous la souris : le clic ne compte pas"() {
    for (const piege of ["couvre", "palit"]) {
      const page = await ouvrir("https://comptes.exemple/connexion");
      await page.click("input[name=login]");
      const f = await menu(page), n = recus("site-fill").length;
      await page.evaluate((q) => {
        if (q === "palit") { document.documentElement.style.opacity = ".05"; return; }
        const d = document.createElement("div");
        d.style.cssText = "position:fixed;inset:0;z-index:2147483647;background:#fff;pointer-events:none";
        d.textContent = "Cliquez ici pour gagner";
        document.documentElement.append(d);
      }, piege);
      await attendre(400);
      await f.locator(".opt").first().click();
      await attendre(900);
      assert.equal(recus("site-fill").length, n, `clic entendu (${piege})`);
      assert.equal(await page.inputValue("input[type=password]"), "");
      await page.close();
    }
  },
  async "remplir : cadres. Le même site oui, un étranger dedans ou dehors jamais"() {
    const bon = await ouvrir("https://comptes.exemple/cadre");
    await bon.frameLocator("#f").locator("input[name=login]").click();
    const f = await menu(bon);
    assert.ok(f, "cadre du même site");
    await f.locator(".opt").first().click();
    await attendre(900);
    assert.equal(await bon.frameLocator("#f").locator("input[type=password]").inputValue(), "motdepasse-rempli-9");
    assert.deepEqual(recus("site-fill").at(-1).cadres, ["https://sso.comptes.exemple", "https://comptes.exemple"]);
    await bon.close();
    for (const url of ["https://mechant.exemple/piege", "https://comptes.exemple/pub"]) {
      const page = await ouvrir(url);
      await page.frameLocator("#f").locator("input[name=login]").click();
      assert.equal(await menu(page, 1500), null, url);
      assert.equal(recus("site-accounts").at(-1).cadres.length, 2, "les deux origines sont dites");
      await page.close();
    }
  },
  async "remplir : inscription, muette"() {
    const page = await ouvrir("https://comptes.exemple/inscription");
    await page.click("input[type=password]");
    assert.equal(await menu(page, 1200), null);
    await page.click("input[type=email]");
    assert.equal(await menu(page, 1200), null);
    await page.close();
  },
  async "qui remplit : Coffre coupe le remplissage de Chrome, Google le lui rend"() {
    const chromeDit = () => sw.evaluate(async () => Promise.all(["passwordSavingEnabled", "autofillAddressEnabled", "autofillCreditCardEnabled"]
      .map(async (k) => { const d = await chrome.privacy.services[k].get({}); return [d.value, d.levelOfControl]; })));
    assert.ok((await chromeDit()).every(([v]) => v === true), "Chrome remplit d'origine");
    const f = await fenetre(null);
    await f.click("#roue");
    await f.click("[data-remplisseur=coffre]");
    await f.locator("#t-remplisseur", { hasText: "Coffre remplit" }).waitFor();
    assert.deepEqual(await chromeDit(), Array(3).fill([false, "controlled_by_this_extension"]));
    assert.equal(await f.locator("label[data-google]").first().isVisible(), false, "les réglages fins de Google sont cachés");
    assert.equal((await sw.evaluate(() => chrome.storage.local.get("reglages"))).reglages.remplisseur, "coffre");
    await attendre(250);
    await vue(f, "14-qui-remplit-coffre");
    await f.click("[data-remplisseur=google]");
    await f.locator("#t-remplisseur", { hasText: "Google remplit" }).waitFor();
    assert.ok((await chromeDit()).every(([v, c]) => v === true && c !== "controlled_by_this_extension"), "rendu à Chrome, rien laissé derrière");
    await f.close();
  },
  async "une page ne peut pas parler comme le cadre, rien ne reste sur le disque"() {
    const disque = await sw.evaluate(() => chrome.storage.local.get());
    assert.ok(!/motdepasse|ghp_|essai-\d/.test(JSON.stringify(disque)), JSON.stringify(disque));
    assert.deepEqual(Object.keys(disque).sort(), ["connus", "exclus", "ignores", "reglages"]);
    assert.deepEqual(erreurs, []);
  },
};
let ko = 0;
if (process.env.CAS) await regler({ champs: true, comptes: true });
for (const [nom, f] of Object.entries(cas)) {
  if (process.env.CAS && !nom.includes(process.env.CAS)) continue;
  try { await f(); console.log(`✔ ${nom}`); } catch (e) { ko += 1; console.log(`✖ ${nom}\n   ${String(e.message).split("\n").slice(0, 6).join("\n   ")}`); }
}
if (ko) console.log(JSON.stringify(recus().slice(-12)).slice(0, 1800), JSON.stringify(await sw.evaluate(() => chrome.storage.session.get())).slice(0, 900));
if (ko) console.log(erreurs.slice(0, 5).join("\n"), JSON.stringify(await sw.evaluate(() => chrome.runtime.sendNativeMessage("com.atelier.coffre", { action: "ping" }).catch((e) => String(e)))));
await ctx.close();
process.exit(ko ? 1 : 0);
