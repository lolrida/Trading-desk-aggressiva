"""Kronos (NeoQuasar, 24,7 M parametri) come sensore: legge le candele e ne estrae due cose, senza addestrarlo.

  zero   previsione diretta del modello per la barra successiva, media di K campioni decodificati
  h      stato interno a 512 dimensioni, da cui desk.research.kronos_ic impara a leggere i rendimenti futuri

Gira nel suo ambiente:  envs/kronos/bin/python -m desk.forecast.kronos --from 2024-01-01 --to 2026-12-01
Causale per costruzione: la normalizzazione usa solo le prime 320 barre della finestra e si predice dalla 320 in poi.
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
CTX, WARM, K, TAIL = 512, 320, 4, 24
H = 3_600_000


def load(name: str = "Kronos-small", tok: str = "Kronos-Tokenizer-base"):
    sys.path.insert(0, str(ROOT / "vendor/Kronos"))
    import torch
    from model import Kronos, KronosTokenizer
    torch.manual_seed(7)
    d = ROOT / "data/kronos"
    return torch, KronosTokenizer.from_pretrained(str(d / tok)).eval(), Kronos.from_pretrained(str(d / name)).eval()


def stamps(ts_ms: np.ndarray) -> np.ndarray:
    import pandas as pd
    t = pd.to_datetime(ts_ms, unit="ms")
    return np.column_stack([t.minute, t.hour, t.dayofweek, t.day, t.month]).astype(np.float32)


class Reader:
    def __init__(self, name: str = "Kronos-small", tok: str = "Kronos-Tokenizer-base") -> None:
        self.t, self.tok, self.m = load(name, tok)

    def read(self, bars: np.ndarray, ts: np.ndarray, warm: int = WARM, zero: bool = True) -> tuple[np.ndarray, np.ndarray]:
        """bars: (B, CTX, 6) = open, high, low, close, volume, controvalore. ts: (CTX,) ms.
        Ritorna (stati (B, CTX-warm, d), rendimento previsto alla barra dopo (B, CTX-warm))."""
        torch, B = self.t, len(bars)
        mu, sd = bars[:, :warm].mean(1, keepdims=True), bars[:, :warm].std(1, keepdims=True) + 1e-5
        x = torch.from_numpy(np.clip((bars - mu) / sd, -5, 5).astype(np.float32))
        st = torch.from_numpy(stamps(ts))[None].expand(B, -1, -1)
        with torch.inference_mode():
            a, b = self.tok.encode(x, half=True)
            lo, h = self.m.decode_s1(a, b, st)
            n = CTX - warm
            pred = np.full((B, n), np.nan, np.float32)
            if zero:
                p = torch.softmax(lo[:, warm:], -1).reshape(B * n, -1)
                s1 = torch.multinomial(p, K, replacement=True).reshape(B, n, K)
                out = 0.0
                # quote future decodificate con le ultime TAIL barre vere davanti, come fa la generazione ufficiale
                idx = torch.arange(warm, CTX)[:, None] + torch.arange(-TAIL + 1, 1)[None]
                for k in range(K):
                    l2 = self.m.decode_s2(h, torch.cat([a[:, :warm], s1[:, :, k]], 1))[:, warm:]
                    s2 = torch.multinomial(torch.softmax(l2, -1).reshape(B * n, -1), 1).reshape(B, n)
                    A = torch.cat([a[:, idx], s1[:, :, k:k + 1]], -1).reshape(B * n, TAIL + 1)
                    C = torch.cat([b[:, idx], s2[..., None]], -1).reshape(B * n, TAIL + 1)
                    out = out + self.tok.decode([A, C], half=True)[:, -1, 3].reshape(B, n)
                base = self.tok.decode([a[:, idx].reshape(B * n, TAIL), b[:, idx].reshape(B * n, TAIL)], half=True)[:, -1, 3].reshape(B, n)
                # differenza fra due livelli decodificati: l'errore di ricostruzione comune si elide
                pred = ((out / K - base).numpy() * sd[:, :, 3]) / bars[:, warm:, 3]
        return h[:, warm:].numpy().astype(np.float16), pred.astype(np.float32)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="a", default="2024-01-01")
    ap.add_argument("--to", dest="b", default="2026-12-01")
    ap.add_argument("--top", type=int, default=16)
    ap.add_argument("--part", default="0/1", help="i/n: divide il lavoro fra n processi")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--threads", type=int, default=2)
    ap.add_argument("--out", default="data/kronos/feat_1h")
    a = ap.parse_args()
    os.nice(15)
    R = Reader()
    R.t.set_num_threads(a.threads)
    z = np.load(ROOT / "data/lab/search.npz")
    ts = z["ts"]
    O = {k: z[k] for k in ("o", "h", "l", "c", "qv")}
    rk = z["rk"]
    t0, t1 = (int(np.datetime64(x).astype("datetime64[ms]").astype(np.int64)) for x in (a.a, a.b))
    i0 = max(0, np.searchsorted(ts, t0) - WARM)
    S = np.arange(i0, min(np.searchsorted(ts, t1), len(ts)) - CTX + 1, CTX - WARM)
    p, n = (int(x) for x in a.part.split("/"))
    S = S[p::n][:a.limit or None]
    HH, Z, T, J = [], [], [], []
    w0 = time.time()
    for q, s in enumerate(S):
        cols = [j for j in np.where(rk[s + WARM - 1] < a.top)[0] if np.isfinite(O["c"][s:s + CTX, j]).all() and np.isfinite(O["o"][s:s + CTX, j]).all()]
        if not cols:
            continue
        c = O["c"][s:s + CTX, cols]
        X = np.stack([O["o"][s:s + CTX, cols], O["h"][s:s + CTX, cols], O["l"][s:s + CTX, cols], c, np.nan_to_num(O["qv"][s:s + CTX, cols]) / c, np.nan_to_num(O["qv"][s:s + CTX, cols])], -1).transpose(1, 0, 2).astype(np.float64)
        h, pr = R.read(X, ts[s:s + CTX])
        HH.append(h.reshape(-1, h.shape[-1]))
        Z.append(pr.ravel())
        T.append(np.tile(np.arange(s + WARM, s + CTX), len(cols)))
        J.append(np.repeat(cols, CTX - WARM))
        if q % 10 == 0:
            print(f"{q + 1}/{len(S)} finestre, {time.time() - w0:.0f}s", flush=True)
    f = ROOT / f"{a.out}.{p}.npz"
    np.savez(f, h=np.concatenate(HH), zero=np.concatenate(Z), t=np.concatenate(T).astype(np.int32), j=np.concatenate(J).astype(np.int16))
    print(f"scritto {f} in {time.time() - w0:.0f}s", flush=True)


if __name__ == "__main__":
    main()
