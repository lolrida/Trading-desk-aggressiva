#!/usr/bin/env bash
# Dati storici per la fabbrica di strategie: perpetual Binance dal 2020, delistati compresi. Circa 1,5 GB e 15 minuti.
# Il paper trading parte anche senza: finché mancano, la fabbrica aspetta.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
P=envs/desk/bin/python
$P -m desk.data.binance_vision daily
$P -m desk.data.binance_vision hourly --top 50
$P -m desk.data.binance_vision funding
$P -m desk.research.holdout download
