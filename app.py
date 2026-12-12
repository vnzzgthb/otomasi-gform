import csv
import copy
import json
import os
import re
import shutil
import subprocess
import threading
import time
import traceback
import urllib.request
from datetime import datetime
from decimal import Decimal, InvalidOperation
from flask import Flask, render_template, request, jsonify, send_file
import pandas as pd
import requests
from playwright.sync_api import sync_playwright

app = Flask(__name__)

# ===== ANTI-DOUBLE-RUN LOCK (mencegah 2 thread Playwright bersamaan -> force close) =====
RUN_LOCK = threading.Lock()
RUN_STATE = {"running": False, "started_at": None}

# Log file untuk traceback yang tidak tertangkap Flask (crash tanpa info)
CRASH_LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "crash_log.txt")
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("DATA_DIR", "").strip() or BASE_DIR
UPLOAD_FOLDER = os.path.join(BASE_DIR, "uploads")
FOTO_FOLDER = os.path.join(BASE_DIR, "foto")
PROFILE_FOLDER = os.path.join(BASE_DIR, "chrome_real_session")
os.makedirs(DATA_DIR, exist_ok=True)
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
os.makedirs(FOTO_FOLDER, exist_ok=True)
os.makedirs(PROFILE_FOLDER, exist_ok=True)
app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER

TEMPLATE_FILE = os.path.join(DATA_DIR, "templates_gform.json")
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
    return ""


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


def upload_and_verify_file(page, question_block, raw_val: str, file_abs_path: str) -> str:
    if not raw_val:
        return "Kosong (dilewati)"
    if not file_abs_path or not os.path.isfile(file_abs_path):
        raise FileNotFoundError(f"File tidak ditemukan di PC/folder foto: '{raw_val}'")

    file_size_kb = round(os.path.getsize(file_abs_path) / 1024, 1)
    file_name = os.path.basename(file_abs_path)
    file_name_norm = norm_text(file_name)

    question_block.scroll_into_view_if_needed()
    time.sleep(0.4)

    clear_existing_uploaded_file(page, question_block)
    time.sleep(0.3)

    file_inputs = question_block.locator('input[type="file"]')
    if file_inputs.count() == 0:
        file_inputs = page.locator('input[type="file"]')

    if file_inputs.count() > 0:
        file_inputs.first.set_input_files(file_abs_path)
    else:
        upload_btn = question_block.locator("button, div[role='button'], span[role='button']").filter(
            has_text=re.compile(
                r"upload|file|unggah|tambah|add|pilih|select|browse|telusuri", re.I
            )
        )
        if upload_btn.count() == 0:
            upload_btn = question_block.locator("button, div[role='button'], span[role='button']")
        if upload_btn.count() == 0:
            upload_btn = page.locator("button, div[role='button'], span[role='button']").filter(
                has_text=re.compile(
                    r"upload|file|unggah|tambah|add|pilih|select|browse|telusuri", re.I
                )
            )

        if upload_btn.count() == 0:
            raise RuntimeError(
                "Elemen input[type='file'] maupun tombol upload tidak ditemukan pada pertanyaan ini."
            )

        try:
            with page.expect_file_chooser(timeout=8000) as fc_info:
                upload_btn.first.click(force=True, timeout=4000)
            file_chooser = fc_info.value
            file_chooser.set_files(file_abs_path)
        except Exception:
            upload_btn.first.click(force=True, timeout=4000)
            time.sleep(0.8)
            file_inputs = page.locator('input[type="file"]')
            if file_inputs.count() == 0:
                for frame in page.frames:
                    f_inp = frame.locator('input[type="file"]')
                    if f_inp.count() > 0:
                        file_inputs = f_inp
                        break
            if file_inputs.count() == 0:
                raise RuntimeError(
                    "Dialog upload file tidak terbuka dan input[type='file'] tidak ditemukan."
                )
            file_inputs.first.set_input_files(file_abs_path)

    # Beri jeda awal agar proses upload dimulai oleh Google Form
    time.sleep(1.2)

    # Tunggu hingga 60 detik (120 x 0.5s) sampai file terdeteksi & selesai diunggah
    verified = False
    for _ in range(120):
        try:
            if page.is_closed():
                raise RuntimeError("Halaman browser tertutup saat proses upload foto berlangsung.")
            block_txt = norm_text(question_block.inner_text())
            page_txt = norm_text(page.inner_text("body"))
        except Exception:
            block_txt = ""
            page_txt = ""

        has_file_name = (file_name_norm in block_txt) or (file_name_norm in page_txt)
        has_done_marker = any(
            k in block_txt or k in page_txt
            for k in ["uploaded", "terunggah", "remove", "hapus"]
        )
        still_uploading = any(
            k in block_txt
            for k in ["uploading", "mengunggah", "cancel", "batal"]
        )

        if (has_file_name or has_done_marker) and not still_uploading:
            verified = True
            # Jeda stabilisasi singkat agar Google Form selesai mengikat ID file sebelum Next/Submit
            time.sleep(0.4)
            break

        time.sleep(0.5)

    if not verified:
        raise RuntimeError(
            f"Upload file '{file_name}' timeout (menunggu 60 detik) atau belum terkonfirmasi pada form."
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
    next_btn = page.locator('div[role="button"], button').filter(
        has_text=re.compile(r"^(next|berikutnya|lanjutkan|continue)$", re.I)
    )
    if next_btn.count() == 0:
        return False

    prev_sig = _get_slide_signature(page)
    prev_url = page.url

    for _ in range(3):
        try:
            next_btn.first.scroll_into_view_if_needed(timeout=2000)
        except Exception:
            pass
        time.sleep(0.3)

        try:
            next_btn.first.click(force=True, timeout=3000)
        except Exception:
            try:
                next_btn.first.dispatch_event("click")
            except Exception:
                continue

        for _ in range(30):
            time.sleep(0.2)
            try:
                if page.is_closed():
                    return False
                cur_sig = _get_slide_signature(page)
                if page.locator('div[role="listitem"]').count() > 0 and (
                    cur_sig != prev_sig or page.url != prev_url
                ):
                    time.sleep(0.3)
                    return True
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

        body_txt = norm_text(page.inner_text("body"))
        if any(k in body_txt for k in ["draft saved", "draf tersimpan", "terunggah", "uploaded"]):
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
            clear_btn.first.click(force=True, timeout=2000)
            time.sleep(0.6)
            confirm_btn = page.locator('div[role="button"], button').filter(
                has_text=re.compile(r"^(clear form|kosongkan formulir|ya|yes|ok|reset)$", re.I)
            )
            if confirm_btn.count() > 0:
                confirm_btn.last.click(force=True, timeout=2000)
                time.sleep(0.8)
            return True
        except Exception:
            return False

    return False


def wait_for_form_or_login(page):
    for _ in range(40):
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
            
            # Navigasi ke form
            current_url = page.url
            if "docs.google.com/forms" not in current_url or "viewform" not in current_url:
                field_logs.append(f"[DEBUG] Navigasi ke form di tab")
                page.goto(viewform_url, wait_until="domcontentloaded", timeout=35000)
                field_logs.append(f"[DEBUG] Navigasi selesai: {page.url[:80]}")
            else:
                field_logs.append(f"[DEBUG] Sudah di halaman form: {current_url[:80]}")
                # Refresh ringan untuk memastikan state bersih
                page.reload(wait_until="domcontentloaded", timeout=35000)
                field_logs.append("[DEBUG] Reload selesai")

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

            return True, "Terkirim & terkonfirmasi halaman sukses Google Form", field_logs
        except Exception as e:
            err_msg = str(e)
            # Cek apakah error karena page closed
            if "closed" in err_msg.lower() or "disconnected" in err_msg.lower():
                err_msg = f"Browser/CDP terputus: {err_msg}"
            # Saat exception: keep_page_open=False → finally akan close page
            return False, f"Playwright error: {err_msg}", field_logs
        finally:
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
    })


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


if __name__ == "__main__":
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "5000"))
    # threaded=True: UI tetap responsif selama eksekusi panjang.
    # Anti-double-run dijamin oleh RUN_LOCK.acquire(blocking=False) yang atomik:
    # hanya 1 thread Playwright yang pernah jalan bersamaan -> Chrome tidak bentrok.
    app.run(host=host, port=port, debug=False, use_reloader=False, threaded=True)