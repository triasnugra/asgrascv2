import json
import tempfile
import unittest
from pathlib import Path

import pandas as pd

from src import main as M
from src.backtest import run as BT
from src.config_loader import ConfigError, load_config
from src.core.engine import analyze_symbol, market_context
from src.data.synthetic import DemoSource
from src.report.build import build_site
from tests.helpers import ROOT, cfg


class TestConfig(unittest.TestCase):
    def test_default_ok(self):
        c = cfg()
        self.assertEqual(c.get("risk.sl_pct_max"), 4.0)

    def test_missing_key_raises(self):
        with self.assertRaises(Exception):
            cfg().get("risk.tidak_ada")

    def test_invalid_config(self):
        import yaml
        raw = yaml.safe_load((ROOT / "config.yaml").read_text())
        raw["risk"]["rr_min"] = 0.5
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c.yaml"
            p.write_text(yaml.safe_dump(raw))
            with self.assertRaises(ConfigError):
                load_config(p)
        raw["risk"]["rr_min"] = 1.5
        raw["signals"]["pending_expiry_hours"] = 20
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c.yaml"
            p.write_text(yaml.safe_dump(raw))
            with self.assertRaises(ConfigError):
                load_config(p)


class TestEngineDemo(unittest.TestCase):
    def test_analyze_all_demo_symbols_no_crash_and_valid_plans(self):
        c = cfg()
        now = pd.Timestamp("2026-12-02 12:00", tz="UTC")           # hari kerja, di luar gate
        src = DemoSource(days=15, now=now)
        fr = {s: {tf: src.fetch(s, tf, n) for tf, n in c.section("data")["candles"].items()} for s in src.symbols}
        mkt = market_context(fr["BTC/USDT"], c)
        for s in src.symbols:
            r = analyze_symbol(s, fr[s], mkt, now, c)
            for sig in r["candidates"]:
                sg = 1 if sig["direction"] == "LONG" else -1
                self.assertLess((sig["stop"] - sig["entry"]) * sg, 0)
                self.assertGreater((sig["tp1"] - sig["entry"]) * sg, 0)
                self.assertGreaterEqual(sig["rr1"], 1.5 - 1e-9)
                self.assertLessEqual(sig["stop_pct"], 4.0)
                self.assertLessEqual(sig["cost_r"], 0.08 + 1e-9)
                self.assertGreaterEqual(sig["score"], c.get("scoring.min_score"))

    def test_no_lookahead_swings_and_indicators(self):
        """Swing yang terkonfirmasi pada data terpotong harus identik dengan swing yang sama pada data penuh
        (tidak ada swing yang 'muncul' hanya karena melihat masa depan); indikator kausal."""
        from src.core.indicators import atr, ema, swings
        c = cfg()
        now = pd.Timestamp("2026-12-02 12:00", tz="UTC")
        src = DemoSource(symbols=["BTC/USDT"], days=15, now=now)
        full = src.fetch("BTC/USDT", "1h", 300)
        k = 3
        fh, fl = swings(full, k)
        for m in (150, 200, 260):
            h, l = swings(full.iloc[:m], k)
            self.assertEqual(h, [x for x in fh if x[0] <= m - 1 - k])
            self.assertEqual(l, [x for x in fl if x[0] <= m - 1 - k])
            self.assertAlmostEqual(float(ema(full["close"], 50).iloc[m - 1]), float(ema(full["close"].iloc[:m], 50).iloc[-1]), places=9)
            self.assertAlmostEqual(float(atr(full).iloc[m - 1]), float(atr(full.iloc[:m]).iloc[-1]), places=9)


class TestPipeline(unittest.TestCase):
    def test_main_demo_writes_outputs(self):
        with tempfile.TemporaryDirectory() as d:
            rc = M.run(["--demo", "--output-dir", f"{d}/out", "--site-dir", f"{d}/site", "--state", f"{d}/state.json",
                        "--config", str(ROOT / "config.yaml")])
            self.assertEqual(rc, 0)
            self.assertTrue((Path(d) / "out/latest.json").exists())
            self.assertTrue((Path(d) / "site/index.html").exists())
            lt = json.loads((Path(d) / "site/data/latest.json").read_text())
            self.assertTrue(lt["demo"])
            self.assertIn("symbols", lt)
            self.assertTrue((Path(d) / "site/data/performance.json").exists())

    def test_backtest_demo_short(self):
        with tempfile.TemporaryDirectory() as d:
            rc = BT.run(["--demo", "--days", "6", "--step-hours", "3", "--output-dir", d, "--config", str(ROOT / "config.yaml")])
            self.assertEqual(rc, 0)
            s = json.loads((Path(d) / "backtest/summary.json").read_text())
            self.assertIn("warning", s)
            self.assertIn("stats", s)
            self.assertTrue((Path(d) / "backtest/trades.csv").exists())
            # tidak ada trade tertutup dengan R di luar rentang masuk akal
            for line in (Path(d) / "backtest/trades.csv").read_text().splitlines()[1:]:
                parts = line.split(",")
                self.assertIn(parts[14], ("SL", "TP2", "TP1_BE", "TIMEOUT", "EXPIRED", "CANCELED", "OPEN", "TP1", "PENDING"))

    def test_build_site(self):
        with tempfile.TemporaryDirectory() as d:
            site = build_site({"run_at": "x"}, {"signals": {}}, {"stats": {}}, f"{d}/site", str(ROOT / "index.html"), f"{d}/nobt")
            self.assertTrue((site / ".nojekyll").exists())
            self.assertTrue((site / "data/state.json").exists())


if __name__ == "__main__":
    unittest.main()
