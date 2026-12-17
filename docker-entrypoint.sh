#!/usr/bin/env bash
set -e

CDP_PORT="${CDP_PORT:-9222}"
PROFILE_DIR="/app/chrome_real_session"
CHROME_BIN="${CHROME_PATH:-$(command -v chromium || command -v chromium-browser || command -v google-chrome || command -v google-chrome-stable || true)}"

mkdir -p /app/data /app/uploads /app/foto "$PROFILE_DIR"

# Bersihkan lock Chromium bekas crash & hapus cookie profil induk agar tidak pernah bocor lintas akun
rm -f "$PROFILE_DIR/SingletonLock" "$PROFILE_DIR/SingletonSocket" "$PROFILE_DIR/SingletonCookie" \
      "$PROFILE_DIR/Default/Cookies" "$PROFILE_DIR/Default/Cookies-journal" \
      "$PROFILE_DIR/Default/Network/Cookies" "$PROFILE_DIR/Default/Network/Cookies-journal" 2>/dev/null || true

if [ -z "$CHROME_BIN" ] || [ ! -x "$CHROME_BIN" ]; then
  echo "[ERROR] Binary Chromium/Chrome tidak ditemukan di container."
  exit 1
fi

export DISPLAY=:99

echo "[DOCKER] Memulai virtual display (Xvfb :99 1024x640)..."
rm -f /tmp/.X99-lock /tmp/.X11-unix/X99 2>/dev/null || true
Xvfb :99 -screen 0 1024x640x24 -nolisten tcp >/dev/null 2>&1 &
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
  --disable-blink-features=AutomationControlled \
  --disable-extensions \
  --disable-sync \
  --disable-translate \
  --disable-background-networking \
  --disable-component-update \
  --disable-default-apps \
  --mute-audio \
  --no-pings \
  --disk-cache-size=16777216 \
  --media-cache-size=1 \
  --disable-breakpad \
  --disable-domain-reliability \
  --disable-client-side-phishing-detection \
  --num-raster-threads=1 \
  --disable-accelerated-2d-canvas \
  --disable-features=Translate,BackForwardCache,MediaRouter \
  --window-size=1024,640 \
  "about:blank" >/dev/null 2>&1 &

echo "[DOCKER] Menunggu Chromium CDP siap..."
for _ in $(seq 1 20); do
  if curl -fsS "http://127.0.0.1:${CDP_PORT}/json/version" >/dev/null 2>&1; then
    echo "[DOCKER] Chromium CDP aktif di port ${CDP_PORT}."
    break
  fi
  sleep 1
done

echo "[DOCKER] Menjalankan server aplikasi pada port ${PORT:-5000}..."
exec "$@"
