@echo off
setlocal

cd /d "%~dp0"

echo ========================================================
echo   NBA Analyzer v2.0 - Mobile PWA Web Server
echo ========================================================
echo.

python --version >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python not found in PATH.
    pause
    exit /b 1
)

python -c "import fastapi, uvicorn" >nul 2>&1
if errorlevel 1 (
    echo [INFO] Installing web dependencies from requirements_web.txt...
    python -m pip install -r requirements_web.txt
    if errorlevel 1 (
        echo [ERROR] Failed to install FastAPI / Uvicorn.
        pause
        exit /b 1
    )
)

set "PORT=8088"
echo [INFO] Starting Mobile PWA Server on port %PORT%...
echo [TIP]  Open the Wi-Fi URL shown below on your iPhone/Android browser!
echo        Press Ctrl+C to stop the server.
echo.

python mobile_web\server.py
pause
exit /b 0
