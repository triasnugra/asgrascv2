"""Evaluator hasil trade memakai candle 1 MENIT (ditulis ulang; mesin lama memakai 15m).

Aturan konservatif (hipotesis, hindari hasil terlalu bagus):
 - Urutan sentuhan harga ditentukan dari candle 1m. Bila dalam SATU candle 1m stop dan target tersentuh
   sekaligus (urutan tidak diketahui) -> STOP dihitung duluan (setelah TP1: BE duluan) dan `ambiguous=True`.
 - PENDING LIMIT terisi hanya jika harga menyentuh entry. Candle tempat limit terisi hanya dicek stop-nya.
 - TP1 tercapai sebelum entry terisi -> CANCELED (alasan eksplisit, bukan hasil trade).
 - Pending melewati `expires_at` -> EXPIRED (dicatat terpisah dari CANCELED).
 - ENTRY ZONE diisi pada OPEN candle 1m berikutnya setelah sinyal (bukan pada harga ideal).
 - TP1 menutup tp1_close_pct; sisanya stop di BE+ lalu ke TP2. Lewat max_hold_hours -> TIMEOUT (mark-to-market).
 - Biaya (fee+slippage pulang-pergi, %) / stop% dikurangkan dalam R dari setiap trade yang terisi.
"""
from __future__ import annotations

from typing import Any, Dict, List

import pandas as pd

from ..utils import to_utc

MIN = pd.Timedelta(minutes=1)
TRADE_OUTCOMES = ("SL", "TP1_BE", "TP2", "TIMEOUT")


def simulate_trade(sig: Dict[str, Any], candles: pd.DataFrame, ev: Dict[str, Any], now: pd.Timestamp) -> Dict[str, Any]:
    """Mengembalikan {'state': ..., 'result': {...}}. Idempoten: dihitung ulang dari awal tiap kali dipanggil."""
    long_ = sig["direction"] == "LONG"
    sg = 1 if long_ else -1
    entry, stop, tp1, tp2, be = (float(sig[k]) for k in ("entry", "stop", "tp1", "tp2", "be_stop"))
    f = float(sig["tp1_close_pct"]) / 100
    created = to_utc(sig["created_at"])
    expires = to_utc(sig["expires_at"])
    hold = pd.Timedelta(hours=float(ev.get("max_hold_hours", 12)))
    cost_pct = float(ev.get("fee_pct_roundtrip", 0.08)) + float(ev.get("slippage_pct_roundtrip", 0.04))
    cs = candles[candles.index >= created.ceil("1min")]
    events: List[Dict[str, str]] = []
    res: Dict[str, Any] = {"fill_time": None, "fill_price": None, "end_time": None, "outcome": "", "r": None, "r_gross": None,
                           "cost_r": None, "ambiguous": False, "reason": "", "stage": 0, "events": events, "mtm": False,
                           "candles_checked": int(len(cs))}

    def finish_nontrade(state: str, reason: str, ts: pd.Timestamp) -> Dict[str, Any]:
        res.update(outcome=state, reason=reason, end_time=ts.isoformat())
        events.append({"t": ts.isoformat(), "ev": state + ": " + reason})
        return {"state": state, "result": res}

    def touched(hi: float, lo: float, price: float, above: bool) -> bool:
        return hi >= price if above else lo <= price

    filled = False
    fill_price = entry
    fill_ts = None
    stage = 1
    risk = abs(entry - stop)
    cost_r = 0.0
    last_close = entry

    def money(r_gross: float) -> float:
        return round(r_gross - cost_r, 4)

    def close_trade(outcome: str, r_gross: float, ts: pd.Timestamp, ambiguous: bool = False) -> Dict[str, Any]:
        res.update(outcome=outcome, r_gross=round(r_gross, 4), r=money(r_gross), cost_r=round(cost_r, 4), end_time=ts.isoformat(),
                   stage=stage, ambiguous=res["ambiguous"] or ambiguous, mtm=False)
        events.append({"t": ts.isoformat(), "ev": outcome})
        return {"state": outcome, "result": res}

    for ts, row in cs.iterrows():
        hi, lo, op, cl = float(row["high"]), float(row["low"]), float(row["open"]), float(row["close"])
        close_ts = ts + MIN
        if not filled:
            if sig["status"] == "ENTRY ZONE":
                fill_price = op
                if (fill_price - stop) * sg <= 0:
                    return finish_nontrade("CANCELED", "gap: harga pembukaan sudah di luar SL", ts)
                if (tp1 - fill_price) * sg <= 0:
                    return finish_nontrade("CANCELED", "harga sudah di TP1 saat entry", ts)
                filled, fill_ts = True, ts
                risk = abs(fill_price - stop)
                cost_r = cost_pct / (risk / fill_price * 100)
                res.update(fill_time=ts.isoformat(), fill_price=fill_price)
                events.append({"t": ts.isoformat(), "ev": f"FILL @ {fill_price}"})
                # candle pengisian: hanya cek stop
                if touched(hi, lo, stop, not long_):
                    return close_trade("SL", -1.0, close_ts, ambiguous=touched(hi, lo, tp1, long_))
                last_close = cl
                continue
            if ts >= expires:
                return finish_nontrade("EXPIRED", "pending kedaluwarsa", expires)
            entry_touch = (lo <= entry) if long_ else (hi >= entry)
            tp1_touch = (hi >= tp1) if long_ else (lo <= tp1)
            if tp1_touch and not entry_touch:
                return finish_nontrade("CANCELED", "TP1 tercapai sebelum entry terisi", ts)
            if entry_touch:
                filled, fill_ts, fill_price = True, ts, entry
                risk = abs(entry - stop)
                cost_r = cost_pct / (risk / entry * 100)
                res.update(fill_time=ts.isoformat(), fill_price=entry)
                events.append({"t": ts.isoformat(), "ev": f"FILL @ {entry}"})
                if (lo <= stop) if long_ else (hi >= stop):
                    return close_trade("SL", -1.0, close_ts)
                if tp1_touch:
                    res["ambiguous"] = True       # entry & TP1 dalam satu candle: tidak dikreditkan di candle ini
                last_close = cl
            continue
        r1 = abs(tp1 - fill_price) / risk
        r2 = abs(tp2 - fill_price) / risk
        be_r = (be - fill_price) * sg / risk
        if stage == 1:
            stop_hit = (lo <= stop) if long_ else (hi >= stop)
            tp1_hit = (hi >= tp1) if long_ else (lo <= tp1)
            if stop_hit:
                return close_trade("SL", -1.0, close_ts, ambiguous=tp1_hit)
            if tp1_hit:
                stage = 2
                res["stage"] = 2
                events.append({"t": ts.isoformat(), "ev": "TP1 (stop -> BE)"})
                be_hit = (lo <= be) if long_ else (hi >= be)
                tp2_hit = (hi >= tp2) if long_ else (lo <= tp2)
                if be_hit:
                    return close_trade("TP1_BE", f * r1 + (1 - f) * be_r, close_ts, ambiguous=True)
                if tp2_hit:
                    return close_trade("TP2", f * r1 + (1 - f) * r2, close_ts)
        else:
            be_hit = (lo <= be) if long_ else (hi >= be)
            tp2_hit = (hi >= tp2) if long_ else (lo <= tp2)
            if be_hit:
                return close_trade("TP1_BE", f * r1 + (1 - f) * be_r, close_ts, ambiguous=tp2_hit)
            if tp2_hit:
                return close_trade("TP2", f * r1 + (1 - f) * r2, close_ts)
        last_close = cl
        if fill_ts is not None and close_ts - fill_ts >= hold:
            mark = (cl - fill_price) * sg / risk
            rg = mark if stage == 1 else f * r1 + (1 - f) * mark
            return close_trade("TIMEOUT", rg, close_ts)
    if not filled:
        if now >= expires:
            return finish_nontrade("EXPIRED", "pending kedaluwarsa", expires)
        return {"state": "PENDING", "result": res}
    r1 = abs(tp1 - fill_price) / risk
    mark = (last_close - fill_price) * sg / risk
    rg = mark if stage == 1 else f * r1 + (1 - f) * mark
    res.update(r=money(rg), r_gross=round(rg, 4), cost_r=round(cost_r, 4), stage=stage, mtm=True,
               reason="TP1 tercapai, sisa berjalan" if stage == 2 else "posisi terbuka (mark-to-market)")
    return {"state": "TP1" if stage == 2 else "OPEN", "result": res}
