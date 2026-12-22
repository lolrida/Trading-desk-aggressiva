#!/usr/bin/env bash
# Crea un virtualenv isolato per ogni tool pesante: envs/<tool>.
# Uso:  scripts/setup_envs.sh                # tutto
#       scripts/setup_envs.sh desk nautilus  # solo il necessario per far girare il desk
#       LATEST=1 scripts/setup_envs.sh ...   # ultime versioni invece di quelle provate
# Di norma si installano le versioni provate, elencate in envs/locks/<tool>.txt. Un tool che non
# si installa non blocca gli altri e viene segnalato nel riepilogo finale.
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENVS="$ROOT/envs"; LOCKS="$ENVS/locks"; LOGS="$ROOT/var/logs"
mkdir -p "$LOCKS" "$LOGS"
command -v uv >/dev/null || { echo "serve uv: https://docs.astral.sh/uv/"; exit 1; }
export UV_LINK_MODE=${UV_LINK_MODE:-hardlink}
TORCH_CPU="https://download.pytorch.org/whl/cpu"
declare -a OK=() KO=()

mk() { # mk <tool> <python> <pacchetti/opzioni uv...>
  local t="$1" py="$2"; shift 2
  local e="$ENVS/$t" log="$LOGS/setup_$t.log" pin=()
  [ -s "$LOCKS/$t.txt" ] && [ -z "${LATEST:-}" ] && pin=(--constraint "$LOCKS/$t.txt")
  echo "[$(date +%H:%M:%S)] $t ..."
  { [ -x "$e/bin/python" ] || uv venv -q --python "$py" "$e"; } >"$log" 2>&1 \
    && uv pip install -q --python "$e/bin/python" "${pin[@]}" "$@" >>"$log" 2>&1
  if [ $? -eq 0 ]; then
    uv pip freeze -q --python "$e/bin/python" 2>/dev/null | grep -v '^-e ' >"$LOCKS/$t.txt"
    OK+=("$t"); echo "[$(date +%H:%M:%S)] $t OK ($(du -sh "$e" 2>/dev/null | cut -f1))"
  else
    KO+=("$t"); echo "[$(date +%H:%M:%S)] $t FALLITO: $(grep -v '^$' "$log" | tail -3 | tr '\n' ' ' | cut -c1-400)"
  fi
}

t_desk()       { mk desk 3.13 -e "$ROOT[research,live,dev]"; }
t_nautilus()   { mk nautilus 3.13 --prerelease=allow "nautilus_trader>=2.0.0rc11" "aiohttp>=3.11" -e "$ROOT"; }
t_kronos()     { mk kronos 3.12 --extra-index-url "$TORCH_CPU" --index-strategy unsafe-best-match "torch" numpy pandas einops huggingface_hub safetensors matplotlib tqdm pyarrow; }
t_qlib()       { mk qlib 3.12 pyqlib lightgbm pyarrow "setuptools<81"; }
t_freqtrade()  { mk freqtrade 3.13 freqtrade; }
t_jesse()      { mk jesse 3.12 jesse; }
t_zipline()    { mk zipline 3.12 zipline-reloaded pyarrow; }
t_openbb()     { mk openbb 3.12 openbb; }
t_vibe()       { mk vibe 3.12 vibe-trading-ai; }
t_aihf()       { mk aihf 3.12 aihf; }
t_rdagent()    { mk rdagent 3.11 rdagent; }
t_alpaca_mcp() { mk alpaca_mcp 3.12 alpaca-mcp-server; }
t_hummingbot() { mk hummingbot 3.12 hummingbot; }
t_tradingagents() {
  local d="$ENVS/tradingagents" log="$LOGS/setup_tradingagents.log" v="@tauric/tradingagents"; mkdir -p "$d"
  [ -s "$LOCKS/tradingagents.txt" ] && [ -z "${LATEST:-}" ] && v="$(head -1 "$LOCKS/tradingagents.txt")"
  echo "[$(date +%H:%M:%S)] tradingagents ..."
  if npm install --prefix "$d" --ignore-scripts --no-audit --no-fund "$v" >"$log" 2>&1; then
    npm ls --prefix "$d" --depth=0 2>/dev/null | grep -o '@tauric/tradingagents@[0-9.]*' >"$LOCKS/tradingagents.txt"
    OK+=(tradingagents); echo "[$(date +%H:%M:%S)] tradingagents OK ($(du -sh "$d" | cut -f1))"
  else KO+=(tradingagents); echo "[$(date +%H:%M:%S)] tradingagents FALLITO: $(tail -3 "$log" | tr '\n' ' ' | cut -c1-400)"; fi
}

t_lean() { # il motore di QuantConnect è in C#: .NET in una cartella sua, Lean compilato dal sorgente
  local d="$ENVS/lean" log="$LOGS/setup_lean.log" src="$ROOT/vendor/Lean" v="" sha; mkdir -p "$d"
  [ -s "$LOCKS/lean.txt" ] && [ -z "${LATEST:-}" ] && v="$(head -1 "$LOCKS/lean.txt")"
  sha="$(grep -s 'QuantConnect/Lean ' "$LOCKS/vendor.txt" | cut -d' ' -f2)"
  echo "[$(date +%H:%M:%S)] lean ..."
  if (set -e; export DOTNET_CLI_TELEMETRY_OPTOUT=1 DOTNET_NOLOGO=1 DOTNET_ROOT="$d/dotnet" NUGET_PACKAGES="$d/nuget"
      [ -d "$src/.git" ] || { git init -q "$src"; git -C "$src" remote add origin https://github.com/QuantConnect/Lean; git -C "$src" fetch -q --depth 1 origin "${sha:-HEAD}"; git -C "$src" checkout -q FETCH_HEAD; }
      [ -x "$d/dotnet/dotnet" ] || { curl -fsSL -o "$d/dotnet-install.sh" https://dot.net/v1/dotnet-install.sh; bash "$d/dotnet-install.sh" ${v:+--version "$v"} --channel 10.0 --install-dir "$d/dotnet" --no-path; }
      "$d/dotnet/dotnet" build "$src/Launcher/QuantConnect.Lean.Launcher.csproj" -c Release -v q -clp:ErrorsOnly -nodeReuse:false -p:UseSharedCompilation=false
      "$d/dotnet/dotnet" build "$ROOT/desk/bridges/lean/DeskMomentum.csproj" -c Release -v q -clp:ErrorsOnly -nodeReuse:false -p:UseSharedCompilation=false -o "$d/algo" -p:BaseIntermediateOutputPath="$d/obj/") >"$log" 2>&1; then
    "$d/dotnet/dotnet" --version >"$LOCKS/lean.txt"; OK+=(lean); echo "[$(date +%H:%M:%S)] lean OK ($(du -sh "$d" | cut -f1))"
  else KO+=(lean); echo "[$(date +%H:%M:%S)] lean FALLITO: $(tail -3 "$log" | tr '\n' ' ' | cut -c1-400)"; fi
}

ALL=(desk nautilus kronos qlib freqtrade jesse zipline hummingbot alpaca_mcp aihf vibe tradingagents openbb rdagent lean)
[ $# -gt 0 ] && SEL=("$@") || SEL=("${ALL[@]}")
for t in "${SEL[@]}"; do
  if declare -F "t_$t" >/dev/null; then "t_$t"; else echo "tool sconosciuto: $t"; KO+=("$t"); fi
done
echo "=== OK: ${OK[*]:-nessuno}"; echo "=== FALLITI: ${KO[*]:-nessuno}"
[ ${#KO[@]} -eq 0 ]
