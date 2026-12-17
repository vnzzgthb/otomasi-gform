import csv
import copy
import hmac
import io
import ipaddress
import json
import os
import queue
import re
import secrets
import shutil
import subprocess
import threading
import time
import traceback
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from flask import Flask, g, render_template, request, jsonify, send_file, session, redirect, url_for, Response
from itsdangerous import URLSafeSerializer, URLSafeTimedSerializer, BadSignature
from werkzeug.middleware.proxy_fix import ProxyFix
import pandas as pd
import requests
from playwright.sync_api import sync_playwright
from features import (
    atomic_write_json,
    user_workspace_slug,
    parse_fb_public_load_data,
    auto_match_excel_col,
    load_users,
    is_user_still_active,
    get_user_info,
    change_user_password,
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
                v = v.strip()
                if v[:1] not in ("'", '"') and " #" in v:
                    v = v.split(" #", 1)[0].strip()  # dukung komentar inline: KEY=nilai  # catatan
                v = v.strip('"').strip("'")
                if k and k not in os.environ:
                    os.environ[k] = v
    except Exception:
        pass


_load_dotenv_file(os.path.join(BASE_DIR, ".env"))
DATA_DIR = os.environ.get("DATA_DIR", "").strip() or BASE_DIR
os.makedirs(DATA_DIR, exist_ok=True)


def _load_or_create_secret_key() -> str:
    env_key = os.environ.get("SECRET_KEY", "").strip()
    if env_key:
        return env_key
    key_file = os.path.join(DATA_DIR, ".secret_key")
    try:
        if os.path.isfile(key_file):
            saved = open(key_file, "r", encoding="utf-8").read().strip()
            if len(saved) >= 32:
                return saved
    except Exception:
        pass
    new_key = secrets.token_hex(32)
    try:
        with open(key_file, "w", encoding="utf-8") as f:
            f.write(new_key)
        try:
            os.chmod(key_file, 0o600)
        except Exception:
            pass
    except Exception:
        pass
    return new_key


app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)
app.config["MAX_CONTENT_LENGTH"] = 50 * 1024 * 1024  # 50 MB max upload
app.secret_key = _load_or_create_secret_key()
SESSION_TIMEOUT_MINUTES = max(5, int(os.environ.get("SESSION_TIMEOUT_MINUTES", "60") or "60"))
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(minutes=SESSION_TIMEOUT_MINUTES)
app.config["SESSION_REFRESH_EACH_REQUEST"] = False

AUTH_LOCK = threading.RLock()
REVOKED_SESSIONS = set()
ACTIVE_OPERATOR_SID = {}  # username_lower -> sid aktif (anti account sharing: 1 operator = 1 device)
LOGIN_FAIL_TRACKER = {}   # ip -> [timestamps]
LOGIN_MAX_ATTEMPTS = max(3, int(os.environ.get("LOGIN_MAX_ATTEMPTS", "5") or "5"))
LOGIN_WINDOW_SEC = max(60, int(os.environ.get("LOGIN_WINDOW_SEC", "300") or "300"))
LIVE_IDLE_TIMEOUT_SEC = max(60, int(os.environ.get("LIVE_IDLE_TIMEOUT_SEC", "300") or "300"))
MAX_USER_FOTO_MB = max(10, int(os.environ.get("MAX_USER_FOTO_MB", "100") or "100"))


def _is_trusted_proxy_peer(addr: str) -> bool:
    if not addr:
        return False
    try:
        ip_obj = ipaddress.ip_address(addr.strip())
        return ip_obj.is_loopback or ip_obj.is_private
    except ValueError:
        return False


def _client_ip() -> str:
    raw_peer = str(request.environ.get("werkzeug.proxy_fix.orig", {}).get("REMOTE_ADDR") or request.environ.get("REMOTE_ADDR") or request.remote_addr or "").strip()
    if _is_trusted_proxy_peer(raw_peer):
        cf_ip = (request.headers.get("CF-Connecting-IP") or "").strip()
        if cf_ip:
            return cf_ip
        xff = (request.headers.get("X-Forwarded-For") or "").strip()
        if xff:
            first_ip = xff.split(",")[0].strip()
            if first_ip:
                return first_ip
        real_ip = (request.headers.get("X-Real-IP") or "").strip()
        if real_ip:
            return real_ip
    return (request.remote_addr or raw_peer or "unknown").strip()


_CLIENT_CID_COOKIE = "gform_cid"


def _cid_serializer() -> URLSafeSerializer:
    return URLSafeSerializer(app.secret_key, salt="otomasi-gform-client-cid-v1")


def _read_valid_client_cid() -> str:
    raw = (request.cookies.get(_CLIENT_CID_COOKIE) or "").strip()
    if not raw:
        return ""
    try:
        val = _cid_serializer().loads(raw)
        if isinstance(val, str) and 16 <= len(val) <= 64:
            return val
    except BadSignature:
        pass
    return ""


def _ensure_client_cid_cookie(resp, existing_cid: str = ""):
    cid = existing_cid or _read_valid_client_cid()
    if not cid:
        cid = secrets.token_hex(16)
        resp.set_cookie(
            _CLIENT_CID_COOKIE,
            _cid_serializer().dumps(cid),
            max_age=86400 * 30,
            httponly=True,
            samesite="Lax",
            secure=bool(request.is_secure),
            path="/",
        )
    return resp


# shortcut: rate-limit per (ip, browser_cid, username) di RAM agar gagal login di 1 HP/browser (termasuk 1 WiFi/CGNAT) hanya mengunci browser tsb.
def _login_fail_key(ip: str, cid: str, username: str) -> str:
    ukey = (username or "").strip().lower() or "__empty__"
    ckey = cid or "nocookie"
    return f"{ip}|{ckey}|{ukey}"


def _check_login_rate_limit(fail_key: str) -> int:
    """Return sisa detik blokir jika pasangan (IP, username) melebihi batas gagal login, else 0."""
    now = time.time()
    with AUTH_LOCK:
        stamps = [t for t in LOGIN_FAIL_TRACKER.get(fail_key, []) if (now - t) < LOGIN_WINDOW_SEC]
        if stamps:
            LOGIN_FAIL_TRACKER[fail_key] = stamps
        else:
            LOGIN_FAIL_TRACKER.pop(fail_key, None)
        if len(stamps) >= LOGIN_MAX_ATTEMPTS:
            return max(1, int(LOGIN_WINDOW_SEC - (now - stamps[0])))
        return 0


def _record_login_failure(fail_key: str):
    now = time.time()
    with AUTH_LOCK:
        if len(LOGIN_FAIL_TRACKER) > 2000:
            expired_keys = [
                k for k, v in LOGIN_FAIL_TRACKER.items()
                if not v or (now - v[-1]) >= LOGIN_WINDOW_SEC
            ]
            for k in expired_keys:
                LOGIN_FAIL_TRACKER.pop(k, None)
        stamps = [t for t in LOGIN_FAIL_TRACKER.get(fail_key, []) if (now - t) < LOGIN_WINDOW_SEC]
        stamps.append(now)
        LOGIN_FAIL_TRACKER[fail_key] = stamps


def _clear_login_failures(fail_key: str):
    with AUTH_LOCK:
        LOGIN_FAIL_TRACKER.pop(fail_key, None)


def _is_blocked_host(hostname: str) -> bool:
    h = (hostname or "").strip().lower().rstrip(".")
    if not h or h in ("localhost", "0.0.0.0", "broadcasthost") or h.endswith((".local", ".internal", ".localhost", ".lan")):
        return True
    try:
        ip_obj = ipaddress.ip_address(h)
        return (
            ip_obj.is_loopback
            or ip_obj.is_private
            or ip_obj.is_link_local
            or ip_obj.is_multicast
            or ip_obj.is_reserved
            or ip_obj.is_unspecified
        )
    except ValueError:
        pass
    # Tolak nama service internal Docker satu kata tanpa TLD (misal http://traefik:8080)
    if "." not in h:
        return True
    return False


_ALLOWED_GOOGLE_HOSTS = ("google.com", "googleusercontent.com", "forms.gle", "gstatic.com")


def _validate_safe_target_url(raw_url: str, google_only: bool = False, forbid_add_account: bool = False) -> tuple[bool, str]:
    u = (raw_url or "").strip()
    if not u:
        return False, "URL kosong."
    try:
        parsed = urllib.parse.urlparse(u)
    except Exception:
        return False, "Format URL tidak valid."
    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
        return False, "URL harus diawali https:// atau http:// yang valid."
    host = parsed.hostname.strip().lower().rstrip(".")
    if _is_blocked_host(host):
        return False, "Akses ke alamat lokal / jaringan internal server ditolak demi keamanan."
    if google_only:
        if not any(host == d or host.endswith("." + d) for d in _ALLOWED_GOOGLE_HOSTS):
            return False, "Layar Live Chrome hanya diizinkan membuka halaman resmi Google (Login Google & Google Forms)."
    if forbid_add_account:
        low_path = (parsed.path or "").lower()
        if "addsession" in low_path or "accountchooser" in low_path:
            return False, "Setiap akun dibatasi 1 Gmail aktif. Klik 'Putuskan / Ganti Gmail' jika ingin berganti akun Google."
    return True, u


def _auth_serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(app.secret_key, salt="otomasi-gform-tab-auth-v1")


def _issue_auth_token(username: str, role: str, sid: str, login_at: int) -> str:
    return _auth_serializer().dumps({
        "u": str(username or "").strip(),
        "r": str(role or "operator").strip(),
        "sid": str(sid or "").strip(),
        "iat": int(login_at or time.time()),
    })


def _extract_raw_auth_claims():
    """Prioritaskan token per-tab (X-Auth-Token / ?auth_token=) agar multi-tab di 1 browser tidak saling menimpa akun."""
    tok = (request.headers.get("X-Auth-Token") or request.args.get("auth_token") or "").strip()
    if tok:
        try:
            data = _auth_serializer().loads(tok, max_age=(SESSION_TIMEOUT_MINUTES * 60) + 120)
            if isinstance(data, dict) and data.get("u") and data.get("sid"):
                return {
                    "user": str(data["u"]).strip(),
                    "role": str(data.get("r") or "operator").strip(),
                    "sid": str(data["sid"]).strip(),
                    "login_at": int(data.get("iat") or 0),
                    "via": "token",
                }
        except (BadSignature, ValueError, TypeError):
            pass
        return None

    if session.get("authenticated") is True:
        uname = str(session.get("user") or "").strip()
        if uname:
            return {
                "user": uname,
                "role": str(session.get("role") or "operator").strip(),
                "sid": str(session.get("sid") or "").strip(),
                "login_at": int(session.get("login_at") or 0),
                "via": "cookie",
            }
    return None


def _revoke_sid_only(sid: str, uname_lower: str = ""):
    with AUTH_LOCK:
        if sid:
            REVOKED_SESSIONS.add(sid)
            if len(REVOKED_SESSIONS) > 2000:
                REVOKED_SESSIONS.clear()
                REVOKED_SESSIONS.add(sid)
            if uname_lower and ACTIVE_OPERATOR_SID.get(uname_lower) == sid:
                ACTIVE_OPERATOR_SID.pop(uname_lower, None)
    if session.get("sid") == sid:
        session.clear()
        session.modified = True


def _get_validated_auth():
    if not AUTH_ENABLED:
        return {"user": APP_USER, "role": "admin", "sid": "noauth", "login_at": 0, "via": "noauth"}
    cached = getattr(g, "_validated_auth", False)
    if cached is not False:
        return cached

    claims = _extract_raw_auth_claims()
    if not claims:
        g._validated_auth = None
        return None

    sid = claims["sid"]
    uname = claims["user"]
    role = claims["role"]
    login_at = claims["login_at"]

    if login_at > 0 and (time.time() - login_at) >= (SESSION_TIMEOUT_MINUTES * 60):
        _revoke_sid_only(sid, uname.lower())
        if uname:
            try:
                _clear_google_session(uname)
            except Exception:
                pass
        g._validated_auth = None
        return None

    with AUTH_LOCK:
        if sid and sid in REVOKED_SESSIONS:
            if claims["via"] == "cookie":
                session.clear()
            g._validated_auth = None
            return None
        if uname:
            ukey = uname.lower()
            active_sid = ACTIVE_OPERATOR_SID.get(ukey)
            if not active_sid and sid:
                ACTIVE_OPERATOR_SID[ukey] = sid
            elif active_sid and sid != active_sid:
                if claims["via"] == "cookie":
                    session.clear()
                g._validated_auth = None
                return None

    uinfo = get_user_info(uname, APP_USER, USERS_FILE, on_expired=_purge_deleted_user_artifacts)
    if not uinfo:
        if claims["via"] == "cookie":
            session.clear()
        g._validated_auth = None
        return None
    claims["user"] = uinfo["username"]
    claims["role"] = uinfo["role"]

    g._validated_auth = claims
    return claims


def _is_session_authenticated() -> bool:
    return _get_validated_auth() is not None


def _clear_and_revoke_session():
    claims = _extract_raw_auth_claims()
    sid = (claims["sid"] if claims else None) or session.get("sid")
    uname = ((claims["user"] if claims else None) or str(session.get("user") or "")).strip().lower()
    _revoke_sid_only(str(sid or ""), uname)
    if not claims or claims.get("via") == "cookie":
        session.clear()
        session.modified = True
    g._validated_auth = None


@app.after_request
def add_security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers.setdefault("Content-Security-Policy", "frame-ancestors 'self'")
    response.headers.setdefault("Permissions-Policy", "geolocation=(), microphone=(), camera=()")
    path = request.path or ""
    if not path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, private, max-age=0"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
        response.headers["Vary"] = "Cookie, X-Auth-Token"
    return response

AUTH_ENABLED = os.environ.get("AUTH_ENABLED", "true").strip().lower() not in ("0", "false", "no", "off")
APP_USER = os.environ.get("APP_USER", "admin").strip()
APP_PASS = os.environ.get("APP_PASS", "gform123")

MAX_CONCURRENT_RUNS = max(1, int(os.environ.get("MAX_CONCURRENT_RUNS", "5") or "5"))

# ===== PER-USER ISOLATED RUNTIME REGISTRY (PARALLEL MULTI-USER) =====
RUNTIMES_LOCK = threading.RLock()
USER_RUNTIMES = {}
_EXEC_TLS = threading.local()


class ExecutionStoppedError(Exception):
    """Dilempar saat pengguna menekan tombol Berhenti (Stop)."""
    pass


class GoogleLoginRequiredError(Exception):
    """Dilempar saat Google Form mewajibkan login Google tetapi pengguna belum login."""
    pass


def _new_job_state() -> dict:
    return {
        "running": False,
        "paused": False,
        "stop_requested": False,
        "login_required": False,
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


def _get_user_runtime(username: str = None) -> dict:
    """Ambil/buat state eksekusi, Live Chrome, dan sesi Google terisolasi per akun."""
    raw_u = (username if username is not None else _current_username()).strip()
    if not raw_u:
        uname = APP_USER if not AUTH_ENABLED else "__unauthenticated__"
    else:
        uname = raw_u
    key = uname.lower()
    with RUNTIMES_LOCK:
        rt = USER_RUNTIMES.get(key)
        if rt is None:
            pause_ev = threading.Event()
            pause_ev.set()  # Set = berjalan, Clear = dijeda
            rt = {
                "username": uname,
                "owner_sid": "",
                "google_epoch": 0,
                "run_lock": threading.Lock(),
                "job_lock": threading.RLock(),
                "stop_event": threading.Event(),
                "pause_event": pause_ev,
                "run_state": {"running": False, "started_at": None},
                "live_lock": threading.RLock(),
                "live_stop": threading.Event(),
                "live_wake": threading.Event(),
                "live_queue": queue.Queue(),
                "manual_live_running": threading.Event(),
                "live_state": {
                    "active": False,
                    "mode": "idle",  # "exec" | "manual" | "idle"
                    "url": "",
                    "error": "",
                    "frame_bytes": b"",
                    "frame_seq": 0,
                    "frame_ts": 0.0,
                    "width": 1024,
                    "height": 640,
                    "last_client_poll": 0.0,
                },
                "google_auth": {
                    "logged_in": False,
                    "checked": False,
                    "email": "",
                    "conflict_error": "",
                    "source": "none",
                    "checked_at": 0.0,
                },
                "storage_state": None,
                "job_state": _new_job_state(),
            }
            USER_RUNTIMES[key] = rt
        return rt


def _active_running_count() -> int:
    with RUNTIMES_LOCK:
        return sum(1 for r in USER_RUNTIMES.values() if r["run_state"]["running"])


def _active_manual_live_count(exclude_username: str = "") -> int:
    ex = (exclude_username or "").strip().lower()
    with RUNTIMES_LOCK:
        return sum(
            1 for k, r in USER_RUNTIMES.items()
            if k != ex and r["manual_live_running"].is_set()
        )


def _find_gmail_conflict_owner(email_addr: str, current_username: str) -> str:
    """Pastikan 1 Gmail hanya bisa dipakai oleh 1 akun aktif pada saat yang sama."""
    em = (email_addr or "").strip().lower()
    me = (current_username or "").strip().lower()
    if not em or "@" not in em:
        return ""
    with RUNTIMES_LOCK:
        items = list(USER_RUNTIMES.items())
    for ukey, other_rt in items:
        if ukey == me or ukey == "__unauthenticated__":
            continue
        with AUTH_LOCK:
            has_active_sid = bool(ACTIVE_OPERATOR_SID.get(ukey)) or not AUTH_ENABLED
        if not has_active_sid and not other_rt["run_state"]["running"]:
            continue
        with other_rt["live_lock"]:
            oga = other_rt["google_auth"]
            if oga.get("logged_in") and str(oga.get("email") or "").strip().lower() == em:
                return other_rt["username"]
    return ""


def _create_isolated_context(browser, rt: dict, block_heavy_media: bool = False):
    """Buat BrowserContext (incognito) terisolasi per user di dalam Chrome CDP yang sama."""
    ctx_kwargs = {"viewport": {"width": 1024, "height": 640}}
    with rt["live_lock"]:
        saved_state = copy.deepcopy(rt.get("storage_state"))
    if saved_state:
        ctx_kwargs["storage_state"] = saved_state
    ctx = browser.new_context(**ctx_kwargs)
    if not saved_state:
        try:
            ctx.clear_cookies()
        except Exception:
            pass
    if block_heavy_media:
        try:
            ctx.route(
                "**/*",
                lambda route: route.abort() if route.request.resource_type == "media" else route.continue_(),
            )
        except Exception:
            pass
    return ctx


def _save_context_storage_state(context, rt: dict, epoch: int = None):
    if context is None or rt is None:
        return
    if epoch is None:
        epoch = getattr(_EXEC_TLS, "google_epoch", None)
    try:
        st = context.storage_state()
        with rt["live_lock"]:
            if epoch is not None and rt.get("google_epoch", 0) != epoch:
                return
            rt["storage_state"] = st
    except Exception:
        pass


_GOOGLE_AUTH_COOKIE_NAMES = {"SID", "SAPISID", "__Secure-1PSID", "__Secure-3PSID"}


def _update_google_auth_from_context(context, page=None, rt: dict = None, epoch: int = None) -> dict:
    """Deteksi status login Google langsung dari BrowserContext milik user (thread-safe)."""
    if rt is None:
        rt = getattr(_EXEC_TLS, "rt", None) or _get_user_runtime()
    if epoch is None:
        epoch = getattr(_EXEC_TLS, "google_epoch", None)
    with rt["live_lock"]:
        if epoch is not None and rt.get("google_epoch", 0) != epoch:
            return dict(rt["google_auth"])
    now = time.time()
    logged_in = False
    email = ""
    try:
        cookies = context.cookies([
            "https://accounts.google.com",
            "https://docs.google.com",
            "https://myaccount.google.com",
        ])
        valid_names = set()
        for c in cookies:
            cname = str(c.get("name") or "")
            if cname not in _GOOGLE_AUTH_COOKIE_NAMES:
                continue
            val = str(c.get("value") or "")
            exp = float(c.get("expires") or -1)
            if val and (exp <= 0 or exp > now):
                valid_names.add(cname)
        logged_in = ("SAPISID" in valid_names) or ("__Secure-1PSID" in valid_names) or (len(valid_names) >= 2)
    except Exception:
        pass

    if logged_in and page is not None:
        try:
            cur_u = (page.url or "").lower()
            # Cegah penambahan akun Gmail ke-2 (AddSession) di dalam 1 sesi akun
            if "/addsession" in cur_u and rt["google_auth"].get("email"):
                page.goto("https://myaccount.google.com/", wait_until="domcontentloaded", timeout=15000)
                cur_u = (page.url or "").lower()
            if ".google.com" in cur_u or "//google.com" in cur_u:
                found = page.evaluate("""() => {
                    const ignore = new Set(['support@google.com', 'example@gmail.com']);
                    const emailRe = /[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\\.[A-Za-z]{2,}/;
                    const exactEmailRe = /^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\\.[A-Za-z]{2,}$/;
                    const wiz = window.WIZ_global_data;
                    if (wiz && typeof wiz === 'object') {
                        if (typeof wiz.oPEP7c === 'string' && exactEmailRe.test(wiz.oPEP7c.trim()) && !ignore.has(wiz.oPEP7c.trim().toLowerCase())) {
                            return wiz.oPEP7c.trim();
                        }
                        for (const v of Object.values(wiz)) {
                            if (typeof v === 'string' && exactEmailRe.test(v.trim()) && !ignore.has(v.trim().toLowerCase())) {
                                return v.trim();
                            }
                        }
                    }
                    const attrs = document.querySelectorAll('[data-email*="@"], [data-identifier*="@"], [aria-label*="@"], [title*="@"], a[aria-label*="Google"], button[aria-label*="@"]');
                    for (const el of attrs) {
                        const txt = (el.getAttribute('data-email') || el.getAttribute('data-identifier') || el.getAttribute('aria-label') || el.getAttribute('title') || el.textContent || '');
                        const m = txt.match(emailRe);
                        if (m && !ignore.has(m[0].toLowerCase())) return m[0];
                    }
                    if (location.hostname.includes('myaccount.google.com')) {
                        const bodyTxt = (document.body && document.body.innerText) || '';
                        const m2 = bodyTxt.match(/[A-Za-z0-9._%+-]+@(?:gmail\\.com|googlemail\\.com|[A-Za-z0-9.-]+\\.[A-Za-z]{2,})/);
                        if (m2 && !ignore.has(m2[0].toLowerCase())) return m2[0];
                    }
                    return '';
                }""")
                if found:
                    email = str(found).strip().lower()
        except Exception:
            pass

    if logged_in and not email:
        with rt["live_lock"]:
            email = str(rt["google_auth"].get("email") or "").strip().lower()

    # Penegakan ketat 1 Akun = 1 Gmail: tolak jika Gmail ini sedang aktif dipakai oleh akun lain, atau jika mencoba ganti ke Gmail ke-2 tanpa putuskan dulu
    if logged_in and email:
        with rt["live_lock"]:
            prev_bound_email = str(rt["google_auth"].get("email") or "").strip().lower()
        conflict_err = ""
        if prev_bound_email and prev_bound_email != email:
            conflict_err = (
                f"Akun ini sudah terikat ke Gmail '{prev_bound_email}'. "
                "1 akun hanya boleh 1 Gmail — klik 'Putuskan / Ganti Gmail' terlebih dahulu sebelum login Gmail lain."
            )
            # Kembalikan / bersihkan percobaan akun ke-2
            try:
                context.clear_cookies()
            except Exception:
                pass
            logged_in = False
            email = ""
        else:
            other_owner = _find_gmail_conflict_owner(email, rt["username"])
            if other_owner:
                conflict_err = (
                    f"Gmail '{email}' sedang aktif dipakai oleh akun lain di server ini. "
                    "Demi keamanan & isolasi, setiap akun wajib menggunakan 1 Gmail masing-masing."
                )
                try:
                    context.clear_cookies()
                except Exception:
                    pass
                if page is not None and not page.is_closed():
                    try:
                        page.goto("https://accounts.google.com/", wait_until="domcontentloaded", timeout=15000)
                    except Exception:
                        pass
                logged_in = False
                email = ""

        if conflict_err:
            with rt["live_lock"]:
                if epoch is not None and rt.get("google_epoch", 0) != epoch:
                    return dict(rt["google_auth"])
                rt["storage_state"] = None
                ga = rt["google_auth"]
                ga["logged_in"] = False
                ga["checked"] = True
                ga["email"] = ""
                ga["conflict_error"] = conflict_err
                ga["source"] = "conflict_blocked"
                ga["checked_at"] = time.time()
                return dict(ga)

    _save_context_storage_state(context, rt, epoch=epoch)

    with rt["live_lock"]:
        if epoch is not None and rt.get("google_epoch", 0) != epoch:
            return dict(rt["google_auth"])
        ga = rt["google_auth"]
        ga["logged_in"] = logged_in
        ga["checked"] = True
        ga["source"] = "cdp"
        ga["checked_at"] = time.time()
        if logged_in:
            ga["conflict_error"] = ""
            if email:
                ga["email"] = email
        else:
            ga["email"] = ""
        return dict(ga)


def _drain_live_actions(page, rt: dict = None) -> bool:
    """Jalankan semua aksi klik/sentuh/ketik/scroll pada page di thread pemilik Playwright."""
    if page is None:
        return False
    if rt is None:
        rt = getattr(_EXEC_TLS, "rt", None)
    if rt is None:
        return False
    did_action = False
    vp_w = rt["live_state"].get("width") or 1024
    vp_h = rt["live_state"].get("height") or 640
    q = rt["live_queue"]

    for _ in range(30):
        try:
            act = q.get_nowait()
        except queue.Empty:
            break
        try:
            if page.is_closed():
                break

            atype = str(act.get("type") or "").strip().lower()
            if atype in ("click", "tap", "dblclick"):
                if "nx" in act and "ny" in act:
                    nx = max(0.0, min(1.0, float(act.get("nx", 0))))
                    ny = max(0.0, min(1.0, float(act.get("ny", 0))))
                    x = round(nx * vp_w, 1)
                    y = round(ny * vp_h, 1)
                else:
                    x = float(act.get("x", 0))
                    y = float(act.get("y", 0))
                if atype == "dblclick":
                    page.mouse.dblclick(x, y)
                else:
                    page.mouse.click(x, y)
                did_action = True
            elif atype == "text":
                val = str(act.get("value") or "")
                if val:
                    try:
                        page.keyboard.insert_text(val)
                    except Exception:
                        page.keyboard.type(val, delay=10)
                    did_action = True
                if act.get("enter"):
                    page.keyboard.press("Enter")
                    did_action = True
            elif atype == "key":
                k = str(act.get("key") or "")
                if k:
                    if len(k) == 1:
                        try:
                            page.keyboard.insert_text(k)
                        except Exception:
                            page.keyboard.type(k)
                    else:
                        page.keyboard.press(k)
                    did_action = True
            elif atype == "scroll":
                if "nx" in act and "ny" in act:
                    nx = max(0.0, min(1.0, float(act.get("nx", 0.5))))
                    ny = max(0.0, min(1.0, float(act.get("ny", 0.5))))
                    try:
                        page.mouse.move(round(nx * vp_w, 1), round(ny * vp_h, 1))
                    except Exception:
                        pass
                dx = float(act.get("dx", 0))
                dy = float(act.get("dy", 240))
                page.mouse.wheel(dx, dy)
                did_action = True
            elif atype == "goto":
                u = str(act.get("url") or "").strip()
                already_g = bool(rt["google_auth"].get("logged_in"))
                ok_u, msg_u = _validate_safe_target_url(u, google_only=True, forbid_add_account=already_g)
                if ok_u:
                    page.goto(msg_u, wait_until="domcontentloaded", timeout=25000)
                    did_action = True
                else:
                    with rt["live_lock"]:
                        rt["live_state"]["error"] = msg_u
            elif atype == "reload":
                page.reload(wait_until="domcontentloaded", timeout=25000)
                did_action = True
            elif atype == "back":
                page.go_back(wait_until="domcontentloaded", timeout=15000)
                did_action = True
        except Exception:
            pass

    return did_action


def _sync_live_chrome(page=None, force: bool = False, mode: str = "exec", rt: dict = None):
    """Sinkronkan input pengguna & tangkap frame JPEG terbaru dari page milik user (thread-safe)."""
    if page is None:
        page = getattr(_EXEC_TLS, "page", None)
    if rt is None:
        rt = getattr(_EXEC_TLS, "rt", None)
    if page is None or rt is None:
        return
    try:
        if page.is_closed():
            return
    except Exception:
        return

    did_act = _drain_live_actions(page, rt=rt)
    if did_act:
        force = True
        time.sleep(0.03)

    now = time.time()
    with rt["live_lock"]:
        ls = rt["live_state"]
        last_ts = ls["frame_ts"]
        last_poll = ls["last_client_poll"]

    # 0 screenshot saat tidak ada klien menonton Live Chrome (hemat ~40-50% CPU di VPS/Armbian)
    recently_polled = (now - last_poll) < 8.0
    if not recently_polled and not did_act:
        if mode == "exec" or not force:
            return

    if mode == "exec" and rt["pause_event"].is_set():
        min_interval = 1.0
        jpg_quality = 45
    else:
        min_interval = 0.50
        jpg_quality = 55
    if not force and (now - last_ts) < min_interval:
        return

    try:
        vp_w = rt["live_state"].get("width") or 1024
        vp_h = rt["live_state"].get("height") or 640
        jpg = page.screenshot(type="jpeg", quality=jpg_quality, animations="disabled", timeout=3000)
        cur_url = page.url or ""
        with rt["live_lock"]:
            ls = rt["live_state"]
            ls["active"] = True
            ls["mode"] = mode
            ls["frame_bytes"] = jpg
            ls["frame_seq"] += 1
            ls["frame_ts"] = time.time()
            ls["width"] = vp_w
            ls["height"] = vp_h
            ls["url"] = cur_url
            ls["error"] = ""
            need_auth_check = (time.time() - rt["google_auth"]["checked_at"]) >= 2.5

        if need_auth_check and page.context:
            _update_google_auth_from_context(page.context, page=page, rt=rt)
    except Exception:
        pass


def _check_stop_or_pause(page=None, rt: dict = None):
    """Cek Stop & Pause secara instan + sinkronisasi Live Chrome milik user."""
    if page is None:
        page = getattr(_EXEC_TLS, "page", None)
    if rt is None:
        rt = getattr(_EXEC_TLS, "rt", None)
    if rt is None:
        return
    if rt["stop_event"].is_set():
        raise ExecutionStoppedError("Eksekusi dihentikan oleh pengguna.")
    if page is not None:
        _sync_live_chrome(page, force=False, mode="exec", rt=rt)
    while not rt["pause_event"].is_set():
        if rt["stop_event"].is_set():
            raise ExecutionStoppedError("Eksekusi dihentikan saat dijeda.")
        if page is not None:
            _sync_live_chrome(page, force=False, mode="exec", rt=rt)
        rt["live_wake"].wait(timeout=0.18)
        rt["live_wake"].clear()

# Log file untuk traceback yang tidak tertangkap Flask (crash tanpa info)
CRASH_LOG = os.path.join(BASE_DIR, "crash_log.txt")
DATA_DIR = os.environ.get("DATA_DIR", "").strip() or BASE_DIR
UPLOAD_FOLDER = os.path.join(BASE_DIR, "uploads")
FOTO_FOLDER = os.path.join(BASE_DIR, "foto")
PROFILE_FOLDER = os.path.join(BASE_DIR, "chrome_real_session")
SESSIONS_DIR = os.path.join(UPLOAD_FOLDER, "sessions")
os.makedirs(DATA_DIR, exist_ok=True)
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
os.makedirs(FOTO_FOLDER, exist_ok=True)
os.makedirs(PROFILE_FOLDER, exist_ok=True)
os.makedirs(SESSIONS_DIR, exist_ok=True)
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
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    shutil.which("google-chrome") or "",
    shutil.which("google-chrome-stable") or "",
    shutil.which("chromium") or "",
    shutil.which("chromium-browser") or "",
    shutil.which("microsoft-edge") or "",
]

DEFAULT_FORM_URL = ""

DEFAULT_TEMPLATES = []


_CDP_STATUS_CACHE = {"ts": 0.0, "ok": False}


def is_cdp_reachable(use_cache: bool = True) -> bool:
    now = time.time()
    ttl = 2.0 if _CDP_STATUS_CACHE["ok"] else 0.4
    if use_cache and (now - _CDP_STATUS_CACHE["ts"]) < ttl:
        return _CDP_STATUS_CACHE["ok"]
    ok = False
    try:
        with urllib.request.urlopen(f"{CDP_URL}/json/version", timeout=1.5) as resp:
            ok = resp.status == 200
    except Exception:
        ok = False
    _CDP_STATUS_CACHE["ts"] = now
    _CDP_STATUS_CACHE["ok"] = ok
    return ok


def find_chrome_exe() -> str:
    for path in CHROME_CANDIDATES:
        if path and os.path.isfile(path):
            return path

    # Fallback: cari Chromium bawaan Playwright (Linux ~/.cache, Windows %LOCALAPPDATA%, macOS ~/Library/Caches)
    pw_dirs = [
        os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "").strip(),
        os.path.join(os.path.expanduser("~"), ".cache", "ms-playwright"),
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "ms-playwright"),
        os.path.join(os.path.expanduser("~"), "Library", "Caches", "ms-playwright"),
    ]
    for pw_cache in pw_dirs:
        if not pw_cache or not os.path.isdir(pw_cache):
            continue
        fallback_headless = ""
        for root, _, files in os.walk(pw_cache):
            for fname in ("chrome", "chrome.exe"):
                if fname in files:
                    cand = os.path.join(root, fname)
                    if os.path.isfile(cand):
                        return cand
            for hname in ("headless_shell", "headless_shell.exe"):
                if not fallback_headless and hname in files:
                    cand = os.path.join(root, hname)
                    if os.path.isfile(cand):
                        fallback_headless = cand
        if fallback_headless:
            return fallback_headless
    return ""


def launch_or_restart_chrome_cdp(force_restart: bool = False) -> tuple[bool, str, str]:
    """Hidupkan atau restart Chrome/Chromium CDP pada CDP_PORT lintas OS (Windows/Linux/macOS/Docker)."""
    _CDP_STATUS_CACHE["ts"] = 0.0
    if not force_restart and is_cdp_reachable(use_cache=False):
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

    # Bersihkan file lock bekas crash & hapus cookie profil induk agar tidak pernah bocor lintas akun
    for lock_name in ("SingletonLock", "SingletonSocket", "SingletonCookie"):
        lp = os.path.join(PROFILE_FOLDER, lock_name)
        if os.path.exists(lp) or os.path.islink(lp):
            try:
                os.remove(lp)
            except Exception:
                pass
    for rel_cookie in (
        os.path.join("Default", "Cookies"),
        os.path.join("Default", "Cookies-journal"),
        os.path.join("Default", "Network", "Cookies"),
        os.path.join("Default", "Network", "Cookies-journal"),
    ):
        cp = os.path.join(PROFILE_FOLDER, rel_cookie)
        if os.path.exists(cp):
            try:
                os.remove(cp)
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
        "--disable-extensions",
        "--disable-sync",
        "--disable-translate",
        "--disable-background-networking",
        "--disable-component-update",
        "--disable-default-apps",
        "--mute-audio",
        "--no-pings",
        "--disk-cache-size=16777216",
        "--media-cache-size=1",
        "--disable-breakpad",
        "--disable-domain-reliability",
        "--disable-client-side-phishing-detection",
        "--num-raster-threads=1",
        "--disable-accelerated-2d-canvas",
        "--disable-features=Translate,BackForwardCache,MediaRouter",
        "--window-size=1024,640",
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
                        ["Xvfb", ":99", "-screen", "0", "1024x640x24", "-nolisten", "tcp"],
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
        if is_cdp_reachable(use_cache=False):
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
        return True, f"Chrome CDP (Port {CDP_PORT}) aktif"

    # Auto-heal: coba hidupkan Chrome/Edge/Playwright Chromium CDP secara otomatis
    ok_auto, msg_auto, _ = launch_or_restart_chrome_cdp(force_restart=False)
    if ok_auto and is_cdp_reachable(use_cache=False):
        return True, msg_auto

    for _ in range(max(1, wait_seconds)):
        time.sleep(1)
        if is_cdp_reachable(use_cache=False):
            time.sleep(0.3)
            return True, f"Chrome CDP (Port {CDP_PORT}) siap setelah menunggu"

    return False, (
        f"Chrome CDP port {CDP_PORT} tidak aktif ({msg_auto}). "
        "Klik ikon Refresh di samping status 'Chrome CDP' di kiri bawah sidebar, atau jalankan run.bat / start.sh."
    )


def _current_username() -> str:
    if not AUTH_ENABLED:
        return APP_USER
    try:
        claims = _get_validated_auth()
        if claims and claims.get("user"):
            return str(claims["user"]).strip()
        return ""
    except RuntimeError:
        return APP_USER


def _safe_user_slug(username: str) -> str:
    return user_workspace_slug(username)


def _purge_deleted_user_artifacts(username: str):
    """Hentikan sesi aktif, hapus runtime RAM & bersihkan folder user_data saat akun operator dihapus/expired."""
    uname = (username or "").strip()
    if not uname or uname.lower() == APP_USER.lower():
        return
    ukey = uname.lower()
    with AUTH_LOCK:
        old_sid = ACTIVE_OPERATOR_SID.pop(ukey, None)
        if old_sid:
            REVOKED_SESSIONS.add(old_sid)
    with RUNTIMES_LOCK:
        rt = USER_RUNTIMES.get(ukey)
    if rt is not None:
        rt["stop_event"].set()
        rt["pause_event"].set()
        try:
            _clear_google_session(uname)
        except Exception:
            pass
        with RUNTIMES_LOCK:
            if not rt["run_state"]["running"]:
                USER_RUNTIMES.pop(ukey, None)
    slug = _safe_user_slug(uname)
    if slug and slug != "default" and slug != _safe_user_slug(APP_USER):
        ud_base = os.path.realpath(os.path.join(DATA_DIR, "user_data"))
        target_dir = os.path.realpath(os.path.join(ud_base, slug))
        if target_dir.startswith(ud_base + os.sep) and os.path.isdir(target_dir):
            shutil.rmtree(target_dir, ignore_errors=True)


def _get_user_workspace(username: str = None) -> dict:
    """Ruang penyimpanan terpisah per akun (template, Excel, foto, riwayat, log)."""
    uname = (username if username is not None else _current_username()).strip()
    if (not AUTH_ENABLED) or (not uname) or (uname.lower() == APP_USER.lower()):
        return {
            "username": uname or APP_USER,
            "template_file": TEMPLATE_FILE,
            "upload_dir": UPLOAD_FOLDER,
            "foto_dir": FOTO_FOLDER,
            "history_file": HISTORY_FILE,
            "sessions_dir": SESSIONS_DIR,
            "log_csv_file": LOG_CSV_FILE,
        }
    u_root = os.path.join(DATA_DIR, "user_data", _safe_user_slug(uname))
    u_up = os.path.join(u_root, "uploads")
    u_foto = os.path.join(u_root, "foto")
    u_sess = os.path.join(u_up, "sessions")
    for d in (u_root, u_up, u_foto, u_sess):
        os.makedirs(d, exist_ok=True)
    return {
        "username": uname,
        "template_file": os.path.join(u_root, "templates_gform.json"),
        "upload_dir": u_up,
        "foto_dir": u_foto,
        "history_file": os.path.join(u_root, "run_history.json"),
        "sessions_dir": u_sess,
        "log_csv_file": os.path.join(u_up, "log_eksekusi.csv"),
    }


def load_templates(ws: dict = None):
    tpl_file = (ws or _get_user_workspace())["template_file"]
    if not os.path.exists(tpl_file):
        save_templates(DEFAULT_TEMPLATES, ws=ws)
        return copy.deepcopy(DEFAULT_TEMPLATES)
    try:
        with open(tpl_file, "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, list):
                return data
    except Exception:
        pass
    return copy.deepcopy(DEFAULT_TEMPLATES)


def save_templates(templates, ws: dict = None):
    tpl_file = (ws or _get_user_workspace())["template_file"]
    atomic_write_json(tpl_file, templates)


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


def resolve_file_path(raw_path: str, foto_dir: str = None) -> str:
    p = (raw_path or "").strip().strip('"').strip("'")
    if not p:
        return ""
    target_foto_dir = foto_dir or _get_user_workspace()["foto_dir"]
    real_foto_dir = os.path.realpath(target_foto_dir)

    # Saat AUTH_ENABLED=true, kunci ketat file upload HANYA di dalam folder foto/ milik akun user tersebut (anti path-traversal & kebocoran file sistem/user lain)
    safe_base = os.path.basename(p.replace("\\", "/")).strip()
    if safe_base and not safe_base.startswith("."):
        cand_foto = os.path.realpath(os.path.join(real_foto_dir, safe_base))
        if cand_foto.startswith(real_foto_dir + os.sep) and os.path.isfile(cand_foto):
            return cand_foto
        if os.path.isdir(real_foto_dir):
            p_low = safe_base.lower()
            for fname in os.listdir(real_foto_dir):
                if fname.startswith("."):
                    continue
                if fname.lower() == p_low:
                    full = os.path.realpath(os.path.join(real_foto_dir, fname))
                    if full.startswith(real_foto_dir + os.sep) and os.path.isfile(full):
                        return full

    if not AUTH_ENABLED:
        if os.path.isabs(p) and os.path.isfile(p):
            return os.path.abspath(p)
        cand_base = os.path.join(BASE_DIR, p)
        if os.path.isfile(cand_base):
            return os.path.abspath(cand_base)
    return ""


def append_csv_logs(log_rows, log_csv_file: str = None):
    target_csv = log_csv_file or _get_user_workspace()["log_csv_file"]
    os.makedirs(os.path.dirname(target_csv), exist_ok=True)
    file_exists = os.path.exists(target_csv)
    fieldnames = ["waktu", "baris", "identitas", "mode", "status", "http_code", "detail", "payload_ringkas"]
    try:
        with open(target_csv, "a", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            if not file_exists:
                writer.writeheader()
            for item in log_rows:
                writer.writerow({k: item.get(k, "") for k in fieldnames})
    except PermissionError:
        # File log sedang dibuka di Excel/terkunci -> jangan sampai crash, tulis ke file alternatif
        fallback = target_csv.replace(".csv", f"_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv")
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


def exact_match_candidate(target_norm: str, candidates: list, allow_leading_num: bool = False) -> bool:
    if not target_norm:
        return False
    for c in candidates:
        if not c:
            continue
        if target_norm == c:
            return True
        if allow_leading_num and target_norm.isdigit() and re.match(rf"^{re.escape(target_norm)}(?:\b|\s*[-:.)])", c):
            return True
    return False


def match_candidate(target_norm: str, candidates: list) -> bool:
    if exact_match_candidate(target_norm, candidates):
        return True
    for c in candidates:
        if not c:
            continue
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


def clear_existing_uploaded_file(page, question_block) -> bool:
    cleared = False
    remove_btns = question_block.locator("button, div[role='button'], span[role='button']").filter(
        has_text=re.compile(r"^(remove|hapus|x|clear|batal)$", re.I)
    )
    if remove_btns.count() > 0:
        for idx in range(remove_btns.count()):
            try:
                btn = remove_btns.nth(idx)
                if btn.is_visible():
                    btn.click(force=True, timeout=2000)
                    cleared = True
                    time.sleep(0.2)
            except Exception:
                continue

    aria_remove = question_block.locator('[aria-label*="remove" i], [aria-label*="hapus" i], [aria-label*="delete" i]')
    if aria_remove.count() > 0:
        try:
            if aria_remove.first.is_visible():
                aria_remove.first.click(force=True, timeout=2000)
                cleared = True
                time.sleep(0.2)
        except Exception:
            pass
    return cleared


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

    t_start = time.time()
    _check_stop_or_pause()
    file_size_kb = round(os.path.getsize(file_abs_path) / 1024, 1)
    file_name = os.path.basename(file_abs_path)
    file_name_norm = norm_text(file_name)

    def _is_uploaded_in_block() -> bool:
        try:
            if page.is_closed():
                raise RuntimeError("Halaman browser tertutup saat proses upload foto berlangsung.")
            block_txt = norm_text(question_block.inner_text())
        except (ExecutionStoppedError, GoogleLoginRequiredError):
            raise
        except Exception:
            block_txt = ""

        if any(k in block_txt for k in ["uploading", "mengunggah", "memproses"]):
            return False

        if file_name_norm in block_txt:
            return True

        try:
            if question_block.locator(
                '[aria-label*="remove" i], [aria-label*="hapus" i], [aria-label*="delete" i]'
            ).count() > 0:
                return True
        except Exception:
            pass

        return any(k in block_txt for k in ["uploaded", "terunggah", "remove", "hapus"])

    question_block.scroll_into_view_if_needed()
    if clear_existing_uploaded_file(page, question_block):
        time.sleep(0.15)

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
            page.locator(picker_iframe_sel).first.wait_for(state="visible", timeout=6000)
        except Exception:
            if _page_requires_google_login(page):
                raise GoogleLoginRequiredError(
                    "Google Form ini mewajibkan Login Google (fitur Upload File). Eksekusi dihentikan otomatis — silakan login dulu di menu 'Login Google'."
                )
            # Coba klik ulang sekali jika klik pertama belum memicu modal
            _check_stop_or_pause()
            upload_btn.first.click(force=True, timeout=5000)
            page.locator(picker_iframe_sel).first.wait_for(state="visible", timeout=12000)

        try:
            p_src = (page.locator(picker_iframe_sel).first.get_attribute("src") or "").lower()
            if "accounts.google.com" in p_src or "servicelogin" in p_src:
                raise GoogleLoginRequiredError(
                    "Google Form ini mewajibkan Login Google (fitur Upload File). Eksekusi dihentikan otomatis — silakan login dulu di menu 'Login Google'."
                )
        except GoogleLoginRequiredError:
            raise
        except Exception:
            pass

        picker = page.frame_locator(picker_iframe_sel).first
        jel_btn = picker.locator('button, div[role="button"]').filter(
            has_text=re.compile(r"jelajah|browse|pilih file|select files|select a file", re.I)
        )
        jel_btn.first.wait_for(state="visible", timeout=12000)
        _check_stop_or_pause()

        # 4. Pasang listener non-blocking untuk mendeteksi HTTP 200 upload Google Drive secara instan
        upload_resp = {"done_at": 0.0}

        def _on_upload_resp(resp):
            try:
                u = (resp.url or "").lower()
                if "upload" in u and ("drive" in u or "google" in u) and resp.status in (200, 201):
                    upload_resp["done_at"] = time.time()
            except Exception:
                pass

        page.on("response", _on_upload_resp)
        try:
            # Klik "Jelajah" / "Browse" dengan expect_file_chooser (tanpa blocking expect_response 30 detik!)
            with page.expect_file_chooser(timeout=10000) as fc_info:
                jel_btn.first.click(timeout=5000)
            fc_info.value.set_files(file_abs_path)

            # 5. Pantau cepat (tiap 0.2s): langsung selesai jika Picker auto-close atau blok form sudah terisi.
            #    Jika upload HTTP 200 sudah selesai >1.2s tetapi Picker masih terbuka, langsung klik Terbaru -> Sisipkan.
            picker_fallback_tried = False
            upload_sent_at = time.time()
            for _ in range(120):  # maks 24 detik
                _check_stop_or_pause()
                if _is_uploaded_in_block():
                    elapsed = time.time() - t_start
                    return f"Terupload & terverifikasi: {file_name} ({file_size_kb} KB, {elapsed:.1f}s)"

                dlg_loc = page.locator("div.picker-dialog")
                dlg_vis = dlg_loc.first.is_visible() if dlg_loc.count() > 0 else False
                if not dlg_vis:
                    break

                now = time.time()
                ready_for_recent_fallback = (
                    not picker_fallback_tried
                    and (
                        (upload_resp["done_at"] > 0 and (now - upload_resp["done_at"]) >= 1.2)
                        or (now - upload_sent_at >= 6.0)
                    )
                )
                if ready_for_recent_fallback:
                    picker_fallback_tried = True
                    try:
                        rec_tab = picker.locator('[role="tab"], button, div').filter(
                            has_text=re.compile(r"^(terbaru|recent)$", re.I)
                        )
                        if rec_tab.count() > 0:
                            rec_tab.first.click(timeout=4000)
                            target_item = picker.get_by_text(file_name, exact=False).first
                            target_item.wait_for(state="visible", timeout=8000)
                            target_item.click(timeout=4000)
                            time.sleep(0.25)
                            ins_btn = picker.locator('button, div[role="button"]').filter(
                                has_text=re.compile(r"^(sisipkan|insert|pilih|select)$", re.I)
                            )
                            if ins_btn.count() > 0:
                                ins_btn.first.click(timeout=4000)
                            else:
                                target_item.dblclick(timeout=4000)
                            time.sleep(0.35)
                    except (ExecutionStoppedError, GoogleLoginRequiredError):
                        raise
                    except Exception:
                        pass

                time.sleep(0.2)
        finally:
            try:
                page.remove_listener("response", _on_upload_resp)
            except Exception:
                pass

    # 6. Verifikasi cepat (tiap 0.2s, maks 16 detik) sampai nama file / tombol hapus muncul di blok pertanyaan
    verified = False
    for _ in range(80):
        _check_stop_or_pause()
        if _is_uploaded_in_block():
            verified = True
            time.sleep(0.12)
            break
        time.sleep(0.2)

    if not verified:
        raise RuntimeError(
            f"Upload file '{file_name}' timeout atau belum terkonfirmasi pada form."
        )

    elapsed = time.time() - t_start
    return f"Terupload & terverifikasi: {file_name} ({file_size_kb} KB, {elapsed:.1f}s)"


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
                opt_entries = []
                for o_i in range(opts.count()):
                    opt = opts.nth(o_i)
                    cands = [
                        norm_text(opt.get_attribute("data-value") or ""),
                        norm_text(opt.get_attribute("aria-label") or ""),
                        norm_text(opt.inner_text() or ""),
                    ]
                    opt_entries.append((opt, cands))

                chosen_opts = [opt for opt, cands in opt_entries if exact_match_candidate(c_norm, cands)]
                if not chosen_opts:
                    chosen_opts = [opt for opt, cands in opt_entries if match_candidate(c_norm, cands)]

                for opt in chosen_opts:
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
            vis_opts = []
            for _ in range(12):
                time.sleep(0.12)
                popup_opts = page.locator('div[role="presentation"] div[role="option"], div[role="option"]')
                vis_opts = []
                for i in range(popup_opts.count()):
                    opt = popup_opts.nth(i)
                    try:
                        if not opt.is_visible():
                            continue
                        dv = norm_text(opt.get_attribute("data-value") or "")
                        it = norm_text(opt.inner_text() or "")
                        if not dv and it in ("", "choose", "pilih"):
                            continue
                        vis_opts.append((opt, [dv, it]))
                    except Exception:
                        continue
                if vis_opts:
                    break

            for matcher in (exact_match_candidate, match_candidate):
                for opt, cands in vis_opts:
                    if any(matcher(t, cands) for t in targets):
                        opt.click(force=True)
                        time.sleep(0.08)
                        return f"Dropdown dipilih: '{raw_val}'"
            try:
                page.keyboard.press("Escape")
                time.sleep(0.05)
            except Exception:
                pass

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

    is_scale_or_rating = ftype in ("rating", "linear_scale")
    choice_entries = []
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
        dv = item.get_attribute("data-value") or ""
        al = item.get_attribute("aria-label") or ""
        it = item.inner_text() or ""
        raw_opt_txt = (dv or al or it or parent_txt or grandparent_txt or "").strip()
        if raw_opt_txt:
            available_options.append(raw_opt_txt)
        cands = [norm_text(dv), norm_text(al), norm_text(it), norm_text(parent_txt), norm_text(grandparent_txt)]
        choice_entries.append((item, cands, raw_opt_txt))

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
        # Prioritaskan kecocokan persis (agar "Ya" tidak nyasar ke "Tidak Yakin" / "10" ke "100"), baru fallback ke substring
        matched_entries = [
            entry for entry in choice_entries
            if exact_match_candidate(t, entry[1], allow_leading_num=is_scale_or_rating)
        ]
        if not matched_entries:
            matched_entries = [entry for entry in choice_entries if match_candidate(t, entry[1])]

        for item, _, raw_opt_txt in matched_entries:
            ensure_checked(item)
            matched_labels.append(raw_opt_txt or raw_t)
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


_LOGIN_REQUIRED_RE = re.compile(
    r"(login untuk melanjutkan|masuk untuk melanjutkan|sign in to continue|"
    r"anda harus login|harus login untuk|must be signed in|"
    r"anda memerlukan izin|you need permission)",
    re.I,
)


def _page_requires_google_login(page) -> bool:
    """Deteksi akurat apakah Google Form mewajibkan login Google (mengabaikan banner opsional 'simpan progres' di form publik)."""
    cur_url = (page.url or "").lower()
    if "accounts.google.com" in cur_url or "servicelogin" in cur_url:
        return True
    try:
        dialogs = page.locator('div[role="dialog"], div[role="alertdialog"]')
        for i in range(dialogs.count()):
            dlg = dialogs.nth(i)
            if dlg.is_visible() and _LOGIN_REQUIRED_RE.search(norm_text(dlg.inner_text())):
                return True
    except Exception:
        pass
    try:
        if page.locator('div[role="listitem"]').count() == 0:
            body_txt = norm_text(page.inner_text("body"))
            if _LOGIN_REQUIRED_RE.search(body_txt):
                return True
    except Exception:
        pass
    return False


def wait_for_form_or_login(page):
    for _ in range(40):
        _check_stop_or_pause()
        if _page_requires_google_login(page):
            return "login_required"
        try:
            if page.locator('div[role="listitem"]').count() > 0 and "accounts.google.com" not in (page.url or "").lower():
                return "ready"
        except Exception:
            pass
        _sync_live_chrome(page, force=False, mode="exec")
        time.sleep(0.4)

    if _page_requires_google_login(page):
        return "login_required"
    return "timeout"


def submit_via_playwright(
    viewform_url: str,
    mappings: list,
    row_map: dict,
    max_slides: int = 10,
    playwright_instance=None,
    cdp_browser=None,
    is_last_row: bool = False,
    foto_dir: str = None,
    browser_context=None,
):
    resolved_files = {}
    for item in mappings:
        if item.get("field_type") == "file" and item.get("excel_col"):
            raw_f = row_map.get(item["excel_col"], "")
            if raw_f:
                fp = resolve_file_path(raw_f, foto_dir=foto_dir)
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
        own_context = None
        keep_page_open = True  # Tetap buka tab form untuk baris berikutnya, kecuali is_last_row
        try:
            field_logs.append("[DEBUG] Memulai koneksi ke Chrome CDP...")
            browser = cdp_browser or pw.chromium.connect_over_cdp(CDP_URL, timeout=6000)
            field_logs.append("[DEBUG] Koneksi CDP berhasil")
            
            if browser_context is not None:
                context = browser_context
            else:
                rt_cur = getattr(_EXEC_TLS, "rt", None) or _get_user_runtime()
                own_context = _create_isolated_context(browser, rt_cur, block_heavy_media=True)
                context = own_context
            field_logs.append(f"[DEBUG] Koneksi ke Chrome context terisolasi, jumlah tab: {len(context.pages)}")
            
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
            _EXEC_TLS.page = page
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
            _sync_live_chrome(page, force=True, mode="exec")

            state = wait_for_form_or_login(page)
            if state == "login_required":
                raise GoogleLoginRequiredError(
                    "Google Form ini mewajibkan Login Google, sedangkan Anda belum login. "
                    "Eksekusi dihentikan otomatis — silakan login dulu di menu 'Login Google', lalu jalankan ulang."
                )
            if state != "ready":
                return (
                    False,
                    f"Halaman pertanyaan form tidak muncul di Chrome. URL saat ini: {page.url}",
                    field_logs,
                )

            if try_clear_saved_draft(page):
                field_logs.append("Formulir terdeteksi sudah ada isinya -> dikosongkan terlebih dahulu")
            else:
                field_logs.append("Formulir masih kosong -> pengosongan formulir dilewati")

            _sync_live_chrome(page, force=True, mode="exec")
            time.sleep(0.35)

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
                        # Jeda singkat setelah mengisi satu field agar DOM stabil & update layar Live Chrome
                        time.sleep(0.06)
                        _sync_live_chrome(page, force=False, mode="exec")
                        field_logs.append(
                            f"Slide {current_slide} | {entry_id} [{ftype}] ({excel_col}) -> {detail_fill}"
                        )
                    except (ExecutionStoppedError, GoogleLoginRequiredError):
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
                        _sync_live_chrome(page, force=True, mode="exec")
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
            
            time.sleep(0.8)
            _sync_live_chrome(page, force=True, mode="exec")
            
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
                    _sync_live_chrome(page, force=False, mode="exec")
                    if "formResponse" in cur_url or any(k in body_text for k in success_indicators):
                        field_logs.append("Sukses: Form terkirim dan terkonfirmasi")
                        _sync_live_chrome(page, force=True, mode="exec")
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
        except (ExecutionStoppedError, GoogleLoginRequiredError):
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
            if own_context is not None:
                _EXEC_TLS.page = None
                try:
                    rt_cur = getattr(_EXEC_TLS, "rt", None)
                    if rt_cur is not None:
                        _save_context_storage_state(own_context, rt_cur)
                except Exception:
                    pass
                try:
                    own_context.close()
                except Exception:
                    pass
            elif not keep_page_open and page and not page.is_closed():
                _EXEC_TLS.page = None
                try:
                    url = page.url
                    total_tabs = sum(len(c.pages) for c in page.context.browser.contexts) if page.context and page.context.browser else len(page.context.pages)
                    if "docs.google.com/forms" in url and "viewform" in url and total_tabs > 1:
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
        path in ("/login", "/logout")
        or path.startswith("/static/")
        or path in ("/api/health", "/api/auth/login", "/api/auth/logout", "/api/auth/status")
    ):
        return None
    if _is_session_authenticated():
        return None
    if path.startswith("/api/") or path in ("/preview-excel", "/run-all", "/run-start", "/download-log"):
        return jsonify({"ok": False, "error": "Sesi habis atau belum login. Silakan login terlebih dahulu."}), 401
    return redirect(url_for("login_page"))


def _is_admin() -> bool:
    if not AUTH_ENABLED:
        return True
    claims = _get_validated_auth()
    return bool(claims and claims.get("role", "operator") == "admin")


@app.route("/login", methods=["GET"])
def login_page():
    if not AUTH_ENABLED:
        return redirect(url_for("index"))
    resp = app.make_response(render_template("login.html"))
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, private"
    return _ensure_client_cid_cookie(resp)


def _clear_google_session(username: str = None) -> bool:
    """Hapus sesi Google milik user tertentu (RAM storage_state & Live Chrome) tanpa mengganggu user lain."""
    uname = (username if username is not None else _current_username()).strip()
    if AUTH_ENABLED and not uname:
        return False
    rt = _get_user_runtime(uname)
    with rt["live_lock"]:
        rt["google_epoch"] = int(rt.get("google_epoch", 0)) + 1
    if rt["run_state"]["running"]:
        return False

    _stop_manual_live_worker(rt, wait_sec=2.5)
    with rt["live_lock"]:
        rt["storage_state"] = None
        ga = rt["google_auth"]
        ga["logged_in"] = False
        ga["checked"] = True
        ga["email"] = ""
        ga["conflict_error"] = ""
        ga["source"] = "cleared"
        ga["checked_at"] = time.time()
        rt["live_state"]["frame_bytes"] = b""
        rt["live_state"]["url"] = ""
        rt["live_state"]["error"] = ""
    return True


@app.route("/logout", methods=["GET", "POST"])
def logout_page():
    uname = _current_username()
    _clear_and_revoke_session()
    if uname:
        _clear_google_session(uname)
    resp = redirect(url_for("login_page", switch=1))
    if not session.get("authenticated"):
        resp.delete_cookie(app.config.get("SESSION_COOKIE_NAME", "session"), path="/")
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    return resp


@app.route("/api/auth/status", methods=["GET"])
def api_auth_status():
    claims = _get_validated_auth()
    authed = claims is not None
    uinfo = get_user_info(claims["user"], APP_USER, USERS_FILE, on_expired=_purge_deleted_user_artifacts) if (AUTH_ENABLED and claims) else None
    auth_token = ""
    if AUTH_ENABLED and claims and uinfo:
        auth_token = _issue_auth_token(uinfo["username"], uinfo["role"], claims["sid"], claims["login_at"])
        if request.args.get("restore_cookie") == "1" and not session.get("authenticated"):
            session.permanent = True
            session["authenticated"] = True
            session["sid"] = claims["sid"]
            session["login_at"] = claims["login_at"]
            session["user"] = uinfo["username"]
            session["role"] = uinfo["role"]
    return jsonify({
        "ok": True,
        "enabled": AUTH_ENABLED,
        "authenticated": authed,
        "user": (uinfo["username"] if uinfo else (APP_USER if not AUTH_ENABLED else "")),
        "role": (uinfo["role"] if uinfo else ("admin" if not AUTH_ENABLED else "")),
        "source": (uinfo["source"] if uinfo else ("env" if not AUTH_ENABLED else "")),
        "expires_at": (uinfo["expires_at"] if uinfo else ""),
        "auth_token": auth_token,
    })


@app.route("/api/auth/change-password", methods=["POST"])
def api_auth_change_password():
    if not AUTH_ENABLED or not _is_session_authenticated():
        return jsonify({"ok": False, "error": "Anda belum login."}), 401
    uname = _current_username()
    if uname.lower() == APP_USER.lower():
        return jsonify({"ok": False, "error": "Password Admin utama (.env) diubah melalui file .env di server."}), 400
    data = request.get_json(silent=True) or {}
    old_pw = str(data.get("old_password") or "")
    new_pw = str(data.get("new_password") or "")
    confirm_pw = str(data.get("confirm_password") or "")
    if new_pw != confirm_pw:
        return jsonify({"ok": False, "error": "Konfirmasi password baru tidak cocok."}), 400
    ok, msg = change_user_password(USERS_FILE, uname, old_pw, new_pw)
    if not ok:
        return jsonify({"ok": False, "error": msg}), 400
    return jsonify({"ok": True, "message": msg})


@app.route("/api/auth/login", methods=["POST"])
def api_auth_login():
    if not AUTH_ENABLED:
        return jsonify({"ok": True, "success": True, "role": "admin"})
    data = request.get_json(silent=True) or {}
    username = str(data.get("username") or "").strip()
    password = str(data.get("password") or "")
    client_cid = _read_valid_client_cid()
    fail_key = _login_fail_key(_client_ip(), client_cid, username)
    wait_sec = _check_login_rate_limit(fail_key)
    if wait_sec > 0:
        target_lbl = f"akun '{username}'" if username else "percobaan ini"
        resp_429 = jsonify({
            "ok": False,
            "success": False,
            "error": f"Terlalu banyak gagal login pada {target_lbl} dari perangkat ini. Coba lagi dalam {wait_sec} detik.",
        })
        return _ensure_client_cid_cookie(resp_429, client_cid), 429

    matched = verify_user_credentials(
        username, password, APP_USER, APP_PASS, USERS_FILE, on_expired=_purge_deleted_user_artifacts
    )
    if matched:
        _clear_login_failures(fail_key)
        _clear_google_session(matched["username"])
        new_sid = secrets.token_hex(16)
        ukey = matched["username"].lower()
        with AUTH_LOCK:
            prev_sid = ACTIVE_OPERATOR_SID.get(ukey)
            if prev_sid:
                REVOKED_SESSIONS.add(prev_sid)
            ACTIVE_OPERATOR_SID[ukey] = new_sid
        rt = _get_user_runtime(matched["username"])
        with rt["live_lock"]:
            rt["owner_sid"] = new_sid
        login_at = int(time.time())
        auth_tok = _issue_auth_token(matched["username"], matched["role"], new_sid, login_at)
        app.config["SESSION_COOKIE_SECURE"] = bool(request.is_secure)
        session.clear()
        session.permanent = True
        session["authenticated"] = True
        session["sid"] = new_sid
        session["login_at"] = login_at
        session["user"] = matched["username"]
        session["role"] = matched["role"]
        resp_ok = jsonify({
            "ok": True,
            "success": True,
            "user": matched["username"],
            "role": matched["role"],
            "auth_token": auth_tok,
        })
        return _ensure_client_cid_cookie(resp_ok, client_cid)

    _record_login_failure(fail_key)
    resp_err = jsonify({"ok": False, "success": False, "error": "ID / Username atau password salah."})
    return _ensure_client_cid_cookie(resp_err, client_cid), 401


@app.route("/api/auth/logout", methods=["POST"])
def api_auth_logout():
    uname = _current_username()
    _clear_and_revoke_session()
    if uname:
        _clear_google_session(uname)
    resp = jsonify({"ok": True, "success": True})
    if not session.get("authenticated"):
        resp.delete_cookie(app.config.get("SESSION_COOKIE_NAME", "session"), path="/")
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    return resp


@app.route("/")
def index():
    resp = app.make_response(render_template("index.html", default_form_url=DEFAULT_FORM_URL))
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    return resp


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
    rt = _get_user_runtime()
    return jsonify({
        "ok": True,
        "cdp_active": is_cdp_reachable(),
        "cdp_port": CDP_PORT,
        "running": rt["run_state"]["running"],
        "active_runs_total": _active_running_count(),
        "max_concurrent_runs": MAX_CONCURRENT_RUNS,
        "chrome_found": bool(find_chrome_exe()),
    })


@app.route("/api/chrome/restart", methods=["POST"])
def api_chrome_restart():
    if not _is_admin():
        return jsonify({"ok": False, "error": "Hanya Admin yang dapat me-refresh Chrome CDP server."}), 403
    me = _current_username()
    if _active_running_count() > 0 or _active_manual_live_count(exclude_username=me) > 0:
        return jsonify({
            "ok": False,
            "error": "Tidak bisa me-refresh Chrome CDP saat ada user lain yang sedang eksekusi atau sedang login Google.",
        }), 409
    _stop_manual_live_worker(_get_user_runtime(me), wait_sec=1.5)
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


def _stop_manual_live_worker(rt: dict, wait_sec: float = 2.0):
    """Hentikan worker manual Live Chrome milik user tertentu sebelum worker eksekusi berjalan."""
    if not rt["manual_live_running"].is_set():
        return
    rt["live_stop"].set()
    rt["live_wake"].set()
    steps = max(1, int(wait_sec / 0.1))
    for _ in range(steps):
        if not rt["manual_live_running"].is_set():
            break
        time.sleep(0.1)


def _start_manual_live_worker(rt: dict, start_url: str = "", force_goto: bool = False):
    """Mulai worker Live Chrome terisolasi milik user ini jika belum aktif dan tidak sedang eksekusi."""
    if rt["run_state"]["running"]:
        return True, "Terhubung ke layar Live Chrome eksekusi yang sedang berjalan."
    with rt["live_lock"]:
        if rt["manual_live_running"].is_set():
            if force_goto and start_url and re.match(r"^https?://", start_url, re.I):
                rt["live_queue"].put({"type": "goto", "url": start_url})
            return True, "Layar Live Chrome sudah aktif."
        rt["live_stop"].clear()
        rt["manual_live_running"].set()
        rt["live_state"]["active"] = True
        rt["live_state"]["mode"] = "manual"
        rt["live_state"]["error"] = ""
        if start_url:
            rt["live_state"]["url"] = start_url

    t = threading.Thread(
        target=_remote_login_worker,
        args=(rt, start_url, force_goto),
        daemon=True,
    )
    t.start()
    return True, "Layar Live Chrome aktif di dashboard."


def _remote_login_worker(rt: dict, start_url: str = "", force_goto: bool = False):
    pw_ctx = None
    ctx = None
    login_page = None
    with rt["live_lock"]:
        my_epoch = int(rt.get("google_epoch", 0))
    _EXEC_TLS.rt = rt
    _EXEC_TLS.google_epoch = my_epoch
    try:
        cdp_ok, _ = ensure_chrome_cdp_running(wait_seconds=3)
        if not cdp_ok:
            ok_l, msg_l, _ = launch_or_restart_chrome_cdp(force_restart=False)
            if not ok_l:
                with rt["live_lock"]:
                    rt["live_state"]["error"] = msg_l
                    rt["live_state"]["active"] = False
                    rt["live_state"]["mode"] = "idle"
                return

        pw_ctx = sync_playwright().start()
        browser = pw_ctx.chromium.connect_over_cdp(CDP_URL, timeout=8000)
        ctx = _create_isolated_context(browser, rt)
        login_page = ctx.new_page()
        _EXEC_TLS.page = login_page

        target_u = (start_url or "").strip()
        already_g = bool(rt["google_auth"].get("logged_in"))
        ok_u, safe_u = _validate_safe_target_url(target_u, google_only=True, forbid_add_account=already_g)
        if not ok_u:
            target_u = "https://myaccount.google.com/" if already_g else "https://accounts.google.com/"
        else:
            target_u = safe_u
        login_page.goto(target_u, wait_until="domcontentloaded", timeout=30000)

        with rt["live_lock"]:
            rt["live_state"]["last_client_poll"] = time.time()
        _sync_live_chrome(login_page, force=True, mode="manual", rt=rt)

        while not rt["live_stop"].is_set() and not rt["run_state"]["running"]:
            # Auto-tutup BrowserContext manual jika idle > LIVE_IDLE_TIMEOUT_SEC (default 5 menit) agar RAM hemat
            with rt["live_lock"]:
                idle_sec = time.time() - rt["live_state"]["last_client_poll"]
            if idle_sec > LIVE_IDLE_TIMEOUT_SEC:
                break
            if login_page.is_closed():
                rem = [pg for pg in ctx.pages if not pg.is_closed()]
                if not rem:
                    break
                login_page = rem[-1]
                _EXEC_TLS.page = login_page
            try:
                _sync_live_chrome(login_page, force=False, mode="manual", rt=rt)
            except Exception as se:
                if login_page.is_closed():
                    break
                with rt["live_lock"]:
                    rt["live_state"]["error"] = str(se)
            rt["live_wake"].wait(timeout=0.18)
            rt["live_wake"].clear()
    except Exception as e:
        with rt["live_lock"]:
            rt["live_state"]["error"] = f"Gagal menghubungkan Live Chrome: {e}"
    finally:
        if ctx is not None:
            try:
                if not rt["live_stop"].is_set() or rt.get("google_epoch", 0) == my_epoch:
                    active_pg = login_page if (login_page and not login_page.is_closed()) else None
                    ga_fin = _update_google_auth_from_context(ctx, page=active_pg, rt=rt, epoch=my_epoch)
                    if ga_fin.get("logged_in") and not ga_fin.get("email") and active_pg is not None:
                        try:
                            active_pg.goto("https://myaccount.google.com/", wait_until="domcontentloaded", timeout=10000)
                            _update_google_auth_from_context(ctx, page=active_pg, rt=rt, epoch=my_epoch)
                        except Exception:
                            pass
            except Exception:
                pass
            try:
                ctx.close()
            except Exception:
                pass
        if pw_ctx is not None:
            try:
                pw_ctx.stop()
            except Exception:
                pass
        _EXEC_TLS.page = None
        _EXEC_TLS.rt = None
        _EXEC_TLS.google_epoch = None
        rt["manual_live_running"].clear()
        with rt["live_lock"]:
            if not rt["run_state"]["running"]:
                rt["live_state"]["active"] = False
                rt["live_state"]["mode"] = "idle"


@app.route("/api/google-auth/status", methods=["GET"])
def api_google_auth_status():
    rt = _get_user_runtime()
    with rt["live_lock"]:
        ga = dict(rt["google_auth"])
        if not ga["checked"]:
            # Cek cepat dari storage_state RAM milik user ini
            st = rt.get("storage_state") or {}
            cookies = st.get("cookies") if isinstance(st, dict) else []
            now = time.time()
            valid = {
                str(c.get("name") or "")
                for c in (cookies or [])
                if str(c.get("name") or "") in _GOOGLE_AUTH_COOKIE_NAMES
                and str(c.get("value") or "")
                and (float(c.get("expires") or -1) <= 0 or float(c.get("expires") or -1) > now)
            }
            ga["logged_in"] = ("SAPISID" in valid) or ("__Secure-1PSID" in valid) or (len(valid) >= 2)
            ga["checked"] = True
            ga["source"] = "session_ram"
            ga["checked_at"] = now
            rt["google_auth"].update(ga)
    return jsonify({"ok": True, "user": rt["username"], "cdp_active": is_cdp_reachable(), **ga})


@app.route("/api/live-chrome/status", methods=["GET"])
@app.route("/api/google-login/status", methods=["GET"])
def api_google_login_status():
    rt = _get_user_runtime()
    with rt["live_lock"]:
        ls = rt["live_state"]
        ga = rt["google_auth"]
        is_act = bool(ls["active"] or rt["run_state"]["running"])
        mode = "exec" if rt["run_state"]["running"] else ls.get("mode", "idle")
        return jsonify({
            "ok": True,
            "active": is_act,
            "running": bool(rt["run_state"]["running"]),
            "paused": bool(rt["job_state"].get("paused")),
            "mode": mode,
            "url": ls["url"],
            "error": ls["error"],
            "width": ls["width"],
            "height": ls["height"],
            "frame_seq": ls["frame_seq"],
            "has_frame": bool(ls["frame_bytes"]),
            "google_logged_in": bool(ga["logged_in"]),
            "google_email": ga["email"],
            "user": rt["username"],
        })


@app.route("/api/google-auth/disconnect", methods=["POST"])
def api_google_auth_disconnect():
    uname = _current_username()
    rt = _get_user_runtime(uname)
    if rt["run_state"]["running"]:
        return jsonify({
            "ok": False,
            "error": "Tidak dapat memutuskan Gmail saat eksekusi sedang berjalan. Hentikan eksekusi terlebih dahulu.",
        }), 409
    _clear_google_session(uname)
    return jsonify({
        "ok": True,
        "logged_in": False,
        "email": "",
        "message": "Sesi Gmail berhasil diputuskan & dihapus bersih. Anda kini dapat login dengan 1 Gmail baru.",
    })


@app.route("/api/live-chrome/start", methods=["POST"])
@app.route("/api/google-login/start", methods=["POST"])
def api_google_login_start():
    rt = _get_user_runtime()
    data = request.get_json(silent=True) or {}
    start_url = (data.get("url") or "").strip()
    force_goto = bool(data.get("force_goto", bool(start_url)))

    if start_url:
        already_g = bool(rt["google_auth"].get("logged_in"))
        ok_u, msg_u = _validate_safe_target_url(start_url, google_only=True, forbid_add_account=already_g)
        if not ok_u:
            return jsonify({"ok": False, "error": msg_u}), 400
        start_url = msg_u

    if rt["run_state"]["running"]:
        if force_goto and start_url and rt["job_state"].get("paused"):
            rt["live_queue"].put({"type": "goto", "url": start_url})
        return jsonify({
            "ok": True,
            "active": True,
            "mode": "exec",
            "message": "Layar Live Chrome terhubung langsung ke proses eksekusi Anda.",
        })

    ok, msg = _start_manual_live_worker(rt, start_url=start_url, force_goto=force_goto)
    return jsonify({"ok": ok, "active": ok, "mode": "manual", "message": msg})


@app.route("/api/live-chrome/frame", methods=["GET"])
@app.route("/api/google-login/frame", methods=["GET"])
def api_google_login_frame():
    rt = _get_user_runtime()
    since_seq = int(request.args.get("since_seq", "0") or 0)
    with rt["live_lock"]:
        ls = rt["live_state"]
        ga = rt["google_auth"]
        ls["last_client_poll"] = time.time()
        jpg = ls["frame_bytes"]
        cur_url = ls["url"]
        seq = ls["frame_seq"]
        vp_w = ls["width"]
        vp_h = ls["height"]
        live_err = ls["error"]
        if live_err:
            ls["error"] = ""
        g_logged = "1" if ga.get("logged_in") else "0"
        g_email = str(ga.get("email") or "")
        g_conflict = str(ga.get("conflict_error") or "")
        mode = "exec" if rt["run_state"]["running"] else ls.get("mode", "idle")
    common_hdrs = {
        "Cache-Control": "no-store, no-cache, must-revalidate",
        "X-Frame-Seq": str(seq),
        "X-Viewport-Width": str(vp_w),
        "X-Viewport-Height": str(vp_h),
        "X-Live-Mode": mode,
        "X-Google-Logged-In": g_logged,
        "X-Google-Email": urllib.parse.quote(g_email, safe="@._+-"),
        "X-Google-Conflict": urllib.parse.quote(g_conflict, safe=""),
        "X-Live-Error": urllib.parse.quote(live_err, safe=""),
    }
    if not jpg:
        return Response("", status=204, headers=common_hdrs)
    if since_seq > 0 and seq == since_seq:
        return Response("", status=204, headers=common_hdrs)
    safe_hdr_url = urllib.parse.quote(re.sub(r"[\r\n]+", "", cur_url or "")[:300], safe=":/?&=%#._+-")
    return Response(
        jpg,
        mimetype="image/jpeg",
        headers={
            **common_hdrs,
            "X-Page-Url": safe_hdr_url,
        },
    )


@app.route("/api/live-chrome/action", methods=["POST"])
@app.route("/api/google-login/action", methods=["POST"])
def api_google_login_action():
    rt = _get_user_runtime()
    data = request.get_json(silent=True) or {}
    if not rt["run_state"]["running"] and not rt["manual_live_running"].is_set():
        _start_manual_live_worker(rt, start_url="", force_goto=False)
    rt["live_queue"].put(data)
    rt["live_wake"].set()
    return jsonify({"ok": True, "mode": "exec" if rt["run_state"]["running"] else "manual"})


@app.route("/api/live-chrome/stop", methods=["POST"])
@app.route("/api/google-login/stop", methods=["POST"])
def api_google_login_stop():
    rt = _get_user_runtime()
    if rt["run_state"]["running"]:
        return jsonify({
            "ok": True,
            "active": True,
            "mode": "exec",
            "cdp_active": is_cdp_reachable(),
            "message": "Eksekusi masih berjalan; panel Live Chrome dapat disembunyikan tanpa memutus eksekusi.",
        })
    _stop_manual_live_worker(rt, wait_sec=2.0)
    return jsonify({
        "ok": True,
        "active": False,
        "mode": "idle",
        "cdp_active": is_cdp_reachable(),
        "message": "Sesi Live Chrome selesai. Sesi Google Anda siap digunakan untuk eksekusi.",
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
    if raw_url:
        ok_u, safe_u = _validate_safe_target_url(raw_url, google_only=False)
        if not ok_u:
            return jsonify({"ok": False, "error": safe_u}), 400
        raw_url = safe_u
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
    log_csv = _get_user_workspace()["log_csv_file"]
    if not os.path.exists(log_csv):
        return "Belum ada file log tersimpan.", 404
    return send_file(log_csv, as_attachment=True, download_name="log_eksekusi_gform.csv")


@app.route("/preview-excel", methods=["POST"])
def preview_excel():
    file = request.files.get("excel_file")
    if not file or file.filename == "":
        return jsonify({"ok": False, "error": "Pilih file Excel terlebih dahulu."}), 400

    ext = os.path.splitext(file.filename)[1].lower()
    if ext not in [".xlsx", ".xls"]:
        return jsonify({"ok": False, "error": "Format file harus .xlsx atau .xls"}), 400

    ws = _get_user_workspace()
    save_path = os.path.join(ws["upload_dir"], "data_nasabah_aktif.xlsx")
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
    rt = _get_user_runtime()
    if rt["run_state"]["running"] or not rt["run_lock"].acquire(blocking=False):
        return jsonify({
            "ok": False,
            "error": f"Eksekusi Anda sedang berjalan (mulai {rt['run_state']['started_at']}). Tunggu sampai selesai.",
        }), 409
    if _active_running_count() >= MAX_CONCURRENT_RUNS:
        rt["run_lock"].release()
        return jsonify({"ok": False, "error": f"Server sedang sibuk (maks {MAX_CONCURRENT_RUNS} eksekusi paralel). Coba sebentar lagi."}), 429

    _stop_manual_live_worker(rt, wait_sec=1.5)
    rt["run_state"]["running"] = True
    rt["run_state"]["started_at"] = datetime.now().strftime("%H:%M:%S")
    with rt["live_lock"]:
        _EXEC_TLS.google_epoch = int(rt.get("google_epoch", 0))
    _EXEC_TLS.rt = rt
    try:
        return _run_all_impl()
    except Exception as e:
        tb = traceback.format_exc()
        try:
            with open(CRASH_LOG, "a", encoding="utf-8") as f:
                f.write(f"\n{'='*60}\n[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] CRASH di /run-all\n{tb}\n")
        except Exception:
            pass
        print(f"[CRASH] /run-all: {tb}", flush=True)
        return jsonify({"ok": False, "error": f"Error internal eksekusi: {str(e)}"}), 500
    finally:
        _EXEC_TLS.rt = None
        _EXEC_TLS.google_epoch = None
        rt["run_state"]["running"] = False
        rt["run_lock"].release()


def _run_all_impl():
    data = request.get_json(force=True)
    raw_form_url = (data.get("form_url") or "").strip()
    ok_u, safe_u = _validate_safe_target_url(raw_form_url, google_only=False)
    if not ok_u:
        return jsonify({
            "ok": False,
            "error": safe_u if raw_form_url else "Link Google Form wajib diisi dengan URL yang valid (dimulai dengan https://).",
        }), 400
    raw_form_url = safe_u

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

    ws = _get_user_workspace()
    excel_path = os.path.join(ws["upload_dir"], "data_nasabah_aktif.xlsx")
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
    user_ctx = None
    rt = _get_user_runtime()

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
                    user_ctx = _create_isolated_context(cdp_browser, rt, block_heavy_media=True)
            except Exception:
                cdp_browser = None
                user_ctx = None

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
                        user_ctx = _create_isolated_context(cdp_browser, rt, block_heavy_media=True)
                    except Exception:
                        cdp_browser = None
                        user_ctx = None

                try:
                    ok, detail_msg, f_logs = submit_via_playwright(
                        view_url,
                        row_mappings,
                        row_map,
                        max_slides=max_slides,
                        playwright_instance=pw_ctx,
                        cdp_browser=cdp_browser,
                        is_last_row=(idx == total_df_rows - 1),
                        foto_dir=ws["foto_dir"],
                        browser_context=user_ctx,
                    )
                except GoogleLoginRequiredError as gle:
                    with rt["live_lock"]:
                        rt["google_auth"]["logged_in"] = False
                        rt["google_auth"]["email"] = ""
                    return jsonify({"ok": False, "login_required": True, "error": str(gle)}), 400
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
        if user_ctx is not None:
            try:
                _save_context_storage_state(user_ctx, rt)
            except Exception:
                pass
            try:
                user_ctx.close()
            except Exception:
                pass
        if pw_ctx is not None:
            _EXEC_TLS.page = None
            try:
                pw_ctx.stop()
            except Exception:
                pass

    append_csv_logs(results, log_csv_file=ws["log_csv_file"])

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
    ok_url, msg_url = _validate_safe_target_url(raw_url, google_only=False)
    if not ok_url:
        return jsonify({"ok": False, "error": msg_url}), 400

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

    # 2. Fallback ke Chrome CDP memakai sesi Google terisolasi milik user ini
    if not fields and is_cdp_reachable():
        source = "cdp"
        pw_ctx = None
        user_ctx = None
        temp_page = None
        rt = _get_user_runtime()
        try:
            pw_ctx = sync_playwright().start()
            browser = pw_ctx.chromium.connect_over_cdp(CDP_URL, timeout=6000)
            user_ctx = _create_isolated_context(browser, rt, block_heavy_media=True)
            temp_page = user_ctx.new_page()
            temp_page.goto(view_url, wait_until="domcontentloaded", timeout=25000)
            time.sleep(1.2)
            if "accounts.google.com" not in temp_page.url:
                fields = parse_fb_public_load_data(temp_page.content())
        except Exception:
            fields = []
        finally:
            if user_ctx is not None:
                try:
                    user_ctx.close()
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

    ok_url, msg_url = _validate_safe_target_url(raw_url, google_only=False)
    if not ok_url:
        errors.append(f"Link Google Form tidak valid / tidak diizinkan: {msg_url}")

    if not is_cdp_reachable():
        errors.append(f"Chrome CDP (port {CDP_PORT}) belum aktif.")

    valid_mappings = [
        m for m in mappings
        if (m.get("entry_id") or "").strip() and (m.get("excel_col") or "").strip()
    ]
    if not valid_mappings:
        errors.append("Belum ada mapping field yang lengkap (Entry ID + Kolom Excel).")

    ws = _get_user_workspace()
    excel_path = os.path.join(ws["upload_dir"], "data_nasabah_aktif.xlsx")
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
                        if raw_f and not resolve_file_path(raw_f, foto_dir=ws["foto_dir"]):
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
    foto_dir = _get_user_workspace()["foto_dir"]
    files = []
    if os.path.isdir(foto_dir):
        for fname in sorted(os.listdir(foto_dir)):
            if fname.startswith("."):
                continue
            fpath = os.path.join(foto_dir, fname)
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

    foto_dir = _get_user_workspace()["foto_dir"]
    quota_bytes = MAX_USER_FOTO_MB * 1024 * 1024
    is_limited = not _is_admin()
    cur_bytes = 0
    if is_limited and os.path.isdir(foto_dir):
        for fn in os.listdir(foto_dir):
            fp = os.path.join(foto_dir, fn)
            if os.path.isfile(fp):
                cur_bytes += os.path.getsize(fp)

    saved = []
    for f in uploaded:
        if not f or not f.filename:
            continue
        safe_name = os.path.basename(f.filename).strip()
        if not safe_name or safe_name.startswith("."):
            continue
        dest = os.path.join(foto_dir, safe_name)
        f.stream.seek(0, os.SEEK_END)
        f_size = f.stream.tell()
        f.stream.seek(0)
        old_size = os.path.getsize(dest) if os.path.isfile(dest) else 0
        if is_limited and (cur_bytes - old_size + f_size) > quota_bytes:
            used_mb = round(cur_bytes / (1024 * 1024), 1)
            return jsonify({
                "ok": False,
                "error": f"Kuota penyimpanan foto penuh ({used_mb} MB / {MAX_USER_FOTO_MB} MB). Hapus foto lama di Galeri Foto terlebih dahulu.",
            }), 413
        f.save(dest)
        cur_bytes = cur_bytes - old_size + f_size
        saved.append(safe_name)

    return jsonify({"ok": True, "uploaded": saved, "count": len(saved)})


@app.route("/api/foto/delete", methods=["POST"])
def api_delete_foto():
    data = request.get_json(silent=True) or {}
    fname = os.path.basename((data.get("name") or "").strip())
    if not fname or fname.startswith("."):
        return jsonify({"ok": False, "error": "Nama file tidak valid."}), 400
    foto_dir = _get_user_workspace()["foto_dir"]
    target = os.path.join(foto_dir, fname)
    if not os.path.isfile(target):
        return jsonify({"ok": False, "error": "File tidak ditemukan."}), 404
    try:
        os.remove(target)
        return jsonify({"ok": True, "deleted": fname})
    except Exception as e:
        return jsonify({"ok": False, "error": f"Gagal menghapus file: {e}"}), 500


# ==========================================================================
# FITUR 2, 3, 6, 8, 9: LIVE BACKGROUND RUNNER + PAUSE/STOP + RETRY + HISTORY
# ==========================================================================
def _append_job_log(text: str, cls: str = "log-info", rt: dict = None):
    if rt is None:
        rt = getattr(_EXEC_TLS, "rt", None) or _get_user_runtime()
    with rt["job_lock"]:
        logs = rt["job_state"]["logs"]
        logs.append({"text": text, "cls": cls})
        if len(logs) > 2000:
            rt["job_state"]["logs"] = logs[-2000:]


def _background_run_worker(
    session_id: str,
    template_name: str,
    view_url: str,
    mappings_snapshot: list,
    delay_sec: float,
    max_slides: int,
    row_indices_filter: list,
    user_ws: dict,
    rt: dict,
):
    pw_ctx = None
    cdp_browser = None
    user_ctx = None
    results = []
    with rt["live_lock"]:
        my_epoch = int(rt.get("google_epoch", 0))
    _EXEC_TLS.rt = rt
    _EXEC_TLS.google_epoch = my_epoch

    try:
        excel_path = os.path.join(user_ws["upload_dir"], "data_nasabah_aktif.xlsx")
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

        with rt["job_lock"]:
            rt["job_state"]["total"] = len(target_rows)

        _append_job_log(
            f"[RUN] Memulai {len(target_rows)} baris | Slide maks: {max_slides} | Jeda: {delay_sec}s",
            "log-run",
            rt=rt,
        )

        cdp_ok, cdp_msg = ensure_chrome_cdp_running(start_url=view_url, wait_seconds=5)
        if not cdp_ok:
            with rt["job_lock"]:
                rt["job_state"]["error"] = cdp_msg
            _append_job_log(f"[ERROR] {cdp_msg}", "log-err", rt=rt)
            return

        pw_ctx = sync_playwright().start()
        try:
            if is_cdp_reachable():
                cdp_browser = pw_ctx.chromium.connect_over_cdp(CDP_URL, timeout=6000)
                user_ctx = _create_isolated_context(cdp_browser, rt, block_heavy_media=True)
        except Exception:
            cdp_browser = None
            user_ctx = None

        total_target = len(target_rows)
        for pos, (row_num, row) in enumerate(target_rows):
            if rt["stop_event"].is_set():
                _append_job_log("[STOP] Eksekusi dihentikan oleh pengguna.", "log-skip", rt=rt)
                break
            try:
                _check_stop_or_pause(rt=rt)
            except ExecutionStoppedError:
                _append_job_log("[STOP] Eksekusi dihentikan saat dijeda.", "log-skip", rt=rt)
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

            with rt["job_lock"]:
                rt["job_state"]["current_row"] = row_num
                rt["job_state"]["current_identitas"] = identitas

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
                    "payload_ringkas": payload_ringkas,
                }
            else:
                if cdp_browser is None and is_cdp_reachable():
                    try:
                        cdp_browser = pw_ctx.chromium.connect_over_cdp(CDP_URL, timeout=5000)
                        user_ctx = _create_isolated_context(cdp_browser, rt, block_heavy_media=True)
                    except Exception:
                        cdp_browser = None
                        user_ctx = None

                try:
                    ok, detail_msg, f_logs = submit_via_playwright(
                        view_url,
                        row_mappings,
                        row_map,
                        max_slides=max_slides,
                        playwright_instance=pw_ctx,
                        cdp_browser=cdp_browser,
                        is_last_row=(pos == total_target - 1),
                        foto_dir=user_ws["foto_dir"],
                        browser_context=user_ctx,
                    )
                except GoogleLoginRequiredError as gle:
                    warn_msg = str(gle)
                    rt["stop_event"].set()
                    with rt["live_lock"]:
                        rt["google_auth"]["logged_in"] = False
                        rt["google_auth"]["email"] = ""
                    with rt["job_lock"]:
                        rt["job_state"]["login_required"] = True
                        rt["job_state"]["error"] = warn_msg
                    _append_job_log(f"[PERINGATAN] {warn_msg}", "log-err", rt=rt)
                    break
                except ExecutionStoppedError:
                    _append_job_log(f"[STOP] Eksekusi dihentikan pada Baris {row_num}.", "log-skip", rt=rt)
                    break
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
                    "payload_ringkas": payload_ringkas,
                }

            results.append(item_res)
            log_cls = "log-ok" if item_res["status"] == "BERHASIL" else ("log-skip" if item_res["status"] == "LEWATI" else "log-err")
            _append_job_log(
                f"[{item_res['waktu']}] Baris {row_num} ({identitas}) [{item_res['mode']}] -> {item_res['status']} | {item_res['detail']}",
                log_cls,
                rt=rt,
            )
            for fd in item_res.get("field_details", []):
                _append_job_log(f"└─ {fd}", "log-sub", rt=rt)

            with rt["job_lock"]:
                js = rt["job_state"]
                js["results"].append(item_res)
                js["processed"] = len(results)
                if item_res["status"] == "BERHASIL":
                    js["sukses"] += 1
                elif item_res["status"] == "LEWATI":
                    js["lewat"] += 1
                else:
                    js["gagal"] += 1

            if delay_sec > 0 and (pos + 1) < total_target and not rt["stop_event"].is_set():
                slept = 0.0
                while slept < delay_sec and not rt["stop_event"].is_set():
                    try:
                        _check_stop_or_pause(rt=rt)
                    except ExecutionStoppedError:
                        break
                    step = min(0.25, delay_sec - slept)
                    time.sleep(step)
                    slept += step
    except Exception as e:
        tb = traceback.format_exc()
        try:
            with open(CRASH_LOG, "a", encoding="utf-8") as f:
                f.write(f"\n{'='*60}\n[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] CRASH di worker ({rt['username']})\n{tb}\n")
        except Exception:
            pass
        with rt["job_lock"]:
            rt["job_state"]["error"] = f"Error internal eksekusi: {e}"
        _append_job_log(f"[ERROR] {e}", "log-err", rt=rt)
    finally:
        if user_ctx is not None:
            try:
                _save_context_storage_state(user_ctx, rt, epoch=my_epoch)
            except Exception:
                pass
            try:
                user_ctx.close()
            except Exception:
                pass
        _EXEC_TLS.page = None
        _EXEC_TLS.rt = None
        _EXEC_TLS.google_epoch = None
        if pw_ctx is not None:
            try:
                pw_ctx.stop()
            except Exception:
                pass

        finished_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        sukses_c = sum(1 for r in results if r["status"] == "BERHASIL")
        lewat_c = sum(1 for r in results if r["status"] == "LEWATI")
        gagal_c = len(results) - sukses_c - lewat_c

        if results:
            append_csv_logs(results, log_csv_file=user_ws["log_csv_file"])
            hist_entry = {
                "session_id": session_id,
                "started_at": rt["job_state"].get("started_at", ""),
                "finished_at": finished_at,
                "template_name": template_name or "Manual",
                "total": len(results),
                "sukses": sukses_c,
                "gagal": gagal_c,
                "lewat": lewat_c,
                "stopped": rt["stop_event"].is_set(),
            }
            save_history_entry(user_ws["history_file"], user_ws["sessions_dir"], hist_entry, results)

        _append_job_log(
            f"[SELESAI] Total: {len(results)} | Berhasil: {sukses_c} | Gagal: {gagal_c} | Lewati: {lewat_c}",
            "log-run",
            rt=rt,
        )

        with rt["job_lock"]:
            rt["job_state"]["running"] = False
            rt["job_state"]["paused"] = False
            rt["job_state"]["finished_at"] = finished_at

        rt["run_state"]["running"] = False
        with rt["live_lock"]:
            rt["live_state"]["mode"] = "idle"
            rt["live_state"]["active"] = False
        try:
            rt["run_lock"].release()
        except Exception:
            pass


@app.route("/run-start", methods=["POST"])
def api_run_start():
    rt = _get_user_runtime()
    if rt["run_state"]["running"] or not rt["run_lock"].acquire(blocking=False):
        return jsonify({"ok": False, "error": "Eksekusi Anda sedang berjalan. Tunggu sampai selesai."}), 409
    if _active_running_count() >= MAX_CONCURRENT_RUNS:
        rt["run_lock"].release()
        return jsonify({"ok": False, "error": f"Server sedang sibuk (maks {MAX_CONCURRENT_RUNS} eksekusi paralel). Coba sebentar lagi."}), 429

    data = request.get_json(silent=True) or {}
    raw_form_url = (data.get("form_url") or "").strip()
    ok_url, msg_url = _validate_safe_target_url(raw_form_url, google_only=False)
    if not ok_url:
        rt["run_lock"].release()
        return jsonify({"ok": False, "error": f"Link Google Form tidak diizinkan: {msg_url}"}), 400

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
        rt["run_lock"].release()
        return jsonify({"ok": False, "error": "Mapping field belum diisi. Tambahkan minimal 1 mapping."}), 400

    ws = _get_user_workspace()
    excel_path = os.path.join(ws["upload_dir"], "data_nasabah_aktif.xlsx")
    if not os.path.exists(excel_path):
        rt["run_lock"].release()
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
    session_id = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{secrets.token_hex(2)}"

    _stop_manual_live_worker(rt, wait_sec=1.5)
    rt["stop_event"].clear()
    rt["pause_event"].set()
    rt["run_state"]["running"] = True
    rt["run_state"]["started_at"] = datetime.now().strftime("%H:%M:%S")
    with rt["live_lock"]:
        while not rt["live_queue"].empty():
            try:
                rt["live_queue"].get_nowait()
            except queue.Empty:
                break
        rt["live_state"]["active"] = True
        rt["live_state"]["mode"] = "exec"
        rt["live_state"]["url"] = view_url
        rt["live_state"]["error"] = ""
        rt["live_state"]["last_client_poll"] = 0.0

    with rt["job_lock"]:
        rt["job_state"].update({
            "running": True,
            "paused": False,
            "stop_requested": False,
            "login_required": False,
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
        args=(session_id, template_name, view_url, mappings_snapshot, delay_sec, max_slides, row_indices_filter, ws, rt),
        daemon=True,
    )
    t.start()
    return jsonify({"ok": True, "session_id": session_id})


@app.route("/api/run-progress", methods=["GET"])
def api_run_progress():
    rt = _get_user_runtime()
    since_log = max(0, int(request.args.get("since_log", "0") or 0))
    since_result = max(0, int(request.args.get("since_result", "0") or 0))
    with rt["job_lock"]:
        js = rt["job_state"]
        logs_slice = js["logs"][since_log:]
        results_slice = [
            {
                "waktu": r.get("waktu", ""),
                "baris": r.get("baris", 0),
                "identitas": r.get("identitas", ""),
                "mode": r.get("mode", ""),
                "status": r.get("status", ""),
                "http_code": r.get("http_code", ""),
                "detail": r.get("detail", ""),
            }
            for r in js["results"][since_result:]
        ]
        return jsonify({
            "ok": True,
            "running": js["running"],
            "paused": js["paused"],
            "stop_requested": js["stop_requested"],
            "login_required": bool(js.get("login_required", False)),
            "session_id": js["session_id"],
            "template_name": js["template_name"],
            "started_at": js["started_at"],
            "finished_at": js["finished_at"],
            "total": js["total"],
            "processed": js["processed"],
            "sukses": js["sukses"],
            "gagal": js["gagal"],
            "lewat": js["lewat"],
            "current_row": js["current_row"],
            "current_identitas": js["current_identitas"],
            "results": results_slice,
            "next_result_index": len(js["results"]),
            "logs": logs_slice,
            "next_log_index": len(js["logs"]),
            "error": js["error"],
        })


@app.route("/api/run-pause", methods=["POST"])
def api_run_pause():
    rt = _get_user_runtime()
    if not rt["job_state"]["running"]:
        return jsonify({"ok": False, "error": "Tidak ada eksekusi yang sedang berjalan."}), 400
    with rt["job_lock"]:
        if rt["pause_event"].is_set():
            rt["pause_event"].clear()
            rt["job_state"]["paused"] = True
            now_paused = True
        else:
            rt["pause_event"].set()
            rt["job_state"]["paused"] = False
            now_paused = False
    if now_paused:
        _append_job_log("[PAUSE] Eksekusi dijeda sementara.", "log-skip", rt=rt)
    else:
        _append_job_log("[RESUME] Eksekusi dilanjutkan.", "log-run", rt=rt)
    return jsonify({"ok": True, "paused": now_paused})


@app.route("/api/run-stop", methods=["POST"])
def api_run_stop():
    rt = _get_user_runtime()
    if not rt["job_state"]["running"]:
        return jsonify({"ok": False, "error": "Tidak ada eksekusi yang sedang berjalan."}), 400
    rt["stop_event"].set()
    rt["pause_event"].set()
    with rt["job_lock"]:
        rt["job_state"]["stop_requested"] = True
    _append_job_log("[STOP] Permintaan berhenti diterima, menghentikan eksekusi...", "log-skip", rt=rt)
    return jsonify({"ok": True, "stop_requested": True})


# ==========================================================================
# FITUR 8: RIWAYAT EKSEKUSI
# ==========================================================================
@app.route("/api/history", methods=["GET"])
def api_get_history():
    ws = _get_user_workspace()
    return jsonify({"ok": True, "history": load_history(ws["history_file"])})


@app.route("/api/history/<session_id>/csv", methods=["GET"])
def api_download_history_csv(session_id):
    ws = _get_user_workspace()
    safe_id = re.sub(r"[^a-zA-Z0-9_-]", "", session_id or "")
    csv_path = os.path.join(ws["sessions_dir"], f"log_{safe_id}.csv")
    if not safe_id or not os.path.isfile(csv_path):
        return "File log sesi tidak ditemukan.", 404
    return send_file(csv_path, as_attachment=True, download_name=f"log_gform_{safe_id}.csv")


@app.route("/api/history/delete", methods=["POST"])
def api_delete_history():
    ws = _get_user_workspace()
    data = request.get_json(silent=True) or {}
    sid = re.sub(r"[^a-zA-Z0-9_-]", "", (data.get("session_id") or ""))
    hist = load_history(ws["history_file"])
    filtered = [h for h in hist if h.get("session_id") != sid]
    atomic_write_json(ws["history_file"], filtered)
    csv_path = os.path.join(ws["sessions_dir"], f"log_{sid}.csv")
    if os.path.isfile(csv_path):
        try:
            os.remove(csv_path)
        except Exception:
            pass
    return jsonify({"ok": True, "history": filtered})


# ==========================================================================
# FITUR 9: PENGATURAN EKSEKUSI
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
        {"username": APP_USER, "role": "admin", "source": "env", "expires_at": "", "created_at": "Default (.env)"}
    ]
    for u in load_users(USERS_FILE, on_expired=_purge_deleted_user_artifacts):
        users.append({
            "username": u.get("username", ""),
            "role": u.get("role", "operator"),
            "source": "db",
            "expires_at": u.get("expires_at", ""),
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
    raw_pw = str(data.get("password") or "")
    had_existing = any(
        str(u.get("username") or "").lower() == uname.lower()
        for u in load_users(USERS_FILE)
    )
    ok, msg = upsert_user(
        USERS_FILE,
        uname,
        raw_pw,
        str(data.get("role") or "operator"),
        duration_days=data.get("duration_days"),
    )
    if not ok:
        return jsonify({"ok": False, "error": msg}), 400
    # Jika Admin mengganti password/pengaturan user yang sudah ada, cabut sesi login lamanya seketika
    if had_existing and raw_pw and uname.lower() != _current_username().lower():
        ukey = uname.lower()
        with AUTH_LOCK:
            old_sid = ACTIVE_OPERATOR_SID.pop(ukey, None)
            if old_sid:
                REVOKED_SESSIONS.add(old_sid)
        _clear_google_session(uname)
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
    _purge_deleted_user_artifacts(uname)
    return jsonify({"ok": True, "message": msg})


# ==========================================================================
# BACKUP & RESTORE (MIGRASI DATA USER, TEMPLATE, FOTO & RIWAYAT) — ADMIN ONLY
# ==========================================================================
_BACKUP_ROOT_FILES = ("users.json", "settings.json", "templates_gform.json", "run_history.json")


@app.route("/api/backup/export", methods=["GET"])
def api_backup_export():
    if not _is_admin():
        return jsonify({"ok": False, "error": "Hanya Admin yang dapat mengunduh backup."}), 403

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for fname in _BACKUP_ROOT_FILES:
            fpath = os.path.join(DATA_DIR, fname)
            if os.path.isfile(fpath):
                zf.write(fpath, arcname=fname)

        ud_root = os.path.join(DATA_DIR, "user_data")
        if os.path.isdir(ud_root):
            for root, dirs, files in os.walk(ud_root):
                dirs[:] = [d for d in dirs if d != "screenshots"]
                for fn in files:
                    if fn.startswith("."):
                        continue
                    full = os.path.join(root, fn)
                    rel = os.path.relpath(full, DATA_DIR).replace("\\", "/")
                    zf.write(full, arcname=rel)

    buf.seek(0)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    return send_file(
        buf,
        mimetype="application/zip",
        as_attachment=True,
        download_name=f"backup_otomasi_gform_{ts}.zip",
    )


@app.route("/api/backup/import", methods=["POST"])
def api_backup_import():
    if not _is_admin():
        return jsonify({"ok": False, "error": "Hanya Admin yang dapat merestore backup."}), 403
    f = request.files.get("file")
    if not f or not f.filename or not f.filename.lower().endswith(".zip"):
        return jsonify({"ok": False, "error": "Pilih file backup berformat .zip."}), 400

    try:
        zf = zipfile.ZipFile(f.stream)
    except Exception as e:
        return jsonify({"ok": False, "error": f"File ZIP rusak atau tidak valid: {e}"}), 400

    restored = 0
    total_bytes = 0
    max_restore_bytes = 200 * 1024 * 1024  # 200 MB anti-ZIP-bomb guard
    base_real = os.path.realpath(DATA_DIR)
    with zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            if info.file_size < 0 or (total_bytes + info.file_size) > max_restore_bytes:
                return jsonify({"ok": False, "error": "Ukuran isi backup ZIP melebihi batas aman (maks 200 MB)."}), 400
            arc = info.filename.replace("\\", "/").lstrip("/")
            if not arc or ".." in arc.split("/"):
                continue
            if not (arc in _BACKUP_ROOT_FILES or arc.startswith("user_data/")):
                continue
            dest = os.path.realpath(os.path.join(DATA_DIR, *arc.split("/")))
            if not (dest == base_real or dest.startswith(base_real + os.sep)):
                continue
            total_bytes += info.file_size
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with zf.open(info, "r") as src_fp, open(dest, "wb") as dst_fp:
                shutil.copyfileobj(src_fp, dst_fp)
            restored += 1

    if restored == 0:
        return jsonify({"ok": False, "error": "Tidak ada file data valid di dalam ZIP backup."}), 400

    return jsonify({
        "ok": True,
        "restored_files": restored,
        "users_count": len(load_users(USERS_FILE)),
        "message": f"Restore berhasil ({restored} file dipulihkan). Daftar user & data sudah diperbarui.",
    })


if __name__ == "__main__":
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "5000"))
    # threaded=True: mendukung multi-user paralel dengan BrowserContext & UserRuntime terisolasi per akun.
    app.run(host=host, port=port, debug=False, use_reloader=False, threaded=True)