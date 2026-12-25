// La memoria del dispositivo. I nomi sono quelli di sempre: chi era già collegato resta collegato.

export const LS = {
  get(k: string): any { try { return JSON.parse(localStorage.getItem('desk.' + k)!); } catch { return null; } },
  set(k: string, v: unknown) { try { if (v == null) localStorage.removeItem('desk.' + k); else localStorage.setItem('desk.' + k, JSON.stringify(v)); } catch { /* memoria piena o negata: si va avanti con quello che c'è */ } },
};
/** Qualche browser non salva niente, e non lo dice. */
export const keeps = (() => { LS.set('prova', 1); const ok = LS.get('prova') === 1; LS.set('prova', null); return ok; })();

/** Una seconda copia del collegamento, in un altro cassetto. Se iOS riapre l'app con la memoria vuota, senza questa sembrerebbe un dispositivo mai visto. */
export const spare = {
  async get() { try { return await (await (await caches.open('collegamento')).match('link'))!.json(); } catch { return null; } },
  async set(v: unknown) { try { if (v) await (await caches.open('collegamento')).put('link', new Response(JSON.stringify(v))); else await caches.delete('collegamento'); } catch { /* basta la prima */ } },
};
