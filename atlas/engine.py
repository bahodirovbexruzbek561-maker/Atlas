"""The trading loop: data -> analysis -> AI review -> risk check -> paper execution."""
from __future__ import annotations

import asyncio
import json
import logging
import threading
import uuid
from collections import deque
from dataclasses import asdict

import pandas as pd

from .ai import TraderAI, apply_review
from .broker import PaperBroker
from .config import Settings
from .data import DataError, drop_open_bar, get_candles
from .notify import telegram
from .risk import RiskManager, RiskState
from .strategy import Analysis, Signal

log = logging.getLogger("atlas.engine")
PROPOSAL_TTL = pd.Timedelta("2h")


def _now() -> pd.Timestamp:
    return pd.Timestamp.now(tz="UTC")


class Engine:
    def __init__(self, s: Settings, ai: TraderAI | None = None):
        self.s = s
        self.ai = ai or TraderAI(s)
        self.lock = threading.RLock()
        self.broker = PaperBroker(balance=s.starting_balance)
        self.risk = RiskManager(s)
        self.mode = s.mode
        self.proposals: dict[str, dict] = {}
        self.analyses: dict[str, dict] = {}
        self.events: deque = deque(maxlen=300)
        self.last_mark: dict[str, str] = {}
        self.last_signal_bar: dict[str, str] = {}
        self.last_scan = ""
        self.start_balance = s.starting_balance
        self.broker_info: dict = {"kind": "paper"}
        if s.broker in ("mt5", "metaapi"):
            if s.broker == "mt5":
                from . import mt5 as ext

                broker_cls = ext.MT5Broker
            else:
                from . import metaapi as ext

                broker_cls = ext.MetaApiBroker
            self._broker_cls = broker_cls
            self.broker_info = {"kind": s.broker, **ext.connect()}
            self.broker = broker_cls()
            self.start_balance = self.broker_info["balance"]
            if s.state_path.name == "state.json":
                s.state_path = s.state_path.with_name(f"state-{s.broker}.json")
            if s.data_source == "live":
                s.data_source = s.broker
        self.load()

    # --- state ------------------------------------------------------------
    def load(self) -> None:
        p = self.s.state_path
        if not p.exists():
            return
        d = json.loads(p.read_text())
        if self.s.broker in ("mt5", "metaapi"):
            self.broker = self._broker_cls(d["broker"])
            self.start_balance = d.get("start_balance", self.start_balance)
        else:
            self.broker = PaperBroker.from_dict(d["broker"])
        self.risk = RiskManager(self.s, RiskState(**d.get("risk", {})))
        self.mode = d.get("mode", self.mode)
        self.proposals = d.get("proposals", {})
        self.events.extend(d.get("events", []))
        self.last_mark = d.get("last_mark", {})
        self.last_signal_bar = d.get("last_signal_bar", {})
        if not self.s.telegram_chat_id:  # remembered after the first automatic lookup
            self.s.telegram_chat_id = d.get("telegram_chat_id", "")

    def save(self) -> None:
        with self.lock:
            d = {"broker": self.broker.to_dict(), "risk": self.risk.state.to_dict(), "mode": self.mode,
                 "proposals": self.proposals, "events": list(self.events), "last_mark": self.last_mark,
                 "last_signal_bar": self.last_signal_bar, "start_balance": self.start_balance,
                 "telegram_chat_id": self.s.telegram_chat_id}
        self.s.state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.s.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, default=str))
        tmp.replace(self.s.state_path)

    def event(self, kind: str, text: str, notify: bool = False) -> None:
        self.events.appendleft({"time": str(_now().floor("s")), "kind": kind, "text": text})
        log.info("[%s] %s", kind, text)
        if notify:
            telegram(self.s, f"Atlas · {text}")

    # --- loop -------------------------------------------------------------
    async def run_forever(self) -> None:
        while True:
            try:
                await asyncio.to_thread(self.scan_all)
            except Exception:  # keep the loop alive; the error is logged and shown in the panel
                log.exception("scan failed")
                self.event("error", "Skanerlashda kutilmagan xato — logni tekshiring")
            await asyncio.sleep(self.s.scan_interval_sec)

    def scan_all(self) -> None:
        for sym in self.s.symbols:
            try:
                self.scan_symbol(sym)
            except DataError as e:
                self.event("error", f"{sym}: ma'lumot olinmadi ({e})")
        with self.lock:
            self.risk.update(self.broker, _now().strftime("%Y-%m-%d"))
            self._expire_proposals()
            self.last_scan = str(_now().floor("s"))
        self.save()

    def scan_symbol(self, sym: str) -> Analysis:
        src = self.s.data_source
        h1_all = get_candles(sym, "1h", 500, src)
        h4 = drop_open_bar(get_candles(sym, "4h", 500, src), "4h")
        h1 = drop_open_bar(h1_all, "1h")
        from .strategy import analyze

        a = analyze(sym, h1, h4, self.s)
        with self.lock:
            self._mark_positions(sym, h1, float(h1_all.close.iloc[-1]))
            self.risk.update(self.broker, _now().strftime("%Y-%m-%d"))
            sig = a.signal
            new_signal = sig is not None and self.last_signal_bar.get(sym) != sig.bar_time
            if new_signal:
                self.last_signal_bar[sym] = sig.bar_time
        a_dict = a.to_dict()
        if new_signal:
            a_dict["review"] = self._handle_signal(a)
        else:
            prev = self.analyses.get(sym, {})
            if sig and prev.get("signal") and prev["signal"]["bar_time"] == sig.bar_time:
                a_dict["review"] = prev.get("review")
        with self.lock:
            self.analyses[sym] = a_dict
        return a

    def _mark_positions(self, sym: str, h1: pd.DataFrame, live_price: float) -> None:
        since = self.last_mark.get(sym)
        bars = h1 if since is None else h1[h1.index > pd.Timestamp(since)]
        if since is None:
            bars = bars.tail(1)
        for t, bar in bars.iterrows():
            for tr in self.broker.mark(sym, bar.high, bar.low, bar.close, str(t)):
                self.event("close", f"{tr.symbol} {tr.side} yopildi ({tr.reason}): {tr.pnl:+.2f} $ ({tr.r_multiple:+.2f}R)",
                           notify=True)
        if len(h1):
            self.last_mark[sym] = str(h1.index[-1])
        for p in self.broker.positions:
            if p.symbol == sym:
                p.last_price = live_price

    def _book(self) -> dict:
        recent = self.broker.trades[-10:]
        return {
            "equity": round(self.broker.equity(), 2),
            "open_positions": [{"symbol": p.symbol, "side": p.side, "entry": p.entry, "stop": p.stop,
                                "unrealized": round(p.unrealized(), 2)} for p in self.broker.positions],
            "last_trades_r": [t.r_multiple for t in recent],
            "risk_per_trade": self.s.risk_per_trade,
        }

    def _handle_signal(self, a: Analysis) -> dict | None:
        sig = a.signal
        label = f"{sig.symbol} {sig.side.upper()} ({sig.setup}, ball {sig.score})"
        with self.lock:  # don't spend an AI call on a trade the risk manager would refuse anyway
            qty, why = self.risk.size(self.broker, sig.symbol, sig.side, sig.entry, sig.stop)
        if qty <= 0:
            self.event("skip", f"{label}: xavf nazorati rad etdi — {why}")
            return None
        review = self.ai.review(a, self._book())
        review_d = review.model_dump() if review else None
        needs_human = False
        if review is None:
            if self.s.ai_enabled:
                self.event("ai", f"{label}: AI ishlamadi ({self.ai.last_error or 'nomaʼlum'}) — faqat qo'lda tasdiqlash")
            needs_human = True
        else:
            ok, why = apply_review(a, review, self.s)
            if not ok:
                self.event("skip", f"{label}: {why}. {review.thesis}")
                return review_d
            self.event("ai", f"{label}: AI tasdiqladi ({review.confidence}%). {review.thesis}")
        with self.lock:
            qty, why = self.risk.size(self.broker, sig.symbol, sig.side, sig.entry, sig.stop)
            if qty <= 0:
                self.event("skip", f"{label}: xavf nazorati rad etdi — {why}")
                return review_d
            if self.mode == "auto" and not needs_human:
                self._execute(sig, qty, review.thesis if review else "")
            else:
                pid = uuid.uuid4().hex[:8]
                self.proposals[pid] = {"id": pid, "signal": sig.to_dict(), "review": review_d, "qty": qty,
                                       "created": str(_now().floor("s"))}
                self.event("proposal", f"{label}: tasdiqlashingizni kutmoqda", notify=True)
        return review_d

    def _execute(self, sig: Signal, qty: float, thesis: str) -> None:
        pos = self.broker.open(sig.symbol, sig.side, qty, sig.entry, sig.stop, sig.take_profit, str(_now().floor("s")),
                               sig.setup, thesis)
        if pos is None:
            self.event("error", f"{sig.symbol}: pozitsiya ochilmadi — {getattr(self.broker, 'last_error', '')}", notify=True)
            return
        self.event("open", f"{pos.symbol} {pos.side.upper()} ochildi: {pos.qty} @ {pos.entry:.5g}, "
                           f"SL {pos.stop:.5g}, TP {pos.take_profit:.5g}" + (f"\nSabab: {thesis}" if thesis else ""), notify=True)

    def _expire_proposals(self) -> None:
        for pid, p in list(self.proposals.items()):
            if _now() - pd.Timestamp(p["created"]) > PROPOSAL_TTL:
                self.proposals.pop(pid)
                self.event("skip", f"{p['signal']['symbol']}: taklif muddati o'tdi")

    # --- manual actions (from the panel) ----------------------------------
    def approve(self, pid: str) -> tuple[bool, str]:
        with self.lock:
            p = self.proposals.pop(pid, None)
            if p is None:
                return False, "Taklif topilmadi"
            sig = Signal(**p["signal"])
            price = self._live_price(sig.symbol) or sig.entry
            sgn = 1 if sig.side == "long" else -1
            if sgn * (price - sig.stop) <= 0 or sgn * (sig.take_profit - price) <= 0:
                self.event("skip", f"{sig.symbol}: narx allaqachon stop yoki maqsaddan o'tib ketgan")
                return False, "Narx o'zgarib ketdi, taklif bekor qilindi"
            sig.entry = price
            qty, why = self.risk.size(self.broker, sig.symbol, sig.side, sig.entry, sig.stop)
            if qty <= 0:
                return False, why
            self._execute(sig, qty, (p.get("review") or {}).get("thesis", ""))
        self.save()
        return True, "ok"

    def reject(self, pid: str) -> None:
        with self.lock:
            p = self.proposals.pop(pid, None)
            if p:
                self.event("skip", f"{p['signal']['symbol']}: siz rad etdingiz")
        self.save()

    def close_position(self, pos_id: str) -> bool:
        with self.lock:
            pos = next((p for p in self.broker.positions if p.id == pos_id), None)
            if not pos:
                return False
            tr = self.broker.close(pos_id, pos.last_price, str(_now().floor("s")), "qo'lda")
            if tr is None:
                self.event("error", f"{pos.symbol}: yopilmadi — {getattr(self.broker, 'last_error', '')}")
                return False
            self.event("close", f"{tr.symbol} qo'lda yopildi: {tr.pnl:+.2f} $", notify=True)
        self.save()
        return True

    def kill(self) -> None:
        """Emergency stop: close everything and halt until resumed."""
        with self.lock:
            for p in list(self.broker.positions):
                self.broker.close(p.id, p.last_price, str(_now().floor("s")), "favqulodda to'xtatish")
            self.proposals.clear()
            self.risk.halt("Siz botni to'xtatdingiz")
            self.event("halt", "Bot to'xtatildi, barcha pozitsiyalar yopildi", notify=True)
        self.save()

    def resume(self) -> None:
        with self.lock:
            self.risk.resume()
            self.risk.state.peak_equity = self.broker.equity()
            self.event("halt", "Bot qayta yoqildi")
        self.save()

    def set_mode(self, mode: str) -> None:
        if mode not in ("approve", "auto"):
            raise ValueError(mode)
        with self.lock:
            self.mode = mode
            self.event("mode", "Rejim: " + ("to'liq avtomatik" if mode == "auto" else "AI taklif qiladi, siz tasdiqlaysiz"))
        self.save()

    def reset(self) -> None:
        with self.lock:
            if self.s.broker != "paper":  # the broker account itself can't be reset from here
                self.risk = RiskManager(self.s)
                self.broker.trades.clear()
                self.start_balance = self.broker.balance
                self.event("mode", "Atlas tarixi tozalandi (MT5 hisobi o'zgarmadi)")
                self.save()
                return
            self.broker = PaperBroker(balance=self.s.starting_balance)
            self.risk = RiskManager(self.s)
            self.proposals.clear()
            self.event("mode", f"Demo hisob qayta boshlandi: {self.s.starting_balance:,.0f} $")
        self.save()

    def _live_price(self, sym: str) -> float | None:
        a = self.analyses.get(sym)
        return a["price"] if a else None

    def snapshot(self) -> dict:
        with self.lock:
            b = self.broker
            trades = b.trades
            wins = [t for t in trades if t.pnl > 0]
            return {
                "mode": self.mode,
                "data_source": self.s.data_source,
                "broker": self.broker_info,
                "ai": {"enabled": self.s.ai_enabled, "model": self.s.ai_model, "last_error": self.ai.last_error},
                "account": {
                    "start": self.start_balance, "balance": round(b.balance, 2), "equity": round(b.equity(), 2),
                    "open_risk": round(b.open_risk(), 2), "fees": round(b.fees_paid, 2),
                    "trades": len(trades), "win_rate": round(len(wins) / len(trades), 3) if trades else None,
                    "net_pnl": round(sum(t.pnl for t in trades), 2),
                },
                "risk": {**self.risk.state.to_dict(), "limits": {
                    "risk_per_trade": self.s.risk_per_trade, "max_total_risk": self.s.max_total_risk,
                    "max_daily_loss": self.s.max_daily_loss, "max_drawdown": self.s.max_drawdown,
                    "max_open_positions": self.s.max_open_positions}},
                "positions": [{**asdict(p), "unrealized": round(p.unrealized(), 2)} for p in b.positions],
                "proposals": list(self.proposals.values()),
                "trades": [asdict(t) for t in reversed(trades[-100:])],
                "analyses": self.analyses,
                "events": list(self.events)[:100],
                "last_scan": self.last_scan,
                "symbols": self.s.symbols,
            }
