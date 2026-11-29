"""Gate 'kapan TIDAK trading': kalender no-trade (FOMC/libur), akhir pekan, dan batas jumlah sinyal."""
from __future__ import annotations

from typing import Any, Dict, List

import pandas as pd

from ..utils import to_utc


def evaluate_gates(now: pd.Timestamp, cfg) -> Dict[str, Any]:
    g = cfg.section("gates")
    status, extra, reasons = "OK", 0.0, []
    for w in g.get("no_trade_windows", []) or []:
        s, e = to_utc(w["start"]), to_utc(w["end"])
        if s <= now <= e:
            mode = w.get("mode", "block")
            reasons.append(f"{w.get('note', 'no-trade window')} ({mode})")
            if mode == "block":
                status = "BLOCK"
            elif status != "BLOCK":
                status = "TIGHTEN"
                extra = max(extra, float(g.get("tighten_extra_score", 1.0)))
    mode = g.get("weekend_mode", "off")
    if now.dayofweek >= 5 and mode != "off":
        reasons.append(f"akhir pekan (volume rendah) mode={mode}")
        if mode == "block":
            status = "BLOCK"
        elif status != "BLOCK":
            status = "TIGHTEN"
            extra = max(extra, float(g.get("weekend_extra_score", 1.0)))
    return {"status": status, "extra_score": extra, "reasons": reasons}
