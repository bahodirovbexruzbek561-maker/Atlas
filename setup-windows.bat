@echo off
rem Atlas: Windows o'rnatish (MT5 terminali bilan, MetaApi kerak emas)
cd /d "%~dp0"
where python >nul 2>nul || (echo Python topilmadi. python.org dan Python 3.12 ni o'rnating va "Add to PATH" ni belgilang. & pause & exit /b 1)
if not exist .venv python -m venv .venv
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip >nul
pip install -r requirements.txt
if not exist .env (
  copy .env.example .env >nul
  echo.
  echo .env fayli yaratildi. Uni Bloknotda oching va ATLAS_BROKER=mt5, MT5_LOGIN, MT5_PASSWORD, ANTHROPIC_API_KEY, TELEGRAM_BOT_TOKEN ni to'ldiring.
  notepad .env
)
python -m atlas mt5-check
pause
