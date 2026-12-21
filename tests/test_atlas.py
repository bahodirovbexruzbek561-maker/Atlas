"""Offline tests: synthetic data, mocked AI. Run: pytest -q"""
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from atlas.ai import TradeReview, TraderAI, apply_review
from atlas.backtest import run_backtest
from atlas.broker import PaperBroker
from atlas.config import Settings
from atlas.data import synthetic_candles, resample
from atlas.engine import Engine
from atlas.indicators import atr, enrich, rsi
from atlas.risk import RiskManager
from atlas.strategy import Signal, analyze


@pytest.fixture
def s(tmp_path):
    st = Settings()
    st.data_source = "synthetic"
    st.state_path = tmp_path / "state.json"
    st.symbols = ["BTCUSDT", "EURUSD"]
    return st


def test_indicators_bounded():
    df = synthetic_candles("BTCUSDT", "1h", 600, seed=1)
    r = rsi(df.close).dropna()
    assert r.between(0, 100).all()
    assert (atr(df).dropna() > 0).all()
    e = enrich(df)
    assert {"ema200", "adx", "bb_low", "don_high"} <= set(e.columns)


def test_rsi_extremes():
    up = pd.Series(np.arange(1, 60, dtype=float))
    assert rsi(up).iloc[-1] == pytest.approx(100)
    assert rsi(up[::-1].reset_index(drop=True)).iloc[-1] == pytest.approx(0)


def test_broker_stop_first_and_breakeven():
    b = PaperBroker(balance=10_000)
    p = b.open("EURUSD", "long", 10_000, 1.1000, 1.0950, 1.1100, "t0")
    b.mark("EURUSD", high=1.1060, low=1.0990, close=1.1050, time="t1")  # +1R -> breakeven
    assert b.positions[0].breakeven and b.positions[0].stop > p.entry
    b.mark("EURUSD", high=1.1200, low=1.0900, close=1.1000, time="t2")  # both touched -> stop assumed
    assert not b.positions and b.trades[-1].reason == "breakeven"


def test_risk_sizing_one_percent(s):
    b = PaperBroker(balance=10_000)
    qty, why = RiskManager(s).size(b, "BTCUSDT", "long", 100_000, 99_000)
    assert why == "ok"
    assert qty * 1_000 == pytest.approx(100, rel=1e-3)  # 1% of 10k
    qty, why = RiskManager(s).size(b, "BTCUSDT", "long", 100_000, 101_000)
    assert qty == 0


def test_daily_loss_halts(s):
    b = PaperBroker(balance=10_000)
    rm = RiskManager(s)
    rm.update(b, "2026-01-01")
    b.balance = 9_650
    rm.update(b, "2026-01-01")
    assert rm.state.halted
    assert rm.size(b, "EURUSD", "long", 1.1, 1.09)[0] == 0
    rm.update(b, "2026-01-02")
    assert not rm.state.halted


def test_analysis_runs(s):
    h1 = synthetic_candles("BTCUSDT", "1h", 1200, seed=3)
    a = analyze("BTCUSDT", h1, resample(h1, "4h"), s)
    assert a.regime in {"uptrend", "downtrend", "range"}
    if a.signal:
        sig = a.signal
        assert (sig.stop < sig.entry < sig.take_profit) if sig.side == "long" else (sig.take_profit < sig.entry < sig.stop)


def test_backtest(s):
    r = run_backtest("EURUSD", s, 2000, h1=synthetic_candles("EURUSD", "1h", 2000, seed=5))
    assert r.trades > 0 and 0 <= r.max_drawdown < s.max_drawdown + 0.05


def _signal(**kw):
    d = dict(symbol="BTCUSDT", side="long", setup="pullback", entry=100.0, stop=95.0, take_profit=112.5, score=80,
             rr=2.5, reasons=[], bar_time="t")
    d.update(kw)
    return Signal(**d)


def _review(**kw):
    d = dict(decision="approve", confidence=80, stop=None, take_profit=None, thesis="ok", risks=[], invalidation="x")
    d.update(kw)
    return TradeReview(**d)


def test_ai_cannot_widen_stop(s):
    a = SimpleNamespace(signal=_signal())
    ok, _ = apply_review(a, _review(stop=90.0), s)
    assert ok and a.signal.stop == 95.0  # wider stop ignored
    a = SimpleNamespace(signal=_signal())
    ok, _ = apply_review(a, _review(stop=97.0), s)
    assert ok and a.signal.stop == 97.0 and a.signal.rr == pytest.approx(4.17, abs=0.01)


def test_ai_reject_and_low_confidence(s):
    assert not apply_review(SimpleNamespace(signal=_signal()), _review(decision="reject"), s)[0]
    assert not apply_review(SimpleNamespace(signal=_signal()), _review(confidence=40), s)[0]
    assert not apply_review(SimpleNamespace(signal=_signal()), _review(take_profit=101.0), s)[0]  # RR too low


class FakeClient:
    def __init__(self, review):
        self.calls = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(parse=self._parse))
        self.review = review

    def _parse(self, **kw):
        self.calls.append(kw)
        return SimpleNamespace(stop_reason="end_turn", parsed_output=self.review)


def test_engine_end_to_end(s):
    s.mode = "auto"
    fake = FakeClient(_review(confidence=90))
    eng = Engine(s, ai=TraderAI(s, client=fake))
    # scan until some symbol produces a signal by walking synthetic history
    from atlas import engine as engmod
    h1 = synthetic_candles("BTCUSDT", "1h", 3000, seed=11)
    h4 = resample(h1, "4h")
    opened = False
    for end in range(1200, 3000, 6):
        win1, win4 = h1.iloc[:end], h4[h4.index + pd.Timedelta("4h") <= h1.index[end - 1] + pd.Timedelta("1h")]
        engmod.get_candles = lambda sym, tf, n, src, a=win1, b=win4: (a if tf == "1h" else b).tail(n)
        engmod.drop_open_bar = lambda df, tf: df
        eng.scan_symbol("BTCUSDT")
        if eng.broker.positions or eng.broker.trades:
            opened = True
            break
    assert opened and fake.calls
    assert fake.calls[0]["model"] == s.ai_model and fake.calls[0]["output_format"] is TradeReview
    eng.save()
    again = Engine(s, ai=TraderAI(s, client=fake))
    assert len(again.broker.positions) == len(eng.broker.positions)
    eng.kill()
    assert not eng.broker.positions and eng.risk.state.halted


def test_server_endpoints(s):
    from fastapi.testclient import TestClient

    from atlas.server import create_app

    s.ai_enabled = False
    app = create_app(s, start_loop=False)
    with TestClient(app) as c:
        assert c.post("/api/scan").json()["ok"]
        st = c.get("/api/state").json()
        assert set(st["analyses"]) == set(s.symbols)
        assert len(c.get("/api/candles/BTCUSDT").json()) == 200
        assert c.post("/api/mode", json={"mode": "auto"}).json()["ok"]
        assert c.post("/api/mode", json={"mode": "yolo"}).status_code == 400
        assert c.post("/api/kill").json()["ok"] and c.get("/api/state").json()["risk"]["halted"]
        assert c.post("/api/resume").json()["ok"]
        assert c.get("/").status_code == 200
