@echo off
setlocal

cd /d "%~dp0"

echo ========================================================
echo   NBA Pre-Game Analyzer - PyInstaller Build Script
echo ========================================================
echo.

python --version >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python not found in PATH. Please install Python 3.11+.
    if /I not "%~1"=="--nopause" pause
    exit /b 1
)

python -m PyInstaller --version >nul 2>&1
if errorlevel 1 (
    echo [INFO] PyInstaller not found. Installing from requirements.txt...
    python -m pip install -r requirements.txt
    if errorlevel 1 (
        echo [ERROR] Failed to install dependencies.
        if /I not "%~1"=="--nopause" pause
        exit /b 1
    )
)

REM Build completely on local NTFS %TEMP% first to prevent cloud-drive (Google Drive)
REM sync locks or PKG footer corruption during PyInstaller multi-pass EXE assembly.
set "BUILD_TMP=%TEMP%\nba_analyzer_pyinstaller_build"
if exist "%BUILD_TMP%" rmdir /s /q "%BUILD_TMP%"
mkdir "%BUILD_TMP%\dist" >nul 2>&1

echo [1/3] Building standalone NBA_Analyzer.exe on local temp disk...
python -m PyInstaller ^
    --noconfirm ^
    --clean ^
    --onefile ^
    --windowed ^
    --name "NBA_Analyzer" ^
    --distpath "%BUILD_TMP%\dist" ^
    --workpath "%BUILD_TMP%\work" ^
    --collect-data customtkinter ^
    --collect-submodules customtkinter ^
    --hidden-import darkdetect ^
    --hidden-import sqlite3 ^
    --exclude-module numpy ^
    --exclude-module pandas ^
    --exclude-module scipy ^
    --exclude-module matplotlib ^
    main.py

if errorlevel 1 (
    echo.
    echo [ERROR] PyInstaller build failed. See output above.
    if /I not "%~1"=="--nopause" pause
    exit /b 1
)

echo [2/3] Copying sealed NBA_Analyzer.exe to dist folder...
if not exist "%~dp0dist" mkdir "%~dp0dist"
copy /Y "%BUILD_TMP%\dist\NBA_Analyzer.exe" "%~dp0dist\NBA_Analyzer.exe" >nul
if errorlevel 1 (
    echo.
    echo [ERROR] Could not overwrite "%~dp0dist\NBA_Analyzer.exe".
    echo         Please close any running NBA_Analyzer.exe window and try again.
    if /I not "%~1"=="--nopause" pause
    exit /b 1
)

echo [3/3] Build succeeded!
echo Output EXE: "%~dp0dist\NBA_Analyzer.exe"
echo Note: nba_data.db and nba_analyzer.log will be created next to the .exe on first run.
echo.

if /I not "%~1"=="--nopause" pause
exit /b 0
