// L'app del desk. Prende dal ponte dati cifrati, li apre qui e li mostra. L'unico comando che può dare al desk è fermarsi.
// Tutto ciò che arriva da fuori diventa testo, mai HTML: vedi h().

const $ = s => document.querySelector(s);
const SVG = new Set(['svg', 'use', 'path', 'rect', 'defs', 'clipPath', 'linearGradient', 'stop']);
const SHORT = { c: 'class', do: 'data-do', a: 'data-a', k: 'data-k' };

/** Un elemento. Le stringhe fra i figli restano stringhe. */
function h(tag, p, ...kids) {
  const n = SVG.has(tag) ? document.createElementNS('http://www.w3.org/2000/svg', tag) : document.createElement(tag);
  for (const [k, v] of Object.entries(p || {})) {
    if (v == null || v === false) continue;
    if (k === 'css') for (const [a, b] of Object.entries(v)) n.style.setProperty(a, b);
    else if (k === 'checked' || k === 'disabled') n[k] = v;
    else n.setAttribute(SHORT[k] || k, v === true ? '' : v);
  }
  n.append(...kids.flat(9).filter(x => x != null && x !== false && x !== ''));
  return n;
}
const icon = (name, c = '') => h('svg', { c: 'i ' + c, 'aria-hidden': 'true' }, h('use', { href: '#i-' + name }));

/** Fa diventare `a` uguale a `b` toccando solo ciò che è cambiato: scorrimento, focus e animazioni restano dove sono. */
function morph(a, b) {
  if (a.nodeName !== b.nodeName) { a.replaceWith(b); return; }
  if (a.nodeType === 3) { if (a.data !== b.data) a.data = b.data; return; }
  for (const { name, value } of b.attributes) if (name !== 'style' && a.getAttribute(name) !== value) a.setAttribute(name, value);
  for (const { name } of [...a.attributes]) if (name !== 'style' && !b.hasAttribute(name)) a.removeAttribute(name);
  if (a.style.cssText !== b.style.cssText && a.className !== 'slide') a.style.cssText = b.style.cssText;      // il cursore del blocco lo muove il dito
  if (b.nodeName === 'INPUT') { if (a.type === 'checkbox') a.checked = b.checked; return; }
  children(a, [...b.childNodes]);
}
function children(a, want) {
  const known = new Map([...a.children].filter(c => c.dataset.k).map(c => [c.dataset.k, c]));
  let at = a.firstChild;
  for (const c of want) {
    const k = c.dataset?.k, m = k && known.get(k);
    if (m && m.nodeName === c.nodeName) {
      known.delete(k);
      if (m === at) at = at.nextSibling; else a.insertBefore(m, at);
      morph(m, c);
    } else if (!k && at && !at.dataset?.k && at.nodeName === c.nodeName) {
      const next = at.nextSibling; morph(at, c); at = next;
    } else a.insertBefore(c, at);
  }
  while (at) { const next = at.nextSibling; at.remove(); at = next; }
}

// ------------------------------------------------------------------ numeri e parole
const fix = (x, d = 0) => { const [a, b] = Math.abs(x).toFixed(d).split('.'); return a.replace(/\B(?=(\d{3})+$)/g, '.') + (b ? ',' + b : ''); };
const sign = (x, d, plus) => (+Math.abs(x).toFixed(d) === 0 ? '' : x < 0 ? '−' : plus ? '+' : '');
const usd = (x, d = 0, plus = false) => x == null ? '–' : sign(x, d, plus) + '$' + fix(x, d);
const num = (x, d = 0, plus = false) => x == null ? '–' : sign(x, d, plus) + fix(x, d);
const pct = (x, d = 2, plus = false) => x == null ? '–' : sign(x * 100, d, plus) + fix(x * 100, d) + '%';
const price = x => { const a = Math.abs(x); return fix(x, a >= 1000 ? 1 : a >= 10 ? 2 : a >= 1 ? 3 : a >= .01 ? 4 : 7); };
const tone = (x, d = 2) => (+Math.abs(x || 0).toFixed(d) === 0 ? 'dim' : x > 0 ? 'good' : 'bad');
const cap = s => s ? s[0].toUpperCase() + s.slice(1) : '';
const date = t => new Date(t * 1000);
const clock = t => date(t).toLocaleTimeString('it-IT', { hour: '2-digit', minute: '2-digit' });
const daynum = t => Math.floor((t - date(t).getTimezoneOffset() * 60) / 86400);
function day(t) {
  const d = daynum(now()) - daynum(t);
  return d === 0 ? 'Oggi' : d === 1 ? 'Ieri' : cap(date(t).toLocaleDateString('it-IT', d < 7 ? { weekday: 'long' } : { day: 'numeric', month: 'long' }));
}
const moment = t => (daynum(t) === daynum(now()) ? 'alle ' : day(t).toLowerCase() + ' alle ') + clock(t);
function span(s) {
  const m = Math.max(1, Math.round(s / 60)), o = Math.floor(m / 60), g = Math.floor(o / 24);
  return m < 60 ? `${m} min` : o < 24 ? `${o} h` + (m % 60 ? ` ${m % 60} min` : '') : `${g} giorn${g === 1 ? 'o' : 'i'}` + (o % 24 ? ` ${o % 24} h` : '');
}
/** `xyz:NVDA-USD-PERP.HYPERLIQUID` è NVDA. Di un mercato di previsione restano la domanda e il lato. */
function market(iid) {
  const cut = iid.lastIndexOf('.'), s = cut < 0 ? iid : iid.slice(0, cut);
  if (!iid.endsWith('.POLYMARKET')) return { name: s.split('-USD-PERP')[0].split(':').pop() };
  const [, q, side] = s.match(/^(.*?)(?::(YES|NO))?$/s);
  return { name: cap(q.replaceAll('-', ' ')), side: side === 'YES' ? 'Sì' : side === 'NO' ? 'No' : null, long: true };
}
const label = iid => { const m = market(iid); return m.name + (m.side ? ` (${m.side.toLowerCase()})` : ''); };

// ------------------------------------------------------------------ memoria del dispositivo
const LS = {
  get(k) { try { return JSON.parse(localStorage.getItem('desk.' + k)); } catch { return null; } },
  set(k, v) { try { if (v == null) localStorage.removeItem('desk.' + k); else localStorage.setItem('desk.' + k, JSON.stringify(v)); } catch { /* memoria piena o negata: si va avanti con quello che c'è */ } },
};
const keeps = (() => { LS.set('prova', 1); const ok = LS.get('prova') === 1; LS.set('prova', null); return ok; })();      // qualche browser non salva niente, e non lo dice
/** Una seconda copia del collegamento, in un altro cassetto. Se iOS riapre l'app con la memoria vuota, senza questa sembrerebbe un dispositivo mai visto. */
const spare = {
  async get() { try { return await (await (await caches.open('collegamento')).match('link')).json(); } catch { return null; } },
  async set(v) { try { if (v) await (await caches.open('collegamento')).put('link', new Response(JSON.stringify(v))); else await caches.delete('collegamento'); } catch { /* basta la prima */ } },
};
const UI = { range: '24', mode: 'totale', sort: 'valore', ...LS.get('ui') };
const keep = (k, v) => { UI[k] = v; LS.set('ui', UI); };
const S = { tab: 'oggi', only: null, scrub: null, strat: '', log: '', shown: 60, sheet: null, D: {}, V: {}, link: null, me: null, stop: null, phones: null, halt: null, skew: 0, fail: 0, start: null, prompt: null };
let K = LS.get('link'), cache = LS.get('docs') || {}, dataKey = null;
const now = () => Date.now() / 1000 + S.skew;

// ------------------------------------------------------------------ cifratura
const utf = new TextEncoder();
const unb64 = s => Uint8Array.from(atob(s.replaceAll('-', '+').replaceAll('_', '/')), c => c.charCodeAt(0));
const b64u = b => btoa(String.fromCharCode(...new Uint8Array(b))).replaceAll('+', '-').replaceAll('/', '_').replace(/=+$/, '');
async function derive(raw, what) {
  const k = await crypto.subtle.importKey('raw', raw, 'HKDF', false, ['deriveBits']);
  return new Uint8Array(await crypto.subtle.deriveBits({ name: 'HKDF', hash: 'SHA-256', salt: new Uint8Array(0), info: utf.encode('trading-desk ' + what) }, k, 256));
}
async function unbox(raw, name, s) {
  const b = unb64(s), k = raw instanceof CryptoKey ? raw : await crypto.subtle.importKey('raw', raw, 'AES-GCM', false, ['decrypt']);
  return crypto.subtle.decrypt({ name: 'AES-GCM', iv: b.subarray(0, 12), additionalData: utf.encode(name) }, k, b.subarray(12));
}
async function unseal(name, s) {
  dataKey ??= await crypto.subtle.importKey('raw', unb64(K.data), 'AES-GCM', false, ['decrypt']);
  return new Response(new Blob([await unbox(dataKey, name, s)]).stream().pipeThrough(new DecompressionStream('gzip'))).json();
}

// ------------------------------------------------------------------ il ponte
const why = e => navigator.onLine === false ? 'Sei senza rete' : e.status || e.name === 'AbortError' ? 'Il server non risponde' : 'Non c\'è collegamento';
class Refusal extends Error { constructor(status, code) { super(`risposta ${status}`); this.status = status; this.out = code === 'PT401'; } }      // `out`: il desk non conosce più questo dispositivo. Un 401 qualunque può venire dal server, e passa
const GONE = 'Lo ha chiesto il desk, o un altro dei tuoi dispositivi. Per tornare serve un invito nuovo.';
async function call(op, body = {}, k = K) {
  const stop = new AbortController(), t = setTimeout(() => stop.abort(), 12000);
  try {
    const r = await fetch(k.url + '/rest/v1/rpc/trading_desk', {
      method: 'POST', headers: { apikey: k.key, 'Content-Type': 'application/json' }, body: JSON.stringify({ op, token: k.token, body }),
      signal: stop.signal, cache: 'no-store', credentials: 'omit', referrerPolicy: 'no-referrer' });
    const j = await r.json().catch(() => null);
    if (!r.ok) throw new Refusal(r.status, j?.code);
    return j;
  } finally { clearTimeout(t); }
}
let turn = 0, acted = 0;
/** Una risposta partita prima dell'ultimo gesto non sa ancora cosa è stato scelto: non deve riportare indietro interruttori e comandi. */
function ask(op, body) {
  const n = ++turn;
  if (op !== 'view') acted = n;
  return call(op, { have: S.V, ...body }).then(v => take(v, n));
}
let first = true;
async function take(v, n = ++turn) {
  S.skew = v.now - Date.now() / 1000;
  S.link = { beat: v.beat, bye: v.bye, told: v.told, push: v.push };
  if (n >= acted) { S.me = v.me; S.stop = v.stop; }
  S.phones = v.phones || S.phones; S.fail = 0; S.got = Date.now();
  let fresh = false;
  for (const [n, [ver, body]] of Object.entries(v.docs)) {
    try { S.D[n] = await unseal(n, body); fresh = true; S.locked = false; } catch { S.locked = true; }
    S.V[n] = ver; cache[n] = [ver, body];
  }
  if (fresh) LS.set('docs', cache);
  if (S.halt && S.stop) S.halt.sent = true;
  if (S.halt?.sent && (S.stop?.taken || S.D.ora?.kill)) S.halt = null;      // da qui in poi lo raccontano il ponte e il desk
  render();
  if (first) { first = false; checkPush().catch(() => 0); }
}

let timer, busy = false;
async function beat() {
  clearTimeout(timer);
  if (document.hidden || !K) return;
  if (!busy) {
    busy = true;
    try { await ask('view', S.sheet?.name === 'avvisi' ? { phones: true } : {}); } catch (e) {
      if (e.out) { leave(GONE); return; }
      S.fail ||= Date.now(); S.why = why(e); render();
    } finally { busy = false; }
  }
  timer = setTimeout(beat, 3000);
}

function leave(why) {
  K = null; dataKey = null; cache = {}; clearTimeout(timer);
  for (const k of ['link', 'docs', 'sub', 'read', 'halt']) LS.set(k, null);
  spare.set(null);
  Object.assign(S, { D: {}, V: {}, link: null, me: null, stop: null, halt: null, fail: 0, start: { title: 'Dispositivo scollegato', why } });
  close(); render(); navigator.clearAppBadge?.().catch(() => 0);
}

// ------------------------------------------------------------------ abbinamento
const UA = navigator.userAgent;
const iPhone = /iPhone|iPod/.test(UA), iPad = /iPad/.test(UA) || /Macintosh/.test(UA) && navigator.maxTouchPoints > 1;
const installed = navigator.standalone === true || matchMedia('(display-mode: standalone)').matches;
const tab = (iPhone || iPad) && !installed;                  // una scheda di Safari: l'icona sulla schermata Home avrà una memoria tutta sua, e dovrà collegarsi da sé
const clean = () => { if (!tab) history.replaceState(null, '', location.pathname); };      // il codice non resta nell'indirizzo, tranne dove serve all'icona che si aggiungerà
const TICKETS = 5;                                           // per quanti dispositivi vale un invito: come in desk/monitor/phone.py
if ('onbeforeinstallprompt' in window) {                     // Chrome e simili: la installano loro, e lì dentro si ritrova già collegata
  $('link[rel=manifest]').href = 'manifest-altri.webmanifest';
  addEventListener('beforeinstallprompt', e => { e.preventDefault(); S.prompt = e; if (K) render(); });
}
const device = () => iPhone ? 'iPhone' : iPad ? 'iPad' : /Android/.test(UA) ? 'Android' : /Macintosh/.test(UA) ? 'Mac' : /Windows/.test(UA) ? 'PC Windows' : 'Computer';

function invite(text) {
  try {
    const c = (new URL(text.trim()).searchParams.get('c') || '').split('.'), where = c.shift(), code = c.pop(), key = c.join('.');
    const url = /^[a-z0-9]{8,40}$/.test(where) ? `https://${where}.supabase.co` : where[0] === '~' ? atob(where.slice(1).replaceAll('-', '+').replaceAll('_', '/')) : null;
    return url && key && code && unb64(code).length === 16 ? { url, key, code } : null;
  } catch { return null; }
}
async function pair(inv) {
  S.start = { busy: true }; render();
  try {
    // Il gettone si inventa qui e si ricorda prima di chiedere: se la risposta si perde, riprovare dà la stessa risposta.
    const old = LS.get('try'), raw = unb64(inv.code);
    const t = old?.code === inv.code ? old : { ...inv, token: b64u(crypto.getRandomValues(new Uint8Array(32))) };
    LS.set('try', t);
    let r;
    for (let n = 0; !r; n++) {                                 // il primo biglietto che nessuno ha ancora usato
      try { r = await call('pair', { code: b64u(await derive(raw, 'codice' + (n ? ' ' + n : ''))), name: device() }, t); } catch (e) { if (e.status !== 410 || n === TICKETS - 1) throw e; }
    }
    K = { url: t.url, key: t.key, token: t.token, data: b64u(await unbox(await derive(raw, 'busta'), 'chiave', r.box)) };
    LS.set('link', K); LS.set('try', null); LS.set('docs', null); cache = {}; S.start = null;
    await spare.set(K); clean();
    await take(r.view); beat();
  } catch (e) {
    S.start = e.status === 410 ? { title: 'Questo invito non vale più', why: 'È scaduto, oppure ha già fatto entrare cinque dispositivi. Te ne serve uno nuovo.' }
      : e.status === 409 ? { title: 'Troppi dispositivi', why: 'Il desk ne accetta dieci. Scollegane uno da un altro dispositivo e riprova.', retry: inv }
        : { title: 'Non riesco a collegarmi', why: `${why(e)}. L'invito resta buono: riprova fra poco.`, retry: inv };
    render();
  }
}

// ------------------------------------------------------------------ notifiche
const canPush = 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window;
const pushing = () => !!S.me?.on && canPush && Notification.permission === 'granted';
async function pushOn() {
  if (!canPush) return toast(iPhone || iPad ? 'Le notifiche funzionano solo dall\'app sulla schermata Home' : 'Questo browser non riceve notifiche');
  if (await Notification.requestPermission() !== 'granted') { S.denied = true; render(); return; }
  try { await subscribe(); toast('Notifiche attive'); } catch { toast('Il servizio di notifiche non risponde. Riprova fra poco'); }
}
const ready = () => Promise.race([navigator.serviceWorker.ready, new Promise((_, no) => setTimeout(no, 8000, new Error('service worker assente')))]);
const ours = sub => !sub.options?.applicationServerKey || b64u(sub.options.applicationServerKey) === S.link.push;      // l'iscrizione vale solo per la chiave con cui è stata fatta
async function subscribe() {
  const reg = await ready();
  let sub = await reg.pushManager.getSubscription();
  if (sub && !ours(sub)) { await sub.unsubscribe(); sub = null; }
  sub ??= await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: unb64(S.link.push) });
  await ask('device', { sub: sub.toJSON() });
  LS.set('sub', sub.endpoint);
}
/** Il sistema può cambiare indirizzo alle notifiche senza dirlo: a ogni apertura si controlla che il desk abbia quello giusto. */
async function checkPush() {
  const had = LS.get('sub');
  if (!canPush || !S.link?.push || Notification.permission !== 'granted' || !S.me?.on && !had) return;
  const sub = await (await ready()).pushManager.getSubscription();
  if (sub && !S.me.on) await sub.unsubscribe();               // il desk l'ha tolta perché non riceveva più
  if (!S.me.on || !sub || sub.endpoint !== had || !ours(sub)) await subscribe();
}
const NATIVE = 'switch' in HTMLInputElement.prototype;       // Safari ha l'interruttore vero dell'iPhone, vibrazione compresa
const unread = () => (S.D.avvisi || []).filter(([t, lv]) => lv !== 'INFO' && t > (LS.get('read') || 0)).length;

// ------------------------------------------------------------------ come sta il desk
function health() {
  const o = S.D.ora, L = S.link, t = now();
  if (S.fail && Date.now() - S.fail > 5000) return { c: '', t: S.why + (o ? ` · dati delle ${clock(o.ts)}` : ''), old: true };
  if (!L || !o || Date.now() - S.got > 30000) return { c: '', t: 'Mi collego…', wait: true };      // anche al risveglio: quello che so è vecchio per colpa mia, non del desk
  const quiet = t - (L.beat || 0) > 45;
  if (o.kill) return { c: 'crit', t: 'Bloccato' + (quiet ? `, e spento ${moment(L.beat)}` : ''), old: quiet };
  if (L.bye) return { c: '', t: `Spento ${moment(L.beat)}`, old: true };
  if (quiet) return { c: 'warn', t: `Non risponde da ${span(t - L.beat)}`, old: true, silent: true };
  if (t - o.ts > 150) return { c: 'warn', t: `Dati fermi ${moment(o.ts)}`, old: true };
  const n = o.nodes.find(x => x.age > 15 || x.blind);
  if (n) return { c: 'warn', t: `${cap(n.name)} ${n.blind ? 'senza prezzi' : 'fermo'} da ${span(n.blind || n.age)}` };
  return { c: 'good', t: 'In funzione', live: true };
}

// ------------------------------------------------------------------ pezzi
const N = () => S.D.nomi || { strategies: {}, stages: {}, kinds: {}, agents: {}, verdicts: {}, factory: [], topics: {}, services: {}, limits: {} };
const strat = s => N().strategies[s] || cap(s || 'desk');
const hue = s => { const i = Object.keys(N().strategies).indexOf(s); return i < 0 ? 'var(--ink3)' : `var(--s${i % 8 + 1})`; };
const tag = t => h('span', { c: 'tag' }, t);
const paper = () => (S.D.ora?.nodes || []).every(n => n.mode === 'paper');      // lo dice il desk: se un giorno non fosse più vero, qui si deve vedere
const note = (c, i, title, text, ...acts) => h('section', { c: 'note card ' + c }, icon(i), h('div', { c: 'main' }, h('b', null, title), text && h('p', null, text), acts.length > 0 && h('div', { c: 'acts' }, acts)));
const sect = (title, side, ...x) => h('section', { c: 'sect' }, h('header', null, h('h2', null, title), side), x);
const more = (t, d, a) => h('button', { c: 'more', do: d, a }, t);
const fact = (l, v, c = '', wide = false) => v == null || v === '' ? null : h('div', { c: wide ? 'wide' : '' }, h('span', null, l), h('b', { c }, v));
const facts = (...x) => h('div', { c: 'facts' }, x);
const bar = (v, c) => h('div', { c: 'gauge', 'aria-hidden': 'true' }, h('i', { css: { '--v': Math.min(1, v || 0), ...(c && { '--c': c }) } }));
const seg = (d, list, cur, name) => h('div', { c: 'seg', role: 'group', 'aria-label': name }, list.map(([v, t]) => h('button', { do: d, a: v, 'aria-pressed': String(v === cur) }, t)));
const chip = (d, v, on, ...x) => h('button', { c: 'chip', do: d, a: v, k: d + v, 'aria-pressed': String(on) }, x);
const key = s => h('i', { c: 'key', css: { '--c': hue(s) } });
const spot = s => h('i', { c: 'key spot', css: { '--c': hue(s) } });

/** Una linea nel tempo. Si disegna larga mille e il browser la tira alla larghezza vera; ciò che non deve deformarsi sta fuori dall'SVG. */
function plot(id, t, lines, { base = null, area = false, fmt = usd, live = false } = {}) {
  let top = null, low = null;                                 // [valore, ora] dei due estremi
  for (const l of lines) if (!l.away) l.v.forEach((v, j) => { if (v == null) return; if (!top || v > top[0]) top = [v, t[j]]; if (!low || v < low[0]) low = [v, t[j]]; });
  if (t.length < 2 || !top) return h('div', { c: 'plot none' }, 'Il grafico comincia fra qualche minuto');
  const all = lines.flatMap(l => l.v).filter(v => v != null).concat(base ?? []), lo = Math.min(...all), hi = Math.max(...all);
  const pad = (hi - lo || Math.abs(hi) * .001 || 1) * .05, a = t[0], w = t.at(-1) - a || 1;
  const X = x => (x - a) / w * 1000, Y = v => 200 - (v - lo + pad) / (hi - lo + 2 * pad) * 200, P = (i, v) => `${X(t[i]).toFixed(1)} ${Y(v).toFixed(2)}`;
  const gap = Math.max(300, 3 * w / t.length), i = S.scrub?.id === id ? Math.min(S.scrub.i, t.length - 1) : null, at = i ?? t.length - 1;
  const paths = lines.map(l => {
    const runs = [], holes = []; let run = [];
    l.v.forEach((v, j) => {
      if (v == null) return;
      if (run.length && t[j] - t[run.at(-1)] > gap) { holes.push(`M${P(run.at(-1), l.v[run.at(-1)])}L${P(j, v)}`); runs.push(run); run = []; }
      run.push(j);
    });
    runs.push(run);
    const line = r => r.map(j => P(j, l.v[j])).join('L'), d = runs.filter(r => r.length).map(r => 'M' + line(r) + (r.length === 1 ? 'h.1' : '')).join('');
    const fill = area && runs.filter(r => r.length > 1).map(r => `M${X(t[r[0]]).toFixed(1)} ${Y(base).toFixed(2)}L${line(r)}L${X(t[r.at(-1)]).toFixed(1)} ${Y(base).toFixed(2)}Z`).join('');
    return [fill && ['up', 'down'].map(k => h('path', { d: fill, 'clip-path': `url(#${id}-${k}-c)`, css: { fill: `url(#${id}-${k})` } })),
      holes.length > 0 && h('path', { c: 'hole' + (l.away ? ' away' : ''), d: holes.join('') }), h('path', { c: 'line' + (l.away ? ' away' : ''), d, css: l.c ? { '--c': l.c } : {} })];
  });
  const y0 = base == null ? 0 : Y(base), left = x => `${(X(x) / 10).toFixed(2)}%`, near = (x, r) => ({ left: `clamp(${r}px, ${left(x)}, calc(100% - ${r}px))` });
  const side = (k, y, far) => [h('clipPath', { id: `${id}-${k}-c` }, h('rect', { y: Math.min(y, y0), width: 1000, height: Math.abs(y - y0) })),
    h('linearGradient', { id: `${id}-${k}`, gradientUnits: 'userSpaceOnUse', x1: 0, x2: 0, y1: far, y2: y0 }, h('stop', { c: k }), h('stop', { offset: 1, c: k + ' end' }))];
  return h('div', { c: 'plot', 'data-plot': id, role: 'img', 'aria-label': `Grafico da ${moment(a)} a ${moment(t.at(-1))}: minimo ${fmt(low[0])}, massimo ${fmt(top[0])}` },
    h('svg', { viewBox: '0 0 1000 200', preserveAspectRatio: 'none', 'aria-hidden': 'true' },
      area && h('defs', null, side('up', -20, Y(hi)), side('down', 220, Y(lo))), base != null && h('path', { c: 'base', d: `M0 ${y0.toFixed(2)}H1000` }), paths),
    i == null ? [h('span', { c: 'hi', css: near(top[1], 26) }, fmt(top[0])), h('span', { c: 'lo', css: near(low[1], 26) }, fmt(low[0]))]
      : [h('i', { c: 'hair', css: { left: left(t[at]) } }), h('span', { c: 'when', css: near(t[at], w > 80000 ? 60 : 24) }, w > 80000 ? `${day(t[at])}, ${clock(t[at])}` : clock(t[at]))],
    lines.map(l => !l.away && l.v[at] != null && (i != null || lines.length === 1) && h('i', { c: 'tip' + (live && i == null ? ' live' : ''), css: { left: left(t[at]), top: `${(Y(l.v[at]) / 2).toFixed(2)}%`, ...(l.c && { '--c': l.c }) } })));
}
/** I punti di un intervallo, con in coda il valore di adesso. */
function series(r) {
  const g = S.D.grafico?.[r], o = S.D.ora;
  if (!g) return null;
  const t = g.t.map(x => x + g.t0), e = [...g.e], s = Object.fromEntries(Object.entries(g.s).map(([k, v]) => [k, [...v]]));
  if (o && o.ts > t.at(-1) + 1) {
    t.push(o.ts); e.push(o.equity);
    for (const k in s) s[k].push(o.strategies.find(x => x.name === k)?.pnl + (k === 'poly_lp' ? o.rewards?.accrued_ok || 0 : 0) || s[k].at(-1));
  }
  return { t, e, s };
}
function spark(name) {
  const v = series('24')?.s[name];
  if (!v || v.length < 3) return h('svg', { c: 'spark' });
  const lo = Math.min(...v), w = Math.max(...v) - lo;
  return h('svg', { c: 'spark', viewBox: '0 0 64 30', css: { '--c': hue(name) }, 'aria-hidden': 'true' }, h('path', { d: 'M' + v.map((y, i) => `${(i / (v.length - 1) * 64).toFixed(1)} ${(w ? 27 - (y - lo) / w * 24 : 15).toFixed(1)}`).join('L') }));
}

const LOOK = { operazioni: 'swap', quotazioni: 'quote', routine: 'quote', rischio: 'shield', segnali: 'wave', mercati: 'globe', sistema: 'cog' };
/** Titolo, riga sotto e valore a destra di una decisione. */
function telling(e) {
  const iid = e.instrument, where = iid && iid !== '?' ? label(e.node === 'poly' && !iid.endsWith('.POLYMARKET') ? iid + '.POLYMARKET' : iid) : '', kind = cap(N().kinds[e.kind] || e.kind.replaceAll('_', ' ')), who = e.strategy && e.strategy !== '?' ? strat(e.strategy) : '';
  if (e.kind === 'fill' && e.px) return { b: `${e.side > 0 ? 'Comprato' : 'Venduto'} ${where}`, s: `${usd(e.qty * e.px)} a ${price(e.px)}${e.n > 1 ? ` in ${e.n} volte` : ''} · ${who}` };
  if (e.kind === 'order' && e.px) return { b: `${e.side > 0 ? 'Vuole comprare' : 'Vuole vendere'} ${where}`, s: cap(e.reason) };
  if (e.kind === 'episode') return { b: `Chiusa ${where}`, s: `${who}${e.bps == null ? '' : ` · ${num(e.bps, 1, true)} punti base`}`, v: e.net };
  if (e.kind === 'allocator') return { b: `${who}: ${(N().stages[e.new] || e.new || 'taglia').toLowerCase()}`, s: cap(e.reason) };
  if (e.kind === 'KILL') return { b: 'Kill-switch', s: cap(e.reason) };
  return where ? { b: `${kind} · ${where}`, s: [who, e.reason].filter(Boolean).join(' · ') } : { b: who || kind, s: who ? `${kind}: ${e.reason || ''}` : cap(e.reason) };
}
/** Il registro, dal più recente. Un ordine riempito a pezzi è una riga sola, con quantità e commissioni sommate e il prezzo medio. */
function journal(keep = () => true) {
  const out = [];
  for (const e of S.D.registro || []) {
    if (!keep(e)) continue;
    const id = `${e.ts}|${e.kind}|${e.instrument || ''}|${e.side || ''}`, g = out.at(-1);
    if (e.kind === 'fill' && g?.kind === 'fill' && g.instrument === e.instrument && g.side === e.side && g.strategy === e.strategy && g.from - e.ts < 120) {
      Object.assign(g, { id, from: e.ts, n: g.n + 1, px: (g.px * g.qty + e.px * e.qty) / (g.qty + e.qty || 1), qty: g.qty + e.qty, fee: (g.fee || 0) + (e.fee || 0) });      // la riga prende il nome dal pezzo più vecchio: non cambia quando ne arrivano altri
    } else out.push({ ...e, id, from: e.ts, n: 1 });
  }
  return out;
}
const told = e => e.g !== 'routine';                          // le quotazioni passive sono migliaia: si vedono solo nel loro gruppo
function decision(e) {
  const x = telling(e), loud = ['KILL', 'error', 'strategy_stop'].includes(e.kind) ? 'crit' : e.g === 'rischio' ? 'warn' : '';
  const look = e.kind === 'allocator' ? 'size' : (e.kind === 'fill' || e.kind === 'order') && e.side ? (e.side > 0 ? 'buy' : 'sell') : LOOK[e.g] || 'cog';
  return h('button', { c: 'row', do: 'sheet', a: 'evento:' + e.id, k: e.id }, h('span', { c: 'badge ' + loud }, icon(look)),
    h('span', { c: 'main why' }, h('b', null, x.b), h('span', null, x.s)), h('span', { c: 'end' }, x.v != null && h('b', { c: tone(x.v) }, usd(x.v, 2, true)), h('span', null, clock(e.ts))));
}
const list = (rows, empty, c = '') => rows.length ? h('div', { c: 'card ' + c }, rows) : h('div', { c: 'card none' }, empty);

// ------------------------------------------------------------------ pagine
function top() {
  const s = health(), n = unread();
  return h('div', { c: 'top' }, h('div', { c: 'state', role: 'status' }, h('i', { c: `dot ${s.c}${s.live ? ' live' : ''}` }), h('span', null, s.t), paper() ? tag('Simulato') : h('span', { c: 'tag bad' }, 'Soldi veri')),
    h('button', { c: 'bell', do: 'sheet', a: 'avvisi', 'aria-label': n ? `Avvisi, ${n} da leggere` : 'Avvisi e notifiche' }, icon('bell'), n > 0 && h('b', { 'aria-hidden': 'true' }, n > 9 ? '9+' : n)));
}
/** Quello che va detto prima di tutto il resto. */
function urgent() {
  const o = S.D.ora, s = health();
  return [
    o?.kill && note('crit', 'warn', 'Il desk è bloccato', `${cap(o.kill.detail || o.kill.code)}. ${o.positions.length ? `Restano ${o.positions.length} posizioni da chiudere.` : 'Tutte le posizioni sono chiuse.'}`, h('button', { c: 'btn', do: 'sheet', a: 'stop' }, 'Dettagli')),
    s.silent && note('warn', 'warn', 'Il desk non dà segni di vita', `Ultimo contatto ${moment(S.link.beat)}. Finché non riparte, stop e kill-switch non possono agire. I numeri qui sotto sono di allora.`),
    S.locked && note('warn', 'warn', 'Non riesco ad aprire i dati', 'Il desk ha cambiato chiave: scollega questo dispositivo e usa un invito nuovo.', h('button', { c: 'btn', do: 'forget' }, 'Scollega')),
    S.me && !S.me.on && canPush && !LS.get('later') && Notification.permission !== 'denied' && note('', 'bell', 'Vuoi le notifiche?', 'Blocchi, operazioni, desk irraggiungibile e il rapporto della notte. Scegli tu quali.',
      h('button', { c: 'btn main', do: 'push' }, 'Attiva'), h('button', { c: 'btn', do: 'later' }, 'Non ora')),
  ];
}
const wide = matchMedia('(min-width: 900px)');
const page = (name, a, b, order) => h('div', { c: 'page' + (wide.matches ? ' wide' : ''), k: name }, top(), name !== 'oggi' && h('h1', { c: 'title' }, cap(name)), urgent(), wide.matches ? [h('div', { k: 'a' }, a), h('div', { k: 'b' }, b)] : order || [a, b]);

let hero = '';
function digits(s) {
  const was = hero, still = S.scrub != null; hero = s;
  const [a, b] = s.split(',');
  const roll = (t, from) => [...t].map((ch, i) => { const p = from - i; return h('i', { k: still ? `p${p}` : `p${p}:${ch}`, c: !still && was && was[was.length - p] !== ch ? 'new' : '' }, ch); });
  return [roll(a, s.length), h('small', null, roll(',' + b, b.length + 1))];
}

function oggi() {
  const o = S.D.ora;
  if (!o) return h('div', { c: 'page', k: 'oggi' }, top(), urgent(), h('div', { c: 'hero' }, h('h1', { c: 'faint' }, '$–')));
  const g = series(UI.range), day0 = o.equity - o.day_pnl, per = UI.mode === 'strategie' && g && Object.keys(g.s).length > 0;
  const i = S.scrub?.id === 'capitale' && g ? Math.min(S.scrub.i, g.t.length - 1) : null, shown = i == null ? o.equity : g.e[i], from = g?.e[0];
  const live = health().live;
  const chart = !g ? plot('capitale', [], []) : per
    ? plot('capitale', g.t, Object.entries(g.s).map(([k, v]) => ({ c: hue(k), v: v.map(x => x == null ? null : x - (v[0] ?? 0)), away: S.only && S.only !== k })), { base: 0, fmt: v => usd(v, 0, true), live })
    : plot('capitale', g.t, [{ v: g.e }], { base: from, area: true, live });
  const names = { 1: 'un\'ora fa', 6: 'sei ore fa', 24: 'ieri a quest\'ora', 168: 'una settimana fa' };
  const top5 = journal(e => ['operazioni', 'rischio', 'segnali'].includes(e.g)).slice(0, 5);
  const A = [
    h('section', { c: 'hero' }, h('h1', { 'aria-label': `Capitale ${usd(shown, 2)}` }, digits(usd(shown, 2))),
      h('div', { c: 'delta' }, i == null
        ? [h('span', { c: tone(o.day_pnl) }, `${usd(o.day_pnl, 2, true)} (${pct(o.day_pnl / (day0 || 1), 2, true)}) oggi`), h('span', null, `${usd(o.equity - o.capital, 2, true)} dall'inizio`)]
        : [h('span', { c: tone(shown - from) }, `${usd(shown - from, 2, true)} (${pct((shown - from) / (from || 1), 2, true)})`), h('span', null, `rispetto a ${names[UI.range]}`)]),
      chart,
      h('div', { c: 'bar2' }, seg('range', [['1', '1h'], ['6', '6h'], ['24', '24h'], ['168', '7g']], UI.range, 'Intervallo'),
        h('div', { c: 'seg' }, h('button', { do: 'mode', 'aria-pressed': String(per) }, 'Per strategia'), h('button', { do: 'sheet', a: 'tabella', 'aria-label': 'Vedi i numeri in tabella' }, icon('table')))),
      per && h('div', { c: 'legend' }, Object.entries(g.s).map(([k, v]) => { const d = (v[i ?? v.length - 1] ?? 0) - (v[0] ?? 0); return h('button', { c: S.only && S.only !== k ? 'off' : '', do: 'only', a: k, k, 'aria-pressed': String(S.only === k) }, spot(k), h('span', { c: 'main' }, h('b', null, strat(k)), h('span', { c: tone(d) }, usd(d, 2, true)))); }))),
  ];
  const D = sect('Ultime decisioni', more('Vedi tutte', 'tab', 'registro'), list(top5.map(decision), 'Ancora nessuna decisione'));
  const L = sect('Limiti di rischio', null, h('div', { c: 'tiles' }, o.limits.map(([l, v, m, u]) => {
    const r = v / m, c = r > .75 ? 'var(--dot-bad)' : r > .5 ? 'var(--dot-warn)' : null;
    return h('button', { c: 'tile card', do: 'sheet', a: 'limite:' + l, 'aria-label': `${l}: ${u === '%' ? pct(v) : num(v, 2) + 'x'} su un massimo di ${u === '%' ? pct(m, 0) : num(m) + 'x'}` },
      h('span', null, l), h('b', null, u === '%' ? pct(v) : num(v, 2) + 'x', h('small', null, ` su ${u === '%' ? pct(m, 0) : num(m) + 'x'}`)), bar(r, c));
  })));
  const waiting = o.services.filter(x => x.missing?.length && x.name !== 'telefono');
  const M = sect('Mercati', more('Processi', 'sheet', 'processi'), h('div', { c: 'card' },
    o.nodes.map(n => { const bad = n.age > 15 ? 'crit' : n.blind || n.errors ? 'warn' : ''; return h('button', { c: 'row', do: 'sheet', a: 'nodo:' + n.name, k: n.name }, h('span', { c: 'badge ' + bad }, icon('globe')),
      h('span', { c: 'main' }, h('b', null, cap(n.name)), h('span', null, n.age > 15 ? `fermo da ${span(n.age)}` : n.blind ? `nessun prezzo da ${span(n.blind)}` : `in funzione, ritardo ${num(n.latency_ms)} ms`)), h('span', { c: 'end' }, h('b', null, usd(n.equity)))); }),
    waiting.map(x => h('div', { c: 'row', k: x.name }, h('span', { c: 'badge' }, icon('globe')), h('span', { c: 'main' }, h('b', null, (N().services[x.name] || cap(x.name)).replace('Nodo ', '')), h('span', null, 'spento, aspetta le chiavi'))))));
  const r = o.rewards, R = r && sect('Premi Polymarket', h('span', null, 'stima'), h('button', { c: 'card tile', do: 'sheet', a: 'premi' }, h('div', { c: 'ends' },
    h('div', null, h('span', null, 'Maturati oggi'), h('b', null, usd(r.accrued, 2))), h('div', null, h('span', null, 'Ritmo'), h('b', null, `${usd(r.rate_day)} al giorno`)))));
  return page('oggi', [A, D], [L, M, R], [A, L, D, M, R]);
}

function strategie() {
  const o = S.D.ora, r = S.D.ricerca || {};
  if (!o) return page('strategie', [], []);
  const tot = o.strategies.reduce((a, x) => a + x.pnl, 0), st = r.factory?.stages, tried = st && Object.values(st).reduce((a, b) => a + b, 0), ag = r.swarm?.agents || {}, ideas = r.ideas || [];
  const rows = [...o.strategies].sort((a, b) => b.pnl - a.pnl).map(s => h('button', { c: 'row', do: 'sheet', a: 'strategia:' + s.name, k: s.name }, key(s.name),
    h('span', { c: 'main' }, h('b', null, strat(s.name)), s.disabled ? h('span', { c: 'warn' }, 'Ferma: ' + s.disabled) : h('span', null, `${N().stages[s.stage] || s.stage} · ${num(s.mult, 2)}x`)),
    s.fills > 0 && spark(s.name), h('span', { c: 'end' }, h('b', { c: tone(s.pnl) }, usd(s.pnl, 2, true)), h('span', null, s.net_bps == null ? 'nessuno scambio' : `${num(s.net_bps, 1, true)} pb`))));
  const line = (a, i, t, sub) => h('button', { c: 'row', do: 'sheet', a, k: a }, h('span', { c: 'badge' }, icon(i)), h('span', { c: 'main two' }, h('b', null, t), h('span', null, sub)), icon('next'));
  return page('strategie',
    h('section', null, h('div', { c: 'delta' }, h('span', { c: tone(tot) }, usd(tot, 2, true)), h('span', null, 'dall\'inizio, tolti tutti i costi')), h('div', { css: { height: '14px' } }), list(rows, 'Nessuna strategia in campo', 'cols'), h('p', { c: 'tip-note' }, 'pb: punti base netti per ogni dollaro scambiato')),
    sect('Da dove arrivano', null, h('div', { c: 'card' },
      st && line('fabbrica', 'cog', 'Fabbrica automatica', `${num(st.PAPER || 0)} promosse su ${num(tried)} formule provate`),
      Object.keys(ag).length > 0 && line('agenti', 'wave', 'Agenti', `${Object.keys(ag).length} al lavoro, ${Object.keys(r.swarm.roles || {}).length} nel comitato`),
      ideas.length > 0 && line('idee', 'registro', 'Idee provate', `${ideas.filter(x => x.esito === 'paper').length} in campo, ${ideas.filter(x => x.esito === 'no').length} bocciate`))));
}

const pid = p => `${p.strategy}|${p.instrument}|${p.node}`;
function holding(p) {
  const m = market(p.instrument);
  return h('button', { c: 'row', do: 'sheet', a: 'posizione:' + pid(p), k: pid(p) }, key(p.strategy),
    h('span', { c: 'main' + (m.long ? ' two' : '') }, h('b', null, m.name), h('span', null, `${m.side || (p.qty > 0 ? 'Long' : 'Short')} · ${strat(p.strategy)}`)),
    h('span', { c: 'end' }, h('b', null, usd(p.notional)), h('span', { c: tone(p.unreal) }, usd(p.unreal, 2, true))));
}
function posizioni() {
  const o = S.D.ora;
  if (!o) return page('posizioni', [], []);
  const all = o.positions, long = all.reduce((a, p) => a + Math.max(0, p.notional), 0), short = all.reduce((a, p) => a - Math.min(0, p.notional), 0), open = all.reduce((a, p) => a + p.unreal, 0);
  const by = Map.groupBy ? Map.groupBy(all, p => p.strategy) : all.reduce((m, p) => m.set(p.strategy, [...m.get(p.strategy) || [], p]), new Map());
  if (S.strat && !by.has(S.strat)) S.strat = '';
  const pick = [...S.strat ? by.get(S.strat) : all].sort(UI.sort === 'valore' ? (a, b) => Math.abs(b.notional) - Math.abs(a.notional) : (a, b) => b.unreal - a.unreal);
  const sum = h('section', { c: 'card pad' }, h('div', { c: 'ends' }, h('div', null, h('span', null, 'Guadagno aperto'), h('b', { c: tone(open) }, usd(open, 2, true))), h('div', null, h('span', null, 'Leva lorda'), h('b', null, num((long + short) / (o.equity || 1), 2) + 'x'))),
    h('div', { c: 'split', 'aria-hidden': 'true' }, h('i', { css: { '--v': long } }), h('i', { css: { '--v': short } })),
    h('div', { c: 'ends' }, h('span', null, `Long ${usd(long)}`), h('span', null, `Netto ${usd(long - short, 0, true)}`), h('span', null, `Short ${usd(short)}`)));
  const chips = h('div', { c: 'chips' }, chip('strat', '', !S.strat, 'Tutte', h('span', { c: 'faint' }, all.length)), Object.keys(N().strategies).filter(k => by.has(k)).map(k => chip('strat', k, S.strat === k, spot(k), strat(k), h('span', { c: 'faint' }, by.get(k).length))));
  const order = all.length > 1 && h('div', { c: 'bar2', css: { margin: '-4px 0 10px' } }, seg('sort', [['valore', 'Più grandi'], ['guadagno', 'Più redditizie']], UI.sort, 'Ordine'));
  const rows = list(pick.map(holding), 'Nessuna posizione aperta');
  return page('posizioni', [chips, order, rows], [sum], [sum, h('div', { css: { height: '18px' } }), chips, order, rows]);
}

const GROUPS = [['', 'Tutto'], ['operazioni', 'Operazioni'], ['rischio', 'Rischio'], ['segnali', 'Segnali'], ['quotazioni', 'Quotazioni'], ['mercati', 'Mercati'], ['sistema', 'Sistema']];
function registro() {
  const pick = journal(e => S.log ? e.g === S.log || S.log === 'quotazioni' && e.g === 'routine' : told(e));
  const out = []; let d = null, rows = [];
  const flush = () => { if (rows.length) out.push(h('section', { c: 'sect', k: 'g' + d }, h('header', null, h('h2', null, day(rows[0][1]))), h('div', { c: 'card' }, rows.map(x => x[0])))); rows = []; };
  for (const e of pick.slice(0, S.shown)) { if (daynum(e.ts) !== d) { flush(); d = daynum(e.ts); } rows.push([decision(e), e.ts]); }
  flush();
  return page('registro', [h('div', { c: 'chips' }, GROUPS.map(([v, t]) => chip('log', v, S.log === v, t))), out.length ? out : h('div', { c: 'card none' }, 'Niente in questo gruppo, per ora'),
    pick.length > S.shown && h('button', { c: 'btn big', do: 'more', css: { 'margin-top': '16px' } }, 'Mostra le precedenti')],
  [h('section', { c: 'card pad' }, h('p', { c: 'dim' }, 'Ogni decisione del desk è scritta qui con il suo motivo. Sul telefono arrivano le più recenti di ogni gruppo; il registro completo resta sul desk per un anno.'))], undefined);
}

function start() {
  const inv = invite(location.href), s = S.start || {};
  const face = h('img', { src: 'icons/192.png', alt: '', width: 84, height: 84 });
  const box = (t, p, ...x) => h('div', { c: 'page start', k: 'start' }, face, h('h1', null, t), h('p', null, p), x);
  const step = (i, b, t) => h('li', null, h('span', { c: 'badge' }, icon(i)), h('div', null, h('b', null, b), t && h('span', null, t)));
  if (s.busy) return box('Mi collego al desk…', 'Un momento.');
  if (!keeps) return box('Il browser non mi lascia salvare', 'Il collegamento si perderebbe a ogni apertura, e con lui l\'invito.', h('p', { c: 'say' }, iPhone || iPad ? 'Nelle Impostazioni, alla voce Safari › Avanzate, spegni «Blocca tutti i cookie» e riapri l\'app.' : 'Permetti i cookie per questo sito, oppure esci dalla navigazione privata, e riapri la pagina.'));
  const paste = h('button', { c: 'btn big' + (s.why ? ' main' : ''), do: 'paste' }, icon('paste'), 'Incolla l\'invito');
  if (s.why) return box(s.title, s.why, s.retry ? h('button', { c: 'btn big main', do: 'pair' }, 'Riprova') : [h('p', { c: 'say' }, 'Fattelo dare da chi segue il desk, copialo e toccalo qui sotto. Dal terminale lo crea ', h('code', null, 'python -m desk telefono')), paste]);
  if (inv && tab) return box('Mettila sulla schermata Home', 'Da lì funziona come un\'app vera, con le notifiche. Bastano tre tocchi.',
    h('ol', { c: 'card' }, step('share', 'Tocca Condividi', 'Se non lo vedi, è dentro il menu con i tre puntini'), step('add', 'Scegli «Aggiungi alla schermata Home»', 'Se non c\'è, apri prima questa pagina in Safari'), step('phone', 'Apri Desk dalla schermata Home', 'Si collega da sola')), h('button', { c: 'btn big', do: 'pair' }, 'Usala qui, senza notifiche'));
  if (inv && installed) { queueMicrotask(() => S.start || pair(inv)); return box('Mi collego al desk…', 'Un momento.'); }
  if (inv) return box('Collega questo dispositivo', `Vedrai qui il tuo desk, su questo ${device()}. Per il telefono, apri lo stesso invito da lì.`, h('button', { c: 'btn big main', do: 'pair' }, 'Collega'));
  return box('Trading desk', 'Guadagno, posizioni, strategie, rischio e avvisi del tuo desk. Per collegarlo serve un invito personale.', h('p', { c: 'say' }, 'Lo crea il desk: ', h('code', null, 'python -m desk telefono')), paste);
}

// ------------------------------------------------------------------ fogli
const head = (t, sub) => h('div', { c: 'head' }, h('div', { c: 'main' }, h('h2', { id: 'sheet-title', tabindex: -1 }, t), sub && h('span', null, sub)), h('button', { c: 'x', do: 'close', 'aria-label': 'Chiudi' }, icon('close')));
const SHEETS = {
  strategia(name) {
    const s = S.D.ora.strategies.find(x => x.name === name), g = series(UI.range), v = g?.s[name];
    if (!s) return head(strat(name));
    const i = S.scrub?.id === 'strategia' && v ? Math.min(S.scrub.i, v.length - 1) : null, ps = S.D.ora.positions.filter(p => p.strategy === name), ev = journal(e => e.strategy === name && told(e)).slice(0, 6);
    return [head(strat(name), `${N().stages[s.stage] || s.stage}, taglia ${num(s.mult, 2)}x`),
      h('div', { c: 'figure ' + tone(s.pnl) }, usd(i == null ? s.pnl : v[i], 2, true)), h('p', { c: 'dim' }, i == null ? 'dall\'inizio, tolti tutti i costi' : moment(g.t[i])),
      s.disabled && note('warn', 'warn', 'Ferma fino a domani', cap(s.disabled)),
      v && [plot('strategia', g.t, [{ v, c: hue(name) }], { fmt: x => usd(x, 0, true) }), h('div', { c: 'bar2' }, seg('range', [['1', '1h'], ['6', '6h'], ['24', '24h'], ['168', '7g']], UI.range, 'Intervallo'))],
      facts(fact('Aperto adesso', usd(s.unreal, 2, true), tone(s.unreal)), fact('Netto per scambiato', s.net_bps == null ? '–' : `${num(s.net_bps, 1, true)} punti base`), fact('Scambiato', usd(s.turnover)), fact('Operazioni', num(s.fills)), fact('Commissioni', usd(s.fees, 2)), fact('Funding', usd(s.funding, 2, true)),
        s.rewards ? fact('Premi', usd(s.rewards, 2)) : null, fact('Esposizione', usd(s.gross)), fact('Prove dal vivo', num(s.n)), fact('Statistica t', s.n < 10 ? 'servono 10 prove' : num(s.t, 2, true))),
      s.evidence && h('p', { c: 'say' }, cap(s.evidence)),
      ps.length > 0 && [h('h3', null, `Posizioni (${ps.length})`), list([...ps].sort((a, b) => Math.abs(b.notional) - Math.abs(a.notional)).slice(0, 12).map(holding))],
      ev.length > 0 && [h('h3', null, 'Ultime decisioni'), list(ev.map(decision))]];
  },
  posizione(id) {
    const p = S.D.ora.positions.find(x => pid(x) === id);
    if (!p) return [head('Posizione chiusa'), h('p', { c: 'say' }, 'Il desk l\'ha chiusa mentre la guardavi. Il motivo è nel registro.')];
    const m = market(p.instrument), why = journal(e => e.instrument === p.instrument && e.strategy === p.strategy && told(e)).slice(0, 5), cost = Math.abs(p.qty * p.avg);
    return [head(m.name, `${m.side || (p.qty > 0 ? 'Long' : 'Short')}, ${strat(p.strategy)}`),
      h('div', { c: 'figure ' + tone(p.unreal) }, usd(p.unreal, 2, true)), h('p', { c: 'dim' }, `${pct(p.unreal / (cost || 1), 2, true)} su ${usd(cost)} investiti`),
      facts(fact('Valore', usd(p.notional)), fact('Quantità', num(p.qty, Math.abs(p.qty) < 10 ? 4 : 0)), fact('Prezzo medio', price(p.avg)), fact('Prezzo adesso', price(p.mark)), fact('Aperta', cap(moment(p.opened))), fact('Mercato', cap(p.node))),
      why.length > 0 && [h('h3', null, 'Perché'), list(why.map(decision))]];
  },
  evento(id) {
    const same = x => x.id === id, e = journal(told).find(same) || journal().find(same);
    if (!e) return [head('Decisione'), h('p', { c: 'say' }, 'Non è più fra le recenti: la trovi nel registro completo, sul desk.')];
    const x = telling(e);
    return [head(x.b, `${day(e.ts)} alle ${date(e.ts).toLocaleTimeString('it-IT')}`), h('p', { c: 'say' }, cap(e.reason)),
      facts(fact('Strategia', e.strategy && e.strategy !== '?' ? strat(e.strategy) : null), fact('Tipo', cap(N().kinds[e.kind] || e.kind)), fact('Quantità', e.qty == null ? null : num(e.qty, Math.abs(e.qty) < 10 ? 4 : 0)), fact(e.n > 1 ? 'Prezzo medio' : 'Prezzo', e.px == null ? null : price(e.px)), fact('Eseguiti', e.n > 1 ? num(e.n) : null),
        fact('Controvalore', e.qty && e.px ? usd(e.qty * e.px, 2) : null), fact('Commissione', e.fee == null ? null : usd(e.fee, 3)), fact('Guadagno netto', e.net == null ? null : usd(e.net, 2, true), tone(e.net)), fact('Rendimento', e.bps == null ? null : `${num(e.bps, 1, true)} punti base`),
        fact('Codice', e.code), fact('Prima e dopo', e.old && e.new ? `${N().stages[e.old] || e.old} → ${N().stages[e.new] || e.new}` : null), fact('Capitale', e.equity == null ? null : usd(e.equity, 2)), fact('Mercato', { desk: 'Hyperliquid', poly: 'Polymarket' }[e.node] || cap(e.node)), fact('Strumento', e.instrument && e.instrument !== '?' ? e.instrument : null, '', true))];
  },
  limite(name) {
    const x = S.D.ora.limits.find(l => l[0] === name);
    if (!x) return head(name);
    const [l, v, m, u] = x, f = (y, d) => u === '%' ? pct(y, d) : num(y, d ?? 2) + 'x';
    return [head(l), h('div', { c: 'figure' }, f(v)), h('p', { c: 'dim', css: { 'margin-bottom': '16px' } }, `su un massimo di ${f(m, 0)}`), bar(v / m, v / m > .75 ? 'var(--dot-bad)' : v / m > .5 ? 'var(--dot-warn)' : null),
      h('p', { c: 'say' }, N().limits[l]), h('p', { c: 'say' }, 'Ogni mercato ha il suo capitale e i suoi limiti: qui vedi quello più vicino a scattare. Sono scritti nel codice del desk, da qui non si possono cambiare.')];
  },
  nodo(name) {
    const n = S.D.ora.nodes.find(x => x.name === name), ps = S.D.ora.positions.filter(p => p.node === name);
    if (!n) return head(cap(name));
    const c = n.counts || {}, no = Object.entries(n.denials || {});
    return [head(cap(name), n.mode === 'paper' ? 'Prezzi veri, ordini simulati' : 'Prezzi veri, ordini veri'), h('div', { c: 'figure' }, usd(n.equity, 2)), h('p', { c: 'dim' }, `${ps.length} posizioni aperte`),
      facts(fact('Acceso da', span(now() - n.started)), fact('Ritardo dei dati', `${num(n.latency_ms)} ms`), fact('Ordini in attesa', num(n.orders)), fact('Ordini mandati', num(c.orders)), fact('Eseguiti', num(c.fills)), fact('Rifiutati', num(c.rejects)),
        fact('Prezzi ricevuti', c.quotes == null ? null : num(c.quotes)), fact('Scambi osservati', c.trades == null ? null : num(c.trades)), fact('Errori', num(n.errors), n.errors ? 'bad' : '')),
      no.length > 0 && [h('h3', null, 'Fermati dal controllo del rischio'), h('div', { c: 'card' }, no.map(([k, v]) => h('div', { c: 'row' }, h('span', { c: 'main' }, h('b', null, cap(N().codes?.[k] || k.toLowerCase().replaceAll('_', ' ')))), h('span', { c: 'end' }, h('b', null, num(v))))))]];
  },
  processi() {
    return [head('Processi', 'Se uno cade riparte da solo'), h('div', { c: 'card', css: { 'margin-top': '10px' } }, S.D.ora.services.map(x => h('div', { c: 'row', k: x.name }, h('i', { c: 'dot ' + (x.pid ? 'good' : x.missing?.length ? '' : 'warn') }),
      h('span', { c: 'main' }, h('b', null, N().services[x.name] || cap(x.name)), h('span', null, x.missing?.length ? 'aspetta le chiavi' : x.pid ? `acceso da ${span(x.up)}` : 'sta ripartendo')), h('span', { c: 'end' }, x.starts > 1 && h('span', null, `${x.starts} avvii`)))))];
  },
  premi() {
    const r = S.D.ora.rewards || {};
    return [head('Premi Polymarket', 'Pagano chi offre prezzi vicini al centro'), h('div', { c: 'figure' }, usd(r.accrued, 2)), h('p', { c: 'dim' }, 'maturati oggi, secondo la formula pubblica'),
      facts(fact('Pagabili', usd(r.accrued_ok, 2)), fact('Già pagati', usd(r.paid, 2)), fact('Ritmo', `${usd(r.rate_day, 2)} al giorno`), fact('Atteso', `${usd(r.expected_day, 2)} al giorno`), fact('Perdita attesa', `${usd(r.expected_loss, 2)} al giorno`), fact('Mercati scelti', num(r.markets))),
      h('p', { c: 'say' }, 'Polymarket paga a fine giornata, e solo sopra un dollaro per mercato. È una stima: nessun pagamento vero arriva a un conto simulato.'),
      r.top?.length > 0 && [h('h3', null, 'Da dove vengono'), h('div', { c: 'card' }, r.top.map(([q, share, day]) => h('div', { c: 'row', k: q }, h('span', { c: 'main two' }, h('b', null, cap(q.replaceAll('-', ' '))), h('span', null, `quota ${pct(share, 1)} del montepremi`)), h('span', { c: 'end' }, h('b', null, usd(day, 2)), h('span', null, 'al giorno')))))]];
  },
  tabella() {
    const g = series(UI.range), n = g ? Math.min(24, g.t.length) : 0, at = [...Array(n)].map((_, i) => Math.round(i * (g.t.length - 1) / Math.max(1, n - 1))).reverse();
    return [head('Capitale nel tempo', { 1: 'Ultima ora', 6: 'Ultime 6 ore', 24: 'Ultime 24 ore', 168: 'Ultimi 7 giorni' }[UI.range]), n ? h('table', null, h('thead', null, h('tr', null, h('th', null, 'Quando'), h('th', null, 'Capitale'), h('th', null, 'Variazione'))),
      h('tbody', null, at.map(i => h('tr', null, h('td', null, `${+UI.range > 24 ? day(g.t[i]) + ', ' : ''}${clock(g.t[i])}`), h('td', null, usd(g.e[i], 2)), h('td', { c: tone(g.e[i] - g.e[0]) }, usd(g.e[i] - g.e[0], 2, true)))))) : h('p', { c: 'say' }, 'Ancora niente da mostrare.')];
  },
  fabbrica() {
    const f = S.D.ricerca?.factory || {}, st = f.stages || {}, max = Math.max(1, ...Object.values(st));
    return [head('Fabbrica automatica', `${num(f.last_hour)} formule nell'ultima ora`), h('p', { c: 'say' }, 'Inventa formule, le prova sulla storia con i costi veri e butta via quelle che non reggono. Più ne prova, più alta è la soglia da superare.'),
      h('div', { css: { 'margin-top': '18px' } }, N().factory.filter(([k]) => st[k]).map(([k, t]) => h('div', { css: { 'margin-bottom': '14px' } }, h('div', { c: 'ends', css: { 'margin-bottom': '6px' } }, h('div', null, t), h('div', null, num(st[k]))), bar(Math.log1p(st[k]) / Math.log1p(max), k === 'PAPER' ? 'var(--dot-good)' : null)))),
      f.alive?.length > 0 && [h('h3', null, 'Promosse, ora in campo'), f.alive.map(a => h('div', { c: 'card pad', css: { 'margin-bottom': '10px' } }, h('code', null, a.text), facts(fact('Sharpe in ricerca', num(a.sr, 2)), fact('Dopo luglio 2025', num(a.sr_val, 2)), fact('Sul 2020-2021', num(a.sr_hold, 2)), fact('In campo da', cap(day(a.since))))))]];
  },
  agenti() {
    const w = S.D.ricerca?.swarm || {}, com = w.roles || {}, ks = Object.keys(w.agents || {});
    return [head('Agenti', 'Votano su ciò che osservano. Contano solo i voti che poi si avverano'), h('div', { c: 'card', css: { 'margin-top': '10px' } }, ks.map(k => { const a = w.agents[k], [n, what] = N().agents[k] || [cap(k), '']; return h('div', { c: 'row', k }, h('span', { c: 'main two' }, h('b', null, n), h('span', null, `${what} · ${com[k] ? 'nel comitato' : a.promoted ? 'promosso' : 'in prova'}`)),
      h('span', { c: 'end' }, h('b', { c: a.scored ? tone(a.net_bps) : 'dim' }, a.scored ? `${num(a.net_bps, 1, true)} pb` : '–'), h('span', null, `${num(a.scored)} su ${num(a.views)} voti`))); })),
      h('p', { c: 'tip-note' }, 'pb: punti base netti, in media, per voto verificato'), Object.keys(w.errors || {}).length > 0 && note('warn', 'warn', 'Agenti senza dati', Object.keys(w.errors).map(k => N().agents[k]?.[0] || k).join(', '))];
  },
  idee() {
    const ids = S.D.ricerca?.ideas || [];
    return [head('Idee provate', 'Con i risultati al netto dei costi'), ['paper', 'chiavi', 'no'].map(v => { const x = ids.filter(i => i.esito === v); return x.length > 0 && [h('h3', null, `${N().verdicts[v]?.[1] || v} (${x.length})`), h('div', { c: 'card' }, x.map(i => h('div', { c: 'row', k: i.idea }, h('div', { c: 'main', css: { padding: '4px 0' } }, h('b', { css: { 'white-space': 'normal' } }, i.idea), i.sharpe && h('span', null, `Sharpe ${i.sharpe}`), h('p', { c: 'dim', css: { 'margin-top': '6px', 'font-size': 'calc(var(--u) * .86)' } }, i.nota)))))]; })];
  },
  avvisi() {
    const ns = S.D.avvisi || [], T = N().topics, on = pushing(), out = [];
    let d = null, said;
    for (const [t, lv, text] of ns) {
      if (daynum(t) !== d) { d = daynum(t); out.push([day(t), []]); said = new Set(); }
      if (said.has(text) || out.at(-1)[1].length > 40) continue;                                     // lo stesso avviso, più volte in un giorno, si legge una volta
      said.add(text);
      const c = lv === 'INFO' ? '' : lv === 'ATTENZIONE' ? 'warn' : 'crit';
      out.at(-1)[1].push(h('div', { c: 'row', k: t + text.slice(0, 40) }, h('span', { c: 'badge ' + c }, icon(c ? 'warn' : 'bell')), h('div', { c: 'main' }, h('p', null, cap(text).split('\n').map((x, i) => [i > 0 && h('br'), x])), h('span', null, clock(t)))));
    }
    const others = (S.phones || []).filter(p => p.id !== S.me?.id);
    return [head('Avvisi'),
      !S.me ? null : on ? h('div', { c: 'card', css: { 'margin-top': '6px' } }, Object.entries(T).map(([k, [t, sub]]) => h('label', { c: 'set', k }, h('span', { c: 'main' }, h('b', null, t), h('span', null, sub)), h('input', { type: 'checkbox', role: 'switch', switch: NATIVE, 'data-do': 'topic', a: k, checked: S.me.prefs[k] !== false }))))
        : S.denied || canPush && Notification.permission === 'denied' ? note('warn', 'bell', 'Le notifiche sono bloccate', iPhone || iPad ? 'Si riaccendono in Impostazioni → Notifiche → Desk.' : 'Si riaccendono dalle impostazioni del browser, per questo sito.')
          : note('', 'bell', 'Notifiche spente', canPush ? 'Blocchi, operazioni, desk irraggiungibile e il rapporto della notte.' : 'Su iPhone e iPad funzionano dall\'app sulla schermata Home, non da Safari.', canPush && h('button', { c: 'btn main', do: 'push' }, 'Attiva')),
      on && h('div', { c: 'acts' }, h('button', { c: 'btn', do: 'test' }, 'Manda una prova'), h('button', { c: 'btn', do: 'mute' }, 'Spegni qui')),
      out.length ? out.map(([t, rows]) => [h('h3', null, t), h('div', { c: 'card' }, rows)]) : h('p', { c: 'say' }, 'Nessun avviso recente.'),
      h('h3', null, 'Dispositivi collegati'), h('div', { c: 'card' }, h('div', { c: 'row', k: 'me' }, h('span', { c: 'badge' }, icon('phone')), h('span', { c: 'main' }, h('b', null, S.me?.name || device()), h('span', null, 'questo dispositivo')), h('button', { c: 'btn red', do: 'forget' }, 'Scollega')),
        others.map(p => h('div', { c: 'row', k: p.id }, h('span', { c: 'badge' }, icon('phone')), h('span', { c: 'main' }, h('b', null, p.name), h('span', null, `visto ${moment(p.seen)}`)), h('button', { c: 'btn red', do: 'forget', a: p.id }, 'Scollega')))),
      S.prompt && h('button', { c: 'btn big', do: 'install', css: { 'margin-top': '16px' } }, icon('add'), 'Installa l\'app')];
  },
  stop() {
    const o = S.D.ora, k = o?.kill, n = o?.positions.length ?? 0, s = health(), c = S.stop;
    const going = S.halt || c && !c.taken || k || c?.taken && now() - c.taken < 60;
    if (!going) {
      const lost = c?.taken && now() - c.taken < 900 && !(S.D.registro || []).some(e => e.kind === 'KILL' && e.ts >= c.at - 5);
      return [head('Ferma tutto'), lost && note('crit', 'warn', 'Il blocco non è scattato', `Il desk ha ricevuto il comando ${moment(c.taken)} ma non risulta fermo. Riprova, o fermalo dal terminale: python -m desk kill`), h('p', { c: 'say' }, `Il desk ${n > 1 ? `chiude le ${n} posizioni aperte, ` : n ? 'chiude la posizione aperta, ' : ''}cancella gli ordini e resta bloccato. Per ripartire serve il terminale: da qui non si può.`),
        s.old && note('warn', 'warn', S.link?.bye ? 'Il desk è spento' : 'Il desk non risponde', 'Il comando resta in attesa e viene eseguito appena torna.'),
        h('div', { c: 'slide' }, h('span', null, 'Scorri per fermare'), h('input', { type: 'range', min: 0, max: 100, step: 1, value: 0, 'aria-label': 'Scorri fino in fondo per fermare tutto', 'data-slide': true }), icon('next'))];
    }
    const sent = !!(c || S.halt?.sent || k), got = !!(c?.taken || k), done = !!k && !n;
    const step = (ok, cur, t, sub) => h('div', { c: 'step' + (ok ? ' done' : cur ? ' now' : '') }, h('i', null, ok && icon('check')), h('div', { c: 'main' }, t, sub && h('span', null, sub)));
    return [head(done ? 'Tutto chiuso' : 'Sto fermando il desk', done ? `Bloccato ${moment(k.ts)}` : null),
      h('div', { c: 'steps', role: 'status' }, (S.halt || c) && [step(sent, !sent, 'Comando inviato', S.halt?.err && !sent ? `${S.halt.err}. Riprovo da solo: tieni aperta l'app` : c && `da ${c.name}, ${moment(c.at)}`),
        step(got, sent && !got, 'Ricevuto dal desk', c?.taken ? moment(c.taken) : sent && !got && s.old ? 'Il desk non risponde: lo eseguirà appena torna' : null)],
      step(done, got && !done, 'Posizioni chiuse', done ? 'nessuna posizione aperta' : k ? `ne restano ${n}` : null)),
      k && h('p', { c: 'say' }, `Motivo: ${k.detail || k.code}.`), k && h('p', { c: 'say' }, 'Per ripartire, sul desk: ', h('code', null, 'python -m desk rearm --motivo "…"'), ' e poi ', h('code', null, 'down'), ' e ', h('code', null, 'up'), '.'),
      c && !c.taken && !k && h('button', { c: 'btn big', do: 'cancel', css: { 'margin-top': '18px' } }, 'Ritira il comando'), S.halt && !sent && h('button', { c: 'btn big', do: 'cancel', css: { 'margin-top': '18px' } }, 'Annulla')];
  },
};

// ------------------------------------------------------------------ disegno
const PAGES = { oggi, strategie, posizioni, registro };
function render() {
  const main = $('#app'), open = !!K;
  $('#bar').hidden = $('.veil').hidden = !open;
  children(main, [open ? PAGES[S.tab]() : start()]);
  $('.tabs').style.setProperty('--at', Object.keys(PAGES).indexOf(S.tab));
  for (const b of document.querySelectorAll('.tabs button')) if (b.dataset.a === S.tab) b.setAttribute('aria-current', 'page'); else b.removeAttribute('aria-current');
  const st = open && S.D.ora ? health() : {};
  document.documentElement.dataset.look = S.D.ora?.kill ? 'crit' : st.old ? 'old' : 'live';
  if (S.sheet && open) { const [first, ...rest] = [SHEETS[S.sheet.name](S.sheet.arg)].flat(9).filter(Boolean); children($('#sheet-head'), [first]); children($('#sheet-body'), rest); }
}
let drawn = 0;
const soon = () => { drawn ||= requestAnimationFrame(() => { drawn = 0; render(); }); };

const sheet = $('#sheet');
function show(name, arg) {
  if (!SHEETS[name] || !K) return;
  S.sheet = { name, arg }; S.scrub = null;
  $('#sheet-body').replaceChildren(); sheet.style.setProperty('--drag', '0px');
  render();
  sheet.classList.remove('out');
  if (!sheet.open) sheet.showModal();
  $('#sheet-body').scrollTop = 0;                             // solo adesso: a foglio chiuso il browser si ricorda dov'era il precedente
  $('#sheet-title').focus({ preventScroll: true });
  if (name === 'avvisi') {                                    // letti qui, spariscono anche dalla schermata di blocco
    beat(); LS.set('read', Math.floor(now()));
    navigator.serviceWorker?.getRegistration().then(r => r?.getNotifications?.()).then(ns => ns?.forEach(n => n.close())).catch(() => 0);
  }
}
function close() {
  if (!sheet.open || sheet.classList.contains('out')) return;
  sheet.classList.add('out');
  const end = () => { if (!sheet.classList.contains('out')) return; sheet.close(); sheet.classList.remove('out'); sheet.style.setProperty('--drag', '0px'); };      // riaperto nel frattempo: resta
  Promise.allSettled(sheet.getAnimations().map(a => a.finished)).then(end);
}
sheet.addEventListener('close', () => { if (sheet.open) return; S.sheet = null; S.scrub = null; $('#sheet-head').replaceChildren(); $('#sheet-body').replaceChildren(); render(); });
sheet.addEventListener('cancel', e => { e.preventDefault(); close(); });
sheet.addEventListener('pointerdown', e => { if (e.target === sheet) { const r = sheet.getBoundingClientRect(); if (e.clientY < r.top || e.clientY > r.bottom || e.clientX < r.left || e.clientX > r.right) close(); } });

// il foglio segue il dito, dalla maniglia o dal titolo
sheet.addEventListener('pointerdown', e => {
  if (!e.target.closest('.grab, #sheet-head') || e.target.closest('button')) return;
  const y0 = e.clientY; let y = 0, v = 0, t = e.timeStamp;
  const move = m => { const d = Math.max(0, m.clientY - y0); v = (d - y) / Math.max(1, m.timeStamp - t); y = d; t = m.timeStamp; sheet.style.setProperty('--drag', y + 'px'); };
  const up = () => { sheet.classList.remove('held'); removeEventListener('pointermove', move); removeEventListener('pointerup', up); removeEventListener('pointercancel', up); if (y > 130 || v > .55) close(); else sheet.style.setProperty('--drag', '0px'); };
  sheet.classList.add('held'); addEventListener('pointermove', move); addEventListener('pointerup', up); addEventListener('pointercancel', up);
});

let quiet;
function toast(t) { const n = $('#toast'); n.textContent = t; n.hidden = false; clearTimeout(quiet); quiet = setTimeout(() => { n.hidden = true; }, 3600); }
const tryIt = (p, bad = 'Non è partito: controlla la rete e riprova') => p.catch(e => { if (e.out) leave(GONE); else toast(bad); render(); });

// ------------------------------------------------------------------ gesti
const scroll = {};
const DO = {
  tab(a) {
    if (a === S.tab) { scrollTo({ top: 0, behavior: 'smooth' }); return; }
    scroll[S.tab] = scrollY; S.tab = a; S.scrub = null; S.shown = 60; render(); scrollTo(0, scroll[a] || 0);
  },
  sheet(a) { const i = a.indexOf(':'); show(i < 0 ? a : a.slice(0, i), i < 0 ? undefined : a.slice(i + 1)); },
  close,
  range(a) { keep('range', a); S.scrub = null; render(); },
  mode() { keep('mode', UI.mode === 'totale' ? 'strategie' : 'totale'); S.only = S.scrub = null; render(); },
  only(a) { S.only = S.only === a ? null : a; render(); },
  strat(a) { S.strat = a; render(); },
  sort(a) { keep('sort', a); render(); },
  log(a) { S.log = a; S.shown = 60; render(); },
  more() { S.shown += 80; render(); },
  later() { LS.set('later', 1); render(); },
  push: () => pushOn(),
  mute() { tryIt(ask('device', { sub: null }).then(() => { LS.set('sub', null); toast('Spente su questo dispositivo'); })); },
  test() { tryIt(ask('test').then(() => toast(health().old ? 'Arriverà quando il desk torna' : 'In arrivo fra pochi secondi'))); },
  topic(a, n) { const prefs = { ...S.me.prefs, [a]: n.checked }; S.me.prefs = prefs; tryIt(ask('device', { prefs })); },
  cancel() { if (S.halt) S.halt.off = true; S.halt = null; LS.set('halt', null); if (S.stop && !S.stop.taken) tryIt(ask('cancel').then(() => toast(S.stop?.taken ? 'Troppo tardi: il desk l\'ha già ricevuto' : 'Comando ritirato'))); render(); },
  forget(a) {
    if (!confirm(a ? 'Scollegare questo dispositivo? Non vedrà più niente.' : 'Scollegare questo dispositivo? Per tornare servirà un invito nuovo.')) return;
    if (a) tryIt(call('forget', { id: a }).then(() => ask('view', { phones: true })));
    else tryIt(call('forget').then(() => leave('Qui non è rimasto niente. Per tornare serve un invito nuovo.')));
  },
  pair() { const inv = S.start?.retry || invite(location.href); if (inv) pair(inv); },
  async paste() {
    let t = '';
    try { t = await navigator.clipboard.readText(); } catch { /* negato */ }
    const inv = invite(t);
    if (inv && tab) { history.replaceState(null, '', location.pathname + new URL(t.trim()).search); S.start = null; render(); }      // in Safari si installa: a collegarsi sarà l'icona
    else if (inv) pair(inv); else toast(t ? 'Negli appunti non c\'è un invito del desk' : 'Copia prima il link dell\'invito');
  },
  install() { S.prompt?.prompt(); S.prompt = null; render(); },
};
document.addEventListener('click', e => { const n = e.target.closest('[data-do]'); if (n && n.nodeName !== 'INPUT') DO[n.dataset.do]?.(n.dataset.a, n); });
document.addEventListener('change', e => { const n = e.target.closest('input[data-do]'); if (n) DO[n.dataset.do]?.(n.dataset.a ?? n.getAttribute('data-a'), n); });

// il dito sul grafico
function scrub(e) {
  const n = e.target.closest?.('[data-plot]');
  if (!n) return;
  const id = n.dataset.plot, g = series(UI.range), r = n.getBoundingClientRect();
  if (!g) return;
  const x = g.t[0] + Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)) * (g.t.at(-1) - g.t[0]);
  let i = g.t.findIndex(t => t >= x); if (i > 0 && x - g.t[i - 1] < g.t[i] - x) i--;
  if (S.scrub?.id !== id || S.scrub.i !== i) { S.scrub = { id, i: i < 0 ? g.t.length - 1 : i }; soon(); }
}
const unscrub = () => { if (S.scrub) { S.scrub = null; soon(); } };
document.addEventListener('pointerdown', e => { if (e.target.closest?.('[data-plot]')) scrub(e); else unscrub(); });
document.addEventListener('pointermove', e => { if (e.pointerType === 'mouse' || S.scrub) { if (e.target.closest?.('[data-plot]')) scrub(e); else if (e.pointerType === 'mouse') unscrub(); } });
for (const t of ['pointerup', 'pointercancel']) document.addEventListener(t, e => { if (e.pointerType !== 'mouse') unscrub(); });

// il cursore del blocco: vale solo se lo si accompagna fino in fondo. Un tocco sulla destra lo rimanda all'inizio
let last = 0, byKey = false;
document.addEventListener('keydown', () => { byKey = true; }, true);
document.addEventListener('pointerdown', () => { byKey = false; last = 0; }, true);
document.addEventListener('input', e => {
  const n = e.target; if (!n.matches('[data-slide]')) return;
  if (!byKey && n.value - last > 45) { n.value = 0; last = 0; } else last = +n.value;
  n.parentNode.style.setProperty('--v', n.value / 100);
});
document.addEventListener('change', e => {
  const n = e.target; if (!n.matches('[data-slide]')) return;
  if (+n.value >= 96) { halt(); return; }
  const from = +n.value, t0 = performance.now();
  const back = t => { const k = Math.min(1, (t - t0) / 260), v = byKey ? from : from * (1 - k) ** 3; n.value = v; n.parentNode.style.setProperty('--v', v / 100); if (k < 1 && !byKey) requestAnimationFrame(back); };
  requestAnimationFrame(back);
});
/** In un'emergenza il comando non si arrende: riprova finché passa, o finché qualcuno lo annulla. */
async function halt() {
  if (S.halt) return;
  const mine = S.halt = { sent: false, err: null }; LS.set('halt', Date.now()); render();
  while (S.halt === mine && !mine.sent) {
    try { await ask('stop'); mine.sent = true; LS.set('halt', null); if (mine.off) return DO.cancel(); beat(); } catch (e) {
      if (e.out) { leave(GONE); return; }
      mine.err = why(e); render(); await new Promise(r => setTimeout(r, 1500));
    }
  }
  render();
}

// ------------------------------------------------------------------ avvio
function go(a) { if (!K || !a) return; if (PAGES[a]) { close(); DO.tab(a); } else show(a); }
function route() { const a = location.hash.slice(1); if (a) { history.replaceState(null, '', location.pathname + location.search); go(a); } }
function wake() {
  if (S.reload && !S.halt) { location.reload(); return; }                // c'è una versione nuova: entra quando si esce o si rientra, mai sotto le dita
  if (document.hidden) { clearTimeout(timer); return; }
  navigator.clearAppBadge?.().catch(() => 0); beat();
}
async function boot() {
  if (window.top !== window) return;                           // dentro la cornice di un altro sito non si mostra niente
  if (keeps && (K ||= await spare.get())) { LS.set('link', K); spare.set(K); }
  if (K) {
    for (const [n, [v, body]] of Object.entries(cache)) try { S.D[n] = await unseal(n, body); S.V[n] = v; } catch { delete cache[n]; }
    if (location.search && !installed && !tab) history.replaceState(null, '', location.pathname + location.hash);
  }
  render(); route(); wake();
  if (K && Date.now() - LS.get('halt') < 3e5) { show('stop'); halt(); }      // l'app è stata chiusa mentre un blocco aspettava la rete
  addEventListener('hashchange', route); document.addEventListener('visibilitychange', wake); addEventListener('online', beat); addEventListener('pageshow', wake);
  wide.addEventListener('change', render); setInterval(() => { if (!document.hidden && K) soon(); }, 15000);
  if ('serviceWorker' in navigator) {
    const had = navigator.serviceWorker.controller, reg = await navigator.serviceWorker.register('sw.js').catch(() => null);
    navigator.serviceWorker.addEventListener('controllerchange', () => { if (had) S.reload = true; });
    navigator.serviceWorker.addEventListener('message', e => go(e.data?.go));
    let asked = Date.now(); document.addEventListener('visibilitychange', () => { if (!document.hidden && Date.now() - asked > 36e5) { asked = Date.now(); reg?.update().catch(() => 0); } });
  }
}
boot();
