// Il sito, da telefono e da PC, in un browser vero. Lo lancia tests/test_app.py: node app.cjs <indirizzo dell'app> <indirizzo del ponte> <prove>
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
const PC = {viewport: {width: 1440, height: 900}, isMobile: false, hasTouch: false}, TELEFONO = {viewport: {width: 390, height: 780}, isMobile: true, hasTouch: true};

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
  await premi(p, "Collega il desk");
  await vedi(p, ".hero h1[aria-label]");
  return p;
}
const safari = p => p.addInitScript(() => { delete window.onbeforeinstallprompt });      // Safari non installa da sé: si riconosce da questo
/** I cinque biglietti di un invito, come li ricava l'app. */
const biglietti = invito => [0, 1, 2, 3, 4].map(n => Buffer.from(crypto.hkdfSync("sha256", Buffer.from(invito.split(".").pop(), "base64url"), "", "trading-desk codice" + (n ? " " + n : ""), 32)).toString("base64url"));
const buoni = invito => sql(`select count(*) from trading_desk.code where hash in (${biglietti(invito).map(x => `sha256('${x}')`)})`);
const gettone = p => p.evaluate(() => JSON.parse(localStorage.getItem("desk.link")).token);
const premi = (p, name, dove = "") => (dove ? p.locator(dove) : p).getByRole("button", {name, exact: true}).first().click();
const FOGLIO = ".ui-dlgc[open]", TITOLO = FOGLIO + " .ui-dlgc__title";
const foglio = async (p, re) => { await vedi(p, TITOLO, re); await p.waitForTimeout(360) };
const chiudi = async p => { await p.keyboard.press("Escape"); await sparisce(p, FOGLIO) };
const scheda = (p, nome) => p.locator(".tabs button", {hasText: nome}).click();
const vai = (p, h) => p.evaluate(x => { location.hash = x }, h);
async function trascina(p) {                              // dal pomello fino in fondo, come un dito
  const r = await p.locator(".slide").boundingBox(), y = r.y + r.height / 2;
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
    await premi(p, "Collega il desk");
    await vedi(p, ".hero h1[aria-label='Capitale $74.996,16']");
    assert.equal(p.url(), url, "il codice non deve restare nell'indirizzo");
    assert.match(await testo(p, ".state"), /Soldi finti/);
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
    await q.goto(invito); await premi(q, "Collega il desk");
    await vedi(q, "main.start", /non vale più[\s\S]*scaduto[\s\S]*tutti i dispositivi/);
    assert.equal(await q.locator("nav").count(), 0);
    const r = await dispositivo(b);                       // chi arriva senza invito non vede niente
    await r.goto(url);
    await vedi(r, "main.start", /serve un invito/);
  },
  async iphone(b) {                                       // in Safari spiega come installarla e non consuma il codice; dalla schermata Home si collega da sola
    const invito = await chiedi("invito"), {defaultBrowserType, ...iPhone} = devices["iPhone 15"];
    assert.equal(await buoni(invito), "5");
    const p = await dispositivo(b, iPhone);
    await safari(p);
    await p.goto(invito);
    await vedi(p, "main.start", /Aggiungi alla schermata Home/);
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
    await premi(p, "Incolla l\'invito");
    await vedi(p, "main.start", /Aggiungi alla schermata Home/);
    assert.equal(p.url(), invito, "l'icona si aggiunge con l'invito nell'indirizzo");
    await premi(p, "Usala qui, senza notifiche");                      // chi non vuole installarla la usa da lì
    await vedi(p, ".hero h1[aria-label]");
    assert.equal(p.url(), invito, "se l'icona arriva dopo, deve trovare l'invito");
    const q = await dispositivo(b, iPhone);
    await q.addInitScript(() => Object.defineProperty(navigator, "standalone", {get: () => true}));
    await appunti(q);
    await q.goto(url);
    await premi(q, "Incolla l\'invito");
    await vedi(q, ".hero h1[aria-label]");
    assert.deepEqual([...p.errori, ...q.errori].filter(e => !/410/.test(e)), []);      // il primo biglietto lo ha già usato Safari: si passa al secondo
  },
  async smemorato(b) {                                    // un browser che non salva niente perderebbe il collegamento a ogni apertura: si dice subito, senza sprecare inviti
    const invito = await chiedi("invito"), p = await dispositivo(b);
    await p.addInitScript(() => { for (const k of ["getItem", "setItem", "removeItem"]) Storage.prototype[k] = () => { throw new DOMException("negato", "SecurityError") } });
    await p.goto(invito);
    await vedi(p, "main.start", /non mi lascia salvare[\s\S]*cookie/);
    assert.equal(await p.getByRole("button").count(), 0);
    assert.equal(await buoni(invito), "5");
  },
  async schermate(b) {                                    // ogni pagina e ogni foglio, chiaro e scuro: nessun errore, niente fuori dallo schermo
    const p = await collegato(b);
    await p.evaluate(() => { const x = new CSSStyleSheet(); x.replaceSync("html{font-size:17px}"); document.adoptedStyleSheets = [x] });      // la misura del testo sull'iPhone
    const apri = {
      oggi: [["rischio", /Quanto rischia/], ["processi", /Il sistema/], ["mercato:hyperliquid", /Hyperliquid/], ["tabella", /Capitale nel tempo/], ["guida", /Come funziona/], ["stop", /Ferma tutto/]],
      strategie: [["strategia:momentum", /Segue la tendenza/], ["strategia:sciame", /Squadra di agenti/]], posizioni: [], registro: [], ricerca: [], avvisi: [], impostazioni: [["invito", /Collega un altro/]]};
    // le parole del mestiere stanno solo dentro «Dettagli tecnici», che si apre a richiesta
    const GERGO = /\b(bps|pb|punti base|Sharpe|leva lorda|long|short|kill-switch|funding|drawdown|market making|momentum|statistica t|equity|edge)\b/i;
    for (const colorScheme of ["light", "dark"]) {
      await p.emulateMedia({colorScheme});
      for (const [nome, fogli] of Object.entries(apri)) {
        await vai(p, nome); await p.waitForTimeout(120);
        const [w, c] = await p.evaluate(() => [document.documentElement.scrollWidth, innerWidth]);
        assert.ok(w <= c, `${nome} è larga ${w} su uno schermo di ${c}`);
        for (const [a, re] of fogli) {
          await vai(p, nome + "/" + a);
          await vedi(p, TITOLO, re);
          const t = await p.locator(FOGLIO).innerText();
          assert.doesNotMatch(t, ROTTO, a); assert.doesNotMatch(t, GERGO, a);
          await chiudi(p);
        }
        const t = await testo(p, "#contenuto");
        assert.doesNotMatch(t, ROTTO, nome); if (nome !== "ricerca") assert.doesNotMatch(t, GERGO, nome);
      }
    }
    await vai(p, "strategie");
    await vedi(p, ".row", /Squadra di agenti[\s\S]*Sei agenti votano su Bitcoin ed Ether[\s\S]*\+\$65,47[\s\S]*ferma/);
    await p.locator(".row", {hasText: "Segue la tendenza"}).click(); await foglio(p, /Segue la tendenza/);
    const scorso = v => p.evaluate(x => { const n = document.querySelector(".ui-dlgc[open] .ui-dlgc__body"); if (x) n.scrollTop = x; return n.scrollTop }, v);
    assert.match(await testo(p, FOGLIO), /Cosa fa[\s\S]*A che punto è[\s\S]*Usa metà dei soldi previsti/);
    assert.equal(await p.locator(FOGLIO + " .tech > div").isVisible(), false);
    await p.click(FOGLIO + " .tech summary");
    await vedi(p, FOGLIO + " .tech dt", /Netto per scambiato/);      // chi lo vuole trova tutto
    assert.ok(await scorso(200) > 0);
    await chiudi(p);
    await p.locator(".row", {hasText: "Squadra di agenti"}).click(); await foglio(p, /Squadra/);
    assert.equal(await scorso(), 0, "un foglio si apre dall'inizio, non dove si era lasciato il precedente");
    await vedi(p, FOGLIO, /Ferma fino a domani[\s\S]*Perdita del giorno/);
    await chiudi(p);
    await scheda(p, "Investimenti");
    await vedi(p, ".row", /Nvidia[\s\S]*Punta al rialzo, Squadra di agenti[\s\S]*su \$1\.900/);
    await p.locator(".row", {hasText: "Bitcoin"}).click();
    await foglio(p, /Bitcoin/);
    assert.match(await testo(p, FOGLIO), /Punta al ribasso[\s\S]*Guadagna se il prezzo scende[\s\S]*Prezzo all'inizio[\s\S]*78\.780[\s\S]*Vuole vendere Bitcoin[\s\S]*il trend è negativo/);
    await p.locator(FOGLIO + " .row", {hasText: "Vuole vendere"}).click(); await foglio(p, /Vuole vendere Bitcoin/);
    await p.click(FOGLIO + " [aria-label=Indietro]"); await vedi(p, TITOLO, /^\s*Bitcoin/);      // da un dettaglio all'altro si torna indietro
    await chiudi(p);
    await scheda(p, "Attività");
    await vedi(p, ".row", /Comprato Solana[\s\S]*per \$900/);       // un ordine riempito a pezzi è una riga sola
    await p.locator(".row", {hasText: "Comprato Solana"}).click(); await foglio(p, /Comprato Solana \(SOL\)/);
    assert.equal(await p.locator(FOGLIO + " a.out").getAttribute("href"), "https://www.coingecko.com/it/coins/solana");
    await chiudi(p);
    await vai(p, "oggi"); await p.waitForTimeout(100);
    await p.locator(".row", {hasText: "Rischio"}).click(); await foglio(p, /Quanto rischia/);      // dalla maniglia, col dito, si porta giù
    const m = await p.locator(FOGLIO + " .ui-dlgc__head").boundingBox();
    await p.mouse.move(m.x + 100, m.y + 10); await p.mouse.down(); await p.mouse.move(m.x + 100, m.y + 120); await p.mouse.move(m.x + 100, m.y + 260); await p.mouse.up();
    await sparisce(p, FOGLIO);
    assert.deepEqual([p.errori, p.fuori], [[], []]);
  },
  async pc(b) {                                           // sul PC: tabelle, dettaglio accanto, tastiera
    const p = await collegato(b, PC), h1 = re => vedi(p, ".head h1", re);
    for (const [k, re] of [["2", /Strategie/], ["3", /Investimenti/], ["4", /Attività/], ["5", /Idee provate/], ["6", /Avvisi/], ["7", /Impostazioni/], ["1", /Oggi/]]) {
      await p.keyboard.press(k); await h1(re);
      for (const width of [1440, 1024]) {
        await p.setViewportSize({width, height: 800}); await p.waitForTimeout(80);
        const [w, c] = await p.evaluate(() => [document.documentElement.scrollWidth, innerWidth]); assert.ok(w <= c, `${k} è larga ${w} su ${c}`);
      }
      await p.setViewportSize(PC.viewport);
      assert.doesNotMatch(await testo(p, "#contenuto"), ROTTO, k);
    }
    await p.keyboard.press("3"); await h1(/Investimenti/);
    const nomi = () => p.locator("tbody button.open").allInnerTexts(), guadagno = p.getByRole("button", {name: "Valore"});
    assert.equal((await nomi()).length, 3); assert.equal((await nomi())[0], "Bitcoin (BTC)");
    await guadagno.click();
    assert.equal(await p.locator("th[aria-sort]").getAttribute("aria-sort"), "ascending"); assert.equal((await nomi())[2], "Bitcoin (BTC)");
    await p.keyboard.press("/"); await p.keyboard.type("nvi");
    await vedi(p, "tbody tr", /Nvidia/); assert.deepEqual(await nomi(), ["Nvidia (NVDA)"]);
    await p.locator("tbody tr").click();
    await vedi(p, ".inspector h2", /Nvidia/); await vedi(p, "tr[data-on]", /Nvidia/);
    await p.locator("tbody button.open").focus(); await p.keyboard.press("Escape");
    await vedi(p, ".inspector h2", /Ultime operazioni/);
    await p.keyboard.press("?"); await vedi(p, TITOLO, /Scorciatoie/); await p.waitForTimeout(300); await chiudi(p);
    await premi(p, "Ferma tutto"); await vedi(p, TITOLO, /Ferma tutto/); await p.waitForTimeout(300); await chiudi(p);
    assert.equal(await comandi(), "0");
    assert.deepEqual([p.errori, p.fuori], [[], []]);
  },
  async invita(b) {                                       // un dispositivo collegato ne fa entrare un altro, senza terminale
    const p = await collegato(b, PC);
    await vai(p, "impostazioni");
    await premi(p, "Collega un altro dispositivo"); await vedi(p, TITOLO, /Collega un altro/);
    await premi(p, "Crea il link");
    const campo = p.locator(FOGLIO + " input"); await campo.waitFor();
    const link = await campo.inputValue(), q = await dispositivo(b);
    assert.ok(link.startsWith(url + "?c="), link);
    await q.goto(link); await premi(q, "Collega il desk");
    await vedi(q, ".hero h1[aria-label='Capitale $74.996,16']");
    assert.deepEqual([p.errori, q.errori], [[], []]);
  },
  async ostile(b) {                                       // i nomi dei mercati li scrivono gli altri: sono testo, mai codice
    const p = await collegato(b);
    await scheda(p, "Investimenti");
    await vedi(p, ".row", /<img src=x/i);
    await scheda(p, "Attività"); await p.locator(".chips .ui-segc__opt", {hasText: "Previsioni"}).click();
    await vedi(p, ".row", /<script>/i);
    const infilato = await p.evaluate(() => { const s = document.createElement("script"); s.textContent = "window.bucato=1"; document.body.append(s); return window.bucato });
    assert.equal(infilato, undefined, "uno script infilato nella pagina non deve partire");
    const chiuso = await p.evaluate(() => fetch("https://example.com/").then(() => "aperto", () => "chiuso"));
    assert.equal(chiuso, "chiuso", "la pagina parla solo con il ponte");
    const q = await dispositivo(b, PC), falsa = url.replace("127.0.0.1", "localhost");
    await q.route(falsa + "cornice", r => r.fulfill({contentType: "text/html", body: `<iframe src="${url}"></iframe>`}));
    await q.goto(falsa + "cornice");
    await q.waitForTimeout(600);
    assert.equal(await q.frames()[1].locator("h1").count(), 0, "dentro la pagina di un altro non si mostra niente");
  },
  async grafico(b) {
    const p = await collegato(b, PC), r = await p.locator(".chart").boundingBox(), y = r.y + r.height / 2;
    const ora = await p.locator(".hero h1").getAttribute("aria-label");
    await p.mouse.move(r.x + r.width * .3, y);
    await vedi(p, ".bubble");
    assert.match(await testo(p, ".hero"), /(guadagnati|persi|in pari) da /);
    assert.notEqual(await p.locator(".hero h1").getAttribute("aria-label"), ora);
    assert.equal(await p.locator(".chart .hole").count(), 1, "la mezz'ora senza dati è tratteggiata, non inventata");
    await p.mouse.move(5, 5);
    await sparisce(p, ".bubble");
    assert.equal(await p.locator(".hero h1").getAttribute("aria-label"), ora);
    await p.locator(".chart").focus(); await p.keyboard.press("ArrowLeft"); await vedi(p, ".bubble");
    await p.keyboard.press("Escape"); await sparisce(p, ".bubble");
    await premi(p, "Vedi i numeri in tabella");
    await vedi(p, ".inspector h2", /Capitale nel tempo/); assert.ok(await p.locator(".inspector tbody tr").count() > 10);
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
    await p.goto(await chiedi("invito")); await premi(p, "Collega il desk");
    await vedi(p, ".notice", /Vuoi le notifiche/);
    await premi(p, "Attiva le notifiche");
    await vedi(p, ".toast", /Notifiche attive/);
    await sparisce(p, ".notice");
    await p.click(".bell button"); await vedi(p, "h1", /Avvisi/);
    assert.match(await testo(p, "#contenuto"), /Il desk è rimasto fermo 27 minuti/);
    await premi(p, "Impostazioni"); await vedi(p, "h1", /Impostazioni/);
    const scelte = () => sql("select prefs from trading_desk.phone where sub is not null");
    await p.locator("li:has([data-topic=operazioni]) label").first().click();
    for (let i = 0; i < 40 && !/"operazioni": false/.test(await scelte()); i++) await p.waitForTimeout(100);
    assert.match(await scelte(), /"operazioni": false/);
    await premi(p, "Manda una prova");
    let titoli = [];
    for (let i = 0; i < 80 && !titoli.includes("Funziona"); i++) { await p.waitForTimeout(100); titoli = (await chiedi("consegnate")).map(x => x.notification.title) }
    assert.ok(titoli.includes("Funziona"), "arrivate: " + titoli);      // in mezzo possono esserci i «Dispositivo nuovo» delle altre prove
    await sql("update trading_desk.phone set sub = null where sub is not null");      // l'indirizzo è scaduto e il desk l'ha tolto: alla prima apertura se ne fa uno nuovo, senza chiedere niente
    await p.reload();
    for (let i = 0; i < 60 && await iscritti() !== "1"; i++) await p.waitForTimeout(100);
    assert.equal(await iscritti(), "1");
    await vedi(p, "h1", /Impostazioni/); await premi(p, "Spegni qui");
    await vedi(p, ".notice", /Notifiche spente/);
    assert.equal(await iscritti(), "0");
    await p.reload(); await vedi(p, "h1", /Impostazioni/); await p.waitForTimeout(800);
    assert.equal(await iscritti(), "0", "spente vuol dire spente");
    assert.deepEqual(p.errori, []);
  },
  async avviso(b) {                                       // il messaggio che spedisce il desk, consegnato dal browser al service worker
    const p = await dispositivo(b, {serviceWorkers: "allow"}), c = p.context();
    await c.grantPermissions(["notifications"], {origin: url.slice(0, -1)});
    await p.goto(await chiedi("invito")); await premi(p, "Collega il desk"); await vedi(p, ".hero h1[aria-label]");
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
    assert.deepEqual((await sw.evaluate(() => self.mostrate))[0], ["Segue la tendenza: ferma", "perdita del giorno", url + "#avvisi"]);
    assert.deepEqual(await viste(), [["Segue la tendenza: ferma", "perdita del giorno"]]);
    await sw.evaluate(async () => {                       // il tocco sulla notifica
      const e = new NotificationEvent("notificationclick", {notification: (await registration.getNotifications())[0]});
      Object.defineProperty(e, "waitUntil", {value: x => { self.fatto = x }});
      self.dispatchEvent(e); await self.fatto;
    });
    await vedi(p, "h1", /Avvisi/);
    for (let i = 0; i < 40 && (await viste()).length; i++) await p.waitForTimeout(50);
    assert.deepEqual(await viste(), []);
  },
  async rifiuto(b) {                                      // il server che dice di no per ragioni sue non è il desk che scollega: si riprova
    const p = await collegato(b);
    await p.route(ponte + "/**", r => r.fulfill({status: 401, headers: {"Access-Control-Allow-Origin": "*"}, contentType: "application/json", body: '{"message":"Invalid API key"}'}));
    await vedi(p, ".state", /Il server non risponde, dati delle/);
    assert.ok(await gettone(p));
    await p.unroute(ponte + "/**");
    await vedi(p, ".state", /In funzione/);
  },
  async risveglio(b) {                                    // riaperta dopo un'ora, non accusa il desk di un silenzio che era il suo
    const p = await dispositivo(b);
    await p.clock.install();
    await p.goto(await chiedi("invito")); await premi(p, "Collega il desk"); await vedi(p, ".hero h1[aria-label]");
    let apri; const muro = new Promise(ok => { apri = ok });
    await p.route(ponte + "/**", async r => { await muro; await r.continue().catch(() => 0) });
    await p.clock.fastForward("01:00:00");
    await p.evaluate(() => dispatchEvent(new Event("pageshow")));
    await vedi(p, ".state", /Mi collego…/);
    assert.equal(await p.locator(".notice", {hasText: "segni di vita"}).count(), 0);
    apri();
    await vedi(p, ".state", /In funzione/);
  },
  async scollegata(b) {
    const p = await collegato(b), q = await collegato(b, PC), chi = await sql(`select name from trading_desk.phone where hash = sha256('${await gettone(p)}')`);
    await vai(q, "impostazioni");
    await q.locator(`[aria-label="Scollega ${chi}"]`).first().click();
    await vedi(q, ".ui-dlgc[open]", /Scollegare/); await q.waitForTimeout(300);
    await premi(q, "Annulla", ".ui-dlgc[open]"); await sparisce(q, ".ui-dlgc[open]");
    await sql(`update trading_desk.phone set name = 'Quello di prova' where hash = sha256('${await gettone(p)}')`);
    await q.locator('[aria-label="Scollega Quello di prova"]').click(); await q.waitForTimeout(300);
    await premi(q, "Scollega", ".ui-dlgc[open]");
    await vedi(p, "main.start", /Dispositivo scollegato[\s\S]*Lo ha chiesto il desk/);
    assert.deepEqual(await p.evaluate(() => Object.keys(localStorage).filter(k => /link|docs/.test(k))), [], "non deve restare niente sul dispositivo");
    assert.deepEqual(await p.evaluate(() => caches.keys()), []);
    await q.waitForTimeout(600);
    await q.locator(".row", {hasText: "questo dispositivo"}).getByRole("button").click(); await q.waitForTimeout(300); await premi(q, "Scollega", ".ui-dlgc[open]");   // e poi sé stesso
    await vedi(q, "main.start", /Qui non è rimasto niente/);
    assert.deepEqual([...p.errori.filter(x => !/401/.test(x)), ...q.errori], []);
  },
  async senza_rete(b) {                                   // si apre lo stesso, con gli ultimi dati e l'ora in cui sono stati presi
    const p = await collegato(b, {serviceWorkers: "allow"}), c = p.context();
    await p.evaluate(async () => { await navigator.serviceWorker.ready; for (let i = 0; i < 60 && !(await caches.match("app.js")); i++) await new Promise(r => setTimeout(r, 50)) });
    await p.waitForTimeout(400);
    await c.setOffline(true);
    await p.reload();
    await vedi(p, ".hero h1[aria-label]");
    await vedi(p, ".state", /Sei senza rete, dati delle \d\d:\d\d/);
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
  async nomi(b) {                                         // ogni trade ha un nome da cercare altrove, con la pagina giusta; quello non verificato lo dice, e un nome ostile non diventa un indirizzo
    const p = await collegato(b), ostile = "\"><img src=x>:YES.POLYMARKET", hl = "-USD-PERP.HYPERLIQUID";
    const casi = [["kPEPE" + hl, "Pepe (PEPE)", /Crypto[\s\S]*mille monete/, "https://www.coingecko.com/it/coins/pepe"], ["STX" + hl, "Stacks (STX)", /Crypto/, "https://www.coingecko.com/it/coins/blockstack"],
      ["xyz:STX" + hl, "Seagate (STX)", /Azione/, "https://finance.yahoo.com/quote/STX"], ["xyz:SKHX" + hl, "SK Hynix (000660)", /Azione/, "https://finance.yahoo.com/quote/000660.KS"], ["xyz:GOLD" + hl, "Oro", /Materia prima/, "https://finance.yahoo.com/quote/GC%3DF"],
      ["INIT" + hl, "INIT", /non è verificato/, "https://app.hyperliquid.xyz/trade/INIT"], ["meta-capex-above-235b:NO.POLYMARKET", "Meta capex above 235b", /Scommessa su Polymarket[\s\S]*Risposta scelta\s*No/, "https://polymarket.com/market/meta-capex-above-235b"], [ostile, "\"><img src=x>", /Scommessa/, null]];
    await chiedi("posizioni", {quali: casi.map(x => x[0])});
    try {
      await scheda(p, "Investimenti");
      for (const [, nome, re, dove] of casi) {
        await vedi(p, ".row", nome);
        await p.locator(".row", {has: p.getByText(nome, {exact: true})}).click(); await foglio(p, nome);
        assert.match(await testo(p, FOGLIO), /Come cercarlo[\s\S]*soldi sono finti/); assert.match(await testo(p, FOGLIO), re);
        const a = p.locator(FOGLIO + " a.out");
        assert.equal(await a.count(), dove ? 1 : 0, nome);
        if (dove) assert.deepEqual([await a.getAttribute("href"), await a.getAttribute("rel")], [dove, "noopener noreferrer"]);
        await chiudi(p);
      }
      assert.deepEqual([p.errori, p.fuori], [[], []]);
    } finally { await chiedi("posizioni"); await vedi(p, ".row", "Bitcoin (BTC)") }
  },
  async fermo(b) {
    const p = await collegato(b);
    await chiedi("desk", {acceso: false, tace_da: 27 * 60});
    await vedi(p, ".state", /Non risponde da 27 min/);
    await vedi(p, ".notice", /non dà segni di vita[\s\S]*le protezioni non possono agire/);
    await sql("update trading_desk.desk set bye = true");
    await vedi(p, ".state", /Spento/);
    assert.equal(await p.locator(".notice", {hasText: "segni di vita"}).count(), 0, "spento apposta non è un allarme");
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
    await p.click("button.halt");
    await foglio(p, /Ferma tutto/);
    assert.match(await testo(p, FOGLIO), /Il desk non risponde[\s\S]*appena torna/);
    await trascina(p);
    await vedi(p, FOGLIO, /Comando inviato[\s\S]*lo eseguirà appena torna/);
    assert.equal(await comandi(), "1");
    await premi(p, "Ritira il comando");
    await vedi(p, ".toast", /Comando ritirato/);
    assert.equal(await comandi(), "0");
    await chiedi("desk", {acceso: true});
    await vedi(p, ".state", /In funzione/);
    assert.equal(await chiedi("blocco"), null);
  },
  async ferma_senza_rete(b) {                             // in un'emergenza il comando non si arrende
    const p = await collegato(b);
    await p.click("button.halt");
    await foglio(p, /Ferma tutto/);
    await p.route(ponte + "/**", r => r.abort());
    await trascina(p);
    await vedi(p, FOGLIO, /Non c'è collegamento[\s\S]*Riprovo da solo/);
    assert.equal(await comandi(), "0");
    await premi(p, "Annulla il blocco");                    // si può cambiare idea
    await vedi(p, ".slide");
    await trascina(p);
    await vedi(p, FOGLIO, /Riprovo da solo/);
    await p.reload();                                     // iOS chiude l'app in sottofondo quando vuole: riaperta, continua da dove era
    await vedi(p, FOGLIO, /Sto fermando il desk[\s\S]*Riprovo da solo/);
    await chiedi("desk", {acceso: false});
    await p.unroute(ponte + "/**");
    await vedi(p, FOGLIO + " .steps [data-state=ok]", /Comando inviato/);
    assert.equal(await comandi(), "1");
    await premi(p, "Ritira il comando");
    await vedi(p, ".toast", /ritirato/);
    let apri; const muro = new Promise(ok => { apri = ok });          // annullato mentre la richiesta è già in viaggio: arriva, e l'app la ritira
    await p.route(ponte + "/**", async r => { const x = await r.fetch(); await muro; await r.fulfill({response: x}).catch(() => 0) });
    await trascina(p);
    for (let i = 0; i < 60 && await comandi() !== "1"; i++) await p.waitForTimeout(100);
    assert.equal(await comandi(), "1");
    await premi(p, "Annulla il blocco");
    apri(); await p.unroute(ponte + "/**");
    for (let i = 0; i < 60 && await comandi() !== "0"; i++) await p.waitForTimeout(100);
    assert.equal(await comandi(), "0");
    await chiedi("desk", {acceso: true});
  },
  async ferma(b) {                                        // per ultima: lascia il desk bloccato
    const p = await collegato(b), kill = {code: "MANUAL", detail: "dal telefono (iPhone)", ts: Date.now() / 1000};
    await p.click("button.halt");
    await foglio(p, /Ferma tutto/);
    const r = await p.locator(".slide").boundingBox();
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
    await vedi(p, FOGLIO + " .steps [data-state=ok]", /Ricevuto dal desk/);
    assert.match(await chiedi("blocco"), /^dal telefono \(/);
    await chiedi("nodo", {kill});
    await vedi(p, FOGLIO, /ne restano 3/);
    await chiedi("nodo", {kill, positions: []});
    await vedi(p, TITOLO, /Tutto chiuso/);
    assert.match(await testo(p, FOGLIO), /desk rearm/);
    await chiudi(p);
    await vedi(p, ".state", /Bloccato/);
    await vedi(p, ".notice.crit", /Il desk è bloccato[\s\S]*Tutto è stato chiuso/);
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
