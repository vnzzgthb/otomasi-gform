#!/usr/bin/env bash
set -e

cd "$(dirname "$0")"

echo "============================================================"
echo "  Otomasi Google Form - Installer (Linux / macOS)"
echo "============================================================"

if ! command -v python3 >/dev/null 2>&1; then
  echo "[ERROR] python3 tidak ditemukan. Silakan install Python 3.10+ terlebih dahulu."
  exit 1
fi

echo "[1/3] Membuat virtual environment (.venv)..."
if [ ! -d ".venv" ]; then
  python3 -m venv .venv
fi

echo "[2/3] Menginstall library Python dari requirements.txt..."
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt

echo "[3/3] Menyiapkan Playwright..."
.venv/bin/python -m playwright install chromium

chmod +x start.sh

echo ""
echo "============================================================"
echo "  [SELESAI] Instalasi berhasil!"
echo "  Jalankan aplikasi dengan perintah: ./start.sh"
echo "============================================================"
