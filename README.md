# Trading-desk-aggressiva

Un desk che cerca, prova e fa girare strategie su crypto, mercati di previsione, azioni, indici, materie prime e valute.
**Opera solo in paper: prezzi veri, denaro finto.** Nel codice non esiste un modo per mandare ordini reali.

## Partire

Serve una macchina Linux con 4 CPU, 8 GB di RAM (il desk ne usa 1, con la ricerca continua circa 5), 20 GB di disco e [uv](https://docs.astral.sh/uv/). Per metterlo su un server basta un comando: vedi [Sempre acceso](#sempre-acceso).

```bash
git clone <questo repository> ~/trading-desk && cd ~/trading-desk
```
```bash
scripts/setup_envs.sh desk nautilus
```
```bash
envs/desk/bin/python -m desk up
```

Il desk parte senza nessuna chiave. Le prime posizioni arrivano dopo circa tre minuti, quelle del comitato di agenti dopo sei o sette: al primo avvio scarica la sua storia. La dashboard è su <http://127.0.0.1:8787> ed è visibile solo dalla macchina stessa.

La ricerca continua di strategie ha bisogno anche dei dati storici (circa 1 GB, 10 minuti):

```bash
scripts/bootstrap_data.sh
```

## Comandi

| Comando (`envs/desk/bin/python -m desk …`) | Cosa fa |
|---|---|
| `up` | avvia tutto e resta in primo piano; chi muore riparte da solo |
| `down` | ferma tutto e salva lo stato |
| `status` | guadagno, posizioni e strategie in questo momento |
| `kill --motivo "…"` | chiude tutte le posizioni, blocca il desk e dice se ci è riuscito |
| `rearm --motivo "…"` | sblocca dopo un kill, solo a mano e con un motivo; poi `down` e `up`. Dopo una perdita di giornata si può dal giorno dopo |
| `salute` | dice se fra i servizi che dovrebbero girare ne manca qualcuno |
| `telefono` | dà il link e il codice QR per mettere l'app su un telefono |
| `trasloco` | prepara il desk a spostarsi su un'altra macchina e dà il codice; con `--stato` dice a che punto è |
| `arriva` | sulla macchina nuova: riceve il desk. Su un server lo fa già l'installazione |

Il pulsante "Ferma tutto" della dashboard fa la stessa cosa di `kill`: se il comando non arriva, o nessun nodo lo conferma, la pagina lo dice. Anche creare il file `var/KILL` basta.

## L'app sul telefono

Capitale, limiti, posizioni, strategie, avvisi e ogni decisione con il suo motivo, sull'iPhone. Funziona anche su iPad, Android e computer. Si apre a PC spento, manda notifiche e può fermare il desk. Non può farlo ripartire né mandare ordini.

- **L'app** è una pagina che si installa dalla schermata Home. Sono i file di `app/`, senza dati dentro, pubblicati su GitHub Pages.
- **I dati** passano da un piccolo ponte su Supabase, sempre acceso (`cloud/ponte.sql`). Il desk li cifra prima di mandarli: chi gestisce il server non li può leggere, la chiave ce l'hanno solo il desk e i dispositivi collegati.
- **Il nome da cercare** c'è per ogni operazione: nome completo, sigla e la pagina giusta su CoinGecko, Yahoo Finance o Polymarket. I nomi stanno in `desk/monitor/markets.py`; uno non verificato si vede come sigla, e l'app lo dice.
- **Le notifiche** arrivano da Apple, Google o Mozilla, firmate dal desk. Ogni dispositivo sceglie quali ricevere: blocchi ed errori, desk irraggiungibile, strategie, operazioni, rapporto della notte.
- **Se il desk tace** per più di tre minuti, l'avviso lo manda il ponte da solo, anche se la macchina del desk è morta.

### Prepararla, una volta sola

1. Crea un progetto su [supabase.com](https://supabase.com) (basta il piano gratuito) e dai al desk il suo indirizzo e la chiave **pubblicabile**, quella che comincia con `sb_publishable_`:

   ```bash
   envs/desk/bin/python -m desk telefono --prepara https://IL-TUO-PROGETTO.supabase.co sb_publishable_…
   ```
2. Nel SQL Editor del progetto incolla tutto `cloud/ponte.sql`, poi la riga che ha stampato il comando. Contiene solo un'impronta.
3. Ferma e riavvia il desk (`down`, poi `up`), così tutti i processi leggono la chiave.
4. Se usi una tua copia del repository, pubblica anche l'app e scrivi il suo indirizzo in `DESK_APP_URL`. Su GitHub: Settings, Pages, *Deploy from a branch*, ramo `gh-pages`.

   ```bash
   scripts/publish_app.sh
   ```

### Collegare un dispositivo

```bash
envs/desk/bin/python -m desk telefono
```

Inquadra il codice con la fotocamera dell'iPhone e apri il link in Safari. Poi Condividi, *Aggiungi alla schermata Home*, e apri Desk da lì: si collega da sola. Se l'app chiede un invito, copia il link e toccaci *Incolla l'invito*. Vale per cinque dispositivi, perché sull'iPhone Safari e l'icona hanno memorie separate e contano come due, e scade dopo un'ora. Quando si collega qualcuno, gli altri ricevono un avviso. I dispositivi possono essere dieci.

Su Android e sul computer apri il link e premi *Collega il desk*. Se il browser sa installarla, il pulsante è nelle Impostazioni.

Da un dispositivo già collegato se ne aggiunge un altro senza terminale: *Impostazioni*, *Collega un altro dispositivo*. Il link vale 15 minuti.

### Modificare il sito

`app/` si genera da `web/` (React e TypeScript) e non si tocca a mano:

```bash
cd web && npm ci --ignore-scripts && npm run build
```

Le parole semplici stanno in `web/src/core/plain.ts`; i termini del mestiere restano solo dentro *Dettagli tecnici*, e una prova lo controlla. I componenti in `web/src/affectui` sono copie di [affectUI](https://github.com/flohoeller/affectui) (MIT) e non si modificano. Le licenze sono in `app/licenze.txt`.

| Opzione di `telefono` | Cosa fa |
|---|---|
| `--elenco` | i dispositivi collegati e quando sono stati visti |
| `--scollega NOME` | ne toglie uno: da quel momento non vede e non comanda più niente |
| `--prova` | manda una notifica di prova a tutti |

Per togliere il ponte da Supabase bastano le tre righe scritte in cima a `cloud/ponte.sql`.

## Sempre acceso

Su un server il desk lavora giorno e notte, e si segue dal telefono. Serve una Ubuntu 24.04 appena creata, Intel, AMD o ARM, con almeno 2 processori, 4 GB di memoria e 20 GB liberi. Con 8 GB gira anche la ricerca di strategie; con meno resta spenta.

1. Dove il desk gira adesso, prepara il trasloco. Il comando dà un codice:

   ```bash
   envs/desk/bin/python -m desk trasloco
   ```
2. Sul server lancia questo, e quando lo chiede incolla il codice. Senza codice nasce un desk nuovo:

   ```bash
   curl -fsSL https://raw.githubusercontent.com/lolrida/Trading-desk-aggressiva/master/deploy/server.sh -o server.sh && sudo bash server.sh
   ```

Dopo pochi minuti il desk si ferma da una parte e riparte dall'altra, da solo: stesse posizioni, stessa storia, stessi telefoni collegati. Se il server non riesce a partire, continua dov'era. La copia passa dal ponte in cloud, cifrata con il codice: chi ce l'ha può prendersi il desk, quindi trattalo come una password. Serve il ponte dell'app, preparato come [qui sopra](#lapp-sul-telefono).

Sul server i comandi si scrivono dopo `desk`: `desk status`, `desk kill --motivo "…"`, `desk down`, `desk up`. `desk log` mostra cosa succede, `desk aggiorna` controlla subito se c'è una versione nuova.

| Se… | Il server |
|---|---|
| si riavvia, o un pezzo del desk si rompe | riparte da solo da dove era |
| lo spegni tu, con `desk down` | resta spento, anche dopo un riavvio, finché non dai `desk up` |
| unisci una modifica in `master` | la installa entro mezz'ora. Se il desk non resta acceso torna alla versione di prima e ti avvisa. I file di `deploy/` li rinnova solo se rilanci `server.sh` |
| escono correzioni di sicurezza del sistema | le installa da solo, e se serve si riavvia alle 4:20 UTC |
| sparisce | con lo stesso codice il desk riparte su un'altra macchina dall'ultima copia, che ha al massimo un quarto d'ora (l'archivio della ricerca, sei ore). I nastri registrati, dei prezzi e dei premi di Polymarket, restano sulla macchina: non li copia nessuno |

**Gratis per 90 giorni su Google Cloud.** Attiva la [prova gratuita](https://console.cloud.google.com/freetrial): Google dà 300 dollari di credito, e alla fine spegne tutto senza addebiti. Poi apri il [terminale di Google](https://shell.cloud.google.com/?show=terminal), che sta nel browser, e lancia:

```bash
curl -fsSL https://raw.githubusercontent.com/lolrida/Trading-desk-aggressiva/master/deploy/google.sh -o google.sh && bash google.sh
```

Chiede il codice del trasloco, crea la macchina con il desk dentro e mostra a che punto è. Costa circa 65 dollari al mese, coperti dal credito: su un conto già a pagamento si pagano, e per questo chiede conferma. Prima che i 90 giorni finiscano, sposta il desk altrove con lo stesso codice. Nella console di Google non premere il pulsante «Attiva»: trasforma la prova in un conto a pagamento.

**Gratis su Oracle Cloud.** Oracle regala una macchina ARM con 2 processori e 12 GB di memoria, e al desk basta. Questo la crea con il desk dentro, senza mai superare quello che è gratuito. Spesso non c'è posto: riprova da solo finché non se ne libera uno. Prima serve una chiave API di Oracle in `~/.oci/config` (*User settings*, *API keys*, *Add API key*).

```bash
envs/desk/bin/python deploy/oracle.py crea
```

Per non aspettare aggiungi `--credito`: è una macchina Intel o AMD pagata dai 300 dollari di prova che Oracle dà per 30 giorni. La carta non viene toccata, e se il conto è a pagamento il comando si rifiuta. Alla fine della prova Oracle la cancella: prima di allora rilancia `crea` con lo stesso codice, e quando si libera la macchina gratuita il desk ci si sposta.

Il desk gira con un utente senza privilegi, che può scrivere solo in `/home/desk`, e non apre nessuna porta verso l'esterno. Per vedere la dashboard dal tuo computer:

```bash
ssh -L 8787:127.0.0.1:8787 utente@server
```

Per toglierlo:

```bash
sudo systemctl disable --now trading-desk trading-desk-aggiorna.timer; sudo userdel -r desk; sudo rm -rf /etc/trading-desk /usr/local/lib/trading-desk /usr/local/bin/desk /etc/systemd/system/trading-desk* /etc/apt/apt.conf.d/60trading-desk
```

Su un computer di casa con Linux, invece, basta un servizio del proprio utente:

```bash
mkdir -p ~/.config/systemd/user && cp deploy/trading-desk.service ~/.config/systemd/user/
```
```bash
systemctl --user enable --now trading-desk && sudo loginctl enable-linger $USER
```

Lo spazio su disco ha un tetto. Il nastro dei prezzi tiene gli ultimi 4 GB, circa quattro giorni (si cambia con `DESK_TAPE_GB` in `.env`). I log girano a 20 MB. Il registro delle decisioni si comprime dopo due giorni e resta per un anno. Sotto i 2 GB liberi arriva un avviso; sotto 0,3 GB scatta il kill-switch, perché lo stato non si potrebbe più salvare.

## Chiavi

Copia `.env.example` in `.env` e compila solo ciò che ti serve. Sono tutte facoltative.

| Chiave | A cosa serve |
|---|---|
| Supabase | l'app sul telefono: le chiavi le scrive `telefono --prepara` |
| Telegram o Discord | avvisi in chat: kill-switch, limiti superati, nodi fermi o senza prezzi, segnali che non si calcolano più, e ogni notte il rapporto della giornata |
| Alpaca, conto **di prova** | accende la strategia sul funding azionario. Le chiavi di un conto reale vengono rifiutate |
| OANDA, conto **practice** | prezzi e ordini di prova sul forex. Oggi nessuna strategia sul forex ha superato le prove: il nodo ascolta e basta |
| Anthropic, Tauric o altri modelli | pareri di agenti linguistici, sempre in ombra: mai ordini |

I nodi Alpaca e OANDA partono da soli appena le chiavi compaiono nel file. Per gli avvisi serve un `down` e un `up`: all'avvio arriva un messaggio che dice quali canali funzionano. Le istruzioni per ottenere le chiavi di Telegram e Discord sono in `.env.example`.

## Limiti di rischio

Sono scritti in [`desk/core/limits.py`](desk/core/limits.py), non in un file di configurazione. Da fuori si possono solo stringere. Ogni nodo li applica al proprio capitale. Il kill-switch invece è comune: se scatta in un nodo, si fermano tutti.

| Limite | Valore | Cosa succede |
|---|---|---|
| Perdita di giornata | 2% | le nuove posizioni si dimezzano |
| Perdita di giornata | 4% | kill-switch |
| Calo dal massimo | 15% | kill-switch; dopo il riarmo si misura dal capitale di quel momento |
| Rischio totale agli stop | 10% del capitale | ordine ridotto o rifiutato |
| Leva lorda | 6x (crypto 4x, valute 6x, indici 5x, azioni 3x) | ordine ridotto o rifiutato |
| Perdita di giornata di una strategia | 2% | quella strategia si ferma fino a domani |
| Oscillazione giornaliera stimata | 1,2% | tutte le taglie delle strategie qui sotto scendono in proporzione |
| Mercato di previsione singolo | 3% del capitale | ordine ridotto o rifiutato |
| Ordini impazziti, dati fermi, conti che non tornano, disco pieno | – | kill-switch |

Il freno sull'oscillazione ([`desk/core/brake.py`](desk/core/brake.py)) riduce e basta, non alza mai una taglia. Guarda come si sono mosse nell'ultimo anno le quattro strategie del nodo Hyperliquid che tengono posizioni per giorni: tendenza, formule, squadra di agenti e rimbalzo. L'anno di partenza viene dallo storico (`config/freno.json`, scritto da `python -m desk.research.brake --scrivi`), poi lo sostituiscono i giorni veri. Chi non ha uno storico non entra nella stima, ma si riduce con gli altri.

Un controllore separato (`watchdog`) rilegge tutto da fuori e può far scattare il blocco anche se un nodo è bloccato.

Il kill-switch cancella gli ordini, chiude tutto e resta scattato anche dopo un riavvio. Nelle prove del 22/12/2026, in paper:

| Situazione | Tempo per chiudere tutto |
|---|---|
| desk in funzione, 14 posizioni su due mercati | 0,6 secondi |
| nodi uccisi di colpo, kill dato mentre erano spenti, 22 posizioni | 13 secondi, riavvio compreso |

Se dopo 30 secondi resta aperto qualcosa, arriva un avviso. Le azioni si possono vendere solo a borsa aperta: a borsa chiusa la vendita resta in coda per l'apertura.

## Strategie in campo

| Strategia | Idea | Stato |
|---|---|---|
| Segue la tendenza | segue la forza relativa fra le crypto più scambiate | confermata su dati mai visti |
| Squadra di agenti | sei agenti votano su Bitcoin ed Ether una volta al giorno | taglia ridotta |
| Formule automatiche | formule trovate dalla ricerca automatica | taglia ridotta |
| Rimbalzo dai crolli | compra i crolli estremi, quasi sempre ferma | al massimo 0,2 volte il capitale |
| Premi Polymarket | quota sui mercati di previsione che pagano la liquidità | taglia ridotta |
| Compra e rivendi | quota fra due mercati dello stesso titolo, più lontano quando il prezzo corre | non dimostrato, taglia minima |
| Interessi sulle azioni | vende il perpetual e compra l'azione vera, incassa il funding | aspetta le chiavi Alpaca |

Tendenza, squadra di agenti e formule non hanno fretta: mettono l'ordine in coda al miglior prezzo, dove la commissione è un terzo, e dopo dieci minuti comprano o vendono a mercato quello che manca. Chi deve uscire per un limite, il kill-switch o un segnale scaduto va a mercato subito.

Una strategia può avere due gambe in due nodi diversi, come il funding azionario. In quel caso i limiti di perdita guardano le due gambe insieme.

## Come una strategia arriva a operare

1. **Ricerca** su dati storici, con commissioni, slippage e funding.
2. **Prove più dure:** costi moltiplicati, esecuzione in ritardo, periodi mai guardati. Si contano tutti i tentativi: più idee si provano, più alta è la soglia.
3. **Paper a un quarto o a metà della size.** La size sale solo se i risultati dal vivo superano una soglia statistica che resta valida anche guardandola ogni giorno. Se peggiorano, scende da sola. Se cambiano i parametri, le prove ripartono da zero.

Le idee provate, comprese quelle bocciate, sono in [`config/ricerca.json`](config/ricerca.json) e nella dashboard.

## Cartelle

| Cartella | Contenuto |
|---|---|
| `desk/core` | rischio, contabilità, kill-switch, allocazione, registro delle decisioni |
| `desk/nt` | nodo Hyperliquid su NautilusTrader (crypto, azioni, indici, materie prime e valute come perpetual) |
| `desk/poly` | nodo Polymarket |
| `desk/brokers` | nodi Alpaca e OANDA, solo conti di prova |
| `desk/strategies`, `desk/signals` | strategie e calcolo dei segnali |
| `desk/swarm` | agenti: funding, flussi, volatilità, notizie, probabilità |
| `desk/research` | verifiche storiche e fabbrica automatica di strategie |
| `desk/bridges` | ponti con gli altri strumenti |
| `desk/monitor`, `desk/ops` | dashboard, avvisi, controllore, supervisore, collegamento con il telefono |
| `app`, `cloud` | l'app per il telefono e il ponte da cui prende i dati |
| `var` | stato, log, registro di ogni decisione con il motivo (`var/journal`). Non finisce nel repository |

## Lavorarci con Claude Code

Aprendo il repository con Claude Code, [`CLAUDE.md`](CLAUDE.md) e le skill in `.claude/skills` si caricano da soli. Le skill sono fogli di istruzioni presi da altri progetti, copiati senza modifiche a una versione fissata, ognuno con la sua licenza.

| Skill | Da | Quando si usa |
|---|---|---|
| test-driven-development, debugging-and-error-recovery, security-and-hardening, source-driven-development | [addyosmani/agent-skills](https://github.com/addyosmani/agent-skills) | da sola, quando serve |
| playwright-cli | [microsoft/playwright-cli](https://github.com/microsoft/playwright-cli) | da sola, per provare la dashboard in un browser vero. Quando è attiva, i comandi di Playwright partono senza chiedere conferma |
| spec-driven-development, planning-and-task-breakdown, constraint-driven-development | [addyosmani/agent-skills](https://github.com/addyosmani/agent-skills) | a richiesta, scrivendo `/` e il nome |
| humanizer | [blader/humanizer](https://github.com/blader/humanizer) | a richiesta, sui testi in inglese |

Altre raccolte, che al desk non servono, restano spente e si accendono per nome: Stripe, Supabase, Expo, scroll-craft, HyperFrames, OpenSEO e Google Workspace.

```bash
python3 scripts/skills.py
```
```bash
python3 scripts/skills.py attiva supabase
```

`scripts/check.sh` passa tutti i controlli: codice, copie delle skill e prove.

## I 20 progetti di partenza

Ognuno sta nel proprio ambiente. Si installano per nome, per esempio `scripts/setup_envs.sh freqtrade jesse`, e si provano con `scripts/smoke.sh`.

| Progetto | Come è usato |
|---|---|
| nautilus_trader | motore del nodo Hyperliquid, registratore dei prezzi, prove sul nastro registrato |
| vectorbt | prove di massa e riscrittura indipendente del momentum |
| Lean | rifà il momentum con i propri conti di funding, margine e lotti |
| jesse | rifà il comitato di agenti su candele da un minuto |
| zipline-reloaded | rifà la regola sulle azioni |
| freqtrade, che dentro usa ccxt | tiene in simulazione le stesse posizioni del desk |
| hummingbot | market making in simulazione |
| yfinance | storia dei prezzi delle azioni |
| Kronos, Qlib | modelli di previsione: provati e bocciati |
| TradingAgents, ai-hedge-fund, Vibe-Trading | installati, aspettano la chiave di un modello linguistico |
| RD-Agent | installato, aspetta una chiave e Docker |
| alpaca-mcp-server | installato, aspetta le chiavi Alpaca |
| OpenBB | installato e funzionante, ma nessuna strategia ne ha bisogno |
| flint | non usato: fermo al 2019 e pensato per Spark |
| agent_skills (Jane Street) | non usato: contiene un tutor per studiare, niente sul trading |
| advisor-center-agent-skills (BlackRock) | non usato: serve un account riservato ai consulenti finanziari |

## Limiti da conoscere

- A server spento o sospeso il desk non controlla niente: gli stop e il kill-switch tornano ad agire solo quando riparte. Con l'app collegata il telefono lo dice dopo tre minuti, ma non può farci niente: serve una macchina sempre accesa. Al ritorno le posizioni si valutano ai prezzi del momento, il funding delle ore saltate si paga con i tassi veri e arriva un avviso con la durata dell'assenza.
- Il paper non vede la reazione degli altri: quando offriamo prezzi noi, i risultati veri saranno peggiori.
- I premi di Polymarket sono una stima fatta con la loro formula pubblica, non un pagamento ricevuto.
- Polymarket non accetta nuove posizioni da vari paesi, Italia compresa ([elenco ufficiale](https://docs.polymarket.com/api-reference/geoblock)). Il paper legge solo dati pubblici, ma da un server in Italia il sito può essere irraggiungibile: in quel caso arriva un avviso e gli altri mercati lavorano lo stesso.
- NautilusTrader 2 è una versione candidata: gli autori sconsigliano di usarla con denaro vero.
- L'app mostra gli ultimi numeri ricevuti: a desk spento si apre lo stesso e dice di che ora sono. Un comando di blocco mandato intanto viene eseguito appena il desk torna.
- Sull'iPhone le notifiche richiedono iOS 16.4 e l'app aperta dalla schermata Home, non da Safari. Chi ha in mano il telefono sbloccato vede il desk e può fermarlo.
- Un progetto gratuito di Supabase va in pausa dopo una settimana senza richieste: succede solo se il desk resta spento così a lungo, e si riaccende dal loro sito.
- Le pagine GitHub di uno stesso account condividono la memoria del browser: non pubblicare accanto all'app pagine scritte da altri.
- Passare al denaro reale richiede codice che oggi non c'è, oltre a una frase scritta a mano da una persona, almeno una strategia confermata e il kill-switch a posto. Prima vanno verificate le regole del tuo paese su leva, exchange e mercati di previsione.
