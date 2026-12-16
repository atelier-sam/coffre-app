// @ts-check
// Ce qui, sur une page, mérite d'être proposé au coffre. FONCTIONS PURES : du texte et des descriptions en entrée, un verdict en
// sortie, ni DOM ni réseau. Se joue donc sans navigateur (banc/detecteur.test.mjs).
//
// Le détecteur doit surtout savoir SE TAIRE : un gestionnaire qui propose à tort finit désinstallé. Une valeur n'est proposée
// que si sa FORME est connue, ou si on vient de la copier ET que la page parle de clés à cet endroit.
(() => {
  "use strict";

  /** @typedef {{service: string, champ: string, valeur: string, sure: boolean}} Cle */

  /**
   * Les formes publiées par les fournisseurs : le préfixe dit le service et le genre de clé, sur n'importe quelle page.
   * Plus solide qu'un sélecteur par site, qui meurt au premier changement de page.
   * @type {[RegExp, string, string][]}
   */
  const FORMES = [
    [/^(?:gh[pousr]_[A-Za-z0-9]{36,251}|github_pat_[A-Za-z0-9_]{60,251})$/, "github", "token"],
    [/^glpat-[A-Za-z0-9_.-]{20,}$/, "gitlab", "token"],
    [/^sk-ant-[A-Za-z0-9_-]{40,}$/, "anthropic", "api_key"],
    [/^sk-or-v1-[a-f0-9]{64}$/, "openrouter", "api_key"],
    [/^sk-(?:proj-|svcacct-|admin-)?[A-Za-z0-9_-]{40,}$/, "openai", "api_key"],
    [/^(?:sk|rk)_live_[A-Za-z0-9]{20,}$/, "stripe", "secret_key"],
    [/^(?:sk|rk)_test_[A-Za-z0-9]{20,}$/, "stripe", "secret_key_test"],
    [/^whsec_[A-Za-z0-9+/=]{24,}$/, "stripe", "webhook_secret"],
    [/^GOCSPX-[A-Za-z0-9_-]{20,}$/, "google", "client_secret"],
    [/^AIza[A-Za-z0-9_-]{35}$/, "google", "api_key"],
    [/^re_[A-Za-z0-9_]{20,}$/, "resend", "api_key"],
    [/^xox[abposr]-[A-Za-z0-9-]{20,}$/, "slack", "token"],
    [/^xapp-[A-Za-z0-9-]{20,}$/, "slack", "app_token"],
    [/^hf_[A-Za-z0-9]{30,}$/, "huggingface", "token"],
    [/^npm_[A-Za-z0-9]{36}$/, "npm", "token"],
    [/^pypi-[A-Za-z0-9_-]{50,}$/, "pypi", "token"],
    [/^dop_v1_[a-f0-9]{64}$/, "digitalocean", "token"],
    [/^tskey-[a-z]+-[A-Za-z0-9-]{20,}$/, "tailscale", "auth_key"],
    [/^gsk_[A-Za-z0-9]{40,}$/, "groq", "api_key"],
    [/^pplx-[A-Za-z0-9]{40,}$/, "perplexity", "api_key"],
    [/^r8_[A-Za-z0-9]{30,}$/, "replicate", "token"],
    [/^lin_api_[A-Za-z0-9]{30,}$/, "linear", "api_key"],
    [/^ntn_[A-Za-z0-9]{40,}$/, "notion", "token"],
    [/^SG\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}$/, "sendgrid", "api_key"],
    [/^cf(?:ut|at|k)_[A-Za-z0-9_-]{30,}$/, "cloudflare", "api_token"],
    [/^EAAA[A-Za-z0-9_-]{50,}$/, "square", "access_token"],
    [/^sq0[a-z]{3}-[A-Za-z0-9_-]{22,}$/, "square", "secret"],
    [/^[0-9]{8,10}:AA[A-Za-z0-9_-]{33}$/, "telegram", "bot_token"],
    [/^AKIA[A-Z0-9]{16}$/, "aws", "access_key_id"],
  ];

  /** Même préfixe que des formes ci-dessus, mais PUBLIÉES par nature : jamais proposées. */
  const PUBLIQUES = /^(?:pk_(?:live|test)_|sb_publishable_|ssh-(?:rsa|ed25519)\b|ecdsa-|age1[a-z0-9]{50,}|-----BEGIN (?:PUBLIC|CERTIFICATE))/;

  /**
   * Les sites dont le nom de domaine ne dit pas le service du coffre. Le reste se déduit (« dash.cloudflare.com » → cloudflare).
   * @type {[RegExp, string][]}
   */
  const SITES = [
    [/(^|\.)nordaccount\.com$/, "nordvpn"],
    [/(^|\.)ovh(cloud)?\.com$/, "ovh"],
    [/(^|\.)(claude|anthropic)\.com$/, "anthropic"],
    [/^(?:console|aistudio|myaccount)\.(?:cloud\.)?google\.com$/, "google"],
    [/(^|\.)(squareup|block)\.com$/, "square"],
    [/(^|\.)amazon\.com$/, "aws"],
    [/(^|\.)huggingface\.co$/, "huggingface"],
  ];

  const COMPOSES = new Set(["co", "com", "org", "net", "gouv", "ac"]);

  /** « my.nordaccount.com » → « nordaccount ». La même règle que Monogramme.racine (Coffre.app) : même nom, même couleur de tuile.
   * @param {string} hote */
  function racine(hote) {
    const m = hote.toLowerCase().split(":")[0].split(".").filter(Boolean);
    if (m[0] === "www") m.shift();
    if (m.length < 2) return m[0] || "";
    if (m.length >= 3 && COMPOSES.has(m[m.length - 2])) return m[m.length - 3];
    return m[m.length - 2];
  }

  /** Le service du coffre pour une page. @param {string} hote */
  function service(hote) {
    const h = hote.toLowerCase().split(":")[0];
    if (/^[0-9.]+$/.test(h) || h === "localhost") return "";
    const connu = SITES.find(([r]) => r.test(h));
    return nomDeCle(connu ? connu[1] : racine(h));
  }

  /** Un nom que le coffre accepte (lettres, chiffres, « _ », « . », « - »). @param {string} s */
  function nomDeCle(s) {
    return s.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase()
      .replace(/[^a-z0-9_.-]+/g, "_").replace(/^[^a-z0-9_]+|[_.-]+$/g, "").slice(0, 64);
  }

  /** Bits par caractère (Shannon). @param {string} s */
  function entropie(s) {
    /** @type {Map<string, number>} */
    const n = new Map();
    for (const c of s) n.set(c, (n.get(c) || 0) + 1);
    let h = 0;
    for (const k of n.values()) h -= (k / s.length) * Math.log2(k / s.length);
    return h;
  }

  /** Une forme connue, sûre. @param {string} texte @returns {Cle | null} */
  function forme(texte) {
    const v = texte.trim();
    if (v.length < 16 || v.length > 4096 || PUBLIQUES.test(v)) return null;
    const f = FORMES.find(([r]) => r.test(v));
    return f ? { service: f[1], champ: f[2], valeur: v, sure: true } : null;
  }

  /** Le site émet-il des clés d'une forme connue ? @param {string} s */
  const fournisseur = (s) => s !== "" && FORMES.some(([, f]) => f === s);

  // Le mot qui nomme la valeur, du plus précis au plus vague. Bornes de mot : « monkey » n'est pas « key ».
  /** @type {[RegExp, string][]} */
  const LIBELLES = [
    [/webhook/, "webhook_secret"],
    [/(client|application)[ _-]?secret|secret (du )?client/, "client_secret"],
    [/refresh[ _-]?token/, "refresh_token"],
    [/(access[ _-]?token|jeton d.acc[eè]s)/, "access_token"],
    [/(api[ _-]?token|jeton (d.)?api)/, "api_token"],
    [/(api[ _-]?key|cl[eé]s? (d.)?api)/, "api_key"],
    [/(secret[ _-]?key|cl[eé] secr[eè]te|app[ _-]?secret)/, "secret_key"],
    [/(app(lication)?[ -]password|mot de passe d.application)/, "app_password"],
    [/\b(tokens?|jetons?)\b/, "token"],
    [/\b(secrets?|credentials?)\b/, "secret"],
    [/\b(keys?|cl[eé]s?)\b/, "key"],
  ];

  /** Le champ d'après ce que la page écrit autour. Vide : elle ne parle pas de clés. @param {string} texte */
  function champ(texte) {
    const t = texte.toLowerCase();
    const l = LIBELLES.find(([r]) => r.test(t));
    return l ? l[1] : "";
  }

  /**
   * Une valeur que la personne vient de COPIER, sans forme connue : longue, aléatoire, et la page parle de clés à cet endroit.
   * @param {string} texte @param {{hote: string, chemin: string, autour: string}} page @returns {Cle | null}
   */
  function copiee(texte, page) {
    const sure = forme(texte);
    if (sure) return sure;
    const v = texte.trim();
    if (v.length < 20 || v.length > 4096 || /\s/.test(v) || PUBLIQUES.test(v)) return null;
    if (/^(https?|ftp|mailto|file|otpauth):/i.test(v) || /^[./~]/.test(v) || /@/.test(v)) return null;
    if (!/^[A-Za-z0-9_.~+/=:-]+$/.test(v) || !/[0-9]/.test(v) || !/[A-Za-z]/.test(v)) return null;
    if (entropie(v) < 3.2) return null;
    // Une empreinte (commit, image, fichier) a la même allure qu'un jeton hexadécimal : il faut que la page le NOMME tout près.
    const nom = champ(page.autour);
    const chemin = /token|jeton|api-?key|secret|credential|cl[eé]s?\b|developer|access/i.test(page.chemin);
    const empreinte = /^(sha\d*[:-])?[a-f0-9]{32,64}$/i.test(v);
    if (!nom && !(chemin && !empreinte)) return null;
    if (empreinte && /\b(commit|sha-?\d*|digest|checksum|hash|empreinte)\b/i.test(page.autour)) return null;
    return { service: service(page.hote), champ: nom || "token", valeur: v, sure: false };
  }

  /** « e9c4 ••••••• 7f21 » : de quoi reconnaître une valeur sans la montrer. @param {string} v */
  function masque(v) {
    return v.length < 16 ? "••••••••••" : `${v.slice(0, 4)} ••••••••• ${v.slice(-4)}`;
  }

  /**
   * @typedef {{valeur: string, autocomplete: string, nom: string, visible: boolean, chiffres: boolean, max: number}} ChampMdp
   * @typedef {{genre: "connexion" | "inscription" | "changement", motDePasse: string}} Verdict
   */

  const ACTUEL = /(old|current|actuel|ancien|existing|present)/i;
  const NOUVEAU = /(new|nouveau|neuf|confirm|repeat|retype|again|verif|r[eé]p[eé]t)/i;
  const INSCRIPTION = /(sign[ _-]?up|regist(er|ration)|inscri|cr[eé]er (un|mon|votre) compte|create[ _-]?(an )?account|\bjoin\b)/i;

  /**
   * Ce que vient de faire un formulaire envoyé. null : rien à ranger (code à usage unique, champ vide).
   * @param {ChampMdp[]} champs les champs mot de passe, dans l'ordre de la page
   * @param {string} contexte adresse, titre et texte des boutons du formulaire
   * @returns {Verdict | null}
   */
  function formulaire(champs, contexte) {
    const vrais = champs.filter((c) => c.valeur.length >= 4
      && !/one-time-code/.test(c.autocomplete) && !(c.chiffres && c.max > 0 && c.max <= 8));
    if (!vrais.length) return null;
    const neufs = vrais.filter((c) => /new-password/.test(c.autocomplete)
      || (NOUVEAU.test(c.nom) && !/current-password/.test(c.autocomplete)));
    const actuels = vrais.filter((c) => !neufs.includes(c)
      && (/current-password/.test(c.autocomplete) || ACTUEL.test(c.nom)));
    if (neufs.length && actuels.length) return { genre: "changement", motDePasse: neufs[0].valeur };
    // Trois champs sans nom parlant, les deux derniers égaux : actuel, nouveau, confirmation.
    if (vrais.length === 3 && vrais[1].valeur === vrais[2].valeur && vrais[0].valeur !== vrais[1].valeur) {
      return { genre: "changement", motDePasse: vrais[1].valeur };
    }
    if (neufs.length) return { genre: "inscription", motDePasse: neufs[0].valeur };
    const pareils = vrais.length === 2 && vrais[0].valeur === vrais[1].valeur;
    if (pareils || INSCRIPTION.test(contexte)) return { genre: "inscription", motDePasse: vrais[0].valeur };
    return { genre: "connexion", motDePasse: vrais[0].valeur };
  }

  const OUBLI = /oubli|forgot|r[ée]initiali[sz]|\breset\b|\brecover|r[ée]cup[ée]r|\blost\b|perdu|passwort[- ]?vergessen|olvid/i;
  const AUTRE = /\b(show|hide|cancel|back|help|sign[- ]?up|register|create)\b|affiche|masque|montre|cache|annul|retour|\baide\b|cr[ée]er|s'inscrire|inscription|google|apple|facebook|microsoft|passkey|cl[ée] d'acc[èe]s/i;
  /**
   * Ce que dit le bouton ou le lien actionné : « oubli » retire la tentative en cours, « autre » n'envoie rien, "" peut être l'envoi.
   * @param {string} texte @returns {"oubli" | "autre" | ""}
   */
  const geste = (texte) => (OUBLI.test(texte) ? "oubli" : AUTRE.test(texte) ? "autre" : "");

  /**
   * Le champ identifiant le plus probable parmi ceux qui précèdent le mot de passe.
   * @param {{valeur: string, type: string, autocomplete: string, nom: string}[]} champs
   */
  function identifiant(champs) {
    /** @param {{type: string, autocomplete: string, nom: string}} c */
    const note = (c) => /\b(username|email)\b/.test(c.autocomplete) ? 6 : c.type === "email" ? 5
      : /(e-?mail|user|login|identifi|compte|account|courriel)/i.test(c.nom) ? 4
      : /(search|recherche|captcha|otp|code|totp|coupon)/i.test(c.nom) ? 0
      : c.type === "text" || c.type === "tel" ? 1 : 0;
    let mieux = "";
    let score = 0;
    for (const c of champs) {
      const v = c.valeur.trim();
      const n = v ? note(c) : 0;
      if (n > score) { mieux = v; score = n; }
    }
    return mieux;
  }

  const CONNEXION = /log[-_ ]?in|sign[-_ ]?in|log[-_ ]?on|connexion|connecter|identif|authent|\b(sso|auth|session)\b|password|mot de passe/i;

  /**
   * Où se CONNECTER dans ces champs : l'index du mot de passe et celui de l'identifiant (-1 : absent). Une inscription, un nouveau
   * mot de passe, un code ou une recherche ne sont pas une connexion : mieux vaut se taire qu'écrire un mot de passe au mauvais endroit.
   * @param {{type: string, autocomplete: string, nom: string, visible: boolean, chiffres: boolean, max: number}[]} champs dans l'ordre de la page
   * @param {{chemin: string, texte: string}} page l'adresse, puis le titre et les boutons
   */
  function connexion(champs, page) {
    const rang = champs.map((c, i) => ({ ...c, i })).filter((c) => c.visible && !/one-time-code/.test(c.autocomplete));
    const mdps = rang.filter((c) => c.type === "password" && !(c.chiffres && c.max > 0 && c.max <= 8));
    const anciens = mdps.filter((c) => !/new-password/.test(c.autocomplete) && (/current-password/.test(c.autocomplete) || !NOUVEAU.test(c.nom)));
    const sur = anciens.find((c) => /current-password/.test(c.autocomplete) || ACTUEL.test(c.nom));
    const mdp = sur || (mdps.length === 1 && !INSCRIPTION.test(page.chemin) ? anciens[0] : undefined);
    if (mdps.length && !mdp) return { mdp: -1, id: -1 };
    /** @param {{type: string, autocomplete: string, nom: string}} c */
    const note = (c) => !/^(text|email|tel|)$/.test(c.type) || /(search|recherche|captcha|otp|code|totp|coupon|newsletter)/i.test(c.nom) ? 0
      : /\busername\b/.test(c.autocomplete) ? 7 : /\bemail\b/.test(c.autocomplete) ? 6 : c.type === "email" ? 5
      : /(e-?mail|user|login|identifi|compte|account|courriel)/i.test(c.nom) ? 4 : 1;
    let id = -1, score = 0;
    for (const c of rang) {
      if (mdp && c.i > mdp.i) break;
      const n = note(c);
      if (n >= score && n > 0) { id = c.i; score = n; } // à égalité, le plus proche du mot de passe
    }
    // Sans mot de passe à l'écran (connexion en deux temps), il faut que la page dise qu'on s'y connecte.
    if (!mdp && !(score === 7 || (score >= 4 && CONNEXION.test(page.chemin + " " + page.texte))) || (!mdp && INSCRIPTION.test(page.chemin))) id = -1;
    return { mdp: mdp ? mdp.i : -1, id };
  }

  /** @type {any} */ (globalThis).Detecteur = Object.freeze({
    forme, fournisseur, copiee, masque, formulaire, geste, identifiant, connexion, service, champ, racine, nomDeCle, entropie,
  });
})();
