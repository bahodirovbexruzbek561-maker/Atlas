"""Web panel + JSON API. Run with: python -m atlas run"""
from __future__ import annotations

import asyncio
import contextlib
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from .backtest import run_backtest
from .config import Settings
from .data import DataError, get_candles
from .engine import Engine

STATIC = Path(__file__).parent / "static"


class ModeIn(BaseModel):
    mode: str


def create_app(s: Settings | None = None, engine: Engine | None = None, start_loop: bool = True) -> FastAPI:
    s = s or Settings()
    eng = engine or Engine(s)

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        task = asyncio.create_task(eng.run_forever()) if start_loop else None
        yield
        if task:
            task.cancel()
        eng.save()

    app = FastAPI(title="Atlas demo trading", lifespan=lifespan)
    app.state.engine = eng

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/api/state")
    def state():
        return eng.snapshot()

    @app.get("/api/candles/{symbol}")
    def candles(symbol: str, tf: str = "1h", limit: int = 200):
        if symbol not in s.symbols or tf not in ("1h", "4h"):
            raise HTTPException(404, "unknown symbol or timeframe")
        try:
            df = get_candles(symbol, tf, min(limit, 1000), s.data_source)
        except DataError as e:
            raise HTTPException(502, str(e))
        return [{"time": int(t.timestamp()), "open": r.open, "high": r.high, "low": r.low, "close": r.close}
                for t, r in df.iterrows()]

    @app.post("/api/scan")
    async def scan():
        await asyncio.to_thread(eng.scan_all)
        return {"ok": True}

    @app.post("/api/proposals/{pid}/approve")
    def approve(pid: str):
        ok, msg = eng.approve(pid)
        if not ok:
            raise HTTPException(409, msg)
        return {"ok": True}

    @app.post("/api/proposals/{pid}/reject")
    def reject(pid: str):
        eng.reject(pid)
        return {"ok": True}

    @app.post("/api/positions/{pos_id}/close")
    def close(pos_id: str):
        if not eng.close_position(pos_id):
            raise HTTPException(404, "position not found")
        return {"ok": True}

    @app.post("/api/kill")
    def kill():
        eng.kill()
        return {"ok": True}

    @app.post("/api/resume")
    def resume():
        eng.resume()
        return {"ok": True}

    @app.post("/api/mode")
    def mode(body: ModeIn):
        try:
            eng.set_mode(body.mode)
        except ValueError:
            raise HTTPException(400, "mode must be approve or auto")
        return {"ok": True}

    @app.post("/api/reset")
    def reset():
        eng.reset()
        return {"ok": True}

    @app.post("/api/backtest/{symbol}")
    async def backtest(symbol: str, bars: int = 3000):
        if symbol not in s.symbols:
            raise HTTPException(404, "unknown symbol")
        try:
            res = await asyncio.to_thread(run_backtest, symbol, s, min(bars, 8000))
        except DataError as e:
            raise HTTPException(502, str(e))
        return {**res.summary(), "equity_curve": res.equity_curve, "trade_log": res.trade_log[-50:]}

    return app
