"""Struktur data bersama (ditulis ulang untuk mesin baru; nama trigger lama tidak dipakai)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

# Nama trigger baru (sesuai bagian 6d prompt)
T1 = "T1_DEV_SWEEP"             # deviation / stop-run / liquidity sweep
T2 = "T2_BREAK_RETEST"          # breakout dengan close+volume -> retest
T3 = "T3_RECLAIM"               # reclaim level yang sempat hilang
T3B = "T3B_IMPULS_PULLBACK"     # momentum rally/dump -> pullback ke zona fib -> konfirmasi
TRIGGERS = (T1, T2, T3, T3B)


@dataclass
class RangeBox:
    tf: str
    high: float            # level (rata-rata kluster equal highs)
    low: float
    ext_high: float        # ekstrem tertinggi kluster
    ext_low: float
    touches_high: int
    touches_low: int
    start: pd.Timestamp
    end: pd.Timestamp
    atr: float
    edge_frac: float = 0.25

    @property
    def mid(self) -> float:
        return (self.high + self.low) / 2

    @property
    def height(self) -> float:
        return self.high - self.low

    @property
    def width_pct(self) -> float:
        return self.height / self.low * 100

    def position(self, price: float) -> str:
        if price > self.high:
            return "outside_up"
        if price < self.low:
            return "outside_down"
        if price <= self.low + self.edge_frac * self.height:
            return "demand_edge"
        if price >= self.high - self.edge_frac * self.height:
            return "supply_edge"
        return "mid"

    def to_dict(self) -> Dict[str, Any]:
        return {"tf": self.tf, "high": self.high, "low": self.low, "mid": self.mid, "width_pct": self.width_pct,
                "touches_high": self.touches_high, "touches_low": self.touches_low,
                "start": self.start.isoformat(), "end": self.end.isoformat()}


@dataclass
class Level:
    name: str
    price: float
    kind: str              # range_high | range_low | range_mid | swing | fvg | round | fib
    tf: str = "1h"


@dataclass
class Finding:
    kind: str              # salah satu TRIGGERS
    direction: str         # LONG | SHORT
    state: str             # ENTRY | ARMED
    level: float           # level yang diperebutkan
    entry: float
    zone: Tuple[float, float]
    stop_ref: float        # ekstrem sweep / ujung struktur (sebelum buffer)
    tf: str
    time: pd.Timestamp     # waktu candle pemicu
    detail: str = ""
    vol_ok: bool = False
    meta: Dict[str, Any] = field(default_factory=dict)


@dataclass
class Bias:
    direction: str         # LONG | SHORT | NEUTRAL
    score: float
    components: List[Dict[str, Any]]

    def to_dict(self) -> Dict[str, Any]:
        return {"direction": self.direction, "score": self.score, "components": self.components}
