// La dashboard in un browser vero. Lo lancia tests/test_page.py: node page.cjs <indirizzo> <cartella dei dati finti>
// Stampa una riga per prova: {"nome": ..., "errore": null | "..."}
const {chromium} = require("playwright"), fs = require("fs"), path = require("path"), assert = require("assert/strict");
const [url, dir] = process.argv.slice(2), KILL = path.join(dir, "KILL");

const vedi = (p, id, re) => p.locator("#" + id).filter({hasText: re}).waitFor({timeout: 12000});
const testo = (p, id) => p.locator("#" + id).innerText();
async function apri(b, opt) { const p = await b.newPage(opt); await p.goto(url); await vedi(p, "ks", /armato/); return p }
async function ferma(p) { p.on("dialog", d => d.accept()); await p.click("#kill") }

const prove = {
  async pulita(b) {                                       // nessun errore, nessuna richiesta fuori dalla macchina
    const p = await b.newPage(), errori = [], fuori = [];
    p.on("console", m => ["error", "warning"].includes(m.type()) && errori.push(m.text()));
    p.on("pageerror", e => errori.push(String(e)));
    p.on("request", r => r.url().startsWith(url) || r.url().startsWith("data:") || fuori.push(r.url()));
    await p.goto(url);
    await vedi(p, "ks", /armato/);
    await vedi(p, "nodes", /Hyperliquid: in funzione/);
    await p.waitForTimeout(2500);                         // almeno un aggiornamento
    assert.deepEqual({errori, fuori}, {errori: [], fuori: []});
    assert.equal(await p.locator("link[rel=icon]").count(), 1, "senza icona dichiarata il browser chiede /favicon.ico e trova un errore");
    assert.equal(await p.locator("#msg").isVisible(), false);
  },
  async ostile(b) {                                       // i nomi dei mercati li scrivono gli altri: sono testo, mai codice
    const p = await apri(b);
    assert.match(await testo(p, "pos"), /<img src=x/);
    assert.match(await testo(p, "log"), /<script>/);
    assert.match(await testo(p, "pos"), /Bitcoin \(BTC\)/);      // accanto, il nome da cercare
    const infilato = await p.evaluate(() => { const s = document.createElement("script"); s.textContent = "window.bucato=1"; document.body.append(s); return window.bucato });
    assert.equal(infilato, undefined, "uno script infilato nella pagina non deve partire");
  },
  async stretta(b) {
    const p = await apri(b, {viewport: {width: 390, height: 844}});
    const [w, c] = await p.evaluate(() => [document.documentElement.scrollWidth, innerWidth]);
    assert.ok(w <= c, `la pagina è larga ${w} su uno schermo di ${c}`);
  },
  async annullato(b) {
    const p = await apri(b), inviate = [];
    p.on("request", r => r.method() == "POST" && inviate.push(r.url()));
    p.on("dialog", d => d.dismiss());
    await p.click("#kill");
    await p.waitForTimeout(500);
    assert.deepEqual(inviate, []);
    assert.ok(!fs.existsSync(KILL));
  },
  async rifiutato(b) {
    const p = await apri(b);
    await p.route("**/api/kill", r => r.fulfill({status: 500}));
    await ferma(p);
    await vedi(p, "msg", /non confermato[\s\S]*errore 500[\s\S]*desk kill/i);
    await p.waitForTimeout(2500);                         // un aggiornamento riuscito non deve cancellare l'allarme
    assert.match(await testo(p, "msg"), /non confermato/i);
    assert.ok(await p.locator("#kill").isEnabled(), "si deve poter riprovare");
  },
  async perso(b) {
    const p = await apri(b);
    await p.route("**/api/kill", r => r.abort());
    await ferma(p);
    await vedi(p, "msg", /non confermato[\s\S]*desk kill/i);
  },
  async muto(b) {                                         // il server accetta la connessione e poi tace
    const p = await apri(b);
    await p.route("**/api/kill", () => {});
    await ferma(p);
    await vedi(p, "msg", /non confermato[\s\S]*nessuna risposta/i);
  },
  async scollegata(b) {                                   // numeri vecchi e luci verdi sarebbero una bugia
    const p = await apri(b);
    await p.route("**/api/state", r => r.abort());
    await vedi(p, "msg", /non si aggiorna[\s\S]*desk kill/i);
    assert.doesNotMatch(await testo(p, "ks"), /armato/);
    assert.equal(await p.locator("header .dot.ok").count(), 0);
    await p.unroute("**/api/state");
    await vedi(p, "ks", /armato/);
    assert.equal(await p.locator("#msg").isVisible(), false);
  },
};

async function accettato(b) {                             // per ultima: lascia il blocco richiesto
  const p = await apri(b), f = path.join(dir, "state/status-hl.json"), s = JSON.parse(fs.readFileSync(f));
  const nodo = k => { fs.writeFileSync(f + ".tmp", JSON.stringify({...s, kill: {code: "MANUAL", detail: "pulsante della dashboard", ts: Date.now() / 1000}, ...k})); fs.renameSync(f + ".tmp", f) };
  await ferma(p);
  await vedi(p, "msg", /richiesto alle[\s\S]*non l'hanno ancora confermato/i);
  assert.match(fs.readFileSync(KILL, "utf8"), /dashboard/);
  nodo({});
  await vedi(p, "msg", /bloccato[\s\S]*ancora aperte: 2/i);
  nodo({positions: []});
  await vedi(p, "msg", /tutte le posizioni sono chiuse/i);
  assert.match(await testo(p, "ks"), /scattato/);
}

(async () => {
  const b = await chromium.launch();
  const una = async (nome, f) => { let errore = null; try { await f(b) } catch (e) { errore = String(e.message || e).slice(0, 900) } console.log(JSON.stringify({nome, errore})) };
  await Promise.all(Object.entries(prove).map(([n, f]) => una(n, f)));
  await una("accettato", accettato);
  await b.close();
})();
