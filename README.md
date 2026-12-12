# Otomasi Google Form

Aplikasi web lokal & self-hosted untuk mengisi dan mengirim **Google Form** secara otomatis dari file **Excel (`.xlsx` / `.xls`)** menggunakan **Google Chrome / Chromium (CDP)** dan **Playwright**.

Mendukung **Windows**, **macOS**, **Linux Desktop/Server**, serta **Docker & Docker Compose** (termasuk `amd64` & `arm64` seperti VPS, Raspberry Pi, dan STB/CasaOS) lengkap dengan **noVNC** untuk login akun Google di Docker.

---

## Fitur Utama

- **Manajemen Template Mapping + Export/Import JSON:** Simpan, ubah, hapus, export, dan import konfigurasi mapping Google Form (Link Form, slide maksimal, `entry.xxxx` & kolom Excel) secara lokal.
- **Auto-Scan Field Google Form:** Deteksi otomatis daftar pertanyaan, `entry.xxxx`, tipe field, dan nomor slide langsung dari link Google Form, serta auto-match ke kolom Excel.
- **Progress Live, Jeda (Pause) & Ulangi Baris Gagal:** Eksekusi berjalan di background dengan progress bar real-time (aman dari timeout Cloudflare Tunnel), tombol Jeda/Lanjutkan, pilihan rentang/centang baris, serta tombol 1-klik **Ulangi Gagal**.
- **Validasi Pra-Eksekusi (Pre-Check):** Cek kelengkapan link, status Chrome CDP, kecocokan kolom Excel, dan ketersediaan file di folder `foto/` sebelum menjalankan eksekusi.
- **Galeri Foto (Batch Upload via Web UI):** Unggah banyak file/foto sekaligus langsung dari browser ke folder `foto/` — sangat praktis saat berjalan di Linux/Docker.
- **Riwayat Sesi & Screenshot Error Otomatis:** Simpan riwayat setiap eksekusi lengkap dengan unduh CSV per sesi dan tangkapan layar otomatis jika ada baris yang gagal.
- **Multi-User & Role (Admin / Operator):** Halaman login ID & Password dengan manajemen akun tambahan langsung dari menu **Pengaturan & User**.
- **Dukungan Lengkap Tipe Pertanyaan Google Form:**
  - Jawaban singkat (`short_text`) & Paragraf (`paragraph`)
  - Pilihan ganda (`radio`), Kotak centang (`checkbox`), Drop-down (`dropdown`)
  - Upload file / foto (`file`) — otomatis membaca dari folder `foto/` atau path absolut
  - Tanggal (`date`) & Waktu (`time`)
  - Skala linier (`linear_scale`) & Peringkat (`rating`)
  - Kisi pilihan ganda (`grid_radio`) & Petak kotak centang (`grid_checkbox`)
- **Multi-Slide Otomatis:** Otomatis menekan tombol *Berikutnya / Next* antar halaman hingga tombol *Kirim / Submit* dan memverifikasi halaman konfirmasi sukses Google Form.
- **Terhubung ke Chrome/Chromium CDP (Port 9222):** Mendukung Google Form publik maupun Google Form yang mewajibkan login akun Google (misalnya form dengan fitur Upload File).
- **Antarmuka Modern (Frosted Aqua-Teal Glassmorphism):** Mendukung **Light Mode & Dark Mode**, halaman **Login (ID & Password)**, indikator status Chrome CDP live, pratinjau tabel, log layar, serta ekspor log ke **CSV**.
- **Privasi Aman untuk Publik:** Repository ini **tidak menyertakan template bawaan, data Excel, foto, maupun sesi login Chrome**. Semua file pribadi otomatis diabaikan oleh `.gitignore`.

---

## Prasyarat

- **Instalasi Lokal (Windows / macOS / Linux):**
  - **Python 3.10+** — [Download Python](https://www.python.org/downloads/) *(Windows: centang "Add Python to PATH")*
  - **Google Chrome** atau **Chromium**
- **Instalasi Docker (Linux Server / VPS / STB / macOS / Windows):**
  - **Docker** & **Docker Compose** (tidak perlu install Python atau Chrome di host)

---

## Cara Install & Jalankan

### 1. Windows (Local)

```powershell
# 1. Clone repository
git clone https://github.com/<USERNAME>/<NAMA-REPO>.git
cd <NAMA-REPO>

# 2. Jalankan installer otomatis (membuat .venv & install semua library)
.\install.bat
```

Setelah selesai, klik 2x file **`run.bat`** (atau jalankan `.\run.bat` di terminal).
Dashboard akan terbuka otomatis di **http://127.0.0.1:5000**.

---

### 2. Linux & macOS (Local)

Pastikan `google-chrome` atau `chromium` sudah terinstall (contoh di Ubuntu/Debian: `sudo apt update && sudo apt install -y python3-venv chromium curl`).

```bash
# 1. Clone repository
git clone https://github.com/<USERNAME>/<NAMA-REPO>.git
cd <NAMA-REPO>

# 2. Jalankan installer otomatis
chmod +x install.sh start.sh
./install.sh

# 3. Jalankan aplikasi (otomatis mendeteksi GUI Desktop atau Linux Headless)
./start.sh
```

Akses dashboard melalui browser di: **http://127.0.0.1:5000**

> **Catatan Linux Server (Headless tanpa GUI):** `./start.sh` otomatis menjalankan Chromium dengan `--headless=new` dan `--remote-debugging-port=9222`. Jika form Anda membutuhkan login akun Google, gunakan metode **Docker + noVNC** di bawah ini agar Anda bisa login Google lewat browser.

---

### 3. Docker & Docker Compose (Direkomendasikan untuk VPS / Linux Server / CasaOS)

Image Docker sudah mencakup **Python 3.12**, **Chromium (mendukung `amd64` & `arm64`)**, **Xvfb**, **Gunicorn**, serta **noVNC** untuk login akun Google.

```bash
# 1. Clone repository
git clone https://github.com/<USERNAME>/<NAMA-REPO>.git
cd <NAMA-REPO>

# 2. Build dan jalankan container di background
docker compose up -d --build
```

Akses dashboard di: **http://IP-SERVER:5000**

Data tetap aman saat container di-restart karena folder berikut di-mount sebagai volume persisten:
- `./data` → `templates_gform.json` (template tersimpan)
- `./uploads` → file Excel aktif & log CSV
- `./foto` → folder foto/file untuk pertanyaan Upload File
- `./chrome_real_session` → sesi login Google Chromium

#### Login Akun Google di Docker (jika Google Form mewajibkan Login / Upload File)

```bash
# 1. Hentikan dulu container utama agar profil Chrome tidak bentrok
docker compose stop otomasi-gform

# 2. Jalankan mode login noVNC (port 6080)
docker compose --profile login up
```

1. Buka browser di PC/HP Anda: **`http://<IP-SERVER>:6080/vnc.html`**
2. Klik **Connect**, lalu login ke akun Google Anda di jendela Chromium yang tampil.
3. Setelah login selesai, tekan **`Ctrl + C`** di terminal untuk menghentikan container login.
4. Hidupkan kembali container utama:
   ```bash
   docker compose up -d
   ```
Sesi login Google Anda kini aktif dan tersimpan permanen di `./chrome_real_session/`.

> **Keamanan:** Jika server terbuka ke jaringan publik, aktifkan `VNC_PASS` di `docker-compose.yml` sebelum menjalankan `--profile login up`, dan matikan segera container `login` setelah selesai login.

---

### 4. Menghubungkan ke Cloudflare Tunnel & Zero Trust Access

Aplikasi ini menggunakan browser Chromium/Chrome lokal, sehingga **tidak bisa di-deploy ke Cloudflare Pages/Workers** (serverless). Cara resminya adalah memakai **Cloudflare Tunnel (`cloudflared`)** dan melindunginya dengan **Cloudflare Zero Trust Access** agar hanya email/akun tertentu yang bisa membuka dashboard.

#### Langkah 1 — Buat Tunnel di Cloudflare Zero Trust
1. Buka **Cloudflare Zero Trust Dashboard** (`one.dash.cloudflare.com`).
2. Masuk ke menu **Networks** → **Tunnels** → klik **Create a tunnel** → pilih **Cloudflared**.
3. Beri nama tunnel (misal: `otomasi-gform`) lalu **salin Tunnel Token** (`eyJhIjoi...`).
4. Pada tab **Public Hostname**, tambahkan rute:
   - **Subdomain / Domain:** misal `gform.domainanda.com`
   - **Service Type:** `HTTP`
   - **URL:**
     - Jika jalankan lokal di Windows / Linux / macOS: `127.0.0.1:5000`
     - Jika jalankan via Docker Compose: `otomasi-gform:5000`

#### Langkah 2 — Pasang Proteksi Cloudflare Zero Trust Access (Wajib agar Aman!)
1. Di dashboard **Cloudflare Zero Trust**, buka **Access** → **Applications** → **Add an application** → pilih **Self-hosted**.
2. Isi **Application name** (misal: `Otomasi GForm`) dan **Application domain** sesuai hostname di atas (`gform.domainanda.com`).
3. Tambahkan **Policy** (contoh: Action `Allow`, Rule `Emails` → masukkan alamat email Anda/tim yang diizinkan mengakses via OTP Email atau Google Login).
4. Simpan aplikasi. Sekarang setiap orang yang membuka `https://gform.domainanda.com` wajib lolos verifikasi **Cloudflare Zero Trust** terlebih dahulu.

#### Langkah 3 — Isi Token di `.env` & Jalankan
Salin `.env.example` menjadi `.env`, lalu isi `CLOUDFLARE_TUNNEL_TOKEN`:
```env
PORT=5000
CLOUDFLARE_TUNNEL_TOKEN=eyJhIjoi...
```

Lalu jalankan sesuai platform Anda:
- **Docker Compose (VPS / Linux Server / CasaOS):**
  ```bash
  docker compose --profile cloudflare up -d --build
  ```
- **Windows:** klik 2x **`start-cloudflare.bat`** *(install `cloudflared` sekali saja lewat PowerShell: `winget install --id Cloudflare.cloudflared`)*.
- **Linux / macOS:**
  ```bash
  chmod +x start-cloudflare.sh
  ./start-cloudflare.sh
  ```

Endpoint monitoring/healthcheck tersedia di `GET /api/health`.

---

## Login Dashboard (ID & Password)

Secara default, halaman login aktif saat aplikasi dibuka:
- **ID / Username default:** `admin`
- **Password default:** `gform123`

Untuk mengganti ID & Password (atau menonaktifkan login), salin `.env.example` menjadi `.env` lalu ubah nilainya:
```env
AUTH_ENABLED=true
APP_USER=admin
APP_PASS=GantiDenganPasswordKuat123!
```
*(Set `AUTH_ENABLED=false` jika ingin langsung masuk ke dashboard tanpa halaman login.)*

---

## Cara Menggunakan

1. **Buat Template Baru:**
   - Pada kartu **1. Template Form**, klik **+ Baru**, isi **Nama Template** dan **Slide Maks**.
   - Masukkan **Link Google Form** pada kartu **2. Target Form, Excel & Eksekusi**.
2. **Upload File Excel:**
   - Pilih file `.xlsx` atau `.xls` Anda. Daftar kolom Excel otomatis tampil di dropdown mapping.
   - Untuk kolom **Upload file**, letakkan file foto/dokumen di folder `foto/` lalu tuliskan nama filenya di Excel (contoh: `berkas1.jpg`), atau tulis path lengkap file.
3. **Atur Mapping Field (`entry.xxxx`):**
   - Klik **+ Tambah Field**, atur **Slide**, **Entry ID**, **Tipe Field**, dan **Kolom Excel**, lalu klik **Simpan**.
4. **Eksekusi:**
   - Pastikan indikator kiri bawah menunjukkan **Chrome CDP :9222 Aktif**.
   - Klik **Eksekusi Semua Baris**.

### Cara Mendapatkan Entry ID Google Form (`entry.xxxx`)
1. Buka Google Form di browser → klik menu titik tiga (⋮) → **Dapatkan link yang sudah terisi (Get pre-filled link)**.
2. Isi contoh jawaban di setiap pertanyaan → klik **Dapatkan link (Get link)**.
3. Salin link tersebut; kode `entry.123456789` terlihat langsung di parameter URL-nya.

---

## Struktur Folder

```text
.
├── app.py                  # Server Flask & mesin otomasi Playwright CDP
├── templates/
│   └── index.html          # Antarmuka web (Frosted Aqua-Teal Glassmorphism)
├── static/
│   └── styles.css          # Stylesheet Light & Dark Mode
├── uploads/                # File Excel aktif & log CSV (diabaikan oleh git)
├── foto/                   # Folder lampiran foto/file upload (diabaikan oleh git)
├── requirements.txt        # Daftar library Python
├── install.bat / run.bat   # Installer & launcher Windows
├── install.sh / start.sh   # Installer & launcher Linux / macOS
├── start-cloudflare.bat    # Launcher Windows + Cloudflare Tunnel
├── start-cloudflare.sh     # Launcher Linux/macOS + Cloudflare Tunnel
├── Dockerfile              # Multi-arch Docker image (amd64 & arm64)
├── docker-compose.yml      # Service utama + profile login noVNC
├── docker-entrypoint.sh    # Entrypoint Xvfb + Chromium CDP + Gunicorn / noVNC
├── .dockerignore           # Optimasi build Docker
├── .env.example            # Contoh konfigurasi port/path opsional
├── .gitattributes          # Menjaga line-ending LF untuk script Linux (.sh)
└── .gitignore              # Melindungi data pribadi, template & sesi Chrome
```

---

## Troubleshooting

- **Indikator Chrome CDP Offline (Lokal):** Jalankan aplikasi melalui `run.bat` (Windows) atau `./start.sh` (Linux/macOS) agar Chrome terbuka dengan `--remote-debugging-port=9222`.
- **Docker crash `bus error` / tab Chrome crash:** Pastikan `shm_size: "1gb"` tetap terpasang di `docker-compose.yml`.
- **Upload file tidak ditemukan:** Pastikan nama file di kolom Excel sama persis (termasuk huruf besar/kecil di Linux/Docker dan ekstensi file) dengan file di folder `foto/`.
- **Form meminta login Google di Docker:** Jalankan prosedur **Login Akun Google di Docker (noVNC)** di atas.
