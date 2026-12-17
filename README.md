# Otomasi Google Form (Multi-Slide, Upload Foto, Live Chrome & Multi-User)

Aplikasi web berbasis **Python (Flask) + Playwright Chrome CDP** untuk mengisi ribuan baris **Google Form** secara otomatis langsung dari file **Excel (`.xlsx` / `.xls`)** — termasuk form multi-halaman (*multi-slide*) dan pertanyaan **Upload File / Foto (Google Drive Picker)**.

Dilengkapi **Layar Live Chrome Interaktif** (bisa diklik, disentuh, *swipe*, dan diketik langsung dari HP maupun Laptop lewat 1 port saja), serta sistem **Multi-User (Admin & Operator)** lengkap dengan masa berlaku akun (harian / *Lifetime*), ruang data terpisah per akun, anti *sharing* akun, dan **Backup/Restore `.zip` 1x klik**.

> **Privasi & Keamanan:** Repositori ini tidak menyimpan data pribadi, template bawaan, Excel, foto, maupun cookie Google. Seluruh file data & konfigurasi rahasia (`.env`, `.secret_key`, `users.json`, `user_data/`) otomatis diabaikan dari Git.

---

## Daftar Isi

1. [Fitur Utama](#1-fitur-utama)
2. [Pilih Metode Instalasi & Spek Server/VPS](#2-pilih-metode-instalasi--spek-servervps)
3. [Panduan Install di Windows (PC / Laptop) — Tanpa Ribet](#3-panduan-install-di-windows-pc--laptop--tanpa-ribet)
4. [Panduan Install di Linux / Ubuntu / Debian / Armbian / STB / macOS](#4-panduan-install-di-linux--ubuntu--debian--armbian--stb--macos)
5. [Panduan Install di Docker & CasaOS (Tanpa Build Berat)](#5-panduan-install-di-docker--casaos-tanpa-build-berat)
6. [Panduan Install 1x Klik di VPS Publik (Docker + Traefik HTTPS SSL)](#6-panduan-install-1x-klik-di-vps-publik-docker--traefik-https-ssl)
7. [Cara Online-kan ke Internet dengan Cloudflare Tunnel (Gratis)](#7-cara-online-kan-ke-internet-dengan-cloudflare-tunnel-gratis)
8. [Tutorial Pemakaian Lengkap untuk Pemula (Dari Nol Sampai Jalan)](#8-tutorial-pemakaian-lengkap-untuk-pemula-dari-nol-sampai-jalan)
9. [Penjelasan File `.env` (Bahasa Mudah)](#9-penjelasan-file-env-bahasa-mudah)
10. [Solusi Masalah Umum (Troubleshooting / FAQ)](#10-solusi-masalah-umum-troubleshooting--faq)

---

## 1. Fitur Utama

- **Mendukung 12 Tipe Pertanyaan Google Form:** Jawaban singkat, Paragraf, Pilihan ganda (*Radio*), Kotak centang (*Checkbox*), *Drop-down*, **Upload File / Foto**, Tanggal, Waktu, Skala linier, Peringkat (*Rating*), Kisi pilihan ganda, dan Petak kotak centang.
- **Auto-Scan Link Google Form:** Tempel link Google Form → klik **Scan** → seluruh daftar pertanyaan, nomor halaman (*slide*), dan kode `entry.xxxx` terdeteksi otomatis lalu dicocokkan ke kolom Excel Anda.
- **Deteksi Cerdas Login Google:**
  - **Form Publik (Tanpa Login):** Langsung jalan otomatis mengisi semua baris tanpa perlu login akun Google.
  - **Form Wajib Login / Ada Upload File:** Jika lupa login Google, aplikasi otomatis **memberi peringatan & berhenti seketika** agar tidak membuang waktu, lengkap dengan tombol pintas menuju menu **Login Google**.
  - **Keamanan Publik:** Sesi login akun Google disimpan sementara di memori per akun dan **otomatis dihapus** saat user *Logout* atau sesi habis (aman dipakai di link publik).
- **Layar Live Chrome Interaktif (1 Port `5000` Saja):** Pantau atau klik browser langsung dari HP/Laptop tanpa perlu VNC atau port tambahan — 100% kompatibel dengan **Traefik**, **CasaOS**, dan **Cloudflare Tunnel**.
- **Siap Dipakai Pribadi Maupun Dijual (Multi-User SaaS):**
  - Setiap akun memiliki memori sendiri (template, Excel aktif, galeri foto, dan riwayat CSV tidak bercampur antar user).
  - Bisa jalan **paralel bersamaan** antar user.
  - Masa berlaku akun Operator bisa diatur bebas (misal `1`, `7`, `30` hari, atau `0` = *Lifetime*) dan otomatis terhapus saat kedaluwarsa.
  - Anti *account-sharing* (1 akun Operator hanya aktif di 1 perangkat pada waktu bersamaan) + fitur ubah password mandiri + **Backup & Restore `.zip`** untuk pindah VPS dengan mudah.

---

## 2. Pilih Metode Instalasi & Spek Server/VPS

Bingung harus pilih cara install yang mana? Cocokkan dengan perangkat yang Anda punya:

| Perangkat Anda | Metode Paling Cocok | File yang Dijalankan | Kelebihan Utama |
| :--- | :--- | :--- | :--- |
| **PC / Laptop Windows** | Windows 1x Klik | `install.bat` lalu `run.bat` | Tinggal klik 2x, memakai Chrome/Edge di PC |
| **STB Armbian / Mini PC Linux / VPS Khusus 1 Aplikasi** | Native Linux (`systemd`) | `./install.sh` | **Paling hemat RAM** (tanpa overhead Docker), otomatis nyala saat mati lampu/reboot |
| **CasaOS / ZimaOS / NAS** | Import Compose CasaOS | `docker-compose.yml` | Tinggal *copy-paste* di Web UI CasaOS, ikon muncul & langsung tarik image jadi |
| **Server Docker Biasa** | Docker Compose | `docker compose pull && docker compose up -d` | Tidak perlu *build* lokal, selesai dalam ~1 menit |
| **VPS Publik dengan Domain HTTPS** | VPS Docker + Traefik | `./install-docker-traefik.sh` | **1x klik**: otomatis install Docker, Traefik SSL HTTPS, & tarik image jadi dari GitHub |

### Rekomendasi Spek VPS (Jika Dipakai Banyak Orang / Dijual)

> **Syarat Penting VPS:** Pilih VPS dengan tipe virtualisasi **KVM** dan penyimpanan **SSD / NVMe yang sehat** (hindari VPS dengan disk HDD lambat).

| Skala Pemakaian | Eksekusi Paralel Bersamaan | Total Akun Terdaftar | Spek VPS yang Disarankan |
| :--- | :--- | :--- | :--- |
| **Pribadi / Tes** | 1–2 user jalan bareng | s.d. 15 akun | **2 vCPU · 2 GB RAM** (+ Swap 2 GB) · 20 GB NVMe |
| **Jualan Awal (Rekomendasi)** | 4–6 user jalan bareng | 30–60 akun | **4 vCPU · 4 GB RAM** · 40 GB NVMe |
| **Jualan Ramai** | 10–15 user jalan bareng | 100–200 akun | **4–8 vCPU · 8 GB RAM** · 60–80 GB NVMe |
| **Skala Besar** | 20–30 user jalan bareng | 250+ akun | **8 vCPU · 16 GB RAM** · 100 GB NVMe |

---

## 3. Panduan Install di Windows (PC / Laptop) — Tanpa Ribet

Cocok untuk pemula yang menjalankan aplikasi langsung di laptop/komputer Windows 10 atau Windows 11.

### Tahap 1: Pasang Python (Cukup Sekali Seumur Hidup)
1. Unduh **Python 3.11 atau 3.12** dari situs resmi: https://www.python.org/downloads/
2. Buka installer Python yang baru diunduh.
3. **WAJIB CENTANG** kotak **`Add Python.exe to PATH`** di bagian paling bawah jendela installer, lalu klik **Install Now**.
4. *(Disarankan)* Pastikan di PC sudah terpasang **Google Chrome** atau **Microsoft Edge** (jika belum ada, installer akan otomatis mengunduhkan Chromium).

### Tahap 2: Unduh Aplikasi Ini
Pilih salah satu cara paling mudah:
- **Cara Tanpa Git (Paling Mudah untuk Pemula):**
  1. Buka halaman GitHub: https://github.com/vnzzgthb/otomasi-gform
  2. Klik tombol hijau **`<> Code`** → klik **`Download ZIP`**.
  3. Klik kanan file ZIP tersebut → **Extract All** (misalnya ke `C:\otomasi-gform`).
- **Cara Pakai Git (Jika Sudah Punya Git):**
  ```powershell
  git clone https://github.com/vnzzgthb/otomasi-gform.git
  cd otomasi-gform
  ```

### Tahap 3: Install & Jalankan (Tinggal Klik 2x)
1. Buka folder `otomasi-gform`, lalu klik 2x file **`install.bat`**.
   - Tunggu sampai muncul tulisan **`[SELESAI] Instalasi berhasil!`**.
   - Proses ini otomatis membuat folder `.venv`, menginstall semua kebutuhan Python, dan membuat file pengaturan **`.env`** beserta `SECRET_KEY` acak.
2. **(Penting)** Ubah password login Admin Anda:
   - Klik kanan file **`.env`** → **Open with** → **Notepad**.
   - Cari baris `APP_USER=admin` dan `APP_PASS=gform123`, ganti `gform123` menjadi password rahasia Anda, lalu tekan **Ctrl + S** (Save).
3. Klik 2x file **`run.bat`**.
   - Browser akan otomatis terbuka ke alamat **`http://127.0.0.1:5000`**.
   - Login memakai `APP_USER` dan `APP_PASS` yang tadi Anda atur!
   - *(Jangan tutup jendela hitam `Server Flask Otomasi GForm` selama aplikasi masih dipakai).*

### Cara Update & Uninstall di Windows
- **Update fitur terbaru:** Jika memakai Git, buka terminal di folder aplikasi → ketik `git pull origin main` → klik 2x `install.bat`.
- **Uninstall bersih:** Klik 2x **`uninstall.bat`**. Aplikasi akan dimatikan, `.venv` dihapus, dan Anda akan ditanya apakah data template/akun ingin disimpan atau ikut dihapus.

---

## 4. Panduan Install di Linux / Ubuntu / Debian / Armbian / STB / macOS

Metode ini menjalankan aplikasi secara *native* menggunakan server produksi **Gunicorn** dan layanan otomatis **`systemd`** (tanpa Docker, sehingga paling hemat RAM untuk STB Armbian / Mini PC / VPS kecil).

### Tahap 1: Download & Jalankan Installer 1x Klik
Buka Terminal / SSH, lalu *copy-paste* perintah berikut dan tekan **Enter**:

```bash
cd ~
[ -d otomasi-gform/.git ] || git clone https://github.com/vnzzgthb/otomasi-gform.git
cd ~/otomasi-gform && git checkout -- . && git pull origin main
./install.sh
```

Apa yang dilakukan `./install.sh` secara otomatis?
1. Menginstall paket sistem yang belum ada (`python3-venv`, `python3-pip`, `curl`, `xvfb`, `chromium`, dan font) di Ubuntu/Debian/Armbian.
2. Membuat virtual environment `.venv` dan memasang seluruh library Python + Gunicorn.
3. Membuat file `.env` otomatis dengan kunci keamanan `SECRET_KEY` acak.
4. Mengaktifkan layanan **`otomasi-gform.service`** agar aplikasi **langsung jalan di latar belakang** dan **otomatis menyala sendiri setiap kali perangkat restart / mati lampu**.

### Tahap 2: Ganti Password Admin & Terapkan
1. Buka file `.env` dengan editor `nano`:
   ```bash
   nano ~/otomasi-gform/.env
   ```
2. Ubah nilai `APP_USER` dan `APP_PASS` sesuai keinginan Anda.
   - *(Opsional)* Jika ingin aplikasi otomatis tersambung ke domain Cloudflare Tunnel setiap kali reboot, ubah juga:
     ```env
     AUTOSTART_CLOUDFLARE=true
     CLOUDFLARE_TUNNEL_TOKEN=isi_token_cloudflare_anda_disini
     ```
3. Simpan di `nano`: tekan **`Ctrl + O`** → tekan **`Enter`** → tekan **`Ctrl + X`**.
4. Terapkan perubahan dengan menjalankan ulang:
   ```bash
   cd ~/otomasi-gform && ./install.sh
   ```

### Tahap 3: Buka Aplikasi di Browser
- Dari perangkat itu sendiri: `http://127.0.0.1:5000`
- Dari HP / Laptop lain yang satu jaringan WiFi/LAN: `http://IP-LINUX-ANDA:5000` *(cek IP dengan perintah `hostname -I`)*
- Cek apakah layanan berjalan normal:
  ```bash
  sudo systemctl status otomasi-gform --no-pager
  ```

### Cara Update & Uninstall di Linux
- **Update ke versi terbaru:**
  ```bash
  cd ~/otomasi-gform
  git checkout -- . && git pull origin main
  ./install.sh
  ```
- **Uninstall bersih:**
  ```bash
  cd ~/otomasi-gform
  ./uninstall.sh
  ```

---

## 5. Panduan Install di Docker & CasaOS (Tanpa Build Berat)

Image Docker resmi sudah dibangun otomatis di server GitHub (`ghcr.io/vnzzgthb/otomasi-gform:latest`) untuk arsitektur **`amd64`** (PC/VPS Intel/AMD) maupun **`arm64`** (STB Armbian/Raspberry Pi/Apple Silicon). Perangkat Anda **hanya perlu mengunduh image jadi (~300 MB)** tanpa proses *build* berat!

### Pilihan A: Pengguna CasaOS / ZimaOS (1x Klik Lewat Web UI — Otomatis Ada Ikon!)

> **Tips Pemula CasaOS:** Pasang lewat menu **Import** di Web UI CasaOS (jangan lewat SSH), supaya logo aplikasi muncul rapi dan saat ikon diklik langsung membuka aplikasi tanpa pesan *"Web aplikasi tidak tersedia"*.

1. Buka file [`docker-compose.yml`](https://raw.githubusercontent.com/vnzzgthb/otomasi-gform/main/docker-compose.yml) lalu salin (*copy*) seluruh isinya.
2. Buka dashboard **CasaOS** di browser → klik tombol **`+`** di atas → pilih **`Install a customized app`**.
3. Klik tombol **`Import`** (ikon panah masuk di pojok kanan atas popup) → *paste* isi `docker-compose.yml` tadi → klik **`Submit`**.
4. Pada halaman pengaturan CasaOS yang muncul:
   - Ubah nilai **`APP_PASS`** dari `gform123` menjadi password Admin Anda.
   - *(Opsional)* Pada bagian **Volumes**, arahkan penyimpanan ke folder AppData CasaOS agar rapi, misalnya:
     - `/DATA/AppData/otomasi-gform/data` → `/app/data`
     - `/DATA/AppData/otomasi-gform/uploads` → `/app/uploads`
     - `/DATA/AppData/otomasi-gform/foto` → `/app/foto`
     - `/DATA/AppData/otomasi-gform/chrome` → `/app/chrome_real_session`
   - *(Opsional — Jika Anda mengakses CasaOS lewat domain publik / Cloudflare Tunnel)*: isi kolom **Web UI** di atas dengan `https`, domain Anda (misal `gform.domainanda.com`), dan port `443` (kosongkan jika hanya diakses lewat IP WiFi lokal port `5000`).
5. Klik **`Install`** → tunggu unduhan selesai → klik ikon **Otomasi GForm** di layar CasaOS!

### Pilihan B: Docker Compose Standar (Lewat Terminal / SSH)

```bash
cd ~
[ -d otomasi-gform/.git ] || git clone https://github.com/vnzzgthb/otomasi-gform.git
cd ~/otomasi-gform && git checkout -- . && git pull origin main
[ -f .env ] || cp .env.example .env
nano .env   # Ubah APP_USER & APP_PASS (Ctrl+O, Enter, Ctrl+X untuk simpan)
docker compose pull
docker compose up -d
```

- Buka di browser: `http://IP-SERVER-ANDA:5000`
- Jika ingin langsung aktif bersama Cloudflare Tunnel: isi `CLOUDFLARE_TUNNEL_TOKEN` di `.env`, lalu jalankan:
  ```bash
  docker compose --profile cloudflare up -d
  ```
- **Cara Update Docker:**
  ```bash
  cd ~/otomasi-gform
  git checkout -- . && git pull origin main
  docker compose pull && docker compose up -d
  ```
- **Cara Uninstall Docker:**
  ```bash
  cd ~/otomasi-gform
  docker compose --profile cloudflare down
  ```

---

## 6. Panduan Install 1x Klik di VPS Publik (Docker + Traefik HTTPS SSL)

Cocok jika Anda menyewa VPS (Ubuntu/Debian) dan ingin aplikasi langsung bisa diakses publik menggunakan **domain HTTPS gembok hijau (`https://gform.domainanda.com`)** secara otomatis.

- **Belum ada Docker di VPS?** Otomatis diinstallkan.
- **Belum ada Traefik di VPS?** Otomatis diinstallkan Traefik v3 + sertifikat SSL Let's Encrypt gratis.
- **Sudah ada Traefik di VPS (misal satu server dengan n8n)?** Installer otomatis mendeteksi *network*, *entrypoint*, dan *certresolver* Traefik Anda tanpa mengganggu aplikasi lain!

### Tahap 1: Arahkan Domain ke IP VPS (Wajib Sebelum Install)
1. Masuk ke panel DNS domain Anda (misal Cloudflare, Niagahoster, Domainesia, Namecheap).
2. Buat record baru:
   - **Type:** `A`
   - **Name / Host:** `gform` *(jika ingin alamat `gform.domainanda.com`)* atau `@` *(jika domain utama)*
   - **IPv4 Address / Target:** isi dengan **IP Publik VPS** Anda.
   - *(Khusus pengguna DNS Cloudflare)*: Matikan awan oranye menjadi **abu-abu (DNS Only)** agar Let's Encrypt Traefik bisa menerbitkan sertifikat SSL langsung tanpa konflik redirect.

### Tahap 2: Buat Swap 2 GB (Wajib Jika RAM VPS Hanya 2 GB)
Login SSH ke VPS Anda (menggunakan Termius / PuTTY / Terminal), lalu *copy-paste* blok perintah ini sekali saja agar VPS memiliki cadangan memori 2 GB:

```bash
if ! swapon --show | grep -q '/swapfile'; then
  swapoff -a 2>/dev/null || true
  rm -f /swapfile
  fallocate -l 2G /swapfile || dd if=/dev/zero of=/swapfile bs=1M count=2048
  chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
  grep -q '/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi
free -h
```
*(Pastikan baris `Swap:` sudah menampilkan `2.0Gi`).*

### Tahap 3: Jalankan Installer 1x Klik VPS + Traefik
*Copy-paste* perintah berikut ke terminal SSH VPS Anda (otomatis pindah ke folder utama `~` agar tidak tercampur dengan folder tools lain):

```bash
cd ~
[ -d otomasi-gform/.git ] || git clone https://github.com/vnzzgthb/otomasi-gform.git
cd ~/otomasi-gform && git checkout -- . && git pull origin main
./install-docker-traefik.sh
```

Saat dijalankan, installer hanya akan menanyakan **2 hal**:
1. **`Masukkan Domain aplikasi`**: ketik domain yang tadi Anda arahkan (contoh: `gform.domainanda.com`) lalu tekan **Enter**.
2. **`Password Admin baru`**: ketik password rahasia untuk akun `admin` Anda lalu tekan **Enter**.
3. *(Jika Traefik belum pernah ada di VPS)*: ketik alamat email aktif Anda untuk pendaftaran SSL Let's Encrypt gratis.

Tunggu ~1–2 menit hingga muncul tulisan **`[SELESAI] Otomasi GForm + Docker + Traefik aktif!`**, lalu buka **`https://gform.domainanda.com`** di browser!

> **Tips Jika Sinyal Internet / SSH HP Anda Sering Putus:**
> Anda bisa mengisinya ke `.env` dulu lalu menjalankan instalasi di latar belakang (*background*) agar tetap lanjut walaupun aplikasi SSH/Termius ditutup:
> ```bash
> cd ~
> [ -d otomasi-gform/.git ] || git clone https://github.com/vnzzgthb/otomasi-gform.git
> cd ~/otomasi-gform && git checkout -- . && git pull origin main
> [ -f .env ] || cp .env.example .env
> nano .env   # Isi APP_PASS=passwordanda dan buka pagar # pada TRAEFIK_DOMAIN=gform.domainanda.com
> nohup ./install-docker-traefik.sh < /dev/null > install.log 2>&1 &
> tail -f install.log   # Pantau progres (tekan Ctrl+C kapan saja untuk keluar tanpa membatalkan proses)
> ```

### Cara Update & Bersihkan Instalasi di VPS Traefik
- **Update versi terbaru di VPS:**
  ```bash
  cd ~/otomasi-gform
  git checkout -- . && git pull origin main
  ./install-docker-traefik.sh
  ```
- **Hapus / Reset bersih jika ingin mulai ulang dari nol:**
  ```bash
  cd ~/otomasi-gform && ./uninstall.sh
  ```

---

## 7. Cara Online-kan ke Internet dengan Cloudflare Tunnel (Gratis)

Tidak punya IP Publik (misal install di PC Windows rumah atau STB WiFi Indihome/Biznet) atau ingin alternatif selain Traefik? Gunakan **Cloudflare Tunnel** — tidak perlu setting router/firewall karena semua fitur berjalan cukup lewat **1 port (`5000`)**.

### Mode A: Link Publik Gratis Tanpa Punya Domain (`*.trycloudflare.com`)
1. Install `cloudflared` sekali saja:
   - **Windows (PowerShell):** `winget install --id Cloudflare.cloudflared`
   - **Linux Ubuntu/Debian/Armbian:**
     ```bash
     curl -fsSL https://pkg.cloudflare.com/cloudflare-main.gpg | sudo tee /usr/share/keyrings/cloudflare-main.gpg >/dev/null
     echo 'deb [signed-by=/usr/share/keyrings/cloudflare-main.gpg] https://pkg.cloudflare.com/cloudflared any main' | sudo tee /etc/apt/sources.list.d/cloudflared.list
     sudo apt update && sudo apt install -y cloudflared
     ```
2. Biarkan `CLOUDFLARE_TUNNEL_TOKEN` kosong di `.env`.
3. Jalankan **`start-cloudflare.bat`** (Windows) atau **`./start-cloudflare.sh`** (Linux).
4. Salin link `https://xxxx-xxxx.trycloudflare.com` yang muncul di layar — link itu langsung bisa dibuka dari mana saja!

### Mode B: Domain Sendiri Permanen (Cloudflare Zero Trust)
1. Buka dashboard **Cloudflare Zero Trust** (`https://one.dash.cloudflare.com/`) → menu **Networks** → **Tunnels** → klik **Create a tunnel** → pilih **Cloudflared**.
2. Beri nama tunnel (misal `otomasi-gform`) → salin kode **Token** panjang yang dimulai dengan `eyJhIjoi...`.
3. Buka tab **Public Hostname** → klik **Add a public hostname**:
   - **Subdomain:** `gform` | **Domain:** `domainanda.com`
   - **Service Type:** `HTTP`
   - **URL:**
     - Jika aplikasi diinstall di **Windows / Native Linux (`install.sh`)**: isi **`127.0.0.1:5000`**
     - Jika aplikasi dijalankan pakai **Docker (`--profile cloudflare`)**: isi **`otomasi-gform:5000`**
4. Masukkan token tadi ke file **`.env`** Anda:
   ```env
   CLOUDFLARE_TUNNEL_TOKEN=eyJhIjoi...
   AUTOSTART_CLOUDFLARE=true
   ```
5. Jalankan sesuai platform Anda:
   - **Windows:** klik 2x `start-cloudflare.bat`
   - **Linux (`systemd` otomatis):** jalankan `./install.sh`
   - **Docker / VPS:** jalankan `docker compose --profile cloudflare up -d`

---

## 8. Tutorial Pemakaian Lengkap untuk Pemula (Dari Nol Sampai Jalan)

Setelah halaman aplikasi terbuka di browser:

### Langkah 1: Masuk (Login) ke Aplikasi
- Masukkan **Username** (`admin`) dan **Password** sesuai `APP_PASS` di file `.env` Anda.

### Langkah 2: Cek Apakah Form Anda Butuh Login Google
- **Jika Google Form TIDAK butuh login Google** (form publik biasa tanpa upload file & tanpa batas 1x isi): Anda **tidak perlu** login Google, langsung lanjut ke **Langkah 3**!
- **Jika Google Form WAJIB login Google** (misalnya ada pertanyaan **Upload File/Foto** atau wajib email Google):
  1. Klik menu **`Login Google`** di bilah kiri (*sidebar*).
  2. Klik/sentuh langsung layar **Live Chrome** untuk mengetik email & password Google Anda *(di HP, Anda juga bisa memakai kotak ketik bantu di bawah layar Live Chrome lalu klik Kirim/Enter)*.
  3. Setelah berhasil masuk dan indikator berubah hijau (**`Login`**), klik tombol hijau **`Selesai & Simpan`**.

### Langkah 3: Siapkan File Excel & Foto (Jika Ada Upload Foto)
1. Siapkan file Excel (`.xlsx` atau `.xls`) dengan baris pertama berisi judul kolom, contoh:
   | Nama Nasabah | No HP | Cabang | Foto KTP |
   | :--- | :--- | :--- | :--- |
   | Budi Santoso | 08123456789 | Jakarta | budi_ktp.jpg |
   | Siti Aminah | 08987654321 | Bandung | siti_ktp.png |
2. Jika ada kolom upload file/foto (seperti `budi_ktp.jpg`):
   - Buka menu **`Galeri Foto`** di sidebar kiri → klik **`Upload Banyak Foto`** → pilih semua file foto dari HP/PC Anda.
   - Pastikan nama file di kolom Excel (`budi_ktp.jpg`) **sama** dengan nama file yang diunggah ke Galeri Foto.

### Langkah 4: Scan Form, Upload Excel, & Simpan Template
1. Kembali ke menu **`Dashboard`**.
2. Pada kartu **2. Target Form, Excel & Eksekusi**:
   - Tempel link Google Form (`https://docs.google.com/forms/.../viewform`) ke kotak **Link Google Form**.
   - Pilih file Excel Anda pada kotak **File Excel (.xlsx / .xls)**.
   - Klik tombol **`Scan`** di sebelah link form → aplikasi otomatis membaca semua pertanyaan form beserta nomor slide-nya, lalu mencocokkannya dengan kolom Excel Anda!
3. Periksa sebentar tabel **Mapping Field & Kolom** di sebelah kanan untuk memastikan setiap pertanyaan sudah terhubung ke kolom Excel yang tepat.
4. Pada kartu **1. Template Form**, ketik **Nama Template** (misal `Form Nasabah Baru`) → klik **`Simpan`** agar besok-besok tinggal pilih dari daftar tanpa perlu mapping ulang.

### Langkah 5: Pre-Check & Mulai Eksekusi
1. Klik tombol **`Pre-Check`** untuk memeriksa apakah semua kolom Excel & file foto sudah lengkap (jika ada foto yang lupa diupload, aplikasi akan memberi tahu baris ke berapa).
2. Klik tombol hijau **`Eksekusi Semua Baris`**.
3. Selama berjalan, Anda bisa:
   - Memantau progres baris demi baris dan melihat log detailnya.
   - Menekan **`Jeda`** untuk berhenti sementara atau **`Berhenti`** untuk membatalkan.
   - Menekan **`Ulangi Gagal`** jika ada 1–2 baris yang gagal karena sinyal sempat putus.
   - Memilih baris tertentu saja (misal baris 10 s.d. 25) lewat menu **`Data & Status`**.
   - Mengunduh laporan lengkap berformat Excel/CSV lewat tombol **`Unduh Log CSV`** atau menu **`Riwayat Sesi`**.

### Langkah 6: Mengelola Akun Operator & Backup Data (Khusus Admin)
Buka menu **`Pengaturan & User`** di sidebar kiri:
- **Tambah Operator Baru:** Isi *Username*, *Password*, pilih role `Operator`, dan isi **Masa Berlaku (Hari)** (misal `30` untuk 30 hari, atau kosongkan / `0` untuk *Lifetime*), lalu klik **Tambah / Update User**.
- **Hemat CPU Server:** Jika tidak butuh menonton layar Live Chrome setiap kali eksekusi dimulai, matikan centang *Tampilkan Live Chrome Otomatis Saat Eksekusi* lalu klik **Simpan Pengaturan** (layar Live Chrome tetap bisa dibuka kapan saja saat dibutuhkan).
- **Backup & Pindah Server:** Klik **`Backup (.zip)`** untuk mengunduh seluruh akun user, template, foto, dan riwayat dalam 1 file ZIP. Di server baru, cukup klik **`Restore (.zip)`** — semua akun dan template langsung pulih!

---

## 9. Penjelasan File `.env` (Bahasa Mudah)

File `.env` otomatis dibuat saat instalasi. Berikut fungsi pengaturan utamanya jika ingin Anda sesuaikan:

| Nama Pengaturan | Nilai Bawaan | Penjelasan Singkat |
| :--- | :--- | :--- |
| `APP_USER` | `admin` | Username untuk login Admin utama |
| `APP_PASS` | `gform123` | **Wajib diganti!** Password login Admin utama |
| `AUTH_ENABLED` | `true` | `true` = wajib login password; `false` = tanpa login (hanya untuk PC pribadi offline) |
| `PORT` | `5000` | Port web aplikasi |
| `SESSION_TIMEOUT_MINUTES` | `60` | Otomatis logout jika ditinggal diam selama 60 menit |
| `MAX_CONCURRENT_RUNS` | `5` | Batas jumlah user yang boleh menjalankan eksekusi di detik yang sama (otomatis diset `2` oleh installer VPS jika RAM 2 GB) |
| `MAX_USER_FOTO_MB` | `100` | Batas kuota penyimpanan Galeri Foto per akun Operator (dalam MB) |
| `LIVE_IDLE_TIMEOUT_SEC` | `300` | Layar Live Chrome manual otomatis tidur setelah 5 menit tidak disentuh agar hemat RAM |
| `CLOUDFLARE_TUNNEL_TOKEN` | *(kosong)* | Isi dengan token Cloudflare Zero Trust jika memakai domain Cloudflare Tunnel |
| `AUTOSTART_APP` | `true` | Khusus Linux (`install.sh`): otomatis nyala saat server reboot |
| `AUTOSTART_CLOUDFLARE` | `false` | Khusus Linux (`install.sh`): otomatis nyalakan Cloudflare Tunnel saat reboot |

---

## 10. Solusi Masalah Umum (Troubleshooting / FAQ)

- **1. Muncul peringatan *"Wajib Login Akun Google"* saat klik Eksekusi?**
  Artinya Google Form tujuan Anda mewajibkan login akun Google (misalnya ada fitur Upload File atau dibatasi 1 tanggapan per akun). Buka menu **`Login Google`** di sidebar kiri → login akun Google Anda → klik **`Selesai & Simpan`**, lalu jalankan eksekusi lagi.

- **2. Status di kiri bawah tertulis `Chrome CDP :9222 Offline`?**
  Login sebagai Admin, lalu klik tombol ikon putar (**`↻`**) tepat di sebelah tulisan `Chrome CDP` untuk menghidupkan ulang browser secara otomatis.

- **3. Saat `git pull` muncul pesan error *"Your local changes to the following files would be overwritten"*?**
  Jalankan perintah ini untuk mereset perubahan skrip lokal tanpa menghapus `.env` maupun data user Anda:
  ```bash
  git checkout -- .
  git pull origin main
  ```

- **4. Tidak bisa login Operator karena akun dibuka di HP/PC lain?**
  Demi keamanan (*anti account-sharing*), setiap akun Operator hanya mengizinkan 1 perangkat aktif. Jika seorang Operator login di perangkat baru, perangkat sebelumnya otomatis dikeluarkan.

- **5. Domain HTTPS di VPS Traefik belum keluar gembok hijau (masih peringatan SSL)?**
  - Pastikan DNS A-Record domain sudah benar mengarah ke IP VPS (cek di https://dnschecker.org).
  - Jika memakai DNS Cloudflare, pastikan ikon awan pada subdomain tersebut berwarna **abu-abu (DNS Only)** dan port `80` serta `443` di firewall VPS tidak diblokir (`ufw allow 80,443/tcp`).
  - Tunggu 1–2 menit lalu *refresh* browser (`Ctrl + F5`).
