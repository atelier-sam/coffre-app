// node --test extension/banc/ : le détecteur, sans navigateur. Toutes les valeurs sont FABRIQUÉES.
import assert from "node:assert/strict";
import test from "node:test";
import "../detecteur.js";

const D = globalThis.Detecteur;
const melange = (n, a = "aB3dE5fG7hJ9kLmN0pQrS2tUvW4xYz61") => Array.from({ length: n }, (_, i) => a[(i * 7 + (i >> 3)) % a.length]).join("");
const hexa = (n) => Array.from({ length: n }, (_, i) => "0123456789abcdef"[(i * 7 + (i >> 2) * 3) % 16]).join("");
const page = (o = {}) => ({ hote: "console.exemple.io", chemin: "/", autour: "", ...o });

test("formes connues : le service et le champ viennent du préfixe", () => {
  for (const [v, s, c] of [
    ["ghp_" + melange(36), "github", "token"], ["sk-ant-" + melange(90), "anthropic", "api_key"],
    ["sk-proj-" + melange(60), "openai", "api_key"], ["sk_live_" + melange(40), "stripe", "secret_key"],
    ["sk_test_" + melange(40), "stripe", "secret_key_test"], ["1234567890:AA" + melange(33), "telegram", "bot_token"],
  ]) assert.deepEqual(D.forme(` ${v}\n`), { service: s, champ: c, valeur: v, sure: true });
});

test("bouton actionné : l'oubli et ce qui n'envoie rien ne sont pas une connexion", () => {
  for (const t of ["Mot de passe oublié ?", "Forgot password?", "Réinitialiser", "/account/recover"]) assert.equal(D.geste(t), "oubli", t);
  for (const t of ["Afficher", "Continuer avec Google", "Annuler", "Créer un compte", "Sign up"]) assert.equal(D.geste(t), "autre", t);
  for (const t of ["Se connecter", "Log in", "Continuer", "Valider", ""]) assert.equal(D.geste(t), "", t);
});

test("clés PUBLIQUES et textes ordinaires : jamais proposés", () => {
  const cle = page({ autour: "API key" });
  for (const v of ["pk_live_" + melange(40), "ssh-ed25519 AAAAC3" + melange(60), "age1" + "q".repeat(58),
    "https://exemple.io/callback?x=" + melange(30), "/usr/local/lib/python3/site-packages", "alice@exemple-de-domaine-long.fr",
    "un texte copié tout à fait ordinaire avec 2 chiffres", "aaaaaaaaaaaaaaaaaaaaaaaaaaa1", "court1A"]) {
    assert.equal(D.copiee(v, cle), null, v);
  }
});

test("valeur inconnue copiée : seulement si la page parle de clés à cet endroit", () => {
  const v = melange(48);
  assert.equal(D.copiee(v, page({ autour: "Votre commande du 12 mars" })), null);
  assert.deepEqual(D.copiee(v, page({ autour: "Votre clé API. Elle ne sera plus affichée." })),
    { service: "exemple", champ: "api_key", valeur: v, sure: false });
  assert.equal(D.copiee(v, page({ chemin: "/settings/tokens" })).champ, "token");
});

test("empreinte hexadécimale : un commit se tait, un jeton nommé passe", () => {
  const v = hexa(40);
  assert.equal(D.copiee(v, page({ hote: "git.exemple.fr", autour: "commit " + v })), null);
  assert.equal(D.copiee(v, page({ hote: "git.exemple.fr", chemin: "/user/settings/access" })), null);
  assert.equal(D.copiee(v, page({ hote: "git.exemple.fr", autour: "Votre jeton a été généré" })).champ, "token");
  assert.equal(D.copiee("sha256:" + hexa(64), page({ autour: "image digest, access token" })), null);
});

test("service d'après le site", () => {
  for (const [h, s] of [["my.nordaccount.com", "nordvpn"], ["dash.cloudflare.com", "cloudflare"], ["www.ovh.com", "ovh"],
    ["console.cloud.google.com", "google"], ["app.exemple.co.uk", "exemple"], ["10.0.0.5:3200", ""]]) {
    assert.equal(D.service(h), s, h);
  }
});

const mdp = (valeur, o = {}) => ({ valeur, autocomplete: "", nom: "password", visible: true, chiffres: false, max: 0, ...o });

test("formulaires : connexion, inscription, changement, et les codes ignorés", () => {
  const f = (c, t = "") => D.formulaire(c, t);
  assert.equal(f([mdp("secret12")], "/login Se connecter").genre, "connexion");
  assert.equal(f([mdp("secret12")], "/inscription Créer mon compte").genre, "inscription");
  assert.equal(f([mdp("secret12", { autocomplete: "new-password" })]).genre, "inscription");
  assert.equal(f([mdp("secret12"), mdp("secret12")]).genre, "inscription");
  assert.deepEqual(f([mdp("ancien12", { autocomplete: "current-password" }), mdp("nouveau34", { autocomplete: "new-password" }),
    mdp("nouveau34", { autocomplete: "new-password" })]), { genre: "changement", motDePasse: "nouveau34" });
  assert.deepEqual(f([mdp("ancien12", { nom: "old_password" }), mdp("nouveau34", { nom: "new_password" })]),
    { genre: "changement", motDePasse: "nouveau34" });
  assert.deepEqual(f([mdp("ancien12"), mdp("nouveau34"), mdp("nouveau34")]), { genre: "changement", motDePasse: "nouveau34" });
  assert.equal(f([mdp("482913", { autocomplete: "one-time-code" })]), null);
  assert.equal(f([mdp("4829", { chiffres: true, max: 6 })]), null);
  assert.equal(f([mdp("")]), null);
});

test("identifiant : l'adresse avant le pseudo, jamais la recherche", () => {
  const c = (valeur, type, nom, autocomplete = "") => ({ valeur, type, nom, autocomplete });
  assert.equal(D.identifiant([c("chaussures", "text", "search"), c("alice", "text", "login")]), "alice");
  assert.equal(D.identifiant([c("Alice", "text", "prenom"), c("a@b.fr", "email", "mail")]), "a@b.fr");
  assert.equal(D.identifiant([c("", "email", "mail")]), "");
});

test("où se connecter : jamais dans une inscription, un nouveau mot de passe, un code, une lettre d'information", () => {
  const c = (type, nom = "", autocomplete = "", o = {}) => ({ type, nom, autocomplete, visible: true, chiffres: false, max: 0, ...o });
  const f = (champs, chemin = "/login", texte = "") => { const r = D.connexion(champs, { chemin, texte }); return [r.id, r.mdp]; };
  assert.deepEqual(f([c("text", "q search"), c("text", "login"), c("password", "pwd")], "/"), [1, 2]);
  assert.deepEqual(f([c("email", "mail"), c("password", "pwd", "", { visible: false })]), [0, -1]); // deux écrans, mot de passe caché
  assert.deepEqual(f([c("password", "pwd")], "/mdp"), [-1, 0]);
  assert.deepEqual(f([c("email", "mail"), c("password", "pwd")], "/inscription"), [-1, -1]);
  assert.deepEqual(f([c("email", "mail"), c("password", "pwd", "new-password")]), [-1, -1]);
  assert.deepEqual(f([c("password", "p1"), c("password", "p2")]), [-1, -1]);
  assert.deepEqual(f([c("password", "p1", "current-password"), c("password", "p2", "new-password")]), [-1, 0]);
  assert.deepEqual(f([c("email", "newsletter email")], "/", "S'abonner"), [-1, -1]);
  assert.deepEqual(f([c("email", "votre email")], "/", "S'abonner"), [-1, -1]);
  assert.deepEqual(f([c("text", "identifiant", "username")], "/"), [0, -1]);
  assert.deepEqual(f([c("password", "code", "", { chiffres: true, max: 6 })]), [-1, -1]);
});

test("masque : ne montre jamais plus de huit caractères, rien d'une valeur courte", () => {
  assert.equal(D.masque("e9c4" + melange(40) + "7f21"), "e9c4 ••••••••• 7f21");
  assert.ok(!D.masque("motdepasse12").includes("mot"));
});
