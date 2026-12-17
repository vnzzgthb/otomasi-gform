#!/usr/bin/env bash
set -e

cd "$(dirname "$0")"

# Muat konfigurasi dari .env dengan aman (tahan spasi, simbol, komentar inline, & CRLF)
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

HOST="${HOST:-127.0.0.1}"
PORT="${PORT:-5000}"
CDP_PORT="${CDP_PORT:-9222}"
PROFILE_DIR="$(pwd)/chrome_real_session"
PYTHON_BIN="python3"
if [ -x ".venv/bin/python" ]; then
  PYTHON_BIN=".venv/bin/python"
fi

mkdir -p "$PROFILE_DIR"
rm -f "$PROFILE_DIR/SingletonLock" "$PROFILE_DIR/SingletonSocket" "$PROFILE_DIR/SingletonCookie" 2>/dev/null || true

CHROME_BIN="${CHROME_PATH:-}"
if [ -z "$CHROME_BIN" ]; then
  for cand in \
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
    "$(command -v google-chrome 2>/dev/null || true)" \
    "$(command -v google-chrome-stable 2>/dev/null || true)" \
    "$(command -v chromium 2>/dev/null || true)" \
    "$(command -v chromium-browser 2>/dev/null || true)"; do
    if [ -n "$cand" ] && [ -x "$cand" ]; then
      CHROME_BIN="$cand"
      break
    fi
  done
fi

# Fallback: cari Chromium bawaan hasil `playwright install chromium`
if [ -z "$CHROME_BIN" ] && [ -d "$HOME/.cache/ms-playwright" ]; then
  PW_CHROME="$(find "$HOME/.cache/ms-playwright" -maxdepth 4 -type f -name "chrome" 2>/dev/null | head -n 1 || true)"
  if [ -n "$PW_CHROME" ] && [ -x "$PW_CHROME" ]; then
    CHROME_BIN="$PW_CHROME"
  fi
fi

CHROME_PID=""
HAD_GUI_DISPLAY=0
if [ -n "${DISPLAY:-}" ] || [ -n "${WAYLAND_DISPLAY:-}" ]; then
  HAD_GUI_DISPLAY=1
fi
cleanup() {
  if [ -n "$CHROME_PID" ] && kill -0 "$CHROME_PID" 2>/dev/null; then
    kill "$CHROME_PID" 2>/dev/null || true
  fi
}
trap cleanup EXIT INT TERM

echo "[1/3] Menyiapkan Google Chrome / Chromium CDP di port ${CDP_PORT}..."
if [ -n "$CHROME_BIN" ]; then
  echo "      Browser: ${CHROME_BIN}"
  CHROME_ARGS=(
    "--remote-debugging-port=${CDP_PORT}"
    "--remote-allow-origins=*"
    "--user-data-dir=${PROFILE_DIR}"
    "--no-first-run"
    "--no-default-browser-check"
    "--disable-dev-shm-usage"
    "--disable-extensions"
    "--disable-sync"
    "--disable-translate"
    "--disable-background-networking"
    "--disable-component-update"
    "--disable-default-apps"
    "--mute-audio"
    "--no-pings"
    "--disk-cache-size=16777216"
    "--media-cache-size=1"
    "--disable-breakpad"
    "--disable-domain-reliability"
    "--disable-client-side-phishing-detection"
    "--num-raster-threads=1"
    "--disable-accelerated-2d-canvas"
    "--disable-features=Translate,BackForwardCache,MediaRouter"
  )

  # Jika berjalan di Linux Server tanpa GUI ($DISPLAY kosong), prioritaskan Xvfb 1024x640 yang hemat RAM/CPU
  if [ "$(uname -s)" = "Linux" ] && [ -z "${DISPLAY:-}" ] && [ -z "${WAYLAND_DISPLAY:-}" ]; then
    CHROME_ARGS+=("--no-sandbox" "--disable-gpu" "--disable-blink-features=AutomationControlled" "--window-size=1024,640")
    if command -v Xvfb >/dev/null 2>&1; then
      echo "      Mode Linux Xvfb terdeteksi -> menjalankan Chromium di virtual display :99 (1024x640)"
      if ! pgrep -f "Xvfb :99" >/dev/null 2>&1; then
        rm -f /tmp/.X99-lock /tmp/.X11-unix/X99 2>/dev/null || true
        Xvfb :99 -screen 0 1024x640x24 -nolisten tcp >/dev/null 2>&1 &
        sleep 1
      fi
      export DISPLAY=:99
    else
      echo "      Mode Linux Headless terdeteksi (Xvfb tidak ada) -> menjalankan Chromium --headless=new"
      CHROME_ARGS+=("--headless=new")
    fi
  fi

  "$CHROME_BIN" "${CHROME_ARGS[@]}" "about:blank" >/dev/null 2>&1 &
  CHROME_PID=$!

  for _ in $(seq 1 15); do
    if curl -fsS "http://127.0.0.1:${CDP_PORT}/json/version" >/dev/null 2>&1; then
      echo "      Chrome CDP aktif di port ${CDP_PORT}."
      break
    fi
    sleep 1
  done
else
  echo "[PERINGATAN] Google Chrome / Chromium tidak ditemukan."
  echo "             Install dengan: sudo apt update && sudo apt install -y chromium"
  echo "             Atau set CHROME_PATH di file .env."
fi

echo "[2/3] Menjalankan server aplikasi di http://${HOST}:${PORT} ..."
if [ -x ".venv/bin/gunicorn" ]; then
  HOST="$HOST" PORT="$PORT" CDP_PORT="$CDP_PORT" .venv/bin/gunicorn --bind "${HOST}:${PORT}" --workers 1 --threads 16 --timeout 600 app:app &
else
  HOST="$HOST" PORT="$PORT" CDP_PORT="$CDP_PORT" "$PYTHON_BIN" app.py &
fi
FLASK_PID=$!

for _ in $(seq 1 15); do
  if curl -fsS "http://127.0.0.1:${PORT}/api/health" >/dev/null 2>&1; then
    echo "[3/3] Server siap di http://${HOST}:${PORT}"
    if [ "$(uname -s)" = "Darwin" ] && [ -n "$CHROME_BIN" ]; then
      open "http://127.0.0.1:${PORT}" >/dev/null 2>&1 || true
    elif [ "$(uname -s)" = "Linux" ] && [ "$HAD_GUI_DISPLAY" -eq 1 ] && command -v xdg-open >/dev/null 2>&1; then
      xdg-open "http://127.0.0.1:${PORT}" >/dev/null 2>&1 || true
    fi
    break
  fi
  sleep 1
done

wait "$FLASK_PID"
