"""MetaTrader 5 connection: prices from the broker and orders on a DEMO account.

Needs Windows, the MetaTrader 5 terminal installed, and `pip install MetaTrader5`.
Credentials come only from .env (MT5_LOGIN, MT5_PASSWORD, MT5_SERVER).

Safety: connect() refuses any account whose trade mode is not DEMO, so this code
cannot place orders on a real-money account even if real credentials are entered.
Every order carries Atlas's magic number; positions opened by hand are never touched.
"""
from __future__ import annotations

import logging
import math
import os
import time
from dataclasses import asdict

import pandas as pd

from .broker import Position, Trade

log = logging.getLogger("atlas.mt5")
MAGIC = 20261221
_mt5 = None  # the MetaTrader5 module, set by connect()
_server_offset = pd.Timedelta(0)
_symbol_cache: dict[str, str | None] = {}


class MT5Error(RuntimeError):
    pass


def module():
    if _mt5 is None:
        raise MT5Error("MT5 ulanmagan")
    return _mt5


def connect(mt5_module=None) -> dict:
    """Open the terminal, log in and verify the account is a demo account."""
    global _mt5
    if mt5_module is None:
        try:
            import MetaTrader5 as mt5_module  # type: ignore
        except ImportError as e:
            raise MT5Error("MetaTrader5 paketi o'rnatilmagan: pip install MetaTrader5 (faqat Windows)") from e
    login = os.getenv("MT5_LOGIN", "")
    kwargs = {}
    if os.getenv("MT5_PATH"):
        kwargs["path"] = os.getenv("MT5_PATH")
    if login:
        kwargs.update(login=int(login), password=os.getenv("MT5_PASSWORD", ""), server=os.getenv("MT5_SERVER", ""))
    if not mt5_module.initialize(**kwargs):
        raise MT5Error(f"MT5 ga ulanib bo'lmadi: {mt5_module.last_error()}")
    info = mt5_module.account_info()
    if info is None:
        raise MT5Error(f"Hisob ma'lumoti olinmadi: {mt5_module.last_error()}")
    if info.trade_mode != mt5_module.ACCOUNT_TRADE_MODE_DEMO:
        mt5_module.shutdown()
        raise MT5Error("Bu DEMO hisob emas. Atlas faqat demo hisobda savdo qiladi.")
    _mt5 = mt5_module
    _symbol_cache.clear()
    _calibrate_server_time()
    return {"login": info.login, "server": info.server, "balance": info.balance, "currency": info.currency,
            "leverage": info.leverage, "demo": True}


def _calibrate_server_time() -> None:
    """MT5 candle times are in broker server time (often UTC+2/+3). Measure the offset."""
    global _server_offset
    m = module()
    for sym in ("EURUSD", "XAUUSD", "BTCUSD"):
        name = resolve(sym)
        tick = m.symbol_info_tick(name) if name else None
        if tick and tick.time:
            hours = round((tick.time - time.time()) / 3600)
            if abs(hours) <= 14:
                _server_offset = pd.Timedelta(hours=hours)
                return


def resolve(symbol: str) -> str | None:
    """Map an Atlas symbol to the broker's name (Alpari may add suffixes; crypto is XXXUSD)."""
    if symbol in _symbol_cache:
        return _symbol_cache[symbol]
    m = module()
    base = symbol[:-1] if symbol.endswith("USDT") else symbol  # BTCUSDT -> BTCUSD
    found = None
    for cand in (base, symbol):
        if m.symbol_info(cand) is not None:
            found = cand
            break
    if found is None:
        matches = [s.name for s in (m.symbols_get(f"{base}*") or []) if s.name.startswith(base)]
        found = min(matches, key=len) if matches else None
    if found is not None:
        m.symbol_select(found, True)
    _symbol_cache[symbol] = found
    return found


TF = {"1h": "TIMEFRAME_H1", "4h": "TIMEFRAME_H4", "1d": "TIMEFRAME_D1"}


def candles(symbol: str, tf: str, limit: int) -> pd.DataFrame | None:
    """OHLCV from the broker, index converted to UTC. None if the broker lacks the symbol."""
    m = module()
    name = resolve(symbol)
    if name is None:
        return None
    rates = m.copy_rates_from_pos(name, getattr(m, TF[tf]), 0, limit)
    if rates is None or len(rates) == 0:
        return None
    df = pd.DataFrame(rates)
    df.index = pd.to_datetime(df["time"], unit="s", utc=True) - _server_offset
    df = df.rename(columns={"tick_volume": "volume"})
    return df[["open", "high", "low", "close", "volume"]].astype(float)


class MT5Broker:
    """Same interface as PaperBroker, backed by the MT5 demo account.

    Stop-loss and take-profit live on the broker's server, so they work even if Atlas is off.
    """

    def __init__(self, state: dict | None = None):
        state = state or {}
        self.trades: list[Trade] = [Trade(**t) for t in state.get("trades", [])]
        self.meta: dict[str, dict] = state.get("meta", {})  # ticket -> setup, thesis, initial_stop, breakeven
        self.fees_paid = state.get("fees_paid", 0.0)
        self.last_error = ""

    # --- account ----------------------------------------------------------
    @property
    def balance(self) -> float:
        return float(module().account_info().balance)

    def equity(self) -> float:
        return float(module().account_info().equity)

    @property
    def positions(self) -> list[Position]:
        out = []
        for p in module().positions_get() or []:
            if p.magic != MAGIC:
                continue
            meta = self.meta.get(str(p.ticket), {})
            out.append(Position(
                id=str(p.ticket), symbol=meta.get("symbol", p.symbol), side="long" if p.type == 0 else "short",
                qty=p.volume * self._contract(p.symbol), entry=p.price_open, stop=p.sl, take_profit=p.tp,
                initial_stop=meta.get("initial_stop", p.sl), opened_at=str(pd.Timestamp(p.time, unit="s", tz="UTC") - _server_offset),
                setup=meta.get("setup", ""), thesis=meta.get("thesis", ""), last_price=p.price_current,
                breakeven=meta.get("breakeven", False), profit=p.profit + p.swap))
        return out

    def _raw(self, ticket: str):
        res = module().positions_get(ticket=int(ticket))
        return res[0] if res else None

    def _contract(self, name: str) -> float:
        info = module().symbol_info(name)
        return float(info.trade_contract_size) if info else 1.0

    def value_per_unit(self, symbol: str, price: float) -> float:
        """Account-currency value of a 1.0 price move per unit, computed by the broker itself."""
        m = module()
        name = resolve(symbol)
        if name is None:
            return 0.0
        info = m.symbol_info(name)
        if info is None or info.trade_mode == 0:  # SYMBOL_TRADE_MODE_DISABLED
            return 0.0
        step = max(info.point * 100, price * 0.001)
        profit = m.order_calc_profit(m.ORDER_TYPE_BUY, name, 1.0, price, price + step)
        if not profit:
            return 0.0
        return abs(profit) / step / float(info.trade_contract_size)

    def open_risk(self) -> float:
        m = module()
        total = 0.0
        for p in m.positions_get() or []:
            if p.magic != MAGIC or not p.sl:
                continue
            loss = m.order_calc_profit(m.ORDER_TYPE_BUY if p.type == 0 else m.ORDER_TYPE_SELL, p.symbol, p.volume,
                                       p.price_open, p.sl)
            total += max(0.0, -(loss or 0.0))
        return total

    def exposure(self) -> float:
        total = 0.0
        for pos in self.positions:
            total += abs(pos.qty * pos.last_price) * self.value_per_unit(pos.symbol, pos.last_price)
        return total

    # --- orders -----------------------------------------------------------
    def _filling(self, info) -> int:
        m = module()
        if info.filling_mode & 1:
            return m.ORDER_FILLING_FOK
        if info.filling_mode & 2:
            return m.ORDER_FILLING_IOC
        return m.ORDER_FILLING_RETURN

    def lots_for(self, symbol: str, qty: float) -> float:
        info = module().symbol_info(resolve(symbol))
        lots = qty / float(info.trade_contract_size)
        step = float(info.volume_step)
        lots = math.floor(lots / step + 1e-9) * step
        lots = min(lots, float(info.volume_max))
        return round(lots, 8) if lots >= float(info.volume_min) else 0.0

    def open(self, symbol: str, side: str, qty: float, price: float, stop: float, take_profit: float,
             time: str, setup: str = "", thesis: str = "") -> Position | None:
        m = module()
        name = resolve(symbol)
        info = m.symbol_info(name) if name else None
        if info is None:
            self.last_error = f"{symbol}: brokerda yo'q"
            return None
        lots = self.lots_for(symbol, qty)
        if lots <= 0:
            self.last_error = f"{symbol}: hajm minimal lotdan kichik ({info.volume_min})"
            return None
        tick = m.symbol_info_tick(name)
        buy = side == "long"
        req = {
            "action": m.TRADE_ACTION_DEAL, "symbol": name, "volume": lots,
            "type": m.ORDER_TYPE_BUY if buy else m.ORDER_TYPE_SELL,
            "price": tick.ask if buy else tick.bid,
            "sl": round(stop, info.digits), "tp": round(take_profit, info.digits),
            "deviation": 20, "magic": MAGIC, "comment": f"atlas {setup}"[:31],
            "type_time": m.ORDER_TIME_GTC, "type_filling": self._filling(info),
        }
        res = m.order_send(req)
        if res is None or res.retcode != m.TRADE_RETCODE_DONE:
            self.last_error = f"{symbol}: buyurtma rad etildi ({getattr(res, 'retcode', None)} {getattr(res, 'comment', m.last_error())})"
            log.warning(self.last_error)
            return None
        ticket = str(res.order)
        self.meta[ticket] = {"symbol": symbol, "setup": setup, "thesis": thesis, "initial_stop": req["sl"],
                             "breakeven": False}
        self.last_error = ""
        return next((p for p in self.positions if p.id == ticket), None) or Position(
            id=ticket, symbol=symbol, side=side, qty=lots * float(info.trade_contract_size), entry=res.price or req["price"],
            stop=req["sl"], take_profit=req["tp"], initial_stop=req["sl"], opened_at=time, setup=setup, thesis=thesis,
            last_price=res.price or req["price"])

    def close(self, pos_id: str, price: float, time: str, reason: str) -> Trade | None:
        m = module()
        p = self._raw(pos_id)
        if p is None or p.magic != MAGIC:
            return None
        tick = m.symbol_info_tick(p.symbol)
        info = m.symbol_info(p.symbol)
        req = {
            "action": m.TRADE_ACTION_DEAL, "symbol": p.symbol, "volume": p.volume, "position": p.ticket,
            "type": m.ORDER_TYPE_SELL if p.type == 0 else m.ORDER_TYPE_BUY,
            "price": tick.bid if p.type == 0 else tick.ask, "deviation": 20, "magic": MAGIC,
            "comment": f"atlas close"[:31], "type_time": m.ORDER_TIME_GTC, "type_filling": self._filling(info),
        }
        res = m.order_send(req)
        if res is None or res.retcode != m.TRADE_RETCODE_DONE:
            self.last_error = f"Yopib bo'lmadi ({getattr(res, 'retcode', None)})"
            return None
        return self._record_closed(pos_id, reason)

    def _record_closed(self, ticket: str, reason: str | None = None) -> Trade | None:
        m = module()
        deals = m.history_deals_get(position=int(ticket)) or []
        if not deals:
            return None
        opening = [d for d in deals if d.entry == 0]
        closing = [d for d in deals if d.entry != 0]
        if not closing:
            return None
        meta = self.meta.pop(ticket, {})
        pnl = sum(d.profit + d.commission + d.swap + getattr(d, "fee", 0.0) for d in deals)
        self.fees_paid += -sum(d.commission + getattr(d, "fee", 0.0) for d in deals)
        first, last = (opening or deals)[0], closing[-1]
        side = "long" if first.type == 0 else "short"
        init_risk = 0.0
        if meta.get("initial_stop"):
            loss = m.order_calc_profit(m.ORDER_TYPE_BUY if side == "long" else m.ORDER_TYPE_SELL, first.symbol,
                                       first.volume, first.price, meta["initial_stop"])
            init_risk = abs(loss or 0.0)
        if reason is None:
            reason = {4: "stop-loss", 5: "take-profit"}.get(getattr(last, "reason", -1), "broker")
            if reason == "stop-loss" and meta.get("breakeven"):
                reason = "breakeven"
        t = Trade(id=ticket, symbol=meta.get("symbol", first.symbol), side=side, qty=first.volume, entry=first.price,
                  exit=last.price, opened_at=str(pd.Timestamp(first.time, unit="s", tz="UTC") - _server_offset),
                  closed_at=str(pd.Timestamp(last.time, unit="s", tz="UTC") - _server_offset), pnl=round(pnl, 2),
                  r_multiple=round(pnl / init_risk, 2) if init_risk else 0.0, reason=reason,
                  setup=meta.get("setup", ""), thesis=meta.get("thesis", ""))
        self.trades.append(t)
        return t

    def mark(self, symbol: str, high: float, low: float, close: float, time: str) -> list[Trade]:
        """Sync with the broker: record positions the server closed (SL/TP) and move stops
        to breakeven once a trade is 1R in profit."""
        m = module()
        open_ids = {p.id for p in self.positions}
        closed = []
        for ticket, meta in list(self.meta.items()):
            if meta.get("symbol") == symbol and ticket not in open_ids:
                t = self._record_closed(ticket)
                if t:
                    closed.append(t)
        for pos in self.positions:
            if pos.symbol != symbol or pos.breakeven:
                continue
            r = abs(pos.entry - pos.initial_stop)
            if r and pos.sign * (pos.last_price - pos.entry) >= r:
                new_sl = pos.entry + pos.sign * 0.1 * r
                info = m.symbol_info(resolve(symbol))
                res = m.order_send({"action": m.TRADE_ACTION_SLTP, "symbol": info.name, "position": int(pos.id),
                                    "sl": round(new_sl, info.digits), "tp": pos.take_profit, "magic": MAGIC})
                if res is not None and res.retcode == m.TRADE_RETCODE_DONE:
                    self.meta.setdefault(pos.id, {})["breakeven"] = True
        return closed

    def to_dict(self) -> dict:
        return {"kind": "mt5", "trades": [asdict(t) for t in self.trades], "meta": self.meta,
                "fees_paid": self.fees_paid}
