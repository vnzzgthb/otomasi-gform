#!/usr/bin/env bash
set -e

cd "$(dirname "$0")"

echo "============================================================"
echo "  Otomasi GForm - Installer 1x Klik (VPS Docker + Traefik)"
echo "============================================================"

run_as_root() {
  if [ "$(id -u)" -eq 0 ]; then
    "$@"
  elif command -v sudo >/dev/null 2>&1; then
    sudo "$@"
  else
    echo "[ERROR] Perlu akses root atau sudo untuk menginstall Docker/Traefik."
    exit 1
  fi
}

# Helper aman membaca & menulis .env (tahan spasi, karakter khusus !&$|, komentar inline, dan CRLF Windows)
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

set_env_var() {
  local key="$1"
  local val="$2"
  local tmp_env=".env.tmp.$$"
  if [ -f ".env" ]; then
    grep -v "^${key}=" .env > "$tmp_env" 2>/dev/null || true
  else
    : > "$tmp_env"
  fi
  printf '%s=%s\n' "$key" "$val" >> "$tmp_env"
  mv "$tmp_env" .env
}

# 1. Pastikan curl tersedia & install Docker + Compose plugin jika belum ada
echo "[1/5] Memeriksa Docker & Docker Compose..."
if ! command -v curl >/dev/null 2>&1 && command -v apt-get >/dev/null 2>&1; then
  run_as_root apt-get update -qq
  run_as_root apt-get install -y --no-install-recommends curl ca-certificates
fi

if ! command -v docker >/dev/null 2>&1; then
  echo "      Docker belum terinstall -> menginstall Docker otomatis..."
  curl -fsSL https://get.docker.com | run_as_root sh
  run_as_root systemctl enable --now docker >/dev/null 2>&1 || true
  if [ -n "${SUDO_USER:-}" ]; then
    run_as_root usermod -aG docker "$SUDO_USER" 2>/dev/null || true
  elif [ "$(id -u)" -ne 0 ]; then
    run_as_root usermod -aG docker "$(id -un)" 2>/dev/null || true
  fi
  echo "      Docker berhasil terinstall."
else
  echo "      Docker sudah terinstall."
fi

DOCKER_CMD="docker"
if ! docker info >/dev/null 2>&1; then
  DOCKER_CMD="run_as_root docker"
fi

if ! $DOCKER_CMD compose version >/dev/null 2>&1; then
  echo "      Menginstall plugin docker-compose..."
  if command -v apt-get >/dev/null 2>&1; then
    run_as_root apt-get update -qq
    run_as_root apt-get install -y --no-install-recommends docker-compose-plugin
  else
    echo "[ERROR] Plugin 'docker compose' tidak ditemukan. Install docker-compose-plugin terlebih dahulu."
    exit 1
  fi
fi

# 2. Siapkan .env
echo "[2/5] Menyiapkan konfigurasi .env..."
FRESH_ENV=0
if [ ! -f ".env" ] && [ -f ".env.example" ]; then
  cp .env.example .env
  FRESH_ENV=1
fi
touch .env

load_env_safe

# Input interaktif jika belum diisi di .env
if [ -z "${TRAEFIK_DOMAIN:-}" ]; then
  read -r -p "Masukkan Domain aplikasi (contoh: gform.domainanda.com): " TRAEFIK_DOMAIN || true
  TRAEFIK_DOMAIN="$(printf '%s' "$TRAEFIK_DOMAIN" | sed -E 's|^https?://||; s|/.*$||' | tr -d '[:space:]')"
  if [ -z "$TRAEFIK_DOMAIN" ]; then
    echo "[ERROR] Domain wajib diisi untuk routing HTTPS Traefik (isi TRAEFIK_DOMAIN di .env jika menjalankan via nohup)."
    exit 1
  fi
  set_env_var "TRAEFIK_DOMAIN" "$TRAEFIK_DOMAIN"
  export TRAEFIK_DOMAIN
fi

if [ "${APP_PASS:-gform123}" = "gform123" ]; then
  read -r -p "Password Admin baru [Enter untuk biarkan default 'gform123']: " INPUT_PASS || true
  if [ -n "${INPUT_PASS:-}" ]; then
    set_env_var "APP_PASS" "$INPUT_PASS"
    export APP_PASS="$INPUT_PASS"
  fi
fi

# 3. Cek Traefik -> jika belum ada, otomatis install & jalankan Traefik v3 (HTTPS Let's Encrypt)
echo "[3/5] Memeriksa Traefik Reverse Proxy..."
EXISTING_TRAEFIK="$($DOCKER_CMD ps --format '{{.Names}} {{.Image}}' | grep -i 'traefik' | head -n 1 | awk '{print $1}' || true)"

if [ -n "$EXISTING_TRAEFIK" ]; then
  echo "      Traefik sudah berjalan (container: ${EXISTING_TRAEFIK})."
  if [ -z "${TRAEFIK_NETWORK:-}" ]; then
    DETECTED_NET="$($DOCKER_CMD inspect -f '{{range $k, $v := .NetworkSettings.Networks}}{{$k}} {{end}}' "$EXISTING_TRAEFIK" 2>/dev/null | awk '{print $1}' || true)"
    TRAEFIK_NETWORK="${DETECTED_NET:-traefik}"
    set_env_var "TRAEFIK_NETWORK" "$TRAEFIK_NETWORK"
    export TRAEFIK_NETWORK
  fi
  TRAEFIK_ARGS="$($DOCKER_CMD inspect -f '{{range .Args}}{{println .}}{{end}}' "$EXISTING_TRAEFIK" 2>/dev/null || true)"
  TRAEFIK_STATIC_CFG="$($DOCKER_CMD exec "$EXISTING_TRAEFIK" sh -c 'cat /etc/traefik/traefik.yml /etc/traefik/traefik.toml /traefik.yml 2>/dev/null' 2>/dev/null || true)"
  DETECTED_RESOLVER="$(printf '%s\n' "$TRAEFIK_ARGS" | sed -nE 's/^--certificatesresolvers\.([^.=]+)\..*/\1/p' | head -n 1 || true)"
  if [ -z "$DETECTED_RESOLVER" ] && [ -n "$TRAEFIK_STATIC_CFG" ]; then
    DETECTED_RESOLVER="$(printf '%s\n' "$TRAEFIK_STATIC_CFG" | awk '/certificatesResolvers:/{f=1;next} f && /^  [A-Za-z0-9_-]+:/{gsub(/[: ]/,""); print; exit}' || true)"
  fi
  # Jika di .env belum diset (atau terlanjur 'letsencrypt' padahal Traefik eksisting tidak punya resolver), sesuaikan otomatis
  if [ -n "$DETECTED_RESOLVER" ]; then
    if [ -z "${TRAEFIK_CERT_RESOLVER:-}" ]; then
      TRAEFIK_CERT_RESOLVER="$DETECTED_RESOLVER"
      set_env_var "TRAEFIK_CERT_RESOLVER" "$TRAEFIK_CERT_RESOLVER"
      export TRAEFIK_CERT_RESOLVER
    fi
  else
    if [ "${TRAEFIK_CERT_RESOLVER:-}" = "letsencrypt" ]; then
      TRAEFIK_CERT_RESOLVER=""
      set_env_var "TRAEFIK_CERT_RESOLVER" ""
      export TRAEFIK_CERT_RESOLVER
    fi
  fi
  if [ -z "${TRAEFIK_HTTP_ENTRYPOINT:-}" ] && [ -n "$TRAEFIK_ARGS" ]; then
    DETECTED_HTTP_EP="$(printf '%s\n' "$TRAEFIK_ARGS" | sed -nE 's/^--entrypoints\.([^.=]+)\.address=.*:80([^0-9]|$).*/\1/p' | head -n 1 || true)"
    if [ -n "$DETECTED_HTTP_EP" ]; then
      TRAEFIK_HTTP_ENTRYPOINT="$DETECTED_HTTP_EP"
      set_env_var "TRAEFIK_HTTP_ENTRYPOINT" "$TRAEFIK_HTTP_ENTRYPOINT"
      export TRAEFIK_HTTP_ENTRYPOINT
    fi
  fi
  if [ -z "${TRAEFIK_ENTRYPOINT:-}" ] && [ -n "$TRAEFIK_ARGS" ]; then
    DETECTED_EP="$(printf '%s\n' "$TRAEFIK_ARGS" | sed -nE 's/^--entrypoints\.([^.=]+)\.address=.*:443.*/\1/p' | head -n 1 || true)"
    if [ -n "$DETECTED_EP" ]; then
      TRAEFIK_ENTRYPOINT="$DETECTED_EP"
      set_env_var "TRAEFIK_ENTRYPOINT" "$TRAEFIK_ENTRYPOINT"
      export TRAEFIK_ENTRYPOINT
    fi
  fi
  echo "      Network: ${TRAEFIK_NETWORK} | HTTP: ${TRAEFIK_HTTP_ENTRYPOINT:-web} | HTTPS: ${TRAEFIK_ENTRYPOINT:-websecure} | Resolver: ${TRAEFIK_CERT_RESOLVER:-tanpa-certresolver (Cloudflare/Default TLS)}"
else
  echo "      Traefik belum ditemukan -> menginstall Traefik v3 + Auto SSL (Let's Encrypt)..."
  TRAEFIK_NETWORK="${TRAEFIK_NETWORK:-traefik}"
  TRAEFIK_CERT_RESOLVER="${TRAEFIK_CERT_RESOLVER:-letsencrypt}"
  set_env_var "TRAEFIK_NETWORK" "$TRAEFIK_NETWORK"
  set_env_var "TRAEFIK_CERT_RESOLVER" "$TRAEFIK_CERT_RESOLVER"
  export TRAEFIK_NETWORK TRAEFIK_CERT_RESOLVER

  if [ -z "${TRAEFIK_ACME_EMAIL:-}" ]; then
    read -r -p "Masukkan Email untuk sertifikat SSL Let's Encrypt: " TRAEFIK_ACME_EMAIL || true
    TRAEFIK_ACME_EMAIL="$(printf '%s' "${TRAEFIK_ACME_EMAIL:-}" | tr -d '[:space:]')"
    if [ -z "$TRAEFIK_ACME_EMAIL" ]; then
      TRAEFIK_ACME_EMAIL="admin@${TRAEFIK_DOMAIN}"
    fi
    set_env_var "TRAEFIK_ACME_EMAIL" "$TRAEFIK_ACME_EMAIL"
    export TRAEFIK_ACME_EMAIL
  fi

  $DOCKER_CMD network inspect "$TRAEFIK_NETWORK" >/dev/null 2>&1 || $DOCKER_CMD network create "$TRAEFIK_NETWORK" >/dev/null

  TRAEFIK_DIR="/opt/traefik-otomasi"
  run_as_root mkdir -p "${TRAEFIK_DIR}/letsencrypt"
  run_as_root touch "${TRAEFIK_DIR}/letsencrypt/acme.json"
  run_as_root chmod 600 "${TRAEFIK_DIR}/letsencrypt/acme.json"

  TMP_T="$(mktemp)"
  cat > "$TMP_T" <<EOF
services:
  traefik:
    image: traefik:v3.2
    container_name: traefik
    restart: unless-stopped
    security_opt:
      - no-new-privileges:true
    ports:
      - "80:80"
      - "443:443"
    command:
      - "--providers.docker=true"
      - "--providers.docker.exposedbydefault=false"
      - "--providers.docker.network=${TRAEFIK_NETWORK}"
      - "--entrypoints.web.address=:80"
      - "--entrypoints.web.http.redirections.entrypoint.to=websecure"
      - "--entrypoints.web.http.redirections.entrypoint.scheme=https"
      - "--entrypoints.websecure.address=:443"
      - "--certificatesresolvers.letsencrypt.acme.httpchallenge=true"
      - "--certificatesresolvers.letsencrypt.acme.httpchallenge.entrypoint=web"
      - "--certificatesresolvers.letsencrypt.acme.email=${TRAEFIK_ACME_EMAIL}"
      - "--certificatesresolvers.letsencrypt.acme.storage=/letsencrypt/acme.json"
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock:ro
      - ./letsencrypt:/letsencrypt
    networks:
      - ${TRAEFIK_NETWORK}

networks:
  ${TRAEFIK_NETWORK}:
    external: true
EOF
  run_as_root cp "$TMP_T" "${TRAEFIK_DIR}/docker-compose.yml"
  rm -f "$TMP_T"
  (cd "$TRAEFIK_DIR" && $DOCKER_CMD compose up -d)
  echo "      Traefik v3 aktif pada port 80/443 (SSL otomatis untuk ${TRAEFIK_DOMAIN})."
fi

# Pastikan network eksternal ada
$DOCKER_CMD network inspect "${TRAEFIK_NETWORK}" >/dev/null 2>&1 || $DOCKER_CMD network create "${TRAEFIK_NETWORK}" >/dev/null

# Auto-tuning sesuai RAM VPS agar tidak pernah kehabisan RAM (OOM bisa membunuh sshd)
TOTAL_MEM_MB="$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo 2>/dev/null || echo 2048)"
if ! grep -q "^MEM_LIMIT=" .env 2>/dev/null; then
  set_env_var "MEM_LIMIT" "$((TOTAL_MEM_MB * 65 / 100))m"
fi
if ! grep -q "^MAX_CONCURRENT_RUNS=" .env 2>/dev/null || [ "$FRESH_ENV" -eq 1 ]; then
  if [ "$TOTAL_MEM_MB" -le 2600 ]; then
    set_env_var "MAX_CONCURRENT_RUNS" "2"
    echo "      RAM VPS terdeteksi ${TOTAL_MEM_MB} MB -> set awal MAX_CONCURRENT_RUNS=2 (bisa diubah manual di .env)."
  elif [ "$TOTAL_MEM_MB" -le 5000 ]; then
    set_env_var "MAX_CONCURRENT_RUNS" "5"
  else
    set_env_var "MAX_CONCURRENT_RUNS" "10"
  fi
fi

# 4. Pasang override Traefik & kunci port 5000 hanya di localhost (akses publik lewat Traefik)
echo "[4/5] Memasang docker-compose.override.yml untuk Traefik..."
set_env_var "BIND_HOST" "127.0.0.1"
cp docker-compose.traefik.yml docker-compose.override.yml
if [ -n "${TRAEFIK_CERT_RESOLVER:-}" ]; then
  awk -v r="${TRAEFIK_CERT_RESOLVER}" '
    { print }
    /\.tls=true"/ {
      print "      - \"traefik.http.routers.${TRAEFIK_ROUTER_NAME:-otomasi-gform}.tls.certresolver=" r "\""
    }
  ' docker-compose.traefik.yml > docker-compose.override.yml
fi
mkdir -p data uploads foto chrome_real_session

echo "[5/5] Menyiapkan & menjalankan container Otomasi GForm..."
GHCR_IMAGE="${GFORM_IMAGE:-${GHCR_IMAGE:-ghcr.io/vnzzgthb/otomasi-gform:latest}}"
# Jalur utama: unduh image jadi dari GitHub (tanpa build di VPS -> ringan, aman untuk disk lambat)
if [ "${FORCE_LOCAL_BUILD:-false}" != "true" ] && $DOCKER_CMD pull "$GHCR_IMAGE"; then
  echo "      Image jadi berhasil diunduh, build lokal dilewati."
else
  echo "      Image jadi tidak tersedia -> build lokal (dibatasi agar SSH tetap jalan)..."
  # Batasi resource build di level dockerd: sisakan 1 core & ~40% RAM untuk sshd/Traefik
  NPROC="$(nproc 2>/dev/null || echo 1)"
  if [ "$NPROC" -ge 2 ]; then CPUSET="0-$((NPROC - 2))"; else CPUSET="0"; fi
  BUILD_MEM_MB=$((TOTAL_MEM_MB * 60 / 100))
  echo "      Build dibatasi: CPU core ${CPUSET} dari ${NPROC}, RAM ${BUILD_MEM_MB} MB"
  if ! DOCKER_BUILDKIT=0 $DOCKER_CMD build --memory="${BUILD_MEM_MB}m" --cpuset-cpus="$CPUSET" -t "$GHCR_IMAGE" .; then
    echo "      Builder lama tidak tersedia -> pakai BuildKit standar..."
    $DOCKER_CMD build -t "$GHCR_IMAGE" .
  fi
fi
$DOCKER_CMD compose up -d --no-build

echo ""
echo "============================================================"
echo "  [SELESAI] Otomasi GForm + Docker + Traefik aktif!"
echo "  URL Aplikasi : https://${TRAEFIK_DOMAIN}"
echo "  Cek Status   : docker compose ps"
echo "  Cek Log      : docker compose logs -f otomasi-gform"
echo "  Update nanti : git pull origin main && ./install-docker-traefik.sh"
echo "  Pastikan DNS A-Record '${TRAEFIK_DOMAIN}' mengarah ke IP VPS ini."
echo "============================================================"
