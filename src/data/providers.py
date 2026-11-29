"""Provider data publik (tanpa API key) dengan rantai fallback otomatis.

Runner GitHub berlokasi di AS dan sering diblokir Binance (HTTP 451/403). Karena itu urutan default:
Binance -> Bitget -> OKX -> Bybit -> Gate. Satu provider gagal tidak boleh membuat run crash.

Antarmuka seragam (dipakai juga oleh DemoSource untuk tes offline):
    source.fetch(symbol, tf, n, end=None) -> DataFrame[open, high, low, close, volume] index UTC (candle TERTUTUP saja)
    source.universe(cfg)                  -> list[dict(symbol, quote_volume)] diurutkan volume turun
"""
from __future__ import annotations

import logging
import time
from typing import Any, Callable, Dict, List, Optional

import pandas as pd
import requests

from ..utils import tf_minutes, utcnow

log = logging.getLogger("scalp.data")
COLS = ["open", "high", "low", "close", "volume"]


class ProviderError(Exception):
    pass


def _df(rows: List[List[float]], ts_unit: str = "ms") -> pd.DataFrame:
    """rows: [ts, o, h, l, c, v]."""
    if not rows:
        return pd.DataFrame(columns=COLS, index=pd.DatetimeIndex([], tz="UTC"))
    df = pd.DataFrame(rows, columns=["ts"] + COLS)
    df["ts"] = pd.to_datetime(df["ts"].astype("int64"), unit=ts_unit, utc=True)
    df = df.set_index("ts").astype(float).sort_index()
    return df[~df.index.duplicated(keep="last")]


def drop_unclosed(df: pd.DataFrame, tf: str, now: Optional[pd.Timestamp] = None) -> pd.DataFrame:
    """Buang candle yang belum tertutup (open_time + tf > now)."""
    if df.empty:
        return df
    now = now or utcnow()
    close_time = df.index + pd.Timedelta(minutes=tf_minutes(tf))
    return df[close_time <= now]


# ------------------------------------------------------------------ parser murni (diuji dengan fixture)
def parse_binance(payload: list) -> pd.DataFrame:
    return _df([[r[0], r[1], r[2], r[3], r[4], r[5]] for r in payload])


def parse_bybit(payload: dict) -> pd.DataFrame:
    if str(payload.get("retCode", 0)) != "0":
        raise ProviderError(f"bybit retCode={payload.get('retCode')} {payload.get('retMsg')}")
    lst = payload.get("result", {}).get("list", [])
    return _df([[r[0], r[1], r[2], r[3], r[4], r[5]] for r in lst])


def parse_okx(payload: dict) -> pd.DataFrame:
    if str(payload.get("code", "0")) != "0":
        raise ProviderError(f"okx code={payload.get('code')} {payload.get('msg')}")
    return _df([[r[0], r[1], r[2], r[3], r[4], r[5]] for r in payload.get("data", [])])


def parse_bitget(payload: dict) -> pd.DataFrame:
    if str(payload.get("code", "00000")) != "00000":
        raise ProviderError(f"bitget code={payload.get('code')} {payload.get('msg')}")
    return _df([[r[0], r[1], r[2], r[3], r[4], r[5]] for r in payload.get("data", [])])


def parse_gate(payload: list) -> pd.DataFrame:
    # [ts(detik), volume_quote, close, high, low, open, volume_base, window_closed]
    rows = [[int(r[0]) * 1000, r[5], r[3], r[4], r[2], r[6]] for r in payload]
    return _df(rows)


# ------------------------------------------------------------------ klien dasar
class BaseProvider:
    name = "base"
    max_per_call = 1000

    def __init__(self, timeout: float = 15.0, session: Optional[requests.Session] = None):
        self.timeout = timeout
        self.session = session or requests.Session()

    def _get(self, url: str, params: Optional[dict] = None) -> Any:
        r = self.session.get(url, params=params, timeout=self.timeout, headers={"User-Agent": "scalp-eliz/1.0"})
        if r.status_code in (403, 451):
            raise ProviderError(f"{self.name}: HTTP {r.status_code} (kemungkinan diblokir wilayah)")
        r.raise_for_status()
        return r.json()

    # subclass
    def _page(self, symbol: str, tf: str, limit: int, end_ms: Optional[int]) -> pd.DataFrame:
        raise NotImplementedError

    def fetch_raw(self, symbol: str, tf: str, n: int, end: Optional[pd.Timestamp] = None) -> pd.DataFrame:
        """Ambil n candle mundur dari `end` (paging mundur)."""
        end_ms = int(end.timestamp() * 1000) if end is not None else None
        frames: List[pd.DataFrame] = []
        got = 0
        guard = 0
        step = tf_minutes(tf) * 60_000
        while got < n and guard < 60:
            guard += 1
            part = self._page(symbol, tf, min(self.max_per_call, n - got), end_ms)
            if part.empty:
                break
            frames.append(part)
            got += len(part)
            oldest = int(part.index[0].timestamp() * 1000)
            new_end = oldest - step
            if end_ms is not None and new_end >= end_ms:
                break
            end_ms = new_end
        if not frames:
            return pd.DataFrame(columns=COLS, index=pd.DatetimeIndex([], tz="UTC"))
        df = pd.concat(frames).sort_index()
        df = df[~df.index.duplicated(keep="last")]
        return df.tail(n)

    def tickers(self) -> List[Dict[str, Any]]:
        raise NotImplementedError


def _sym(symbol: str, sep: str = "") -> str:
    b, q = symbol.split("/")
    return f"{b}{sep}{q}"


class Binance(BaseProvider):
    name = "binance"
    hosts = ["https://api.binance.com", "https://data-api.binance.vision"]

    def _page(self, symbol, tf, limit, end_ms):
        params = {"symbol": _sym(symbol), "interval": tf, "limit": limit}
        if end_ms:
            params["endTime"] = end_ms
        last: Optional[Exception] = None
        for h in self.hosts:
            try:
                return parse_binance(self._get(f"{h}/api/v3/klines", params))
            except Exception as exc:  # noqa: BLE001
                last = exc
        raise ProviderError(f"binance gagal: {last}")

    def tickers(self):
        last: Optional[Exception] = None
        for h in self.hosts:
            try:
                data = self._get(f"{h}/api/v3/ticker/24hr")
                out = []
                for d in data:
                    s = d["symbol"]
                    if s.endswith("USDT"):
                        out.append({"symbol": f"{s[:-4]}/USDT", "quote_volume": float(d["quoteVolume"]),
                                    "bid": float(d.get("bidPrice") or 0), "ask": float(d.get("askPrice") or 0)})
                return out
            except Exception as exc:  # noqa: BLE001
                last = exc
        raise ProviderError(f"binance tickers gagal: {last}")


class Bybit(BaseProvider):
    name = "bybit"
    base = "https://api.bybit.com"
    imap = {"1m": "1", "5m": "5", "15m": "15", "30m": "30", "1h": "60", "4h": "240", "1d": "D"}

    def _page(self, symbol, tf, limit, end_ms):
        params = {"category": "spot", "symbol": _sym(symbol), "interval": self.imap[tf], "limit": limit}
        if end_ms:
            params["end"] = end_ms
        return parse_bybit(self._get(f"{self.base}/v5/market/kline", params))

    def tickers(self):
        d = self._get(f"{self.base}/v5/market/tickers", {"category": "spot"})
        out = []
        for t in d.get("result", {}).get("list", []):
            s = t["symbol"]
            if s.endswith("USDT"):
                out.append({"symbol": f"{s[:-4]}/USDT", "quote_volume": float(t.get("turnover24h") or 0),
                            "bid": float(t.get("bid1Price") or 0), "ask": float(t.get("ask1Price") or 0)})
        return out


class OKX(BaseProvider):
    name = "okx"
    base = "https://www.okx.com"
    max_per_call = 100
    bmap = {"1m": "1m", "5m": "5m", "15m": "15m", "30m": "30m", "1h": "1H", "4h": "4H", "1d": "1D"}

    def _page(self, symbol, tf, limit, end_ms):
        params = {"instId": _sym(symbol, "-"), "bar": self.bmap[tf], "limit": min(limit, 100)}
        if end_ms:
            params["after"] = end_ms + 1   # OKX: 'after' = data lebih tua dari ts
        return parse_okx(self._get(f"{self.base}/api/v5/market/history-candles", params))

    def tickers(self):
        d = self._get(f"{self.base}/api/v5/market/tickers", {"instType": "SPOT"})
        out = []
        for t in d.get("data", []):
            if t["instId"].endswith("-USDT"):
                out.append({"symbol": t["instId"].replace("-", "/"), "quote_volume": float(t.get("volCcy24h") or 0),
                            "bid": float(t.get("bidPx") or 0), "ask": float(t.get("askPx") or 0)})
        return out


class Bitget(BaseProvider):
    name = "bitget"
    base = "https://api.bitget.com"
    gmap = {"1m": "1min", "5m": "5min", "15m": "15min", "30m": "30min", "1h": "1h", "4h": "4h", "1d": "1day"}

    def _page(self, symbol, tf, limit, end_ms):
        params = {"symbol": _sym(symbol), "granularity": self.gmap[tf], "limit": limit}
        if end_ms:
            params["endTime"] = end_ms
        return parse_bitget(self._get(f"{self.base}/api/v2/spot/market/candles", params))

    def tickers(self):
        d = self._get(f"{self.base}/api/v2/spot/market/tickers")
        out = []
        for t in d.get("data", []):
            s = t["symbol"]
            if s.endswith("USDT"):
                out.append({"symbol": f"{s[:-4]}/USDT", "quote_volume": float(t.get("usdtVolume") or t.get("quoteVolume") or 0),
                            "bid": float(t.get("bidPr") or 0), "ask": float(t.get("askPr") or 0)})
        return out


class Gate(BaseProvider):
    name = "gate"
    base = "https://api.gateio.ws"
    max_per_call = 1000

    def _page(self, symbol, tf, limit, end_ms):
        params = {"currency_pair": _sym(symbol, "_"), "interval": tf, "limit": limit}
        if end_ms:
            params["to"] = int(end_ms // 1000)
        return parse_gate(self._get(f"{self.base}/api/v4/spot/candlesticks", params))

    def tickers(self):
        d = self._get(f"{self.base}/api/v4/spot/tickers")
        out = []
        for t in d:
            p = t["currency_pair"]
            if p.endswith("_USDT"):
                out.append({"symbol": p.replace("_", "/"), "quote_volume": float(t.get("quote_volume") or 0),
                            "bid": float(t.get("highest_bid") or 0), "ask": float(t.get("lowest_ask") or 0)})
        return out


PROVIDERS: Dict[str, Callable[..., BaseProvider]] = {
    "binance": Binance, "bybit": Bybit, "okx": OKX, "bitget": Bitget, "gate": Gate}


class ProviderChain:
    """Rantai provider: coba berurutan; ingat provider yang berhasil; retry+backoff; tidak pernah crash karena satu provider."""

    def __init__(self, names: List[str], retries: int = 3, backoff: float = 2.0, timeout: float = 15.0,
                 providers: Optional[List[BaseProvider]] = None):
        self.providers = providers or [PROVIDERS[n](timeout=timeout) for n in names if n in PROVIDERS]
        if not self.providers:
            raise ProviderError("Tidak ada provider valid.")
        self.retries, self.backoff = retries, backoff
        self.used: Dict[str, int] = {}
        self.errors: List[str] = []
        self._dead: Dict[str, int] = {}

    def _try(self, fn: Callable[[BaseProvider], Any], what: str) -> Any:
        last: Optional[Exception] = None
        for p in self.providers:
            if self._dead.get(p.name, 0) >= 3:      # provider yang berulang diblokir dilewati
                continue
            for attempt in range(self.retries):
                try:
                    res = fn(p)
                    if isinstance(res, pd.DataFrame) and res.empty:
                        raise ProviderError("data kosong")
                    self.used[p.name] = self.used.get(p.name, 0) + 1
                    self._dead[p.name] = 0
                    return res
                except Exception as exc:  # noqa: BLE001
                    last = exc
                    msg = str(exc)
                    if "HTTP 451" in msg or "HTTP 403" in msg or "diblokir" in msg:
                        self._dead[p.name] = self._dead.get(p.name, 0) + 1
                        break                     # tidak ada gunanya retry kalau diblokir wilayah
                    time.sleep(self.backoff * (attempt + 1) if attempt < self.retries - 1 else 0)
            log.warning("%s: provider %s gagal (%s)", what, p.name, last)
            self.errors.append(f"{what}: {p.name}: {last}")
        raise ProviderError(f"{what}: semua provider gagal ({last})")

    def fetch(self, symbol: str, tf: str, n: int, end: Optional[pd.Timestamp] = None) -> pd.DataFrame:
        now = utcnow()
        df = self._try(lambda p: p.fetch_raw(symbol, tf, n + 1, end), f"{symbol} {tf}")
        df = drop_unclosed(df, tf, end if end is not None else now)
        return df.tail(n)

    def universe(self, cfg) -> List[Dict[str, Any]]:
        rows = self._try(lambda p: p.tickers(), "tickers")
        return filter_universe(rows, cfg)

    def summary(self) -> Dict[str, Any]:
        return {"used": self.used, "errors": self.errors[-20:]}


def filter_universe(rows: List[Dict[str, Any]], cfg) -> List[Dict[str, Any]]:
    u = cfg.section("universe")
    stables = set(u["stablecoins"])
    pats = u["exclude_patterns"]
    black = set(u.get("blacklist", []))
    out = []
    for r in rows:
        sym = r["symbol"]
        base = sym.split("/")[0]
        if sym in black or base in stables:
            continue
        if any(base.endswith(p) and len(base) > len(p) + 1 for p in pats):
            continue
        if r["quote_volume"] < float(u["min_quote_volume_usd"]):
            continue
        bid, ask = r.get("bid", 0) or 0, r.get("ask", 0) or 0
        if bid > 0 and ask > 0:
            spread = (ask - bid) / ((ask + bid) / 2) * 100
            if spread > float(u["max_spread_pct"]):
                continue
        out.append(r)
    out.sort(key=lambda r: r["quote_volume"], reverse=True)
    return out
