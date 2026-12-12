@echo off
title Otomasi Google Form - Installer Windows
cd /d "%~dp0"

echo ============================================================
echo   Otomasi Google Form - Installer Otomatis (Windows)
echo ============================================================
echo.

where python >nul 2>&1
if %errorlevel% neq 0 (
    echo [ERROR] Python tidak ditemukan di PATH!
    echo Silakan install Python 3.10+ dari https://www.python.org/downloads/
    echo Pastikan centang "Add Python to PATH" saat instalasi.
    pause
    exit /b 1
)

echo [1/3] Membuat virtual environment (.venv)...
if not exist ".venv\Scripts\python.exe" (
    python -m venv .venv
    if %errorlevel% neq 0 (
        echo [ERROR] Gagal membuat virtual environment.
        pause
        exit /b 1
    )
) else (
    echo       .venv sudah ada, melanjutkan...
)

echo [2/3] Menginstall library Python dari requirements.txt...
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if %errorlevel% neq 0 (
    echo [ERROR] Gagal menginstall dependencies.
    pause
    exit /b 1
)

echo [3/3] Menyiapkan Playwright...
".venv\Scripts\python.exe" -m playwright install chromium

echo.
echo ============================================================
echo   [SELESAI] Instalasi berhasil!
echo   Jalankan aplikasi dengan klik 2x file: run.bat
echo ============================================================
pause
