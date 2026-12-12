#!/usr/bin/env bash
set -e

cd "$(dirname "$0")"

echo "============================================================"
echo "  Otomasi Google Form - Installer 1x Klik (Linux / macOS)"
echo "============================================================"

# Helper untuk menjalankan perintah apt jika di Linux Debian/Ubuntu/Armbian
run_as_root() {
  if [ "$(id -u)" -eq 0 ]; then
    "$@"
  elif command -v sudo >/dev/null 2>&1; then
    sudo "$@"
  else
    return 1
  fi
}

echo "[1/5] Memeriksa dependensi sistem (Python, venv, curl, Xvfb, Chromium)..."
if [ "$(uname -s)" = "Linux" ] && command -v apt-get >/dev/null 2>&1; then
  NEED_PKGS=()
  command -v python3 >/dev/null 2>&1 || NEED_PKGS+=("python3")
  command -v curl >/dev/null 2>&1 || NEED_PKGS+=("curl")
  command -v Xvfb >/dev/null 2>&1 || NEED_PKGS+=("xvfb")
  python3 -m venv --help >/dev/null 2>&1 || NEED_PKGS+=("python3-venv" "python3-pip")

  # Cek apakah sudah ada Chrome / Chromium di sistem
  if ! command -v chromium >/dev/null 2>&1 \
     && ! command -v chromium-browser >/dev/null 2>&1 \
     && ! command -v google-chrome >/dev/null 2>&1 \
     && ! command -v google-chrome-stable >/dev/null 2>&1; then
    NEED_PKGS+=("chromium" "fonts-liberation")
  fi

  if [ "${#NEED_PKGS[@]}" -gt 0 ]; then
    echo "      Menginstall paket sistem: ${NEED_PKGS[*]}"
    if run_as_root apt-get update -qq; then
      run_as_root apt-get install -y --no-install-recommends "${NEED_PKGS[@]}" || {
        echo "      [INFO] Mencoba fallback paket tanpa 'chromium' (pakai chromium-browser / Playwright)..."
        ALT_PKGS=()
        for p in "${NEED_PKGS[@]}"; do
          [ "$p" = "chromium" ] && ALT_PKGS+=("chromium-browser") || ALT_PKGS+=("$p")
        done
        run_as_root apt-get install -y --no-install-recommends "${ALT_PKGS[@]}" || true
      }
    else
      echo "      [PERINGATAN] Tidak ada akses sudo/root untuk apt-get. Pastikan python3-venv, xvfb, dan chromium sudah terinstall."
    fi
  else
    echo "      Semua paket sistem utama sudah tersedia."
  fi
elif [ "$(uname -s)" = "Darwin" ]; then
  echo "      Sistem macOS terdeteksi."
fi

if ! command -v python3 >/dev/null 2>&1; then
  echo "[ERROR] python3 tidak ditemukan. Silakan install Python 3.10+ terlebih dahulu."
  exit 1
fi

echo "[2/5] Menyiapkan virtual environment (.venv)..."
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
    echo "        Jalankan: sudo apt update && sudo apt install -y python3-venv python3-pip"
    exit 1
  fi
fi

if ! .venv/bin/python -m pip --version >/dev/null 2>&1; then
  .venv/bin/python -m ensurepip --upgrade || {
    echo "[ERROR] pip tetap tidak tersedia di .venv."
    echo "        Jalankan: sudo apt update && sudo apt install -y python3-venv python3-pip"
    echo "        Lalu hapus .venv (rm -rf .venv) dan jalankan ulang ./install.sh"
    exit 1
  }
fi

echo "[3/5] Menginstall library Python dari requirements.txt..."
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt

echo "[4/5] Memeriksa browser Chromium / Playwright..."
if command -v chromium >/dev/null 2>&1 \
   || command -v chromium-browser >/dev/null 2>&1 \
   || command -v google-chrome >/dev/null 2>&1 \
   || command -v google-chrome-stable >/dev/null 2>&1 \
   || [ -x "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" ]; then
  echo "      Browser sistem sudah terdeteksi (siap dipakai CDP :9222)."
else
  echo "      Browser sistem tidak ditemukan -> mengunduh Playwright Chromium..."
  .venv/bin/python -m playwright install chromium || echo "[PERINGATAN] Gagal download Playwright Chromium. Install manual: sudo apt install -y chromium"
fi

echo "[5/5] Menyiapkan konfigurasi .env & izin eksekusi skrip..."
mkdir -p uploads foto chrome_real_session
if [ ! -f ".env" ] && [ -f ".env.example" ]; then
  cp .env.example .env
  GEN_SECRET="$(.venv/bin/python -c 'import secrets; print(secrets.token_hex(32))')"
  if grep -q "^# *SECRET_KEY=" .env; then
    sed -i.bak "s|^# *SECRET_KEY=.*|SECRET_KEY=${GEN_SECRET}|" .env && rm -f .env.bak
  elif ! grep -q "^SECRET_KEY=" .env; then
    echo "SECRET_KEY=${GEN_SECRET}" >> .env
  fi
  echo "      File .env dibuat otomatis dengan SECRET_KEY acak."
  echo "      [PENTING] Ubah APP_USER & APP_PASS di file .env sebelum dipakai publik!"
fi

chmod +x install.sh start.sh start-cloudflare.sh docker-entrypoint.sh 2>/dev/null || true

echo ""
echo "============================================================"
echo "  [SELESAI] Instalasi 100% berhasil!"
echo "  1. Jalankan normal          : ./start.sh"
echo "  2. Jalankan + Cloudflare    : ./start-cloudflare.sh"
echo "  3. Login Google langsung di : Menu kiri 'Login Google'"
echo "============================================================"
