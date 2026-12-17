@echo off
setlocal enabledelayedexpansion
title Otomasi GForm + Cloudflare Tunnel
cd /d "%~dp0"

echo ==================================================
echo   Otomasi Google Form + Cloudflare Tunnel Launcher
echo ==================================================

if not exist ".env" if exist ".env.example" (
  echo [INFO] Membuat file .env dari .env.example...
  copy /Y ".env.example" ".env" >nul
)

set "PORT=5000"
set "CDP_PORT=9222"
set "CLOUDFLARE_TUNNEL_TOKEN="
if exist ".env" (
  for /f "usebackq eol=# tokens=1,* delims==" %%A in (".env") do (
    set "KEY=%%A"
    set "VAL=%%B"
    for /f "tokens=1 delims=#" %%C in ("!VAL!") do set "VAL=%%C"
    for /f "tokens=* delims= " %%D in ("!VAL!") do set "VAL=%%D"
    if /i "!KEY!"=="PORT" set "PORT=!VAL: =!"
    if /i "!KEY!"=="CDP_PORT" set "CDP_PORT=!VAL: =!"
    if /i "!KEY!"=="CLOUDFLARE_TUNNEL_TOKEN" set "CLOUDFLARE_TUNNEL_TOKEN=!VAL: =!"
  )
)

where cloudflared >nul 2>&1
if errorlevel 1 (
  echo [WARN] cloudflared belum terinstall.
  echo Install sekali saja lewat PowerShell, lalu jalankan ulang file ini:
  echo   winget install --id Cloudflare.cloudflared
  pause
  exit /b 1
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

echo [2/3] Menjalankan server Otomasi GForm di port !PORT!...
for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":!PORT! " ^| findstr "LISTENING"') do taskkill /F /PID %%a >nul 2>&1
start "Server Flask Otomasi GForm" /min cmd /c "set PORT=!PORT!&& set CDP_PORT=!CDP_PORT!&& "!PYTHON_EXE!" app.py"
timeout /t 3 /nobreak >nul

echo [3/3] Menghubungkan Cloudflare Tunnel...
if not "!CLOUDFLARE_TUNNEL_TOKEN!"=="" (
  echo [INFO] Mode Tunnel Permanen (Token dari .env)...
  cloudflared tunnel --no-autoupdate run --token "!CLOUDFLARE_TUNNEL_TOKEN!"
) else (
  echo [INFO] CLOUDFLARE_TUNNEL_TOKEN kosong — menjalankan Quick Tunnel gratis...
  cloudflared tunnel --url http://127.0.0.1:!PORT!
)

pause
