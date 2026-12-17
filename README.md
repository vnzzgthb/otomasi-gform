# Otomasi Google Form

Aplikasi web modern berbasis **Flask + Playwright (Chrome CDP)** untuk mengotomatisasi pengisian Google Form multi-slide (termasuk **Upload File / Foto Google Drive Picker**) langsung dari file Excel (`.xlsx` / `.xls`), dengan tampilan **Frosted Glassmorphism** (Light & Dark Mode), **Layar Live Chrome Interaktif** (klik & sentuh dari HP, Tablet, maupun Laptop), serta siap dijalankan di **Windows**, **Linux / Armbian / macOS**, **Docker**, **CasaOS**, dan **Cloudflare Tunnel / Zero Trust**.

> **Privasi & Keamanan Publik:** Repositori ini **tidak menyertakan template pribadi, data Excel, foto, maupun cookie login**. Template default sengaja dikosongkan dan seluruh data sensitif otomatis diabaikan oleh `.gitignore`.

---

## Fitur Utama

- **12 Tipe Pertanyaan Google Form:** Jawaban singkat, Paragraf, Pilihan ganda (Radio), Kotak centang (Checkbox), Drop-down, Upload File / Foto (Google Drive Picker cepat + auto-verifikasi), Tanggal, Waktu, Skala linier, Peringkat, Kisi pilihan ganda, dan Petak kotak centang.
- **Auto-Scan Google Form:** Deteksi otomatis daftar pertanyaan, nomor slide, dan `entry.xxxx` langsung dari link Google Form lalu cocokkan otomatis dengan kolom Excel.
- **Layar Live Chrome CDP Interaktif (Klik, Sentuh, Swipe, Keyboard):**
  - Otomatis tampil di **Dashboard** saat eksekusi berjalan (dapat diatur di menu Pengaturan).
  - Berjalan **100% melalui port `5000`** — tidak butuh port tambahan (VNC/6080) sehingga langsung cocok dengan **CasaOS** maupun **Cloudflare Tunnel**.
- **Menu Khusus `Login Google` di Sidebar Kiri:** Dilengkapi indikator status real-time (**`Login`** / **`Belum`**) agar sesi Google selalu siap sebelum mengisi form.
- **Kontrol Eksekusi & Keamanan:** Progress real-time, **Jeda**, **Berhenti**, **Ulangi Gagal**, **Pilih Rentang Baris**, **Pre-Check**, **Galeri Foto**, **Riwayat Sesi + CSV**, **Multi-User (Admin & Operator tanpa batas dengan masa berlaku bebas dalam hari atau Lifetime + otomatis terhapus saat habis)**, login ID/Password (`AUTH_ENABLED=true`), anti account-sharing (1 operator = 1 perangkat), timeout sesi otomatis, backup/restore `.zip`, revokasi sesi saat logout, HTTP Security Headers, dan `ProxyFix`.

---

## Pilih Cara Install (Spesifikasi Minimum)

| Tempat Install | Cara | RAM Minimum | Akses Publik |
| :--- | :--- | :--- | :--- |
| PC / Laptop Windows | `install.bat` + `run.bat` | 2 GB | Cloudflare Tunnel (`start-cloudflare.bat`) |
| Linux / Armbian / STB / macOS | `./install.sh` | 1–2 GB | Cloudflare Tunnel (systemd auto-start) |
| Docker / CasaOS | `docker compose up -d` | 2 GB | Cloudflare Tunnel (`--profile cloudflare`) atau domain CasaOS |
| VPS Docker + Traefik | `./install-docker-traefik.sh` | 2 GB + Swap 2 GB | HTTPS domain via Traefik (opsional + Cloudflare) |

> Semua cara memakai **1 port (`5000`)**, jadi **Cloudflare Tunnel selalu bisa dipakai sebagai alternatif akses publik** di semua tempat install (Windows, Linux, Docker, CasaOS, maupun VPS Traefik).

---

## 1. Windows (Install 1x Klik, Update, & Uninstall)

**Prasyarat:** Python 3.10+ (centang *"Add Python to PATH"* saat instalasi).

### Install (1x Klik)
```powershell
git clone https://github.com/vnzzgthb/otomasi-gform.git
cd otomasi-gform
```
1. Klik 2x **`install.bat`** — otomatis membuat `.venv`, menginstall semua library Python, memeriksa Google Chrome / mengunduh Playwright Chromium, dan membuat `.env` dengan `SECRET_KEY` acak.
2. Buka `.env` lalu ubah `APP_USER` & `APP_PASS` sesuai keinginan.
3. Klik 2x **`run.bat`** (atau **`start-cloudflare.bat`** jika ingin langsung terhubung ke Cloudflare Tunnel).

### Update
```powershell
cd otomasi-gform
git pull origin main
install.bat
```

### Uninstall (1x Klik)
- Klik 2x **`uninstall.bat`** (menghentikan server, menghapus `.venv` & cache, lalu menanyakan apakah data pribadi/sesi login ingin ikut dihapus). Setelah selesai, hapus folder `otomasi-gform` jika sudah tidak dipakai.

---

## 2. Linux / Ubuntu / Debian / Armbian / macOS (Install 1x Klik, Update, & Uninstall)

### Install (1x Klik)
```bash
git clone https://github.com/vnzzgthb/otomasi-gform.git
cd otomasi-gform
./install.sh
```
`./install.sh` otomatis:
- Menginstall paket sistem (`python3-venv`, `python3-pip`, `curl`, `xvfb`, `chromium`, font) pada Linux berbasis `apt`.
- Membuat `.venv`, menginstall `requirements.txt`, mengunduh Chromium jika perlu, dan membuat `.env` dengan `SECRET_KEY` acak.
- Mendaftarkan auto-start **`systemd`** sesuai pengaturan di `.env` (`AUTOSTART_APP` & `AUTOSTART_CLOUDFLARE`).

### Konfigurasi Auto-Start Setelah Reboot (di `.env`)
Edit `.env` (`nano ~/otomasi-gform/.env`), lalu jalankan ulang `./install.sh`:
```env
AUTOSTART_APP=true           # true = otomatis menyala saat reboot | false = manual
AUTOSTART_CLOUDFLARE=false   # true = Cloudflare Tunnel otomatis saat reboot | false = manual
CLOUDFLARE_TUNNEL_TOKEN=eyJhIjoi...   # wajib diisi jika AUTOSTART_CLOUDFLARE=true
```
Cek status layanan:
```bash
sudo systemctl status otomasi-gform otomasi-gform-cloudflare --no-pager
```

### Update
```bash
cd ~/otomasi-gform
git checkout -- . && git pull origin main
./install.sh
```

### Uninstall (1x Klik)
```bash
cd ~/otomasi-gform
./uninstall.sh
```
*(Otomatis mematikan & menghapus service `systemd`, container Docker jika ada, `.venv`, dan menanyakan apakah data pribadi ingin ikut dihapus.)*

---

## 3. Docker & CasaOS (AMD64 & ARM64)

Docker sudah menyertakan **Python 3.12 + Chromium + Xvfb (1024×640) + Gunicorn**, ikon aplikasi (`static/icon.svg`), dan metadata **`x-casaos`** lengkap (`port_map: 5000`, `scheme: http`, `index: /`) sehingga logo muncul dan klik aplikasi langsung membuka Dashboard tanpa pesan *"Web aplikasi tidak tersedia"*.

### Cara A: Install Cepat via Docker Compose (Tanpa Build Lokal — Unduh Image GHCR)
```bash
git clone https://github.com/vnzzgthb/otomasi-gform.git
cd otomasi-gform
cp .env.example .env
nano .env   # Ubah APP_USER dan APP_PASS (SECRET_KEY otomatis dibuat jika kosong)
docker compose pull
docker compose up -d
```
*(Dengan Cloudflare Tunnel sekaligus: `docker compose --profile cloudflare up -d`. Jika ingin build manual dari source lokal, tambahkan `--build`.)*

### Cara B: Import Langsung di CasaOS Web UI (Otomatis Ada Logo & Web UI, Tanpa SSH Build!)
> **Penting untuk pengguna CasaOS:** Jika Anda menjalankan `docker compose up -d` lewat SSH/terminal, CasaOS menandai container sebagai *Legacy/Unmanaged* sehingga belum tahu port Web UI-nya (muncul *"Web aplikasi tidak tersedia"*). Agar icon & klik langsung berfungsi 100% di CasaOS, pilih salah satu dari 2 cara berikut:

1. **Cara Terbaik (Import Compose di CasaOS Web UI — 1x Klik Tanpa Build):**
   - Buka **CasaOS Web UI** -> klik **`+`** -> **Install a customized app** -> klik tombol **Import** (ikon panah atas di kanan atas).
   - Tempel langsung isi file **`docker-compose.yml`** (otomatis menarik image multi-arch `ghcr.io/vnzzgthb/otomasi-gform:latest`, sesuaikan volume ke `/DATA/AppData/otomasi-gform/...` bila diinginkan, lalu ubah `APP_PASS`).
   - Klik **Submit** -> Logo **Otomasi GForm** langsung muncul di dashboard CasaOS dan saat diklik langsung membuka `http://<IP-CASAOS>:5000/`!
2. **Cara Cepat (Jika Container Sudah Jalan via CLI atau Pakai Domain Cloudflare):**
   - Di CasaOS Web UI, klik titik tiga (**⋮**) pada container `otomasi-gform` -> **Settings**:
     - **Icon URL:** `https://raw.githubusercontent.com/vnzzgthb/otomasi-gform/main/static/icon.svg`
     - **Web UI (Akses LAN Lokal):** pilih `http`, port `5000`, path `/`
     - **Web UI (Akses Pakai Domain / Cloudflare Tunnel):** pilih **`https`**, kolom domain/host isi **`gform.domainanda.com`**, port **`443`** (atau kosongkan), path **`/`**
     - Klik **Save**.
   - Atau atur otomatis sebelum import di file `.env`:
     ```env
     APP_SCHEME=https
     APP_DOMAIN=gform.domainanda.com
     APP_PORT_MAP=443
     ```

### Cara C: Install 1x Klik di VPS (Docker + Traefik Auto-SSL HTTPS)
Cocok untuk VPS publik yang ingin memakai **Docker + Traefik** (otomatis menginstall Docker jika belum ada, otomatis menginstall Traefik v3 + SSL Let's Encrypt jika belum ada, atau langsung menyambung ke Traefik yang sudah terpasang).

**Persiapan (sekali saja):**
1. Arahkan DNS A-Record domain (misal `gform.domainanda.com`) ke IP VPS.
2. Untuk VPS RAM 2 GB, pastikan ada Swap 2 GB:
   ```bash
   swapoff -a; rm -f /swapfile
   fallocate -l 2G /swapfile || dd if=/dev/zero of=/swapfile bs=1M count=2048
   chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
   grep -q '/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
   ```

**Install:**
```bash
git clone https://github.com/vnzzgthb/otomasi-gform.git
cd otomasi-gform
./install-docker-traefik.sh
```
Installer akan menanyakan **domain** dan **password admin**, lalu otomatis:
- **Mengunduh image jadi dari GitHub** (`ghcr.io/vnzzgthb/otomasi-gform:latest`) — VPS tidak perlu build, jadi ringan & cepat. Jika gagal, otomatis build lokal yang dibatasi (sisakan 1 core CPU & ±40% RAM) agar **SSH tidak putus & VPS tidak restart**. Paksa build lokal dengan `FORCE_LOCAL_BUILD=true ./install-docker-traefik.sh`.
- Mengisi otomatis `MAX_CONCURRENT_RUNS` & `MEM_LIMIT` sesuai RAM VPS.
- Menutup port `5000` dari publik (`BIND_HOST=127.0.0.1`) — akses hanya lewat `https://domain` (Traefik).

> **Tips VPS kecil / koneksi SSH tidak stabil:** setelah `.env` terisi (domain & password), jalankan ulang di background agar tetap lanjut walau SSH putus:
> ```bash
> nohup ./install-docker-traefik.sh < /dev/null > install.log 2>&1 &
> tail -f install.log    # tunggu sampai muncul [SELESAI]
> ```

**Update (VPS Traefik):**
```bash
cd ~/otomasi-gform
git checkout -- . && git pull origin main
nohup ./install-docker-traefik.sh < /dev/null > install.log 2>&1 &
```

**Pakai Cloudflare Tunnel juga di VPS (opsional, sebagai alternatif / cadangan Traefik):** isi `CLOUDFLARE_TUNNEL_TOKEN` di `.env`, lalu:
```bash
docker compose --profile cloudflare up -d --no-build
```
*(Di Cloudflare Zero Trust, arahkan Public Hostname ke `http://otomasi-gform:5000`.)*

### Update Docker / CasaOS
```bash
cd ~/otomasi-gform
git checkout -- . && git pull origin main
docker compose pull
docker compose up -d
```

### Uninstall Docker / CasaOS
- Via CasaOS Web UI: klik titik tiga (**⋮**) pada aplikasi -> **Uninstall**.
- Atau via CLI:
  ```bash
  cd ~/otomasi-gform
  docker compose --profile cloudflare down --rmi local
  ```
  *(Tambahkan `rm -rf data uploads/* foto/* chrome_real_session` jika ingin menghapus seluruh data & sesi login.)*

---

## 4. Menghubungkan ke Cloudflare Tunnel & Cloudflare Zero Trust

Semua fitur (Dashboard, Login Google, Live Chrome interaktif, Upload Foto) berjalan pada **1 port (`5000`)**, sehingga langsung kompatibel dengan Cloudflare Tunnel tanpa membuka port router/firewall.

### Quick Tunnel Gratis (Tanpa Domain)
1. Install `cloudflared`:
   - **Windows:** `winget install --id Cloudflare.cloudflared`
   - **Linux/Armbian:**
     ```bash
     curl -fsSL https://pkg.cloudflare.com/cloudflare-main.gpg | sudo tee /usr/share/keyrings/cloudflare-main.gpg >/dev/null
     echo 'deb [signed-by=/usr/share/keyrings/cloudflare-main.gpg] https://pkg.cloudflare.com/cloudflared any main' | sudo tee /etc/apt/sources.list.d/cloudflared.list
     sudo apt update && sudo apt install -y cloudflared
     ```
2. Kosongkan `CLOUDFLARE_TUNNEL_TOKEN` di `.env`, lalu jalankan `start-cloudflare.bat` (Windows) atau `./start-cloudflare.sh` (Linux/macOS).

### Domain Permanen + Cloudflare Zero Trust Access (Disarankan)
1. Buka **Cloudflare Zero Trust** (`https://one.dash.cloudflare.com/`) -> **Networks** -> **Tunnels** -> **Create a tunnel** -> **Cloudflared**.
2. Salin **Tunnel Token** ke `.env`:
   ```env
   CLOUDFLARE_TUNNEL_TOKEN=eyJhIjoi...
   AUTOSTART_CLOUDFLARE=true
   ```
3. Tambahkan **Public Hostname** (misal `gform.domainanda.com`) -> Service Type `HTTP`:
   - Host (Windows/Linux/Armbian): `127.0.0.1:5000`
   - Docker Compose / VPS Traefik (`--profile cloudflare`): `otomasi-gform:5000`
4. *(Opsional tapi disarankan)* Aktifkan **Access -> Applications -> Self-hosted** untuk membatasi akses hanya ke email/tim Anda.
5. Jalankan:
   - **Linux/Armbian (Auto-start):** `./install.sh`
   - **Windows:** `start-cloudflare.bat`
   - **Docker:** `docker compose --profile cloudflare up -d`

---

## 5. Cara Penggunaan Singkat

1. **Login Dashboard:** Masuk menggunakan `APP_USER` & `APP_PASS` dari `.env` (default `admin` / `gform123` — wajib ganti sebelum dipakai publik).
2. **Login Akun Google:** Buka menu **`Login Google`** di sidebar kiri -> klik/sentuh layar Live Chrome untuk login -> tunggu status berubah menjadi **`Login`** (hijau) -> klik **`Selesai & Simpan`**.
3. **Buat Template & Mapping:** Tempel **Link Google Form** -> klik **Scan** -> upload **Excel** (`.xlsx`/`.xls`) & **Galeri Foto** (jika ada field upload) -> klik **Simpan**.
4. **Pre-Check & Eksekusi:** Klik **Pre-Check** lalu **Eksekusi Semua Baris**. Pantau langsung lewat panel **Live Chrome** di Dashboard.

---

## 6. Checklist Keamanan & Troubleshooting

- **Template Publik Kosong:** `templates_gform.json` tidak di-commit dan `DEFAULT_TEMPLATES = []`.
- **Privasi Terjaga:** `.env`, `templates_gform.json`, `users.json`, `settings.json`, `run_history.json`, `uploads/*`, `foto/*`, dan `chrome_real_session/` otomatis diabaikan `.gitignore`.
- **Chrome CDP Offline:** Klik ikon refresh (`↻`) di samping status `Live Chrome :9222` di kiri bawah sidebar (khusus Admin).
- **Port 5000 Bentrok:** Matikan proses lama (`pkill -f "app.py"`) atau ubah `PORT` di `.env`.
- **`git pull` gagal "local changes would be overwritten":** jalankan `git checkout -- .` lalu `git pull origin main` (file `.env` & data tidak ikut terhapus).
- **VPS lemot / SSH putus saat install Docker:** pastikan Swap 2 GB aktif (`swapon --show`), lalu jalankan installer di background (`nohup ... &`, lihat bagian VPS Traefik).
- **Bersihkan instalasi Docker yang gagal:**
  ```bash
  cd ~/otomasi-gform 2>/dev/null && docker compose down --rmi all --remove-orphans; docker builder prune -af
  ```
