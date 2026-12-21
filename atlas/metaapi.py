"""MetaApi cloud connection: trade an MT5 DEMO account without a Windows PC.

MetaApi (metaapi.cloud) runs the MetaTrader terminal in its cloud; Atlas talks to it
over the internet, so Atlas itself can run anywhere (e.g. GitHub Actions every hour).

Setup: add the MT5 account in the MetaApi web app, then set METAAPI_TOKEN and either
METAAPI_ACCOUNT_ID or MT5_LOGIN (the account is found by its login).

Safety: connect() refuses any account that is not a DEMO account. Orders carry Atlas's
magic number; positions you open yourself in the MT5 app are never touched.
"""
from __future__ import annotations

import asyncio
import logging
import math
import os
import threading
from dataclasses import asdict

import pandas as pd

from .broker import Position, Trade

log = logging.getLogger("atlas.metaapi")
MAGIC = 20261221


class MetaApiError(RuntimeError):
    pass


class _Loop:
    """A private asyncio loop on a background thread, so the sync engine can call the async SDK."""

    def __init__(self):
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self.loop.run_forever, daemon=True).start()

    def run(self, coro, timeout: float = 180):
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout)


_conn: "Connection | None" = None


class Connection:
    def __init__(self, api, account, rpc, loop: _Loop):
        self.api, self.account, self.rpc, self.loop = api, account, rpc, loop
        self._symbols: list[str] | None = None
        self._resolved: dict[str, str | None] = {}
        self._spec: dict[str, dict] = {}

    def call(self, coro, timeout: float = 120):
        return self.loop.run(coro, timeout)

    def resolve(self, symbol: str) -> str | None:
        if symbol in self._resolved:
            return self._resolved[symbol]
        if self._symbols is None:
            self._symbols = list(self.call(self.rpc.get_symbols()))
        base = symbol[:-1] if symbol.endswith("USDT") else symbol  # BTCUSDT -> BTCUSD
        found = next((c for c in (base, symbol) if c in self._symbols), None)
        if found is None:
            matches = [s for s in self._symbols if s.startswith(base)]
            found = min(matches, key=len) if matches else None
        self._resolved[symbol] = found
        return found

    def spec(self, name: str) -> dict:
        if name not in self._spec:
            self._spec[name] = self.call(self.rpc.get_symbol_specification(name))
        return self._spec[name]

    def price(self, name: str) -> dict:
        return self.call(self.rpc.get_symbol_price(name))


def conn() -> Connection:
    if _conn is None:
        raise MetaApiError("MetaApi ulanmagan")
    return _conn


def connect(sdk=None) -> dict:
    """Find the account, deploy it if needed, wait for sync, and verify it is a demo account."""
    global _conn
    token = os.getenv("METAAPI_TOKEN", "").strip()
    if not token:
        raise MetaApiError("METAAPI_TOKEN berilmagan")
    if any(ch.isspace() for ch in token) or token.startswith(("sk-ant", "curl")):
        hint = ("Anthropic kaliti" if token.startswith("sk-ant") else "buyruq matni" if token.startswith("curl")
                else f"{sum(ch.isspace() for ch in token)} ta bo'sh joy/qator")
        raise MetaApiError(f"METAAPI_TOKEN noto'g'ri ({hint}, uzunligi {len(token)}, "
                           f"eyJ bilan boshlanadi: {token.startswith('eyJ')}). "
                           "MetaApi'dagi 'Account access token' ni qayta nusxalab qo'ying.")
    if sdk is None:
        try:
            from metaapi_cloud_sdk import MetaApi as sdk  # type: ignore
        except ImportError as e:
            raise MetaApiError("pip install metaapi-cloud-sdk") from e
    loop = _Loop()

    async def _connect():
        api = sdk(token)
        account_id = os.getenv("METAAPI_ACCOUNT_ID", "").strip()
        account = None
        if account_id:
            try:
                account = await api.metatrader_account_api.get_account(account_id)
            except Exception as e:  # wrong ID: fall back to finding the account by its MT5 login
                log.warning("METAAPI_ACCOUNT_ID topilmadi (%s), MT5_LOGIN bo'yicha qidiraman", type(e).__name__)
        if account is None:
            login = os.getenv("MT5_LOGIN", "").strip()
            accounts = await api.metatrader_account_api.get_accounts_with_infinite_scroll_pagination()
            def field(a, k):
                return (getattr(a, "_data", None) or {}).get(k)

            for a in accounts:
                log.info("MetaApi hisobi: server=%s state=%s login bor=%s", field(a, "server"), field(a, "state"),
                         bool(field(a, "login")))
            account = next((a for a in accounts if login and str(field(a, "login")) == login), None)
            if account is None and len(accounts) == 1:
                account = accounts[0]
            if account is None:
                raise MetaApiError(f"MetaApi'da {login or ''} hisobi topilmadi. Uni app.metaapi.cloud da qo'shing.")
        if account.state not in ("DEPLOYING", "DEPLOYED"):
            try:
                await account.deploy()
            except Exception as e:
                if account.state == "DRAFT":
                    raise MetaApiError("MetaApi hisobi hali sozlanmagan (DRAFT): MT5 paroli kiritilmagan yoki "
                                       "saqlanmagan. app.metaapi.cloud -> MT Accounts da hisobni sozlang.") from None
                import re

                detail = re.sub(r"https?://\S+", "<havola>", str(e))[:400]
                raise MetaApiError(f"MetaApi hisobini ishga tushirib bo'lmadi: {type(e).__name__}: {detail}") from None
        await account.wait_connected()
        rpc = account.get_rpc_connection()
        await rpc.connect()
        await rpc.wait_synchronized()
        info = await rpc.get_account_information()
        return api, account, rpc, info

    api, account, rpc, info = loop.run(_connect(), timeout=600)
    if info.get("type") != "ACCOUNT_TRADE_MODE_DEMO":
        raise MetaApiError("Bu DEMO hisob emas. Atlas faqat demo hisobda savdo qiladi.")
    _conn = Connection(api, account, rpc, loop)
    return {"login": info.get("login"), "server": info.get("server"), "balance": info.get("balance"),
            "currency": info.get("currency"), "leverage": info.get("leverage"), "demo": True}


def candles(symbol: str, tf: str, limit: int) -> pd.DataFrame | None:
    c = conn()
    name = c.resolve(symbol)
    if name is None:
        return None
    rows = c.call(c.account.get_historical_candles(name, tf, None, min(limit, 1000)))
    if not rows:
        return None
    df = pd.DataFrame(rows)
    df.index = pd.to_datetime(df["time"], utc=True)
    df = df.sort_index().rename(columns={"tickVolume": "tv"})
    df["volume"] = df["tv"] if "tv" in df else df.get("volume", 0)
    return df[["open", "high", "low", "close", "volume"]].astype(float)


def _is_buy(type_: str) -> bool:
    return type_.endswith("BUY")


class MetaApiBroker:
    """Same interface as PaperBroker, backed by the MT5 demo account through MetaApi."""

    def __init__(self, state: dict | None = None):
        state = state or {}
        self.trades: list[Trade] = [Trade(**t) for t in state.get("trades", [])]
        self.meta: dict[str, dict] = state.get("meta", {})
        self.fees_paid = state.get("fees_paid", 0.0)
        self.last_error = ""

    def _info(self) -> dict:
        c = conn()
        return c.call(c.rpc.get_account_information())

    @property
    def balance(self) -> float:
        return float(self._info()["balance"])

    def equity(self) -> float:
        return float(self._info()["equity"])

    def _raw_positions(self) -> list[dict]:
        c = conn()
        return [p for p in c.call(c.rpc.get_positions()) if int(p.get("magic") or 0) == MAGIC]

    @property
    def positions(self) -> list[Position]:
        out = []
        for p in self._raw_positions():
            pid = str(p["id"])
            meta = self.meta.get(pid, {})
            spec = conn().spec(p["symbol"])
            out.append(Position(
                id=pid, symbol=meta.get("symbol", p["symbol"]), side="long" if _is_buy(p["type"]) else "short",
                qty=p["volume"] * spec["contractSize"], entry=p["openPrice"], stop=p.get("stopLoss") or 0.0,
                take_profit=p.get("takeProfit") or 0.0, initial_stop=meta.get("initial_stop", p.get("stopLoss") or 0.0),
                opened_at=str(pd.Timestamp(p["time"])), setup=meta.get("setup", ""), thesis=meta.get("thesis", ""),
                last_price=p.get("currentPrice") or p["openPrice"], breakeven=meta.get("breakeven", False),
                profit=float(p.get("unrealizedProfit", p.get("profit", 0.0)))))
        return out

    def value_per_unit(self, symbol: str, price: float) -> float:
        c = conn()
        name = c.resolve(symbol)
        if name is None:
            return 0.0
        spec = c.spec(name)
        if spec.get("tradeMode") == "SYMBOL_TRADE_MODE_DISABLED":
            return 0.0
        tick_value = c.price(name).get("profitTickValue")
        if not tick_value:
            return 0.0
        return float(tick_value) / float(spec["tickSize"]) / float(spec["contractSize"])

    def open_risk(self) -> float:
        return sum(max(0.0, p.sign * (p.entry - p.stop)) * p.qty * self.value_per_unit(p.symbol, p.entry)
                   for p in self.positions if p.stop)

    def exposure(self) -> float:
        return sum(abs(p.qty * p.last_price) * self.value_per_unit(p.symbol, p.last_price) for p in self.positions)

    def lots_for(self, symbol: str, qty: float) -> float:
        spec = conn().spec(conn().resolve(symbol))
        step = float(spec["volumeStep"])
        lots = math.floor(qty / float(spec["contractSize"]) / step + 1e-9) * step
        lots = min(lots, float(spec["maxVolume"]))
        return round(lots, 8) if lots >= float(spec["minVolume"]) else 0.0

    def open(self, symbol: str, side: str, qty: float, price: float, stop: float, take_profit: float,
             time: str, setup: str = "", thesis: str = "") -> Position | None:
        c = conn()
        name = c.resolve(symbol)
        if name is None:
            self.last_error = f"{symbol}: brokerda yo'q"
            return None
        lots = self.lots_for(symbol, qty)
        if lots <= 0:
            self.last_error = f"{symbol}: hajm minimal lotdan kichik ({c.spec(name)['minVolume']})"
            return None
        opts = {"comment": f"atlas {setup}"[:25], "magic": MAGIC}
        fn = c.rpc.create_market_buy_order if side == "long" else c.rpc.create_market_sell_order
        try:
            res = c.call(fn(name, lots, stop, take_profit, opts))
        except Exception as e:  # the SDK raises TradeException with a broker message
            self.last_error = f"{symbol}: buyurtma rad etildi ({e})"
            log.warning(self.last_error)
            return None
        pid = str(res.get("positionId") or res.get("orderId"))
        self.meta[pid] = {"symbol": symbol, "setup": setup, "thesis": thesis, "initial_stop": stop, "breakeven": False}
        self.last_error = ""
        return next((p for p in self.positions if p.id == pid), None) or Position(
            id=pid, symbol=symbol, side=side, qty=lots * float(c.spec(name)["contractSize"]), entry=price, stop=stop,
            take_profit=take_profit, initial_stop=stop, opened_at=time, setup=setup, thesis=thesis, last_price=price)

    def close(self, pos_id: str, price: float, time: str, reason: str) -> Trade | None:
        c = conn()
        try:
            c.call(c.rpc.close_position(pos_id))
        except Exception as e:
            self.last_error = f"Yopib bo'lmadi ({e})"
            return None
        return self._record_closed(pos_id, reason)

    def _record_closed(self, pid: str, reason: str | None = None) -> Trade | None:
        c = conn()
        deals = (c.call(c.rpc.get_deals_by_position(pid)) or {}).get("deals", [])
        opening = [d for d in deals if d.get("entryType") == "DEAL_ENTRY_IN"]
        closing = [d for d in deals if d.get("entryType") in ("DEAL_ENTRY_OUT", "DEAL_ENTRY_OUT_BY", "DEAL_ENTRY_INOUT")]
        if not closing:
            return None
        meta = self.meta.pop(pid, {})
        pnl = sum((d.get("profit") or 0) + (d.get("commission") or 0) + (d.get("swap") or 0) for d in deals)
        self.fees_paid += -sum(d.get("commission") or 0 for d in deals)
        first, last = (opening or deals)[0], closing[-1]
        side = "long" if _is_buy(first.get("type", "")) else "short"
        init_risk = 0.0
        if meta.get("initial_stop") and first.get("price"):
            name = first.get("symbol")
            spec = c.spec(name)
            init_risk = abs(first["price"] - meta["initial_stop"]) * (first.get("volume") or 0) * spec["contractSize"] \
                * self.value_per_unit(meta.get("symbol", name), first["price"])
        if reason is None:
            reason = {"DEAL_REASON_SL": "stop-loss", "DEAL_REASON_TP": "take-profit"}.get(last.get("reason"), "broker")
            if reason == "stop-loss" and meta.get("breakeven"):
                reason = "breakeven"
        t = Trade(id=pid, symbol=meta.get("symbol", first.get("symbol", "")), side=side, qty=first.get("volume") or 0,
                  entry=first.get("price") or 0, exit=last.get("price") or 0, opened_at=str(pd.Timestamp(first["time"])),
                  closed_at=str(pd.Timestamp(last["time"])), pnl=round(pnl, 2),
                  r_multiple=round(pnl / init_risk, 2) if init_risk else 0.0, reason=reason,
                  setup=meta.get("setup", ""), thesis=meta.get("thesis", ""))
        self.trades.append(t)
        return t

    def mark(self, symbol: str, high: float, low: float, close: float, time: str) -> list[Trade]:
        """Record positions the broker closed at SL/TP, move stops to breakeven after +1R."""
        c = conn()
        current = self.positions
        open_ids = {p.id for p in current}
        closed = []
        for pid, meta in list(self.meta.items()):
            if meta.get("symbol") == symbol and pid not in open_ids:
                t = self._record_closed(pid)
                if t:
                    closed.append(t)
        for pos in current:
            if pos.symbol != symbol or pos.breakeven or not pos.initial_stop:
                continue
            r = abs(pos.entry - pos.initial_stop)
            if r and pos.sign * (pos.last_price - pos.entry) >= r:
                try:
                    c.call(c.rpc.modify_position(pos.id, pos.entry + pos.sign * 0.1 * r, pos.take_profit))
                    self.meta.setdefault(pos.id, {"symbol": symbol})["breakeven"] = True
                except Exception as e:
                    log.warning("breakeven modify failed: %s", e)
        return closed

    def to_dict(self) -> dict:
        return {"kind": "metaapi", "trades": [asdict(t) for t in self.trades], "meta": self.meta,
                "fees_paid": self.fees_paid}
