"""Claude as the senior trader who reviews every setup before it is taken.

The strategy finds candidates; Claude reads the full context (both timeframes,
levels, open book, recent results) and approves, tightens, or rejects — with a
written thesis in Uzbek. The risk manager still checks whatever Claude returns.
"""
from __future__ import annotations

import json
import logging
from typing import Literal, Optional

from pydantic import BaseModel, Field

from .config import Settings
from .strategy import Analysis

log = logging.getLogger("atlas.ai")

SYSTEM_PROMPT = """You are the head trader of a small proprietary desk reviewing trade ideas for a \
paper-trading (demo) account in crypto and forex. You have 20 years of experience and you survived \
because you protect capital first.

How you think:
- Top-down: the 4h regime sets direction; the 1h chart is only for timing. A setup against the 4h \
trend needs exceptional evidence.
- Location matters more than indicators: is price entering near support (for longs) or resistance \
(for shorts), or in the middle of nowhere? Is the target blocked by a nearby level?
- Read momentum honestly: RSI, MACD histogram and ADX either confirm the move or they don't. \
Overextended price (far from EMA20 in ATR terms, RSI > 75 or < 25) is a late entry.
- Stops belong where the trade idea is proven wrong (beyond structure), not at an arbitrary distance. \
You may tighten a target or move a stop to a better structural level, but never widen risk beyond \
the proposed stop.
- Consider the book: correlated positions (e.g. BTC and ETH, or EURUSD and GBPUSD in the same USD \
direction) add hidden risk. A losing streak calls for more selectivity, not revenge.
- Most ideas should be rejected. Approve only when the edge is clear. "No trade" is a position.

You never see news here, so say so if an event risk could matter (e.g. major data releases), and \
lower confidence accordingly.

Write the thesis, risks and invalidation in Uzbek (Latin script), short and concrete, the way a \
trader writes a journal entry. Prices must be plain numbers."""


class TradeReview(BaseModel):
    decision: Literal["approve", "reject"]
    confidence: int = Field(description="0-100: how confident you are the trade has positive expectancy")
    stop: Optional[float] = Field(default=None, description="Adjusted stop, or null to keep the proposed one")
    take_profit: Optional[float] = Field(default=None, description="Adjusted target, or null to keep the proposed one")
    thesis: str = Field(description="Uzbek: why this trade, in 2-4 sentences")
    risks: list[str] = Field(description="Uzbek: the main things that could go wrong")
    invalidation: str = Field(description="Uzbek: what price action proves the idea wrong")


def _context(a: Analysis, book: dict) -> str:
    sig = a.signal
    payload = {
        "symbol": a.symbol,
        "time_utc": a.time,
        "price": a.price,
        "regime_4h": a.regime,
        "indicators": a.indicators,
        "swing_levels_1h": {k: [round(v, 6) for v in vals[-6:]] for k, vals in a.levels.items()},
        "proposed_trade": sig.to_dict() if sig else None,
        "book": book,
    }
    return ("Review this trade idea and decide.\n\n<context>\n" + json.dumps(payload, indent=1, default=str)
            + "\n</context>")


class TraderAI:
    def __init__(self, s: Settings, client=None):
        self.s = s
        self._client = client
        self.last_error = ""

    @property
    def client(self):
        if self._client is None:
            import anthropic

            self._client = anthropic.Anthropic()
        return self._client

    def review(self, a: Analysis, book: dict) -> TradeReview | None:
        """Return Claude's review, or None if the AI is unavailable (the caller then falls back
        to manual approval)."""
        if not self.s.ai_enabled or a.signal is None:
            return None
        import anthropic

        try:
            resp = self.client.beta.messages.parse(
                model=self.s.ai_model,
                max_tokens=16000,
                system=SYSTEM_PROMPT,
                messages=[{"role": "user", "content": _context(a, book)}],
                output_config={"effort": self.s.ai_effort},
                output_format=TradeReview,
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
        except anthropic.AuthenticationError as e:
            self.last_error = "Anthropic API kaliti topilmadi yoki noto'g'ri"
            log.warning("AI auth error: %s", e)
            return None
        except anthropic.RateLimitError as e:
            self.last_error = "AI so'rov limiti — keyinroq"
            log.warning("AI rate limit: %s", e)
            return None
        except anthropic.APIStatusError as e:
            self.last_error = f"AI xatosi {e.status_code}"
            log.warning("AI status error: %s", e)
            return None
        except anthropic.APIConnectionError as e:
            self.last_error = "AI bilan aloqa yo'q"
            log.warning("AI connection error: %s", e)
            return None
        if resp.stop_reason == "refusal" or resp.parsed_output is None:
            self.last_error = "AI javob bermadi"
            return None
        self.last_error = ""
        return resp.parsed_output


def apply_review(a: Analysis, review: TradeReview, s: Settings) -> tuple[bool, str]:
    """Merge Claude's adjustments into the signal, refusing any that add risk or break the R:R floor."""
    sig = a.signal
    if review.decision != "approve":
        return False, "AI rad etdi"
    if review.confidence < s.ai_min_confidence:
        return False, f"AI ishonchi past ({review.confidence} < {s.ai_min_confidence})"
    sgn = 1 if sig.side == "long" else -1
    if review.stop is not None and sgn * (sig.entry - review.stop) > 0 and sgn * (review.stop - sig.stop) >= 0:
        sig.stop = round(review.stop, 6)  # tighter (or equal) stop only, still on the right side
    if review.take_profit is not None and sgn * (review.take_profit - sig.entry) > 0:
        sig.take_profit = round(review.take_profit, 6)
    risk = abs(sig.entry - sig.stop)
    sig.rr = round(sgn * (sig.take_profit - sig.entry) / risk, 2) if risk else 0.0
    floor = 1.5 if sig.setup == "reversion" else s.min_reward_risk
    if sig.rr < floor:
        return False, f"AI tuzatishidan keyin foyda/xavf juda past (1:{sig.rr})"
    return True, "ok"
