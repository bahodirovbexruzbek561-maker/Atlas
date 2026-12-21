"""Command line:
    python -m atlas run                 # web panel on http://127.0.0.1:8000
    python -m atlas scan                # one analysis pass, printed
    python -m atlas backtest BTCUSDT    # historical test of the strategy
"""
from __future__ import annotations

import argparse
import json
import logging

from .config import Settings


def main() -> None:
    p = argparse.ArgumentParser(prog="atlas")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--host", default="127.0.0.1")
    r.add_argument("--port", type=int, default=8000)
    sub.add_parser("scan")
    o = sub.add_parser("once", help="bitta to'liq sikl (bulutda har soatda ishlatish uchun)")
    o.add_argument("--report-hour", type=int, default=16, help="kunlik hisobot soati, UTC (16 = Toshkent 21:00)")
    sub.add_parser("check", help="broker ulanishini tekshirish (ATLAS_BROKER bo'yicha)")
    b = sub.add_parser("backtest")
    b.add_argument("symbol")
    b.add_argument("--bars", type=int, default=3000)
    c = sub.add_parser("mt5-check", help="MT5 demo ulanishini tekshirish")
    c.add_argument("--test-order", action="store_true", help="minimal lot bilan ochib-yopib ko'rish")
    args = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    s = Settings()

    if args.cmd == "run":
        import uvicorn

        from .server import create_app

        uvicorn.run(create_app(s), host=args.host, port=args.port)
    elif args.cmd == "scan":
        from .engine import Engine

        eng = Engine(s)
        eng.scan_all()
        for sym, a in eng.analyses.items():
            sig = a["signal"]
            line = f"{sym:8} {a['price']:>12.5g}  {a['regime']:9}"
            if sig:
                line += f"  {sig['side'].upper()} {sig['setup']} ball={sig['score']} RR=1:{sig['rr']}"
            print(line)
        for e in list(eng.events)[:10]:
            print(" ·", e["text"])
    elif args.cmd == "once":
        run_once(s, args.report_hour)
        if s.broker == "metaapi":  # the SDK keeps sockets open; state is saved, so exit hard
            import os
            import sys

            sys.stdout.flush()
            os._exit(0)
    elif args.cmd == "check":
        broker_check(s)
    elif args.cmd == "mt5-check":
        mt5_check(s, args.test_order)
    elif args.cmd == "backtest":
        from .backtest import run_backtest

        res = run_backtest(args.symbol, s, args.bars)
        print(json.dumps(res.summary(), indent=2))


def mt5_check(s: Settings, test_order: bool) -> None:
    """Step-by-step connection test, printed in Uzbek."""
    import time

    from . import mt5

    info = mt5.connect()
    print(f"[OK] Ulandi: {info['server']} #{info['login']} · balans {info['balance']} {info['currency']} · 1:{info['leverage']} · DEMO")
    broker = mt5.MT5Broker()
    for sym in s.symbols:
        name = mt5.resolve(sym)
        if name is None:
            print(f"[--] {sym}: brokerda yo'q (tahlil ochiq manbadan, savdo qilinmaydi)")
            continue
        df = mt5.candles(sym, "1h", 300)
        vpu = broker.value_per_unit(sym, float(df.close.iloc[-1])) if df is not None else 0
        last = f"{df.close.iloc[-1]:.5g} ({df.index[-1]:%Y-%m-%d %H:%M} UTC)" if df is not None else "sham yo'q"
        print(f"[OK] {sym} -> {name}: {len(df) if df is not None else 0} sham, oxirgi narx {last}, 1 birlik qiymati {vpu:.6g} $")
    if test_order:
        sym = "EURUSD"
        m = mt5.module()
        name = mt5.resolve(sym)
        info_s = m.symbol_info(name)
        tick = m.symbol_info_tick(name)
        qty = float(info_s.volume_min) * float(info_s.trade_contract_size)
        stop, tp = tick.ask - 0.0050, tick.ask + 0.0100
        pos = broker.open(sym, "long", qty, tick.ask, stop, tp, "test", "test", "ulanish testi")
        if pos is None:
            print(f"[XATO] Test buyurtma: {broker.last_error}")
            return
        print(f"[OK] Test pozitsiya ochildi: #{pos.id} {name} {info_s.volume_min} lot @ {pos.entry}, SL {pos.stop}, TP {pos.take_profit}")
        time.sleep(2)
        t = broker.close(pos.id, 0, "test", "test")
        print(f"[OK] Test pozitsiya yopildi: natija {t.pnl if t else '?'} $" if t else f"[XATO] Yopilmadi: {broker.last_error}")


def run_once(s: Settings, report_hour: int) -> None:
    import pandas as pd

    from .engine import Engine
    from .notify import telegram

    eng = Engine(s)
    first_run = not eng.events
    eng.scan_all()
    eng.save()
    snap = eng.snapshot()
    a = snap["account"]
    if first_run:
        b = snap["broker"]
        telegram(s, f"Atlas ishga tushdi. Hisob: {b.get('server', 'ichki demo')} #{b.get('login', '')}, "
                    f"balans {a['balance']:.2f}. Rejim: {snap['mode']}. Har soatda bozorni tekshiraman.")
    now = pd.Timestamp.now(tz="UTC")
    if now.hour == report_hour:
        today = [t for t in snap["trades"] if t["closed_at"][:10] == now.strftime("%Y-%m-%d")]
        lines = [f"Kunlik hisobot · {now:%d.%m.%Y}",
                 f"Kapital: {a['equity']:.2f} (boshlang'ich {a['start']:.2f}, natija {a['equity'] - a['start']:+.2f})",
                 f"Bugun yopilgan savdolar: {len(today)}, natija {sum(t['pnl'] for t in today):+.2f}",
                 f"Ochiq pozitsiyalar: {len(snap['positions'])}"]
        lines += [f" · {p['symbol']} {p['side']} {p['unrealized']:+.2f}" for p in snap["positions"]]
        if snap["risk"]["halted"]:
            lines.append("To'xtatilgan: " + snap["risk"]["halt_reason"])
        lines.append("Bozor holati: " + ", ".join(f"{k} {v['regime']}" for k, v in snap["analyses"].items()))
        telegram(s, "\n".join(lines))
    print(f"equity={a['equity']} positions={len(snap['positions'])} trades={a['trades']}")
    for e in snap["events"][:10]:
        print(" ·", e["time"], e["text"])


def broker_check(s: Settings) -> None:
    from .engine import Engine
    from .notify import telegram

    eng = Engine(s)
    b = eng.broker_info
    print(f"[OK] Broker: {b}")
    for sym in s.symbols:
        try:
            a = eng.scan_symbol(sym)
            vpu = eng.broker.value_per_unit(sym, a.price)
            print(f"[{'OK' if vpu else '--'}] {sym}: narx {a.price:.6g}, trend {a.regime}, "
                  + ("savdo mumkin" if vpu else "brokerda savdo qilinmaydi (faqat tahlil)"))
        except Exception as e:
            print(f"[XATO] {sym}: {e}")
    telegram(s, f"Atlas: ulanish tekshiruvi muvaffaqiyatli. Hisob #{b.get('login', '')}, balans {b.get('balance')}.")
    print("[OK] Telegramga sinov xabari yuborildi (agar sozlangan bo'lsa)")


if __name__ == "__main__":
    main()
