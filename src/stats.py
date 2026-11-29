"""Statistik R-multiple: expectancy, PF, SQN, CI95, max drawdown, kesiapan (UNVERIFIABLE sampai sampel cukup).
Kerangka dipakai ulang dari mesin lama; ditambah distribusi hasil (CANCELED/EXPIRED/TIMEOUT) dan statistik per grup."""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

TRADE_OUTCOMES = ("SL", "TP1_BE", "TP2", "TIMEOUT")


def compute_stats(rs: List[float], times: Optional[List[pd.Timestamp]] = None, ev: Optional[dict] = None) -> Dict:
    ev = ev or {}
    n = len(rs)
    out: Dict = {"n": n, "status": "NO DATA"}
    if n == 0:
        return out
    a = np.array(rs, float)
    mean = float(a.mean())
    std = float(a.std(ddof=1)) if n > 1 else 0.0
    wins, losses = a[a > 0], a[a < 0]
    pf = float(wins.sum() / abs(losses.sum())) if losses.sum() < 0 else None
    sqn = float(math.sqrt(n) * mean / std) if std > 0 else None
    z = float(ev.get("ci_z", 1.96))
    ci = (mean - z * std / math.sqrt(n), mean + z * std / math.sqrt(n)) if n > 1 else (None, None)
    eq = np.cumsum(a)
    dd = float((np.maximum.accumulate(eq) - eq).max())
    weeks = 0.0
    if times:
        ts = pd.to_datetime(pd.Series(times), utc=True)
        weeks = float((ts.max() - ts.min()).total_seconds() / 604800)
    ready = {
        "trades": n >= int(ev.get("min_trades", 150)),
        "weeks": weeks >= float(ev.get("min_weeks", 20)),
        "ci_lower_positive": ci[0] is not None and ci[0] > 0,
        "profit_factor": pf is not None and pf >= float(ev.get("min_profit_factor", 1.2)),
    }
    if not (ready["trades"] and ready["weeks"]):
        status = "UNVERIFIABLE"     # sampel belum cukup -> JANGAN simpulkan apa pun
    else:
        status = "PASS" if all(ready.values()) else "FAIL"
    out.update({
        "wins": int((a > 0).sum()), "losses": int((a < 0).sum()), "win_rate": float((a > 0).mean()),
        "avg_r": mean, "std_r": std, "total_r": float(a.sum()), "profit_factor": pf, "sqn": sqn,
        "ci_low": ci[0], "ci_high": ci[1], "max_drawdown_r": dd, "weeks": weeks,
        "best_r": float(a.max()), "worst_r": float(a.min()), "readiness": ready, "status": status,
        "targets": {"min_trades": int(ev.get("min_trades", 150)), "min_weeks": float(ev.get("min_weeks", 20)),
                    "min_profit_factor": float(ev.get("min_profit_factor", 1.2))},
    })
    return out


def group_stats(rows: List[dict], key, ev: Optional[dict] = None) -> Dict[str, Dict]:
    groups: Dict[str, List[float]] = {}
    for t in rows:
        k = key(t) if callable(key) else str(t.get(key, "?"))
        groups.setdefault(str(k), []).append(float(t["r"]))
    res = {}
    for k, rs in groups.items():
        st = compute_stats(rs, None, ev)
        res[k] = {"n": st["n"], "win_rate": st.get("win_rate"), "avg_r": st.get("avg_r"),
                  "profit_factor": st.get("profit_factor"), "total_r": st.get("total_r")}
    return res


def session_of(ts: pd.Timestamp) -> str:
    h = ts.hour
    return "Asia 00-07" if h < 8 else "Eropa 08-13" if h < 14 else "AS 14-21" if h < 22 else "Larut 22-23"


def performance(signals: List[Dict[str, Any]], ev: Optional[dict] = None) -> Dict[str, Any]:
    """Statistik dari daftar sinyal (state final/berjalan). Hanya trade yang terisi dan tertutup yang dihitung sebagai R."""
    ev = ev or {}
    closed = [s for s in signals if (s.get("result") or {}).get("outcome") in TRADE_OUTCOMES]
    rows = []
    for s in closed:
        r = s["result"]
        rows.append({"r": r["r"], "trigger": s["trigger"], "direction": s["direction"], "symbol": s["symbol"],
                     "grade": s.get("grade", "?"), "created_at": s["created_at"], "outcome": r["outcome"],
                     "session": session_of(pd.Timestamp(s["created_at"]))})
    counts = {k: 0 for k in ("TP2", "TP1_BE", "SL", "TIMEOUT", "EXPIRED", "CANCELED", "INVALID", "OPEN", "TP1", "PENDING")}
    for s in signals:
        st = s.get("state", "PENDING")
        counts[st] = counts.get(st, 0) + 1
    total = max(1, len(signals))
    st = compute_stats([x["r"] for x in rows], [pd.Timestamp(x["created_at"]) for x in rows], ev)
    amb = sum(1 for s in closed if s["result"].get("ambiguous"))
    return {"stats": st, "counts": counts, "total_signals": len(signals), "ambiguous_trades": amb,
            "ratios": {k: counts[k] / total for k in ("SL", "CANCELED", "EXPIRED", "TP2", "TP1_BE", "TIMEOUT")},
            "by_trigger": group_stats(rows, "trigger", ev), "by_direction": group_stats(rows, "direction", ev),
            "by_symbol": group_stats(rows, "symbol", ev), "by_session": group_stats(rows, "session", ev),
            "by_grade": group_stats(rows, "grade", ev),
            "equity": _equity(closed)}


def _equity(closed: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out, tot = [], 0.0
    for s in sorted(closed, key=lambda x: x["result"]["end_time"]):
        tot += float(s["result"]["r"])
        out.append({"t": s["result"]["end_time"], "r": round(tot, 4)})
    return out
