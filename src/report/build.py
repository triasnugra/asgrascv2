"""Bangun folder site/ untuk GitHub Pages: index.html + data/*.json (kerangka site_builder dipakai ulang, isi ditulis ulang)."""
from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path
from typing import Any, Dict, Optional

from ..utils import to_jsonable


def write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(to_jsonable(obj), ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def build_site(latest: Optional[Dict[str, Any]], state: Dict[str, Any], performance: Dict[str, Any],
               site_dir: str = "site", index: str = "index.html", backtest_dir: str = "output/backtest",
               output_dir: str = "output") -> Path:
    site = Path(site_dir)
    if site.exists():
        shutil.rmtree(site)
    (site / "data").mkdir(parents=True)
    src_index = Path(index)
    if not src_index.exists():
        raise FileNotFoundError("index.html tidak ditemukan di root repo")
    shutil.copy(src_index, site / "index.html")
    (site / ".nojekyll").write_text("")
    if latest is not None:
        write_json(site / "data" / "latest.json", latest)
    write_json(site / "data" / "state.json", state)
    write_json(site / "data" / "performance.json", performance)
    bt = Path(backtest_dir)
    if (bt / "summary.json").exists():
        (site / "data" / "backtest").mkdir()
        for name in ("summary.json", "trades.csv"):
            if (bt / name).exists():
                shutil.copy(bt / name, site / "data" / "backtest" / name)
    return site


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--state", default="data/state.json")
    ap.add_argument("--latest", default="output/latest.json")
    ap.add_argument("--site-dir", default="site")
    a = ap.parse_args()
    from ..stats import performance as perf
    st = json.loads(Path(a.state).read_text(encoding="utf-8")) if Path(a.state).exists() else {"signals": {}}
    lt = json.loads(Path(a.latest).read_text(encoding="utf-8")) if Path(a.latest).exists() else None
    print("Site dibangun di:", build_site(lt, st, perf(list(st["signals"].values())), a.site_dir))
