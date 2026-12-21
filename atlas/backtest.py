"""Walk-forward backtest of the rule strategy + risk manager on historical candles.

The AI reviewer is not called here (it would cost an API call per signal); the result
is the baseline the AI has to improve on. Both timeframes come from the same 1h data
and only fully closed 4h candles are visible at each step, so there is no look-ahead.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .broker import PaperBroker
from .config import Settings
from .data import get_candles, resample
from .indicators import enrich
from .risk import RiskManager
from .strategy import analyze_enriched


@dataclass
class BacktestResult:
    symbol: str
    start: str
    end: str
    bars: int
    trades: int
    win_rate: float
    profit_factor: float
    expectancy_r: float
    total_return: float
    max_drawdown: float
    final_equity: float
    equity_curve: list[tuple[str, float]]
    trade_log: list[dict]

    def summary(self) -> dict:
        d = self.__dict__.copy()
        d.pop("equity_curve")
        d.pop("trade_log")
        return d


def run_backtest(symbol: str, s: Settings, bars: int = 3000, h1: pd.DataFrame | None = None) -> BacktestResult:
    if h1 is None:
        h1 = get_candles(symbol, "1h", bars, s.data_source)
    h = enrich(h1)
    h4 = enrich(resample(h1, "4h"))
    h4_close_time = h4.index + pd.Timedelta("4h")

    broker = PaperBroker(balance=s.starting_balance)
    risk = RiskManager(s)
    curve: list[tuple[str, float]] = []
    warmup = 4 * 210
    for i in range(warmup, len(h)):
        t = h.index[i]
        bar = h.iloc[i]
        ts = str(t)
        broker.mark(symbol, bar.high, bar.low, bar.close, ts)
        risk.update(broker, t.strftime("%Y-%m-%d"))
        visible_h4 = h4.iloc[: int(np.searchsorted(h4_close_time, t + pd.Timedelta("1h"), side="right"))]
        if len(visible_h4) < 210:
            continue
        a = analyze_enriched(symbol, h.iloc[max(0, i - 300): i + 1], visible_h4.tail(300), s)
        sig = a.signal
        if sig and not broker.positions:
            qty, _ = risk.size(broker, symbol, sig.side, sig.entry, sig.stop)
            if qty > 0:
                broker.open(symbol, sig.side, qty, sig.entry, sig.stop, sig.take_profit, ts, sig.setup)
        curve.append((ts, round(broker.equity(), 2)))
    for p in list(broker.positions):
        broker.close(p.id, float(h.close.iloc[-1]), str(h.index[-1]), "backtest end")
    return _result(symbol, h, broker, curve, s)


def _result(symbol: str, h: pd.DataFrame, broker: PaperBroker, curve, s: Settings) -> BacktestResult:
    pnl = np.array([t.pnl for t in broker.trades])
    wins, losses = pnl[pnl > 0], pnl[pnl <= 0]
    eq = np.array([v for _, v in curve] or [s.starting_balance])
    peak = np.maximum.accumulate(eq)
    return BacktestResult(
        symbol=symbol, start=str(h.index[0]), end=str(h.index[-1]), bars=len(h), trades=len(pnl),
        win_rate=round(float(len(wins) / len(pnl)), 3) if len(pnl) else 0.0,
        profit_factor=round(float(wins.sum() / -losses.sum()), 2) if losses.sum() < 0 else float("inf") if len(wins) else 0.0,
        expectancy_r=round(float(np.mean([t.r_multiple for t in broker.trades])), 2) if broker.trades else 0.0,
        total_return=round(broker.balance / s.starting_balance - 1, 4),
        max_drawdown=round(float(((peak - eq) / peak).max()), 4),
        final_equity=round(broker.balance, 2),
        equity_curve=curve[:: max(1, len(curve) // 400)],
        trade_log=[t.__dict__ for t in broker.trades],
    )
