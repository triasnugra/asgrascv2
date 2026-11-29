"""Snapshot statistik harian (append-only): data/daily_stats.json. Dipanggil workflow evaluate-daily."""
from __future__ import annotations

import json
from pathlib import Path

from ..config_loader import load_config
from ..main import eval_cfg
from ..stats import performance
from ..tracker.store import load_state
from ..utils import to_jsonable, utcnow


def run(state_path: str = "data/state.json", out_path: str = "data/daily_stats.json", config: str = "config.yaml") -> int:
    cfg = load_config(config)
    st = load_state(Path(state_path))
    perf = performance(list(st["signals"].values()), eval_cfg(cfg))
    day = utcnow().strftime("%Y-%m-%d")
    p = Path(out_path)
    rows = json.loads(p.read_text(encoding="utf-8")) if p.exists() else []
    if any(r["date"] == day for r in rows):
        print("Snapshot hari ini sudah ada, dilewati (append-only).")
        return 0
    s = perf["stats"]
    rows.append({"date": day, "signals": perf["total_signals"], "counts": perf["counts"], "n": s["n"], "status": s["status"],
                 "win_rate": s.get("win_rate"), "avg_r": s.get("avg_r"), "profit_factor": s.get("profit_factor"),
                 "total_r": s.get("total_r"), "ci_low": s.get("ci_low"), "ci_high": s.get("ci_high")})
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(to_jsonable(rows), indent=1, ensure_ascii=False), encoding="utf-8")
    print("Snapshot disimpan:", day)
    return 0


if __name__ == "__main__":
    raise SystemExit(run())
