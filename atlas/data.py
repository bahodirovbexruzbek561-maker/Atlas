"""Market data: OHLCV candles as a pandas DataFrame indexed by UTC time.

Crypto: Binance public REST (no API key). Forex/gold: Yahoo Finance via yfinance.
`synthetic` source generates realistic random-walk candles for offline tests.
"""
from __future__ import annotations

import logging

import numpy as np
import pandas as pd

from .config import market_of

log = logging.getLogger("atlas.data")

# Binance's public market-data mirror; works from regions where api.binance.com is blocked
BINANCE_URL = "https://data-api.binance.vision/api/v3/klines"
YAHOO_TICKERS = {"EURUSD": "EURUSD=X", "GBPUSD": "GBPUSD=X", "USDJPY": "JPY=X", "XAUUSD": "GC=F",
                 "AUDUSD": "AUDUSD=X", "USDCHF": "CHF=X", "USDCAD": "CAD=X"}
COLS = ["open", "high", "low", "close", "volume"]
TF_RULE = {"1h": "1h", "4h": "4h", "1d": "1D"}


class DataError(RuntimeError):
    pass


def get_candles(symbol: str, tf: str, limit: int = 500, source: str = "live") -> pd.DataFrame:
    if source == "synthetic":
        return synthetic_candles(symbol, tf, limit)
    if source in ("mt5", "metaapi"):
        from importlib import import_module

        try:
            df = import_module(f".{source}", __package__).candles(symbol, tf, limit)
        except Exception as e:  # broker data hiccup: analysis can still use public data
            log.warning("%s candles %s %s: %s", source, symbol, tf, e)
            df = None
        if df is not None and len(df):
            return df
        # symbol not offered by the broker: fall back to public data for analysis only
    if market_of(symbol) == "crypto":
        return _binance(symbol, tf, limit)
    return _yahoo(symbol, tf, limit)


def drop_open_bar(df: pd.DataFrame, tf: str, now: pd.Timestamp | None = None) -> pd.DataFrame:
    """Signals are computed on closed candles only, so they never repaint."""
    now = now or pd.Timestamp.now(tz="UTC")
    if len(df) and df.index[-1] + pd.Timedelta(TF_RULE[tf]) > now:
        return df.iloc[:-1]
    return df


def _binance(symbol: str, tf: str, limit: int) -> pd.DataFrame:
    import httpx

    rows: list = []
    end_time = None
    while len(rows) < limit:  # Binance returns at most 1000 candles per call: page backwards
        params = {"symbol": symbol, "interval": tf, "limit": min(limit - len(rows), 1000)}
        if end_time:
            params["endTime"] = end_time
        try:
            r = httpx.get(BINANCE_URL, params=params, timeout=15)
            r.raise_for_status()
        except httpx.HTTPError as e:
            raise DataError(f"Binance {symbol}: {e}") from e
        page = r.json()
        if not page:
            break
        rows = page + rows
        end_time = page[0][0] - 1
        if len(page) < params["limit"]:
            break
    df = pd.DataFrame(rows, columns=["t", *COLS, "ct", "qv", "n", "tb", "tq", "i"])
    df.index = pd.to_datetime(df["t"], unit="ms", utc=True)
    return df[COLS].astype(float)


def _yahoo(symbol: str, tf: str, limit: int) -> pd.DataFrame:
    import yfinance as yf

    ticker = YAHOO_TICKERS.get(symbol)
    if not ticker:
        raise DataError(f"Unknown forex symbol {symbol}")
    hours = {"1h": 1, "4h": 4, "1d": 24}[tf] * limit
    period = f"{min(729, max(5, hours // 24 * 7 // 5 + 3))}d"  # trading days -> calendar days
    raw = yf.download(ticker, period=period, interval="1h", progress=False, auto_adjust=False)
    if raw is None or raw.empty:
        raise DataError(f"Yahoo {symbol}: no data")
    if isinstance(raw.columns, pd.MultiIndex):
        raw.columns = raw.columns.get_level_values(0)
    df = raw.rename(columns=str.lower)[COLS].astype(float)
    df.index = pd.to_datetime(df.index, utc=True)
    if tf != "1h":
        df = resample(df, tf)
    return df.dropna().tail(limit)


def resample(df: pd.DataFrame, tf: str) -> pd.DataFrame:
    agg = {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    return df.resample(TF_RULE[tf], label="left", closed="left").agg(agg).dropna()


_START_PRICE = {"BTCUSDT": 95_000, "ETHUSDT": 3_400, "SOLUSDT": 190, "EURUSD": 1.08, "GBPUSD": 1.27,
                "USDJPY": 152.0, "XAUUSD": 2_650}


def synthetic_candles(symbol: str, tf: str, limit: int, seed: int | None = None) -> pd.DataFrame:
    """Regime-switching random walk (trends and ranges) so every strategy branch gets exercised."""
    hours = {"1h": 1, "4h": 4, "1d": 24}[tf]
    rng = np.random.default_rng(seed if seed is not None else abs(hash(symbol)) % 2**32)
    vol = (0.009 if market_of(symbol) == "crypto" else 0.0018) * np.sqrt(hours)
    n = limit + 1
    drift = np.zeros(n)
    i = 0
    while i < n:
        span = int(rng.integers(40, 160))
        drift[i:i + span] = rng.choice([-1, 0, 0, 1]) * vol * rng.uniform(0.08, 0.25)
        i += span
    rets = drift + rng.standard_normal(n) * vol
    close = _START_PRICE.get(symbol, 100) * np.exp(np.cumsum(rets))
    open_ = np.r_[close[0], close[:-1]]
    wick = np.abs(rng.standard_normal((2, n))) * vol * close * 0.6
    high = np.maximum(open_, close) + wick[0]
    low = np.minimum(open_, close) - wick[1]
    volume = rng.lognormal(10, 0.5, n) * (1 + 3 * np.abs(rets) / vol)
    end = pd.Timestamp.now(tz="UTC").floor(TF_RULE[tf])
    idx = pd.date_range(end=end, periods=n, freq=TF_RULE[tf])
    return pd.DataFrame({"open": open_, "high": high, "low": low, "close": close, "volume": volume}, index=idx).iloc[1:]
