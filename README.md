# Otomasi Google Form

Aplikasi web modern berbasis **Flask + Playwright (Chrome CDP)** untuk mengotomatisasi pengisian Google Form multi-slide (termasuk **Upload File / Foto Google Drive Picker**) langsung dari file Excel (`.xlsx` / `.xls`), dengan tampilan **Frosted Glassmorphism** (Light & Dark Mode), **Layar Live Chrome Interaktif** (bisa diklik & disentuh dari HP, Tablet, maupun Laptop), serta siap dijalankan di **Windows**, **Linux / Armbian / macOS**, **Docker**, dan **Cloudflare Tunnel / Zero Trust**.

> **Privasi & Keamanan Publik:** Repositori ini **tidak menyertakan template pribadi, data Excel, foto, maupun cookie login**. Template default sengaja dikosongkan dan seluruh data sensitif otomatis diabaikan oleh `.gitignore`.

---

## Fitur Utama

- **12 Tipe Pertanyaan Google Form:** Jawaban singkat, Paragraf, Pilihan ganda (Radio), Kotak centang (Checkbox), Drop-down, Upload File / Foto (Google Drive Picker cepat + auto-verifikasi), Tanggal, Waktu, Skala linier, Peringkat, Kisi pilihan ganda, dan Petak kotak centang.
- **Auto-Scan Google Form:** Deteksi otomatis daftar pertanyaan, nomor slide, dan `entry.xxxx` langsung dari link Google Form lalu cocokkan otomatis dengan kolom Excel.
- **Layar Live Chrome CDP Interaktif (Klik, Sentuh, Swipe, Keyboard):**
  - Otomatis tampil di **Dashboard** saat eksekusi berjalan (bisa diatur di Pengaturan).
  - Mendukung klik mouse, sentuhan (tap) di HP/Tablet, geser (swipe) untuk scroll, keyboard fisik maupun input teks cepat, dan mode **Layar Penuh**.
  - Berjalan **100% melalui port 5000** — tidak membutuhkan port tambahan (VNC/6080) sehingga langsung kompatibel dengan **Cloudflare Tunnel**.
- **Menu Khusus `Login Google` di Sidebar Kiri:** Lengkap dengan indikator status real-time (**`Login`** / **`Belum`**) untuk memastikan sesi akun Google sudah aktif sebelum mengisi form yang mewajibkan login/upload file.
- **Kontrol Eksekusi Penuh:** Progress bar real-time, tombol **Jeda (Pause)**, **Berhenti (Stop)**, **Ulangi Baris Gagal**, **Pilih Rentang / Centang Baris**, **Pre-Check** validasi sebelum jalan, **Galeri Foto** batch upload, **Riwayat Sesi + Unduh CSV**, dan **Screenshot Otomatis Saat Gagal**.
- **Keamanan & Multi-User:** Halaman login ID & Password (`AUTH_ENABLED=true`), manajemen akun **Admin / Operator**, `SECRET_KEY` acak per instalasi, cookie `HttpOnly` + `SameSite=Lax`, HTTP Security Headers, dan dukungan `ProxyFix` untuk Cloudflare Tunnel.

---

## 1. Instalasi 1x Klik di Windows

**Prasyarat:** Python 3.10+ (centang *"Add Python to PATH"* saat instalasi) dan Google Chrome (opsional; installer akan otomatis mengunduh Chromium jika Chrome belum ada).

```powershell
git clone https://github.com/vnzzgthb/otomasi-gform.git
cd otomasi-gform
```

1. **Install 1x Klik:** Klik 2x file **`install.bat`** (otomatis membuat `.venv`, menginstall semua library Python, memeriksa Chrome/Chromium, dan membuat file `.env` dengan `SECRET_KEY` acak).
2. **Ubah Password Default (Disarankan):** Buka file `.env` lalu ganti `APP_USER` dan `APP_PASS`.
3. **Jalankan Aplikasi:** Klik 2x file **`run.bat`** — Chrome CDP port `9222` dan Dashboard `http://127.0.0.1:5000` akan terbuka otomatis.

---

## 2. Instalasi 1x Klik di Linux / Ubuntu / Debian / Armbian / macOS

Cocok untuk VPS Ubuntu/Debian, STB Armbian (ARM64), Raspberry Pi, maupun macOS.

```bash
git clone https://github.com/vnzzgthb/otomasi-gform.git
cd otomasi-gform
chmod +x install.sh
./install.sh
```

**Apa yang dikerjakan `./install.sh` secara otomatis?**
- Pada Linux berbasis `apt` (Ubuntu/Debian/Armbian), otomatis menginstall dependensi sistem yang belum ada: `python3-venv`, `python3-pip`, `curl`, `xvfb` (virtual display 1280×720), `chromium`, dan font.
- Membuat/memperbaiki virtual environment `.venv` dan menginstall seluruh `requirements.txt`.
- Mengunduh Playwright Chromium jika browser sistem tidak ditemukan.
- Membuat file `.env` dengan `SECRET_KEY` acak serta memberikan izin eksekusi (`chmod +x`) ke semua skrip.
- **Auto-Start Otomatis (`systemd`):** Pada Linux (Ubuntu/Debian/Armbian), otomatis mendaftarkan & mengaktifkan service `otomasi-gform.service` agar aplikasi + Chrome CDP langsung menyala setiap kali device/STB dihidupkan atau restart.

### Mengelola Auto-Start Setelah Reboot di Linux / Armbian (via `.env`)

Pengaturan auto-start aplikasi dan Cloudflare Tunnel dikontrol langsung lewat file **`.env`**:

```env
AUTOSTART_APP=true           # true = otomatis menyala saat reboot | false = manual
AUTOSTART_CLOUDFLARE=false   # true = Cloudflare Tunnel otomatis menyala saat reboot | false = manual
CLOUDFLARE_TUNNEL_TOKEN=eyJhIjoi...   # wajib diisi jika AUTOSTART_CLOUDFLARE=true
```

Setiap kali Anda mengubah nilai `true`/`false` di `.env`, cukup jalankan ulang **`./install.sh`** agar perubahan langsung diterapkan ke `systemd`:

- **Cek status & log:**
  ```bash
  sudo systemctl status otomasi-gform otomasi-gform-cloudflare --no-pager
  tail -n 20 ~/otomasi-gform/app.log
  tail -n 20 ~/otomasi-gform/cloudflare.log
  ```
- **Restart manual:**
  ```bash
  sudo systemctl restart otomasi-gform
  sudo systemctl restart otomasi-gform-cloudflare
  ```
- **Update dari GitHub di kemudian hari:**
  ```bash
  cd ~/otomasi-gform
  git pull origin main
  chmod +x install.sh start.sh start-cloudflare.sh docker-entrypoint.sh
  sudo systemctl restart otomasi-gform
  ```
- **Menjalankan manual (tanpa systemd / di macOS):**
  ```bash
  ./start.sh
  ```

---

## 3. Instalasi via Docker & Docker Compose (AMD64 & ARM64)

Docker sudah menyertakan **Python 3.12 + Chromium + Xvfb (1280×720) + Gunicorn** dan berjalan di **1 port saja (`5000`)**.

```bash
git clone https://github.com/vnzzgthb/otomasi-gform.git
cd otomasi-gform
cp .env.example .env
```

Edit `.env` (ubah `APP_USER`, `APP_PASS`, dan isi `SECRET_KEY` dengan string acak panjang), lalu jalankan:

```bash
docker compose up -d --build
```

Buka browser ke `http://<IP-SERVER>:5000`.  
Untuk login akun Google di Docker, cukup klik menu **`Login Google`** di sidebar kiri dashboard — sesi login tersimpan permanen di volume `./chrome_real_session`.

---

## 4. Menghubungkan ke Cloudflare Tunnel & Cloudflare Zero Trust

Semua fitur (Dashboard, Login Google, Live Chrome interaktif, Upload Foto) berjalan pada **1 port (`5000`)**, sehingga langsung berfungsi penuh lewat Cloudflare Tunnel tanpa membuka port router/firewall.

### Opsi A: Quick Tunnel Gratis (Cepat / Tanpa Domain)
1. Install `cloudflared`:
   - **Windows (PowerShell):** `winget install --id Cloudflare.cloudflared`
   - **Linux/Armbian:**
     ```bash
     curl -fsSL https://pkg.cloudflare.com/cloudflare-main.gpg | sudo tee /usr/share/keyrings/cloudflare-main.gpg >/dev/null
     echo 'deb [signed-by=/usr/share/keyrings/cloudflare-main.gpg] https://pkg.cloudflare.com/cloudflared any main' | sudo tee /etc/apt/sources.list.d/cloudflared.list
     sudo apt update && sudo apt install -y cloudflared
     ```
2. Pastikan `CLOUDFLARE_TUNNEL_TOKEN` di `.env` kosong, lalu jalankan:
   - **Windows:** Klik 2x `start-cloudflare.bat`
   - **Linux/macOS:** `./start-cloudflare.sh`
3. Salin URL publik `https://xxxx.trycloudflare.com` yang muncul di terminal.

### Opsi B: Domain Permanen + Cloudflare Zero Trust Access (Disarankan untuk Produksi)
1. Buka **Cloudflare Zero Trust Dashboard** (`https://one.dash.cloudflare.com/`) -> **Networks** -> **Tunnels** -> **Create a tunnel** -> pilih **Cloudflared**.
2. Salin **Tunnel Token** (`eyJhIjoi...`) dan tempel ke file `.env`:
   ```env
   CLOUDFLARE_TUNNEL_TOKEN=eyJhIjoi...
   ```
3. Pada tab **Public Hostname** di tunnel tersebut, tambahkan:
   - **Subdomain / Domain:** misal `gform.domainanda.com`
   - **Service Type:** `HTTP`
   - **URL:**
     - Jika menjalankan di host (Windows/Linux/Armbian): `127.0.0.1:5000`
     - Jika menjalankan via Docker Compose (`--profile cloudflare`): `otomasi-gform:5000`
4. **(Keamanan Tambahan Zero Trust):** Masuk ke **Access** -> **Applications** -> **Add an application** -> **Self-hosted**, masukkan domain `gform.domainanda.com`, dan buat policy **Allow** hanya untuk email tim Anda (OTP Email / Google SSO).
5. Jalankan:
   - **Windows:** `start-cloudflare.bat`
   - **Linux/Armbian:** `nohup ./start-cloudflare.sh > cf.log 2>&1 &`
   - **Docker:** `docker compose --profile cloudflare up -d --build`

---

## 5. Cara Penggunaan Singkat

1. **Login Dashboard:** Masuk menggunakan `APP_USER` & `APP_PASS` dari `.env` (default: `admin` / `gform123` — segera ubah).
2. **Login Akun Google (Jika Form Butuh Login / Upload File):**
   - Klik menu **`Login Google`** di sidebar kiri.
   - Sentuh/klik kolom email & password di layar Live Chrome, ketik di kotak input bawah lalu tekan **`Kirim + Enter`**.
   - Setelah status di sidebar berubah menjadi **`Login`** (hijau), klik **`Selesai & Simpan`**.
3. **Buat Template & Mapping:**
   - Masukkan **Link Google Form** -> klik **Scan** untuk mendeteksi pertanyaan otomatis.
   - Upload file **Excel** (`.xlsx` / `.xls`) dan upload file foto/lampiran di menu **Galeri Foto** (jika form punya field upload).
   - Simpan sebagai **Template** agar bisa dipakai berulang kali.
4. **Pre-Check & Eksekusi:**
   - Klik **Pre-Check** untuk memastikan tidak ada kolom atau file foto yang hilang.
   - Klik **Eksekusi Semua Baris** (atau centang baris tertentu -> **Eksekusi Terpilih**). Layar **Live Chrome** akan otomatis tampil di Dashboard untuk memantau proses secara langsung.

---

## 6. Checklist Keamanan

- **Template Kosong:** `templates_gform.json` tidak disertakan di Git dan `DEFAULT_TEMPLATES = []`.
- **File Sensitif Terproteksi (`.gitignore`):** `.env`, `templates_gform.json`, `users.json`, `settings.json`, `run_history.json`, `uploads/*`, `foto/*`, `chrome_real_session/`, dan `*.log` tidak pernah ter-commit ke GitHub.
- **Wajib Dilakukan Sebelum Publik:**
  1. Ganti `APP_PASS` di `.env` dengan password yang kuat.
  2. Jangan pernah membagikan folder `chrome_real_session/` (berisi cookie login Google Anda).
  3. Aktifkan **Cloudflare Zero Trust Access Policy** jika diakses dari internet publik.

---

## 7. Troubleshooting

- **Chrome CDP Offline di Linux/Armbian:** Klik ikon refresh (`↻`) di samping status `Chrome CDP :9222` di pojok kiri bawah sidebar. Pastikan `chromium` dan `xvfb` sudah terinstall (`./install.sh` menginstall keduanya otomatis).
- **Port 5000 Sudah Dipakai:** Hentikan proses lama dengan `pkill -f "app.py"` (Linux) atau ubah `PORT=5050` di file `.env`.
- **Upload Foto Lambat:** Pastikan ukuran file foto tidak terlalu besar (disarankan di bawah 1–2 MB agar upload ke Google Drive berlangsung 1–3 detik/foto).
