#!/usr/bin/env bash
set -e

cd "$(dirname "$0")"

# Muat konfigurasi dari .env jika ada
if [ -f ".env" ]; then
  set -a
  # shellcheck disable=SC1091
  . ./.env
  set +a
fi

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
  )

  # Jika berjalan di Linux Server tanpa GUI ($DISPLAY kosong), pakai headless=new
  if [ "$(uname -s)" = "Linux" ] && [ -z "${DISPLAY:-}" ] && [ -z "${WAYLAND_DISPLAY:-}" ]; then
    echo "      Mode Linux Headless terdeteksi (DISPLAY kosong) -> menjalankan Chromium --headless=new"
    CHROME_ARGS+=("--headless=new" "--no-sandbox" "--disable-gpu")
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

echo "[2/3] Menjalankan server Flask di http://${HOST}:${PORT} ..."
HOST="$HOST" PORT="$PORT" CDP_PORT="$CDP_PORT" "$PYTHON_BIN" app.py &
FLASK_PID=$!

for _ in $(seq 1 15); do
  if curl -fsS "http://127.0.0.1:${PORT}/api/health" >/dev/null 2>&1; then
    echo "[3/3] Server siap di http://${HOST}:${PORT}"
    if [ "$(uname -s)" = "Darwin" ] && [ -n "$CHROME_BIN" ]; then
      open "http://127.0.0.1:${PORT}" >/dev/null 2>&1 || true
    elif [ "$(uname -s)" = "Linux" ] && [ -n "${DISPLAY:-}" ] && command -v xdg-open >/dev/null 2>&1; then
      xdg-open "http://127.0.0.1:${PORT}" >/dev/null 2>&1 || true
    fi
    break
  fi
  sleep 1
done

wait "$FLASK_PID"
