import unittest

import pandas as pd

from src.tracker.simulator import simulate_trade
from tests.helpers import EV, m1, sig

NOW = pd.Timestamp("2026-11-30 00:00", tz="UTC")
FLAT = (101.5, 101.8, 101.2, 101.5)


def run(s, rows, now=NOW):
    return simulate_trade(s, m1(rows), EV, now)


class TestSimulatorLong(unittest.TestCase):
    def test_fill_tp1_tp2(self):
        rows = [FLAT, (101.5, 101.6, 99.9, 100.2),            # fill @100 (low<=100), tidak menyentuh stop 98
                (100.2, 103.2, 100.1, 103.0),                  # TP1 103
                (103.0, 106.5, 102.9, 106.2)]                  # TP2 106
        o = run(sig("LONG"), rows)
        r = o["result"]
        self.assertEqual(o["state"], "TP2")
        self.assertEqual(r["fill_price"], 100.0)
        # r1=1.5 r2=3.0 f=.5 -> 2.25 - biaya (0.12/2.0=0.06)
        self.assertAlmostEqual(r["r"], 2.25 - 0.06, places=3)
        self.assertFalse(r["ambiguous"])

    def test_stop_loss_includes_cost(self):
        rows = [FLAT, (101.0, 101.2, 99.8, 100.0), (100.0, 100.1, 97.5, 98.0)]
        o = run(sig("LONG"), rows)
        self.assertEqual(o["state"], "SL")
        self.assertAlmostEqual(o["result"]["r"], -1.06, places=3)

    def test_be_after_tp1(self):
        rows = [FLAT, (101.0, 101.2, 99.9, 100.5), (100.5, 103.4, 100.4, 103.2), (103.2, 103.3, 99.9, 100.0)]
        o = run(sig("LONG"), rows)
        self.assertEqual(o["state"], "TP1_BE")
        self.assertAlmostEqual(o["result"]["r_gross"], 0.5 * 1.5 + 0.5 * (0.05 / 2.0), places=3)

    def test_canceled_when_tp1_before_fill(self):
        rows = [(101.5, 103.4, 101.2, 103.0)]
        o = run(sig("LONG"), rows)
        self.assertEqual(o["state"], "CANCELED")
        self.assertIn("TP1 tercapai sebelum entry", o["result"]["reason"])

    def test_expired(self):
        rows = [FLAT] * 5
        o = simulate_trade(sig("LONG"), m1(rows), EV, pd.Timestamp("2026-11-29 14:00", tz="UTC"))
        self.assertEqual(o["state"], "EXPIRED")
        self.assertEqual(o["result"]["end_time"], "2026-11-29T13:00:00+00:00")

    def test_still_pending(self):
        o = simulate_trade(sig("LONG"), m1([FLAT] * 5), EV, pd.Timestamp("2026-11-29 10:30", tz="UTC"))
        self.assertEqual(o["state"], "PENDING")

    def test_fill_candle_only_checks_stop_and_flags_ambiguity(self):
        rows = [(101.5, 103.5, 99.9, 103.0)]       # menyentuh entry dan TP1 di candle yang sama
        o = run(sig("LONG"), rows)
        self.assertEqual(o["state"], "OPEN")        # TP1 tidak dikreditkan di candle pengisian
        self.assertTrue(o["result"]["ambiguous"])

    def test_stop_and_tp_same_candle_stop_first(self):
        rows = [FLAT, (101.0, 101.2, 99.9, 100.5), (100.5, 103.5, 97.9, 100.0)]
        o = run(sig("LONG"), rows)
        self.assertEqual(o["state"], "SL")
        self.assertTrue(o["result"]["ambiguous"])

    def test_timeout_mark_to_market(self):
        rows = [FLAT, (101.0, 101.2, 99.9, 100.5)] + [(100.5, 101.0, 100.2, 100.8)] * 800
        o = simulate_trade(sig("LONG", expires_at="2026-11-29T13:00:00+00:00"), m1(rows), EV, NOW)
        self.assertEqual(o["state"], "TIMEOUT")
        self.assertAlmostEqual(o["result"]["r_gross"], 0.4, places=2)

    def test_open_mark_to_market(self):
        rows = [FLAT, (101.0, 101.2, 99.9, 100.5), (100.5, 101.0, 100.2, 101.0)]
        o = run(sig("LONG"), rows, now=pd.Timestamp("2026-11-29 10:10", tz="UTC"))
        self.assertEqual(o["state"], "OPEN")
        self.assertTrue(o["result"]["mtm"])
        self.assertAlmostEqual(o["result"]["r_gross"], 0.5, places=2)


class TestSimulatorShortAndZone(unittest.TestCase):
    def test_short_tp2(self):
        rows = [(98.5, 98.7, 98.2, 98.4), (98.5, 100.1, 98.4, 99.8), (99.8, 99.9, 96.8, 97.0), (97.0, 97.1, 93.8, 94.0)]
        o = run(sig("SHORT"), rows)
        self.assertEqual(o["state"], "TP2")

    def test_entry_zone_fills_next_open_and_uses_actual_risk(self):
        s = sig("LONG", status="ENTRY ZONE", entry=100.0)
        rows = [(100.4, 100.6, 100.1, 100.5), (100.5, 103.2, 100.4, 103.0), (103.0, 106.4, 102.9, 106.1)]
        o = run(s, rows)
        r = o["result"]
        self.assertEqual(r["fill_price"], 100.4)       # open candle berikutnya, bukan harga ideal
        self.assertEqual(o["state"], "TP2")
        risk = 100.4 - 98.0
        gross = 0.5 * (103 - 100.4) / risk + 0.5 * (106 - 100.4) / risk
        self.assertAlmostEqual(r["r_gross"], gross, places=3)

    def test_entry_zone_gap_through_stop_canceled(self):
        o = run(sig("LONG", status="ENTRY ZONE"), [(97.0, 97.5, 96.5, 97.2)])
        self.assertEqual(o["state"], "CANCELED")

    def test_idempotent(self):
        rows = [FLAT, (101.0, 101.2, 99.9, 100.5), (100.5, 103.4, 100.4, 103.2)]
        a, b = run(sig("LONG"), rows), run(sig("LONG"), rows)
        self.assertEqual(a["state"], b["state"])
        self.assertEqual(a["result"]["r"], b["result"]["r"])


if __name__ == "__main__":
    unittest.main()
