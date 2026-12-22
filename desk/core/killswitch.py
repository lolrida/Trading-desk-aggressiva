"""Kill-switch con stato permanente su disco.

Una volta scattato resta scattato anche dopo un riavvio: si riarma solo a mano con
`python -m desk rearm --motivo "..."`. Si attiva dal risk engine, creando il file var/KILL,
dalla dashboard, da Telegram o dal watchdog.
"""
from __future__ import annotations

import os
import time
from pathlib import Path
from collections.abc import Callable

import orjson

ROOT = Path(__file__).resolve().parents[2]


class KillSwitch:
    def __init__(self, root: Path | str = ROOT / "var"):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.state_file = self.root / "killed.json"
        self.manual_file = self.root / "KILL"
        self.callbacks: list[Callable[[str, str], None]] = []
        self.info: dict | None = None
        if self.state_file.exists():
            try:
                self.info = orjson.loads(self.state_file.read_bytes())
            except orjson.JSONDecodeError:
                # stato illeggibile: nel dubbio si resta fermi
                self.info = {"code": "STATE_CORRUPT", "detail": "killed.json illeggibile", "ts": time.time()}

    @property
    def tripped(self) -> bool:
        return self.info is not None

    def trip(self, code: str, detail: str) -> bool:
        """Fa scattare il blocco. Ritorna True solo la prima volta."""
        if self.info is not None:
            return False
        self.info = {"code": code, "detail": detail, "ts": time.time()}
        tmp = self.state_file.with_suffix(".tmp")
        with open(tmp, "wb") as f:
            f.write(orjson.dumps(self.info))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.state_file)
        for cb in self.callbacks:
            try:
                cb(code, detail)
            except Exception as e:  # un alert rotto non deve impedire lo stop
                print(f"[killswitch] callback fallita: {e!r}", flush=True)
        return True

    def poll_manual(self) -> bool:
        """Da chiamare di continuo: controlla il file KILL e i kill scattati in altri processi."""
        if self.info is None and self.manual_file.exists():
            why = self.manual_file.read_text(errors="replace").strip()[:300] or "file var/KILL creato a mano"
            return self.trip("MANUAL", why)
        if self.info is None and self.state_file.exists():
            # scattato in un altro processo: si adotta il suo motivo, senza riscriverlo
            try:
                self.info = orjson.loads(self.state_file.read_bytes())
            except (OSError, orjson.JSONDecodeError):
                return self.trip("EXTERNAL", "kill-switch scattato in un altro processo")
            for cb in self.callbacks:
                try:
                    cb(self.info.get("code", "?"), self.info.get("detail", ""))
                except Exception as e:
                    print(f"[killswitch] callback fallita: {e!r}", flush=True)
            return True
        return False

    def drawdown_rearm(self) -> float:
        """Ultima volta che qualcuno ha riarmato dopo un blocco per drawdown. Da lì il calo si misura di nuovo: altrimenti
        il desk, ancora lontano dal vecchio massimo, si bloccherebbe al primo istante e non ripartirebbe mai più."""
        t = 0.0
        try:
            lines = (self.root / "rearm.log").read_bytes().splitlines()
        except OSError:
            return t
        for line in lines:
            try:
                x = orjson.loads(line)
                if str((x.get("was") or {}).get("code", "")).endswith("DRAWDOWN"):
                    t = max(t, float(x["ts"]))
            except (ValueError, KeyError, TypeError):
                continue
        return t

    def rearm(self, reason: str) -> None:
        if len(reason.strip()) < 10:
            raise ValueError("per riarmare serve un motivo di almeno 10 caratteri")
        with open(self.root / "rearm.log", "ab") as f:
            f.write(orjson.dumps({"ts": time.time(), "reason": reason, "was": self.info}) + b"\n")
        self.state_file.unlink(missing_ok=True)
        self.manual_file.unlink(missing_ok=True)
        self.info = None
