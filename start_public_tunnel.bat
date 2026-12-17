@echo off
setlocal

cd /d "%~dp0"
set "PORT=8088"

echo ========================================================
echo   NBA Analyzer v2.0 - Public Mobile HTTPS Launcher
echo ========================================================
echo.

where cloudflared >nul 2>&1
if errorlevel 1 (
    echo [ERROR] cloudflared not found in PATH.
    pause
    exit /b 1
)

echo [1/2] Starting NBA Mobile PWA server on port %PORT%...
start "NBA_Mobile_Server" /min cmd /c "set PORT=%PORT% && python mobile_web\server.py"
timeout /t 2 /nobreak >nul

echo [2/2] Opening Cloudflare Public HTTPS Tunnel...
echo       Copy the https://*.trycloudflare.com link below to your phone!
echo.
cloudflared tunnel --url http://127.0.0.1:%PORT%
pause
exit /b 0
