"""Risk manager: the part that keeps the account alive. It has the final word over
both the strategy and the AI — neither can override these limits."""
from __future__ import annotations

from dataclasses import asdict, dataclass

from .broker import PaperBroker
from .config import Settings, market_of


@dataclass
class RiskState:
    day: str = ""
    day_start_equity: float = 0.0
    peak_equity: float = 0.0
    halted: bool = False
    halt_reason: str = ""
    halt_day: str = ""  # daily-loss halts clear on a new UTC day; drawdown/kill-switch halts don't

    def to_dict(self) -> dict:
        return asdict(self)


class RiskManager:
    def __init__(self, s: Settings, state: RiskState | None = None):
        self.s = s
        self.state = state or RiskState()

    def update(self, broker: PaperBroker, today: str) -> None:
        st, eq = self.state, broker.equity()
        if st.day != today:
            st.day, st.day_start_equity = today, eq
            if st.halted and st.halt_day and st.halt_day != today:
                st.halted, st.halt_reason, st.halt_day = False, "", ""
        st.peak_equity = max(st.peak_equity or eq, eq)
        if st.halted:
            return
        if st.day_start_equity and (st.day_start_equity - eq) / st.day_start_equity >= self.s.max_daily_loss:
            self.halt(f"Kunlik zarar limiti ({self.s.max_daily_loss:.0%}) — bugun savdo to'xtatildi", until_tomorrow=today)
        elif st.peak_equity and (st.peak_equity - eq) / st.peak_equity >= self.s.max_drawdown:
            self.halt(f"Maksimal pasayish ({self.s.max_drawdown:.0%}) — qo'lda qayta yoqish kerak")

    def halt(self, reason: str, until_tomorrow: str = "") -> None:
        self.state.halted, self.state.halt_reason, self.state.halt_day = True, reason, until_tomorrow

    def resume(self) -> None:
        self.state.halted, self.state.halt_reason, self.state.halt_day = False, "", ""

    def size(self, broker: PaperBroker, symbol: str, side: str, entry: float, stop: float) -> tuple[float, str]:
        """Return (quantity, reason). Quantity 0 means the trade is rejected."""
        s, eq = self.s, broker.equity()
        if self.state.halted:
            return 0.0, self.state.halt_reason
        if len(broker.positions) >= s.max_open_positions:
            return 0.0, f"Ochiq pozitsiyalar limiti ({s.max_open_positions})"
        if any(p.symbol == symbol for p in broker.positions):
            return 0.0, "Bu instrumentda allaqachon pozitsiya bor"
        same_market_same_side = [p for p in broker.positions if market_of(p.symbol) == market_of(symbol) and p.side == side]
        if market_of(symbol) == "crypto" and len(same_market_same_side) >= 2:
            return 0.0, "Kriptoda bir yo'nalishda 2 tadan ortiq pozitsiya (ular bir-biriga bog'liq)"
        per_unit = abs(entry - stop)
        if per_unit <= 0 or (side == "long" and stop >= entry) or (side == "short" and stop <= entry):
            return 0.0, "Stop-loss noto'g'ri tomonda"
        budget = min(eq * s.risk_per_trade, eq * s.max_total_risk - broker.open_risk())
        if budget <= 0:
            return 0.0, f"Umumiy ochiq xavf limiti ({s.max_total_risk:.0%}) to'lgan"
        vpu = broker.value_per_unit(symbol, entry)
        if not vpu:
            return 0.0, "Bu instrument brokerda savdo qilinmaydi"
        qty = budget / (per_unit * vpu)
        max_qty = (eq * s.max_leverage - broker.exposure()) / (entry * vpu)
        if max_qty <= 0:
            return 0.0, f"Leverage limiti ({s.max_leverage}x)"
        qty = min(qty, max_qty)
        return float(f"{qty:.6g}"), "ok"
