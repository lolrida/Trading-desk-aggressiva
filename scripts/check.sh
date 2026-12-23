#!/usr/bin/env bash
# Tutti i controlli da passare prima di registrare una modifica: errori nel codice, copie delle skill, prove.
#   scripts/check.sh             tutto, un file di prove per processore
#   scripts/check.sh risk page   solo tests/test_risk.py e tests/test_page.py, più i controlli veloci
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1
E="envs/desk/bin"; T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
[ -x "$E/python" ] || { echo "manca l'ambiente: scripts/setup_envs.sh desk"; exit 1; }

run() { # run <nome> <comando...>: una riga se va bene, tutto il testo se va male
  local n="$1" a=$SECONDS; shift
  if "$@" >"$T/$n" 2>&1; then
    printf 'ok      %-14s %3ss  %s\n' "$n" $((SECONDS - a)) "$(tail -1 "$T/$n" | cut -c1-110)"
    grep -h '^SKIPPED' "$T/$n" | cut -c1-160                   # una prova saltata si deve vedere
    return 0
  fi
  printf 'ERRORE  %s\n%s\n' "$n" "$(cat "$T/$n")"; return 1
}

bad=0; pids=()
run codice "$E/ruff" check desk tests scripts deploy & pids+=($!)
run skill "$E/python" scripts/skills.py verifica & pids+=($!)
if [ $# -gt 0 ]; then F=("${@/#/tests/test_}"); F=("${F[@]/%/.py}"); else F=(tests/test_*.py); fi
for f in "${F[@]}"; do
  while [ "$(jobs -rp | wc -l)" -ge "$(nproc)" ]; do sleep 0.1; done
  n="${f##*/test_}"; run "${n%.py}" "$E/python" -m pytest -rs "$f" & pids+=($!)
done
for p in "${pids[@]}"; do wait "$p" || bad=$((bad + 1)); done
[ $bad -eq 0 ] && echo "tutto in ordine" || { echo "controlli falliti: $bad"; exit 1; }
