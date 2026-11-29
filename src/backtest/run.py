"""Backtest walk-forward: replay candle historis langkah demi langkah memakai KODE YANG SAMA dengan live
(analyze_symbol + select_signals + simulate_trade). Parameter TIDAK dioptimasi pada data ini.

Jalankan: python -m src.backtest.run --days 45 --step-hours 1 [--demo] [--sensitivity]
Bias yang tidak bisa dihilangkan (dicatat di summary): survivorship (universe = koin hari ini), data historis penyedia
bisa berbeda dari data live, sinyal berkorelasi antar koin pada jam yang sama."""
from __future__ import annotations

import argparse
import copy
import csv
import json
import logging
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd

from ..config_loader import Config, load_config
from ..core.engine import analyze_symbol, market_context, select_signals
from ..core.gates import evaluate_gates
from ..data.providers import ProviderChain
from ..logging_setup import setup_logging
from ..main import eval_cfg
from ..stats import TRADE_OUTCOMES, compute_stats, performance
from ..tracker.simulator import simulate_trade
from ..tracker.store import append_signal
from ..utils import stable_hash, tf_minutes, to_jsonable, utcnow

log = logging.getLogger("scalp.backtest")


def _upto(df: pd.DataFrame, t: pd.Timestamp, tf: str, n: int) -> pd.DataFrame:
    return df.loc[: t - pd.Timedelta(minutes=tf_minutes(tf))].tail(n)


def load_history(source, symbols: List[str], cfg: Config, days: int, end: pd.Timestamp) -> Dict[str, Dict[str, pd.DataFrame]]:
    need = {"15m": days * 96 + 520, "1h": days * 24 + 420, "4h": days * 6 + 260}
    out: Dict[str, Dict[str, pd.DataFrame]] = {}
    for s in symbols:
        try:
            out[s] = {tf: source.fetch(s, tf, n, end=end) for tf, n in need.items()}
        except Exception as exc:  # noqa: BLE001
            log.error("%s: gagal ambil histori: %s", s, exc)
    return out


def replay(source, cfg: Config, hist: Dict[str, Dict[str, pd.DataFrame]], start: pd.Timestamp, end: pd.Timestamp,
           step_hours: float) -> Dict[str, Dict[str, Any]]:
    ev = eval_cfg(cfg)
    window = pd.Timedelta(hours=float(cfg.get("signals.pending_expiry_hours")) + float(ev["max_hold_hours"]) + 0.2)
    ncfg = cfg.section("data")["candles"]
    signals: Dict[str, Dict[str, Any]] = {}
    t = start
    step = pd.Timedelta(hours=step_hours)
    while t <= end:
        frames_all = {}
        for s, fr in hist.items():
            frames_all[s] = {tf: _upto(fr[tf], t, tf, int(ncfg[tf])) for tf in ("4h", "1h", "15m")}
        mkt = None
        if "BTC/USDT" in frames_all and len(frames_all["BTC/USDT"]["1h"]) > 80:
            try:
                mkt = market_context(frames_all["BTC/USDT"], cfg)
            except Exception:  # noqa: BLE001
                mkt = None
        gates = evaluate_gates(t, cfg)
        cands: List[Dict[str, Any]] = []
        for s, fr in frames_all.items():
            try:
                cands += analyze_symbol(s, fr, mkt, t, cfg, gates)["candidates"]
            except Exception as exc:  # noqa: BLE001
                log.warning("%s @%s analisis gagal: %s", s, t, exc)
        for sig in select_signals(cands, signals, t, cfg):
            tmp = {"signals": {}, "meta": {}}
            if not append_signal(tmp, sig):
                continue
            sig = tmp["signals"][sig["id"]]
            tend = min(pd.Timestamp(sig["created_at"]) + window, end + window)
            n = int(window.total_seconds() / 60) + 5
            try:
                m1 = source.fetch(sig["symbol"], "1m", min(n, 1000), end=tend)
            except Exception as exc:  # noqa: BLE001
                log.warning("%s: 1m gagal (%s); sinyal dilewati", sig["symbol"], exc)
                continue
            out = simulate_trade(sig, m1, ev, tend)
            sig["state"], sig["result"] = out["state"], out["result"]
            signals[sig["id"]] = sig
        t += step
    return signals


def summarize(signals: Dict[str, Dict[str, Any]], cfg: Config, folds: int) -> Dict[str, Any]:
    ev = eval_cfg(cfg)
    sl = sorted(signals.values(), key=lambda s: s["created_at"])
    perf = performance(sl, ev)
    closed = [s for s in sl if (s.get("result") or {}).get("outcome") in TRADE_OUTCOMES]
    fold_stats = []
    if closed and folds > 1:
        size = max(1, len(closed) // folds)
        for k in range(folds):
            part = closed[k * size:(k + 1) * size] if k < folds - 1 else closed[k * size:]
            if not part:
                continue
            st = compute_stats([s["result"]["r"] for s in part], [pd.Timestamp(s["created_at"]) for s in part], ev)
            fold_stats.append({"fold": k + 1, "from": part[0]["created_at"], "to": part[-1]["created_at"], "n": st["n"],
                               "avg_r": st.get("avg_r"), "win_rate": st.get("win_rate"), "profit_factor": st.get("profit_factor"),
                               "total_r": st.get("total_r")})
        oos = closed[size:]
        oos_st = compute_stats([s["result"]["r"] for s in oos], [pd.Timestamp(s["created_at"]) for s in oos], ev)
    else:
        oos_st = {"n": 0}
    return {**perf, "folds": fold_stats, "oos": {k: oos_st.get(k) for k in ("n", "avg_r", "win_rate", "profit_factor", "ci_low", "ci_high")}}


def sensitivity(source, cfg: Config, hist, start, end, step_hours: float) -> List[Dict[str, Any]]:
    rows = []
    for path, vals in cfg.section("backtest")["sensitivity"].items():
        for v in vals:
            raw = copy.deepcopy(cfg.raw)
            cur = raw
            parts = path.split(".")
            for p in parts[:-1]:
                cur = cur[p]
            cur[parts[-1]] = v
            c2 = Config(raw)
            sig = replay(source, c2, hist, start, end, step_hours)
            st = summarize(sig, c2, 1)["stats"]
            rows.append({"param": path, "value": v, "n": st["n"], "avg_r": st.get("avg_r"), "profit_factor": st.get("profit_factor"),
                         "win_rate": st.get("win_rate")})
            log.info("sensitivitas %s=%s -> n=%s avgR=%s", path, v, st["n"], st.get("avg_r"))
    return rows


def run(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--output-dir", default="output")
    ap.add_argument("--days", type=int, default=0)
    ap.add_argument("--step-hours", type=float, default=0)
    ap.add_argument("--symbols", default="")
    ap.add_argument("--demo", action="store_true")
    ap.add_argument("--sensitivity", action="store_true")
    a = ap.parse_args(argv)
    out = Path(a.output_dir) / "backtest"
    out.mkdir(parents=True, exist_ok=True)
    setup_logging(os.getenv("LOG_LEVEL", "INFO"), str(Path(a.output_dir) / "engine.log"))
    cfg = load_config(a.config)
    days = a.days or int(cfg.get("backtest.days"))
    step = a.step_hours or float(cfg.get("backtest.step_hours"))
    syms = [s.strip() for s in a.symbols.split(",") if s.strip()] or list(cfg.get("backtest.symbols"))
    end = utcnow().floor("h")
    if a.demo:
        from ..data.synthetic import DemoSource
        source: Any = DemoSource(symbols=syms[:5] if len(syms) > 5 else syms, days=days + 12, now=end)
        syms = source.symbols
    else:
        d = cfg.section("data")
        source = ProviderChain(d["providers"], int(d["retries"]), float(d["backoff_seconds"]), float(d["timeout_seconds"]))
    hist = load_history(source, syms, cfg, days, end)
    start = end - pd.Timedelta(days=days)
    sigs = replay(source, cfg, hist, start, end, step)
    summ = summarize(sigs, cfg, int(cfg.get("backtest.folds")))
    summ.update({"generated": end.isoformat(), "demo": a.demo, "days": days, "step_hours": step, "symbols": list(hist),
                 "period": [start.isoformat(), end.isoformat()], "config_hash": stable_hash(cfg.raw),
                 "warning": "Backtest bukan bukti edge. Sampel kecil, sinyal berkorelasi, survivorship (universe=koin hari ini), "
                            "parameter = hipotesis. Validasi dengan forward test."})
    if a.sensitivity:
        summ["sensitivity"] = sensitivity(source, cfg, hist, start, end, step)
    (out / "summary.json").write_text(json.dumps(to_jsonable(summ), indent=1, ensure_ascii=False), encoding="utf-8")
    cols = ["id", "created_at", "symbol", "direction", "trigger", "grade", "score", "status", "entry", "stop", "stop_pct", "tp1", "tp2",
            "rr1", "state", "outcome", "r", "cost_r", "fill_time", "end_time", "ambiguous", "reason"]
    with open(out / "trades.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(cols)
        for s in sorted(sigs.values(), key=lambda x: x["created_at"]):
            r = s.get("result") or {}
            w.writerow([s["id"], s["created_at"], s["symbol"], s["direction"], s["trigger"], s.get("grade"), round(s["score"], 2),
                        s["status"], s["entry"], s["stop"], round(s["stop_pct"], 3), s["tp1"], s["tp2"], round(s["rr1"], 2),
                        s["state"], r.get("outcome"), r.get("r"), r.get("cost_r"), r.get("fill_time"), r.get("end_time"),
                        r.get("ambiguous"), r.get("reason")])
    st = summ["stats"]
    log.info("Backtest selesai: %d sinyal, %d trade, status %s", len(sigs), st["n"], st["status"])
    return 0


if __name__ == "__main__":
    raise SystemExit(run())
