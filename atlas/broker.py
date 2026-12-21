"""Paper broker: simulated fills with fees and slippage, stop-loss / take-profit,
and a breakeven stop once a trade is 1R in profit. No real orders are ever sent."""
from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, field

from .config import COSTS, market_of, quote_to_usd


@dataclass
class Position:
    id: str
    symbol: str
    side: str
    qty: float
    entry: float
    stop: float
    take_profit: float
    initial_stop: float
    opened_at: str
    setup: str = ""
    thesis: str = ""
    last_price: float = 0.0
    breakeven: bool = False
    profit: float | None = None  # broker-reported P&L in account currency (MT5); None for paper

    @property
    def sign(self) -> int:
        return 1 if self.side == "long" else -1

    @property
    def risk_amount(self) -> float:
        """Money lost if the current stop is hit (0 once the stop is at breakeven or better)."""
        return max(0.0, self.sign * (self.entry - self.stop) * self.qty * quote_to_usd(self.symbol, self.stop))

    def unrealized(self) -> float:
        if self.profit is not None:
            return self.profit
        return self.sign * (self.last_price - self.entry) * self.qty * quote_to_usd(self.symbol, self.last_price)


@dataclass
class Trade:
    id: str
    symbol: str
    side: str
    qty: float
    entry: float
    exit: float
    opened_at: str
    closed_at: str
    pnl: float
    r_multiple: float
    reason: str
    setup: str = ""
    thesis: str = ""


@dataclass
class PaperBroker:
    balance: float
    positions: list[Position] = field(default_factory=list)
    trades: list[Trade] = field(default_factory=list)
    fees_paid: float = 0.0

    # --- accounting -------------------------------------------------------
    def equity(self) -> float:
        return self.balance + sum(p.unrealized() for p in self.positions)

    def open_risk(self) -> float:
        return sum(p.risk_amount for p in self.positions)

    def exposure(self) -> float:
        return sum(abs(p.qty * (px := p.last_price or p.entry)) * quote_to_usd(p.symbol, px) for p in self.positions)

    def value_per_unit(self, symbol: str, price: float) -> float:
        """Dollars gained or lost per unit of quantity per 1.0 move in price."""
        return quote_to_usd(symbol, price)

    def _cost(self, symbol: str) -> dict:
        return COSTS[market_of(symbol)]

    # --- orders -----------------------------------------------------------
    def open(self, symbol: str, side: str, qty: float, price: float, stop: float, take_profit: float,
             time: str, setup: str = "", thesis: str = "") -> Position:
        c = self._cost(symbol)
        sign = 1 if side == "long" else -1
        fill = price * (1 + sign * c["slippage"])
        fee = fill * qty * c["fee"] * quote_to_usd(symbol, fill)
        self.balance -= fee
        self.fees_paid += fee
        pos = Position(id=uuid.uuid4().hex[:8], symbol=symbol, side=side, qty=qty, entry=fill, stop=stop,
                       take_profit=take_profit, initial_stop=stop, opened_at=time, setup=setup, thesis=thesis,
                       last_price=fill)
        self.positions.append(pos)
        return pos

    def close(self, pos_id: str, price: float, time: str, reason: str) -> Trade | None:
        pos = next((p for p in self.positions if p.id == pos_id), None)
        if pos is None:
            return None
        c = self._cost(pos.symbol)
        fill = price * (1 - pos.sign * c["slippage"])
        fee = fill * pos.qty * c["fee"]
        fx = quote_to_usd(pos.symbol, fill)
        fee *= fx
        gross = pos.sign * (fill - pos.entry) * pos.qty * fx
        self.balance += gross - fee
        self.fees_paid += fee
        init_risk = abs(pos.entry - pos.initial_stop) * pos.qty * fx
        trade = Trade(id=pos.id, symbol=pos.symbol, side=pos.side, qty=pos.qty, entry=pos.entry, exit=fill,
                      opened_at=pos.opened_at, closed_at=time, pnl=round(gross - fee, 2),
                      r_multiple=round((gross - fee) / init_risk, 2) if init_risk else 0.0, reason=reason,
                      setup=pos.setup, thesis=pos.thesis)
        self.positions.remove(pos)
        self.trades.append(trade)
        return trade

    def mark(self, symbol: str, high: float, low: float, close: float, time: str) -> list[Trade]:
        """Apply one candle to open positions. If stop and target are both inside the candle,
        assume the stop filled first (the conservative choice)."""
        closed = []
        for pos in [p for p in self.positions if p.symbol == symbol]:
            hit_stop = low <= pos.stop if pos.side == "long" else high >= pos.stop
            hit_tp = high >= pos.take_profit if pos.side == "long" else low <= pos.take_profit
            if hit_stop:
                t = self.close(pos.id, pos.stop, time, "breakeven" if pos.breakeven else "stop-loss")
            elif hit_tp:
                t = self.close(pos.id, pos.take_profit, time, "take-profit")
            else:
                pos.last_price = close
                r = abs(pos.entry - pos.initial_stop)
                best = high if pos.side == "long" else low
                if not pos.breakeven and pos.sign * (best - pos.entry) >= r:
                    pos.stop = pos.entry + pos.sign * 0.1 * r  # lock in a little, cover costs
                    pos.breakeven = True
                continue
            if t:
                closed.append(t)
        return closed

    # --- persistence ------------------------------------------------------
    def to_dict(self) -> dict:
        return {"balance": self.balance, "fees_paid": self.fees_paid,
                "positions": [asdict(p) for p in self.positions], "trades": [asdict(t) for t in self.trades]}

    @classmethod
    def from_dict(cls, d: dict) -> "PaperBroker":
        return cls(balance=d["balance"], fees_paid=d.get("fees_paid", 0.0),
                   positions=[Position(**p) for p in d.get("positions", [])],
                   trades=[Trade(**t) for t in d.get("trades", [])])
