@echo off
setlocal enabledelayedexpansion
title Otomasi Google Form - Uninstaller Windows
cd /d "%~dp0"

echo ============================================================
echo   Otomasi Google Form - Uninstaller (Windows)
echo ============================================================
echo.

set "PORT=5000"
set "CDP_PORT=9222"
if exist ".env" (
    for /f "usebackq eol=# tokens=1,* delims==" %%A in (".env") do (
        set "K=%%A"
        set "V=%%B"
        for /f "tokens=1 delims=#" %%C in ("!V!") do set "V=%%C"
        if /i "!K!"=="PORT" set "PORT=!V: =!"
        if /i "!K!"=="CDP_PORT" set "CDP_PORT=!V: =!"
    )
)

echo [1/3] Menghentikan server aplikasi (port !PORT!) dan Chrome CDP (port !CDP_PORT!)...
for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":!PORT! " ^| findstr "LISTENING"') do taskkill /F /PID %%a >nul 2>&1
for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":!CDP_PORT! " ^| findstr "LISTENING"') do taskkill /F /PID %%a >nul 2>&1
timeout /t 1 /nobreak >nul

echo [2/3] Menghapus virtual environment (.venv) dan cache...
if exist ".venv" rmdir /s /q ".venv"
if exist "__pycache__" rmdir /s /q "__pycache__"
if exist "crash_log.txt" del /f /q "crash_log.txt"
if exist "chrome_cdp_error.log" del /f /q "chrome_cdp_error.log"

echo [3/3] Data pribadi (data\, user_data\, uploads\, foto\, chrome_real_session\, .env)
set /p "CONFIRM=Hapus juga seluruh data pribadi & sesi login? (y/N): "
if /i "!CONFIRM!"=="y" (
    if exist "chrome_real_session" rmdir /s /q "chrome_real_session"
    if exist "data" rmdir /s /q "data"
    if exist "user_data" rmdir /s /q "user_data"
    if exist ".env" del /f /q ".env"
    if exist ".secret_key" del /f /q ".secret_key"
    if exist "templates_gform.json" del /f /q "templates_gform.json"
    if exist "users.json" del /f /q "users.json"
    if exist "settings.json" del /f /q "settings.json"
    if exist "run_history.json" del /f /q "run_history.json"
    if exist "uploads" (
        for /f "delims=" %%F in ('dir /b /a-d "uploads" 2^>nul') do if /i not "%%F"==".gitkeep" del /f /q "uploads\%%F"
        for /f "delims=" %%D in ('dir /b /ad "uploads" 2^>nul') do rmdir /s /q "uploads\%%D"
    )
    if exist "foto" (
        for /f "delims=" %%F in ('dir /b /a-d "foto" 2^>nul') do if /i not "%%F"==".gitkeep" del /f /q "foto\%%F"
    )
    echo       Seluruh data pribadi ^& sesi login dihapus.
) else (
    echo       Data pribadi ^& sesi login tetap dipertahankan.
)

echo.
echo ============================================================
echo   [SELESAI] Uninstall selesai!
echo   Anda dapat menghapus folder ini secara manual jika sudah tidak diperlukan.
echo ============================================================
pause
