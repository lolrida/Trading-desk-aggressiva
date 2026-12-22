#!/usr/bin/env bash
# Scarica in vendor/ i 20 progetti di terzi, ultima versione, senza storia. Servono da riferimento e per Kronos;
# gli strumenti veri e propri si installano con scripts/setup_envs.sh.
# Le revisioni finiscono in envs/locks/vendor.txt.
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"; V="$ROOT/vendor"; mkdir -p "$V" "$ROOT/envs/locks"
REPOS="stefan-jansen/zipline-reloaded janestreet/agent_skills blackrock/advisor-center-agent-skills TauricResearch/TradingAgents virattt/ai-hedge-fund
HKUDS/Vibe-Trading microsoft/RD-Agent twosigma/flint OpenBB-finance/OpenBB ranaroussi/yfinance ccxt/ccxt shiyu-coder/Kronos microsoft/qlib
polakowo/vectorbt nautechsystems/nautilus_trader QuantConnect/Lean freqtrade/freqtrade hummingbot/hummingbot alpacahq/alpaca-mcp-server jesse-ai/jesse"
[ $# -gt 0 ] && REPOS="$*"
bad=0
for r in $REPOS; do
  d="$V/${r#*/}"
  if [ -d "$d/.git" ]; then git -C "$d" pull -q --ff-only --depth 1 2>/dev/null || true
  else git clone -q --depth 1 --single-branch "https://github.com/$r" "$d" || { echo "NON scaricato: $r"; bad=1; continue; }; fi
  echo "$r $(git -C "$d" rev-parse --short HEAD)"
done
for d in "$V"/*/; do printf '%s %s\n' "$(git -C "$d" remote get-url origin)" "$(git -C "$d" rev-parse HEAD)"; done | sort >"$ROOT/envs/locks/vendor.txt"
exit $bad
