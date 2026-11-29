import unittest

import numpy as np
import pandas as pd

from src.core.indicators import atr, candle_pattern, ema, obv, rsi, structure, swings, vol_ratio
from src.core.range_detect import detect_range
from tests.helpers import cfg, mk, range_h1


class TestIndicators(unittest.TestCase):
    def test_ema_atr_rsi_basic(self):
        df = mk(60, fn=lambda i: 100 + i)
        self.assertGreater(ema(df["close"], 10).iloc[-1], 150)
        self.assertGreater(atr(df).iloc[-1], 0)
        self.assertGreater(rsi(df["close"]).iloc[-1], 90)         # tren naik terus -> RSI sangat tinggi
        self.assertEqual(obv(df).iloc[-1], 59 * 100.0)

    def test_swings_no_lookahead(self):
        df = mk(30, fn=lambda i: 100 + (5 if i == 10 else 0) + (-5 if i == 20 else 0))
        hi, lo = swings(df, 3)
        self.assertEqual([i for i, _ in hi], [10])
        self.assertEqual([i for i, _ in lo], [20])
        hi2, _ = swings(df.iloc[:12], 3)       # swing di i=10 belum terkonfirmasi (kurang 3 candle kanan)
        self.assertEqual(hi2, [])

    def test_structure(self):
        self.assertEqual(structure([(1, 5), (5, 6)], [(3, 1), (7, 2)]), 1)
        self.assertEqual(structure([(1, 6), (5, 5)], [(3, 2), (7, 1)]), -1)
        self.assertEqual(structure([(1, 6), (5, 5)], [(3, 1), (7, 2)]), 0)

    def test_vol_ratio_excludes_self(self):
        df = mk(30)
        df.loc[df.index[-1], "volume"] = 400.0
        self.assertAlmostEqual(vol_ratio(df).iloc[-1], 4.0, places=6)

    def test_candle_pattern(self):
        df = mk(3, fn=lambda i: [100, 99, 101.5][i])
        df.iloc[-2, df.columns.get_loc("open")] = 100.0
        df.iloc[-1, df.columns.get_loc("open")] = 98.9
        self.assertEqual(candle_pattern(df), "bull_engulf")


class TestRange(unittest.TestCase):
    def test_detect_valid_range(self):
        r = detect_range(range_h1(), "1h", cfg())
        self.assertIsNotNone(r)
        self.assertAlmostEqual(r.high, 110.3, delta=0.5)
        self.assertAlmostEqual(r.low, 99.7, delta=0.5)
        self.assertGreaterEqual(r.touches_high, 2)
        self.assertEqual(r.position(105.0), "mid")
        self.assertEqual(r.position(110.0), "supply_edge")
        self.assertEqual(r.position(100.2), "demand_edge")
        self.assertEqual(r.position(111), "outside_up")

    def test_trend_is_not_range(self):
        self.assertIsNone(detect_range(mk(150, fn=lambda i: 100 + i * 0.5), "1h", cfg()))

    def test_too_short(self):
        self.assertIsNone(detect_range(range_h1(20), "1h", cfg()))

    def test_recent_sweep_excluded_from_range(self):
        df = range_h1()
        df.iloc[-2, df.columns.get_loc("high")] = 125.0       # sweep sangat tinggi di candle terbaru
        r = detect_range(df, "1h", cfg())
        self.assertIsNotNone(r)
        self.assertLess(r.high, 111)


if __name__ == "__main__":
    unittest.main()
