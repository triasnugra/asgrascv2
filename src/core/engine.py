"""Pipeline analisis per simbol + pemilihan sinyal global (batas, cooldown, dedup). Satu codebase untuk live dan backtest."""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

import pandas as pd

from ..utils import stable_hash, to_utc
from .bias import btc_context, compute_bias
from .gates import evaluate_gates
from .indicators import atr, vol_ratio
from .levels import find_fvgs, round_levels, swing_levels
from .models import Finding
from .range_detect import detect_range
from .risk import build_plan, decide_status
from .scoring import grade_of, score_signal
from .triggers import Ctx, all_triggers

log = logging.getLogger("scalp.engine")
FINAL_STATES = ("TP2", "TP1_BE", "SL", "TIMEOUT", "EXPIRED", "CANCELED", "INVALID")


def market_context(frames: Dict[str, pd.DataFrame], cfg) -> Dict[str, Any]:
    """Konteks BTC (filter altcoin): bias, range, posisi."""
    h1 = frames["1h"]
    rng = detect_range(h1, "1h", cfg)
    bias = compute_bias(h1, frames.get("4h"), rng, None, cfg, is_btc=True)
    return btc_context(frames, rng, bias)


def _levels(h1: pd.DataFrame, h4: Optional[pd.DataFrame], a: float, price: float, cfg):
    lc = cfg.section("levels")
    sl = swing_levels(h1, a, 3, float(lc["cluster_tol_atr"]), int(lc["max_swing_levels"]), "1h")
    if h4 is not None and len(h4) > 20:
        a4 = float(atr(h4).iloc[-1])
        sl += swing_levels(h4, a4, int(lc["swing_k_htf"]), float(lc["cluster_tol_atr"]), 4, "4h")
    fvgs = find_fvgs(h1, a, float(lc["fvg_min_atr"]))
    return sl, fvgs, round_levels(price)


def analyze_symbol(symbol: str, frames: Dict[str, pd.DataFrame], mkt: Optional[Dict[str, Any]], now: pd.Timestamp,
                   cfg, gates: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Mengembalikan dict analisis: kandidat sinyal (belum dibatasi global), watchlist, penolakan beserta alasannya."""
    h1, m15, h4 = frames["1h"], frames["15m"], frames.get("4h")
    res: Dict[str, Any] = {"symbol": symbol, "asof": now.isoformat(), "candidates": [], "watch": [], "rejected": [],
                           "notes": [], "findings": 0}
    if len(h1) < 80 or len(m15) < 60:
        res["notes"].append("data tidak cukup")
        res["error"] = "data tidak cukup"
        return res
    price = float(m15["close"].iloc[-1])
    a = float(atr(h1).iloc[-1])
    res.update(price=price, atr1=a, atr_pct=a / price * 100)
    uc = cfg.section("universe")
    if res["atr_pct"] < float(uc["min_atr_pct_1h"]) or res["atr_pct"] > float(uc["max_atr_pct_1h"]):
        res["notes"].append(f"ATR 1h {res['atr_pct']:.2f}% di luar batas likuiditas/volatilitas")
        return res
    rng = detect_range(h1, "1h", cfg)
    bias = compute_bias(h1, h4, rng, mkt, cfg, is_btc=(symbol == "BTC/USDT"))
    sl, fvgs, rounds = _levels(h1, h4, a, price, cfg)
    res.update(bias=bias.to_dict(), range=rng.to_dict() if rng else None,
               levels=[{"name": l.name, "price": l.price, "kind": l.kind} for l in sl[:10]],
               position=rng.position(price) if rng else "no_range")
    if rng is None:
        res["notes"].append("tidak ada range valid di H1 (tidak ada setup berbasis range)")
    elif res["position"] == "mid":
        res["notes"].append("harga di tengah range (no man's land): hanya setup di tepi/zona kunci yang dipertimbangkan")
    ctx = Ctx(h1=h1, m15=m15, atr1=a, rng=rng, swing_lv=sl, vr15=vol_ratio(m15), vr1=vol_ratio(h1), cfg=cfg)
    findings = all_triggers(ctx)
    res["findings"] = len(findings)
    g = gates or evaluate_gates(now, cfg)
    min_score = float(cfg.get("scoring.min_score")) + float(g["extra_score"])
    conf_prices = {"fib/impuls": [], "FVG": [(lo + hi) / 2 for _, lo, hi, _ in fvgs], "level bulat": [r.price for r in rounds],
                   "S/R": [l.price for l in sl]}
    best: Dict[str, Dict[str, Any]] = {}
    for f in findings:
        base = {"symbol": symbol, "direction": f.direction, "trigger": f.kind, "detail": f.detail, "tf": f.tf,
                "level": f.level, "time": f.time.isoformat()}
        if f.state == "ARMED":
            res["watch"].append({**base, "zone": list(f.zone), "entry": f.entry, "stop_ref": f.stop_ref})
            continue
        if g["status"] == "BLOCK":
            res["rejected"].append({**base, "reason": "gate: " + "; ".join(g["reasons"])})
            continue
        status, why = decide_status(f, price, a)
        if status is None:
            res["rejected"].append({**base, "reason": why})
            continue
        counter = bias.direction not in ("NEUTRAL", f.direction)
        plan, why = build_plan(f, status, price, a, rng, sl, fvgs, rounds, cfg, counter)
        if plan is None:
            res["rejected"].append({**base, "reason": why})
            continue
        score, max_score, items = score_signal(f, plan, bias, h1, m15, a, conf_prices, cfg)
        if counter and score < float(cfg.get("bias.counter_trend_min_score")):
            res["rejected"].append({**base, "reason": f"counter-trend: skor {score:.1f} < {cfg.get('bias.counter_trend_min_score')}"})
            continue
        if score < min_score:
            res["rejected"].append({**base, "reason": f"skor {score:.1f} < minimum {min_score:.1f}"})
            continue
        asof = now.isoformat()
        sig = {
            "id": stable_hash([symbol, f.direction, f.kind, round(f.level, 8), f.time.isoformat()]),
            "symbol": symbol, "direction": f.direction, "trigger": f.kind, "trigger_tf": f.tf,
            "status": status, "state": "PENDING",
            "created_at": asof, "price_at_signal": price,
            "expires_at": (now + pd.Timedelta(hours=float(cfg.get("signals.pending_expiry_hours")))).isoformat(),
            "level": f.level, "zone": list(f.zone), "atr1": a,
            **plan,
            "score": score, "max_score": max_score, "grade": grade_of(score, cfg, min_score), "score_items": items,
            "reasons": [f.detail], "bias": bias.direction, "bias_score": bias.score,
            "warnings": (["counter-trend"] if counter else []) + (["gate: " + "; ".join(g["reasons"])] if g["reasons"] else []),
        }
        sig["plan_hash"] = stable_hash({k: sig[k] for k in ("symbol", "direction", "trigger", "entry", "stop", "tp1", "tp2",
                                                             "tp1_close_pct", "be_stop", "created_at", "price_at_signal")})
        k = f.direction
        if k not in best or sig["score"] > best[k]["score"]:
            best[k] = sig
    res["candidates"] = list(best.values())
    res["chart"] = {"15m": _candles(m15, 96), "1h": _candles(h1, 120)}
    return res


def _candles(df: pd.DataFrame, n: int) -> List[List[float]]:
    d = df.tail(n)
    return [[int(t.timestamp()), float(r.open), float(r.high), float(r.low), float(r.close), float(r.volume)]
            for t, r in zip(d.index, d.itertuples())]


# ---------------------------------------------------------------- pemilihan global
def active_at(sig: Dict[str, Any], now: pd.Timestamp) -> bool:
    if to_utc(sig["created_at"]) > now:
        return False
    res = sig.get("result") or {}
    end = res.get("end_time")
    if end:
        return to_utc(end) > now
    return sig.get("state") not in FINAL_STATES


def select_signals(cands: List[Dict[str, Any]], signals: Dict[str, Dict[str, Any]], now: pd.Timestamp, cfg) -> List[Dict[str, Any]]:
    """Terapkan batas aktif/pending/harian, cooldown setelah SL, dan dedup. Mengembalikan sinyal yang diterima (dengan alasan penolakan di `skipped`)."""
    sc = cfg.section("signals")
    allsig = list(signals.values())
    active = [s for s in allsig if active_at(s, now)]
    day0 = now.floor("D")
    today = [s for s in allsig if to_utc(s["created_at"]) >= day0]
    accepted: List[Dict[str, Any]] = []
    skipped: List[Dict[str, str]] = []
    cd = pd.Timedelta(hours=float(sc["cooldown_hours_after_sl"]))
    for s in sorted(cands, key=lambda x: (-x["score"], -x["rr1"])):
        pool = active + accepted
        reason = ""
        if s["id"] in signals:
            reason = "sudah pernah diterbitkan (id sama)"
        elif len(pool) >= int(sc["max_active"]):
            reason = f"batas sinyal aktif {sc['max_active']} tercapai"
        elif len(today) + len(accepted) >= int(sc["max_per_day"]):
            reason = f"batas harian {sc['max_per_day']} tercapai"
        elif s["status"] == "PENDING LIMIT" and sum(1 for p in pool if p["status"] == "PENDING LIMIT" and p.get("state") == "PENDING") >= int(sc["max_pending"]):
            reason = "batas pending aktif tercapai"
        elif s["status"] == "PENDING LIMIT" and any(p["symbol"] == s["symbol"] and p["status"] == "PENDING LIMIT" and p.get("state") == "PENDING" for p in pool):
            reason = "sudah ada pending aktif untuk koin ini"
        else:
            for p in pool:
                if p["symbol"] == s["symbol"] and p["direction"] == s["direction"] and \
                        abs(p["level"] - s["level"]) <= float(sc["dedup_zone_atr"]) * s["atr1"]:
                    reason = "duplikat zona (koin+arah+level) dengan sinyal aktif"
                    break
        if not reason:
            for p in allsig:
                r = p.get("result") or {}
                if p["symbol"] == s["symbol"] and p["direction"] == s["direction"] and r.get("outcome") == "SL" and r.get("end_time") \
                        and now - to_utc(r["end_time"]) < cd:
                    reason = f"cooldown {sc['cooldown_hours_after_sl']} jam setelah SL"
                    break
        if reason:
            skipped.append({"id": s["id"], "symbol": s["symbol"], "reason": reason})
            continue
        accepted.append(s)
    for sk in skipped:
        log.info("sinyal %s %s dilewati: %s", sk["symbol"], sk["id"], sk["reason"])
    return accepted
