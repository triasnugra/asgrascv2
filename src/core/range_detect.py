"""Deteksi range otomatis di H1/H4: swing high/low berulang (equal highs/lows), kompresi, durasi minimum."""
from __future__ import annotations

from typing import List, Optional, Tuple

import numpy as np
import pandas as pd

from .indicators import atr, swings
from .models import RangeBox


def _best_cluster(points: List[Tuple[int, float]], tol: float, top: bool) -> Optional[List[Tuple[int, float]]]:
    """Cari kluster swing dengan sentuhan terbanyak (seri -> yang lebih ekstrem)."""
    if not points:
        return None
    best: Optional[List[Tuple[int, float]]] = None
    for _, anchor in points:
        cl = [(i, p) for i, p in points if abs(p - anchor) <= tol]
        if best is None or len(cl) > len(best) or (
                len(cl) == len(best) and ((anchor > np.mean([p for _, p in best])) if top else (anchor < np.mean([p for _, p in best])))):
            best = cl
    return best


def detect_range(df: pd.DataFrame, tf: str, cfg) -> Optional[RangeBox]:
    """Range dihitung dari candle SEBELUM `exclude_recent` candle terakhir agar sweep terbaru tidak membentuk range."""
    rc = cfg.section("range")
    ex = int(rc["exclude_recent"])
    d = df.iloc[: len(df) - ex].tail(int(rc["lookback_bars"]))
    if len(d) < int(rc["min_bars"]) + 2 * int(rc["swing_k"]):
        return None
    a = float(atr(d).iloc[-1])
    if not a > 0:
        return None
    tol = float(rc["touch_tol_atr"]) * a
    highs, lows = swings(d, int(rc["swing_k"]))
    ch = _best_cluster(highs, tol, True)
    cl = _best_cluster(lows, tol, False)
    if not ch or not cl:
        return None
    if len(ch) < int(rc["min_touches"]) or len(cl) < int(rc["min_touches"]):
        return None
    hi = float(np.mean([p for _, p in ch]))
    lo = float(np.mean([p for _, p in cl]))
    if hi <= lo:
        return None
    width = (hi - lo) / lo * 100
    if not (float(rc["width_min_pct"]) <= width <= float(rc["width_max_pct"])):
        return None
    first = min(i for i, _ in ch + cl)
    last = max(i for i, _ in ch + cl)
    if last - first < int(rc["min_bars"]):
        return None
    seg = d.iloc[first:]
    inside = ((seg["close"] <= hi + 0.25 * a) & (seg["close"] >= lo - 0.25 * a)).mean()
    if inside < float(rc["containment"]):
        return None
    return RangeBox(tf=tf, high=hi, low=lo, ext_high=float(max(p for _, p in ch)), ext_low=float(min(p for _, p in cl)),
                    touches_high=len(ch), touches_low=len(cl), start=d.index[first], end=d.index[-1], atr=a,
                    edge_frac=float(rc["edge_frac"]))
