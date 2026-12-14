@echo off
title Otomasi Google Form - Uninstaller Windows
cd /d "%~dp0"

echo ============================================================
echo   Otomasi Google Form - Uninstaller (Windows)
echo ============================================================
echo.

echo [1/3] Menghentikan server Flask (port 5000)...
for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":5000 " ^| findstr "LISTENING"') do taskkill /F /PID %%a >nul 2>&1

echo [2/3] Menghapus virtual environment (.venv) dan cache...
if exist ".venv" rmdir /s /q ".venv"
if exist "__pycache__" rmdir /s /q "__pycache__"
if exist "crash_log.txt" del /f /q "crash_log.txt"
if exist "chrome_cdp_error.log" del /f /q "chrome_cdp_error.log"

echo [3/3] Data pribadi (uploads\, foto\, chrome_real_session\, .env)
set /p "CONFIRM=Hapus juga seluruh data pribadi & sesi login? (y/N): "
if /i "%CONFIRM%"=="y" (
    if exist "chrome_real_session" rmdir /s /q "chrome_real_session"
    if exist "data" rmdir /s /q "data"
    if exist ".env" del /f /q ".env"
    if exist "templates_gform.json" del /f /q "templates_gform.json"
    if exist "users.json" del /f /q "users.json"
    if exist "settings.json" del /f /q "settings.json"
    if exist "run_history.json" del /f /q "run_history.json"
    echo       Seluruh data pribadi & sesi login dihapus.
) else (
    echo       Data pribadi & sesi login tetap dipertahankan.
)

echo.
echo ============================================================
echo   [SELESAI] Uninstall selesai!
echo   Anda dapat menghapus folder ini secara manual jika sudah tidak diperlukan.
echo ============================================================
pause
