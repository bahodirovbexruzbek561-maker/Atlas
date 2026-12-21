"""Atlas settings. Every value can be overridden with an environment variable
(see .env.example). Defaults are deliberately conservative."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

try:  # optional: load .env if python-dotenv is installed
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover
    pass


def _env(name: str, default, cast=str):
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    if cast is bool:
        return raw.strip().lower() in {"1", "true", "yes", "on"}
    if cast is list:
        return [s.strip() for s in raw.split(",") if s.strip()]
    return cast(raw)


# Symbol -> market. Crypto prices come from Binance public data (no key needed),
# forex and gold from Yahoo Finance. All trading is simulated (paper).
DEFAULT_SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "EURUSD", "GBPUSD", "USDJPY", "XAUUSD"]


@dataclass
class Settings:
    symbols: list[str] = field(default_factory=lambda: _env("ATLAS_SYMBOLS", DEFAULT_SYMBOLS, list))
    data_source: str = _env("ATLAS_DATA", "live")  # live | synthetic | mt5
    # paper = Atlas's own simulated account; mt5 = a MetaTrader 5 DEMO account (Windows only)
    broker: str = _env("ATLAS_BROKER", "paper")
    entry_tf: str = "1h"
    trend_tf: str = "4h"
    scan_interval_sec: int = _env("ATLAS_SCAN_INTERVAL", 300, int)

    # Account
    starting_balance: float = _env("ATLAS_START_BALANCE", 10_000.0, float)
    # approve = AI proposes, you confirm in the panel; auto = bot executes itself
    mode: str = _env("ATLAS_MODE", "approve")

    # Risk (fractions of equity)
    risk_per_trade: float = _env("ATLAS_RISK_PER_TRADE", 0.01, float)
    max_total_risk: float = _env("ATLAS_MAX_TOTAL_RISK", 0.03, float)
    max_daily_loss: float = _env("ATLAS_MAX_DAILY_LOSS", 0.03, float)
    max_drawdown: float = _env("ATLAS_MAX_DRAWDOWN", 0.10, float)
    max_open_positions: int = _env("ATLAS_MAX_POSITIONS", 3, int)
    max_leverage: float = _env("ATLAS_MAX_LEVERAGE", 5.0, float)
    min_reward_risk: float = _env("ATLAS_MIN_RR", 1.8, float)
    min_signal_score: int = _env("ATLAS_MIN_SCORE", 60, int)

    # AI
    ai_enabled: bool = _env("ATLAS_AI", True, bool)
    ai_model: str = _env("ATLAS_AI_MODEL", "claude-opus-5-5")
    ai_effort: str = _env("ATLAS_AI_EFFORT", "high")
    ai_min_confidence: int = _env("ATLAS_AI_MIN_CONFIDENCE", 65, int)

    # Notifications
    telegram_token: str = _env("TELEGRAM_BOT_TOKEN", "")
    telegram_chat_id: str = _env("TELEGRAM_CHAT_ID", "")

    state_path: Path = Path(_env("ATLAS_STATE", "data/state.json"))


def market_of(symbol: str) -> str:
    return "crypto" if symbol.endswith("USDT") else "forex"


# Simulated trading costs per side, as a fraction of price.
COSTS = {
    "crypto": {"fee": 0.0004, "slippage": 0.0002},
    "forex": {"fee": 0.0, "slippage": 0.00008},  # ~0.8 pip on EURUSD as spread proxy
}


def quote_to_usd(symbol: str, price: float) -> float:
    """USD value of a 1.0 price move per unit. USDJPY, USDCHF, USDCAD are quoted in the
    other currency, so their P&L must be divided by the price to get dollars."""
    if market_of(symbol) == "forex" and symbol.startswith("USD") and price:
        return 1.0 / price
    return 1.0
