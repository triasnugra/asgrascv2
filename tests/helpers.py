import math
from pathlib import Path

import numpy as np
import pandas as pd

from src.config_loader import load_config

ROOT = Path(__file__).resolve().parents[1]


def cfg():
    return load_config(ROOT / "config.yaml")


def mk(n, start="2026-11-01", freq="1h", fn=lambda i: 100.0, vol=100.0):
    """Bangun OHLCV dari fungsi close(i). high/low = close +/- 0.3 (skala 100)."""
    idx = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    c = np.array([fn(i) for i in range(n)], float)
    o = np.concatenate([[c[0]], c[:-1]])
    df = pd.DataFrame({"open": o, "high": np.maximum(o, c) + 0.3, "low": np.minimum(o, c) - 0.3, "close": c,
                       "volume": np.full(n, float(vol))}, index=idx)
    return df


def range_h1(n=150):
    """Range 100-110 berosilasi (periode 24 jam) dengan puncak/lembah persis berulang."""
    return mk(n, fn=lambda i: 105 + 5 * math.sin(2 * math.pi * (i - 6) / 24 + math.pi / 2 * 0 + 0))


def m1(rows, start="2026-11-29 10:00"):
    """rows: list (open, high, low, close)."""
    idx = pd.date_range(start, periods=len(rows), freq="1min", tz="UTC")
    return pd.DataFrame(rows, columns=["open", "high", "low", "close"], index=idx).assign(volume=1.0)


def sig(direction="LONG", status="PENDING LIMIT", **kw):
    long_ = direction == "LONG"
    s = {"id": "t1", "symbol": "TEST/USDT", "direction": direction, "trigger": "T1_DEV_SWEEP", "status": status,
         "state": "PENDING", "created_at": "2026-11-29T10:00:00+00:00", "expires_at": "2026-11-29T13:00:00+00:00",
         "price_at_signal": 101.0 if long_ else 99.0, "level": 100.0, "atr1": 1.0,
         "entry": 100.0, "stop": 98.0 if long_ else 102.0, "stop_pct": 2.0,
         "tp1": 103.0 if long_ else 97.0, "tp2": 106.0 if long_ else 94.0, "tp1_close_pct": 50.0,
         "be_stop": 100.05 if long_ else 99.95, "rr1": 1.5, "score": 7.0}
    s.update(kw)
    return s


EV = {"max_hold_hours": 12, "fee_pct_roundtrip": 0.08, "slippage_pct_roundtrip": 0.04}
