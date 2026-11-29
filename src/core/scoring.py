"""Skor sinyal beserta rincian. Bobot = HIPOTESIS di config.yaml (bukan hasil optimasi)."""
from __future__ import annotations

from typing import Any, Dict, List, Tuple

import pandas as pd

from .indicators import candle_pattern, ema_flip, obv, rsi, rsi_divergence
from .levels import near_any
from .models import Bias, Finding, T1


def score_signal(f: Finding, plan: Dict[str, Any], bias: Bias, h1: pd.DataFrame, m15: pd.DataFrame, a: float,
                 confluence_prices: Dict[str, List[float]], cfg) -> Tuple[float, float, List[Dict[str, Any]]]:
    sc = cfg.section("scoring")
    w = sc["weights"]
    items: List[Dict[str, Any]] = []

    def add(label: str, pts: float, note: str = "", group: str = "") -> None:
        items.append({"label": label, "points": float(pts), "note": note, "group": group})

    add("trigger terpenuhi", w["trigger_base"], f.detail, "trigger")
    if bias.direction == f.direction:
        add("bias searah", w["bias_aligned"], f"bias {bias.direction} (skor {bias.score:+.1f})", "bias")
    elif bias.direction != "NEUTRAL":
        add("counter-trend", w["bias_counter"], f"bias {bias.direction} melawan sinyal", "bias")
    if f.vol_ok:
        add("lonjakan volume", w["volume_spike"], "volume di atas rata-rata", "konfirmasi")
    touches = int(f.meta.get("touches", 1))
    if touches <= 2:
        add("level relatif segar", w["first_reaction"], f"{touches} sentuhan sebelumnya", "level")
    elif f.kind == T1 and touches >= 3:
        add("three-tap + deviation", w["range_touches_3"], f"{touches} sentuhan", "level")
    tol = float(cfg.get("levels.confluence_tol_atr")) * a
    hit = []
    for nm, prices in confluence_prices.items():
        if near_any(f.level, prices, tol) is not None:
            hit.append(nm)
    if hit:
        add("konfluensi level", w["confluence"], ", ".join(hit), "level")
    if any(s in (plan["tp1_source"], plan["tp2_source"]) for s in ("range high", "range low")):
        add("target = kolam likuiditas (equal highs/lows)", w["liquidity_proxy"], "PROXY, bukan heatmap", "likuiditas")
    flip = ema_flip(h1, 26)
    if flip == (1 if f.direction == "LONG" else -1):
        add("EMA flip", w["ema_flip"], "EMA26 H1 resistance/support berbalik", "indikator")
    div = rsi_divergence(h1, rsi(h1["close"]), 3)
    if div == (1 if f.direction == "LONG" else -1):
        add("divergence RSI", w["rsi_divergence"], "", "indikator")
    o = obv(m15)
    if len(o) > 13 and ((o.iloc[-1] > o.iloc[-13]) if f.direction == "LONG" else (o.iloc[-1] < o.iloc[-13])):
        add("OBV searah", w["obv_confirm"], "", "indikator")
    pat = candle_pattern(m15)
    if pat and ((pat.startswith("bull") and f.direction == "LONG") or (pat.startswith("bear") and f.direction == "SHORT")):
        add("pola candle", w["candle_pattern"], pat, "indikator")
    if plan["rr1"] >= float(cfg.get("risk.rr_ideal")):
        add("RR1 ideal", w["rr_ideal"], f"RR1 {plan['rr1']:.2f}", "risiko")
    score = sum(i["points"] for i in items)
    max_score = sum(float(v) for v in w.values() if float(v) > 0)
    return float(score), float(max_score), items


def grade_of(score: float, cfg, min_score: float) -> str:
    sc = cfg.section("scoring")
    if score >= float(sc["grade_a"]):
        return "A"
    if score >= float(sc["grade_b"]):
        return "B"
    if score >= min_score:
        return "C"
    return "-"
