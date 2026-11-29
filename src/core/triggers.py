"""Tiga trigger inti metode Eliz (tanpa trigger tidak ada sinyal) + varian momentum-pullback.

Semua fungsi hanya memakai candle TERTUTUP (tanpa look-ahead). Status temuan:
  ENTRY = syarat trigger terpenuhi (engine lalu memutuskan ENTRY ZONE vs PENDING LIMIT dan memeriksa basi/RR/SL)
  ARMED = menunggu aktivasi (mis. sweep belum close kembali ke dalam range, atau belum ada konfirmasi) -> watchlist, BUKAN sinyal
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, List, Optional

import numpy as np
import pandas as pd

from .indicators import swings
from .levels import fib_zone
from .models import T1, T2, T3, T3B, Finding, Level, RangeBox


@dataclass
class Ctx:
    h1: pd.DataFrame
    m15: pd.DataFrame
    atr1: float                      # ATR H1 terakhir (harga)
    rng: Optional[RangeBox]
    swing_lv: List[Level]
    vr15: pd.Series
    vr1: pd.Series
    cfg: Any
    price: float = 0.0
    extra: dict = field(default_factory=dict)

    def __post_init__(self):
        self.price = float(self.m15["close"].iloc[-1])


def _bull15(m15: pd.DataFrame) -> bool:
    b = m15.iloc[-1]
    return bool(b["close"] > b["open"])


def _bear15(m15: pd.DataFrame) -> bool:
    b = m15.iloc[-1]
    return bool(b["close"] < b["open"])


# ----------------------------------------------------------------------------- T1
def t1_deviation(ctx: Ctx) -> List[Finding]:
    rng = ctx.rng
    if rng is None:
        return []
    c = ctx.cfg.section("triggers")["dev"]
    max_age = int(ctx.cfg.get("triggers.max_signal_age_bars_15m"))
    a = ctx.atr1
    look = ctx.m15.tail(int(c["lookback_15m"]))
    vr = ctx.vr15.reindex(look.index)
    out: List[Finding] = []
    for direction in ("SHORT", "LONG"):
        short = direction == "SHORT"
        level = rng.high if short else rng.low
        pen = (look["high"] - level) if short else (level - look["low"])
        swept = (pen >= float(c["min_pen_atr"]) * a).to_numpy()
        if not swept.any():
            continue
        first = int(np.argmax(swept))
        last_sw = int(len(swept) - 1 - np.argmax(swept[::-1]))
        pen_max = float(pen.iloc[first:].max())
        if pen_max > float(c["max_pen_atr"]) * a:
            continue                                   # terlalu dalam: itu breakout, bukan deviation
        if len(look) - 1 - last_sw > max_age:
            continue                                   # basi
        sw = look.iloc[first:]
        ext = float(sw["high"].max() if short else sw["low"].min())
        vmax = float(vr[swept].max()) if vr[swept].notna().any() else float("nan")
        vol_ok = bool(vmax >= float(c["vol_mult"])) if not np.isnan(vmax) else False
        closes_back = bool(((sw["close"] < level) if short else (sw["close"] > level)).any())
        back_now = ctx.price < level if short else ctx.price > level
        if closes_back and back_now:
            if vol_ok or not bool(c["require_volume"]):
                state, det = "ENTRY", "sweep + close 15m kembali ke dalam range" + (" + lonjakan volume" if vol_ok else "")
            else:
                state, det = "ARMED", "sweep + close kembali, TANPA lonjakan volume (menunggu konfirmasi volume)"
        else:
            state, det = "ARMED", "sweep terjadi, menunggu close 15m kembali ke dalam range"
        off, z = float(c["entry_offset_atr"]) * a, float(c["zone_atr"]) * a
        entry = level - off if short else level + off
        zone = (level - z, level) if short else (level, level + z)
        out.append(Finding(kind=T1, direction=direction, state=state, level=level, entry=entry, zone=zone, stop_ref=ext,
                           tf="15m", time=look.index[last_sw], detail=det, vol_ok=vol_ok,
                           meta={"pen_atr": pen_max / a, "touches": rng.touches_high if short else rng.touches_low,
                                 "closed_back": closes_back, "vol_ratio": None if np.isnan(vmax) else vmax}))
    return out


# ----------------------------------------------------------------------------- T2
def t2_breakout_retest(ctx: Ctx) -> List[Finding]:
    rng = ctx.rng
    if rng is None:
        return []
    c = ctx.cfg.section("triggers")["bo"]
    a = ctx.atr1
    h1 = ctx.h1.tail(int(c["max_age_bars_1h"]) + 1)
    vr = ctx.vr1.reindex(h1.index)
    out: List[Finding] = []
    for direction in ("LONG", "SHORT"):
        long_ = direction == "LONG"
        level = rng.high if long_ else rng.low
        beyond = ((h1["close"] > level + float(c["min_close_atr"]) * a) if long_
                  else (h1["close"] < level - float(c["min_close_atr"]) * a)).to_numpy()
        volok = (vr >= float(c["vol_mult"])).to_numpy()
        cand = np.where(beyond & volok)[0]
        if len(cand) == 0:
            continue
        p = int(cand[0])
        after = h1["close"].iloc[p:]
        failed = (after.min() < level - float(c["fail_atr"]) * a) if long_ else (after.max() > level + float(c["fail_atr"]) * a)
        if failed:
            continue                                    # breakout gagal -> itu kandidat deviation, bukan T2
        t_break = h1.index[p] + pd.Timedelta(hours=1)
        m = ctx.m15[ctx.m15.index >= t_break]
        touch_tol = 0.1 * a
        touched = bool(((m["low"] <= level + touch_tol) if long_ else (m["high"] >= level - touch_tol)).any()) if len(m) else False
        dist = ((ctx.price - level) if long_ else (level - ctx.price)) / a
        if dist < -float(c["fail_atr"]):
            continue
        if touched and dist > float(c["late_atr"]):
            continue                                    # retest sudah terjadi, harga sudah lari: terlambat
        z, off = float(c["zone_atr"]) * a, float(c["entry_offset_atr"]) * a
        zone = (level - 0.2 * a, level + z) if long_ else (level - z, level + 0.2 * a)
        entry = level + off if long_ else level - off
        in_zone = zone[0] <= ctx.price <= zone[1]
        ref = level
        if touched and len(m):
            ref = float(min(level, m["low"].min())) if long_ else float(max(level, m["high"].max()))
        if in_zone:
            ok = _bull15(ctx.m15) and ctx.price > level if long_ else _bear15(ctx.m15) and ctx.price < level
            state = "ENTRY" if ok else "ARMED"
            det = "retest level yang di-breakout (close+volume), reaksi 15m terkonfirmasi" if ok else \
                "harga sedang retest level, menunggu candle 15m konfirmasi"
        else:
            state = "ENTRY"
            det = "breakout close H1 + volume; menunggu retest ke level (entry limit di retest)"
        out.append(Finding(kind=T2, direction=direction, state=state, level=level, entry=entry, zone=zone, stop_ref=ref,
                           tf="1h", time=h1.index[p], detail=det, vol_ok=True,
                           meta={"retest_touched": touched, "dist_atr": dist, "in_zone": in_zone,
                                 "touches": rng.touches_high if long_ else rng.touches_low}))
    return out


# ----------------------------------------------------------------------------- T3
def t3_reclaim(ctx: Ctx) -> List[Finding]:
    c = ctx.cfg.section("triggers")["reclaim"]
    a = ctx.atr1
    h1 = ctx.h1.tail(int(c["lookback_bars_1h"]))
    closes = h1["close"].to_numpy()
    nmin = int(c["min_closes_beyond"])
    conf = float(c["confirm_atr"]) * a
    levels: List[tuple] = []
    if ctx.rng:
        levels += [(ctx.rng.high, "range high"), (ctx.rng.low, "range low")]
    levels += [(l.price, l.name) for l in ctx.swing_lv if abs(l.price - ctx.price) <= 3 * a]
    out: List[Finding] = []
    seen = set()
    for L, name in levels:
        key = round(L, 8)
        if key in seen:
            continue
        seen.add(key)
        for direction in ("LONG", "SHORT"):
            long_ = direction == "LONG"
            wrong = (closes < L - conf) if long_ else (closes > L + conf)
            # cari run (>= nmin) terakhir di sisi salah yang berakhir sebelum candle terakhir
            j = -1
            run = 0
            for i in range(len(wrong) - 1):
                run = run + 1 if wrong[i] else 0
                if run >= nmin:
                    j = i
            if j < 0:
                continue
            # setelah run, semua close harus kembali ke sisi benar (reclaim) dan close terakhir > level + konfirmasi
            tail = closes[j + 1:]
            if len(tail) == 0:
                continue
            ok = (tail > L).all() and tail[-1] > L + conf if long_ else (tail < L).all() and tail[-1] < L - conf
            if not ok:
                continue
            dist = ((ctx.price - L) if long_ else (L - ctx.price)) / a
            if dist > float(ctx.cfg.get("triggers.bo.late_atr")):
                continue
            seg = h1.iloc[max(0, j - nmin + 1):j + 1]
            ext = float(seg["low"].min() if long_ else seg["high"].max())
            z, off = float(c["zone_atr"]) * a, float(c["entry_offset_atr"]) * a
            zone = (L - 0.2 * a, L + z) if long_ else (L - z, L + 0.2 * a)
            entry = L + off if long_ else L - off
            in_zone = zone[0] <= ctx.price <= zone[1]
            if in_zone:
                ok2 = _bull15(ctx.m15) if long_ else _bear15(ctx.m15)
                state = "ENTRY" if ok2 else "ARMED"
                det = f"reclaim {name}: retest + konfirmasi 15m" if ok2 else f"reclaim {name}: retest, menunggu konfirmasi 15m"
            else:
                state = "ENTRY"
                det = f"reclaim {name} (>= {nmin} close H1 di sisi salah, lalu kembali); entry limit di retest"
            out.append(Finding(kind=T3, direction=direction, state=state, level=float(L), entry=entry, zone=zone,
                               stop_ref=ext, tf="1h", time=h1.index[j + 1], detail=det, vol_ok=False,
                               meta={"level_name": name, "dist_atr": dist, "in_zone": in_zone, "touches": 1}))
    return out


def t3b_impulse_pullback(ctx: Ctx) -> List[Finding]:
    c = ctx.cfg.section("triggers")["impulse"]
    a = ctx.atr1
    h1 = ctx.h1.tail(int(c["lookback_bars_1h"]))
    hi, lo = swings(h1, 3)
    out: List[Finding] = []
    n = len(h1)
    for direction in ("LONG", "SHORT"):
        long_ = direction == "LONG"
        legs = []
        if long_:
            for i0, p0 in lo:
                after = h1["high"].iloc[i0:]
                i1 = i0 + int(np.argmax(after.to_numpy()))
                p1 = float(h1["high"].iloc[i1])
                legs.append((i0, p0, i1, p1))
        else:
            for i0, p0 in hi:
                after = h1["low"].iloc[i0:]
                i1 = i0 + int(np.argmin(after.to_numpy()))
                p1 = float(h1["low"].iloc[i1])
                legs.append((i0, p0, i1, p1))
        best = None
        for i0, p0, i1, p1 in legs:
            move = abs(p1 - p0)
            if move < float(c["min_impulse_atr"]) * a or move / p0 * 100 < float(c["min_impulse_pct"]):
                continue
            if i1 >= n - 3:
                continue                                 # impuls masih berjalan, belum ada pullback
            if best is None or i1 > best[2]:
                best = (i0, p0, i1, p1)
        if not best:
            continue
        i0, A, i1, B = best
        span = B - A
        retr = (B - ctx.price) / span if long_ else (ctx.price - B) / span
        # retr dihitung relatif panjang impuls: untuk SHORT span negatif
        retr = (B - ctx.price) / span
        if retr > float(c["retrace_max"]) or retr < 0:
            continue
        zlo, zhi = fib_zone(direction, A, B, float(c["retrace_min"]), 0.75)
        stop_ref = B - float(c["retrace_max"]) * span
        in_zone = (zlo - 0.2 * a) <= ctx.price <= (zhi + 0.2 * a)
        prev = ctx.m15.iloc[-2]
        last = ctx.m15.iloc[-1]
        confirm = (last["close"] > last["open"] and last["close"] > prev["high"]) if long_ else \
            (last["close"] < last["open"] and last["close"] < prev["low"])
        if not in_zone:
            continue
        state = "ENTRY" if confirm else "ARMED"
        det = "momentum -> pullback ke zona fib 0.5-0.75, reaksi 15m terkonfirmasi" if confirm else \
            "pullback sudah di zona fib 0.5-0.75, menunggu konfirmasi 15m"
        out.append(Finding(kind=T3B, direction=direction, state=state, level=float((zlo + zhi) / 2),
                           entry=float((zlo + zhi) / 2), zone=(float(zlo), float(zhi)), stop_ref=float(stop_ref), tf="1h",
                           time=h1.index[i1], detail=det, vol_ok=False,
                           meta={"impulse_a": A, "impulse_b": B, "retrace": retr, "touches": 1, "in_zone": True}))
    return out


def all_triggers(ctx: Ctx) -> List[Finding]:
    return t1_deviation(ctx) + t2_breakout_retest(ctx) + t3_reclaim(ctx) + t3b_impulse_pullback(ctx)
