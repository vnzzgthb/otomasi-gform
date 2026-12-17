FROM python:3.12-slim

# System deps: Chromium (mendukung linux/amd64 & linux/arm64), Xvfb (virtual display 1024x640)
# ForceIPv4 mencegah timeout IPv6 ke deb.debian.org yang bisa bikin apt-get macet 30+ menit di VPS
# dpkg tanpa fsync + tanpa doc/man/locale -> IO disk VPS jauh lebih ringan saat build
ENV DEBIAN_FRONTEND=noninteractive PIP_DISABLE_PIP_VERSION_CHECK=1
RUN echo 'force-unsafe-io' > /etc/dpkg/dpkg.cfg.d/02-unsafe-io \
    && printf 'path-exclude=/usr/share/doc/*\npath-exclude=/usr/share/man/*\npath-exclude=/usr/share/info/*\npath-exclude=/usr/share/locale/*\n' > /etc/dpkg/dpkg.cfg.d/01-nodoc \
    && apt-get -o Acquire::ForceIPv4=true -o Acquire::Retries=3 update \
    && apt-get -o Acquire::ForceIPv4=true -o Acquire::Retries=3 install -y --no-install-recommends \
    ca-certificates \
    curl \
    chromium \
    xvfb \
    procps \
    fonts-liberation \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install Python dependencies (wheel/binary only agar ringan & cepat) + Gunicorn
COPY requirements.txt .
RUN pip install --no-cache-dir --prefer-binary -r requirements.txt "gunicorn>=22.0.0"

# Salin source aplikasi
COPY . .

# Normalisasi line-ending LF & siapkan direktori runtime
RUN sed -i 's/\r$//' /app/docker-entrypoint.sh /app/start.sh /app/install.sh /app/start-cloudflare.sh 2>/dev/null || true \
    && chmod +x /app/docker-entrypoint.sh /app/start.sh /app/install.sh /app/start-cloudflare.sh \
    && mkdir -p /app/data /app/uploads /app/foto /app/chrome_real_session

ENV HOST=0.0.0.0 \
    PORT=5000 \
    CDP_PORT=9222 \
    DATA_DIR=/app/data \
    CHROME_PATH=/usr/bin/chromium \
    TZ=Asia/Jakarta \
    PYTHONUNBUFFERED=1

LABEL org.opencontainers.image.title="Otomasi GForm" \
      org.opencontainers.image.description="Otomasi pengisian Google Form multi-slide & upload file dari Excel" \
      org.opencontainers.image.source="https://github.com/vnzzgthb/otomasi-gform" \
      icon="https://raw.githubusercontent.com/vnzzgthb/otomasi-gform/main/static/icon.svg"

EXPOSE 5000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS http://127.0.0.1:5000/api/health || exit 1

ENTRYPOINT ["/app/docker-entrypoint.sh"]
CMD ["gunicorn", "--bind", "0.0.0.0:5000", "--workers", "1", "--threads", "8", "--timeout", "600", "--chdir", "/app", "app:app"]
