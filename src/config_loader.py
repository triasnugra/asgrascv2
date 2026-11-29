"""Loader config.yaml + validasi. Kerangka dipakai ulang dari mesin lama; skema ditulis ulang untuk mesin baru."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict

import yaml


class ConfigError(Exception):
    pass


class Config:
    """Pembungkus dict bertingkat dengan akses titik: cfg.get('risk.sl_pct_max')."""

    def __init__(self, raw: Dict[str, Any]):
        self.raw = raw

    def get(self, path: str, default: Any = None) -> Any:
        cur: Any = self.raw
        for part in path.split("."):
            if not isinstance(cur, dict) or part not in cur:
                if default is None:
                    raise ConfigError(f"config.yaml: kunci '{path}' wajib ada.")
                return default
            cur = cur[part]
        return cur

    def section(self, path: str) -> Dict[str, Any]:
        v = self.get(path)
        if not isinstance(v, dict):
            raise ConfigError(f"config.yaml: '{path}' harus berupa mapping.")
        return v


REQUIRED = ["universe", "data", "timeframes", "range", "triggers", "bias", "scoring", "risk", "signals", "gates",
            "evaluation", "backtest"]


def validate(raw: Dict[str, Any]) -> None:
    for k in REQUIRED:
        if k not in raw:
            raise ConfigError(f"config.yaml: section '{k}' wajib ada.")
    r = raw["risk"]
    if not (0 < r["sl_pct_max"] <= 10):
        raise ConfigError("risk.sl_pct_max harus di (0,10].")
    if r["rr_min"] < 1.0:
        raise ConfigError("risk.rr_min harus >= 1.0.")
    if not (0 < r["tp1_close_pct"] < 100):
        raise ConfigError("risk.tp1_close_pct harus di (0,100).")
    s = raw["signals"]
    ev = raw["evaluation"]
    # 1m x 1000 candle = 16,6 jam; evaluasi harus muat dalam satu jendela data
    if s["pending_expiry_hours"] + ev["max_hold_hours"] > 16:
        raise ConfigError("pending_expiry_hours + max_hold_hours harus <= 16 (batas 1000 candle 1m).")
    tf = raw["timeframes"]
    for k in ("htf", "setup", "trigger", "eval"):
        if k not in tf:
            raise ConfigError(f"timeframes.{k} wajib ada.")
    if not raw["data"].get("providers"):
        raise ConfigError("data.providers kosong.")


def load_config(path: str | Path = "config.yaml") -> Config:
    p = Path(path)
    if not p.exists():
        raise ConfigError(f"File konfigurasi tidak ditemukan: {p}")
    try:
        raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise ConfigError(f"YAML tidak valid di {p}: {exc}") from exc
    if not isinstance(raw, dict):
        raise ConfigError("config.yaml harus berupa mapping.")
    env_syms = os.getenv("ENGINE_SYMBOLS", "").strip()
    if env_syms:
        raw.setdefault("universe", {})["whitelist"] = [s.strip() for s in env_syms.split(",") if s.strip()]
    env_prov = os.getenv("ENGINE_PROVIDERS", "").strip()
    if env_prov:
        raw.setdefault("data", {})["providers"] = [s.strip() for s in env_prov.split(",") if s.strip()]
    validate(raw)
    return Config(raw)
