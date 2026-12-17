@echo off
setlocal enabledelayedexpansion
title Otomasi GForm - Launcher Windows
cd /d "%~dp0"

set "PORT=5000"
set "CDP_PORT=9222"
if exist ".env" (
    for /f "usebackq eol=# tokens=1,* delims==" %%A in (".env") do (
        set "K=%%A"
        set "V=%%B"
        for /f "tokens=1 delims=#" %%C in ("!V!") do set "V=%%C"
        for /f "tokens=* delims= " %%D in ("!V!") do set "V=%%D"
        if /i "!K!"=="PORT" set "PORT=!V: =!"
        if /i "!K!"=="CDP_PORT" set "CDP_PORT=!V: =!"
    )
)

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
) else if exist "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe" (
    set "CHROME_EXE=C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
) else if exist "C:\Program Files\Microsoft\Edge\Application\msedge.exe" (
    set "CHROME_EXE=C:\Program Files\Microsoft\Edge\Application\msedge.exe"
)

echo [1/3] Menyiapkan Browser CDP di port !CDP_PORT!...
netstat -ano | findstr ":!CDP_PORT! " | findstr "LISTENING" >nul
if errorlevel 1 (
    if defined CHROME_EXE (
        start "" "!CHROME_EXE!" --remote-debugging-port=!CDP_PORT! --remote-allow-origins=* --user-data-dir="%~dp0chrome_real_session" --no-first-run --no-default-browser-check --disable-extensions --disable-sync --disable-translate --disable-background-networking --mute-audio --no-pings --disk-cache-size=16777216 --media-cache-size=1 --disable-breakpad --disable-domain-reliability --disable-client-side-phishing-detection --num-raster-threads=1 --disable-accelerated-2d-canvas --disable-features=Translate,BackForwardCache,MediaRouter --window-size=1024,640 "about:blank"
        timeout /t 2 /nobreak >nul
    ) else (
        echo       Mencoba mengaktifkan Playwright Chromium CDP...
        "!PYTHON_EXE!" -c "import app; ok,msg,_=app.launch_or_restart_chrome_cdp(); print('      ' + msg)" 2>nul
    )
) else (
    echo       Chrome CDP port !CDP_PORT! sudah aktif.
)

echo [2/3] Menjalankan server Flask (app.py) di port !PORT!...
for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":!PORT! " ^| findstr "LISTENING"') do taskkill /F /PID %%a >nul 2>&1
start "Server Flask Otomasi GForm" cmd /k "set PORT=!PORT!&& set CDP_PORT=!CDP_PORT!&& "!PYTHON_EXE!" app.py"

echo Menunggu server Flask siap di port !PORT!...
set /a COUNT=0
:WAIT_FLASK
timeout /t 1 /nobreak >nul
netstat -ano | findstr ":!PORT! " | findstr "LISTENING" >nul
if %errorlevel%==0 goto SERVER_READY
set /a COUNT+=1
if %COUNT% GEQ 20 goto SERVER_READY
goto WAIT_FLASK

:SERVER_READY
timeout /t 1 /nobreak >nul
echo [3/3] Membuka dashboard http://127.0.0.1:!PORT! ...
start "" http://127.0.0.1:!PORT!

echo.
echo [SELESAI] Chrome CDP dan Server Flask sudah berjalan.
echo Untuk login akun Google, cukup buka menu "Login Google" di sidebar kiri dashboard.
pause
