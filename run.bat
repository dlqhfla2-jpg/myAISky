@echo off
rem myAISky backend server launcher (run from project root)
setlocal
cd /d "%~dp0"

echo ============================================================
echo  myAISky backend  -  http://127.0.0.1:8000/
echo  API: http://127.0.0.1:8000/api/weather  and  /api/logs
echo  Stop: Ctrl+C
echo ============================================================

python -m uvicorn backend.main:app --reload --host 127.0.0.1 --port 8000
if errorlevel 1 (
    echo.
    echo [ERROR] Server failed to start. Install deps with: pip install -r requirements.txt
    pause
)
endlocal
