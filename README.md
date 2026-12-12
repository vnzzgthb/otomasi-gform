# Otomasi Google Form

Aplikasi web lokal & self-hosted untuk mengisi dan mengirim **Google Form** secara otomatis dari file **Excel (`.xlsx` / `.xls`)** menggunakan **Google Chrome / Chromium (CDP)** dan **Playwright**.

Mendukung **Windows**, **Linux (Ubuntu / Debian / Armbian)**, **macOS**, serta **Docker & Docker Compose** (`amd64` & `arm64`: VPS, Raspberry Pi, STB, CasaOS), lengkap dengan **Halaman Login (ID & Password + Multi-User)** dan integrasi **Cloudflare Tunnel + Zero Trust Access**.

---

## Fitur Utama

- **Auto-Scan Field Google Form:** Tempel link Google Form lalu klik **Scan** untuk mendeteksi otomatis seluruh pertanyaan per slide, `entry.xxxx`, tipe field, dan mencocokkan ke kolom Excel.
- **Dukungan Lengkap 12 Tipe Pertanyaan Google Form:**
  - Jawaban singkat (`short_text`) & Paragraf (`paragraph`)
  - Pilihan ganda (`radio`), Kotak centang (`checkbox`), Drop-down (`dropdown`)
  - Upload file / foto (`file`) — otomatis membaca dari folder `foto/` atau path absolut
  - Tanggal (`date`) & Waktu (`time`)
  - Skala linier (`linear_scale`) & Peringkat (`rating`)
  - Kisi pilihan ganda (`grid_radio`) & Petak kotak centang (`grid_checkbox`)
- **Multi-Slide & Kosongkan Draf Otomatis:** Otomatis mengosongkan draf tersimpan, berpindah antar halaman (*Berikutnya / Next*), hingga tombol *Kirim / Submit* dan verifikasi halaman sukses.
- **Progress Real-Time, Jeda (Pause), Berhenti (Stop) & Ulangi Gagal:** Pantau progress live baris demi baris, jeda/lanjutkan atau hentikan eksekusi kapan saja, pilih rentang/centang baris tertentu, serta tombol 1-klik **Ulangi Gagal**.
- **Validasi Pra-Eksekusi (Pre-Check):** Cek link form, status Chrome CDP, kolom Excel, dan ketersediaan file foto sebelum eksekusi dimulai.
- **Galeri Foto (Batch Upload via Browser):** Unggah banyak foto sekaligus langsung dari dashboard ke folder `foto/`.
- **Manajemen Template + Export/Import JSON:** Simpan banyak template mapping lokal dan pindahkan antar perangkat dengan mudah.
- **Riwayat Sesi & Screenshot Error Otomatis:** Simpan riwayat hingga 100 sesi, unduh log CSV per sesi, serta tangkapan layar otomatis saat ada baris yang gagal.
- **Keamanan & Privasi:** Halaman login **ID & Password** dengan manajemen **Multi-User (Admin/Operator)**. Template bawaan dikosongkan dan seluruh data pribadi otomatis diabaikan oleh `.gitignore`.

---

## Pilih Metode Instalasi

| Lingkungan | Rekomendasi Cara Install |
| :--- | :--- |
| **PC / Laptop Windows** | [1. Install di Windows](#1-install-di-windows-lokal) (`install.bat` → `run.bat`) |
| **Linux Desktop / Armbian / Ubuntu / Debian** | [2. Install di Linux / Armbian](#2-install-di-linux-ubuntu--debian--armbian) (`install.sh` → `start.sh`) |
| **macOS** | [3. Install di macOS](#3-install-di-macos) (`install.sh` → `start.sh`) |
| **VPS / STB / CasaOS / Server 24 Jam** | [4. Install dengan Docker Compose](#4-install-dengan-docker--docker-compose-direkomendasikan-untuk-server--armbian--casaos) *(paling mudah & auto-restart)* |
| **Akses Online Aman via Domain Sendiri** | [5. Hubungkan ke Cloudflare Tunnel & Zero Trust](#5-menghubungkan-ke-cloudflare-tunnel--zero-trust-access) |

---

## 1. Install di Windows (Lokal)

### Prasyarat
1. **Python 3.10+** — download di [python.org/downloads](https://www.python.org/downloads/) *(saat install, **wajib centang "Add Python to PATH"**)*.
2. **Google Chrome Desktop**.

### Langkah Instalasi
```powershell
# 1. Clone repository
git clone https://github.com/vnzzgthb/otomasi-gform.git
cd otomasi-gform

# 2. Jalankan installer otomatis (membuat .venv & install semua library)
.\install.bat
```

### Cara Menjalankan
Klik 2x file **`run.bat`** (atau jalankan `.\run.bat` di PowerShell).
- Google Chrome akan terbuka otomatis dengan debugging port `9222`.
- Dashboard akan terbuka otomatis di **http://127.0.0.1:5000**.
- Jika Google Form Anda membutuhkan login Google (misal ada Upload File), login akun Google sekali saja di jendela Chrome yang terbuka.

---

## 2. Install di Linux (Ubuntu / Debian / Armbian)

### Langkah 1 — Install Paket Sistem
```bash
sudo apt update
sudo apt install -y git python3 python3-venv python3-pip curl chromium
```
*(Jika paket `chromium` tidak tersedia di distro Anda, coba `sudo apt install -y chromium-browser` — atau biarkan `install.sh` mengunduh Chromium via Playwright.)*

### Langkah 2 — Clone & Install Aplikasi
```bash
git clone https://github.com/vnzzgthb/otomasi-gform.git
cd otomasi-gform

chmod +x install.sh start.sh start-cloudflare.sh
./install.sh
```

### Langkah 3 — Atur `.env` (Opsional untuk Akses dari PC/HP di Jaringan Lokal)
```bash
cp .env.example .env
```
Edit `.env` (`nano .env`):
- Ubah `HOST=0.0.0.0` agar bisa dibuka dari PC/HP lain lewat `http://<IP-LINUX>:5000`.
- Ubah `APP_USER` & `APP_PASS` sesuai ID dan password yang Anda inginkan.

### Langkah 4 — Jalankan Aplikasi
```bash
./start.sh
```
- `start.sh` otomatis membaca `.env`, mendeteksi Chromium sistem maupun Chromium bawaan Playwright, serta menjalankan mode `--headless=new` secara otomatis jika Linux tanpa GUI/monitor.
- Buka dashboard di browser: **http://127.0.0.1:5000** (atau `http://<IP-LINUX>:5000`).

> **Catatan Linux Server Tanpa GUI:** Jika Google Form Anda membutuhkan **login akun Google (Upload File)**, gunakan **Metode 4 (Docker Compose + noVNC)** di bawah ini agar Anda bisa login Google lewat browser.

---

## 3. Install di macOS

### Prasyarat
- **Python 3.10+** (`brew install python`) dan **Google Chrome**.

### Langkah Instalasi & Jalankan
```bash
git clone https://github.com/vnzzgthb/otomasi-gform.git
cd otomasi-gform

chmod +x install.sh start.sh start-cloudflare.sh
./install.sh
./start.sh
```
Dashboard akan terbuka otomatis di **http://127.0.0.1:5000**.

---

## 4. Install dengan Docker & Docker Compose (Direkomendasikan untuk Server / Armbian / CasaOS)

Tidak perlu install Python atau Chromium secara manual — image Docker sudah mencakup **Python 3.12**, **Chromium (`amd64` & `arm64`)**, **Xvfb**, **Gunicorn**, serta **noVNC** untuk login akun Google.

### Langkah 1 — Clone & Siapkan `.env`
```bash
git clone https://github.com/vnzzgthb/otomasi-gform.git
cd otomasi-gform

cp .env.example .env
nano .env
```
Sesuaikan `APP_USER` dan `APP_PASS` di `.env` (default: `admin` / `gform123`).

### Langkah 2 — Build & Jalankan di Background
```bash
docker compose up -d --build
```
Akses dashboard di: **http://<IP-SERVER>:5000**

Cek log container kapan saja:
```bash
docker compose logs -f
```

Folder data yang otomatis persisten (aman saat restart/update):
- `./data` → `templates_gform.json`, `users.json`, `settings.json`, `run_history.json`
- `./uploads` → file Excel aktif, log CSV per sesi, dan screenshot error
- `./foto` → file foto untuk pertanyaan Upload File
- `./chrome_real_session` → sesi login akun Google Chromium

### Langkah 3 — Login Akun Google di Docker (Wajib jika Form Ada Upload File / Butuh Login)
```bash
# 1. Hentikan container utama sementara agar profil Chrome tidak bentrok
docker compose stop otomasi-gform

# 2. Jalankan mode login noVNC (port 6080)
docker compose --profile login up
```
1. Buka di browser PC/HP Anda: **`http://<IP-SERVER>:6080/vnc.html`**
2. Klik **Connect**, lalu login ke akun Google Anda di jendela Chromium yang muncul.
3. Setelah login selesai, tekan **`Ctrl + C`** di terminal.
4. Hidupkan kembali container utama:
   ```bash
   docker compose up -d
   ```
Sesi login Google kini tersimpan permanen di `./chrome_real_session/`.

> **Keamanan:** Jika server terbuka ke publik, aktifkan `VNC_PASS` di `docker-compose.yml` saat menggunakan `--profile login up`, dan pastikan container `login` dimatikan setelah selesai login.

---

## 5. Menghubungkan ke Cloudflare Tunnel & Zero Trust Access

Agar dashboard bisa diakses dari mana saja melalui domain Anda sendiri (`https://gform.domainanda.com`) tanpa membuka port router/IP publik dan terlindungi autentikasi **Cloudflare Zero Trust**:

### Langkah 1 — Buat Tunnel di Cloudflare Zero Trust
1. Buka **Cloudflare Zero Trust Dashboard** (`https://one.dash.cloudflare.com`).
2. Masuk ke **Networks** → **Tunnels** → **Create a tunnel** → pilih **Cloudflared**.
3. Beri nama tunnel (misal: `otomasi-gform`) lalu **salin Tunnel Token** (`eyJhIjoi...`).
4. Pada tab **Public Hostname**, tambahkan rute:
   - **Subdomain / Domain:** misal `gform.domainanda.com`
   - **Service Type:** `HTTP`
   - **URL:**
     - Jika jalankan via **Docker Compose**: `otomasi-gform:5000`
     - Jika jalankan lokal di **Windows / Linux / macOS**: `127.0.0.1:5000`

### Langkah 2 — Pasang Proteksi Zero Trust Access
1. Di dashboard **Cloudflare Zero Trust**, buka **Access** → **Applications** → **Add an application** → pilih **Self-hosted**.
2. Isi domain `gform.domainanda.com`.
3. Tambahkan Policy **Allow** → Rule **Emails** → masukkan daftar email yang diizinkan mengakses (verifikasi OTP Email / Google Login).

### Langkah 3 — Masukkan Token ke `.env` & Jalankan
Tambahkan token ke file `.env`:
```env
PORT=5000
CLOUDFLARE_TUNNEL_TOKEN=eyJhIjoi...
```
Lalu jalankan sesuai sistem Anda:
- **Docker Compose (VPS / Armbian / CasaOS):**
  ```bash
  docker compose --profile cloudflare up -d --build
  ```
- **Windows:** install `cloudflared` sekali (`winget install --id Cloudflare.cloudflared`), lalu klik 2x **`start-cloudflare.bat`**.
- **Linux / macOS:** install `cloudflared`, lalu jalankan `./start-cloudflare.sh`.

Endpoint healthcheck tersedia di `GET /api/health`.

---

## Login Dashboard (ID & Password)

Secara default, halaman login aktif saat aplikasi dibuka:
- **ID / Username default:** `admin`
- **Password default:** `gform123`

Ubah melalui file `.env`:
```env
AUTH_ENABLED=true
APP_USER=admin
APP_PASS=GantiDenganPasswordKuat123!
```
*(Admin juga dapat menambah akun tambahan dengan role **Admin** atau **Operator** langsung dari menu **Pengaturan & User** di dashboard. Set `AUTH_ENABLED=false` jika ingin menonaktifkan halaman login.)*

---

## Cara Menggunakan Aplikasi

1. **Buat Template & Scan Form:**
   - Klik **+ Baru** pada kartu **1. Template Form**, isi nama template.
   - Tempel **Link Google Form** pada kartu **2. Target Form, Excel & Eksekusi**, lalu klik **Scan** untuk mendeteksi otomatis seluruh field (`entry.xxxx`, tipe pertanyaan, & slide).
2. **Upload Excel & Foto:**
   - Unggah file `.xlsx` / `.xls` Anda.
   - Jika form memiliki pertanyaan **Upload file**, unggah semua foto sekaligus lewat menu **Galeri Foto** di sidebar (atau salin manual ke folder `foto/`), lalu tulis nama filenya di kolom Excel.
3. **Simpan Template & Pre-Check:**
   - Pastikan setiap field sudah terpetakan ke kolom Excel yang benar, klik **Simpan**.
   - Klik **Pre-Check** untuk memvalidasi kelengkapan link, kolom Excel, file foto, dan koneksi Chrome CDP.
4. **Eksekusi:**
   - Klik **Eksekusi Semua Baris** (atau centang/pilih rentang baris tertentu lalu klik **Eksekusi Terpilih**).
   - Gunakan tombol **Jeda** untuk menjeda/melanjutkan sementara atau **Berhenti** untuk menghentikan eksekusi. Jika ada baris gagal, klik **Lihat** untuk melihat screenshot error, lalu klik **Ulangi Gagal** untuk mengulang hanya baris yang gagal.

---

## Cara Update ke Versi Terbaru dari GitHub

### Windows (PowerShell)
```powershell
cd "C:\path\ke\otomasi-gform"
git pull origin main
.\install.bat
```

### Linux / Armbian / macOS
```bash
cd ~/otomasi-gform
git pull origin main
chmod +x install.sh start.sh start-cloudflare.sh docker-entrypoint.sh
./install.sh
```

### Docker Compose
```bash
cd ~/otomasi-gform
git pull origin main
docker compose up -d --build
```
*(Template, data user, foto, riwayat, dan sesi login Chrome Anda tidak akan terhapus saat update.)*

---

## Troubleshooting Umum

- **Linux/Armbian error `No module named pip` saat `./install.sh`:**
  Jalankan `sudo apt update && sudo apt install -y python3-venv python3-pip`, lalu `rm -rf .venv && ./install.sh`.
- **Linux/Armbian muncul `[PERINGATAN] Google Chrome / Chromium tidak ditemukan`:**
  Install Chromium dengan `sudo apt update && sudo apt install -y chromium` (atau `chromium-browser`), lalu jalankan ulang `./start.sh`.
- **Indikator Chrome CDP Offline:**
  Pastikan menjalankan lewat `run.bat` (Windows), `./start.sh` (Linux/macOS), atau `docker compose up -d` (Docker).
- **Tab Chrome crash di Docker:**
  Pastikan `shm_size: "1gb"` tetap terpasang di `docker-compose.yml`.
- **Form meminta login Google di Docker:**
  Jalankan prosedur **Login Akun Google di Docker (noVNC)** pada bagian 4 di atas.
