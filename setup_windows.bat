@echo off
REM One-time setup on Windows. Needs Python 3.10+ from python.org (tick "Add to PATH").
python -m venv .venv
call .venv\Scripts\activate
python -m pip install --upgrade pip
pip install -r requirements.txt
python -m playwright install chromium
if not exist config.env copy config.env.example config.env
echo.
echo Setup done. Now open config.env in Notepad and paste your keys/cookies.
echo Then start the tool with:  run_windows.bat
pause
