@echo off
setlocal enabledelayedexpansion
title Otomasi Google Form - Installer 1x Klik (Windows)
cd /d "%~dp0"

echo ============================================================
echo   Otomasi Google Form - Installer 1x Klik (Windows)
echo ============================================================
echo.

where python >nul 2>&1
if %errorlevel% neq 0 (
    echo [ERROR] Python tidak ditemukan di PATH!
    echo Silakan install Python 3.10+ dari https://www.python.org/downloads/
    echo Pastikan centang "Add Python to PATH" saat instalasi, lalu klik 2x install.bat lagi.
    pause
    exit /b 1
)

echo [1/4] Menyiapkan virtual environment (.venv)...
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -m pip --version >nul 2>&1
    if errorlevel 1 (
        echo       .venv lama rusak, membuat ulang...
        rmdir /s /q ".venv"
    )
)

if not exist ".venv\Scripts\python.exe" (
    python -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Gagal membuat virtual environment.
        pause
        exit /b 1
    )
) else (
    echo       .venv sudah siap.
)

echo [2/4] Menginstall library Python dari requirements.txt...
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install --prefer-binary -r requirements.txt
if errorlevel 1 (
    echo [ERROR] Gagal menginstall dependencies Python.
    pause
    exit /b 1
)

echo [3/4] Memeriksa Google Chrome / Playwright Chromium...
set "FOUND_CHROME="
if exist "C:\Program Files\Google\Chrome\Application\chrome.exe" set "FOUND_CHROME=1"
if exist "C:\Program Files (x86)\Google\Chrome\Application\chrome.exe" set "FOUND_CHROME=1"
if exist "%LocalAppData%\Google\Chrome\Application\chrome.exe" set "FOUND_CHROME=1"

if defined FOUND_CHROME (
    echo       Google Chrome terdeteksi di sistem (siap dipakai CDP :9222).
) else (
    echo       Google Chrome tidak ditemukan -> mengunduh Playwright Chromium...
    ".venv\Scripts\python.exe" -m playwright install chromium
)

echo [4/4] Menyiapkan folder kerja dan file konfigurasi .env...
if not exist "uploads" mkdir uploads
if not exist "foto" mkdir foto
if not exist "chrome_real_session" mkdir chrome_real_session

if not exist ".env" if exist ".env.example" (
    copy /Y ".env.example" ".env" >nul
    ".venv\Scripts\python.exe" -c "import secrets, re; p='.env'; s=open(p,encoding='utf-8').read(); k='SECRET_KEY='+secrets.token_hex(32); s=re.sub(r'^#\s*SECRET_KEY=.*$', k, s, count=1, flags=re.M) if re.search(r'^#\s*SECRET_KEY=', s, re.M) else s.rstrip()+'\n'+k+'\n'; open(p,'w',encoding='utf-8').write(s)"
    echo       File .env dibuat otomatis dengan SECRET_KEY acak.
    echo       [PENTING] Ubah APP_USER ^& APP_PASS di file .env sebelum dipakai publik!
)

echo.
echo ============================================================
echo   [SELESAI] Instalasi berhasil!
echo   1. Jalankan normal          : Klik 2x run.bat
echo   2. Jalankan + Cloudflare    : Klik 2x start-cloudflare.bat
echo   3. Login Google langsung di : Menu kiri 'Login Google'
echo ============================================================
pause
