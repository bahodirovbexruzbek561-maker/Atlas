"""In-memory stand-in for metaapi_cloud_sdk.MetaApi."""
from datetime import datetime, timezone
from types import SimpleNamespace as NS

from atlas.data import synthetic_candles

SPECS = {
    "EURUSD": dict(contractSize=100_000, tickSize=1e-5, minVolume=0.01, maxVolume=100, volumeStep=0.01, quote_usd=True),
    "USDJPY": dict(contractSize=100_000, tickSize=1e-3, minVolume=0.01, maxVolume=100, volumeStep=0.01, quote_usd=False),
    "XAUUSD": dict(contractSize=100, tickSize=0.01, minVolume=0.01, maxVolume=100, volumeStep=0.01, quote_usd=True),
}
state = NS(type="ACCOUNT_TRADE_MODE_DEMO", balance=10_000.0, positions={}, deals={}, n=5000, orders=[], deployed=False)


def _now():
    return datetime.now(timezone.utc)


def _px(sym):
    return float(synthetic_candles(sym, "1h", 600, seed=7).close.iloc[-1])


def _money(p, close):
    s = SPECS[p["symbol"]]
    diff = (close - p["openPrice"]) * (1 if p["type"] == "POSITION_TYPE_BUY" else -1)
    m = diff * p["volume"] * s["contractSize"]
    return m if s["quote_usd"] else m / close


class Rpc:
    async def connect(self): pass
    async def wait_synchronized(self): pass

    async def get_account_information(self):
        eq = state.balance + sum(p["unrealizedProfit"] for p in state.positions.values())
        return {"login": 53352756, "server": "Alpari-MT5-Demo", "balance": state.balance, "equity": eq,
                "currency": "USD", "leverage": 500, "type": state.type}

    async def get_positions(self):
        return list(state.positions.values())

    async def get_symbols(self):
        return list(SPECS) + ["EURUSDm"]

    async def get_symbol_specification(self, name):
        return {**SPECS[name], "symbol": name, "tradeMode": "SYMBOL_TRADE_MODE_FULL"}

    async def get_symbol_price(self, name):
        s, px = SPECS[name], _px(name)
        tv = s["tickSize"] * s["contractSize"] * (1 if s["quote_usd"] else 1 / px)
        return {"symbol": name, "bid": px, "ask": px, "profitTickValue": tv, "lossTickValue": tv}

    async def _order(self, side, name, volume, sl, tp, opts):
        state.orders.append((side, name, volume, sl, tp, opts))
        state.n += 1
        pid = str(state.n)
        px = _px(name)
        state.positions[pid] = {"id": pid, "type": f"POSITION_TYPE_{side}", "symbol": name, "magic": opts["magic"],
                                "time": _now(), "openPrice": px, "currentPrice": px, "stopLoss": sl, "takeProfit": tp,
                                "volume": volume, "unrealizedProfit": 0.0, "profit": 0.0}
        state.deals[pid] = [{"id": "d" + pid, "type": f"DEAL_TYPE_{side}", "entryType": "DEAL_ENTRY_IN", "symbol": name,
                             "time": _now(), "volume": volume, "price": px, "commission": -0.5, "swap": 0, "profit": 0,
                             "positionId": pid}]
        return {"numericCode": 10009, "stringCode": "TRADE_RETCODE_DONE", "positionId": pid, "orderId": pid}

    async def create_market_buy_order(self, name, volume, sl, tp, opts):
        return await self._order("BUY", name, volume, sl, tp, opts)

    async def create_market_sell_order(self, name, volume, sl, tp, opts):
        return await self._order("SELL", name, volume, sl, tp, opts)

    async def modify_position(self, pid, sl, tp):
        state.positions[pid]["stopLoss"], state.positions[pid]["takeProfit"] = sl, tp

    async def close_position(self, pid):
        hit(pid, state.positions[pid]["currentPrice"], "DEAL_REASON_EXPERT")

    async def get_deals_by_position(self, pid):
        return {"deals": state.deals.get(pid, []), "synchronizing": False}


def hit(pid, price, reason):
    p = state.positions.pop(pid)
    profit = _money(p, price)
    state.balance += profit
    state.deals[pid].append({"id": "x" + pid, "type": "DEAL_TYPE_SELL" if p["type"].endswith("BUY") else "DEAL_TYPE_BUY",
                             "entryType": "DEAL_ENTRY_OUT", "symbol": p["symbol"], "time": _now(), "volume": p["volume"],
                             "price": price, "commission": -0.5, "swap": 0, "profit": profit, "positionId": pid,
                             "reason": reason})


class Account:
    login = "53352756"
    id = "acc1"
    _data = {"login": "53352756", "name": "Alpari", "server": "Alpari-MT5-Demo", "state": "DEPLOYED"}

    @property
    def state(self):
        return "DEPLOYED" if state.deployed else "UNDEPLOYED"

    async def deploy(self):
        state.deployed = True

    async def wait_connected(self): pass

    def get_rpc_connection(self):
        return Rpc()

    async def get_historical_candles(self, name, tf, start, limit):
        df = synthetic_candles(name, tf, limit, seed=7)
        return [{"symbol": name, "timeframe": tf, "time": t.to_pydatetime(), "open": r.open, "high": r.high,
                 "low": r.low, "close": r.close, "tickVolume": r.volume} for t, r in df.iterrows()]


class AccountApi:
    async def get_accounts_with_infinite_scroll_pagination(self, accounts_filter=None):
        return [Account()]

    async def get_account(self, account_id):
        return Account()


class MetaApi:
    def __init__(self, token, opts=None):
        assert token
        self.metatrader_account_api = AccountApi()
