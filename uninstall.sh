#!/usr/bin/env bash
set -e

cd "$(dirname "$0")"

echo "============================================================"
echo "  Otomasi Google Form - Uninstaller (Linux / macOS / Docker)"
echo "============================================================"

run_as_root() {
  if [ "$(id -u)" -eq 0 ]; then
    "$@"
  elif command -v sudo >/dev/null 2>&1; then
    sudo "$@"
  else
    return 1
  fi
}

echo "[1/4] Menghentikan layanan auto-start systemd (jika ada)..."
if [ "$(uname -s)" = "Linux" ] && command -v systemctl >/dev/null 2>&1 && [ -d "/run/systemd/system" ]; then
  run_as_root systemctl disable --now otomasi-gform.service >/dev/null 2>&1 || true
  run_as_root systemctl disable --now otomasi-gform-cloudflare.service >/dev/null 2>&1 || true
  run_as_root rm -f /etc/systemd/system/otomasi-gform.service /etc/systemd/system/otomasi-gform-cloudflare.service || true
  run_as_root systemctl daemon-reload >/dev/null 2>&1 || true
fi

echo "[2/4] Menghentikan proses aplikasi & container Docker (jika ada)..."
pkill -f "app.py" 2>/dev/null || true
pkill -f "chrome_real_session" 2>/dev/null || true
if command -v docker >/dev/null 2>&1 && [ -f "docker-compose.yml" ]; then
  docker compose --profile cloudflare down --rmi local 2>/dev/null || docker compose down 2>/dev/null || true
fi

echo "[3/4] Menghapus virtual environment (.venv) & file log sementara..."
rm -rf .venv app.log cloudflare.log chrome_cdp_error.log crash_log.txt __pycache__

echo "[4/4] Data pribadi (folder data/, uploads/, foto/, chrome_real_session/, .env)"
read -r -p "Hapus juga seluruh data pribadi & sesi login? (y/N): " CONFIRM
case "$CONFIRM" in
  y|Y)
    rm -rf data user_data chrome_real_session .env .secret_key docker-compose.override.yml templates_gform.json users.json settings.json run_history.json
    find uploads -mindepth 1 ! -name '.gitkeep' -exec rm -rf {} + 2>/dev/null || true
    find foto -mindepth 1 ! -name '.gitkeep' -exec rm -rf {} + 2>/dev/null || true
    echo "      Seluruh data pribadi & sesi login dihapus."
    ;;
  *)
    echo "      Data pribadi & sesi login tetap dipertahankan."
    ;;
esac

echo ""
echo "============================================================"
echo "  [SELESAI] Uninstall selesai!"
echo "  Jika ingin menghapus folder project sepenuhnya, jalankan:"
echo "    cd .. && rm -rf \"$(basename "$(pwd)")\""
echo "============================================================"
