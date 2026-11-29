"""Manajemen risiko: SL struktural + buffer ATR, biaya dalam R, RR ke target struktural, uji basi (stale)."""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from .levels import structural_targets
from .models import Finding, Level, RangeBox


def decide_status(f: Finding, price: float, a: float) -> Tuple[Optional[str], str]:
    """ENTRY ZONE bila harga di zona entry; PENDING LIMIT bila harga masih di sisi 'jauh'; None bila sudah melewati zona."""
    lo, hi = f.zone
    tol = 0.1 * a
    if lo - tol <= price <= hi + tol:
        return "ENTRY ZONE", ""
    long_ = f.direction == "LONG"
    passed = price < lo - tol if long_ else price > hi + tol      # sudah melewati zona ke arah SL
    if passed:
        return None, "harga sudah melewati zona entry"
    return "PENDING LIMIT", ""


def build_plan(f: Finding, status: str, price: float, a: float, rng: Optional[RangeBox], swing_lv: List[Level],
               fvgs, rounds: List[Level], cfg, counter_trend: bool) -> Tuple[Optional[Dict[str, Any]], str]:
    rc = cfg.section("risk")
    sc = cfg.section("signals")
    long_ = f.direction == "LONG"
    sg = 1 if long_ else -1
    entry = float(min(max(price, f.zone[0]), f.zone[1])) if status == "ENTRY ZONE" else float(f.entry)
    stop = float(f.stop_ref - sg * float(rc["sl_atr_buffer"]) * a)
    if (entry - stop) * sg <= 0:
        return None, "stop berada di sisi yang salah dari entry"
    risk = abs(entry - stop)
    stop_pct = risk / entry * 100
    if stop_pct > float(rc["sl_pct_max"]):
        return None, f"SL {stop_pct:.2f}% > batas {rc['sl_pct_max']}% (dibuang, tidak dilebarkan)"
    cost_pct = float(rc["fee_pct_roundtrip"]) + float(rc["slippage_pct_roundtrip"])
    cost_r = cost_pct / stop_pct
    if cost_r > float(rc["max_cost_r"]):
        return None, f"SL {stop_pct:.2f}% terlalu sempit: biaya {cost_r:.3f}R > {rc['max_cost_r']}R"
    cands = structural_targets(f.direction, entry, rng, swing_lv, fvgs, rounds)
    rr_min = float(rc["rr_min"])
    tp1 = next((c for c in cands if abs(c.price - entry) >= rr_min * risk), None)
    if tp1 is None:
        return None, f"tidak ada target struktural dengan RR >= {rr_min}"
    d1 = abs(tp1.price - entry)
    if d1 > float(rc["max_tp1_dist_atr"]) * a:
        return None, f"TP1 struktural terlalu jauh untuk scalp ({d1 / a:.1f} ATR > {rc['max_tp1_dist_atr']})"
    tp2 = next((c for c in cands if abs(c.price - entry) >= max(d1 + 0.5 * risk, float(rc["rr_ideal"]) * risk)
                and c.price != tp1.price and (c.price - tp1.price) * sg > 0), None)
    if tp2 is None or abs(tp2.price - entry) > float(rc["max_tp2_dist_atr"]) * a:
        return None, "tidak ada target struktural untuk TP2 dalam jangkauan scalp"
    d2 = abs(tp2.price - entry)
    rr1, rr2 = d1 / risk, d2 / risk
    if counter_trend and rr1 < float(rc["rr_counter"]):
        return None, f"counter-trend butuh RR1 >= {rc['rr_counter']} (didapat {rr1:.2f})"
    frac = float(rc["tp1_close_pct"]) / 100
    # uji basi (anti 'entry basi' pada data lama)
    if status == "PENDING LIMIT":
        dist_atr = abs(price - entry) / a
        if dist_atr > float(sc["max_entry_dist_atr"]):
            return None, f"entry limit terlalu jauh dari harga ({dist_atr:.2f} ATR > {sc['max_entry_dist_atr']})"
        progress = (price - entry) / (tp1.price - entry)
        if progress > float(sc["max_progress_to_tp1"]):
            return None, f"harga sudah menempuh {progress * 100:.0f}% jarak entry->TP1 (sinyal basi)"
    over = (entry - price) * sg / risk          # harga melewati entry ke arah SL (>0 = melewati)
    if over > float(sc["max_overshoot_risk"]):
        return None, "harga sudah melewati entry terlalu dalam ke arah SL"
    be = entry + sg * entry * float(rc["be_offset_pct"]) / 100
    return {
        "entry": entry, "stop": stop, "stop_pct": stop_pct, "cost_r": cost_r,
        "tp1": float(tp1.price), "tp1_source": tp1.name, "tp2": float(tp2.price), "tp2_source": tp2.name,
        "rr1": rr1, "rr2": rr2, "blended_rr": frac * rr1 + (1 - frac) * rr2,
        "tp1_close_pct": float(rc["tp1_close_pct"]), "be_stop": float(be),
    }, ""
