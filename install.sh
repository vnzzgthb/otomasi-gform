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

echo "[1/3] Menyiapkan virtual environment (.venv)..."
if [ -d ".venv" ] && ! .venv/bin/python -m pip --version >/dev/null 2>&1; then
  echo "      .venv lama tidak memiliki pip -> mencoba memperbaiki..."
  if ! .venv/bin/python -m ensurepip --upgrade >/dev/null 2>&1; then
    echo "      Menghapus .venv yang rusak dan membuat ulang..."
    rm -rf .venv
  fi
fi

if [ ! -d ".venv" ]; then
  if ! python3 -m venv .venv; then
    echo "[ERROR] Gagal membuat .venv."
    echo "        Jalankan dulu: sudo apt update && sudo apt install -y python3-venv python3-pip"
    exit 1
  fi
fi

if ! .venv/bin/python -m pip --version >/dev/null 2>&1; then
  .venv/bin/python -m ensurepip --upgrade || {
    echo "[ERROR] pip tetap tidak tersedia di .venv."
    echo "        Jalankan: sudo apt update && sudo apt install -y python3-venv python3-pip"
    echo "        Lalu hapus folder .venv (rm -rf .venv) dan jalankan ulang ./install.sh"
    exit 1
  }
fi

echo "[2/3] Menginstall library Python dari requirements.txt..."
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt

echo "[3/3] Menyiapkan Playwright / Chromium..."
.venv/bin/python -m playwright install chromium || echo "[INFO] Lewati download Playwright Chromium; pastikan chromium sistem terinstall (sudo apt install -y chromium)."

chmod +x start.sh start-cloudflare.sh 2>/dev/null || true

echo ""
echo "============================================================"
echo "  [SELESAI] Instalasi berhasil!"
echo "  Jalankan aplikasi dengan perintah: ./start.sh"
echo "============================================================"
