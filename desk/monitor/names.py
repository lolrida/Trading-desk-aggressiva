"""Come si chiamano le cose per chi legge, nelle notifiche e nell'app. Gli stessi nomi della dashboard: tests/test_phone.py controlla che non si allontanino."""
from __future__ import annotations

from ..core.limits import CLASS_LIMITS as C
from ..core.limits import DESK_LIMITS as D
from . import markets

# L'ordine conta: ogni strategia ha sempre lo stesso colore, qualunque sia la classifica.
STRATEGIES = {"momentum": "Segue la tendenza", "poly_lp": "Premi Polymarket", "xmm": "Compra e rivendi", "fabbrica": "Formule automatiche", "sciame": "Squadra di agenti",
              "rimbalzo": "Rimbalzo dai crolli", "ombra": "Agenti in prova", "carry": "Interessi sulle azioni"}
MAKERS = ("xmm", "poly_lp")          # quotano di continuo: i loro eseguiti sono migliaia e non fanno notizia uno per uno
AGENTS = {"stablecoin": ["Dollari digitali", "quanti ne entrano nel mercato"], "exchange_flow": ["Flussi agli exchange", "monete spostate per essere vendute"], "crowding": ["Affollamento", "quanti puntano tutti dalla stessa parte"],
          "vol_premium": ["Paura", "quanto il mercato teme sbalzi"], "us_demand": ["Acquisti dagli Stati Uniti", "quanto comprano gli americani"], "dollar_liquidity": ["Dollari in circolazione", "quanti ne girano nell'economia"],
          "order_flow": ["Compratori e venditori", "chi ha più fretta in questo momento"], "odds": ["Scommesse", "cosa prevede chi scommette"], "news": ["Notizie", "titoli dei giornali"], "giudice": ["Giudice", "Claude, sul quadro d'insieme"]}
KINDS = {"order": "ordine", "fill": "eseguito", "cancel": "annullato", "reject": "rifiutato", "risk_deny": "fermato dal rischio", "dust": "resto minuscolo", "ghost": "ordine già finito", "signal": "segnale", "stale_signal": "segnale scaduto",
         "universe": "nuovo strumento", "market_in": "mercato aggiunto", "market_out": "mercato tolto", "boot": "avvio", "shutdown": "spento", "resume": "ripresa", "episode": "operazione chiusa",
         "allocator": "taglia", "brake": "freno", "alpha_start": "strategia attiva", "strategy_stop": "strategia ferma", "flatten": "chiusura", "income": "premio", "settle": "mercato risolto",
         "convert": "coppia convertita", "jump": "salto di prezzo", "nervous": "mercato agitato", "day_roll": "nuovo giorno", "funding": "funding", "orphan": "posizione orfana",
         "error": "errore", "missing_instruments": "strumento assente"}
VERDICTS = {"paper": ["ok", "In uso"], "chiavi": ["wa", "In attesa"], "no": ["cr", "Scartata"]}
STAGES = {"BENCHED": "In pausa", "INCUBATION": "Appena partita", "PROBATION": "In prova", "CONFIRMED": "Confermata", "SCALED": "A pieno regime"}
FACTORY = [["RICERCA", "Scartate in ricerca"], ["VUOTA", "Senza posizioni"], ["NO_STRESS", "Non reggono i costi di stress"], ["NO_VALIDAZIONE", "Cadute sui dati recenti"],
           ["NO_CONTEGGIO", "Spiegabili col caso"], ["COPIA", "Copie di una già provata"], ["CANDIDATA", "In attesa della prova finale"], ["NO_HOLDOUT", "Bocciate sul 2020-2021"], ["PAPER", "Promosse in paper"]]

# Cosa si può scegliere di ricevere sul telefono. Quello che non rientra qui (avvii, riprese) resta nell'elenco degli avvisi senza suonare.
TOPICS = {"emergenze": ["Problemi", "Quando il desk si ferma o qualcosa non funziona"],
          "silenzio": ["Desk che non risponde", "Quando smette di dare segni di vita, e quando torna"],
          "strategie": ["Strategie", "Quando una cresce, rallenta o si ferma"],
          "operazioni": ["Acquisti e vendite", "Ogni volta che compra o vende, raccolti insieme"],
          "rapporto": ["Riassunto del giorno", "Ogni notte, senza suono"]}

SERVICES = {"node": "Nodo Hyperliquid", "poly": "Nodo Polymarket", "alpaca": "Nodo Alpaca", "oanda": "Nodo OANDA", "signals": "Segnali", "monitor": "Dashboard", "watchdog": "Controllore",
            "telefono": "Collegamento al telefono", "factory": "Fabbrica", "factory2": "Fabbrica, secondo processo", "tape": "Registratore dei prezzi"}
# Perché il controllo del rischio ha fermato o ridotto un ordine: i codici di desk/core/risk.py.
CODES = {"UNKNOWN_INSTRUMENT": "Strumento non registrato", "NO_REASON": "Ordine senza motivo", "BAD_ORDER": "Parametri non validi", "NOTHING_TO_REDUCE": "Niente da ridurre",
         "KILLED": "Kill-switch attivo", "STRATEGY_DISABLED": "Strategia ferma", "STALE_QUOTE": "Prezzo troppo vecchio", "PRICE_COLLAR": "Troppo lontano dal prezzo", "RATE_MIN": "Troppi ordini al minuto",
         "RATE_SEC": "Troppi ordini al secondo", "NO_EQUITY": "Capitale esaurito", "MAX_ORDER": "Ordine troppo grande", "MAX_POSITION": "Posizione troppo grande", "CLASS_LEVERAGE": "Leva del mercato al massimo",
         "GROSS_LEVERAGE": "Leva lorda al massimo", "STRATEGY_GROSS": "Strategia al massimo", "PORTFOLIO_HEAT": "Rischio agli stop al massimo", "TRADE_RISK": "Rischio per operazione",
         "CLUSTER_NET": "Troppo nella stessa direzione"}
# Cosa succede quando un limite si avvicina. I numeri vengono da desk/core/limits.py: qui non se ne scrive nessuno a mano.
LIMITS = {
    "Perdita di giornata": f"Oltre il {D.soft_daily_loss:.0%} le nuove posizioni si dimezzano. Al {D.max_daily_loss:.0%} scatta il kill-switch: si chiude tutto e il desk si blocca.",
    "Calo dal massimo": f"Quanto è sceso il capitale dal suo punto più alto. Al {D.max_drawdown:.0%} scatta il kill-switch.",
    "Rischio agli stop": f"Quanto si perderebbe se tutte le posizioni arrivassero insieme al loro stop. Oltre il {D.max_heat:.0%} gli ordini nuovi vengono ridotti o rifiutati.",
    "Leva lorda": f"Il valore di tutte le posizioni diviso il capitale. Il massimo è {D.max_gross_leverage:g} volte: crypto {C['crypto'].max_leverage:g}, valute {C['fx'].max_leverage:g}, indici {C['index'].max_leverage:g}, "
                  f"azioni {C['equity'].max_leverage:g}. Oltre, gli ordini vengono ridotti o rifiutati."}


def strategy(s: str | None) -> str:
    return STRATEGIES.get(s or "", s or "Desk")


def instrument(iid: str) -> str:
    """Il nome che si può cercare: `xyz:NVDA-USD-PERP.HYPERLIQUID` è Nvidia (NVDA). Se non è verificato resta la sigla; di un mercato di previsione, la domanda."""
    s = iid.rsplit(".", 1)[0]
    if iid.endswith(".POLYMARKET"):
        q, _, side = s.rpartition(":")
        return f"{(q or s).replace('-', ' ')}{' (sì)' if side == 'YES' else ' (no)' if side == 'NO' else ''}"
    if m := markets.find(iid):
        return markets.full(m[0], m[1])
    return s.split("-USD-PERP")[0].split(":")[-1]


def usd(x: float, d: int = 0, sign: bool = False) -> str:
    s = f"{abs(x):,.{d}f}".translate(str.maketrans(",.", ".,"))
    return ("−" if x < 0 else "+" if sign and x > 0 else "") + "$" + s


def pct(x: float, d: int = 2, sign: bool = True) -> str:
    s = f"{abs(x) * 100:.{d}f}".replace(".", ",")
    return ("−" if x < 0 else "+" if sign and x > 0 else "") + s + "%"


def span(s: float) -> str:
    m = max(1, round(s / 60))
    return f"{m} minut{'o' if m == 1 else 'i'}" if m < 60 else f"{m // 60} or{'a' if m // 60 == 1 else 'e'}" + (f" e {m % 60} minuti" if m % 60 else "")
