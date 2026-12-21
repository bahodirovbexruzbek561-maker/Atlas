"""MT5 adapter against an in-memory fake terminal."""
import importlib

import pandas as pd
import pytest

from atlas import mt5
from atlas.config import Settings
from atlas.risk import RiskManager

from . import fake_mt5


@pytest.fixture
def fake(monkeypatch):
    f = importlib.reload(fake_mt5)
    monkeypatch.setenv("MT5_LOGIN", "53352756")
    monkeypatch.setenv("MT5_PASSWORD", "x")
    monkeypatch.setenv("MT5_SERVER", "Alpari-MT5-Demo")
    mt5.connect(f)
    return f


def test_refuses_real_account(monkeypatch):
    f = importlib.reload(fake_mt5)
    f.state.trade_mode = f.ACCOUNT_TRADE_MODE_REAL
    with pytest.raises(mt5.MT5Error, match="DEMO"):
        mt5.connect(f)


def test_connect_and_symbols(fake):
    assert fake.state.init_kwargs["login"] == 53352756
    assert mt5.resolve("BTCUSDT") == "BTCUSD"
    assert mt5.resolve("GBPUSD") is None
    df = mt5.candles("EURUSD", "1h", 300)
    assert len(df) == 300
    # server time (UTC+2) is converted back to UTC
    assert df.index[-1] == fake.state.frames[("EURUSD", fake.TIMEFRAME_H1)].index[-1]


def test_value_per_unit_and_sizing(fake):
    b = mt5.MT5Broker()
    assert b.value_per_unit("EURUSD", 1.1) == pytest.approx(1.0, rel=1e-3)
    assert b.value_per_unit("USDJPY", 150.0) == pytest.approx(1 / 150, rel=1e-2)
    s = Settings()
    qty, why = RiskManager(s).size(b, "USDJPY", "long", 150.0, 149.0)
    assert why == "ok"
    assert qty * 1.0 / 150 == pytest.approx(100, rel=0.02)  # 1% of 10k in USD
    assert RiskManager(s).size(b, "GBPUSD", "long", 1.3, 1.29)[0] == 0  # not offered by broker


def test_open_breakeven_and_server_close(fake):
    b = mt5.MT5Broker()
    tick = fake.symbol_info_tick("EURUSD")
    pos = b.open("EURUSD", "long", 20_000, tick.ask, tick.ask - 0.005, tick.ask + 0.01, "t", "pullback", "tezis")
    assert pos and pos.qty == 20_000 and fake.state.sent[-1]["volume"] == 0.2
    assert fake.state.sent[-1]["magic"] == mt5.MAGIC
    assert b.open_risk() == pytest.approx(100, rel=0.01)
    # price moves +1R -> stop goes to breakeven on the server
    p = fake.state.positions[int(pos.id)]
    p.price_current = p.price_open + 0.0051
    b.mark("EURUSD", 0, 0, 0, "t")
    assert fake.state.positions[int(pos.id)].sl > p.price_open
    # server closes at TP
    fake.server_hits(int(pos.id), p.tp, reason=5)
    closed = b.mark("EURUSD", 0, 0, 0, "t")
    assert len(closed) == 1 and closed[0].reason == "take-profit" and closed[0].pnl > 0
    assert closed[0].r_multiple == pytest.approx(2.0, abs=0.05)


def test_ignores_manual_positions_and_closes_own(fake):
    b = mt5.MT5Broker()
    fake.order_send({"action": 1, "symbol": "XAUUSD", "volume": 0.1, "type": 0, "price": 2000, "sl": 0, "tp": 0,
                     "magic": 0, "comment": "manual"})
    assert b.positions == []
    tick = fake.symbol_info_tick("XAUUSD")
    pos = b.open("XAUUSD", "short", 10, tick.bid, tick.bid + 20, tick.bid - 40, "t")
    t = b.close(pos.id, 0, "t", "qo'lda")
    assert t and t.reason == "qo'lda" and len(fake.state.positions) == 1


def test_engine_with_mt5(fake, tmp_path, monkeypatch):
    from atlas.engine import Engine

    s = Settings()
    s.broker, s.ai_enabled, s.symbols = "mt5", False, ["EURUSD", "XAUUSD"]
    s.state_path = tmp_path / "state.json"
    monkeypatch.setattr(mt5, "connect", lambda: {"login": 53352756, "server": "Alpari-MT5-Demo", "balance": 10000.0,
                                                 "currency": "USD", "leverage": 500, "demo": True})
    eng = Engine(s)
    assert s.data_source == "mt5"
    eng.scan_all()
    snap = eng.snapshot()
    assert snap["broker"]["kind"] == "mt5" and set(snap["analyses"]) == {"EURUSD", "XAUUSD"}
    assert snap["account"]["equity"] == 10000.0
