@echo off
rem Atlas'ni ishga tushirish: panel http://127.0.0.1:8000 da ochiladi
cd /d "%~dp0"
call .venv\Scripts\activate.bat
start "" http://127.0.0.1:8000
python -m atlas run
