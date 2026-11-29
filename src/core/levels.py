"""Key level: swing S/R, FVG/imbalance, level bulat, fib, dan umur/decay zona."""
from __future__ import annotations

import math
from typing import List, Optional

import pandas as pd

from .indicators import swings
from .models import Level, RangeBox


def swing_levels(df: pd.DataFrame, a: float, k: int, tol_atr: float, max_n: int, tf: str) -> List[Level]:
    """Kluster swing high/low menjadi level S/R. Level dengan sentuhan lebih banyak diprioritaskan."""
    highs, lows = swings(df, k)
    pts = [(p, "R") for _, p in highs] + [(p, "S") for _, p in lows]
    pts.sort()
    tol = tol_atr * a
    clusters: List[List[float]] = []
    for p, _ in pts:
        if clusters and p - clusters[-1][-1] <= tol:
            clusters[-1].append(p)
        else:
            clusters.append([p])
    clusters.sort(key=lambda c: (-len(c), -c[-1]))
    out = []
    for c in clusters[:max_n]:
        out.append(Level(name=f"S/R {tf} x{len(c)}", price=sum(c) / len(c), kind="swing", tf=tf))
    return out


def round_levels(price: float, n: int = 3) -> List[Level]:
    if price <= 0:
        return []
    step = 10 ** (math.floor(math.log10(price)) - 1)           # contoh 60733 -> 1000; 1730 -> 100; 0.866 -> 0.01
    base = round(price / step) * step
    return [Level(name="level bulat", price=base + i * step, kind="round") for i in range(-n, n + 1)]


def find_fvgs(df: pd.DataFrame, a: float, min_atr: float, lookback: int = 120):
    """FVG 3 candle yang belum terisi penuh. Mengembalikan list (arah, bawah, atas, waktu)."""
    d = df.tail(lookback)
    out = []
    h, l, idx = d["high"].to_numpy(), d["low"].to_numpy(), d.index
    for i in range(2, len(d)):
        if l[i] > h[i - 2] and (l[i] - h[i - 2]) >= min_atr * a:          # bullish gap
            lo, hi = h[i - 2], l[i]
            if l[i + 1:].min() > lo if i + 1 < len(d) else True:           # belum terisi penuh
                out.append(("LONG", float(lo), float(hi), idx[i]))
        if h[i] < l[i - 2] and (l[i - 2] - h[i]) >= min_atr * a:          # bearish gap
            lo, hi = h[i], l[i - 2]
            if h[i + 1:].max() < hi if i + 1 < len(d) else True:
                out.append(("SHORT", float(lo), float(hi), idx[i]))
    return out


def fib_zone(direction: str, a_price: float, b_price: float, lo_r: float, hi_r: float):
    """Zona retrace antara lo_r..hi_r dari impuls a->b. Mengembalikan (zone_low, zone_high)."""
    span = b_price - a_price
    p1 = b_price - lo_r * span
    p2 = b_price - hi_r * span
    return (min(p1, p2), max(p1, p2))


def near_any(price: float, levels: List[float], tol: float) -> Optional[float]:
    best = None
    for p in levels:
        if abs(p - price) <= tol and (best is None or abs(p - price) < abs(best - price)):
            best = p
    return best


def structural_targets(direction: str, entry: float, rng: Optional[RangeBox], swing_lv: List[Level],
                       fvgs, rounds: List[Level]) -> List[Level]:
    """Kandidat target struktural searah posisi, urut dari terdekat."""
    cands: List[Level] = []
    if rng:
        for nm, p, k in (("EQ (tengah range)", rng.mid, "range_mid"), ("range high", rng.high, "range_high"),
                         ("range low", rng.low, "range_low")):
            cands.append(Level(nm, p, k))
    cands += list(swing_levels_to_targets(swing_lv))
    for d, lo, hi, _ in fvgs:
        # gap berlawanan arah trade menjadi magnet/target; ambil tepi terdekat ke arah trade
        edge = lo if direction == "LONG" else hi
        cands.append(Level("FVG " + ("bullish" if d == "LONG" else "bearish"), edge, "fvg"))
    cands += rounds
    sgn = 1 if direction == "LONG" else -1
    cands = [c for c in cands if (c.price - entry) * sgn > 0]
    cands.sort(key=lambda c: abs(c.price - entry))
    return cands


def swing_levels_to_targets(lv: List[Level]):
    return lv
