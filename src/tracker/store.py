"""Penyimpanan state sinyal: append-only. Rencana sinyal (entry/SL/TP) tidak boleh diubah setelah diterbitkan."""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd

from ..core.engine import FINAL_STATES
from ..utils import stable_hash, to_jsonable, to_utc, utcnow
from .simulator import simulate_trade

log = logging.getLogger("scalp.tracker")
PLAN_KEYS = ("symbol", "direction", "trigger", "entry", "stop", "tp1", "tp2", "tp1_close_pct", "be_stop", "created_at",
             "price_at_signal")
REQUIRED = ("id", "symbol", "direction", "trigger", "entry", "stop", "tp1", "tp2", "created_at", "expires_at", "status")


class StateError(Exception):
    pass


def validate_signal(s: Dict[str, Any]) -> List[str]:
    """Validasi skema (INVALID ditangkap SEBELUM disimpan dan ditampilkan)."""
    errs = []
    for k in REQUIRED:
        if s.get(k) in (None, ""):
            errs.append(f"field wajib kosong: {k}")
    if errs:
        return errs
    if s["direction"] not in ("LONG", "SHORT"):
        errs.append("direction tidak valid")
    try:
        to_utc(s["created_at"])
        to_utc(s["expires_at"])
    except Exception:  # noqa: BLE001
        errs.append("waktu tidak valid")
    try:
        e, st, t1, t2 = (float(s[k]) for k in ("entry", "stop", "tp1", "tp2"))
        sg = 1 if s["direction"] == "LONG" else -1
        if not ((st - e) * sg < 0 < (t1 - e) * sg and (t2 - t1) * sg > 0):
            errs.append("urutan harga stop/entry/tp1/tp2 tidak masuk akal")
    except (TypeError, ValueError):
        errs.append("harga bukan angka")
    return errs


def empty_state() -> Dict[str, Any]:
    return {"version": 1, "updated": None, "signals": {}, "meta": {}}


def load_state(path: Path) -> Dict[str, Any]:
    if not path.exists():
        return empty_state()
    try:
        st = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise StateError(f"state rusak, TIDAK ditimpa: {exc}") from exc
    st.setdefault("signals", {})
    st.setdefault("meta", {})
    return st


def save_state(path: Path, state: Dict[str, Any], now: pd.Timestamp) -> None:
    state["updated"] = now.isoformat()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(to_jsonable(state), indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def plan_fingerprint(s: Dict[str, Any]) -> str:
    return stable_hash({k: s[k] for k in PLAN_KEYS})


def verify_immutable(state: Dict[str, Any]) -> List[str]:
    """Bandingkan plan_hash tersimpan dengan rencana saat ini. Mengembalikan daftar id yang dimodifikasi."""
    bad = []
    for sid, s in state["signals"].items():
        if s.get("plan_hash") and plan_fingerprint(s) != s["plan_hash"]:
            bad.append(sid)
    return bad


def append_signal(state: Dict[str, Any], sig: Dict[str, Any]) -> bool:
    if sig["id"] in state["signals"]:
        return False
    errs = validate_signal(sig)
    if errs:
        log.error("sinyal INVALID dibuang sebelum disimpan (%s): %s", sig.get("id"), errs)
        state["meta"].setdefault("invalid_dropped", []).append({"id": sig.get("id"), "errors": errs})
        return False
    sig = dict(sig)
    sig["plan_hash"] = plan_fingerprint(sig)
    sig.setdefault("result", None)
    state["signals"][sig["id"]] = sig
    return True


def update_open(state: Dict[str, Any], source, ev: Dict[str, Any], now: pd.Timestamp) -> int:
    """Simulasikan ulang semua sinyal yang belum final dengan candle 1m aktual. Sinyal final tidak disentuh."""
    n = 0
    bad = verify_immutable(state)
    if bad:
        raise StateError(f"rencana sinyal dimodifikasi (dilarang): {bad}")
    for sid, s in state["signals"].items():
        if s.get("state") in FINAL_STATES:
            continue
        created = to_utc(s["created_at"])
        mins = int((now - created).total_seconds() / 60) + 5
        try:
            df = source.fetch(s["symbol"], "1m", min(max(mins, 10), 1000))
        except Exception as exc:  # noqa: BLE001
            log.error("%s: gagal ambil candle 1m: %s", s["symbol"], exc)
            continue
        out = simulate_trade(s, df, ev, now)
        s["state"] = out["state"]
        s["result"] = out["result"]
        n += 1
    return n


def trades_from_state(state: Dict[str, Any]) -> List[Dict[str, Any]]:
    return sorted(state["signals"].values(), key=lambda s: s["created_at"])
