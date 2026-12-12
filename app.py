import csv
import copy
import hmac
import json
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
import traceback
import urllib.request
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from flask import Flask, render_template, request, jsonify, send_file, session, redirect, url_for, Response
import pandas as pd
import requests
from playwright.sync_api import sync_playwright
from features import (
    parse_fb_public_load_data,
    auto_match_excel_col,
    load_users,
    verify_user_credentials,
    upsert_user,
    delete_user,
    load_settings,
    save_settings,
    load_history,
    save_history_entry,
)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def _load_dotenv_file(env_path: str):
    if not os.path.isfile(env_path):
        return
    try:
        with open(env_path, "r", encoding="utf-8") as f:
            for raw_line in f:
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                v = v.strip().strip('"').strip("'")
                if k and k not in os.environ:
                    os.environ[k] = v
    except Exception:
        pass


_load_dotenv_file(os.path.join(BASE_DIR, ".env"))

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "").strip() or secrets.token_hex(32)
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(days=7)

AUTH_ENABLED = os.environ.get("AUTH_ENABLED", "true").strip().lower() not in ("0", "false", "no", "off")
APP_USER = os.environ.get("APP_USER", "admin").strip()
APP_PASS = os.environ.get("APP_PASS", "gform123")

# ===== ANTI-DOUBLE-RUN LOCK & LIVE JOB STATE =====
RUN_LOCK = threading.Lock()
JOB_LOCK = threading.RLock()
STOP_EVENT = threading.Event()
PAUSE_EVENT = threading.Event()
PAUSE_EVENT.set()  # Set = berjalan, Clear = dijeda


class ExecutionStoppedError(Exception):
    """Dilempar saat pengguna menekan tombol Berhenti (Stop)."""
    pass


def _check_stop_or_pause():
    """Cek Stop & Pause secara instan (dipanggil di setiap field & loop tunggu)."""
    if STOP_EVENT.is_set():
        raise ExecutionStoppedError("Eksekusi dihentikan oleh pengguna.")
    while not PAUSE_EVENT.is_set():
        if STOP_EVENT.is_set():
            raise ExecutionStoppedError("Eksekusi dihentikan saat dijeda.")
        time.sleep(0.2)

RUN_STATE = {"running": False, "started_at": None}
GOOGLE_LOGIN_STATE = {
    "active": False,
    "mode": "",
    "procs": [],
    "novnc_port": int(os.environ.get("NOVNC_PORT", "6080")),
}
JOB_STATE = {
    "running": False,
    "paused": False,
    "stop_requested": False,
    "session_id": "",
    "template_name": "",
    "started_at": "",
    "finished_at": "",
    "total": 0,
    "processed": 0,
    "sukses": 0,
    "gagal": 0,
    "lewat": 0,
    "current_row": 0,
    "current_identitas": "",
    "results": [],
    "logs": [],
    "error": "",
}

# Log file untuk traceback yang tidak tertangkap Flask (crash tanpa info)
CRASH_LOG = os.path.join(BASE_DIR, "crash_log.txt")
DATA_DIR = os.environ.get("DATA_DIR", "").strip() or BASE_DIR
UPLOAD_FOLDER = os.path.join(BASE_DIR, "uploads")
FOTO_FOLDER = os.path.join(BASE_DIR, "foto")
PROFILE_FOLDER = os.path.join(BASE_DIR, "chrome_real_session")
SESSIONS_DIR = os.path.join(UPLOAD_FOLDER, "sessions")
SCREENSHOTS_DIR = os.path.join(UPLOAD_FOLDER, "screenshots")
os.makedirs(DATA_DIR, exist_ok=True)
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
os.makedirs(FOTO_FOLDER, exist_ok=True)
os.makedirs(PROFILE_FOLDER, exist_ok=True)
os.makedirs(SESSIONS_DIR, exist_ok=True)
os.makedirs(SCREENSHOTS_DIR, exist_ok=True)
app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER

TEMPLATE_FILE = os.path.join(DATA_DIR, "templates_gform.json")
USERS_FILE = os.path.join(DATA_DIR, "users.json")
SETTINGS_FILE = os.path.join(DATA_DIR, "settings.json")
HISTORY_FILE = os.path.join(DATA_DIR, "run_history.json")
LOG_CSV_FILE = os.path.join(UPLOAD_FOLDER, "log_eksekusi.csv")
CDP_PORT = int(os.environ.get("CDP_PORT", "9222"))
CDP_URL = f"http://127.0.0.1:{CDP_PORT}"

CHROME_CANDIDATES = [
    os.environ.get("CHROME_PATH", "").strip(),
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    os.path.expandvars(r"%LocalAppData%\Google\Chrome\Application\chrome.exe"),
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    shutil.which("google-chrome") or "",
    shutil.which("google-chrome-stable") or "",
    shutil.which("chromium") or "",
    shutil.which("chromium-browser") or "",
]

DEFAULT_FORM_URL = ""

DEFAULT_TEMPLATES = []


def is_cdp_reachable() -> bool:
    try:
        with urllib.request.urlopen(f"{CDP_URL}/json/version", timeout=1.5) as resp:
            return resp.status == 200
    except Exception:
        return False


def find_chrome_exe() -> str:
    for path in CHROME_CANDIDATES:
        if path and os.path.isfile(path):
            return path

    # Fallback: cari Chromium bawaan Playwright (~/.cache/ms-playwright), prioritaskan full chrome sebelum headless_shell
    pw_cache = os.path.join(os.path.expanduser("~"), ".cache", "ms-playwright")
    if os.path.isdir(pw_cache):
        fallback_headless = ""
        for root, _, files in os.walk(pw_cache):
            for fname in ("chrome", "chrome.exe"):
                if fname in files:
                    cand = os.path.join(root, fname)
                    if os.path.isfile(cand):
                        return cand
            if not fallback_headless and "headless_shell" in files:
                cand = os.path.join(root, "headless_shell")
                if os.path.isfile(cand):
                    fallback_headless = cand
        if fallback_headless:
            return fallback_headless
    return ""


def launch_or_restart_chrome_cdp(force_restart: bool = False) -> tuple[bool, str, str]:
    """Hidupkan atau restart Chrome/Chromium CDP pada CDP_PORT lintas OS (Windows/Linux/macOS/Docker)."""
    if not force_restart and is_cdp_reachable():
        return True, f"Chrome CDP (Port {CDP_PORT}) sudah aktif.", find_chrome_exe()

    chrome_exe = find_chrome_exe()
    if not chrome_exe:
        return (
            False,
            "Binary Google Chrome / Chromium tidak ditemukan. Di Linux/Armbian jalankan: sudo apt update && sudo apt install -y chromium",
            "",
        )

    # Jika force_restart, hentikan proses Chromium yang memakai PROFILE_FOLDER
    if force_restart and os.name != "nt":
        try:
            subprocess.run(["pkill", "-f", PROFILE_FOLDER], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3)
            time.sleep(0.8)
        except Exception:
            pass

    # Bersihkan file lock bekas crash
    for lock_name in ("SingletonLock", "SingletonSocket", "SingletonCookie"):
        lp = os.path.join(PROFILE_FOLDER, lock_name)
        if os.path.exists(lp) or os.path.islink(lp):
            try:
                os.remove(lp)
            except Exception:
                pass

    args = [
        chrome_exe,
        f"--remote-debugging-port={CDP_PORT}",
        "--remote-allow-origins=*",
        f"--user-data-dir={PROFILE_FOLDER}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-dev-shm-usage",
        "--disable-blink-features=AutomationControlled",
        "--window-size=1280,720",
    ]

    launch_env = os.environ.copy()
    if os.name != "nt":
        args.extend(["--no-sandbox", "--disable-gpu"])
        is_hs = os.path.basename(chrome_exe).lower().startswith("headless_shell")
        if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
            # Jika Xvfb tersedia (Armbian/Linux/Docker), pakai virtual display 1280x720 (bukan HeadlessChrome 800x600)
            if not is_hs and shutil.which("Xvfb"):
                xvfb_ok = (
                    subprocess.run(["pgrep", "-f", "Xvfb :99"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
                )
                if not xvfb_ok:
                    for stale in ("/tmp/.X99-lock", "/tmp/.X11-unix/X99"):
                        if os.path.exists(stale):
                            try:
                                os.remove(stale)
                            except Exception:
                                pass
                    subprocess.Popen(
                        ["Xvfb", ":99", "-screen", "0", "1280x720x24", "-nolisten", "tcp"],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        start_new_session=True,
                    )
                    time.sleep(1.0)
                launch_env["DISPLAY"] = ":99"
            elif not is_hs:
                args.append("--headless=new")

    args.append("about:blank")

    err_log_path = os.path.join(BASE_DIR, "chrome_cdp_error.log")
    err_fp = None
    try:
        err_fp = open(err_log_path, "wb")
        popen_kwargs = {
            "stdout": subprocess.DEVNULL,
            "stderr": err_fp,
            "env": launch_env,
        }
        if os.name == "nt":
            popen_kwargs["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        else:
            popen_kwargs["start_new_session"] = True

        proc = subprocess.Popen(args, **popen_kwargs)
    except Exception as e:
        if err_fp:
            err_fp.close()
        return False, f"Gagal menjalankan Chrome/Chromium: {e}", chrome_exe

    # Tunggu hingga 12 detik sampai port CDP merespons
    for _ in range(24):
        time.sleep(0.5)
        if is_cdp_reachable():
            if err_fp:
                err_fp.close()
            return True, f"Chrome CDP (Port {CDP_PORT}) berhasil diaktifkan.", chrome_exe
        if proc.poll() is not None:
            break

    if err_fp:
        err_fp.close()

    err_detail = ""
    try:
        with open(err_log_path, "r", encoding="utf-8", errors="ignore") as f:
            lines = [ln.strip() for ln in f.read().splitlines() if ln.strip()]
            if lines:
                err_detail = " | Error: " + " ; ".join(lines[-3:])[:260]
    except Exception:
        pass

    return (
        False,
        f"Chrome ({os.path.basename(chrome_exe)}) gagal aktif di port {CDP_PORT}.{err_detail}",
        chrome_exe,
    )


def ensure_chrome_cdp_running(start_url: str = "", wait_seconds: int = 5) -> tuple[bool, str]:
    if is_cdp_reachable():
        return True, f"Google Chrome Desktop (Port {CDP_PORT}) aktif"

    for _ in range(max(1, wait_seconds)):
        time.sleep(1)
        if is_cdp_reachable():
            time.sleep(0.5)
            return True, f"Google Chrome Desktop (Port {CDP_PORT}) siap setelah menunggu"

    # JANGAN spawn Chrome baru secara paksa — beri pesan jelas agar user aktifkan Chrome CDP
    return False, (
        f"Google Chrome port {CDP_PORT} tidak aktif. "
        "Silakan jalankan run.bat (Windows) atau start.sh (Linux/macOS) untuk membuka Chrome dengan debugging port."
    )


def load_templates():
    if not os.path.exists(TEMPLATE_FILE):
        save_templates(DEFAULT_TEMPLATES)
        return copy.deepcopy(DEFAULT_TEMPLATES)
    try:
        with open(TEMPLATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, list):
                return data
    except Exception:
        pass
    return copy.deepcopy(DEFAULT_TEMPLATES)


def save_templates(templates):
    with open(TEMPLATE_FILE, "w", encoding="utf-8") as f:
        json.dump(templates, f, indent=2, ensure_ascii=False)


def normalize_form_url(raw_url: str, mode: str = "formResponse") -> str:
    url = (raw_url or "").strip()
    if not url:
        url = DEFAULT_FORM_URL
    if not url:
        return ""
    base = re.sub(r"/(viewform|formResponse).*$", "", url).rstrip("/")
    if mode == "viewform":
        return f"{base}/viewform"
    return f"{base}/formResponse"


def clean_cell_value(val) -> str:
    if val is None:
        return ""
    s = str(val).strip()
    if s == "" or s.lower() == "nan":
        return ""
    if "e+" in s.lower() or "e-" in s.lower():
        try:
            d = Decimal(s)
            if d == d.to_integral_value():
                return format(d.quantize(Decimal(1)), "f")
            return format(d.normalize(), "f")
        except (InvalidOperation, ValueError):
            pass
    if s.endswith(".0") and s[:-2].isdigit():
        return s[:-2]
    return s


def resolve_file_path(raw_path: str) -> str:
    p = (raw_path or "").strip().strip('"').strip("'")
    if not p:
        return ""
    if os.path.isabs(p) and os.path.isfile(p):
        return os.path.abspath(p)
    cand_foto = os.path.join(FOTO_FOLDER, p)
    if os.path.isfile(cand_foto):
        return os.path.abspath(cand_foto)
    # Fallback case-insensitive di folder foto/ (penting untuk Linux/Docker yang case-sensitive)
    if os.path.isdir(FOTO_FOLDER):
        p_low = os.path.basename(p).lower()
        for fname in os.listdir(FOTO_FOLDER):
            if fname.lower() == p_low:
                full = os.path.join(FOTO_FOLDER, fname)
                if os.path.isfile(full):
                    return os.path.abspath(full)
    cand_base = os.path.join(BASE_DIR, p)
    if os.path.isfile(cand_base):
        return os.path.abspath(cand_base)
    return ""


def append_csv_logs(log_rows):
    file_exists = os.path.exists(LOG_CSV_FILE)
    fieldnames = ["waktu", "baris", "identitas", "mode", "status", "http_code", "detail", "payload_ringkas"]
    try:
        with open(LOG_CSV_FILE, "a", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            if not file_exists:
                writer.writeheader()
            for item in log_rows:
                writer.writerow({k: item.get(k, "") for k in fieldnames})
    except PermissionError:
        # File log sedang dibuka di Excel/terkunci -> jangan sampai crash, tulis ke file alternatif
        fallback = LOG_CSV_FILE.replace(".csv", f"_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv")
        fallback_exists = os.path.exists(fallback)
        try:
            with open(fallback, "a", newline="", encoding="utf-8-sig") as f:
                writer = csv.DictWriter(f, fieldnames=fieldnames)
                if not fallback_exists:
                    writer.writeheader()
                for item in log_rows:
                    writer.writerow({k: item.get(k, "") for k in fieldnames})
        except Exception:
            pass
    except Exception:
        pass


def split_multi_values(raw_val: str):
    if not raw_val:
        return []
    parts = [x.strip() for x in re.split(r"[,;|\n]+", raw_val) if x.strip()]
    return parts if parts else [raw_val.strip()]


def norm_text(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip().lower())


def match_candidate(target_norm: str, candidates: list) -> bool:
    for c in candidates:
        if not c:
            continue
        if target_norm == c:
            return True
        if len(target_norm) >= 2 and target_norm in c:
            return True
        if len(c) >= 2 and c in target_norm:
            return True
    return False


def get_interactive_question_blocks(page):
    all_items = page.locator('div[role="listitem"]')
    interactive = []
    for i in range(all_items.count()):
        b = all_items.nth(i)
        try:
            has_ctrl = b.locator(
                'input:not([type="hidden"]), textarea, div[role="radio"], div[role="checkbox"], '
                'div[role="listbox"], div[role="textbox"], [contenteditable="true"], '
                'button, div[role="button"]'
            ).count()
            if has_ctrl > 0:
                interactive.append(b)
        except Exception:
            continue
    return interactive if interactive else [all_items.nth(i) for i in range(all_items.count())]


def find_question_block(blocks_list: list, all_items_locator, entry_id: str, fallback_idx: int):
    numeric_id = re.sub(r"^entry\.", "", (entry_id or "")).strip()
    for b in blocks_list:
        try:
            data_params = b.get_attribute("data-params") or ""
        except Exception:
            data_params = ""
        if data_params and (
            (entry_id and entry_id in data_params)
            or (
                numeric_id
                and (
                    f"entry.{numeric_id}" in data_params
                    or f'"{numeric_id}"' in data_params
                    or f"[{numeric_id}" in data_params
                    or f",{numeric_id}," in data_params
                )
            )
        ):
            return b

    for b in blocks_list:
        try:
            html_snippet = b.inner_html()
        except Exception:
            continue
        if (
            (entry_id and entry_id in html_snippet)
            or (
                numeric_id
                and (
                    f"entry.{numeric_id}" in html_snippet
                    or f'"{numeric_id}"' in html_snippet
                    or f"[{numeric_id}" in html_snippet
                    or f",{numeric_id}," in html_snippet
                )
            )
        ):
            return b

    if 0 <= fallback_idx < len(blocks_list):
        return blocks_list[fallback_idx]

    if all_items_locator is not None and 0 <= fallback_idx < all_items_locator.count():
        return all_items_locator.nth(fallback_idx)

    return None


def clear_existing_uploaded_file(page, question_block):
    remove_btns = question_block.locator("button, div[role='button'], span[role='button']").filter(
        has_text=re.compile(r"^(remove|hapus|x|clear|batal)$", re.I)
    )
    if remove_btns.count() > 0:
        for idx in range(remove_btns.count()):
            try:
                btn = remove_btns.nth(idx)
                if btn.is_visible():
                    btn.click(force=True, timeout=2000)
                    time.sleep(0.4)
            except Exception:
                continue

    aria_remove = question_block.locator('[aria-label*="remove" i], [aria-label*="hapus" i], [aria-label*="delete" i]')
    if aria_remove.count() > 0:
        try:
            if aria_remove.first.is_visible():
                aria_remove.first.click(force=True, timeout=2000)
                time.sleep(0.4)
        except Exception:
            pass


def _find_picker_file_input_or_browse(page):
    """Cari input[type=file] atau tombol Jelajah/Browse di dalam iframe Google Drive Picker."""
    # 1. Cek langsung input[type=file] di semua frame (prioritas frame picker)
    frames = list(page.frames)
    picker_frames = [f for f in frames if "picker" in (f.url or "").lower() or "docs.google.com" in (f.url or "").lower()]
    ordered_frames = picker_frames + [f for f in frames if f not in picker_frames]

    for fr in ordered_frames:
        try:
            inp = fr.locator('input[type="file"]')
            if inp.count() > 0:
                return ("input", fr, inp.first)
        except Exception:
            continue

    # 2. Cari tombol Jelajah / Browse di dalam iframe Picker
    for fr in ordered_frames:
        if fr == page.main_frame:
            continue
        try:
            btn = fr.locator("button, div[role='button'], span[role='button']").filter(
                has_text=re.compile(r"^(jelajah|browse|pilih file|select files|select a file|upload)$", re.I)
            )
            if btn.count() > 0 and btn.first.is_visible():
                return ("browse", fr, btn.first)
        except Exception:
            continue

    return (None, None, None)


def upload_and_verify_file(page, question_block, raw_val: str, file_abs_path: str) -> str:
    if not raw_val:
        return "Kosong (dilewati)"
    if not file_abs_path or not os.path.isfile(file_abs_path):
        raise FileNotFoundError(f"File tidak ditemukan di PC/folder foto: '{raw_val}'")

    _check_stop_or_pause()
    file_size_kb = round(os.path.getsize(file_abs_path) / 1024, 1)
    file_name = os.path.basename(file_abs_path)
    file_name_norm = norm_text(file_name)

    question_block.scroll_into_view_if_needed()
    time.sleep(0.3)

    clear_existing_uploaded_file(page, question_block)
    time.sleep(0.3)

    # 1. Cek jika sudah ada input[type="file"] langsung pada blok pertanyaan
    file_inputs = question_block.locator('input[type="file"]')
    if file_inputs.count() > 0:
        file_inputs.first.set_input_files(file_abs_path)
    else:
        # 2. Klik tombol "Tambahkan file" / "Add file" SEKALI untuk membuka Google Drive Picker
        upload_btn = question_block.locator("button, div[role='button'], span[role='button']").filter(
            has_text=re.compile(
                r"upload|file|unggah|tambah|add|pilih|select|browse|telusuri", re.I
            )
        )
        if upload_btn.count() == 0:
            upload_btn = question_block.locator("button, div[role='button'], span[role='button']")
        if upload_btn.count() == 0:
            raise RuntimeError(
                "Elemen input[type='file'] maupun tombol upload tidak ditemukan pada pertanyaan ini."
            )

        upload_btn.first.scroll_into_view_if_needed()
        upload_btn.first.click(timeout=5000)

        # 3. Tunggu iframe Google Drive Picker ("Sisipkan file") muncul via frame_locator
        picker_iframe_sel = 'div.picker-dialog iframe, iframe[src*="picker"]'
        try:
            page.locator(picker_iframe_sel).first.wait_for(state="visible", timeout=15000)
        except Exception:
            # Coba klik ulang sekali jika klik pertama belum memicu modal
            _check_stop_or_pause()
            upload_btn.first.click(force=True, timeout=5000)
            page.locator(picker_iframe_sel).first.wait_for(state="visible", timeout=15000)

        picker = page.frame_locator(picker_iframe_sel).first
        jel_btn = picker.locator('button, div[role="button"]').filter(
            has_text=re.compile(r"jelajah|browse|pilih file|select files|select a file", re.I)
        )
        jel_btn.first.wait_for(state="visible", timeout=15000)
        _check_stop_or_pause()

        # 4. Klik "Jelajah" / "Browse" dengan expect_file_chooser & tunggu upload ke Google Drive selesai
        try:
            with page.expect_response(lambda r: "upload/drive" in r.url, timeout=30000):
                with page.expect_file_chooser(timeout=12000) as fc_info:
                    jel_btn.first.click(timeout=5000)
                fc_info.value.set_files(file_abs_path)
        except ExecutionStoppedError:
            raise
        except Exception:
            # Fallback jika expect_response timeout (misal koneksi lambat / format endpoint berbeda)
            try:
                with page.expect_file_chooser(timeout=10000) as fc_info:
                    jel_btn.first.click(force=True, timeout=5000)
                fc_info.value.set_files(file_abs_path)
            except Exception:
                pass

        # 5. Tunggu hingga 4 detik untuk auto-close Picker; jika masih terbuka, pilih dari tab "Terbaru" -> "Sisipkan"
        for _ in range(8):
            _check_stop_or_pause()
            time.sleep(0.5)
            dlg_vis = (
                page.locator("div.picker-dialog").first.is_visible()
                if page.locator("div.picker-dialog").count() > 0
                else False
            )
            if not dlg_vis:
                break

        dlg_vis = (
            page.locator("div.picker-dialog").first.is_visible()
            if page.locator("div.picker-dialog").count() > 0
            else False
        )
        if dlg_vis:
            _check_stop_or_pause()
            rec_tab = picker.locator('[role="tab"], button, div').filter(
                has_text=re.compile(r"^(terbaru|recent)$", re.I)
            )
            if rec_tab.count() > 0:
                rec_tab.first.click(timeout=5000)
                target_item = picker.get_by_text(file_name, exact=False).first
                target_item.wait_for(state="visible", timeout=15000)
                target_item.click(timeout=5000)
                time.sleep(0.6)
                ins_btn = picker.locator('button, div[role="button"]').filter(
                    has_text=re.compile(r"^(sisipkan|insert|pilih|select)$", re.I)
                )
                if ins_btn.count() > 0:
                    ins_btn.first.click(timeout=5000)
                else:
                    target_item.dblclick(timeout=5000)
                time.sleep(1.0)

    # 6. Verifikasi hingga 30 detik (60 x 0.5s) sampai nama file / tombol hapus muncul di blok pertanyaan
    verified = False
    for _ in range(60):
        _check_stop_or_pause()
        try:
            if page.is_closed():
                raise RuntimeError("Halaman browser tertutup saat proses upload foto berlangsung.")
            block_txt = norm_text(question_block.inner_text())
        except ExecutionStoppedError:
            raise
        except Exception:
            block_txt = ""

        has_remove_ctrl = False
        try:
            rem_cnt = question_block.locator(
                '[aria-label*="remove" i], [aria-label*="hapus" i], [aria-label*="delete" i]'
            ).count()
            has_remove_ctrl = rem_cnt > 0
        except Exception:
            has_remove_ctrl = False

        has_file_name = file_name_norm in block_txt
        has_done_marker = has_remove_ctrl or any(
            k in block_txt for k in ["uploaded", "terunggah", "remove", "hapus"]
        )
        still_uploading = any(
            k in block_txt for k in ["uploading", "mengunggah", "memproses"]
        )

        if (has_file_name or has_done_marker) and not still_uploading:
            verified = True
            time.sleep(0.4)
            break

        time.sleep(0.5)

    if not verified:
        raise RuntimeError(
            f"Upload file '{file_name}' timeout atau belum terkonfirmasi pada form."
        )

    return f"Terupload & terverifikasi: {file_name} ({file_size_kb} KB)"


def parse_date_parts(raw_val: str):
    s = raw_val.strip()
    m_iso = re.match(r"^(\d{4})[/-](\d{1,2})[/-](\d{1,2})$", s)
    if m_iso:
        year, month, day = m_iso.group(1), m_iso.group(2), m_iso.group(3)
        return day.zfill(2), month.zfill(2), year

    parts = re.split(r"[-/.\s]+", s)
    if len(parts) >= 3:
        p0, p1, p2 = parts[0], parts[1], parts[2]
        if len(p0) == 4 and p0.isdigit() and p1.isdigit() and p2.isdigit():
            return p2.zfill(2), p1.zfill(2), p0
        if len(p2) == 4 and p0.isdigit() and p1.isdigit() and p2.isdigit():
            if int(p0) > 12:
                return p0.zfill(2), p1.zfill(2), p2
            if int(p1) > 12:
                return p1.zfill(2), p0.zfill(2), p2
            return p0.zfill(2), p1.zfill(2), p2

    return None


def fill_date_field(page, question_block, raw_val: str) -> str:
    question_block.scroll_into_view_if_needed()
    time.sleep(0.05)

    date_inputs = question_block.locator('input[type="date"]')
    parsed = parse_date_parts(raw_val)

    if date_inputs.count() > 0:
        val_iso = raw_val.strip()
        if parsed:
            day, month, year = parsed
            val_iso = f"{year}-{month}-{day}"
        date_inputs.first.click(force=True)
        date_inputs.first.fill(val_iso)
        return f"Tanggal diisi: '{val_iso}'"

    txt_inputs = question_block.locator(
        'input:not([type="file"]):not([type="radio"]):not([type="checkbox"]):not([type="hidden"])'
    )
    count = txt_inputs.count()

    if count >= 3 and parsed:
        day, month, year = parsed
        block_txt = norm_text(question_block.inner_text())
        aria_0 = norm_text(txt_inputs.nth(0).get_attribute("aria-label") or "")

        month_first = (
            "month" in aria_0
            or "bulan" in aria_0
            or ("mm" in block_txt and "dd" in block_txt and block_txt.find("mm") < block_txt.find("dd"))
        )

        first_val = month if month_first else day
        second_val = day if month_first else month

        for idx, v in enumerate([first_val, second_val, year]):
            inp = txt_inputs.nth(idx)
            inp.click(force=True)
            inp.fill("")
            inp.press_sequentially(v, delay=15)
            time.sleep(0.03)

        return f"Tanggal multi-kolom diisi: '{day}/{month}/{year}' (urutan {'B/T/Y' if month_first else 'T/B/Y'})"

    if count > 0:
        target = txt_inputs.first
        target.click(force=True)
        target.fill("")
        target.press_sequentially(raw_val.strip(), delay=15)
        return f"Tanggal teks diisi: '{raw_val.strip()}'"

    raise RuntimeError("Field tanggal tidak ditemukan.")


def fill_question_block(page, question_block, field_type: str, raw_val: str, file_abs_path: str = "") -> str:
    ftype = (field_type or "short_text").strip().lower()

    if ftype == "file":
        return upload_and_verify_file(page, question_block, raw_val, file_abs_path)

    if not raw_val:
        return "Kosong (dilewati)"

    if ftype in ("short_text", "paragraph", "text"):
        inputs = question_block.locator(
            'input:not([type="file"]):not([type="radio"]):not([type="checkbox"]):not([type="hidden"]), textarea'
        )
        if inputs.count() > 0:
            target_inp = inputs.first
            target_inp.scroll_into_view_if_needed()
            target_inp.click(force=True)
            target_inp.fill(raw_val)
            time.sleep(0.05)
            return f"Diisi ({ftype}): '{raw_val}'"

        alt_inputs = question_block.locator('div[role="textbox"], [contenteditable="true"]')
        if alt_inputs.count() > 0:
            alt_inp = alt_inputs.first
            alt_inp.scroll_into_view_if_needed()
            alt_inp.click(force=True)
            alt_inp.fill(raw_val)
            time.sleep(0.05)
            return f"Diisi ({ftype} textbox): '{raw_val}'"

        raise RuntimeError("Kolom teks tidak ditemukan.")

    if ftype == "date":
        return fill_date_field(page, question_block, raw_val)

    if ftype == "time":
        time_inputs = question_block.locator('input[type="time"]')
        if time_inputs.count() > 0:
            time_inputs.first.fill(raw_val.strip())
            return f"Waktu diisi: '{raw_val.strip()}'"

        txt_inputs = question_block.locator(
            'input:not([type="file"]):not([type="radio"]):not([type="checkbox"]):not([type="hidden"])'
        )
        m = re.match(r"^(\d{1,2})[:.](\d{2})(?::(\d{2}))?$", raw_val.strip())
        if txt_inputs.count() >= 2 and m:
            txt_inputs.nth(0).click(force=True)
            txt_inputs.nth(0).fill("")
            txt_inputs.nth(0).press_sequentially(m.group(1).zfill(2), delay=15)
            txt_inputs.nth(1).click(force=True)
            txt_inputs.nth(1).fill("")
            txt_inputs.nth(1).press_sequentially(m.group(2).zfill(2), delay=15)
            if txt_inputs.count() >= 3 and m.group(3):
                txt_inputs.nth(2).click(force=True)
                txt_inputs.nth(2).fill("")
                txt_inputs.nth(2).press_sequentially(m.group(3).zfill(2), delay=15)
            return f"Waktu diisi: '{raw_val.strip()}'"
        if txt_inputs.count() > 0:
            txt_inputs.first.click(force=True)
            txt_inputs.first.fill(raw_val.strip())
            return f"Waktu teks diisi: '{raw_val.strip()}'"
        raise RuntimeError("Field waktu tidak ditemukan.")

    if ftype in ("grid_radio", "grid_checkbox"):
        role_target = "radio" if ftype == "grid_radio" else "checkbox"
        row_groups = question_block.locator('div[role="radiogroup"], div[role="group"]')
        items = split_multi_values(raw_val)
        matched_count = 0

        for item in items:
            if ":" in item:
                row_label, col_label = [x.strip() for x in item.split(":", 1)]
            elif "=" in item:
                row_label, col_label = [x.strip() for x in item.split("=", 1)]
            else:
                row_label, col_label = "", item

            r_norm = norm_text(row_label)
            c_norm = norm_text(col_label)

            target_container = question_block
            if r_norm and row_groups.count() > 0:
                for g_i in range(row_groups.count()):
                    grp = row_groups.nth(g_i)
                    g_txt = norm_text(
                        (grp.get_attribute("aria-label") or "") + " " + (grp.inner_text() or "")
                    )
                    if match_candidate(r_norm, [g_txt]):
                        target_container = grp
                        break

            opts = target_container.locator(f'div[role="{role_target}"]')
            for o_i in range(opts.count()):
                opt = opts.nth(o_i)
                cands = [
                    norm_text(opt.get_attribute("data-value") or ""),
                    norm_text(opt.get_attribute("aria-label") or ""),
                    norm_text(opt.inner_text() or ""),
                ]
                if match_candidate(c_norm, cands):
                    if (opt.get_attribute("aria-checked") or "").lower() != "true":
                        opt.scroll_into_view_if_needed()
                        opt.click(force=True)
                        time.sleep(0.05)
                    matched_count += 1
                    if ftype == "grid_radio":
                        break

        if matched_count > 0:
            return f"Kisi ({ftype}) dipilih ({matched_count} sel): '{raw_val}'"
        raise RuntimeError(f"Sel kisi tidak cocok untuk nilai '{raw_val}'.")

    if ftype == "dropdown":
        targets = [norm_text(t) for t in split_multi_values(raw_val)]
        listbox = question_block.locator('div[role="listbox"]')
        if listbox.count() > 0:
            listbox.first.scroll_into_view_if_needed()
            listbox.first.click(force=True)
            time.sleep(0.1)
            options = page.locator('div[role="option"]')
            for i in range(options.count()):
                opt = options.nth(i)
                cands = [
                    norm_text(opt.get_attribute("data-value") or ""),
                    norm_text(opt.inner_text() or ""),
                ]
                if any(match_candidate(t, cands) for t in targets):
                    opt.click(force=True)
                    time.sleep(0.05)
                    return f"Dropdown dipilih: '{raw_val}'"

        native_sel = question_block.locator("select")
        if native_sel.count() > 0:
            native_sel.first.select_option(label=raw_val)
            return f"Select dipilih: '{raw_val}'"

        raise RuntimeError(f"Opsi dropdown '{raw_val}' tidak ditemukan.")

    is_multi = ftype in ("checkbox",)
    raw_targets = split_multi_values(raw_val) if is_multi else [raw_val]
    targets = [(rt, norm_text(rt)) for rt in raw_targets]
    role_name = "checkbox" if ftype == "checkbox" else "radio"

    choice_items = question_block.locator(f'div[role="{role_name}"]')
    if choice_items.count() == 0 and role_name == "checkbox":
        choice_items = question_block.locator('div[role="radio"]')

    matched_labels = []
    available_options = []
    other_input = question_block.locator(
        'input:not([type="file"]):not([type="radio"]):not([type="checkbox"]):not([type="hidden"])'
    )

    for i in range(choice_items.count()):
        item = choice_items.nth(i)
        parent_txt = ""
        grandparent_txt = ""
        try:
            parent_txt = item.locator("xpath=..").inner_text() or ""
        except Exception:
            parent_txt = ""
        try:
            grandparent_txt = item.locator("xpath=../..").inner_text() or ""
        except Exception:
            grandparent_txt = ""
        raw_opt_txt = (
            item.get_attribute("data-value")
            or item.get_attribute("aria-label")
            or item.inner_text()
            or parent_txt
            or grandparent_txt
            or ""
        ).strip()
        if raw_opt_txt:
            available_options.append(raw_opt_txt)

    def ensure_checked(el):
        el.scroll_into_view_if_needed()
        time.sleep(0.03)

        if (el.get_attribute("aria-checked") or "").lower() == "true":
            return True

        try:
            el.click(force=True, timeout=2000)
            time.sleep(0.05)
        except Exception:
            pass

        if (el.get_attribute("aria-checked") or "").lower() == "true":
            return True

        try:
            lbl = el.locator("xpath=ancestor::label[1]")
            if lbl.count() > 0:
                lbl.first.click(force=True, timeout=2000)
                time.sleep(0.05)
        except Exception:
            pass

        if (el.get_attribute("aria-checked") or "").lower() == "true":
            return True

        try:
            el.focus()
            time.sleep(0.03)
            page.keyboard.press("Space")
            time.sleep(0.05)
        except Exception:
            pass

        return (el.get_attribute("aria-checked") or "").lower() == "true"

    for raw_t, t in targets:
        found_this = False
        for i in range(choice_items.count()):
            item = choice_items.nth(i)
            parent_txt = ""
            grandparent_txt = ""
            try:
                parent_txt = item.locator("xpath=..").inner_text() or ""
            except Exception:
                parent_txt = ""
            try:
                grandparent_txt = item.locator("xpath=../..").inner_text() or ""
            except Exception:
                grandparent_txt = ""

            cands = [
                norm_text(item.get_attribute("data-value") or ""),
                norm_text(item.get_attribute("aria-label") or ""),
                norm_text(item.inner_text() or ""),
                norm_text(parent_txt),
                norm_text(grandparent_txt),
            ]
            if match_candidate(t, cands):
                ensure_checked(item)
                chosen_txt = (
                    item.get_attribute("data-value")
                    or item.get_attribute("aria-label")
                    or item.inner_text()
                    or parent_txt
                    or raw_t
                ).strip()
                matched_labels.append(chosen_txt)
                found_this = True
                if not is_multi:
                    break

        if not found_this and other_input.count() > 0 and choice_items.count() > 0:
            last_item = choice_items.nth(choice_items.count() - 1)
            ensure_checked(last_item)
            time.sleep(0.05)
            other_input.first.fill(raw_t.strip())
            matched_labels.append(f"Lainnya: {raw_t.strip()}")
            found_this = True

        if not found_this and not is_multi:
            opsi_info = ", ".join(available_options) if available_options else "tidak ada opsi terdeteksi"
            raise RuntimeError(
                f"Opsi '{raw_val}' tidak cocok pada pertanyaan ({ftype}). Opsi terbaca di form: [{opsi_info}]"
            )

    if is_multi and not matched_labels:
        raise RuntimeError(f"Tidak ada kotak centang yang cocok untuk '{raw_val}'.")

    return f"Pilihan ({ftype}) terpilih: {', '.join(matched_labels)}"


def _get_slide_signature(page) -> str:
    try:
        items = page.locator('div[role="listitem"]')
        cnt = items.count()
        parts = []
        for i in range(min(cnt, 5)):
            try:
                parts.append(norm_text(items.nth(i).inner_text())[:80])
            except Exception:
                continue
        return f"{cnt}|" + "||".join(parts)
    except Exception:
        return ""


def click_next_slide_safe(page) -> bool:
    next_re = re.compile(r"^(next|berikutnya|lanjutkan|continue)$", re.I)
    submit_or_back_re = re.compile(r"^(submit|kirim|back|kembali)$", re.I)

    next_btn = page.locator('div[role="button"], button').filter(has_text=next_re)
    if next_btn.count() == 0:
        return False

    prev_sig = _get_slide_signature(page)
    prev_url = page.url

    for attempt in range(3):
        _check_stop_or_pause()
        cur_next = page.locator('div[role="button"], button').filter(has_text=next_re)
        if cur_next.count() == 0:
            # Tombol Berikutnya sudah hilang -> cek apakah sudah di slide baru
            if page.locator('div[role="listitem"]').count() > 0:
                time.sleep(0.3)
                return True
            return False

        try:
            cur_next.first.scroll_into_view_if_needed(timeout=2000)
        except Exception:
            pass
        time.sleep(0.25)

        try:
            cur_next.first.click(force=True, timeout=3000)
        except Exception:
            try:
                cur_next.first.dispatch_event("click")
            except Exception:
                continue

        for _ in range(35):
            _check_stop_or_pause()
            time.sleep(0.2)
            try:
                if page.is_closed():
                    return False
                items_cnt = page.locator('div[role="listitem"]').count()
                if items_cnt == 0:
                    continue
                cur_sig = _get_slide_signature(page)
                has_next_now = page.locator('div[role="button"], button').filter(has_text=next_re).count() > 0
                has_sub_or_back = page.locator('div[role="button"], button').filter(has_text=submit_or_back_re).count() > 0

                if (
                    (cur_sig and prev_sig and cur_sig != prev_sig)
                    or (page.url != prev_url)
                    or (not has_next_now and has_sub_or_back)
                ):
                    time.sleep(0.4)
                    return True
            except ExecutionStoppedError:
                raise
            except Exception:
                time.sleep(0.15)

    return False


def click_submit_form(page):
    submit_btn = page.locator('div[role="button"], button').filter(
        has_text=re.compile(r"^(submit|kirim)$", re.I)
    )
    if submit_btn.count() > 0:
        try:
            submit_btn.first.scroll_into_view_if_needed(timeout=3000)
        except Exception:
            pass
        submit_btn.first.click(force=True, timeout=5000)
    else:
        page.keyboard.press("Enter")


def form_has_existing_content(page) -> bool:
    try:
        text_inputs = page.locator(
            'input:not([type="file"]):not([type="radio"]):not([type="checkbox"]):not([type="hidden"]), textarea'
        )
        for i in range(text_inputs.count()):
            try:
                val = (text_inputs.nth(i).input_value() or "").strip()
                if val:
                    return True
            except Exception:
                continue

        checked_items = page.locator('div[role="radio"][aria-checked="true"], div[role="checkbox"][aria-checked="true"]')
        if checked_items.count() > 0:
            return True

        remove_btns = page.locator("button, div[role='button'], span[role='button']").filter(
            has_text=re.compile(r"^(remove|hapus|clear|batal)$", re.I)
        )
        for i in range(remove_btns.count()):
            try:
                if remove_btns.nth(i).is_visible():
                    return True
            except Exception:
                continue

        aria_remove = page.locator('[aria-label*="remove" i], [aria-label*="hapus" i]')
        if aria_remove.count() > 0:
            for i in range(aria_remove.count()):
                try:
                    if aria_remove.nth(i).is_visible():
                        return True
                except Exception:
                    continue

        body_txt = norm_text(page.inner_text("body"))
        if any(k in body_txt for k in ["draft saved", "draf disimpan", "draf tersimpan", "terunggah", "uploaded"]):
            return True
    except Exception:
        pass

    return False


def try_clear_saved_draft(page) -> bool:
    if not form_has_existing_content(page):
        return False

    clear_btn = page.locator('div[role="button"], button').filter(
        has_text=re.compile(r"^(clear form|kosongkan formulir|clear selection|hapus pilihan|reset)$", re.I)
    )
    if clear_btn.count() > 0:
        try:
            clear_btn.first.scroll_into_view_if_needed(timeout=3000)
            time.sleep(0.2)
            clear_btn.first.click(timeout=3000)
            time.sleep(0.7)
            dlg = page.locator('div[role="dialog"], div[role="alertdialog"]')
            if dlg.count() > 0:
                confirm_btn = dlg.locator('div[role="button"], button').filter(
                    has_text=re.compile(r"^(clear form|kosongkan formulir|ya|yes|ok|reset)$", re.I)
                )
            else:
                confirm_btn = page.locator('div[role="button"], button').filter(
                    has_text=re.compile(r"^(clear form|kosongkan formulir|ya|yes|ok|reset)$", re.I)
                )
            if confirm_btn.count() > 0:
                confirm_btn.last.click(timeout=3000)
                time.sleep(1.2)
            return True
        except Exception:
            return False

    return False


def wait_for_form_or_login(page):
    for _ in range(40):
        _check_stop_or_pause()
        try:
            if page.locator('div[role="listitem"]').count() > 0 and "accounts.google.com" not in page.url:
                return "ready"
        except Exception:
            pass

        try:
            body_txt = norm_text(page.inner_text("body"))
        except Exception:
            body_txt = ""

        if "accounts.google.com" in page.url or ("sign in" in body_txt and "google" in body_txt):
            for _ in range(120):
                _check_stop_or_pause()
                time.sleep(1.0)
                if "accounts.google.com" not in page.url and page.locator('div[role="listitem"]').count() > 0:
                    return "ready"
            return "login_timeout"

        time.sleep(0.5)

    return "timeout"


def submit_via_playwright(
    viewform_url: str,
    mappings: list,
    row_map: dict,
    max_slides: int = 10,
    playwright_instance=None,
    cdp_browser=None,
    is_last_row: bool = False,
    screenshot_path: str = "",
):
    resolved_files = {}
    for item in mappings:
        if item.get("field_type") == "file" and item.get("excel_col"):
            raw_f = row_map.get(item["excel_col"], "")
            if raw_f:
                fp = resolve_file_path(raw_f)
                if not fp:
                    return False, f"File tidak ditemukan: '{raw_f}'", []
                resolved_files[item["entry_id"]] = fp

    slides_configured = [
        int(m.get("slide") or 1)
        for m in mappings
        if (m.get("entry_id") or "").strip() and (m.get("excel_col") or "").strip()
    ]
    highest_slide = max(slides_configured) if slides_configured else 1
    total_slide_limit = max(highest_slide, int(max_slides or 10))

    field_logs = []
    page = None

    cdp_ok, cdp_msg = ensure_chrome_cdp_running(start_url=viewform_url)
    field_logs.append(f"Koneksi browser: {cdp_msg}")
    if not cdp_ok:
        return False, cdp_msg, field_logs

    def _run_with_playwright(pw):
        page = None
        keep_page_open = True  # Tetap buka tab form untuk baris berikutnya, kecuali is_last_row
        succeeded = False
        try:
            field_logs.append("[DEBUG] Memulai koneksi ke Chrome CDP...")
            browser = cdp_browser or pw.chromium.connect_over_cdp(CDP_URL, timeout=6000)
            field_logs.append("[DEBUG] Koneksi CDP berhasil")
            
            # Validasi: Chrome dari run.bat HARUS punya context
            if not browser.contexts:
                field_logs.append("[ERROR] Chrome tidak memiliki context aktif")
                return (
                    False,
                    "Chrome tidak memiliki context aktif. Pastikan Chrome sudah dibuka dari run.bat.",
                    field_logs,
                )
            
            context = browser.contexts[0]
            field_logs.append(f"[DEBUG] Koneksi ke Chrome context aktif, jumlah tab: {len(context.pages)}")
            
            # Cari atau buat tab khusus untuk form (JANGAN pakai tab Flask localhost:5000)
            existing_pages = context.pages
            target_page = None
            
            if existing_pages and len(existing_pages) > 0:
                # Cari tab yang sudah di halaman form
                for p in existing_pages:
                    try:
                        url = p.url
                        if "docs.google.com/forms" in url and ("viewform" in url or "formResponse" in url):
                            target_page = p
                            field_logs.append(f"Menemukan tab form yang sudah terbuka di Chrome")
                            break
                    except Exception:
                        continue
            
            # Kalau tidak ada tab form, buat tab baru di context yang sama
            if target_page is None:
                target_page = context.new_page()
                field_logs.append("[DEBUG] Membuat tab baru untuk form di Chrome yang sudah terbuka")
            
            page = target_page
            field_logs.append(f"[DEBUG] Tab form siap: {page.url[:80]}")
            
            # Pastikan tab fokus
            try:
                page.bring_to_front()
            except Exception:
                pass
            
            # Selalu navigasi bersih ke viewform_url agar state bersih (tidak tersisa modal/slide 2 dari baris sebelumnya)
            field_logs.append("[DEBUG] Navigasi bersih ke form di tab")
            page.goto(viewform_url, wait_until="domcontentloaded", timeout=35000)
            field_logs.append(f"[DEBUG] Navigasi selesai: {page.url[:80]}")

            state = wait_for_form_or_login(page)
            if state == "login_timeout":
                return (
                    False,
                    "Silakan selesaikan login akun Google di jendela Google Chrome desktop yang terbuka, lalu klik Jalankan lagi.",
                    field_logs,
                )
            if state != "ready":
                return (
                    False,
                    f"Halaman pertanyaan form tidak muncul di Chrome desktop. URL saat ini: {page.url}",
                    field_logs,
                )

            if try_clear_saved_draft(page):
                field_logs.append("Formulir terdeteksi sudah ada isinya -> dikosongkan terlebih dahulu")
            else:
                field_logs.append("Formulir masih kosong -> pengosongan formulir dilewati")

            time.sleep(0.5)

            for current_slide in range(1, total_slide_limit + 1):
                if page.is_closed():
                    return False, f"Halaman browser tertutup saat berada di Slide {current_slide}.", field_logs

                all_items_locator = page.locator('div[role="listitem"]')
                blocks_list = get_interactive_question_blocks(page)

                slide_items = [
                    m for m in mappings
                    if (m.get("entry_id") or "").strip()
                    and (m.get("excel_col") or "").strip()
                    and int(m.get("slide") or 1) == current_slide
                ]

                for slide_local_idx, item in enumerate(slide_items):
                    _check_stop_or_pause()
                    # Cek page sebelum setiap field
                    if page.is_closed():
                        return False, f"Halaman browser tertutup saat mengisi Slide {current_slide}.", field_logs
                    
                    entry_id = item["entry_id"].strip()
                    excel_col = item["excel_col"].strip()
                    ftype = (item.get("field_type") or "short_text").strip().lower()
                    raw_val = row_map.get(excel_col, "")

                    target_block = find_question_block(blocks_list, all_items_locator, entry_id, slide_local_idx)
                    if target_block is None:
                        msg = f"Slide {current_slide} | {entry_id} ({excel_col}): Blok pertanyaan tidak ditemukan"
                        field_logs.append(msg)
                        return False, msg, field_logs

                    try:
                        block_title = norm_text(target_block.inner_text())[:45]
                    except Exception:
                        block_title = ""

                    try:
                        detail_fill = fill_question_block(
                            page,
                            target_block,
                            field_type=ftype,
                            raw_val=raw_val,
                            file_abs_path=resolved_files.get(entry_id, ""),
                        )
                        # Jeda setelah mengisi satu field agar DOM stabil
                        time.sleep(0.2)
                        field_logs.append(
                            f"Slide {current_slide} | {entry_id} [{ftype}] ({excel_col}) -> {detail_fill}"
                        )
                    except ExecutionStoppedError:
                        raise
                    except Exception as fe:
                        err_detail = (
                            f"Slide {current_slide} | {entry_id} [{ftype}] ({excel_col}) "
                            f"[Blok: '{block_title}'] -> GAGAL: {str(fe)}"
                        )
                        field_logs.append(err_detail)
                        # Cek apakah error karena page closed
                        if "closed" in str(fe).lower() or page.is_closed():
                            return False, f"Browser tertutup saat mengisi {excel_col}.", field_logs
                        return False, f"{str(fe)} (pada {excel_col} / {entry_id})", field_logs

                has_next_btn = (
                    page.locator('div[role="button"], button')
                    .filter(has_text=re.compile(r"^(next|berikutnya|lanjutkan|continue)$", re.I))
                    .count()
                    > 0
                )

                if current_slide < highest_slide or (has_next_btn and current_slide < total_slide_limit):
                    if has_next_btn:
                        time.sleep(0.2)
                        moved = click_next_slide_safe(page)
                        if not moved or page.is_closed():
                            return (
                                False,
                                f"Gagal berpindah ke slide berikutnya setelah Slide {current_slide}.",
                                field_logs,
                            )
                        time.sleep(0.3)
                        field_logs.append(f"Berpindah dari Slide {current_slide} ke Slide {current_slide + 1}")
                        continue

                break

            if page.is_closed():
                return False, "Halaman browser tertutup sebelum tombol Kirim/Submit ditekan.", field_logs

            # Klik submit dengan error handling
            try:
                click_submit_form(page)
            except Exception as submit_err:
                field_logs.append(f"Submit error: {str(submit_err)}")
                if page.is_closed():
                    return False, "Browser tertutup saat submit.", field_logs
            
            time.sleep(1.0)
            
            # Tunggu sampai form sukses diproses (Google Form response page)
            success_indicators = [
                "your response has been recorded",
                "tanggapan anda telah direkam",
                "respons anda telah direkam",
                "jawaban anda telah direkam",
                "submit another response",
                "kirim tanggapan lain",
                "kirim jawaban lain",
                "form_response",
            ]
            confirmed = False
            for _ in range(12):
                # Cek page sebelum setiap polling
                if page.is_closed():
                    field_logs.append("Browser tertutup saat polling konfirmasi - dianggap sukses")
                    confirmed = True
                    break
                try:
                    cur_url = page.url or ""
                    body_text = norm_text(page.inner_text("body"))
                    if "formResponse" in cur_url or any(k in body_text for k in success_indicators):
                        field_logs.append("Sukses: Form terkirim dan terkonfirmasi")
                        confirmed = True
                        break
                except Exception:
                    pass
                time.sleep(0.5)

            if not confirmed:
                field_logs.append("Peringatan: Halaman konfirmasi sukses Google Form tidak terdeteksi")
                return (
                    False,
                    "Form belum terkonfirmasi terkirim (cek apakah ada pertanyaan wajib yang belum terisi / format salah).",
                    field_logs,
                )

            time.sleep(0.2)
            if is_last_row:
                field_logs.append("Baris terakhir selesai - tab form akan ditutup")
                keep_page_open = False  # Hanya tutup di baris terakhir
            else:
                field_logs.append("Siap lanjut ke baris berikutnya")

            succeeded = True
            return True, "Terkirim & terkonfirmasi halaman sukses Google Form", field_logs
        except ExecutionStoppedError:
            keep_page_open = False
            raise
        except Exception as e:
            err_msg = str(e)
            # Cek apakah error karena page closed
            if "closed" in err_msg.lower() or "disconnected" in err_msg.lower():
                err_msg = f"Browser/CDP terputus: {err_msg}"
            # Saat exception: keep_page_open=False → finally akan close page
            return False, f"Playwright error: {err_msg}", field_logs
        finally:
            # Ambil screenshot otomatis jika baris gagal dan halaman masih terbuka
            if not succeeded and screenshot_path and page and not page.is_closed():
                try:
                    os.makedirs(os.path.dirname(screenshot_path), exist_ok=True)
                    page.screenshot(path=screenshot_path, full_page=True)
                    field_logs.append(f"Screenshot error tersimpan: {os.path.basename(screenshot_path)}")
                except Exception:
                    pass
            # Cleanup: tutup tab form tapi jangan sent tab Flask
            # Hanya close kalau keep_page_open=False (baris terakhir atau error)
            if not keep_page_open and page and not page.is_closed():
                try:
                    url = page.url
                    if "docs.google.com/forms" in url and "viewform" in url:
                        page.close()
                except Exception:
                    pass

    if playwright_instance is not None:
        return _run_with_playwright(playwright_instance)

    with sync_playwright() as p:
        return _run_with_playwright(p)


@app.before_request
def require_login():
    if not AUTH_ENABLED:
        return None
    path = request.path or "/"
    if (
        path == "/login"
        or path.startswith("/static/")
        or path in ("/api/health", "/api/auth/login", "/api/auth/logout", "/api/auth/status")
    ):
        return None
    if session.get("authenticated") is True:
        return None
    if path.startswith("/api/") or path in ("/preview-excel", "/run-all", "/run-start", "/download-log"):
        return jsonify({"ok": False, "error": "Sesi habis atau belum login. Silakan login terlebih dahulu."}), 401
    return redirect(url_for("login_page"))


def _is_admin() -> bool:
    if not AUTH_ENABLED:
        return True
    return session.get("role", "admin") == "admin"


@app.route("/login", methods=["GET"])
def login_page():
    if not AUTH_ENABLED or session.get("authenticated") is True:
        return redirect(url_for("index"))
    return render_template("login.html")


@app.route("/api/auth/status", methods=["GET"])
def api_auth_status():
    return jsonify({
        "ok": True,
        "enabled": AUTH_ENABLED,
        "authenticated": (not AUTH_ENABLED) or (session.get("authenticated") is True),
        "user": session.get("user", "") if session.get("authenticated") else "",
        "role": session.get("role", "admin") if (not AUTH_ENABLED or session.get("authenticated")) else "",
    })


@app.route("/api/auth/login", methods=["POST"])
def api_auth_login():
    if not AUTH_ENABLED:
        return jsonify({"ok": True, "success": True, "role": "admin"})
    data = request.get_json(silent=True) or {}
    username = str(data.get("username") or "").strip()
    password = str(data.get("password") or "")
    matched = verify_user_credentials(username, password, APP_USER, APP_PASS, USERS_FILE)
    if matched:
        session.permanent = True
        session["authenticated"] = True
        session["user"] = matched["username"]
        session["role"] = matched["role"]
        return jsonify({"ok": True, "success": True, "user": matched["username"], "role": matched["role"]})
    return jsonify({"ok": False, "success": False, "error": "ID / Username atau password salah."}), 401


@app.route("/api/auth/logout", methods=["POST"])
def api_auth_logout():
    session.clear()
    return jsonify({"ok": True, "success": True})


@app.route("/")
def index():
    return render_template("index.html", default_form_url=DEFAULT_FORM_URL)


@app.route("/api/health", methods=["GET"])
def api_health():
    return jsonify({
        "ok": True,
        "status": "healthy",
        "cdp_active": is_cdp_reachable(),
        "cdp_port": CDP_PORT,
    })


@app.route("/api/chrome-status", methods=["GET"])
def api_chrome_status():
    return jsonify({
        "ok": True,
        "cdp_active": is_cdp_reachable(),
        "cdp_port": CDP_PORT,
        "running": RUN_STATE["running"],
        "chrome_found": bool(find_chrome_exe()),
    })


@app.route("/api/chrome/restart", methods=["POST"])
def api_chrome_restart():
    if RUN_STATE["running"]:
        return jsonify({
            "ok": False,
            "error": "Tidak bisa me-refresh Chrome CDP saat eksekusi sedang berjalan.",
        }), 409
    data = request.get_json(silent=True) or {}
    force_restart = bool(data.get("force", True))
    ok, msg, chrome_bin = launch_or_restart_chrome_cdp(force_restart=force_restart)
    status_code = 200 if ok else 400
    return jsonify({
        "ok": ok,
        "cdp_active": is_cdp_reachable(),
        "cdp_port": CDP_PORT,
        "chrome_bin": chrome_bin,
        "message": msg,
        "error": "" if ok else msg,
    }), status_code


def _stop_google_login_procs():
    for proc in list(GOOGLE_LOGIN_STATE.get("procs") or []):
        try:
            proc.terminate()
            proc.wait(timeout=2)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
    GOOGLE_LOGIN_STATE["procs"] = []
    if os.name != "nt":
        for pat in ("x11vnc", "websockify"):
            try:
                subprocess.run(["pkill", "-f", pat], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2)
            except Exception:
                pass
        try:
            subprocess.run(["pkill", "-f", PROFILE_FOLDER], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3)
            time.sleep(0.8)
        except Exception:
            pass
    GOOGLE_LOGIN_STATE["active"] = False
    GOOGLE_LOGIN_STATE["mode"] = ""


@app.route("/api/google-login/status", methods=["GET"])
def api_google_login_status():
    has_novnc = (
        os.name != "nt"
        and bool(shutil.which("Xvfb"))
        and bool(shutil.which("x11vnc"))
        and bool(shutil.which("websockify"))
        and os.path.isdir("/usr/share/novnc")
    )
    return jsonify({
        "ok": True,
        "active": bool(GOOGLE_LOGIN_STATE["active"]),
        "mode": GOOGLE_LOGIN_STATE["mode"],
        "novnc_port": GOOGLE_LOGIN_STATE["novnc_port"],
        "novnc_url": os.environ.get("NOVNC_URL", "").strip(),
        "has_novnc_tools": has_novnc,
        "is_linux": os.name != "nt",
    })


@app.route("/api/google-login/toggle", methods=["POST"])
def api_google_login_toggle():
    if not _is_admin():
        return jsonify({"ok": False, "error": "Hanya Admin yang dapat mengubah mode login Google."}), 403
    if RUN_STATE["running"]:
        return jsonify({"ok": False, "error": "Tidak bisa mengaktifkan login Google saat eksekusi sedang berjalan."}), 409

    data = request.get_json(silent=True) or {}
    enable = bool(data.get("enable"))
    novnc_port = GOOGLE_LOGIN_STATE["novnc_port"]

    if not enable:
        _stop_google_login_procs()
        ok, msg, _ = launch_or_restart_chrome_cdp(force_restart=True)
        return jsonify({
            "ok": True,
            "active": False,
            "mode": "",
            "cdp_active": is_cdp_reachable(),
            "message": f"Mode Login Google dimatikan. {msg}",
        })

    # === ENABLE MANUAL GOOGLE LOGIN ===
    chrome_exe = find_chrome_exe()
    if not chrome_exe:
        return jsonify({
            "ok": False,
            "error": "Chrome/Chromium tidak ditemukan. Di Linux/Armbian jalankan: sudo apt update && sudo apt install -y chromium",
        }), 400

    # Windows / macOS Desktop -> buka langsung tab login Google di Chrome dengan profil yang sama
    if os.name == "nt" or (os.environ.get("DISPLAY") and not os.path.exists("/.dockerenv")):
        try:
            args = [
                chrome_exe,
                f"--remote-debugging-port={CDP_PORT}",
                "--remote-allow-origins=*",
                f"--user-data-dir={PROFILE_FOLDER}",
                "--no-first-run",
                "--no-default-browser-check",
                "https://accounts.google.com/",
            ]
            popen_kwargs = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
            if os.name == "nt":
                popen_kwargs["creationflags"] = 0x00000008 | 0x00000200
            else:
                popen_kwargs["start_new_session"] = True
            subprocess.Popen(args, **popen_kwargs)
            GOOGLE_LOGIN_STATE["active"] = True
            GOOGLE_LOGIN_STATE["mode"] = "desktop"
            return jsonify({
                "ok": True,
                "active": True,
                "mode": "desktop",
                "message": "Halaman login Google dibuka di jendela Chrome. Silakan login lalu matikan toggle ini.",
            })
        except Exception as e:
            return jsonify({"ok": False, "error": f"Gagal membuka Chrome: {e}"}), 500

    # Linux Headless / Armbian / Docker -> jalankan Xvfb + Chromium + x11vnc + noVNC
    missing = []
    if not shutil.which("Xvfb"):
        missing.append("xvfb")
    if not shutil.which("x11vnc"):
        missing.append("x11vnc")
    if not shutil.which("websockify"):
        missing.append("websockify")
    if not os.path.isdir("/usr/share/novnc"):
        missing.append("novnc")
    if missing:
        return jsonify({
            "ok": False,
            "error": f"Paket belum terinstall di Linux: {', '.join(missing)}. Jalankan: sudo apt update && sudo apt install -y xvfb x11vnc novnc websockify fluxbox",
        }), 400

    _stop_google_login_procs()

    # Bersihkan lock profil Chrome sebelum buka headful
    for lock_name in ("SingletonLock", "SingletonSocket", "SingletonCookie"):
        lp = os.path.join(PROFILE_FOLDER, lock_name)
        if os.path.exists(lp) or os.path.islink(lp):
            try:
                os.remove(lp)
            except Exception:
                pass

    procs = []
    env_vnc = os.environ.copy()
    env_vnc["DISPLAY"] = ":99"
    vnc_log_path = os.path.join(BASE_DIR, "novnc_error.log")

    try:
        # 1. Pastikan Xvfb :99 benar-benar berjalan (hapus lock yatim jika perlu)
        xvfb_running = (
            subprocess.run(["pgrep", "-f", "Xvfb :99"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
        )
        if not xvfb_running:
            for stale in ("/tmp/.X99-lock", "/tmp/.X11-unix/X99"):
                if os.path.exists(stale):
                    try:
                        os.remove(stale)
                    except Exception:
                        pass
            p_xvfb = subprocess.Popen(
                ["Xvfb", ":99", "-screen", "0", "1280x720x24", "-nolisten", "tcp"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            procs.append(p_xvfb)
            time.sleep(1.2)

        # 2. Window manager ringan (opsional)
        if shutil.which("fluxbox"):
            p_wm = subprocess.Popen(
                ["fluxbox"],
                env=env_vnc,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            procs.append(p_wm)
            time.sleep(0.5)

        # 3. Chromium headful di :99 dengan profil yang SAMA (chrome_real_session) + tetap aktifkan CDP port
        p_chr = subprocess.Popen(
            [
                chrome_exe,
                f"--remote-debugging-port={CDP_PORT}",
                "--remote-allow-origins=*",
                f"--user-data-dir={PROFILE_FOLDER}",
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--disable-gpu",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-blink-features=AutomationControlled",
                "--window-size=1280,720",
                "--window-position=0,0",
                "https://accounts.google.com/",
            ],
            env=env_vnc,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        procs.append(p_chr)
        time.sleep(1.5)

        # 4. x11vnc (bind eksplisit IPv4 127.0.0.1:5900 + flag stabil untuk Xvfb Ubuntu 24.04/Armbian)
        x11vnc_log_path = os.path.join(BASE_DIR, "x11vnc_error.log")
        vnc_cmd = [
            "x11vnc",
            "-display", ":99",
            "-forever",
            "-shared",
            "-listen", "127.0.0.1",
            "-rfbport", "5900",
            "-noxrecord",
            "-noxfixes",
            "-noxdamage",
        ]
        vnc_pass = os.environ.get("VNC_PASS", "").strip()
        if vnc_pass:
            subprocess.run(["x11vnc", "-storepasswd", vnc_pass, "/tmp/vncpass"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            vnc_cmd.extend(["-rfbauth", "/tmp/vncpass"])
        else:
            vnc_cmd.append("-nopass")
        with open(x11vnc_log_path, "wb") as xlf:
            p_vnc = subprocess.Popen(vnc_cmd, env=env_vnc, stdout=xlf, stderr=xlf, start_new_session=True)
        procs.append(p_vnc)

        # Verifikasi port 5900 (x11vnc) benar-benar listening sebelum mulai websockify
        import socket
        vnc_ready = False
        for _ in range(12):
            time.sleep(0.4)
            try:
                with socket.create_connection(("127.0.0.1", 5900), timeout=1.0):
                    vnc_ready = True
                    break
            except Exception:
                if p_vnc.poll() is not None:
                    break

        if not vnc_ready:
            x_err = ""
            try:
                with open(x11vnc_log_path, "r", encoding="utf-8", errors="ignore") as f:
                    x_err = " | " + f.read().strip()[-240:]
            except Exception:
                pass
            GOOGLE_LOGIN_STATE["procs"] = procs
            _stop_google_login_procs()
            return jsonify({"ok": False, "error": f"x11vnc gagal aktif di port 5900{x_err}"}), 500

        # 5. websockify + noVNC di 0.0.0.0:<novnc_port> -> 127.0.0.1:5900
        with open(vnc_log_path, "wb") as lf:
            p_ws = subprocess.Popen(
                ["websockify", "--web", "/usr/share/novnc", f"0.0.0.0:{novnc_port}", "127.0.0.1:5900"],
                stdout=lf,
                stderr=lf,
                start_new_session=True,
            )
        procs.append(p_ws)

        # Verifikasi port noVNC benar-benar aktif (tunggu maks 5 detik)
        novnc_ready = False
        for _ in range(10):
            time.sleep(0.5)
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{novnc_port}/vnc.html", timeout=1.5) as r:
                    if r.status == 200:
                        novnc_ready = True
                        break
            except Exception:
                continue

        if not novnc_ready:
            err_tail = ""
            try:
                with open(vnc_log_path, "r", encoding="utf-8", errors="ignore") as f:
                    err_tail = " | " + f.read().strip()[-240:]
            except Exception:
                pass
            GOOGLE_LOGIN_STATE["procs"] = procs
            _stop_google_login_procs()
            return jsonify({"ok": False, "error": f"noVNC gagal aktif di port {novnc_port}{err_tail}"}), 500

        GOOGLE_LOGIN_STATE["procs"] = procs
        GOOGLE_LOGIN_STATE["active"] = True
        GOOGLE_LOGIN_STATE["mode"] = "novnc"

        return jsonify({
            "ok": True,
            "active": True,
            "mode": "novnc",
            "novnc_port": novnc_port,
            "novnc_url": os.environ.get("NOVNC_URL", "").strip(),
            "message": f"Mode Login Google (noVNC) aktif di port {novnc_port}!",
        })
    except Exception as e:
        GOOGLE_LOGIN_STATE["procs"] = procs
        _stop_google_login_procs()
        return jsonify({"ok": False, "error": f"Gagal memulai mode login Google (noVNC): {e}"}), 500


@app.route("/api/templates", methods=["GET"])
def get_templates():
    return jsonify({"ok": True, "templates": load_templates()})


@app.route("/api/templates/save", methods=["POST"])
def api_save_template():
    data = request.get_json(force=True)
    tpl_id = (data.get("id") or "").strip()
    name = (data.get("name") or "").strip()
    raw_url = (data.get("form_url") or "").strip()
    form_url = normalize_form_url(raw_url, mode="formResponse") if raw_url else ""
    try:
        max_slides = int(data.get("max_slides") or 10)
    except Exception:
        max_slides = 10
    mappings = data.get("mappings") or []

    if not name:
        return jsonify({"ok": False, "error": "Nama template wajib diisi."}), 400

    valid_types = {
        "short_text", "paragraph", "radio", "checkbox", "dropdown",
        "file", "linear_scale", "rating", "grid_radio", "grid_checkbox",
        "date", "time", "text"
    }

    cleaned_mappings = []
    for m in mappings:
        eid = (m.get("entry_id") or "").strip()
        ecol = (m.get("excel_col") or "").strip()
        ftype = (m.get("field_type") or "short_text").strip().lower()
        if ftype not in valid_types:
            ftype = "short_text"
        try:
            slide_num = max(1, int(m.get("slide") or 1))
        except Exception:
            slide_num = 1
        if eid or ecol:
            cleaned_mappings.append({
                "entry_id": eid,
                "excel_col": ecol,
                "field_type": ftype,
                "slide": slide_num,
            })

    templates = load_templates()
    if not tpl_id:
        for t in templates:
            if (t.get("name") or "").strip().lower() == name.lower():
                tpl_id = t.get("id") or ""
                break
    if not tpl_id:
        base_slug = "".join(ch if ch.isalnum() else "_" for ch in name.lower()).strip("_") or "template"
        tpl_id = f"{base_slug}_{int(time.time())}"

    new_item = {
        "id": tpl_id,
        "name": name,
        "form_url": form_url,
        "max_slides": max(1, min(max_slides, 50)),
        "mappings": cleaned_mappings,
    }

    found = False
    for idx, t in enumerate(templates):
        if t.get("id") == tpl_id:
            templates[idx] = new_item
            found = True
            break
    if not found:
        templates.append(new_item)

    save_templates(templates)
    return jsonify({"ok": True, "template": new_item, "templates": templates})


@app.route("/api/templates/delete", methods=["POST"])
def api_delete_template():
    data = request.get_json(force=True)
    tpl_id = (data.get("id") or "").strip()
    templates = load_templates()

    filtered = [t for t in templates if t.get("id") != tpl_id]
    if len(filtered) == len(templates):
        return jsonify({"ok": False, "error": "Template tidak ditemukan."}), 404

    save_templates(filtered)
    return jsonify({"ok": True, "templates": filtered})


@app.route("/download-log")
def download_log():
    if not os.path.exists(LOG_CSV_FILE):
        return "Belum ada file log tersimpan.", 404
    return send_file(LOG_CSV_FILE, as_attachment=True, download_name="log_eksekusi_gform.csv")


@app.route("/preview-excel", methods=["POST"])
def preview_excel():
    file = request.files.get("excel_file")
    if not file or file.filename == "":
        return jsonify({"ok": False, "error": "Pilih file Excel terlebih dahulu."}), 400

    ext = os.path.splitext(file.filename)[1].lower()
    if ext not in [".xlsx", ".xls"]:
        return jsonify({"ok": False, "error": "Format file harus .xlsx atau .xls"}), 400

    save_path = os.path.join(app.config["UPLOAD_FOLDER"], "data_nasabah_aktif.xlsx")
    file.save(save_path)

    try:
        df = pd.read_excel(save_path, dtype=str).fillna("")
        columns = [str(c).strip() for c in df.columns]
        df.columns = columns
        cleaned_rows = []
        for _, r in df.iterrows():
            cleaned_rows.append({col: clean_cell_value(r.get(col, "")) for col in columns})

        return jsonify({
            "ok": True,
            "columns": columns,
            "total_rows": len(cleaned_rows),
            "rows": cleaned_rows
        })
    except Exception as e:
        return jsonify({"ok": False, "error": f"Gagal membaca Excel: {str(e)}"}), 400


@app.route("/run-all", methods=["POST"])
def run_all():
    # ===== GUARD: tolak jika sudah ada eksekusi berjalan (anti double-run) =====
    if RUN_STATE["running"]:
        return jsonify({
            "ok": False,
            "error": (
                "Eksekusi lain sedang berjalan (mulai "
                f"{RUN_STATE['started_at']}). Tunggu sampai selesai."
            ),
        }), 409

    if not RUN_LOCK.acquire(blocking=False):
        return jsonify({
            "ok": False,
            "error": "Eksekusi lain sedang berjalan. Tunggu sampai selesai.",
        }), 409

    RUN_STATE["running"] = True
    RUN_STATE["started_at"] = datetime.now().strftime("%H:%M:%S")
    try:
        return _run_all_impl()
    except Exception as e:
        # Log traceback penuh ke file agar crash bisa didiagnosis
        tb = traceback.format_exc()
        try:
            with open(CRASH_LOG, "a", encoding="utf-8") as f:
                f.write(f"\n{'='*60}\n[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] CRASH di /run-all\n{tb}\n")
        except Exception:
            pass
        print(f"[CRASH] /run-all: {tb}", flush=True)
        return jsonify({"ok": False, "error": f"Error internal eksekusi: {str(e)}"}), 500
    finally:
        RUN_STATE["running"] = False
        RUN_LOCK.release()


def _run_all_impl():
    data = request.get_json(force=True)
    raw_form_url = (data.get("form_url") or "").strip()
    if not raw_form_url or not re.match(r"^https?://", raw_form_url, re.I):
        return jsonify({
            "ok": False,
            "error": "Link Google Form wajib diisi dengan URL yang valid (dimulai dengan https://).",
        }), 400

    post_url = normalize_form_url(raw_form_url, mode="formResponse")
    view_url = normalize_form_url(raw_form_url, mode="viewform")
    tpl_id_req = (data.get("template_id") or "").strip()
    mappings = data.get("mappings") or []

    if not mappings and tpl_id_req:
        for t in load_templates():
            if t.get("id") == tpl_id_req:
                mappings = t.get("mappings") or []
                break

    mappings_snapshot = []
    for m in mappings:
        eid = (m.get("entry_id") or "").strip()
        ecol = (m.get("excel_col") or "").strip()
        ftype = (m.get("field_type") or "short_text").strip().lower()
        try:
            slide_num = max(1, int(m.get("slide") or 1))
        except Exception:
            slide_num = 1
        if eid and ecol:
            mappings_snapshot.append({
                "entry_id": eid,
                "excel_col": ecol,
                "field_type": ftype,
                "slide": slide_num,
            })

    if not mappings_snapshot:
        return jsonify({
            "ok": False,
            "error": "Mapping field belum diisi. Tambahkan minimal 1 baris dengan Entry ID dan Kolom Excel.",
        }), 400

    try:
        delay_sec = max(0.0, min(float(data.get("delay_sec") or 0.5), 15.0))
    except Exception:
        delay_sec = 0.5
    try:
        max_slides = max(1, min(int(data.get("max_slides") or 10), 50))
    except Exception:
        max_slides = 10

    # Selalu gunakan Chrome Desktop yang terlihat (visual), tidak ada mode latar belakang
    use_browser = True

    excel_path = os.path.join(app.config["UPLOAD_FOLDER"], "data_nasabah_aktif.xlsx")
    if not os.path.exists(excel_path):
        return jsonify({"ok": False, "error": "File Excel belum diunggah."}), 400

    df = pd.read_excel(excel_path, dtype=str).fillna("")
    df.columns = [str(c).strip() for c in df.columns]
    total_df_rows = len(df)
    if total_df_rows == 0:
        return jsonify({"ok": False, "error": "File Excel tidak memiliki baris data."}), 400

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
        "Referer": view_url,
    }

    results = []
    pw_ctx = None
    cdp_browser = None

    if use_browser:
        cdp_ok, cdp_msg = ensure_chrome_cdp_running(start_url=view_url, wait_seconds=5)
        if not cdp_ok:
            return jsonify({"ok": False, "error": cdp_msg}), 400

    try:
        if use_browser:
            pw_ctx = sync_playwright().start()
            try:
                if is_cdp_reachable():
                    cdp_browser = pw_ctx.chromium.connect_over_cdp(CDP_URL, timeout=6000)
            except Exception:
                cdp_browser = None

        for idx, row in df.iterrows():
            waktu = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            row_map = {str(k).strip(): clean_cell_value(v) for k, v in row.items()}

            identitas_parts = []
            for key_candidate in ["Nama Nasabah", "Norek", "NIP", "Nama PIC"]:
                if row_map.get(key_candidate):
                    identitas_parts.append(f"{key_candidate}: {row_map[key_candidate]}")
            if not identitas_parts:
                for col_k, col_v in row_map.items():
                    if col_v:
                        identitas_parts.append(f"{col_k}: {col_v}")
                    if len(identitas_parts) >= 2:
                        break
            identitas = " | ".join(identitas_parts[:2]) or f"Baris {idx + 1}"

            row_mappings = copy.deepcopy(mappings_snapshot)
            payload = {}
            for item in row_mappings:
                entry_id = item["entry_id"]
                excel_col = item["excel_col"]
                ftype = item["field_type"]
                val = row_map.get(excel_col, "")
                if ftype in ("checkbox", "grid_checkbox") and val:
                    parts = split_multi_values(val)
                    payload[entry_id] = parts[0] if len(parts) == 1 else parts
                else:
                    payload[entry_id] = val

            payload_ringkas = ", ".join(
                f"[S{m['slide']}]{m['entry_id']}={row_map.get(m['excel_col'], '')}"
                for m in row_mappings
            )

            if all((v == "" or v == []) for v in payload.values()):
                results.append({
                    "waktu": waktu,
                    "baris": idx + 1,
                    "identitas": identitas,
                    "mode": "SKIP",
                    "status": "LEWATI",
                    "http_code": "-",
                    "detail": "Baris kosong / semua field kosong",
                    "field_details": [],
                    "payload_ringkas": payload_ringkas,
                })
            elif use_browser:
                if cdp_browser is None and is_cdp_reachable():
                    try:
                        cdp_browser = pw_ctx.chromium.connect_over_cdp(CDP_URL, timeout=5000)
                    except Exception:
                        cdp_browser = None

                ok, detail_msg, f_logs = submit_via_playwright(
                    view_url,
                    row_mappings,
                    row_map,
                    max_slides=max_slides,
                    playwright_instance=pw_ctx,
                    cdp_browser=cdp_browser,
                    is_last_row=(idx == total_df_rows - 1),
                )
                if delay_sec > 0:
                    f_logs.append(f"Jeda antar baris diterapkan: {delay_sec:.1f} detik")

                results.append({
                    "waktu": waktu,
                    "baris": idx + 1,
                    "identitas": identitas,
                    "mode": "PLAYWRIGHT",
                    "status": "BERHASIL" if ok else "GAGAL",
                    "http_code": "BROWSER",
                    "detail": detail_msg,
                    "field_details": f_logs,
                    "payload_ringkas": payload_ringkas,
                })
            else:
                try:
                    resp = requests.post(post_url, data=payload, headers=headers, timeout=20)
                    ok = resp.status_code in (200, 302)
                    results.append({
                        "waktu": waktu,
                        "baris": idx + 1,
                        "identitas": identitas,
                        "mode": "HTTP_POST",
                        "status": "BERHASIL" if ok else "GAGAL",
                        "http_code": str(resp.status_code),
                        "detail": (
                            "Data diterima endpoint Google Form"
                            if ok
                            else f"Ditolak Google Form (HTTP {resp.status_code})"
                        ),
                        "field_details": [f"Slide 1 | {k}={v}" for k, v in payload.items()],
                        "payload_ringkas": payload_ringkas,
                    })
                except Exception as e:
                    results.append({
                        "waktu": waktu,
                        "baris": idx + 1,
                        "identitas": identitas,
                        "mode": "HTTP_POST",
                        "status": "ERROR",
                        "http_code": "-",
                        "detail": f"Kesalahan koneksi/request: {str(e)}",
                        "field_details": [],
                        "payload_ringkas": payload_ringkas,
                    })

            if delay_sec > 0 and (idx + 1) < total_df_rows:
                time.sleep(delay_sec)
    finally:
        if pw_ctx is not None:
            # Tutup tab form yang dibuka otomatis (biarkan tab Flask tetap terbuka)
            try:
                if cdp_browser is not None:
                    for ctx in cdp_browser.contexts:
                        for pg in ctx.pages:
                            try:
                                url = pg.url
                                if "docs.google.com/forms" in url:
                                    pg.close()
                            except Exception:
                                continue
            except Exception:
                pass

            try:
                pw_ctx.stop()
            except Exception:
                pass

    append_csv_logs(results)

    sukses_count = sum(1 for r in results if r["status"] == "BERHASIL")
    lewat_count = sum(1 for r in results if r["status"] == "LEWATI")
    gagal_count = len(results) - sukses_count - lewat_count

    return jsonify({
        "ok": True,
        "mode_used": "PLAYWRIGHT (Chrome Desktop)" if use_browser else "HTTP_POST (Cepat)",
        "total": len(results),
        "sukses": sukses_count,
        "gagal": gagal_count,
        "lewat": lewat_count,
        "results": results
    })


# ==========================================================================
# FITUR 1: AUTO-SCAN / AUTO-DETECT GOOGLE FORM
# ==========================================================================
@app.route("/api/scan-form", methods=["POST"])
def api_scan_form():
    data = request.get_json(silent=True) or {}
    raw_url = (data.get("form_url") or "").strip()
    excel_columns = data.get("excel_columns") or []
    if not raw_url or not re.match(r"^https?://", raw_url, re.I):
        return jsonify({"ok": False, "error": "Masukkan Link Google Form yang valid terlebih dahulu."}), 400

    view_url = normalize_form_url(raw_url, mode="viewform")
    fields = []
    source = "http"

    # 1. Coba fetch HTML langsung (cepat, cocok untuk form publik)
    try:
        resp = requests.get(
            view_url,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
            timeout=15,
            allow_redirects=True,
        )
        if resp.status_code == 200 and "accounts.google.com" not in resp.url:
            fields = parse_fb_public_load_data(resp.text)
    except Exception:
        fields = []

    # 2. Fallback ke Chrome CDP (untuk form yang mewajibkan login Google)
    if not fields and is_cdp_reachable():
        source = "cdp"
        pw_ctx = None
        temp_page = None
        try:
            pw_ctx = sync_playwright().start()
            browser = pw_ctx.chromium.connect_over_cdp(CDP_URL, timeout=6000)
            if browser.contexts:
                ctx = browser.contexts[0]
                temp_page = ctx.new_page()
                temp_page.goto(view_url, wait_until="domcontentloaded", timeout=25000)
                time.sleep(1.2)
                if "accounts.google.com" not in temp_page.url:
                    fields = parse_fb_public_load_data(temp_page.content())
        except Exception:
            fields = []
        finally:
            if temp_page and not temp_page.is_closed():
                try:
                    temp_page.close()
                except Exception:
                    pass
            if pw_ctx is not None:
                try:
                    pw_ctx.stop()
                except Exception:
                    pass

    if not fields:
        return jsonify({
            "ok": False,
            "error": (
                "Gagal memindai field form secara otomatis. "
                "Pastikan link benar dan jika form wajib login Google, login dulu di Chrome CDP."
            ),
        }), 400

    max_slides = max((f.get("slide", 1) for f in fields), default=1)
    for f in fields:
        f["excel_col"] = auto_match_excel_col(f.get("title", ""), excel_columns)

    return jsonify({
        "ok": True,
        "source": source,
        "max_slides": max_slides,
        "fields": fields,
    })


# ==========================================================================
# FITUR 4: VALIDASI PRA-EKSEKUSI (PRE-CHECK / DRY RUN)
# ==========================================================================
@app.route("/api/precheck", methods=["POST"])
def api_precheck():
    data = request.get_json(silent=True) or {}
    raw_url = (data.get("form_url") or "").strip()
    mappings = data.get("mappings") or []
    row_indices = data.get("row_indices")  # optional list of 1-based row numbers

    errors = []
    warnings = []

    if not raw_url or not re.match(r"^https?://", raw_url, re.I):
        errors.append("Link Google Form kosong atau tidak valid (harus diawali https://).")

    if not is_cdp_reachable():
        errors.append(f"Chrome CDP (port {CDP_PORT}) belum aktif.")

    valid_mappings = [
        m for m in mappings
        if (m.get("entry_id") or "").strip() and (m.get("excel_col") or "").strip()
    ]
    if not valid_mappings:
        errors.append("Belum ada mapping field yang lengkap (Entry ID + Kolom Excel).")

    excel_path = os.path.join(app.config["UPLOAD_FOLDER"], "data_nasabah_aktif.xlsx")
    total_rows = 0
    selected_count = 0
    empty_rows = 0
    missing_files = []

    if not os.path.exists(excel_path):
        errors.append("File Excel belum diunggah.")
    else:
        try:
            df = pd.read_excel(excel_path, dtype=str).fillna("")
            df.columns = [str(c).strip() for c in df.columns]
            total_rows = len(df)
            excel_cols_set = set(df.columns)

            for m in valid_mappings:
                col = m["excel_col"].strip()
                if col not in excel_cols_set:
                    errors.append(f"Kolom Excel '{col}' (untuk {m['entry_id']}) tidak ditemukan di file Excel.")

            target_idx_set = None
            if isinstance(row_indices, list) and len(row_indices) > 0:
                target_idx_set = {int(x) for x in row_indices if str(x).isdigit()}

            for idx, row in df.iterrows():
                row_num = idx + 1
                if target_idx_set is not None and row_num not in target_idx_set:
                    continue
                selected_count += 1
                row_map = {str(k).strip(): clean_cell_value(v) for k, v in row.items()}
                vals = [row_map.get(m["excel_col"].strip(), "") for m in valid_mappings]
                if all(v == "" for v in vals):
                    empty_rows += 1
                    continue
                for m in valid_mappings:
                    if (m.get("field_type") or "").lower() == "file":
                        raw_f = row_map.get(m["excel_col"].strip(), "")
                        if raw_f and not resolve_file_path(raw_f):
                            missing_files.append(f"Baris {row_num}: '{raw_f}'")

            if selected_count == 0:
                errors.append("Tidak ada baris data yang dipilih untuk dieksekusi.")
            if empty_rows > 0:
                warnings.append(f"Ada {empty_rows} baris kosong yang akan dilewati otomatis.")
            if missing_files:
                sample = ", ".join(missing_files[:8])
                extra = f" (+{len(missing_files) - 8} lainnya)" if len(missing_files) > 8 else ""
                errors.append(f"File upload tidak ditemukan di folder foto/: {sample}{extra}")
        except Exception as e:
            errors.append(f"Gagal membaca Excel: {e}")

    return jsonify({
        "ok": True,
        "ready": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "stats": {
            "total_excel_rows": total_rows,
            "selected_rows": selected_count,
            "empty_rows": empty_rows,
            "mapping_count": len(valid_mappings),
            "missing_files_count": len(missing_files),
        },
    })


# ==========================================================================
# FITUR 7: EXPORT / IMPORT TEMPLATE JSON
# ==========================================================================
@app.route("/api/templates/export", methods=["GET"])
def api_export_templates():
    templates = load_templates()
    content = json.dumps(templates, indent=2, ensure_ascii=False)
    return Response(
        content,
        mimetype="application/json",
        headers={"Content-Disposition": "attachment; filename=templates_gform_export.json"},
    )


@app.route("/api/templates/import", methods=["POST"])
def api_import_templates():
    imported = None
    if "file" in request.files:
        f = request.files["file"]
        try:
            imported = json.load(f.stream)
        except Exception as e:
            return jsonify({"ok": False, "error": f"File JSON tidak valid: {e}"}), 400
    else:
        body = request.get_json(silent=True)
        imported = body.get("templates") if isinstance(body, dict) else body

    if not isinstance(imported, list):
        return jsonify({"ok": False, "error": "Format import harus berupa JSON array template."}), 400

    existing = load_templates()
    by_id = {t.get("id"): t for t in existing if t.get("id")}
    added = 0

    for item in imported:
        if not isinstance(item, dict):
            continue
        name = (item.get("name") or "").strip()
        if not name:
            continue
        tid = (item.get("id") or "").strip() or (
            "".join(ch if ch.isalnum() else "_" for ch in name.lower()).strip("_") + f"_{int(time.time())}"
        )
        raw_url = (item.get("form_url") or "").strip()
        clean_tpl = {
            "id": tid,
            "name": name,
            "form_url": normalize_form_url(raw_url, mode="formResponse") if raw_url else "",
            "max_slides": max(1, min(int(item.get("max_slides") or 5), 50)),
            "mappings": item.get("mappings") if isinstance(item.get("mappings"), list) else [],
        }
        by_id[tid] = clean_tpl
        added += 1

    merged = list(by_id.values())
    save_templates(merged)
    return jsonify({"ok": True, "imported_count": added, "templates": merged})


# ==========================================================================
# FITUR 5: BATCH FOTO MANAGER VIA WEB UI
# ==========================================================================
@app.route("/api/foto", methods=["GET"])
def api_list_foto():
    files = []
    if os.path.isdir(FOTO_FOLDER):
        for fname in sorted(os.listdir(FOTO_FOLDER)):
            if fname.startswith("."):
                continue
            fpath = os.path.join(FOTO_FOLDER, fname)
            if os.path.isfile(fpath):
                st = os.stat(fpath)
                files.append({
                    "name": fname,
                    "size_kb": round(st.st_size / 1024, 1),
                    "modified": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"),
                })
    return jsonify({"ok": True, "files": files})


@app.route("/api/foto/upload", methods=["POST"])
def api_upload_foto():
    uploaded = request.files.getlist("files")
    if not uploaded:
        return jsonify({"ok": False, "error": "Pilih minimal satu file untuk diunggah."}), 400

    saved = []
    for f in uploaded:
        if not f or not f.filename:
            continue
        safe_name = os.path.basename(f.filename).strip()
        if not safe_name or safe_name.startswith("."):
            continue
        f.save(os.path.join(FOTO_FOLDER, safe_name))
        saved.append(safe_name)

    return jsonify({"ok": True, "uploaded": saved, "count": len(saved)})


@app.route("/api/foto/delete", methods=["POST"])
def api_delete_foto():
    data = request.get_json(silent=True) or {}
    fname = os.path.basename((data.get("name") or "").strip())
    if not fname or fname.startswith("."):
        return jsonify({"ok": False, "error": "Nama file tidak valid."}), 400
    target = os.path.join(FOTO_FOLDER, fname)
    if not os.path.isfile(target):
        return jsonify({"ok": False, "error": "File tidak ditemukan."}), 404
    try:
        os.remove(target)
        return jsonify({"ok": True, "deleted": fname})
    except Exception as e:
        return jsonify({"ok": False, "error": f"Gagal menghapus file: {e}"}), 500


# ==========================================================================
# FITUR 2, 3, 6, 8, 9, 10: LIVE BACKGROUND RUNNER + PAUSE/STOP + RETRY + SCREENSHOT + HISTORY + NOTIFY
# ==========================================================================
def _append_job_log(text: str, cls: str = "log-info"):
    with JOB_LOCK:
        JOB_STATE["logs"].append({"text": text, "cls": cls})
        if len(JOB_STATE["logs"]) > 2000:
            JOB_STATE["logs"] = JOB_STATE["logs"][-2000:]


def _background_run_worker(
    session_id: str,
    template_name: str,
    view_url: str,
    mappings_snapshot: list,
    delay_sec: float,
    max_slides: int,
    row_indices_filter: list,
):
    pw_ctx = None
    cdp_browser = None
    results = []
    screenshot_on_err = load_settings(SETTINGS_FILE).get("screenshot_on_error", True)

    try:
        excel_path = os.path.join(app.config["UPLOAD_FOLDER"], "data_nasabah_aktif.xlsx")
        df = pd.read_excel(excel_path, dtype=str).fillna("")
        df.columns = [str(c).strip() for c in df.columns]

        target_rows = []
        if row_indices_filter:
            idx_set = set(row_indices_filter)
            for idx, row in df.iterrows():
                if (idx + 1) in idx_set:
                    target_rows.append((idx + 1, row))
        else:
            for idx, row in df.iterrows():
                target_rows.append((idx + 1, row))

        with JOB_LOCK:
            JOB_STATE["total"] = len(target_rows)

        _append_job_log(
            f"[RUN] Memulai {len(target_rows)} baris | Slide maks: {max_slides} | Jeda: {delay_sec}s",
            "log-run",
        )

        cdp_ok, cdp_msg = ensure_chrome_cdp_running(start_url=view_url, wait_seconds=5)
        if not cdp_ok:
            with JOB_LOCK:
                JOB_STATE["error"] = cdp_msg
            _append_job_log(f"[ERROR] {cdp_msg}", "log-err")
            return

        pw_ctx = sync_playwright().start()
        try:
            if is_cdp_reachable():
                cdp_browser = pw_ctx.chromium.connect_over_cdp(CDP_URL, timeout=6000)
        except Exception:
            cdp_browser = None

        total_target = len(target_rows)
        for pos, (row_num, row) in enumerate(target_rows):
            # Cek Stop & Pause sebelum baris baru
            if STOP_EVENT.is_set():
                _append_job_log("[STOP] Eksekusi dihentikan oleh pengguna.", "log-skip")
                break
            try:
                _check_stop_or_pause()
            except ExecutionStoppedError:
                _append_job_log("[STOP] Eksekusi dihentikan saat dijeda.", "log-skip")
                break

            waktu = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            row_map = {str(k).strip(): clean_cell_value(v) for k, v in row.items()}

            identitas_parts = []
            for key_candidate in ["Nama Nasabah", "Norek", "NIP", "Nama PIC"]:
                if row_map.get(key_candidate):
                    identitas_parts.append(f"{key_candidate}: {row_map[key_candidate]}")
            if not identitas_parts:
                for col_k, col_v in row_map.items():
                    if col_v:
                        identitas_parts.append(f"{col_k}: {col_v}")
                    if len(identitas_parts) >= 2:
                        break
            identitas = " | ".join(identitas_parts[:2]) or f"Baris {row_num}"

            with JOB_LOCK:
                JOB_STATE["current_row"] = row_num
                JOB_STATE["current_identitas"] = identitas

            row_mappings = copy.deepcopy(mappings_snapshot)
            payload = {}
            for item in row_mappings:
                val = row_map.get(item["excel_col"], "")
                if item["field_type"] in ("checkbox", "grid_checkbox") and val:
                    parts = split_multi_values(val)
                    payload[item["entry_id"]] = parts[0] if len(parts) == 1 else parts
                else:
                    payload[item["entry_id"]] = val

            payload_ringkas = ", ".join(
                f"[S{m['slide']}]{m['entry_id']}={row_map.get(m['excel_col'], '')}"
                for m in row_mappings
            )

            screenshot_file = ""
            if all((v == "" or v == []) for v in payload.values()):
                item_res = {
                    "waktu": waktu,
                    "baris": row_num,
                    "identitas": identitas,
                    "mode": "SKIP",
                    "status": "LEWATI",
                    "http_code": "-",
                    "detail": "Baris kosong / semua field kosong",
                    "field_details": [],
                    "screenshot": "",
                    "payload_ringkas": payload_ringkas,
                }
            else:
                if cdp_browser is None and is_cdp_reachable():
                    try:
                        cdp_browser = pw_ctx.chromium.connect_over_cdp(CDP_URL, timeout=5000)
                    except Exception:
                        cdp_browser = None

                ss_name = f"err_{session_id}_row{row_num}.png"
                ss_full = os.path.join(SCREENSHOTS_DIR, ss_name) if screenshot_on_err else ""

                try:
                    ok, detail_msg, f_logs = submit_via_playwright(
                        view_url,
                        row_mappings,
                        row_map,
                        max_slides=max_slides,
                        playwright_instance=pw_ctx,
                        cdp_browser=cdp_browser,
                        is_last_row=(pos == total_target - 1),
                        screenshot_path=ss_full,
                    )
                except ExecutionStoppedError:
                    _append_job_log(f"[STOP] Eksekusi dihentikan pada Baris {row_num}.", "log-skip")
                    break
                if not ok and ss_full and os.path.isfile(ss_full):
                    screenshot_file = ss_name
                if delay_sec > 0:
                    f_logs.append(f"Jeda antar baris diterapkan: {delay_sec:.1f} detik")

                item_res = {
                    "waktu": waktu,
                    "baris": row_num,
                    "identitas": identitas,
                    "mode": "PLAYWRIGHT",
                    "status": "BERHASIL" if ok else "GAGAL",
                    "http_code": "BROWSER",
                    "detail": detail_msg,
                    "field_details": f_logs,
                    "screenshot": screenshot_file,
                    "payload_ringkas": payload_ringkas,
                }

            results.append(item_res)
            log_cls = "log-ok" if item_res["status"] == "BERHASIL" else ("log-skip" if item_res["status"] == "LEWATI" else "log-err")
            _append_job_log(
                f"[{item_res['waktu']}] Baris {row_num} ({identitas}) [{item_res['mode']}] -> {item_res['status']} | {item_res['detail']}",
                log_cls,
            )
            for fd in item_res.get("field_details", []):
                _append_job_log(f"└─ {fd}", "log-sub")

            with JOB_LOCK:
                JOB_STATE["results"].append(item_res)
                JOB_STATE["processed"] = len(results)
                if item_res["status"] == "BERHASIL":
                    JOB_STATE["sukses"] += 1
                elif item_res["status"] == "LEWATI":
                    JOB_STATE["lewat"] += 1
                else:
                    JOB_STATE["gagal"] += 1

            if delay_sec > 0 and (pos + 1) < total_target and not STOP_EVENT.is_set():
                slept = 0.0
                while slept < delay_sec and not STOP_EVENT.is_set():
                    step = min(0.25, delay_sec - slept)
                    time.sleep(step)
                    slept += step
    except Exception as e:
        tb = traceback.format_exc()
        try:
            with open(CRASH_LOG, "a", encoding="utf-8") as f:
                f.write(f"\n{'='*60}\n[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] CRASH di worker\n{tb}\n")
        except Exception:
            pass
        with JOB_LOCK:
            JOB_STATE["error"] = f"Error internal eksekusi: {e}"
        _append_job_log(f"[ERROR] {e}", "log-err")
    finally:
        if pw_ctx is not None:
            try:
                if cdp_browser is not None:
                    for ctx in cdp_browser.contexts:
                        for pg in ctx.pages:
                            try:
                                if "docs.google.com/forms" in pg.url:
                                    pg.close()
                            except Exception:
                                continue
            except Exception:
                pass
            try:
                pw_ctx.stop()
            except Exception:
                pass

        finished_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        sukses_c = sum(1 for r in results if r["status"] == "BERHASIL")
        lewat_c = sum(1 for r in results if r["status"] == "LEWATI")
        gagal_c = len(results) - sukses_c - lewat_c

        if results:
            append_csv_logs(results)
            hist_entry = {
                "session_id": session_id,
                "started_at": JOB_STATE.get("started_at", ""),
                "finished_at": finished_at,
                "template_name": template_name or "Manual",
                "total": len(results),
                "sukses": sukses_c,
                "gagal": gagal_c,
                "lewat": lewat_c,
                "stopped": STOP_EVENT.is_set(),
                "screenshots": [
                    {"baris": r["baris"], "file": r["screenshot"], "detail": r["detail"]}
                    for r in results if r.get("screenshot")
                ],
            }
            save_history_entry(HISTORY_FILE, SESSIONS_DIR, hist_entry, results)

        _append_job_log(
            f"[SELESAI] Total: {len(results)} | Berhasil: {sukses_c} | Gagal: {gagal_c} | Lewati: {lewat_c}",
            "log-run",
        )

        with JOB_LOCK:
            JOB_STATE["running"] = False
            JOB_STATE["paused"] = False
            JOB_STATE["finished_at"] = finished_at

        RUN_STATE["running"] = False
        try:
            RUN_LOCK.release()
        except Exception:
            pass


@app.route("/run-start", methods=["POST"])
def api_run_start():
    if RUN_STATE["running"] or not RUN_LOCK.acquire(blocking=False):
        return jsonify({"ok": False, "error": "Eksekusi lain sedang berjalan. Tunggu sampai selesai."}), 409

    data = request.get_json(silent=True) or {}
    raw_form_url = (data.get("form_url") or "").strip()
    if not raw_form_url or not re.match(r"^https?://", raw_form_url, re.I):
        RUN_LOCK.release()
        return jsonify({"ok": False, "error": "Link Google Form wajib diisi dengan URL yang valid (https://...)."}), 400

    mappings = data.get("mappings") or []
    mappings_snapshot = []
    for m in mappings:
        eid = (m.get("entry_id") or "").strip()
        ecol = (m.get("excel_col") or "").strip()
        ftype = (m.get("field_type") or "short_text").strip().lower()
        try:
            slide_num = max(1, int(m.get("slide") or 1))
        except Exception:
            slide_num = 1
        if eid and ecol:
            mappings_snapshot.append({"entry_id": eid, "excel_col": ecol, "field_type": ftype, "slide": slide_num})

    if not mappings_snapshot:
        RUN_LOCK.release()
        return jsonify({"ok": False, "error": "Mapping field belum diisi. Tambahkan minimal 1 mapping."}), 400

    excel_path = os.path.join(app.config["UPLOAD_FOLDER"], "data_nasabah_aktif.xlsx")
    if not os.path.exists(excel_path):
        RUN_LOCK.release()
        return jsonify({"ok": False, "error": "File Excel belum diunggah."}), 400

    try:
        delay_sec = max(0.0, min(float(data.get("delay_sec") or 0.5), 15.0))
    except Exception:
        delay_sec = 0.5
    try:
        max_slides = max(1, min(int(data.get("max_slides") or 10), 50))
    except Exception:
        max_slides = 10

    row_indices_raw = data.get("row_indices")
    row_indices_filter = []
    if isinstance(row_indices_raw, list) and len(row_indices_raw) > 0:
        row_indices_filter = sorted({int(x) for x in row_indices_raw if str(x).isdigit() and int(x) >= 1})

    template_name = (data.get("template_name") or "").strip()
    view_url = normalize_form_url(raw_form_url, mode="viewform")
    session_id = datetime.now().strftime("%Y%m%d_%H%M%S")

    STOP_EVENT.clear()
    PAUSE_EVENT.set()
    RUN_STATE["running"] = True
    RUN_STATE["started_at"] = datetime.now().strftime("%H:%M:%S")

    with JOB_LOCK:
        JOB_STATE.update({
            "running": True,
            "paused": False,
            "stop_requested": False,
            "session_id": session_id,
            "template_name": template_name or "Manual",
            "started_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "finished_at": "",
            "total": 0,
            "processed": 0,
            "sukses": 0,
            "gagal": 0,
            "lewat": 0,
            "current_row": 0,
            "current_identitas": "",
            "results": [],
            "logs": [],
            "error": "",
        })

    t = threading.Thread(
        target=_background_run_worker,
        args=(session_id, template_name, view_url, mappings_snapshot, delay_sec, max_slides, row_indices_filter),
        daemon=True,
    )
    t.start()
    return jsonify({"ok": True, "session_id": session_id})


@app.route("/api/run-progress", methods=["GET"])
def api_run_progress():
    since_log = int(request.args.get("since_log", "0") or 0)
    with JOB_LOCK:
        logs_slice = JOB_STATE["logs"][since_log:]
        return jsonify({
            "ok": True,
            "running": JOB_STATE["running"],
            "paused": JOB_STATE["paused"],
            "stop_requested": JOB_STATE["stop_requested"],
            "session_id": JOB_STATE["session_id"],
            "template_name": JOB_STATE["template_name"],
            "started_at": JOB_STATE["started_at"],
            "finished_at": JOB_STATE["finished_at"],
            "total": JOB_STATE["total"],
            "processed": JOB_STATE["processed"],
            "sukses": JOB_STATE["sukses"],
            "gagal": JOB_STATE["gagal"],
            "lewat": JOB_STATE["lewat"],
            "current_row": JOB_STATE["current_row"],
            "current_identitas": JOB_STATE["current_identitas"],
            "results": list(JOB_STATE["results"]),
            "logs": logs_slice,
            "next_log_index": len(JOB_STATE["logs"]),
            "error": JOB_STATE["error"],
        })


@app.route("/api/run-pause", methods=["POST"])
def api_run_pause():
    if not JOB_STATE["running"]:
        return jsonify({"ok": False, "error": "Tidak ada eksekusi yang sedang berjalan."}), 400
    with JOB_LOCK:
        if PAUSE_EVENT.is_set():
            PAUSE_EVENT.clear()
            JOB_STATE["paused"] = True
            now_paused = True
        else:
            PAUSE_EVENT.set()
            JOB_STATE["paused"] = False
            now_paused = False
    if now_paused:
        _append_job_log("[PAUSE] Eksekusi dijeda sementara.", "log-skip")
    else:
        _append_job_log("[RESUME] Eksekusi dilanjutkan.", "log-run")
    return jsonify({"ok": True, "paused": now_paused})


@app.route("/api/run-stop", methods=["POST"])
def api_run_stop():
    if not JOB_STATE["running"]:
        return jsonify({"ok": False, "error": "Tidak ada eksekusi yang sedang berjalan."}), 400
    STOP_EVENT.set()
    PAUSE_EVENT.set()
    with JOB_LOCK:
        JOB_STATE["stop_requested"] = True
    _append_job_log("[STOP] Permintaan berhenti diterima, menghentikan eksekusi...", "log-skip")
    return jsonify({"ok": True, "stop_requested": True})


# ==========================================================================
# FITUR 8 & 10: RIWAYAT EKSEKUSI & SCREENSHOT ERROR
# ==========================================================================
@app.route("/api/history", methods=["GET"])
def api_get_history():
    return jsonify({"ok": True, "history": load_history(HISTORY_FILE)})


@app.route("/api/history/<session_id>/csv", methods=["GET"])
def api_download_history_csv(session_id):
    safe_id = re.sub(r"[^a-zA-Z0-9_-]", "", session_id or "")
    csv_path = os.path.join(SESSIONS_DIR, f"log_{safe_id}.csv")
    if not safe_id or not os.path.isfile(csv_path):
        return "File log sesi tidak ditemukan.", 404
    return send_file(csv_path, as_attachment=True, download_name=f"log_gform_{safe_id}.csv")


@app.route("/api/history/delete", methods=["POST"])
def api_delete_history():
    data = request.get_json(silent=True) or {}
    sid = re.sub(r"[^a-zA-Z0-9_-]", "", (data.get("session_id") or ""))
    hist = load_history(HISTORY_FILE)
    filtered = [h for h in hist if h.get("session_id") != sid]
    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(filtered, f, indent=2, ensure_ascii=False)
    csv_path = os.path.join(SESSIONS_DIR, f"log_{sid}.csv")
    if os.path.isfile(csv_path):
        try:
            os.remove(csv_path)
        except Exception:
            pass
    return jsonify({"ok": True, "history": filtered})


@app.route("/api/screenshots/<path:filename>", methods=["GET"])
def api_get_screenshot(filename):
    safe_name = os.path.basename(filename or "")
    if not safe_name.endswith(".png"):
        return "File tidak valid.", 400
    full_path = os.path.join(SCREENSHOTS_DIR, safe_name)
    if not os.path.isfile(full_path):
        return "Screenshot tidak ditemukan.", 404
    return send_file(full_path, mimetype="image/png")


# ==========================================================================
# FITUR 9: PENGATURAN SCREENSHOT & DIAGNOSTIK
# ==========================================================================
@app.route("/api/settings", methods=["GET"])
def api_get_settings():
    return jsonify({"ok": True, "settings": load_settings(SETTINGS_FILE), "is_admin": _is_admin()})


@app.route("/api/settings", methods=["POST"])
def api_save_settings():
    if not _is_admin():
        return jsonify({"ok": False, "error": "Hanya Admin yang dapat mengubah pengaturan."}), 403
    data = request.get_json(silent=True) or {}
    saved = save_settings(SETTINGS_FILE, data)
    return jsonify({"ok": True, "settings": saved})


# ==========================================================================
# FITUR 11: MULTI-AKUN / MANAJEMEN USER
# ==========================================================================
@app.route("/api/users", methods=["GET"])
def api_list_users():
    if not _is_admin():
        return jsonify({"ok": False, "error": "Hanya Admin yang dapat melihat daftar user."}), 403
    users = [
        {"username": APP_USER, "role": "admin", "source": "env", "created_at": "Default (.env)"}
    ]
    for u in load_users(USERS_FILE):
        users.append({
            "username": u.get("username", ""),
            "role": u.get("role", "operator"),
            "source": "db",
            "created_at": u.get("created_at", ""),
        })
    return jsonify({"ok": True, "users": users})


@app.route("/api/users/save", methods=["POST"])
def api_save_user():
    if not _is_admin():
        return jsonify({"ok": False, "error": "Hanya Admin yang dapat menambah/mengubah user."}), 403
    data = request.get_json(silent=True) or {}
    uname = (data.get("username") or "").strip()
    if uname.lower() == APP_USER.lower():
        return jsonify({"ok": False, "error": "User default (.env) hanya dapat diubah melalui file .env."}), 400
    ok, msg = upsert_user(USERS_FILE, uname, str(data.get("password") or ""), str(data.get("role") or "operator"))
    if not ok:
        return jsonify({"ok": False, "error": msg}), 400
    return jsonify({"ok": True, "message": msg})


@app.route("/api/users/delete", methods=["POST"])
def api_delete_user():
    if not _is_admin():
        return jsonify({"ok": False, "error": "Hanya Admin yang dapat menghapus user."}), 403
    data = request.get_json(silent=True) or {}
    uname = (data.get("username") or "").strip()
    if uname.lower() == APP_USER.lower():
        return jsonify({"ok": False, "error": "User admin utama (.env) tidak dapat dihapus."}), 400
    ok, msg = delete_user(USERS_FILE, uname)
    if not ok:
        return jsonify({"ok": False, "error": msg}), 404
    return jsonify({"ok": True, "message": msg})


if __name__ == "__main__":
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "5000"))
    # threaded=True: UI tetap responsif selama eksekusi panjang.
    # Anti-double-run dijamin oleh RUN_LOCK.acquire(blocking=False) yang atomik:
    # hanya 1 thread Playwright yang pernah jalan bersamaan -> Chrome tidak bentrok.
    app.run(host=host, port=port, debug=False, use_reloader=False, threaded=True)