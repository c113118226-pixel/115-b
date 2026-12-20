@echo off
cd /d "%~dp0"
echo [AceForge] Installing packages...
python -m pip install -r requirements.txt
echo [AceForge] Starting LAN server on port 8000...
python -m uvicorn backend.main:app --host 0.0.0.0 --port 8000 --reload
pause
