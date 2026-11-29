"""Sumber data sintetis (deterministik) untuk tes offline dan mode --demo. BUKAN data pasar."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from ..utils import tf_minutes
from .providers import COLS

RULE = {"1m": "1min", "5m": "5min", "15m": "15min", "30m": "30min", "1h": "1h", "4h": "4h", "1d": "1D"}


def make_1m(seed: int, minutes: int, base: float, end: pd.Timestamp) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    t = np.arange(minutes)
    wave = base * (0.025 * np.sin(2 * np.pi * t / 2400.0 + seed) + 0.012 * np.sin(2 * np.pi * t / 700.0))
    noise = np.zeros(minutes)
    for i in range(1, minutes):
        noise[i] = 0.97 * noise[i - 1] + rng.normal(0, base * 0.0007)
    path = base + wave + noise
    vol = rng.lognormal(mean=3.0, sigma=0.5, size=minutes)
    i = int(rng.integers(500, 1500))
    while i < minutes - 60:             # lonjakan (sweep) sesekali beserta lonjakan volume
        d = int(rng.integers(8, 25))
        sign = 1 if rng.random() < 0.5 else -1
        shape = np.sin(np.linspace(0, np.pi, d))
        path[i:i + d] += sign * base * 0.014 * shape
        vol[i:i + d] *= 3.5
        i += int(rng.integers(1500, 3200))
    open_ = np.concatenate([[path[0]], path[:-1]])
    spread = np.abs(rng.normal(0, base * 0.0004, size=minutes))
    high = np.maximum(open_, path) + spread
    low = np.minimum(open_, path) - spread
    idx = pd.date_range(end=end.floor("min") - pd.Timedelta(minutes=1), periods=minutes, freq="1min", tz="UTC")
    return pd.DataFrame({"open": open_, "high": high, "low": low, "close": path, "volume": vol}, index=idx)


class DemoSource:
    """Antarmuka sama dengan ProviderChain."""

    def __init__(self, symbols: Optional[List[str]] = None, days: int = 20, now: Optional[pd.Timestamp] = None, seed: int = 7):
        self.now = (now or pd.Timestamp.now(tz="UTC")).floor("min")
        self.symbols = symbols or ["BTC/USDT", "ETH/USDT", "SOL/USDT", "XRP/USDT", "DOGE/USDT"]
        bases = {"BTC/USDT": 60000.0, "ETH/USDT": 1700.0, "SOL/USDT": 70.0, "XRP/USDT": 0.95, "DOGE/USDT": 0.055}
        self.minutes = days * 1440
        self._m1: Dict[str, pd.DataFrame] = {}
        for k, s in enumerate(self.symbols):
            self._m1[s] = make_1m(seed + k * 11, self.minutes, bases.get(s, 10.0 + k), self.now)
        self.used = {"demo": 0}
        self.errors: List[str] = []

    def _resample(self, df: pd.DataFrame, tf: str) -> pd.DataFrame:
        if tf == "1m":
            return df
        r = df.resample(RULE[tf], label="left", closed="left").agg(
            {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}).dropna()
        return r

    def fetch(self, symbol: str, tf: str, n: int, end: Optional[pd.Timestamp] = None) -> pd.DataFrame:
        self.used["demo"] += 1
        end = (end or self.now)
        m1 = self._m1[symbol]
        m1 = m1[m1.index < end.floor("min")]
        df = self._resample(m1, tf)
        close_time = df.index + pd.Timedelta(minutes=tf_minutes(tf))
        df = df[close_time <= end]
        return df[COLS].tail(n)

    def universe(self, cfg=None) -> List[Dict[str, Any]]:
        return [{"symbol": s, "quote_volume": 1e9 / (i + 1)} for i, s in enumerate(self.symbols)]

    def summary(self) -> Dict[str, Any]:
        return {"used": self.used, "errors": []}
