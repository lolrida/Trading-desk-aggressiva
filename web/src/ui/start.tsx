// Collegarsi: la prima apertura, l'icona da mettere sulla schermata Home, l'invito per un altro dispositivo.
import { useEffect, useState, type ReactNode } from 'react';
import { TextField } from '../affectui/text-field-clean';
import { INVITE, S, device, iOS, iPhone, installed, invitation, invite, outdated, pair, paste, pasteFromClipboard, tab, toast } from '../core/desk';
import { keeps } from '../core/memory';
import { Icon, type IconName } from './icons';
import { Act, Mark } from './kit';

const Step = ({ icon, title, children }: { icon: IconName; title: ReactNode; children?: ReactNode }) => <li><Mark icon={icon} /><span><b>{title}</b>{children && <span>{children}</span>}</span></li>;

/** Sull'iPhone gli appunti si leggono con un tocco. Su un computer è più comodo il campo, che legge da solo quello che ci si incolla. */
function Paste({ main }: { main?: boolean }) {
  const [t, set] = useState(''), [bad, setBad] = useState(false), use = (x: string) => { set(x); setBad(!!x.trim() && !paste(x)); };
  if (iOS) return <Act data-wide variant={main ? 'primary' : 'secondary'} icon={<Icon name="paste" />} onClick={pasteFromClipboard}>Incolla l'invito</Act>;
  return <TextField className="field" label="Link dell'invito" placeholder="Incollalo qui" value={t} onChange={e => use(e.target.value)} error={bad ? 'Questo non è un invito del desk' : undefined} autoComplete="off" spellCheck={false} />;
}

function Card({ title, text, children }: { title: string; text: string; children?: ReactNode }) {
  return <main className="start"><img src="icons/192.png" alt="" width={72} height={72} /><h1>{title}</h1><p>{text}</p>{children}</main>;
}
const Terminal = () => <p className="say">Oppure dal terminale del server: <code>desk telefono</code></p>;

export function Start() {
  const inv = invitation(), s = S.start || {}, alone = !!inv && installed && !S.start;
  useEffect(() => { if (alone) pair(inv); }, [alone]);         // l'icona sulla schermata Home si collega da sé
  if (s.busy || alone && keeps) return <Card title="Mi collego al desk…" text="Un momento." />;
  if (!keeps) return <Card title="Il browser non mi lascia salvare" text="Il collegamento si perderebbe a ogni apertura, e con lui l'invito."><p className="say">{iOS ? 'Nelle Impostazioni, alla voce Safari › Avanzate, spegni «Blocca tutti i cookie» e riapri l\'app.' : 'Permetti i cookie per questo sito, oppure esci dalla navigazione privata, e riapri la pagina.'}</p></Card>;
  if (s.why) return <Card title={s.title!} text={s.why}>{s.retry ? <Act data-wide variant="primary" onClick={() => pair()}>Riprova</Act>
    : <><p className="say">Creane uno da un dispositivo già collegato, in Impostazioni › Collega un altro dispositivo. Poi copialo e incollalo qui.</p><Paste main /><Terminal /></>}</Card>;
  if (inv && tab) return <Card title="Mettila sulla schermata Home" text="Da lì funziona come un'app vera, con le notifiche. Bastano tre tocchi.">
    <ol className="how"><Step icon="share" title="Tocca Condividi">Se non lo vedi, è dentro il menu con i tre puntini</Step><Step icon="add" title="Scegli «Aggiungi alla schermata Home»">Se non c'è, apri prima questa pagina in Safari</Step><Step icon="phone" title="Apri Desk dalla schermata Home">Si collega da sola</Step></ol>
    <Act data-wide onClick={() => pair()}>Usala qui, senza notifiche</Act></Card>;
  if (inv) return <Card title="Collega questo dispositivo" text={`Vedrai il tuo desk su questo ${device()}. Se stai collegando il telefono, apri lo stesso invito da lì.`}><Act data-wide variant="primary" onClick={() => pair()}>Collega il desk</Act></Card>;
  return <Card title="Trading desk" text="Quanto guadagna il tuo desk, cosa sta facendo e quando qualcosa non va. Per collegarlo serve un invito personale.">
    <ol className="how"><Step icon={iPhone ? 'laptop' : 'phone'} title="Apri il desk dove è già collegato">Impostazioni › Collega un altro dispositivo</Step><Step icon="share" title="Mandati il link">Con un messaggio, AirDrop o la posta</Step><Step icon="paste" title="Aprilo qui, o incollalo sotto" /></ol><Paste /><Terminal /></Card>;
}

/** Il link per un altro dei propri dispositivi. */
export function Invite() {
  const [link, set] = useState(''), [err, setErr] = useState<'' | 'rete' | 'ponte'>(''), [busy, setBusy] = useState(false);
  const make = async () => { setBusy(true); setErr(''); try { set(await invite()); } catch (e) { setErr(outdated(e) ? 'ponte' : 'rete'); } finally { setBusy(false); } };
  const send = async () => { try { await navigator.share({ title: 'Il mio desk', url: link }); } catch (e: any) { if (e?.name !== 'AbortError') toast('Condivisione non riuscita: copia il link'); } };
  if (err === 'ponte') return <><p className="say">Il ponte che collega i dispositivi è di una versione precedente e non sa ancora farlo da qui. Per ora il link lo dà il terminale del server:</p><p className="say"><code>desk telefono</code></p></>;
  if (!link) return <>
    <p className="say">Crea un link e aprilo sull'altro dispositivo: PC, tablet o un altro telefono. Vale {INVITE.minutes} minuti.</p>
    <p className="say">Chi lo apre vede tutto il desk e può fermarlo: mandalo solo a te. Quando si collega qualcuno, gli altri tuoi dispositivi ricevono un avviso.</p>
    {err && <p className="say bad" role="alert">Non è partito: controlla la rete e riprova.</p>}
    <Act data-wide variant="primary" loading={busy} data-autofocus onClick={make}>Crea il link</Act>
  </>;
  return <>
    <TextField className="field" label="Il link" value={link} readOnly copyable hint={`Vale ${INVITE.minutes} minuti. Su un iPhone, aprilo in Safari e poi aggiungi Desk alla schermata Home.`} onFocus={e => e.currentTarget.select()} />
    {'share' in navigator && <Act data-wide variant="primary" icon={<Icon name="share" />} onClick={send}>Condividi il link</Act>}
  </>;
}
