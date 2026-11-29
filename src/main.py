"""Titik masuk: python -m src.main [--demo] [--evaluate-only] [--symbols A/USDT,B/USDT] [--no-site]

Alur satu run: ambil data -> konteks BTC -> analisis tiap koin -> pilih sinyal (batas/cooldown/dedup) ->
simpan (append-only) -> evaluasi sinyal berjalan dengan candle 1m -> statistik -> laporan JSON + situs.
Satu koin bermasalah tidak menggagalkan run. Tidak ada auto-trading."""
from __future__ import annotations

import argparse
import logging
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd

from .config_loader import Config, load_config
from .core.engine import analyze_symbol, market_context, select_signals
from .core.gates import evaluate_gates
from .data.providers import ProviderChain
from .logging_setup import setup_logging
from .report.build import build_site, write_json
from .stats import performance
from .tracker.store import StateError, append_signal, load_state, save_state, update_open, verify_immutable
from .utils import stable_hash, utcnow

log = logging.getLogger("scalp.main")
VERSION = "1.0.0"
DISCLAIMER = "Analisis otomatis berbasis aturan, BUKAN saran finansial. Tidak ada jaminan profit. Hasil simulasi bukan eksekusi nyata."


def eval_cfg(cfg: Config) -> Dict[str, Any]:
    ev = dict(cfg.section("evaluation"))
    ev["fee_pct_roundtrip"] = cfg.get("risk.fee_pct_roundtrip")
    ev["slippage_pct_roundtrip"] = cfg.get("risk.slippage_pct_roundtrip")
    ev.update({k: cfg.get(f"backtest.{k}") for k in ("min_trades", "min_weeks", "min_profit_factor", "ci_z")})
    return ev


def fetch_frames(source, symbol: str, cfg: Config) -> Dict[str, pd.DataFrame]:
    out = {}
    for tf, n in cfg.section("data")["candles"].items():
        out[tf] = source.fetch(symbol, tf, int(n))
    return out


def build_universe(source, cfg: Config) -> List[str]:
    u = cfg.section("universe")
    wl = [s for s in u.get("whitelist", []) if s]
    if wl:
        syms = wl
    else:
        rows = source.universe(cfg)
        syms = [r["symbol"] for r in rows[: int(u["top_n"])]]
    for s in u.get("always_load", []):
        if s not in syms:
            syms.append(s)
    return [s for s in syms if s not in set(u.get("blacklist", []))]


def run(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--state", default="data/state.json")
    ap.add_argument("--output-dir", default="output")
    ap.add_argument("--site-dir", default="site")
    ap.add_argument("--demo", action="store_true", help="data sintetis; TIDAK menulis state")
    ap.add_argument("--evaluate-only", action="store_true", help="hanya update hasil sinyal berjalan + statistik")
    ap.add_argument("--symbols", default="")
    ap.add_argument("--no-site", action="store_true")
    a = ap.parse_args(argv)
    t0 = time.time()
    out = Path(a.output_dir)
    setup_logging(os.getenv("LOG_LEVEL", "INFO"), str(out / "engine.log"))
    cfg = load_config(a.config)
    if a.symbols:
        cfg.raw["universe"]["whitelist"] = [s.strip() for s in a.symbols.split(",") if s.strip()]
    if a.demo:
        from .data.synthetic import DemoSource
        source: Any = DemoSource(days=20)
    else:
        d = cfg.section("data")
        source = ProviderChain(d["providers"], int(d["retries"]), float(d["backoff_seconds"]), float(d["timeout_seconds"]))
    now = utcnow().floor("s")
    state_path = Path(a.state if not a.demo else str(out / "demo_state.json"))
    state = load_state(state_path)
    ev = eval_cfg(cfg)
    errors: List[str] = []
    latest: Dict[str, Any] = {"version": VERSION, "run_at": now.isoformat(), "demo": a.demo, "disclaimer": DISCLAIMER,
                              "symbols": {}, "watch": [], "market": {}, "gates": {}, "scanned": 0, "accepted": 0, "errors": errors}
    try:
        if not a.evaluate_only:
            syms = build_universe(source, cfg)
            latest["universe"] = syms
            workers = int(cfg.get("data.max_workers"))

            def load(s: str):
                try:
                    return s, fetch_frames(source, s, cfg), None
                except Exception as exc:  # noqa: BLE001
                    return s, None, str(exc)

            with ThreadPoolExecutor(max_workers=workers) as ex:
                loaded = list(ex.map(load, syms))
            frames_by = {}
            for s, fr, err in loaded:
                if err:
                    errors.append(f"{s}: {err}")
                    log.error("%s: gagal ambil data: %s", s, err)
                else:
                    frames_by[s] = fr
            mkt = None
            if "BTC/USDT" in frames_by:
                try:
                    mkt = market_context(frames_by["BTC/USDT"], cfg)
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"konteks BTC: {exc}")
            else:
                errors.append("BTC/USDT tidak tersedia: filter altcoin dinonaktifkan")
            gates = evaluate_gates(now, cfg)
            latest["market"], latest["gates"] = mkt or {}, gates
            cands: List[Dict[str, Any]] = []
            for s, fr in frames_by.items():
                try:
                    r = analyze_symbol(s, fr, mkt, now, cfg, gates)
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"{s}: analisis gagal: {exc}")
                    log.exception("%s: analisis gagal", s)
                    continue
                latest["scanned"] += 1
                latest["symbols"][s] = {k: v for k, v in r.items() if k != "candidates"}
                latest["watch"] += r["watch"]
                cands += r["candidates"]
            if gates["status"] == "BLOCK":
                log.warning("Gate BLOCK: tidak ada sinyal baru (%s)", "; ".join(gates["reasons"]))
            accepted = select_signals(cands, state["signals"], now, cfg)
            for s in accepted:
                if append_signal(state, s):
                    latest["accepted"] += 1
            log.info("Sinyal baru: %d (kandidat %d)", latest["accepted"], len(cands))
        n = update_open(state, source, ev, now)
        log.info("Sinyal berjalan dievaluasi: %d", n)
        bad = verify_immutable(state)
        if bad:
            raise StateError(f"rencana sinyal berubah: {bad}")
    except StateError as exc:
        log.error("STATE ERROR: %s", exc)
        errors.append(str(exc))
        return 2
    perf = performance(list(state["signals"].values()), ev)
    sigs = sorted(state["signals"].values(), key=lambda s: s["created_at"], reverse=True)
    latest["active"] = [s for s in sigs if s.get("state") in ("PENDING", "OPEN", "TP1")]
    latest["performance_brief"] = {"stats": perf["stats"], "counts": perf["counts"]}
    latest["provider"] = source.summary() if hasattr(source, "summary") else {}
    latest["duration_s"] = round(time.time() - t0, 1)
    latest["config_hash"] = stable_hash(cfg.raw)
    state["meta"]["config_hash"] = latest["config_hash"]
    if not a.demo or True:
        save_state(state_path, state, now)
    write_json(out / "latest.json", latest)
    if not a.no_site:
        site = build_site(latest, state, perf, a.site_dir, backtest_dir=str(out / "backtest"))
        log.info("Situs dibangun: %s", site)
    log.info("Selesai dalam %.1f dtk | dipindai %d | sinyal baru %d | error %d", latest["duration_s"], latest["scanned"],
             latest["accepted"], len(errors))
    return 0


if __name__ == "__main__":
    sys.exit(run())
