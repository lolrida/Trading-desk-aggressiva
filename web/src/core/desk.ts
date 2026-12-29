// Il desk visto da qui: i dati che arrivano cifrati dal ponte, il collegamento di questo dispositivo, le notifiche, il blocco.
// L'unico comando che da qui si può dare al desk è fermarsi. Le schermate leggono S e si ridisegnano quando cambia: vedi useDesk().
import { useSyncExternalStore } from 'react';
import { b64u, box, derive, gunzip, opener, random, sha256, unb64, unbox } from './crypt';
import { cap, clock, clockwork, moment, now, span } from './format';
import { LS, keeps, spare } from './memory';

// ------------------------------------------------------------------ quello che manda il desk (desk/monitor/phone.py)
export type Kill = { code: string; detail?: string; ts?: number };
export type Strategy = {
  name: string; stage: string; mult: number; n: number; t: number; pnl: number; unreal: number; fees: number; funding: number; rewards: number; turnover: number;
  fills: number; gross: number; disabled: string | null; net_bps: number | null; evidence?: string;
};
export type Position = { strategy: string; instrument: string; qty: number; avg: number; mark: number; unreal: number; notional: number; opened: number; node: string };
export type Node = {
  name: string; mode: string; age: number; equity: number; errors: number; latency_ms: number; blind: number | null; orders: number; started: number;
  counts?: Record<string, number>; denials?: Record<string, number>;
};
export type Service = { name: string; pid?: number | null; up?: number; starts?: number; missing?: string[] };
export type Rewards = {
  accrued: number; accrued_ok: number; paid: number; rate_day: number; expected_day: number; expected_loss: number; markets: number; top?: [string, number, number][];
};
export type Now = {
  ts: number; equity: number; capital: number; day_pnl: number; kill: Kill | null; asked: number | null; limits: [string, number, number, string][]; nodes: Node[];
  strategies: Strategy[]; positions: Position[]; rewards: Rewards | null; services: Service[];
};
export type Entry = {
  ts: number; kind: string; g: string; node: string; strategy?: string; instrument?: string; reason?: string; side?: number; qty?: number; px?: number; fee?: number; order?: string;
  code?: string; net?: number; bps?: number; usd?: number; paid?: number; old?: string; new?: string; stage?: string; equity?: number; positions?: number;
};
export type Curve = { t0: number; t: number[]; e: number[]; s: Record<string, (number | null)[]> } | null;
export type Agent = { promoted?: boolean; scored: number; views: number; net_bps: number };
export type Research = {
  factory?: { stages?: Record<string, number>; last_hour?: number; alive?: { text: string; sr: number; sr_val: number; sr_hold: number; since: number }[] };
  swarm?: { agents?: Record<string, Agent>; roles?: Record<string, unknown>; errors?: Record<string, unknown> };
  ideas?: { idea: string; esito: string; sharpe?: string | null; nota: string }[];
};
export type Names = {
  strategies: Record<string, string>; stages: Record<string, string>; kinds: Record<string, string>; agents: Record<string, [string, string]>; verdicts: Record<string, [string, string]>;
  factory: [string, string][]; topics: Record<string, [string, string]>; services: Record<string, string>; limits: Record<string, string>; codes?: Record<string, string>;
  /** Il nome da cercare: nome, sigla, cos'è, pagina (desk/monitor/markets.py) */ markets?: Record<string, [string, string, string, string]>;
};
export type Notice = [number, string, string];
/** Un giorno di calendario UTC: inizio, guadagno, guadagno per strategia. */
export type Day = [number, number, Record<string, number>];
export type Docs = { ora?: Now; avvisi?: Notice[]; registro?: Entry[]; grafico?: Record<string, Curve> & { giorni?: Day[] }; ricerca?: Research; nomi?: Names };

type Link = { url: string; key: string; token: string; data: string };
type Invite = { url: string; key: string; code: string };
type Stop = { id: number; name: string; at: number; taken: number | null };
type Me = { id: string; name: string; on: boolean; prefs: Record<string, boolean> };
export type Device = { id: string; name: string; on: boolean; seen: number };
type View = { now: number; beat: number; bye: boolean; told: number | null; push: string; me: Me; stop: Stop | null; phones?: Device[] | null; docs: Record<string, [number, string]> };
export type Start = { busy?: boolean; title?: string; why?: string; retry?: Invite };
type Halt = { sent: boolean; err: string | null; off?: boolean };
type InstallPrompt = Event & { prompt(): void };

// ------------------------------------------------------------------ stato
export const S = {
  D: {} as Docs, V: {} as Record<string, number>, link: null as { beat: number; bye: boolean; told: number | null; push: string } | null, me: null as Me | null, stop: null as Stop | null,
  phones: null as Device[] | null, halt: null as Halt | null, fail: 0, why: '', got: 0, start: null as Start | null, prompt: null as InstallPrompt | null, denied: false, locked: false,
  reload: false, toast: null as { text: string; id: number } | null,
};
let K: Link | null = LS.get('link'), cache: Record<string, [number, string]> = LS.get('docs') || {}, dataKey: CryptoKey | null = null;
export const linked = () => !!K;

let version = 0;
const listeners = new Set<() => void>();
export function changed() { version++; for (const f of listeners) f(); }
/** Una schermata che lo chiama si ridisegna a ogni novità. */
export function useDesk() { useSyncExternalStore(f => { listeners.add(f); return () => { listeners.delete(f); }; }, () => version); return S; }

let hush: ReturnType<typeof setTimeout>;
export function toast(text: string) { S.toast = { text, id: Date.now() }; clearTimeout(hush); hush = setTimeout(() => { S.toast = null; changed(); }, 4000); changed(); }

// ------------------------------------------------------------------ il ponte
class Refusal extends Error {
  out: boolean;                                                // il desk non conosce più questo dispositivo. Un 401 qualunque può venire dal server, e passa
  constructor(public status: number, code?: string) { super(`risposta ${status}`); this.out = code === 'PT401'; }
}
const why = (e: any) => navigator.onLine === false ? 'Sei senza rete' : e?.status || e?.name === 'AbortError' ? 'Il server non risponde' : 'Non c\'è collegamento';
const GONE = 'Lo ha chiesto il desk, o un altro dei tuoi dispositivi. Per tornare serve un invito nuovo.';
async function call(op: string, body: object = {}, k: Pick<Link, 'url' | 'key' | 'token'> = K!): Promise<any> {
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
function ask(op: string, body: object = {}) {
  const n = ++turn;
  if (op !== 'view') acted = n;
  return call(op, { have: S.V, ...body }).then(v => take(v, n));
}
async function unseal(name: string, s: string) {
  dataKey ??= await opener(unb64(K!.data));
  return gunzip(await unbox(dataKey, name, s));
}
let first = true;
async function take(v: View, n = ++turn) {
  clockwork.skew = v.now - Date.now() / 1000;
  S.link = { beat: v.beat, bye: v.bye, told: v.told, push: v.push };
  if (n >= acted) { S.me = v.me; S.stop = v.stop; }
  S.phones = v.phones || S.phones; S.fail = 0; S.got = Date.now();
  let fresh = false;
  for (const [n, [ver, body]] of Object.entries(v.docs)) {
    try { (S.D as any)[n] = await unseal(n, body); fresh = true; S.locked = false; } catch { S.locked = true; }
    S.V[n] = ver; cache[n] = [ver, body];
  }
  if (fresh) LS.set('docs', cache);
  if (S.halt && S.stop) S.halt.sent = true;
  if (S.halt?.sent && (S.stop?.taken || S.D.ora?.kill)) S.halt = null;      // da qui in poi lo raccontano il ponte e il desk
  changed();
  if (first) { first = false; checkPush().catch(() => 0); }
}

let timer: ReturnType<typeof setTimeout>, busy = false;
/** Chi mostra l'elenco dei dispositivi lo dice qui: il ponte lo manda solo a chi lo chiede. */
export const wants = { phones: 0 };
export async function beat() {
  clearTimeout(timer);
  if (document.hidden || !K) return;
  if (!busy) {
    busy = true;
    try { await ask('view', wants.phones ? { phones: true } : {}); } catch (e: any) {
      if (e.out) { leave(GONE); return; }
      S.fail ||= Date.now(); S.why = why(e); changed();
    } finally { busy = false; }
  }
  timer = setTimeout(beat, 3000);
}
function leave(text: string) {
  K = null; dataKey = null; cache = {}; clearTimeout(timer);
  for (const k of ['link', 'docs', 'sub', 'read', 'halt']) LS.set(k, null);
  spare.set(null);
  Object.assign(S, { D: {}, V: {}, link: null, me: null, stop: null, halt: null, phones: null, fail: 0, start: { title: 'Dispositivo scollegato', why: text } });
  changed(); (navigator as any).clearAppBadge?.().catch(() => 0);
}
const attempt = (p: Promise<unknown>, bad = 'Non è partito: controlla la rete e riprova') => p.catch(e => { if (e.out) leave(GONE); else toast(bad); changed(); });

// ------------------------------------------------------------------ che dispositivo è
const UA = navigator.userAgent;
export const iPhone = /iPhone|iPod/.test(UA), iPad = /iPad/.test(UA) || /Macintosh/.test(UA) && navigator.maxTouchPoints > 1, iOS = iPhone || iPad;
export const installed = (navigator as any).standalone === true || matchMedia('(display-mode: standalone)').matches;
export const tab = iOS && !installed;                          // una scheda di Safari: l'icona sulla schermata Home avrà una memoria tutta sua, e dovrà collegarsi da sé
export const device = () => iPhone ? 'iPhone' : iPad ? 'iPad' : /Android/.test(UA) ? 'Android' : /Macintosh/.test(UA) ? 'Mac' : /Windows/.test(UA) ? 'PC Windows' : 'Computer';
export const NATIVE = 'switch' in HTMLInputElement.prototype;  // Safari ha l'interruttore vero dell'iPhone, vibrazione compresa
if ('onbeforeinstallprompt' in window) {                       // Chrome e simili: la installano loro, e lì dentro si ritrova già collegata
  document.querySelector<HTMLLinkElement>('link[rel=manifest]')!.href = 'manifest-altri.webmanifest';
  addEventListener('beforeinstallprompt', e => { e.preventDefault(); S.prompt = e as InstallPrompt; if (K) changed(); });
}
export function install() { S.prompt?.prompt(); S.prompt = null; changed(); }

// ------------------------------------------------------------------ abbinamento
const clean = () => { if (!tab) history.replaceState(null, '', location.pathname); };      // il codice non resta nell'indirizzo, tranne dove serve all'icona che si aggiungerà
const TICKETS = 5;                                             // quanti dispositivi può far entrare un invito, al massimo: come in desk/monitor/phone.py
const ticket = (n: number) => n ? `codice ${n}` : 'codice';
export function invitation(text = location.href): Invite | null {
  try {
    const c = (new URL(text.trim()).searchParams.get('c') || '').split('.'), where = c.shift()!, code = c.pop()!, key = c.join('.');
    const url = /^[a-z0-9]{8,40}$/.test(where) ? `https://${where}.supabase.co` : where[0] === '~' ? atob(where.slice(1).replaceAll('-', '+').replaceAll('_', '/')) : null;
    return url && key && code && unb64(code).length === 16 ? { url, key, code } : null;
  } catch { return null; }
}
export async function pair(inv = S.start?.retry || invitation()) {
  if (!inv || S.start?.busy) return;
  S.start = { busy: true }; changed();
  try {
    // Il gettone si inventa qui e si ricorda prima di chiedere: se la risposta si perde, riprovare dà la stessa risposta.
    const old = LS.get('try'), raw = unb64(inv.code), t: Link & Invite = old?.code === inv.code ? old : { ...inv, token: b64u(random(32)) };
    LS.set('try', t);
    let r: any;
    for (let n = 0; !r; n++) {                                 // il primo biglietto che nessuno ha ancora usato
      try { r = await call('pair', { code: b64u(await derive(raw, ticket(n))), name: device() }, t); } catch (e: any) { if (e.status !== 410 || n === TICKETS - 1) throw e; }
    }
    K = { url: t.url, key: t.key, token: t.token, data: b64u(await unbox(await opener(await derive(raw, 'busta')), 'chiave', r.box)) };
    LS.set('link', K); LS.set('try', null); LS.set('docs', null); cache = {}; S.start = null;
    await spare.set(K); clean();
    await take(r.view); beat();
  } catch (e: any) {
    S.start = e.status === 410 ? { title: 'Questo invito non vale più', why: 'È scaduto, oppure ha già fatto entrare tutti i dispositivi per cui valeva. Te ne serve uno nuovo.' }
      : e.status === 409 ? { title: 'Troppi dispositivi', why: 'Il desk ne accetta dieci. Scollegane uno da un altro dispositivo e riprova.', retry: inv }
        : { title: 'Non riesco a collegarmi', why: `${why(e)}. L'invito resta buono: riprova fra poco.`, retry: inv };
    changed();
  }
}
/** Quello che si incolla: in Safari porta ai passi per installarla (a collegarsi sarà l'icona), altrove collega subito. */
export function paste(t: string) {
  const inv = invitation(t);
  if (inv && tab) { history.replaceState(null, '', location.pathname + new URL(t.trim()).search); S.start = null; changed(); } else if (inv) pair(inv); else return false;
  return true;
}
export async function pasteFromClipboard() {
  let t = '';
  try { t = await navigator.clipboard.readText(); } catch { /* negato */ }
  if (!paste(t)) toast(t ? 'Negli appunti non c\'è un invito del desk' : 'Copia prima il link dell\'invito');
}

export const INVITE = { minutes: 15, devices: 3 };             // un link per il computer può finire in un messaggio: dura poco. Tre biglietti, perché due browser sullo stesso PC contano come due
/** Un invito fatto da qui, per collegare un altro dei propri dispositivi. Il codice non passa dal ponte: gli arrivano solo le impronte dei biglietti e la chiave dei dati chiusa in una busta. */
export async function invite(): Promise<string> {
  const k = K!, raw = random(16), m = /^https:\/\/([a-z0-9]+)\.supabase\.co$/.exec(k.url);
  const hashes = await Promise.all([...Array(INVITE.devices)].map(async (_, n) => sha256(b64u(await derive(raw, ticket(n))))));
  await ask('invite', { hashes, box: await box(await derive(raw, 'busta'), 'chiave', unb64(k.data)) });
  return `${location.origin}${location.pathname}?c=${[m ? m[1] : '~' + b64u(new TextEncoder().encode(k.url)), k.key, b64u(raw)].join('.')}`;
}
/** Il ponte in linea può essere di prima che questo comando esistesse. */
export const outdated = (e: any) => e?.status === 400;
export function forget(id?: string) {
  return id ? attempt(call('forget', { id }).then(() => ask('view', { phones: true }))) : attempt(call('forget').then(() => leave('Qui non è rimasto niente. Per tornare serve un invito nuovo.')));
}

// ------------------------------------------------------------------ notifiche
export const canPush = 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window;
export const blocked = () => S.denied || canPush && Notification.permission === 'denied';
export const pushing = () => !!S.me?.on && canPush && Notification.permission === 'granted';
export async function pushOn() {
  if (!canPush) return toast(iOS ? 'Le notifiche funzionano solo dall\'app sulla schermata Home' : 'Questo browser non riceve notifiche');
  if (await Notification.requestPermission() !== 'granted') { S.denied = true; changed(); return; }
  try { await subscribe(); toast('Notifiche attive'); } catch { toast('Il servizio di notifiche non risponde. Riprova fra poco'); }
}
const ready = () => Promise.race([navigator.serviceWorker.ready, new Promise<never>((_, no) => setTimeout(no, 8000, new Error('service worker assente')))]);
const ours = (sub: PushSubscription) => !sub.options?.applicationServerKey || b64u(sub.options.applicationServerKey) === S.link!.push;      // l'iscrizione vale solo per la chiave con cui è stata fatta
async function subscribe() {
  const reg = await ready();
  let sub = await reg.pushManager.getSubscription();
  if (sub && !ours(sub)) { await sub.unsubscribe(); sub = null; }
  sub ??= await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: unb64(S.link!.push) });
  await ask('device', { sub: sub.toJSON() });
  LS.set('sub', sub.endpoint);
}
/** Il sistema può cambiare indirizzo alle notifiche senza dirlo: a ogni apertura si controlla che il desk abbia quello giusto. */
async function checkPush() {
  const had = LS.get('sub');
  if (!canPush || !S.link?.push || Notification.permission !== 'granted' || !S.me?.on && !had) return;
  const sub = await (await ready()).pushManager.getSubscription();
  if (sub && !S.me!.on) await sub.unsubscribe();               // il desk l'ha tolta perché non riceveva più
  if (!S.me!.on || !sub || sub.endpoint !== had || !ours(sub)) await subscribe();
}
export const mute = () => attempt(ask('device', { sub: null }).then(() => { LS.set('sub', null); toast('Spente su questo dispositivo'); }));
export const test = () => attempt(ask('test').then(() => toast(health().old ? 'Arriverà quando il desk torna' : 'In arrivo fra pochi secondi')));
export function topic(name: string, on: boolean) { const prefs = { ...S.me!.prefs, [name]: on }; S.me!.prefs = prefs; changed(); attempt(ask('device', { prefs })); }
/** Letti qui, gli avvisi spariscono anche dalla schermata di blocco. */
export function readAll() {
  LS.set('read', Math.floor(now())); changed();
  navigator.serviceWorker?.getRegistration().then(r => r?.getNotifications?.()).then(ns => ns?.forEach(n => n.close())).catch(() => 0);
}

// ------------------------------------------------------------------ come sta il desk
export type Health = { c: '' | 'good' | 'warn' | 'crit'; t: string; old?: boolean; wait?: boolean; silent?: boolean; live?: boolean };
export function health(): Health {
  const o = S.D.ora, L = S.link, t = now();
  if (S.fail && Date.now() - S.fail > 5000) return { c: '', t: S.why + (o ? `, dati delle ${clock(o.ts)}` : ''), old: true };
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

// ------------------------------------------------------------------ il blocco
/** In un'emergenza il comando non si arrende: riprova finché passa, o finché qualcuno lo annulla. */
export async function halt() {
  if (S.halt) return;
  const mine: Halt = S.halt = { sent: false, err: null }; LS.set('halt', Date.now()); changed();
  while (S.halt === mine && !mine.sent) {
    try { await ask('stop'); mine.sent = true; LS.set('halt', null); if (mine.off) return cancel(); beat(); } catch (e: any) {
      if (e.out) { leave(GONE); return; }
      mine.err = why(e); changed(); await new Promise(r => setTimeout(r, 1500));
    }
  }
  changed();
}
export function cancel() {
  if (S.halt) S.halt.off = true;
  S.halt = null; LS.set('halt', null);
  if (S.stop && !S.stop.taken) attempt(ask('cancel').then(() => toast(S.stop?.taken ? 'Troppo tardi: il desk l\'ha già ricevuto' : 'Comando ritirato')));
  changed();
}

// ------------------------------------------------------------------ avvio
/** Le notifiche e le icone portano a una pagina: chi la sa aprire la registra qui. */
export const gate = { open: (_: string) => { /* prima che ci sia un'interfaccia */ } };
function wake() {
  if (S.reload && !S.halt) { location.reload(); return; }                // c'è una versione nuova: entra quando si esce o si rientra, mai sotto le dita
  if (document.hidden) { clearTimeout(timer); return; }
  (navigator as any).clearAppBadge?.().catch(() => 0); beat();
}
export async function boot(): Promise<boolean> {
  if (keeps && (K ||= await spare.get())) { LS.set('link', K); spare.set(K); }
  if (K) {
    for (const [n, [v, body]] of Object.entries(cache)) try { (S.D as any)[n] = await unseal(n, body); S.V[n] = v; } catch { delete cache[n]; }
    if (location.search && !installed && !tab) history.replaceState(null, '', location.pathname + location.hash);
  }
  const waiting = !!K && Date.now() - LS.get('halt') < 3e5;               // l'app è stata chiusa mentre un blocco aspettava la rete
  if (waiting) halt();
  wake();
  document.addEventListener('visibilitychange', wake); addEventListener('online', beat); addEventListener('pageshow', wake);
  setInterval(() => { if (!document.hidden && K) changed(); }, 15000);
  if ('serviceWorker' in navigator) worker();
  return waiting;
}
async function worker() {
  const had = navigator.serviceWorker.controller, reg = await navigator.serviceWorker.register('sw.js').catch(() => null);
  navigator.serviceWorker.addEventListener('controllerchange', () => { if (had) S.reload = true; });
  navigator.serviceWorker.addEventListener('message', e => gate.open(e.data?.go));
  let asked = Date.now(); document.addEventListener('visibilitychange', () => { if (!document.hidden && Date.now() - asked > 36e5) { asked = Date.now(); reg?.update().catch(() => 0); } });
}
