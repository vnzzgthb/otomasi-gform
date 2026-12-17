#!/usr/bin/env bash
set -e

cd "$(dirname "$0")"

if [ ! -f ".env" ] && [ -f ".env.example" ]; then
  echo "[INFO] Membuat .env dari .env.example..."
  cp .env.example .env
fi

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

PORT="${PORT:-5000}"
CDP_PORT="${CDP_PORT:-9222}"

if ! command -v cloudflared >/dev/null 2>&1; then
  echo "[ERROR] cloudflared belum terinstall."
  echo "Install di Ubuntu/Debian:"
  echo "  curl -fsSL https://pkg.cloudflare.com/cloudflare-main.gpg | sudo tee /usr/share/keyrings/cloudflare-main.gpg >/dev/null"
  echo "  echo 'deb [signed-by=/usr/share/keyrings/cloudflare-main.gpg] https://pkg.cloudflare.com/cloudflared any main' | sudo tee /etc/apt/sources.list.d/cloudflared.list"
  echo "  sudo apt update && sudo apt install -y cloudflared"
  echo "Install di macOS: brew install cloudflared"
  exit 1
fi

echo "[INFO] Menjalankan Otomasi GForm (Chrome CDP + Flask) di background..."
HOST="127.0.0.1" PORT="$PORT" CDP_PORT="$CDP_PORT" ./start.sh &
APP_PID=$!

cleanup() {
  echo ""
  echo "[INFO] Menghentikan Otomasi GForm (PID ${APP_PID})..."
  kill "$APP_PID" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

for _ in $(seq 1 20); do
  if curl -fsS "http://127.0.0.1:${PORT}/api/health" >/dev/null 2>&1; then
    break
  fi
  sleep 1
done

if [ -n "${CLOUDFLARE_TUNNEL_TOKEN:-}" ]; then
  echo "[INFO] Menghubungkan Cloudflare Tunnel permanen (Token dari .env)..."
  cloudflared tunnel --no-autoupdate run --token "$CLOUDFLARE_TUNNEL_TOKEN"
else
  echo "[INFO] CLOUDFLARE_TUNNEL_TOKEN kosong — menjalankan Quick Tunnel gratis..."
  cloudflared tunnel --url "http://127.0.0.1:${PORT}"
fi
