@echo off
title Otomasi GForm - Launcher Lengkap
cd /d "%~dp0"

set "PYTHON_EXE=python"
if exist "%~dp0.venv\Scripts\python.exe" (
    set "PYTHON_EXE=%~dp0.venv\Scripts\python.exe"
)

set "CHROME_EXE="
if exist "C:\Program Files\Google\Chrome\Application\chrome.exe" (
    set "CHROME_EXE=C:\Program Files\Google\Chrome\Application\chrome.exe"
) else if exist "C:\Program Files (x86)\Google\Chrome\Application\chrome.exe" (
    set "CHROME_EXE=C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"
) else if exist "%LocalAppData%\Google\Chrome\Application\chrome.exe" (
    set "CHROME_EXE=%LocalAppData%\Google\Chrome\Application\chrome.exe"
)

echo [1/3] Menyiapkan Google Chrome port 9222...
taskkill /F /IM chrome.exe >nul 2>&1
timeout /t 1 /nobreak >nul

if defined CHROME_EXE (
    start "" "%CHROME_EXE%" --remote-debugging-port=9222 --remote-allow-origins=* --user-data-dir="%~dp0chrome_real_session" --no-first-run --no-default-browser-check
) else (
    echo [PERINGATAN] Google Chrome tidak ditemukan. Melanjutkan tanpa Chrome CDP...
)

echo [2/3] Menjalankan server Flask (app.py)...
for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":5000 " ^| findstr "LISTENING"') do taskkill /F /PID %%a >nul 2>&1
start "Server Flask Otomasi GForm" cmd /k ""%PYTHON_EXE%" app.py"

echo Menunggu server Flask siap di port 5000...
set /a COUNT=0
:WAIT_FLASK
timeout /t 1 /nobreak >nul
netstat -ano | findstr ":5000 " | findstr "LISTENING" >nul
if %errorlevel%==0 goto SERVER_READY
set /a COUNT+=1
if %COUNT% GEQ 20 goto SERVER_READY
goto WAIT_FLASK

:SERVER_READY
timeout /t 1 /nobreak >nul
echo [3/3] Membuka halaman web http://127.0.0.1:5000 di Google Chrome...

if defined CHROME_EXE (
    start "" "%CHROME_EXE%" --user-data-dir="%~dp0chrome_real_session" "http://127.0.0.1:5000"
) else (
    start "" http://127.0.0.1:5000
)

echo.
echo [SELESAI] Chrome dan Server Flask sudah berjalan.
echo Jika belum login akun Google di Chrome, silakan login dulu di jendela Chrome yang terbuka.
pause
