import unittest

import numpy as np
import pandas as pd

from src.core.indicators import atr, vol_ratio
from src.core.models import T1, T2, Finding
from src.core.range_detect import detect_range
from src.core.risk import build_plan, decide_status
from src.core.triggers import Ctx, t1_deviation, t2_breakout_retest
from tests.helpers import cfg, mk, range_h1


def m15_flat(n=60, price=108.0, vol=100.0):
    return mk(n, start="2026-11-07 06:00", freq="15min", fn=lambda i: price, vol=vol)


def ctx_for(h1, m15):
    c = cfg()
    return Ctx(h1=h1, m15=m15, atr1=float(atr(h1).iloc[-1]), rng=detect_range(h1, "1h", c), swing_lv=[],
               vr15=vol_ratio(m15), vr1=vol_ratio(h1), cfg=c)


def sweep_short(volume=400.0, close_back=True):
    h1 = range_h1()
    m = m15_flat()
    i = len(m) - 4
    m.iloc[i, m.columns.get_loc("high")] = 111.8          # sweep di atas range high (~110.3)
    m.iloc[i, m.columns.get_loc("volume")] = volume
    m.iloc[i, m.columns.get_loc("close")] = 109.4 if close_back else 111.2
    for j in range(i + 1, len(m)):
        m.iloc[j, m.columns.get_loc("close")] = 109.0 if close_back else 111.0
        m.iloc[j, m.columns.get_loc("open")] = 109.2 if close_back else 111.1
        m.iloc[j, m.columns.get_loc("high")] = 111.3 if not close_back else 109.4
        m.iloc[j, m.columns.get_loc("low")] = 108.7 if close_back else 110.8
    return h1, m


class TestT1(unittest.TestCase):
    def test_deviation_confirmed(self):
        f = [x for x in t1_deviation(ctx_for(*sweep_short())) if x.direction == "SHORT"]
        self.assertEqual(len(f), 1)
        self.assertEqual(f[0].kind, T1)
        self.assertEqual(f[0].state, "ENTRY")
        self.assertTrue(f[0].vol_ok)
        self.assertGreater(f[0].stop_ref, f[0].level)

    def test_without_volume_is_armed(self):
        f = [x for x in t1_deviation(ctx_for(*sweep_short(volume=100.0))) if x.direction == "SHORT"]
        self.assertEqual(f[0].state, "ARMED")

    def test_without_close_back_is_armed(self):
        f = [x for x in t1_deviation(ctx_for(*sweep_short(close_back=False))) if x.direction == "SHORT"]
        self.assertEqual(f[0].state, "ARMED")
        self.assertIn("menunggu close", f[0].detail)

    def test_no_sweep_no_finding(self):
        self.assertEqual(t1_deviation(ctx_for(range_h1(), m15_flat())), [])

    def test_too_deep_is_breakout_not_deviation(self):
        h1, m = sweep_short()
        m.iloc[-4, m.columns.get_loc("high")] = 125.0
        self.assertEqual([x for x in t1_deviation(ctx_for(h1, m)) if x.direction == "SHORT"], [])

    def test_stale_sweep_ignored(self):
        h1, m = sweep_short()
        m2 = pd.concat([m, mk(30, start="2026-11-07 21:00", freq="15min", fn=lambda i: 108.0)])
        self.assertEqual([x for x in t1_deviation(ctx_for(h1, m2)) if x.direction == "SHORT"], [])


class TestT2(unittest.TestCase):
    def _breakout(self, volume):
        h1 = range_h1()
        n = len(h1)
        h1.iloc[n - 5, h1.columns.get_loc("close")] = 112.5
        h1.iloc[n - 5, h1.columns.get_loc("high")] = 112.8
        h1.iloc[n - 5, h1.columns.get_loc("volume")] = volume
        for j in range(n - 4, n):
            h1.iloc[j, h1.columns.get_loc("close")] = 111.5
        m = m15_flat(price=112.0)
        return h1, m

    def test_breakout_with_volume(self):
        f = t2_breakout_retest(ctx_for(*self._breakout(500.0)))
        longs = [x for x in f if x.direction == "LONG"]
        self.assertEqual(len(longs), 1)
        self.assertEqual(longs[0].kind, T2)
        self.assertTrue(longs[0].vol_ok)

    def test_breakout_without_volume_rejected(self):
        f = t2_breakout_retest(ctx_for(*self._breakout(100.0)))
        self.assertEqual([x for x in f if x.direction == "LONG"], [])


def fnd(direction="SHORT", **kw):
    base = dict(kind=T1, direction=direction, state="ENTRY", level=100.0, entry=99.9, zone=(99.6, 100.0), stop_ref=101.0,
                tf="15m", time=pd.Timestamp("2026-11-29", tz="UTC"))
    base.update(kw)
    return Finding(**base)


class TestRisk(unittest.TestCase):
    def setUp(self):
        self.c = cfg()
        from src.core.models import Level
        self.rounds = [Level("level bulat", p, "round") for p in (95.0, 92.0, 90.0, 88.0)]

    def plan(self, f, status="PENDING LIMIT", price=99.6, a=1.0, counter=False):
        return build_plan(f, status, price, a, None, [], [], self.rounds, self.c, counter)

    def test_valid_plan(self):
        p, why = self.plan(fnd())
        self.assertIsNotNone(p, why)
        self.assertGreater(p["stop"], p["entry"])
        self.assertGreaterEqual(p["rr1"], 1.5)
        self.assertGreater(p["rr2"], p["rr1"])
        self.assertEqual(p["be_stop"] < p["entry"], True)       # SHORT: BE sedikit di bawah entry

    def test_sl_too_wide_dropped_not_widened(self):
        p, why = self.plan(fnd(stop_ref=106.0))
        self.assertIsNone(p)
        self.assertIn("dibuang", why)

    def test_sl_too_tight_cost_gate(self):
        p, why = self.plan(fnd(stop_ref=100.1))      # SL ~0.6% -> biaya > 0.08R
        self.assertIsNone(p)
        self.assertIn("terlalu sempit", why)

    def test_stale_far_entry(self):
        p, why = self.plan(fnd(entry=99.9), price=97.0)
        self.assertIsNone(p)
        self.assertTrue("terlalu jauh" in why or "basi" in why, why)

    def test_status_zone_vs_pending_vs_passed(self):
        f = fnd()
        self.assertEqual(decide_status(f, 99.8, 1.0)[0], "ENTRY ZONE")
        self.assertEqual(decide_status(f, 98.0, 1.0)[0], "PENDING LIMIT")
        self.assertIsNone(decide_status(f, 101.0, 1.0)[0])          # SHORT: harga sudah menembus zona ke atas

    def test_counter_trend_needs_higher_rr(self):
        p, why = self.plan(fnd(), counter=True)
        if p is not None:
            self.assertGreaterEqual(p["rr1"], 2.0)


if __name__ == "__main__":
    unittest.main()
