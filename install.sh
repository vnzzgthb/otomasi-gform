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

chmod +x install.sh install-docker-traefik.sh start.sh start-cloudflare.sh uninstall.sh docker-entrypoint.sh 2>/dev/null || true

# Muat konfigurasi .env dengan aman (tahan spasi, simbol, komentar inline, & CRLF)
load_env_safe() {
  [ -f ".env" ] || return 0
  local line k v
  while IFS= read -r line || [ -n "$line" ]; do
    line="${line%$'\r'}"
    case "$line" in ""|[[:space:]]*\#*) continue ;; esac
    case "$line" in *=*) ;; *) continue ;; esac
    k="${line%%=*}"
    v="${line#*=}"
    k="$(printf '%s' "$k" | tr -d '[:space:]')"
    v="${v#"${v%%[![:space:]]*}"}"
    case "$v" in
      \"*\") v="${v#\"}"; v="${v%\"}" ;;
      \'*\') v="${v#\'}"; v="${v%\'}" ;;
      *) v="${v%% #*}"; v="${v%"${v##*[![:space:]]}"}" ;;
    esac
    case "$k" in
      [A-Za-z_][A-Za-z0-9_]*) export "$k=$v" ;;
    esac
  done < .env
}
load_env_safe

is_true() {
  case "$(printf '%s' "${1:-}" | tr '[:upper:]' '[:lower:]')" in
    1|true|yes|on) return 0 ;;
    *) return 1 ;;
  esac
}

AUTOSTART_APP="${AUTOSTART_APP:-true}"
AUTOSTART_CLOUDFLARE="${AUTOSTART_CLOUDFLARE:-false}"

# [6/6] Kelola auto-start systemd di Linux (Ubuntu/Debian/Armbian) berdasarkan .env
if [ "$(uname -s)" = "Linux" ] && command -v systemctl >/dev/null 2>&1 && [ -d "/run/systemd/system" ]; then
  echo "[6/6] Menerapkan pengaturan auto-start systemd dari .env..."
  echo "      AUTOSTART_APP=${AUTOSTART_APP} | AUTOSTART_CLOUDFLARE=${AUTOSTART_CLOUDFLARE}"
  APP_DIR="$(pwd)"
  SERVICE_USER="${SUDO_USER:-$(id -un)}"
  SERVICE_GROUP="$(id -gn "$SERVICE_USER")"
  USER_HOME="$(getent passwd "$SERVICE_USER" | cut -d: -f6)"
  [ -z "$USER_HOME" ] && USER_HOME="$HOME"

  # --- Service 1: Aplikasi Utama (Chrome CDP + Flask) ---
  if is_true "$AUTOSTART_APP"; then
    SERVICE_TMP="$(mktemp)"
    cat > "$SERVICE_TMP" <<EOF
[Unit]
Description=Otomasi Google Form (Chrome CDP + Flask)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=${SERVICE_USER}
Group=${SERVICE_GROUP}
WorkingDirectory=${APP_DIR}
Environment=HOME=${USER_HOME}
Environment=PYTHONUNBUFFERED=1
ExecStart=/bin/bash ${APP_DIR}/start.sh
Restart=always
RestartSec=5
KillMode=control-group
StandardOutput=append:${APP_DIR}/app.log
StandardError=append:${APP_DIR}/app.log

[Install]
WantedBy=multi-user.target
EOF
    if run_as_root cp "$SERVICE_TMP" /etc/systemd/system/otomasi-gform.service; then
      rm -f "$SERVICE_TMP"
      pkill -f "app.py" 2>/dev/null || true
      sleep 1
      run_as_root systemctl daemon-reload
      run_as_root systemctl enable otomasi-gform.service >/dev/null 2>&1 || true
      run_as_root systemctl restart otomasi-gform.service || true
      echo "      [OK] otomasi-gform.service AKTIF (auto-start saat reboot)."
    else
      rm -f "$SERVICE_TMP"
      echo "      [INFO] Lewati auto-start systemd (butuh akses sudo/root)."
    fi
  else
    run_as_root systemctl disable --now otomasi-gform.service >/dev/null 2>&1 || true
    echo "      [OFF] otomasi-gform.service DINONAKTIFKAN (AUTOSTART_APP=false)."
  fi

  # --- Service 2: Cloudflare Tunnel (Zero Trust) ---
  if is_true "$AUTOSTART_CLOUDFLARE"; then
    CF_BIN="$(command -v cloudflared 2>/dev/null || true)"
    if [ -z "$CF_BIN" ]; then
      echo "      [PERINGATAN] AUTOSTART_CLOUDFLARE=true tetapi 'cloudflared' belum terinstall."
      echo "                   Install cloudflared dulu, lalu jalankan ulang ./install.sh."
    elif [ -z "${CLOUDFLARE_TUNNEL_TOKEN:-}" ]; then
      echo "      [PERINGATAN] AUTOSTART_CLOUDFLARE=true tetapi CLOUDFLARE_TUNNEL_TOKEN kosong di .env."
      echo "                   Isi CLOUDFLARE_TUNNEL_TOKEN di .env, lalu jalankan ulang ./install.sh."
    else
      CF_TMP="$(mktemp)"
      cat > "$CF_TMP" <<EOF
[Unit]
Description=Otomasi Google Form - Cloudflare Tunnel (Zero Trust)
After=network-online.target otomasi-gform.service
Wants=network-online.target

[Service]
Type=simple
User=${SERVICE_USER}
Group=${SERVICE_GROUP}
WorkingDirectory=${APP_DIR}
EnvironmentFile=${APP_DIR}/.env
ExecStart=/bin/bash -c 'exec ${CF_BIN} tunnel --no-autoupdate run --token "\$\$CLOUDFLARE_TUNNEL_TOKEN"'
Restart=always
RestartSec=5
StandardOutput=append:${APP_DIR}/cloudflare.log
StandardError=append:${APP_DIR}/cloudflare.log

[Install]
WantedBy=multi-user.target
EOF
      if run_as_root cp "$CF_TMP" /etc/systemd/system/otomasi-gform-cloudflare.service; then
        rm -f "$CF_TMP"
        run_as_root systemctl daemon-reload
        run_as_root systemctl enable otomasi-gform-cloudflare.service >/dev/null 2>&1 || true
        run_as_root systemctl restart otomasi-gform-cloudflare.service || true
        echo "      [OK] otomasi-gform-cloudflare.service AKTIF (auto-start saat reboot)."
      else
        rm -f "$CF_TMP"
        echo "      [INFO] Gagal memasang service Cloudflare (butuh akses sudo/root)."
      fi
    fi
  else
    run_as_root systemctl disable --now otomasi-gform-cloudflare.service >/dev/null 2>&1 || true
    echo "      [OFF] otomasi-gform-cloudflare.service DINONAKTIFKAN (AUTOSTART_CLOUDFLARE=false)."
  fi
fi

echo ""
echo "============================================================"
echo "  [SELESAI] Instalasi 100% berhasil!"
echo "  1. Cek status aplikasi      : sudo systemctl status otomasi-gform"
echo "  2. Cek status Cloudflare    : sudo systemctl status otomasi-gform-cloudflare"
echo "  3. Ubah auto-start on/off   : edit .env lalu jalankan ulang ./install.sh"
echo "  4. Jalankan manual          : ./start.sh / ./start-cloudflare.sh"
echo "  5. Login Google langsung di : Menu kiri 'Login Google'"
echo "============================================================"
