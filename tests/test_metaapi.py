"""MetaApi adapter against an in-memory fake SDK."""
import importlib

import pytest

from atlas import metaapi
from atlas.config import Settings
from atlas.risk import RiskManager

from . import fake_metaapi


@pytest.fixture
def fake(monkeypatch):
    f = importlib.reload(fake_metaapi)
    monkeypatch.setenv("METAAPI_TOKEN", "tok")
    monkeypatch.setenv("MT5_LOGIN", "53352756")
    monkeypatch.delenv("METAAPI_ACCOUNT_ID", raising=False)
    info = metaapi.connect(f.MetaApi)
    assert info["demo"] and f.state.deployed
    return f


def test_refuses_real(monkeypatch):
    f = importlib.reload(fake_metaapi)
    f.state.type = "ACCOUNT_TRADE_MODE_REAL"
    monkeypatch.setenv("METAAPI_TOKEN", "tok")
    with pytest.raises(metaapi.MetaApiError, match="DEMO"):
        metaapi.connect(f.MetaApi)


def test_symbols_and_candles(fake):
    c = metaapi.conn()
    assert c.resolve("EURUSD") == "EURUSD" and c.resolve("GBPUSD") is None
    df = metaapi.candles("EURUSD", "1h", 300)
    assert len(df) == 300 and df.index.is_monotonic_increasing


def test_sizing_open_breakeven_tp(fake):
    b = metaapi.MetaApiBroker()
    assert b.value_per_unit("USDJPY", 150) == pytest.approx(1 / fake._px("USDJPY"), rel=1e-6)
    px = fake._px("EURUSD")
    qty, why = RiskManager(Settings()).size(b, "EURUSD", "long", px, px - 0.005)
    assert why == "ok" and qty == pytest.approx(20_000, rel=0.01)
    pos = b.open("EURUSD", "long", qty, px, px - 0.005, px + 0.01, "t", "pullback", "tezis")
    assert pos and fake.state.orders[-1][2] == 0.2 and fake.state.orders[-1][5]["magic"] == metaapi.MAGIC
    assert b.open_risk() == pytest.approx(100, rel=0.02)
    fake.state.positions[pos.id]["currentPrice"] = px + 0.0051
    b.mark("EURUSD", 0, 0, 0, "t")
    assert fake.state.positions[pos.id]["stopLoss"] > px
    fake.hit(pos.id, px + 0.01, "DEAL_REASON_TP")
    closed = b.mark("EURUSD", 0, 0, 0, "t")
    assert closed[0].reason == "take-profit" and closed[0].r_multiple == pytest.approx(2.0, abs=0.05)


def test_manual_positions_untouched_and_close(fake):
    b = metaapi.MetaApiBroker()
    fake.state.positions["manual"] = {"id": "manual", "type": "POSITION_TYPE_BUY", "symbol": "XAUUSD", "magic": 0,
                                      "volume": 1, "openPrice": 1, "currentPrice": 1, "unrealizedProfit": 0}
    assert b.positions == []
    px = fake._px("XAUUSD")
    pos = b.open("XAUUSD", "short", 10, px, px + 20, px - 40, "t")
    t = b.close(pos.id, 0, "t", "qo'lda")
    assert t and t.reason == "qo'lda" and list(fake.state.positions) == ["manual"]


def test_once_command(fake, tmp_path, monkeypatch, capsys):
    from atlas.__main__ import run_once

    monkeypatch.setattr(metaapi, "connect", lambda: {"login": 53352756, "server": "Alpari-MT5-Demo",
                                                     "balance": 10000.0, "currency": "USD", "leverage": 500, "demo": True})
    s = Settings()
    s.broker, s.ai_enabled, s.symbols, s.mode = "metaapi", False, ["EURUSD", "GBPUSD"], "auto"
    s.state_path = tmp_path / "state.json"
    s.data_source = "live"
    import atlas.data as data
    monkeypatch.setattr(data, "_yahoo", lambda sym, tf, n: data.synthetic_candles(sym, tf, n))
    run_once(s, report_hour=-1)
    assert (tmp_path / "state-metaapi.json").exists()
    assert "equity=10000" in capsys.readouterr().out


def test_wrong_account_id_falls_back_to_login(monkeypatch):
    f = importlib.reload(fake_metaapi)

    async def missing(self, account_id):
        raise RuntimeError("not found")

    monkeypatch.setattr(f.AccountApi, "get_account", missing)
    monkeypatch.setenv("METAAPI_TOKEN", "tok")
    monkeypatch.setenv("METAAPI_ACCOUNT_ID", "wrong")
    monkeypatch.setenv("MT5_LOGIN", "53352756")
    assert metaapi.connect(f.MetaApi)["login"] == 53352756
