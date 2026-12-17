import csv
import hmac
import json
import os
import re
import threading
from datetime import datetime, timedelta
from werkzeug.security import generate_password_hash, check_password_hash

# Pemetaan tipe pertanyaan internal Google Form (FB_PUBLIC_LOAD_DATA_) -> field_type app
GFORM_TYPE_MAP = {
    0: "short_text",
    1: "paragraph",
    2: "radio",
    3: "dropdown",
    4: "checkbox",
    5: "linear_scale",
    7: "grid_radio",
    9: "date",
    10: "time",
    13: "file",
    18: "rating",
}


def parse_fb_public_load_data(html_text: str) -> list:
    """Ekstrak daftar pertanyaan (slide, entry_id, title, field_type) dari HTML viewform Google Form."""
    if not html_text:
        return []

    m = re.search(r"var\s+FB_PUBLIC_LOAD_DATA_\s*=\s*(\[.*?\]);\s*</script>", html_text, re.S)
    if not m:
        return []

    try:
        data = json.loads(m.group(1))
    except Exception:
        return []

    if not isinstance(data, list) or len(data) < 2 or not isinstance(data[1], list) or len(data[1]) < 2:
        return []

    items = data[1][1]
    if not isinstance(items, list):
        return []

    fields = []
    current_slide = 1

    for q in items:
        if not isinstance(q, list) or len(q) < 4:
            continue
        q_title = str(q[1] or "").strip()
        q_type = q[3]

        # Tipe 8 = Page break / Section header -> pindah ke slide berikutnya
        if q_type == 8:
            current_slide += 1
            continue

        # Tipe 6 = Section description / non-input
        if q_type == 6:
            continue

        sub_items = q[4] if len(q) > 4 and isinstance(q[4], list) else []
        if not sub_items:
            continue

        mapped_type = GFORM_TYPE_MAP.get(q_type, "short_text")

        # Khusus Grid (tipe 7): bisa multi-row (setiap baris punya entry_id sendiri)
        # sub[11][0] == 1 menandakan grid checkbox (multiple selection)
        if q_type == 7:
            for sub in sub_items:
                if not isinstance(sub, list) or not sub:
                    continue
                entry_num = sub[0]
                if not entry_num:
                    continue
                row_lbl = ""
                if len(sub) > 3 and isinstance(sub[3], list) and sub[3]:
                    row_lbl = str(sub[3][0] or "").strip()
                is_grid_cb = (
                    len(sub) > 11
                    and isinstance(sub[11], list)
                    and len(sub[11]) > 0
                    and sub[11][0] == 1
                )
                ft = "grid_checkbox" if is_grid_cb else "grid_radio"
                full_title = f"{q_title} [{row_lbl}]" if row_lbl else q_title
                fields.append({
                    "slide": current_slide,
                    "entry_id": f"entry.{entry_num}",
                    "title": full_title,
                    "field_type": ft,
                })
            continue

        first_sub = sub_items[0]
        if isinstance(first_sub, list) and first_sub and first_sub[0]:
            entry_num = first_sub[0]
            fields.append({
                "slide": current_slide,
                "entry_id": f"entry.{entry_num}",
                "title": q_title,
                "field_type": mapped_type,
            })

    return fields


def auto_match_excel_col(question_title: str, excel_columns: list) -> str:
    """Cocokkan judul pertanyaan Google Form ke nama kolom Excel terdekat."""
    if not question_title or not excel_columns:
        return ""
    q_norm = re.sub(r"[^a-z0-9]+", " ", question_title.lower()).strip()
    if not q_norm:
        return ""

    # 1. Exact normalized match
    for col in excel_columns:
        c_norm = re.sub(r"[^a-z0-9]+", " ", str(col).lower()).strip()
        if c_norm and c_norm == q_norm:
            return col

    # 2. Substring match
    for col in excel_columns:
        c_norm = re.sub(r"[^a-z0-9]+", " ", str(col).lower()).strip()
        if len(c_norm) >= 3 and (c_norm in q_norm or q_norm in c_norm):
            return col

    return ""


# ==========================================================================
# MULTI-USER MANAGEMENT (THREAD-SAFE & ATOMIC WRITE)
# ==========================================================================
_USERS_IO_LOCK = threading.RLock()
_JSON_IO_LOCK = threading.RLock()


def atomic_write_json(file_path: str, payload):
    with _JSON_IO_LOCK:
        parent = os.path.dirname(file_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        tmp_path = f"{file_path}.tmp.{os.getpid()}.{threading.get_ident()}"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, file_path)


def user_workspace_slug(username: str) -> str:
    slug = re.sub(r"[^a-z0-9_-]", "_", (username or "").strip().lower()).strip("_")
    return slug or "default"


def _is_user_expired(user: dict, now: datetime) -> bool:
    exp = str(user.get("expires_at") or "").strip()
    if not exp:
        return False
    try:
        return now >= datetime.strptime(exp, "%Y-%m-%d %H:%M:%S")
    except Exception:
        return False


def load_users(users_file: str, on_expired=None) -> list:
    expired_names = []
    with _USERS_IO_LOCK:
        if not os.path.exists(users_file):
            return []
        try:
            with open(users_file, "r", encoding="utf-8") as f:
                data = json.load(f)
                if not isinstance(data, list):
                    return []
        except Exception:
            return []

        now = datetime.now()
        active = []
        for u in data:
            if not isinstance(u, dict):
                continue
            if _is_user_expired(u, now):
                uname_exp = str(u.get("username") or "").strip()
                if uname_exp:
                    expired_names.append(uname_exp)
            else:
                active.append(u)
        if len(active) != len(data):
            try:
                save_users(users_file, active)
            except Exception:
                pass
    if on_expired and expired_names:
        for exp_u in expired_names:
            try:
                on_expired(exp_u)
            except Exception:
                pass
    return active


def is_user_still_active(username: str, env_user: str, users_file: str, on_expired=None) -> bool:
    return get_user_info(username, env_user, users_file, on_expired=on_expired) is not None


def get_user_info(username: str, env_user: str, users_file: str, on_expired=None):
    uname = (username or "").strip()
    if not uname:
        return None
    if env_user and hmac.compare_digest(uname, env_user):
        return {"username": env_user, "role": "admin", "source": "env", "expires_at": ""}
    for u in load_users(users_file, on_expired=on_expired):
        if hmac.compare_digest(uname, str(u.get("username") or "")):
            return {
                "username": u["username"],
                "role": u.get("role") if u.get("role") in ("admin", "operator") else "operator",
                "source": "db",
                "expires_at": str(u.get("expires_at") or ""),
            }
    return None


def change_user_password(users_file: str, username: str, old_password: str, new_password: str) -> tuple[bool, str]:
    uname = (username or "").strip()
    if not new_password or len(new_password) < 4:
        return False, "Password baru minimal 4 karakter."
    with _USERS_IO_LOCK:
        users = load_users(users_file)
        for u in users:
            if hmac.compare_digest(uname, str(u.get("username") or "")):
                pw_hash = str(u.get("password_hash") or "")
                if not pw_hash or not check_password_hash(pw_hash, old_password or ""):
                    return False, "Password lama salah."
                u["password_hash"] = generate_password_hash(new_password)
                u["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                save_users(users_file, users)
                return True, "Password berhasil diubah."
        return False, "Akun tidak ditemukan atau sudah kedaluwarsa."


def save_users(users_file: str, users: list):
    with _USERS_IO_LOCK:
        atomic_write_json(users_file, users)


def verify_user_credentials(username: str, password: str, env_user: str, env_pass: str, users_file: str, on_expired=None):
    """Cek kredensial terhadap admin .env maupun user tambahan di users.json.
    Return dict {'username': ..., 'role': 'admin'|'operator'} jika valid, else None."""
    if env_user and hmac.compare_digest(username, env_user) and hmac.compare_digest(password, env_pass):
        return {"username": env_user, "role": "admin", "source": "env"}

    for u in load_users(users_file, on_expired=on_expired):
        if hmac.compare_digest(username, str(u.get("username") or "")):
            pw_hash = str(u.get("password_hash") or "")
            if pw_hash and check_password_hash(pw_hash, password):
                return {
                    "username": u["username"],
                    "role": u.get("role") if u.get("role") in ("admin", "operator") else "operator",
                    "source": "db",
                }
    return None


def upsert_user(
    users_file: str,
    username: str,
    password: str,
    role: str = "operator",
    duration_days=None,
) -> tuple[bool, str]:
    uname = (username or "").strip()
    if not uname or len(uname) < 2:
        return False, "Username minimal 2 karakter."
    if not re.match(r"^[A-Za-z0-9_.-]{2,40}$", uname):
        return False, "Username hanya boleh huruf, angka, titik (.), garis bawah (_), atau strip (-), maks 40 karakter."
    if role not in ("admin", "operator"):
        role = "operator"

    days = 0
    if role == "operator" and duration_days not in (None, "", 0, "0"):
        try:
            days = int(duration_days)
        except Exception:
            return False, "Masa berlaku harus berupa angka hari (0 atau kosong untuk Lifetime)."
        if days < 0:
            return False, "Masa berlaku tidak boleh negatif."

    expires_at = (
        (datetime.now() + timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
        if (role == "operator" and days > 0)
        else ""
    )
    dur_label = f"{days} hari (s/d {expires_at})" if expires_at else "Lifetime"

    with _USERS_IO_LOCK:
        users = load_users(users_file)
        new_slug = user_workspace_slug(uname)
        for u in users:
            existing_u = str(u.get("username") or "")
            if existing_u.lower() == uname.lower():
                u["role"] = role
                u["duration_days"] = days
                u["expires_at"] = expires_at
                if password:
                    u["password_hash"] = generate_password_hash(password)
                u["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                save_users(users_file, users)
                return True, f"User '{uname}' diperbarui ({dur_label})."
            if user_workspace_slug(existing_u) == new_slug:
                return False, f"Username '{uname}' bentrok dengan akun '{existing_u}'."

        if not password or len(password) < 4:
            return False, "Password minimal 4 karakter untuk user baru."

        users.append({
            "username": uname,
            "role": role,
            "duration_days": days,
            "expires_at": expires_at,
            "password_hash": generate_password_hash(password),
            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        })
        save_users(users_file, users)
        return True, f"User '{uname}' berhasil ditambahkan ({dur_label})."


def delete_user(users_file: str, username: str) -> tuple[bool, str]:
    uname = (username or "").strip()
    with _USERS_IO_LOCK:
        users = load_users(users_file)
        filtered = [u for u in users if u.get("username", "").lower() != uname.lower()]
        if len(filtered) == len(users):
            return False, "User tidak ditemukan."
        save_users(users_file, filtered)
        return True, f"User '{uname}' dihapus."


# ==========================================================================
# SETTINGS (EKSEKUSI & LIVE CHROME)
# ==========================================================================
DEFAULT_SETTINGS = {
    "auto_show_live_on_run": True,
}


def load_settings(settings_file: str) -> dict:
    out = dict(DEFAULT_SETTINGS)
    if os.path.exists(settings_file):
        try:
            with open(settings_file, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    out.update(data)
        except Exception:
            pass
    return out


def save_settings(settings_file: str, payload: dict) -> dict:
    cur = load_settings(settings_file)
    for k in DEFAULT_SETTINGS:
        if k in payload:
            if isinstance(DEFAULT_SETTINGS[k], bool):
                cur[k] = bool(payload[k])
            else:
                cur[k] = str(payload[k] or "").strip()
    atomic_write_json(settings_file, cur)
    return cur


# ==========================================================================
# EXECUTION HISTORY & SESSION CSV
# ==========================================================================
def load_history(history_file: str) -> list:
    if not os.path.exists(history_file):
        return []
    try:
        with open(history_file, "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, list):
                return data
    except Exception:
        pass
    return []


def save_history_entry(history_file: str, sessions_dir: str, entry: dict, results: list):
    os.makedirs(sessions_dir, exist_ok=True)
    sid = entry["session_id"]
    csv_path = os.path.join(sessions_dir, f"log_{sid}.csv")
    fieldnames = ["waktu", "baris", "identitas", "mode", "status", "http_code", "detail", "payload_ringkas"]
    try:
        with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            for r in results:
                writer.writerow({k: r.get(k, "") for k in fieldnames})
    except Exception:
        pass

    hist = load_history(history_file)
    hist.insert(0, entry)
    hist = hist[:100]  # Simpan 100 sesi terbaru
    atomic_write_json(history_file, hist)
