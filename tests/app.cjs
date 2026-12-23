// L'app del telefono in un browser vero. Lo lancia tests/test_app.py: node app.cjs <indirizzo dell'app> <indirizzo del ponte> <prove>
// Stampa una riga per prova: {"nome": ..., "errore": null | "..."}
const {chromium, devices} = require("playwright"), assert = require("assert/strict"), crypto = require("crypto");
const [url, ponte, scelte] = process.argv.slice(2), scelta = ([n]) => scelte.split(",").includes(n);

const chiedi = async (cosa, dati = {}) => (await fetch(url + "_prova/" + cosa, {method: "POST", body: JSON.stringify(dati)})).json();
const sql = q => chiedi("sql", {q});
/** Aspetta che compaia. Intanto fa come quando torna la rete, e l'app chiede subito i dati invece di aspettare il giro dopo. */
async function vedi(p, sel, re, timeout = 12000) {
  const x = p.locator(sel).filter(re ? {hasText: re} : {}).first(), fine = Date.now() + timeout;
  for (;;) {
    try { return await x.waitFor({timeout: 250}) } catch (e) { if (Date.now() > fine) throw e }
    await p.evaluate(() => dispatchEvent(new Event("online"))).catch(() => 0);
  }
}
const sparisce = (p, sel) => p.locator(sel).first().waitFor({state: "hidden", timeout: 12000});
const testo = (p, sel) => p.locator(sel).first().innerText();
const ROTTO = /\b(undefined|NaN|null)\b|\[object/;       // un dato mancante finito sullo schermo
const PC = {viewport: {width: 1000, height: 800}}, TELEFONO = {viewport: {width: 390, height: 780}, isMobile: true, hasTouch: true};

/** Un dispositivo nuovo, con la sua memoria. */
async function dispositivo(b, opt = {}) {
  const c = await b.newContext({locale: "it-IT", timezoneId: "Europe/Rome", serviceWorkers: "block", ...TELEFONO, ...opt}), p = await c.newPage();
  p.errori = []; p.fuori = [];
  p.on("console", m => ["error", "warning"].includes(m.type()) && !/blocked by Playwright/.test(m.text()) && p.errori.push(m.text()));
  p.on("pageerror", e => p.errori.push(String(e)));
  p.on("request", r => [url, ponte, "data:", "blob:"].some(x => r.url().startsWith(x)) || p.fuori.push(r.url()));
  return p;
}
async function collegato(b, opt) {
  const p = await dispositivo(b, opt);
  await p.goto(await chiedi("invito"));
  await p.click("[data-do=pair]");
  await vedi(p, ".hero h1[aria-label]");
  return p;
}
const safari = p => p.addInitScript(() => { delete window.onbeforeinstallprompt });      // Safari non installa da sé: si riconosce da questo
/** I cinque biglietti di un invito, come li ricava l'app. */
const biglietti = invito => [0, 1, 2, 3, 4].map(n => Buffer.from(crypto.hkdfSync("sha256", Buffer.from(invito.split(".").pop(), "base64url"), "", "trading-desk codice" + (n ? " " + n : ""), 32)).toString("base64url"));
const buoni = invito => sql(`select count(*) from trading_desk.code where hash in (${biglietti(invito).map(x => `sha256('${x}')`)})`);
const gettone = p => p.evaluate(() => JSON.parse(localStorage.getItem("desk.link")).token);
const foglio = async (p, re) => { await vedi(p, "#sheet[open] #sheet-title", re); await p.waitForTimeout(560) };
const chiudi = async p => { await p.keyboard.press("Escape"); await sparisce(p, "#sheet") };
const scheda = (p, nome) => p.click(`.tabs [data-a=${nome}]`);
async function trascina(p) {                              // dal pomello fino in fondo, come un dito
  const r = await p.locator("[data-slide]").boundingBox(), y = r.y + r.height / 2;
  await p.mouse.move(r.x + 34, y); await p.mouse.down();
  for (let i = 1; i <= 12; i++) await p.mouse.move(r.x + 34 + (r.width - 34) * i / 12, y);
  await p.mouse.up();
}
const comandi = () => sql("select count(*) from trading_desk.command where kind = 'stop'");

const prove = {
  async abbina(b) {
    const p = await dispositivo(b, PC), invito = await chiedi("invito");
    await p.goto(invito);
    await vedi(p, "h1", /Collega questo dispositivo/);
    await p.click("[data-do=pair]");
    await vedi(p, ".hero h1[aria-label='Capitale $74.996,16']");
    assert.equal(p.url(), url, "il codice non deve restare nell'indirizzo");
    assert.match(await testo(p, ".state"), /Simulato/);
    await p.reload();
    await vedi(p, ".hero h1[aria-label='Capitale $74.996,16']");
    const tutto = await sql("select json_build_array((select json_agg(x) from trading_desk.phone x), (select json_agg(x) from trading_desk.doc x))");
    const {token, data} = await p.evaluate(() => JSON.parse(localStorage.getItem("desk.link")));
    for (const segreto of [token, data, "74996", "momentum"]) assert.ok(!tutto.includes(segreto), "il ponte non deve poter leggere " + segreto);
    assert.deepEqual([p.errori, p.fuori], [[], []]);
  },
  async usato(b) {                                        // finiti i biglietti, o scaduto il tempo, chi apre l'invito resta fuori
    const invito = await chiedi("invito"), q = await dispositivo(b);
    await sql(`update trading_desk.code set expires = now() where hash in (${biglietti(invito).map(x => `sha256('${x}')`)})`);
    await q.goto(invito); await q.click("[data-do=pair]");
    await vedi(q, "#app", /non vale più[\s\S]*scaduto[\s\S]*cinque dispositivi/);
    assert.equal(await q.locator("#bar").isVisible(), false);
    const r = await dispositivo(b);                       // chi arriva senza invito non vede niente
    await r.goto(url);
    await vedi(r, "#app", /serve un invito/);
  },
  async iphone(b) {                                       // in Safari spiega come installarla e non consuma il codice; dalla schermata Home si collega da sola
    const invito = await chiedi("invito"), {defaultBrowserType, ...iPhone} = devices["iPhone 15"];
    assert.equal(await buoni(invito), "5");
    const p = await dispositivo(b, iPhone);
    await safari(p);
    await p.goto(invito);
    await vedi(p, "#app", /Aggiungi alla schermata Home/);
    assert.equal(p.url(), invito, "l'icona si aggiunge con l'invito nell'indirizzo");
    assert.equal(await p.evaluate(async () => (await (await fetch(document.querySelector("link[rel=manifest]").href)).json()).start_url), undefined, "con una pagina iniziale l'icona perderebbe l'invito");
    await p.waitForTimeout(800);
    assert.equal(await buoni(invito), "5", "aprirlo in Safari non deve consumarlo");
    const icona = async () => { const q = await dispositivo(b, iPhone); await q.addInitScript(() => Object.defineProperty(navigator, "standalone", {get: () => true})); return q };
    const q = await icona();
    await q.goto(invito);
    await vedi(q, ".hero h1[aria-label]");
    assert.equal(await buoni(invito), "4");
    await q.goto(invito);                                 // l'icona riapre sempre quell'indirizzo: chi è già collegato non ne consuma altri
    await vedi(q, ".hero h1[aria-label]");
    assert.equal(await buoni(invito), "4");
    assert.deepEqual(q.errori, []);
    // ogni icona ha la sua memoria, separata da Safari e dalle altre: la seconda che apre lo stesso invito deve entrare come la prima
    const r = await icona();
    await r.goto(invito);
    await vedi(r, ".hero h1[aria-label]");
    assert.equal(await buoni(invito), "3");
    // iOS può riaprirla con la memoria vuota: la seconda copia del collegamento la riporta dentro senza invito
    const io = await gettone(r);
    await r.evaluate(() => caches.delete("collegamento"));      // chi si è collegato prima che la copia esistesse se la ritrova alla prima apertura
    await r.reload(); await vedi(r, ".hero h1[aria-label]");
    await r.evaluate(() => localStorage.clear());
    await r.goto(invito);
    await vedi(r, ".hero h1[aria-label]");
    assert.equal(await gettone(r), io);
    assert.equal(await buoni(invito), "3");
  },
  async incolla(b) {                                      // il link si può anche incollare: in Safari porta ai passi per installarla, nell'icona collega
    const invito = await chiedi("invito"), {defaultBrowserType, ...iPhone} = devices["iPhone 15"];
    const appunti = p => p.addInitScript(t => Object.defineProperty(navigator, "clipboard", {get: () => ({readText: async () => t})}), " " + invito + "\n");
    const p = await dispositivo(b, iPhone);
    await safari(p); await appunti(p);
    await p.goto(url);
    await p.click("[data-do=paste]");
    await vedi(p, "#app", /Aggiungi alla schermata Home/);
    assert.equal(p.url(), invito, "l'icona si aggiunge con l'invito nell'indirizzo");
    await p.click("[data-do=pair]");                      // chi non vuole installarla la usa da lì
    await vedi(p, ".hero h1[aria-label]");
    assert.equal(p.url(), invito, "se l'icona arriva dopo, deve trovare l'invito");
    const q = await dispositivo(b, iPhone);
    await q.addInitScript(() => Object.defineProperty(navigator, "standalone", {get: () => true}));
    await appunti(q);
    await q.goto(url);
    await q.click("[data-do=paste]");
    await vedi(q, ".hero h1[aria-label]");
    assert.deepEqual([...p.errori, ...q.errori].filter(e => !/410/.test(e)), []);      // il primo biglietto lo ha già usato Safari: si passa al secondo
  },
  async smemorato(b) {                                    // un browser che non salva niente perderebbe il collegamento a ogni apertura: si dice subito, senza sprecare inviti
    const invito = await chiedi("invito"), p = await dispositivo(b);
    await p.addInitScript(() => { for (const k of ["getItem", "setItem", "removeItem"]) Storage.prototype[k] = () => { throw new DOMException("negato", "SecurityError") } });
    await p.goto(invito);
    await vedi(p, "#app", /non mi lascia salvare[\s\S]*cookie/);
    assert.equal(await p.locator("[data-do=pair]").count(), 0);
    assert.equal(await buoni(invito), "5");
  },
  async schermate(b) {                                    // ogni pagina e ogni foglio, chiaro e scuro: nessun errore, niente fuori dallo schermo
    const p = await collegato(b);
    await p.evaluate(() => { const x = new CSSStyleSheet(); x.replaceSync("html{font-size:17px}"); document.adoptedStyleSheets = [x] });      // la misura del testo sull'iPhone
    const apri = {
      oggi: [["tabella", /Capitale nel tempo/], ["limite:Leva lorda", /Leva lorda/], ["nodo:hyperliquid", /Hyperliquid/], ["processi", /Processi/], ["avvisi", /Avvisi/], ["stop", /Ferma tutto/]],
      strategie: [["strategia:momentum", /Momentum/], ["fabbrica", /Fabbrica/], ["agenti", /Agenti/], ["idee", /Idee provate/], ["premi", /Premi/]], posizioni: [], registro: []};
    for (const colorScheme of ["light", "dark"]) {
      await p.emulateMedia({colorScheme});
      for (const [nome, fogli] of Object.entries(apri)) {
        await scheda(p, nome);
        await vedi(p, `.tabs [data-a=${nome}][aria-current]`);
        const [w, c] = await p.evaluate(() => [document.documentElement.scrollWidth, innerWidth]);
        assert.ok(w <= c, `${nome} è larga ${w} su uno schermo di ${c}`);
        if (nome === "strategie") {
          const x = await p.evaluate(() => [...document.querySelectorAll(".spark")].map(e => Math.round(e.getBoundingClientRect().x)));
          assert.ok(x.length > 1 && new Set(x).size === 1, "le mini-curve stanno in colonna, qualunque sia la cifra accanto: " + x);
          assert.deepEqual(await p.evaluate(() => [...document.querySelectorAll(".cols .main > b")].filter(e => e.scrollWidth > e.clientWidth).map(e => e.innerText)), [], "nomi tagliati");
        }
        for (const [a, re] of fogli) {
          await p.evaluate(x => { const n = document.createElement("i"); n.dataset.do = "sheet"; n.dataset.a = x; document.body.append(n); n.click(); n.remove() }, a);
          await vedi(p, "#sheet[open] #sheet-title", re);
          assert.doesNotMatch(await p.locator("#sheet").innerText(), ROTTO, a);
          await chiudi(p);
        }
        assert.doesNotMatch(await testo(p, "#app"), ROTTO, nome);
      }
    }
    await scheda(p, "strategie");
    await p.click("[data-k=momentum]"); await foglio(p, /Momentum/);
    const scorso = v => p.evaluate(x => { const n = document.querySelector("#sheet-body"); if (x) n.scrollTop = x; return n.scrollTop }, v);
    assert.ok(await scorso(200) > 0);
    await chiudi(p);
    await p.click("[data-k=sciame]"); await foglio(p, /Comitato/);
    assert.equal(await scorso(), 0, "un foglio si apre dall'inizio, non dove si era lasciato il precedente");
    await chiudi(p);
    await vedi(p, "[data-k=sciame]", /Comitato di agenti[\s\S]*Ferma: perdita del giorno[\s\S]*\+\$65,47/);
    await scheda(p, "posizioni");
    await vedi(p, ".row", /NVDA[\s\S]*Long · Comitato di agenti[\s\S]*\$1\.900/);
    await p.locator(".row", {hasText: "BTC"}).click();
    await foglio(p, /BTC/);
    assert.match(await p.locator("#sheet").innerText(), /Short[\s\S]*Prezzo medio[\s\S]*78\.780[\s\S]*Vuole vendere BTC[\s\S]*Il trend è negativo/);
    await chiudi(p);
    await scheda(p, "registro");
    await vedi(p, ".row", /Comprato SOL[\s\S]*\$900 a 150,00 in 3 volte/);       // un ordine riempito a pezzi è una riga sola
    assert.deepEqual([p.errori, p.fuori], [[], []]);
  },
  async ostile(b) {                                       // i nomi dei mercati li scrivono gli altri: sono testo, mai codice
    const p = await collegato(b);
    await scheda(p, "posizioni");
    await vedi(p, ".row", /<img src=x/);
    await scheda(p, "registro");
    await vedi(p, ".row", /<script>/);
    const infilato = await p.evaluate(() => { const s = document.createElement("script"); s.textContent = "window.bucato=1"; document.body.append(s); return window.bucato });
    assert.equal(infilato, undefined, "uno script infilato nella pagina non deve partire");
    const chiuso = await p.evaluate(() => fetch("https://example.com/").then(() => "aperto", () => "chiuso"));
    assert.equal(chiuso, "chiuso", "la pagina parla solo con il ponte");
    const q = await dispositivo(b, PC), falsa = url.replace("127.0.0.1", "localhost");
    await q.route(falsa + "cornice", r => r.fulfill({contentType: "text/html", body: `<iframe src="${url}"></iframe>`}));
    await q.goto(falsa + "cornice");
    await q.waitForTimeout(600);
    assert.equal(await q.frames()[1].locator("#app h1").count(), 0, "dentro la pagina di un altro non si mostra niente");
  },
  async grafico(b) {
    const p = await collegato(b, PC), r = await p.locator("[data-plot=capitale]").boundingBox(), y = r.y + r.height / 2;
    const ora = await p.locator(".hero h1").getAttribute("aria-label");
    await p.mouse.move(r.x + r.width * .3, y);
    await vedi(p, ".plot .when");
    assert.match(await testo(p, ".delta"), /rispetto a/);
    assert.notEqual(await p.locator(".hero h1").getAttribute("aria-label"), ora);
    assert.equal(await p.locator(".plot .hole").count(), 1, "la mezz'ora senza dati è tratteggiata, non inventata");
    await p.mouse.move(5, 5);
    await sparisce(p, ".plot .when");
    assert.equal(await p.locator(".hero h1").getAttribute("aria-label"), ora);
    await p.click("[data-do=mode]");
    await vedi(p, ".legend button", /Momentum/);
    assert.equal(await p.locator(".plot .line").count(), 2);
    await p.click(".legend [data-a=momentum]");
    await vedi(p, ".legend button.off", /Comitato/);
  },
  async notifiche(b) {                                    // iscriversi, scegliere, provare, spegnere. Il servizio di consegna è finto, l'iscrizione che riceve il desk è vera
    const p = await dispositivo(b), sub = await chiedi("iscrizione"), iscritti = () => sql("select count(*) from trading_desk.phone where sub is not null");
    await p.context().grantPermissions(["notifications"], {origin: url.slice(0, -1)});
    await p.addInitScript(s => {
      let viva = null;
      const buf = x => Uint8Array.from(atob(x.replaceAll("-", "+").replaceAll("_", "/")), c => c.charCodeAt(0)).buffer;
      const push = {getSubscription: async () => viva, subscribe: async o => viva = {endpoint: s.endpoint, options: {applicationServerKey: o.applicationServerKey.buffer ?? buf(o.applicationServerKey)}, toJSON: () => s, unsubscribe: async () => { viva = null; return true }}};
      Object.defineProperty(navigator, "serviceWorker", {get: () => ({ready: Promise.resolve({pushManager: push, update: async () => 0}), register: async () => ({update: async () => 0}), getRegistration: async () => undefined, addEventListener() {}, controller: null})});
    }, sub);
    await p.goto(await chiedi("invito")); await p.click("[data-do=pair]");
    await vedi(p, ".note", /Vuoi le notifiche/);
    await p.click(".note [data-do=push]");
    await vedi(p, "#toast", /Notifiche attive/);
    await sparisce(p, ".note [data-do=push]");
    await p.click(".bell");
    await foglio(p, /Avvisi/);
    assert.match(await testo(p, "#sheet-body"), /Il desk è rimasto fermo 27 minuti/);
    const scelte = () => sql("select prefs from trading_desk.phone where sub is not null");
    await p.click(".set:has([data-a=operazioni])");
    for (let i = 0; i < 40 && !/"operazioni": false/.test(await scelte()); i++) await p.waitForTimeout(100);
    assert.match(await scelte(), /"operazioni": false/);
    await p.click("[data-do=test]");
    let titoli = [];
    for (let i = 0; i < 80 && !titoli.includes("Funziona"); i++) { await p.waitForTimeout(100); titoli = (await chiedi("consegnate")).map(x => x.notification.title) }
    assert.ok(titoli.includes("Funziona"), "arrivate: " + titoli);      // in mezzo possono esserci i «Dispositivo nuovo» delle altre prove
    await sql("update trading_desk.phone set sub = null where sub is not null");      // l'indirizzo è scaduto e il desk l'ha tolto: alla prima apertura se ne fa uno nuovo, senza chiedere niente
    await p.reload();
    for (let i = 0; i < 60 && await iscritti() !== "1"; i++) await p.waitForTimeout(100);
    assert.equal(await iscritti(), "1");
    await p.click(".bell"); await foglio(p, /Avvisi/);
    await p.click("[data-do=mute]");
    await vedi(p, "#sheet .note", /Notifiche spente/);
    assert.equal(await iscritti(), "0");
    await p.reload(); await vedi(p, ".hero h1[aria-label]"); await p.waitForTimeout(800);
    assert.equal(await iscritti(), "0", "spente vuol dire spente");
    assert.deepEqual(p.errori, []);
  },
  async avviso(b) {                                       // il messaggio che spedisce il desk, consegnato dal browser al service worker
    const p = await dispositivo(b, {serviceWorkers: "allow"}), c = p.context();
    await c.grantPermissions(["notifications"], {origin: url.slice(0, -1)});
    await p.goto(await chiedi("invito")); await p.click("[data-do=pair]"); await vedi(p, ".hero h1[aria-label]");
    await p.evaluate(() => navigator.serviceWorker.ready);
    const cdp = await c.newCDPSession(p), reg = new Promise(ok => cdp.on("ServiceWorker.workerRegistrationUpdated", e => e.registrations[0] && ok(e.registrations[0].registrationId)));
    await cdp.send("ServiceWorker.enable");
    const manca = async () => (await cdp.send("Page.getInstallabilityErrors")).installabilityErrors.map(x => x.errorId).filter(x => x !== "in-incognito");
    for (let i = 0; i < 40 && (await manca()).length; i++) await p.waitForTimeout(100);
    assert.deepEqual(await manca(), [], "fuori dall'iPhone la installa il browser");
    const sw = c.serviceWorkers()[0], data = await chiedi("messaggio"), registrationId = await reg;
    await sw.evaluate(() => {
      const P = ServiceWorkerRegistration.prototype, f = P.showNotification; self.mostrate = [];
      P.showNotification = async function (t, o) { await f.call(this, t, o); self.mostrate.push([t, o.body, o.data.url]) };
    });
    const viste = () => p.evaluate(async () => (await (await navigator.serviceWorker.ready).getNotifications()).map(n => [n.title, n.body]));
    for (let k = 1; k < 7 && !(await viste()).length; k++) {        // chiedere l'elenco un attimo dopo averla mostrata, a macchina carica, in Chromium la fa sparire: si rimanda
      await cdp.send("ServiceWorker.deliverPushMessage", {origin: url.slice(0, -1), registrationId, data});
      for (let i = 0; i < 100 && await sw.evaluate(() => self.mostrate.length) < k; i++) await p.waitForTimeout(50);
      await p.waitForTimeout(300);
    }
    assert.deepEqual((await sw.evaluate(() => self.mostrate))[0], ["Momentum: ferma", "perdita del giorno", url + "#avvisi"]);
    assert.deepEqual(await viste(), [["Momentum: ferma", "perdita del giorno"]]);
    await sw.evaluate(async () => {                       // il tocco sulla notifica
      const e = new NotificationEvent("notificationclick", {notification: (await registration.getNotifications())[0]});
      Object.defineProperty(e, "waitUntil", {value: x => { self.fatto = x }});
      self.dispatchEvent(e); await self.fatto;
    });
    await foglio(p, /Avvisi/);
    assert.deepEqual(await viste(), []);
  },
  async rifiuto(b) {                                      // il server che dice di no per ragioni sue non è il desk che scollega: si riprova
    const p = await collegato(b);
    await p.route(ponte + "/**", r => r.fulfill({status: 401, headers: {"Access-Control-Allow-Origin": "*"}, contentType: "application/json", body: '{"message":"Invalid API key"}'}));
    await vedi(p, ".state", /Il server non risponde · dati delle/);
    assert.ok(await gettone(p));
    await p.unroute(ponte + "/**");
    await vedi(p, ".state", /In funzione/);
  },
  async risveglio(b) {                                    // riaperta dopo un'ora, non accusa il desk di un silenzio che era il suo
    const p = await dispositivo(b);
    await p.clock.install();
    await p.goto(await chiedi("invito")); await p.click("[data-do=pair]"); await vedi(p, ".hero h1[aria-label]");
    let apri; const muro = new Promise(ok => { apri = ok });
    await p.route(ponte + "/**", async r => { await muro; await r.continue().catch(() => 0) });
    await p.clock.fastForward("01:00:00");
    await p.evaluate(() => dispatchEvent(new Event("pageshow")));
    await vedi(p, ".state", /Mi collego…/);
    assert.equal(await p.locator(".note", {hasText: "segni di vita"}).count(), 0);
    apri();
    await vedi(p, ".state", /In funzione/);
  },
  async scollegata(b) {
    const p = await collegato(b), q = await collegato(b, PC), chi = await sql(`select id from trading_desk.phone where hash = sha256('${await gettone(p)}')`);
    await q.click(".bell");
    await vedi(q, `#sheet [data-k="${chi}"]`);
    q.on("dialog", d => d.accept());
    await q.click(`#sheet [data-do=forget][data-a="${chi}"]`);
    await vedi(p, "#app", /Dispositivo scollegato[\s\S]*Lo ha chiesto il desk/);
    assert.deepEqual(await p.evaluate(() => Object.keys(localStorage).filter(k => /link|docs/.test(k))), [], "non deve restare niente sul dispositivo");
    assert.deepEqual(await p.evaluate(() => caches.keys()), []);
    await q.waitForTimeout(600);
    await q.click("#sheet [data-do=forget]:not([data-a])");   // e poi sé stesso
    await vedi(q, "#app", /Qui non è rimasto niente/);
    assert.deepEqual([...p.errori.filter(x => !/401/.test(x)), ...q.errori], []);
  },
  async senza_rete(b) {                                   // si apre lo stesso, con gli ultimi dati e l'ora in cui sono stati presi
    const p = await collegato(b, {serviceWorkers: "allow"}), c = p.context();
    await p.evaluate(async () => { await navigator.serviceWorker.ready; for (let i = 0; i < 60 && !(await caches.match("app.js")); i++) await new Promise(r => setTimeout(r, 50)) });
    await p.waitForTimeout(400);
    await c.setOffline(true);
    await p.reload();
    await vedi(p, ".hero h1[aria-label]");
    await vedi(p, ".state", /Sei senza rete · dati delle \d\d:\d\d/);
    assert.equal(await p.locator(".dot.good").count(), 0, "una luce verde sarebbe una bugia");
    assert.equal(await p.evaluate(() => document.documentElement.dataset.look), "old");
    await c.setOffline(false);
    await vedi(p, ".state", /In funzione/);
  },
  async aggiorna(b) {                                     // una versione nuova arriva da sola, e non mentre si sta guardando
    const p = await collegato(b, {serviceWorkers: "allow"});
    await p.evaluate(() => navigator.serviceWorker.ready);
    await p.waitForFunction(() => navigator.serviceWorker.controller);
    await p.reload(); await vedi(p, ".hero h1[aria-label]"); await p.waitForTimeout(300);
    await p.evaluate(() => { window.vecchia = 1; window.cambiata = new Promise(ok => navigator.serviceWorker.addEventListener("controllerchange", ok)) });
    await chiedi("versione");
    await p.evaluate(async () => { await (await navigator.serviceWorker.ready).update(); await window.cambiata });
    await p.waitForTimeout(300);
    assert.equal(await p.evaluate(() => window.vecchia), 1);
    await p.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
    await p.waitForFunction(() => window.vecchia === undefined);
    await vedi(p, ".hero h1[aria-label]");
    assert.deepEqual(await p.evaluate(async () => (await caches.keys()).filter(k => k.startsWith("desk-"))), ["desk-2"]);
  },
};

// Una alla volta, in quest'ordine: spengono il desk, o lasciano il blocco.
const infine = {
  async fermo(b) {
    const p = await collegato(b);
    await chiedi("desk", {acceso: false, tace_da: 27 * 60});
    await vedi(p, ".state", /Non risponde da 27 min/);
    await vedi(p, ".note", /non dà segni di vita[\s\S]*stop e kill-switch non possono agire/);
    await sql("update trading_desk.desk set bye = true");
    await vedi(p, ".state", /Spento/);
    assert.equal(await p.locator(".note", {hasText: "segni di vita"}).count(), 0, "spento apposta non è un allarme");
    await chiedi("desk", {acceso: true});
    await vedi(p, ".state", /In funzione/);
    await chiedi("nodo", {wall: Date.now() / 1000 - 90});
    await vedi(p, ".state", /Hyperliquid fermo da/);
    await chiedi("nodo", {wall: Date.now() / 1000 + 3600});
    await vedi(p, ".state", /In funzione/);
  },
  async ritira(b) {                                       // il desk è muto: il comando aspetta, e finché aspetta si può ritirare
    const p = await collegato(b);
    await chiedi("desk", {acceso: false, tace_da: 300});
    await vedi(p, ".state", /Non risponde/);
    await p.click(".halt");
    await foglio(p, /Ferma tutto/);
    assert.match(await testo(p, "#sheet-body"), /Il desk non risponde[\s\S]*appena torna/);
    await trascina(p);
    await vedi(p, "#sheet", /Comando inviato[\s\S]*lo eseguirà appena torna/);
    assert.equal(await comandi(), "1");
    await p.click("[data-do=cancel]");
    await vedi(p, "#toast", /Comando ritirato/);
    assert.equal(await comandi(), "0");
    await chiedi("desk", {acceso: true});
    await vedi(p, ".state", /In funzione/);
    assert.equal(await chiedi("blocco"), null);
  },
  async ferma_senza_rete(b) {                             // in un'emergenza il comando non si arrende
    const p = await collegato(b);
    await p.click(".halt");
    await foglio(p, /Ferma tutto/);
    await p.route(ponte + "/**", r => r.abort());
    await trascina(p);
    await vedi(p, "#sheet", /Non c'è collegamento[\s\S]*Riprovo da solo/);
    assert.equal(await comandi(), "0");
    await p.click("[data-do=cancel]");                    // si può cambiare idea
    await vedi(p, "[data-slide]");
    await trascina(p);
    await vedi(p, "#sheet", /Riprovo da solo/);
    await p.reload();                                     // iOS chiude l'app in sottofondo quando vuole: riaperta, continua da dove era
    await vedi(p, "#sheet", /Sto fermando il desk[\s\S]*Riprovo da solo/);
    await chiedi("desk", {acceso: false});
    await p.unroute(ponte + "/**");
    await vedi(p, "#sheet .step.done", /Comando inviato/);
    assert.equal(await comandi(), "1");
    await p.click("[data-do=cancel]");
    await vedi(p, "#toast", /ritirato/);
    let apri; const muro = new Promise(ok => { apri = ok });          // annullato mentre la richiesta è già in viaggio: arriva, e l'app la ritira
    await p.route(ponte + "/**", async r => { const x = await r.fetch(); await muro; await r.fulfill({response: x}).catch(() => 0) });
    await trascina(p);
    for (let i = 0; i < 60 && await comandi() !== "1"; i++) await p.waitForTimeout(100);
    assert.equal(await comandi(), "1");
    await p.click("[data-do=cancel]");
    apri(); await p.unroute(ponte + "/**");
    for (let i = 0; i < 60 && await comandi() !== "0"; i++) await p.waitForTimeout(100);
    assert.equal(await comandi(), "0");
    await chiedi("desk", {acceso: true});
  },
  async ferma(b) {                                        // per ultima: lascia il desk bloccato
    const p = await collegato(b), kill = {code: "MANUAL", detail: "dal telefono (iPhone)", ts: Date.now() / 1000};
    await p.click(".halt");
    await foglio(p, /Ferma tutto/);
    const r = await p.locator("[data-slide]").boundingBox();
    await p.mouse.click(r.x + r.width - 6, r.y + r.height / 2);       // un tocco in fondo alla barra non basta
    await p.waitForTimeout(700);
    assert.equal(await comandi(), "0");
    assert.equal(await chiedi("blocco"), null);
    const colma = () => p.locator(".slide").evaluate(n => +getComputedStyle(n).getPropertyValue("--v"));
    await p.mouse.move(r.x + 34, r.y + r.height / 2); await p.mouse.down();
    for (let i = 1; i <= 6; i++) await p.mouse.move(r.x + 34 + (r.width - 34) * i / 12, r.y + r.height / 2);
    const mezza = await colma();
    assert.ok(mezza > .3 && mezza < .7);
    await p.evaluate(() => dispatchEvent(new Event("online")));
    await p.waitForTimeout(500);
    assert.equal(await colma(), mezza, "i dati che arrivano non devono spostare il cursore sotto il dito");
    await p.mouse.up(); await p.waitForTimeout(500);
    assert.equal(await comandi(), "0", "a metà strada non parte niente");
    await trascina(p);
    await vedi(p, "#sheet .step.done", /Ricevuto dal desk/);
    assert.match(await chiedi("blocco"), /^dal telefono \(/);
    await chiedi("nodo", {kill});
    await vedi(p, "#sheet", /ne restano 3/);
    await chiedi("nodo", {kill, positions: []});
    await vedi(p, "#sheet-title", /Tutto chiuso/);
    assert.match(await testo(p, "#sheet-body"), /desk rearm/);
    await chiudi(p);
    await vedi(p, ".state", /Bloccato/);
    await vedi(p, ".note.crit", /Il desk è bloccato[\s\S]*Tutte le posizioni sono chiuse/);
    assert.equal(await p.evaluate(() => document.documentElement.dataset.look), "crit");
    assert.deepEqual(p.errori, []);
  },
};

(async () => {
  const b = await chromium.launch();
  let intero;                                             // il Chromium ridotto, quello di sempre, non mostra notifiche
  const una = async (nome, f) => {
    let errore = null; const miei = [];
    const con = async () => /^(notifiche|avviso)$/.test(nome) ? intero ??= chromium.launch({channel: "chromium"}) : b;
    const contesti = {newContext: async o => { const c = await (await con()).newContext(o); miei.push(c); return c }};
    try { await f(contesti) } catch (e) { errore = String(e.message || e).slice(0, 900) }
    for (const c of miei) {                               // il desk accetta dieci dispositivi: ogni prova restituisce i suoi
      for (const p of c.pages()) { const t = await gettone(p).catch(() => null); if (t) await sql(`delete from trading_desk.phone where hash = sha256('${t}')`) }
      await c.close();
    }
    console.log(JSON.stringify({nome, errore}));
  };
  const code = Object.entries(prove).filter(scelta), corsia = async () => { for (let x; x = code.shift();) await una(...x) };
  await Promise.all([corsia(), corsia(), corsia(), corsia()]);
  for (const x of Object.entries(infine).filter(scelta)) await una(...x);
  await b.close(); await (await intero)?.close();
})();
