"""Indikator inti ditulis sendiri (tanpa dependensi eksternal) sehingga mesin tidak gagal bila paket indikator tidak terpasang."""
from __future__ import annotations

from typing import List, Optional, Tuple

import numpy as np
import pandas as pd


def ema(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(span=n, adjust=False).mean()


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    out = 100 - 100 / (1 + up / dn.replace(0, np.nan))
    out = out.where(~((dn == 0) & (up > 0)), 100.0)      # hanya naik -> RSI 100 (bukan NaN)
    return out.fillna(50.0)


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    pc = df["close"].shift(1)
    tr = pd.concat([df["high"] - df["low"], (df["high"] - pc).abs(), (df["low"] - pc).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False).mean()


def obv(df: pd.DataFrame) -> pd.Series:
    sign = np.sign(df["close"].diff().fillna(0.0))
    return (sign * df["volume"]).cumsum()


def vol_ratio(df: pd.DataFrame, n: int = 20) -> pd.Series:
    """Volume dibanding rata-rata n candle SEBELUMNYA (tanpa candle itu sendiri)."""
    base = df["volume"].rolling(n, min_periods=max(5, n // 2)).mean().shift(1)
    return df["volume"] / base.replace(0, np.nan)


def swings(df: pd.DataFrame, k: int = 3) -> Tuple[List[Tuple[int, float]], List[Tuple[int, float]]]:
    """Fractal swing: high[i] adalah maksimum dari i-k..i+k. Mengembalikan (highs, lows) sebagai (posisi_int, harga).
    Candle k terakhir tidak bisa menjadi swing (belum terkonfirmasi) sehingga tidak ada look-ahead."""
    h = df["high"].to_numpy()
    l = df["low"].to_numpy()
    n = len(df)
    highs: List[Tuple[int, float]] = []
    lows: List[Tuple[int, float]] = []
    for i in range(k, n - k):
        if h[i] > h[i - k:i].max() and h[i] >= h[i + 1:i + k + 1].max():
            highs.append((i, float(h[i])))
        if l[i] < l[i - k:i].min() and l[i] <= l[i + 1:i + k + 1].min():
            lows.append((i, float(l[i])))
    return highs, lows


def structure(highs: List[Tuple[int, float]], lows: List[Tuple[int, float]]) -> int:
    """+1 = HH & HL, -1 = LH & LL, 0 = campuran/tidak jelas (berdasarkan 2 swing terakhir)."""
    if len(highs) < 2 or len(lows) < 2:
        return 0
    hh = highs[-1][1] > highs[-2][1]
    hl = lows[-1][1] > lows[-2][1]
    if hh and hl:
        return 1
    if (not hh) and (not hl):
        return -1
    return 0


def rsi_divergence(df: pd.DataFrame, r: pd.Series, k: int = 3) -> int:
    """+1 divergence bullish (harga LL, RSI HL), -1 bearish (harga HH, RSI LH), 0 tidak ada. Memakai 2 swing terakhir."""
    highs, lows = swings(df, k)
    if len(lows) >= 2:
        (i1, p1), (i2, p2) = lows[-2], lows[-1]
        if p2 < p1 and r.iloc[i2] > r.iloc[i1]:
            return 1
    if len(highs) >= 2:
        (i1, p1), (i2, p2) = highs[-2], highs[-1]
        if p2 > p1 and r.iloc[i2] < r.iloc[i1]:
            return -1
    return 0


def candle_pattern(df: pd.DataFrame) -> Optional[str]:
    """Pola candle terakhir yang tertutup: bull_engulf, bear_engulf, bull_pin, bear_pin atau None."""
    if len(df) < 2:
        return None
    a, b = df.iloc[-2], df.iloc[-1]
    body = abs(b["close"] - b["open"])
    rng_ = b["high"] - b["low"]
    if rng_ <= 0:
        return None
    if b["close"] > b["open"] and a["close"] < a["open"] and b["close"] >= a["open"] and b["open"] <= a["close"]:
        return "bull_engulf"
    if b["close"] < b["open"] and a["close"] > a["open"] and b["close"] <= a["open"] and b["open"] >= a["close"]:
        return "bear_engulf"
    lower = min(b["open"], b["close"]) - b["low"]
    upper = b["high"] - max(b["open"], b["close"])
    if lower >= 2 * body and lower >= 0.6 * rng_:
        return "bull_pin"
    if upper >= 2 * body and upper >= 0.6 * rng_:
        return "bear_pin"
    return None


def ema_flip(df: pd.DataFrame, n: int = 26, lookback: int = 8) -> int:
    """+1: EMA yang tadinya menjadi resistance sudah dilewati ke atas dan bertahan (2 close); -1: kebalikannya."""
    e = ema(df["close"], n)
    c = df["close"]
    if len(df) < lookback + 3:
        return 0
    last2_above = bool((c.iloc[-2:] > e.iloc[-2:]).all())
    last2_below = bool((c.iloc[-2:] < e.iloc[-2:]).all())
    prior = slice(-lookback - 2, -2)
    if last2_above and bool((c.iloc[prior] < e.iloc[prior]).any()):
        return 1
    if last2_below and bool((c.iloc[prior] > e.iloc[prior]).any()):
        return -1
    return 0
