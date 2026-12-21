"""In-memory stand-in for the MetaTrader5 package so the MT5 adapter can be tested on any OS."""
import time
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd

from atlas.data import synthetic_candles

ACCOUNT_TRADE_MODE_DEMO, ACCOUNT_TRADE_MODE_REAL = 0, 2
TIMEFRAME_H1, TIMEFRAME_H4, TIMEFRAME_D1 = 16385, 16388, 16408
ORDER_TYPE_BUY, ORDER_TYPE_SELL = 0, 1
TRADE_ACTION_DEAL, TRADE_ACTION_SLTP = 1, 6
ORDER_TIME_GTC = 0
ORDER_FILLING_FOK, ORDER_FILLING_IOC, ORDER_FILLING_RETURN = 0, 1, 2
TRADE_RETCODE_DONE = 10009
SERVER_OFFSET = 2 * 3600

SYMBOLS = {
    "EURUSD": dict(contract=100_000, digits=5, point=1e-5, quote_usd=True),
    "USDJPY": dict(contract=100_000, digits=3, point=1e-3, quote_usd=False),
    "XAUUSD": dict(contract=100, digits=2, point=0.01, quote_usd=True),
    "BTCUSD": dict(contract=1, digits=2, point=0.01, quote_usd=True),
}
state = NS(trade_mode=ACCOUNT_TRADE_MODE_DEMO, balance=10_000.0, positions={}, deals=[], next_ticket=1000,
           frames={}, sent=[])


def initialize(**kw):
    state.init_kwargs = kw
    return True


def shutdown():
    return True


def last_error():
    return (1, "ok")


def account_info():
    eq = state.balance + sum(p.profit for p in state.positions.values())
    return NS(login=53352756, server="Alpari-MT5-Demo", balance=state.balance, equity=eq, currency="USD",
              leverage=500, trade_mode=state.trade_mode)


def _frame(name, tf):
    key = (name, tf)
    if key not in state.frames:
        atlas_name = name if name != "BTCUSD" else "BTCUSDT"
        state.frames[key] = synthetic_candles(atlas_name, "1h" if tf == TIMEFRAME_H1 else "4h", 600, seed=7)
    return state.frames[key]


def symbol_info(name):
    spec = SYMBOLS.get(name)
    if spec is None:
        return None
    return NS(name=name, trade_contract_size=spec["contract"], volume_min=0.01, volume_max=100, volume_step=0.01,
              digits=spec["digits"], point=spec["point"], filling_mode=2, trade_mode=4)


def symbols_get(pattern):
    base = pattern.rstrip("*")
    return [NS(name=n) for n in SYMBOLS if n.startswith(base)]


def symbol_select(name, enable):
    return name in SYMBOLS


def symbol_info_tick(name):
    if name not in SYMBOLS:
        return None
    px = float(_frame(name, TIMEFRAME_H1).close.iloc[-1])
    spread = SYMBOLS[name]["point"] * 10
    return NS(bid=px, ask=px + spread, time=int(time.time()) + SERVER_OFFSET)


def copy_rates_from_pos(name, tf, start, count):
    df = _frame(name, tf).tail(count)
    arr = np.zeros(len(df), dtype=[("time", "i8"), ("open", "f8"), ("high", "f8"), ("low", "f8"), ("close", "f8"),
                                   ("tick_volume", "i8"), ("spread", "i4"), ("real_volume", "i8")])
    arr["time"] = (df.index - pd.Timestamp(0, tz="UTC")) // pd.Timedelta("1s") + SERVER_OFFSET
    for c in ("open", "high", "low", "close"):
        arr[c] = df[c].to_numpy()
    arr["tick_volume"] = df.volume.to_numpy().astype("i8")
    return arr


def order_calc_profit(action, name, volume, price_open, price_close):
    spec = SYMBOLS[name]
    diff = (price_close - price_open) * (1 if action == ORDER_TYPE_BUY else -1)
    money = diff * volume * spec["contract"]
    return money if spec["quote_usd"] else money / price_close


def positions_get(ticket=None, symbol=None):
    ps = list(state.positions.values())
    if ticket is not None:
        ps = [p for p in ps if p.ticket == ticket]
    return tuple(ps)


def history_deals_get(position=None):
    return tuple(d for d in state.deals if d.position_id == position)


def order_send(req):
    state.sent.append(req)
    if req["action"] == TRADE_ACTION_SLTP:
        p = state.positions[req["position"]]
        p.sl, p.tp = req["sl"], req["tp"]
        return NS(retcode=TRADE_RETCODE_DONE, order=0, price=0, comment="done")
    if "position" in req:  # close
        p = state.positions.pop(req["position"])
        profit = order_calc_profit(p.type, p.symbol, p.volume, p.price_open, req["price"])
        state.balance += profit
        state.deals.append(NS(position_id=p.ticket, entry=1, type=1 - p.type, symbol=p.symbol, volume=p.volume,
                              price=req["price"], profit=profit, commission=-0.5, swap=0.0, fee=0.0,
                              time=int(time.time()) + SERVER_OFFSET, reason=3))
        return NS(retcode=TRADE_RETCODE_DONE, order=p.ticket, price=req["price"], comment="done")
    state.next_ticket += 1
    t = state.next_ticket
    state.positions[t] = NS(ticket=t, symbol=req["symbol"], type=req["type"], volume=req["volume"],
                            price_open=req["price"], sl=req["sl"], tp=req["tp"], price_current=req["price"],
                            profit=0.0, swap=0.0, time=int(time.time()) + SERVER_OFFSET, magic=req["magic"],
                            comment=req["comment"])
    state.deals.append(NS(position_id=t, entry=0, type=req["type"], symbol=req["symbol"], volume=req["volume"],
                          price=req["price"], profit=0.0, commission=-0.5, swap=0.0, fee=0.0,
                          time=int(time.time()) + SERVER_OFFSET, reason=3))
    return NS(retcode=TRADE_RETCODE_DONE, order=t, price=req["price"], comment="done")


def server_hits(ticket, price, reason):
    """Simulate the broker closing a position at SL/TP on its server."""
    p = state.positions.pop(ticket)
    profit = order_calc_profit(p.type, p.symbol, p.volume, p.price_open, price)
    state.balance += profit
    state.deals.append(NS(position_id=ticket, entry=1, type=1 - p.type, symbol=p.symbol, volume=p.volume, price=price,
                          profit=profit, commission=-0.5, swap=0.0, fee=0.0, time=int(time.time()) + SERVER_OFFSET,
                          reason=reason))
