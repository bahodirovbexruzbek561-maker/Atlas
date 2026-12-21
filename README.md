# Atlas — AI boshqaradigan demo treyding platformasi

Atlas kripto (BTC, ETH, SOL) va forex (EURUSD, GBPUSD, USDJPY, oltin) bozorlarini
kuzatadi, professional treyder kabi tahlil qiladi va **demo hisobda** savdo qiladi.
Haqiqiy pul ishlatilmaydi, birja kalitlari so'ralmaydi, haqiqiy buyurtma yuborilmaydi.

## Qanday ishlaydi

```
Narx ma'lumoti ─► Texnik tahlil ─► Setup topish ─► Xavf nazorati ─► Claude ko'rib chiqadi ─► Xavf nazorati ─► Demo savdo
 (Binance,         (EMA, RSI,       (3 xil setup,    (limit to'lsa       (tasdiqlaydi yoki          (yakuniy so'z)    (stop-loss,
  Yahoo)            MACD, ADX,       0–100 ball)      AI chaqirilmaydi)   rad etadi, sabab yozadi)                     take-profit)
                    ATR, Bollinger)
```

1. **Yuqoridan pastga tahlil.** 4 soatlik grafik yo'nalishni belgilaydi (ko'tarilish,
   tushish yoki diapazon). Bot trendga qarshi savdo qilmaydi.
2. **Uch xil setup** 1 soatlik grafikda:
   - *Trend pullback*: trendda narx EMA20 ga qaytadi, momentum qayta tiklanadi.
   - *Breakout*: 20 shamlik diapazondan yuqori hajm va o'sayotgan ADX bilan chiqish.
   - *Range reversion*: trend yo'q paytda Bollinger chegarasidan soxta chiqish.
3. **Stop-loss** bozor strukturasi ortiga (oxirgi swing) qo'yiladi, ATR bilan
   cheklanadi. **Maqsad** 2.5R, lekin yaqin qarshilik darajasidan oldin. Foyda/xavf
   1:1.8 dan past bo'lsa savdo qilinmaydi.
4. **Ball (0–100)**: trend bilan moslik, ADX, hajm, MACD, R:R. 60 dan past: o'tkazib yuboriladi.
5. **Claude (AI)** har bir setupni tajribali bosh treyder sifatida ko'rib chiqadi: ikki
   taymfreym, darajalar, ochiq pozitsiyalar, oxirgi natijalar. Ko'p g'oyalarni rad etadi,
   stopni faqat **yaqinroq** qilishi mumkin (hech qachon kengaytira olmaydi), va o'zbek
   tilida sabab, xavflar va "g'oya qachon bekor bo'ladi" ni yozadi.
6. **Xavf nazorati** hammasidan ustun, AI ham uni chetlab o'ta olmaydi:
   - har savdoda hisobning **1%** xavfi, jami ochiq xavf **3%** dan oshmaydi
   - kunlik zarar **3%** ga yetsa, bot ertangacha to'xtaydi
   - umumiy pasayish **10%** ga yetsa, siz qayta yoqmaguncha to'xtaydi
   - bir vaqtda ko'pi bilan 3 ta pozitsiya, bitta instrumentda bittadan
   - kriptoda bir yo'nalishda 2 tadan ortiq emas (BTC va ETH birga harakatlanadi)
   - 1R foydaga chiqqach stop kirish narxiga (breakeven) ko'chiriladi
7. **Ikki rejim**: `approve` (standart): AI taklif beradi, siz panelda tasdiqlaysiz.
   `auto`: bot o'zi ochadi. AI ishlamasa, bot har doim sizdan tasdiq so'raydi.

## O'rnatish (Windows, Mac yoki Linux)

Python 3.11+ kerak.

```bash
cd atlas
python -m venv .venv
# Windows: .venv\Scripts\activate     Mac/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # Windows: copy .env.example .env
```

`.env` faylida `ANTHROPIC_API_KEY` ni to'ldiring (kalit: https://console.anthropic.com).
Kalitsiz ham ishlaydi, faqat AI tahlilsiz.

## Ishga tushirish

```bash
python -m atlas run            # panel: http://127.0.0.1:8000
python -m atlas scan           # bir marta tahlil, natijani terminalda ko'rsatadi
python -m atlas backtest BTCUSDT --bars 5000   # strategiyani o'tmishda sinash
pytest -q                      # testlar (internet kerak emas)
```

Panelda: balans va natija, har bir instrument uchun grafik va AI xulosasi, tasdiqlash
kutayotgan takliflar, ochiq pozitsiyalar (qo'lda yopish), savdolar tarixi, jurnal,
backtest, rejim almashtirish va **STOP** tugmasi (hamma pozitsiyani yopib botni to'xtatadi).

Telegram xabarnomalari uchun `.env` ga `TELEGRAM_BOT_TOKEN` (@BotFather dan) va
`TELEGRAM_CHAT_ID` yozing.

## Kompyutersiz: bulutda har soatda (GitHub Actions + MetaApi)

Atlas GitHub serverlarida har soatda bir marta ishga tushadi (`.github/workflows/atlas.yml`).
U bozorni tahlil qiladi, Claude ko'rib chiqadi va MetaApi orqali MT5 demo hisobingizda
savdo ochadi. Natijani telefondagi MT5 ilovasida va Telegramda ko'rasiz. Stop-loss va
take-profit broker serverida turadi, shuning uchun ishga tushishlar orasida ham ishlaydi.
Har kuni 21:00 da (Toshkent vaqti) Telegramga kunlik hisobot keladi.

Kerakli sirlar (GitHub → repozitoriy → Settings → Secrets and variables → Actions):

| Nomi | Qayerdan |
|---|---|
| `METAAPI_TOKEN` | app.metaapi.cloud → API access |
| `MT5_LOGIN` | MT5 hisob raqamingiz (MetaApi'da qo'shilgan hisob shu bo'yicha topiladi) |
| `ANTHROPIC_API_KEY` | console.anthropic.com |
| `TELEGRAM_BOT_TOKEN` | @BotFather |
| `TELEGRAM_CHAT_ID` | ixtiyoriy: bo'sh qolsa, botga yozgan xabaringizdan avtomatik topiladi |

Qo'lda ishga tushirish: GitHub → Actions → "Atlas hourly" → Run workflow.
To'xtatish: o'sha sahifada "..." → Disable workflow. Holat `data/state-metaapi.json` faylida saqlanadi.

Lokal tekshiruv: `ATLAS_BROKER=metaapi python -m atlas check`.

## MetaTrader 5 demo hisobga ulash (Alpari va boshqalar)

Faqat Windows'da ishlaydi, chunki MetaTrader5 Python paketi MT5 terminalining o'ziga ulanadi.

1. Brokeringizning MT5 terminalini kompyuterga o'rnating (Alpari: alpari.com saytidan
   "MetaTrader 5" yuklab olinadi) va demo hisobingiz bilan bir marta kiring.
   Terminalda **Tools → Options → Expert Advisors → Allow algorithmic trading** ni yoqing.
2. `.env` faylida:
   ```
   ATLAS_BROKER=mt5
   MT5_LOGIN=hisob raqamingiz
   MT5_PASSWORD=parolingiz
   MT5_SERVER=Alpari-MT5-Demo
   ```
3. Ulanishni tekshiring:
   ```
   python -m atlas mt5-check                # ulanish, simvollar, narxlar
   python -m atlas mt5-check --test-order   # EURUSD da 0.01 lot ochib, darhol yopadi
   ```
4. So'ng odatdagidek `python -m atlas run`. Panel tepasida "MT5 demo ... #hisob" yozuvi chiqadi.

MT5 rejimida narxlar brokerning o'zidan olinadi, savdolar demo hisobda ochiladi,
stop-loss va take-profit brokerning serverida turadi (Atlas o'chiq bo'lsa ham ishlaydi).
Atlas faqat o'zi ochgan pozitsiyalarni boshqaradi, siz qo'lda ochganlariga tegmaydi.
Brokerda bo'lmagan instrumentlar (masalan, ETH yoki SOL) faqat tahlil qilinadi.
Xavfsizlik: Atlas ulangan hisob DEMO ekanini tekshiradi; real hisob bo'lsa ishlamaydi.

## AI xarajati

Claude faqat setup topilganda va xavf nazorati ruxsat berganda chaqiriladi (kuniga odatda
bir necha marta, har biri bir necha sent). Arzonroq model uchun `.env` da
`ATLAS_AI_MODEL=claude-sonnet-5-5` qo'ying.

## Muhim ogohlantirishlar

- Bu **demo** tizim. Hech bir AI yoki strategiya foydani kafolatlamaydi.
- Backtest natijalari AI siz, faqat qoidalar bilan hisoblanadi, va o'tmish kelajakni kafolatlamaydi.
- Haqiqiy pulga o'tishdan oldin: kamida 1–2 oy demo natijasi, 100+ savdo, va natijalar
  backtest bilan mos kelishi kerak. Boshqa odamlarning pulini boshqarish uchun litsenziya kerak.
- Forex ma'lumoti Yahoo Finance dan olinadi (bepul, biroz kechikishi mumkin). Haqiqiy
  forex savdosi uchun keyingi bosqichda OANDA yoki MetaTrader 5 ulanadi.

## Tuzilishi

| Fayl | Vazifasi |
|---|---|
| `atlas/data.py` | Binance va Yahoo dan shamlar; internetsiz sinov ma'lumoti |
| `atlas/indicators.py` | EMA, RSI, MACD, ATR, ADX, Bollinger, swing darajalar |
| `atlas/strategy.py` | Rejim, 3 setup, stop/maqsad, ball |
| `atlas/ai.py` | Claude bosh treyder: tasdiqlash/rad etish, tuzatishlar |
| `atlas/risk.py` | Pozitsiya hajmi, limitlar, to'xtatish |
| `atlas/broker.py` | Ichki demo broker: komissiya, slippage, SL/TP, breakeven |
| `atlas/mt5.py` | MetaTrader 5 demo hisob (Windows terminali orqali) |
| `atlas/metaapi.py` | MT5 demo hisob MetaApi bulut orqali (kompyutersiz) |
| `atlas/engine.py` | Asosiy sikl, takliflar, holatni saqlash |
| `atlas/backtest.py` | Tarixiy sinov |
| `atlas/server.py`, `static/index.html` | Veb panel va API |
