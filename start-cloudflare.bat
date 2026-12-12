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
  for /f "usebackq tokens=1,* delims==" %%A in (".env") do (
    set "KEY=%%A"
    set "VAL=%%B"
    if /i "!KEY!"=="PORT" set "PORT=!VAL!"
    if /i "!KEY!"=="CDP_PORT" set "CDP_PORT=!VAL!"
    if /i "!KEY!"=="CLOUDFLARE_TUNNEL_TOKEN" set "CLOUDFLARE_TUNNEL_TOKEN=!VAL!"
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
)

echo [1/3] Menyiapkan Google Chrome CDP di port !CDP_PORT!...
if defined CHROME_EXE (
  start "" "!CHROME_EXE!" --remote-debugging-port=!CDP_PORT! --remote-allow-origins=* --user-data-dir="%~dp0chrome_real_session" --no-first-run --no-default-browser-check "about:blank"
) else (
  echo [WARN] Google Chrome tidak ditemukan di path default.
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
