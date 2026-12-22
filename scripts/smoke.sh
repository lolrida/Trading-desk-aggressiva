#!/usr/bin/env bash
# Prova ogni ambiente con un lavoro vero e breve, non solo con un import. Nessuna chiave richiesta.
#   scripts/smoke.sh            tutti
#   scripts/smoke.sh qlib jesse solo alcuni
set -u
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"; cd "$ROOT"; E="$ROOT/envs"; T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
export VIRTUAL_ENV= PYTHONWARNINGS=ignore DESK_ROOT="$ROOT" TRADINGAGENTS_SYNC=off TRADINGAGENTS_NO_UPDATE_CHECK=1
py() { "$E/$1/bin/python" -W ignore -c "$2"; }

s_desk()          { py desk 'import vectorbt as v, pandas as p; r=v.Portfolio.from_signals(p.Series([1.,2,3,2,4]), p.Series([1,0,0,0,0]).astype(bool), p.Series([0,0,1,0,0]).astype(bool), fees=.001); import polars, ccxt, yfinance; print("vectorbt", v.__version__, "ccxt", ccxt.__version__, "yfinance", yfinance.__version__, "prova", round(r.total_return(), 3))'; }
s_nautilus()      { py nautilus 'import nautilus_trader as n; from nautilus_trader.live import LiveNode; from nautilus_trader.adapters import hyperliquid, polymarket, sandbox; print("nautilus_trader", n.__version__, "adattatori Hyperliquid, Polymarket, sandbox")'; }
s_kronos()        { py kronos 'import sys; sys.path.insert(0,"."); from desk.forecast.kronos import Reader; import numpy as np; r=Reader(); x=np.abs(np.random.default_rng(0).normal(100,1,(1,512,6))); h,p=r.read(x, np.arange(512)*3600000); print("Kronos-small stati", h.shape, "previsioni", p.shape)' | tail -1; }
s_qlib()          { py qlib 'import qlib, lightgbm; from qlib.contrib.data.loader import Alpha158DL; print("qlib", qlib.__version__, "lightgbm", lightgbm.__version__, "fattori", len(Alpha158DL.get_feature_config()[0]))' 2>/dev/null | tail -1; }
s_freqtrade()     { "$E/freqtrade/bin/freqtrade" list-strategies --strategy-path desk/bridges/freqtrade --userdir "$T" -1 2>/dev/null | grep -q DeskSignals && "$E/freqtrade/bin/freqtrade" --version 2>/dev/null | grep "Freqtrade V" | tr -s '\t ' ' '; }
s_jesse()         { cd "$T"; py jesse 'from jesse import research; import jesse.version as v; c=research.candles_from_close_prices([100+i%7 for i in range(500)]); print("jesse", getattr(v,"__version__",""), "candele", c.shape)'; }
s_zipline()       { py zipline 'import zipline; from zipline.utils.calendar_utils import get_calendar; print("zipline-reloaded", zipline.__version__, "sedute NYSE 2026:", len(get_calendar("XNYS").sessions_in_range("2026-01-02","2026-12-31")))'; }
s_hummingbot()    { py hummingbot 'import hummingbot, pathlib; from hummingbot.client.settings import AllConnectorSettings as A; print("hummingbot", (pathlib.Path(hummingbot.__file__).parent/"VERSION").read_text().strip(), "connettori", len(A.get_connector_settings()))' 2>/dev/null | tail -1; }
s_openbb()        { py openbb 'from openbb import obb; r=obb.famafrench.factors().results; print("openbb 5, fattori Fama-French:", len(r), "mesi, ultimo", r[-1].date)' 2>/dev/null | grep "openbb 5"; }
s_alpaca_mcp()    { cd "$T"; "$E/alpaca_mcp/bin/alpaca-mcp-server" --help >/dev/null 2>&1 && "$E/alpaca_mcp/bin/python" -c 'from importlib.metadata import version as v; print("alpaca-mcp-server", v("alpaca-mcp-server"), "pronto, aspetta le chiavi")'; }
s_aihf()          { cd "$T"; HOME="$T" "$E/aihf/bin/aihf" --help >/dev/null 2>&1 && "$E/aihf/bin/python" -c 'from importlib.metadata import version as v; print("ai-hedge-fund", v("aihf"), "pronto, aspetta le chiavi")'; }
s_vibe()          { cd "$T"; HOME="$T" "$E/vibe/bin/vibe-trading" --version 2>/dev/null | tail -1; }
s_tradingagents() { cd "$T"; HOME="$T" "$E/tradingagents/node_modules/.bin/tradingagents" --version 2>/dev/null | tail -1 | sed 's/^/tradingagents /'; }
s_rdagent()       { cd "$T"; HOME="$T" "$E/rdagent/bin/rdagent" --help >/dev/null 2>&1 && "$E/rdagent/bin/python" -c 'from importlib.metadata import version as v; print("rdagent", v("rdagent"), "pronto, aspetta Docker e una chiave")'; }

s_lean()          { cd "$DESK_ROOT/vendor/Lean/Launcher/bin/Release"; HOME="$T" DOTNET_CLI_TELEMETRY_OPTOUT=1 DOTNET_ROOT="$E/lean/dotnet" "$E/lean/dotnet/dotnet" QuantConnect.Lean.Launcher.dll --data-folder "$DESK_ROOT/vendor/Lean/Data/" --results-destination-folder "$T" --close-automatically true 2>/dev/null | grep "STATISTICS:: Total Orders" | sed 's/.*:: /Lean, backtest di esempio: /'; }

ALL=(desk nautilus kronos qlib freqtrade jesse zipline hummingbot alpaca_mcp aihf vibe tradingagents openbb rdagent lean)
run() { local a=$SECONDS; if timeout 150 bash -c "$(declare -f py "s_$1"); E='$E' T='$T'; s_$1" >"$T/$1" 2>&1 && [ -s "$T/$1" ]; then printf 'ok      %-14s %3ss  %s\n' "$1" $((SECONDS - a)) "$(tail -1 "$T/$1" | cut -c1-150)"; else printf 'ERRORE  %-14s %3ss  %s\n' "$1" $((SECONDS - a)) "$(tail -1 "$T/$1" | cut -c1-150)"; return 1; fi; }
bad=0; pids=(); for x in "${@:-${ALL[@]}}"; do run "$x" & pids+=($!); while [ "$(jobs -rp | wc -l)" -ge 2 ]; do sleep 0.2; done; done
for p in "${pids[@]}"; do wait "$p" || bad=$((bad + 1)); done
echo "$((${#pids[@]} - bad)) su ${#pids[@]} funzionano"; exit $((bad > 0))
