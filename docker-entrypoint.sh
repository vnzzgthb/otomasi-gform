#!/usr/bin/env bash
set -e

CDP_PORT="${CDP_PORT:-9222}"
PROFILE_DIR="/app/chrome_real_session"
CHROME_BIN="${CHROME_PATH:-$(command -v chromium || command -v chromium-browser || command -v google-chrome || command -v google-chrome-stable || true)}"

mkdir -p /app/data /app/uploads /app/foto "$PROFILE_DIR"

# Bersihkan lock Chromium bekas crash agar tidak gagal start
rm -f "$PROFILE_DIR/SingletonLock" "$PROFILE_DIR/SingletonSocket" "$PROFILE_DIR/SingletonCookie" 2>/dev/null || true

if [ -z "$CHROME_BIN" ] || [ ! -x "$CHROME_BIN" ]; then
  echo "[ERROR] Binary Chromium/Chrome tidak ditemukan di container."
  exit 1
fi

export DISPLAY=:99

# ============================================================
# MODE 1: LOGIN MODE (noVNC di port 6080 untuk login akun Google)
# ============================================================
if [ "${LOGIN_MODE}" = "true" ]; then
  echo "============================================================"
  echo "  LOGIN MODE AKTIF (noVNC)"
  echo "  Buka di browser: http://<IP-SERVER>:6080/vnc.html"
  echo "  Klik 'Connect' lalu login ke akun Google Anda."
  echo "  Sesi tersimpan otomatis di folder chrome_real_session/."
  echo "  Setelah selesai, hentikan container ini (Ctrl+C) lalu"
  echo "  jalankan kembali: docker compose up -d"
  echo "============================================================"

  Xvfb :99 -screen 0 1366x768x24 -nolisten tcp &
  sleep 1
  fluxbox >/dev/null 2>&1 &
  sleep 1

  "$CHROME_BIN" \
    --user-data-dir="$PROFILE_DIR" \
    --no-sandbox \
    --disable-dev-shm-usage \
    --disable-gpu \
    --no-first-run \
    --no-default-browser-check \
    --start-maximized \
    "https://accounts.google.com/" &

  sleep 2

  if [ -n "${VNC_PASS:-}" ]; then
    x11vnc -storepasswd "$VNC_PASS" /tmp/vncpass >/dev/null 2>&1
    x11vnc -display :99 -forever -shared -rfbport 5900 -rfbauth /tmp/vncpass >/dev/null 2>&1 &
  else
    x11vnc -display :99 -forever -shared -rfbport 5900 -nopass >/dev/null 2>&1 &
  fi

  exec websockify --web /usr/share/novnc 6080 localhost:5900
fi

# ============================================================
# MODE 2: NORMAL / PRODUCTION (Xvfb + Chromium CDP + Gunicorn)
# ============================================================
echo "[DOCKER] Memulai virtual display (Xvfb :99)..."
Xvfb :99 -screen 0 1366x768x24 -nolisten tcp &
sleep 1

echo "[DOCKER] Memulai Chromium CDP pada port ${CDP_PORT}..."
"$CHROME_BIN" \
  --remote-debugging-port="$CDP_PORT" \
  --remote-allow-origins=* \
  --user-data-dir="$PROFILE_DIR" \
  --no-sandbox \
  --disable-dev-shm-usage \
  --disable-gpu \
  --no-first-run \
  --no-default-browser-check \
  "about:blank" >/dev/null 2>&1 &

echo "[DOCKER] Menunggu Chromium CDP siap..."
for _ in $(seq 1 20); do
  if curl -fsS "http://127.0.0.1:${CDP_PORT}/json/version" >/dev/null 2>&1; then
    echo "[DOCKER] Chromium CDP aktif di port ${CDP_PORT}."
    break
  fi
  sleep 1
done

echo "[DOCKER] Menjalankan server aplikasi..."
exec "$@"
