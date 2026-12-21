"""Rule-based setups a disciplined discretionary trader uses, scored by confluence.

Process (top-down, like a professional):
1. 4h chart decides the regime: uptrend, downtrend or range. Never fight it.
2. 1h chart looks for one of three setups:
   - trend pullback: price returns to EMA20 in a trend and momentum turns back
   - breakout: close above/below a 20-bar range on rising volume and ADX
   - range mean-reversion: failed move outside the Bollinger band when ADX is low
3. Stop goes behind market structure (recent swing) with an ATR buffer.
   Target is a multiple of risk, capped at the next opposing swing level.
   If the reward:risk that remains is poor, the trade is skipped.
4. Each confluence factor adds to a 0-100 score; low scores are skipped.
Signals are computed on closed candles only.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

import pandas as pd

from .config import Settings
from .indicators import enrich, swing_levels


@dataclass
class Signal:
    symbol: str
    side: str  # long | short
    setup: str
    entry: float
    stop: float
    take_profit: float
    score: int
    rr: float
    reasons: list[str]
    bar_time: str

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Analysis:
    symbol: str
    time: str
    price: float
    regime: str  # uptrend | downtrend | range
    indicators: dict
    levels: dict
    notes: list[str] = field(default_factory=list)
    signal: Signal | None = None

    def to_dict(self) -> dict:
        d = asdict(self)
        d["signal"] = self.signal.to_dict() if self.signal else None
        return d


SETUP_NAMES = {"pullback": "Trend pullback", "breakout": "Breakout", "reversion": "Range reversion"}


def regime_of(h4: pd.DataFrame) -> str:
    r = h4.iloc[-1]
    slope = h4["ema50"].iloc[-1] - h4["ema50"].iloc[-6]
    if r.close > r.ema200 and r.ema50 > r.ema200 and slope > 0:
        return "uptrend"
    if r.close < r.ema200 and r.ema50 < r.ema200 and slope < 0:
        return "downtrend"
    return "range"


def _snapshot(h: pd.DataFrame) -> dict:
    r = h.iloc[-1]
    keys = ["close", "ema20", "ema50", "ema200", "rsi", "macd", "signal", "hist", "adx", "plus_di", "minus_di",
            "atr", "bb_up", "bb_mid", "bb_low", "volume", "vol_avg", "don_high", "don_low"]
    return {k: (round(float(r[k]), 6) if pd.notna(r[k]) else None) for k in keys}


def analyze(symbol: str, h1_raw: pd.DataFrame, h4_raw: pd.DataFrame, s: Settings) -> Analysis:
    return analyze_enriched(symbol, enrich(h1_raw), enrich(h4_raw), s)


def analyze_enriched(symbol: str, h: pd.DataFrame, h4: pd.DataFrame, s: Settings) -> Analysis:
    """Same as analyze(), on frames that already carry indicators (used by the backtester)."""
    regime = regime_of(h4)
    levels = swing_levels(h)
    last = h.iloc[-1]
    a = Analysis(symbol=symbol, time=str(h.index[-1]), price=float(last.close), regime=regime,
                 indicators={"1h": _snapshot(h), "4h": _snapshot(h4)}, levels=levels)
    a.notes.append({"uptrend": "4 soatlik grafik: ko'tarilish trendi", "downtrend": "4 soatlik grafik: tushish trendi",
                    "range": "4 soatlik grafik: aniq trend yo'q (diapazon)"}[regime])
    if len(h) < 210 or len(h4) < 210:
        a.notes.append("Ma'lumot yetarli emas (EMA200 uchun kamida 210 sham kerak)")
        return a
    for side in ("long", "short"):
        sig = _find_setup(symbol, side, h, regime, levels, s)
        if sig and (a.signal is None or sig.score > a.signal.score):
            a.signal = sig
    if a.signal is None:
        a.notes.append("Hozir sifatli kirish nuqtasi yo'q — kutish ham pozitsiya")
    return a


def _find_setup(symbol: str, side: str, h: pd.DataFrame, regime: str, levels: dict, s: Settings) -> Signal | None:
    long = side == "long"
    sgn = 1 if long else -1
    r, p = h.iloc[-1], h.iloc[-2]
    atr = float(r.atr)
    if not atr or atr <= 0:
        return None
    trend_ok = regime == ("uptrend" if long else "downtrend")
    adx_rising = r.adx > h["adx"].iloc[-4]
    reasons: list[str] = []
    setup = None

    recent = h.tail(3)
    touched = (recent.low.min() <= r.ema20 * 1.002) if long else (recent.high.max() >= r.ema20 * 0.998)
    if (trend_ok and touched and sgn * (r.close - r.ema20) > 0 and sgn * (r.close - r.ema50) > 0
            and (40 <= r.rsi <= 60) and sgn * (r.rsi - p.rsi) > 0 and sgn * (r["hist"] - p["hist"]) > 0):
        setup, base = "pullback", 45
        reasons.append("Trend yo'nalishida EMA20 ga qaytish (pullback) va momentum qayta tiklandi")
    elif (regime != ("downtrend" if long else "uptrend") and pd.notna(r.don_high)
          and sgn * (r.close - (r.don_high if long else r.don_low)) > 0
          and r.volume > 1.5 * r.vol_avg and r.adx > 20 and adx_rising
          and (r.rsi < 75 if long else r.rsi > 25)):
        setup, base = "breakout", 40
        reasons.append(f"20 shamlik diapazondan {'yuqoriga' if long else 'pastga'} yorib chiqish, hajm o'rtachadan 1.5x ko'p")
    elif (regime == "range" and r.adx < 20
          and sgn * (p.close - (p.bb_low if long else p.bb_up)) < 0 and sgn * (r.close - (r.bb_low if long else r.bb_up)) > 0
          and (p.rsi < 32 if long else p.rsi > 68)):
        setup, base = "reversion", 35
        reasons.append("Diapazonda Bollinger chegarasidan soxta chiqish va ichkariga qaytish")
    if setup is None:
        return None

    # Stop behind structure, with ATR buffer, never wider than 3 ATR
    entry = float(r.close)
    window = h.tail(10)
    if long:
        structure = float(window.low.min()) - 0.2 * atr
        stop = max(min(structure, entry - 1.5 * atr), entry - 3 * atr)
    else:
        structure = float(window.high.max()) + 0.2 * atr
        stop = min(max(structure, entry + 1.5 * atr), entry + 3 * atr)
    risk = abs(entry - stop)

    # Target: 2.5R, capped by the next opposing swing level; mean reversion targets the mid band
    if setup == "reversion":
        tp = float(r.bb_mid)
        min_rr = 1.5
    else:
        tp = entry + sgn * 2.5 * risk
        opposing = [lv for lv in (levels["resistance"] if long else levels["support"])
                    if sgn * (lv - entry) > 0.5 * risk]
        if opposing:
            nearest = min(opposing, key=lambda lv: abs(lv - entry))
            if sgn * (nearest - tp) < 0:
                tp = nearest - sgn * 0.1 * atr
                reasons.append("Maqsad yaqindagi qarshilik/qo'llab-quvvatlash darajasidan oldinga qo'yildi")
        min_rr = s.min_reward_risk
    rr = sgn * (tp - entry) / risk
    if rr < min_rr:
        return None

    score = base
    if trend_ok:
        score += 15
        reasons.append("4 soatlik trend bilan bir yo'nalishda")
    elif setup == "reversion":
        score += 10
    if setup != "reversion" and r.adx > 25:
        score += 10
        reasons.append(f"Trend kuchli (ADX {r.adx:.0f})")
    if setup == "reversion" and r.adx < 18:
        score += 10
        reasons.append(f"Bozor tinch (ADX {r.adx:.0f}) — qaytish ehtimoli yuqori")
    if r.volume > r.vol_avg:
        score += 10
        reasons.append("Hajm o'rtachadan yuqori")
    if sgn * r["hist"] > 0:
        score += 10
        reasons.append("MACD gistogrammasi yo'nalishni tasdiqlaydi")
    if rr >= 2.5:
        score += 10
    if (r.rsi < 65) if long else (r.rsi > 35):
        score += 5
    score = min(100, int(score))
    if score < s.min_signal_score:
        return None
    reasons.append(f"Foyda/xavf nisbati 1:{rr:.1f}")
    return Signal(symbol=symbol, side=side, setup=setup, entry=round(entry, 6), stop=round(stop, 6),
                  take_profit=round(tp, 6), score=score, rr=round(rr, 2), reasons=reasons, bar_time=str(h.index[-1]))
