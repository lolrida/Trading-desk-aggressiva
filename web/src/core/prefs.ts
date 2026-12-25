// Come piace vederlo a chi lo usa: intervallo del grafico, ordine delle tabelle. Resta su questo dispositivo.
import { changed } from './desk';
import { LS } from './memory';

type Prefs = { range: string; sort: 'valore' | 'guadagno'; tables: Record<string, [string, 1 | -1]> };
export const P: Prefs = { range: '24', sort: 'valore', tables: {}, ...(LS.get('ui') || {}) };
export function prefer(x: Partial<Prefs>) { Object.assign(P, x); LS.set('ui', P); changed(); }

/** I filtri delle pagine: valgono finché il sito resta aperto. */
export const F = { strat: '', side: '', find: '', log: '', logFind: '', shown: 60 };
export function filter(x: Partial<typeof F>) { Object.assign(F, x); changed(); }
