import json
import tempfile
import unittest
from pathlib import Path

import pandas as pd

from src.core.engine import FINAL_STATES, active_at, select_signals
from src.core.gates import evaluate_gates
from src.data import providers as P
from src.stats import compute_stats, performance
from src.tracker.store import (StateError, append_signal, empty_state, load_state, save_state, update_open,
                               validate_signal, verify_immutable)
from tests.helpers import EV, cfg, m1, sig

T0 = 1_764_000_000_000    # ms


class TestParsers(unittest.TestCase):
    def test_binance(self):
        df = P.parse_binance([[T0, "1", "2", "0.5", "1.5", "10", T0 + 59999, "x", 1, "", "", ""],
                              [T0 + 60000, "1.5", "2.5", "1", "2", "11", 0, "x", 1, "", "", ""]])
        self.assertEqual(len(df), 2)
        self.assertEqual(df["close"].iloc[-1], 2.0)
        self.assertTrue(df.index.is_monotonic_increasing)

    def test_bybit_newest_first_sorted(self):
        df = P.parse_bybit({"retCode": 0, "result": {"list": [[str(T0 + 60000), "2", "3", "1", "2.5", "5", "9"],
                                                              [str(T0), "1", "2", "0.5", "1.5", "4", "8"]]}})
        self.assertTrue(df.index.is_monotonic_increasing)
        self.assertEqual(df["open"].iloc[0], 1.0)
        with self.assertRaises(P.ProviderError):
            P.parse_bybit({"retCode": 10001, "retMsg": "x"})

    def test_okx(self):
        df = P.parse_okx({"code": "0", "data": [[str(T0 + 60000), "2", "3", "1", "2.5", "5", "5", "5", "1"],
                                                [str(T0), "1", "2", "0.5", "1.5", "4", "4", "4", "1"]]})
        self.assertEqual(len(df), 2)
        with self.assertRaises(P.ProviderError):
            P.parse_okx({"code": "51001", "msg": "bad"})

    def test_bitget(self):
        df = P.parse_bitget({"code": "00000", "data": [[str(T0), "1", "2", "0.5", "1.5", "4", "4", "4"]]})
        self.assertEqual(df["high"].iloc[0], 2.0)

    def test_gate_column_order(self):
        # [ts(detik), vol_quote, close, high, low, open, vol_base, closed]
        df = P.parse_gate([[str(T0 // 1000), "100", "1.5", "2", "0.5", "1", "7", "true"]])
        r = df.iloc[0]
        self.assertEqual((r["open"], r["high"], r["low"], r["close"], r["volume"]), (1.0, 2.0, 0.5, 1.5, 7.0))

    def test_drop_unclosed(self):
        idx = pd.date_range("2026-11-29 10:00", periods=3, freq="15min", tz="UTC")
        df = pd.DataFrame({"open": 1, "high": 1, "low": 1, "close": 1, "volume": 1}, index=idx)
        out = P.drop_unclosed(df, "15m", pd.Timestamp("2026-11-29 10:40", tz="UTC"))
        self.assertEqual(len(out), 2)       # candle 10:30 belum tertutup pada 10:40


class FakeProv(P.BaseProvider):
    def __init__(self, name, fail=None, rows=None):
        self.name, self.fail, self.rows, self.calls = name, fail, rows, 0

    def fetch_raw(self, symbol, tf, n, end=None):
        self.calls += 1
        if self.fail:
            raise P.ProviderError(self.fail)
        return self.rows

    def tickers(self):
        if self.fail:
            raise P.ProviderError(self.fail)
        return [{"symbol": "AAA/USDT", "quote_volume": 5e8, "bid": 1.0, "ask": 1.001},
                {"symbol": "USDC/USDT", "quote_volume": 9e9, "bid": 1, "ask": 1},
                {"symbol": "BTCUP/USDT", "quote_volume": 9e8, "bid": 1, "ask": 1.001},
                {"symbol": "THIN/USDT", "quote_volume": 1e6, "bid": 1, "ask": 1.001},
                {"symbol": "WIDE/USDT", "quote_volume": 5e8, "bid": 1.0, "ask": 1.05}]


class TestChain(unittest.TestCase):
    def rows(self):
        idx = pd.date_range("2026-01-01", periods=5, freq="15min", tz="UTC")
        return pd.DataFrame({"open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0, "volume": 1.0}, index=idx)

    def test_fallback_when_blocked(self):
        a, b = FakeProv("a", fail="a: HTTP 451 (diblokir wilayah)"), FakeProv("b", rows=self.rows())
        chain = P.ProviderChain([], retries=3, backoff=0, providers=[a, b])
        df = chain.fetch("X/USDT", "15m", 5)
        self.assertEqual(len(df), 5)
        self.assertEqual(a.calls, 1)           # diblokir wilayah -> tidak diulang
        self.assertEqual(chain.used, {"b": 1})

    def test_retry_then_fallback(self):
        a, b = FakeProv("a", fail="timeout"), FakeProv("b", rows=self.rows())
        chain = P.ProviderChain([], retries=2, backoff=0, providers=[a, b])
        chain.fetch("X/USDT", "15m", 5)
        self.assertEqual(a.calls, 2)

    def test_all_fail_raises_not_crash_elsewhere(self):
        chain = P.ProviderChain([], retries=1, backoff=0, providers=[FakeProv("a", fail="x")])
        with self.assertRaises(P.ProviderError):
            chain.fetch("X/USDT", "15m", 5)

    def test_universe_filter(self):
        chain = P.ProviderChain([], retries=1, backoff=0, providers=[FakeProv("a", rows=self.rows())])
        syms = [r["symbol"] for r in chain.universe(cfg())]
        self.assertEqual(syms, ["AAA/USDT"])    # stablecoin, leveraged token, volume tipis, spread lebar dibuang


class TestGates(unittest.TestCase):
    def test_fomc_block_and_weekend_tighten(self):
        c = cfg()
        g = evaluate_gates(pd.Timestamp("2026-12-09 19:00", tz="UTC"), c)
        self.assertEqual(g["status"], "BLOCK")
        g = evaluate_gates(pd.Timestamp("2026-11-28 12:00", tz="UTC"), c)      # Sabtu
        self.assertEqual((g["status"], g["extra_score"]), ("TIGHTEN", 1.0))
        g = evaluate_gates(pd.Timestamp("2026-12-01 12:00", tz="UTC"), c)      # Selasa
        self.assertEqual(g["status"], "OK")


class TestStore(unittest.TestCase):
    def test_validate(self):
        self.assertEqual(validate_signal(sig("LONG")), [])
        bad = sig("LONG", stop=101.0)
        self.assertTrue(validate_signal(bad))
        self.assertTrue(validate_signal(sig("LONG", tp2=102.0)))
        self.assertTrue(validate_signal({"id": "x"}))

    def test_append_only_and_immutable(self):
        st = empty_state()
        s = sig("LONG")
        self.assertTrue(append_signal(st, s))
        self.assertFalse(append_signal(st, s))                     # id sama tidak menimpa
        self.assertEqual(verify_immutable(st), [])
        st["signals"]["t1"]["entry"] = 99.0                        # edit terlarang
        self.assertEqual(verify_immutable(st), ["t1"])
        with self.assertRaises(StateError):
            update_open(st, None, EV, pd.Timestamp("2026-11-30", tz="UTC"))

    def test_invalid_dropped_before_save(self):
        st = empty_state()
        self.assertFalse(append_signal(st, sig("LONG", stop=105.0)))
        self.assertEqual(len(st["signals"]), 0)
        self.assertEqual(len(st["meta"]["invalid_dropped"]), 1)

    def test_roundtrip_and_corrupt(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "state.json"
            st = empty_state()
            append_signal(st, sig("LONG"))
            save_state(p, st, pd.Timestamp("2026-11-29", tz="UTC"))
            self.assertIn("t1", load_state(p)["signals"])
            p.write_text("{rusak")
            with self.assertRaises(StateError):
                load_state(p)

    def test_update_open_leaves_final_untouched(self):
        class Src:
            def fetch(self, s, tf, n, end=None):
                return m1([(101.5, 101.8, 101.2, 101.5), (101.0, 101.2, 99.9, 100.5), (100.5, 103.4, 100.4, 103.2),
                           (103.2, 106.5, 103.1, 106.2)])
        st = empty_state()
        append_signal(st, sig("LONG"))
        done = sig("SHORT", id="t2", state="SL", result={"outcome": "SL", "r": -1.0, "end_time": "2026-11-29T11:00:00+00:00"})
        append_signal(st, done)
        st["signals"]["t2"]["state"] = "SL"
        st["signals"]["t2"]["result"] = done["result"]
        update_open(st, Src(), EV, pd.Timestamp("2026-11-30", tz="UTC"))
        self.assertEqual(st["signals"]["t1"]["state"], "TP2")
        self.assertEqual(st["signals"]["t2"]["result"]["r"], -1.0)


class TestSelection(unittest.TestCase):
    NOW = pd.Timestamp("2026-11-29 12:00", tz="UTC")

    def cand(self, i, symbol="A/USDT", direction="LONG", level=100.0, score=7.0, status="PENDING LIMIT"):
        return sig(direction, id=f"c{i}", symbol=symbol, level=level, score=score, status=status, atr1=1.0)

    def test_max_active(self):
        c = cfg()
        cands = [self.cand(i, symbol=f"S{i}/USDT", status="ENTRY ZONE") for i in range(8)]
        self.assertEqual(len(select_signals(cands, {}, self.NOW, c)), 5)

    def test_one_pending_per_symbol_and_dedup(self):
        c = cfg()
        out = select_signals([self.cand(1), self.cand(2, level=100.4, score=6.9)], {}, self.NOW, c)
        self.assertEqual([s["id"] for s in out], ["c1"])

    def test_cooldown_after_sl(self):
        c = cfg()
        old = sig("LONG", id="old", symbol="A/USDT", state="SL",
                  result={"outcome": "SL", "end_time": "2026-11-29T09:00:00+00:00", "r": -1.0})
        out = select_signals([self.cand(1)], {"old": old}, self.NOW, c)
        self.assertEqual(out, [])
        out = select_signals([self.cand(1)], {"old": old}, self.NOW + pd.Timedelta(hours=7), c)
        self.assertEqual(len(out), 1)

    def test_same_id_not_reissued(self):
        c = cfg()
        done = sig("LONG", id="c1", state="EXPIRED", result={"outcome": "EXPIRED", "end_time": "2026-11-29T05:00:00+00:00"})
        self.assertEqual(select_signals([self.cand(1)], {"c1": done}, self.NOW, c), [])

    def test_active_at(self):
        s = sig("LONG", result={"end_time": "2026-11-29T11:00:00+00:00"})
        self.assertTrue(active_at(s, pd.Timestamp("2026-11-29 10:30", tz="UTC")))
        self.assertFalse(active_at(s, pd.Timestamp("2026-11-29 11:30", tz="UTC")))


class TestStats(unittest.TestCase):
    def test_unverifiable_until_sample_ok(self):
        st = compute_stats([1.0, -1.0, 2.0], [pd.Timestamp("2026-11-01", tz="UTC")] * 3, {})
        self.assertEqual(st["status"], "UNVERIFIABLE")
        self.assertEqual(compute_stats([])["status"], "NO DATA")

    def test_performance_counts(self):
        sigs = [sig("LONG", id="a", state="TP2", result={"outcome": "TP2", "r": 2.0, "end_time": "2026-11-29T11:00:00+00:00"}),
                sig("LONG", id="b", state="SL", result={"outcome": "SL", "r": -1.06, "end_time": "2026-11-29T12:00:00+00:00"}),
                sig("LONG", id="c", state="CANCELED", result={"outcome": "CANCELED", "r": None, "end_time": "2026-11-29T12:00:00+00:00"})]
        p = performance(sigs, {})
        self.assertEqual(p["stats"]["n"], 2)
        self.assertEqual(p["counts"]["CANCELED"], 1)
        self.assertAlmostEqual(p["stats"]["total_r"], 0.94, places=2)


if __name__ == "__main__":
    unittest.main()
