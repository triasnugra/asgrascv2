"""Bias multi-timeframe + konteks BTC (filter altcoin)."""
from __future__ import annotations

from typing import Any, Dict, Optional

import pandas as pd

from .indicators import ema, structure, swings
from .models import Bias, RangeBox


def compute_bias(h1: pd.DataFrame, h4: Optional[pd.DataFrame], rng: Optional[RangeBox], btc: Optional[Dict[str, Any]],
                 cfg, is_btc: bool = False) -> Bias:
    bc = cfg.section("bias")
    comps = []
    score = 0.0
    hi, lo = swings(h1, 3)
    s1 = structure(hi, lo)
    comps.append({"name": "struktur H1 (HH/HL vs LH/LL)", "value": s1})
    score += s1
    if h4 is not None and len(h4) > 20:
        h4h, h4l = swings(h4, 3)
        s4 = structure(h4h, h4l)
        comps.append({"name": "struktur H4", "value": s4})
        score += s4
    e = ema(h1["close"], int(bc["ema_period"]))
    price = float(h1["close"].iloc[-1])
    ev = 1 if price > float(e.iloc[-1]) else -1
    comps.append({"name": f"harga vs EMA{bc['ema_period']} H1", "value": ev})
    score += ev
    if rng is not None:
        pos = rng.position(price)
        rv = 1 if pos == "outside_up" else -1 if pos == "outside_down" else 0
        comps.append({"name": "posisi terhadap range H1", "value": rv, "note": pos})
        score += 0.5 * rv
    if btc is not None and not is_btc:
        bv = {"LONG": 1, "SHORT": -1}.get(btc.get("bias", "NEUTRAL"), 0)
        comps.append({"name": "bias BTC (filter altcoin)", "value": bv})
        score += bv
    d = "LONG" if score >= float(bc["long_threshold"]) else "SHORT" if score <= float(bc["short_threshold"]) else "NEUTRAL"
    return Bias(direction=d, score=float(score), components=comps)


def btc_context(btc_frames: Dict[str, pd.DataFrame], rng: Optional[RangeBox], bias: Bias) -> Dict[str, Any]:
    price = float(btc_frames["1h"]["close"].iloc[-1])
    ctx = {"price": price, "bias": bias.direction, "bias_score": bias.score,
           "range": rng.to_dict() if rng else None,
           "position": rng.position(price) if rng else "no_range"}
    if rng is None:
        ctx["note"] = "BTC tidak dalam range yang valid"
    elif ctx["position"] == "mid":
        ctx["note"] = "BTC di tengah range (no man's land): hindari BTC, fokus altcoin di tepi range"
    return ctx
