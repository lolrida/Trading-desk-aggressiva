// Le parole semplici. Il desk scrive per chi lo ha costruito; qui ogni cosa è detta per chi non ha mai fatto trading. Il testo originale resta in «Dettagli tecnici».
import type { Entry, Strategy } from './desk';
import { many, num, pct, usd } from './format';

// ------------------------------------------------------------------ cosa fa ogni strategia: una riga per gli elenchi, due frasi per il dettaglio
export const ABOUT: Record<string, { line: string; how: string; risk: string }> = {
  momentum: { line: 'Compra le crypto più forti, punta contro le deboli',
    how: 'Confronta le crypto più scambiate. Punta al rialzo su quelle che vanno forte e al ribasso su quelle che restano indietro.', risk: 'Perde quando il mercato cambia direzione all\'improvviso.' },
  poly_lp: { line: 'Tiene offerte su Polymarket e incassa premi',
    how: 'Polymarket è un sito dove si scommette su cosa succederà nel mondo, e paga un premio a chi tiene sempre offerte di acquisto e di vendita. Il desk le tiene e prende il premio.', risk: 'Perde se arriva una notizia e il prezzo salta prima che ritiri le offerte.' },
  xmm: { line: 'Compra e rivende la stessa azione fra due mercati',
    how: 'La stessa azione, per esempio Nvidia, ha prezzi un po\' diversi su due mercati. Il desk si mette in mezzo e prova a guadagnare la piccola differenza, tante volte.', risk: 'Perde se il prezzo corre più veloce di lui.' },
  fabbrica: { line: 'Usa formule trovate da un programma',
    how: 'Un programma inventa formule, le prova sul passato con i costi veri e tiene solo quelle che resistono. Qui lavorano le promosse.', risk: 'Una formula che andava bene ieri può smettere di funzionare.' },
  sciame: { line: 'Sei agenti votano su Bitcoin ed Ether',
    how: 'Ogni agente guarda una cosa diversa, per esempio i soldi che entrano nel mercato. Votano, e il desk segue la maggioranza su Bitcoin ed Ether.', risk: 'Perde quando la maggioranza sbaglia.' },
  rimbalzo: { line: 'Compra dopo un crollo e aspetta la risalita',
    how: 'Quando una crypto crolla in modo estremo spesso recupera un po\'. Il desk compra in quel momento e rivende alla ripresa. Resta ferma quasi sempre.', risk: 'Perde se il crollo continua.' },
  ombra: { line: 'Agenti nuovi, ancora sotto esame',
    how: 'I loro voti si contano, ma non muovono soldi. Chi indovina abbastanza volte viene promosso e comincia a lavorare.', risk: 'Finché nessuno viene promosso non rischia niente.' },
  carry: { line: 'Incassa interessi da chi punta sulle azioni',
    how: 'Chi scommette al rialzo su un\'azione paga interessi a chi sta dall\'altra parte. Il desk li prende e intanto compra l\'azione vera, così il prezzo non conta.', risk: 'Se gli interessi scendono, guadagna meno.' },
};

const PART: [number, string][] = [[0, 'non usa soldi'], [.25, 'usa un quarto dei soldi previsti'], [.5, 'usa metà dei soldi previsti'], [1, 'usa tutti i soldi previsti'], [2, 'usa il doppio dei soldi previsti']];
/** Quanta parte dei suoi soldi usa una strategia. */
export const part = (m: number) => PART.find(([x]) => Math.abs(x - m) < .005)?.[1] ?? `usa il ${pct(m, 0)} dei soldi previsti`;
const STAGE: Record<string, string> = { BENCHED: 'Non andava bene, quindi è in pausa.', INCUBATION: 'Ha appena iniziato: se guadagna ne userà di più.', PROBATION: 'I primi segnali sono buoni, ma servono altre prove.', CONFIRMED: 'Ha dimostrato di guadagnare.', SCALED: 'Ha dimostrato a lungo di guadagnare.' };
export const standing = (s: Strategy) => `${part(s.mult)[0].toUpperCase()}${part(s.mult).slice(1)}. ${STAGE[s.stage] || ''}`.trim();

// ------------------------------------------------------------------ le protezioni, con i nomi che dà loro il desk
export const GUARDS: Record<string, { title: string; say: (max: string) => string }> = {
  'Perdita di giornata': { title: 'Perdita di oggi', say: m => `Se in un giorno perde il ${m}, il desk vende tutto e si ferma da solo.` },
  'Calo dal massimo': { title: 'Discesa dal punto più alto', say: m => `Se il capitale scende del ${m} rispetto al suo massimo, il desk vende tutto e si ferma da solo.` },
  'Rischio agli stop': { title: 'Se andasse male tutto insieme', say: m => `Ogni investimento ha una perdita massima, poi viene chiuso. Questa è la somma di tutte: arrivata al ${m}, il desk non compra altro.` },
  'Leva lorda': { title: 'Soldi in gioco', say: m => `Il valore di tutti gli investimenti rispetto al capitale. Arrivato a ${m} volte, il desk non compra altro.` },
};
export type Calm = 'good' | 'warn' | 'bad';
export const calm = (r: number): [Calm, string] => r > .75 ? ['bad', 'Vicino al massimo'] : r > .5 ? ['warn', 'Da tenere d\'occhio'] : ['good', 'Tranquillo'];

// ------------------------------------------------------------------ il motivo di una decisione
const REASONS: [RegExp, string | ((m: RegExpExecArray) => string)][] = [
  [/^\w+: peso ([+-])([\d.]+)%/, m => +m[2] === 0 ? 'Non le serve più' : `Vuole puntarci il ${num(+m[2], 1)}% dei suoi soldi, al ${m[1] === '+' ? 'rialzo' : 'ribasso'}`],
  [/^quota a [\d.]+ bps/, 'Offre il suo prezzo e aspetta chi lo accetta'],
  [/^copro l'inventario/, 'Pareggia le operazioni già fatte, per non dipendere dal prezzo'],
  [/^stop: /, 'Stava perdendo troppo: ha chiuso'],
  [/^segnale scaduto/, 'La previsione era vecchia: meglio chiudere'],
  [/^pesi vecchi/, 'Non arrivano previsioni nuove: chiude per prudenza'],
  [/^quota per premi/, 'Tiene un\'offerta aperta per incassare il premio'],
  [/^chiudo l'inventario/, 'Vende quello che le era rimasto'],
  [/^kill-switch/i, 'Blocco totale: chiude tutto'],
  [/^quota vecchia/, 'Il prezzo ricevuto era vecchio: meglio non fidarsi'],
  [/^troppi ordini/, 'Troppi ordini tutti insieme: rallenta'],
  [/già in chiusura/, 'Era già in chiusura'],
  [/^spazio residuo/, 'Avrebbe superato i limiti di sicurezza'],
  [/^NOTIONAL_BELOW_MINIMUM/, 'L\'ordine era troppo piccolo per questo mercato'],
  [/^il mid (si è spostato|è saltato)|^nell'ultima ora il prezzo/, 'Il prezzo si è mosso: ritira l\'offerta e aspetta che si calmi'],
  [/^mercato in uscita|^non rende più/, 'Il premio non vale più il rischio'],
  [/^premio \$/, 'Il premio vale il rischio'],
  [/^mid assente/, 'Il prezzo non è affidabile'],
  [/^parametri cambiati/, 'La strategia è stata modificata: ricomincia le prove da capo'],
  [/^edge netto negativo/, 'Nelle ultime prove ha perso soldi'],
  [/^drawdown di strategia/, 'Ha perso più del permesso'],
  [/^edge confermato|^edge netto confermato/, 'Le prove confermano che guadagna'],
  [/^edge probabile|^evidenza storica/, 'Sembra guadagnare, ma le prove sono ancora poche'],
  [/^edge non dimostrato/, 'Non ha ancora dimostrato di guadagnare'],
  [/^stato precedente ricaricato/, 'Ha ripreso da dove era rimasto'],
  [/^nodo .*fermato/, ''],
  [/^nodo .*in avvio/, 'Prezzi veri, soldi simulati'],
];
/** Il motivo detto semplice; niente, se il desk ha scritto qualcosa che qui non si conosce. */
export function because(reason?: string): string | null {
  for (const [re, say] of REASONS) { const m = re.exec(reason || ''); if (m) return typeof say === 'string' ? say : say(m); }
  return null;
}
/** Le decisioni che non sono un acquisto o una vendita: come si intitolano. */
export const HEAD: Record<string, string> = {
  risk_deny: 'Ordine bloccato', reject: 'Ordine rifiutato', cancel: 'Offerta ritirata', flatten: 'Chiude tutto', boot: 'Il desk si accende', shutdown: 'Il desk si spegne', resume: 'Il desk riprende',
  market_in: 'Nuovo mercato', market_out: 'Lascia il mercato', income: 'Premi ricevuti', settle: 'Scommessa conclusa', convert: 'Quote riscosse', jump: 'Prezzo saltato', nervous: 'Mercato agitato', universe: 'Nuovo mercato',
  stale_signal: 'Previsione vecchia', error: 'Errore', strategy_stop: 'Ferma fino a domani', orphan: 'Investimento da sistemare', day_roll: 'Nuovo giorno', missing_instruments: 'Mercato non disponibile',
};
export const spent = (e: Entry) => `Per ${usd(e.qty! * e.px!)}`;
export const planned = (n: number) => n ? `Vuole tenere ${many(n, 'investimento', 'investimenti')}` : 'Per ora non compra niente';

/** Le parole del mestiere rimaste dentro una frase del desk. */
const WORDS: [RegExp, string][] = [[/kill-switch/gi, 'blocco totale'], [/\bequity\b/gi, 'capitale'], [/\bposizioni aperte\b/g, 'investimenti aperti'], [/\bin quel tempo stop e blocco totale\b/gi, 'in quel tempo le protezioni']];
export const reword = (s: string) => WORDS.reduce((a, [re, to]) => a.replace(re, to), s);

// ------------------------------------------------------------------ le sigle dei mercati più comuni
export const TICKERS: Record<string, string> = {
  BTC: 'Bitcoin', ETH: 'Ether', SOL: 'Solana', BNB: 'BNB', XRP: 'XRP', DOGE: 'Dogecoin', ADA: 'Cardano', AVAX: 'Avalanche', LINK: 'Chainlink', LTC: 'Litecoin', NEAR: 'Near', ZEC: 'Zcash', HYPE: 'Hyperliquid', STRK: 'Starknet', ENA: 'Ethena',
  VVV: 'Venice', LIT: 'Lighter', kPEPE: 'Pepe', PUMP: 'Pump.fun', TRUMP: 'Trump coin', SUI: 'Sui', AAVE: 'Aave', UNI: 'Uniswap', TAO: 'Bittensor', FARTCOIN: 'Fartcoin',
  NVDA: 'Nvidia', AAPL: 'Apple', MSFT: 'Microsoft', GOOGL: 'Google', AMZN: 'Amazon', META: 'Meta', TSLA: 'Tesla', AMD: 'AMD', MU: 'Micron', SNDK: 'SanDisk', NBIS: 'Nebius', SKHX: 'SK Hynix',
};
