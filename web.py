# ============================================================
# MATARI STORE - web.py (نسخة كاملة نهائية)
# ============================================================
import os, sqlite3, secrets, re, imaplib, email, random, threading, time
from datetime import datetime
from functools import wraps
from urllib.parse import urlencode
from markupsafe import Markup
from flask import (Flask, request, redirect, url_for, session, flash,
                   g, abort, get_flashed_messages, jsonify, Response)
from werkzeug.security import generate_password_hash, check_password_hash

# ---------- المسارات والإعدادات (مرتبطة بمجلد الملف، آمنة على Render) ----------
import logging
from logging.handlers import RotatingFileHandler
from werkzeug.exceptions import HTTPException

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
# على Render ممكن تحط قاعدة البيانات على Disk دائم عبر MATARI_DB_PATH (مثال: /var/data/matari.db)
DB_PATH = os.environ.get("MATARI_DB_PATH") or os.path.join(BASE_DIR, "matari.db")
# المنفذ: Render يحدد PORT تلقائياً، وكود التشغيل المحلي يستخدم 5000
PORT = int(os.environ.get("PORT", 5000))
# كلمة سر الأدمن الافتراضية - يفضل تغييرها من متغيرات البيئة
ADMIN_DEFAULT_PASSWORD = os.environ.get("MATARI_ADMIN_PASSWORD", "733723953")

# ---------- نظام التسجيل (Logging): يطبع في stdout (يظهر في Logs على Render) ويكتب app.log ----------
LOG_PATH = os.path.join(BASE_DIR, "app.log")
log = logging.getLogger("matari")
log.setLevel(logging.INFO)
if not log.handlers:
    _fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
    _sh = logging.StreamHandler()
    _sh.setFormatter(_fmt)
    log.addHandler(_sh)
    try:
        _fh = RotatingFileHandler(LOG_PATH, maxBytes=2_000_000, backupCount=3, encoding="utf-8")
        _fh.setFormatter(_fmt)
        log.addHandler(_fh)
    except Exception:
        pass  # لو الملف غير قابل للكتابة نكتفي بـ stdout

def _load_secret():
    """مفتاح الجلسات: من متغير البيئة MATARI_SECRET (الموصى به).
    تم حذف المفتاح الثابت القديم لأنه كان ظاهراً في الكود (ثغرة أمنية)."""
    env_secret = os.environ.get("MATARI_SECRET")
    if env_secret:
        return env_secret
    key_file = os.path.join(BASE_DIR, ".secret_key")
    try:
        if os.path.exists(key_file):
            with open(key_file, "r", encoding="utf-8") as f:
                return f.read().strip()
        k = secrets.token_hex(32)
        with open(key_file, "w", encoding="utf-8") as f:
            f.write(k)
        return k
    except Exception as e:
        log.warning("تعذر حفظ مفتاح الجلسات: %s", e)
        return secrets.token_hex(32)

SECRET = _load_secret()

app = Flask(__name__, static_folder=os.path.join(BASE_DIR, "static"), static_url_path="/static")
app.secret_key = SECRET
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["PERMANENT_SESSION_LIFETIME"] = 2592000  # 30 days


# ============================================================
# الإصلاح الذكي للأخطاء: يصنف الخطأ، يصلحه إذا يقدر، يعيد الطلب تلقائياً إذا أمكن،
# ويسجل كل شي في سجل الأخطاء (/admin/errors) حتى تشوف وش صار.
# ============================================================
_ERR_RETRY_FLAG = "_smart_retry"
_ERR_MESSAGES = {
    "schema": "كانت قاعدة البيانات تحتاج تحديث، وتم تحديثها تلقائياً.",
    "locked": "قاعدة البيانات مشغولة لحظياً. حاول بعد ثوانٍ.",
    "corrupt": "صار خلل في قاعدة البيانات، وأخذنا نسخة احتياطية. الأدمن راح يراجع.",
    "path": "مجلد قاعدة البيانات كان مفقود، وتم إنشاؤه.",
    "other": "حدث خطأ مؤقت. حاول مرة أخرى بعد قليل.",
}


def _classify_db_error(e):
    msg = str(e).lower()
    if any(x in msg for x in ("no such table", "no such column", "has no column named", "no such index")):
        return "schema", "إصلاح المخطط وإعادة الطلب"
    if "database is locked" in msg or "database table is locked" in msg:
        return "locked", "الداتابيز مشغولة، إعادة المحاولة لاحقاً"
    if any(x in msg for x in ("malformed", "file is not a database", "disk i/o error", "database disk image")):
        return "corrupt", "نسخة احتياطية تلقائية + مراجعة"
    if "unable to open database" in msg:
        return "path", "إنشاء مجلد الداتابيز"
    return "other", "تسجيل للمراجعة"


def _log_error_row(e, kind, action, note, fixed):
    for attempt in (1, 2):
        try:
            con = sqlite3.connect(DB_PATH, timeout=10)
            con.execute("INSERT INTO error_log(method, path, endpoint, error_type, message, action, fixed) "
                        "VALUES(?,?,?,?,?,?,?)",
                        (request.method, request.path[:300], (request.endpoint or "")[:120], kind,
                         str(e)[:500], (action + (" | " + note if note else ""))[:500], 1 if fixed else 0))
            con.commit()
            con.close()
            return
        except sqlite3.Error:
            if attempt == 1:
                try:
                    self_heal_schema()
                except Exception:
                    pass
    log.warning("[SMART] تعذر تسجيل الخطأ في error_log")


@app.errorhandler(Exception)
def _handle_unexpected_error(e):
    from flask import make_response
    if isinstance(e, HTTPException):
        return e  # 404 و 403 ... تبقى كما هي
    kind, action = _classify_db_error(e)
    log.exception("[SMART] خطأ من نوع %s: %s", kind, e)
    fixed, note = False, ""
    try:
        if kind == "schema":
            rep = self_heal_schema()
            fixed = len(rep["actions"]) > 0
            note = "خطوات الإصلاح: %d" % len(rep["actions"])
        elif kind == "path":
            os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)
            fixed = True
        elif kind == "corrupt":
            healthy = False
            try:
                _qc = sqlite3.connect(DB_PATH, timeout=10)
                healthy = _qc.execute("PRAGMA quick_check").fetchone()[0] == "ok"
                _qc.close()
            except Exception as ce:
                note = "تعذر فحص الداتابيز: %s" % str(ce)[:150]
            if healthy:
                kind = "locked"  # الداتابيز سليمة، الخطأ عابر وما نقول تالفة
                action = "الداتابيز سليمة (quick_check ok)، خطأ عابر"
                fixed = True
            else:
                _backup_db_file("corrupt")
                note = note or "فشل الفحص، نسخة احتياطية أُخذت"
    except Exception as fix_err:
        log.warning("[SMART] فشل الإصلاح: %s", fix_err)
        note = "فشل الإصلاح: %s" % str(fix_err)[:200]
    _log_error_row(e, kind, action, note, fixed)

    # إعادة الطلب تلقائياً: للطلبات GET فقط، ومرة وحدة بس (ما نسوي حلقة)
    if (fixed and request.method == "GET" and request.endpoint in app.view_functions
            and not request.args.get(_ERR_RETRY_FLAG)):
        try:
            return make_response(app.view_functions[request.endpoint](**(request.view_args or {})))
        except Exception as retry_err:
            log.warning("[SMART] فشلت إعادة الطلب: %s", retry_err)

    retry = request.full_path or "/"
    title = "تم الإصلاح" if fixed else "حدث خطأ"
    detail = ""
    try:
        _adm = db().execute("SELECT is_admin FROM users WHERE user_id=?", (session.get("user_id"),)).fetchone()
        if _adm and _adm["is_admin"]:
            detail = ("<pre dir='ltr' style='text-align:left;white-space:pre-wrap;background:#15152a;padding:12px;"
                      "border-radius:10px;font-size:12px;color:#fca5a5'>" + esc(kind) + ": " +
                      esc(type(e).__name__ + " - " + str(e)[:400]) + "</pre>")
    except Exception:
        pass
    html_out = ("<div dir='rtl' style='font-family:Cairo,sans-serif;padding:40px 16px;text-align:center;"
                "color:#e8e8f5;background:#0b0b1a;min-height:70vh'>"
                "<h2>" + title + "</h2><p>" + esc(_ERR_MESSAGES.get(kind, _ERR_MESSAGES["other"])) + "</p>" + detail +
                "<p><a href='" + esc(retry) + "' style='color:#818cf8;font-weight:800'>حاول مرة أخرى</a>"
                " &nbsp; <a href='/' style='color:#818cf8'>الرجوع للرئيسية</a></p></div>")
    return html_out, 500


def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH, timeout=30)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
        try:
            g.db.execute("PRAGMA journal_mode = WAL")
        except sqlite3.OperationalError as e:
            log.warning("WAL غير متاح: %s", e)
    return g.db

@app.teardown_appcontext
def close_db(exc=None):
    d = g.pop("db", None)
    if d: d.close()


# ============================================================
# SVG ICONS
# ============================================================
ICONS = {
    "home": '<path d="M3 9l9-7 9 7v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><polyline points="9 22 9 12 15 12 15 22"/>',
    "cart": '<circle cx="9" cy="21" r="1"/><circle cx="20" cy="21" r="1"/><path d="M1 1h4l2.68 13.39a2 2 0 0 0 2 1.61h9.72a2 2 0 0 0 2-1.61L23 6H6"/>',
    "user": '<path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/>',
    "users": '<path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M23 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/>',
    "phone": '<rect x="5" y="2" width="14" height="20" rx="2" ry="2"/><line x1="12" y1="18" x2="12.01" y2="18"/>',
    "check": '<path d="M20 6L9 17l-5-5"/>',
    "x": '<circle cx="12" cy="12" r="10"/><line x1="15" y1="9" x2="9" y2="15"/><line x1="9" y1="9" x2="15" y2="15"/>',
    "warning": '<path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/>',
    "refresh": '<polyline points="23 4 23 10 17 10"/><polyline points="1 20 1 14 7 14"/><path d="M3.51 9a9 9 0 0 1 14.85-3.36L23 10M1 14l4.64 4.36A9 9 0 0 0 20.49 15"/>',
    "key": '<path d="M21 2l-2 2m-7.61 7.61a5.5 5.5 0 1 1-7.778 7.778 5.5 5.5 0 0 1 7.777-7.777zm0 0L15.5 7.5m0 0l3 3L22 7l-3-3m-3.5 3.5L19 4"/>',
    "gift": '<polyline points="20 12 20 22 4 22 4 12"/><rect x="2" y="7" width="20" height="5"/><line x1="12" y1="22" x2="12" y2="7"/><path d="M12 7H7.5a2.5 2.5 0 0 1 0-5C11 2 12 7 12 7z"/><path d="M12 7h4.5a2.5 2.5 0 0 0 0-5C13 2 12 7 12 7z"/>',
    "ticket": '<path d="M2 9a3 3 0 0 1 0 6v2a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-2a3 3 0 0 1 0-6V7a2 2 0 0 0-2-2H4a2 2 0 0 0-2 2z"/>',
    "arrow-left": '<line x1="19" y1="12" x2="5" y2="12"/><polyline points="12 19 5 12 12 5"/>',
    "arrow-right": '<line x1="5" y1="12" x2="19" y2="12"/><polyline points="12 5 19 12 12 19"/>',
    "lock": '<rect x="3" y="11" width="18" height="11" rx="2" ry="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/>',
    "star": '<polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2"/>',
    "chart": '<line x1="18" y1="20" x2="18" y2="10"/><line x1="12" y1="20" x2="12" y2="4"/><line x1="6" y1="20" x2="6" y2="14"/>',
    "settings": '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1 0 2.83 2 2 0 0 1-2.83 0l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-2 2 2 2 0 0 1-2-2v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83 0 2 2 0 0 1 0-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1-2-2 2 2 0 0 1 2-2h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 0-2.83 2 2 0 0 1 2.83 0l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 2-2 2 2 0 0 1 2 2v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 0 2 2 0 0 1 0 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 2 2 2 2 0 0 1-2 2h-.09a1.65 1.65 0 0 0-1.51 1z"/>',
    "send": '<line x1="22" y1="2" x2="11" y2="13"/><polygon points="22 2 15 22 11 13 2 9 22 2"/>',
    "telegram": '<path d="M22 2L11 13"/><path d="M22 2l-7 20-4-9-9-4 20-7z"/>',
    "whatsapp": '<path d="M21 11.5a8.38 8.38 0 0 1-.9 3.8 8.5 8.5 0 0 1-7.6 4.7 8.38 8.38 0 0 1-3.8-.9L3 21l1.9-5.7a8.38 8.38 0 0 1-.9-3.8 8.5 8.5 0 0 1 4.7-7.6 8.38 8.38 0 0 1 3.8-.9h.5a8.48 8.48 0 0 1 8 8v.5z"/>',
    "copy": '<rect x="9" y="9" width="13" height="13" rx="2" ry="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>',
    "upload": '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="17 8 12 3 7 8"/><line x1="12" y1="3" x2="12" y2="15"/>',
    "check-circle": '<path d="M22 11.08V12a10 10 0 1 1-5.93-9.14"/><polyline points="22 4 12 14.01 9 11.01"/>',
    "download": '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/>',
    "list": '<line x1="8" y1="6" x2="21" y2="6"/><line x1="8" y1="12" x2="21" y2="12"/><line x1="8" y1="18" x2="21" y2="18"/>',
    "trash": '<polyline points="3 6 5 6 21 6"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/>',
    "edit": '<path d="M11 4H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7"/><path d="M18.5 2.5a2.121 2.121 0 0 1 3 3L12 15l-4 1 1-4 9.5-9.5z"/>',
    "eye": '<path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/>',
    "wallet": '<path d="M21 12V7H5a2 2 0 0 1 0-4h14v4"/><path d="M3 5v14a2 2 0 0 0 2 2h16v-5"/><path d="M18 12a2 2 0 0 0 0 4h4v-4z"/>',
    "credit-card": '<rect x="1" y="4" width="22" height="16" rx="2" ry="2"/><line x1="1" y1="10" x2="23" y2="10"/>',
    "shield": '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/>',
    "logout": '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><polyline points="16 17 21 12 16 7"/><line x1="21" y1="12" x2="9" y2="12"/>',
    "sun": '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2"/>',
    "dollar": '<line x1="12" y1="1" x2="12" y2="23"/><path d="M17 5H9.5a3.5 3.5 0 0 0 0 7h5a3.5 3.5 0 0 1 0 7H6"/>',
    "globe": '<circle cx="12" cy="12" r="10"/><line x1="2" y1="12" x2="22" y2="12"/><path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"/>',
    "clock": '<circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/>',
    "message": '<path d="M21 11.5a8.38 8.38 0 0 1-.9 3.8 8.5 8.5 0 0 1-7.6 4.7 8.38 8.38 0 0 1-3.8-.9L3 21l1.9-5.7a8.38 8.38 0 0 1-.9-3.8 8.5 8.5 0 0 1 4.7-7.6 8.38 8.38 0 0 1 3.8-.9h.5a8.48 8.48 0 0 1 8 8v.5z"/>',
    "search": '<circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/>',
    "file": '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/>',
}



def detect_country(phone):
    """يحدد الدولة من رقم الهاتف (بناءً على رمز الدولة)"""
    if not phone:
        return None
    # نزيل + والمسافات والشرطات
    clean = str(phone).replace("+", "").replace(" ", "").replace("-", "")
    if not clean or not clean.isdigit():
        return None
    
    # نبحث في buy_prices عن الدولة التي يطابق رمزها بداية الرقم
    prices = db().execute("SELECT country, code FROM buy_prices WHERE code IS NOT NULL AND code != ''").fetchall()
    # نرتب حسب طول الرمز (الأطول أولاً لتفادي 1 (أمريكا) بدل 1xx)
    sorted_prices = sorted(prices, key=lambda x: len(str(x["code"])), reverse=True)
    
    for p in sorted_prices:
        code = str(p["code"])
        if code and clean.startswith(code):
            return p["country"]
    
    return None


def ico(name, size=18):
    body = ICONS.get(name, "")
    if not body:
        return ""
    return ('<svg width="' + str(size) + '" height="' + str(size) + '" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="display:inline-block;vertical-align:middle;flex-shrink:0">' + body + '</svg>')

def _gen_captcha_code():
    import random
    return "".join(random.choices("0123456789", k=4))


SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  user_id INTEGER PRIMARY KEY AUTOINCREMENT,
  username TEXT UNIQUE NOT NULL,
  email TEXT UNIQUE NOT NULL,
  password_hash TEXT NOT NULL,
  recovery_key TEXT UNIQUE,
  custom_id TEXT UNIQUE,
  balance REAL DEFAULT 0.0,
  is_admin INTEGER DEFAULT 0,
  is_banned INTEGER DEFAULT 0,
  referred_by INTEGER,
  referral_earnings REAL DEFAULT 0.0,
  captcha_passed INTEGER DEFAULT 0,
  last_bonus TEXT,
  total_spent REAL DEFAULT 0,
  bad_coupons INTEGER DEFAULT 0,
  created_at TEXT DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS numbers(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  platform TEXT NOT NULL,
  country TEXT NOT NULL,
  phone TEXT NOT NULL,
  price REAL NOT NULL,
  status TEXT DEFAULT 'available',
  buyer_id INTEGER,
  sold_at TEXT,
  last_code TEXT,
  paid_price REAL,
  session_string TEXT,
  created_at TEXT DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS deposits(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL,
  method TEXT NOT NULL,
  amount_usd REAL NOT NULL,
  status TEXT DEFAULT 'pending',
  trans_id TEXT,
  created_at TEXT DEFAULT (datetime('now')),
  processed_at TEXT
);
CREATE TABLE IF NOT EXISTS vouchers(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  code TEXT UNIQUE NOT NULL,
  amount REAL NOT NULL,
  is_used INTEGER DEFAULT 0,
  used_by INTEGER,
  created_at TEXT DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS coupons(
  code TEXT PRIMARY KEY,
  percent REAL NOT NULL,
  max_uses INTEGER DEFAULT 1,
  used_count INTEGER DEFAULT 0,
  expires_at TEXT
);
CREATE TABLE IF NOT EXISTS coupon_uses(
  code TEXT, user_id INTEGER, used_at TEXT,
  PRIMARY KEY(code, user_id)
);
CREATE TABLE IF NOT EXISTS tickets(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL,
  subject TEXT NOT NULL,
  message TEXT,
  status TEXT DEFAULT 'open',
  created_at TEXT DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS ticket_messages(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ticket_id INTEGER NOT NULL,
  sender TEXT NOT NULL,
  text TEXT NOT NULL,
  is_read INTEGER DEFAULT 0,
  created_at TEXT DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS audit_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER,
  action TEXT NOT NULL,
  details TEXT,
  created_at TEXT DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS transfers(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  from_id INTEGER, to_id INTEGER, amount REAL, fee REAL,
  created_at TEXT DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS preorders(
  user_id INTEGER, country TEXT, created_at TEXT,
  PRIMARY KEY(user_id, country)
);
CREATE TABLE IF NOT EXISTS ratings(
  number_id INTEGER PRIMARY KEY,
  user_id INTEGER, stars INTEGER, created_at TEXT
);
CREATE TABLE IF NOT EXISTS temp_sessions(
  phone TEXT PRIMARY KEY,
  session_str TEXT,
  code_hash TEXT,
  created_at TEXT DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS announcements(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  text TEXT NOT NULL,
  level TEXT DEFAULT 'info',
  is_active INTEGER DEFAULT 1,
  text_color TEXT DEFAULT '#e8e8f5',
  font_size TEXT DEFAULT '15px',
  icon TEXT DEFAULT 'bell',
  btn_text TEXT DEFAULT '',
  btn_url TEXT DEFAULT '',
  created_at TEXT DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS site_icons(
  name TEXT PRIMARY KEY,
  filename TEXT NOT NULL,
  uploaded_at TEXT DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS pending_balance(
  user_id INTEGER, amount REAL, number_id INTEGER, created_at TEXT
);
CREATE TABLE IF NOT EXISTS buy_prices(
  country TEXT PRIMARY KEY,
  code TEXT DEFAULT '',
  price REAL NOT NULL,
  flag TEXT DEFAULT '',
  created_at TEXT DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_nums_status ON numbers(status);
CREATE INDEX IF NOT EXISTS idx_nums_platform ON numbers(platform);
CREATE INDEX IF NOT EXISTS idx_nums_buyer ON numbers(buyer_id);
CREATE INDEX IF NOT EXISTS idx_dep_user ON deposits(user_id);
CREATE INDEX IF NOT EXISTS idx_dep_status ON deposits(status);
CREATE TABLE IF NOT EXISTS error_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  created_at TEXT DEFAULT (datetime('now')),
  method TEXT,
  path TEXT,
  endpoint TEXT,
  error_type TEXT,
  message TEXT,
  action TEXT,
  fixed INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS stamps(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT UNIQUE NOT NULL,
  color TEXT DEFAULT '#f59e0b',
  shape TEXT DEFAULT 'seal',
  svg TEXT,
  created_at TEXT DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS number_stamps(
  number_id INTEGER NOT NULL,
  stamp_id INTEGER NOT NULL,
  PRIMARY KEY(number_id, stamp_id)
);
CREATE TABLE IF NOT EXISTS static_pages_overrides(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  route TEXT UNIQUE NOT NULL,
  custom_html TEXT,
  is_active INTEGER DEFAULT 1,
  updated_by INTEGER,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS dashboard_blocks(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  block_type TEXT NOT NULL DEFAULT 'text',
  reference_id INTEGER,
  content TEXT,
  column_pos TEXT DEFAULT 'full',
  sort_order INTEGER DEFAULT 0,
  is_active INTEGER DEFAULT 1,
  created_at TEXT DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS custom_pages(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  slug TEXT UNIQUE NOT NULL,
  title TEXT NOT NULL,
  content_html TEXT NOT NULL,
  meta_description TEXT,
  is_active INTEGER DEFAULT 1,
  created_by INTEGER,
  created_at TEXT DEFAULT (datetime('now')),
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS custom_links(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  title TEXT NOT NULL,
  url TEXT NOT NULL,
  icon_name TEXT DEFAULT 'link',
  color TEXT DEFAULT '#6366f1',
  position TEXT DEFAULT 'dashboard',
  target_users TEXT DEFAULT 'all',
  is_active INTEGER DEFAULT 1,
  sort_order INTEGER DEFAULT 0,
  created_at TEXT DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS dev_history(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  version TEXT UNIQUE NOT NULL,
  title TEXT NOT NULL,
  description TEXT,
  change_type TEXT DEFAULT 'update',
  files_changed TEXT,
  db_changes TEXT,
  backup_path TEXT,
  created_by INTEGER,
  created_at TEXT DEFAULT (datetime('now'))
);
"""

DEFAULT_SETTINGS = {
    "SITE_NAME": "MATARI STORE", "SUPPORT_USER": "@MO_5_H",
    "SITE_URL": "", "GOOGLE_CLIENT_ID": "", "GOOGLE_CLIENT_SECRET": "", "TG_LOGIN_BOT_TOKEN": "", "TG_LOGIN_BOT_USERNAME": "",
    "PROFILE_ID": "", "PROFILE_NAME": "MATARI STORE", "PROFILE_BIO": "مرحباً بك في متجري، يمكنك التحويل على الآيدي أدناه.",
    "MIN_DEPOSIT_USD": "0.10", "REFERRAL_REWARD": "0.001", "CURRENCY": "USD",
    "EMAIL_ADDRESS": "", "EMAIL_PASSWORD": "",
    "IMAP_HOST": "imap.gmail.com", "IMAP_FOLDERS": "INBOX",
    "TG_API_ID": "22651991", "TG_API_HASH": "ecad214ecff6a5cd90fc141d4e32f597",
    "BINANCE_API_KEY": "OwzBspNyOTGHJDyc4dWs4IOUsWeI2545xRVbP6zlwREaFeyBiKGwrfcribztTvg2",
    "BINANCE_API_SECRET": "myHSYz8sN0ptu0w7OGiuSo7LIT93OJNGQJClK1TySLFRU6wZNA8FOJNGj52HPAxT",
    "BINANCE_PAY_ID": "914222418",
    "JEEB_ACCOUNT": "1596606", "JEEB_RATE_YE": "540", "JEEB_RATE_SA": "3.75",
    "ONECASH_ACCOUNT": "148175861", "ONECASH_RATE_YE": "540", "ONECASH_RATE_SA": "3.75",
    "TRANSFER_FEE": "0.05",
    "DAILY_BONUS": "0.01",
    "REFERRAL_ENABLED": "1",
    "DAILY_BONUS_ENABLED": "1",
    "BACKUP_BOT_TOKEN": "7331163937:AAFwmM45N8hAhFOPnM26QXAWaK-SCqvPgqc",
    "BACKUP_CHAT_ID": "7325566792",
}

# الدول الافتراضية لأسعار الشراء (تُزرع تلقائياً لو الجدول فاضي)
DEFAULT_BUY_PRICES = [
    # (country, code, price, flag)
    ("اليمن", "967", 0.50, "🇾🇪"),
    ("السعودية", "966", 0.50, "🇸🇦"),
    ("مصر", "20", 0.30, "🇪🇬"),
    ("أمريكا", "1", 0.50, "🇺🇸"),
    ("الإمارات", "971", 0.50, "🇦🇪"),
    ("العراق", "964", 0.50, "🇮🇶"),
    ("الأردن", "962", 0.50, "🇯🇴"),
    ("سوريا", "963", 0.40, "🇸🇾"),
    ("لبنان", "961", 0.50, "🇱🇧"),
    ("المغرب", "212", 0.50, "🇲🇦"),
    ("الجزائر", "213", 0.50, "🇩🇿"),
    ("تونس", "216", 0.50, "🇹🇳"),
    ("ليبيا", "218", 0.50, "🇱🇾"),
    ("السودان", "249", 0.45, "🇸🇩"),
    ("عُمان", "968", 0.50, "🇴🇲"),
    ("الكويت", "965", 0.50, "🇰🇼"),
    ("قطر", "974", 0.50, "🇶🇦"),
    ("البحرين", "973", 0.50, "🇧🇭"),
    ("فلسطين", "970", 0.50, "🇵🇸"),
    ("تركيا", "90", 0.50, "🇹🇷"),
    ("بريطانيا", "44", 0.50, "🇬🇧"),
    ("ألمانيا", "49", 0.50, "🇩🇪"),
    ("فرنسا", "33", 0.50, "🇫🇷"),
    ("إسبانيا", "34", 0.50, "🇪🇸"),
    ("إيطاليا", "39", 0.50, "🇮🇹"),
    ("هولندا", "31", 0.50, "🇳🇱"),
    ("بلجيكا", "32", 0.50, "🇧🇪"),
    ("السويد", "46", 0.50, "🇸🇪"),
    ("النرويج", "47", 0.50, "🇳🇴"),
    ("الدنمارك", "45", 0.50, "🇩🇰"),
    ("فنلندا", "358", 0.50, "🇫🇮"),
    ("سويسرا", "41", 0.50, "🇨🇭"),
    ("النمسا", "43", 0.50, "🇦🇹"),
    ("بولندا", "48", 0.50, "🇵🇱"),
    ("أوكرانيا", "380", 0.50, "🇺🇦"),
    ("اليونان", "30", 0.50, "🇬🇷"),
    ("البرتغال", "351", 0.50, "🇵🇹"),
    ("أيرلندا", "353", 0.50, "🇮🇪"),
    ("روسيا", "7", 0.50, "🇷🇺"),
    ("الهند", "91", 0.50, "🇮🇳"),
    ("باكستان", "92", 0.40, "🇵🇰"),
    ("بنغلاديش", "880", 0.40, "🇧🇩"),
    ("إندونيسيا", "62", 0.50, "🇮🇩"),
    ("ماليزيا", "60", 0.50, "🇲🇾"),
    ("الفلبين", "63", 0.50, "🇵🇭"),
    ("الصين", "86", 0.50, "🇨🇳"),
    ("اليابان", "81", 0.50, "🇯🇵"),
    ("كوريا الجنوبية", "82", 0.50, "🇰🇷"),
    ("تايلاند", "66", 0.50, "🇹🇭"),
    ("فيتنام", "84", 0.50, "🇻🇳"),
    ("سنغافورة", "65", 0.50, "🇸🇬"),
    ("أستراليا", "61", 0.50, "🇦🇺"),
    ("كندا", "1", 0.50, "🇨🇦"),
    ("البرازيل", "55", 0.50, "🇧🇷"),
    ("المكسيك", "52", 0.50, "🇲🇽"),
    ("الأرجنتين", "54", 0.50, "🇦🇷"),
    ("جنوب أفريقيا", "27", 0.50, "🇿🇦"),
    ("نيجيريا", "234", 0.50, "🇳🇬"),
    ("كينيا", "254", 0.50, "🇰🇪"),
    ("إثيوبيا", "251", 0.50, "🇪🇹"),
    ("الصومال", "252", 0.40, "🇸🇴"),
    ("جيبوتي", "253", 0.40, "🇩🇯"),
    ("موريتانيا", "222", 0.40, "🇲🇷"),
    ("إيران", "98", 0.50, "🇮🇷"),
    ("أفغانستان", "93", 0.40, "🇦🇫"),
    ("كازاخستان", "7", 0.50, "🇰🇿"),
    ("التشيك", "420", 0.50, "🇨🇿"),
    ("رومانيا", "40", 0.50, "🇷🇴"),
    ("المجر", "36", 0.50, "🇭🇺"),
    ("بلغاريا", "359", 0.50, "🇧🇬"),
    ("صربيا", "381", 0.50, "🇷🇸"),
    ("كرواتيا", "385", 0.50, "🇭🇷"),
    ("نيوزيلندا", "64", 0.50, "🇳🇿"),
    ("تشيلي", "56", 0.50, "🇨🇱"),
    ("كولومبيا", "57", 0.50, "🇨🇴"),
    ("بيرو", "51", 0.50, "🇵🇪"),
    ("فنزويلا", "58", 0.50, "🇻🇪"),
    ("كوبا", "53", 0.50, "🇨🇺"),
    ("غانا", "233", 0.50, "🇬🇭"),
    ("تنزانيا", "255", 0.40, "🇹🇿"),
    ("أوغندا", "256", 0.40, "🇺🇬"),
    ("الكاميرون", "237", 0.50, "🇨🇲"),
    ("ساحل العاج", "225", 0.50, "🇨🇮"),
    ("السنغال", "221", 0.50, "🇸🇳"),
    ("مدغشقر", "261", 0.40, "🇲🇬"),
    ("الكونغو الديمقراطية", "243", 0.45, "🇨🇩"),
    ("جمهورية الكونغو", "242", 0.45, "🇨🇬"),
    ("أنغولا", "244", 0.50, "🇦🇴"),
    ("موزمبيق", "258", 0.40, "🇲🇿"),
    ("زامبيا", "260", 0.45, "🇿🇲"),
    ("زيمبابوي", "263", 0.45, "🇿🇼"),
    ("ملاوي", "265", 0.40, "🇲🇼"),
    ("بوتسوانا", "267", 0.50, "🇧🇼"),
    ("ناميبيا", "264", 0.50, "🇳🇦"),
    ("ليسوتو", "266", 0.45, "🇱🇸"),
    ("إسواتيني", "268", 0.50, "🇸🇿"),
    ("رواندا", "250", 0.45, "🇷🇼"),
    ("بوروندي", "257", 0.40, "🇧🇮"),
    ("جنوب السودان", "211", 0.40, "🇸🇸"),
    ("إريتريا", "291", 0.40, "🇪🇷"),
    ("ليبيريا", "231", 0.45, "🇱🇷"),
    ("سيراليون", "232", 0.45, "🇸🇱"),
    ("غينيا", "224", 0.45, "🇬🇳"),
    ("توغو", "228", 0.45, "🇹🇬"),
    ("بنين", "229", 0.45, "🇧🇯"),
    ("النيجر", "227", 0.40, "🇳🇪"),
    ("بوركينا فاسو", "226", 0.40, "🇧🇫"),
    ("مالي", "223", 0.40, "🇲🇱"),
    ("تشاد", "235", 0.40, "🇹🇩"),
    ("الغابون", "241", 0.50, "🇬🇦"),
    ("غينيا الاستوائية", "240", 0.50, "🇬🇶"),
    ("الرأس الأخضر", "238", 0.50, "🇨🇻"),
    ("غامبيا", "220", 0.40, "🇬🇲"),
    ("غينيا بيساو", "245", 0.40, "🇬🇼"),
    ("موريشيوس", "230", 0.50, "🇲🇺"),
    ("سيشل", "248", 0.50, "🇸🇨"),
    ("ساو تومي وبرينسيبي", "239", 0.50, "🇸🇹"),
    ("أذربيجان", "994", 0.50, "🇦🇿"),
    ("أرمينيا", "374", 0.50, "🇦🇲"),
    ("جورجيا", "995", 0.50, "🇬🇪"),
    ("أوزبكستان", "998", 0.50, "🇺🇿"),
    ("تركمانستان", "993", 0.50, "🇹🇲"),
    ("قيرغيزستان", "996", 0.45, "🇰🇬"),
    ("طاجيكستان", "992", 0.45, "🇹🇯"),
    ("منغوليا", "976", 0.50, "🇲🇳"),
    ("نيبال", "977", 0.40, "🇳🇵"),
    ("سريلانكا", "94", 0.40, "🇱🇰"),
    ("ميانمار", "95", 0.40, "🇲🇲"),
    ("كمبوديا", "855", 0.50, "🇰🇭"),
    ("لاوس", "856", 0.45, "🇱🇦"),
    ("بروناي", "673", 0.50, "🇧🇳"),
    ("تيمور الشرقية", "670", 0.45, "🇹🇱"),
    ("هونغ كونغ", "852", 0.50, "🇭🇰"),
    ("تايوان", "886", 0.50, "🇹🇼"),
    ("المالديف", "960", 0.50, "🇲🇻"),
    ("بوتان", "975", 0.45, "🇧🇹"),
    ("كوريا الشمالية", "850", 0.50, "🇰🇵"),
    ("إسرائيل", "972", 0.50, "🇮🇱"),
    ("أيسلندا", "354", 0.50, "🇮🇸"),
    ("لوكسمبورغ", "352", 0.50, "🇱🇺"),
    ("مالطا", "356", 0.50, "🇲🇹"),
    ("قبرص", "357", 0.50, "🇨🇾"),
    ("ألبانيا", "355", 0.50, "🇦🇱"),
    ("البوسنة والهرسك", "387", 0.50, "🇧🇦"),
    ("مقدونيا الشمالية", "389", 0.50, "🇲🇰"),
    ("الجبل الأسود", "382", 0.50, "🇲🇪"),
    ("سلوفاكيا", "421", 0.50, "🇸🇰"),
    ("سلوفينيا", "386", 0.50, "🇸🇮"),
    ("إستونيا", "372", 0.50, "🇪🇪"),
    ("لاتفيا", "371", 0.50, "🇱🇻"),
    ("ليتوانيا", "370", 0.50, "🇱🇹"),
    ("بيلاروسيا", "375", 0.50, "🇧🇾"),
    ("مولدوفا", "373", 0.50, "🇲🇩"),
    ("موناكو", "377", 0.50, "🇲🇨"),
    ("أندورا", "376", 0.50, "🇦🇩"),
    ("ليختنشتاين", "423", 0.50, "🇱🇮"),
    ("سان مارينو", "378", 0.50, "🇸🇲"),
    ("كوستاريكا", "506", 0.50, "🇨🇷"),
    ("بنما", "507", 0.50, "🇵🇦"),
    ("الإكوادور", "593", 0.50, "🇪🇨"),
    ("بوليفيا", "591", 0.50, "🇧🇴"),
    ("باراغواي", "595", 0.50, "🇵🇾"),
    ("أوروغواي", "598", 0.50, "🇺🇾"),
    ("هندوراس", "504", 0.50, "🇭🇳"),
    ("السلفادور", "503", 0.50, "🇸🇻"),
    ("غواتيمالا", "502", 0.50, "🇬🇹"),
    ("نيكاراغوا", "505", 0.50, "🇳🇮"),
    ("جامايكا", "1876", 0.50, "🇯🇲"),
    ("هايتي", "509", 0.50, "🇭🇹"),
    ("جمهورية الدومينيكان", "1809", 0.50, "🇩🇴"),
    ("ترينيداد وتوباغو", "1868", 0.50, "🇹🇹"),
    ("باربادوس", "1246", 0.50, "🇧🇧"),
    ("جزر البهاما", "1242", 0.50, "🇧🇸"),
    ("بليز", "501", 0.50, "🇧🇿"),
    ("غيانا", "592", 0.50, "🇬🇾"),
    ("سورينام", "597", 0.50, "🇸🇷"),
    ("بورتوريكو", "1787", 0.50, "🇵🇷"),
    ("أنتيغوا وبربودا", "1268", 0.50, "🇦🇬"),
    ("سانت لوسيا", "1758", 0.50, "🇱🇨"),
    ("غرينادا", "1473", 0.50, "🇬🇩"),
    ("سانت كيتس ونيفيس", "1869", 0.50, "🇰🇳"),
    ("سانت فنسنت", "1784", 0.50, "🇻🇨"),
    ("دومينيكا", "1767", 0.50, "🇩🇲"),
    ("فيجي", "679", 0.50, "🇫🇯"),
    ("بابوا غينيا الجديدة", "675", 0.50, "🇵🇬"),
    ("ساموا", "685", 0.50, "🇼🇸"),
    ("تونغا", "676", 0.50, "🇹🇴"),
    ("فانواتو", "678", 0.50, "🇻🇺"),
    ("جزر سليمان", "677", 0.50, "🇸🇧"),
    ("كيريباتي", "686", 0.50, "🇰🇮"),
    ("ناورو", "674", 0.50, "🇳🇷"),
    ("ميكرونيزيا", "691", 0.50, "🇫🇲"),
    ("توفالو", "688", 0.50, "🇹🇻"),
]

def seed_buy_prices():
    """يزرع الدول الافتراضية في جدول buy_prices لو مش موجودة"""
    con = sqlite3.connect(DB_PATH, timeout=30)
    con.row_factory = sqlite3.Row
    try:
        # تأكد من وجود الجدول
        try:
            con.execute("SELECT 1 FROM buy_prices LIMIT 1")
        except sqlite3.OperationalError:
            # الجدول مش موجود، اخرج
            con.close()
            return
        count = con.execute("SELECT COUNT(*) c FROM buy_prices").fetchone()["c"]
        # إضافة أي دولة ناقصة من القائمة الافتراضية (بدون ما تغيّر أسعار الموجود)
        for _c, _code, _p, _f in DEFAULT_BUY_PRICES:
            if not con.execute("SELECT 1 FROM buy_prices WHERE country=?", (_c,)).fetchone():
                con.execute("INSERT INTO buy_prices(country, code, price, flag) VALUES(?,?,?,?)", (_c, _code, _p, _f))
        con.commit()
        if count == 0:
            # الجدول فاضي — نزرع كل الدول الافتراضية
            for country, code, price, flag in DEFAULT_BUY_PRICES:
                con.execute(
                    "INSERT OR IGNORE INTO buy_prices(country, code, price, flag) VALUES(?,?,?,?)",
                    (country, code, price, flag)
                )
            con.commit()
            print(f"[seed] planted {len(DEFAULT_BUY_PRICES)} countries in buy_prices")
        else:
            # الجدول فيه بيانات — نضيف الناقص فقط
            existing = {r["country"] for r in con.execute("SELECT country FROM buy_prices").fetchall()}
            added = 0
            for country, code, price, flag in DEFAULT_BUY_PRICES:
                if country not in existing:
                    con.execute(
                        "INSERT INTO buy_prices(country, code, price, flag) VALUES(?,?,?,?)",
                        (country, code, price, flag)
                    )
                    added += 1
            if added > 0:
                con.commit()
                print(f"[seed] added {added} missing countries to buy_prices")
    except Exception as e:
        print(f"[seed] error: {e}")
    finally:
        con.close()

def init_db():
    con = sqlite3.connect(DB_PATH, timeout=30)
    con.executescript(SCHEMA)
    # ترحيل: عمود is_read في رسائل التذاكر (للقواعد القديمة)
    _tm_cols = [r[1] for r in con.execute("PRAGMA table_info(ticket_messages)")]
    if "is_read" not in _tm_cols:
        con.execute("ALTER TABLE ticket_messages ADD COLUMN is_read INTEGER DEFAULT 0")
    # إضافة أعمدة الإشعارات تلقائياً (لو الجدول موجود من نسخة قديمة)
    try:
        cols = [r[1] for r in con.execute("PRAGMA table_info(announcements)")]
        if "text_color" not in cols:
            con.execute("ALTER TABLE announcements ADD COLUMN text_color TEXT DEFAULT '#e8e8f5'")
        if "font_size" not in cols:
            con.execute("ALTER TABLE announcements ADD COLUMN font_size TEXT DEFAULT '15px'")
        if "icon" not in cols:
            con.execute("ALTER TABLE announcements ADD COLUMN icon TEXT DEFAULT 'bell'")
        con.commit()
        print("[migration] announcements columns ensured")
    except sqlite3.OperationalError:
        pass
    # ترحيلات: أعمدة مستخدمة في الكود ومش موجودة في تعريف الجداول
    for table, col, decl in [("users", "avatar", "TEXT"), ("numbers", "is_premium", "INTEGER DEFAULT 0")]:
        cols = [r[1] for r in con.execute(f"PRAGMA table_info({table})")]
        if col not in cols:
            con.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
    con.execute("CREATE TABLE IF NOT EXISTS pending_sellers (number_id INTEGER, user_id INTEGER, created_at TEXT)")
    # Migration: أضف عمود code لو مش موجود (للقواعد القديمة)
    try:
        con.execute("ALTER TABLE buy_prices ADD COLUMN code TEXT DEFAULT ''")
        print("[migration] added code column to buy_prices")
    except sqlite3.OperationalError:
        pass  # موجود مسبقاً

    for k, v in DEFAULT_SETTINGS.items():
        con.execute("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)", (k, v))
    # إنشاء الأدمن الافتراضي لو مش موجود (باسورد 733723953)
    if not con.execute("SELECT 1 FROM users WHERE is_admin=1 LIMIT 1").fetchone():
        con.execute(
            "INSERT INTO users(username,email,password_hash,recovery_key,is_admin,captcha_passed) VALUES(?,?,?,?,1,1)",
            ("admin", "admin@matari.local", generate_password_hash(ADMIN_DEFAULT_PASSWORD),
             "AT-" + secrets.token_hex(6).upper()))
    con.commit(); con.close()

# ============================================================
# SETTINGS
# ============================================================
def get_setting(k, d=None):
    r = db().execute("SELECT value FROM settings WHERE key=?", (k,)).fetchone()
    return r["value"] if r else d

def set_setting(k, v):
    db().execute("INSERT INTO settings(key,value) VALUES(?,?) "
                 "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (k, str(v)))
    db().commit()

def get_fee():
    """ترجع رسوم التحويل الحالية من الداتابيز (بتقراها كل مرة)"""
    try:
        return max(0.0, float(get_setting("TRANSFER_FEE", "0.05")))
    except (ValueError, TypeError):
        return 0.05

def all_settings():
    return {r["key"]: r["value"] for r in db().execute("SELECT key,value FROM settings")}

def audit(action, details=""):
    db().execute("INSERT INTO audit_log(user_id,action,details) VALUES(?,?,?)",
                 (session.get("user_id"), action, details[:500]))
    db().commit()

# ============================================================
# USERS
# ============================================================
def current_user():
    uid = session.get("user_id")
    if not uid: return None
    return db().execute("SELECT * FROM users WHERE user_id=?", (uid,)).fetchone()

def get_user(uid):
    return db().execute("SELECT * FROM users WHERE user_id=?", (uid,)).fetchone()

def get_user_by_ident(ident):
    return db().execute("SELECT * FROM users WHERE email=? OR username=?",
                        (ident.lower(), ident)).fetchone()

def create_user(username, email, password, referred_by=None):
    try:
        rk = "AT-" + secrets.token_hex(6).upper()
        custom_id = _generate_custom_id()
        cur = db().execute(
            "INSERT INTO users(username,email,password_hash,recovery_key,referred_by,custom_id) VALUES(?,?,?,?,?,?)",
            (username, email.lower(), generate_password_hash(password), rk, referred_by, custom_id))
        db().commit()
        return cur.lastrowid, rk, custom_id
    except sqlite3.IntegrityError:
        return None, None, None

def verify_password(user_row, password):
    return check_password_hash(user_row["password_hash"], password)



def _generate_custom_id():
    """يولّد آيدي عشوائي من 8 أرقام (لا يتكرر)"""
    import random
    for _ in range(100):
        new_id = str(random.randint(10000000, 99999999))
        existing = db().execute("SELECT 1 FROM users WHERE custom_id=?", (new_id,)).fetchone()
        if not existing:
            return new_id
    # في حالة فشل 100 مرة (احتمال ضئيل جداً)
    return str(random.randint(10000000, 99999999))


def is_banned(u): return bool(u and u["is_banned"])
def is_admin(u):  return bool(u and u["is_admin"])

# ============================================================
# DECORATORS
# ============================================================
def login_required(f):
    @wraps(f)
    def w(*a, **kw):
        if not session.get("user_id"):
            return redirect(url_for("login", next=request.path))
        u = current_user()
        # إصلاح: جلسة معلّقة (المستخدم محذوف من DB أو الجلسة قديمة)
        if not u:
            session.clear()
            flash("انتهت جلستك. سجّل الدخول من جديد.", "error")
            return redirect(url_for("login", next=request.path))
        if is_banned(u):
            session.clear(); flash("حسابك محظور.", "error")
            return redirect(url_for("login"))
        return f(*a, **kw)
    return w

def admin_required(f):
    @wraps(f)
    def w(*a, **kw):
        u = current_user()
        if not u or not u["is_admin"]:
            flash("غير مصرح بالدخول. سجل دخول بحساب الأدمن.", "error")
            return redirect(url_for("login", next=request.path))
        return f(*a, **kw)
    return w

def captcha_required(f):
    @wraps(f)
    def w(*a, **kw):
        if get_setting("CAPTCHA_ENABLED", "1") != "1":
            return f(*a, **kw)
        u = current_user()
        if not u: return f(*a, **kw)
        try:
            if u["captcha_passed"]: return f(*a, **kw)
        except (KeyError, IndexError):
            return f(*a, **kw)
        return redirect(url_for("captcha_verify", next=request.path))
    return w

# ============================================================
# HELPERS: Numbers / Buy / Coupons / VIP
# ============================================================
def list_available_numbers(platform=None, country=None, q=None,
                           sort="new", limit=20, offset=0):
    where, params = ["status='available'"], []
    if platform: 
        # إصلاح جذري: مطابقة ذكية لأي شكل للمنصة (whatsapp / WhatsApp / Telegram)
        p_low = str(platform).lower()
        if p_low in ('whatsapp', 'wa'):
            where.append("LOWER(platform) LIKE '%whatsapp%'")
        elif p_low in ('telegram', 'tg', 'telegram (session)'):
            where.append("LOWER(platform) LIKE '%telegram%'")
        else:
            where.append("LOWER(platform)=?")
            params.append(p_low)
    if country:  where.append("country=?");  params.append(country)
    if q:        where.append("(phone LIKE ? OR country LIKE ?)"); params += [f"%{q}%", f"%{q}%"]
    order_map = {
        "new": "country ASC, id DESC",
        "old": "country ASC, id ASC",
        "cheap": "country ASC, price ASC",
        "expensive": "country ASC, price DESC",
        "country": "country ASC, id DESC",
    }
    order = order_map.get(sort, "country ASC, id DESC")
    return db().execute(
        f"SELECT * FROM numbers WHERE {' AND '.join(where)} ORDER BY {order} LIMIT ? OFFSET ?",
        params + [limit, offset]).fetchall()

def count_available_numbers(platform=None, country=None, q=None):
    where, params = ["status='available'"], []
    if platform:
        p_low = str(platform).lower()
        if p_low in ('whatsapp', 'wa'):
            where.append("LOWER(platform) LIKE '%whatsapp%'")
        elif p_low in ('telegram', 'tg', 'telegram (session)'):
            where.append("LOWER(platform) LIKE '%telegram%'")
        else:
            where.append("LOWER(platform)=?")
            params.append(p_low)
    if country:  where.append("country=?");  params.append(country)
    if q:        where.append("(phone LIKE ? OR country LIKE ?)"); params += [f"%{q}%", f"%{q}%"]
    return db().execute(
        f"SELECT COUNT(*) c FROM numbers WHERE {' AND '.join(where)}", params
    ).fetchone()["c"]

def buy_number(user_id, number_id):
    con = db()
    try:
        con.execute("BEGIN")
        n = con.execute("SELECT * FROM numbers WHERE id=?", (number_id,)).fetchone()
        if not n: con.execute("ROLLBACK"); return False, "الرقم غير موجود."
        if n["status"] != "available":
            con.execute("ROLLBACK"); return False, "الرقم غير متاح."
        u = con.execute("SELECT balance FROM users WHERE user_id=?", (user_id,)).fetchone()
        if not u or u["balance"] < n["price"]:
            con.execute("ROLLBACK"); return False, "رصيدك غير كافٍ."
        upd = con.execute(
            "UPDATE users SET balance=balance-? WHERE user_id=? AND balance>=?",
            (n["price"], user_id, n["price"])).rowcount
        if upd != 1: con.execute("ROLLBACK"); return False, "فشل الخصم."
        con.execute(
            "UPDATE numbers SET status='sold',buyer_id=?,sold_at=datetime('now') WHERE id=?",
            (user_id, number_id))
        con.commit()
        audit("buy_number", f"nid={number_id} price={n['price']}")
        return True, "تم الشراء."
    except Exception:
        try: con.execute("ROLLBACK")
        except: pass
        return False, "خطأ."

def redeem_voucher(user_id, code):
    con = db()
    try:
        con.execute("BEGIN")
        v = con.execute("SELECT * FROM vouchers WHERE code=? AND is_used=0", (code,)).fetchone()
        if not v: con.execute("ROLLBACK"); return False, "الكود غير صالح."
        con.execute("UPDATE users SET balance=balance+? WHERE user_id=?", (v["amount"], user_id))
        con.execute("UPDATE vouchers SET is_used=1, used_by=? WHERE id=?", (user_id, v["id"]))
        con.commit()
        audit("redeem_voucher", f"code={code} amt={v['amount']}")
        return True, f"تم شحن ${v['amount']:.2f}."
    except Exception:
        try: con.execute("ROLLBACK")
        except: pass
        return False, "خطأ."

def approve_deposit(deposit_id, admin_id=None):
    con = db()
    try:
        con.execute("BEGIN")
        d = con.execute("SELECT * FROM deposits WHERE id=?", (deposit_id,)).fetchone()
        if not d: con.execute("ROLLBACK"); return False, "غير موجود."
        if d["status"] != "pending": con.execute("ROLLBACK"); return False, "ليست معلقة."
        con.execute("UPDATE users SET balance=balance+? WHERE user_id=?",
                    (d["amount_usd"], d["user_id"]))
        con.execute("UPDATE deposits SET status='approved',processed_at=datetime('now') WHERE id=?",
                    (deposit_id,))
        con.commit()
        make_safe_backup() # نسخ احتياطي عند الموافقة على الشحن
        audit("approve_deposit", f"did={deposit_id} amt={d['amount_usd']}")
        return True, "تمت الموافقة."
    except Exception:
        try: con.execute("ROLLBACK")
        except: pass
        return False, "خطأ."

def reject_deposit(deposit_id, admin_id=None):
    try:
        db().execute("UPDATE deposits SET status='rejected',processed_at=datetime('now') "
                     "WHERE id=? AND status='pending'", (deposit_id,))
        db().commit()
        audit("reject_deposit", f"did={deposit_id}")
        return True, "تم الرفض."
    except Exception:
        return False, "خطأ."

def stats():
    return {
        "users":   db().execute("SELECT COUNT(*) c FROM users").fetchone()["c"],
        "numbers": db().execute("SELECT COUNT(*) c FROM numbers").fetchone()["c"],
        "sold":    db().execute("SELECT COUNT(*) c FROM numbers WHERE status='sold'").fetchone()["c"],
        "pending": db().execute("SELECT COUNT(*) c FROM deposits WHERE status='pending'").fetchone()["c"],
        "tickets": db().execute("SELECT COUNT(*) c FROM tickets WHERE status='open'").fetchone()["c"],
        "revenue": db().execute("SELECT COALESCE(SUM(COALESCE(paid_price, price)),0) s FROM numbers WHERE status='sold'").fetchone()["s"],
    }

# ============================================================
# VIP / Coupons / Referral
# ============================================================
def _get_vip_info(spent):
    tiers_raw = get_setting("VIP_TIERS", "5:3,20:5,50:10")
    tiers = []
    for part in tiers_raw.split(","):
        try:
            need, disc = part.strip().split(":")
            tiers.append((float(need), float(disc)))
        except: continue
    pct, level = 0.0, 0
    for i, (need, disc) in enumerate(sorted(tiers), 1):
        if spent >= need: pct, level = disc, i
    return pct, level

def _calc_price(uid, base, coupon_pct=0.0):
    u = get_user(uid)
    spent = 0
    if u:
        try: spent = u["total_spent"] or 0
        except: spent = 0
    vip_pct, _ = _get_vip_info(spent)
    total = min(vip_pct + coupon_pct, 90)
    return round(max(base * (1 - total/100), 0.001), 4), vip_pct

def _coupon_check(code, uid):
    c = db().execute("SELECT * FROM coupons WHERE code=?", (code,)).fetchone()
    if not c: return None, "كوبون غير صحيح"
    if c["expires_at"] and c["expires_at"] < datetime.now().strftime("%Y-%m-%d %H:%M:%S"):
        return None, "انتهت صلاحية الكوبون"
    if c["max_uses"] and c["used_count"] >= c["max_uses"]:
        return None, "استُنفد الكوبون"
    used = db().execute("SELECT 1 FROM coupon_uses WHERE code=? AND user_id=?", (code, uid)).fetchone()
    if used: return None, "استخدمت هذا الكوبون سابقاً"
    return float(c["percent"]), None

def _consume_coupon(code, uid):
    pct, err = _coupon_check(code, uid)
    if pct is None: return None
    try:
        db().execute("UPDATE coupons SET used_count=used_count+1 WHERE code=?", (code,))
        db().execute("INSERT INTO coupon_uses(code,user_id,used_at) VALUES(?,?,?)",
                     (code, uid, datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
        db().commit()
        return pct
    except Exception:
        return None

def _release_coupon(code, uid):
    try:
        db().execute("UPDATE coupons SET used_count=MAX(used_count-1,0) WHERE code=?", (code,))
        db().execute("DELETE FROM coupon_uses WHERE code=? AND user_id=?", (code, uid))
        db().commit()
    except: pass

def _credit_referral(uid):
    u = get_user(uid)
    if not u or not u["referred_by"]: return
    existing = db().execute(
        "SELECT 1 FROM audit_log WHERE user_id=? AND action='referral_credited' LIMIT 1",
        (uid,)).fetchone()
    if existing: return
    reward = float(get_setting("REFERRAL_REWARD", "0.001"))
    try:
        db().execute("BEGIN")
        db().execute("UPDATE users SET balance=balance+?, referral_earnings=referral_earnings+? "
                     "WHERE user_id=?", (reward, reward, u["referred_by"]))
        db().execute("INSERT INTO audit_log(user_id,action,details) VALUES(?,?,?)",
                     (uid, "referral_credited", f"referrer={u['referred_by']}"))
        db().commit()
    except Exception:
        try: db().execute("ROLLBACK")
        except: pass



def esc(s):
    """تنقية النص من أكواد HTML الخطرة"""
    if s is None:
        return ""
    import html
    return html.escape(str(s))

def _site_icon_url(name):
    """يرجع رابط الأيقونة المرفوعة إن كانت محفوظة والملف موجود فعلاً، وإلا None."""
    try:
        row = db().execute("SELECT filename FROM site_icons WHERE name=?", (name,)).fetchone()
    except Exception:
        return None
    if not row or not row["filename"]:
        return None
    if not os.path.exists(os.path.join(BASE_DIR, "static", "icons", row["filename"])):
        return None
    return "/static/icons/" + row["filename"]
def site_icon(name, size=28, fallback=""):
    """يرجع <img> للأيقونة المرفوعة إن وجدت، أو fallback (SVG) إن لم توجد.
    يدعم: PNG, JPG, SVG, WEBP, GIF (متحرك), MP4, WEBM"""
    # الأيقونات الافتراضية المدمجة في الكود
    DEFAULT_ICONS = {
        "whatsapp": '<svg width="{size}" height="{size}" viewBox="0 0 24 24" fill="#25D366"><path d="M17.472 14.382c-.297-.149-1.758-.867-2.03-.967-.273-.099-.471-.148-.67.15-.197.297-.767.966-.94 1.164-.173.199-.347.223-.644.075-.297-.15-1.255-.463-2.39-1.475-.883-.788-1.48-1.761-1.653-2.059-.173-.297-.018-.458.13-.606.134-.133.298-.347.446-.52.149-.174.198-.298.298-.497.099-.198.05-.371-.025-.52-.075-.149-.669-1.612-.916-2.207-.242-.579-.487-.5-.669-.51-.173-.008-.371-.01-.57-.01-.198 0-.52.074-.792.372-.272.297-1.04 1.016-1.04 2.479 0 1.462 1.065 2.875 1.213 3.074.149.198 2.096 3.2 5.077 4.487.709.306 1.262.489 1.694.625.712.227 1.36.195 1.871.118.571-.085 1.758-.719 2.006-1.413.248-.694.248-1.289.173-1.413-.074-.124-.272-.198-.57-.347m-5.421 7.403h-.004a9.87 9.87 0 01-5.031-1.378l-.361-.214-3.741.982.998-3.648-.235-.374a9.86 9.86 0 01-1.51-5.26c.001-5.45 4.436-9.884 9.888-9.884 2.64 0 5.122 1.03 6.988 2.898a9.825 9.825 0 012.893 6.994c-.003 5.45-4.437 9.884-9.885 9.884m8.413-18.297A11.815 11.815 0 0012.05 0C5.495 0 .16 5.335.157 11.892c0 2.096.547 4.142 1.588 5.945L.057 24l6.305-1.654a11.882 11.882 0 005.683 1.448h.005c6.554 0 11.89-5.335 11.893-11.893a11.821 11.821 0 00-3.48-8.413z"/></svg>',
        "telegram": '<svg width="{size}" height="{size}" viewBox="0 0 24 24" fill="#0088cc"><path d="M12 0C5.373 0 0 5.373 0 12s5.373 12 12 12 12-5.373 12-12S18.627 0 12 0zm5.562 8.161c-.18 1.897-.962 6.502-1.359 8.627-.168.9-.5 1.201-.82 1.23-.697.064-1.226-.461-1.901-.903-1.056-.692-1.653-1.123-2.678-1.798-1.185-.781-.417-1.21.258-1.911.177-.184 3.247-2.977 3.307-3.23.007-.032.014-.15-.056-.212s-.174-.041-.249-.024c-.106.024-1.793 1.14-5.061 3.345-.48.33-.913.49-1.302.48-.428-.008-1.252-.241-1.865-.44-.752-.245-1.349-.374-1.297-.789.027-.216.325-.437.893-.663 3.498-1.524 5.83-2.529 6.998-3.014 3.332-1.386 4.025-1.627 4.476-1.635.099-.002.321.023.465.14a.506.506 0 01.171.325c.016.093.036.306.02.472z"/></svg>',
        "whatsapp_btn": '<svg width="{size}" height="{size}" viewBox="0 0 24 24" fill="#25D366"><path d="M17.472 14.382c-.297-.149-1.758-.867-2.03-.967-.273-.099-.471-.148-.67.15-.197.297-.767.966-.94 1.164-.173.199-.347.223-.644.075-.297-.15-1.255-.463-2.39-1.475-.883-.788-1.48-1.761-1.653-2.059-.173-.297-.018-.458.13-.606.134-.133.298-.347.446-.52.149-.174.198-.298.298-.497.099-.198.05-.371-.025-.52-.075-.149-.669-1.612-.916-2.207-.242-.579-.487-.5-.669-.51-.173-.008-.371-.01-.57-.01-.198 0-.52.074-.792.372-.272.297-1.04 1.016-1.04 2.479 0 1.462 1.065 2.875 1.213 3.074.149.198 2.096 3.2 5.077 4.487.709.306 1.262.489 1.694.625.712.227 1.36.195 1.871.118.571-.085 1.758-.719 2.006-1.413.248-.694.248-1.289.173-1.413-.074-.124-.272-.198-.57-.347m-5.421 7.403h-.004a9.87 9.87 0 01-5.031-1.378l-.361-.214-3.741.982.998-3.648-.235-.374a9.86 9.86 0 01-1.51-5.26c.001-5.45 4.436-9.884 9.888-9.884 2.64 0 5.122 1.03 6.988 2.898a9.825 9.825 0 012.893 6.994c-.003 5.45-4.437 9.884-9.885 9.884m8.413-18.297A11.815 11.815 0 0012.05 0C5.495 0 .16 5.335.157 11.892c0 2.096.547 4.142 1.588 5.945L.057 24l6.305-1.654a11.882 11.882 0 005.683 1.448h.005c6.554 0 11.89-5.335 11.893-11.893a11.821 11.821 0 00-3.48-8.413z"/></svg>',
        "telegram_btn": '<svg width="{size}" height="{size}" viewBox="0 0 24 24" fill="#0088cc"><path d="M12 0C5.373 0 0 5.373 0 12s5.373 12 12 12 12-5.373 12-12S18.627 0 12 0zm5.562 8.161c-.18 1.897-.962 6.502-1.359 8.627-.168.9-.5 1.201-.82 1.23-.697.064-1.226-.461-1.901-.903-1.056-.692-1.653-1.123-2.678-1.798-1.185-.781-.417-1.21.258-1.911.177-.184 3.247-2.977 3.307-3.23.007-.032.014-.15-.056-.212s-.174-.041-.249-.024c-.106.024-1.793 1.14-5.061 3.345-.48.33-.913.49-1.302.48-.428-.008-1.252-.241-1.865-.44-.752-.245-1.349-.374-1.297-.789.027-.216.325-.437.893-.663 3.498-1.524 5.83-2.529 6.998-3.014 3.332-1.386 4.025-1.627 4.476-1.635.099-.002.321.023.465.14a.506.506 0 01.171.325c.016.093.036.306.02.472z"/></svg>',
    }
    
    row = db().execute("SELECT filename FROM site_icons WHERE name=?", (name,)).fetchone()
    if row and row["filename"] and os.path.exists(os.path.join(BASE_DIR, "static", "icons", row["filename"])):
        fn = row["filename"]
        ext = fn.rsplit(".", 1)[-1].lower() if "." in fn else ""
        # فيديو → نعرضه بـ <video>
        if ext in ("mp4", "webm", "m4v", "mov"):
            return (f'<video autoplay loop muted playsinline '
                    f'style="width:{size}px;height:{size}px;object-fit:contain;'
                    f'display:inline-block;vertical-align:middle;flex-shrink:0">'
                    f'<source src="/static/icons/{fn}" type="video/{ext}">'
                    f'</video>')
        # صورة أو GIF → نعرضها بـ <img>
        return (f'<img src="/static/icons/{fn}" '
                f'style="width:{size}px;height:{size}px;object-fit:contain;'
                f'display:inline-block;vertical-align:middle;flex-shrink:0" alt="{name}">')
    
    # لو مفيش حاجة في الداتابيز، نرجع الأيقونة الافتراضية المدمجة أو الـ fallback
    if name in DEFAULT_ICONS:
        return DEFAULT_ICONS[name].replace("{size}", str(size))
    
    return fallback

def save_site_icon(name, file_storage):
    """يحفظ ملف الصورة في static/icons ويسجله في قاعدة البيانات."""
    import os as _os
    from werkzeug.utils import secure_filename
    name = (name or "").strip().lower()
    if not name or not file_storage or not file_storage.filename:
        return False, "اسم الأيقونة أو الملف مفقود"
    ext = _os.path.splitext(file_storage.filename)[1].lower()
    # كل الصيغ المدعومة
    if ext not in (".png", ".jpg", ".jpeg", ".svg", ".webp", ".gif", ".webm", ".mp4", ".m4v", ".mov", ".avi", ".mkv"):
        return False, "صيغة غير مدعومة (صور أو فيديو)"
    safe_name = secure_filename(name) or name
    filename = f"{safe_name}{ext}"
    target = _os.path.join(BASE_DIR, "static", "icons", filename)
    try:
        _os.makedirs(_os.path.dirname(target), exist_ok=True)
        file_storage.save(target)
        
        # لو الملف فيديو → نحوله لـ MP4 متوافق مع كل المتصفحات
        if ext in (".webm", ".mp4", ".m4v", ".mov", ".avi", ".mkv", ".3gp"):
            converted_path, conv_err = convert_video_for_web(target)
            if conv_err is None and os.path.exists(converted_path):
                print(f"[ICON] تم تحويل الفيديو: {converted_path}")
                filename = os.path.basename(converted_path)
            else:
                print(f"[ICON] فشل التحويل: {conv_err}")
        
        db().execute("INSERT INTO site_icons(name, filename) VALUES(?, ?) "
                     "ON CONFLICT(name) DO UPDATE SET filename=excluded.filename, uploaded_at=datetime('now')",
                     (name, filename))
        db().commit()
        return True, f"تم رفع {filename}"
    except Exception as e:
        return False, f"خطأ: {e}"

def convert_video_for_web(file_path):
    """يحول أي فيديو لصيغة MP4 (H.264) متوافقة مع كل المتصفحات"""
    import subprocess, os, shutil
    if not os.path.exists(file_path):
        return file_path, "الملف غير موجود"
    ext = os.path.splitext(file_path)[1].lower()
    if ext not in (".mp4", ".mov", ".avi", ".mkv", ".webm", ".m4v", ".3gp"):
        return file_path, "ليس فيديو"
    out_path = os.path.splitext(file_path)[0] + "_web.mp4"
    try:
        cmd = [
            "ffmpeg", "-i", file_path,
            "-c:v", "libx264", "-preset", "fast", "-crf", "23",
            "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k",
            "-movflags", "+faststart",
            "-y", out_path
        ]
        result = subprocess.run(cmd, capture_output=True, timeout=120)
        if result.returncode == 0 and os.path.exists(out_path):
            # استبدل الملف الأصلي بالجديد
            if os.path.basename(file_path) != os.path.basename(out_path):
                os.remove(file_path)
                final_path = file_path.replace(ext, ".mp4")
                shutil.move(out_path, final_path)
                return final_path, None
            return out_path, None
        else:
            return file_path, "فشل التحويل: " + result.stderr.decode()[:200]
    except Exception as e:
        return file_path, str(e)

def delete_site_icon(name):
    import os as _os
    row = db().execute("SELECT filename FROM site_icons WHERE name=?", (name,)).fetchone()
    if row and row["filename"]:
        try:
            _os.remove(_os.path.join(BASE_DIR, "static", "icons", row["filename"]))
        except Exception:
            pass
    db().execute("DELETE FROM site_icons WHERE name=?", (name,))
    db().commit()
    return True

# ============================================================
# OTP FETCH (IMAP)
# ============================================================
def _extract_otp(text):
    if not text: return None
    for pat in [r"(?<!\d)(\d{3})[-\s]?(\d{3})(?!\d)", r"(?<!\d)(\d{4,8})(?!\d)"]:
        m = re.search(pat, text)
        if m:
            code = "".join(m.groups())
            if 4 <= len(code) <= 8: return code
    return None




def _tg_request_code(phone):
    try:
        from telethon.sync import TelegramClient
        from telethon.sessions import StringSession
    except ImportError:
        return None, None, "telethon غير مثبتة"
    import asyncio
    api_id = int(get_setting("TG_API_ID", "22651991"))
    api_hash = get_setting("TG_API_HASH", "").strip()
    if not api_hash:
        return None, None, "API Hash غير مهيأ"
    if not re.match(r'^\+[1-9]\d{6,14}$', phone):
        return None, None, "رقم غير صالح"
    async def run():
        client = TelegramClient(StringSession(), api_id, api_hash)
        await client.connect()
        try:
            sent = await client.send_code_request(phone)
            return client.session.save(), sent.phone_code_hash, None
        finally:
            await client.disconnect()
    try:
        return asyncio.run(asyncio.wait_for(run(), 60))
    except Exception as e:
        return None, None, "خطأ: " + str(e)[:100]

def _tg_verify_code(phone, code, session_str, code_hash):
    try:
        from telethon.sync import TelegramClient
        from telethon.sessions import StringSession
    except ImportError:
        return None, "error", "telethon غير مثبتة"
    import asyncio
    api_id = int(get_setting("TG_API_ID", "22651991"))
    api_hash = get_setting("TG_API_HASH", "").strip()
    async def run():
        client = TelegramClient(StringSession(session_str), api_id, api_hash)
        await client.connect()
        try:
            try:
                await client.sign_in(phone=phone, code=code, phone_code_hash=code_hash)
            except Exception as e:
                if type(e).__name__ == "SessionPasswordNeededError":
                    return None, "2fa", None
                raise
            if not await client.is_user_authorized():
                return None, "error", "لم يكتمل"
            return client.session.save(), "ok", None
        finally:
            await client.disconnect()
    try:
        return asyncio.run(asyncio.wait_for(run(), 60))
    except Exception as e:
        return None, "error", "خطأ: " + str(e)[:100]

def _tg_verify_password(session_str, password):
    try:
        from telethon.sync import TelegramClient
        from telethon.sessions import StringSession
    except ImportError:
        return None, "telethon غير مثبتة"
    import asyncio
    api_id = int(get_setting("TG_API_ID", "22651991"))
    api_hash = get_setting("TG_API_HASH", "").strip()
    async def run():
        client = TelegramClient(StringSession(session_str), api_id, api_hash)
        await client.connect()
        try:
            await client.sign_in(password=password)
            if not await client.is_user_authorized():
                return None, "لم يكتمل"
            return client.session.save(), None
        finally:
            await client.disconnect()
    try:
        return asyncio.run(asyncio.wait_for(run(), 60))
    except Exception as e:
        return None, "خطأ: " + str(e)[:100]


def binance_auto_verify(order_id, expected_amount):
    import hmac, hashlib, time, requests
    from urllib.parse import urlencode
    api_key = get_setting("BINANCE_API_KEY", "")
    api_secret = get_setting("BINANCE_API_SECRET", "")
    if not api_key or not api_secret:
        return False, "مفاتيح Binance غير مهيأة في الإعدادات."
    
    params = {"timestamp": int(time.time() * 1000), "recvWindow": 5000, "limit": 100}
    qs = urlencode(params)
    sig = hmac.new(api_secret.encode(), qs.encode(), hashlib.sha256).hexdigest()
    url = "https://api.binance.com/sapi/v1/pay/transactions?" + qs + "&signature=" + sig
    headers = {"X-MBX-APIKEY": api_key}
    
    try:
        res = requests.get(url, headers=headers, timeout=20).json()
        if not res.get("success"):
            return False, "خطأ في الاتصال بـ Binance: " + str(res.get("message", ""))
        
        for tx in res.get("data", []):
            if str(tx.get("orderId", "")) == str(order_id):
                amount = float(tx.get("amount", 0))
                if amount >= float(expected_amount):
                    return True, "تم التحقق بنجاح!"
                else:
                    return False, f"المبلغ المرسل ({amount}$) أقل من المطلوب ({expected_amount}$)."
        return False, "لم يتم العثور على Order ID. تأكد من نسخه بشكل صحيح."
    except Exception as e:
        return False, "خطأ تقني: " + str(e)[:80]


def _tg_fetch_code(session_str, since_ts=0, phone=None):
    """يقرأ آخر كود من رسائل تيليجرام (مثل البوت الأصلي - بدون طلب كود جديد)"""
    if not session_str:
        return None, "لا جلسة."
    try:
        from telethon.sync import TelegramClient
        from telethon.sessions import StringSession
        api_id = int(get_setting("TG_API_ID", "22651991"))
        api_hash = get_setting("TG_API_HASH", "").strip()
        if not api_hash:
            return None, "API Hash غير مهيأ."
        
        import asyncio
        import re as _re
        
        async def run():
            client = TelegramClient(StringSession(session_str), api_id, api_hash)
            await client.connect()
            try:
                if not await client.is_user_authorized():
                    return None, "الجلسة غير مفعلة"
                
                # نقرأ آخر 10 رسائل من 777000
                async for msg in client.iter_messages(777000, limit=10):
                    if msg.text:
                        # نبحث عن أي كود 5-6 أرقام
                        m = _re.search(r"\b(\d{5,6})\b", msg.text)
                        if m:
                            code = m.group(1)
                            # نتجاهل الرسائل القديمة (قبل وقت الشراء)
                            if since_ts > 0:
                                try:
                                    msg_ts = msg.date.timestamp()
                                    if msg_ts < since_ts - 60:
                                        continue
                                except Exception:
                                    pass
                            return code, None
                
                return None, "لا يوجد كود جديد في الرسائل الأخيرة."
            finally:
                await client.disconnect()
        return asyncio.run(asyncio.wait_for(run(), 30))
    except ImportError:
        return None, "مكتبة telethon غير مثبتة."
    except Exception as e:
        return None, "خطأ: " + str(e)[:100]

def fetch_otp_telethon(session_string):
    if not session_string: return None, "لا جلسة."
    try:
        from telethon.sync import TelegramClient
        from telethon.sessions import StringSession
        api_id = int(get_setting("TG_API_ID", "22651991"))
        api_hash = get_setting("TG_API_HASH", "").strip()
        if not api_hash: return None, "API Hash غير مهيأ."
        with TelegramClient(StringSession(session_string), api_id, api_hash) as client:
            for msg in client.iter_messages(777000, limit=10):
                if msg.text:
                    code = _extract_otp(msg.text)
                    if code: return code, None
        return None, "لا كود."
    except ImportError:
        return None, "telethon غير مثبتة."
    except Exception as e:
        return None, f"خطأ: {e}"



# ============================================================
# CSS
# ============================================================
CSS = """

/* ==== حركات الأيقونات ==== */
@keyframes bell-ring {
    0%, 100% { transform: rotate(0); }
    10%, 30%, 50%, 70%, 90% { transform: rotate(-8deg); }
    20%, 40%, 60%, 80% { transform: rotate(8deg); }
}
@keyframes cart-pulse {
    0% { transform: scale(1); }
    50% { transform: scale(1.15); }
    100% { transform: scale(1); }
}
@keyframes clock-tick-live {
    from { transform: rotate(0deg); }
    to { transform: rotate(360deg); }
}
@keyframes search-shake {
    0%, 100% { transform: translateX(0); }
    25% { transform: translateX(-3px); }
    75% { transform: translateX(3px); }
}
@keyframes refresh-spin {
    from { transform: rotate(0deg); }
    to { transform: rotate(360deg); }
}

/* تطبيق الحركات على الأيقونات المهمة */
.admin-tile:hover .admin-tile-icon svg,
.admin-stat:hover svg {
    animation: cart-pulse 1s ease-in-out infinite;
}
.live-timer svg, .clock-hand {
    animation: clock-tick-live 2s linear infinite;
}
.search-bar:focus-within svg {
    animation: search-shake 0.4s ease-in-out infinite;
    color: var(--primary2);
}
.bottom-nav a.active svg {
    animation: cart-pulse 2s ease-in-out infinite;
}
#otpBtn:hover #otpBtnIcon svg {
    animation: refresh-spin 1s linear infinite;
}
#copyBtn:hover svg,
.btn:hover svg {
    animation: cart-pulse 0.6s ease-in-out;
}

@keyframes chSpin{to{transform:rotate(360deg)}}.chRingSpin{animation:chSpin 4s linear infinite}@media(prefers-reduced-motion:reduce){.chRingSpin{animation:none}}
/* ==== إخفاء خلفية GIF السوداء تلقائياً (تحتاج خلفية غامقة) ==== */
img[src$=".gif"], img[src$=".GIF"] {
    mix-blend-mode: screen !important;
    filter: contrast(1.15) brightness(1.1);
}
/* قاعدة مخصصة لصور الأفاتار GIF */
img[src*="/avatars/"][src$=".gif"],
img[src*="/avatars/"][src$=".GIF"] {
    mix-blend-mode: screen !important;
    filter: contrast(1.15) brightness(1.1);
    background: transparent !important;
}
/* قاعدة قوية للوجو في الـ Navbar */
.nav img[src$=".gif"], .nav img[src$=".GIF"],
.brand img[src$=".gif"], .brand img[src$=".GIF"] {
    mix-blend-mode: screen !important;
    filter: contrast(1.2) brightness(1.1) !important;
    background: transparent !important;
    border: none !important;
    box-shadow: none !important;
    border-radius: 0 !important;
}
/* قاعدة قوية للوجو في الكارت */
.login-logo img[src$=".gif"], .login-logo img[src$=".GIF"],
.register-logo img[src$=".gif"], .register-logo img[src$=".GIF"] {
    mix-blend-mode: screen !important;
    filter: contrast(1.2) brightness(1.1) !important;
}
/* ما نطبقهاش على صور البروفايل لو عايزينها تفضل زي ما هي */
.uc-avatar img[src$=".gif"], .uc-avatar img[src$=".GIF"],
.avatar img[src$=".gif"], .avatar img[src$=".GIF"] {
    mix-blend-mode: normal !important;
    filter: none !important;
}
:root{--bg:#0f0f1a;--bg2:#15152a;--card:#1a1a30;--card2:#232340;--border:#2d2d4a;--text:#e8e8f5;--muted:#8888aa;--primary:#6366f1;--primary2:#818cf8;--success:#10b981;--danger:#ef4444;--warn:#f59e0b;--gradient:linear-gradient(135deg,#6366f1,#8b5cf6,#06b6d4);--radius:16px;--shadow:none;--font:'Cairo','Inter',-apple-system,sans-serif}
[data-theme="light"]{--bg:#f8fafc;--bg2:#f1f5f9;--card:#ffffff;--card2:#f8fafc;--border:#e2e8f0;--text:#0f172a;--muted:#64748b;--shadow:0 8px 32px rgba(0,0,0,.08)}
*{margin:0;padding:0;box-sizing:border-box;font-family:var(--font);-webkit-tap-highlight-color:transparent;}
html{scroll-behavior:smooth;-webkit-overflow-scrolling:touch;}
body{overscroll-behavior-y:none;}
/* تسريع الرسوميات لسلاسة 120Hz */
.num-card, .card, .btn, .bottom-nav a, .nav, .admin-tile {
    will-change: transform, opacity;
    transform: translateZ(0);
    -webkit-backface-visibility: hidden;
    backface-visibility: hidden;
}
/* تقليل استهلاك الحركات الخلفية */
@media (prefers-reduced-motion: no-preference) {
    .fade-in, .num-card { animation-duration: 0.3s !important; }
}
body{background:var(--bg);color:var(--text);min-height:100vh;line-height:1.6;transition:background .3s,color .3s;overflow-x:hidden}
a{color:inherit;text-decoration:none}
button{font-family:inherit;cursor:pointer}
svg{display:block}
code{font-family:monospace;background:var(--card2);padding:2px 8px;border-radius:6px;font-size:.9em;color:var(--primary2)}
.nav{position:sticky;top:0;z-index:100;background:rgba(15,15,26,.85);backdrop-filter:blur(20px);border-bottom:1px solid var(--border);display:flex;align-items:center;justify-content:space-between;padding:14px 28px;gap:20px;flex-wrap:wrap}
[data-theme="light"] .nav{background:rgba(248,250,252,.85)}
.brand{display:flex;align-items:center;gap:10px;font-weight:800;font-size:18px}
.brand-text{background:var(--gradient);-webkit-background-clip:text;-webkit-text-fill-color:transparent;background-clip:text}
.nav-links{display:flex;align-items:center;gap:6px;flex-wrap:wrap}
.nav-links a,.nav-links button{color:var(--muted);font-size:14px;font-weight:500;padding:8px 14px;border-radius:10px;border:none;background:transparent;transition:all .2s;display:flex;align-items:center;gap:6px}
.nav-links a:hover,.nav-links button:hover{color:var(--text);background:var(--card)}
.btn-accent{background:var(--gradient)!important;color:#fff!important;padding:8px 18px!important;font-weight:600!important;box-shadow:0 4px 16px rgba(99,102,241,.35)}
.container{max-width:1200px;margin:0 auto;padding:32px 24px;width:100%}
.hero{text-align:center;padding:80px 20px 60px}
.hero h1{font-size:clamp(32px,6vw,58px);font-weight:900;letter-spacing:-1.5px;background:var(--gradient);-webkit-background-clip:text;-webkit-text-fill-color:transparent;background-clip:text;margin-bottom:20px;line-height:1.1}
.hero p{color:var(--muted);font-size:18px;max-width:600px;margin:0 auto 32px;line-height:1.7}
.btn{display:inline-flex;align-items:center;justify-content:center;gap:8px;padding:12px 24px;border-radius:12px;border:none;font-weight:700;font-size:15px;background:var(--gradient);color:#fff;transition:all .2s;cursor:pointer;box-shadow:0 4px 16px rgba(99,102,241,.3)}
.btn:hover{transform:translateY(-2px)}
.btn-sm{padding:8px 16px;font-size:13px}
.btn-ghost{background:var(--card);color:var(--text);border:1px solid var(--border);box-shadow:none}
.card{background:var(--card);border:1px solid var(--border);border-radius:var(--radius);padding:24px;transition:all .3s;box-shadow:none !important;}
.form-card{max-width:440px;margin:60px auto;background:var(--card);border:1px solid var(--border);border-radius:var(--radius);padding:40px;box-shadow:var(--shadow)}
.form-card h2{font-size:26px;margin-bottom:8px;font-weight:900}
.form-card .sub{color:var(--muted);font-size:14px;margin-bottom:28px}
.field{margin-bottom:18px}
.field label{display:block;font-size:13px;font-weight:600;margin-bottom:8px;color:var(--muted)}
.field input,.field select,.field textarea{width:100%;padding:13px 16px;background:var(--bg2);color:var(--text);border:1.5px solid var(--border);border-radius:12px;font-size:14px;font-family:inherit}
.field input:focus,.field select:focus,.field textarea:focus{outline:none;border-color:var(--primary);box-shadow:0 0 0 4px rgba(99,102,241,.15)}
.form-btn{width:100%;padding:14px;border:none;border-radius:12px;font-weight:700;font-size:15px;background:var(--gradient);color:#fff;margin-top:8px;cursor:pointer;box-shadow:0 4px 16px rgba(99,102,241,.3)}
.flash{padding:14px 18px;border-radius:12px;font-size:14px;font-weight:500;margin-bottom:20px}
.flash.success{background:rgba(16,185,129,.12);color:var(--success);border:1px solid rgba(16,185,129,.3)}
.flash.error{background:rgba(239,68,68,.12);color:var(--danger);border:1px solid rgba(239,68,68,.3)}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));gap:20px}
.num-card{background:var(--card);border:1px solid var(--border);border-radius:var(--radius);padding:20px;transition:all .3s;cursor:pointer}
.num-card:hover{border-color:var(--primary);transform:translateY(-3px);box-shadow:var(--shadow)}
.num-head{display:flex;justify-content:space-between;align-items:center;margin-bottom:14px}
@keyframes clock-tick { from { transform: rotate(0deg); } to { transform: rotate(360deg); } }
.clock-hand { transform-origin: 12px 12px; animation: clock-tick 2s linear infinite; }
.badge{padding:5px 12px;border-radius:8px;font-size:11px;font-weight:800;letter-spacing:.5px}
.badge.whatsapp{background:rgba(37,211,102,.15);color:#25d366}
.badge.telegram{background:rgba(6,182,212,.15);color:#06b6d4}
.badge.available{background:rgba(16,185,129,.15);color:var(--success)}
.badge.sold,.badge.rejected,.badge.banned{background:rgba(239,68,68,.15);color:var(--danger)}
.badge.pending{background:rgba(245,158,11,.15);color:var(--warn)}
.badge.approved{background:rgba(16,185,129,.15);color:var(--success)}
.num-country{color:var(--muted);font-size:13px;margin-bottom:8px}
.num-phone{font-family:monospace;font-size:15px;margin-bottom:14px;direction:ltr;text-align:left;color:var(--text)}
.num-price{font-size:26px;font-weight:900;background:var(--gradient);-webkit-background-clip:text;-webkit-text-fill-color:transparent;background-clip:text;direction:ltr;text-align:left}
.section-title{font-size:24px;font-weight:900;margin-bottom:24px}
.section-sub{color:var(--muted);font-size:14px;font-weight:400;margin-right:8px}
.dash-hello{font-size:32px;font-weight:900;margin-bottom:8px}
.dash-balance{font-size:40px;font-weight:900;background:var(--gradient);-webkit-background-clip:text;-webkit-text-fill-color:transparent;background-clip:text;margin-bottom:24px;direction:ltr}
.dash-actions{display:flex;gap:10px;flex-wrap:wrap;margin-bottom:40px}
.table-wrap{background:var(--card);border:1px solid var(--border);border-radius:var(--radius);overflow:auto}
.table{width:100%;border-collapse:collapse}
.table th,.table td{padding:14px 16px;text-align:right;border-bottom:1px solid var(--border);font-size:14px;white-space:nowrap}
.table th{background:var(--card2);color:var(--muted);font-weight:700;font-size:12px;text-transform:uppercase;letter-spacing:.5px}
.table tr:hover td{background:var(--card2)}
.table tr:last-child td{border-bottom:none}
.empty{padding:60px 20px;text-align:center;color:var(--muted);background:var(--card);border:1px dashed var(--border);border-radius:var(--radius)}

@media(max-width:640px){.nav{padding:12px 16px;gap:12px}.nav-links a,.nav-links button{padding:6px 10px;font-size:13px}.container{padding:24px 16px}.hero{padding:60px 16px 40px}.form-card{margin:32px 16px;padding:28px}.dash-hello{font-size:24px}.dash-balance{font-size:32px}}
@keyframes fadeInUp{from{opacity:0;transform:translateY(20px)}to{opacity:1;transform:translateY(0)}}
@keyframes pulse{0%{transform:scale(1)}50%{transform:scale(1.15)}100%{transform:scale(1)}}
.fade-in{animation:fadeInUp .5s ease}
.num-card,.card{}




/* تصميم الفلاتر المنسدلة الحديثة */
.filters-grid {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 10px;
    margin-bottom: 20px;
}
.filter-box {
    position: relative;
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 12px;
    overflow: hidden;
}
.filter-box.full-width {
    grid-column: 1 / -1;
}
.filter-box select {
    width: 100%;
    padding: 14px 40px 14px 16px;
    background: transparent;
    border: none;
    color: var(--text);
    font-family: inherit;
    font-size: 14px;
    font-weight: 600;
    appearance: none;
    -webkit-appearance: none;
    cursor: pointer;
    outline: none;
}
.filter-box select:focus {
    background: rgba(99,102,241,.05);
}
.filter-box::after {
    content: '';
    position: absolute;
    left: 16px;
    top: 50%;
    transform: translateY(-50%);
    width: 10px;
    height: 10px;
    border-right: 2px solid var(--muted);
    border-bottom: 2px solid var(--muted);
    transform: translateY(-70%) rotate(45deg);
    pointer-events: none;
}
.search-bar {
    display: flex; align-items: center; gap: 10px; padding: 0 16px;
    background: var(--card); border: 1px solid var(--border); border-radius: 12px; margin-bottom: 12px;
}
.search-bar input { flex: 1; padding: 14px 0; background: transparent; border: none; color: var(--text); font-family: inherit; font-size: 14px; outline: none; }
.search-bar svg { width: 18px; height: 18px; stroke: var(--muted); fill: none; stroke-width: 2; }
/* مساحة فارغة أسفل الصفحة عشان الشريط ما يغطي المحتوى */
@keyframes spin { from { transform: rotate(0deg); } to { transform: rotate(360deg); } }
@keyframes spin-icon { from { transform: rotate(0deg); } to { transform: rotate(360deg); } }
.spinning { animation: spin-icon 1s linear infinite; display: inline-block !important; }
@keyframes slideDown { from { opacity: 0; transform: translateY(-20px); } to { opacity: 1; transform: translateY(0); } }
@keyframes slideUp { from { opacity: 1; transform: translateY(0); } to { opacity: 0; transform: translateY(-20px); } }
body { padding-bottom: 76px; }

/* قائمة الحساب المنسدلة */
.account-menu {
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    overflow: hidden;
    margin-bottom: 24px;
}
.account-menu a, .account-menu button {
    display: flex;
    align-items: center;
    gap: 12px;
    width: 100%;
    padding: 16px 20px;
    border-bottom: 1px solid var(--border);
    color: var(--text);
    font-weight: 600;
    font-size: 14px;
    background: transparent;
    border-left: none;
    border-right: none;
    border-top: none;
    text-align: right;
    cursor: pointer;
}
.account-menu a:last-child, .account-menu button:last-child { border-bottom: none; }
.account-menu a:active, .account-menu button:active { background: var(--bg2); }
/* تم إزالة الستايل القديم لأيقونات account-menu ليظهر كل SVG بلونه وحجمه */
html, body {
    touch-action: pan-x pan-y;
    -webkit-user-select: none;
    user-select: none;
    -webkit-touch-callout: none;
}
.copyable, code, input, textarea {
    -webkit-user-select: text !important;
    user-select: text !important;
    -webkit-touch-callout: default !important;
}
.copy-btn-inline {
    background: rgba(99,102,241,.15);
    border: 1px solid rgba(99,102,241,.3);
    color: #818cf8;
    padding: 6px 10px;
    border-radius: 8px;
    cursor: pointer;
    display: inline-flex;
    align-items: center;
    gap: 4px;
    font-family: inherit;
    font-size: 12px;
    font-weight: 700;
    transition: all .2s;
    margin-right: 8px;
}
.copy-btn-inline:active { transform: scale(.92); }
.copy-btn-inline svg { width: 14px; height: 14px; stroke: currentColor; fill: none; stroke-width: 2; }


[data-theme="light"] 




body { padding-bottom: 75px; }

.bottom-nav {
    position: fixed;
    bottom: 0; left: 0; right: 0;
    height: 65px;
    background: rgba(15,15,26,.98);
    border-top: 1px solid var(--border);
    display: flex;
    align-items: center;
    justify-content: space-around;
    z-index: 9999;
    padding-bottom: env(safe-area-inset-bottom);
}
[data-theme="light"] .bottom-nav { background: rgba(255,255,255,.98); }

.bottom-nav a {
    flex: 1;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 4px;
    color: var(--muted);
    font-size: 10.5px;
    font-weight: 700;
    text-decoration: none;
    height: 100%;
    padding: 0;
    margin: 0;
    transition: all .2s;
}

/* تأثير التوهج واللون المميز للزر المختار */
.bottom-nav a.active { 
    color: var(--primary2); 
}
.bottom-nav a.active svg {
    filter: drop-shadow(0 0 8px rgba(99,102,241,.6));
    transform: translateY(-2px);
}

.bottom-nav a svg {
    width: 24px;
    height: 24px;
    display: block;
    flex-shrink: 0;
    transition: transform .2s;
}

body { padding-bottom: 75px; }


.app-footer svg {
    width: 16px;
    height: 16px;
    stroke: var(--primary2);
    fill: none;
    stroke-width: 2;
}






/* تصميم الحقوق كبطاقة صغيرة */
.app-footer {
    display: flex;
    justify-content: center;
    padding: 30px 20px 90px 20px;
}
.footer-badge {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    background: var(--card);
    border: 1px solid var(--border);
    padding: 8px 16px;
    border-radius: 30px;
    font-size: 11px;
    font-weight: 700;
    color: var(--muted);
    box-shadow: 0 4px 12px rgba(0,0,0,0.1);
}
.footer-badge svg {
    width: 14px;
    height: 14px;
    stroke: var(--primary2);
    fill: none;
    stroke-width: 2.5;
}
.footer-badge span {
    color: var(--text);
    opacity: 0.8;
}

.btn svg {
    display: inline-block;
    vertical-align: middle;
}
.btn-sm svg {
    width: 16px;
    height: 16px;
}

.num-phone svg {
    color: var(--primary2);
    opacity: 0.8;
    vertical-align: middle;
}

/* ===== Admin Grid ===== */
.admin-stats-row {
    display: grid;
    grid-template-columns: repeat(4, 1fr);
    gap: 10px;
    margin-bottom: 24px;
}
.admin-stat {
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 14px;
    padding: 16px 8px;
    text-align: center;
}
.admin-stat-num {
    font-size: 24px;
    font-weight: 900;
    margin-bottom: 4px;
}
.admin-stat-label {
    font-size: 11px;
    color: var(--muted);
    font-weight: 600;
}
.admin-grid {
    display: grid;
    grid-template-columns: repeat(2, 1fr);
    gap: 12px;
}
.admin-tile {
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 10px;
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 16px;
    padding: 22px 12px;
    text-decoration: none;
    color: var(--text);
    transition: all 0.25s;
}
.admin-tile:active {
    background: var(--bg2);
}
.admin-tile:hover {
    border-color: var(--primary);
}
.admin-tile-icon {
    width: 42px;
    height: 42px;
    display: flex;
    align-items: center;
    justify-content: center;
    background: rgba(99,102,241,.08);
    border-radius: 12px;
}
.admin-tile-icon svg {
    width: 24px;
    height: 24px;
}
.admin-tile-label {
    font-size: 13px;
    font-weight: 700;
    text-align: center;
}


.buy-price-card {
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 12px;
    display: flex;
    align-items: center;
    gap: 10px;
    transition: all 0.2s;
}
.buy-price-card:hover {
    border-color: var(--primary);
    transform: translateY(-1px);
}
.buy-price-flag {
    font-size: 24px;
    flex-shrink: 0;
}
.buy-price-name {
    flex: 1;
    font-weight: 800;
    font-size: 14px;
    color: var(--text);
}
.buy-price-value {
    font-size: 16px;
    font-weight: 900;
    color: var(--success);
    direction: ltr;
    flex-shrink: 0;
}
.buy-price-delete {
    background: var(--danger);
    color: #fff;
    padding: 6px 12px;
    border-radius: 8px;
    border: none;
    font-size: 12px;
    font-weight: 700;
    cursor: pointer;
    flex-shrink: 0;
}

@media(max-width: 400px) {
    .admin-stats-row {
        grid-template-columns: repeat(2, 1fr);
    }
}
"""

JS = """


// إخفاء رسائل التنبيه تلقائياً بعد 5 ثواني
document.addEventListener('DOMContentLoaded', function() {
    setTimeout(function() {
        document.querySelectorAll('.toast-message').forEach(function(el) {
            el.style.animation = 'slideUp 0.4s ease forwards';
            setTimeout(function() { el.style.display = 'none'; }, 400);
        });
    }, 5000);
});

function toggleAdminBtn(e) {
    e.preventDefault();
    var btn = document.getElementById('adminBtn');
    if (!btn) return;
    if (btn.style.display === 'none' || btn.style.display === '') {
        btn.style.display = 'inline-flex';
        btn.style.alignItems = 'center';
    } else {
        btn.style.display = 'none';
    }
}

function toggleTheme(){
    var cur = document.documentElement.getAttribute('data-theme') || 'dark';
    var nxt = cur === 'dark' ? 'light' : 'dark';
    document.documentElement.setAttribute('data-theme', nxt);
    try { localStorage.setItem('theme', nxt); } catch(e) {}
    var icon = document.getElementById('themeIcon');
    if (icon) {
        if (nxt === 'dark') {
            icon.innerHTML = '<path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/>';
        } else {
            icon.innerHTML = '<circle cx="12" cy="12" r="5"/><line x1="12" y1="1" x2="12" y2="3"/><line x1="12" y1="21" x2="12" y2="23"/><line x1="4.22" y1="4.22" x2="5.64" y2="5.64"/><line x1="18.36" y1="18.36" x2="19.78" y2="19.78"/><line x1="1" y1="12" x2="3" y2="12"/><line x1="21" y1="12" x2="23" y2="12"/><line x1="4.22" y1="19.78" x2="5.64" y2="18.36"/><line x1="18.36" y1="5.64" x2="19.78" y2="4.22"/>';
        }
    }
}
var AC = null;
function beep(f,d,v){
    f = f || 650; d = d || 0.04; v = v || 0.03;
    try {
        if (!AC) AC = new (window.AudioContext || window.webkitAudioContext)();
        var o = AC.createOscillator(), g = AC.createGain();
        o.frequency.value = f; o.type = 'sine'; g.gain.value = v;
        o.connect(g); g.connect(AC.destination);
        o.start(); g.gain.exponentialRampToValueAtTime(0.0001, AC.currentTime + d); o.stop(AC.currentTime + d);
    } catch(e) {}
}
document.addEventListener('DOMContentLoaded', function(){
    var cur = document.documentElement.getAttribute('data-theme');
    var icon = document.getElementById('themeIcon');
    if (icon && cur === 'dark') {
        icon.innerHTML = '<path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/>';
    }
    document.querySelectorAll('button,.btn,a').forEach(function(el){
        el.addEventListener('click', function(){ beep(); });
    });
});

function openTimeModal(endTs, leftSec) {
    // إزالة أي مودال قديم
    var oldModal = document.getElementById('timeModal');
    if (oldModal) oldModal.remove();
    
    var days = 0, hours = 0, mins = 0, isExpired = false;
    if (endTs === 0 || leftSec <= 0) {
        isExpired = true;
    } else {
        days = Math.floor(leftSec / 86400);
        hours = Math.floor((leftSec % 86400) / 3600);
        mins = Math.floor((leftSec % 3600) / 60);
    }
    
    var timeDisplay = "";
    if (isExpired) {
        timeDisplay = '<div style="font-size:24px; font-weight:900; color:#ef4444; text-align:center;">انتهت الصلاحية</div><div style="font-size:13px; color:var(--muted); text-align:center; margin-top:8px;">لا يمكنك سحب الكود من هذا الرقم بعد الآن.</div>';
    } else {
        var parts = [];
        if (days > 0) parts.push('<div style="text-align:center;"><div style="font-size:28px; font-weight:900; color:var(--primary2);">' + days + '</div><div style="font-size:11px; color:var(--muted);">يوم</div></div>');
        if (hours > 0) parts.push('<div style="text-align:center;"><div style="font-size:28px; font-weight:900; color:var(--warn);">' + hours + '</div><div style="font-size:11px; color:var(--muted);">ساعة</div></div>');
        parts.push('<div style="text-align:center;"><div style="font-size:28px; font-weight:900; color:var(--success);">' + mins + '</div><div style="font-size:11px; color:var(--muted);">دقيقة</div></div>');
        
        timeDisplay = '<div style="display:flex; justify-content:center; gap:16px; margin-bottom:16px;">' + parts.join('') + '</div>' +
            '<div style="font-size:13px; color:var(--text); text-align:center; line-height:1.7; background:rgba(99,102,241,0.08); border:1px solid rgba(99,102,241,0.2); border-radius:12px; padding:12px;">' +
            'يمكنك سحب الكود من هذا الرقم خلال هذه الفترة.<br>بعد انتهاء الوقت، لن تتمكن من سحب الكود مرة أخرى لأسباب أمنية.' +
            '</div>';
    }
    
    var modalHtml = '<div id="timeModal" style="position:fixed; inset:0; background:rgba(0,0,0,0.75); backdrop-filter:blur(5px); z-index:99999; display:flex; align-items:center; justify-content:center; padding:20px; animation:fadeIn 0.3s ease;">' +
        '<div style="background:linear-gradient(145deg, var(--card), var(--card2)); border:1px solid var(--border); border-radius:24px; max-width:380px; width:100%; padding:24px; text-align:center; position:relative; box-shadow:0 20px 60px rgba(0,0,0,0.6);">' +
        '<button onclick="document.getElementById(&#39;timeModal&#39;).remove()" style="position:absolute; top:12px; left:12px; background:rgba(255,255,255,0.05); border:none; color:var(--muted); width:32px; height:32px; border-radius:50%; cursor:pointer; font-size:18px;">&times;</button>' +
        '<div style="width:80px; height:80px; margin:0 auto 16px; background:rgba(245,158,11,0.15); border-radius:50%; display:flex; align-items:center; justify-content:center; border:2px solid #f59e0b;">' +
        '<svg width="44" height="44" viewBox="0 0 24 24" fill="none" stroke="#f59e0b" stroke-width="2"><circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/></svg>' +
        '</div>' +
        '<h2 style="font-size:20px; font-weight:900; margin-bottom:16px; color:var(--text);">الوقت المتبقي لسحب الكود</h2>' +
        timeDisplay +
        '</div></div>';
    
    var div = document.createElement('div');
    div.innerHTML = modalHtml;
    document.body.appendChild(div.firstChild);
}

// COPY_FINAL_V2
// نسخ يعمل على HTTP وHTTPS وChrome Android وFirefox
function copyFeedback(btn) {
    if (!btn) return;
    if (btn.__copyOrig === undefined) { btn.__copyOrig = btn.innerHTML; }
    if (btn.__copyTimer) { clearTimeout(btn.__copyTimer); }
    btn.innerHTML = '<svg viewBox="0 0 24 24" style="width:14px;height:14px;stroke:#10b981;fill:none;stroke-width:3;vertical-align:middle"><path d="M20 6L9 17l-5-5"/></svg>';
    btn.style.color = '#10b981';
    btn.__copyTimer = setTimeout(function() {
        btn.innerHTML = btn.__copyOrig;
        btn.__copyOrig = undefined;
        btn.style.color = '';
        btn.__copyTimer = null;
    }, 1500);
}
function copyWithExec(txt) {
    var ta = document.createElement('textarea');
    ta.value = txt;
    ta.setAttribute('readonly', '');
    ta.style.position = 'fixed';
    ta.style.top = '0';
    ta.style.left = '0';
    ta.style.width = '1px';
    ta.style.height = '1px';
    ta.style.opacity = '0';
    ta.style.fontSize = '16px';
    document.body.appendChild(ta);
    var ok = false;
    try {
        ta.focus();
        ta.removeAttribute('readonly');
        ta.select();
        ta.setSelectionRange(0, txt.length);
        ok = document.execCommand('copy');
    } catch (e) {
        ok = false;
    }
    document.body.removeChild(ta);
    return ok;
}
function copyText(txt, btn) {
    txt = (txt === undefined || txt === null) ? '' : String(txt);
    if (copyWithExec(txt)) { copyFeedback(btn); return; }
    if (navigator.clipboard && window.isSecureContext) {
        navigator.clipboard.writeText(txt).then(function() {
            copyFeedback(btn);
        }).catch(function() {
            prompt('انسخ النص يدوياً (Ctrl+C):', txt);
        });
        return;
    }
    prompt('انسخ النص يدوياً (Ctrl+C):', txt);
}

function autoFilter(sel) {
    var form = sel.closest('form');
    if (form) form.submit();
}
function mtCooldown(b, t, sec){
    var n = sec;
    b.disabled = true;
    if (t) t.textContent = 'إعادة الطلب بعد ' + n + ' ث';
    var iv = setInterval(function(){
        n--;
        if (t) t.textContent = 'إعادة الطلب بعد ' + n + ' ث';
        if (n <= 0) {
            clearInterval(iv);
            mtCooldown(b, t, 10);
        }
    }, 1000);
}
function fetchOTP(nid){
    var b = document.getElementById('otpBtn');
    var t = document.getElementById('otpBtnText');
    var r = document.getElementById('otpResult');
    var icon = document.getElementById('otpBtnIcon');
    if (!b) return;
    b.disabled = true;
    if (t) t.textContent = 'جاري السحب...';
    if (r) r.innerHTML = '';
    
    // تشغيل حركة الدوران
    if (icon) icon.classList.add('spinning');
    if (icon && icon.querySelector('svg')) {
        icon.querySelector('svg').classList.add('spinning');
    }
    
    fetch('/fetch-otp/' + nid, {method: 'POST'})
        .then(function(x){ return x.json(); })
        .then(function(d){
            b.disabled = false;
            if (t) t.textContent = 'سحب الكود الآن';
            
            // إيقاف حركة الدوران
            if (icon) icon.classList.remove('spinning');
            if (icon && icon.querySelector('svg')) {
                icon.querySelector('svg').classList.remove('spinning');
            }
            
            if (d.ok) {
                if (r) r.innerHTML = '<div style="color:var(--success);font-weight:700">الكود: <code style="font-size:18px">' + d.code + '</code> <button data-code="' + d.code + '" onclick="navigator.clipboard&&navigator.clipboard.writeText(this.dataset.code);this.textContent=&quot;تم النسخ&quot;" style="margin-inline-start:8px;padding:6px 10px;border-radius:10px;border:1px solid rgba(99,102,241,.4);background:rgba(99,102,241,.15);color:var(--primary2);font-weight:800;cursor:pointer">نسخ الكود</button></div>';
                setTimeout(function(){ location.reload(); }, 1500);
            } else {
                if (r) r.innerHTML = '<div style="color:var(--danger)">' + (d.error || 'فشل') + '</div>';
            }
        })
        .catch(function(e){
            b.disabled = false;
            if (t) t.textContent = 'سحب الكود الآن';
            if (icon) icon.classList.remove('spinning');
            if (icon && icon.querySelector('svg')) {
                icon.querySelector('svg').classList.remove('spinning');
            }
            if (r) r.innerHTML = '<div style="color:var(--danger)">خطأ</div>';
        });
}

// ============================================================
// مؤشر FPS (يعرض الإطارات في الثانية في أي مكان)
// ============================================================
(function() {
    // نتأكد إن المؤشر مش موجود
    if (document.getElementById('fpsMeter')) return;
    
    // نضيف الستايل
    var style = document.createElement('style');
    style.textContent = '' +
        '#fpsMeter { position: fixed; top: 10px; left: 50%; transform: translateX(-50%); z-index: 99998; font-family: monospace; font-size: 10px; font-weight: 900; padding: 3px 10px; border-radius: 10px; backdrop-filter: blur(10px); -webkit-backdrop-filter: blur(10px); display: flex; align-items: center; gap: 3px; cursor: pointer; transition: all 0.3s; border: 1px solid; user-select: none; box-shadow: 0 2px 10px rgba(0,0,0,0.3); }' +
        '#fpsMeter.good { background: rgba(16,185,129,0.2); color: #10b981; border-color: rgba(16,185,129,0.5); }' +
        '#fpsMeter.medium { background: rgba(245,158,11,0.2); color: #f59e0b; border-color: rgba(245,158,11,0.5); }' +
        '#fpsMeter.bad { background: rgba(239,68,68,0.2); color: #ef4444; border-color: rgba(239,68,68,0.5); }' +
        '#fpsMeter.hidden { display: none; }';
    document.head.appendChild(style);
    
    // نضيف المؤشر
    var fpsEl = document.createElement('div');
    fpsEl.id = 'fpsMeter';
    fpsEl.className = 'good';
    fpsEl.title = 'اضغط لإخفاء المؤشر (اضغط مطولاً لإظهاره تاني)';
    fpsEl.innerHTML = '<span style="font-size:9px; opacity:0.7;">FPS</span> <span id="fpsValue">60</span>';
    document.body.appendChild(fpsEl);
    
    // دالة قياس FPS
    var frames = 0;
    var lastTime = performance.now();
    var fpsValue = document.getElementById('fpsValue');
    var fpsMeter = document.getElementById('fpsMeter');
    
    function updateFPS() {
        var now = performance.now();
        var delta = now - lastTime;
        frames++;
        
        if (delta >= 1000) {
            var fps = Math.round((frames * 1000) / delta);
            if (fpsValue) fpsValue.textContent = fps;
            
            // تغيير اللون حسب الأداء
            fpsMeter.classList.remove('good', 'medium', 'bad');
            if (fps >= 55) {
                fpsMeter.classList.add('good');
            } else if (fps >= 30) {
                fpsMeter.classList.add('medium');
            } else {
                fpsMeter.classList.add('bad');
            }
            
            frames = 0;
            lastTime = now;
        }
        
        requestAnimationFrame(updateFPS);
    }
    
    requestAnimationFrame(updateFPS);
    
    // إخفاء/إظهار المؤشر بالضغط
    var hideTimer = null;
    fpsMeter.addEventListener('click', function() {
        fpsMeter.classList.add('hidden');
        // نضيف زر صغير لإظهاره تاني (في نفس المكان)
        var restoreBtn = document.createElement('div');
        restoreBtn.id = 'fpsRestore';
        restoreBtn.style.cssText = 'position:fixed;top:140px;left:12px;z-index:99997;width:8px;height:8px;background:rgba(16,185,129,0.5);border-radius:50%;cursor:pointer;';
        restoreBtn.title = 'إظهار مؤشر FPS';
        restoreBtn.onclick = function() {
            fpsMeter.classList.remove('hidden');
            restoreBtn.remove();
        };
        document.body.appendChild(restoreBtn);
    });
})();

// ============================================================
// زر التحديث العائم (يظهر في كل الصفحات)
// ============================================================
(function() {
    // نتأكد إن الزر مش موجود
    if (document.getElementById('globalRefreshBtn')) return;
    
    // نضيف الستايل
    var style = document.createElement('style');
    style.textContent = '@keyframes spin-refresh-btn { from { transform: rotate(0deg); } to { transform: rotate(360deg); } }' +
        '.refresh-float-btn-force { position: fixed; bottom: 140px; left: 20px; width: 46px; height: 46px; border-radius: 50%; background: rgba(99,102,241,0.15); backdrop-filter: blur(12px); border: 1.5px solid rgba(99,102,241,0.4); color: #6366f1; display: flex; align-items: center; justify-content: center; z-index: 9998; cursor: pointer; transition: all 0.2s; }' +
        '.refresh-float-btn-force:active { transform: scale(0.9); }' +
        '.refresh-float-btn-force svg { width: 22px; height: 22px; }' +
        '.refresh-float-btn-force.spinning svg { animation: spin-refresh-btn 0.8s linear infinite; }';
    document.head.appendChild(style);
    
    // نضيف الزر
    var btn = document.createElement('button');
    btn.id = 'globalRefreshBtn';
    btn.className = 'refresh-float-btn-force';
    btn.title = 'تحديث الصفحة';
    btn.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><polyline points="23 4 23 10 17 10"/><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/></svg>';
    btn.onclick = function() {
        btn.classList.add('spinning');
        setTimeout(function() { window.location.reload(); }, 300);
    };
    document.body.appendChild(btn);
})();

// ============================================================
// تحديث مؤشر FPS (الموجود في النافبار)
// ============================================================
(function() {
    var fpsValue = document.getElementById('fpsValue');
    var fpsMeter = document.getElementById('fpsMeter');
    if (!fpsValue || !fpsMeter) return;
    
    var frames = 0;
    var lastTime = performance.now();
    
    function updateFPS() {
        var now = performance.now();
        var delta = now - lastTime;
        frames++;
        
        if (delta >= 1000) {
            var fps = Math.round((frames * 1000) / delta);
            fpsValue.textContent = fps;
            
            // تغيير اللون حسب الأداء
            if (fps >= 55) {
                fpsMeter.style.background = 'rgba(16,185,129,0.15)';
                fpsMeter.style.color = '#10b981';
                fpsMeter.style.borderColor = 'rgba(16,185,129,0.4)';
            } else if (fps >= 30) {
                fpsMeter.style.background = 'rgba(245,158,11,0.15)';
                fpsMeter.style.color = '#f59e0b';
                fpsMeter.style.borderColor = 'rgba(245,158,11,0.4)';
            } else {
                fpsMeter.style.background = 'rgba(239,68,68,0.15)';
                fpsMeter.style.color = '#ef4444';
                fpsMeter.style.borderColor = 'rgba(239,68,68,0.4)';
            }
            
            frames = 0;
            lastTime = now;
        }
        
        requestAnimationFrame(updateFPS);
    }
    
    requestAnimationFrame(updateFPS);
})();

"""


def _svg(name, size=20):
    icons = {
        "home": '<path d="M3 9l9-7 9 7v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><polyline points="9 22 9 12 15 12 15 22"/>',
        "user": '<path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/>',
        "shield": '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/>',
        "sun": '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2"/>',
        "logout": '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><polyline points="16 17 21 12 16 7"/><line x1="21" y1="12" x2="9" y2="12"/>',
    }
    return f'<svg width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">{icons.get(name,"")}</svg>'

def _nav(u):
    _logo_url = _site_icon_url("site_logo")
    if _logo_url:
        logo = '<img src="' + _logo_url + '" style="width:40px;height:40px;border-radius:50%;object-fit:cover;border:2px solid rgba(99,102,241,0.5);box-shadow:0 2px 8px rgba(99,102,241,0.3);flex-shrink:0">'
    else:
        logo = '<svg width="32" height="32" viewBox="0 0 24 24" fill="none" stroke="url(#g1)" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><defs><linearGradient id="g1" x1="0" x2="1" y1="0" y2="1"><stop offset="0" stop-color="#6366f1"/><stop offset=".5" stop-color="#8b5cf6"/><stop offset="1" stop-color="#06b6d4"/></linearGradient></defs><path d="M3 9l9-7 9 7v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><polyline points="9 22 9 12 15 12 15 22"/></svg>'
    
    # زر الإدارة - يظهر فقط للأدمن
    admin_btn = ""
    if False:  # أُخفي الزر الأخضر: الدخول للوحة الإدارة صار بالنقر على اسم الموقع
        admin_btn = (
            '<a href="/admin" id="adminBtn" title="لوحة الإدارة" '
            'style="background:rgba(16,185,129,0.15);border:1px solid rgba(16,185,129,0.5);'
            'color:#10b981;cursor:pointer;padding:8px;border-radius:50%;'
            'display:flex;align-items:center;justify-content:center;'
            'transition:all 0.3s;width:40px;height:40px;text-decoration:none">'
            '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" '
            'stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
            '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/>'
            '<polyline points="9 12 11 14 15 10"/>'
            '</svg></a>'
        )
    
    return (
        '<header class="nav" style="justify-content:space-between">'
        '<a class="brand" href="' + ("/admin" if is_admin(u) else "/") + '" style="display:flex;align-items:center;gap:10px;cursor:pointer">'
        + logo +
        '<span class="brand-text">' + esc(get_setting("SITE_NAME", "MATARI STORE")) + '</span>'
        '<div id="fpsMeter" style="display: inline-flex; align-items: center; gap: 3px; font-family: monospace; font-size: 9px; font-weight: 900; padding: 2px 6px; border-radius: 6px; background: rgba(16,185,129,0.1); color: #10b981; border: 1px solid rgba(16,185,129,0.3); margin-right: 6px; user-select: none;"><svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3"><polyline points="22 12 18 12 15 21 9 3 6 12 2 12"/></svg> <span id="fpsValue">60</span></div>'
        '</a>'
        '<div style="display:flex;align-items:center;gap:8px;flex-wrap:nowrap;flex-shrink:0">'
        + admin_btn +
        '<a href="/lang/' + ("en" if _cur_lang() == "ar" else "ar") + '" title="Language" style="background:rgba(99,102,241,0.15);border:1px solid rgba(99,102,241,0.4);color:var(--primary2);padding:0;width:40px;height:40px;flex-shrink:0;border-radius:50%;font-weight:900;font-size:11px;text-decoration:none;display:inline-flex;align-items:center;justify-content:center;box-sizing:border-box">' + ("EN" if _cur_lang() == "ar" else "عربي") + '</a>'
        '<button onclick="toggleTheme()" id="themeToggle" style="background:rgba(99,102,241,0.15);border:1px solid rgba(99,102,241,0.4);color:var(--primary2);cursor:pointer;padding:8px;border-radius:50%;display:flex;align-items:center;justify-content:center;transition:all 0.3s;width:40px;height:40px">'
        '<svg id="themeIcon" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="5"/><line x1="12" y1="1" x2="12" y2="3"/><line x1="12" y1="21" x2="12" y2="23"/><line x1="4.22" y1="4.22" x2="5.64" y2="5.64"/><line x1="18.36" y1="18.36" x2="19.78" y2="19.78"/><line x1="1" y1="12" x2="3" y2="12"/><line x1="21" y1="12" x2="23" y2="12"/><line x1="4.22" y1="19.78" x2="5.64" y2="18.36"/><line x1="18.36" y1="5.64" x2="19.78" y2="4.22"/></svg>'
        '</button>'
        '</div>'
        '</header>'
    )


def _bottom_nav(u, active=""):
    def cls(x): return ' class="active"' if x == active else ''
    svg_style = 'width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"'
    
    # جلب عدد الأرقام الجديدة اللي المستخدم ما شافهاش
    unread_count = 0
    support_unread = 0
    if u:
        try:
            unread_count = db().execute("SELECT COUNT(*) as c FROM numbers WHERE buyer_id=? AND seen_by_buyer=0", (u["user_id"],)).fetchone()["c"]
        except Exception:
            unread_count = 0
        try:
            support_unread = db().execute("""
                SELECT COUNT(*) as c FROM ticket_messages tm
                JOIN tickets t ON t.id = tm.ticket_id
                WHERE t.user_id = ? AND tm.sender = 'admin' AND tm.is_read = 0
            """, (u["user_id"],)).fetchone()["c"]
        except Exception:
            support_unread = 0

    badge_html = ""
    if unread_count > 0:
        badge_html = f'<span style="position:absolute; top:4px; right:25%; background:#ef4444; color:#fff; font-size:10px; font-weight:900; min-width:16px; height:16px; border-radius:10px; display:flex; align-items:center; justify-content:center; padding:0 4px; box-shadow:0 0 10px rgba(239,68,68,0.6); animation:pulse 1.5s infinite;">{unread_count}</span>'
    
    support_badge = ""
    if support_unread > 0:
        support_badge = f'<span style="position:absolute; top:4px; right:25%; background:#ef4444; color:#fff; font-size:10px; font-weight:900; min-width:16px; height:16px; border-radius:10px; display:flex; align-items:center; justify-content:center; padding:0 4px; box-shadow:0 0 10px rgba(239,68,68,0.6); animation:pulse 1.5s infinite;">{support_unread}</span>'

    return f'''
    <nav class="bottom-nav">
      <a href="/"{cls("home")}>
        <svg {svg_style}><path d="M3 9l9-7 9 7v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><polyline points="9 22 9 12 15 12 15 22"/></svg>
        <span>{_tr('home')}</span>
      </a>
      <a href="/store"{cls("store")}>
        <svg {svg_style}><path d="M6 2L3 6v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2V6l-3-4z"/><line x1="3" y1="6" x2="21" y2="6"/><path d="M16 10a4 4 0 0 1-8 0"/></svg>
        <span>{_tr('store')}</span>
      </a>
      <a href="/dashboard"{cls("dashboard")} style="position:relative; { 'color: #ef4444 !important;' if unread_count > 0 and active != 'dashboard' else '' }">
        <svg {svg_style} { 'style="filter: drop-shadow(0 0 6px rgba(239,68,68,0.8));"' if unread_count > 0 and active != 'dashboard' else '' }><path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/></svg>
        {badge_html}
        <span>{_tr('account')}</span>
      </a>
      <a href="/support"{cls("support")} style="position:relative;">
        <svg {svg_style}><path d="M21 11.5a8.38 8.38 0 0 1-.9 3.8 8.5 8.5 0 0 1-7.6 4.7 8.38 8.38 0 0 1-3.8-.9L3 21l1.9-5.7a8.38 8.38 0 0 1-.9-3.8 8.5 8.5 0 0 1 4.7-7.6 8.38 8.38 0 0 1 3.8-.9h.5a8.48 8.48 0 0 1 8 8v.5z"/></svg>
        {support_badge}
        <span>{_tr('support')}</span>
      </a>
    </nav>'''



 











def get_refresh_btn():
    """زر تحديث عائم شفاف"""
    return '''
    <style>
    @keyframes spin-refresh { from { transform: rotate(0deg); } to { transform: rotate(360deg); } }
    .refresh-float-btn {
        position: fixed; bottom: 140px; left: 20px;
        width: 46px; height: 46px; border-radius: 50%;
        background: rgba(99,102,241,0.15);
        backdrop-filter: blur(12px);
        border: 1.5px solid rgba(99,102,241,0.4);
        color: #6366f1;
        display: flex; align-items: center; justify-content: center;
        z-index: 9998; cursor: pointer;
        transition: all 0.2s;
    }
    .refresh-float-btn:active { transform: scale(0.9); }
    .refresh-float-btn:hover { background: rgba(99,102,241,0.25); }
    .refresh-float-btn svg { width: 22px; height: 22px; }
    .refresh-float-btn.spinning svg { animation: spin-refresh 0.8s linear infinite; }
    </style>
    <button class="refresh-float-btn" id="refreshBtn" onclick="manualRefresh()" title="تحديث الصفحة">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round">
            <polyline points="23 4 23 10 17 10"/>
            <path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/>
        </svg>
    </button>
    <script>
    function manualRefresh() {
        var btn = document.getElementById('refreshBtn');
        if (btn) btn.classList.add('spinning');
        setTimeout(function() { window.location.reload(); }, 300);
    }
    </script>
    '''


def _render_notif_text(text, btn_text="", btn_url=""):
    """يحول الأكواد إلى HTML ويعالج أزرار الدفع (بدون Regex)."""
    if not text:
        return ""
    t = str(text)
    t = t.replace("[b]", "<b>").replace("[/b]", "</b>")
    t = t.replace("[u]", "<u>").replace("[/u]", "</u>")
    t = t.replace("[big]", "<span style='font-size:20px;'>").replace("[/big]", "</span>")
    t = t.replace("[red]", "<span style='color:#ef4444;font-weight:700;'>").replace("[/red]", "</span>")
    t = t.replace("[green]", "<span style='color:#10b981;font-weight:700;'>").replace("[/green]", "</span>")
    t = t.replace("[gold]", "<span style='color:#fbbf24;font-weight:700;'>").replace("[/gold]", "</span>")
    t = t.replace("[blue]", "<span style='color:#818cf8;font-weight:700;'>").replace("[/blue]", "</span>")
    t = t.replace("[cyan]", "<span style='color:#06b6d4;font-weight:700;'>").replace("[/cyan]", "</span>")
    if btn_text and btn_url:
        t = t.replace('href="#"', 'href="' + btn_url + '"')
        t = t.replace('>تواصل معنا الآن<', '>' + btn_text + '<')
        t = t.replace('>اشحن الآن<', '>' + btn_text + '<')
        t = t.replace('>تصفح المتجر<', '>' + btn_text + '<')
        t = t.replace('>احصل على العرض الآن<', '>' + btn_text + '<')
    return t


def get_notif_btn():
    try:
        all_notifs = db().execute("SELECT * FROM announcements ORDER BY id DESC").fetchall()
        if not all_notifs:
            return ""
        cards_html = ""
        for n in all_notifs:
            if n["level"] == "success":
                c = "#10b981"
                icon_path = '<path d="M22 11.08V12a10 10 0 1 1-5.93-9.14"/><polyline points="22 4 12 14.01 9 11.01"/>'
            elif n["level"] == "error":
                c = "#ef4444"
                icon_path = '<circle cx="12" cy="12" r="10"/><line x1="15" y1="9" x2="9" y2="15"/><line x1="9" y1="9" x2="15" y2="15"/>'
            else:
                c = "#6366f1"
                icon_path = '<path d="M18 8A6 6 0 0 0 6 8c0 7-3 9-3 9h18s-3-2-3-9"/><path d="M13.73 21a2 2 0 0 1-3.46 0"/>'
            date_str = n["created_at"][:10] if n["created_at"] else ""
            text_color = n["text_color"] if "text_color" in n.keys() and n["text_color"] else "#e8e8f5"
            font_size = n["font_size"] if "font_size" in n.keys() and n["font_size"] else "14px"
            btn_t = n["btn_text"] if "btn_text" in n.keys() and n["btn_text"] else ""
            btn_u = n["btn_url"] if "btn_url" in n.keys() and n["btn_url"] else ""
            text_html = _render_notif_text(n["text"], btn_t, btn_u)
            cards_html += '<div style="background:linear-gradient(145deg, var(--card) 0%, var(--card2) 100%); border:1px solid var(--border); border-radius:16px; padding:16px; margin-bottom:12px; border-right:4px solid ' + c + ';">'
            cards_html += '<div style="display:flex; align-items:center; gap:10px; margin-bottom:8px;">'
            cards_html += '<div style="width:30px; height:30px; border-radius:50%; background:' + c + '22; color:' + c + '; display:flex; align-items:center; justify-content:center;">'
            cards_html += '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5">' + icon_path + '</svg>'
            cards_html += '</div>'
            cards_html += '<div style="font-size:12px; font-weight:800; color:' + c + ';">إشعار الإدارة</div>'
            cards_html += '<div style="font-size:10px; color:var(--muted); margin-right:auto;">' + date_str + '</div>'
            cards_html += '</div>'
            cards_html += '<div style="font-size:' + font_size + '; color:' + text_color + '; line-height:1.8;">' + text_html + '</div>'
            cards_html += '</div>'
        latest_id = all_notifs[0]["id"]
        latest_id_str = str(latest_id)
        notifs_count = str(len(all_notifs))
        html = ""
        html += "<style>"
        html += "@keyframes notifPulse { 0%, 100% { transform: scale(1); box-shadow: 0 0 0 0 rgba(99,102,241,0.4); } 50% { transform: scale(1.05); box-shadow: 0 0 0 12px rgba(99,102,241,0); } }"
        html += "@keyframes slideDownSheet { from { transform: translateY(-100%); opacity: 0; } to { transform: translateY(0); opacity: 1; } }"
        html += ".notif-btn-float { position: fixed; bottom: 85px; left: 20px; width: 42px; height: 42px; border-radius: 50%; background: rgba(99,102,241,0.15); backdrop-filter: blur(10px); -webkit-backdrop-filter: blur(10px); border: 1.5px solid rgba(99,102,241,0.4); color: #818cf8; display: flex; align-items: center; justify-content: center; z-index: 9998; cursor: pointer; box-shadow: 0 4px 12px rgba(0,0,0,0.3); }"
        html += ".notif-btn-float svg { width: 18px; height: 18px; }"
        html += ".notif-btn-float:active { transform: scale(0.92); }"
        html += ".notif-dot { position: absolute; top: -2px; right: -2px; width: 16px; height: 16px; background: #ef4444; border-radius: 50%; border: 3px solid var(--bg); display: none; }"
        html += ".notif-modal-overlay { position: fixed; inset: 0; background: rgba(0,0,0,0.7); backdrop-filter: blur(5px); z-index: 9999; display: none; align-items: flex-start; justify-content: center; }"
        html += ".notif-modal-overlay.active { display: flex; }"
        html += ".notif-sheet { background: linear-gradient(180deg, rgba(30,30,60,0.98), rgba(15,15,30,0.98)); border: 1px solid rgba(99,102,241,0.3); border-bottom-left-radius: 28px; border-bottom-right-radius: 28px; padding: 20px 16px 30px 16px; max-width: 500px; width: 100%; max-height: 85vh; display: flex; flex-direction: column; animation: slideDownSheet 0.4s cubic-bezier(0.4,0,0.2,1); box-shadow: 0 10px 40px rgba(0,0,0,0.5); }"
        html += ".notif-sheet-handle { width: 40px; height: 4px; background: rgba(255,255,255,0.2); border-radius: 2px; margin: 0 auto 16px auto; }"
        html += "</style>"
        html += '<div class="notif-btn-float" id="floatingNotifBtn" onclick="if(!window.draggedNotif) document.getElementById(\'notifOverlay\').classList.add(\'active\'); localStorage.setItem(\'seen_nid\', \'' + latest_id_str + '\'); document.getElementById(\'notifDot\').style.display=\'none\';">'
        html += '<div class="notif-dot" id="notifDot"></div>'
        html += '<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="M18 8A6 6 0 0 0 6 8c0 7-3 9-3 9h18s-3-2-3-9"/><path d="M13.73 21a2 2 0 0 1-3.46 0"/></svg>'
        html += '</div>'
        html += '<div class="notif-modal-overlay" id="notifOverlay" onclick="if(event.target===this) this.classList.remove(\'active\')">'
        html += '<div class="notif-sheet">'
        html += '<div class="notif-sheet-handle"></div>'
        html += '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:16px;">'
        html += '<h3 style="font-size:18px;font-weight:900;color:#fff;margin:0;display:flex;align-items:center;gap:8px;">'
        html += '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#818cf8" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="M18 8A6 6 0 0 0 6 8c0 7-3 9-3 9h18s-3-2-3-9"/><path d="M13.73 21a2 2 0 0 1-3.46 0"/></svg>'
        html += 'الإشعارات (' + notifs_count + ')'
        html += '</h3>'
        html += '<button onclick="document.getElementById(\'notifOverlay\').classList.remove(\'active\')" style="background:rgba(255,255,255,0.1);border:none;color:#fff;width:32px;height:32px;border-radius:50%;cursor:pointer;font-size:16px;display:flex;align-items:center;justify-content:center;">×</button>'
        html += '</div>'
        html += '<div style="overflow-y:auto;flex:1;">' + cards_html + '</div>'
        html += '</div></div>'
        html += '<script>if(localStorage.getItem(\'seen_nid\') != \'' + latest_id_str + '\') { document.getElementById(\'notifDot\').style.display = \'block\'; }</script>'
        return html
    except Exception as e:
        print("[NOTIF] error: " + str(e))
        return ""
def inject_globals():
    return {}
@app.route("/daily-bonus", methods=["POST"])
@login_required
def daily_bonus():
    u = current_user()
    today = datetime.now().strftime("%Y-%m-%d")
    
    # التأكد إن المستخدم ما استلمش النهاردة
    last_bonus = u["last_bonus"] if "last_bonus" in u.keys() else None
    if last_bonus == today:
        flash("استلمت مكافأة اليوم بالفعل. عد غداً!", "error")
        return redirect(url_for("dashboard"))
    
    # التحقق من أن المكافأة اليومية مفعلة
    if get_setting("DAILY_BONUS_ENABLED", "1") != "1":
        flash("المكافأة اليومية متوقفة حالياً. حاول لاحقاً.", "error")
        return redirect(url_for("dashboard"))
    
    # قراءة قيمة المكافأة من الإعدادات
    try:
        amount = float(get_setting("DAILY_BONUS", "0.01"))
    except ValueError:
        amount = 0.01
    
    # تحديث الرصيد وتاريخ الاستلام
    try:
        cur = db().execute("UPDATE users SET balance=balance+?, last_bonus=? WHERE user_id=? AND (last_bonus IS NULL OR last_bonus != ?)",
                           (amount, today, u["user_id"], today))
        if cur.rowcount == 0:
            flash("حدث خطأ: يبدو أنك استلمت المكافأة بالفعل اليوم.", "error")
            return redirect(url_for("dashboard"))
        db().commit()
        flash(f"تمت إضافة ${amount:.3f} إلى رصيدك!", "success")
    except Exception as e:
        flash(f"حدث خطأ غير متوقع: {str(e)[:50]}", "error")
    
    return redirect(url_for("dashboard"))

# ---- VIP ----
@app.route("/vip")
@login_required
def vip_page():
    u = current_user()
    try: spent = u["total_spent"] or 0
    except: spent = 0
    pct, level = _get_vip_info(spent)
    tiers_raw = get_setting("VIP_TIERS", "5:3,20:5,50:10")
    tiers = []
    for part in tiers_raw.split(","):
        try:
            need, disc = part.strip().split(":")
            tiers.append((float(need), float(disc)))
        except: pass
    tiers.sort()

    tiers_html = ""
    for i, (need, disc) in enumerate(tiers, 1):
        achieved = spent >= need
        color = "var(--success)" if achieved else "var(--muted)"
        mark = ico("check", 14) if achieved else ico("clock", 14)
        tiers_html += f'''<div class="card" style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;{'opacity:.5' if not achieved else ''}">
          <div><div style="font-weight:800;color:{color}">VIP{i}</div>
          <div style="font-size:13px;color:var(--muted)">عند ${need:.2f}</div></div>
          <div style="text-align:left"><div style="font-size:24px;font-weight:900;color:{color}">-{disc:g}%</div>
          <div style="font-size:11px;color:var(--muted)">{mark}</div></div></div>'''

    body = f'''
    <div class="container" style="max-width:700px">
      <div class="section-title">مستويات VIP</div>
      <div class="card" style="margin-bottom:20px;text-align:center">
        <div style="color:var(--muted);font-size:13px;margin-bottom:8px">مستواك</div>
        <div style="font-size:36px;font-weight:900;background:var(--gradient);-webkit-background-clip:text;-webkit-text-fill-color:transparent;background-clip:text">VIP{level}</div>
        <div style="font-size:14px;color:var(--muted);margin-top:8px">خصم {pct:g}% · إجمالي: ${spent:.2f}</div>
      </div>
      {tiers_html}
    </div>'''
    return page("vip", body=body)

# [تابع في الرسالة 3]


# ---- Transfer ----
@app.route("/transfer", methods=["GET", "POST"])
@login_required
def transfer():
    u = current_user()
    if request.method == "POST":
        try:
            to_id = int(request.form.get("to_id", "0"))
            amt = float(request.form.get("amount", "0"))
        except ValueError:
            flash("بيانات غير صالحة.", "error"); return redirect(url_for("transfer"))
        
        # قراءة الرسوم من الداتابيز (دائماً)
        fee = get_fee()
        
        # التحقق من أن المبلغ أكبر من صفر
        if amt <= 0:
            flash("أدخل مبلغ صالح.", "error"); return redirect(url_for("transfer"))
        
        # التحقق من أن المبلغ أكبر من الرسوم
        if amt <= fee:
            flash(f"المبلغ (${amt:.2f}) يجب أن يكون أكبر من رسوم التحويل (${fee:.2f}).", "error")
            return redirect(url_for("transfer"))
        
        # التحقق من أن المستخدم لا يحول لنفسه
        if to_id == u["user_id"]:
            flash("لا يمكن التحويل لنفسك.", "error"); return redirect(url_for("transfer"))
        
        # البحث عن المستلم بـ custom_id
        target = db().execute("SELECT * FROM users WHERE custom_id=?", (str(to_id),)).fetchone()
        if not target:
            flash("المستخدم غير موجود. تأكد من الآيدي المخصص (8 أرقام).", "error")
            return redirect(url_for("transfer"))
        
        target_uid = target["user_id"]
        if target_uid == u["user_id"]:
            flash("لا يمكن التحويل لنفسك.", "error"); return redirect(url_for("transfer"))
        
        if target["is_banned"]:
            flash("المستخدم محظور.", "error"); return redirect(url_for("transfer"))
        
        # التحقق من الرصيد الكافي (المبلغ + الرسوم)
        total_needed = round(amt + fee, 4)
        if u["balance"] < total_needed:
            flash(f"رصيدك غير كافٍ. تحتاج ${total_needed:.2f} (المبلغ + الرسوم). رصيدك الحالي: ${u['balance']:.2f}", "error")
            return redirect(url_for("transfer"))
        
        net = round(amt - fee, 4)  # الصافي للمستلم
        
        con = db()
        try:
            con.execute("BEGIN")
            # خصم المبلغ + الرسوم من الراسل
            upd = con.execute(
                "UPDATE users SET balance=balance-? WHERE user_id=? AND balance>=?",
                (total_needed, u["user_id"], total_needed)).rowcount
            if upd != 1:
                con.execute("ROLLBACK"); flash("رصيدك غير كافٍ.", "error")
                return redirect(url_for("transfer"))
            
            # إضافة الصافي للمستلم
            con.execute("UPDATE users SET balance=balance+? WHERE user_id=?", (net, target_uid))
            
            # تسجيل التحويل
            con.execute("INSERT INTO transfers(from_id,to_id,amount,fee) VALUES(?,?,?,?)",
                        (u["user_id"], target_uid, amt, fee))
            con.commit()
            make_safe_backup() # نسخ احتياطي عند التحويل
            audit("transfer_out", f"to={to_id} amt={amt} fee={fee}")
            flash(f"تم تحويل ${net:.2f} إلى {target['username']}. (تم خصم ${fee:.2f} رسوم)", "success")
            return redirect(url_for("dashboard"))
        except Exception as e:
            try: con.execute("ROLLBACK")
            except: pass
            flash(f"خطأ: {str(e)[:50]}", "error"); return redirect(url_for("transfer"))
    return page("transfer")

# ---- Reveal number (paid) ----
@app.route("/reveal/<int:nid>", methods=["POST"])
@login_required
def reveal_number(nid):
    u = current_user()
    n = db().execute("SELECT * FROM numbers WHERE id=?", (nid,)).fetchone()
    if not n or n["status"] != "available":
        flash("غير متاح.", "error"); return redirect(url_for("store"))
    cost = float(get_setting("REVEAL_COST", "0.10"))
    existing = session.get("revealed_" + str(nid))
    if existing:
        flash("الرقم مكشوف بالفعل.", "success"); return redirect(url_for("buy", nid=nid))
    con = db()
    try:
        con.execute("BEGIN")
        upd = con.execute(
            "UPDATE users SET balance=balance-? WHERE user_id=? AND balance>=?",
            (cost, u["user_id"], cost)).rowcount
        if upd != 1:
            con.execute("ROLLBACK"); flash(f"تحتاج ${cost:.2f} للكشف.", "error")
            return redirect(url_for("buy", nid=nid))
        con.commit()
        session["revealed_" + str(nid)] = True
        audit("reveal_number", f"nid={nid} cost={cost}")
        flash(f"تم خصم ${cost:.2f} وكشف الرقم.", "success")
    except Exception:
        try: con.execute("ROLLBACK")
        except: pass
        flash("خطأ.", "error")
    return redirect(url_for("buy", nid=nid))

# ---- Pre-order ----
@app.route("/preorder", methods=["POST"])
@login_required
def preorder():
    u = current_user()
    country = request.form.get("country", "").strip()
    if not country:
        flash("حدد دولة.", "error"); return redirect(url_for("store"))
    try:
        db().execute("INSERT OR IGNORE INTO preorders(user_id,country,created_at) VALUES(?,?,datetime('now'))",
                     (u["user_id"], country))
        db().commit()
        flash(f"سنخبرك عند توفر أرقام {country}.", "success")
    except: flash("خطأ.", "error")
    return redirect(url_for("store"))

# ---- Rating ----
@app.route("/rate/<int:nid>", methods=["POST"])
@login_required
def rate_number(nid):
    u = current_user()
    n = db().execute("SELECT * FROM numbers WHERE id=? AND buyer_id=? AND COALESCE(hidden_for_buyer,0)=0", (nid, u["user_id"])).fetchone()
    if not n: abort(404)
    try: stars = int(request.form.get("stars", "0"))
    except: stars = 0
    if not (1 <= stars <= 5):
        flash("تقييم غير صالح.", "error"); return redirect(url_for("my_number", nid=nid))
    try:
        db().execute("INSERT OR REPLACE INTO ratings(number_id,user_id,stars,created_at) VALUES(?,?,?,datetime('now'))",
                     (nid, u["user_id"], stars))
        db().commit()
        flash(f"شكراً لتقييمك {ico("star", 14) * stars}", "success")
    except: flash("خطأ.", "error")
    return redirect(url_for("my_number", nid=nid))

# ---- CSV Export ----
@app.route("/admin/export/users.csv")
@admin_required
def admin_export_users():
    import csv, io
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["user_id","username","email","balance","total_spent","referred_by","captcha_passed","is_banned","created_at"])
    for r in db().execute("SELECT * FROM users ORDER BY user_id"):
        w.writerow([r["user_id"], r["username"], r["email"], r["balance"],
                    (r["total_spent"] or 0 if "total_spent" in r.keys() else 0), (r["referred_by"] or "" if "referred_by" in r.keys() else ""), (r["captcha_passed"] if "captcha_passed" in r.keys() else 0),
                    r["is_banned"], r["created_at"]])
    resp = Response(buf.getvalue(), mimetype="text/csv")
    resp.headers["Content-Disposition"] = 'attachment; filename="users.csv"'
    return resp

@app.route("/admin/export/numbers.csv")
@admin_required
def admin_export_numbers():
    import csv, io
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["id","platform","country","phone","price","status","buyer_id","sold_at"])
    for r in db().execute("SELECT * FROM numbers ORDER BY id"):
        w.writerow([r["id"], r["platform"], r["country"], r["phone"], r["price"],
                    r["status"], r["buyer_id"] or "", r["sold_at"] or ""])
    resp = Response(buf.getvalue(), mimetype="text/csv")
    resp.headers["Content-Disposition"] = 'attachment; filename="numbers.csv"'
    return resp

# ---- Audit Log UI ----
@app.route("/admin/audit")
@admin_required
def admin_audit():
    logs = db().execute(
        "SELECT a.*, u.username FROM audit_log a "
        "LEFT JOIN users u ON u.user_id=a.user_id "
        "ORDER BY a.id DESC LIMIT 500"
    ).fetchall()
    return page("admin_audit", logs=logs)

# ---- Announcement ----
@app.route("/admin/announcement", methods=["POST"])
@admin_required
def admin_announcement():
    text = request.form.get("text", "").strip()
    level = request.form.get("level", "info")
    if level not in ("info", "success", "error"): level = "info"
    set_setting("ANNOUNCEMENT", text)
    set_setting("ANNOUNCEMENT_LEVEL", level)
    flash("تم تحديث الإعلان.", "success")
    return redirect(url_for("admin_settings"))

# ============================================================
# ADMIN ROUTES
# ============================================================

@app.route("/admin/payments")
@admin_required
def admin_payments():
    from datetime import datetime, timedelta
    rows = db().execute("""
        SELECT pb.*, u.username, u.user_id as uid, n.phone, n.country, n.status as nstatus
        FROM pending_balance pb
        LEFT JOIN users u ON u.user_id = pb.user_id
        LEFT JOIN numbers n ON n.id = pb.number_id
        ORDER BY pb.created_at DESC
    """).fetchall()
    
    now = datetime.now()
    items = []
    for r in rows:
        try:
            created = datetime.strptime(r["created_at"], "%Y-%m-%d %H:%M:%S")
            elapsed = (now - created).total_seconds() / 3600
            remaining = max(0, 24 - elapsed)
        except Exception:
            remaining = 24
        items.append({
            "id": r["number_id"],
            "user_id": r["user_id"],
            "username": r["username"] or f"#{r['user_id']}",
            "phone": r["phone"] or "-",
            "country": r["country"] or "-",
            "amount": float(r["amount"] or 0),
            "created_at": r["created_at"],
            "remaining": remaining,
        })
    
    total = sum(i["amount"] for i in items)
    ready_count = sum(1 for i in items if i["remaining"] <= 0)
    
    return page("admin_payments", items=items, total=total, ready_count=ready_count)


@app.route("/admin/payments/pay/<int:nid>", methods=["POST"])
@admin_required
def admin_pay_seller(nid):
    row = db().execute("SELECT * FROM pending_balance WHERE number_id=?", (nid,)).fetchone()
    if not row:
        flash("لا يوجد سجل دفع لهذا الرقم.", "error")
        return redirect(url_for("admin_payments"))
    amount = float(row["amount"] or 0)
    if amount > 0:
        db().execute("UPDATE users SET balance=balance+? WHERE user_id=?", (amount, row["user_id"]))
    db().execute("DELETE FROM pending_balance WHERE number_id=?", (nid,))
    db().commit()
    flash(f"تم الدفع ${amount:.2f} للمستخدم #{row['user_id']}.", "success")
    return redirect(url_for("admin_payments"))


@app.route("/admin/payments/pay_all", methods=["POST"])
@admin_required
def admin_pay_all_ready():
    from datetime import datetime, timedelta
    cutoff = (datetime.now() - timedelta(hours=24)).strftime("%Y-%m-%d %H:%M:%S")
    rows = db().execute("SELECT * FROM pending_balance WHERE created_at <= ?", (cutoff,)).fetchall()
    paid = 0
    for r in rows:
        amount = float(r["amount"] or 0)
        if amount > 0:
            db().execute("UPDATE users SET balance=balance+? WHERE user_id=?", (amount, r["user_id"]))
            paid += 1
        db().execute("DELETE FROM pending_balance WHERE number_id=?", (r["number_id"],))
    db().commit()
    flash(f"تم دفع {paid} مبلغ معلق (مرّ عليه 24 ساعة).", "success")
    return redirect(url_for("admin_payments"))



@app.route("/")
def index():
    nums = db().execute("SELECT * FROM numbers WHERE status='available' ORDER BY id DESC LIMIT 3").fetchall()
    return page("index", numbers=nums, active="home")




@app.route("/about")
def about_page():
    items = [
        ("home", "الرئيسية", "الصفحة الرئيسية التي تعرض أحدث الأرقام المتاحة وأهم الميزات.", "#6366f1"),
        ("store", "المتجر", "تصفح جميع الأرقام المتاحة للبيع مقسمة حسب المنصة (واتساب/تيليجرام) والدولة.", "#818cf8"),
        ("cart", "الشراء", "اختر الرقم الذي تريده واضغط شراء ليتم خصم السعر من رصيدك فوراً.", "#10b981"),
        ("user", "حسابي", "لوحة التحكم الخاصة بك حيث ترى رصيدك وأرقامك المشتراة وإحصائياتك.", "#06b6d4"),
        ("wallet", "شحن الرصيد", "أضف رصيد لحسابك باستخدام فودافون كاش، جيب، ون كاش، بينانس، أو كود شحن.", "#f59e0b"),
        ("send", "تحويل رصيد", "أرسل رصيد لأي صديق باستخدام الآيدي الخاص به داخل الموقع.", "#8b5cf6"),
        ("star", "مستويات VIP", "كلما اشتريت أكثر، ترتفع رتبتك وتحصل على خصومات حصرية تلقائية.", "#f97316"),
        ("users", "الإحالات", "شارك رابطك مع أصدقائك واربح مكافأة مالية عند شراء أول رقم.", "#ec4899"),
        ("phone", "أرقامي", "جميع الأرقام التي اشتريتها موجودة هنا، مع إمكانية سحب الكود في أي وقت.", "#14b8a6"),
        ("key", "سحب الكود", "اضغط على الرقم لتدخل صفحته وتضغط زر سحب الكود ليظهر لك فوراً.", "#ef4444"),
        ("shield", "الحماية", "نضمن لك حماية أرقامك وعدم استرجاعها من قبل البائع الأصلي.", "#84cc16"),
        ("ticket", "الدعم الفني", "إذا واجهت أي مشكلة، افتح تذكرة جديدة وسيرد عليك فريق الدعم.", "#a855f7"),
        ("gift", "المكافأة اليومية", "احصل على مكافأة مجانية كل 24 ساعة بمجرد الضغط على زر الاستلام.", "#eab308"),
        ("message", "الإشعارات", "ستصلك إشعارات فورية عند وصول الكود أو عند إتمام أي عملية بنجاح.", "#3b82f6"),
        ("search", "البحث", "استخدم مربع البحث للعثور على رقم أو دولة معينة بسرعة.", "#6b7280"),
        ("lock", "الأمان", "جميع بياناتك مشفرة ومحمية بأعلى معايير الأمان في الموقع.", "#059669"),
    ]
    
    cards = ""
    for i, (icon_name, title, desc, color) in enumerate(items, 1):
        cards += f"""<div style="background: linear-gradient(145deg, var(--card), var(--card2)); border: 1px solid var(--border); border-radius: 16px; padding: 16px; margin-bottom: 12px; display: flex; align-items: flex-start; gap: 14px; border-right: 4px solid {color}; transition: all 0.3s;">
          <div style="width: 44px; height: 44px; border-radius: 12px; background: {color}15; display: flex; align-items: center; justify-content: center; flex-shrink: 0; border: 1px solid {color}30;">
            <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">{ICONS.get(icon_name, '<circle cx="12" cy="12" r="10"/>')}</svg>
          </div>
          <div style="flex: 1;">
            <div style="display: flex; align-items: center; gap: 8px; margin-bottom: 6px;">
              <span style="background: {color}20; color: {color}; font-size: 10px; font-weight: 900; padding: 2px 8px; border-radius: 20px;">{i:02d}</span>
              <div style="font-weight: 800; font-size: 15px; color: var(--text);">{title}</div>
            </div>
            <div style="font-size: 13px; color: var(--muted); line-height: 1.6;">{desc}</div>
          </div>
        </div>
        """
    
    body = f"""
    <div class="container" style="max-width: 700px; padding-top: 20px;">
      <div style="text-align: center; margin-bottom: 24px;">
        <div style="font-size: 24px; font-weight: 900; color: var(--text); margin-bottom: 6px;">دليل استخدام الموقع</div>
        <div style="font-size: 13px; color: var(--muted);">كل ما تحتاج معرفته عن أقسام MATARI STORE</div>
      </div>
    </div>
    {cards}
    """
    return page("about_page", body=body, active="")


@app.route("/logout")
def logout():
    session.clear()
    flash("تم تسجيل الخروج.", "success")
    return redirect(url_for("index"))


# LOGIN_LOCK_V14
_LK_MAX = 5        # عدد المحاولات الغلط
_LK_WINDOW = 900   # بالثواني (15 دقيقة)

def _lk_ip():
    import ipaddress
    xff = request.headers.get("X-Forwarded-For", "")
    cand = xff.split(",")[0].strip() if xff else ""
    try:
        return str(ipaddress.ip_address(cand))
    except Exception:
        return request.remote_addr or "0.0.0.0"

def _lk_init():
    db().execute("CREATE TABLE IF NOT EXISTS login_attempts(id INTEGER PRIMARY KEY AUTOINCREMENT, k TEXT NOT NULL, ts INTEGER NOT NULL)")
    db().execute("CREATE INDEX IF NOT EXISTS idx_login_attempts_k ON login_attempts(k, ts)")

def _lk_keys(ident, use_ip=True):
    ident = (ident or "").strip().lower()[:100]
    ks = []
    if use_ip:
        ks.append("ip:" + _lk_ip())
    if ident:
        ks.append("u:" + ident)
    return ks

def _lk_wait(ident, use_ip=True):
    """الثواني المتبقية للقفل، أو 0 إذا مو مقفول"""
    try:
        _lk_init()
        now = int(time.time())
        worst = 0
        for k in _lk_keys(ident, use_ip):
            rows = db().execute("SELECT ts FROM login_attempts WHERE k=? AND ts>? ORDER BY ts DESC LIMIT ?",
                                (k, now - _LK_WINDOW, _LK_MAX)).fetchall()
            if len(rows) >= _LK_MAX:
                worst = max(worst, rows[_LK_MAX - 1]["ts"] + _LK_WINDOW - now)
        return max(worst, 0)
    except Exception as e:
        log.warning("lock check failed: %s", e)
        return 0

def _lk_fail(ident, via="web", use_ip=True):
    try:
        _lk_init()
        now = int(time.time())
        keys = _lk_keys(ident, use_ip)
        newly_locked = False
        for k in keys:
            db().execute("INSERT INTO login_attempts(k,ts) VALUES(?,?)", (k, now))
            n = db().execute("SELECT COUNT(*) FROM login_attempts WHERE k=? AND ts>?", (k, now - _LK_WINDOW)).fetchone()[0]
            if n == _LK_MAX:
                newly_locked = True
        db().execute("DELETE FROM login_attempts WHERE ts<?", (now - 86400,))
        db().commit()
        who = (ident or "").strip()[:60]
        ip = _lk_ip() if use_ip else "-"
        audit("login_locked" if newly_locked else "login_fail", "via=%s ip=%s user=%s" % (via, ip, who))
    except Exception as e:
        log.warning("lock record failed: %s", e)

def _lk_clear(ident):
    try:
        k = "u:" + (ident or "").strip().lower()[:100]
        db().execute("DELETE FROM login_attempts WHERE k=?", (k,))
        db().commit()
    except Exception as e:
        log.warning("lock clear failed: %s", e)


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        ident = request.form.get("ident","").strip(); pw = request.form.get("password","")
        _w = _lk_wait(ident)
        if _w:
            flash("محاولات دخول كثيرة. حاول بعد " + str((_w + 59) // 60) + " دقيقة.", "error"); return redirect(url_for("login"))
        u = get_user_by_ident(ident)
        if not u or not check_password_hash(u["password_hash"], pw):
            _lk_fail(ident, "web")
            flash("بيانات الدخول خاطئة.", "error"); return redirect(url_for("login"))
        if is_banned(u):
            flash("حسابك محظور.", "error"); return redirect(url_for("login"))
        _lk_clear(ident)
        remember = request.form.get("remember") == "1"
        session.clear()
        session["user_id"] = u["user_id"]
        # الجلسة دايماً permanent (30 يوم) — بيحفظ الحساب
        session.permanent = True
        if remember:
            session["remember_me"] = True
        return redirect(_safe_next(request.args.get("next")))
    return page("login")

@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        username = request.form.get("username","").strip()
        password = request.form.get("password","")
        password2 = request.form.get("password2","")
        if not (username and password):
            flash("كل الحقول مطلوبة.", "error"); return redirect(url_for("register"))
        if len(password) < 6:
            flash("كلمة المرور 6 أحرف على الأقل.", "error"); return redirect(url_for("register"))
        if password != password2:
            flash("كلمتا المرور غير متطابقتين.", "error"); return redirect(url_for("register"))
        email = username.lower() + "@matari.local"
        
        # قراءة كود الإحالة من الرابط
        ref_code = request.args.get("ref", "").strip()
        referred_by = None
        if ref_code:
            referrer = db().execute("SELECT user_id FROM users WHERE username=?", (ref_code,)).fetchone()
            if referrer:
                referred_by = referrer["user_id"]
                print(f"[REFERRAL] New user {username} referred by {ref_code} (ID: {referred_by})")
            else:
                print(f"[REFERRAL] Referrer {ref_code} not found")
        
        uid, rk, custom_id = create_user(username, email, password, referred_by)
        if uid:
            make_safe_backup() # نسخ احتياطي عند تسجيل مستخدم
            make_safe_backup() # نسخ احتياطي عند تسجيل مستخدم
            # إضافة المكافأة لصاحب الإحالة (بمجرد التسجيل) - فقط لو النظام مفعل
            if referred_by and get_setting("REFERRAL_ENABLED", "1") == "1":
                try:
                    reward = float(get_setting("REFERRAL_REWARD", "0.001"))
                    db().execute("UPDATE users SET balance=balance+?, referral_earnings=referral_earnings+? WHERE user_id=?",
                                 (reward, reward, referred_by))
                    db().commit()
                    print(f"[REFERRAL] Credited {reward} to user ID {referred_by}")
                except Exception as e:
                    print(f"[REFERRAL] Credit error: {e}")
            
            # تسجيل دخول تلقائي بعد إنشاء الحساب
            session.clear()
            session["user_id"] = uid
            session.permanent = True
            flash(f"أهلاً بيك! آيديك: {custom_id}", "success")
            return redirect(url_for("dashboard"))
        else:
            flash("اسم المستخدم مستخدم.", "error"); return redirect(url_for("register"))
    return page("register")


@app.route("/buy/<int:nid>", methods=["GET", "POST"])
@login_required
def buy(nid):
    u = current_user()
    n = db().execute("SELECT * FROM numbers WHERE id=?", (nid,)).fetchone()
    if not n:
        flash("هذا الرقم غير موجود. جرب رقماً آخر.", "error")
        return redirect(url_for("store"))
    if n["status"] != "available":
        flash("هذا الرقم تم بيعه بالفعل. جرب رقماً آخر من المتجر.", "error")
        return redirect(url_for("store"))
    
    coupon_code = request.args.get("coupon", "").strip().upper()
    applied_coupon = None
    discount_pct = 0.0
    final_price = float(n["price"])
    
    if coupon_code:
        pct, err = _coupon_check(coupon_code, u["user_id"])
        if pct is not None:
            applied_coupon = coupon_code
            discount_pct = pct
            final_price = round(float(n["price"]) * (1 - pct/100), 2)
        else:
            flash(err or "كوبون غير صالح", "error")

    if request.method == "POST":
        if u["balance"] < final_price:
            flash(f"رصيدك غير كافٍ. تحتاج ${final_price:.2f}", "error"); return redirect(url_for("buy", nid=nid, coupon=coupon_code))
        con = db(); con.execute("BEGIN")
        cur = con.execute("SELECT status,price FROM numbers WHERE id=?", (nid,)).fetchone()
        if cur["status"] != "available":
            con.execute("ROLLBACK"); flash("تم بيعه مسبقاً.", "error"); return redirect(url_for("store"))
        
        # تحديث الرصيد بالسعر المخصوم
        upd = con.execute("UPDATE users SET balance=balance-? WHERE user_id=? AND balance>=?",
                          (final_price, u["user_id"], final_price)).rowcount
        if upd != 1:
            con.execute("ROLLBACK"); flash("رصيدك غير كافٍ.", "error"); return redirect(url_for("buy", nid=nid, coupon=coupon_code))
            
        con.execute("UPDATE numbers SET status='sold',buyer_id=?,sold_at=datetime('now'),seen_by_buyer=0, paid_price=? WHERE id=?",
                    (u["user_id"], final_price, nid))
        
        # خصم الكوبون من الجدول (تسجيل الاستخدام)
        if applied_coupon:
            _consume_coupon(applied_coupon, u["user_id"])
            
        con.commit()
        make_safe_backup() # نسخ احتياطي عند الشراء
        
        # إضافة مكافأة الإحالة لصاحب الرابط (بعد أول شراء فقط)
        if get_setting("REFERRAL_ENABLED", "1") == "1":
            try:
                _credit_referral(u["user_id"])
            except Exception as e:
                print(f"[REFERRAL] Credit error after purchase: {e}")
        
        flash(f"تم الشراء بنجاح! جاري البحث عن الكود تلقائياً... (تم خصم ${n['price'] - final_price:.2f} بكوبون)", "success")
        
        # تشغيل البحث التلقائي عن الكود في الخلفية
        threading.Thread(
            target=auto_fetch_otp,
            args=(u["user_id"], nid, 300, 5),
            daemon=True
        ).start()
        
        return redirect(url_for("dashboard"))
    return page("buy", number=n, final_price=final_price, coupon_code=coupon_code, discount_pct=discount_pct)


@app.route("/my/numbers")
@login_required
def my_numbers_list():
    u = current_user()
    nums = db().execute("SELECT * FROM numbers WHERE buyer_id=? AND COALESCE(hidden_for_buyer,0)=0 ORDER BY sold_at DESC", (u["user_id"],)).fetchall()
    # تصفير الإشعارات هنا (لما المستخدم يفتح صفحة أرقامي)
    db().execute("UPDATE numbers SET seen_by_buyer=1 WHERE buyer_id=? AND seen_by_buyer=0", (u["user_id"],))
    db().commit()
    return page("my_numbers", my_numbers=nums)


@app.route("/deposit", methods=["GET", "POST"])
@app.route("/deposit/<method>", methods=["GET", "POST"])
@login_required
def deposit(method=None):
    u = current_user()
    if request.method == "POST":
        method_form = request.form.get("method", "").strip()
        if method_form == "voucher":
            code = request.form.get("code", "").strip().upper()
            if not code:
                flash("أدخل كود الشحن.", "error"); return redirect(url_for("deposit"))
            v = db().execute("SELECT * FROM vouchers WHERE code=? AND is_used=0", (code,)).fetchone()
            if not v:
                flash("الكود غير صالح.", "error"); return redirect(url_for("deposit", method="voucher"))
            con = db()
            con.execute("UPDATE users SET balance=balance+? WHERE user_id=?", (v["amount"], u["user_id"]))
            con.execute("UPDATE vouchers SET is_used=1, used_by=? WHERE id=?", (u["user_id"], v["id"]))
            con.commit()
            flash(f"تم شحن ${v['amount']:.2f}.", "success")
            return redirect(url_for("dashboard"))
        elif method_form in ("jeeb", "onecash", "binance"):
            try: amt = float(request.form.get("amount", "0"))
            except ValueError: amt = 0
            if amt < 0.1:
                flash("الحد الأدنى $0.10.", "error"); return redirect(url_for("deposit", method=method_form))
            db().execute("INSERT INTO deposits(user_id,method,amount_usd,status) VALUES(?,?,?,'pending')",
                         (u["user_id"], method_form, amt))
            db().commit()
            flash("تم إرسال الطلب.", "success")
            return redirect(url_for("dashboard"))
    return page("deposit", method=method)


@app.route("/referral")
@login_required
def referral():
    u = current_user()
    cnt = db().execute("SELECT COUNT(*) c FROM users WHERE referred_by=?", (u["user_id"],)).fetchone()["c"]
    return page("referral", referral_count=cnt)

@app.route("/my/delete/<int:nid>", methods=["POST"])
@login_required
def my_delete_number(nid):
    u = current_user()
    db().execute("UPDATE numbers SET hidden_for_buyer=1 WHERE id=? AND buyer_id=?", (nid, u["user_id"]))
    db().commit()
    flash("تم حذف الرقم من قائمتك.", "success")
    return redirect(url_for("my_numbers_list"))



# ============================================================
# مراقبة الأكواد
# ============================================================
def log_code(user_id, number_id, phone, code, platform):
    try:
        db().execute("INSERT INTO code_logs(user_id, number_id, phone, code, platform, created_at) VALUES(?,?,?,?,?,datetime('now'))",
            (user_id, number_id, phone, code, platform))
        db().commit()
    except Exception as e:
        print("[CODE-LOG] error: " + str(e))


@app.route("/admin/code-monitor")
@admin_required
def admin_code_monitor():
    try:
        db().execute("""CREATE TABLE IF NOT EXISTS code_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            number_id INTEGER,
            phone TEXT,
            code TEXT,
            platform TEXT,
            created_at TEXT DEFAULT (datetime('now'))
        )""")
        db().commit()
    except Exception as e:
        print("[code-monitor] error: " + str(e))
    
    logs = db().execute("""SELECT cl.*, u.username
        FROM code_logs cl
        LEFT JOIN users u ON u.user_id = cl.user_id
        ORDER BY cl.id DESC LIMIT 200""").fetchall()
    
    total_today = db().execute("SELECT COUNT(*) c FROM code_logs WHERE date(created_at) = date('now')").fetchone()["c"]
    total_all = db().execute("SELECT COUNT(*) c FROM code_logs").fetchone()["c"]
    
    cards_html = ""
    for lg in logs:
        platform_lower = str(lg["platform"] or "").lower()
        if "telegram" in platform_lower:
            plt_icon = site_icon("telegram", 16, ico("telegram", 16))
            plt_color = "#06b6d4"
            plt_label = "تيليجرام"
        else:
            plt_icon = site_icon("whatsapp", 16, ico("whatsapp", 16))
            plt_color = "#25d366"
            plt_label = "واتساب"
        
        try:
            ts = lg["created_at"] or ""
            time_only = ts[11:16] if len(ts) > 16 else ""
            date_only = ts[:10] if len(ts) >= 10 else ""
        except:
            time_only = ""
            date_only = ""
        
        username = esc(lg["username"] or ("مستخدم #" + str(lg["user_id"] or "?")))
        phone = esc(lg["phone"] or "-")
        code_val = esc(lg["code"] or "-")
        
        cards_html += (
            '<div style="background:linear-gradient(145deg,var(--card),var(--card2));border:1px solid var(--border);border-right:4px solid ' + plt_color + ';border-radius:14px;padding:14px;margin-bottom:10px;">'
            '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">'
            '<div style="display:inline-flex;align-items:center;gap:6px;padding:3px 10px;font-size:10px;font-weight:800;background:' + plt_color + '15;color:' + plt_color + ';border-radius:20px;border:1px solid ' + plt_color + '30;">'
            + plt_icon + ' ' + plt_label + '</div>'
            '<div style="font-size:11px;color:var(--muted);">' + date_only + ' · ' + time_only + '</div>'
            '</div>'
            '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">'
            '<div style="flex:1;">'
            '<div style="font-size:13px;color:var(--text);font-weight:800;margin-bottom:2px;">' + username + '</div>'
            '<div style="font-size:11px;color:var(--muted);font-family:monospace;direction:ltr;text-align:left;">' + phone + '</div>'
            '</div>'
            '<div style="text-align:left;">'
            '<div style="font-size:10px;color:var(--muted);margin-bottom:2px;">الكود</div>'
            '<div style="font-family:monospace;font-size:18px;font-weight:900;color:var(--success);letter-spacing:2px;direction:ltr;">' + code_val + '</div>'
            '</div></div>'
            '<button onclick="copyText(\'' + code_val + '\', this)" class="btn btn-sm" style="width:100%;padding:8px;font-size:12px;background:rgba(16,185,129,0.15);border:1px solid rgba(16,185,129,0.3);color:var(--success);font-weight:700;display:flex;align-items:center;justify-content:center;gap:6px;">'
            + ico("copy", 14) + ' نسخ الكود</button>'
            '</div>'
        )
    
    if not cards_html:
        cards_html = '<div class="empty" style="padding:40px;text-align:center;color:var(--muted);">لا توجد أكواد مستلمة بعد</div>'
    
    body = (
        '<div class="container" style="max-width:700px;">'
        '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:20px;">'
        '<div class="section-title" style="margin:0;">مراقبة الأكواد</div>'
        '<a href="/admin" class="btn btn-ghost btn-sm">' + ico("arrow-left", 14) + ' رجوع</a>'
        '</div>'
        '<div style="display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-bottom:20px;">'
        '<div class="card" style="text-align:center;padding:16px;">'
        '<div style="font-size:13px;color:var(--muted);margin-bottom:4px;">اليوم</div>'
        '<div style="font-size:28px;font-weight:900;color:var(--primary2);">' + str(total_today) + '</div>'
        '</div>'
        '<div class="card" style="text-align:center;padding:16px;">'
        '<div style="font-size:13px;color:var(--muted);margin-bottom:4px;">الإجمالي</div>'
        '<div style="font-size:28px;font-weight:900;color:var(--success);">' + str(total_all) + '</div>'
        '</div></div>'
        + cards_html +
        '</div>'
    )
    return page("admin_code_monitor", body=body)


@app.route("/admin/code-monitor/clear", methods=["POST"])
@admin_required
def admin_code_monitor_clear():
    try:
        db().execute("DELETE FROM code_logs")
        db().commit()
        flash("تم مسح كل السجلات.", "success")
    except Exception as e:
        flash("خطأ: " + str(e), "error")
    return redirect(url_for("admin_code_monitor"))


@app.route("/dashboard")
@login_required
def dashboard():
    u = current_user()
    nums = db().execute("SELECT * FROM numbers WHERE buyer_id=? AND COALESCE(hidden_for_buyer,0)=0 ORDER BY sold_at DESC", (u["user_id"],)).fetchall()
    deps = db().execute("SELECT * FROM deposits WHERE user_id=? ORDER BY id DESC LIMIT 10", (u["user_id"],)).fetchall()
    return page("dashboard", my_numbers=nums, my_deposits=deps, active="dashboard")

@app.route("/support", methods=["GET", "POST"])
@login_required
def support():
    u = current_user()
    # نبحث عن تذكرة مفتوحة للمستخدم، أو نعمل واحدة
    t = db().execute("SELECT * FROM tickets WHERE user_id=? AND status='open' ORDER BY id DESC LIMIT 1", (u["user_id"],)).fetchone()
    if not t:
        cur = db().execute("INSERT INTO tickets(user_id,subject,message,status) VALUES(?,?,?,'open')",
                           (u["user_id"], "محادثة دعم", ""))
        db().commit()
        tid = cur.lastrowid
        t = db().execute("SELECT * FROM tickets WHERE id=?", (tid,)).fetchone()
    else:
        tid = t["id"]
    
    # لو الرسالة الأصلية لسه مش في ticket_messages، نضيفها
    cnt = db().execute("SELECT COUNT(*) c FROM ticket_messages WHERE ticket_id=?", (tid,)).fetchone()["c"]
    if cnt == 0 and t["message"]:
        db().execute("INSERT INTO ticket_messages(ticket_id, sender, text, created_at) VALUES(?,?,?,?)",
                     (tid, "user", t["message"], t["created_at"]))
        db().commit()
    
    # إرسال رسالة
    if request.method == "POST":
        text = request.form.get("text", "").strip()
        if text:
            db().execute("INSERT INTO ticket_messages(ticket_id, sender, text) VALUES(?,?,?)",
                         (tid, "user", text))
            db().commit()
            _faq_auto_reply(tid, text)
        return redirect(url_for("support"))
    
    # نعلّم رسائل الإدارة كمقروءة (لأن المستخدم فتح الشات)
    db().execute("UPDATE ticket_messages SET is_read=1 WHERE ticket_id=? AND sender='admin' AND is_read=0", (tid,))
    db().commit()
    
    # جلب الرسائل
    msgs = db().execute("SELECT * FROM ticket_messages WHERE ticket_id=? ORDER BY id ASC", (tid,)).fetchall()
    
    msgs_html = ""
    for m in msgs:
        is_user = m["sender"] == "user"
        align = "flex-end" if is_user else "flex-start"
        bg = "linear-gradient(135deg, #6366f1, #8b5cf6)" if is_user else ("linear-gradient(135deg, rgba(6,182,212,.20), rgba(99,102,241,.16))" if _bot_split(m["text"])[0] else "var(--card2)")
        txt_color = "#fff" if is_user else "var(--text)"
        radius = "18px 18px 4px 18px" if is_user else "18px 18px 18px 4px"
        label = "أنت" if is_user else ("المساعد الآلي" if _bot_split(m["text"])[0] else "الدعم")
        ta = "left" if is_user else "right"
        
        # علامة الصح
        read_mark = ""
        if is_user:
            is_read = m["is_read"] if "is_read" in m.keys() else 0
            if is_read:
                # علامتين صح زرقاء
                read_mark = '<span style="display:inline-flex; margin-right:6px; color:#60a5fa;" title="تم القراءة"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><polyline points="18 6 7 17 2 12"/><polyline points="22 6 11 17 8 14"/></svg></span>'
            else:
                # علامة صح واحدة رمادية
                read_mark = '<span style="display:inline-flex; margin-right:6px; color:rgba(255,255,255,0.6);" title="تم الإرسال"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"/></svg></span>'
        
        avatar_small = '<div style="width:22px; height:22px; border-radius:50%; overflow:hidden; flex-shrink:0; display:flex; align-items:center; justify-content:center; mix-blend-mode: screen;">' + site_icon("site_logo", 22, '') + '</div>'
        msgs_html += (
            '<div style="display:flex; justify-content:' + align + '; margin-bottom:12px; padding:0 8px;">'
            '<div style="max-width:80%;">'
            '<div style="display:flex; justify-content:' + ('flex-start' if not is_user else 'flex-end') + '; align-items:center; gap:6px; margin-bottom:4px;">'
            + (avatar_small if not is_user else '') +
            '<div style="font-size:10px; color:var(--muted); text-align:' + ta + ';">' + label + ' · ' + m["created_at"][11:16] + '</div>'
            '</div>'
            '<div style="background:' + bg + '; color:' + txt_color + '; padding:12px 16px; border-radius:' + radius + '; font-size:14px; line-height:1.5; box-shadow:0 2px 8px rgba(0,0,0,0.2); word-wrap:break-word; display:flex; align-items:center; justify-content:space-between; gap:8px;">'
            '<span>' + _bot_text_html(m["text"]) + '</span>' + read_mark +
            '</div>'
            '</div></div>'
        )
    
    if not msgs_html:
        msgs_html = '<div style="text-align:center;padding:40px;color:var(--muted);">لا توجد رسائل بعد. ابدأ المحادثة.</div>'
    
    body = '<div class="container" style="max-width:600px; padding-bottom:20px;">'
    # SUPPORT_BACK_V19
    body += '<div style="display:flex; align-items:center; gap:12px; padding:14px 16px; background:var(--card); border:1px solid var(--border); border-radius:16px; margin-bottom:16px;">'
    body += ('<a href="/chat" aria-label="رجوع" title="رجوع" style="width:42px; height:42px; border-radius:50%; flex-shrink:0; display:flex; align-items:center; justify-content:center; background:var(--bg2); border:1px solid var(--border); color:var(--text); text-decoration:none;">'
             '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12h14M13 6l6 6-6 6"/></svg></a>')
    body += '<div style="width:48px; height:48px; border-radius:50%; overflow:hidden; flex-shrink:0; display:flex; align-items:center; justify-content:center; mix-blend-mode: screen;">' + site_icon("site_logo", 48, '') + '</div>'
    body += '<div style="flex:1;"><div style="font-weight:900; font-size:15px;">الدعم الفني</div>'
    body += '<div style="font-size:11px; color:#10b981; display:flex; align-items:center; gap:4px;">'
    body += '<span style="width:6px; height:6px; background:#10b981; border-radius:50%; display:inline-block; animation:pulse 1.5s infinite;"></span>'
    body += ' متصل الآن</div></div>'
    body += '</div>'
    body += '<div style="background:var(--bg2); border-radius:16px; padding:16px 0; margin-bottom:16px; min-height:350px; max-height:500px; overflow-y:auto;">' + msgs_html + '</div>'
    body += '<form method="POST" style="display:flex; gap:8px;">'
    body += '<input name="text" placeholder="اكتب رسالتك..." required style="flex:1; padding:14px 18px; background:var(--card); color:var(--text); border:1px solid var(--border); border-radius:24px; font-family:inherit; font-size:14px; outline:none;">'
    body += '<button type="submit" class="btn" style="padding:0 20px; border-radius:24px;">' + ico("send", 16) + '</button>'
    body += '</form>'
    body += '</div>'
    body += '<script>var cb = document.querySelector(\'[style*="max-height:500px"]\'); if (cb) cb.scrollTop = cb.scrollHeight;</script>'
    
    try:
        _faq_ensure()
        _topics = db().execute("SELECT id, title FROM support_faq WHERE is_active=1 AND IFNULL(title,'')<>'' ORDER BY id").fetchall()
    except Exception:
        _topics = []
    _faq_css = ('<style>'
        '.faq-strip{position:sticky;bottom:0;display:flex;flex-wrap:nowrap;gap:8px;overflow-x:auto;padding:10px 12px;'
        'background:var(--bg2);border-top:1px solid var(--border);-webkit-overflow-scrolling:touch;scrollbar-width:none}'
        '.faq-strip::-webkit-scrollbar{display:none}'
        '.faq-chip{white-space:nowrap;padding:8px 14px;border-radius:20px;border:1px solid var(--border);'
        'background:var(--card);color:var(--text);font-weight:700;font-size:12px;cursor:pointer;font-family:inherit}'
        '#refreshBtn{display:none !important}.refresh-float-btn-force{bottom:128px !important}'
        'form[style*="align-items:center"] .btn{height:48px;padding:0 18px !important}'
        '</style>')
    if _topics:
        _chips = '<div class="faq-strip">'
        for _t in _topics:
            _chips += ('<form method="POST" action="/support/faq/' + str(_t["id"]) + '" style="margin:0;flex:0 0 auto">'
                       '<button type="submit" class="faq-chip">' + esc(_t["title"]) + '</button></form>')
        _chips += '</div>'
        body = body.replace('</div><form method="POST" style="display:flex; gap:8px;">',
                            _chips + '</div><form method="POST" style="display:flex; gap:8px; align-items:center;">', 1)
    body += _faq_css
    return page("support_chat", body=body, active="support")



@app.route("/support/ticket/<int:tid>")
@login_required
def support_ticket_redirect(tid):
    u = current_user()
    t = db().execute("SELECT id FROM tickets WHERE id=? AND user_id=?", (tid, u["user_id"])).fetchone()
    if not t:
        flash("التذكرة غير موجودة.", "error")
    return redirect(url_for("support"))

@app.route("/support/history")
@login_required
def support_history():
    u = current_user()
    ts = db().execute("SELECT * FROM tickets WHERE user_id=? ORDER BY id DESC", (u["user_id"],)).fetchall()
    
    tickets_html = ""
    for t in ts:
        st_badge = "approved" if t["status"] == "closed" else "pending"
        st_text = "مغلقة" if t["status"] == "closed" else "مفتوحة"
        try:
            last_msg = db().execute("SELECT text FROM ticket_messages WHERE ticket_id=? ORDER BY id DESC LIMIT 1", (t["id"],)).fetchone()
            preview = (last_msg["text"][:60] + "...") if (last_msg and len(last_msg["text"]) > 60) else (last_msg["text"] if last_msg else (t["message"] or ""))
        except Exception:
            preview = t["message"] or ""
        tickets_html += (
            '<a href="/support/ticket/' + str(t["id"]) + '" style="display:flex; align-items:center; gap:12px; padding:16px; background:var(--card); border:1px solid var(--border); border-radius:14px; margin-bottom:10px; text-decoration:none; color:inherit;">'
            '<div style="width:44px; height:44px; border-radius:12px; background:linear-gradient(135deg, rgba(99,102,241,0.2), rgba(6,182,212,0.2)); display:flex; align-items:center; justify-content:center; flex-shrink:0;">' + ico("message", 22) + '</div>'
            '<div style="flex:1; min-width:0;"><div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:4px; gap:8px;">'
            '<div style="font-weight:800; font-size:14px;">#' + str(t["id"]) + ' · ' + esc(t["subject"]) + '</div>'
            '<span class="badge ' + st_badge + '" style="font-size:10px; flex-shrink:0;">' + st_text + '</span></div>'
            '<div style="font-size:12px; color:var(--muted); white-space:nowrap; overflow:hidden; text-overflow:ellipsis;">' + esc(preview) + '</div>'
            '</div></a>'
        )
    if not tickets_html:
        tickets_html = '<div class="empty" style="text-align:center;padding:40px;color:var(--muted);">لا تذاكر بعد</div>'
    
    body = '<div class="container" style="max-width:600px;">'
    body += '<div style="display:flex; align-items:center; gap:10px; margin-bottom:20px;">'
    body += '<a href="/support" class="btn btn-ghost btn-sm">' + ico("arrow-left", 14) + ' رجوع للشات</a>'
    body += '</div>'
    body += '<div class="section-title">سجل التذاكر</div>'
    body += tickets_html
    body += '</div>'
    return page("support_history", body=body, active="support")


@app.route("/store")
def store():
    platform = request.args.get("platform", "").strip()
    # توحيد اسم تيليجرام (يدعم telegram أو Telegram (Session))
    if platform.lower() == "telegram":
        platform = "Telegram (Session)"
    country  = request.args.get("country", "").strip()
    q        = request.args.get("q", "").strip()
    sort     = request.args.get("sort", "new")
    try: pn = max(1, int(request.args.get("p", "1") or 1))
    except ValueError: pn = 1
    per = 12
    # إصلاح: البحث بغض النظر عن حالة الأحرف (Case-Insensitive) للمنصة
    p_filter = platform.lower() if platform else None
    nums = list_available_numbers(p_filter, country or None, q or None, sort, per, (pn-1)*per)
    total = count_available_numbers(p_filter, country or None, q or None)
    total_pages = max(1, (total + per - 1) // per)
    platforms = [r["platform"] for r in db().execute("SELECT DISTINCT platform FROM numbers WHERE status='available'")]
    countries = [r["country"] for r in db().execute("SELECT DISTINCT country FROM numbers WHERE status='available'")]
    return page("store", active="store", numbers=nums, platforms=platforms, countries=countries,
                cur_platform=platform, cur_country=country, cur_q=q, cur_sort=sort,
                page_n=pn, total_pages=total_pages, total=total)


@app.route("/deposit/binance_verify", methods=["POST"])
@login_required
def deposit_binance_verify():
    u = current_user()
    try:
        amt = float(request.form.get("amount", "0"))
        order_id = request.form.get("order_id", "").strip()
    except:
        flash("بيانات غير صالحة", "error"); return redirect(url_for("deposit", method="binance"))
    
    if amt < 0.1:
        flash("الحد الأدنى $0.10", "error"); return redirect(url_for("deposit", method="binance"))
    if not order_id:
        flash("رقم العملية (Order ID) مطلوب.", "error"); return redirect(url_for("deposit", method="binance"))
    
    # التحقق التلقائي
    ok, msg = binance_auto_verify(order_id, amt)
    
    if ok:
        # إضافة الرصيد تلقائياً
        db().execute("INSERT INTO deposits(user_id,method,amount_usd,status,trans_id) VALUES(?,?,?,'approved',?)",
                     (u["user_id"], "binance", amt, order_id))
        db().execute("UPDATE users SET balance=balance+? WHERE user_id=?", (amt, u["user_id"]))
        db().commit()
        flash("تم تأكيد الدفع وإضافة الرصيد تلقائياً!", "success")
        return redirect(url_for("dashboard"))
    else:
        # إذا فشل التحقق، نرسل طلب للإدارة للمراجعة
        db().execute("INSERT INTO deposits(user_id,method,amount_usd,status,trans_id) VALUES(?,?,?,'pending',?)",
                     (u["user_id"], "binance", amt, order_id))
        db().commit()
        flash("لم يتم التحقق التلقائي: " + msg + " - تم إرسال طلبك للإدارة.", "error")
        return redirect(url_for("dashboard"))


import shutil, zipfile
from datetime import datetime as _dt

_BACKUP_PROGRESS_BLOCK = r'''<div id="bkOverlay" style="display:none;position:fixed;inset:0;background:rgba(0,0,0,0.55);z-index:9999;align-items:center;justify-content:center;padding:20px;">
  <div style="width:100%;max-width:360px;background:var(--card);border:1px solid var(--border);border-radius:16px;padding:20px;box-shadow:0 10px 40px rgba(0,0,0,0.5);">
    <div style="display:flex;align-items:center;gap:10px;margin-bottom:16px;">
      <svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="#818cf8" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>
      <div style="font-weight:800;color:var(--text);font-size:15px;">جاري تحميل النسخة الاحتياطية</div>
    </div>
    <div style="height:10px;background:var(--bg2);border-radius:999px;overflow:hidden;border:1px solid var(--border);">
      <div id="bkBar" style="height:100%;width:0%;background:linear-gradient(90deg,#6366f1,#06b6d4);border-radius:999px;transition:width 0.2s ease;"></div>
    </div>
    <div style="display:flex;justify-content:space-between;margin-top:10px;font-size:12px;color:var(--muted);direction:ltr;">
      <span id="bkPct">0%</span><span id="bkSize">0.00 MB</span>
    </div>
  </div>
</div>
<script>
(function() {
  function mb(bytes) { return (bytes / 1048576).toFixed(2) + ' MB'; }
  function showBk(show) {
    var o = document.getElementById('bkOverlay');
    if (o) o.style.display = show ? 'flex' : 'none';
  }
  function setBk(loaded, total) {
    var bar = document.getElementById('bkBar');
    var pct = document.getElementById('bkPct');
    var sz = document.getElementById('bkSize');
    if (!bar) return;
    if (total > 0) {
      var p = Math.min(100, Math.round(loaded * 100 / total));
      bar.style.width = p + '%';
      pct.textContent = p + '%';
      sz.textContent = mb(loaded) + ' / ' + mb(total);
    } else {
      bar.style.width = '100%';
      pct.textContent = '';
      sz.textContent = mb(loaded);
    }
  }
  function downloadBackup(url) {
    showBk(true);
    setBk(0, 0);
    fetch(url, { credentials: 'same-origin' }).then(function(r) {
      if (!r.ok || !r.body) { throw new Error('HTTP ' + r.status); }
      var total = parseInt(r.headers.get('Content-Length') || '0', 10);
      var reader = r.body.getReader();
      var chunks = [];
      var loaded = 0;
      function pump() {
        return reader.read().then(function(res) {
          if (res.done) return;
          chunks.push(res.value);
          loaded += res.value.length;
          setBk(loaded, total);
          return pump();
        });
      }
      return pump().then(function() {
        return new Blob(chunks, { type: 'application/zip' });
      });
    }).then(function(blob) {
      var a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = 'matari_backup.zip';
      document.body.appendChild(a);
      a.click();
      setTimeout(function() { URL.revokeObjectURL(a.href); a.remove(); }, 3000);
      setBk(1, 1);
      setTimeout(function() { showBk(false); }, 600);
    }).catch(function(e) {
      showBk(false);
      console.log('فشل تحميل النسخة الاحتياطية', e);
      prompt('تعذر التحميل المباشر. افتح الرابط في المتصفح:', location.origin + url);
    });
  }
  document.querySelectorAll('a[href="/admin/backup/download"]').forEach(function(a) {
    a.addEventListener('click', function(ev) {
      ev.preventDefault();
      downloadBackup(a.getAttribute('href'));
    });
  });
})();
</script>'''

@app.route("/admin/backup/download")
@admin_required
def admin_backup_download():
    try:
        import os, zipfile
        from datetime import datetime
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_filename = f"backup_matari_{ts}.zip"
        
        with zipfile.ZipFile(backup_filename, "w", zipfile.ZIP_DEFLATED) as zf:
            # إضافة قاعدة البيانات
            if os.path.exists(DB_PATH):
                zf.write(DB_PATH, "matari.db")
            # إضافة ملف web.py
            if os.path.exists(os.path.join(BASE_DIR, "web.py")):
                zf.write(os.path.join(BASE_DIR, "web.py"), "web.py")
            # إضافة مجلد static لو موجود
            static_dir = os.path.join(BASE_DIR, "static")
            if os.path.exists(static_dir):
                for root, dirs, files in os.walk(static_dir):
                    for file in files:
                        file_path = os.path.join(root, file)
                        zf.write(file_path, os.path.relpath(file_path, BASE_DIR))
        
        from flask import send_file
        return send_file(backup_filename, as_attachment=True, download_name=backup_filename)
    except Exception as e:
        flash(f"فشل إنشاء النسخة الاحتياطية: {str(e)}", "error")
        return redirect(url_for("admin_settings"))

@app.route("/admin/backup/restore", methods=["GET", "POST"])
@admin_required
def admin_backup_restore():
    if request.method == "POST":
        if "backup_file" not in request.files:
            flash("لم يتم رفع ملف.", "error")
            return redirect(url_for("admin_backup_restore"))
        file = request.files["backup_file"]
        if file.filename == "":
            flash("لم يتم اختيار ملف.", "error")
            return redirect(url_for("admin_backup_restore"))
        
        if not file.filename.endswith(".zip"):
            flash("الرجاء رفع ملف ZIP فقط.", "error")
            return redirect(url_for("admin_backup_restore"))
        
        try:
            import os, zipfile, shutil
            from datetime import datetime
            
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            temp_zip = "temp_restore_" + ts + ".zip"
            file.save(temp_zip)
            
            # فك الـ ZIP في مجلد مؤقت
            temp_dir = "temp_restore_" + ts
            os.makedirs(temp_dir, exist_ok=True)
            with zipfile.ZipFile(temp_zip, "r") as zf:
                zf.extractall(temp_dir)
            os.remove(temp_zip)
            
            # البحث عن matari.db في الملف
            db_source = None
            for root, dirs, files in os.walk(temp_dir):
                for fname in files:
                    if fname == "matari.db":
                        db_source = os.path.join(root, fname)
                        break
                if db_source:
                    break
            
            if not db_source:
                # مفيش داتابيز في الملف، نستخرج باقي الملفات (static، web.py)
                for root, dirs, files in os.walk(temp_dir):
                    for fname in files:
                        src = os.path.join(root, fname)
                        rel_path = os.path.relpath(src, temp_dir)
                        if rel_path.startswith("static/") or rel_path == "web.py":
                            dst_dir = os.path.dirname(rel_path)
                            if dst_dir:
                                os.makedirs(dst_dir, exist_ok=True)
                            shutil.copy2(src, rel_path)
                shutil.rmtree(temp_dir, ignore_errors=True)
                flash("تمت استعادة الملفات (بدون داتابيز). الداتابيز الحالية لم تتأثر.", "success")
                return redirect(url_for("admin_settings"))
            
            # نسخة أمان من الداتابيز الحالية
            if os.path.exists(DB_PATH):
                shutil.copy(DB_PATH, "pre_restore_" + ts + ".db")
            
            # نسخ الداتابيز الجديدة
            shutil.copy(db_source, DB_PATH)
            print("[RESTORE] Database copied from backup.")
            
            # ⚠️ الأهم: إصلاح تلقائي بعد الاستعادة
            try:
                auto_fix_db()
                print("[RESTORE] auto_fix_db applied after restore.")
            except Exception as e:
                print("[RESTORE] auto_fix error: " + str(e))
            
            # استعادة باقي الملفات (static، web.py) لو موجودة
            for root, dirs, files in os.walk(temp_dir):
                for fname in files:
                    src = os.path.join(root, fname)
                    rel_path = os.path.relpath(src, temp_dir)
                    if rel_path.startswith("static/"):
                        dst_dir = os.path.dirname(rel_path)
                        if dst_dir:
                            os.makedirs(dst_dir, exist_ok=True)
                        shutil.copy2(src, rel_path)
            
            # مسح المجلد المؤقت
            shutil.rmtree(temp_dir, ignore_errors=True)
            
            flash("تمت استعادة البيانات بنجاح + إصلاح الداتابيز تلقائياً! السيرفر هيعيد التشغيل خلال ثانيتين...", "success")
            
            # إعادة تشغيل السيرفر
            import threading, sys
            def restart():
                import time
                time.sleep(2)
                if not os.environ.get("RENDER"):  # على Render يعيد المنصة تشغيل الخدمة بنفسها
                    os.execl(sys.executable, sys.executable, os.path.join(BASE_DIR, "web.py"))
            threading.Thread(target=restart, daemon=True).start()
            
            return redirect(url_for("admin_settings"))
            
        except Exception as e:
            flash("فشل الاستعادة: " + str(e), "error")
            return redirect(url_for("admin_backup_restore"))

    body = f'''<div class="container" style="max-width:600px">
        <div class="section-title">استعادة نسخة احتياطية</div>
        <a href="/admin" class="btn btn-ghost btn-sm" style="margin-bottom:20px">رجوع</a>
        <div class="card" style="border-color:var(--warning);">
            <div style="background:rgba(245,158,11,0.1); padding:16px; border-radius:12px; margin-bottom:20px; color:var(--warn); font-size:14px; line-height:1.6;">
                <b>⚠️ تحذير:</b><br>
                الاستعادة ستستبدل الداتابيز الحالية بداتابيز الملف المرفوع. سيتم إصلاح الأعمدة الناقصة تلقائياً بعد الاستعادة.
            </div>
            <form method="POST" enctype="multipart/form-data" id="restoreForm" onsubmit="return handleRestore(event)">
                <div class="field">
                    <label>ملف النسخة الاحتياطية (ZIP)</label>
                    <input type="file" name="backup_file" id="backupFileInput" accept=".zip" required style="padding:12px; background:var(--bg2); color:var(--text); border:1px solid var(--border); border-radius:10px; width:100%;">
                </div>
                <button class="form-btn" id="restoreBtn" style="background:var(--danger);">استعادة النسخة الآن</button>
            </form>
            
            <div id="restoreProgressBox" style="display:none; margin-top:20px;">
                <div style="display:flex; justify-content:space-between; margin-bottom:8px; font-size:13px; color:var(--text);">
                    <span>جاري رفع الملف...</span>
                    <span id="restorePct">0%</span>
                </div>
                <div style="height:12px; background:var(--bg2); border-radius:999px; overflow:hidden; border:1px solid var(--border);">
                    <div id="restoreBar" style="height:100%; width:0%; background:linear-gradient(90deg, #6366f1, #06b6d4); border-radius:999px; transition:width 0.2s;"></div>
                </div>
                <div style="margin-top:8px; font-size:12px; color:var(--muted); text-align:center;">
                    <span id="restoreSize">0.00 MB</span> / <span id="restoreTotal">0.00 MB</span>
                </div>
            </div>
        </div>
    </div>'''
    body += '''
    <script>
    function handleRestore(e) {
        e.preventDefault();
        var fileInput = document.getElementById("backupFileInput");
        if (!fileInput.files.length) { alert("اختر ملف"); return false; }
        var file = fileInput.files[0];
        if (!confirm("هل أنت متأكد؟ سيتم استبدال البيانات!")) return false;
        document.getElementById("restoreProgressBox").style.display = "block";
        document.getElementById("restoreTotal").textContent = (file.size / 1048576).toFixed(2) + " MB";
        document.getElementById("restoreBtn").disabled = true;
        document.getElementById("restoreBtn").textContent = "جاري الرفع...";
        var formData = new FormData();
        formData.append("backup_file", file);
        var xhr = new XMLHttpRequest();
        xhr.open("POST", "/admin/backup/restore", true);
        xhr.upload.onprogress = function(ev) {
            if (ev.lengthComputable) {
                var pct = Math.round((ev.loaded / ev.total) * 100);
                document.getElementById("restorePct").textContent = pct + "%";
                document.getElementById("restoreBar").style.width = pct + "%";
                document.getElementById("restoreSize").textContent = (ev.loaded / 1048576).toFixed(2) + " MB";
            }
        };
        xhr.onload = function() {
            if (xhr.status === 200) {
                document.getElementById("restoreBar").style.width = "100%";
                document.getElementById("restorePct").textContent = "100%";
                setTimeout(function() { window.location.href = "/admin/settings"; }, 1500);
            } else {
                alert("فشل الرفع");
                document.getElementById("restoreBtn").disabled = false;
                document.getElementById("restoreBtn").textContent = "استعادة النسخة الآن";
            }
        };
        xhr.send(formData);
        return false;
    }
    </script>
    '''
    return page("admin_backup_restore", body=body)


@app.route("/admin/notifications", methods=["GET", "POST"])
@admin_required
def admin_notifications():
    if request.method == "POST":
        action = request.form.get("action")
        if action == "add":
            text = request.form.get("text", "").strip()
            level = request.form.get("level", "info")
            t_color = request.form.get("text_color", "#e8e8f5")
            f_size = request.form.get("font_size", "15px")
            icon = request.form.get("icon", "bell")
            if text:
                btn_url = request.form.get("btn_url", "").strip()
                btn_text = request.form.get("btn_text", "").strip()
                db().execute("UPDATE announcements SET is_active=0")
                db().execute("INSERT INTO announcements(text, level, text_color, font_size, icon, btn_text, btn_url, is_active) VALUES(?,?,?,?,?,?,?,1)", 
                             (text, level, t_color, f_size, icon, btn_text, btn_url))
                db().commit()
                flash("تم نشر الإشعار!", "success")
        elif action in ("delete", "delete_all"):
            db().execute("DELETE FROM announcements")
            db().commit()
            flash("تم مسح الكل.", "success")
        return redirect(url_for("admin_notifications"))

    history = db().execute("SELECT * FROM announcements ORDER BY id DESC").fetchall()
    hist_html = ""
    for h in history:
        c = "#6366f1" if h["level"] == "info" else ("#10b981" if h["level"] == "success" else "#ef4444")
        hist_html += '<div style="padding:12px;background:var(--bg2);border-radius:10px;margin-bottom:8px;border-right:4px solid ' + c + ';">'
        hist_html += '<div style="font-size:14px;">' + str(h["text"]) + '</div>'
        hist_html += '<div style="font-size:10px;color:var(--muted);">' + str(h["created_at"])[:10] + '</div>'
        hist_html += '</div>'
    if not hist_html:
        hist_html = '<div style="color:var(--muted);text-align:center;">لا يوجد إشعارات سابقة</div>'

    body = '<div class="container" style="max-width:600px">'
    body += '<div class="section-title">إدارة الإشعارات</div>'
    body += '<a href="/admin" class="btn btn-ghost btn-sm" style="margin-bottom:20px">رجوع</a>'
    
    body += '<div class="card" style="margin-bottom:24px; background:linear-gradient(145deg, var(--card), var(--card2));">'
    body += '<form method="POST" id="notifForm">'
    body += '<input type="hidden" name="action" value="add">'
    body += '<input type="hidden" name="text_color" value="#e8e8f5">'
    body += '<input type="hidden" name="font_size" value="15px">'
    
    body += '<div class="field">'
    body += '<label style="font-weight:800; color:var(--primary2); margin-bottom:10px; display:block;">محرر الإشعار (حدد النص، ثم اضغط الزر)</label>'
    
    # أدوات التنسيق
    body += '<div style="display:flex; flex-wrap:wrap; gap:6px; margin-bottom:10px; background:rgba(0,0,0,0.2); padding:8px; border-radius:12px; border:1px solid var(--border);">'
    
    # أزرار التنسيق النصي
    body += '<button type="button" onclick="insertCode(\'[b]\', \'[/b]\')" title="عريض" style="width:36px; height:36px; border-radius:8px; background:var(--bg2); border:1px solid var(--border); color:var(--text); cursor:pointer; font-weight:900; font-size:14px;">B</button>'
    body += '<button type="button" onclick="insertCode(\'[u]\', \'[/u]\')" title="تسطير" style="width:36px; height:36px; border-radius:8px; background:var(--bg2); border:1px solid var(--border); color:var(--text); cursor:pointer; text-decoration:underline; font-size:14px;">U</button>'
    body += '<button type="button" onclick="insertCode(\'[big]\', \'[/big]\')" title="تكبير" style="width:36px; height:36px; border-radius:8px; background:var(--bg2); border:1px solid var(--border); color:var(--text); cursor:pointer; font-size:18px;">A+</button>'
    
    # أزرار الألوان
    colors = [
        ("[red]", "[/red]", "#ef4444", "أحمر"),
        ("[green]", "[/green]", "#10b981", "أخضر"),
        ("[gold]", "[/gold]", "#fbbf24", "أصفر"),
        ("[blue]", "[/blue]", "#818cf8", "بنفسجي"),
        ("[cyan]", "[/cyan]", "#06b6d4", "سماوي")
    ]
    for code_open, code_close, c_hex, c_name in colors:
        body += '<button type="button" onclick="insertCode(\'' + code_open + '\', \'' + code_close + '\')" title="' + c_name + '" style="width:32px; height:32px; border-radius:50%; background:' + c_hex + '; border:2px solid var(--border); cursor:pointer;"></button>'
    
    # أزرار الأيقونات المدمجة (وسط النص)
    body += '<button type="button" onclick="insertText(\'[icon-heart]\')" title="قلب" style="width:36px; height:36px; border-radius:8px; background:var(--bg2); border:1px solid var(--border); color:#ef4444; cursor:pointer; display:flex; align-items:center; justify-content:center;"><svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor"><path d="M20.84 4.61a5.5 5.5 0 0 0-7.78 0L12 5.67l-1.06-1.06a5.5 5.5 0 0 0-7.78 7.78l1.06 1.06L12 21.23l7.78-7.78 1.06-1.06a5.5 5.5 0 0 0 0-7.78z"/></svg></button>'
    body += '<button type="button" onclick="insertText(\'[icon-star]\')" title="نجمة" style="width:36px; height:36px; border-radius:8px; background:var(--bg2); border:1px solid var(--border); color:#fbbf24; cursor:pointer; display:flex; align-items:center; justify-content:center;"><svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor"><polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2"/></svg></button>'
    body += '<button type="button" onclick="insertText(\'[icon-bell]\')" title="جرس" style="width:36px; height:36px; border-radius:8px; background:var(--bg2); border:1px solid var(--border); color:#818cf8; cursor:pointer; display:flex; align-items:center; justify-content:center;"><svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor"><path d="M18 8A6 6 0 0 0 6 8c0 7-3 9-3 9h18s-3-2-3-9"/><path d="M13.73 21a2 2 0 0 1-3.46 0"/></svg></button>'
    body += '<button type="button" onclick="insertText(\'[icon-fire]\')" title="نار" style="width:36px; height:36px; border-radius:8px; background:var(--bg2); border:1px solid var(--border); color:#f97316; cursor:pointer; display:flex; align-items:center; justify-content:center;"><svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor"><path d="M8.5 14.5A2.5 2.5 0 0 0 11 12c0-1.38-.5-2-1-3-1.072-2.143-.224-4.054 2-6 .5 2.5 2 4.9 4 6.5 2 1.6 3 3.5 3 5.5a7 7 0 1 1-14 0c0-1.153.433-2.294 1-3a2.5 2.5 0 0 0 2.5 2.5z"/></svg></button>'
    
    body += '</div>'
    
    body += '<textarea name="text" id="notifText" rows="6" required placeholder="اكتب إشعارك هنا..." style="width:100%; padding:14px; background:var(--bg2); color:var(--text); border:1.5px solid var(--border); border-radius:12px; font-family:inherit; font-size:15px; resize:vertical;"></textarea>'
    body += '</div>'
    
    # خانات الرابط ونص الزر
    body += '<div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-bottom:10px;">'
    body += '<div class="field" style="margin:0;">'
    body += '<label style="font-size:11px;font-weight:700;color:var(--muted);margin-bottom:4px;display:block;">نص الزر (اختياري)</label>'
    body += '<input name="btn_text" placeholder="تسوق الآن" style="width:100%;padding:10px;background:var(--bg2);color:var(--text);border:1px solid var(--border);border-radius:8px;font-family:inherit;font-size:13px;">'
    body += '</div>'
    body += '<div class="field" style="margin:0;">'
    body += '<label style="font-size:11px;font-weight:700;color:var(--muted);margin-bottom:4px;display:block;">رابط الزر (اختياري)</label>'
    body += '<input name="btn_url" placeholder="/store" style="width:100%;padding:10px;background:var(--bg2);color:var(--text);border:1px solid var(--border);border-radius:8px;font-family:monospace;font-size:13px;direction:ltr;">'
    body += '</div>'
    body += '</div>'
    
    # لون التمييز (بدون قسم الأيقونات القديم)
    body += '<div class="field">'
    body += '<label style="font-size:12px; font-weight:700; color:var(--muted); margin-bottom:6px; display:block;">لون التمييز (للإشعار نفسه)</label>'
    body += '<select name="level" style="width:100%; height:40px; background:var(--bg2); color:var(--text); border:1px solid var(--border); border-radius:8px; padding:0 10px; font-family:inherit;">'
    body += '<option value="info">بنفسجي (معلومة)</option>'
    body += '<option value="success">أخضر (نجاح)</option>'
    body += '<option value="error">أحمر (خطأ)</option>'
    body += '</select></div>'
    
    # معاينة مباشرة
    body += '<div class="field">'
    body += '<label style="font-size:12px; font-weight:700; color:var(--muted); margin-bottom:6px; display:block;">معاينة مباشرة (شكل الإشعار النهائي)</label>'
    body += '<div id="previewBox" style="background:linear-gradient(145deg, var(--card), var(--card2)); padding:16px; border-radius:12px; border:1px solid var(--border); min-height:60px; color:#e8e8f5; font-size:14px; line-height:1.8; border-right:4px solid #6366f1;">'
    body += '<div style="font-size:12px; font-weight:800; color:#6366f1; margin-bottom:6px;">إشعار الإدارة</div>'
    body += '<div id="previewContent" style="color:#e8e8f5;">اكتب النص فوق عشان تشوف المعاينة...</div>'
    body += '</div></div>'
    
    # القوالب الجاهزة (أزرار صغيرة)
    body += '<div class="field">'
    body += '<label style="font-size:12px; font-weight:700; color:var(--muted); margin-bottom:8px; display:block;">قوالب جاهزة (اضغط للتحميل)</label>'
    body += '<div style="display:flex; flex-wrap:wrap; gap:6px;">'
    body += '<button type="button" onclick="loadTemplate(WA_TPL)" style="padding:8px 14px;background:rgba(37,211,102,0.15);border:1px solid #25D366;border-radius:8px;color:#25D366;cursor:pointer;font-weight:700;font-size:12px;">واتساب</button>'
    body += '<button type="button" onclick="loadTemplate(TG_TPL)" style="padding:8px 14px;background:rgba(6,182,212,0.15);border:1px solid #06b6d4;border-radius:8px;color:#06b6d4;cursor:pointer;font-weight:700;font-size:12px;">تيليجرام</button>'
    body += '<button type="button" onclick="loadTemplate(LIM_TPL)" style="padding:8px 14px;background:rgba(239,68,68,0.15);border:1px solid #ef4444;border-radius:8px;color:#ef4444;cursor:pointer;font-weight:700;font-size:12px;">عرض محدود</button>'
    body += '<button type="button" onclick="loadTemplate(WEL_TPL)" style="padding:8px 14px;background:rgba(129,140,248,0.15);border:1px solid #818cf8;border-radius:8px;color:#818cf8;cursor:pointer;font-weight:700;font-size:12px;">ترحيبي</button>'
    body += '<button type="button" onclick="loadTemplate(DEP_TPL)" style="padding:8px 14px;background:rgba(251,191,36,0.15);border:1px solid #fbbf24;border-radius:8px;color:#fbbf24;cursor:pointer;font-weight:700;font-size:12px;">شحن رصيد</button>'
    body += '<button type="button" onclick="loadTemplate(MNT_TPL)" style="padding:8px 14px;background:rgba(239,68,68,0.15);border:1px solid #ef4444;border-radius:8px;color:#ef4444;cursor:pointer;font-weight:700;font-size:12px;">صيانة</button>'
    body += '</div></div>'

    body += '<button type="submit" class="form-btn" style="padding:14px; font-size:15px; margin-top:10px;">نشر الإشعار الآن</button>'
    body += '</form></div>'
    
    body += '<div class="card">'
    body += '<div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:16px;">'
    body += '<h3 style="font-size:16px; margin:0;">الإشعارات السابقة (' + str(len(history)) + ')</h3>'
    body += '<form method="POST" style="margin:0;"><input type="hidden" name="action" value="delete_all"><button class="btn btn-sm" style="background:var(--danger); padding:6px 12px; font-size:11px;">مسح الكل</button></form>'
    body += '</div>'
    body += hist_html
    body += '</div></div>'
    
    body += """
    <script>
    function insertCode(openCode, closeCode) {
        var ta = document.getElementById('notifText');
        var start = ta.selectionStart;
        var end = ta.selectionEnd;
        var text = ta.value;
        if (start === end) {
            ta.value = text.substring(0, start) + openCode + 'النص' + closeCode + text.substring(end);
            ta.focus();
            ta.setSelectionRange(start + openCode.length, start + openCode.length + 4);
        } else {
            var selected = text.substring(start, end);
            ta.value = text.substring(0, start) + openCode + selected + closeCode + text.substring(end);
            ta.focus();
            ta.setSelectionRange(start + openCode.length, start + openCode.length + selected.length);
        }
    }
    function insertText(txt) {
        var ta = document.getElementById('notifText');
        var start = ta.selectionStart;
        ta.value = ta.value.substring(0, start) + txt + ta.value.substring(ta.selectionEnd);
        ta.focus();
        ta.setSelectionRange(start + txt.length, start + txt.length);
        updatePreview();
    }
    
    function renderBBCode(text) {
        if (!text) return '';
        var t = text;
        t = t.replace(/\[b\]/g, '<b>').replace(/\[\/b\]/g, '</b>');
        t = t.replace(/\[u\]/g, '<u>').replace(/\[\/u\]/g, '</u>');
        t = t.replace(/\[big\]/g, "<span style='font-size:20px;'>").replace(/\[\/big\]/g, '</span>');
        t = t.replace(/\[red\]/g, "<span style='color:#ef4444;font-weight:700;'>").replace(/\[\/red\]/g, '</span>');
        t = t.replace(/\[green\]/g, "<span style='color:#10b981;font-weight:700;'>").replace(/\[\/green\]/g, '</span>');
        t = t.replace(/\[gold\]/g, "<span style='color:#fbbf24;font-weight:700;'>").replace(/\[\/gold\]/g, '</span>');
        t = t.replace(/\[blue\]/g, "<span style='color:#818cf8;font-weight:700;'>").replace(/\[\/blue\]/g, '</span>');
        t = t.replace(/\[cyan\]/g, "<span style='color:#06b6d4;font-weight:700;'>").replace(/\[\/cyan\]/g, '</span>');
        t = t.replace(/\[icon-whatsapp\]/g, "<svg width='18' height='18' viewBox='0 0 24 24' fill='#25D366' style='display:inline-block;vertical-align:middle;margin:0 4px;'><path d='M17.472 14.382c-.297-.149-1.758-.867-2.03-.967-.273-.099-.471-.148-.67.15-.197.297-.767.966-.94 1.164-.173.199-.347.223-.644.075-.297-.15-1.255-.463-2.39-1.475-.883-.788-1.48-1.761-1.653-2.059-.173-.297-.018-.458.13-.606.134-.133.298-.347.446-.52.149-.174.198-.298.298-.497.099-.198.05-.371-.025-.52-.075-.149-.669-1.612-.916-2.207-.242-.579-.487-.5-.669-.51-.173-.008-.371-.01-.57-.01-.198 0-.52.074-.792.372-.272.297-1.04 1.016-1.04 2.479 0 1.462 1.065 2.875 1.213 3.074.149.198 2.096 3.2 5.077 4.487.709.306 1.262.489 1.694.625.712.227 1.36.195 1.871.118.571-.085 1.758-.719 2.006-1.413.248-.694.248-1.289.173-1.413-.074-.124-.272-.198-.57-.347m-5.421 7.403h-.004a9.87 9.87 0 01-5.031-1.378l-.361-.214-3.741.982.998-3.648-.235-.374a9.86 9.86 0 01-1.51-5.26c.001-5.45 4.436-9.884 9.888-9.884 2.64 0 5.122 1.03 6.988 2.898a9.825 9.825 0 012.893 6.994c-.003 5.45-4.437 9.884-9.885 9.884m8.413-18.297A11.815 11.815 0 0012.05 0C5.495 0 .16 5.335.157 11.892c0 2.096.547 4.142 1.588 5.945L.057 24l6.305-1.654a11.882 11.882 0 005.683 1.448h.005c6.554 0 11.89-5.335 11.893-11.893a11.821 11.821 0 00-3.48-8.413z'/></svg>");
        return t;
    }
    
    function updatePreview() {
        var ta = document.getElementById('notifText');
        var preview = document.getElementById('previewContent');
        if (preview) {
            var txt = ta.value.trim();
            if (!txt) {
                preview.innerHTML = 'اكتب النص فوق عشان تشوف المعاينة...';
            } else {
                preview.innerHTML = renderBBCode(txt);
            }
        }
    }
    
    function loadTemplate(html) {
        var ta = document.getElementById('notifText');
        ta.value = html;
        updatePreview();
        ta.focus();
    }
    function loadTemplate(html) {
        var ta = document.getElementById('notifText');
        ta.value = html;
        updatePreview();
        ta.focus();
    }
    
    var WA_TPL = '<div style="display:flex;align-items:center;justify-content:center;gap:8px;margin-bottom:8px;"><svg width="22" height="22" viewBox="0 0 24 24" fill="#25D366"><path d="M17.472 14.382c-.297-.149-1.758-.867-2.03-.967-.273-.099-.471-.148-.67.15-.197.297-.767.966-.94 1.164-.173.199-.347.223-.644.075-.297-.15-1.255-.463-2.39-1.475-.883-.788-1.48-1.761-1.653-2.059-.173-.297-.018-.458.13-.606.134-.133.298-.347.446-.52.149-.174.198-.298.298-.497.099-.198.05-.371-.025-.52-.075-.149-.669-1.612-.916-2.207-.242-.579-.487-.5-.669-.51-.173-.008-.371-.01-.57-.01-.198 0-.52.074-.792.372-.272.297-1.04 1.016-1.04 2.479 0 1.462 1.065 2.875 1.213 3.074.149.198 2.096 3.2 5.077 4.487.709.306 1.262.489 1.694.625.712.227 1.36.195 1.871.118.571-.085 1.758-.719 2.006-1.413.248-.694.248-1.289.173-1.413-.074-.124-.272-.198-.57-.347m-5.421 7.403h-.004a9.87 9.87 0 01-5.031-1.378l-.361-.214-3.741.982.998-3.648-.235-.374a9.86 9.86 0 01-1.51-5.26c.001-5.45 4.436-9.884 9.888-9.884 2.64 0 5.122 1.03 6.988 2.898a9.825 9.825 0 012.893 6.994c-.003 5.45-4.437 9.884-9.885 9.884m8.413-18.297A11.815 11.815 0 0012.05 0C5.495 0 .16 5.335.157 11.892c0 2.096.547 4.142 1.588 5.945L.057 24l6.305-1.654a11.882 11.882 0 005.683 1.448h.005c6.554 0 11.89-5.335 11.893-11.893a11.821 11.821 0 00-3.48-8.413z"/></svg><b style="color:#10b981;font-size:18px;">عرض واتساب خاص</b></div><hr style="border:none;border-top:1px dashed #6366f1;margin:6px 0;"><div style="display:flex;justify-content:space-between;padding:4px 0;"><span style="color:#fbbf24;font-weight:800;">🇾🇪 اليمن</span><span style="color:#06b6d4;">1.50$</span></div><div style="display:flex;justify-content:space-between;padding:4px 0;"><span style="color:#fbbf24;font-weight:800;">🇪🇬 مصر</span><span style="color:#06b6d4;">2.00$</span></div><div style="display:flex;justify-content:space-between;padding:4px 0;"><span style="color:#fbbf24;font-weight:800;">🇸🇦 السعودية</span><span style="color:#06b6d4;">3.00$</span></div><hr style="border:none;border-top:1px dashed #6366f1;margin:6px 0;"><div style="text-align:center;margin-top:8px;"><a href="#" style="display:inline-block;padding:8px 20px;background:linear-gradient(135deg,#10b981,#059669);color:#fff;font-weight:900;font-size:13px;border-radius:20px;text-decoration:none;box-shadow:0 4px 12px rgba(16,185,129,0.4);">تواصل معنا الآن</a></div>';
    var TG_TPL = '<div style="display:flex;align-items:center;justify-content:center;gap:8px;margin-bottom:8px;"><svg width="22" height="22" viewBox="0 0 24 24" fill="#0088cc"><path d="M12 0C5.373 0 0 5.373 0 12s5.373 12 12 12 12-5.373 12-12S18.627 0 12 0zm5.562 8.161c-.18 1.897-.962 6.502-1.359 8.627-.168.9-.5 1.201-.82 1.23-.697.064-1.226-.461-1.901-.903-1.056-.692-1.653-1.123-2.678-1.798-1.185-.781-.417-1.21.258-1.911.177-.184 3.247-2.977 3.307-3.23.007-.032.014-.15-.056-.212s-.174-.041-.249-.024c-.106.024-1.793 1.14-5.061 3.345-.48.33-.913.49-1.302.48-.428-.008-1.252-.241-1.865-.44-.752-.245-1.349-.374-1.297-.789.027-.216.325-.437.893-.663 3.498-1.524 5.83-2.529 6.998-3.014 3.332-1.386 4.025-1.627 4.476-1.635.099-.002.321.023.465.14a.506.506 0 01.171.325c.016.093.036.306.02.472z"/></svg><b style="color:#06b6d4;font-size:18px;">عرض تيليجرام خاص</b></div><hr style="border:none;border-top:1px dashed #06b6d4;margin:6px 0;"><div style="display:flex;justify-content:space-between;padding:4px 0;"><span style="color:#fbbf24;font-weight:800;">🇾🇪 اليمن</span><span style="color:#06b6d4;">2.00$</span></div><div style="display:flex;justify-content:space-between;padding:4px 0;"><span style="color:#fbbf24;font-weight:800;">🇮🇶 العراق</span><span style="color:#06b6d4;">2.50$</span></div><div style="display:flex;justify-content:space-between;padding:4px 0;"><span style="color:#fbbf24;font-weight:800;">🇹🇷 تركيا</span><span style="color:#06b6d4;">3.50$</span></div><hr style="border:none;border-top:1px dashed #06b6d4;margin:6px 0;"><div style="text-align:center;margin-top:8px;"><a href="#" style="display:inline-block;padding:8px 20px;background:linear-gradient(135deg,#06b6d4,#3b82f6);color:#fff;font-weight:900;font-size:13px;border-radius:20px;text-decoration:none;box-shadow:0 4px 12px rgba(6,182,212,0.4);">تواصل معنا الآن</a></div>';
    var LIM_TPL = '<div style="text-align:center;margin-bottom:8px;"><svg width="24" height="24" viewBox="0 0 24 24" fill="#ef4444"><path d="M8.5 14.5A2.5 2.5 0 0 0 11 12c0-1.38-.5-2-1-3-1.072-2.143-.224-4.054 2-6 .5 2.5 2 4.9 4 6.5 2 1.6 3 3.5 3 5.5a7 7 0 1 1-14 0c0-1.153.433-2.294 1-3a2.5 2.5 0 0 0 2.5 2.5z"/></svg><b style="color:#ef4444;font-size:18px;">عرض محدود!</b></div><div style="text-align:center;margin-bottom:8px;color:#e8e8f5;font-size:14px;line-height:1.6;">خصم <b style="color:#fbbf24;font-size:20px;">20%</b> على جميع الأرقام<br>لفترة محدودة جداً</div><hr style="border:none;border-top:1px dashed #ef4444;margin:6px 0;"><div style="text-align:center;margin-top:8px;"><a href="#" style="display:inline-block;padding:10px 24px;background:linear-gradient(135deg,#ef4444,#b91c1c);color:#fff;font-weight:900;font-size:14px;border-radius:20px;text-decoration:none;box-shadow:0 4px 12px rgba(239,68,68,0.4);">احصل على العرض الآن</a></div>';
    var WEL_TPL = '<div style="text-align:center;margin-bottom:8px;"><b style="color:#818cf8;font-size:20px;">مرحباً بك في متجر مطري</b></div><div style="text-align:center;margin-bottom:8px;color:#e8e8f5;font-size:13px;line-height:1.7;">نقدم لك أفضل الأرقام الموثوقة<br>مع تسليم فوري وسحب أكواد تلقائي</div><hr style="border:none;border-top:1px dashed #818cf8;margin:6px 0;"><div style="text-align:center;margin-top:8px;"><a href="#" style="display:inline-block;padding:10px 24px;background:linear-gradient(135deg,#818cf8,#6366f1);color:#fff;font-weight:900;font-size:13px;border-radius:20px;text-decoration:none;box-shadow:0 4px 12px rgba(129,140,248,0.4);">تصفح المتجر</a></div>';
    var DEP_TPL = '<div style="display:flex;align-items:center;justify-content:center;gap:8px;margin-bottom:8px;"><svg width="22" height="22" viewBox="0 0 24 24" fill="#fbbf24"><line x1="12" y1="1" x2="12" y2="23"/><path d="M17 5H9.5a3.5 3.5 0 0 0 0 7h5a3.5 3.5 0 0 1 0 7H6"/></svg><b style="color:#fbbf24;font-size:18px;">اشحن رصيدك الآن</b></div><div style="text-align:center;margin-bottom:8px;color:#e8e8f5;font-size:13px;">طرق دفع متعددة: بينانس، جيب، ون كاش، فودافون كاش</div><hr style="border:none;border-top:1px dashed #fbbf24;margin:6px 0;"><div style="text-align:center;margin-top:8px;"><a href="#" style="display:inline-block;padding:10px 24px;background:linear-gradient(135deg,#fbbf24,#f59e0b);color:#000;font-weight:900;font-size:13px;border-radius:20px;text-decoration:none;box-shadow:0 4px 12px rgba(251,191,36,0.4);">اشحن الآن</a></div>';
    var MNT_TPL = '<div style="text-align:center;margin-bottom:8px;"><svg width="24" height="24" viewBox="0 0 24 24" fill="#ef4444"><path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg><b style="color:#ef4444;font-size:18px;">صيانة مؤقتة</b></div><div style="text-align:center;margin-bottom:8px;color:#e8e8f5;font-size:13px;line-height:1.7;">نعتذر عن إيقاف المتجر مؤقتاً<br>لأعمال الصيانة والتحديث<br>سنعود قريباً بإذن الله</div>';
    
    document.getElementById('notifText').addEventListener('input', updatePreview);
    </script>
    """
    
    return page("admin_notifications", body=body)


@app.route("/admin/manual-deposit", methods=["GET", "POST"])
@admin_required
def admin_manual_deposit():
    if request.method == "POST":
        ident = request.form.get("ident", "").strip()
        try:
            amt = float(request.form.get("amount", "0"))
        except ValueError:
            amt = 0
        if not ident or amt <= 0:
            flash("تأكد من إدخال الآيدي والمبلغ بشكل صحيح.", "error")
            return redirect(url_for("admin_manual_deposit"))
        user = db().execute("SELECT * FROM users WHERE username=? OR custom_id=? OR CAST(user_id AS TEXT)=?", (ident, ident, ident)).fetchone()
        if not user:
            flash("المستخدم غير موجود.", "error")
            return redirect(url_for("admin_manual_deposit"))
        db().execute("UPDATE users SET balance=balance+? WHERE user_id=?", (amt, user["user_id"]))
        db().execute("INSERT INTO deposits(user_id, method, amount_usd, status, trans_id, created_at, processed_at) VALUES(?,?,?,?,?,datetime('now'),datetime('now'))",
                     (user["user_id"], "manual_admin", amt, "approved", "إضافة يدوية بواسطة الإدارة"))
        db().commit()
        audit("manual_deposit", f"uid={user['user_id']} amt={amt}")
        flash(f"تم شحن ${amt:.2f} لحساب {user['username']} بنجاح!", "success")
        return redirect(url_for("admin_home"))

    body = f'''
    <div class="container" style="max-width:600px">
      <div class="section-title">شحن حسابي (يدوي)</div>
      <a href="/admin" class="btn btn-ghost btn-sm" style="margin-bottom:20px">{ico("arrow-left", 14)} رجوع</a>
      <div class="card" style="border-color:rgba(16,185,129,0.4);">
        <p style="color:var(--muted);font-size:14px;margin-bottom:20px;line-height:1.6;">اكتب اسم المستخدم أو الآيدي، وأضف المبلغ لرصيده فوراً (سيتم تسجيل العملية في سجل الشحنات).</p>
        <form method="POST">
          <div class="field"><label>اسم المستخدم أو الآيدي</label><input name="ident" placeholder="مثال: admin أو 12345678" required></div>
          <div class="field"><label>المبلغ بالدولار</label><input name="amount" type="number" step="0.01" min="0.01" placeholder="مثال: 5.00" required></div>
          <button class="form-btn" style="background:var(--gradient);font-size:16px;padding:14px;">{ico("dollar", 20)} شحن الرصيد الآن</button>
        </form>
      </div>
    </div>'''
    return page("admin_manual_deposit", body=body)


@app.route("/admin")
@admin_required
def admin_home():
    # حساب الإشعارات
    try:
        unread_messages = db().execute("""
            SELECT COUNT(*) c FROM ticket_messages tm
            JOIN tickets t ON t.id = tm.ticket_id
            WHERE tm.sender = 'user' AND tm.is_read = 0
        """).fetchone()["c"]
    except Exception:
        unread_messages = 0
    try:
        pending_deposits = db().execute("SELECT COUNT(*) c FROM deposits WHERE status='pending'").fetchone()["c"]
    except Exception:
        pending_deposits = 0
    try:
        pending_numbers = db().execute("SELECT COUNT(*) c FROM numbers WHERE status='pending'").fetchone()["c"]
    except Exception:
        pending_numbers = 0
    
    return page("admin_home", stats=stats(), 
                unread_messages=unread_messages,
                pending_deposits=pending_deposits,
                pending_numbers=pending_numbers)


@app.route("/admin/deposit/<int:did>/delete", methods=["POST"])
@admin_required
def admin_deposit_delete(did):
    db().execute("DELETE FROM deposits WHERE id=?", (did,))
    db().commit()
    flash("تم حذف الشحنة.", "success")
    return redirect(url_for("admin_deposits"))

@app.route("/admin/deposits/clear", methods=["POST"])
@admin_required
def admin_deposits_clear():
    # بيحذف الشحنات المقبولة والمرفوضة فقط، ويسيب المعلقة
    db().execute("DELETE FROM deposits WHERE status IN ('approved', 'rejected')")
    db().commit()
    flash("تم مسح كل الدفعات القديمة (المقبولة والمرفوضة).", "success")
    return redirect(url_for("admin_deposits"))


@app.route("/admin/deposits")
@admin_required
def admin_deposits():
    deps = db().execute("SELECT d.*, u.username FROM deposits d JOIN users u ON u.user_id=d.user_id ORDER BY d.id DESC LIMIT 200").fetchall()
    return page("admin_deposits", deposits=deps)

@app.route("/admin/deposit/<int:did>/<action>", methods=["POST"])
@admin_required
def admin_deposit_action(did, action):
    ok, msg = (approve_deposit(did) if action == "approve" else reject_deposit(did))
    flash(msg, "success" if ok else "error")
    return redirect(url_for("admin_deposits"))

_NUM_SETTINGS = {"MIN_DEPOSIT_USD": 0, "REFERRAL_REWARD": 0, "DAILY_BONUS": 0, "TRANSFER_FEE": 0,
                 "JEEB_RATE_YE": 0.0001, "JEEB_RATE_SA": 0.0001,
                 "ONECASH_RATE_YE": 0.0001, "ONECASH_RATE_SA": 0.0001}


def _validate_setting(k, val):
    """يرجع نص الخطأ لو القيمة غير صالحة، أو None لو سليمة."""
    if k == "SITE_NAME" and (not val or len(val) > 40):
        return "اسم الموقع لازم يكون بين 1 و40 حرف."
    if k == "SITE_URL" and val and not re.match(r"^https?://[A-Za-z0-9.\-]+(:[0-9]+)?/?$", val):
        return "SITE_URL لازم يكون رابطاً فقط بدون مسار، مثال: https://example.com"
    if k == "TG_LOGIN_BOT_USERNAME" and val and not re.match(r"^@?[A-Za-z0-9_]{4,32}$", val):
        return "يوزر البوت غير صالح (أحرف إنجليزية وأرقام و _ فقط)."
    if k == "TG_API_ID" and not val.isdigit():
        return "TG_API_ID لازم أرقام فقط."
    if k in _NUM_SETTINGS:
        try:
            f = float(val)
        except ValueError:
            return "%s لازم يكون رقماً (مثال: 0.05)." % k
        if not (f >= _NUM_SETTINGS[k]) or f > 1000000:
            return "%s قيمة غير مقبولة (%s)." % (k, val)
    return None


@app.route("/admin/settings", methods=["GET", "POST"])
@admin_required
def admin_settings():
    if request.method == "POST":
        _errs = []
        for k in DEFAULT_SETTINGS.keys():
            if k in request.form:
                val = request.form[k].strip()
                if val and set(val) == {chr(8226)}:
                    continue  # نجوم = حقل سري لم يُغيَّر
                # لا تمسح القيم الحساسة إذا تُركت فارغة
                if val == "" and k in ("EMAIL_ADDRESS", "EMAIL_PASSWORD", "BINANCE_API_KEY", "BINANCE_API_SECRET", "TG_API_HASH", "GOOGLE_CLIENT_SECRET", "TG_LOGIN_BOT_TOKEN"):
                    continue
                _bad = _validate_setting(k, val)
                if _bad:
                    _errs.append(_bad)
                    continue
                set_setting(k, val)
        
        # حفظ حالة نظام الإحالات (checkbox - لو مش موجود يبقى 0)
        set_setting("REFERRAL_ENABLED", "1" if request.form.get("REFERRAL_ENABLED") == "1" else "0")
        # حفظ حالة المكافأة اليومية (checkbox - لو مش موجود يبقى 0)
        set_setting("DAILY_BONUS_ENABLED", "1" if request.form.get("DAILY_BONUS_ENABLED") == "1" else "0")
        for _e in _errs:
            flash(_e, "error")
        flash("تم حفظ الإعدادات الصحيحة فقط." if _errs else "تم حفظ الإعدادات بنجاح.", "success")
        return redirect(url_for("admin_settings"))
    return page("admin_settings", s=all_settings())





@app.route("/admin/user/<int:uid>/credentials")
@admin_required
def admin_user_credentials(uid):
    user_data = db().execute("SELECT * FROM users WHERE user_id=?", (uid,)).fetchone()
    if not user_data:
        flash("المستخدم غير موجود", "error")
        return redirect(url_for("admin_users"))
    body = (
        '<div class="container" style="max-width:500px; padding-top:20px;">'
        '<div class="section-title" style="text-align:center;margin-bottom:20px;">بيانات الدخول</div>'
        '<div class="card" style="padding:20px;">'
        '<div style="background:var(--bg2);border:1px solid var(--border);border-radius:12px;padding:16px;margin-bottom:16px;">'
        '<div style="font-size:12px;color:var(--muted);margin-bottom:6px;">اسم المستخدم</div>'
        '<div style="display:flex;align-items:center;gap:10px;">'
        '<span style="font-family:monospace;font-size:18px;color:var(--text);flex:1;">' + esc(user_data["username"]) + '</span>'
        '<button onclick="copyText(\'' + esc(user_data["username"]) + '\', this)" class="btn btn-sm" style="padding:8px 12px;background:var(--primary2);color:#fff;font-size:12px;">نسخ</button>'
        '</div></div>'
        '<div style="background:var(--bg2);border:1px solid var(--border);border-radius:12px;padding:16px;margin-bottom:16px;">'
        '<div style="font-size:12px;color:var(--muted);margin-bottom:6px;">آيدي التحويل</div>'
        '<div style="display:flex;align-items:center;gap:10px;">'
        '<span style="font-family:monospace;font-size:18px;color:var(--primary2);flex:1;">' + str(user_data["custom_id"] or user_data["user_id"]) + '</span>'
        '<button onclick="copyText(\'' + str(user_data["custom_id"] or user_data["user_id"]) + '\', this)" class="btn btn-sm" style="padding:8px 12px;background:var(--primary2);color:#fff;font-size:12px;">نسخ</button>'
        '</div></div>'
        '<div style="background:var(--bg2);border:1px solid var(--border);border-radius:12px;padding:16px;margin-bottom:24px;">'
        '<div style="font-size:12px;color:var(--muted);margin-bottom:10px;">كلمة المرور</div>'
        '<form method="POST" action="/admin/user/' + str(uid) + '/reset_pass">'
        '<button type="submit" class="btn" style="width:100%;padding:12px;background:var(--warn);color:#fff;font-size:14px;" onclick="return confirm(\'توليد باسورد جديدة؟\');">توليد كلمة مرور جديدة</button>'
        '</form></div>'
        '<a href="/admin/users" class="btn btn-ghost" style="width:100%;padding:12px;">رجوع</a>'
        '</div></div>'
    )
    return page("admin_creds", body=body)

@app.route("/admin/user/<int:uid>/reset_pass", methods=["POST"])
@admin_required
def admin_user_reset_pass(uid):
    from werkzeug.security import generate_password_hash
    import secrets, string
    new_pass = ''.join(secrets.choice(string.ascii_letters + string.digits) for i in range(10))
    db().execute("UPDATE users SET password_hash=? WHERE user_id=?", (generate_password_hash(new_pass), uid))
    db().commit()
    flash("تم توليد كلمة المرور: " + new_pass, "success")
    return redirect(url_for("admin_user_credentials", uid=uid))

@app.route("/admin/user/<int:uid>/delete", methods=["POST"])
@admin_required
def admin_user_delete(uid):
    if uid == session.get("user_id"):
        flash("لا يمكنك حذف حسابك!", "error")
        return redirect(url_for("admin_users"))
    try:
        db().execute("DELETE FROM users WHERE user_id=?", (uid,))
        db().execute("UPDATE numbers SET status='available', buyer_id=NULL, sold_at=NULL WHERE buyer_id=?", (uid,))
        db().execute("DELETE FROM tickets WHERE user_id=?", (uid,))
        db().execute("DELETE FROM pending_balance WHERE user_id=?", (uid,))
        db().commit()
        flash("تم حذف المستخدم وإرجاع أرقامه.", "success")
    except Exception as e:
        flash("خطأ: " + str(e), "error")
    return redirect(url_for("admin_users"))

@app.route("/admin/users")
@admin_required
def admin_users():
    users = db().execute("SELECT * FROM users ORDER BY user_id DESC LIMIT 200").fetchall()
    return page("admin_users", users=users)

@app.route("/admin/user/<int:uid>/action", methods=["POST"])
@admin_required
def admin_user_action(uid):
    action = request.form.get("action", "")
    mapping = {
        "ban": "UPDATE users SET is_banned=1 WHERE user_id=?",
        "unban": "UPDATE users SET is_banned=0 WHERE user_id=?",
        "make_admin": "UPDATE users SET is_admin=1 WHERE user_id=?",
        "reset_captcha": "UPDATE users SET captcha_passed=0 WHERE user_id=?",
    }
    sql = mapping.get(action)
    if sql:
        db().execute(sql, (uid,)); db().commit()
        flash("تم.", "success")
    return redirect(url_for("admin_users"))

@app.route("/admin/user/<int:uid>/balance", methods=["POST"])
@admin_required
def admin_user_balance(uid):
    try: amt = float(request.form.get("amount", "0"))
    except ValueError: amt = 0
    db().execute("UPDATE users SET balance=MAX(balance+?,0) WHERE user_id=?", (amt, uid))
    db().commit()
    u = get_user(uid)
    flash(f"رصيد جديد: ${u['balance']:.2f}", "success")
    return redirect(url_for("admin_users"))

@app.route("/admin/numbers", methods=["GET", "POST"])
@admin_required
def admin_numbers():
    if request.method == "POST":
        action = request.form.get("action", "")
        if action == "add":
            try:
                platform = request.form["platform"].strip()
                phone = request.form["phone"].strip()
                price = float(request.form["price"])
                
                # نحدد الدولة تلقائياً من الرقم
                detected_country, detected_flag = detect_country_from_phone(phone)
                if not detected_country:
                    flash("لم نتمكن من تحديد الدولة من الرقم. تأكد من رمز الدولة (+967...)", "error")
                    return redirect(url_for("admin_numbers"))
                
                # التحقق: نمنع التكرار فقط لو الرقم متاح للبيع حالياً
                existing_avail = db().execute("SELECT 1 FROM numbers WHERE phone=? AND platform=? AND status='available'", (phone, platform)).fetchone()
                if existing_avail:
                    flash("هذا الرقم معروض للبيع بالفعل. لا يمكن إضافته مرتين.", "error")
                    return redirect(url_for("admin_numbers"))
                
                is_premium = 1 if request.form.get("is_premium") == "on" else 0
                db().execute("INSERT INTO numbers(platform,country,phone,price,is_premium) VALUES(?,?,?,?,?)",
                             (platform, detected_country, phone, price, is_premium))
                db().commit()
                flash(f"تمت الإضافة! الدولة: {detected_country} {detected_flag or ''}", "success")
            except Exception as e:
                flash(f"خطأ: {e}", "error")
        elif action == "edit":
            try:
                nid = request.form["id"]
                price = float(request.form["price"])
                platform = request.form["platform"]
                is_prem = 1 if request.form.get("is_premium") == "1" else 0
                db().execute("UPDATE numbers SET price=?, platform=?, is_premium=? WHERE id=? AND status='available'", (price, platform, is_prem, nid))
                db().commit()
                flash("تم تعديل الرقم بنجاح.", "success")
            except Exception as e:
                flash("خطأ في التعديل: " + str(e), "error")
        elif action == "delete":
            db().execute("DELETE FROM numbers WHERE id=? AND status='available'", (request.form["id"],))
            db().commit(); flash("تم الحذف.", "success")
        elif action == "restore":
            db().execute("UPDATE numbers SET status='available', buyer_id=NULL, sold_at=NULL WHERE id=?",
                         (request.form["id"],))
            db().commit(); flash("تم الإرجاع.", "success")
        return redirect(url_for("admin_numbers"))
    nums = db().execute("SELECT * FROM numbers ORDER BY id DESC LIMIT 300").fetchall()
    return page("admin_numbers", numbers=nums)

@app.route("/admin/vouchers", methods=["GET", "POST"])
@admin_required
def admin_vouchers():
    if request.method == "POST":
        try:
            amt = float(request.form.get("amount", "0"))
            count = int(request.form.get("count", "1"))
            if amt > 0 and 1 <= count <= 100:
                codes = []
                for _ in range(count):
                    for _try in range(5):
                        code = "MT-" + "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(10))
                        try:
                            db().execute("INSERT INTO vouchers(code,amount) VALUES(?,?)", (code, amt))
                            db().commit(); codes.append(code); break
                        except sqlite3.IntegrityError: continue
                flash(f"تم توليد {len(codes)} كود بقيمة ${amt:.2f}", "success")
        except Exception as e: flash(f"خطأ: {e}", "error")
        return redirect(url_for("admin_vouchers"))
    vs = db().execute("SELECT * FROM vouchers ORDER BY id DESC LIMIT 300").fetchall()
    return page("admin_vouchers", vouchers=vs)

@app.route("/admin/coupons", methods=["GET", "POST"])
@admin_required
def admin_coupons():
    if request.method == "POST":
        code = request.form.get("code", "").strip().upper()
        try: pct = float(request.form.get("percent", "0"))
        except: pct = 0
        try: mx = int(request.form.get("max_uses", "0"))
        except: mx = 0
        days = 0
        try: days = int(request.form.get("days", "0"))
        except: pass
        if not code or not (0 < pct <= 90):
            flash("كود غير صالح أو نسبة خارج النطاق.", "error")
            return redirect(url_for("admin_coupons"))
        expires = None
        if days > 0:
            from datetime import timedelta
            expires = (datetime.now() + timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
        try:
            db().execute("INSERT INTO coupons(code,percent,max_uses,expires_at) VALUES(?,?,?,?)",
                         (code, pct, mx, expires))
            db().commit(); flash(f"تم إنشاء كوبون {code} ({pct:g}%)", "success")
        except sqlite3.IntegrityError:
            flash("الكود موجود مسبقاً.", "error")
        return redirect(url_for("admin_coupons"))
    cs = db().execute("SELECT * FROM coupons ORDER BY rowid DESC LIMIT 100").fetchall()
    return page("admin_coupons", coupons=cs)

@app.route("/admin/coupons/<code>/delete", methods=["POST"])
@admin_required
def admin_coupon_delete(code):
    db().execute("DELETE FROM coupons WHERE code=?", (code,))
    db().execute("DELETE FROM coupon_uses WHERE code=?", (code,))
    db().commit()
    flash("تم حذف الكوبون.", "success")
    return redirect(url_for("admin_coupons"))

@app.route("/admin/tickets")
@admin_required
def admin_tickets():
    # نعرض كل المستخدمين اللي عندهم تذاكر
    rows = db().execute("""
        SELECT DISTINCT t.user_id, u.username, u.avatar, u.balance, MAX(t.id) as last_tid, MAX(t.created_at) as last_time
        FROM tickets t
        LEFT JOIN users u ON u.user_id = t.user_id
        GROUP BY t.user_id
        ORDER BY last_time DESC
    """).fetchall()
    
    chats_html = ""
    for r in rows:
        # عدد الرسائل غير المقروءة (نستخدم عدد الرسائل الكلي بسيط)
        cnt = db().execute("SELECT COUNT(*) c FROM ticket_messages WHERE ticket_id=?", (r["last_tid"],)).fetchone()["c"]
        # آخر رسالة
        last = db().execute("SELECT * FROM ticket_messages WHERE ticket_id=? ORDER BY id DESC LIMIT 1", (r["last_tid"],)).fetchone()
        preview = (last["text"][:50] + "...") if (last and len(last["text"]) > 50) else (last["text"] if last else "")
        
        if r["avatar"]:
            av = '<img src="/static/avatars/' + r["avatar"] + '" style="width:48px; height:48px; border-radius:50%; object-fit:cover;">'
        else:
            av = '<div style="width:48px; height:48px; border-radius:50%; background:var(--gradient); display:flex; align-items:center; justify-content:center; color:#fff; font-weight:900; font-size:18px;">' + (r["username"][0].upper() if r["username"] else "?") + '</div>'
        av = ring_or(av, r["avatar"], r["username"], 48, r["user_id"])
        
        # عدد الرسائل غير المقروءة من المستخدم
        unread = db().execute("""
            SELECT COUNT(*) c FROM ticket_messages 
            WHERE ticket_id=? AND sender='user' AND is_read=0
        """, (r["last_tid"],)).fetchone()["c"]
        
        unread_badge = ''
        if unread > 0:
            unread_badge = '<span style="background:#ef4444; color:#fff; font-size:10px; font-weight:900; min-width:18px; height:18px; border-radius:9px; display:inline-flex; align-items:center; justify-content:center; padding:0 5px; margin-right:6px; animation:pulse 1.5s infinite;">' + str(unread) + '</span>'
        
        chats_html += (
            '<a href="/admin/chat/' + str(r["user_id"]) + '" style="display:flex; align-items:center; gap:12px; padding:14px; background:var(--card); border:1px solid var(--border); border-radius:14px; margin-bottom:8px; text-decoration:none; color:inherit;">'
            + av +
            '<div style="flex:1; min-width:0;">'
            '<div style="display:flex; justify-content:space-between; margin-bottom:4px;">'
            '<div style="font-weight:800; font-size:14px;">' + unread_badge + esc(r["username"] or "مستخدم #" + str(r["user_id"])) + '</div>'
            '<div style="font-size:10px; color:var(--muted);">' + str(cnt) + ' رسالة</div></div>'
            '<div style="font-size:12px; color:var(--muted); white-space:nowrap; overflow:hidden; text-overflow:ellipsis;">' + esc(preview) + '</div>'
            '</div></a>'
        )
    if not chats_html:
        chats_html = '<div class="empty" style="text-align:center;padding:40px;">لا توجد محادثات بعد</div>'
    
    body = '<div class="container" style="max-width:700px;">'
    body += '<div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:16px;">'
    body += '<div class="section-title" style="margin:0;">المحادثات (' + str(len(rows)) + ')</div>'
    body += '<a href="/admin" class="btn btn-ghost btn-sm">' + ico("arrow-left", 14) + ' رجوع</a>'
    body += '</div>'
    body += chats_html
    body += '</div>'
    return page("admin_tickets", body=body)


@app.route("/admin/chat/<int:uid>", methods=["GET", "POST"])
@admin_required
def admin_chat(uid):
    user = get_user(uid)
    if not user:
        abort(404)
    
    # نجيب أو نعمل تذكرة للمستخدم
    t = db().execute("SELECT * FROM tickets WHERE user_id=? ORDER BY id DESC LIMIT 1", (uid,)).fetchone()
    if not t:
        cur = db().execute("INSERT INTO tickets(user_id,subject,message,status) VALUES(?,?,?,'open')",
                           (uid, "محادثة دعم", ""))
        db().commit()
        t = db().execute("SELECT * FROM tickets WHERE id=?", (cur.lastrowid,)).fetchone()
    tid = t["id"]
    
    # إرسال رد من الأدمن
    if request.method == "POST":
        text = request.form.get("text", "").strip()
        if text:
            db().execute("INSERT INTO ticket_messages(ticket_id, sender, text) VALUES(?,?,?)",
                         (tid, "admin", text))
            db().commit()
        return redirect(url_for("admin_chat", uid=uid))
    
    # نعلّم رسائل المستخدم كمقروءة (لأن الأدمن فتح الشات)
    db().execute("UPDATE ticket_messages SET is_read=1 WHERE ticket_id=? AND sender='user' AND is_read=0", (tid,))
    db().commit()
    
    msgs = db().execute("SELECT * FROM ticket_messages WHERE ticket_id=? ORDER BY id ASC", (tid,)).fetchall()
    
    msgs_html = ""
    for m in msgs:
        is_admin = m["sender"] == "admin"
        align = "flex-end" if is_admin else "flex-start"
        bg = "linear-gradient(135deg, #10b981, #059669)" if is_admin else "var(--card2)"
        txt_color = "#fff" if is_admin else "var(--text)"
        radius = "18px 18px 4px 18px" if is_admin else "18px 18px 18px 4px"
        label = "أنت" if is_admin else esc(user["username"])
        ta = "left" if is_admin else "right"
        
        # علامة الصح للأدمن
        read_mark = ""
        if is_admin:
            is_read = m["is_read"] if "is_read" in m.keys() else 0
            if is_read:
                read_mark = '<span style="display:inline-flex; margin-right:6px; color:#60a5fa;" title="المستخدم قرأ"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><polyline points="18 6 7 17 2 12"/><polyline points="22 6 11 17 8 14"/></svg></span>'
            else:
                read_mark = '<span style="display:inline-flex; margin-right:6px; color:rgba(255,255,255,0.6);" title="تم الإرسال"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"/></svg></span>'
        
        avatar_small = '<div style="width:22px; height:22px; border-radius:50%; overflow:hidden; flex-shrink:0; display:flex; align-items:center; justify-content:center; mix-blend-mode: screen;">' + site_icon("site_logo", 22, '') + '</div>'
        msgs_html += (
            '<div style="display:flex; justify-content:' + align + '; margin-bottom:12px; padding:0 8px;">'
            '<div style="max-width:80%;">'
            '<div style="display:flex; justify-content:' + align + '; align-items:center; gap:6px; margin-bottom:4px;">'
            + (avatar_small if not is_admin else '') +
            '<div style="font-size:10px; color:var(--muted); text-align:' + ta + ';">' + label + ' · ' + m["created_at"][11:16] + '</div>'
            '</div>'
            '<div style="background:' + bg + '; color:' + txt_color + '; padding:12px 16px; border-radius:' + radius + '; font-size:14px; line-height:1.5; box-shadow:0 2px 8px rgba(0,0,0,0.2); word-wrap:break-word; display:flex; align-items:center; justify-content:space-between; gap:8px;">'
            '<span>' + _bot_text_html(m["text"]) + '</span>' + read_mark +
            '</div>'
            '</div></div>'
        )
    if not msgs_html:
        msgs_html = '<div style="text-align:center;padding:40px;color:var(--muted);">لا توجد رسائل بعد</div>'
    
    # بطاقة بيانات المستخدم
    if user["avatar"]:
        av = '<img src="/static/avatars/' + user["avatar"] + '" style="width:56px; height:56px; border-radius:50%; object-fit:cover; border:2px solid var(--primary2);">'
    else:
        av = '<div style="width:56px; height:56px; border-radius:50%; background:var(--gradient); display:flex; align-items:center; justify-content:center; color:#fff; font-weight:900; font-size:22px;">' + (user["username"][0].upper() if user["username"] else "?") + '</div>'
    av = ring_or(av, user["avatar"], user["username"], 56, user["user_id"])
    
    # عدد الأرقام
    nums_count = db().execute("SELECT COUNT(*) c FROM numbers WHERE buyer_id=?", (uid,)).fetchone()["c"]
    
    body = '<div class="container" style="max-width:700px; padding-bottom:20px;">'
    body += '<div style="display:flex; align-items:center; gap:10px; margin-bottom:16px;">'
    body += '<a href="/admin/tickets" class="btn btn-ghost btn-sm">' + ico("arrow-left", 14) + ' رجوع</a>'
    body += '</div>'
    body += '<div class="card" style="margin-bottom:16px; background:linear-gradient(135deg, rgba(16,185,129,0.1), rgba(6,182,212,0.1)); border-color:rgba(16,185,129,0.3);">'
    body += '<div style="display:flex; align-items:center; gap:14px;">' + av
    body += '<div style="flex:1;">'
    body += '<div style="font-size:16px; font-weight:900;">' + esc(user["username"]) + '</div>'
    body += '<div style="font-size:12px; color:var(--muted);">ID: ' + str(uid) + ' · ' + str(user["custom_id"] or "") + '</div>'
    body += '</div></div>'
    body += '<div style="display:grid; grid-template-columns:repeat(3,1fr); gap:8px; margin-top:14px;">'
    body += '<div style="text-align:center; padding:10px; background:var(--bg2); border-radius:10px;"><div style="font-size:16px; font-weight:900; color:#10b981;">$' + f'{user["balance"]:.2f}' + '</div><div style="font-size:10px; color:var(--muted);">الرصيد</div></div>'
    body += '<div style="text-align:center; padding:10px; background:var(--bg2); border-radius:10px;"><div style="font-size:16px; font-weight:900; color:#818cf8;">' + str(nums_count) + '</div><div style="font-size:10px; color:var(--muted);">الأرقام</div></div>'
    body += '<div style="text-align:center; padding:10px; background:var(--bg2); border-radius:10px;"><div style="font-size:16px; font-weight:900; color:#f59e0b;">' + str(user["total_spent"] or 0)[:6] + '</div><div style="font-size:10px; color:var(--muted);">المشتريات</div></div>'
    body += '</div></div>'
    body += '<div style="background:var(--bg2); border-radius:16px; padding:16px 0; margin-bottom:16px; min-height:350px; max-height:500px; overflow-y:auto;">' + msgs_html + '</div>'
    body += '<form method="POST" style="display:flex; gap:8px;">'
    body += '<input name="text" placeholder="اكتب ردك..." required style="flex:1; padding:14px 18px; background:var(--card); color:var(--text); border:1px solid var(--border); border-radius:24px; font-family:inherit; font-size:14px; outline:none;">'
    body += '<button type="submit" class="btn" style="padding:0 20px; border-radius:24px; background:linear-gradient(135deg,#10b981,#059669);">' + ico("send", 16) + '</button>'
    body += '</form>'
    body += '</div>'
    body += '<script>var cb = document.querySelector(\'[style*="max-height:500px"]\'); if (cb) cb.scrollTop = cb.scrollHeight;</script>'
    
    return page("admin_chat", body=body)


@app.route("/admin/ticket/<int:tid>/close", methods=["POST"])
@admin_required
def admin_ticket_close(tid):
    db().execute("UPDATE tickets SET status='closed' WHERE id=?", (tid,))
    db().commit()
    flash("تم الإغلاق.", "success")
    return redirect(url_for("admin_tickets"))




@app.route("/admin/announcements", methods=["GET", "POST"])
@admin_required
def admin_announcements():
    if request.method == "POST":
        action = request.form.get("action")
        if action == "add":
            text = request.form.get("text", "").strip()
            level = request.form.get("level", "info")
            text_color = request.form.get("text_color", "#e8e8f5")
            font_size = request.form.get("font_size", "15px")
            icon_name = request.form.get("icon_name", "bell")
            if text:
                # إضافة إشعار جديد (بنخلي القديم شغال زي ما هو عشان يظهروا كلهم)
                db().execute("INSERT INTO announcements(text, level, text_color, font_size, icon_name, is_active) VALUES(?,?,?,?,?,1)", 
                             (text, level, text_color, font_size, icon_name))
                db().commit()
                flash("تم نشر الإشعار بنجاح!", "success")
        elif action == "delete_all":
            db().execute("DELETE FROM announcements")
            db().commit()
            flash("تم مسح كل الإشعارات.", "success")
        elif action == "delete_one":
            aid = request.form.get("id")
            db().execute("DELETE FROM announcements WHERE id=?", (aid,))
            db().commit()
            flash("تم حذف الإشعار.", "success")

    history = db().execute("SELECT * FROM announcements ORDER BY id DESC").fetchall()
    
    hist_html = ""
    for h in history:
        c = "#6366f1" if h["level"] == "info" else ("#10b981" if h["level"] == "success" else "#ef4444")
        hist_html += f'''<div style="display:flex; gap:12px; align-items:flex-start; padding:14px; background:var(--bg2); border-radius:12px; border-right:3px solid {c}; margin-bottom:10px; position:relative;">
            <div style="flex:1;">
                <div style="font-size:14px; color:var(--text); line-height:1.5; margin-bottom:4px;">{esc(h["text"])}</div>
                <div style="font-size:11px; color:var(--muted);">{h["created_at"]}</div>
            </div>
            <form method="POST" style="margin:0;">
                <input type="hidden" name="action" value="delete_one">
                <input type="hidden" name="id" value="{h["id"]}">
                <button class="btn btn-sm" style="background:var(--danger); padding:6px; border-radius:6px;"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2.5"><polyline points="3 6 5 6 21 6"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/></svg></button>
            </form>
        </div>'''
    if not hist_html: hist_html = '<div style="text-align:center; padding:20px; color:var(--muted);">لا يوجد إشعارات</div>'

    body = f'''<div class="container" style="max-width:600px">
        <div class="section-title">إدارة الإشعارات</div>
        <a href="/admin" class="btn btn-ghost btn-sm" style="margin-bottom:20px">رجوع</a>
        
        <div class="card" style="margin-bottom:24px; background:linear-gradient(145deg, var(--card), var(--card2));">
            <form method="POST">
                <input type="hidden" name="action" value="add">
                <div class="field">
                    <label style="font-weight:800; color:var(--primary2); margin-bottom:10px; display:block;">نص الإشعار</label>
                    <div style="display:flex; flex-wrap:wrap; gap:6px; margin-bottom:10px; background:var(--bg2); padding:8px; border-radius:10px; border:1px solid var(--border);">
                        <button type="button" onclick="execCmd('bold')" style="padding:8px 12px; background:var(--card); border:1px solid var(--border); border-radius:6px; color:var(--text); cursor:pointer; font-weight:900;">B</button>
                        <button type="button" onclick="execCmd('underline')" style="padding:8px 12px; background:var(--card); border:1px solid var(--border); border-radius:6px; color:var(--text); cursor:pointer; text-decoration:underline;">U</button>
                        <button type="button" onclick="execCmd('italic')" style="padding:8px 12px; background:var(--card); border:1px solid var(--border); border-radius:6px; color:var(--text); cursor:pointer; font-style:italic;">I</button>
                        <button type="button" onclick="execCmd('fontSize', '5')" style="padding:8px 12px; background:var(--card); border:1px solid var(--border); border-radius:6px; color:var(--text); cursor:pointer; font-size:18px;">A+</button>
                        <input type="color" onchange="execCmd('foreColor', this.value)" style="width:40px; height:36px; border:none; border-radius:6px; cursor:pointer; background:transparent;" title="لون النص">
                    </div>
                    <div id="notifEditor" contenteditable="true" style="min-height:120px; padding:14px; background:var(--bg2); color:var(--text); border:1px solid var(--border); border-radius:12px; font-family:inherit; font-size:14px; line-height:1.6; outline:none; overflow-y:auto;"></div>
                <input type="hidden" name="text" id="notifContent" value="">
                </div>
                
                <div style="display:grid; grid-template-columns:1fr 1fr; gap:12px; margin-bottom:16px;">
                    <div class="field" style="margin:0;">
                        <label style="font-size:12px; font-weight:700; color:var(--muted); margin-bottom:6px; display:block;">لون النص</label>
                        <input type="color" name="text_color" value="#e8e8f5" style="width:100%; height:40px; padding:2px; background:var(--bg2); border:1px solid var(--border); border-radius:8px; cursor:pointer;">
                    </div>
                    <div class="field" style="margin:0;">
                        <label style="font-size:12px; font-weight:700; color:var(--muted); margin-bottom:6px; display:block;">حجم الخط</label>
                        <select name="font_size" style="width:100%; height:40px; background:var(--bg2); color:var(--text); border:1px solid var(--border); border-radius:8px; padding:0 10px; font-family:inherit;">
                            <option value="12px">صغير</option>
                            <option value="15px" selected>متوسط</option>
                            <option value="18px">كبير</option>
                            <option value="22px">كبير جداً</option>
                        </select>
                    </div>
                </div>

                <div class="field">
                    <label style="font-size:12px; font-weight:700; color:var(--muted); margin-bottom:6px; display:block;">الأيقونة</label>
                    <select name="icon_name" style="width:100%; height:40px; background:var(--bg2); color:var(--text); border:1px solid var(--border); border-radius:8px; padding:0 10px; font-family:inherit;">
                        <option value="bell">جرس (إشعار عام)</option>
                        <option value="info">معلومة (i)</option>
                        <option value="success">صح (نجاح)</option>
                        <option value="error">إكس (خطأ)</option>
                        <option value="warning">تحذير (مثلث)</option>
                        <option value="gift">هدية</option>
                        <option value="star">نجمة</option>
                        <option value="heart">قلب</option>
                        <option value="message">رسالة</option>
                        <option value="shield">درع أمان</option>
                        <option value="tag">علامة سعر</option>
                        <option value="fire">نار (عرض)</option>
                    </select>
                </div>

                <div class="field">
                    <label style="font-size:12px; font-weight:700; color:var(--muted); margin-bottom:6px; display:block;">لون التمييز (الشريط الجانبي)</label>
                    <div style="display:flex; gap:10px;">
                        <label style="cursor:pointer;"><input type="radio" name="level" value="info" checked style="display:none;"><div style="padding:8px 16px; background:rgba(99,102,241,0.1); border:1px solid rgba(99,102,241,0.4); border-radius:8px; color:#6366f1; font-size:12px; font-weight:800;">بنفسجي</div></label>
                        <label style="cursor:pointer;"><input type="radio" name="level" value="success" style="display:none;"><div style="padding:8px 16px; background:rgba(16,185,129,0.1); border:1px solid rgba(16,185,129,0.4); border-radius:8px; color:#10b981; font-size:12px; font-weight:800;">أخضر</div></label>
                        <label style="cursor:pointer;"><input type="radio" name="level" value="error" style="display:none;"><div style="padding:8px 16px; background:rgba(239,68,68,0.1); border:1px solid rgba(239,68,68,0.4); border-radius:8px; color:#ef4444; font-size:12px; font-weight:800;">أحمر</div></label>
                    </div>
                </div>
                
                <button type="button" class="form-btn" style="padding:14px; font-size:15px; margin-top:10px;" onclick="submitNotif()">نشر الإشعار الآن</button>
            </form>
        </div>
        
        <div class="card">
            <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:16px;">
                <h3 style="font-size:16px; margin:0;">الإشعارات السابقة ({len(history)})</h3>
                <form method="POST" style="margin:0;"><input type="hidden" name="action" value="delete_all"><button class="btn btn-sm" style="background:var(--danger); padding:6px 12px; font-size:11px;">مسح الكل</button></form>
            </div>
            {hist_html}
        </div>
    </div>'''
    return page("admin_announcements", body=body)


@app.route("/admin/stats")
@admin_required
def admin_stats():
    # 1. إحصائيات المستخدمين
    total_users = db().execute("SELECT COUNT(*) c FROM users").fetchone()["c"]
    active_users = db().execute("SELECT COUNT(*) c FROM users WHERE is_banned=0").fetchone()["c"]
    banned_users = db().execute("SELECT COUNT(*) c FROM users WHERE is_banned=1").fetchone()["c"]
    admin_users = db().execute("SELECT COUNT(*) c FROM users WHERE is_admin=1").fetchone()["c"]
    total_balance = db().execute("SELECT COALESCE(SUM(balance),0) s FROM users").fetchone()["s"]
    
    # 2. إحصائيات الأرقام
    total_numbers = db().execute("SELECT COUNT(*) c FROM numbers").fetchone()["c"]
    avail_numbers = db().execute("SELECT COUNT(*) c FROM numbers WHERE status='available'").fetchone()["c"]
    sold_numbers = db().execute("SELECT COUNT(*) c FROM numbers WHERE status='sold'").fetchone()["c"]
    pending_numbers = db().execute("SELECT COUNT(*) c FROM numbers WHERE status='pending'").fetchone()["c"]
    premium_numbers = db().execute("SELECT COUNT(*) c FROM numbers WHERE is_premium=1").fetchone()["c"]
    
    # 3. إحصائيات مالية
    total_revenue = db().execute("SELECT COALESCE(SUM(COALESCE(paid_price, price)),0) s FROM numbers WHERE status='sold'").fetchone()["s"]
    approved_deposits = db().execute("SELECT COUNT(*) c, COALESCE(SUM(amount_usd),0) s FROM deposits WHERE status='approved'").fetchone()
    pending_deposits = db().execute("SELECT COUNT(*) c, COALESCE(SUM(amount_usd),0) s FROM deposits WHERE status='pending'").fetchone()
    
    # 4. إحصائيات الدعم
    open_tickets = db().execute("SELECT COUNT(*) c FROM tickets WHERE status='open'").fetchone()["c"]
    closed_tickets = db().execute("SELECT COUNT(*) c FROM tickets WHERE status='closed'").fetchone()["c"]
    unread_msgs = db().execute("SELECT COUNT(*) c FROM ticket_messages WHERE sender='user' AND is_read=0").fetchone()["c"]
    
    # 5. إحصائيات إضافية
    total_coupons = db().execute("SELECT COUNT(*) c FROM coupons").fetchone()["c"]
    total_vouchers = db().execute("SELECT COUNT(*) c FROM vouchers").fetchone()["c"]
    pending_sellers = db().execute("SELECT COUNT(*) c FROM pending_sellers").fetchone()["c"]
    
    body = f'''<div class="container" style="max-width:900px;">
      <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:20px;">
        <div class="section-title" style="margin:0;">إحصائيات المنصة</div>
        <a href="/admin" class="btn btn-ghost btn-sm">{ico("arrow-left", 14)} رجوع</a>
      </div>

      <!-- المستخدمون -->
      <div style="font-size:16px; font-weight:900; margin-bottom:12px; color:var(--primary2);">{ico("users", 20)} المستخدمون</div>
      <div style="display:grid; grid-template-columns:repeat(2,1fr); gap:10px; margin-bottom:20px;">
        <div class="card" style="text-align:center; padding:16px;">
          <div style="font-size:26px; font-weight:900; color:#818cf8;">{total_users}</div>
          <div style="font-size:12px; color:var(--muted);">إجمالي</div>
        </div>
        <div class="card" style="text-align:center; padding:16px;">
          <div style="font-size:26px; font-weight:900; color:#10b981;">{active_users}</div>
          <div style="font-size:12px; color:var(--muted);">نشط</div>
        </div>
        <div class="card" style="text-align:center; padding:16px;">
          <div style="font-size:26px; font-weight:900; color:#ef4444;">{banned_users}</div>
          <div style="font-size:12px; color:var(--muted);">محظور</div>
        </div>
        <div class="card" style="text-align:center; padding:16px;">
          <div style="font-size:26px; font-weight:900; color:#f59e0b;">{admin_users}</div>
          <div style="font-size:12px; color:var(--muted);">أدمن</div>
        </div>
      </div>

      <!-- الأرقام -->
      <div style="font-size:16px; font-weight:900; margin-bottom:12px; color:var(--primary2);">{ico("phone", 20)} الأرقام</div>
      <div style="display:grid; grid-template-columns:repeat(2,1fr); gap:10px; margin-bottom:20px;">
        <div class="card" style="text-align:center; padding:16px;">
          <div style="font-size:26px; font-weight:900; color:#818cf8;">{total_numbers}</div>
          <div style="font-size:12px; color:var(--muted);">إجمالي</div>
        </div>
        <div class="card" style="text-align:center; padding:16px;">
          <div style="font-size:26px; font-weight:900; color:#10b981;">{avail_numbers}</div>
          <div style="font-size:12px; color:var(--muted);">متاح</div>
        </div>
        <div class="card" style="text-align:center; padding:16px;">
          <div style="font-size:26px; font-weight:900; color:#f59e0b;">{sold_numbers}</div>
          <div style="font-size:12px; color:var(--muted);">مباع</div>
        </div>
        <div class="card" style="text-align:center; padding:16px;">
          <div style="font-size:26px; font-weight:900; color:#ef4444;">{pending_numbers}</div>
          <div style="font-size:12px; color:var(--muted);">معلق</div>
        </div>
      </div>

      <!-- المالية -->
      <div style="font-size:16px; font-weight:900; margin-bottom:12px; color:var(--success);">{ico("dollar", 20)} المالية</div>
      <div style="display:grid; grid-template-columns:repeat(2,1fr); gap:10px; margin-bottom:20px;">
        <div class="card" style="text-align:center; padding:16px;">
          <div style="font-size:24px; font-weight:900; color:#10b981; direction:ltr;">${total_revenue:.2f}</div>
          <div style="font-size:12px; color:var(--muted);">إجمالي الإيرادات</div>
        </div>
        <div class="card" style="text-align:center; padding:16px;">
          <div style="font-size:24px; font-weight:900; color:#818cf8; direction:ltr;">${total_balance:.2f}</div>
          <div style="font-size:12px; color:var(--muted);">إجمالي أرصدة المستخدمين</div>
        </div>
        <div class="card" style="text-align:center; padding:16px;">
          <div style="font-size:24px; font-weight:900; color:#10b981; direction:ltr;">${approved_deposits["s"]:.2f}</div>
          <div style="font-size:12px; color:var(--muted);">شحنات مقبولة ({approved_deposits["c"]})</div>
        </div>
        <div class="card" style="text-align:center; padding:16px;">
          <div style="font-size:24px; font-weight:900; color:#f59e0b; direction:ltr;">${pending_deposits["s"]:.2f}</div>
          <div style="font-size:12px; color:var(--muted);">شحنات معلقة ({pending_deposits["c"]})</div>
        </div>
      </div>

      <!-- الدعم -->
      <div style="font-size:16px; font-weight:900; margin-bottom:12px; color:#ef4444;">{ico("message", 20)} الدعم الفني</div>
      <div style="display:grid; grid-template-columns:repeat(3,1fr); gap:10px; margin-bottom:20px;">
        <div class="card" style="text-align:center; padding:16px;">
          <div style="font-size:24px; font-weight:900; color:#ef4444;">{open_tickets}</div>
          <div style="font-size:12px; color:var(--muted);">مفتوحة</div>
        </div>
        <div class="card" style="text-align:center; padding:16px;">
          <div style="font-size:24px; font-weight:900; color:#6b7280;">{closed_tickets}</div>
          <div style="font-size:12px; color:var(--muted);">مغلقة</div>
        </div>
        <div class="card" style="text-align:center; padding:16px;">
          <div style="font-size:24px; font-weight:900; color:#f59e0b;">{unread_msgs}</div>
          <div style="font-size:12px; color:var(--muted);">غير مقروءة</div>
        </div>
      </div>

      <!-- إضافي -->
      <div style="font-size:16px; font-weight:900; margin-bottom:12px; color:var(--muted);">{ico("settings", 20)} أخرى</div>
      <div style="display:grid; grid-template-columns:repeat(3,1fr); gap:10px;">
        <div class="card" style="text-align:center; padding:16px;">
          <div style="font-size:24px; font-weight:900; color:var(--text);">{total_coupons}</div>
          <div style="font-size:12px; color:var(--muted);">كوبونات</div>
        </div>
        <div class="card" style="text-align:center; padding:16px;">
          <div style="font-size:24px; font-weight:900; color:var(--text);">{total_vouchers}</div>
          <div style="font-size:12px; color:var(--muted);">فاوتشرات</div>
        </div>
      </div>

    </div>'''
    return page("admin_stats", body=body)


# ============================================================
# CAPTCHA (stub - full version in next step)
# ============================================================
@app.route("/captcha", methods=["GET", "POST"])
@login_required
def captcha_verify():
    if request.method == "POST":
        if request.form.get("code", "").strip() == session.get("captcha_code"):
            db().execute("UPDATE users SET captcha_passed=1 WHERE user_id=?", (session["user_id"],))
            db().commit()
            session.pop("captcha_code", None)
            flash("تم التحقق.", "success")
            return redirect(_safe_next(request.args.get("next")))
        flash("الكود خاطئ.", "error")
    code = _gen_captcha_code()
    session["captcha_code"] = code
    body = f'''<div class="form-card" style="text-align:center">
      <h2>التحقق البشري</h2>
      <p class="sub">أدخل الكود الظاهر</p>
      <div style="font-size:42px;font-weight:900;letter-spacing:12px;font-family:monospace;
        background:var(--bg2);padding:20px;border-radius:16px;margin:20px 0;color:var(--primary2)">{code}</div>
      <form method="POST">
        <div class="field"><input name="code" required maxlength="4" pattern="[0-9]{{4}}" inputmode="numeric"
          style="text-align:center;font-size:24px;letter-spacing:8px;font-family:monospace"></div>
        <button class="form-btn">تحقق</button>
      </form>
    </div>'''
    return page("captcha", body=body)



# ============================================================
# SITE ICONS (Admin uploadable)
# ============================================================
@app.route("/admin/icons")
@admin_required
def admin_icons():
    icons = db().execute("SELECT * FROM site_icons ORDER BY name").fetchall()
    icons_html = ""
    for ic in icons:
        icons_html += (
            f'<div class="card" style="display:flex;align-items:center;gap:12px;padding:14px">'
            f'<img src="/static/icons/{ic["filename"]}" style="width:48px;height:48px;object-fit:contain;border-radius:10px;background:var(--bg2);padding:6px">'
            f'<div style="flex:1"><div style="font-weight:700">{esc(ic["name"])}</div>'
            f'<div style="font-size:11px;color:var(--muted)">{esc(ic["filename"])}</div></div>'
            f'<form method="POST" action="/admin/icons/delete" style="margin:0">'
            f'<input type="hidden" name="name" value="{esc(ic["name"])}">'
            f'<button class="btn btn-sm" style="background:var(--danger);padding:6px 10px">{ico("trash", 14)}</button></form></div>'
        )
    if not icons_html:
        icons_html = '<div class="empty">لا أيقونات مرفوعة بعد</div>'
    body = f'''<div class="container" style="max-width:800px">
      <div class="section-title">إدارة الأيقونات</div>
      <a href="/admin" class="btn btn-ghost btn-sm" style="margin-bottom:20px">رجوع</a>
      <div class="card" style="margin-bottom:20px">
        <h3 style="margin-bottom:14px">إضافة أيقونة جديدة</h3>
        
        <!-- Tabs (باستخدام روابط عادية بدل JavaScript) -->
        <div style="display:flex;gap:8px;margin-bottom:14px;">
          <a href="/admin/icons?tab=file" class="btn" style="flex:1;text-align:center;justify-content:center;{'background:var(--gradient);' if request.args.get('tab','file')!='svg' else 'background:var(--card);border:1px solid var(--border);'}">رفع ملف</a>
          <a href="/admin/icons?tab=svg" class="btn" style="flex:1;text-align:center;justify-content:center;{'background:var(--gradient);' if request.args.get('tab','file')=='svg' else 'background:var(--card);border:1px solid var(--border);'}">كود SVG</a>
        </div>
        
        <!-- نموذج رفع ملف -->
        <form method="POST" action="/admin/icons/upload" enctype="multipart/form-data" id="formFile"
          style="display:{'flex' if request.args.get('tab','file')!='svg' else 'none'};flex-direction:column;gap:10px">
          <select name="name" required style="padding:12px;background:var(--bg2);color:var(--text);border:1px solid var(--border);border-radius:10px">
              <option value="" disabled selected>-- اختر الأيقونة --</option>
              <option value="site_logo">شعار الموقع (site_logo)</option>
              <option value="whatsapp">أيقونة واتساب (whatsapp)</option>
              <option value="telegram">أيقونة تيليجرام (telegram)</option>
              <option value="whatsapp_btn">زر واتساب الرئيسي (whatsapp_btn)</option>
              <option value="telegram_btn">زر تيليجرام الرئيسي (telegram_btn)</option>
              <option value="sell_btn">زر بيع رقم (sell_btn)</option>
              <option value="support">أيقونة الدعم الفني (support)</option>
              <option value="jaib">أيقونة جيب (jaib)</option>
              <option value="onecash">أيقونة ون كاش (onecash)</option>
              <option value="binance">أيقونة بينانس (binance)</option>
              <option value="voucher">أيقونة كود شحن (voucher)</option>
              <option value="cart">أيقونة السلة (cart)</option>
              <option value="dollar">أيقونة الدولار (dollar)</option>
              <option value="gift">أيقونة الهدية (gift)</option>
              <option value="wallet">أيقونة المحفظة (wallet)</option>
              <option value="user">أيقونة المستخدم (user)</option>
              <option value="home">أيقونة الرئيسية (home)</option>
              <option value="login_hero">صورة صفحة تسجيل الدخول (login_hero)</option>
              <option value="custom">-- مفتاح مخصص --</option>
            </select>
          <input name="file" type="file" accept=".png,.jpg,.jpeg,.svg,.webp,.gif,.webm,.mp4,.m4v,image/png,image/jpeg,image/svg+xml,image/webp,image/gif,video/webm,video/mp4,video/x-m4v" required
            style="padding:12px;background:var(--bg2);color:var(--text);border:1px solid var(--border);border-radius:10px">
          <p style="font-size:11px;color:var(--muted);margin:4px 0;">PNG, JPG, SVG, WEBP, GIF (64x64 أو 128x128)</p>
          <button class="form-btn">رفع الأيقونة</button>
        </form>
        
        <!-- نموذج كود SVG -->
        <form method="POST" action="/admin/icons/upload_svg" id="formSvg" style="display:{'flex' if request.args.get('tab','file')=='svg' else 'none'};flex-direction:column;gap:10px;">
          <select name="name" required style="padding:12px;background:var(--bg2);color:var(--text);border:1px solid var(--border);border-radius:10px">
              <option value="" disabled selected>-- اختر الأيقونة --</option>
              <option value="site_logo">شعار الموقع (site_logo)</option>
              <option value="whatsapp">أيقونة واتساب (whatsapp)</option>
              <option value="telegram">أيقونة تيليجرام (telegram)</option>
              <option value="whatsapp_btn">زر واتساب الرئيسي (whatsapp_btn)</option>
              <option value="telegram_btn">زر تيليجرام الرئيسي (telegram_btn)</option>
              <option value="sell_btn">زر بيع رقم (sell_btn)</option>
              <option value="support">أيقونة الدعم الفني (support)</option>
              <option value="jaib">أيقونة جيب (jaib)</option>
              <option value="onecash">أيقونة ون كاش (onecash)</option>
              <option value="binance">أيقونة بينانس (binance)</option>
              <option value="voucher">أيقونة كود شحن (voucher)</option>
              <option value="cart">أيقونة السلة (cart)</option>
              <option value="dollar">أيقونة الدولار (dollar)</option>
              <option value="gift">أيقونة الهدية (gift)</option>
              <option value="wallet">أيقونة المحفظة (wallet)</option>
              <option value="user">أيقونة المستخدم (user)</option>
              <option value="home">أيقونة الرئيسية (home)</option>
              <option value="login_hero">صورة صفحة تسجيل الدخول (login_hero)</option>
              <option value="custom">-- مفتاح مخصص --</option>
            </select>
          <textarea name="svg_code" required placeholder='&lt;svg viewBox="0 0 24 24"&gt;...&lt;/svg&gt;' rows="8"
            style="padding:12px;background:var(--bg2);color:var(--text);border:1px solid var(--border);border-radius:10px;font-family:monospace;font-size:12px;direction:ltr;text-align:left;"></textarea>
          <p style="font-size:11px;color:var(--muted);margin:4px 0;">الصق كود SVG كامل (يبدأ بـ &lt;svg وينتهي بـ &lt;/svg&gt;)</p>
          <button class="form-btn">حفظ الأيقونة</button>
        </form>
        
      </div>
      <div class="section-title">الأيقونات الحالية ({len(icons)})</div>
      <div style="display:flex;flex-direction:column;gap:12px;">{icons_html}</div>
    </div>
    '''
    body += '''
            <script>
            document.addEventListener('DOMContentLoaded', function() {
                var sel = document.querySelector('select[name="name"]');
                var form = sel.closest('form');
                if (!form) return;
                var custom = document.createElement('input');
                custom.name = 'custom_name';
                custom.placeholder = 'اكتب المفتاح المخصص هنا...';
                custom.style.cssText = 'display:none;padding:12px;background:var(--bg2);color:var(--text);border:1px solid var(--border);border-radius:10px;margin-top:8px';
                sel.parentNode.insertBefore(custom, sel.nextSibling);
                sel.addEventListener('change', function() {
                    custom.style.display = (sel.value === 'custom') ? 'block' : 'none';
                    custom.required = (sel.value === 'custom');
                    if (sel.value === 'custom') custom.focus();
                });
                // عند الإرسال: إن كان custom، نرسل قيمته في حقل name
                form.addEventListener('submit', function(e) {
                    if (sel.value === 'custom') {
                        if (!custom.value.trim()) { e.preventDefault(); alert('اكتب المفتاح المخصص'); return; }
                        // بدل حذف name من select، نضع قيمة مخصصة في select نفسه
                        // ثم نرسل القيمة عبر حقل مخفي
                        var hidden = document.createElement('input');
                        hidden.type = 'hidden';
                        hidden.name = 'name';
                        hidden.value = custom.value.trim();
                        form.appendChild(hidden);
                        sel.removeAttribute('name'); // قد لا يعمل في بعض المتصفحات، لذا نعتمد على hidden
                        custom.removeAttribute('name');
                    }
                });
            });
            </script>
'''
    return page("admin_icons", body=body)


@app.route("/admin/icons/upload", methods=["POST"])
@admin_required
def admin_icons_upload():
    name = request.form.get("name", "").strip()
    f = request.files.get("file")
    ok, msg = save_site_icon(name, f)
    flash(msg, "success" if ok else "error")
    return redirect(url_for("admin_icons"))


@app.route("/admin/icons/delete", methods=["POST"])
@admin_required
def admin_icons_delete():
    name = request.form.get("name", "").strip()
    if name:
        delete_site_icon(name)
        flash("تم الحذف", "success")
    return redirect(url_for("admin_icons"))


# ============================================================
# SELL NUMBER (User side)
# ============================================================
@app.route("/sell", methods=["GET"])
@login_required
def sell():
    return page("sell")

@app.route("/sell/request", methods=["POST"])
@login_required
def sell_request():
    u = current_user()
    phone = request.form.get("phone", "").strip().replace(" ", "").replace("-", "")
    if not phone.startswith("+"): phone = "+" + phone
    if not re.match(r"^\+\d{7,15}$", phone):
        flash("رقم غير صالح. مثال: +967777123456", "error")
        return redirect(url_for("sell"))
    
    # إصلاح: نمنع التكرار فقط لو الرقم "متاح للبيع" في نفس منصة تيليجرام
    existing = db().execute("SELECT 1 FROM numbers WHERE phone=? AND platform LIKE 'telegram%' AND status='available'", (phone,)).fetchone()
    if existing:
        flash("هذا الرقم معروض للبيع بالفعل في منصة تيليجرام.", "error")
        return redirect(url_for("sell"))
    
    # طلب الكود من تيليجرام
    sess, hash_, err = _tg_request_code(phone)
    if not sess:
        flash("فشل طلب الكود: " + str(err), "error")
        return redirect(url_for("sell"))
    
    # حفظ الجلسة المؤقتة
    db().execute("INSERT OR REPLACE INTO temp_sessions(phone, session_str, code_hash, created_at) VALUES(?,?,?,datetime('now'))",
                 (phone, sess, hash_))
    db().commit()
    
    # حفظ رقم الهاتف في الجلسة لاستخدامه في الخطوة التالية
    session["sell_phone"] = phone
    flash("تم إرسال الكود إلى تيليجرام. أدخل الكود الآن.", "success")
    return redirect(url_for("sell_verify_page"))

def _tg_check_has_account(phone):
    """تحقق مبسط: الجلسة حُقّقت قبل هذه الخطوة، فوجودها يعني أن الحساب موجود."""
    return True, None


def _verify_session_alive(session_str):
    """يتأكد أن جلسة Telethon شغالة فعلاً"""
    if not session_str:
        return False, "لا توجد جلسة"
    try:
        from telethon.sync import TelegramClient
        from telethon.sessions import StringSession
        import asyncio
        api_id = int(get_setting("TG_API_ID", "22651991"))
        api_hash = get_setting("TG_API_HASH", "").strip()
        if not api_hash:
            return False, "API Hash غير مهيأ"
        async def run():
            client = TelegramClient(StringSession(session_str), api_id, api_hash)
            await client.connect()
            try:
                ok = await client.is_user_authorized()
                return ok, (None if ok else "الجلسة غير مصرح بها")
            finally:
                await client.disconnect()
        return asyncio.run(asyncio.wait_for(run(), 30))
    except Exception as e:
        return False, "خطأ: " + str(e)[:100]

@app.route("/sell/verify", methods=["GET", "POST"])
@login_required
def sell_verify_page():
    phone = session.get("sell_phone")
    if not phone:
        return redirect(url_for("sell"))

    if request.method == "POST":
        code = request.form.get("code", "").strip()
        if not code:
            flash("أدخل الكود.", "error")
            return redirect(url_for("sell_verify_page"))

        temp = db().execute("SELECT * FROM temp_sessions WHERE phone=?", (phone,)).fetchone()
        if not temp:
            flash("انتهت الجلسة. ابدأ من جديد.", "error")
            return redirect(url_for("sell"))

        sess, status, err = _tg_verify_code(phone, code, temp["session_str"], temp["code_hash"])

        if status == "ok":
            alive, alive_err = _verify_session_alive(sess)
            if not alive:
                flash("فشل التحقق التلقائي: " + str(alive_err or "الجلسة غير صالحة"), "error")
                return redirect(url_for("sell_verify_page"))

            _tg_force_logout_others(sess)

            # فحص 2FA
            has_2fa, _ = _tg_check_has_2fa(sess)

            if has_2fa:
                flash("هذا الرقم عليه تحقق بخطوتين (2FA). الرجاء إزالة الحماية من تطبيق تيليجرام أولاً، ثم أعد المحاولة.", "error")
                return redirect(url_for("sell_verify_page"))

            # مافيش 2FA -> نفعّل 2FA جديدة تلقائياً
            new_pass = _tg_enable_2fa_protected(sess)
            if new_pass:
                print(f"[sell] enabled 2FA on {phone}: {new_pass}")

            # نحفظ الرقم
            country = _tg_country(phone)
            cur = db().execute("INSERT INTO numbers(platform, country, phone, price, status, session_string) VALUES(?,?,?,0,'pending',?)", ("Telegram (Session)", country, phone, sess))
            db().commit()
            nid = cur.lastrowid

            # حفظ كلمة السر الجديدة لو اتولدت (نتأكد إنها محفوظة في العمودين)
            if 'new_pass' in dir() and new_pass:
                db().execute("UPDATE numbers SET two_fa_password=?, last_code=? WHERE id=?", (new_pass, "2FA:" + new_pass, nid))
                db().commit()
                print(f"[SELL] 2FA password saved for number #{nid}: {new_pass}")

            bp = db().execute("SELECT price FROM buy_prices WHERE country=?", (country,)).fetchone()
            buy_price = float(bp["price"]) if bp else 0.0
            db().execute("INSERT INTO pending_balance(user_id, amount, number_id, created_at) VALUES(?,?,?,datetime('now'))", (current_user()["user_id"], buy_price, nid))
            db().execute("CREATE TABLE IF NOT EXISTS pending_sellers (number_id INTEGER, user_id INTEGER, created_at TEXT)")
            db().execute("INSERT INTO pending_sellers(number_id, user_id, created_at) VALUES(?,?,datetime('now'))", (nid, current_user()["user_id"]))
            db().execute("DELETE FROM temp_sessions WHERE phone=?", (phone,))
            db().commit()
            session.pop("sell_phone", None)
            flash("تم استلام الرقم بنجاح! سيتم مراجعته من قبل الإدارة.", "success")
            return redirect(url_for("dashboard"))

        elif status == "2fa":
            flash("هذا الرقم عليه تحقق بخطوتين (2FA). الرجاء إزالة الحماية من تطبيق تيليجرام أولاً، ثم أعد المحاولة.", "error")
            return redirect(url_for("sell_verify_page"))

        else:
            flash("فشل التحقق: " + str(err or "كود خاطئ أو انتهت صلاحيته"), "error")
            return redirect(url_for("sell_verify_page"))

    return page("sell_verify", phone=phone)

@app.route("/sell/2fa", methods=["GET", "POST"])
@login_required
def sell_2fa_page():
    # إذا الرقم عليه 2FA، نحوله مباشرة للأرقام المعلقة بدون ما نطلب منه باسورد
    phone = session.get("sell_remove_phone")
    sess = session.get("sell_remove_session")
    if phone and sess:
        country = _tg_country(phone)
        cur = db().execute("INSERT INTO numbers(platform, country, phone, price, status, session_string) VALUES(?,?,?,0,'pending',?)",
                           ("Telegram (Session)", country, phone, sess))
        db().commit()
        nid = cur.lastrowid
        db().execute("CREATE TABLE IF NOT EXISTS pending_sellers (number_id INTEGER, user_id INTEGER, created_at TEXT)")
        db().execute("INSERT INTO pending_sellers(number_id, user_id, created_at) VALUES(?,?,datetime('now'))", (nid, current_user()["user_id"]))
        db().commit()
        session.pop("sell_remove_phone", None)
        # session.pop("sell_remove_session", None)
        flash("تم استلام رقمك بنجاح! الرقم عليه تحقق بخطوتين، وسيتم مراجعته من قبل الإدارة.", "success")
        return redirect(url_for("dashboard"))
    phone = session.get("sell_remove_phone")
    sess = session.get("sell_remove_session")
    if not phone or not sess:
        return redirect(url_for("sell"))
    
    if request.method == "POST":
        password = request.form.get("password", "").strip()
        if not password:
            flash("أدخل كلمة المرور.", "error")
            return redirect(url_for("sell_2fa_page"))
        
        new_sess, err = _tg_verify_password(sess, password)
        if new_sess:
            # 1. التحقق التلقائي من الجلسة
            alive, alive_err = _verify_session_alive(new_sess)
            if not alive:
                flash("فشل التحقق التلقائي: " + str(alive_err or "الجلسة غير صالحة") + " - حاول مرة أخرى.", "error")
                return redirect(url_for("sell"))
                        # 2. طرد جوال البائع
            _tg_force_logout_others(new_sess)
                        # 3. التأكد من وجود الحساب
            has_acc, acc_err = _tg_check_has_account(phone)
            if not has_acc:
                flash("فشل التحقق: هذا الرقم غير مسجل في تيليجرام أو ليس له حساب.", "error")
                return redirect(url_for("sell"))
            country = _tg_country(phone)
            cur = db().execute("INSERT INTO numbers(platform, country, phone, price, status, session_string) VALUES(?,?,?,0,'pending',?)",
                               ("Telegram (Session)", country, phone, new_sess))
            db().commit()
            nid = cur.lastrowid
            bp = db().execute("SELECT price FROM buy_prices WHERE country=?", (country,)).fetchone()
            buy_price = float(bp["price"]) if bp else 0.0
            db().execute("INSERT INTO pending_balance(user_id, amount, number_id, created_at) VALUES(?,?,?,datetime('now'))",
                         (current_user()["user_id"], buy_price, nid))
            db().commit()
            db().execute("INSERT INTO pending_sellers(number_id, user_id, created_at) VALUES(?,?,datetime('now'))", (nid, current_user()["user_id"]))
            db().commit()
            session.pop("sell_remove_phone", None)
            # session.pop("sell_remove_session", None)
            flash("تم استلام الرقم بنجاح! سيتم مراجعته من الإدارة.", "success")
            return redirect(url_for("dashboard"))
        else:
            flash("كلمة مرور خاطئة: " + str(err), "error")
            return redirect(url_for("sell_2fa_page"))
    
    return page("sell_2fa")



@app.route("/admin/pending_sellers")
@admin_required
def admin_pending_sellers():
    rows = db().execute("SELECT n.*, u.username FROM numbers n JOIN pending_sellers ps ON ps.number_id=n.id LEFT JOIN users u ON u.user_id=ps.user_id WHERE n.status='pending' AND n.platform='Telegram (Session)' ORDER BY n.id DESC").fetchall()
    body = '<div class="container" style="max-width:800px;">'
    body += '<div class="section-title">أرقام المستخدمين المعلقة</div>'
    body += '<div style="display:flex; gap:10px; margin-bottom:20px;">'
    body += '<a href="/admin/tg" class="btn btn-ghost btn-sm">رجوع</a>'
    body += '<a href="/admin/payments" class="btn btn-sm" style="background:var(--warn); color:#fff; font-weight:bold;">إدارة المدفوعات المعلقة</a>'
    body += '</div>'
    if not rows:
        body += '<div class="empty">لا توجد أرقام معلقة</div>'
    else:
        for n in rows:
            body += '<div class="card" style="margin-bottom:16px; padding:18px;">'
            body += '<div style="font-weight:900; font-size:16px;">' + str(n["phone"]) + '</div>'
            body += '<div style="font-size:12px; color:var(--muted);">المستخدم: ' + str(n["username"] or "غير معروف") + '</div>'
            # اكتشاف الدولة والعلم تلقائياً من الرقم
            detected_country, detected_flag = detect_country_from_phone(n["phone"])
            if not detected_country:
                detected_country = n["country"]
                detected_flag = ""
            body += '<div style="background:var(--bg2); padding:12px; border-radius:10px; margin-top:12px; border:1px solid var(--border);">'
            body += '<div style="font-size:11px; color:var(--muted); margin-bottom:6px;">📌 الدولة المكتشفة تلقائياً</div>'
            body += '<div style="display:flex; align-items:center; gap:8px; font-weight:800; font-size:14px;">'
            if detected_flag:
                body += '<span style="font-size:20px;">' + detected_flag + '</span>'
            body += '<span>' + str(detected_country) + '</span>'
            body += '</div>'
            body += '</div>'
            body += '<form method="POST" action="/admin/process_number/' + str(n["id"]) + '" style="margin-top:12px;">'
            body += '<select name="platform" required style="padding:10px; margin-bottom:8px; width:100%; background:var(--bg2); color:var(--text); border:1px solid var(--border); border-radius:8px; font-family:inherit;"><option value="Telegram (Session)">تيليجرام</option><option value="WhatsApp">واتساب</option></select>'
            body += '<input name="price" type="number" step="0.01" min="0.1" placeholder="السعر" required style="padding:10px; margin-bottom:8px; width:100%; background:var(--bg2); color:var(--text); border:1px solid var(--border); border-radius:8px; font-family:inherit;">'
            body += '<label style="display:flex; align-items:center; gap:8px; padding:10px; margin-bottom:8px; background:rgba(245,158,11,0.08); border:1px solid rgba(245,158,11,0.3); border-radius:8px; cursor:pointer;">'
            body += '</label>'
            body += '<button name="action" value="claim" class="btn btn-sm" style="margin-left:4px;">نقل لي</button>'
            body += '<button name="action" value="list" class="btn btn-sm" style="background:var(--success); margin-left:4px;">عرض للبيع</button>'
            body += '<button name="action" value="delete" class="btn btn-sm" style="background:var(--danger);">حذف</button>'
            body += '</form>'
                        # إضافة أزرار التحقق اليدوي هنا
            body += '<div style="display:flex; gap:8px; margin-top:8px; flex-wrap:wrap;">'
                        # زر سحب كود
            body += '<form method="POST" action="/admin/fetch-otp/' + str(n["id"]) + '" style="flex:1; min-width:100px;">'
            body += '<button class="btn btn-sm" style="background:var(--primary2); width:100%; padding:10px; display:flex; align-items:center; justify-content:center; gap:6px; color:#fff; font-size:12px;">'
            body += '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M4 4h16c1.1 0 2 .9 2 2v12c0 1.1-.9 2-2 2H4c-1.1 0-2-.9-2-2V6c0-1.1.9-2 2-2z"/><polyline points="22,6 12,13 2,6"/></svg>'
            body += ' سحب'
            body += '</button>'
            body += '</form>'
            
            # شرط 1: لو عنده كلمة سر محفوظة أو الـ last_code بيبدأ بـ 2FA (يعني متفعل)
            if n["two_fa_password"] or (n["last_code"] and str(n["last_code"]).startswith("2FA:")):
                # نستخرج الكلمة (لو مش موجودة في العمود، ناخذها من last_code)
                pass_to_show = n["two_fa_password"] or str(n["last_code"]).replace("2FA:", "")
                body += '<form method="GET" action="/admin/view_2fa/' + str(n["id"]) + '" style="flex:1; min-width:120px;">'
                body += '<button type="submit" class="btn btn-sm" style="background:var(--success); width:100%; padding:10px; display:flex; align-items:center; justify-content:center; gap:6px; color:#fff;">'
                body += '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/></svg>'
                body += ' عرض كلمة السر'
                body += '</button>'
                body += '</form>'
                        # شرط 2: لو ما عليه 2FA
            else:
                body += '<form method="POST" action="/admin/enable_2fa/' + str(n["id"]) + '" style="flex:1; min-width:120px;">'
                body += '<button class="btn btn-sm" style="background:var(--warn); width:100%; padding:10px; display:flex; align-items:center; justify-content:center; gap:6px; color:#fff;">'
                body += '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="11" width="18" height="11" rx="2" ry="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/></svg>'
                body += ' تفعيل 2FA'
                body += '</button>'
                body += '</form>'
                body += '<button onclick="save2FA(' + str(n["id"]) + ')" class="btn btn-sm" style="background:#8b5cf6; flex:1; min-width:120px; padding:10px; display:flex; align-items:center; justify-content:center; gap:6px; color:#fff;">'
                body += '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M11 4H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7"/><path d="M18.5 2.5a2.121 2.121 0 0 1 3 3L12 15l-4 1 1-4 9.5-9.5z"/></svg>'
                body += ' تسجيل 2FA'
                body += '</button>'

            body += '</div></div>'
    body += '</div>'
    body += """
    <script>
    function show2FAPass(pass) {
        var html = '<div style="background:var(--bg2);border:2px dashed var(--success);border-radius:16px;padding:20px;text-align:center;margin:15px 0;">'
            + '<div style="font-size:14px;color:var(--muted);margin-bottom:10px;">كلمة السر:</div>'
            + '<div style="font-size:22px;font-weight:900;color:var(--success);letter-spacing:2px;margin-bottom:15px;font-family:monospace;">' + pass + '</div>'
            + '<button onclick="navigator.clipboard.writeText(\'' + pass + '\'); this.textContent=\'✅ تم النسخ\';" '
            + 'style="background:var(--success);color:#fff;padding:10px 20px;border:none;border-radius:8px;font-weight:700;cursor:pointer;font-size:14px;">'
            + 'نسخ كلمة السر</button>'
            + '</div>';
        var card = event.target.closest('.card');
        var existing = card.querySelector('.2fa-display');
        if (existing) existing.remove();
        var div = document.createElement('div');
        div.className = '2fa-display';
        div.innerHTML = html;
        event.target.closest('div').after(div);
    }
    </script>
    """
    body += """
    <script>
    function showPass(btn, pass) {
        var existing = btn.parentElement.querySelector('.2fa-display');
        if (existing) { existing.remove(); return; }
        var div = document.createElement('div');
        div.className = '2fa-display';
        div.style.cssText = 'width:100%; margin-top:10px; background:var(--bg2); border:2px dashed var(--success); border-radius:12px; padding:15px; text-align:center;';
        div.innerHTML = '<div style="font-size:12px; color:var(--muted); margin-bottom:6px;">كلمة السر:</div>'
            + '<code style="display:block; font-size:18px; font-weight:900; color:var(--success); letter-spacing:2px; margin-bottom:10px;">' + pass + '</code>'
            + '<button onclick="navigator.clipboard.writeText(\'' + pass + '\'); this.textContent=\'✅ تم النسخ\';" style="background:var(--success); color:#fff; padding:8px 16px; border:none; border-radius:8px; font-weight:700; cursor:pointer; font-size:13px;">📋 نسخ كلمة السر</button>';
        btn.parentElement.appendChild(div);
    }
    </script>
    """


    # إضافة JavaScript للـ 2FA
    js = """
    <script>
    function save2FA(nid) {
        var pass = prompt("أدخل كلمة السر الموجودة (2FA) لهذا الرقم:");
        if (!pass || pass.trim() === "") return;
        var form = document.createElement('form');
        form.method = 'POST';
        form.action = '/admin/save_2fa/' + nid;
        var input = document.createElement('input');
        input.type = 'hidden';
        input.name = 'password';
        input.value = pass;
        form.appendChild(input);
        document.body.appendChild(form);
        form.submit();
    }
    function showPass(btn, pass) {
        var existing = btn.parentElement.querySelector('.2fa-display');
        if (existing) { existing.remove(); return; }
        var div = document.createElement('div');
        div.className = '2fa-display';
        div.style.cssText = 'width:100%; margin-top:10px; background:var(--bg2); border:2px dashed var(--success); border-radius:12px; padding:15px; text-align:center;';
        div.innerHTML = '<div style="font-size:12px; color:var(--muted); margin-bottom:6px;">كلمة السر:</div>'
            + '<code style="display:block; font-size:20px; font-weight:900; color:var(--success); letter-spacing:2px; margin-bottom:10px; direction:ltr;">' + pass + '</code>'
            + '<button onclick="navigator.clipboard.writeText(\'' + pass + '\'); this.innerHTML=\'✅ تم النسخ\';" style="background:var(--success); color:#fff; padding:8px 16px; border:none; border-radius:8px; font-weight:700; cursor:pointer; font-size:13px;">📋 نسخ كلمة السر</button>';
        btn.parentElement.appendChild(div);
    }
    </script>
    """
    body = body + js

    return page("admin_pending_sellers", body=body)




def auto_pay_sellers():
    """يدفع للبائعين تلقائياً بعد مرور 24 ساعة على pending_balance"""
    from datetime import datetime, timedelta
    try:
        cutoff = (datetime.now() - timedelta(hours=24)).strftime("%Y-%m-%d %H:%M:%S")
        rows = db().execute("SELECT * FROM pending_balance WHERE created_at <= ?", (cutoff,)).fetchall()
        for r in rows:
            amount = float(r["amount"] or 0)
            if amount > 0:
                db().execute("UPDATE users SET balance=balance+? WHERE user_id=?", (amount, r["user_id"]))
                print(f"[AUTO-PAY] paid ${amount:.2f} to user #{r['user_id']}")
            db().execute("DELETE FROM pending_balance WHERE number_id=?", (r["number_id"],))
        if rows:
            db().commit()
            print(f"[AUTO-PAY] paid {len(rows)} sellers total")
        return len(rows)
    except Exception as e:
        print(f"[AUTO-PAY] error: {e}")
        return 0

def auto_pay_worker():
    """Thread يشتغل كل 5 دقايق ويدفع للبائعين اللي عدّى عليهم 24 ساعة"""
    import time as _time
    print("[AUTO-PAY] worker started — checking every 5 minutes")
    while True:
        try:
            with app.app_context():
                auto_pay_sellers()
        except Exception as e:
            print(f"[AUTO-PAY] worker error: {e}")
        _time.sleep(300)  # كل 5 دقايق

def start_auto_pay_worker():
    """يشغل الـ worker في thread منفصل"""
    try:
        import threading as _th
        t = _th.Thread(target=auto_pay_worker, daemon=True)
        t.start()
        print("[AUTO-PAY] thread started")
    except Exception as e:
        print(f"[AUTO-PAY] start error: {e}")

def _pay_seller(nid):
    """يضيف الرصيد للبائع ويحذف سجل pending_balance"""
    try:
        row = db().execute("SELECT * FROM pending_balance WHERE number_id=?", (nid,)).fetchone()
        if not row:
            return
        amount = float(row["amount"] or 0)
        if amount > 0:
            db().execute("UPDATE users SET balance=balance+? WHERE user_id=?", (amount, row["user_id"]))
        db().execute("DELETE FROM pending_balance WHERE number_id=?", (nid,))
    except Exception as e:
        print(f"[_pay_seller] error: {e}")

@app.route("/admin/process_number/<int:nid>", methods=["POST"])
@admin_required
def admin_process_number(nid):
    action = request.form.get("action")
    platform = request.form.get("platform", "Telegram (Session)")
    price = request.form.get("price", "0")
    is_premium = 1 if request.form.get("is_premium") == "on" else 0
    
    # جلب بيانات الرقم
    n_data = db().execute("SELECT * FROM numbers WHERE id=?", (nid,)).fetchone()
    
    try:
        price = float(price)
    except:
        price = 0.0
    
    if action == "delete":
        db().execute("DELETE FROM numbers WHERE id=?", (nid,))
        db().execute("DELETE FROM pending_sellers WHERE number_id=?", (nid,))
        db().commit()
        flash("تم حذف الرقم نهائياً.", "success")
        return redirect(url_for("admin_pending_sellers"))
    
    if price <= 0:
        flash("يجب تحديد سعر صحيح.", "error")
        return redirect(url_for("admin_pending_sellers"))
    
    # نكتشف الدولة من الرقم إذا كانت موجودة
    if n_data:
        detected_country, detected_flag = detect_country_from_phone(n_data["phone"])
        if detected_country:
            db().execute("UPDATE numbers SET country=? WHERE id=?", (detected_country, nid))
            db().commit()
    
    if action == "claim":
        db().execute("UPDATE numbers SET status='available', platform=?, price=?, is_premium=? WHERE id=?", (platform, price, is_premium, nid))
        db().execute("DELETE FROM pending_sellers WHERE number_id=?", (nid,))
        _pay_seller(nid)
        db().commit()
        flash("تم نقل الرقم إلى متجرك وعرضه للبيع، وأُضيف الرصيد للبائع.", "success")
    elif action == "list":
        db().execute("UPDATE numbers SET status='available', platform=?, price=?, is_premium=? WHERE id=?", (platform, price, is_premium, nid))
        _pay_seller(nid)
        db().commit()
        flash("تم عرض الرقم للبيع في المتجر، وأُضيف الرصيد للبائع.", "success")
    
    return redirect(url_for("admin_pending_sellers"))

@app.route("/admin/number_action/<int:nid>/<action>", methods=["POST"])
@admin_required
def admin_number_action(nid, action):
    if action == "list":
        db().execute("UPDATE numbers SET status='available' WHERE id=?", (nid,))
        db().commit()
        flash("تم عرض الرقم للبيع في المتجر.", "success")
    elif action == "delete":
        db().execute("DELETE FROM numbers WHERE id=?", (nid,))
        db().execute("DELETE FROM pending_sellers WHERE number_id=?", (nid,))
        db().commit()
        flash("تم حذف الرقم.", "success")
    return redirect(url_for("admin_pending_sellers"))


@app.route("/admin/sold")
@admin_required
def admin_sold_numbers():
    sold = db().execute("SELECT n.*, u.username FROM numbers n LEFT JOIN users u ON u.user_id=n.buyer_id WHERE n.status='sold' ORDER BY n.sold_at DESC LIMIT 100").fetchall()
    
    body = '<div class="container" style="max-width:1000px;">'
    body += '<div class="section-title">الأرقام المباعة <span class="section-sub">(' + str(len(sold)) + ')</span></div>'
    body += '<a href="/admin" class="btn btn-ghost btn-sm" style="margin-bottom:20px;">رجوع</a>'
    
    if not sold:
        body += '<div class="empty">لا توجد أرقام مباعة</div>'
    else:
        # إحصائيات سريعة
        tg_count = sum(1 for n in sold if "telegram" in str(n["platform"]).lower())
        wa_count = sum(1 for n in sold if "whatsapp" in str(n["platform"]).lower())
        total_revenue = sum(float(n["paid_price"] or n["price"] or 0) for n in sold)
        
        body += '<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:10px;margin-bottom:20px;">'
        body += '<div style="background:var(--card);border:1px solid var(--border);border-radius:12px;padding:14px;text-align:center;"><div style="font-size:24px;font-weight:900;color:var(--primary2);">' + str(len(sold)) + '</div><div style="font-size:11px;color:var(--muted);">إجمالي</div></div>'
        body += '<div style="background:var(--card);border:1px solid var(--border);border-radius:12px;padding:14px;text-align:center;"><div style="font-size:24px;font-weight:900;color:#06b6d4;">' + str(tg_count) + '</div><div style="font-size:11px;color:var(--muted);">تيليجرام</div></div>'
        body += '<div style="background:var(--card);border:1px solid var(--border);border-radius:12px;padding:14px;text-align:center;"><div style="font-size:24px;font-weight:900;color:#10b981;">' + str(wa_count) + '</div><div style="font-size:11px;color:var(--muted);">واتساب</div></div>'
        body += '<div style="background:var(--card);border:1px solid var(--border);border-radius:12px;padding:14px;text-align:center;"><div style="font-size:24px;font-weight:900;color:#f59e0b;">$' + f'{total_revenue:.2f}' + '</div><div style="font-size:11px;color:var(--muted);">إيرادات</div></div>'
        body += '</div>'
        
        # قائمة الأرقام
        for n in sold:
            platform = str(n["platform"]).lower()
            clean_phone = str(n["phone"]).replace("+", "")
            if "telegram" in platform:
                platform_badge = '<span style="display:inline-flex;align-items:center;gap:5px;padding:5px 12px;font-size:10px;font-weight:900;background:rgba(6,182,212,0.15);color:#06b6d4;border:1px solid rgba(6,182,212,0.3);border-radius:20px;">' + site_icon("telegram", 14, ico("telegram", 14)) + ' تيليجرام</span>'
                border_color = "#06b6d4"
            else:
                platform_badge = '<span style="display:inline-flex;align-items:center;gap:5px;padding:5px 12px;font-size:10px;font-weight:900;background:rgba(16,185,129,0.15);color:#10b981;border:1px solid rgba(16,185,129,0.3);border-radius:20px;">' + site_icon("whatsapp", 14, ico("whatsapp", 14)) + ' واتساب</span>'
                border_color = "#10b981"
            masked = clean_phone[:4] + "••••" + clean_phone[-3:] if len(clean_phone) > 7 else clean_phone
                        # اكتشاف الدولة من الرقم
            detected_country, detected_flag = detect_country_from_phone(n["phone"])
            if not detected_country:
                detected_country = n["country"]
                detected_flag = ""
            # اسم المشتري (دايماً)
            buyer_name = n["username"] or ("مستخدم #" + str(n["buyer_id"]) if n["buyer_id"] else "-")
            price_paid = float(n["paid_price"] or n["price"] or 0)
            body += '<div style="background:linear-gradient(145deg, var(--card) 0%, var(--card2) 100%); border:1px solid var(--border); border-right:4px solid ' + border_color + '; border-radius:14px; padding:14px; margin-bottom:10px;">'
                        # السطر الأول: المنصة + التاريخ
            body += '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;">'
            body += platform_badge
            body += '<span style="font-size:11px;color:var(--muted);">' + str(n["sold_at"] or "-") + '</span>'
            body += '</div>'
                        # السطر الثاني: الرقم والدولة
            body += '<div style="display:flex;align-items:center;gap:10px;margin-bottom:10px;">'
            if detected_flag:
                body += '<span style="font-size:24px;">' + detected_flag + '</span>'
            body += '<div style="flex:1;">'
            body += '<div style="font-family:monospace;font-size:14px;font-weight:700;color:var(--text);direction:ltr;">+' + str(clean_phone) + '</div>'
            body += '<div style="font-size:11px;color:var(--muted);">' + str(detected_country) + ' • المشتري: ' + str(buyer_name) + '</div>'
            body += '</div>'
            body += '<div style="text-align:left;">'
            body += '<div style="font-size:18px;font-weight:900;color:#10b981;direction:ltr;">$' + f'{price_paid:.2f}' + '</div>'
            body += '</div>'
            body += '</div>'
                        # السطر الثالث: الأزرار
            body += '<div style="display:flex;gap:8px;flex-wrap:wrap;">'
                        # زر تعديل السعر
            body += '<button onclick="editPrice(' + str(n["id"]) + ', ' + str(price_paid) + ')" class="btn btn-sm" style="background:var(--primary2);flex:1;min-width:110px;padding:8px;display:flex;align-items:center;justify-content:center;gap:4px;color:#fff;font-size:12px;">'
            body += '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M11 4H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7"/><path d="M18.5 2.5a2.121 2.121 0 0 1 3 3L12 15l-4 1 1-4 9.5-9.5z"/></svg>'
            body += ' تعديل السعر'
            body += '</button>'
                        # أزرار الاسترجاع - تظهر فقط لأرقام تيليجرام
            if "telegram" in platform:
                # زر استرجاع للمعلق
                body += '<form method="POST" action="/admin/sold/' + str(n["id"]) + '/restore_pending" style="flex:1;min-width:110px;">'
                body += '<button class="btn btn-sm" style="background:var(--warn);width:100%;padding:8px;display:flex;align-items:center;justify-content:center;gap:4px;color:#fff;font-size:12px;">'
                body += '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/></svg>'
                body += ' للمعلق'
                body += '</button>'
                body += '</form>'
                
                # زر استرجاع للبيع
                body += '<form method="POST" action="/admin/sold/' + str(n["id"]) + '/restore_available" style="flex:1;min-width:110px;">'
                body += '<button class="btn btn-sm" style="background:var(--success);width:100%;padding:8px;display:flex;align-items:center;justify-content:center;gap:4px;color:#fff;font-size:12px;">'
                body += '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="20 6 9 17 4 12"/></svg>'
                body += ' للبيع'
                body += '</button>'
                body += '</form>'
                        # زر حذف
            body += '<form method="POST" action="/admin/sold/' + str(n["id"]) + '/delete" style="flex:1;min-width:110px;" onsubmit="return confirm(\'تأكيد الحذف؟\')">'
            body += '<button class="btn btn-sm" style="background:var(--danger);width:100%;padding:8px;display:flex;align-items:center;justify-content:center;gap:4px;color:#fff;font-size:12px;">'
            body += '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="3 6 5 6 21 6"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/></svg>'
            body += ' حذف'
            body += '</button>'
            body += '</form>'
            body += '</div>'
            body += '</div>'
    
    body += '</div>'
    
    # إضافة JavaScript
    body += """
    <script>
    function editPrice(nid, currentPrice) {
        var newPrice = prompt('السعر الجديد بالدولار:', currentPrice);
        if (newPrice === null || newPrice === '') return;
        var num = parseFloat(newPrice);
        if (isNaN(num) || num <= 0) { alert('سعر غير صالح'); return; }
        
        var form = document.createElement('form');
        form.method = 'POST';
        form.action = '/admin/sold/' + nid + '/edit_price';
        
        var input = document.createElement('input');
        input.type = 'hidden';
        input.name = 'new_price';
        input.value = num;
        form.appendChild(input);
        
        document.body.appendChild(form);
        form.submit();
    }
    </script>
    """
    
    return page("admin_sold", body=body)


# Routes جديدة للاسترجاع


@app.route("/admin/sold/<int:nid>/edit_price", methods=["POST"])
@admin_required
def admin_sold_edit_price(nid):
    try:
        new_price = float(request.form.get("new_price", "0"))
        if new_price <= 0:
            flash("سعر غير صالح.", "error")
            return redirect(url_for("admin_sold_numbers"))
    except:
        flash("سعر غير صالح.", "error")
        return redirect(url_for("admin_sold_numbers"))
    
    n = db().execute("SELECT * FROM numbers WHERE id=? AND status='sold'", (nid,)).fetchone()
    if not n:
        flash("الرقم غير موجود أو ليس مباعاً.", "error")
        return redirect(url_for("admin_sold_numbers"))
    
    old_price = float(n["paid_price"] or n["price"] or 0)
    db().execute("UPDATE numbers SET paid_price=?, price=? WHERE id=?", (new_price, new_price, nid))
    db().commit()
    flash(f"تم تعديل السعر من ${old_price:.2f} إلى ${new_price:.2f}.", "success")
    return redirect(url_for("admin_sold_numbers"))

@app.route("/admin/sold/<int:nid>/restore_pending", methods=["POST"])
@admin_required
def admin_sold_restore_pending(nid):
    n = db().execute("SELECT * FROM numbers WHERE id=? AND status='sold'", (nid,)).fetchone()
    if not n:
        flash("الرقم غير موجود أو ليس مباعاً.", "error")
        return redirect(url_for("admin_sold_numbers"))
    
    # نرجعه لحالة pending
    db().execute("UPDATE numbers SET status='pending', buyer_id=NULL, sold_at=NULL, paid_price=NULL, last_code=NULL, two_fa_password=NULL WHERE id=?", (nid,))
    
    # نضيفه لجدول pending_sellers عشان يظهر في صفحة الأرقام المعلقة
    existing = db().execute("SELECT 1 FROM pending_sellers WHERE number_id=?", (nid,)).fetchone()
    if not existing:
        db().execute("CREATE TABLE IF NOT EXISTS pending_sellers (number_id INTEGER, user_id INTEGER, created_at TEXT)")
        # نستخدم buyer_id القديم كـ user_id للبائع
        old_buyer = n["buyer_id"]
        db().execute("INSERT INTO pending_sellers(number_id, user_id, created_at) VALUES(?,?,datetime('now'))", (nid, old_buyer or 0))
    
    db().commit()
    flash("تم استرجاع الرقم إلى قائمة المعلقين.", "success")
    return redirect(url_for("admin_sold_numbers"))


@app.route("/admin/sold/<int:nid>/restore_available", methods=["POST"])
@admin_required
def admin_sold_restore_available(nid):
    n = db().execute("SELECT * FROM numbers WHERE id=? AND status='sold'", (nid,)).fetchone()
    if not n:
        flash("الرقم غير موجود أو ليس مباعاً.", "error")
        return redirect(url_for("admin_sold_numbers"))
    
    db().execute("UPDATE numbers SET status='available', buyer_id=NULL, sold_at=NULL, paid_price=NULL, last_code=NULL, two_fa_password=NULL WHERE id=?", (nid,))
    db().commit()
    flash("تم استرجاع الرقم للبيع في المتجر.", "success")
    return redirect(url_for("admin_sold_numbers"))


@app.route("/admin/sold/<int:nid>/delete", methods=["POST"])
@admin_required
def admin_sold_delete(nid):
    db().execute("DELETE FROM numbers WHERE id=? AND status='sold'", (nid,))
    db().commit()
    flash("تم حذف الرقم نهائياً.", "success")
    return redirect(url_for("admin_sold_numbers"))



@login_required
@app.route("/my/number/<int:nid>")
def my_number(nid):
    u = current_user()
    n = db().execute("SELECT * FROM numbers WHERE id=? AND buyer_id=? AND COALESCE(hidden_for_buyer,0)=0", (nid, u["user_id"])).fetchone()
    if not n: abort(404)
    
    # تصفير إشعار هذا الرقم لما المستخدم يفتحه
    db().execute("UPDATE numbers SET seen_by_buyer=1 WHERE id=?", (nid,))
    db().commit()
    
    # نرجع نجيب البيانات بعد التحديث
    n = db().execute("SELECT * FROM numbers WHERE id=? AND buyer_id=? AND COALESCE(hidden_for_buyer,0)=0", (nid, u["user_id"])).fetchone()
    
    # حساب الأيام (3 أيام = 72 ساعة)
    from datetime import datetime
    is_expired = False
    if n["sold_at"]:
        try:
            sold_date = datetime.strptime(n["sold_at"], "%Y-%m-%d %H:%M:%S")
            days_passed = (datetime.now() - sold_date).days
            if days_passed >= 3:
                is_expired = True
        except Exception:
            pass

    _html = page("my_number", number=n, is_expired=is_expired)
    if not is_expired:
        import json as _json
        _js = ("<script>(function(){var nid=%d,cur=%s,path='/my/number/'+nid;"
               "function chk(){if(location.pathname!==path){clearInterval(iv);return;}if(document.hidden)return;"
               "fetch('/otp-status/'+nid,{credentials:'same-origin'}).then(function(r){return r.json();})"
               ".then(function(d){if(d&&d.ok&&d.code&&d.code!==cur){location.reload();}}).catch(function(){});}"
               "var iv=setInterval(chk,3000);document.addEventListener('visibilitychange',chk);})();</script>"
               % (nid, _json.dumps(n["last_code"] or "")))
        _html = _html.replace("</body>", _js + "</body>", 1)
    return _html



# ============================================================
# TELEGRAM MANAGER
# ============================================================


def _tg_country(phone):
    if not phone:
        return "دول أخرى"
    digits = phone.lstrip("+")
    # قراءة الدول من DEFAULT_BUY_PRICES الموجود في الكود
    try:
        # نرتب حسب طول الكود تنازلياً (الأطول أولاً)
        sorted_prices = sorted(DEFAULT_BUY_PRICES, key=lambda x: len(str(x[1])), reverse=True)
        for country, code, price, flag in sorted_prices:
            if code and digits.startswith(str(code)):
                return country
    except Exception:
        pass
    return "دول أخرى"

def tg_request_code(phone):
    """يطلب كود من تيليجرام ويرجع (session_str, code_hash, error)"""
    try:
        from telethon.sync import TelegramClient
        from telethon.sessions import StringSession
    except ImportError:
        return None, None, "مكتبة telethon غير مثبتة"
    
    api_id = int(get_setting("TG_API_ID", "22651991"))
    api_hash = get_setting("TG_API_HASH", "").strip()
    if not api_hash:
        return None, None, "API Hash غير مهيأ"
    # التحقق من صيغة الرقم
    if not re.match(r'^\+[1-9]\d{6,14}$', phone):
        return None, None, "رقم الهاتف غير صالح، تأكد من إضافته بالصيغة الدولية (+967...)"
    try:
        import asyncio
        async def run():
            client = TelegramClient(StringSession(), api_id, api_hash)
            await client.connect()
            try:
                sent = await client.send_code_request(phone)
                return client.session.save(), sent.phone_code_hash, None
            finally:
                await client.disconnect()
        return asyncio.run(asyncio.wait_for(run(), 60))
    except Exception as e:
        err_text = str(e)
        if "PHONE_NUMBER_INVALID" in err_text or "invalid" in err_text.lower():
            return None, None, "رقم الهاتف غير صالح أو غير مسجل في تيليجرام"
        if "FLOOD_WAIT" in err_text:
            import re as _re
            m = _re.search(r'\d+', err_text)
            wait = m.group(0) if m else "قليل"
            return None, None, f"تيليجرام يطلب الانتظار {wait} ثانية قبل المحاولة مجدداً"
        if "API_ID_INVALID" in err_text or "API_HASH" in err_text:
            return None, None, "مفاتيح API الخاصة بتيليجرام غير صالحة، جرب مفاتيح جديدة"
        return None, None, f"خطأ من تيليجرام: {err_text[:100]}"

def tg_verify_code(phone, code, session_str, code_hash):
    """يؤكد الكود ويرجع (final_session, status, error)"""
    try:
        from telethon.sync import TelegramClient
        from telethon.sessions import StringSession
    except ImportError:
        return None, "error", "telethon غير مثبتة"
    api_id = int(get_setting("TG_API_ID", "22651991"))
    api_hash = get_setting("TG_API_HASH", "").strip()
    try:
        import asyncio
        async def run():
            client = TelegramClient(StringSession(session_str), api_id, api_hash)
            await client.connect()
            try:
                try:
                    await client.sign_in(phone=phone, code=code, phone_code_hash=code_hash)
                except Exception as e:
                    if type(e).__name__ == "SessionPasswordNeededError":
                        return None, "2fa", None
                    raise
                if not await client.is_user_authorized():
                    return None, "error", "لم يكتمل"
                return client.session.save(), "ok", None
            finally:
                await client.disconnect()
        return asyncio.run(asyncio.wait_for(run(), 60))
    except Exception as e:
        return None, "error", f"خطأ: {str(e)[:100]}"

def tg_verify_password(session_str, password):
    try:
        from telethon.sync import TelegramClient
        from telethon.sessions import StringSession
    except ImportError:
        return None, "telethon غير مثبتة"
    api_id = int(get_setting("TG_API_ID", "22651991"))
    api_hash = get_setting("TG_API_HASH", "").strip()
    try:
        import asyncio
        async def run():
            client = TelegramClient(StringSession(session_str), api_id, api_hash)
            await client.connect()
            try:
                await client.sign_in(password=password)
                if not await client.is_user_authorized():
                    return None, "لم يكتمل"
                return client.session.save(), None
            finally:
                await client.disconnect()
        return asyncio.run(asyncio.wait_for(run(), 60))
    except Exception as e:
        return None, f"خطأ: {str(e)[:100]}"


# ============================================================
# ROUTES: Telegram Manager
# ============================================================
@app.route("/admin/tg")
@admin_required
def admin_tg():
    tg_nums = db().execute("SELECT * FROM numbers WHERE platform LIKE 'telegram%' ORDER BY id DESC LIMIT 100").fetchall()
    return page("admin_tg", tg_nums=tg_nums)

@app.route("/admin/tg/add", methods=["POST"])
@admin_required
def admin_tg_add():
    phone = request.form.get("phone", "").strip().replace(" ", "").replace("-", "")
    if not phone.startswith("+"): phone = "+" + phone
    if not re.match(r"^\+\d{7,15}$", phone):
        flash("رقم غير صالح. مثال: +967777123456", "error")
        return redirect(url_for("admin_tg"))
    # إصلاح: الفحص يتم فقط ضمن نفس المنصة (تيليجرام) عشان نسمح بنفس الرقم في الواتساب
    existing = db().execute(
        "SELECT 1 FROM numbers WHERE phone=? AND platform LIKE 'telegram%' AND status IN ('available','pending') LIMIT 1",
        (phone,)
    ).fetchone()
    if existing:
        flash("الرقم موجود حالياً في منصة تيليجرام (معروض أو قيد التأكيد)", "error")
        return redirect(url_for("admin_tg"))
    country = _tg_country(phone)
    cur = db().execute("INSERT INTO numbers(platform,country,phone,price,status) VALUES(?,?,?,0,'pending')",
                       ("telegram", country, phone))
    db().commit()
    flash(f"تم إضافة {phone} - {country}. اطلب الكود الآن.", "success")
    return redirect(url_for("admin_tg"))

@app.route("/admin/tg/<int:nid>/request-code", methods=["POST"])
@admin_required
def admin_tg_request_code(nid):
    n = db().execute("SELECT * FROM numbers WHERE id=? AND platform LIKE 'telegram%'", (nid,)).fetchone()
    if not n:
        return jsonify({"ok": False, "error": "رقم غير موجود"})
    sess, hash_, err = tg_request_code(n["phone"])
    if sess:
        db().execute("INSERT OR REPLACE INTO temp_sessions(phone,session_str,code_hash,created_at) VALUES(?,?,?,datetime('now'))",
                     (n["phone"], sess, hash_))
        db().commit()
        return jsonify({"ok": True, "msg": f"تم إرسال الكود إلى تيليجرام {n['phone']}. الآن أكّد الكود."})
    else:
        return jsonify({"ok": False, "error": f"فشل: {err}"})

@app.route("/admin/tg/<int:nid>/verify", methods=["POST"])
@admin_required
def admin_tg_verify(nid):
    n = db().execute("SELECT * FROM numbers WHERE id=? AND platform LIKE 'telegram%'", (nid,)).fetchone()
    if not n:
        return jsonify({"ok": False, "error": "رقم غير موجود"})
    code = request.form.get("code", "").strip()
    if not code:
        return jsonify({"ok": False, "error": "الكود مطلوب"})
    temp = db().execute("SELECT * FROM temp_sessions WHERE phone=?", (n["phone"],)).fetchone()
    if not temp:
        return jsonify({"ok": False, "error": "اطلب الكود أولاً"})
    session, status, err = tg_verify_code(n["phone"], code, temp["session_str"], temp["code_hash"])
    if status == "ok":
        platform = request.form.get("platform", "Telegram (Session)").strip()
        if platform not in ("WhatsApp", "Telegram (Session)"):
            platform = "Telegram (Session)"
        try:
            price = float(request.form.get("price", "1.00"))
            if price <= 0:
                raise ValueError
        except ValueError:
            price = 1.00
        is_premium = 1 if request.form.get("is_premium") == "on" else 0
        db().execute("UPDATE numbers SET session_string=?, status='available', platform=?, price=?, is_premium=? WHERE id=?",
                     (session, platform, price, is_premium, nid))
        db().execute("DELETE FROM temp_sessions WHERE phone=?", (n["phone"],))
        db().commit()
        return jsonify({"ok": True, "session": session[:20] + "..."})
    if status == "2fa":
        return jsonify({"ok": False, "need_2fa": True, "session": temp["session_str"], "error": "يتطلب كلمة سر 2FA"})
    return jsonify({"ok": False, "error": err or "فشل"})

@app.route("/admin/tg/<int:nid>/2fa", methods=["POST"])
@admin_required
def admin_tg_2fa(nid):
    n = db().execute("SELECT * FROM numbers WHERE id=? AND platform LIKE 'telegram%'", (nid,)).fetchone()
    if not n:
        return jsonify({"ok": False, "error": "رقم غير موجود"})
    pw = request.form.get("password", "").strip()
    temp = db().execute("SELECT * FROM temp_sessions WHERE phone=?", (n["phone"],)).fetchone()
    if not temp:
        return jsonify({"ok": False, "error": "اطلب الكود أولاً"})
    session, err = tg_verify_password(temp["session_str"], pw)
    if session:
        db().execute("UPDATE numbers SET session_string=?, status='available' WHERE id=?", (session, nid))
        db().execute("DELETE FROM temp_sessions WHERE phone=?", (n["phone"],))
        db().commit()
        return jsonify({"ok": True})
    return jsonify({"ok": False, "error": err or "فشل"})

@app.route("/admin/tg/<int:nid>/price", methods=["POST"])
@admin_required
def admin_tg_price(nid):
    try:
        price = float(request.form.get("price", "0"))
        if price <= 0:
            flash("السعر يجب أن يكون أكبر من 0", "error")
            return redirect(url_for("admin_tg"))
        db().execute("UPDATE numbers SET price=?, status='available' WHERE id=? AND platform LIKE 'telegram%'", (price, nid))
        db().commit()
        flash(f"تم تحديد السعر: ${price:.2f}", "success")
    except:
        flash("سعر غير صالح", "error")
    return redirect(url_for("admin_tg"))

@app.route("/admin/tg/<int:nid>/platform", methods=["POST"])
@admin_required
def admin_tg_platform(nid):
    """تغيير منصة الرقم (واتساب/تيليجرام)"""
    platform = request.form.get("platform", "").strip()
    if platform not in ("WhatsApp", "Telegram (Session)"):
        flash("منصة غير صالحة", "error")
        return redirect(url_for("admin_tg"))
    db().execute("UPDATE numbers SET platform=? WHERE id=?", (platform, nid))
    db().commit()
    flash(f"تم تغيير المنصة إلى {platform}", "success")
    return redirect(url_for("admin_tg"))


@app.route("/admin/tg/<int:nid>/delete", methods=["POST"])
@admin_required
def admin_tg_delete(nid):
    db().execute("DELETE FROM numbers WHERE id=? AND platform LIKE 'telegram%'", (nid,))
    db().commit()
    flash("تم الحذف", "success")
    return redirect(url_for("admin_tg"))



def binance_verify(order_id, expected_amount):
    api_key = get_setting("BINANCE_API_KEY", "").strip()
    api_secret = get_setting("BINANCE_API_SECRET", "").strip()
    if not api_key or not api_secret:
        return False, "مفاتيح Binance غير مهيأة"
    try:
        import hmac, hashlib, time, requests
        from urllib.parse import urlencode
        params = {"timestamp": int(time.time() * 1000), "recvWindow": 5000, "limit": 100}
        qs = urlencode(params)
        sig = hmac.new(api_secret.encode(), qs.encode(), hashlib.sha256).hexdigest()
        url = "https://api.binance.com/sapi/v1/pay/transactions?" + qs + "&signature=" + sig
        headers = {"X-MBX-APIKEY": api_key}
        res = requests.get(url, headers=headers, timeout=20).json()
        if not res.get("success"):
            return False, "خطأ Binance: " + str(res.get("message", ""))
        for tx in res.get("data", []):
            if str(tx.get("orderId", "")) == str(order_id):
                amount = float(tx.get("amount", 0))
                if amount >= float(expected_amount):
                    return True, "تم التحقق"
                return False, "المبلغ " + str(amount) + "$ أقل من " + str(expected_amount) + "$"
        return False, "لم يتم العثور على Order ID"
    except Exception as e:
        return False, "خطأ: " + str(e)[:80]



@app.route("/deposit/binance", methods=["POST"])
@login_required
def deposit_binance():
    u = current_user()
    try:
        amt = float(request.form.get("amount", "0"))
        order_id = request.form.get("order_id", "").strip()
    except:
        flash("بيانات غير صالحة", "error"); return redirect(url_for("deposit"))
    if amt < 0.1:
        flash("الحد الأدنى $0.10", "error"); return redirect(url_for("deposit"))
    if not order_id:
        flash("Order ID مطلوب", "error"); return redirect(url_for("deposit"))
    ok, msg = binance_verify(order_id, amt)
    if ok:
        db().execute("INSERT INTO deposits(user_id,method,amount_usd,status,trans_id) VALUES(?,?,?,'approved',?)",
                     (u["user_id"], "binance", amt, order_id))
        db().execute("UPDATE users SET balance=balance+? WHERE user_id=?", (amt, u["user_id"]))
        db().commit()
        flash(f" تم شحن $" + f"{amt:.2f}" + " تلقائياً!", "success")
    else:
        db().execute("INSERT INTO deposits(user_id,method,amount_usd,status,trans_id) VALUES(?,?,?,'pending',?)",
                     (u["user_id"], "binance", amt, order_id))
        db().commit()
        flash(f"{ico("warning", 14)} " + msg + " - أُرسل للإدارة", "error")
    return redirect(url_for("dashboard"))



_otp_workers = {}
_otp_workers_lock = threading.Lock()


def _start_otp_worker(user_id, number_id, since_ts):
    """يشغّل بحثاً بالخلفية 3 دقائق لهذا الرقم، ولا يكرره لو كان شغالاً."""
    now = time.time()
    with _otp_workers_lock:
        if _otp_workers.get(number_id, 0) > now:
            return
        _otp_workers[number_id] = now + 185
    threading.Thread(target=auto_fetch_otp, args=(user_id, number_id, 180, 4, since_ts), daemon=True).start()


@app.route("/otp-status/<int:nid>")
@login_required
def otp_status(nid):
    u = current_user()
    n = db().execute("SELECT last_code FROM numbers WHERE id=? AND buyer_id=? AND COALESCE(hidden_for_buyer,0)=0",
                     (nid, u["user_id"])).fetchone()
    if not n:
        return jsonify({"ok": False}), 404
    return jsonify({"ok": True, "code": n["last_code"] or ""})


@app.route("/fetch-otp/<int:nid>", methods=["POST"])
@login_required
def fetch_otp_route(nid):
    u = current_user()
    n = db().execute("SELECT * FROM numbers WHERE id=? AND buyer_id=? AND COALESCE(hidden_for_buyer,0)=0", (nid, u["user_id"])).fetchone()
    if not n:
        return jsonify({"ok": False, "error": "غير مصرح"}), 403

    import time as _time
    _now = _time.time()
    _sold_ts = 0
    if n["sold_at"]:
        try:
            from datetime import datetime as _dt
            _sold_ts = _dt.strptime(n["sold_at"], "%Y-%m-%d %H:%M:%S").timestamp()
        except Exception:
            _sold_ts = 0
    if _sold_ts and _now > _sold_ts + 259200:
        return jsonify({"ok": False, "error": "انتهت مدة طلب الكود (3 أيام) لهذا الرقم"}), 403
    try:
        _last_req = float(n["request_time"]) if n["request_time"] else 0
    except Exception:
        _last_req = 0
    if _now - _last_req < 10:
        return jsonify({"ok": False, "error": "انتظر %d ثانية قبل إعادة الطلب" % (10 - int(_now - _last_req))}), 429

    # الكود القديم المخزن
    old_code = n["last_code"] if n["last_code"] else None
    
    # حفظ وقت الطلب الحالي
    req_time = _now
    db().execute("UPDATE numbers SET request_time=? WHERE id=?", (req_time, nid))
    db().commit()
    _start_otp_worker(u["user_id"], nid, req_time - 120)

    platform = (n["platform"] or "").lower()
    
    if platform == "telegram" or "telegram" in platform.lower():
        try: sess = n["session_string"]
        except: sess = None
        sold_ts = 0
        if n["sold_at"]:
            try:
                from datetime import datetime
                sold_ts = datetime.strptime(n["sold_at"], "%Y-%m-%d %H:%M:%S").timestamp()
            except Exception:
                pass
        # نجيب الكود من بعد وقت الطلب (عشان نتجنب القديم)
        code, err = _tg_fetch_code(sess, req_time)
    else:
        # كود جديد فقط: بعد الشراء وبعد وقت الطلب بدقيقتين كحد أقصى
        code, err = fetch_otp_imap(since_ts=max(_sold_ts, _now - 120))

    if code:
        # الكود اللي وصل لزبون ثاني ما يتسلم مرة ثانية
        _used = db().execute("SELECT 1 FROM code_logs WHERE code=? AND (number_id<>? OR user_id<>?) LIMIT 1",
                             (code, nid, u["user_id"])).fetchone()
        if _used:
            return jsonify({"ok": False, "error": "لم يصل كود جديد بعد. جرب بعد لحظات."})
        # نتأكد إن الكود الجديد مختلف عن القديم
        if old_code and code == old_code:
            return jsonify({"ok": False, "error": "لم يصل كود جديد بعد. جرب بعد لحظات."})
        
        db().execute("UPDATE numbers SET last_code=? WHERE id=?", (code, nid))
        db().commit()
        try:
            log_code(u["user_id"], nid, n["phone"], code, n["platform"])
        except Exception as e:
            print("[CODE-LOG] error: " + str(e))
        return jsonify({"ok": True, "code": code})
    
    return jsonify({"ok": False, "error": err or "لا كود"})



def fetch_otp_imap(phone_filter=None, since_ts=0):
    """سحب آخر كود واتساب وصل في الإيميل (مع فلترة بالتاريخ)"""
    addr = get_setting("WA_EMAIL_ADDRESS", "").strip() or get_setting("EMAIL_ADDRESS", "").strip()
    pwd  = get_setting("WA_EMAIL_PASSWORD", "").strip() or get_setting("EMAIL_PASSWORD", "").strip()
    host = get_setting("IMAP_HOST", "imap.gmail.com").strip()

    if not (addr and pwd):
        return None, "الإيميل غير مهيأ في الإعدادات"

    try:
        import email as _email
        from email.utils import parsedate_to_datetime
        import time as _time

        M = imaplib.IMAP4_SSL(host, timeout=15)
        M.login(addr, pwd)
        M.select("INBOX", readonly=True)

        # نبحث عن رسائل واتساب
        _, data = M.search(None, 'TEXT', '"whatsapp"')
        ids = data[0].split()

        if not ids:
            M.logout()
            return None, "لا توجد رسائل واتساب"

        # نأخذ آخر 10 رسائل ونفحصها من الأحدث للأقدم
        for mid in reversed(ids[-10:]):
            try:
                _, md = M.fetch(mid, "(RFC822)")
                if not md or not md[0] or not isinstance(md[0], tuple):
                    continue

                msg = _email.message_from_bytes(md[0][1])

                # فلترة بالتاريخ: نتجاهل الرسائل القديمة (قبل الشراء)
                if since_ts > 0:
                    try:
                        msg_date_str = msg.get("Date", "")
                        if msg_date_str:
                            msg_ts = parsedate_to_datetime(msg_date_str).timestamp()
                            # نتجاهل الرسائل اللي قبل وقت الشراء بـ 60 ثانية كهامش أمان
                            if msg_ts < (since_ts - 60):
                                continue
                    except Exception:
                        pass  # لو فشل تحليل التاريخ، نكمل ونفحص

                # استخراج النص من الرسالة
                body = ""
                if msg.is_multipart():
                    for part in msg.walk():
                        if part.get_content_type() == "text/plain":
                            try:
                                body += part.get_payload(decode=True).decode(errors="ignore")
                            except Exception:
                                pass
                else:
                    try:
                        payload = msg.get_payload(decode=True)
                        if payload:
                            body = payload.decode(errors="ignore")
                    except Exception:
                        pass

                if not body:
                    continue

                # البحث عن كود 6 أرقام (مثل: 123-456 أو 123456)
                m = re.search(r"(?<!\d)(\d{3})[-\s]?(\d{3})(?!\d)", body)
                if m:
                    M.logout()
                    return m.group(1) + m.group(2), None

                # البحث عن كود 4-8 أرقام (احتياطي)
                m = re.search(r"(?<!\d)(\d{4,8})(?!\d)", body)
                if m:
                    M.logout()
                    return m.group(1), None

            except Exception as e:
                print(f"[IMAP-FETCH] error on msg {mid}: {e}")
                continue

        M.logout()
        return None, "لا يوجد كود جديد في آخر الرسائل"

    except Exception as e:
        return None, "خطأ: " + str(e)[:80]


@app.route("/admin/tg/<int:nid>/list", methods=["POST"])
@admin_required
def admin_tg_list(nid):
    # يحول الرقم لـ متاح للبيع في المتجر
    n = db().execute("SELECT * FROM numbers WHERE id=? AND platform LIKE 'telegram%'", (nid,)).fetchone()
    if n:
        sess = n["session_string"] if "session_string" in n.keys() else None
        price = n["price"] if "price" in n.keys() else 0
        if sess and price and price > 0:
            db().execute("UPDATE numbers SET status='available' WHERE id=?", (nid,))
            db().commit()
            flash("تم عرض الرقم للبيع في المتجر", "success")
        else:
            flash("لازم يكون فيه جلسة وسعر قبل العرض", "error")
    return redirect(url_for("admin_tg"))

@app.route("/admin/tg/<int:nid>/unlist", methods=["POST"])
@admin_required
def admin_tg_unlist(nid):
    # يسحب الرقم من المتجر (يرجعه pending)
    db().execute("UPDATE numbers SET status='pending' WHERE id=? AND platform LIKE 'telegram%'", (nid,))
    db().commit()
    flash("تم سحب الرقم من المتجر", "success")
    return redirect(url_for("admin_tg"))



def mask_phone(phone):
    """يخفي وسط الرقم ويحط أيقونة قفل صغيرة (SVG)"""
    if not phone: return ""
    clean = str(phone).replace(" ", "").replace("-", "")
    if len(clean) < 7: return clean
    
    prefix = clean[:4]
    suffix = clean[-3:]
    
    lock_svg = (
        '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
        'stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" '
        'style="display:inline-block; vertical-align:middle; margin:0 4px; opacity:0.85; color:var(--primary2);">'
        '<rect x="3" y="11" width="18" height="11" rx="2" ry="2"/>'
        '<path d="M7 11V7a5 5 0 0 1 10 0v4"/>'
        '</svg>'
    )
    
    return prefix + lock_svg + suffix


def auto_fetch_otp(user_id, number_id, max_seconds=300, interval=5, since_override=0):
    """دالة خلفية تبحث عن الكود تلقائياً بعد الشراء (مع فلترة بالتاريخ)"""
    start_time = time.time()
    attempt = 0
    
    # نحسب وقت البداية (sold_at) لفلترة الرسائل القديمة
    since_ts = 0
    try:
        with app.app_context():
            n0 = db().execute("SELECT sold_at FROM numbers WHERE id=?", (number_id,)).fetchone()
            if n0 and n0["sold_at"]:
                from datetime import datetime as _dt
                since_ts = _dt.strptime(n0["sold_at"], "%Y-%m-%d %H:%M:%S").timestamp()
    except Exception:
        pass
    
    if since_override:
        since_ts = since_override
    # نحفظ وقت الشراء الأصلي عشان ما ناخذ كود قديم
    initial_code = None
    try:
        with app.app_context():
            r0 = db().execute("SELECT last_code FROM numbers WHERE id=?", (number_id,)).fetchone()
            if r0 and r0["last_code"]:
                initial_code = r0["last_code"]
    except Exception:
        pass
    
    while time.time() - start_time < max_seconds:
        time.sleep(interval)
        attempt += 1
        
        try:
            with app.app_context():
                row = db().execute("SELECT * FROM numbers WHERE id=? AND buyer_id=? AND COALESCE(hidden_for_buyer,0)=0", 
                                    (number_id, user_id)).fetchone()
                if not row:
                    print(f"[AUTO-OTP #{number_id}] Number not found or not owned")
                    return
                
                # إذا كان الكود الحالي مختلف عن الكود الأولي = كود جديد وصل، توقف
                current = row["last_code"] if row["last_code"] else None
                if current and current != initial_code:
                    print(f"[AUTO-OTP #{number_id}] New code arrived: {current}")
                    return
                
                # نحاول سحب الكود
                platform = (row["platform"] or "").lower()
                code = None
                
                if "telegram" in platform:
                    session = row["session_string"]
                    if session:
                        code, _ = _tg_fetch_code(session, since_ts, phone=row["phone"])
                else:
                    code, _ = fetch_otp_imap(since_ts=since_ts)
                
                if code and code != initial_code:
                    db().execute("UPDATE numbers SET last_code=? WHERE id=?", (code, number_id))
                    db().commit()
                    print(f"[AUTO-OTP #{number_id}] Found new code: {code} (attempt {attempt})")
                    return
                
                print(f"[AUTO-OTP #{number_id}] Attempt {attempt}: no new code yet")
        except Exception as e:
            print(f"[AUTO-OTP #{number_id}] Error: {e}")
    
    print(f"[AUTO-OTP #{number_id}] Gave up after {attempt} attempts")




def get_country_flag(phone):
    """يرجع اسم الدولة والعلم من رقم الهاتف (بالبحث في قاعدة البيانات)"""
    if not phone:
        return "", ""
    clean = str(phone).replace("+", "").replace(" ", "").replace("-", "")
    if not clean or not clean.isdigit():
        return "", ""
    
    try:
        rows = db().execute("SELECT country, code, flag FROM buy_prices WHERE code IS NOT NULL AND code != ''").fetchall()
        # نرتب حسب طول الكود تنازلياً
        sorted_rows = sorted(rows, key=lambda x: len(str(x["code"])), reverse=True)
        for r in sorted_rows:
            code = str(r["code"])
            if clean.startswith(code):
                return r["country"], r["flag"]
    except Exception:
        pass
    return "", ""


def get_live_events():
    events = []
    try:
        sales = db().execute("""
            SELECT u.username, n.country FROM numbers n 
            JOIN users u ON u.user_id = n.buyer_id 
            WHERE n.status='sold' AND n.sold_at IS NOT NULL
            ORDER BY n.sold_at DESC LIMIT 5
        """).fetchall()
        for s in sales:
            events.append({"type": "buy", "user": str(s['username']), "text": "رقم " + str(s['country'])})
        
        deposits = db().execute("""
            SELECT u.username, d.amount_usd FROM deposits d 
            JOIN users u ON u.user_id = d.user_id 
            WHERE d.status='approved' AND d.processed_at IS NOT NULL
            ORDER BY d.processed_at DESC LIMIT 5
        """).fetchall()
        for d in deposits:
            events.append({"type": "deposit", "user": str(d['username']), "text": "$" + "{:.2f}".format(d['amount_usd'])})
    except Exception as e:
        print("[LIVE-EVENTS] " + str(e))
    
    if not events:
        events = [{"type": "info", "user": "متجر مطري", "text": "تسليم فوري وأرقام موثوقة 100%"}]
    return events

STORE_NAV_JS = """<script>
(function(){
  if (window.__storeNavBound) return;
  window.__storeNavBound = true;
  var busy = false;
  function swap(html, url){
    var doc = new DOMParser().parseFromString(html, 'text/html');
    var next = doc.getElementById('storeMain');
    var cur = document.getElementById('storeMain');
    if (!next || !cur) return false;
    cur.innerHTML = next.innerHTML;
    cur.querySelectorAll('script').forEach(function(old){
      var s = document.createElement('script');
      s.textContent = old.textContent;
      old.parentNode.replaceChild(s, old);
    });
    if (doc.title) document.title = doc.title;
    history.pushState({storeNav: true}, '', url);
    return true;
  }
  document.addEventListener('click', function(e){
    if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    var target = e.target && e.target.closest ? e.target.closest('#storeMain a[href^="/store?platform="]') : null;
    if (!target) return;
    e.preventDefault();
    if (busy) return;
    var url = target.getAttribute('href');
    var box = document.getElementById('storeMain');
    busy = true;
    if (box) box.style.opacity = '0.5';
    fetch(url, {credentials: 'same-origin'})
      .then(function(r){ if (!r.ok) throw new Error('bad'); return r.text(); })
      .then(function(html){ if (!swap(html, url)) location.href = url; })
      .catch(function(){ location.href = url; })
      .then(function(){
        busy = false;
        var c = document.getElementById('storeMain');
        if (c) c.style.opacity = '';
      });
  });
  window.addEventListener('popstate', function(){
    if (location.pathname === '/store') location.reload();
  });
})();
</script>"""



BACK_TARGETS = {'deposit': ('/dashboard', 'لوحة المستخدم'), 'deposit_menu': ('/deposit', 'الشحن'), 'deposit_sub': ('/deposit', 'الشحن'), 'sell': ('/dashboard', 'لوحة المستخدم'), 'sell_verify': ('/sell', 'بيع رقم'), 'sell_2fa': ('/sell', 'بيع رقم'), 'sell_remove_2fa': ('/sell', 'بيع رقم'), 'referral': ('/dashboard', 'لوحة المستخدم'), 'transfer': ('/dashboard', 'لوحة المستخدم'), 'vip': ('/dashboard', 'لوحة المستخدم'), 'profile': ('/dashboard', 'لوحة المستخدم'), 'my_numbers': ('/dashboard', 'لوحة المستخدم'), 'about_page': ('/dashboard', 'لوحة المستخدم')}


def _back_bar(href, label):
    return ('<div class="back-bar"><a class="back-pill" href="%s" data-back="1">%s<span>رجوع</span></a></div>'
            % (href, ico("arrow-right", 16)))


def page(name, active="", **ctx):
    u = current_user()
    ticker_code = ""  # تعريف آمن لتجنب UnboundLocalError
    # تحويل الرسائل إلى Toasts أنيقة
    flash_messages = get_flashed_messages(with_categories=True)
    fh = ""
    for c, m in flash_messages:
        icon = "check-circle" if c == "success" else ("warning" if c == "error" else "info")
        color = "#10b981" if c == "success" else ("#ef4444" if c == "error" else "#6366f1")
        bg = "rgba(16,185,129,0.1)" if c == "success" else ("rgba(239,68,68,0.1)" if c == "error" else "rgba(99,102,241,0.1)")
        border = "rgba(16,185,129,0.3)" if c == "success" else ("rgba(239,68,68,0.3)" if c == "error" else "rgba(99,102,241,0.3)")
        fh += f'''<div class="toast-message" style="display:flex;align-items:center;gap:12px;background:{bg};border:1px solid {border};padding:14px 18px;border-radius:14px;margin-bottom:10px;color:{color};font-weight:600;font-size:14px;animation: slideDown 0.4s ease; position: relative; backdrop-filter: blur(10px);"><div style="flex-shrink:0;">{ico(icon, 20)}</div><div style="flex:1; line-height:1.5;">{m}</div><button onclick="this.parentElement.style.display='none'" style="background:none;border:none;color:{color};cursor:pointer;opacity:0.6;padding:0;display:flex;">{ico("x", 18)}</button></div>'''

    _extra_head = (_auth_loader_html(name) if name in ("login", "register") else "") + (_trans_js() if _cur_lang() == "en" else "")
    try:
        if is_admin(current_user()):
            _extra_head += _low_stock_banner()
    except Exception:
        pass
    _html_lang = _cur_lang()
    _html_dir = "ltr" if _html_lang == "en" else "rtl"
    _bt = BACK_TARGETS.get(name)
    if _bt:
        fh = _back_bar(_bt[0], _bt[1]) + fh
    ticker_template = """<div id="liveTicker" style="position:fixed;top:75px;left:50%;transform:translateX(-50%) translateY(-30px);z-index:99999;display:flex;align-items:center;justify-content:center;padding:12px 24px;background:rgba(20,20,40,0.85);backdrop-filter:blur(20px);-webkit-backdrop-filter:blur(20px);border:1.5px solid rgba(251,191,36,0.4);border-radius:50px;box-shadow:0 10px 40px rgba(0,0,0,0.6), 0 0 30px rgba(251,191,36,0.15);opacity:0;transition:all 0.5s cubic-bezier(0.4,0,0.2,1);max-width:92vw;overflow:hidden;">
    <div id="tickerInner" style="display:flex;align-items:center;gap:10px;font-size:13px;font-weight:800;color:#fff;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">
        <svg id="tickerIcon" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="#fbbf24" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" style="flex-shrink:0;"><path d="M3 11l18-5v12L3 14v-3z"/><path d="M11.6 16.8a3 3 0 1 1-5.8-1.6"/></svg>
        <span id="tickerMsg" style="color:#e8e8f5;"></span>
    </div>
</div>
<script>
(function() {
    var ticker = document.getElementById('liveTicker');
    if (!ticker) return;
    
    // ميزة 20 عملية يومياً
    var today = new Date().toDateString();
    var storedDate = localStorage.getItem('tickerDate');
    var viewCount = parseInt(localStorage.getItem('tickerViewCount') || '0');
    if (storedDate !== today) { viewCount = 0; localStorage.setItem('tickerDate', today); }
    if (viewCount >= 20) { ticker.remove(); return; }
    viewCount++;
    localStorage.setItem('tickerViewCount', viewCount.toString());

    var events = __EVENTS_JSON__;
    var msg = document.getElementById('tickerMsg');
    var icon = document.getElementById('tickerIcon');
    var inner = document.getElementById('tickerInner');
    
    // دالة تحويل البيانات لنص وألوان
    function renderEvent(ev) {
        var bg, border, iconColor, label;
        if (ev.type === 'buy') {
            bg = 'rgba(16,185,129,0.15)';
            border = 'rgba(16,185,129,0.4)';
            iconColor = '#10b981';
            label = 'قام <b style="color:#fbbf24;">' + ev.user + '</b> بشراء ' + ev.text + ' بنجاح';
            icon.innerHTML = '<path d="M22 11.08V12a10 10 0 1 1-5.93-9.14"/><polyline points="22 4 12 14.01 9 11.01"/>';
        } else if (ev.type === 'deposit') {
            bg = 'rgba(99,102,241,0.15)';
            border = 'rgba(99,102,241,0.4)';
            iconColor = '#818cf8';
            label = 'تم شحن <b style="color:#fbbf24;">' + ev.text + '</b> لحساب <b style="color:#fbbf24;">' + ev.user + '</b>';
            icon.innerHTML = '<line x1="12" y1="1" x2="12" y2="23"/><path d="M17 5H9.5a3.5 3.5 0 0 0 0 7h5a3.5 3.5 0 0 1 0 7H6"/>';
        } else {
            bg = 'rgba(251,191,36,0.15)';
            border = 'rgba(251,191,36,0.4)';
            iconColor = '#fbbf24';
            label = '<b>' + ev.user + '</b>: ' + ev.text;
            icon.innerHTML = '<path d="M12 2L15.09 8.26L22 9.27L17 14.14L18.18 21.02L12 17.77L5.82 21.02L7 14.14L2 9.27L8.91 8.26L12 2z"/>';
        }
        ticker.style.background = 'linear-gradient(135deg, rgba(20,20,40,0.95), ' + bg + ')';
        ticker.style.borderColor = border;
        icon.style.stroke = iconColor;
        msg.innerHTML = label;
    }
    
    renderEvent(events[0]);
    setTimeout(function() { ticker.style.transform = 'translateX(-50%) translateY(0)'; ticker.style.opacity = '1'; }, 100);
    
    var idx = 0;
    var swap = setInterval(function() {
        idx = (idx + 1) % events.length;
        msg.style.opacity = '0';
        setTimeout(function() {
            renderEvent(events[idx]);
            msg.style.opacity = '1';
        }, 300);
    }, 3500);
    
    setTimeout(function() {
        clearInterval(swap);
        ticker.style.transform = 'translateX(-50%) translateY(-30px)';
        ticker.style.opacity = '0';
    }, 20000);
})();
</script>"""
    body = ""
    
    # لو الصفحة جاية بـ body جاهز، نستخدمه على طول
    if ctx.get("body"):
        return f'''<!DOCTYPE html>
<html lang="{_html_lang}" dir="{_html_dir}" data-theme="dark">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1, user-scalable=no">
  <title>{get_setting("SITE_NAME", "MATARI STORE")} · MATARI STORE</title>
  <script>(function(){{var t=localStorage.getItem('theme')||'dark';document.documentElement.setAttribute('data-theme',t);}})();</script>
  <link rel="manifest" href="/manifest.json">
  <link rel="icon" href="/icon.svg" type="image/svg+xml">
  <meta name="theme-color" content="#6366f1">
  <link href="https://fonts.googleapis.com/css2?family=Cairo:wght@400;600;700;800;900&family=Tajawal:wght@700;800;900&display=swap" rel="stylesheet">
  <style>{CSS}</style>
  <style>{SMOOTH_CSS}</style>
</head>
<body>
{ticker_code}
<div id="topNavWrap" style="display:contents">{_nav(u)}</div>
<div id="botNavWrap" style="display:contents">{_bottom_nav(u, active)}</div>
<div id="pageHead" class="container" style="padding-top:16px;padding-bottom:0">{fh}{_extra_head}</div>
<div id="pageMain" style="display:contents">{Markup(ctx["body"])}</div>
<div style="text-align:center; padding: 30px 0 20px 0; width: 100%;">
  <div style="display:inline-flex; align-items:center; gap:8px; background:var(--card); border:1px solid var(--border); padding:10px 18px; border-radius:30px; font-size:12px; font-weight:700; color:var(--muted); box-shadow:0 4px 12px rgba(0,0,0,0.2);">
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="var(--primary2)" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/></svg>
    <span>{esc(get_setting("SITE_NAME", "MATARI STORE"))} © 2026</span>
  </div>
</div>
{get_notif_btn()}
{get_refresh_btn()}
<script>{JS}</script>
<script>{SMOOTH_JS}</script>
<script>
(function() {{
    // إصلاح: إيقاف التحديث التلقائي لتحسين سلاسة الموقع (120Hz Smooth)
    var autoRefreshPages = [];
    var currentPage = '{name}';
    
    if (autoRefreshPages.indexOf(currentPage) === -1) return;
    
    var refreshTimer = null;
    var lastInteraction = Date.now();
    
    function resetInteraction() {{
        lastInteraction = Date.now();
    }}
    
    window.addEventListener('scroll', resetInteraction, {{passive: true}});
    document.addEventListener('click', resetInteraction);
    document.addEventListener('keydown', resetInteraction);
    document.addEventListener('touchstart', resetInteraction, {{passive: true}});
    
    // مؤشر التحديث
    var indicator = document.createElement('div');
    indicator.id = 'globalRefreshIndicator';
    indicator.style.cssText = 'display:none;position:fixed;bottom:80px;left:50%;transform:translateX(-50%);background:var(--card);border:1px solid var(--border);padding:10px 20px;border-radius:30px;box-shadow:0 4px 12px rgba(0,0,0,0.3);z-index:99999;align-items:center;gap:8px;font-size:13px;color:var(--primary2);font-weight:700;';
    indicator.innerHTML = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" style="animation:spin 1s linear infinite;"><polyline points="23 4 23 10 17 10"/><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/></svg><span>جاري التحديث...</span>';
    document.body.appendChild(indicator);
    
    refreshTimer = setInterval(function() {{
        // لو المستخدم تفاعل خلال 15 ثانية، منعملش تحديث
        if (Date.now() - lastInteraction < 15000) return;
        
        // نتحقق إن مفيش modal مفتوح
        var openModal = document.querySelector('[style*="display:flex"][style*="position:fixed"]');
        if (openModal && openModal.id !== 'globalRefreshIndicator') return;
        
        indicator.style.display = 'flex';
        setTimeout(function() {{ window.location.reload(); }}, 500);
    }}, 5000);
}})();
</script>
</body>
</html>'''

    def _nc(n, show_buy=False):
        b = f'<a href="/buy/{n["id"]}" class="btn btn-sm" style="margin-top:12px;width:100%">شراء</a>' if show_buy else ''
        return f'''<div class="num-card">
          <div class="num-head"><span class="badge {n["platform"]}">{("واتساب" if "whatsapp" in str(n["platform"]).lower() else "تيليجرام" if "telegram" in str(n["platform"]).lower() else n["platform"])}</span><span class="badge available">متاح</span></div>
          <div class="num-country">{n["country"]}</div>
          <div style="display:flex;align-items:center;gap:8px;margin-bottom:14px;direction:ltr">
          <div class="num-phone" style="margin:0;flex:1;color:var(--muted);font-family:monospace">{mask_phone(n["phone"])}</div>
          
        </div>
          <div class="num-price">${n["price"]:.2f}</div>{b}
        </div>'''

    if name == "index":
        cards = ""
        for n in ctx.get("numbers", []):
            masked = mask_phone(n["phone"])
            _plat_lower = str(n["platform"]).lower()
            is_whatsapp = "whatsapp" in _plat_lower
            platform_color = "var(--success)" if is_whatsapp else "var(--primary2)"
            _pl = "whatsapp" if is_whatsapp else "telegram"
            platform_icon = site_icon(_pl, 16, ico(_pl, 16))
            cards += f'''
            <div class="card" style="display:flex; align-items:center; justify-content:space-between; padding:16px; margin-bottom:12px; background:linear-gradient(145deg, var(--card), var(--card2)); border-left:4px solid {platform_color};">
                <div style="display:flex; align-items:center; gap:14px;">
                    <div style="width:44px; height:44px; border-radius:12px; background:rgba(255,255,255,0.05); display:flex; align-items:center; justify-content:center; color:{platform_color};">
                        {platform_icon}
                    </div>
                    <div>
                        <div style="font-weight:800; font-size:15px; margin-bottom:4px; color:var(--text);">{n["country"]}</div>
                        <div style="font-family:monospace; font-size:13px; color:var(--muted); direction:ltr; text-align:left;">{masked}</div>
                    </div>
                </div>
                <div style="text-align:left;">
                    <div style="font-size:18px; font-weight:900; color:var(--primary2); direction:ltr; margin-bottom:4px;">${n["price"]:.2f}</div>
                    <a href="/buy/{n["id"]}" class="btn btn-sm" style="padding:8px 16px; font-size:12px; display:inline-flex; align-items:center; gap:6px; border-radius:10px;">
                        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><circle cx="9" cy="21" r="1"/><circle cx="20" cy="21" r="1"/><path d="M1 1h4l2.68 13.39a2 2 0 0 0 2 1.61h9.72a2 2 0 0 0 2-1.61L23 6H6"/></svg>
                        توجه للشراء
                      </a>
                </div>
            </div>'''
        
        if not cards:
            cards = '<div class="empty">لا توجد أرقام متاحة حالياً، تابعنا قريباً!</div>'

        body = f'''
        <div class="hero" style="padding: 50px 16px 30px; text-align: center; position:relative; overflow:hidden;">
            <div style="position:absolute; top:-50px; left:-50px; width:150px; height:150px; background:var(--primary); filter:blur(100px); opacity:0.3; border-radius:50%;"></div>
            <div style="position:absolute; bottom:-50px; right:-50px; width:150px; height:150px; background:var(--primary2); filter:blur(100px); opacity:0.3; border-radius:50%;"></div>
                        <h1 style="font-size: clamp(32px, 8vw, 48px); line-height:1.2; margin-bottom: 20px; font-weight: 900; position:relative; z-index:1;">
              <span style="background:var(--gradient); -webkit-background-clip:text; -webkit-text-fill-color:transparent; display:inline-block; animation: float 3s ease-in-out infinite;">أرقام موثوقة.</span><br>
              <span style="color:var(--text); display:inline-block; animation: float 3s ease-in-out infinite 0.5s;">تسليم فوري.</span>
            </h1>
            <div style="max-width: 450px; margin: 0 auto 30px; position:relative; z-index:1;">
              <p style="color: var(--muted); font-size: 15px; line-height: 1.8; text-align: center; font-weight: 500; font-family: 'Inter', -apple-system, sans-serif;">
                احصل على رقم
                <span style="background: var(--gradient); -webkit-background-clip: text; -webkit-text-fill-color: transparent; font-weight: 900; font-size: 17px;">واتساب</span>
                أو
                <span style="background: linear-gradient(135deg, #06b6d4, #3b82f6); -webkit-background-clip: text; -webkit-text-fill-color: transparent; font-weight: 900; font-size: 17px;">تيليجرام</span>
                جاهز للتفعيل،
                <br>
                مع سحب تلقائي لأكواد
                <span style="color: var(--primary2); font-weight: 800; font-family: monospace;">OTP</span>
                في ثوانٍ.
              </p>
            </div>
            <div style="display: flex; flex-direction: column; gap: 10px; max-width: 450px; margin: 0 auto; position:relative; z-index:1; text-align: right;">
              
              <a href="/about" style="display: flex; align-items: center; gap: 12px; background: linear-gradient(135deg, rgba(99,102,241,0.15), rgba(6,182,212,0.15)); padding: 14px 16px; border-radius: 14px; border: 1px solid rgba(99,102,241,0.3); text-decoration: none; transition: all 0.3s; box-shadow: 0 4px 15px rgba(99,102,241,0.15);">
                <div style="width: 40px; height: 40px; background: var(--gradient); border-radius: 12px; display: flex; align-items: center; justify-content: center; flex-shrink: 0; box-shadow: 0 4px 10px rgba(99,102,241,0.3);">
                  <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><line x1="12" y1="16" x2="12" y2="12"/><line x1="12" y1="8" x2="12.01" y2="8"/></svg>
                </div>
                <div style="flex: 1;">
                  <div style="font-size: 14px; color: var(--text); font-weight: 800; margin-bottom: 2px;">دليل استخدام الموقع</div>
                  <div style="font-size: 11px; color: var(--muted);">تعرف على كل أقسام المتجر وكيفية استخدامها</div>
                </div>
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="var(--primary2)" stroke-width="2.5"><polyline points="15 18 9 12 15 6"/></svg>
              </a>

              <div style="display: flex; align-items: center; gap: 10px; background: rgba(16,185,129,0.08); padding: 12px 16px; border-radius: 12px; border: 1px solid rgba(16,185,129,0.2);">
                <div style="width: 32px; height: 32px; background: rgba(16,185,129,0.15); border-radius: 8px; display: flex; align-items: center; justify-content: center; flex-shrink: 0;">
                  <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="#10b981" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"/></svg>
                </div>
                <div style="font-size: 13px; color: var(--text); font-weight: 600;">تسليم فوري وسحب تلقائي لأكواد OTP (بدون انتظار).</div>
              </div>

              <div style="display: flex; align-items: center; gap: 10px; background: rgba(245,158,11,0.08); padding: 12px 16px; border-radius: 12px; border: 1px solid rgba(245,158,11,0.2);">
                <div style="width: 32px; height: 32px; background: rgba(245,158,11,0.15); border-radius: 8px; display: flex; align-items: center; justify-content: center; flex-shrink: 0;">
                  <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="#f59e0b" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/></svg>
                </div>
                <div style="font-size: 13px; color: var(--text); font-weight: 600;">حماية كاملة وأرقام موثوقة 100% مع ضمان العمل.</div>
              </div>

            </div>
        </div>
        
        <div class="container" style="padding-top: 10px; max-width:700px;">
            <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom: 20px;">
                <div class="section-title" style="margin:0;">أحدث الأرقام</div>
                <a href="/store" style="color:var(--primary2); font-size:13px; font-weight:700; display:flex; align-items:center; gap:4px;">
                    عرض الكل {ico("arrow-right", 14)}
                </a>
            </div>
            <div style="display:flex; flex-direction:column;">
                {cards}
            </div>
        </div>
        
        <style>
        @keyframes float {{
            0% {{ transform: translateY(0px); }}
            50% {{ transform: translateY(-8px); }}
            100% {{ transform: translateY(0px); }}
        }}
        .card:hover {{
            transform: translateY(-2px);
            box-shadow: 0 8px 24px rgba(0,0,0,0.3);
            border-color: var(--primary2);
        }}
        </style>
        '''

    elif name == "store":
        platform = ctx["cur_platform"]
        country = ctx["cur_country"]
        q_val = ctx["cur_q"]
        sort = ctx["cur_sort"]
        
        # جلب كل الأرقام المتاحة مقسمة حسب الدولة
        where_parts = ["status='available'"]
        params = []
        if platform:
            where_parts.append("platform=?")
            params.append(platform)
        if q_val:
            where_parts.append("(phone LIKE ? OR country LIKE ?)")
            params.extend([f"%{q_val}%", f"%{q_val}%"])
        
        all_nums = db().execute(
            f"SELECT * FROM numbers WHERE {' AND '.join(where_parts)} ORDER BY country ASC, id DESC",
            params
        ).fetchall()
        
        # تجميع الأرقام حسب الدولة
        countries_dict = {}
        for n in all_nums:
            c = n["country"]
            if c not in countries_dict:
                countries_dict[c] = []
            countries_dict[c].append(n)

        # الأزرار الثلاثة العلوية
        # الأيقونات الديناميكية (تتغير من لوحة الإدارة)
        wa_icon = site_icon("whatsapp_btn", 24, '<svg width="24" height="24" viewBox="0 0 24 24" fill="#25D366"><path d="M17.472 14.382c-.297-.149-1.758-.867-2.03-.967-.273-.099-.471-.148-.67.15-.197.297-.767.966-.94 1.164-.173.199-.347.223-.644.075-.297-.15-1.255-.463-2.39-1.475-.883-.788-1.48-1.761-1.653-2.059-.173-.297-.018-.458.13-.606.134-.133.298-.347.446-.52.149-.174.198-.298.298-.497.099-.198.05-.371-.025-.52-.075-.149-.669-1.612-.916-2.207-.242-.579-.487-.5-.669-.51-.173-.008-.371-.01-.57-.01-.198 0-.52.074-.792.372-.272.297-1.04 1.016-1.04 2.479 0 1.462 1.065 2.875 1.213 3.074.149.198 2.096 3.2 5.077 4.487.709.306 1.262.489 1.694.625.712.227 1.36.195 1.871.118.571-.085 1.758-.719 2.006-1.413.248-.694.248-1.289.173-1.413-.074-.124-.272-.198-.57-.347m-5.421 7.403h-.004a9.87 9.87 0 01-5.031-1.378l-.361-.214-3.741.982.998-3.648-.235-.374a9.86 9.86 0 01-1.51-5.26c.001-5.45 4.436-9.884 9.888-9.884 2.64 0 5.122 1.03 6.988 2.898a9.825 9.825 0 012.893 6.994c-.003 5.45-4.437 9.884-9.885 9.884m8.413-18.297A11.815 11.815 0 0012.05 0C5.495 0 .16 5.335.157 11.892c0 2.096.547 4.142 1.588 5.945L.057 24l6.305-1.654a11.882 11.882 0 005.683 1.448h.005c6.554 0 11.89-5.335 11.893-11.893a11.821 11.821 0 00-3.48-8.413z"/></svg>')
        tg_icon = site_icon("telegram_btn", 24, '<svg width="24" height="24" viewBox="0 0 24 24" fill="#0088cc"><path d="M12 0C5.373 0 0 5.373 0 12s5.373 12 12 12 12-5.373 12-12S18.627 0 12 0zm5.562 8.161c-.18 1.897-.962 6.502-1.359 8.627-.168.9-.5 1.201-.82 1.23-.697.064-1.226-.461-1.901-.903-1.056-.692-1.653-1.123-2.678-1.798-1.185-.781-.417-1.21.258-1.911.177-.184 3.247-2.977 3.307-3.23.007-.032.014-.15-.056-.212s-.174-.041-.249-.024c-.106.024-1.793 1.14-5.061 3.345-.48.33-.913.49-1.302.48-.428-.008-1.252-.241-1.865-.44-.752-.245-1.349-.374-1.297-.789.027-.216.325-.437.893-.663 3.498-1.524 5.83-2.529 6.998-3.014 3.332-1.386 4.025-1.627 4.476-1.635.099-.002.321.023.465.14a.506.506 0 01.171.325c.016.093.036.306.02.472z"/></svg>')
        sell_icon = site_icon("sell_btn", 24, ico("dollar", 24))

        # الصف الأول: واتساب + تيليجرام
        wa_active = "background: linear-gradient(135deg, rgba(37,211,102,0.25), rgba(37,211,102,0.1)); border: 2px solid #25D366; box-shadow: 0 0 25px rgba(37,211,102,0.4); color: #25d366; transform: translateY(-2px);" if platform == "whatsapp" else "background: var(--card); border: 1px solid var(--border); color: var(--text);"
        tg_active = "background: linear-gradient(135deg, rgba(6,182,212,0.25), rgba(6,182,212,0.1)); border: 2px solid #06b6d4; box-shadow: 0 0 25px rgba(6,182,212,0.4); color: #06b6d4; transform: translateY(-2px);" if platform == "Telegram (Session)" else "background: var(--card); border: 1px solid var(--border); color: var(--text);"
        
        row1 = f'''<div style="display:flex; gap:12px; margin-bottom:16px;">
            <a href="/store?platform=whatsapp" style="flex:1; display:flex; align-items:center; justify-content:center; gap:8px; padding:16px 10px; font-size:15px; font-weight:900; border-radius:16px; {wa_active} transition: all 0.3s;">{wa_icon} <span>واتساب</span></a>
            <a href="/store?platform=Telegram (Session)" style="flex:1; display:flex; align-items:center; justify-content:center; gap:8px; padding:16px 10px; font-size:15px; font-weight:900; border-radius:16px; {tg_active} transition: all 0.3s;">{tg_icon} <span>تيليجرام</span></a>
        </div>'''
        
        # الصف الثاني: بيع رقم
        row2 = f'''<div style="display:flex; margin-bottom:24px;">
            <a href="/sell" onmousedown="this.style.transform='scale(0.93)'; this.style.boxShadow='0 0 25px rgba(99,102,241,0.7)';" onmouseup="this.style.transform='scale(1)'; this.style.boxShadow='0 4px 20px rgba(99,102,241,0.15)';" ontouchstart="this.style.transform='scale(0.93)'; this.style.boxShadow='0 0 25px rgba(99,102,241,0.7)';" ontouchend="this.style.transform='scale(1)'; this.style.boxShadow='0 4px 20px rgba(99,102,241,0.15)';" style="flex:1; display:flex; align-items:center; justify-content:center; gap:10px; padding:16px; font-size:15px; font-weight:900; background:rgba(99,102,241,0.1); backdrop-filter:blur(12px); -webkit-backdrop-filter:blur(12px); border:2px solid rgba(99,102,241,0.5); color:#818cf8; border-radius:50px; box-shadow:0 4px 20px rgba(99,102,241,0.15); text-decoration:none; transition:all 0.2s;">
<svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
<path d="M2.5 12.5 V21.5"/>
<path d="M5.5 13 H10.5 A2 2 0 0 1 10.5 17 H8"/>
<path d="M5.5 21 H12.5 A2 2 0 0 0 13.62 20.66 L19.9 16.4 A1.75 1.75 0 0 0 18 13.5 L12.5 16.5"/>
<path d="M20 4.5 A5 2.5 0 1 1 10 4.5 A5 2.5 0 1 1 20 4.5 Z"/>
<path d="M10 4.5 V8 A5 2.5 0 0 0 20 8 V4.5"/>
</svg>
<span>بيع رقم</span></a>

        </div>'''


        # بناء الكروت (كل دولة كارت منفصل، تحته)
        # إصلاح: الاعتماد على الأرقام المجلوبة من الـ route مباشرة (ctx)
        all_nums_for_display = ctx.get("numbers", [])
        
        countries_dict = {}
        for n in all_nums_for_display:
            c = n["country"]
            if c not in countries_dict:
                countries_dict[c] = []
            countries_dict[c].append(n)
        
        if not countries_dict:
            carousel_html = '<div class="card" style="text-align:center;padding:20px;background:linear-gradient(145deg, var(--card) 0%, var(--card2) 100%);border:1px solid var(--border);border-radius:20px;margin-top:20px;"><div class="empty-search-pulse" style="display:inline-flex;align-items:center;justify-content:center;width:60px;height:60px;background:rgba(99,102,241,0.1);border-radius:50%;margin-bottom:10px;color:var(--primary2);"><svg width="30" height="30" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/></svg></div><div style="font-size:15px;font-weight:900;color:var(--text);margin-bottom:4px;">لا توجد أرقام متاحة</div><div style="font-size:11px;color:var(--muted);">سيتم تحديث المتجر قريباً إن شاء الله</div></div><style>@keyframes empty-pulse { 0%, 100% { transform: scale(1); opacity: 1; } 50% { transform: scale(1.08); opacity: 0.7; } } .empty-search-pulse { animation: empty-pulse 2s ease-in-out infinite; }</style>'
        else:
            country_cards = []
            for c_idx, (c_name, nums) in enumerate(countries_dict.items()):
                flag_row = db().execute("SELECT flag FROM buy_prices WHERE country=?", (c_name,)).fetchone()
                flag = flag_row["flag"] if flag_row and flag_row["flag"] else "🌍"
                
                # بناء شرائح الأرقام (slides) لكل رقم في الدولة
                slides_inner = ""
                for n in nums:
                    is_prem = False  # الختم يظهر فقط من نظام الختوم
                    premium_border = "2px solid #f59e0b" if is_prem else "1px solid rgba(99,102,241,0.25)"
                    premium_shadow = "0 0 20px rgba(245,158,11,0.4)" if is_prem else "none"
                    masked = mask_phone(n["phone"])
                    _plt = "telegram" if "telegram" in str(n["platform"]).lower() else "whatsapp"
                    plt_icon_inner = site_icon(_plt, 16, ico(_plt, 16))
                    platform_label = "واتساب" if "whatsapp" in str(n["platform"]).lower() else "تيليجرام"
                    
                    slides_inner += (
                        '<div class="num-slide" style="min-width:100%; scroll-snap-align:center; padding:0 2px;">'
                        '<div style="position:relative; background:' + ('linear-gradient(145deg, rgba(6,182,212,0.15), rgba(6,182,212,0.03))' if 'telegram' in str(n["platform"]).lower() else 'linear-gradient(145deg, rgba(37,211,102,0.15), rgba(37,211,102,0.03))') + '; border:1px solid ' + ('rgba(6,182,212,0.4)' if 'telegram' in str(n["platform"]).lower() else 'rgba(37,211,102,0.4)') + '; border-radius:12px; padding:10px 12px; margin-bottom:8px;">'

                        '<div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:6px;">'
                        f'<span style="display:inline-flex; align-items:center; gap:4px; padding:3px 10px; font-size:10px; font-weight:800; background:linear-gradient(135deg, rgba(99,102,241,0.2), rgba(6,182,212,0.2)); color:#a5b4fc; border-radius:20px; border:1px solid rgba(99,102,241,0.3);">{plt_icon_inner} {platform_label}</span>'
                        '<div style="display:flex; align-items:center; gap:6px;">'
                        + _stamp_badges_html(n) +
                        '<span style="padding:3px 10px; font-size:9px; font-weight:900; background:rgba(16,185,129,0.15); color:#10b981; border-radius:20px; border:1px solid rgba(16,185,129,0.3);">● متاح</span>'
                        '</div>'

                        '</div>'
                        '<div style="display:flex; align-items:center; justify-content:center; gap:6px; margin-bottom:6px; background:linear-gradient(135deg, rgba(0,0,0,0.3), rgba(0,0,0,0.2)); padding:8px; border-radius:10px; direction:ltr; border:1px solid rgba(99,102,241,0.15);">'
                        '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#6366f1" stroke-width="2"><path d="M22 16.92v3a2 2 0 0 1-2.18 2 19.79 19.79 0 0 1-8.63-3.07 19.5 19.5 0 0 1-6-6 19.79 19.79 0 0 1-3.07-8.67A2 2 0 0 1 4.11 2h3a2 2 0 0 1 2 1.72 12.84 12.84 0 0 0 .7 2.81 2 2 0 0 1-.45 2.11L8.09 9.91a16 16 0 0 0 6 6l1.27-1.27a2 2 0 0 1 2.11-.45 12.84 12.84 0 0 0 2.81.7A2 2 0 0 1 22 16.92z"/></svg>'
                        f'<div style="font-family:monospace; font-size:13px; color:#a5b4fc; font-weight:700; letter-spacing:0.5px;">{masked}</div>'
                        '</div>'
                        '<div style="display:flex; align-items:center; justify-content:space-between; margin-bottom:6px; padding:6px 10px; background:rgba(16,185,129,0.08); border-radius:10px; border:1px solid rgba(16,185,129,0.2);">'
                        '<div style="font-size:11px; color:#6b7280; font-weight:600;">السعر</div>'
                        f'<div style="font-weight:900; font-size:16px; color:#10b981; direction:ltr; text-shadow:0 0 12px rgba(16,185,129,0.4);">${n["price"]:.2f}</div>'
                        '</div>'
                        f'<a href="/buy/{n["id"]}" style="display:flex; align-items:center; justify-content:center; gap:6px; padding:8px; font-size:12px; font-weight:800; color:#fff; background:linear-gradient(135deg, #6366f1 0%, #8b5cf6 50%, #06b6d4 100%); border-radius:10px; text-decoration:none; box-shadow:0 3px 12px rgba(99,102,241,0.4);">'
                        '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="9" cy="21" r="1"/><circle cx="20" cy="21" r="1"/><path d="M1 1h4l2.68 13.39a2 2 0 0 0 2 1.61h9.72a2 2 0 0 0 2-1.61L23 6H6"/></svg>'
                        'شراء الآن</a></div></div>'
                    )
                
                carousel_id = f"carousel_{c_idx}"
                counter_id = f"counter_{c_idx}"
                total_nums = len(nums)
                
                country_cards.append(
                    '<div style="background:linear-gradient(145deg, #1e1e35 0%, #15152a 100%); border:1px solid rgba(99,102,241,0.3); border-radius:20px; padding:12px; box-shadow:0 8px 32px rgba(99,102,241,0.15); margin-bottom:16px;">'
                    '<div style="display:flex; align-items:center; gap:10px; margin-bottom:10px; padding-bottom:8px; border-bottom:1px solid rgba(99,102,241,0.2);">'
                    f'<div style="width:44px; height:44px; display:flex; align-items:center; justify-content:center; background:linear-gradient(135deg, rgba(99,102,241,0.2), rgba(6,182,212,0.2)); border-radius:12px; border:2px solid rgba(99,102,241,0.4); font-size:24px; flex-shrink:0;">{flag}</div>'
                    '<div style="flex:1;">'
                    f'<div style="font-weight:900; font-size:16px; color:#e8e8f5;">{c_name}</div>'
                    f'<div style="font-size:12px; color:var(--muted);">{total_nums} رقم متاح</div>'
                    '</div></div>'
                    f'<div id="{carousel_id}" class="num-carousel" style="display:flex; overflow-x:auto; scroll-snap-type:x mandatory; scrollbar-width:none; -webkit-overflow-scrolling:touch; scroll-behavior:smooth; gap:0; overscroll-behavior-x:contain; scroll-padding:0;">'
                    + slides_inner +
                    '</div>'
                    '<div style="display:flex; justify-content:center; align-items:center; gap:12px; margin-top:12px;">'
                    f'<button type="button" onclick="numPrev(\'{carousel_id}\')" class="carousel-arrow" style="background:rgba(99,102,241,0.15);color:#818cf8;border:1px solid rgba(99,102,241,0.4);padding:8px 14px;border-radius:12px;cursor:pointer;display:inline-flex;align-items:center;justify-content:center;width:44px;height:40px;">'
                    '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><polyline points="15 18 9 12 15 6"/></svg>'
                    '</button>'
                    f'<div id="{counter_id}" style="font-size:14px;font-weight:900;color:#fff;background:rgba(99,102,241,0.2);border:1px solid rgba(99,102,241,0.4);padding:8px 18px;border-radius:12px;min-width:70px;text-align:center;">1 / {total_nums}</div>'
                    f'<button type="button" onclick="numNext(\'{carousel_id}\')" class="carousel-arrow" style="background:rgba(99,102,241,0.15);color:#818cf8;border:1px solid rgba(99,102,241,0.4);padding:8px 14px;border-radius:12px;cursor:pointer;display:inline-flex;align-items:center;justify-content:center;width:44px;height:40px;">'
                    '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><polyline points="9 18 15 12 9 6"/></svg>'
                    '</button>'
                    '</div>'
                    '</div>'
                )
                carousel_html = "".join(country_cards)
            carousel_html += (
                '<style>'
'.num-carousel::-webkit-scrollbar{display:none}'
'.num-carousel{-ms-overflow-style:none;}'
'.num-slide{transition:transform 0.3s ease;}'
'@keyframes slideIn{from{opacity:0.6;transform:scale(0.96);}to{opacity:1;transform:scale(1);}}'
'.num-slide > div{animation:slideIn 0.4s ease; border-radius:14px;}'
'</style>'
                '<script>'
                'window.numNext = function(id){var c=document.getElementById(id);if(!c)return;var w=c.offsetWidth;c.scrollBy({left:w,behavior:"smooth"});};'
                'window.numPrev = function(id){var c=document.getElementById(id);if(!c)return;var w=c.offsetWidth;c.scrollBy({left:-w,behavior:"smooth"});};'
                '(function(){'
                'var carousels=document.querySelectorAll(".num-carousel");'
                'carousels.forEach(function(c){'
                'var counterId="counter_"+c.id.replace("carousel_","");'
                'var counter=document.getElementById(counterId);'
                'var slides=c.querySelectorAll(".num-slide");var total=slides.length;'
                'function u(){var w=c.offsetWidth;var i=Math.round(c.scrollLeft/w)+1;if(i<1)i=1;if(i>total)i=total;if(counter)counter.textContent=i+" / "+total;}'
                'c.addEventListener("scroll",u,{passive:true});'
                'setTimeout(u,100);'
                '});'
                '})();'
                '</script>'
            )
        
        # ترقيم الصفحات
        pag = ""
        if ctx["total_pages"] > 1:
            parts = []
            for i in range(1, ctx["total_pages"] + 1):
                qs = urlencode({**{k: v for k, v in request.args.items() if k != "p"}, "p": i})
                if i == ctx["page_n"]:
                    parts.append(f'<span style="background:var(--gradient);color:#fff;padding:8px 14px;border-radius:8px;font-weight:700">{i}</span>')
                else:
                    parts.append(f'<a href="/store?{qs}" style="background:var(--card);border:1px solid var(--border);padding:8px 14px;border-radius:8px;color:var(--text)">{i}</a>')
            pag = f'<div style="display:flex;gap:6px;justify-content:center;margin-top:32px;flex-wrap:wrap">{"".join(parts)}</div>'

        # بناء شريط فلاتر الدول
        body = f'''<div id="storeMain" class="container" style="padding-top:16px">
          <div class="section-title" style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px">
            المتجر <span class="section-sub">({ctx["total"]} رقم متاح)</span>
          </div>
          


          {row1}
          {row2}


          <form method="GET" action="/store">
            <div class="search-bar" style="border-radius:16px; border:1.5px solid var(--border); background:var(--card);">
              <div style="color:var(--primary2); margin-right:6px;">{ico("search", 22)}</div>
              <input type="text" name="q" value="{q_val}" placeholder="ابحث عن رقم أو دولة..." style="font-size:15px; padding:16px 0;">
            </div>
          </form>
          

          <div style="margin-top:16px">{carousel_html}</div>
          {pag}
        </div>
        {STORE_NAV_JS}'''


    elif name == "buy":
        n = ctx["number"]
        final_price = ctx.get("final_price", n["price"])
        coupon_code = ctx.get("coupon_code", "")
        discount_pct = ctx.get("discount_pct", 0)
        
        # جلب علم الدولة من الداتابيز
        flag_row = db().execute("SELECT flag FROM buy_prices WHERE country=?", (n["country"],)).fetchone()
        country_flag = flag_row["flag"] if flag_row and flag_row["flag"] else "🌍"
        
        # جلب أيقونة المنصة (SVG)
        plt_lower = str(n["platform"]).lower()
        plt_icon_name = "whatsapp" if "whatsapp" in plt_lower else "telegram"
        plt_icon = site_icon(plt_icon_name, 20, ico(plt_icon_name, 20))
        plt_label = "واتساب" if "whatsapp" in plt_lower else "تيليجرام"
        plt_color = "#25d366" if "whatsapp" in plt_lower else "#06b6d4"

        coupon_html = f'''
        <div style="margin-bottom:14px;">
            <form method="GET" action="/buy/{n["id"]}" style="display:flex; gap:6px; background:var(--bg2); padding:4px; border-radius:10px; border:1px solid var(--border);">
                <input type="text" name="coupon" value="{coupon_code}" placeholder="كود الخصم" style="flex:1; padding:8px 12px; background:transparent; color:var(--text); border:none; outline:none; font-family:monospace; text-transform:uppercase; font-size:13px;">
                <button type="submit" class="btn btn-sm" style="padding:6px 14px; border-radius:8px;">تطبيق</button>
            </form>
            {f'<div style="color:var(--success); font-size:11px; margin-top:6px; font-weight:bold; display:flex; align-items:center; gap:4px;">{ico("check-circle", 12)} تم تطبيق خصم {discount_pct}% بنجاح!</div>' if discount_pct > 0 else ''}
        </div>
        '''
        
        body = f'''<div class="container" style="max-width:480px; padding-top:10px;"><div class="card" style="padding:16px;">
          
          <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:10px;">
            <span style="display:inline-flex; align-items:center; gap:4px; background:rgba(255,255,255,0.05); border:1px solid {plt_color}40; color:{plt_color}; padding:3px 8px; border-radius:6px; font-weight:800; font-size:11px;">
              {plt_icon} {plt_label}
            </span>
            <span class="badge available" style="font-size:9px; padding:3px 6px;">متاح</span>
          </div>

          <div style="display:flex; align-items:center; gap:6px; margin-bottom:8px;">
            <span style="font-size:20px;">{country_flag}</span>
            <h2 style="font-size:16px; margin:0; font-weight:900;">{n["country"]}</h2>
          </div>
          
          <div style="font-family:monospace; font-size:16px; direction:ltr; text-align:left; color:var(--muted); margin-bottom:12px; background:rgba(0,0,0,0.2); padding:12px 14px; border-radius:10px; border:1px solid var(--border); display:flex; align-items:center; justify-content:space-between; gap:8px;">
            <span style="display:inline-flex; align-items:center;">{mask_phone(n["phone"])}</span>
            <span style="font-size:11px; color:#ef4444; font-weight:800; background:rgba(239,68,68,0.08); padding:4px 10px; border-radius:8px; display:inline-flex; align-items:center; gap:4px; border: 1px solid rgba(239,68,68,0.2);"><svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="11" width="18" height="11" rx="2" ry="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/></svg> يُكشف بعد الشراء</span>
          </div>

          {coupon_html}

          <div style="background:rgba(0,0,0,0.15); border:1px solid var(--border); border-radius:10px; padding:10px; margin-bottom:12px;">
            <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:4px; font-size:12px; color:var(--muted);">
              <span>السعر الأصلي</span>
              <span style="text-decoration:{'line-through' if discount_pct > 0 else 'none'};">${n["price"]:.2f}</span>
            </div>
            <div style="display:flex; justify-content:space-between; align-items:center; border-top:1px dashed var(--border); padding-top:6px; margin-top:6px;">
              <span style="font-weight:800; font-size:13px;">الإجمالي المطلوب</span>
              <strong style="font-size:20px; color:var(--success);">${final_price:.2f}</strong>
            </div>
          </div>

          <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:14px; padding:8px 12px; background:rgba(99,102,241,0.08); border:1px solid rgba(99,102,241,0.2); border-radius:10px;">
            <span style="color:var(--primary2); font-size:12px; font-weight:700; display:flex; align-items:center; gap:6px;">
              {ico("wallet", 16)} رصيدك الحالي
            </span>
            <strong style="font-size:15px; color:var(--text);">${u["balance"]:.2f}</strong>
          </div>

          {fh}
          
          <form method="POST"><button class="form-btn" style="padding:12px; font-size:14px;">تأكيد الشراء</button></form>
          
          <a href="/store" class="btn btn-ghost" style="width:100%; margin-top:8px; padding:8px; display:flex; align-items:center; justify-content:center; gap:6px; font-size:12px;">
            {ico("arrow-left", 12)} رجوع للمتجر
          </a>
        </div></div>'''



    elif name == "my_number":
        n = ctx["number"]
        last_code = n["last_code"] if "last_code" in n.keys() and n["last_code"] else None
        code_html = esc(last_code) if last_code else "••••••"
        
        # تحديد حالة الكود
        if last_code:
            status_text = "الكود جاهز"
            status_color = "var(--success)"
            status_bg = "rgba(16,185,129,0.15)"
            status_border = "rgba(16,185,129,0.4)"
        else:
            status_text = "في الانتظار"
            status_color = "var(--warn)"
            status_bg = "rgba(245,158,11,0.15)"
            status_border = "rgba(245,158,11,0.4)"

        phone_clean = str(n["phone"]).replace("+", "")
        detected_country_2, detected_flag_2 = get_country_flag(n["phone"])
        flag_display_2 = f'<span style="font-size:24px;">{detected_flag_2}</span>' if detected_flag_2 else '🌍'
        country_display = detected_country_2 if detected_country_2 else n["country"]

        # زر النسخ (يظهر فقط لو في كود)
        copy_code_btn = ""
        if last_code:
            copy_code_btn = f'''<button onclick="copyText('{esc(last_code)}', this)" class="btn" style="width:100%;margin-bottom:12px;display:flex;align-items:center;justify-content:center;gap:8px;padding:14px;background:var(--success);color:#fff;box-shadow:0 4px 12px rgba(16,185,129,0.2);border-radius:12px;font-weight:800;font-size:15px;">{ico("copy", 18)} نسخ الكود الآن</button>'''

        if ctx.get('is_expired'):
            body = f'''
            <div class="container" style="max-width:600px; padding-top:40px; text-align:center;">
              <div class="card" style="border: 1px solid rgba(239,68,68,0.3); padding: 40px 20px;">
                <div style="width: 80px; height: 80px; margin: 0 auto 20px; background: rgba(239,68,68,0.1); border: 2px solid var(--danger); border-radius: 50%; display: flex; align-items: center; justify-content: center;">
                  <svg width="40" height="40" viewBox="0 0 24 24" fill="none" stroke="var(--danger)" stroke-width="2.5"><circle cx="12" cy="12" r="10"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/></svg>
                </div>
                <h2 style="font-size: 24px; font-weight: 900; margin-bottom: 10px;">انتهت صلاحية الطلب</h2>
                <p style="color: var(--muted); font-size: 14px; line-height: 1.8; margin-bottom: 30px;">مر أكثر من 3 أيام على شراء هذا الرقم. لا يمكن طلب الكود بعد الآن.</p>
                <a href="/my/numbers" class="btn" style="background: var(--danger); color: #fff; width: 100%; padding: 14px;">العودة لأرقامي</a>
              </div>
            </div>
            '''
        else:
            body = f'''<div class="container" style="max-width:600px">
              <div class="card" style="padding: 24px;">
                
                <!-- الهيدر -->
                <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:20px;">
                  <span style="display:inline-flex;align-items:center;gap:8px;background:rgba(99,102,241,0.1);border:1px solid rgba(99,102,241,0.3);padding:6px 14px;border-radius:20px;font-weight:800;font-size:13px;color:var(--primary2);">
                    {site_icon("whatsapp", 18, ico("whatsapp", 18)) if "whatsapp" in str(n["platform"]).lower() else site_icon("telegram", 18, ico("telegram", 18))}
                    {"واتساب" if "whatsapp" in str(n["platform"]).lower() else "تيليجرام"}
                  </span>
                  <span class="badge sold" style="padding:6px 14px;">مشترى</span>
                </div>

                <!-- الدولة -->
                <div style="display:flex; align-items:center; justify-content:center; gap:10px; background:var(--bg2); border:1px solid var(--border); padding:12px; border-radius:14px; margin-bottom:20px;">
                  <span style="font-size:24px;">{flag_display_2}</span>
                  <span style="font-weight:900; font-size:16px;">{esc(country_display)}</span>
                </div>

                <!-- رقم الهاتف -->
                <div style="display:flex;align-items:center;gap:12px;background:var(--bg2);padding:14px 16px;border-radius:12px;margin-bottom:20px;border:1px solid var(--border);">
                  <div style="flex:1;">
                    <div style="font-size:11px; color:var(--muted); margin-bottom:2px;">رقم الهاتف</div>
                    <div style="font-family:monospace; font-size:17px; direction:ltr; color:var(--text); font-weight:900; letter-spacing: 0.5px;">+{esc(phone_clean)}</div>
                  </div>
                  <button onclick="copyText('{esc(phone_clean)}', this)" class="btn btn-sm" style="padding:8px 14px; background:var(--gradient); color:#fff; font-size:13px; font-weight:700;">
                    {ico("copy", 14)} نسخ
                  </button>
                </div>

                <!-- الكود الحالي -->
                <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:10px;">
                  <span style="font-size:15px; font-weight:800; display:flex; align-items:center; gap:6px;">
                    {ico("key", 18)} الكود الحالي
                  </span>
                  <span style="font-size:11px; color:{status_color}; font-weight:800; background:{status_bg}; border:1px solid {status_border}; padding:4px 12px; border-radius:20px;">{status_text}</span>
                </div>
                
                {f'''<div style="min-height:80px; display:flex; align-items:center; justify-content:center; border-radius:14px; font-size:38px; font-weight:900; letter-spacing:12px; margin-bottom:12px; background:rgba(37,211,102,0.05); border:2px dashed rgba(37,211,102,0.4); color:#25d366; font-family:monospace; text-shadow: 0 0 20px rgba(37,211,102,0.4);">
                  {code_html}
                </div>''' if "whatsapp" in str(n["platform"]).lower() else f'''<div style="min-height:80px; display:flex; align-items:center; justify-content:center; border-radius:14px; font-size:38px; font-weight:900; letter-spacing:12px; margin-bottom:12px; background:rgba(6,182,212,0.05); border:2px dashed rgba(6,182,212,0.4); color:#06b6d4; font-family:monospace; text-shadow: 0 0 20px rgba(6,182,212,0.4);">
                  {code_html}
                </div>'''}
                
                <div id="otpResult" style="text-align:center; font-size:13px; margin-bottom:12px; min-height:18px"></div>

                <!-- الأزرار -->
                {copy_code_btn}
                
                <button onclick="fetchOTP({n["id"]})" id="otpBtn" class="btn" style="width:100%; display:flex; align-items:center; justify-content:center; gap:10px; padding:14px; margin-bottom:12px; background:var(--gradient); color:#fff; border-radius:12px; font-weight:800; font-size:15px;">
                  <span id="otpBtnIcon" style="display:flex;">{ico("refresh", 18)}</span>
                  <span id="otpBtnText">سحب الكود الآن</span>
                </button>

                <a href="/dashboard" class="btn btn-ghost" style="width:100%; display:flex; align-items:center; justify-content:center; gap:8px;">
                  {ico("arrow-left", 14)} رجوع للحساب
                </a>
              </div>
            </div>'''

    elif name == "my_numbers":
        nums = ctx.get("my_numbers", [])
        cards = ""
        for n in nums:
            nid = n["id"]
            is_new = (n["seen_by_buyer"] if "seen_by_buyer" in n.keys() else 1) == 0
            platform_lower = str(n["platform"]).lower()
            if "telegram" in platform_lower or "session" in platform_lower:
                border_color = "#06b6d4"
                badge_text = site_icon("telegram", 14, ico("telegram", 14)) + " تيليجرام"
                badge_class = "telegram"
            else:
                border_color = "#25d366"
                badge_text = site_icon("whatsapp", 14, ico("whatsapp", 14)) + " واتساب"
                badge_class = "whatsapp"

            new_badge = ""
            if is_new:
                new_badge = '<span style="background:#ef4444;color:#fff;font-size:9px;font-weight:900;padding:3px 8px;border-radius:20px;animation:pulse 1.5s infinite;">جديد</span>'
            

            new_badge += _stamp_badges_html(n)
            # لون خلفية خفيف حسب المنصة
            if "telegram" in platform_lower or "session" in platform_lower:
                bg_style = "background: linear-gradient(145deg, rgba(6,182,212,0.08), rgba(6,182,212,0.02));"
            else:
                bg_style = "background: linear-gradient(145deg, rgba(37,211,102,0.08), rgba(37,211,102,0.02));"
            
            border_style = f'border: 1px solid rgba(255,255,255,0.08); border-right: 4px solid {border_color}; {bg_style} box-shadow: none;' if is_new else f'border: 1px solid rgba(255,255,255,0.08); border-right: 4px solid {border_color}; {bg_style} opacity: 0.85; box-shadow: none;'
            
            # حساب الوقت المتبقي
            import time as _time
            from datetime import datetime as _dt
            time_btn = ""
            # تأكد أن المتغير موجود دائماً حتى لو مفيش تاريخ
            if n["sold_at"]:
                try:
                    sold_ts = int(_dt.strptime(n["sold_at"], "%Y-%m-%d %H:%M:%S").timestamp())
                    end_ts = sold_ts + 259200
                    left_sec = end_ts - _time.time()
                    # حساب الوقت المتبقي للعرض جوه الزر
                    days = int(left_sec // 86400)
                    hours = int((left_sec % 86400) // 3600)
                    minutes = int((left_sec % 3600) // 60)
                    
                    time_str = ""
                    if days > 0:
                        time_str += str(days) + " ي "
                    if hours > 0:
                        time_str += str(hours) + " س "
                    time_str += str(minutes) + " د"
                    
                    if left_sec > 0:
                        time_btn = '<button type="button" onclick="event.stopPropagation(); openTimeModal(' + str(end_ts) + ', ' + str(left_sec) + ')" style="background:rgba(245,158,11,0.1); border:1px solid rgba(245,158,11,0.3); color:#f59e0b; padding:5px 10px; border-radius:8px; font-size:11px; font-weight:800; display:inline-flex; align-items:center; gap:4px; cursor:pointer; transition:all 0.2s; direction:rtl;"><svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><circle cx="12" cy="12" r="10"/><polyline class="clock-hand" points="12 6 12 12 16 14"/></svg> ' + time_str + '</button>'
                    else:
                        time_btn = '<button type="button" onclick="event.stopPropagation(); openTimeModal(0, 0)" style="background:rgba(239,68,68,0.15); border:1px solid rgba(239,68,68,0.4); color:#ef4444; padding:6px 12px; border-radius:10px; font-size:12px; font-weight:800; display:inline-flex; align-items:center; gap:6px; cursor:pointer; transition:all 0.2s;"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><circle cx="12" cy="12" r="10"/><line x1="15" y1="9" x2="9" y2="15"/><line x1="9" y1="9" x2="15" y2="15"/></svg> انتهت</button>'
                except: pass

            detected_country, detected_flag = get_country_flag(n["phone"])
            if not detected_country:
                detected_country = n["country"]
                detected_flag = ""
            
            flag_display = f'<span style="font-size:18px;">{detected_flag}</span> ' if detected_flag else ''

            cards += '<div class="num-card" onclick="location.href=\'/my/number/' + str(nid) + '\'" style="' + border_style + '">'
            cards += '<div class="num-head" style="display:flex; justify-content:space-between; align-items:center; width:100%; margin-bottom:12px; gap:6px; border-bottom: 1px solid rgba(255,255,255,0.05); padding-bottom:12px;">'
            cards += '<div style="display:flex; align-items:center; gap:6px; background:rgba(0,0,0,0.2); padding:4px 8px 4px 4px; border-radius:12px; border:1px solid rgba(255,255,255,0.05);">'
            cards += '<span class="badge ' + badge_class + '" style="display:inline-flex; align-items:center; gap:4px; padding:4px 8px; font-size:11px; border-radius:8px;">' + badge_text + '</span>'
            cards += new_badge + '</div>'
            cards += time_btn + '</div>'
            cards += '<div style="display:flex; align-items:center; gap:10px; margin-bottom:12px;">'
            cards += '<div style="width:44px; height:44px; display:flex; align-items:center; justify-content:center; background:rgba(99,102,241,0.1); border-radius:12px; border:2px solid rgba(99,102,241,0.3); font-size:24px; flex-shrink:0;">' + (flag_display if flag_display else '🌍') + '</div>'
            cards += '<div style="flex:1;"><div style="font-size:11px; color:var(--muted); margin-bottom:2px;">الدولة</div><div style="font-weight:900; font-size:16px; color:var(--text);">' + str(detected_country) + '</div></div></div>'
            cards += '<div style="background:rgba(0,0,0,0.25); border:1px solid rgba(99,102,241,0.2); border-radius:12px; padding:14px; margin-bottom:16px; display:flex; align-items:center; justify-content:center; gap:8px; direction:ltr;">'
            cards += '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="#6366f1" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><rect x="5" y="2" width="14" height="20" rx="2" ry="2"/><line x1="12" y1="18" x2="12.01" y2="18"/></svg>'
            cards += '<div style="font-family:monospace; font-size:16px; color:#a5b4fc; font-weight:800; letter-spacing:0.5px;">' + str(n['phone']) + '</div></div>'
            cards += '<div style="margin-top:16px; display:flex; gap:8px;">'
            cards += '<a href="/my/number/' + str(nid) + '" onclick="event.stopPropagation();" class="btn" style="flex:1; display:flex; align-items:center; justify-content:center; gap:8px; padding:12px; font-size:14px; font-weight:800; background:linear-gradient(135deg, #6366f1, #8b5cf6); color:#fff; border-radius:12px; text-decoration:none; box-shadow:0 4px 12px rgba(99,102,241,0.3);"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="M4 4h16c1.1 0 2 .9 2 2v12c0 1.1-.9 2-2 2H4c-1.1 0-2-.9-2-2V6c0-1.1.9-2 2-2z"/><polyline points="22,6 12,13 2,6"/></svg> طلب كود</a>'
            cards += '<form method="POST" action="/my/delete/' + str(nid) + '" style="margin:0;" onsubmit="event.stopPropagation(); return confirm(\'هل أنت متأكد من حذف هذا الرقم من قائمتك؟\');"><button type="submit" class="btn" style="padding:12px; background:rgba(239,68,68,0.15); color:var(--danger); border:1px solid rgba(239,68,68,0.3); border-radius:12px; display:flex; align-items:center; justify-content:center;"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><polyline points="3 6 5 6 21 6"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/></svg></button></form>'
            cards += '</div></div>'

        if not cards:
            cards = '<div class="empty">لا أرقام</div>'
        body = f'<div class="container"><div class="section-title">كل أرقامي <span class="section-sub">({len(nums)})</span></div><div class="grid">{cards}</div></div>'

    elif name == "sell":
        body = f'''<div class="container" style="max-width:500px; padding-top:20px;">
          
          <div style="text-align:center; margin-bottom:24px;">
            <div style="width:80px; height:80px; margin:0 auto 16px; background:linear-gradient(135deg, rgba(6,182,212,0.15), rgba(99,102,241,0.15)); border:2px solid #06b6d4; border-radius:50%; display:flex; align-items:center; justify-content:center; box-shadow:0 0 30px rgba(6,182,212,0.3);">
              {site_icon("telegram", 44, ico("telegram", 44))}
            </div>
            <div class="section-title" style="margin-bottom:8px;">بيع رقم تيليجرام</div>
            <p style="color:var(--muted); font-size:13px; line-height:1.7; padding:0 16px;">
              قم ببيع رقمك للبوت وسنقوم بربطه فوراً. سيتم تسجيل الخروج من جهازك تلقائياً لحماية حسابك.
            </p>
          </div>

          <div class="card" style="padding:24px;">
            <form method="POST" action="/sell/request">
              
              <div class="field">
                <label style="display:flex; align-items:center; gap:6px; font-size:13px; font-weight:700;">
                  {ico("phone", 16)} رقم الهاتف (بالصيغة الدولية)
                </label>
                <div style="position:relative;">
                  <div style="position:absolute; right:14px; top:50%; transform:translateY(-50%); color:var(--muted);">
                    {ico("telegram", 18)}
                  </div>
                  <input name="phone" placeholder="+967777123456" required style="direction:ltr; text-align:left; padding:14px 44px 14px 16px; font-size:16px; letter-spacing:1px; width:100%; background:var(--bg2); color:var(--text); border:1.5px solid var(--border); border-radius:12px; font-family:monospace;">
                </div>
              </div>

              <div style="background:rgba(245,158,11,0.08); border:1px solid rgba(245,158,11,0.3); border-radius:12px; padding:12px; margin-bottom:18px; display:flex; align-items:flex-start; gap:10px;">
                <div style="color:#f59e0b; flex-shrink:0; margin-top:2px;">{ico("shield", 20)}</div>
                <div style="font-size:12px; color:var(--text); line-height:1.6;">
                  <b>ملاحظة أمنية:</b> بمجرد طلب الكود، سيتم تسجيل الخروج من حسابك على جهازك الشخصي لضمان عدم استرجاع الرقم.
                </div>
              </div>

              <button class="form-btn" style="padding:16px; font-size:16px; display:flex; align-items:center; justify-content:center; gap:10px; box-shadow:0 4px 20px rgba(99,102,241,0.4);">
                {ico("send", 20)} طلب كود التحقق
              </button>
            </form>

            <div style="display:flex; align-items:center; gap:12px; margin:20px 0;">
              <div style="flex:1; height:1px; background:var(--border);"></div>
              <div style="font-size:12px; color:var(--muted); font-weight:700;">أو</div>
              <div style="flex:1; height:1px; background:var(--border);"></div>
            </div>

            <a href="/sell/prices" class="btn btn-ghost" style="width:100%; display:flex; align-items:center; justify-content:center; gap:8px; padding:14px; font-size:14px;">
              {ico("chart", 18)} عرض أسعار الشراء لكل دولة
            </a>
          </div>
        </div>'''

    elif name == "sell_verify":
        phone = ctx.get("phone", "")
        body = f'''<div class="container" style="max-width:500px; padding-top:20px;">
          
          <div style="text-align:center; margin-bottom:24px;">
            <div style="width:80px; height:80px; margin:0 auto 16px; background:linear-gradient(135deg, rgba(16,185,129,0.15), rgba(6,182,212,0.15)); border:2px solid #10b981; border-radius:50%; display:flex; align-items:center; justify-content:center; box-shadow:0 0 30px rgba(16,185,129,0.3);">
              {ico("key", 40)}
            </div>
            <div class="section-title" style="margin-bottom:8px;">تأكيد الكود</div>
            <p style="color:var(--muted); font-size:13px; line-height:1.7;">تم إرسال كود التحقق إلى رقمك، يرجى إدخاله بالأسفل.</p>
          </div>

          <div class="card" style="padding:24px; text-align:center;">
            
            <div style="display:inline-flex; align-items:center; gap:8px; background:rgba(99,102,241,0.1); border:1px solid rgba(99,102,241,0.3); padding:8px 16px; border-radius:12px; margin-bottom:24px;">
              <span style="font-size:13px; color:var(--muted);">الرقم:</span>
              <strong style="color:var(--primary2); direction:ltr; font-size:16px; font-family:monospace;">{phone}</strong>
            </div>

            <form method="POST" action="/sell/verify">
              <div class="field">
                <input name="code" placeholder="• • • • •" required style="text-align:center; letter-spacing:12px; font-size:28px; padding:16px; background:var(--bg2); color:var(--text); border:2px solid var(--border); border-radius:14px; font-family:monospace; width:100%; font-weight:900; direction:ltr;">
              </div>

              <div style="background:rgba(6,182,212,0.08); border:1px solid rgba(6,182,212,0.3); border-radius:12px; padding:12px; margin-bottom:20px; display:flex; align-items:flex-start; gap:10px; text-align:right;">
                <div style="color:#06b6d4; flex-shrink:0; margin-top:2px;">{ico("message", 20)}</div>
                <div style="font-size:12px; color:var(--text); line-height:1.6;">
                  إذا لم يصلك الكود، تأكد من فتح تطبيق <b>تيليجرام</b> على جهازك، ستجد رسالة تحتوي على الكود.
                </div>
              </div>

              <button class="form-btn" style="padding:16px; font-size:16px; display:flex; align-items:center; justify-content:center; gap:10px; box-shadow:0 4px 20px rgba(16,185,129,0.4); background:linear-gradient(135deg, #10b981, #059669);">
                {ico("check-circle", 20)} تأكيد الرقم
              </button>
            </form>

            <div style="margin-top:20px;">
              <a href="/sell" style="color:var(--muted); font-size:13px; text-decoration:none; display:inline-flex; align-items:center; gap:6px;">
                {ico("arrow-left", 14)} العودة وتغيير الرقم
              </a>
            </div>
          </div>
        </div>'''

    elif name == "sell_2fa":
        body = f'''<div class="container" style="max-width:600px">
          <div class="section-title">التحقق بخطوتين</div>
          <div class="card" style="text-align:center; padding:30px;">
            <p style="color:var(--muted); margin-bottom:20px;">
              هذا الحساب محمي بكلمة مرور (2FA).<br>أدخل كلمة المرور لإكمال عملية البيع.
            </p>
            <form method="POST" action="/sell/2fa">
              <div class="field"><label>كلمة مرور التحقق</label>
                <input name="password" type="password" required>
              </div>
              <button class="form-btn">{ico("lock", 18)} تأكيد البيع</button>
            </form>
          </div>
        </div>'''

    elif name == "deposit":
        method = ctx.get("method")
        
        # ============================================================
        # صفحة قائمة طرق الشحن (الرئيسية)
        # ============================================================
        if not method:
            methods = [
                ("voucher",  "شحن بكود فاوتشر",   "أدخل الكود واستلم الرصيد فوراً",         "#8b5cf6", "ticket"),
                ("jeeb",     "جيب",                "محفظة إلكترونية يمنية",                  "#dc2626", "wallet"),
                ("onecash",  "ون كاش",             "محفظة إلكترونية يمنية",                  "#ea580c", "credit-card"),
                ("binance",  "Binance Pay",        "دفع بالعملات الرقمية USDT",              "#f59e0b", "dollar"),
            ]
            
            cards = ""
            for key, title, desc, accent_color, fb_icon in methods:
                # لون الخلفية لكل صندوق (مع استثناء: جيب = أبيض)
                if key == "jeeb":
                    box_bg = "#ffffff"
                else:
                    box_bg = accent_color
                
                # اسم الأيقونة المرفوعة (jaib بدل jeeb)
                icon_name_map = {
                    "voucher": "voucher",
                    "jeeb": "jaib",
                    "onecash": "onecash",
                    "binance": "binance"
                }
                real_icon_name = icon_name_map.get(key, key)
                fallback_svg = ico(fb_icon, 30)
                icon_html = site_icon(real_icon_name, 34, fallback_svg)
                
                cards += (
                    f'<a href="/deposit/{key}" '
                    f'style="display:flex;align-items:center;gap:14px;padding:14px;'
                    f'background:var(--card);border:1px solid var(--border);'
                    f'border-right:4px solid {accent_color};border-radius:14px;'
                    f'text-decoration:none;color:var(--text);margin-bottom:10px;">'
                    f'<div style="width:56px;height:56px;display:flex;align-items:center;justify-content:center;'
                    f'background:{box_bg};border-radius:14px;flex-shrink:0;padding:6px;'
                    f'box-shadow: 0 4px 12px {box_bg}40;">'
                    f'<div style="display:flex;align-items:center;justify-content:center;width:100%;height:100%;">'
                    f'{icon_html}</div></div>'
                    f'<div style="flex:1; min-width:0;">'
                    f'<div style="font-size:14px;font-weight:800;color:var(--text);margin-bottom:2px;">{title}</div>'
                    f'<div style="font-size:11px;color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">{desc}</div>'
                    f'</div>'
                    f'<div style="color:{accent_color};flex-shrink:0;">{ico("arrow-left", 18)}</div>'
                    f'</a>'
                )
            
            body = f'''<div class="container" style="max-width:600px; padding-top:20px;">
                <div style="text-align:center; margin-bottom:24px;">
                    <div class="section-title" style="margin-bottom:8px;">شحن الرصيد</div>
                    <div style="font-size:13px; color:var(--muted);">اختر طريقة الشحن المناسبة لك</div>
                </div>
                
                <div style="background:linear-gradient(135deg, rgba(16,185,129,0.1), rgba(6,182,212,0.05)); border:1px solid rgba(16,185,129,0.3); border-radius:16px; padding:16px; margin-bottom:24px; display:flex; justify-content:space-between; align-items:center;">
                    <div>
                        <div style="font-size:12px; color:var(--muted); margin-bottom:4px;">رصيدك الحالي</div>
                        <div style="font-size:24px; font-weight:900; color:#10b981; direction:ltr;">${u["balance"]:.2f}</div>
                    </div>
                    <div style="text-align:left;">
                        <div style="font-size:11px; color:var(--muted); margin-bottom:4px;">العملة</div>
                        <div style="font-size:13px; font-weight:800; color:var(--text);">USDT</div>
                    </div>
                </div>
                
                <div style="display:flex; flex-direction:column;">
                    {cards}
                </div>
            </div>'''
            return page("deposit_menu", body=body)
        
        # ============================================================
        # الصفحات الفرعية (جيب، ون كاش، بينانس، فاوتشر) - التصميم الجميل
        # ============================================================
        else:
            back_btn = (
                f'<a href="/deposit" class="btn btn-ghost btn-sm" '
                f'style="display:inline-flex;align-items:center;gap:6px;margin-bottom:16px">'
                f'{ico("arrow-left", 14)} رجوع</a>'
            )
            
            colors_map = {
                "voucher": "#8b5cf6",
                "jeeb": "#ffffff",  # جيب أبيض
                "onecash": "#ea580c",
                "binance": "#f59e0b"
            }
            icon_names_map = {
                "voucher": "voucher",
                "jeeb": "jaib",
                "onecash": "onecash",
                "binance": "binance"
            }
            titles_map = {
                "voucher": "شحن بكود فاوتشر",
                "jeeb": "جيب",
                "onecash": "ون كاش",
                "binance": "Binance Pay"
            }
            
            method_color = colors_map.get(method, "#8b5cf6")
            method_icon_name = icon_names_map.get(method, method)
            method_title = titles_map.get(method, method)
            icon_html = site_icon(method_icon_name, 34, ico("wallet", 34))
            
            # لون الأيقونة (لو الخلفية بيضاء، نستخدم لون بنفسجي للأيقونة)
            icon_border_style = f'border:1px solid #ddd;' if method == 'jeeb' else ''
            
            header = (
                f'<div style="display:flex;align-items:center;gap:12px;margin-bottom:20px">'
                f'<div style="width:56px;height:56px;display:flex;align-items:center;justify-content:center;'
                f'background:{method_color};border-radius:14px;padding:6px;{icon_border_style}">{icon_html}</div>'
                f'<h2 style="font-size:22px;font-weight:900;margin:0">{method_title}</h2>'
                f'</div>'
            )
            
            if method == "voucher":
                support_user = get_setting("SUPPORT_USER", "@MO_5_H")
                content = f'''
                  <div class="card" style="padding:24px;">
                    
                    <div style="background:rgba(245,158,11,0.08); border:1px solid rgba(245,158,11,0.3); border-radius:14px; padding:16px; margin-bottom:20px;">
                      <div style="display:flex; gap:12px; align-items:flex-start; margin-bottom:12px;">
                        <div style="color:#f59e0b; flex-shrink:0; margin-top:2px;">{ico("info", 22)}</div>
                        <div style="font-size:13px; color:var(--text); line-height:1.7;">
                          <b style="color:#f59e0b;">ملاحظة هامة:</b><br>
                          إذا لم تكن طريقة الدفع متاحة في بلدك، أو لم تتمكن من الحصول على كود شحن، يمكنك التواصل مع فريق الدعم مباشرة لشراء كود شحن بأي طريقة دفع أخرى تناسبك.
                        </div>
                      </div>
                      <a href="/support" style="display:flex; align-items:center; justify-content:center; gap:8px; width:100%; padding:12px; background:linear-gradient(135deg, #f59e0b, #ea580c); color:#fff; border-radius:10px; font-weight:800; font-size:14px; text-decoration:none; box-shadow:0 4px 12px rgba(245,158,11,0.3);">
                        {ico("message", 18)} تواصل مع الدعم الآن
                      </a>
                    </div>

                    <p style="color:var(--muted);font-size:13px;margin-bottom:14px">أدخل كود الشحن الذي حصلت عليه، وسيضاف رصيده إلى حسابك فوراً.</p>
                    <form method="POST">
                      <input type="hidden" name="method" value="voucher">
                      <div class="field"><label>كود الشحن</label>
                        <input name="code" placeholder="MT-XXXXXXXX" required style="font-family:monospace;text-align:center;text-transform:uppercase">
                      </div>
                      <button class="form-btn">تفعيل الكود</button>
                    </form>
                  </div>'''
            
            elif method in ("jeeb", "onecash"):
                acc_key = "JEEB_ACCOUNT" if method == "jeeb" else "ONECASH_ACCOUNT"
                rate_ye = "JEEB_RATE_YE" if method == "jeeb" else "ONECASH_RATE_YE"
                rate_sa = "JEEB_RATE_SA" if method == "jeeb" else "ONECASH_RATE_SA"
                acc = get_setting(acc_key, "")
                r_ye = get_setting(rate_ye, "540")
                r_sa = get_setting(rate_sa, "3.75")
                content = f'''
                  <div class="card" style="padding:20px; margin-bottom:16px;">
                    <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:12px;">
                        <span style="font-size:14px; font-weight:700; color:var(--text);">1. رقم الحساب</span>
                        {ico("wallet", 20)}
                    </div>
                    <div style="display:flex; align-items:center; gap:10px; background:var(--bg2); padding:16px; border-radius:12px; border:1px dashed var(--border);">
                      <span style="font-family:monospace; font-size:20px; direction:ltr; flex:1; color:var(--primary2); font-weight:900; letter-spacing:1px;">{acc}</span>
                      <button onclick="copyText('{acc}', this)" class="btn btn-sm" style="padding:8px 14px; background:rgba(99,102,241,0.1); color:var(--primary2); border:1px solid rgba(99,102,241,0.3); font-weight:700; border-radius:8px;">{ico("copy", 14)} نسخ</button>
                    </div>
                  </div>

                  <div class="card" style="padding:20px; margin-bottom:16px;">
                    <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:12px;">
                        <span style="font-size:14px; font-weight:700; color:var(--text);">2. أسعار الصرف</span>
                        {ico("chart", 20)}
                    </div>
                    <div style="display:grid; grid-template-columns:1fr 1fr; gap:8px;">
                        <div style="background:rgba(16,185,129,0.05); border:1px solid rgba(16,185,129,0.2); border-radius:10px; padding:12px; text-align:center;">
                            <div style="font-size:11px; color:var(--muted); margin-bottom:4px;">اليمن</div>
                            <div style="font-size:13px; font-weight:900; color:#10b981; direction:ltr;">1$ = {r_ye}</div>
                        </div>
                        <div style="background:rgba(16,185,129,0.05); border:1px solid rgba(16,185,129,0.2); border-radius:10px; padding:12px; text-align:center;">
                            <div style="font-size:11px; color:var(--muted); margin-bottom:4px;">السعودية</div>
                            <div style="font-size:13px; font-weight:900; color:#10b981; direction:ltr;">1$ = {r_sa}</div>
                        </div>
                    </div>
                  </div>

                  <div class="card" style="padding:20px;">
                    <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:12px;">
                        <span style="font-size:14px; font-weight:700; color:var(--text);">3. المبلغ المطلوب</span>
                        {ico("dollar", 20)}
                    </div>
                    <form method="POST">
                      <input type="hidden" name="method" value="{method}">
                      <div style="margin-bottom:16px;">
                        <input name="amount" type="number" step="0.01" min="0.10" placeholder="مثال: 5.00" required style="width:100%; padding:16px; background:var(--bg2); color:var(--text); border:2px solid var(--border); border-radius:12px; font-size:18px; font-weight:700; direction:ltr; transition:border-color 0.2s;">
                      </div>
                      <button class="form-btn" style="padding:16px; font-size:16px; border-radius:12px;">{ico("send", 18)} إرسال طلب الشحن</button>
                    </form>
                  </div>'''
            
            elif method == "binance":
                pay_id = get_setting("BINANCE_PAY_ID", "")
                content = f'''
                  <div class="card" style="padding:20px; margin-bottom:16px;">
                    <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:12px;">
                        <span style="font-size:14px; font-weight:700; color:var(--text);">1. أرسل المبلغ إلى:</span>
                        <span style="display:flex; align-items:center; gap:6px; color:#f59e0b; font-weight:800; font-size:11px; background:rgba(245,158,11,0.1); padding:4px 10px; border-radius:8px;">
                          {site_icon("binance", 14, ico("dollar", 14))} Pay ID
                        </span>
                    </div>
                    <div style="display:flex; align-items:center; gap:10px; background:var(--bg2); padding:16px; border-radius:12px; border:2px dashed var(--warn);">
                      <span style="font-family:monospace; font-size:20px; direction:ltr; flex:1; color:#f59e0b; font-weight:900; letter-spacing:1px;">{pay_id}</span>
                      <button onclick="copyText('{pay_id}', this)" class="btn btn-sm" style="padding:8px 14px; background:rgba(245,158,11,0.15); color:#f59e0b; border:1px solid rgba(245,158,11,0.4); font-weight:700; border-radius:8px;">{ico("copy", 14)} نسخ</button>
                    </div>
                  </div>

                  <div class="card" style="padding:20px;">
                    <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:16px;">
                        <span style="font-size:14px; font-weight:700; color:var(--text);">2. تأكيد الدفع</span>
                        {ico("shield", 20)}
                    </div>
                    <div style="background:rgba(99,102,241,0.05); border:1px solid rgba(99,102,241,0.2); border-radius:10px; padding:12px; margin-bottom:16px; font-size:12px; color:var(--muted); line-height:1.7;">
                        بعد إتمام التحويل، انسخ <b style="color:var(--text);">Order ID</b> من تطبيق Binance، وأدخله هنا مع المبلغ الذي أرسلته.
                    </div>
                    <form method="POST" action="/deposit/binance_verify">
                      <div style="margin-bottom:14px;">
                        <label style="display:block; font-size:12px; font-weight:700; margin-bottom:6px; color:var(--muted);">المبلغ بالدولار</label>
                        <input name="amount" type="number" step="0.01" min="0.10" placeholder="5.00" required style="width:100%; padding:14px; background:var(--bg2); color:var(--text); border:1.5px solid var(--border); border-radius:10px; font-size:16px; font-weight:700; direction:ltr;">
                      </div>
                      <div style="margin-bottom:20px;">
                        <label style="display:block; font-size:12px; font-weight:700; margin-bottom:6px; color:var(--muted);">Order ID (رقم العملية)</label>
                        <input name="order_id" type="text" placeholder="123456789" required style="width:100%; padding:14px; background:var(--bg2); color:var(--text); border:1.5px solid var(--border); border-radius:10px; font-size:14px; direction:ltr; text-align:left; font-family:monospace;">
                      </div>
                      <button class="form-btn" style="padding:16px; font-size:16px; background:linear-gradient(135deg, #f59e0b, #ea580c); box-shadow:0 4px 15px rgba(245,158,11,0.3);">{ico("check", 20)} تأكيد الدفع تلقائياً</button>
                    </form>
                  </div>'''
            else:
                content = f'<div class="card">طريقة غير معروفة</div>'
            
            body = f'''<div class="container" style="max-width:600px">
              {back_btn}
              {header}
              {content}
            </div>'''
            return page("deposit_sub", body=body, method=method)



    elif name == "deposit_menu":
        body = ctx.get("body", "")
    
    elif name == "deposit_sub":
        body = ctx.get("body", "")

    elif name == "register":
        import os as _os
        # نتحقق من وجود صورة الـ Hero
        hero_url = _site_icon_url("login_hero")
        
        hero_style = f"background-image: url('{hero_url}');" if hero_url else "background: linear-gradient(135deg, #0a1428, #0f1e3d);"
        
        body = f'''
        <style>
          .register-page {{
            min-height: 100vh;
            display: flex;
            flex-direction: column;
            background: #0a1428;
            padding: 0;
            margin: 0;
          }}
          .register-hero {{
            position: relative;
            width: 100%;
            height: auto;
            min-height: 240px;
            max-height: 400px;
            {hero_style}
            background-size: cover;
            background-position: center top;
            background-repeat: no-repeat;
            border-radius: 0 0 30px 30px;
            margin: 0;
            padding: 0;
            box-shadow: none;
            background-color: #0a1428;
            border: none;
          }}
          
          .register-main {{
            flex: 1;
            padding: 0 16px 30px;
            margin-top: -10px;
            position: relative;
            z-index: 2;
          }}
          .register-card {{
            background: linear-gradient(180deg, #0f1f3d 0%, #0a1428 100%);
            border: 2px solid #1e90ff;
            border-radius: 30px;
            padding: 32px 24px 30px;
            box-shadow: 0 0 15px rgba(30, 144, 255, 0.15);
            position: relative;
            overflow: hidden;
            width: 100%;
          }}
          .register-card::before {{
            content: '';
            position: absolute;
            top: 0;
            left: 0;
            right: 0;
            height: 3px;
            background: linear-gradient(90deg, transparent, #1e90ff, transparent);
            box-shadow: 0 0 20px #1e90ff;
          }}
          .register-logo-wrap {{
            display: flex;
            justify-content: center;
            margin-bottom: 20px;
          }}
          .register-logo {{
            width: 80px;
            height: 80px;
            border-radius: 50%;
            background: linear-gradient(135deg, #1e90ff, #00d4ff);
            display: flex;
            align-items: center;
            justify-content: center;
            box-shadow: 0 0 15px rgba(30, 144, 255, 0.3);
            position: relative;
            overflow: hidden;
          }}
          .register-logo img {{
            width: 100%;
            height: 100%;
            object-fit: cover;
            border-radius: 50%;
          }}
          .register-logo svg {{
            filter: drop-shadow(0 2px 8px rgba(0,0,0,0.3));
          }}
          .register-title {{
            text-align: center;
            font-size: 24px;
            font-weight: 900;
            margin-bottom: 6px;
            color: #fff;
            letter-spacing: 1px;
          }}
          .register-sub {{
            text-align: center;
            font-size: 13px;
            color: #6b8ab8;
            margin-bottom: 24px;
            font-weight: 500;
          }}
          .register-field {{
            position: relative;
            margin-bottom: 14px;
          }}
          .register-field svg {{
            position: absolute;
            right: 18px;
            top: 50%;
            transform: translateY(-50%);
            color: #00d4ff;
            pointer-events: none;
          }}
          .register-field input {{
            width: 100%;
            padding: 16px 50px 16px 65px;
            background: rgba(10, 20, 40, 0.8);
            color: #fff;
            border: 1.5px solid rgba(30, 144, 255, 0.35);
            border-radius: 14px;
            font-size: 15px;
            font-family: inherit;
            transition: all 0.3s;
          }}
          .register-field input:focus {{
            outline: none;
            border-color: #00d4ff;
            background: rgba(10, 20, 40, 0.95);
            box-shadow: 0 0 0 2px rgba(30, 144, 255, 0.1);
          }}
          .register-field input::placeholder {{
            color: #5a7a9e;
          }}
          .password-toggle {{
            position: absolute;
            left: 16px;
            top: 50%;
            margin-top: -12px;
            background: transparent;
            border: none;
            cursor: pointer;
            color: #00d4ff;
            padding: 0;
            display: flex;
            align-items: center;
            justify-content: center;
            opacity: 0.8;
            transition: opacity 0.2s;
            z-index: 10;
            width: 24px;
            height: 24px;
            line-height: 1;
          }}
          .password-toggle:hover {{
            opacity: 1;
          }}
          .password-toggle:active {{
          }}
          .register-btn {{
            width: 100%;
            padding: 16px;
            background: linear-gradient(135deg, #1e90ff, #00d4ff);
            color: #fff;
            border: none;
            border-radius: 14px;
            font-size: 16px;
            font-weight: 900;
            cursor: pointer;
            margin-top: 16px;
            display: flex;
            align-items: center;
            justify-content: center;
            gap: 10px;
            transition: all 0.3s;
            box-shadow: 0 4px 12px rgba(30, 144, 255, 0.3);
          }}
          .register-btn:hover {{
            transform: translateY(-2px);
            box-shadow: 0 12px 32px rgba(0, 212, 255, 0.7);
          }}
          .register-footer {{
            text-align: center;
            color: #6b8ab8;
            font-size: 13px;
            margin-top: 20px;
            padding-top: 16px;
            border-top: 1px solid rgba(30, 144, 255, 0.2);
          }}
          .register-footer a {{
            color: #00d4ff;
            font-weight: 800;
            text-decoration: none;
          }}
        </style>
        
        <div class="register-page">
          <div class="register-hero"></div>
          <div class="register-main">
            <div class="register-card">
              <div class="register-logo-wrap">
                <div class="register-logo" style="background: transparent; border: none; box-shadow: none; overflow: visible; position: relative;">
                  <div style="mix-blend-mode: screen; filter: contrast(1.2) brightness(1.1); display: inline-block;">
                    {site_icon("site_logo", 150, '<svg width="44" height="44" viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="M3 9l9-7 9 7v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><polyline points="9 22 9 12 15 12 15 22"/></svg>')}
                  </div>
                  
                </div>
              </div>
              <div class="register-title">إنشاء حساب</div>
              <div class="register-sub">انضم إلى MATARI STORE</div>
              {fh}
              {f'<div style="background:rgba(239,68,68,0.1); border:1px solid rgba(239,68,68,0.3); border-radius:10px; padding:10px 14px; margin-bottom:14px; font-size:11px; color:#ef4444; font-weight:700;">{ico("warning", 14)} نظام الإحالات متوقف حالياً، لن يحصل صاحب الرابط على مكافأة عند تسجيلك.</div>' if request.args.get("ref") and get_setting("REFERRAL_ENABLED", "1") != "1" else ''}
              <form method="POST">
                <div class="register-field">
                  <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/></svg>
                  <input name="username" placeholder="اسم المستخدم" required minlength="3" autocomplete="username">
                </div>
                <div class="register-field">
                  <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="11" width="18" height="11" rx="2" ry="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/></svg>
                  <input name="password" type="password" placeholder="كلمة المرور" id="reg_pw1" required minlength="6" autocomplete="new-password">
                  <button type="button" class="password-toggle" onclick="togglePass('reg_pw1', this)">
                    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/></svg>
                  </button>
                </div>
                <div class="register-field">
                  <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/><polyline points="9 12 11 14 15 10"/></svg>
                  <input name="password2" type="password" placeholder="تأكيد كلمة المرور" id="reg_pw2" required minlength="6" autocomplete="new-password">
                  <button type="button" class="password-toggle" onclick="togglePass('reg_pw2', this)">
                    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/></svg>
                  </button>
                </div>
                <input type="hidden" name="ref" value="{request.args.get('ref', '')}">
                <div style="display:flex; align-items:center; justify-content: flex-start; margin: 8px 0 20px 0; padding: 0 4px;">
                  <label style="display: flex; align-items: center; gap: 10px; cursor: pointer; user-select: none;">
                    <div style="position: relative; width: 36px; height: 20px; background: rgba(0, 212, 255, 0.2); border-radius: 10px; border: 1px solid rgba(0, 212, 255, 0.4); transition: all 0.3s;">
                      <input type="checkbox" name="remember" value="1" style="opacity: 0; position: absolute; width: 100%; height: 100%; cursor: pointer; z-index: 2; margin: 0;" onchange="this.nextElementSibling.style.transform = this.checked ? 'translateX(-16px)' : 'translateX(0)'; this.nextElementSibling.style.background = this.checked ? '#00d4ff' : '#1e3a5f';">
                      <div style="position: absolute; top: 2px; right: 2px; width: 14px; height: 14px; background: #fff; border-radius: 50%; transition: all 0.3s; transform: translateX(0);"></div>
                    </div>
                    <span style="font-size: 13px; color: #6b8ab8; font-weight: 600;">حفظ حسابي (تسجيل دائم)</span>
                  </label>
                </div>
                <button class="register-btn" type="submit">
                  <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="M16 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="8.5" cy="7" r="4"/><line x1="20" y1="8" x2="20" y2="14"/><line x1="23" y1="11" x2="17" y2="11"/></svg>
                  إنشاء الحساب
                </button>
              </form>
              {_social_buttons_html()}
              <div class="register-footer">
                عندك حساب؟ <a href="/login">سجّل دخول</a>
              </div>
            </div>
          </div>
        </div>
        <script>
        function togglePass(id, btn) {{
          var input = document.getElementById(id);
          var svg = btn.querySelector('svg');
          if (input.type === 'password') {{
            input.type = 'text';
            svg.innerHTML = '<path d="M17.94 17.94A10.07 10.07 0 0 1 12 20c-7 0-11-8-11-8a18.45 18.45 0 0 1 5.06-5.94M9.9 4.24A9.12 9.12 0 0 1 12 4c7 0 11 8 11 8a18.5 18.5 0 0 1-2.16 3.19m-6.72-1.07a3 3 0 1 1-4.24-4.24"/><line x1="1" y1="1" x2="23" y2="23"/>';
          }} else {{
            input.type = 'password';
            svg.innerHTML = '<path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/>';
          }}
        }}
        </script>
        '''


    elif name == "login":
        import os as _os
        # نتحقق من وجود صورة الـ Hero
        hero_url = _site_icon_url("login_hero")
        
        hero_style = f"background-image: url('{hero_url}');" if hero_url else "background: linear-gradient(135deg, #0a1428, #0f1e3d);"
        
        body = f'''
        <style>
          .login-page {{
            min-height: 100vh;
            display: flex;
            flex-direction: column;
            background: #0a1428;
            padding: 0;
            margin: 0;
          }}
          .login-hero {{
            position: relative;
            width: 100%;
            height: auto;
            min-height: 240px;
            max-height: 400px;
            {hero_style}
            background-size: cover;
            background-position: center top;
            background-repeat: no-repeat;
            border-radius: 0 0 30px 30px;
            margin: 0;
            padding: 0;
            box-shadow: none;
            background-color: #0a1428;
            border: none;
          }}
          
          .login-main {{
            flex: 1;
            padding: 0 16px 30px;
            margin-top: -10px;
            position: relative;
            z-index: 2;
          }}
          .login-card {{
            background: linear-gradient(180deg, #0f1f3d 0%, #0a1428 100%);
            border: 2px solid #1e90ff;
            border-radius: 30px;
            padding: 40px 24px 30px;
            box-shadow: 0 0 15px rgba(30, 144, 255, 0.15);
            position: relative;
            overflow: hidden;
            width: 100%;
            max-width: 100%;
            transition: box-shadow 0.4s ease, transform 0.4s ease;
          }}

          .login-card::before {{
            content: '';
            position: absolute;
            top: 0;
            left: 0;
            right: 0;
            height: 3px;
            background: linear-gradient(90deg, transparent, #1e90ff, transparent);
            box-shadow: 0 0 20px #1e90ff;
          }}
          .login-logo-wrap {{
            display: flex;
            justify-content: center;
            margin-bottom: 24px;
            position: relative;
          }}
          .login-logo {{
            width: 80px;
            height: 80px;
            border-radius: 50%;
            background: linear-gradient(135deg, #1e90ff, #00d4ff);
            display: flex;
            align-items: center;
            justify-content: center;
            box-shadow: 0 0 15px rgba(30, 144, 255, 0.3);
            position: relative;
            overflow: hidden;
          }}
          .login-logo img {{
            width: 100%;
            height: 100%;
            object-fit: cover;
            border-radius: 50%;
          }}
          .login-logo svg {{
            filter: drop-shadow(0 2px 8px rgba(0,0,0,0.3));
          }}
          /* removed animation for performance */
          .login-brand-title {{
            text-align: center;
            font-size: 26px;
            font-weight: 900;
            margin-bottom: 6px;
            letter-spacing: 2px;
            color: #ffffff;
          }}
          .login-brand-title .brand-accent {{
            color: #00d4ff;
          }}
          .login-brand-sub {{
            text-align: center;
            font-size: 13px;
            color: #6b8ab8;
            margin-bottom: 30px;
            font-weight: 500;
          }}
          .login-field {{
            position: relative;
            margin-bottom: 14px;
          }}
          .login-field svg {{
            position: absolute;
            right: 18px;
            top: 50%;
            transform: translateY(-50%);
            color: #00d4ff;
            pointer-events: none;
          }}
          .login-field input {{
            width: 100%;
            padding: 16px 50px 16px 65px;
            background: rgba(10, 20, 40, 0.8);
            color: #fff;
            border: 1.5px solid rgba(30, 144, 255, 0.35);
            border-radius: 14px;
            font-size: 15px;
            font-family: inherit;
            transition: all 0.3s;
          }}
          .login-field input:focus {{
            outline: none;
            border-color: #00d4ff;
            background: rgba(10, 20, 40, 0.95);
            box-shadow: 0 0 0 2px rgba(30, 144, 255, 0.1);
          }}
          .login-field input::placeholder {{
            color: #7a9ac0;
            opacity: 1;
          }}
          .login-field .password-toggle {{
            position: absolute;
            left: 14px;
            top: 50%;
            margin-top: -15px;
            background: transparent;
            border: none;
            cursor: pointer;
            color: #00d4ff;
            padding: 6px;
            display: flex;
            align-items: center;
            justify-content: center;
            opacity: 0.8;
            transition: opacity 0.2s;
            z-index: 10;
            width: 30px;
            height: 30px;
            line-height: 1;
          }}
          .login-field .password-toggle:hover {{
            opacity: 1;
          }}
          .login-field .password-toggle:active {{
          }}
          .login-btn {{
            width: 100%;
            padding: 16px;
            background: linear-gradient(135deg, #1e90ff, #00d4ff);
            color: #fff;
            border: none;
            border-radius: 14px;
            font-size: 16px;
            font-weight: 900;
            cursor: pointer;
            margin-top: 16px;
            display: flex;
            align-items: center;
            justify-content: center;
            gap: 10px;
            transition: all 0.3s;
            box-shadow: 0 4px 12px rgba(30, 144, 255, 0.3);
            letter-spacing: 1px;
          }}
          .login-btn:hover {{
            transform: translateY(-2px);
            box-shadow: 0 12px 32px rgba(0, 212, 255, 0.7);
          }}
          .login-divider {{
            display: flex;
            align-items: center;
            gap: 12px;
            margin: 24px 0 16px;
            color: #5a7a9e;
            font-size: 11px;
            font-weight: 700;
          }}
          .login-divider::before,
          .login-divider::after {{
            content: '';
            flex: 1;
            height: 1px;
            background: linear-gradient(to right, transparent, rgba(30, 144, 255, 0.5), transparent);
          }}
          .login-register-btn {{
            width: 100%;
            padding: 14px;
            background: transparent;
            color: #00d4ff;
            border: 1.5px solid rgba(30, 144, 255, 0.5);
            border-radius: 14px;
            font-size: 14px;
            font-weight: 800;
            cursor: pointer;
            display: flex;
            align-items: center;
            justify-content: center;
            gap: 8px;
            transition: all 0.3s;
            text-decoration: none;
          }}
          .login-register-btn:hover {{
            background: rgba(30, 144, 255, 0.1);
            border-color: #00d4ff;
            box-shadow: 0 4px 16px rgba(30, 144, 255, 0.3);
          }}
          .login-brand-foot {{
            display: flex;
            align-items: center;
            justify-content: center;
            gap: 6px;
            color: #5a7a9e;
            font-size: 11px;
            font-weight: 600;
            margin-top: 24px;
            padding-top: 20px;
            border-top: 1px solid rgba(30, 144, 255, 0.2);
          }}
        </style>
        
        <div class="login-page">
          <div class="login-hero"></div>
          
          <div class="login-main">
            <div class="login-card">
              <div class="login-logo-wrap">
                <div class="login-logo" style="background: transparent; border: none; box-shadow: none; overflow: visible; position: relative;">
                  <div style="mix-blend-mode: screen; filter: contrast(1.2) brightness(1.1); display: inline-block;">
                    {site_icon("site_logo", 150, '<svg width="44" height="44" viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="M3 9l9-7 9 7v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><polyline points="9 22 9 12 15 12 15 22"/></svg>')}
                  </div>
                  
                </div>
              </div>
              
              <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:16px;">
                <a href="/" style="display:flex; align-items:center; gap:6px; color:#6b8ab8; font-size:13px; text-decoration:none;">
                  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><polyline points="15 18 9 12 15 6"/></svg>
                  الرئيسية
                </a>
                <span style="font-size:11px; color:#3a5a7e;">MATARI STORE</span>
              </div>
              <div class="login-brand-title">MATARI <span class="brand-accent">STORE</span></div>
              <div class="login-brand-sub">سجّل دخولك إلى حسابك</div>
              
              {fh}
              
              <form method="POST">
                <div class="login-field">
                  <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 4h16c1.1 0 2 .9 2 2v12c0 1.1-.9 2-2 2H4c-1.1 0-2-.9-2-2V6c0-1.1.9-2 2-2z"/><polyline points="22,6 12,13 2,6"/></svg>
                  <input name="ident" placeholder="اسم المستخدم أو الإيميل" required autofocus>
                </div>
                <div class="login-field">
                  <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="11" width="18" height="11" rx="2" ry="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/></svg>
                  <input name="password" type="password" placeholder="كلمة المرور" id="login_pw" required>
                  <button type="button" class="password-toggle" onclick="toggleLoginPass('login_pw', this)">
                    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/></svg>
                  </button>
                </div>
                <div style="display:flex; align-items:center; justify-content: flex-start; margin: 8px 0 20px 0; padding: 0 4px;">
                  <label style="display: flex; align-items: center; gap: 10px; cursor: pointer; user-select: none;">
                    <div style="position: relative; width: 36px; height: 20px; background: rgba(0, 212, 255, 0.2); border-radius: 10px; border: 1px solid rgba(0, 212, 255, 0.4); transition: all 0.3s;">
                      <input type="checkbox" name="remember" value="1" style="opacity: 0; position: absolute; width: 100%; height: 100%; cursor: pointer; z-index: 2; margin: 0;" onchange="this.nextElementSibling.style.transform = this.checked ? 'translateX(-16px)' : 'translateX(0)'; this.nextElementSibling.style.background = this.checked ? '#00d4ff' : '#1e3a5f';">
                      <div style="position: absolute; top: 2px; right: 2px; width: 14px; height: 14px; background: #fff; border-radius: 50%; transition: all 0.3s; transform: translateX(0);"></div>
                    </div>
                    <span style="font-size: 13px; color: #6b8ab8; font-weight: 600;">حفظ حسابي (تسجيل دائم)</span>
                  </label>
                </div>
                <button class="login-btn" type="submit">
                  <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><line x1="5" y1="12" x2="19" y2="12"/><polyline points="12 5 19 12 12 19"/></svg>
                  تسجيل الدخول
                </button>
              </form>
              
              {_social_buttons_html()}
              <div class="login-divider"><span style="font-size: 14px; font-weight: 800; letter-spacing: 2px; color: #6b8ab8;">أو</span></div>
              <a href="/register" class="login-register-btn">
                <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="M16 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="8.5" cy="7" r="4"/><line x1="20" y1="8" x2="20" y2="14"/><line x1="23" y1="11" x2="17" y2="11"/></svg>
                إنشاء حساب جديد
              </a>
              
              <div class="login-brand-foot">
                <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="11" width="18" height="11" rx="2" ry="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/></svg>
                MATARI STORE © 2026
              </div>
            </div>
          </div>
        </div>
        <script>
        function toggleLoginPass(id, btn) {{
          var input = document.getElementById(id);
          var svg = btn.querySelector('svg');
          if (input.type === 'password') {{
            input.type = 'text';
            svg.innerHTML = '<path d="M17.94 17.94A10.07 10.07 0 0 1 12 20c-7 0-11-8-11-8a18.45 18.45 0 0 1 5.06-5.94M9.9 4.24A9.12 9.12 0 0 1 12 4c7 0 11 8 11 8a18.5 18.5 0 0 1-2.16 3.19m-6.72-1.07a3 3 0 1 1-4.24-4.24"/><line x1="1" y1="1" x2="23" y2="23"/>';
          }} else {{
            input.type = 'password';
            svg.innerHTML = '<path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/>';
          }}
        }}
        </script>
        '''


    elif name == "sell_remove_2fa":
        phone = ctx.get("phone", "")
        body = f'''
        <div class="container" style="max-width:600px">
          <div class="section-title">فك التحقق بخطوتين</div>
          <div class="card" style="text-align:center; padding:30px;">
            <div style="width:80px; height:80px; margin:0 auto 20px; background:linear-gradient(135deg, rgba(245,158,11,0.15), rgba(239,68,68,0.15)); border-radius:50%; display:flex; align-items:center; justify-content:center; border:2px solid #f59e0b; box-shadow:0 0 25px rgba(245,158,11,0.3);">
              <svg width="40" height="40" viewBox="0 0 24 24" fill="none" stroke="#f59e0b" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="11" width="18" height="11" rx="2" ry="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/><circle cx="12" cy="16" r="1.5" fill="#f59e0b"/></svg>
            </div>
            <h2 style="font-size:22px; margin-bottom:8px; font-weight:900;">الرقم عليه حماية</h2>
            <p style="color:var(--muted); margin-bottom:20px; line-height:1.7;">الرقم <strong style="color:var(--primary2);">{phone}</strong> عليه تحقق بخطوتين.<br>أدخل كلمة السر الحالية عشان نفك الحماية ونكمل البيع.</p>
            <form method="POST">
              <div class="field"><label>كلمة السر الحالية (2FA)</label>
                <input name="password" type="password" required style="text-align:center;">
              </div>
              <button class="form-btn">فك الحماية وإكمال البيع</button>
            </form>
            <a href="/sell" class="btn btn-ghost" style="width:100%; margin-top:12px;">إلغاء</a>
          </div>
        </div>
        '''
        # (هذا الكود داخل page، لازم يكون body = بدل return page)

    elif name == "dashboard":
        nums = ctx.get("my_numbers", [])
        unread_count_dash = 0
        try:
            unread_count_dash = db().execute("SELECT COUNT(*) as c FROM numbers WHERE buyer_id=? AND seen_by_buyer=0", (u["user_id"],)).fetchone()["c"]
        except Exception:
            pass
        deps = ctx.get("my_deposits", [])
        
        try:
            pending_count = db().execute("""
                SELECT COUNT(*) c FROM pending_balance pb
                INNER JOIN numbers n ON n.id = pb.number_id
                WHERE pb.user_id = ? AND n.phone IS NOT NULL AND n.phone != ''
            """, (u["user_id"],)).fetchone()["c"]
        except Exception:
            pending_count = 0
        
        try:
            pending_count = db().execute("""
                SELECT COUNT(*) c FROM pending_balance pb
                INNER JOIN numbers n ON n.id = pb.number_id
                WHERE pb.user_id = ? AND n.phone IS NOT NULL AND n.phone != ''
            """, (u["user_id"],)).fetchone()["c"]
        except:
            pending_count = 0
        
        # حساب عدد الأرقام المعلقة للمستخدم
        try:
            pending_count = db().execute("""
                SELECT COUNT(*) c FROM pending_balance pb
                INNER JOIN numbers n ON n.id = pb.number_id
                WHERE pb.user_id = ? AND n.phone IS NOT NULL AND n.phone != ''
            """, (u["user_id"],)).fetchone()["c"]
        except:
            pending_count = 0
        nh_parts = []
        time_btn = ""
        new_badge = ""
        _prem_img = ""
        for n in nums:
            is_new = (n["seen_by_buyer"] if "seen_by_buyer" in n.keys() else 1) == 0
            platform_lower = str(n["platform"]).lower()
            if "telegram" in platform_lower or "session" in platform_lower:
                border_color = "#06b6d4"
                badge_text = site_icon("telegram", 14, ico("telegram", 14)) + " تيليجرام"
                badge_class = "telegram"
            elif "whatsapp" in platform_lower:
                border_color = "#25d366"
                badge_text = site_icon("whatsapp", 14, ico("whatsapp", 14)) + " واتساب"
                badge_class = "whatsapp"
            else:
                border_color = "var(--primary2)"
                badge_text = str(n["platform"])
                badge_class = "whatsapp"
                new_badge = ""
            if is_new:
                new_badge = '<span style="background:#ef4444;color:#fff;font-size:9px;font-weight:900;padding:3px 8px;border-radius:20px;animation:pulse 1.5s infinite;">جديد</span>'
                        # إضافة بادج "مميز" لو الرقم مميز
            is_prem = False  # الختم يظهر فقط من نظام الختوم

            new_badge = ""
            if is_new:
                new_badge = '<span style="background:#ef4444;color:#fff;font-size:9px;font-weight:900;padding:3px 8px;border-radius:20px;animation:pulse 1.5s infinite;">جديد</span>'
                
            new_badge += _stamp_badges_html(n)
            border_style = f'border-right:4px solid {border_color};' if is_new else f'border-right:4px solid {border_color};opacity:0.7;'
            import time as _time
            from datetime import datetime as _dt
            time_left_html = ""
            if n["sold_at"]:
                try:
                    sold_ts = _dt.strptime(n["sold_at"], "%Y-%m-%d %H:%M:%S").timestamp()
                    left_sec = int((sold_ts + 259200) - _time.time())
                    if left_sec > 0:
                        time_left_html = '<div class="live-timer" data-end="' + str(int(sold_ts + 259200)) + '" style="display:flex;align-items:center;justify-content:center;gap:6px;background:rgba(245,158,11,0.1);border:1px solid rgba(245,158,11,0.3);color:#f59e0b;padding:6px;border-radius:8px;font-size:11px;font-weight:800;margin-bottom:12px;"><svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/></svg> الوقت المتبقي: <span class="timer-val">جاري الحساب...</span></div>'
                    else:
                        time_left_html = '<div style="display:flex;align-items:center;justify-content:center;gap:6px;background:rgba(239,68,68,0.1);border:1px solid rgba(239,68,68,0.3);color:#ef4444;padding:6px;border-radius:8px;font-size:11px;font-weight:800;margin-bottom:12px;">انتهت الصلاحية</div>'
                except: pass

            nh_parts.append(f'''<div class="num-card" onclick="location.href='/my/number/{n['id']}'" style="{border_style}">
              <div class="num-head" style="display:flex; justify-content:space-between; align-items:center; width:100%; margin-bottom: 12px; gap: 6px; border-bottom: 1px solid rgba(255,255,255,0.05); padding-bottom: 12px;">
                <div style="display:flex; align-items:center; gap:6px; background:rgba(0,0,0,0.2); padding:4px 8px 4px 4px; border-radius:12px; border:1px solid rgba(255,255,255,0.05);">
                    <span class="badge {badge_class}" style="display:inline-flex; align-items:center; gap:4px; padding:4px 8px; font-size:11px; border-radius:8px;">{badge_text}</span>
                    {new_badge}
                </div>
                {time_btn}
              </div>
              <div class="num-country" style="margin-top:12px;">{n['country']}</div>
              <div class="num-phone">{n['phone']}</div>
              <div style="margin-top:14px;">
                <a href="/my/number/{n['id']}" onclick="event.stopPropagation();" class="btn btn-sm" style="width:100%; display:flex; align-items:center; justify-content:center; gap:6px; padding:10px; font-size:13px; font-weight:800; background:linear-gradient(135deg, rgba(99,102,241,0.15), rgba(6,182,212,0.15)); color:var(--primary2); border:1px solid rgba(99,102,241,0.4); border-radius:10px; text-decoration:none;">
                  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="M4 4h16c1.1 0 2 .9 2 2v12c0 1.1-.9 2-2 2H4c-1.1 0-2-.9-2-2V6c0-1.1.9-2 2-2z"/><polyline points="22,6 12,13 2,6"/></svg>
                  طلب كود
                </a>
              </div>
            </div>''')
        
        nh = "".join(nh_parts) or '<div class="empty">لم تشترِ بعد</div>'
        
        dh = "".join(f'''<tr><td>#{d["id"]}</td><td>{d["method"]}</td><td style="direction:ltr;text-align:left">${d["amount_usd"]:.2f}</td><td><span class="badge {d["status"]}">{d["status"]}</span></td><td>{d["created_at"]}</td></tr>''' for d in deps) or '<tr><td colspan="5" style="text-align:center;color:var(--muted)">لا شحنات</td></tr>'

        today = datetime.now().strftime("%Y-%m-%d")
        can_bonus = True
        try: can_bonus = (u["last_bonus"] != today)
        except: pass
        bonus_btn = f""
        if can_bonus:
            bonus_btn = f'<form method="POST" action="/daily-bonus" style="margin:0"><button class="btn" style="width:100%">{ico("gift", 14)} استلام المكافأة اليومية</button></form>'

        # بناء HTML للزرار "أرقامي قيد المراجعة" (خارج الـ f-string)
        # الزرار يظهر دايماً (العداد يظهر بس لو في أرقام معلقة)
        badge_html = ''
        if pending_count > 0:
            badge_html = (
                '<span style="position:absolute; top:-8px; right:-8px; background:#ef4444; color:#fff; '
                'font-size:11px; font-weight:900; min-width:22px; height:22px; border-radius:11px; '
                'display:flex; align-items:center; justify-content:center; padding:0 5px; '
                'box-shadow:0 0 12px rgba(239,68,68,0.7); border:2px solid var(--card);">' + str(pending_count) + '</span>'
            )
        
        pending_btn_html = (
            '<a href="/my/pending-sales" style="display:flex; align-items:center; justify-content:center; gap:10px; '
            'padding:16px; margin-bottom:24px; '
            'background:linear-gradient(135deg, rgba(245,158,11,0.15), rgba(239,68,68,0.15)); '
            'border:1px solid rgba(245,158,11,0.4); border-radius:14px; '
            'color:#f59e0b; font-weight:800; font-size:14px; text-decoration:none; position:relative;">'
            '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round">'
            '<circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/></svg>'
            '<span>أرقامي قيد المراجعة</span>'
            + badge_html +
            '</a>'
        )
        
        # PROFILE_CARD_V6
        _pc_bh, _pc_bimg, _pc_frame, _pc_bgc, _pc_circ = _ring_card_parts2()
        _pc_pad = _ring_card_pad()
        if _pc_pad:
            _pc_bgc = _pc_bgc + "border-radius:14px;"
        _wf, _wc = _ring_card_wrap()
        if _wf:
            _pc_frame = _wf
            _pc_pad = _wc
            _pc_bgc = _pc_bgc + "border-radius:10px 10px 0 0;z-index:2;"
        try:
            _pc_since = str(u["created_at"] or "")[:10]
        except Exception:
            _pc_since = ""
        _pc_badge = ('<span style="display:inline-flex;align-items:center;gap:4px;background:rgba(16,185,129,0.15);border:1px solid rgba(16,185,129,0.4);color:#10b981;font-size:11px;font-weight:800;padding:3px 9px;border-radius:20px"><svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/></svg>الإدارة</span>' if u["is_admin"] else "")
        _pc_since_html = ('<div style="font-size:11px;color:var(--muted);margin-top:10px;position:relative;z-index:1">عضو منذ ' + esc(_pc_since) + '</div>' if _pc_since else "")
        _profile_av = ring_or('<div style="width:90px; height:90px; margin:0 auto 14px; background:var(--bg2); border:3px solid var(--primary2); border-radius:50%; display:flex; align-items:center; justify-content:center; font-size:36px; font-weight:900; color:var(--primary2); box-shadow:0 0 25px rgba(99,102,241,0.4); overflow:hidden; position:relative; z-index:1;">'
            + (('<img src="/static/avatars/' + esc(u["avatar"]) + '" style="width:100%; height:100%; object-fit:cover;">') if u["avatar"] else esc(u["username"][0].upper() if u["username"] else "?"))
            + '</div>', u["avatar"], u["username"], 90, u["user_id"], "margin:0 auto 14px;position:relative;z-index:1;")
        body = f'''
        <div class="container">

          <!-- البروفايل PROFILE_CARD_V6 -->
          <div style="text-align:center; margin-bottom:20px; background:linear-gradient(160deg, var(--card) 0%, var(--card2) 100%); border-radius:22px; border:1px solid var(--border); position:relative; overflow:hidden; box-shadow:0 10px 30px rgba(0,0,0,0.25);{_pc_pad}">
            <div style="{_pc_bh} {_pc_bgc} position:relative; overflow:hidden;">{_pc_bimg}{_pc_circ}
            </div>
            {_pc_frame}
            <div style="padding:0 16px 20px;">
              <div style="margin-top:-58px; position:relative; z-index:2;">{_profile_av}</div>
              <div style="display:flex; align-items:center; justify-content:center; gap:8px; margin-bottom:8px; flex-wrap:wrap; position:relative; z-index:1;">
                <div style="font-size:22px; font-weight:900; letter-spacing:0.3px;">{u["username"]}</div>
                {_pc_badge}
                <a href="/profile/edit" class="btn btn-sm btn-ghost" style="padding:4px 10px; font-size:11px;">
                  {ico("edit", 12)} تعديل
                </a>
              </div>
              <div style="display:inline-flex; align-items:center; gap:8px; background:rgba(99,102,241,0.1); border:1px solid rgba(99,102,241,0.3); padding:6px 14px; border-radius:12px; position:relative; z-index:1;">
                <span style="font-size:11px; color:var(--muted); font-weight:700;">الآيدي:</span>
                <code style="font-family:monospace; font-size:14px; color:var(--primary2); font-weight:900; letter-spacing:1px; direction:ltr;">{u["custom_id"] or u["user_id"]}</code>
                <button onclick="copyText('{u["custom_id"] or u["user_id"]}', this)" class="copy-btn-inline" style="padding:4px 8px; font-size:11px;">{ico("copy", 12)}</button>
              </div>
              {_pc_since_html}
            </div>
          </div>
          
          <!-- الرصيد -->
          <div style="position:relative; text-align:center; margin-bottom:24px; padding:32px 16px 24px; background:linear-gradient(135deg, rgba(99,102,241,0.08), rgba(6,182,212,0.08)); border:1px solid rgba(99,102,241,0.2); border-radius:16px; overflow:hidden;">
            <div style="position:absolute; top:0; left:0; display:inline-flex; border-radius:0 0 12px 0; padding:6px 12px 8px 10px; align-items:center; gap:6px; background:linear-gradient(135deg, rgba(38,161,123,0.25), rgba(28,126,90,0.15)); backdrop-filter: blur(10px); -webkit-backdrop-filter: blur(10px); border:1px solid rgba(38,161,123,0.5); border-top:none; border-left:none; color:#34d399; font-size:10px; font-weight:900; letter-spacing:0.5px; box-shadow:0 2px 8px rgba(38,161,123,0.15), inset 0 1px 0 rgba(255,255,255,0.1);">
                <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><path d="M8 7h8M12 7v10M8 12h8"/></svg>
                USDT
            </div>
            <div style="display:flex; align-items:center; justify-content:center; gap:8px; font-size:14px; color:var(--muted); margin-bottom:18px; font-weight:700;">
                <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="#818cf8" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="filter: drop-shadow(0 0 4px rgba(129,140,248,0.3));">
                    <path d="M21 12V7H5a2 2 0 0 1 0-4h14v4"/><path d="M3 5v14a2 2 0 0 0 2 2h16v-5"/><path d="M18 12a2 2 0 0 0 0 4h4v-4z"/>
                </svg>
                إجمالي رصيدي
            </div>
            <div style="display:flex; align-items:center; justify-content:center; margin-bottom:28px;">
                <span style="font-family:'Tajawal', sans-serif; font-size:clamp(28px, 6.5vw, 36px); font-weight:900; background:linear-gradient(135deg, #818cf8, #06b6d4); -webkit-background-clip:text; -webkit-text-fill-color:transparent; background-clip:text; line-height:1; letter-spacing:-0.5px; direction:ltr;">
                    {u["balance"]:.2f}
                </span>
            </div>
            <div style="display:flex; gap:10px; justify-content:center;">
                <a href="/deposit" class="btn btn-sm" style="flex:1; display:flex; align-items:center; justify-content:center; gap:6px; padding:10px; font-size:12px; background:rgba(99,102,241,0.1); border:1px solid rgba(99,102,241,0.3); color:#818cf8;">
                    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><rect x="2" y="5" width="20" height="14" rx="2"/><line x1="2" y1="10" x2="22" y2="10"/></svg>
                    شحن
                </a>
                <a href="/transfer" class="btn btn-sm" style="flex:1; display:flex; align-items:center; justify-content:center; gap:6px; padding:10px; font-size:12px; background:rgba(16,185,129,0.1); border:1px solid rgba(16,185,129,0.3); color:#10b981;">
                    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><path d="M17 1l4 4-4 4"/><path d="M3 11V9a4 4 0 0 1 4-4h14"/><path d="M7 23l-4-4 4-4"/><path d="M21 13v2a4 4 0 0 1-4 4H3"/></svg>
                    تحويل
                </a>
            </div>
        </div>
          


          <!-- القائمة الرئيسية -->
          <div class="account-menu">
                        
            <a href="/vip" style="display:flex;align-items:center;justify-content:space-between;padding:16px 20px;">
              <div style="display:flex;align-items:center;gap:14px;">
                <div style="width:40px;height:40px;border-radius:12px;background:rgba(245,158,11,0.15);display:flex;align-items:center;justify-content:center;border:1px solid rgba(245,158,11,0.3);">
                  <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="#f59e0b" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2"/></svg>
                </div>
                <div>
                  <div style="font-weight:800;font-size:14px;color:var(--text);">مستويات VIP</div>
                  <div style="font-size:11px;color:var(--muted);">خصومات حصرية</div>
                </div>
              </div>
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="var(--muted)" stroke-width="2.5"><polyline points="15 18 9 12 15 6"/></svg>
            </a>
                        <a href="/referral" style="display:flex;align-items:center;justify-content:space-between;padding:16px 20px;">
              <div style="display:flex;align-items:center;gap:14px;">
                <div style="width:40px;height:40px;border-radius:12px;background:rgba(139,92,246,0.15);display:flex;align-items:center;justify-content:center;border:1px solid rgba(139,92,246,0.3);">
                  <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="#8b5cf6" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M23 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/></svg>
                </div>
                <div>
                  <div style="font-weight:800;font-size:14px;color:var(--text);">الإحالات</div>
                  <div style="font-size:11px;color:var(--muted);">اربح من دعوة أصدقائك</div>
                </div>
              </div>
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="var(--muted)" stroke-width="2.5"><polyline points="15 18 9 12 15 6"/></svg>
            </a>
                        
                        
            
                        <a href="/logout" style="display:flex;align-items:center;justify-content:space-between;padding:16px 20px;">
              <div style="display:flex;align-items:center;gap:14px;">
                <div style="width:40px;height:40px;border-radius:12px;background:rgba(239,68,68,0.15);display:flex;align-items:center;justify-content:center;border:1px solid rgba(239,68,68,0.3);">
                  <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="#ef4444" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><polyline points="16 17 21 12 16 7"/><line x1="21" y1="12" x2="9" y2="12"/></svg>
                </div>
                <div>
                  <div style="font-weight:800;font-size:14px;color:var(--danger);">تسجيل الخروج</div>
                  <div style="font-size:11px;color:var(--muted);">إنهاء الجلسة</div>
                </div>
              </div>
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="var(--danger)" stroke-width="2.5"><polyline points="15 18 9 12 15 6"/></svg>
            </a>
          </div>

          <!-- bonus removed -->



          <div style="margin-bottom:24px">{bonus_btn}</div>



          <!-- الروابط السريعة -->
          <div class="section-title">روابط سريعة</div>
          <div style="display:grid; grid-template-columns:1fr 1fr; gap:10px; margin-bottom:24px;">
            <a href="/my/numbers" style="position:relative; display:flex; flex-direction:column; align-items:center; justify-content:center; gap:6px; padding:14px 8px; background:linear-gradient(135deg, rgba(16,185,129,0.15), rgba(6,182,212,0.15)); border:1px solid rgba(16,185,129,0.3); border-radius:14px; color:#10b981; font-weight:800; font-size:12px; text-decoration:none; text-align:center;">
              <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><rect x="5" y="2" width="14" height="20" rx="2" ry="2"/><line x1="12" y1="18" x2="12.01" y2="18"/></svg>
              عرض أرقامي
              {f'<span style="position:absolute; top:8px; right:20%; background:#ef4444; color:#fff; font-size:10px; font-weight:900; min-width:18px; height:18px; border-radius:9px; display:flex; align-items:center; justify-content:center; padding:0 5px; box-shadow:0 0 10px rgba(239,68,68,0.8); animation:pulse 1.5s infinite;">{unread_count_dash}</span>' if unread_count_dash > 0 else ''}
            </a>
            <a href="/store" style="display:flex; flex-direction:column; align-items:center; justify-content:center; gap:6px; padding:14px 8px; background:linear-gradient(135deg, rgba(99,102,241,0.15), rgba(6,182,212,0.15)); border:1px solid rgba(99,102,241,0.3); border-radius:14px; color:var(--primary2); font-weight:800; font-size:12px; text-decoration:none; text-align:center;">
              <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><path d="M6 2L3 6v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2V6l-3-4z"/><line x1="3" y1="6" x2="21" y2="6"/><path d="M16 10a4 4 0 0 1-8 0"/></svg>
              تصفح المتجر
            </a>
          </div>


          

          
          

          
          {pending_btn_html}

          <!-- الإحصائيات (مميزة مع SVG) -->
          <div class="section-title" style="text-align:center;">إحصائياتي</div>
          <div style="display:grid; grid-template-columns:repeat(2, 1fr); gap:12px; margin-bottom:24px;">

            <!-- أرقامي -->
            <div style="background:linear-gradient(145deg, var(--card), var(--card2)); border:1px solid rgba(99,102,241,0.25); border-radius:16px; padding:16px 14px; text-align:center; position:relative; overflow:hidden; box-shadow:0 4px 15px rgba(99,102,241,0.1);">
              <div style="width:40px;height:40px;background:rgba(99,102,241,0.15);border-radius:12px;display:flex;align-items:center;justify-content:center;margin:0 auto 10px;">
                <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#818cf8" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><rect x="5" y="2" width="14" height="20" rx="2" ry="2"/><line x1="12" y1="18" x2="12.01" y2="18"/></svg>
              </div>
              <div style="font-size:28px; font-weight:900; color:#818cf8; line-height:1;">{len(nums)}</div>
              <div style="font-size:12px; color:var(--muted); margin-top:6px;">أرقامي</div>
            </div>

            <!-- إجمالي المشتريات -->
            <div style="background:linear-gradient(145deg, var(--card), var(--card2)); border:1px solid rgba(16,185,129,0.25); border-radius:16px; padding:16px 14px; text-align:center; position:relative; overflow:hidden; box-shadow:0 4px 15px rgba(16,185,129,0.1);">
              <div style="width:40px;height:40px;background:rgba(16,185,129,0.15);border-radius:12px;display:flex;align-items:center;justify-content:center;margin:0 auto 10px;">
                <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#10b981" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><line x1="12" y1="1" x2="12" y2="23"/><path d="M17 5H9.5a3.5 3.5 0 0 0 0 7h5a3.5 3.5 0 0 1 0 7H6"/></svg>
              </div>
              <div style="font-size:22px; font-weight:900; color:#10b981; line-height:1;">{u["total_spent"] or 0:.2f} <span style="font-size:12px; color:#26a17b;">USDT</span></div>
              <div style="font-size:12px; color:var(--muted); margin-top:6px;">إجمالي المشتريات</div>
            </div>

            <!-- أرباح الإحالات -->
            <div style="background:linear-gradient(145deg, var(--card), var(--card2)); border:1px solid rgba(139,92,246,0.25); border-radius:16px; padding:16px 14px; text-align:center; position:relative; overflow:hidden; box-shadow:0 4px 15px rgba(139,92,246,0.1);">
              <div style="width:40px;height:40px;background:rgba(139,92,246,0.15);border-radius:12px;display:flex;align-items:center;justify-content:center;margin:0 auto 10px;">
                <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#8b5cf6" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M23 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/></svg>
              </div>
              <div style="font-size:22px; font-weight:900; color:#8b5cf6; line-height:1;">{("0" if u["referral_earnings"] == 0 else "{:g}".format(round(u["referral_earnings"], 4)))} <span style="font-size:12px; color:#26a17b;">USDT</span></div>
              <div style="font-size:12px; color:var(--muted); margin-top:6px;">أرباح الإحالات</div>
            </div>

            <!-- الرصيد الحالي -->
            <div style="background:linear-gradient(145deg, var(--card), var(--card2)); border:1px solid rgba(245,158,11,0.25); border-radius:16px; padding:16px 14px; text-align:center; position:relative; overflow:hidden; box-shadow:0 4px 15px rgba(245,158,11,0.1);">
              <div style="width:40px;height:40px;background:rgba(245,158,11,0.15);border-radius:12px;display:flex;align-items:center;justify-content:center;margin:0 auto 10px;">
                <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#f59e0b" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12V7H5a2 2 0 0 1 0-4h14v4"/><path d="M3 5v14a2 2 0 0 0 2 2h16v-5"/><path d="M18 12a2 2 0 0 0 0 4h4v-4z"/></svg>
              </div>
              <div style="font-size:22px; font-weight:900; color:#f59e0b; line-height:1;">${u["balance"]:.2f}</div>
              <div style="font-size:12px; color:var(--muted); margin-top:6px;">إجمالي رصيدي</div>
            </div>

          </div>

        </div>'''


    elif name == "referral":
        cnt = ctx["referral_count"]
        ref_url = f"{request.host_url.rstrip('/')}/register?ref={u['username']}"
        reward = float(get_setting("REFERRAL_REWARD", "0.001"))
        
        # استخدام input مخفي للنسخ عشان نتجنب مشاكل الرابط
        body = f'''
        <div class="container" style="max-width:700px">
          <div class="section-title">نظام الإحالات</div>
          
          {f'<div style="background:rgba(239,68,68,0.1); border:1px solid rgba(239,68,68,0.3); border-radius:12px; padding:14px; margin-bottom:20px; display:flex; align-items:center; gap:10px; color:#ef4444; font-weight:700; font-size:13px;">{ico("warning", 20)} نظام الإحالات متوقف مؤقتاً. لن يتم إضافة مكافآت للمستخدمين الجدد حالياً.</div>' if get_setting("REFERRAL_ENABLED", "1") != "1" else ''}
          
          <div class="card" style="margin-bottom:20px; text-align:center;">
            <div style="width:60px; height:60px; margin:0 auto 16px; background:linear-gradient(135deg, rgba(99,102,241,0.15), rgba(6,182,212,0.15)); border:2px solid var(--primary2); border-radius:50%; display:flex; align-items:center; justify-content:center; color:var(--primary2);">
              {ico("users", 28)}
            </div>
            <div style="font-size:16px; font-weight:800; margin-bottom:8px;">اربح من دعوة أصدقائك</div>
            <div style="font-size:13px; color:var(--muted); margin-bottom:16px;">شارك رابط الإحالة الخاص بك، واربح <b style="color:var(--success);">${reward:.2f}</b> عند شراء أول رقم.</div>
            
            <div style="display:flex; flex-direction:column; gap:8px;">
              <input type="text" id="refUrlInput" value="{ref_url}" readonly style="width:100%; padding:14px; background:var(--bg2); color:var(--primary2); border:1px solid var(--border); border-radius:12px; font-family:monospace; font-size:13px; direction:ltr; text-align:center;">
              <button onclick="copyRefUrl()" class="btn" style="padding:14px; background:var(--gradient); color:#fff; border-radius:12px; font-weight:800; font-size:14px; display:flex; align-items:center; justify-content:center; gap:8px;">
                {ico("copy", 18)} نسخ رابط الإحالة
              </button>
            </div>
          </div>

          <div style="display:grid; grid-template-columns:repeat(2, 1fr); gap:12px; margin-bottom:20px;">
            <div class="card" style="text-align:center; padding:20px;">
              <div style="font-size:36px;font-weight:900;background:var(--gradient);-webkit-background-clip:text;-webkit-text-fill-color:transparent;background-clip:text">{cnt}</div>
              <div style="color:var(--muted);font-size:13px;margin-top:4px;">مُحالون</div>
            </div>
            <div class="card" style="text-align:center; padding:20px;">
              <div style="font-size:36px;font-weight:900;color:var(--success);direction:ltr">${u["referral_earnings"]:.2f}</div>
              <div style="color:var(--muted);font-size:13px;margin-top:4px;">مكافآت</div>
            </div>
          </div>

          <div class="card" style="background:rgba(99,102,241,0.05); border-color:rgba(99,102,241,0.2);">
            <div style="font-size:14px; font-weight:800; margin-bottom:8px; color:var(--primary2);">{ico("info", 18)} كيف يعمل النظام؟</div>
            <ol style="margin:0; padding-right:20px; font-size:13px; color:var(--muted); line-height:1.8;">
              <li>اضغط على زر "نسخ رابط الإحالة" بالأعلى.</li>
              <li>شارك الرابط مع أصدقائك على وسائل التواصل الاجتماعي.</li>
              <li>عند تسجيل أي صديق من خلال الرابط وشراءه أول رقم، ستضاف لك مكافأة <b style="color:var(--success);">${reward:.2f}</b> تلقائياً إلى رصيدك.</li>
            </ol>
          </div>
        </div>
        
        <script>
        function copyRefUrl() {{
            var input = document.getElementById('refUrlInput');
            input.select();
            input.setSelectionRange(0, 99999);
            try {{
                navigator.clipboard.writeText(input.value).then(function() {{
                    alert('تم نسخ رابط الإحالة بنجاح!');
                }}).catch(function() {{
                    document.execCommand('copy');
                    alert('تم نسخ رابط الإحالة بنجاح!');
                }});
            }} catch(e) {{
                document.execCommand('copy');
                alert('تم نسخ رابط الإحالة بنجاح!');
            }}
        }}
        </script>'''

    elif name == "transfer":
        fee = get_fee()
        body = (
            '<div class="container" style="max-width:500px; padding-top:20px;">'
            '<div style="text-align:center; margin-bottom:20px;">'
            '<div style="width:60px; height:60px; margin:0 auto 12px; background:linear-gradient(135deg, rgba(16,185,129,0.15), rgba(6,182,212,0.15)); border:2px solid #10b981; border-radius:50%; display:flex; align-items:center; justify-content:center; color:#10b981;">'
            + ico("send", 28) +
            '</div>'
            '<div class="section-title" style="margin-bottom:4px;">تحويل رصيد</div>'
            '<div style="font-size:12px; color:var(--muted);">رسوم التحويل: <b style="color:var(--warn);">' + '${:.2f}'.format(fee) + '</b> لكل عملية</div>'
            '</div>'
            '<div class="card" style="padding:20px;">'
            '<form method="POST" style="display:flex;flex-direction:column;gap:14px">'
            # آيدي المستلم
            '<div class="field">'
            '<label style="display:flex; align-items:center; gap:6px; font-size:12px; font-weight:700; margin-bottom:6px; color:var(--muted);">'
            + ico("user", 16) + ' آيدي المستلم'
            '</label>'
            '<input name="to_id" type="number" required placeholder="12345678" style="width:100%; padding:14px; background:var(--bg2); color:var(--text); border:1.5px solid var(--border); border-radius:10px; font-size:16px; text-align:center; direction:ltr;">'
            '</div>'
            # المبلغ
            '<div class="field">'
            '<label style="display:flex; align-items:center; gap:6px; font-size:12px; font-weight:700; margin-bottom:6px; color:var(--muted);">'
            + ico("dollar", 16) + ' المبلغ ($)'
            '</label>'
            '<input name="amount" type="number" step="0.01" min="' + str(fee + 0.01) + '" required placeholder="5.00" style="width:100%; padding:14px; background:var(--bg2); color:var(--text); border:1.5px solid var(--border); border-radius:10px; font-size:16px; text-align:center; direction:ltr;">'
            '</div>'
            # الرصيد
            '<div style="background:rgba(99,102,241,0.05); border:1px solid rgba(99,102,241,0.2); border-radius:10px; padding:12px; font-size:12px; color:var(--muted);">'
            '<div style="display:flex; justify-content:space-between; align-items:center;">'
            + ico("wallet", 14) + ' <span>رصيدك الحالي:</span> <b style="color:var(--text); direction:ltr;">' + '${:.2f}'.format(u["balance"]) + '</b>'
            '</div>'
            '</div>'
            # زر التحويل
            '<button type="submit" class="form-btn" style="padding:16px; font-size:16px; display:flex; align-items:center; justify-content:center; gap:8px;">'
            + ico("send", 20) + ' تحويل الآن'
            '</button>'
            '</form>'
            # الآيدي الخاص بك
            '<div style="margin-top:20px; padding-top:16px; border-top:1px solid var(--border); text-align:center;">'
            '<div style="font-size:11px; color:var(--muted); margin-bottom:8px; display:flex; align-items:center; justify-content:center; gap:6px;">'
            + ico("user", 14) + ' آيديك (شاركه ليصلك رصيد)'
            '</div>'
            '<div style="display:flex; align-items:center; justify-content:center; gap:8px; background:var(--bg2); padding:10px; border-radius:10px;">'
            '<code style="font-size:16px; color:var(--primary2); font-weight:900; direction:ltr;">' + str(u["custom_id"] or u["user_id"]) + '</code>'
            '<button onclick="copyText(\'' + str(u["custom_id"] or u["user_id"]) + '\', this)" class="copy-btn-inline" style="padding:4px 8px; font-size:11px; display:flex; align-items:center; gap:4px;">'
            + ico("copy", 14) + ' نسخ'
            '</button>'
            '</div>'
            '</div>'
            '</div>'
            '</div>'
        )
        return page("transfer", body=body)

    elif name == "admin_audit":
        logs = ctx["logs"]
        rows = ""
        for l in logs:
            rows += f'<tr><td>#{l["id"]}</td><td>{esc(l["username"] or "—")}</td><td><code>{esc(l["action"])}</code></td><td style="max-width:300px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">{esc(l["details"] or "")}</td><td style="font-size:11px">{l["created_at"]}</td></tr>'
        body = f'''
        <div class="container"><div class="section-title">سجل النشاط <span class="section-sub">({len(logs)})</span></div>
          <a href="/admin" class="btn btn-ghost btn-sm" style="margin-bottom:20px">{ico("arrow-left", 14)} رجوع</a>
          <div class="table-wrap"><table class="table"><tr><th>#</th><th>المستخدم</th><th>الإجراء</th><th>التفاصيل</th><th>التاريخ</th></tr>{rows or '<tr><td colspan="5" style="text-align:center;color:var(--muted)">لا سجلات</td></tr>'}</table></div>
        </div>'''

    elif name == "admin_home":
        s = ctx["stats"]
        pending_deposits = ctx.get("pending_deposits", 0)
        unread_messages = ctx.get("unread_messages", 0)
        pending_numbers = ctx.get("pending_numbers", 0)
        
        # دالة مساعدة لصنع زر بأيقونة
        def tile(href, label, svg_icon, color="var(--primary)", badge_count=0):
            badge_html = ""
            if badge_count > 0:
                badge_html = f'<span style="position:absolute; top:8px; left:8px; background:#3b82f6; color:#fff; font-size:10px; font-weight:900; min-width:20px; height:20px; border-radius:10px; display:flex; align-items:center; justify-content:center; padding:0 5px; box-shadow:0 0 12px rgba(59,130,246,0.7); animation:pulse 1.5s infinite; border:2px solid var(--card);">{badge_count}</span>'
            return f'''<a href="{href}" class="admin-tile" style="position:relative;">
              {badge_html}
              <div class="admin-tile-icon" style="color:{color}">{svg_icon}</div>
              <div class="admin-tile-label">{label}</div>
            </a>'''
        
        # أيقونات SVG
        svg_wallet = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12V7H5a2 2 0 0 1 0-4h14v4"/><path d="M3 5v14a2 2 0 0 0 2 2h16v-5"/><path d="M18 12a2 2 0 0 0 0 4h4v-4z"/></svg>'
        svg_users = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M23 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/></svg>'
        svg_phone = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="5" y="2" width="14" height="20" rx="2" ry="2"/><line x1="12" y1="18" x2="12.01" y2="18"/></svg>'
        svg_telegram = site_icon("telegram", 24, ico("telegram", 24))
        svg_voucher = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M15 5l-1.41 1.41L18.17 11H2v2h16.17l-4.58 4.59L15 19l7-7-7-7z"/></svg>'
        svg_ticket = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M2 9a3 3 0 0 1 0 6v2a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-2a3 3 0 0 1 0-6V7a2 2 0 0 0-2-2H4a2 2 0 0 0-2 2z"/></svg>'
        svg_stats = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="18" y1="20" x2="18" y2="10"/><line x1="12" y1="20" x2="12" y2="4"/><line x1="6" y1="20" x2="6" y2="14"/></svg>'
        svg_audit = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/></svg>'
        svg_settings = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1 0 2.83 2 2 0 0 1-2.83 0l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-2 2 2 2 0 0 1-2-2v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83 0 2 2 0 0 1 0-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1-2-2 2 2 0 0 1 2-2h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 0-2.83 2 2 0 0 1 2.83 0l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 2-2 2 2 0 0 1 2 2v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 0 2 2 0 0 1 0 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 2 2 2 2 0 0 1-2 2h-.09a1.65 1.65 0 0 0-1.51 1z"/></svg>'
        svg_csv = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>'
        
        body = f'''<div class="container">
          <div class="section-title" style="text-align:center;margin-bottom:24px;display:flex;align-items:center;justify-content:center;gap:12px;">
            <svg width="32" height="32" viewBox="0 0 24 24" fill="none" stroke="url(#adminGearGrad)" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
              <defs><linearGradient id="adminGearGrad" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#6366f1"/><stop offset="1" stop-color="#06b6d4"/></linearGradient></defs>
              <circle cx="12" cy="12" r="3"/>
              <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1 0 2.83 2 2 0 0 1-2.83 0l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-2 2 2 2 0 0 1-2-2v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83 0 2 2 0 0 1 0-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1-2-2 2 2 0 0 1 2-2h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 0-2.83 2 2 0 0 1 2.83 0l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 2-2 2 2 0 0 1 2 2v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 0 2 2 0 0 1 0 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 2 2 2 2 0 0 1-2 2h-.09a1.65 1.65 0 0 0-1.51 1z"/>
            </svg>
            لوحة الإدارة
          </div>
          
          <div style="display:grid; grid-template-columns:repeat(2, 1fr); gap:12px; margin-bottom:24px;">
            <!-- كارت المستخدمين -->
            <div style="background:linear-gradient(145deg, var(--card) 0%, var(--card2) 100%); border:1px solid rgba(129,140,248,0.3); border-radius:16px; padding:16px; position:relative; overflow:hidden; box-shadow:0 4px 15px rgba(99,102,241,0.1);">
              <div style="position:absolute; top:-10px; right:-10px; width:60px; height:60px; background:radial-gradient(circle, rgba(129,140,248,0.2), transparent 70%); border-radius:50%;"></div>
              <div style="display:flex; align-items:center; gap:10px; margin-bottom:10px; position:relative; z-index:1;">
                <div style="width:32px; height:32px; border-radius:10px; background:rgba(129,140,248,0.15); display:flex; align-items:center; justify-content:center; border:1px solid rgba(129,140,248,0.3);">
                  <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="#818cf8" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M23 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/></svg>
                </div>
                <div style="font-size:12px; font-weight:800; color:var(--muted);">المستخدمون</div>
              </div>
              <div style="font-size:26px; font-weight:900; color:#818cf8; line-height:1; position:relative; z-index:1;">{s["users"]}</div>
            </div>

            <!-- كارت الأرقام -->
            <div style="background:linear-gradient(145deg, var(--card) 0%, var(--card2) 100%); border:1px solid rgba(6,182,212,0.3); border-radius:16px; padding:16px; position:relative; overflow:hidden; box-shadow:0 4px 15px rgba(6,182,212,0.1);">
              <div style="position:absolute; top:-10px; right:-10px; width:60px; height:60px; background:radial-gradient(circle, rgba(6,182,212,0.2), transparent 70%); border-radius:50%;"></div>
              <div style="display:flex; align-items:center; gap:10px; margin-bottom:10px; position:relative; z-index:1;">
                <div style="width:32px; height:32px; border-radius:10px; background:rgba(6,182,212,0.15); display:flex; align-items:center; justify-content:center; border:1px solid rgba(6,182,212,0.3);">
                  <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="#06b6d4" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><rect x="5" y="2" width="14" height="20" rx="2" ry="2"/><line x1="12" y1="18" x2="12.01" y2="18"/></svg>
                </div>
                <div style="font-size:12px; font-weight:800; color:var(--muted);">الأرقام</div>
              </div>
              <div style="font-size:26px; font-weight:900; color:#06b6d4; line-height:1; position:relative; z-index:1;">{s["numbers"]}</div>
            </div>

            <!-- كارت المبيوعة -->
            <div style="background:linear-gradient(145deg, var(--card) 0%, var(--card2) 100%); border:1px solid rgba(16,185,129,0.3); border-radius:16px; padding:16px; position:relative; overflow:hidden; box-shadow:0 4px 15px rgba(16,185,129,0.1);">
              <div style="position:absolute; top:-10px; right:-10px; width:60px; height:60px; background:radial-gradient(circle, rgba(16,185,129,0.2), transparent 70%); border-radius:50%;"></div>
              <div style="display:flex; align-items:center; gap:10px; margin-bottom:10px; position:relative; z-index:1;">
                <div style="width:32px; height:32px; border-radius:10px; background:rgba(16,185,129,0.15); display:flex; align-items:center; justify-content:center; border:1px solid rgba(16,185,129,0.3);">
                  <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="#10b981" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="M22 11.08V12a10 10 0 1 1-5.93-9.14"/><polyline points="22 4 12 14.01 9 11.01"/></svg>
                </div>
                <div style="font-size:12px; font-weight:800; color:var(--muted);">مبيوعة</div>
              </div>
              <div style="font-size:26px; font-weight:900; color:#10b981; line-height:1; position:relative; z-index:1;">{s["sold"]}</div>
            </div>

            <!-- كارت المعلقة -->
            <div style="background:linear-gradient(145deg, var(--card) 0%, var(--card2) 100%); border:1px solid rgba(245,158,11,0.3); border-radius:16px; padding:16px; position:relative; overflow:hidden; box-shadow:0 4px 15px rgba(245,158,11,0.1);">
              <div style="position:absolute; top:-10px; right:-10px; width:60px; height:60px; background:radial-gradient(circle, rgba(245,158,11,0.2), transparent 70%); border-radius:50%;"></div>
              <div style="display:flex; align-items:center; gap:10px; margin-bottom:10px; position:relative; z-index:1;">
                <div style="width:32px; height:32px; border-radius:10px; background:rgba(245,158,11,0.15); display:flex; align-items:center; justify-content:center; border:1px solid rgba(245,158,11,0.3);">
                  <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="#f59e0b" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/></svg>
                </div>
                <div style="font-size:12px; font-weight:800; color:var(--muted);">معلقة</div>
              </div>
              <div style="font-size:26px; font-weight:900; color:#f59e0b; line-height:1; position:relative; z-index:1;">{s["pending"]}</div>
            </div>
          </div>
          
          <div class="admin-grid">
            {tile("/admin/code-monitor", "مراقبة الأكواد", '<svg viewBox="0 0 24 24" fill="none" stroke="#ef4444" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/></svg>', "var(--danger)")}
            {tile("/admin/deposits", "الشحنات", '<svg viewBox="0 0 24 24" fill="none" stroke="#f59e0b" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="1" y="4" width="22" height="16" rx="2" ry="2"/><line x1="1" y1="10" x2="23" y2="10"/></svg>', "var(--warn)", pending_deposits)}
            {tile("/admin/users", "المستخدمون", '<svg viewBox="0 0 24 24" fill="none" stroke="#818cf8" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M23 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/></svg>', "var(--primary2)")}
            {tile("/admin/numbers", "الأرقام", '<svg viewBox="0 0 24 24" fill="none" stroke="#10b981" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="5" y="2" width="14" height="20" rx="2" ry="2"/><line x1="12" y1="18" x2="12.01" y2="18"/></svg>', "var(--success)")}
            {tile("/admin/tg", "تيليجرام", site_icon("telegram", 24, ico("telegram", 24)), "var(--primary2)")}
            {tile("/admin/vouchers", "أكواد الشحن", '<svg viewBox="0 0 24 24" fill="none" stroke="#10b981" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 12 20 22 4 22 4 12"/><rect x="2" y="7" width="20" height="5"/><line x1="12" y1="22" x2="12" y2="7"/><path d="M12 7H7.5a2.5 2.5 0 0 1 0-5C11 2 12 7 12 7z"/><path d="M12 7h4.5a2.5 2.5 0 0 0 0-5C13 2 12 7 12 7z"/></svg>', "var(--success)")}
            {tile("/admin/coupons", "الكوبونات", '<svg viewBox="0 0 24 24" fill="none" stroke="#f59e0b" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M2 9a3 3 0 0 1 0 6v2a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-2a3 3 0 0 1 0-6V7a2 2 0 0 0-2-2H4a2 2 0 0 0-2 2z"/></svg>', "var(--warn)")}
            {tile("/admin/tickets", "التذاكر", '<svg viewBox="0 0 24 24" fill="none" stroke="#ef4444" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 11.5a8.38 8.38 0 0 1-.9 3.8 8.5 8.5 0 0 1-7.6 4.7 8.38 8.38 0 0 1-3.8-.9L3 21l1.9-5.7a8.38 8.38 0 0 1-.9-3.8 8.5 8.5 0 0 1 4.7-7.6 8.38 8.38 0 0 1 3.8-.9h.5a8.48 8.48 0 0 1 8 8v.5z"/></svg>', "var(--danger)", unread_messages)}
            {tile("/admin/stats", "الإحصائيات", '<svg viewBox="0 0 24 24" fill="none" stroke="#818cf8" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="18" y1="20" x2="18" y2="10"/><line x1="12" y1="20" x2="12" y2="4"/><line x1="6" y1="20" x2="6" y2="14"/></svg>', "var(--primary2)")}
            {tile("/admin/audit", "سجل النشاط", '<svg viewBox="0 0 24 24" fill="none" stroke="#8888aa" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/></svg>', "var(--muted)")}
            {tile("/admin/backup/auto_download", "نسخة احتياطية", '<svg viewBox="0 0 24 24" fill="none" stroke="#10b981" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>', "var(--success)")}
            {tile("/admin/backup/restore", "استعادة نسخة", '<svg viewBox="0 0 24 24" fill="none" stroke="#ef4444" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="17 8 12 3 7 8"/><line x1="12" y1="3" x2="12" y2="15"/></svg>', "var(--danger)")}
            {tile("/admin/notifications", "الإشعارات", '<svg viewBox="0 0 24 24" fill="none" stroke="#f59e0b" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M18 8A6 6 0 0 0 6 8c0 7-3 9-3 9h18s-3-2-3-9"/><path d="M13.73 21a2 2 0 0 1-3.46 0"/></svg>', "var(--warn)")}
            {tile("/admin/settings", "الإعدادات", '<svg viewBox="0 0 24 24" fill="none" stroke="#818cf8" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1 0 2.83 2 2 0 0 1-2.83 0l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-2 2 2 2 0 0 1-2-2v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83 0 2 2 0 0 1 0-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1-2-2 2 2 0 0 1 2-2h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 0-2.83 2 2 0 0 1 2.83 0l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 2-2 2 2 0 0 1 2 2v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 0 2 2 0 0 1 0 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 2 2 2 2 0 0 1-2 2h-.09a1.65 1.65 0 0 0-1.51 1z"/></svg>', "var(--primary2)")}
                        
            {tile("/admin/icons", "الأيقونات", '<svg viewBox="0 0 24 24" fill="none" stroke="#10b981" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="17 8 12 3 7 8"/><line x1="12" y1="3" x2="12" y2="15"/></svg>', "var(--success)")}
            {tile("/admin/designer", "استوديو التصميم", '<svg viewBox="0 0 24 24" fill="none" stroke="#a855f7" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><circle cx="8" cy="10" r="1.2"/><circle cx="12" cy="7.5" r="1.2"/><circle cx="16" cy="10" r="1.2"/><path d="M12 21a2 2 0 0 1 0-4h2a2 2 0 0 0 0-4"/></svg>')}
            {tile("/admin/buy-prices", "أسعار الشراء", '<svg viewBox="0 0 24 24" fill="none" stroke="#10b981" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="12" y1="1" x2="12" y2="23"/><path d="M17 5H9.5a3.5 3.5 0 0 0 0 7h5a3.5 3.5 0 0 1 0 7H6"/></svg>', "var(--success)")}
            {tile("/admin/pending_sellers", "أرقام المستخدمين", '<svg viewBox="0 0 24 24" fill="none" stroke="#f59e0b" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M23 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/></svg>', "var(--warn)", pending_numbers)}
            {tile("/admin/sold", "الأرقام المباعة", '<svg viewBox="0 0 24 24" fill="none" stroke="#818cf8" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M22 11.08V12a10 10 0 1 1-5.93-9.14"/><polyline points="22 4 12 14.01 9 11.01"/></svg>', "var(--primary2)")}
            {tile("/admin/database", "إدارة قاعدة البيانات", '<svg viewBox="0 0 24 24" fill="none" stroke="#818cf8" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><ellipse cx="12" cy="5" rx="9" ry="3"/><path d="M21 12c0 1.66-4 3-9 3s-9-1.34-9-3"/><path d="M3 5v14c0 1.66 4 3 9 3s9-1.34 9-3V5"/></svg>', "var(--primary)")}
            {tile("/admin/errors", "الأخطاء والإصلاح الذكي", ico("shield", 24), "var(--danger)")}
            {tile("/admin/sell-control", "قسم بيع الأرقام", ico("settings", 24), "var(--primary2)")}
            {tile("/admin/welcome-sound", "صوت الترحيب", ico("settings", 24), "var(--primary)")}
            {tile("/admin/bulk-delete", "الحذف الجماعي", ico("trash", 24), "var(--danger)")}
            {tile("/admin/stamps", "الختوم", ico("star", 24), "var(--warn)")}
            {tile("/admin/faq", "الرد التلقائي", ico("message", 24), "var(--success)")}
            {tile("/admin/user-chat", "إدارة الدردشة", ico("users", 24), "var(--primary)")}
            {tile("/admin/bottom-nav", "القائمة السفلية", ico("list", 24), "var(--primary2)")}
            {tile("/admin/rings", "إطارات البروفايل", ico("star", 24), "var(--warn)")}
          </div>
        </div>'''
        body += _BACKUP_PROGRESS_BLOCK

    elif name == "admin_deposits":
        deps = ctx["deposits"]
        cards_html = ""
        for d in deps:
            if d["status"] == "approved":
                st_color = "var(--success)"
                st_bg = "rgba(16,185,129,0.15)"
                st_txt = "مقبول"
            elif d["status"] == "rejected":
                st_color = "var(--danger)"
                st_bg = "rgba(239,68,68,0.15)"
                st_txt = "مرفوض"
            else:
                st_color = "var(--warn)"
                st_bg = "rgba(245,158,11,0.15)"
                st_txt = "معلق"

            actions = ""
            if d["status"] == "pending":
                actions = f'''
                <div style="display:flex;gap:8px;margin-top:14px;">
                    <form method="POST" action="/admin/deposit/{d["id"]}/approve" style="flex:1;margin:0">
                        <button class="btn" style="background:var(--success);width:100%;padding:10px;border-radius:10px;font-weight:800;color:#fff;display:flex;align-items:center;justify-content:center;gap:6px;">
                            {ico("check", 16)} قبول
                        </button>
                    </form>
                    <form method="POST" action="/admin/deposit/{d["id"]}/reject" style="flex:1;margin:0">
                        <button class="btn" style="background:var(--danger);width:100%;padding:10px;border-radius:10px;font-weight:800;color:#fff;display:flex;align-items:center;justify-content:center;gap:6px;">
                            {ico("x", 16)} رفض
                        </button>
                    </form>
                </div>'''

            cards_html += f'''
            <div style="background:linear-gradient(145deg, var(--card) 0%, var(--card2) 100%); border:1px solid var(--border); border-right:4px solid {st_color}; border-radius:16px; padding:16px; margin-bottom:12px; box-shadow:0 4px 12px rgba(0,0,0,0.2);">
                <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:12px;">
                    <div style="font-weight:900;font-size:15px;color:var(--text);display:flex;align-items:center;gap:8px;">
                        {ico("user", 16)} {esc(d["username"])}
                    </div>
                    <div style="background:{st_bg}; color:{st_color}; border:1px solid {st_color}; padding:4px 12px; border-radius:20px; font-size:11px; font-weight:900;">
                        {st_txt}
                    </div>
                </div>
                <div style="background:var(--bg2); border:1px solid var(--border); border-radius:12px; padding:12px; display:flex; justify-content:space-between; align-items:center; margin-bottom:12px;">
                    <div style="font-size:12px; color:var(--muted);">المبلغ المطلوب</div>
                    <div style="font-size:22px; font-weight:900; color:var(--primary2); direction:ltr;">${d["amount_usd"]:.2f}</div>
                </div>
                <div style="display:flex; flex-direction:column; gap:6px; font-size:12px; color:var(--muted); background:rgba(0,0,0,0.1); padding:10px; border-radius:10px;">
                    <div style="display:flex;justify-content:space-between;"><span>الطريقة:</span><span style="font-weight:700;color:var(--text);">{esc(d["method"])}</span></div>
                    <div style="display:flex;justify-content:space-between;"><span>رقم العملية:</span><span style="font-family:monospace;color:var(--text);direction:ltr;">{esc(d["trans_id"]) if d["trans_id"] else "—"}</span></div>
                    <div style="display:flex;justify-content:space-between;"><span>التاريخ:</span><span style="color:var(--text);">{d["created_at"][:16]}</span></div>
                </div>
                <div style="display:flex; gap:8px; margin-top:14px;">
                    <div style="flex:1;">{actions}</div>
                    <form method="POST" action="/admin/deposit/{d["id"]}/delete" style="margin:0;" onsubmit="return confirm('حذف هذه الشحنة نهائياً؟');">
                        <button class="btn" style="background:rgba(239,68,68,0.15); border:1px solid rgba(239,68,68,0.3); color:var(--danger); height:100%; padding:10px; border-radius:10px; display:flex; align-items:center; justify-content:center;">
                            {ico("trash", 16)}
                        </button>
                    </form>
                </div>
            </div>'''

        if not cards_html:
            cards_html = '<div class="empty">لا شحنات حالياً</div>'

        body = f'''
        <div class="container" style="max-width:700px">
            <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:20px; flex-wrap:wrap; gap:10px;">
                <div class="section-title" style="margin:0;">الشحنات <span class="section-sub">({len(deps)})</span></div>
                <div style="display:flex; gap:8px;">
                    <form method="POST" action="/admin/deposits/clear" style="margin:0;" onsubmit="return confirm('هل أنت متأكد من مسح كل الشحنات (المقبولة والمرفوضة)؟ المعلقة مش هتتمسح.');">
                        <button class="btn btn-sm" style="background:var(--danger); color:#fff; display:flex; align-items:center; gap:6px; padding:8px 12px;">
                            {ico("trash", 14)} مسح القديمة
                        </button>
                    </form>
                    <a href="/admin" class="btn btn-ghost btn-sm">{ico("arrow-left", 14)} رجوع</a>
                </div>
            </div>
            {cards_html}
        </div>'''

    elif name == "admin_settings":
        s = ctx["s"]
        
        parts = []
        parts.append('<div class="container" style="max-width:800px;">')
        parts.append('<div class="section-title">إعدادات النظام المتقدمة</div>')
        parts.append('<a href="/admin" class="btn btn-ghost btn-sm" style="margin-bottom:20px">رجوع للوحة التحكم</a>')
        parts.append('<form method="POST">')
        
        # دالة مساعدة لإنشاء الحقول
        def make_field(key, label, desc, is_secret=False, dir_ltr=True):
            real_val = s.get(key, "")
            display_val = "••••••••" if (is_secret and real_val) else real_val
            dir_style = "direction:ltr; text-align:left;" if dir_ltr else ""
                        # لو الحقل سري، نضيف زر العين
            eye_btn = ""
            if is_secret and real_val:
                eye_btn = (
                    '<button type="button" onclick="toggleEye(this)" data-real="' + esc(real_val) + '" '
                    'style="position:absolute; left:10px; top:50%; transform:translateY(-50%); '
                    'background:transparent; border:none; cursor:pointer; color:var(--muted); padding:4px;">'
                    '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
                    '<path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/>'
                    '<circle cx="12" cy="12" r="3"/>'
                    '</svg>'
                    '</button>'
                )

            return (
                '<div style="margin-bottom:16px; background:var(--bg2); padding:14px; border-radius:12px; border:1px solid var(--border);">'
                '<div style="display:flex; justify-content:space-between; align-items:flex-start; margin-bottom:8px;">'
                '<div>'
                '<div style="font-size:14px; font-weight:800; color:var(--text); margin-bottom:2px;">' + label + '</div>'
                '<div style="font-size:11px; color:var(--muted);">' + desc + '</div>'
                '</div>'
                '<span style="font-size:10px; font-family:monospace; color:var(--primary2); background:rgba(99,102,241,0.1); padding:2px 6px; border-radius:4px;">' + key + '</span>'
                '</div>'
                '<div style="position:relative;">'
                '<input name="' + key + '" type="' + ("password" if is_secret else "text") + '" value="' + esc(display_val) + '" '
                'style="width:100%; padding:10px' + (' 36px' if is_secret else '') + '; background:var(--card); color:var(--text); '
                'border:1px solid var(--border); border-radius:8px; font-family:monospace; ' + dir_style + '">'
                + eye_btn +
                '</div>'
                '</div>'
            )

        # قسم البريد
        parts.append('<div class="card" style="margin-bottom:20px;">')
        parts.append('<div style="font-size:18px; font-weight:900; color:var(--primary2); margin-bottom:16px; display:flex; align-items:center; gap:8px;">' + ico("message", 22) + ' إعدادات البريد الإلكتروني</div>')
        parts.append(make_field("EMAIL_ADDRESS", "البريد الإلكتروني (Gmail)", "الإيميل الذي تستقبل عليه أكواد الواتساب."))
        parts.append(make_field("EMAIL_PASSWORD", "كلمة مرور التطبيق (App Password)", "ليس كلمة مرور جوجل العادية.", is_secret=True))
        parts.append(make_field("IMAP_HOST", "خادم IMAP", "افتراضياً: imap.gmail.com"))
        parts.append('<button type="button" onclick="testConnection(\'/admin/test_email\', this, \'emailResult\')" class="btn" style="background:var(--success); color:#fff; margin-top:8px;">' + ico("check-circle", 16) + ' فحص اتصال الإيميل</button>')
        parts.append('<div id="emailResult" style="margin-top:10px; font-size:13px; font-weight:bold;"></div>')
        parts.append('</div>')

        # قسم الدفع
        parts.append('<div class="card" style="margin-bottom:20px;">')
        parts.append('<div style="font-size:18px; font-weight:900; color:var(--primary2); margin-bottom:16px; display:flex; align-items:center; gap:8px;">' + ico("credit-card", 22) + ' إعدادات الدفع (Binance)</div>')
        parts.append(make_field("BINANCE_API_KEY", "Binance API Key", "مفتاح API الخاص بحساب Binance."))
        parts.append(make_field("BINANCE_API_SECRET", "Binance API Secret", "المفتاح السري لـ Binance.", is_secret=True))
        parts.append(make_field("BINANCE_PAY_ID", "Binance Pay ID", "رقم الـ Pay ID الخاص بك."))
        parts.append('<button type="button" onclick="testConnection(\'/admin/test_binance\', this, \'binanceResult\')" class="btn" style="background:var(--success); color:#fff; margin-top:8px;">' + ico("check-circle", 16) + ' فحص اتصال Binance</button>')
        parts.append('<div id="binanceResult" style="margin-top:10px; font-size:13px; font-weight:bold;"></div>')
        parts.append('</div>')

        # قسم الدفع اليدوي
        parts.append('<div class="card" style="margin-bottom:20px;">')
        parts.append('<div style="font-size:18px; font-weight:900; color:var(--primary2); margin-bottom:16px; display:flex; align-items:center; gap:8px;">' + ico("wallet", 22) + ' إعدادات الدفع اليدوي (جيب / ون كاش)</div>')
        parts.append(make_field("JEEB_ACCOUNT", "رقم حساب جيب", "رقم الحساب الذي يستلم عليه التحويلات."))
        parts.append(make_field("ONECASH_ACCOUNT", "رقم حساب ون كاش", "رقم الحساب الذي يستلم عليه التحويلات."))
        parts.append(make_field("JEEB_RATE_YE", "سعر صرف جيب (اليمن)", "كم ريال يمني يعادل 1 دولار."))
        parts.append(make_field("JEEB_RATE_SA", "سعر صرف جيب (السعودية)", "كم ريال سعودي يعادل 1 دولار."))
        parts.append(make_field("ONECASH_RATE_YE", "سعر صرف ون كاش (اليمن)", "كم ريال يمني يعادل 1 دولار."))
        parts.append(make_field("ONECASH_RATE_SA", "سعر صرف ون كاش (السعودية)", "كم ريال سعودي يعادل 1 دولار."))
        parts.append('</div>')

        # قسم تيليجرام
        parts.append('<div class="card" style="margin-bottom:20px;">')
        parts.append('<div style="font-size:18px; font-weight:900; color:var(--primary2); margin-bottom:16px; display:flex; align-items:center; gap:8px;">' + ico("telegram", 22) + ' إعدادات تيليجرام</div>')
        parts.append(make_field("TG_API_ID", "Telegram API ID", "معرف التطبيق من my.telegram.org"))
        parts.append(make_field("TG_API_HASH", "Telegram API Hash", "الهاش السري من my.telegram.org", is_secret=True))
        parts.append('</div>')

        # قسم الدخول السريع (Google / تلغرام)
        parts.append('<div class="card" style="margin-bottom:20px;">')
        parts.append('<div style="font-size:18px; font-weight:900; color:var(--primary2); margin-bottom:16px; display:flex; align-items:center; gap:8px;">' + ico("shield", 20) + 'الدخول السريع (Google / تلغرام)</div>')
        parts.append(make_field("SITE_URL", "رابط الموقع العام", "مثال: https://example.com (بدون / في النهاية). لازم https للتشغيل الفعلي."))
        parts.append(make_field("GOOGLE_CLIENT_ID", "Google Client ID", "من Google Cloud Console > Credentials."))
        parts.append(make_field("GOOGLE_CLIENT_SECRET", "Google Client Secret", "السر الخاص بالـ OAuth Client.", is_secret=True))
        parts.append('<div style="font-size:12px; color:var(--muted); margin:-6px 0 14px 0; direction:ltr; text-align:left; word-break:break-all;">Redirect URI: ' + esc((s.get("SITE_URL", "") or "https://YOUR-DOMAIN").rstrip("/")) + '/auth/google/callback</div>')
        parts.append(make_field("TG_LOGIN_BOT_USERNAME", "يوزر بوت تسجيل الدخول", "بدون @، من BotFather. لازم تضبط الدومين بـ /setdomain."))
        parts.append(make_field("TG_LOGIN_BOT_TOKEN", "توكن بوت تسجيل الدخول", "من BotFather. يفضّل بوت مخصص للدخول فقط.", is_secret=True))
        parts.append('<div style="font-size:12px; color:var(--muted);">الأزرار تظهر في صفحتي الدخول والتسجيل بعد الحفظ. متغيرات البيئة (إن وُجدت) لها الأولوية. <a href="/admin/social-check" style="color:#6cb6ff;">فحص الإعداد</a></div>')
        parts.append('</div>')

        # قسم عام
        parts.append('<div class="card" style="margin-bottom:20px;">')
        parts.append('<div style="font-size:18px; font-weight:900; color:var(--primary2); margin-bottom:16px; display:flex; align-items:center; gap:8px;">' + ico("settings", 22) + ' الإعدادات العامة</div>')
        parts.append(make_field("SITE_NAME", "اسم الموقع", "الاسم الذي يظهر في الأعلى."))
        parts.append(make_field("SUPPORT_USER", "يوزر الدعم الفني", "مثال: @MO_5_H"))
        parts.append(make_field("MIN_DEPOSIT_USD", "الحد الأدنى للإيداع", "بالدولار، مثال: 0.10"))
        # حقل مكافأة الإحالة
        parts.append(make_field("REFERRAL_REWARD", "مكافأة الإحالة", "بالدولار، مثال: 0.001"))
        
        # زر تبديل تفعيل/إيقاف نظام الإحالات (Checkbox عادي)
        ref_enabled = s.get("REFERRAL_ENABLED", "1") == "1"
        toggle_html = f'''
        <div style="margin-bottom:16px; background:var(--bg2); padding:14px; border-radius:12px; border:1px solid var(--border);">
            <label style="display:flex; align-items:center; gap:12px; cursor:pointer;">
                <input type="checkbox" name="REFERRAL_ENABLED" value="1" {'checked' if ref_enabled else ''} style="width:20px; height:20px; accent-color:#10b981; cursor:pointer;">
                <div>
                    <div style="font-size:14px; font-weight:800; color:var(--text); margin-bottom:2px;">تفعيل نظام الإحالات</div>
                    <div style="font-size:11px; color:var(--muted);">عند الإيقاف، لن تُضاف مكافآت للمستخدمين الجدد</div>
                </div>
            </label>
        </div>
        '''
        parts.append(toggle_html)
        
        # زر تبديل تفعيل/إيقاف المكافأة اليومية
        bonus_enabled = s.get("DAILY_BONUS_ENABLED", "1") == "1"
        bonus_toggle_html = f'''
        <div style="margin-bottom:16px; background:var(--bg2); padding:14px; border-radius:12px; border:1px solid var(--border);">
            <label style="display:flex; align-items:center; gap:12px; cursor:pointer;">
                <input type="checkbox" name="DAILY_BONUS_ENABLED" value="1" {'checked' if bonus_enabled else ''} style="width:20px; height:20px; accent-color:#f59e0b; cursor:pointer;">
                <div>
                    <div style="font-size:14px; font-weight:800; color:var(--text); margin-bottom:2px;">تفعيل المكافأة اليومية</div>
                    <div style="font-size:11px; color:var(--muted);">عند الإيقاف، لن يستطيع المستخدمون الحصول على المكافأة</div>
                </div>
            </label>
        </div>
        '''
        parts.append(bonus_toggle_html)
        parts.append(make_field("DAILY_BONUS", "المكافأة اليومية", "بالدولار."))
        parts.append(make_field("TRANSFER_FEE", "رسوم التحويل", "بالدولار."))
        parts.append('</div>')

        parts.append('<button type="submit" class="form-btn" style="padding:16px; font-size:16px;">' + ico("check", 20) + ' حفظ جميع الإعدادات</button>')
        parts.append('</form>')
        parts.append('</div>')
        
        # كود JavaScript للفحص
        parts.append('<script>')
        parts.append('function testConnection(url, btn, resultId) {')
        parts.append('  var originalHtml = btn.innerHTML;')
        parts.append('  btn.innerHTML = "جاري الفحص...";')
        parts.append('  btn.disabled = true;')
        parts.append('  var res = document.getElementById(resultId);')
        parts.append('  res.innerHTML = "جاري فحص الاتصال...";')
        parts.append('  fetch(url).then(function(r){ return r.json(); }).then(function(d){')
        parts.append('    btn.innerHTML = originalHtml;')
        parts.append('    btn.disabled = false;')
        parts.append('    if(d.ok) { res.innerHTML = "<span style=\"color:var(--success)\">✓ " + d.msg + "</span>"; }')
        parts.append('    else { res.innerHTML = "<span style=\"color:var(--danger)\">✗ " + d.error + "</span>"; }')
        parts.append('  }).catch(function(e){')
        parts.append('    btn.innerHTML = originalHtml;')
        parts.append('    btn.disabled = false;')
        parts.append('    res.innerHTML = "<span style=\"color:var(--danger)\">خطأ في الاتصال</span>";')
        parts.append('  });')
        parts.append('}')
        parts.append('</script>')
        
        # إضافة كود JavaScript للفحص مباشرة في الـ body
        parts.append("""
<script>
function testConnection(url, btn, resultId) {{
    var originalHtml = btn.innerHTML;
    btn.innerHTML = "جاري الفحص...";
    btn.disabled = true;
    var res = document.getElementById(resultId);
    if (res) res.innerHTML = "جاري فحص الاتصال...";
    fetch(url)
        .then(function(r){{ return r.json(); }})
        .then(function(d){{
            btn.innerHTML = originalHtml;
            btn.disabled = false;
            if (res) {{
                if (d.ok) {{
                    res.innerHTML = "<span style='color:var(--success);font-weight:bold'>✓ " + d.msg + "</span>";
                }} else {{
                    res.innerHTML = "<span style='color:var(--danger);font-weight:bold'>✗ " + d.error + "</span>";
                }}
            }}
        }})
        .catch(function(e){{
            btn.innerHTML = originalHtml;
            btn.disabled = false;
            if (res) res.innerHTML = "<span style='color:var(--danger)'>خطأ في الاتصال: " + e.message + "</span>";
        }});
}}
</script>
""")
        parts.append('''
        <script>
        function toggleEye(btn) {{
            var input = btn.previousElementSibling;
            if (!input) return;
            var realVal = btn.getAttribute('data-real');
            if (input.type === 'password') {{
                input.type = 'text';
                input.value = realVal;
                btn.innerHTML = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="var(--danger)" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M17.94 17.94A10.07 10.07 0 0 1 12 20c-7 0-11-8-11-8a18.45 18.45 0 0 1 5.06-5.94M9.9 4.24A9.12 9.12 0 0 1 12 4c7 0 11 8 11 8a18.5 18.5 0 0 1-2.16 3.19m-6.72-1.07a3 3 0 1 1-4.24-4.24"/><line x1="1" y1="1" x2="23" y2="23"/></svg>';
            }} else {{
                input.type = 'password';
                input.value = '••••••••';
                btn.innerHTML = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/></svg>';
            }}
        }}
        </script>
        ''')
        body = "".join(parts)


    elif name == "admin_settings":
        s = ctx["s"]
        fields = ""
        for k in DEFAULT_SETTINGS.keys():
            v = str(s.get(k, ""))
            fields += '<div class="field"><label>' + k + '</label><input name="' + k + '" value="' + v + '"></div>'
        body = (
            '<div class="container" style="max-width:800px">'
            '<div class="section-title">الإعدادات</div>'
            '<a href="/admin" class="btn btn-ghost btn-sm" style="margin-bottom:20px">رجوع</a>'
            '<p style="color:var(--muted);margin-bottom:20px;font-size:14px">كل القيم تُحفظ فوراً.</p>'
            '<form method="POST" class="card">' + fields + '<button class="form-btn" style="margin-top:16px">حفظ الكل</button></form>'
            '</div>'
        )

    elif name == "admin_users":
        us = ctx["users"]
        cards_html = ""
        for x in us:
            cap_status = ico("check", 14) if (x["captcha_passed"] if "captcha_passed" in x.keys() else 0) else ico("clock", 14)
            is_adm = "<span style='background:var(--warn);color:#000;padding:2px 8px;border-radius:6px;font-size:10px;font-weight:900'>أدمن</span>" if x["is_admin"] else ""
            is_banned = x["is_banned"]
            status_badge = "<span style='background:rgba(239,68,68,0.15);color:var(--danger);padding:4px 10px;border-radius:8px;font-size:11px;font-weight:800'>محظور</span>" if is_banned else "<span style='background:rgba(16,185,129,0.15);color:var(--success);padding:4px 10px;border-radius:8px;font-size:11px;font-weight:800'>نشط</span>"
            uid_val = x["user_id"]
            uname = esc(x["username"])
            cid = esc(x["custom_id"] or x["user_id"])
            cards_html += (
                '<div style="background:var(--card);border:1px solid var(--border);border-radius:16px;margin-bottom:16px;overflow:hidden;">'
                '<div style="padding:16px;border-bottom:1px solid var(--border);background:rgba(255,255,255,0.02);">'
                '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">'
                '<div style="font-size:16px;font-weight:900;color:var(--text);display:flex;align-items:center;gap:6px;">' + uname + ' ' + is_adm + '</div>'
                + status_badge +
                '</div>'
                '<div style="font-size:12px;color:var(--muted);font-family:monospace;direction:ltr;text-align:left;margin-bottom:6px;">' + esc(x["email"]) + '</div>'
                '<div style="display:flex;justify-content:space-between;align-items:center;margin-top:10px;">'
                '<div style="display:flex;align-items:center;gap:6px;font-size:11px;color:var(--muted);">'
                '<span>الآيدي: <span style="background:rgba(99,102,241,0.15);color:var(--primary2);padding:2px 8px;border-radius:6px;font-family:monospace;font-weight:900;letter-spacing:1px;">' + cid + '</span></span>'
                '<button onclick="copyText(\'' + cid + '\', this)" class="copy-btn-inline" style="padding:3px 6px;font-size:10px;border-radius:6px;background:transparent;border:1px solid var(--border);color:var(--text);cursor:pointer;display:flex;align-items:center;">'
                '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="13" height="13" rx="2" ry="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>'
                '</button>'
                '</div>'
                '<div style="font-size:11px;color:var(--muted);">كابتشا: ' + cap_status + '</div>'
                '</div>'
                '</div>'
                '<div style="padding:16px;">'
                '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:14px;background:var(--bg2);padding:12px;border-radius:12px;border:1px solid var(--border);">'
                '<div style="font-size:12px;color:var(--muted);font-weight:700;">الرصيد الحالي</div>'
                '<div style="font-size:20px;font-weight:900;color:var(--success);direction:ltr;">$' + f'{x["balance"]:.2f}' + '</div>'
                '</div>'
                '<div style="display:flex;gap:8px;flex-wrap:wrap;">'
                '<form method="POST" action="/admin/user/' + str(uid_val) + '/balance" style="display:flex;gap:6px;flex:1;min-width:140px;margin:0;">'
                '<input name="amount" type="number" step="0.01" placeholder="+/- مبلغ" style="flex:1;padding:10px;background:var(--bg2);color:var(--text);border:1px solid var(--border);border-radius:8px;font-size:12px;text-align:center;width:100%;">'
                '<button class="btn" style="padding:8px 12px;font-size:12px;background:var(--primary2);">تعديل</button>'
                '</form>'
                '<form method="POST" action="/admin/user/' + str(uid_val) + '/action" style="margin:0;">'
                '<button name="action" value="' + ('unban' if is_banned else 'ban') + '" class="btn" style="padding:10px 16px;font-size:12px;background:' + ('var(--success)' if is_banned else 'var(--danger)') + ';height:100%;">' + ('إلغاء الحظر' if is_banned else 'حظر') + '</button>'
                '</form>'
                '<a href="/admin/user/' + str(uid_val) + '/credentials" class="btn" style="padding:10px 16px;font-size:12px;background:rgba(99,102,241,0.15);border:1px solid rgba(99,102,241,0.3);color:var(--primary2);height:100%;display:flex;align-items:center;justify-content:center;">'
                + ico("key", 16) +
                '</a>'
                '<form method="POST" action="/admin/user/' + str(uid_val) + '/delete" style="margin:0;" onsubmit="return confirm(\'حذف المستخدم نهائياً؟\');">'
                '<button class="btn" style="padding:10px 16px;font-size:12px;background:rgba(239,68,68,0.15);border:1px solid rgba(239,68,68,0.3);color:var(--danger);height:100%;display:flex;align-items:center;justify-content:center;">'
                + ico("trash", 16) +
                '</button>'
                '</form>'
                '</div>'
                '</div>'
                '</div>'
            )
        body = (
            '<div class="container" style="max-width:700px;">'
            '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:20px;">'
            '<div class="section-title" style="margin:0;">المستخدمون <span class="section-sub">(' + str(len(us)) + ')</span></div>'
            '<a href="/admin" class="btn btn-ghost btn-sm">' + ico("arrow-left", 14) + ' رجوع</a>'
            '</div>'
            + (cards_html if cards_html else '<div class="empty">لا يوجد مستخدمين</div>') +
            '</div>'
        )
    elif name == "admin_numbers":
        nums = ctx["numbers"]
        rows = ""
        for n in nums:
            if n["status"] == "available":
                act = f'<button type="button" onclick="editNumber({n["id"]}, \'{n["platform"]}\', {n["price"]}, {1 if ("is_premium" in n.keys() and n["is_premium"]) else 0})" class="btn btn-sm" style="background:var(--primary2);padding:6px 10px;font-size:11px;margin-left:4px">تعديل</button>'
                act += f'<form method="POST" style="display:inline"><input type="hidden" name="action" value="delete"><input type="hidden" name="id" value="{n["id"]}"><button class="btn btn-sm" style="background:var(--danger);padding:6px 10px;font-size:11px">حذف</button></form>'
            elif n["status"] == "sold":
                act = f'<form method="POST" action="/admin/sold/{n["id"]}/delete" style="display:inline" onsubmit="return confirm(\'تأكيد حذف الرقم المباع نهائياً؟\')"><button class="btn btn-sm" style="background:var(--danger);padding:6px 10px;font-size:11px">حذف</button></form>'
            else:
                act = "-"
            rows += f'<tr><td>#{n["id"]}</td><td><span class="badge {n["platform"]}">{n["platform"]}</span></td><td>{n["country"]}</td><td style="font-family:monospace;direction:ltr">{n["phone"]}</td><td style="direction:ltr;text-align:left">${n["price"]:.2f}</td><td><span class="badge {n["status"]}">{n["status"]}</span></td><td>{act}</td></tr>'
        body = f'''
        <div class="container"><div class="section-title">الأرقام <span class="section-sub">({len(nums)})</span></div>
          <a href="/admin" class="btn btn-ghost btn-sm" style="margin-bottom:20px">{ico("arrow-left", 14)} رجوع</a>
          <div class="card" style="margin-bottom:24px"><h3 style="font-size:16px;margin-bottom:14px">إضافة رقم</h3>
            <form method="POST" style="display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px">
              <input type="hidden" name="action" value="add">
              <select name="platform" required style="padding:10px;background:var(--bg2);color:var(--text);border:1px solid var(--border);border-radius:8px;font-family:inherit;appearance:none;-webkit-appearance:none;cursor:pointer;">
                <option value="" disabled selected>-- اختر المنصة --</option>
                <option value="WhatsApp">واتساب (WhatsApp)</option>
                <option value="Telegram (Session)">تيليجرام (Telegram Session)</option>
              </select>
              <input name="phone" placeholder="+967777123456 (سيكتشف الدولة تلقائياً)" required style="padding:10px;background:var(--bg2);color:var(--text);border:1px solid var(--border);border-radius:8px;direction:ltr">
              <input name="price" type="number" step="0.01" placeholder="السعر" required style="padding:10px;background:var(--bg2);color:var(--text);border:1px solid var(--border);border-radius:8px">
              <label style="display:flex; align-items:center; gap:8px; padding:10px 14px; background:rgba(245,158,11,0.08); border:1px solid rgba(245,158,11,0.3); border-radius:8px; cursor:pointer;">
              </label>
              <button class="btn">إضافة</button>
            </form>
            <p style="color:var(--muted);font-size:12px;margin-top:8px;">💡 سيتم اكتشاف الدولة والعلم تلقائياً من كود الرقم.</p>
          </div>
          <script>
          function editNumber(nid, platform, price, isPremium) {{
              var newPrice = prompt('السعر الجديد بالدولار ($):', price);
              if (newPrice === null) return;
              var newPlat = prompt('المنصة (اكتب WhatsApp أو Telegram (Session)):', platform);
              if (newPlat === null) return;
              var isPrem = !!isPremium;
              
              var form = document.createElement('form');
              form.method = 'POST';
              form.innerHTML = '<input type="hidden" name="action" value="edit">' +
                               '<input type="hidden" name="id" value="' + nid + '">' +
                               '<input type="hidden" name="price" value="' + newPrice + '">' +
                               '<input type="hidden" name="platform" value="' + newPlat + '">' +
                               '<input type="hidden" name="is_premium" value="' + (isPrem ? '1' : '0') + '">';
              document.body.appendChild(form);
              form.submit();
          }}
          </script>
          <div class="table-wrap"><table class="table"><tr><th>#</th><th>المنصة</th><th>الدولة</th><th>الرقم</th><th>السعر</th><th>الحالة</th><th></th></tr>{rows or '<tr><td colspan="7" style="text-align:center;color:var(--muted)">لا أرقام</td></tr>'}</table></div>
        </div>'''

    elif name == "admin_vouchers":
        vs = ctx["vouchers"]
        rows = "".join(f'<tr><td>#{v["id"]}</td><td><code>{v["code"]}</code></td><td style="direction:ltr;text-align:left">${v["amount"]:.2f}</td><td>{"مستخدم" if v["is_used"] else "متاح"}</td><td style="font-size:12px;color:var(--muted)">{v["created_at"]}</td></tr>' for v in vs)
        body = f'''
        <div class="container"><div class="section-title">أكواد الشحن <span class="section-sub">({len(vs)})</span></div>
          <a href="/admin" class="btn btn-ghost btn-sm" style="margin-bottom:20px">{ico("arrow-left", 14)} رجوع</a>
          <div class="card" style="margin-bottom:24px"><h3 style="font-size:16px;margin-bottom:14px">توليد أكواد</h3>
            <form method="POST" style="display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px">
              <input name="amount" type="number" step="0.01" min="0.01" placeholder="القيمة $" required style="padding:10px;background:var(--bg2);color:var(--text);border:1px solid var(--border);border-radius:8px">
              <input name="count" type="number" min="1" max="100" value="1" required style="padding:10px;background:var(--bg2);color:var(--text);border:1px solid var(--border);border-radius:8px">
              <button class="btn">توليد</button>
            </form>
          </div>
          <div class="table-wrap"><table class="table"><tr><th>#</th><th>الكود</th><th>القيمة</th><th>الحالة</th><th>التاريخ</th></tr>{rows or '<tr><td colspan="5" style="text-align:center;color:var(--muted)">لا أكواد</td></tr>'}</table></div>
        </div>'''

    elif name == "admin_coupons":
        cs = ctx["coupons"]
        rows = ""
        for c in cs:
            rows += f'''<tr>
              <td>
                <div style="display:flex; align-items:center; gap:6px;">
                  <code>{c["code"]}</code>
                  <button onclick="copyText('{c["code"]}', this)" class="copy-btn-inline" style="padding:4px 8px; font-size:11px;">
                    {ico("copy", 12)}
                  </button>
                </div>
              </td>
              <td>{c["percent"]:g}%</td>
              <td>{c["used_count"]}/{c["max_uses"] or "∞"}</td>
              <td style="font-size:11px">{c["expires_at"] or "دائم"}</td>
              <td><form method="POST" action="/admin/coupons/{c["code"]}/delete" style="display:inline"><button class="btn btn-sm" style="background:var(--danger);padding:6px 10px;font-size:11px">حذف</button></form></td>
            </tr>'''
        body = f'''
        <div class="container"><div class="section-title">الكوبونات <span class="section-sub">({len(cs)})</span></div>
          <a href="/admin" class="btn btn-ghost btn-sm" style="margin-bottom:20px">{ico("arrow-left", 14)} رجوع</a>
          <div class="card" style="margin-bottom:24px"><h3 style="font-size:16px;margin-bottom:14px">إنشاء كوبون</h3>
            <form method="POST" style="display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:10px">
              <input name="code" placeholder="الكود (SUMMER20)" required style="padding:10px;background:var(--bg2);color:var(--text);border:1px solid var(--border);border-radius:8px;text-transform:uppercase;font-family:monospace">
              <input name="percent" type="number" step="1" min="1" max="90" placeholder="خصم % (1-90)" required style="padding:10px;background:var(--bg2);color:var(--text);border:1px solid var(--border);border-radius:8px">
              <input name="max_uses" type="number" min="0" value="0" placeholder="أقصى استخدامات (0=∞)" style="padding:10px;background:var(--bg2);color:var(--text);border:1px solid var(--border);border-radius:8px">
              <input name="days" type="number" min="0" value="0" placeholder="أيام الصلاحية (0=∞)" style="padding:10px;background:var(--bg2);color:var(--text);border:1px solid var(--border);border-radius:8px">
              <button class="btn">إنشاء</button>
            </form>
          </div>
          <div class="table-wrap"><table class="table"><tr><th>الكود</th><th>الخصم</th><th>استُخدم</th><th>الانتهاء</th><th></th></tr>{rows or '<tr><td colspan="5" style="text-align:center;color:var(--muted)">لا كوبونات</td></tr>'}</table></div>
        </div>'''


    elif name == "admin_stats":
        s = ctx["s"]
        body = f'''<div class="container">
          <div class="section-title">إحصائيات</div>
          <a href="/admin" class="btn btn-ghost btn-sm" style="margin-bottom:20px">{ico("arrow-left", 14)} رجوع</a>
          <div class="grid" style="grid-template-columns:repeat(auto-fit,minmax(160px,1fr))">
            <div class="card" style="text-align:center"><div style="font-size:32px;font-weight:900;color:var(--primary2)">{s["users"]}</div><div style="color:var(--muted);font-size:13px">مستخدمون</div></div>
            <div class="card" style="text-align:center"><div style="font-size:32px;font-weight:900;color:var(--primary2)">{s["numbers"]}</div><div style="color:var(--muted);font-size:13px">أرقام</div></div>
            <div class="card" style="text-align:center"><div style="font-size:32px;font-weight:900;color:var(--primary2)">{s["sold"]}</div><div style="color:var(--muted);font-size:13px">مبيوعة</div></div>
            <div class="card" style="text-align:center"><div style="font-size:32px;font-weight:900;color:var(--warn)">{s["pending"]}</div><div style="color:var(--muted);font-size:13px">شحنات معلقة</div></div>
            <div class="card" style="text-align:center"><div style="font-size:32px;font-weight:900;color:var(--warn)">{s["tickets"]}</div><div style="color:var(--muted);font-size:13px">تذاكر مفتوحة</div></div>
            <div class="card" style="text-align:center"><div style="font-size:32px;font-weight:900;color:var(--success)">${s["revenue"]:.2f}</div><div style="color:var(--muted);font-size:13px">إيرادات</div></div>
          </div>
        </div>'''

    elif name == "admin_tg":
        tg_nums = ctx.get("tg_nums", [])
        rows_parts = []
        for n in tg_nums:
            status_badge = "pending" if n["status"] == "pending" else ("available" if n["status"] == "available" else "sold")
            _sess_val = n["session_string"] if "session_string" in n.keys() else None
            has_session = ico("check", 14) if _sess_val else ico("x", 14)
            price = n["price"] or 0
            nid = n["id"]
            actions = ""
            # أزرار حسب الحالة
            actions = ''
            has_sess = bool(n["session_string"] if "session_string" in n.keys() else None)
            if n["status"] == "pending":
                if not has_sess:
                    actions = '<button type="button" class="btn btn-sm" style="display:inline-flex;align-items:center;gap:4px;padding:6px 10px;font-size:11px" onclick="window.requestCode(window.event, ' + str(nid) + ')"><svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M4 4h16c1.1 0 2 .9 2 2v12c0 1.1-.9 2-2 2H4c-1.1 0-2-.9-2-2V6c0-1.1.9-2 2-2z"/><polyline points="22,6 12,13 2,6"/></svg> كود</button> <button type="button" class="btn btn-sm" style="display:inline-flex;align-items:center;gap:4px;padding:6px 10px;font-size:11px" onclick="window.showVerify(' + str(nid) + ')"><svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="20 6 9 17 4 12"/></svg> تأكيد</button>'
                else:
                    actions = '<button class="btn btn-sm" style="display:inline-flex;align-items:center;gap:4px;padding:6px 10px;font-size:11px" onclick="showPrice(' + str(nid) + ')"><svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="12" y1="1" x2="12" y2="23"/><path d="M17 5H9.5a3.5 3.5 0 0 0 0 7h5a3.5 3.5 0 0 1 0 7H6"/></svg> سعر</button>'
                    actions += ' <button class="btn btn-sm" style="background:var(--primary2);display:inline-flex;align-items:center;gap:4px;padding:6px 10px;font-size:11px" onclick="changePlatform(' + str(nid) + ')"><svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M17 1l4 4-4 4"/><path d="M3 11V9a4 4 0 0 1 4-4h14"/><path d="M7 23l-4-4 4-4"/><path d="M21 13v2a4 4 0 0 1-4 4H3"/></svg> منصة</button>'
                    if price > 0:
                        actions += ' <form method="POST" action="/admin/tg/' + str(nid) + '/list" style="display:inline"><button class="btn btn-sm" style="background:var(--success);display:inline-flex;align-items:center;gap:4px;padding:6px 10px;font-size:11px"><svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="12" y1="5" x2="12" y2="19"/><polyline points="19 12 12 19 5 12"/></svg> عرض</button></form>'
            elif n["status"] == "available":
                actions = '<form method="POST" action="/admin/tg/' + str(nid) + '/unlist" style="display:inline"><button class="btn btn-sm" style="background:var(--warn);display:inline-flex;align-items:center;gap:4px;padding:6px 10px;font-size:11px"><svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="12" y1="19" x2="12" y2="5"/><polyline points="5 12 12 5 19 12"/></svg> سحب</button></form>'
            elif n["status"] == "sold":
                actions = '<span style="color:var(--danger);font-size:11px">مباع</span>'
                actions += ' <form method="POST" action="/admin/tg/' + str(nid) + '/delete" style="display:inline" onsubmit="return confirm(\'حذف؟\')"><button class="btn btn-sm" style="background:var(--danger);display:inline-flex;align-items:center;gap:4px;padding:6px 10px;font-size:11px"><svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="3 6 5 6 21 6"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/></svg></button></form>' 
        
            rows_parts.append('<tr><td>#' + str(nid) + '</td><td>' + str(n["phone"]) + '</td><td>' + str(n["country"]) + '</td><td>' + has_session + '</td><td>$' + f'{price:.2f}' + '</td><td><span class="badge ' + status_badge + '">' + n["status"] + '</span></td><td>' + actions + '</td></tr>')
        rows = "".join(rows_parts) or '<tr><td colspan="7" style="text-align:center;color:var(--muted)">لا أرقام</td></tr>'

        tg_js = """
<script>
window.requestCode = function(evt, nid) {
    var btn = evt && evt.currentTarget ? evt.currentTarget : (evt && evt.target ? evt.target : null);
    console.log('[requestCode] called for nid=' + nid);
    if (!confirm('طلب كود من تيليجرام للرقم #' + nid + '؟')) return;
    if (!btn) btn = document.querySelector('button[data-nid="' + nid + '"]');
    var originalHtml = btn ? btn.innerHTML : 'كود';
    if (btn) {
        btn.disabled = true;
        btn.innerHTML = '<span style="font-size:11px;">جاري...</span>';
    }
    
    fetch('/admin/tg/' + nid + '/request-code', {
        method: 'POST',
        headers: {'Accept': 'application/json'},
        credentials: 'same-origin'
    })
    .then(r => r.json())
    .then(d => {
        if (d.ok) {
            alert(d.msg || 'تم إرسال الكود');
            location.reload();
        } else {
            if (btn) { btn.disabled = false; btn.innerHTML = originalHtml; }
            alert('فشل: ' + (d.error || 'خطأ غير معروف'));
        }
    })
    .catch(e => {
        if (btn) { btn.disabled = false; btn.innerHTML = originalHtml; }
        alert('خطأ: ' + e.message);
    });
};
window.showVerify = function(nid) {
    document.getElementById('verifyArea').innerHTML = '<div class="card" style="margin-bottom:20px;border-color:var(--primary)"><h3>تأكيد الكود للرقم #' + nid + '</h3><input id="codeInput_' + nid + '" placeholder="أدخل الكود" style="width:100%;padding:12px;margin:12px 0;background:var(--bg2);color:var(--text);border:1px solid var(--border);border-radius:10px;font-family:monospace;text-align:center;font-size:18px;letter-spacing:4px"><div style="display:flex;gap:8px;margin-bottom:12px;"><select id="platInput_' + nid + '" style="flex:1;padding:10px;background:var(--bg2);color:var(--text);border:1px solid var(--border);border-radius:10px;"><option value="Telegram (Session)" selected>Telegram (Session)</option><option value="WhatsApp">WhatsApp</option></select><input id="priceInput_' + nid + '" type="number" step="0.01" min="0.01" value="1.00" style="flex:1;padding:10px;background:var(--bg2);color:var(--text);border:1px solid var(--border);border-radius:10px;direction:ltr;"></div><button class="btn" onclick="verifyCode(' + nid + ')">تأكيد</button><div id="verifyResult_' + nid + '" style="margin-top:12px"></div></div>';
}
function verifyCode(nid) {
    var code = document.getElementById('codeInput_' + nid).value;
    fetch('/admin/tg/' + nid + '/verify', {
        method: 'POST',
        headers: {'Content-Type': 'application/x-www-form-urlencoded'},
        body: 'code=' + encodeURIComponent(code) + '&platform=' + encodeURIComponent(document.getElementById('platInput_' + nid).value) + '&price=' + encodeURIComponent(document.getElementById('priceInput_' + nid).value) + '&is_premium=' + 'off'
    }).then(r => r.json()).then(d => {
        var res = document.getElementById('verifyResult_' + nid);
        if (d.ok) {
            res.innerHTML = '<div style="color:var(--success)"> تم التأكيد!</div>';
            setTimeout(() => location.reload(), 1500);
        } else if (d.need_2fa) {
            res.innerHTML = '<div style="color:var(--warn); display:flex; align-items:center; gap:6px;"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="11" width="18" height="11" rx="2" ry="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/></svg> يتطلب 2FA</div><input id="pwInput_' + nid + '" type="password" placeholder="كلمة سر 2FA" style="width:100%;padding:12px;margin:12px 0;background:var(--bg2);color:var(--text);border:1px solid var(--border);border-radius:10px"><button class="btn" onclick="verify2FA(' + nid + ')">تأكيد 2FA</button>';
        } else {
            res.innerHTML = '<div style="color:var(--danger)">❌ ' + (d.error || 'فشل') + '</div>';
        }
    });
}
function verify2FA(nid) {
    var pw = document.getElementById('pwInput_' + nid).value;
    fetch('/admin/tg/' + nid + '/2fa', {
        method: 'POST',
        headers: {'Content-Type': 'application/x-www-form-urlencoded'},
        body: 'password=' + encodeURIComponent(pw)
    }).then(r => r.json()).then(d => {
        if (d.ok) {
            document.getElementById('verifyResult_' + nid).innerHTML = '<div style="color:var(--success)"> تم!</div>';
            setTimeout(() => location.reload(), 1500);
        } else {
            document.getElementById('verifyResult_' + nid).innerHTML = '<div style="color:var(--danger)">❌ ' + (d.error || 'فشل') + '</div>';
        }
    });
}

// ربط الأزرار بعد تحميل الصفحة
document.addEventListener('DOMContentLoaded', function() {
    document.querySelectorAll('[id^="btnCode_"]').forEach(function(btn) {
        var nid = btn.id.replace('btnCode_', '');
        btn.addEventListener('click', function(e) {
            e.preventDefault();
            window.requestCode({currentTarget: btn}, nid);
        });
    });
    document.querySelectorAll('[id^="btnVerify_"]').forEach(function(btn) {
        var nid = btn.id.replace('btnVerify_', '');
        btn.addEventListener('click', function(e) {
            e.preventDefault();
            window.showVerify(nid);
        });
    });
});
function showPrice(nid) {
    var price = prompt('أدخل السعر بالدولار:', '1.00');
    if (!price) return;
    fetch('/admin/tg/' + nid + '/price', {
        method: 'POST',
        headers: {'Content-Type': 'application/x-www-form-urlencoded'},
        body: 'price=' + encodeURIComponent(price)
    }).then(() => location.reload());
}

function changePlatform(nid) {
    var p = prompt('اختر المنصة:\\n1 = WhatsApp\\n2 = Telegram (Session)', '2');
    if (!p) return;
    var platform = (p === '1') ? 'WhatsApp' : 'Telegram (Session)';
    fetch('/admin/tg/' + nid + '/platform', {
        method: 'POST',
        headers: {'Content-Type': 'application/x-www-form-urlencoded'},
        body: 'platform=' + encodeURIComponent(platform)
    }).then(() => location.reload());
}

// ربط الأزرار بعد تحميل الصفحة
(function() {
    function bindButtons() {
        document.querySelectorAll('[id^="btnCode_"]').forEach(function(btn) {
            if (btn.dataset.bound) return;
            btn.dataset.bound = '1';
            var nid = btn.id.replace('btnCode_', '');
            btn.addEventListener('click', function(e) {
                e.preventDefault();
                e.stopPropagation();
                window.requestCode({currentTarget: btn}, nid);
            });
        });
        document.querySelectorAll('[id^="btnVerify_"]').forEach(function(btn) {
            if (btn.dataset.bound) return;
            btn.dataset.bound = '1';
            var nid = btn.id.replace('btnVerify_', '');
            btn.addEventListener('click', function(e) {
                e.preventDefault();
                e.stopPropagation();
                window.showVerify(nid);
            });
        });
    }
    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', bindButtons);
    } else {
        bindButtons();
    }
})();
</script>
"""

        # نضع الـ JavaScript أولاً (قبل الجدول) عشان الدوال تكون معرّفة
        body = tg_js
        body += '<div class="container"><div class="section-title"> إدارة أرقام تيليجرام</div>'
        body += '<a href="/admin" class="btn btn-ghost btn-sm" style="margin-bottom:16px">' + ico("arrow-left", 14) + ' رجوع</a>'
        body += '<div class="card" style="margin-bottom:20px"><h3 style="font-size:16px;margin-bottom:12px">إضافة رقم جديد</h3><form method="POST" action="/admin/tg/add" style="display:flex;gap:10px;flex-wrap:wrap"><input name="phone" placeholder="+967777123456" required style="flex:1;min-width:200px;padding:12px;background:var(--bg2);color:var(--text);border:1px solid var(--border);border-radius:10px;direction:ltr"><button class="btn">إضافة</button></form></div>'
        body += '<div id="verifyArea"></div>'
        body += '<div class="table-wrap"><table class="table" style="font-size:13px"><tr><th>#</th><th>الرقم</th><th>الدولة</th><th>جلسة</th><th>السعر</th><th>الحالة</th><th>إجراءات</th></tr>' + rows + '</table></div></div>'

    elif name == "admin_payments":
        items = ctx["items"]
        total = ctx["total"]
        ready = ctx["ready_count"]
        
        rows_html = ""
        for i in items:
            color = "var(--success)" if i["remaining"] <= 0 else "var(--warn)"
            time_text = "جاهز للدفع" if i["remaining"] <= 0 else f"{int(i['remaining'])} ساعة متبقية"
            rows_html += f"""
            <div style="background:var(--card);border:1px solid var(--border);border-radius:12px;padding:14px;margin-bottom:10px;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px">
              <div style="flex:1;min-width:200px">
                <div style="font-weight:800;margin-bottom:4px">{esc(i['username'])} <code style="font-size:11px;color:var(--muted)">#{i['user_id']}</code></div>
                <div style="font-family:monospace;font-size:13px;color:var(--primary2);direction:ltr">{esc(i['phone'])} · {esc(i['country'])}</div>
                <div style="font-size:11px;color:{color};margin-top:4px">{time_text}</div>
              </div>
              <div style="text-align:left">
                <div style="font-size:20px;font-weight:900;color:var(--success);direction:ltr;margin-bottom:6px">${i['amount']:.2f}</div>
                <form method="POST" action="/admin/payments/pay/{i['id']}" style="margin:0">
                  <button class="btn btn-sm" style="background:var(--success);padding:6px 14px;font-size:12px">{ico("check", 12)} ادفع الآن</button>
                </form>
              </div>
            </div>"""
        
        if not rows_html:
            rows_html = '<div class="empty">لا مدفوعات معلقة حالياً</div>'
        
        body = f"""
        <div class="container" style="max-width:800px">
          <div class="section-title">المدفوعات المعلقة</div>
          <a href="/admin" class="btn btn-ghost btn-sm" style="margin-bottom:20px">{ico("arrow-left", 14)} رجوع</a>
          
          <div class="grid" style="grid-template-columns:1fr 1fr;margin-bottom:20px">
            <div class="card" style="text-align:center">
              <div style="font-size:13px;color:var(--muted);margin-bottom:6px">إجمالي المعلق</div>
              <div style="font-size:28px;font-weight:900;color:var(--warn);direction:ltr">${total:.2f}</div>
            </div>
            <div class="card" style="text-align:center">
              <div style="font-size:13px;color:var(--muted);margin-bottom:6px">جاهز للدفع (24 ساعة)</div>
              <div style="font-size:28px;font-weight:900;color:var(--success)">{ready}</div>
            </div>
          </div>
          
          {'<form method="POST" action="/admin/payments/pay_all" style="margin-bottom:20px"><button class="btn" style="width:100%">' + ico("check-circle", 16) + ' دفع الكل (الجاهز)</button></form>' if ready > 0 else ''}
          
          <div class="section-title" style="font-size:18px">السجلات ({len(items)})</div>
          {rows_html}
        </div>"""
        return page("admin_payments_body", body=body)
    
    elif name == "admin_payments_body":
        body = ctx.get("body", "")

    elif name == "admin_icons":
        body = ctx.get("body", "")

    elif name == "vip":
        body = ctx.get("body", "<div class='container'>VIP</div>")

    elif name == "admin_view_2fa":
        body = ctx.get("body", "")

    elif name == "admin_pending_sellers":
        body = ctx.get("body", "<div class='container'><div class='empty'>لا توجد أرقام</div></div>")

    elif name == "admin_sold":
        body = ctx.get("body", "<div class='container'><div class='empty'>لا توجد أرقام مباعة</div></div>")

    elif name == "profile":
        body = ctx.get("body", "")

    elif name == "profile_edit":
        body = ctx.get("body", "")

    elif name == "sell_prices":
        body = ctx.get("body", "")

    elif name == "admin_buy_prices":
        body = ctx.get("body", "")

    elif name == "about_page":
        body = ctx.get("body", "")

    elif name == "my_pending_sales":
        body = ctx.get("body", "<div class='container'><div class='empty'>لا توجد أرقام</div></div>")

    elif name == "error":
        body = f'''
        <div class="container" style="text-align:center;padding:100px 20px">
          <div style="font-size:120px;font-weight:900;background:var(--gradient);-webkit-background-clip:text;-webkit-text-fill-color:transparent;background-clip:text;line-height:1">{ctx.get("code")}</div>
          <p style="color:var(--muted);font-size:18px;margin:20px 0 32px">{ctx.get("msg")}</p>
          <a href="/" class="btn">العودة للرئيسية</a>
        </div>'''

    ann_text = get_setting("ANNOUNCEMENT", "").strip()
    ann_level = get_setting("ANNOUNCEMENT_LEVEL", "info")
    announcement_html = ""
    if ann_text:
        announcement_html = f'<div class="container" style="padding-top:16px;padding-bottom:0"><div class="flash {ann_level}">{ann_text}</div></div>'

    # عرض الشريط فقط في الصفحة الرئيسية
    if name == "index":
        events_list = get_live_events()
        import json as _json
        ticker_code = ticker_template.replace("__EVENTS_JSON__", _json.dumps(events_list, ensure_ascii=False))
    else:
        ticker_code = ""
    
    # توليد الشريط للصفحة الرئيسية فقط
    if name == "index":
        try:
            events_list = get_live_events()
            import json as _json
            ticker_template = '''<div id="liveTicker" style="position:fixed;top:75px;left:50%;transform:translateX(-50%) translateY(-30px);z-index:99999;display:flex;align-items:center;justify-content:center;padding:12px 24px;background:rgba(20,20,40,0.85);backdrop-filter:blur(20px);-webkit-backdrop-filter:blur(20px);border:1.5px solid rgba(251,191,36,0.4);border-radius:50px;box-shadow:0 10px 40px rgba(0,0,0,0.6), 0 0 30px rgba(251,191,36,0.15);opacity:0;transition:all 0.5s cubic-bezier(0.4,0,0.2,1);max-width:92vw;overflow:hidden;">
    <div id="tickerInner" style="display:flex;align-items:center;gap:10px;font-size:13px;font-weight:800;color:#fff;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">
        <svg id="tickerIcon" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="#fbbf24" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" style="flex-shrink:0;"><path d="M3 11l18-5v12L3 14v-3z"/><path d="M11.6 16.8a3 3 0 1 1-5.8-1.6"/></svg>
        <span id="tickerMsg" style="color:#e8e8f5;"></span>
    </div>
</div>
<script>
(function() {
    var ticker = document.getElementById('liveTicker');
    if (!ticker) return;
    var today = new Date().toDateString();
    var storedDate = localStorage.getItem('tickerDate');
    var viewCount = parseInt(localStorage.getItem('tickerViewCount') || '0');
    if (storedDate !== today) { viewCount = 0; localStorage.setItem('tickerDate', today); }
    if (viewCount >= 20) { ticker.remove(); return; }
    viewCount++;
    localStorage.setItem('tickerViewCount', viewCount.toString());
    var events = __EVENTS_JSON__;
    var msg = document.getElementById('tickerMsg');
    var icon = document.getElementById('tickerIcon');
    function renderEvent(ev) {
        var bg, border, iconColor, label;
        if (ev.type === 'buy') {
            bg = 'rgba(16,185,129,0.15)'; border = 'rgba(16,185,129,0.4)'; iconColor = '#10b981';
            label = 'قام <b style="color:#fbbf24;">' + ev.user + '</b> بشراء ' + ev.text + ' بنجاح';
            icon.innerHTML = '<path d="M22 11.08V12a10 10 0 1 1-5.93-9.14"/><polyline points="22 4 12 14.01 9 11.01"/>';
        } else if (ev.type === 'deposit') {
            bg = 'rgba(99,102,241,0.15)'; border = 'rgba(99,102,241,0.4)'; iconColor = '#818cf8';
            label = 'تم شحن <b style="color:#fbbf24;">' + ev.text + '</b> لحساب <b style="color:#fbbf24;">' + ev.user + '</b>';
            icon.innerHTML = '<line x1="12" y1="1" x2="12" y2="23"/><path d="M17 5H9.5a3.5 3.5 0 0 0 0 7h5a3.5 3.5 0 0 1 0 7H6"/>';
        } else {
            bg = 'rgba(251,191,36,0.15)'; border = 'rgba(251,191,36,0.4)'; iconColor = '#fbbf24';
            label = '<b>' + ev.user + '</b>: ' + ev.text;
            icon.innerHTML = '<path d="M12 2L15.09 8.26L22 9.27L17 14.14L18.18 21.02L12 17.77L5.82 21.02L7 14.14L2 9.27L8.91 8.26L12 2z"/>';
        }
        ticker.style.background = 'linear-gradient(135deg, rgba(20,20,40,0.95), ' + bg + ')';
        ticker.style.borderColor = border;
        icon.style.stroke = iconColor;
        msg.innerHTML = label;
    }
    renderEvent(events[0]);
    setTimeout(function() { ticker.style.transform = 'translateX(-50%) translateY(0)'; ticker.style.opacity = '1'; }, 100);
    var idx = 0;
    var swap = setInterval(function() {
        idx = (idx + 1) % events.length;
        msg.style.opacity = '0';
        setTimeout(function() { renderEvent(events[idx]); msg.style.opacity = '1'; }, 300);
    }, 3500);
    setTimeout(function() {
        clearInterval(swap);
        ticker.style.transform = 'translateX(-50%) translateY(-30px)';
        ticker.style.opacity = '0';
    }, 20000);
})();
</script>'''
            ticker_code = ticker_template.replace("__EVENTS_JSON__", _json.dumps(events_list, ensure_ascii=False))
        except Exception as e:
            print(f"[TICKER] خطأ: {e}")
            ticker_code = ""

    return f'''<!DOCTYPE html>
<html lang="{_html_lang}" dir="{_html_dir}" data-theme="dark">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1, user-scalable=no">
  <meta name="mobile-web-app-capable" content="yes">
  <meta name="apple-mobile-web-app-capable" content="yes">
  <meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
  <title>{get_setting("SITE_NAME", "MATARI STORE")} · MATARI STORE</title>
  <script>(function(){{var t=localStorage.getItem('theme')||'dark';document.documentElement.setAttribute('data-theme',t);}})();</script>
  <link rel="manifest" href="/manifest.json">
  <link rel="icon" href="/icon.svg" type="image/svg+xml">
  <meta name="theme-color" content="#6366f1">
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
  <link href="https://fonts.googleapis.com/css2?family=Cairo:wght@400;600;700;800;900&family=Tajawal:wght@700;800;900&display=swap" rel="stylesheet">
  <style>{CSS}</style>
  <style>{SMOOTH_CSS}</style>
</head>
<body>
{ticker_code}
<div id="topNavWrap" style="display:contents">{_nav(u)}</div>
<div id="botNavWrap" style="display:contents">{_bottom_nav(u, active)}</div>
{announcement_html}
<div id="pageHead" class="container" style="padding-top:16px;padding-bottom:0">{fh}{_extra_head}</div>
<div id="pageMain" style="display:contents">{body}</div>

<div style="text-align:center; padding: 30px 0 20px 0; width: 100%;">
  <div style="display:inline-flex; align-items:center; gap:8px; background:var(--card); border:1px solid var(--border); padding:10px 18px; border-radius:30px; font-size:12px; font-weight:700; color:var(--muted); box-shadow:0 4px 12px rgba(0,0,0,0.2);">
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="var(--primary2)" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/></svg>
    <span>{esc(get_setting("SITE_NAME", "MATARI STORE"))} © 2026</span>
  </div>
</div>
{get_notif_btn()}
<script>{JS}</script>
<script>{SMOOTH_JS}</script>
</body>
</html>'''

# ============================================================
# PWA
# ============================================================
@app.route("/manifest.json")
def manifest():
    return jsonify({
        "name": "MATARI STORE", "short_name": "MATARI",
        "start_url": "/", "display": "standalone",
        "background_color": "#0f0f1a", "theme_color": "#6366f1",
        "lang": "ar", "dir": "rtl",
        "icons": [{"src": "/icon.svg", "sizes": "any", "type": "image/svg+xml"}]
    })

@app.route("/icon.svg")
def icon():
    svg = '''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 192 192"><defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#6366f1"/><stop offset=".5" stop-color="#8b5cf6"/><stop offset="1" stop-color="#06b6d4"/></linearGradient></defs><rect width="192" height="192" rx="42" fill="url(#g)"/><path d="M48 76 L96 40 L144 76 L144 148 L48 148 Z" fill="none" stroke="#ff" stroke-width="8" stroke-linejoin="round"/><rect x="78" y="104" width="36" height="44" fill="#ff" rx="4"/></svg>'''
    return Response(svg, mimetype="image/svg+xml")

# ============================================================
# التهيئة (بدون تشغيل تلقائي)
# ============================================================

# ============================================================
# إصلاح تلقائي شامل للداتابيز (يشتغل مع كل تشغيل)
# ============================================================
def auto_fix_db():
    """يتأكد من وجود كل الأعمدة والجداول اللي الكود محتاجها"""
    con = sqlite3.connect(DB_PATH, timeout=30)
    try:
        # قائمة بكل الجداول والأعمدة المطلوبة
        needed_columns = [
            # (اسم الجدول، اسم العمود، تعريف العمود)
            # جدول users
            ("users", "avatar", "TEXT"),
            ("users", "captcha_passed", "INTEGER DEFAULT 0"),
            ("users", "last_bonus", "TEXT"),
            ("users", "total_spent", "REAL DEFAULT 0"),
            ("users", "bad_coupons", "INTEGER DEFAULT 0"),
            ("users", "referral_earnings", "REAL DEFAULT 0.0"),
            ("users", "custom_id", "TEXT"),
            # جدول numbers
            ("numbers", "seen_by_buyer", "INTEGER DEFAULT 0"),
            ("numbers", "request_time", "TEXT"),
            ("numbers", "two_fa_password", "TEXT"),
            ("numbers", "is_premium", "INTEGER DEFAULT 0"),
            ("numbers", "paid_price", "REAL"),
            ("numbers", "session_string", "TEXT"),
            ("numbers", "last_code", "TEXT"),
            # جدول ticket_messages
            ("ticket_messages", "is_read", "INTEGER DEFAULT 0"),
            # جدول announcements
            ("announcements", "text_color", "TEXT DEFAULT '#e8e8f5'"),
            ("announcements", "font_size", "TEXT DEFAULT '15px'"),
            ("announcements", "icon", "TEXT DEFAULT 'bell'"),
            ("announcements", "icon_name", "TEXT DEFAULT 'bell'"),
            ("announcements", "is_active", "INTEGER DEFAULT 1"),
            # جدول buy_prices
            ("buy_prices", "code", "TEXT DEFAULT ''"),
            ("buy_prices", "flag", "TEXT DEFAULT ''"),
        ]
        
        added = 0
        for table, col, decl in needed_columns:
            try:
                # نتأكد إن الجدول موجود
                cols = [r[1] for r in con.execute(f"PRAGMA table_info({table})")]
                if not cols:
                    # الجدول مش موجود، نتخطاه
                    continue
                if col not in cols:
                    con.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
                    added += 1
                    print(f"[AUTO-FIX] added {table}.{col}")
            except sqlite3.OperationalError as e:
                print(f"[AUTO-FIX] error on {table}.{col}: {e}")
        
        # إنشاء جداول ناقصة
        con.execute("CREATE TABLE IF NOT EXISTS pending_sellers (number_id INTEGER, user_id INTEGER, created_at TEXT)")
        con.execute("CREATE TABLE IF NOT EXISTS pending_balance (user_id INTEGER, amount REAL, number_id INTEGER, created_at TEXT)")
        
        # التأكد من الأعمدة الناقصة في جدول settings
        try:
            cols = [r[1] for r in con.execute("PRAGMA table_info(settings)")]
            if not cols:
                con.execute("CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT)")
        except:
            pass
        
        # إضافة قيم افتراضية للإعدادات لو مش موجودة
        default_settings = {
            "WHEEL_ENABLED": "1",
            "WHEEL_PRIZES": "0.01,0.05,0.10,0.02,0.00,0.05,0.01,0.20",
            "WHEEL_MAX_SPINS": "1",
            "WHEEL_MAX_PRIZE": "0.20",
            "REWARD_MODE": "daily",
            "DAILY_BONUS_ENABLED": "1",
            "REFERRAL_ENABLED": "1",
        }
        for k, v in default_settings.items():
            try:
                con.execute("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)", (k, v))
            except:
                pass
        
        con.commit()
        if added > 0:
            print(f"[AUTO-FIX] Fixed {added} columns successfully.")
        else:
            print("[AUTO-FIX] Database is up to date.")
    except Exception as e:
        print(f"[AUTO-FIX] Fatal error: {e}")
    finally:
        con.close()


def run_migrations():
    """ترحيلات آمنة - بتتنفذ في كل تشغيل."""
    auto_fix_db()
    con = sqlite3.connect(DB_PATH, timeout=30)
    try:
        needed = [
            ("announcements", "text_color", "TEXT DEFAULT '#e8e8f5'"),
            ("announcements", "font_size", "TEXT DEFAULT '15px'"),
            ("announcements", "icon", "TEXT DEFAULT 'bell'"),
            ("announcements", "icon_name", "TEXT DEFAULT 'bell'"),
            ("buy_prices", "code", "TEXT DEFAULT ''"),
            ("users", "avatar", "TEXT"),
            ("numbers", "is_premium", "INTEGER DEFAULT 0"),
        ]
        for table, col, decl in needed:
            try:
                cols = [r[1] for r in con.execute(f"PRAGMA table_info({table})")]
                if col not in cols:
                    con.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
                    print(f"[migration] added {table}.{col}")
            except sqlite3.OperationalError as e:
                print(f"[migration] skip {table}.{col}: {e}")
        con.execute("CREATE TABLE IF NOT EXISTS pending_sellers (number_id INTEGER, user_id INTEGER, created_at TEXT)")
        con.commit()
        print("[migration] done")
    finally:
        con.close()


# (التهيئة الآن تتم في bootstrap_database() أسفل الملف)


# ============================================================
# التشغيل التلقائي
# ============================================================
# ============================================================
# ADMIN TEST ROUTES (Email + Binance)
# ============================================================
@app.route("/admin/test_email")
@admin_required
def admin_test_email():
    addr = get_setting("EMAIL_ADDRESS", "").strip()
    pwd = get_setting("EMAIL_PASSWORD", "").strip()
    host = get_setting("IMAP_HOST", "imap.gmail.com").strip()
    if not addr or not pwd:
        return jsonify({"ok": False, "error": "الإيميل أو كلمة المرور غير محفوظة."})
    try:
        import imaplib
        M = imaplib.IMAP4_SSL(host, timeout=15)
        M.login(addr, pwd)
        M.logout()
        return jsonify({"ok": True, "msg": "تم الاتصال بالإيميل بنجاح!"})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:100]})


@app.route("/admin/test_binance")
@admin_required
def admin_test_binance():
    api_key = get_setting("BINANCE_API_KEY", "").strip()
    api_secret = get_setting("BINANCE_API_SECRET", "").strip()
    if not api_key or not api_secret:
        return jsonify({"ok": False, "error": "مفاتيح Binance غير محفوظة."})
    try:
        import hmac, hashlib, time, requests
        from urllib.parse import urlencode
        params = {"timestamp": int(time.time() * 1000), "recvWindow": 5000}
        qs = urlencode(params)
        sig = hmac.new(api_secret.encode(), qs.encode(), hashlib.sha256).hexdigest()
        url = "https://api.binance.com/api/v3/account?" + qs + "&signature=" + sig
        res = requests.get(url, headers={"X-MBX-APIKEY": api_key}, timeout=15).json()
        if res.get("accountType"):
            return jsonify({"ok": True, "msg": "تم الاتصال بنجاح! الحساب: " + str(res["accountType"])})
        return jsonify({"ok": False, "error": str(res.get("msg", "مفاتيح غير صالحة"))})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:100]})


@app.route("/check-otp/<int:nid>", methods=["POST"])
@login_required
def check_otp(nid):
    u = current_user()
    n = db().execute("SELECT * FROM numbers WHERE id=? AND buyer_id=? AND COALESCE(hidden_for_buyer,0)=0", (nid, u["user_id"])).fetchone()
    if not n:
        return jsonify({"ok": False, "error": "غير مصرح"})
    
    # إذا كان الكود موجوداً، أرجعه
    if n["last_code"]:
        return jsonify({"ok": True, "code": n["last_code"]})
    
    # إذا لم يكن موجوداً، حاول سحبه الآن
    platform = (n["platform"] or "").lower()
    code = None
    err = None
    
    try:
        if "telegram" in platform:
            session = n["session_string"]
            if session:
                code, err = _tg_fetch_code(session, 0, phone=n["phone"])
        else:
            # نمرر sold_at كـ since_ts لفلترة الرسائل القديمة
            _st = 0
            if n["sold_at"]:
                try:
                    from datetime import datetime as _dt
                    _st = _dt.strptime(n["sold_at"], "%Y-%m-%d %H:%M:%S").timestamp()
                except Exception:
                    pass
            code, err = fetch_otp_imap(since_ts=_st)
    except Exception as e:
        err = str(e)[:100]
    
    if code:
        db().execute("UPDATE numbers SET last_code=? WHERE id=?", (code, nid))
        db().commit()
        return jsonify({"ok": True, "code": code})
    
    return jsonify({"ok": False, "error": err or "لا كود بعد"})


@app.route("/profile")
def profile_page():
    u = current_user()
    profile_id = get_setting("PROFILE_ID", "")
    profile_name = get_setting("PROFILE_NAME", "MATARI STORE")
    profile_bio = get_setting("PROFILE_BIO", "مرحباً بك في متجري")
    body = (
        '<div class="container" style="max-width:600px">'
        '<div class="section-title" style="text-align:center">' + esc(profile_name) + '</div>'
        '<div class="card" style="text-align:center; padding:30px">'
        '<div style="width:80px; height:80px; margin:0 auto 20px; background:var(--gradient); border-radius:50%; display:flex; align-items:center; justify-content:center; font-size:36px; color:#fff">'
        + ico("user", 48) + '</div>'
        '<div style="font-size:15px; color:var(--muted); margin-bottom:20px">' + esc(profile_bio) + '</div>'
        '<div style="background:var(--bg2); border-radius:12px; padding:16px; margin-bottom:16px">'
        '<div style="font-size:12px; color:var(--muted); margin-bottom:6px">آيدي التحويل</div>'
        '<div style="display:flex; align-items:center; gap:10px; justify-content:center">'
        '<code style="font-size:18px; color:var(--primary2)">' + esc(profile_id) + '</code>'
        '<button onclick="copyText(\'' + esc(profile_id) + '\', this)" class="btn btn-sm" style="padding:6px 12px">' + ico("copy", 14) + ' نسخ</button>'
        '</div></div>'
        '<a href="/transfer" class="btn" style="width:100%; margin-bottom:10px; display:flex; align-items:center; justify-content:center; gap:8px">' + ico("send", 16) + ' تحويل رصيد</a>'
        '<a href="/deposit" class="btn btn-ghost" style="width:100%; display:flex; align-items:center; justify-content:center; gap:8px">' + ico("wallet", 16) + ' شحن الرصيد</a>'
        '</div></div>'
    )
    return page("profile", body=body, profile_id=profile_id, profile_name=profile_name)

def _tg_force_logout_others(*args, **kwargs):
    """(معطّلة) طرد أجهزة البائع من حسابه لمنع استرجاعه، غير مفعّلة."""
    return None


def _tg_check_has_2fa(session_str):
    """يتحقق إذا كان الرقم عليه تحقق بخطوتين (2FA). يرجع (bool, err)"""
    if not session_str:
        return False, "لا توجد جلسة"
    try:
        from telethon.sync import TelegramClient
        from telethon.sessions import StringSession
        from telethon.tl.functions.account import GetPasswordRequest
        import asyncio

        api_id = int(get_setting("TG_API_ID", "22651991"))
        api_hash = get_setting("TG_API_HASH", "").strip()
        if not api_hash:
            return False, "API Hash غير مهيأ"

        async def run():
            client = TelegramClient(StringSession(session_str), api_id, api_hash)
            await client.connect()
            try:
                if not await client.is_user_authorized():
                    return False, "الجلسة غير مصرح بها"
                pwd_info = await client(GetPasswordRequest())
                return bool(pwd_info.has_password), None
            finally:
                await client.disconnect()

        return asyncio.run(asyncio.wait_for(run(), 30))
    except Exception as e:
        return False, "خطأ: " + str(e)[:100]


def _tg_remove_2fa(session_str, current_password):
    """يشيل 2FA باستخدام edit_2fa (متوافق مع Telethon 1.45.0).
    يرجع (new_session_str, None) عند النجاح، أو (None, error) عند الفشل."""
    if not session_str or not current_password:
        return None, "بيانات ناقصة"
    try:
        from telethon.sync import TelegramClient
        from telethon.sessions import StringSession
        import asyncio

        api_id = int(get_setting("TG_API_ID", "22651991"))
        api_hash = get_setting("TG_API_HASH", "").strip()
        if not api_hash:
            return None, "API Hash غير مهيأ"

        async def run():
            client = TelegramClient(StringSession(session_str), api_id, api_hash)
            await client.connect()
            try:
                if not await client.is_user_authorized():
                    return None, "الجلسة غير مصرح بها"
                # edit_2fa هو الطريق الرسمي في Telethon 1.45.0
                # تمرير new_password=None يعني إزالة 2FA
                ok = await client.edit_2fa(
                    current_password=current_password,
                    new_password=None,
                )
                if not ok:
                    return None, "فشل إزالة 2FA (edit_2fa رجع False)"
                return client.session.save(), None
            except Exception as e:
                msg = str(e)
                if "PASSWORD_HASH_INVALID" in msg:
                    return None, "كلمة السر خاطئة."
                if "SessionPasswordNeededError" in type(e).__name__:
                    return None, "كلمة السر خاطئة أو غير مطلوبة."
                return None, "خطأ: " + msg[:150]
            finally:
                await client.disconnect()

        return asyncio.run(asyncio.wait_for(run(), 60))
    except Exception as e:
        return None, "خطأ: " + str(e)[:100]


def _tg_enable_2fa_protected(*args, **kwargs):
    """(معطّلة) تعيين كلمة سر 2FA على الحساب، معطّلة لمنع قفل حسابات البيع."""
    return None


@app.route("/admin/fetch-otp/<int:nid>", methods=["POST"])
@admin_required
def admin_fetch_otp(nid):
    n = db().execute("SELECT * FROM numbers WHERE id=?", (nid,)).fetchone()
    if not n or not n["session_string"]:
        flash("الرقم غير موجود أو لا توجد جلسة محفوظة.", "error")
        return redirect(url_for("admin_pending_sellers"))
    
    code, err = _tg_fetch_code(n["session_string"])
    if code:
        db().execute("UPDATE numbers SET last_code=? WHERE id=?", (code, nid))
        db().commit()
        flash(f"تم سحب الكود بنجاح: {code}", "success")
    else:
        flash(f"فشل سحب الكود: {err}", "error")
    return redirect(url_for("admin_pending_sellers"))



@app.route("/admin/save_2fa/<int:nid>", methods=["POST"])
@admin_required
def admin_save_2fa(nid):
    """يحفظ كلمة سر 2FA موجودة (يدوياً) للأدمن"""
    n = db().execute("SELECT * FROM numbers WHERE id=?", (nid,)).fetchone()
    if not n:
        flash("الرقم غير موجود.", "error")
        return redirect(url_for("admin_pending_sellers"))
    
    password = request.form.get("password", "").strip()
    if not password:
        flash("الرجاء إدخال كلمة السر.", "error")
        return redirect(url_for("admin_pending_sellers"))
    
    # نحفظ كلمة السر في العمودين
    db().execute("UPDATE numbers SET two_fa_password=?, last_code=? WHERE id=?", (password, "2FA:" + password, nid))
    db().commit()
    flash(f"✅ تم حفظ كلمة السر: {password}", "success")
    return redirect(url_for("admin_pending_sellers"))

@app.route("/admin/enable_2fa/<int:nid>", methods=["POST"])
@admin_required
def admin_enable_2fa(nid):
    n = db().execute("SELECT * FROM numbers WHERE id=? AND status='pending'", (nid,)).fetchone()
    if not n:
        flash("الرقم غير موجود.", "error")
        return redirect(url_for("admin_pending_sellers"))

    sess = n["session_string"]
    if not sess:
        flash("لا توجد جلسة لهذا الرقم.", "error")
        return redirect(url_for("admin_pending_sellers"))

    new_pass = _tg_enable_2fa_protected(sess)
    if new_pass:
        db().execute("UPDATE numbers SET last_code=?, two_fa_password=? WHERE id=?", 
                     ("2FA:" + new_pass, new_pass, nid))
        db().commit()
        
        # عرض صفحة نجاح مع زر نسخ
        body = f"""
        <div class="container" style="max-width:600px; margin-top:40px;">
          <div class="card" style="text-align:center; padding:40px 20px; border:2px solid var(--success);">
            <div style="margin-bottom:20px; display:flex; justify-content:center;"><svg width="60" height="60" viewBox="0 0 24 24" fill="none" stroke="var(--success)" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="11" width="18" height="11" rx="2" ry="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/><circle cx="12" cy="16" r="1.5" fill="var(--success)"/></svg></div>
            <h2 style="color:var(--success); margin-bottom:10px;">تم تفعيل التحقق بخطوتين بنجاح!</h2>
            <p style="color:var(--muted); margin-bottom:30px;">تم تعيين كلمة السر على الرقم: {esc(n['phone'])}</p>
                        <div style="background:var(--bg2); border:2px dashed var(--primary2); border-radius:16px; padding:20px; margin-bottom:20px;">
              <div style="font-size:13px; color:var(--muted); margin-bottom:10px;">كلمة السر (احفظها في مكان آمن)</div>
              <div style="display:flex; align-items:center; justify-content:center; gap:15px; flex-wrap:wrap;">
                <code style="font-size:24px; font-weight:900; color:var(--primary2); letter-spacing:2px;">{new_pass}</code>
                <button onclick="copyText('{new_pass}', this)" class="btn" style="background:var(--success); color:#fff; padding:10px 20px;">
                  {ico("copy", 18)} نسخ كلمة السر
                </button>
              </div>
            </div>
                        <div style="display:flex; gap:10px; flex-wrap:wrap;">
              <a href="/admin/pending_sellers" class="btn" style="flex:1; background:var(--gradient);">العودة للأرقام المعلقة</a>
              <a href="/admin" class="btn btn-ghost" style="flex:1;">لوحة الإدارة</a>
            </div>
          </div>
        </div>
        """
        return page("2fa_success", body=body)
    else:
        flash("فشل تفعيل 2FA. راجع السجل (Log) لمعرفة سبب الرفض من تيليجرام.", "error")
        print("ADMIN ENABLE 2FA: فشل في مسار الأدمن للرقم", nid)
        return redirect(url_for("admin_pending_sellers"))

@app.route("/profile/upload_avatar", methods=["POST"])
@login_required
def profile_upload_avatar():
    u = current_user()
    if "avatar" not in request.files:
        flash("لم يتم اختيار صورة.", "error")
        return redirect(url_for("profile_edit"))
    file = request.files["avatar"]
    if file.filename == "":
        flash("لم يتم اختيار صورة.", "error")
        return redirect(url_for("profile_edit"))
    ext = os.path.splitext(file.filename)[1].lower()
    if ext not in [".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".svg"]:
        flash("صيغة غير مدعومة. استخدم PNG أو JPG.", "error")
        return redirect(url_for("profile_edit"))
    filename = "user_" + str(u["user_id"]) + "_" + secrets.token_hex(4) + ext
    avatars_dir = os.path.join(BASE_DIR, "static", "avatars")
    os.makedirs(avatars_dir, exist_ok=True)
    filepath = os.path.join(avatars_dir, filename)
    try:
        file.save(filepath)
    except Exception as e:
        log.exception("فشل حفظ الصورة الشخصية: %s", e)
        flash("تعذر حفظ الصورة، حاول مرة أخرى.", "error")
        return redirect(url_for("profile_edit"))
    db().execute("UPDATE users SET avatar=? WHERE user_id=?", (filename, u["user_id"]))
    db().commit()
    flash("تم تحديث صورة البروفايل بنجاح!", "success")
    return redirect(url_for("profile_edit"))

@app.route("/profile/edit", methods=["GET", "POST"])
@login_required
def profile_edit():
    u = current_user()
    
    if request.method == "POST":
        action = request.form.get("action", "")
        
        if action == "change_name":
            new_name = request.form.get("username", "").strip()
            if not new_name or len(new_name) < 3:
                flash("الاسم يجب أن يكون 3 أحرف على الأقل.", "error")
            else:
                try:
                    db().execute("UPDATE users SET username=? WHERE user_id=?", (new_name, u["user_id"]))
                    db().commit()
                    flash("تم تحديث الاسم بنجاح!", "success")
                except Exception as e:
                    flash(f"خطأ: {e}", "error")
            return redirect(url_for("profile_edit"))
        
        elif action == "change_password":
            old_pw = request.form.get("old_password", "")
            new_pw = request.form.get("new_password", "")
            confirm_pw = request.form.get("confirm_password", "")
            if not check_password_hash(u["password_hash"], old_pw):
                flash("كلمة المرور القديمة خاطئة.", "error")
            elif len(new_pw) < 6:
                flash("كلمة المرور الجديدة يجب أن تكون 6 أحرف على الأقل.", "error")
            elif new_pw != confirm_pw:
                flash("كلمتا المرور غير متطابقتين.", "error")
            else:
                db().execute("UPDATE users SET password_hash=? WHERE user_id=?",
                             (generate_password_hash(new_pw), u["user_id"]))
                db().commit()
                flash("تم تحديث كلمة المرور بنجاح!", "success")
            return redirect(url_for("profile_edit"))
    
    body = (
        '<div class="container" style="max-width:600px">'
        '<div class="section-title">تعديل البروفايل</div>'
        '<a href="/dashboard" class="btn btn-ghost btn-sm" style="margin-bottom:20px">' + ico("arrow-left", 14) + ' رجوع</a>'
        
        # الآيدي (للتحويل)
        '<div class="card" style="margin-bottom:20px; text-align:center;">'
        '<form method="POST" action="/profile/upload_avatar" enctype="multipart/form-data">'
        + ring_or('<div style="width:110px; height:110px; margin:0 auto 16px; background:var(--bg2); border:3px solid var(--primary2); border-radius:50%; display:flex; align-items:center; justify-content:center; font-size:44px; font-weight:900; color:var(--primary2); overflow:hidden; box-shadow:0 0 20px rgba(99,102,241,0.4);">'
        + (f'<img src="/static/avatars/{u["avatar"]}" style="width:100%; height:100%; object-fit:cover;">' if u["avatar"] else str(u["username"][0].upper())) +
        '</div>', u["avatar"], u["username"], 110, u["user_id"], "margin:0 auto 16px;") +
        '<label class="btn btn-sm" style="cursor:pointer; display:inline-block; margin-bottom:16px;">'
        + ico("upload", 14) + ' تغيير الصورة'
        '<input type="file" name="avatar" accept="image/*" style="display:none;" onchange="this.form.submit()">'
        '</label>'
        '</form>'
        '<div style="font-size:13px; color:var(--muted); margin-bottom:8px;">آيديك (للتحويل)</div>'
        '<div style="display:flex; align-items:center; justify-content:center; gap:10px; background:var(--bg2); padding:14px; border-radius:12px;">'
        '<code style="font-size:22px; color:var(--primary2); font-weight:900;">' + str(u["custom_id"] or u["user_id"]) + '</code>'
        '<button onclick="copyText(\'' + str(u["custom_id"] or u["user_id"]) + '\', this)" class="btn btn-sm" style="padding:6px 12px;">' + ico("copy", 14) + ' نسخ</button>'
        '</div>'
        '<div style="font-size:11px; color:var(--muted); margin-top:8px;">أرسل هذا الآيدي لمن يريد تحويل رصيد لك</div>'
        '</div>'
        + _ring_picker_html(u) +
        
        # تعديل الاسم
        '<div class="card" style="margin-bottom:20px;">'
        '<h3 style="font-size:16px; margin-bottom:14px;">' + ico("user", 18) + ' تغيير الاسم</h3>'
        '<form method="POST">'
        '<input type="hidden" name="action" value="change_name">'
        '<div class="field"><label>اسم المستخدم الحالي</label>'
        '<input value="' + esc(u["username"]) + '" disabled style="opacity:0.6"></div>'
        '<div class="field"><label>الاسم الجديد</label>'
        '<input name="username" required placeholder="أدخل اسمك الجديد" minlength="3"></div>'
        '<button class="form-btn">حفظ الاسم</button>'
        '</form>'
        '</div>'
        
        # تعديل كلمة المرور
        '<div class="card" style="margin-bottom:20px;">'
        '<h3 style="font-size:16px; margin-bottom:14px;">' + ico("lock", 18) + ' تغيير كلمة المرور</h3>'
        '<form method="POST">'
        '<input type="hidden" name="action" value="change_password">'
        '<div class="field"><label>كلمة المرور الحالية</label>'
        '<input name="old_password" type="password" required></div>'
        '<div class="field"><label>كلمة المرور الجديدة</label>'
        '<input name="new_password" type="password" required minlength="6"></div>'
        '<div class="field"><label>تأكيد كلمة المرور</label>'
        '<input name="confirm_password" type="password" required minlength="6"></div>'
        '<button class="form-btn">تغيير كلمة المرور</button>'
        '</form>'
        '</div>'
        '</div>'
    )
    return page("profile_edit", body=body)


def detect_country_from_phone(phone):
    """يكتشف اسم الدولة وعلمها من كود الهاتف تلقائياً"""
    if not phone:
        return None, None
    clean = str(phone).replace("+", "").replace(" ", "").replace("-", "")
    if not clean or not clean.isdigit():
        return None, None
    
    # نبحث عن أطول كود يطابق بداية الرقم
    rows = db().execute("SELECT country, code, flag FROM buy_prices WHERE code IS NOT NULL AND code != ''").fetchall()
    # نرتب حسب طول الكود تنازلياً (الأطول أولاً)
    sorted_rows = sorted(rows, key=lambda x: len(str(x["code"])), reverse=True)
    
    for r in sorted_rows:
        code = str(r["code"])
        if clean.startswith(code):
            return r["country"], r["flag"]
    
    return None, None


@app.route("/sell/prices")
@login_required
def sell_prices():
    # البحث
    q = request.args.get("q", "").strip()
    
    if q:
        # البحث بالاسم أو الرمز
        prices = db().execute(
            "SELECT * FROM buy_prices WHERE country LIKE ? OR code LIKE ? OR CAST(code AS TEXT) LIKE ? ORDER BY country ASC",
            (f"%{q}%", f"%{q}%", f"%{q}%")
        ).fetchall()
    else:
        prices = db().execute("SELECT * FROM buy_prices ORDER BY country ASC").fetchall()
    
    total = db().execute("SELECT COUNT(*) c FROM buy_prices").fetchone()["c"]
    
    if not prices:
        cards = '<div class="empty" style="display:flex;flex-direction:column;align-items:center;gap:10px">'
        if q:
            cards += '<div>لا توجد نتائج لـ "' + esc(q) + '"</div>'
            cards += '<a href="/sell/prices" class="btn btn-sm">إعادة البحث</a>'
        else:
            cards += '<div>لا توجد أسعار محددة حالياً.</div>'
        cards += '</div>'
    else:
        cards = '<div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(240px,1fr));gap:12px;">'
        for p in prices:
            flag = p["flag"] if p["flag"] else ""
            code = p.get("code", "") if hasattr(p, "get") else ""

            if flag:
                flag_html = '<span style="font-size:32px; line-height:1;">' + flag + '</span>'
            else:
                flag_html = '<svg width="32" height="32" viewBox="0 0 24 24" fill="none" stroke="var(--primary2)" stroke-width="1.5"><circle cx="12" cy="12" r="10"/><line x1="2" y1="12" x2="22" y2="12"/><path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"/></svg>'

            code_html = '<div style="font-size:11px; color:var(--muted); direction:ltr; font-family:monospace;">+' + esc(code) + '</div>' if code else ""

            cards += '<div style="background:linear-gradient(135deg, var(--card) 0%, var(--card2) 100%); border:1px solid var(--border); border-radius:16px; padding:16px; display:flex; align-items:center; gap:14px;">'
            cards += '<div style="width:56px; height:56px; border-radius:14px; background:linear-gradient(135deg, rgba(99,102,241,0.1), rgba(6,182,212,0.1)); display:flex; align-items:center; justify-content:center; flex-shrink:0; border:2px solid rgba(99,102,241,0.3);">' + flag_html + '</div>'
            cards += '<div style="flex:1; min-width:0;">'
            cards += '<div style="font-weight:800; font-size:15px; color:var(--text); margin-bottom:4px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;">' + esc(p["country"]) + '</div>'
            cards += code_html
            cards += '</div>'
            cards += '<div style="text-align:left; flex-shrink:0;">'
            cards += '<div style="font-size:11px; color:var(--muted); margin-bottom:2px;">السعر</div>'
            cards += '<div style="font-size:20px; font-weight:900; color:var(--success); direction:ltr;">$' + f'{p["price"]:.2f}' + '</div>'
            cards += '</div>'
            cards += '</div>'
        cards += '</div>'
    body = (
        '<div class="container" style="max-width:600px">'
        '<div class="section-title" style="text-align:center">أسعار شراء الأرقام</div>'
        f'<div style="text-align:center;color:var(--muted);font-size:12px;margin-bottom:16px;">'
        f'({total} دولة متاحة' + (f' - نتائج البحث: {len(prices)}' if q else '') + ')'
        '</div>'
        '<a href="/sell" class="btn btn-ghost btn-sm" style="margin-bottom:16px">' + ico("arrow-left", 14) + ' رجوع</a>'
        
        # مربع البحث
        '<form method="GET" style="margin-bottom:16px">'
        '<div style="display:flex;gap:8px;align-items:center;background:var(--card);border:1px solid var(--border);border-radius:12px;padding:0 14px;">'
        '<div style="color:var(--muted)">' + ico("search", 18) + '</div>'
        f'<input type="text" name="q" value="{esc(q)}" placeholder="ابحث بالاسم أو الرمز (967، السعودية)..." '
        'style="flex:1;padding:14px 0;background:transparent;border:none;color:var(--text);font-family:inherit;font-size:14px;outline:none;">'
        '<button type="submit" class="btn btn-sm" style="padding:6px 14px;">بحث</button>'
        '</div>'
        '</form>'
        
        + cards +
        '</div>'
    )
    return page("sell_prices", body=body)



@app.route("/admin/buy-prices", methods=["GET", "POST"])
@admin_required
def admin_buy_prices():
    if request.method == "POST":
        action = request.form.get("action", "")
        
        if action == "add":
            country = request.form.get("country", "").strip()
            code = request.form.get("code", "").strip()
            try:
                price = float(request.form.get("price", "0"))
            except:
                price = 0
            flag = request.form.get("flag", "").strip()
            if country and price > 0:
                try:
                    db().execute("INSERT OR REPLACE INTO buy_prices(country, code, price, flag) VALUES(?,?,?,?)",
                                 (country, code, price, flag))
                    db().commit()
                    flash(f"تم حفظ {country} بسعر ${price:.2f}", "success")
                except Exception as e:
                    flash(f"خطأ: {e}", "error")
            else:
                flash("تأكد من إدخال الدولة والسعر", "error")
        
        elif action == "delete":
            country = request.form.get("country", "").strip()
            if country:
                db().execute("DELETE FROM buy_prices WHERE country=?", (country,))
                db().commit()
                flash(f"تم حذف {country}", "success")
        
        elif action == "bulk_add":
            bulk_text = request.form.get("bulk_text", "").strip()
            added = 0
            updated = 0
            errors = []
            for line_num, line in enumerate(bulk_text.split("\n"), 1):
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                # نفصل بـ | أو , أو ;
                import re as _re
                parts = _re.split(r'[|,;]', line, maxsplit=3)
                if len(parts) < 2:
                    errors.append(f"سطر {line_num}: صيغة خاطئة")
                    continue
                country = parts[0].strip()
                price_str = parts[1].strip().replace("$", "")
                code_str = parts[2].strip() if len(parts) > 2 else ""
                flag = parts[3].strip() if len(parts) > 3 else ""
                # لو الثالث فيه إيموجي (علم)، يبقى الكود فاضي والعلم هو parts[2]
                if code_str and not code_str.isdigit() and not code_str.startswith("+"):
                    flag = code_str
                    code_str = ""
                try:
                    price = float(price_str)
                    if price <= 0:
                        raise ValueError
                except:
                    errors.append(f"سطر {line_num}: سعر غير صالح ({price_str})")
                    continue
                if not country:
                    errors.append(f"سطر {line_num}: اسم الدولة فارغ")
                    continue
                # نضيف أو نحدث
                existing = db().execute("SELECT 1 FROM buy_prices WHERE country=?", (country,)).fetchone()
                if existing:
                    db().execute("UPDATE buy_prices SET price=?, code=?, flag=? WHERE country=?", (price, code_str, flag, country))
                    updated += 1
                else:
                    db().execute("INSERT INTO buy_prices(country, code, price, flag) VALUES(?,?,?,?)", (country, code_str, price, flag))
                    added += 1
            db().commit()
            msg = f"تم إضافة {added}، تحديث {updated}"
            if errors:
                msg += f" (أخطاء: {len(errors)})"
                for e in errors[:3]:
                    msg += f"\n• {e}"
            flash(msg, "success" if (added + updated) > 0 else "error")
        
        return redirect(url_for("admin_buy_prices"))
    
    prices = db().execute("SELECT * FROM buy_prices ORDER BY price DESC").fetchall()
    
    # بدل الجدول، هنرسم صفوف كـ div مباشرة عشان نتحكم في الأزرار
    rows_html = ""
    for p in prices:
        flag = p["flag"] if p["flag"] else "🌍"
        code = p["code"] if "code" in p.keys() and p["code"] else ""
        code_display = f'<div style="font-size:11px; color:#818cf8; font-family:monospace; direction:ltr;">+{esc(code)}</div>' if code else ''
        rows_html += (
            '<div style="background:linear-gradient(145deg, var(--card), var(--card2)); border:1px solid var(--border); border-radius:14px; padding:12px 14px; margin-bottom:10px; display:flex; align-items:center; gap:10px;">'
            f'<div style="width:48px; height:48px; display:flex; align-items:center; justify-content:center; font-size:28px; flex-shrink:0;">{flag}</div>'
            '<div style="flex:1; min-width:0;">'
            f'<div style="font-weight:800; font-size:15px; color:var(--text);">{esc(p["country"])}</div>'
            f'{code_display}'
            '</div>'
            f'<div style="text-align:left; flex-shrink:0; margin-left:6px;">'
            f'<div style="font-size:11px; color:var(--muted);">السعر</div>'
            f'<div style="font-size:16px; font-weight:900; color:var(--success); direction:ltr;">${p["price"]:.2f}</div>'
            '</div>'
            '<div style="display:flex; gap:6px; flex-shrink:0;">'
            # زر تعديل
            f'<button type="button" onclick="editBuyPrice(\'{esc(p["country"])}\', \'{esc(code)}\', {p["price"]}, \'{esc(p["flag"] or "")}\')" class="btn btn-sm" style="background:var(--primary2); padding:8px 10px; font-size:12px; display:flex; align-items:center; justify-content:center;" title="تعديل">'
            '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M11 4H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7"/><path d="M18.5 2.5a2.121 2.121 0 0 1 3 3L12 15l-4 1 1-4 9.5-9.5z"/></svg>'
            '</button>'
            # زر حذف
            f'<form method="POST" style="display:inline; margin:0;" onsubmit="return confirm(\'حذف {esc(p["country"])}؟\')">'
            f'<input type="hidden" name="action" value="delete">'
            f'<input type="hidden" name="country" value="{esc(p["country"])}">'
            '<button class="btn btn-sm" style="background:var(--danger); padding:8px 10px; font-size:12px;" title="حذف">'
            '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="3 6 5 6 21 6"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/></svg>'
            '</button>'
            '</form>'
            '</div>'
            '</div>'
        )
    
    if not rows_html:
        rows_html = '<div style="text-align:center;color:var(--muted);padding:20px;">لا توجد أسعار محددة</div>'
    
    body = (
        '<div class="container" style="max-width:800px">'
        '<div class="section-title">أسعار شراء الأرقام</div>'
        '<a href="/admin" class="btn btn-ghost btn-sm" style="margin-bottom:20px">' + ico("arrow-left", 14) + ' رجوع</a>'
        '<p style="color:var(--muted);font-size:13px;margin-bottom:20px">هذه الأسعار ستظهر للمستخدمين في صفحة "بيع رقم". كل رقم يبيعونه، سيدفع لهم المتجر هذا المبلغ.</p>'
        
        '<div class="card" style="margin-bottom:24px;border-color:var(--primary)">'
        '<h3 style="font-size:16px;margin-bottom:14px">' + ico("upload", 18) + ' استيراد جماعي (كل الدول مرة واحدة)</h3>'
        '<p style="color:var(--muted);font-size:12px;margin-bottom:12px">اكتب كل سطر: <code style="background:var(--bg2);padding:2px 6px;border-radius:4px;font-size:11px">اسم الدولة | السعر | العلم(اختياري)</code></p>'
        '<form method="POST" style="display:flex;flex-direction:column;gap:10px">'
        '<input type="hidden" name="action" value="bulk_add">'
        '<textarea name="bulk_text" placeholder="اليمن | 0.50 | 🇾🇪\nالسعودية | 1.00 | 🇸🇦\nمصر | 0.30 | 🇪🇬\nأمريكا | 1.50 | 🇺🇸" required rows="8" style="padding:12px;background:var(--bg2);color:var(--text);border:1px solid var(--border);border-radius:10px;font-family:monospace;font-size:13px;direction:ltr;text-align:left;resize:vertical"></textarea>'
        '<button class="btn" style="padding:14px;font-size:15px;width:100%">' + ico("check", 18) + ' استيراد جميع الدول</button>'
        '</form>'
        '</div>'
        
        '<div class="card" style="margin-bottom:24px">'
        '<h3 style="font-size:16px;margin-bottom:14px">' + ico("edit", 18) + ' إضافة / تعديل سعر (واحد)'
        '<form method="POST" style="display:flex;flex-direction:column;gap:10px">'
        '<input type="hidden" name="action" value="add">'
        '<input name="country" placeholder="اسم الدولة (مثلاً: اليمن)" required style="padding:14px;background:var(--bg2);color:var(--text);border:1px solid var(--border);border-radius:10px;font-size:15px;width:100%">'
        '<input name="code" placeholder="كود الدولة (مثلاً: 967)" style="padding:14px;background:var(--bg2);color:var(--text);border:1px solid var(--border);border-radius:10px;font-size:15px;width:100%;direction:ltr;text-align:left">'
        '<input name="flag" placeholder="علم (🇾🇪)" style="padding:14px;background:var(--bg2);color:var(--text);border:1px solid var(--border);border-radius:10px;text-align:center;font-size:20px;width:100%">'
        '<input name="price" type="number" step="0.01" min="0.01" placeholder="السعر ($)" required style="padding:14px;background:var(--bg2);color:var(--text);border:1px solid var(--border);border-radius:10px;direction:ltr;font-size:15px;width:100%">'
        '<button class="btn" style="padding:14px;font-size:15px;width:100%">' + ico("check", 18) + ' حفظ السعر</button>'
        '</form>'
        '</div>'
        
        '<div style="display:flex;flex-direction:column;gap:8px;">'
        + rows_html +
        '</div>'
        '</div>'
    )
    # إضافة JavaScript لدالة التعديل
    body += """
    <script>
    function editBuyPrice(country, code, price, flag) {{
        var newCountry = prompt('اسم الدولة:', country);
        if (newCountry === null) return;
        var newCode = prompt('كود الدولة (مثلاً 967):', code || '');
        if (newCode === null) return;
        var newPrice = prompt('السعر بالدولار:', price);
        if (newPrice === null) return;
        var newFlag = prompt('علم الدولة (إيموجي):', flag || '');
        if (newFlag === null) return;
        
        var form = document.createElement('form');
        form.method = 'POST';
        form.innerHTML = '<input type="hidden" name="action" value="add">' +
                         '<input type="hidden" name="country" value="' + newCountry + '">' +
                         '<input type="hidden" name="code" value="' + newCode + '">' +
                         '<input type="hidden" name="price" value="' + newPrice + '">' +
                         '<input type="hidden" name="flag" value="' + newFlag + '">';
        document.body.appendChild(form);
        form.submit();
    }}
    </script>
    """
    return page("admin_buy_prices", body=body)




# ============================================================
# عرض كلمة سر 2FA
# ============================================================
@app.route("/admin/view_2fa/<int:nid>")
@admin_required
def admin_view_2fa(nid):
    n = db().execute("SELECT * FROM numbers WHERE id=?", (nid,)).fetchone()
    if not n:
        flash("الرقم غير موجود.", "error")
        return redirect(url_for("admin_pending_sellers"))
        
    pass_to_show = n["two_fa_password"] or (str(n["last_code"]).replace("2FA:", "") if n["last_code"] and str(n["last_code"]).startswith("2FA:") else "غير معروفة")
    
    body = f"""
    <div class="container" style="max-width:600px; margin-top:40px;">
      <div class="card" style="text-align:center; padding:40px 20px; border:2px solid var(--success);">
        <div style="margin-bottom:20px; display:flex; justify-content:center;">
          <div style="width:80px; height:80px; background:linear-gradient(135deg, rgba(16,185,129,0.2), rgba(99,102,241,0.2)); border-radius:50%; display:flex; align-items:center; justify-content:center; border:2px solid var(--success); box-shadow:0 0 30px rgba(16,185,129,0.3);">
            <svg width="40" height="40" viewBox="0 0 24 24" fill="none" stroke="var(--success)" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round">
              <rect x="3" y="11" width="18" height="11" rx="2" ry="2"/>
              <path d="M7 11V7a5 5 0 0 1 10 0v4"/>
              <circle cx="12" cy="16" r="1.5" fill="var(--success)"/>
            </svg>
          </div>
        </div>
        <h2 style="color:var(--success); margin-bottom:10px;">كلمة سر التحقق بخطوتين</h2>
        <p style="color:var(--muted); margin-bottom:30px;">للرقم: {esc(n['phone'])}</p>
        
        <div style="background:var(--bg2); border:2px dashed var(--primary2); border-radius:16px; padding:20px; margin-bottom:20px;">
          <div style="font-size:13px; color:var(--muted); margin-bottom:10px;">الكلمة المحفوظة</div>
          <div style="display:flex; align-items:center; justify-content:center; gap:15px; flex-wrap:wrap;">
            <code style="font-size:24px; font-weight:900; color:var(--primary2); letter-spacing:2px;">{pass_to_show}</code>
            <button onclick="copyText('{pass_to_show}', this)" class="btn" style="background:var(--success); color:#fff; padding:10px 20px;">
              {ico("copy", 18)} نسخ
            </button>
          </div>
        </div>
        
        <a href="/admin/pending_sellers" class="btn" style="width:100%; background:var(--gradient);">العودة للأرقام المعلقة</a>
      </div>
    </div>
    """
    return page("admin_view_2fa", body=body)


# =================== صفحة أرقامي قيد المراجعة ===================
@app.route("/my/pending-sales")
@login_required
def my_pending_sales():
    u = current_user()
    items = []
    
    try:
        rows = db().execute("""
            SELECT pb.amount, pb.created_at, n.phone, n.country
            FROM pending_balance pb
            INNER JOIN numbers n ON n.id = pb.number_id
            WHERE pb.user_id = ? AND n.phone IS NOT NULL AND n.phone != ''
            ORDER BY pb.created_at DESC
        """, (u["user_id"],)).fetchall()
        
        from datetime import datetime
        now = datetime.now()
        for r in rows:
            try:
                created = datetime.strptime(r["created_at"], "%Y-%m-%d %H:%M:%S")
                elapsed = (now - created).total_seconds() / 3600
                remaining = max(0, 24 - elapsed)
            except Exception:
                remaining = 24
            items.append({
                "phone": r["phone"],
                "country": r["country"] or "—",
                "amount": float(r["amount"] or 0),
                "remaining": remaining,
            })
    except Exception as e:
        print(f"[ERROR in my_pending_sales] {e}")

    cards_html = ""
    if not items:
        cards_html = '<div style="text-align:center;padding:30px;color:var(--muted);">لا توجد أرقام قيد المراجعة حالياً.</div>'
    else:
        for idx, i in enumerate(items):
            color = "#10b981" if i["remaining"] <= 0 else "#f59e0b"
            bg_gradient = "rgba(16,185,129,0.08)" if i["remaining"] <= 0 else "rgba(245,158,11,0.08)"
            border_color = "rgba(16,185,129,0.3)" if i["remaining"] <= 0 else "rgba(245,158,11,0.3)"
            time_text = "جاري تحويل الرصيد..." if i["remaining"] <= 0 else str(int(i['remaining'])) + " ساعة متبقية"
            anim_delay = f"animation-delay: {idx * 0.1}s;"
            pulse_class = "pulse-anim" if i["remaining"] > 0 else ""
            cards_html += f'''<div class="pending-card" style="background:linear-gradient(145deg, var(--card) 0%, var(--card2) 100%);border:1px solid {border_color};border-radius:16px;padding:18px;margin-bottom:14px;position:relative;overflow:hidden;box-shadow:0 4px 16px rgba(0,0,0,0.25);animation:slideInUp 0.5s ease forwards;opacity:0;{anim_delay}">
                <div style="display:flex;justify-content:space-between;align-items:center;background:{bg_gradient};padding:12px 14px;border-radius:12px;border:1px solid {border_color};position:relative;z-index:1;">
                    <div style="font-family:monospace;font-size:15px;color:#a5b4fc;direction:ltr;font-weight:800;letter-spacing:0.5px;">{esc(i['phone'])}</div>
                    <div style="font-size:12px;color:var(--muted);background:rgba(255,255,255,0.05);padding:4px 10px;border-radius:20px;">{esc(i['country'])}</div>
                </div>
                <div style="display:flex;justify-content:space-between;align-items:center;margin-top:12px;position:relative;z-index:1;">
                    <div class="{pulse_class}" style="display:flex;align-items:center;gap:6px;font-size:12px;color:{color};font-weight:800;">{time_text}</div>
                    <div style="font-size:20px;font-weight:900;color:#10b981;direction:ltr;">${i['amount']:.2f}</div>
                </div>
            </div>'''
    body = '<div class="container" style="max-width:600px">'
    body += '<div class="section-title">أرقامي قيد المراجعة</div>'
    body += '<a href="/dashboard" class="btn btn-ghost btn-sm" style="margin-bottom:20px">' + ico("arrow-left", 14) + ' رجوع للحساب</a>'
    body += '<div class="card" style="margin-bottom:20px;border:1px solid rgba(245,158,11,0.4);background:rgba(245,158,11,0.05);">'
    body += '<div style="display:flex;align-items:center;gap:10px;color:#f59e0b;font-weight:900;font-size:15px;margin-bottom:8px;">' + ico("warning", 20) + ' ملاحظة هامة</div>'
    body += '<div style="font-size:13px;line-height:1.7;opacity:0.9;">يتم مراجعة الأرقام التي قمت ببيعها للتأكد من عدم وجود جلسات أخرى عليها. بمجرد التأكد، سيتم إضافة المبلغ إلى رصيدك تلقائياً خلال 24 ساعة كحد أقصى.</div>'
    body += '</div>'
    body += '<div style="font-size:16px;font-weight:900;margin-bottom:12px;">سجل الأرقام المعلقة (' + str(len(items)) + ')</div>'
    body += '</div>'
    
    # إضافة تأثيرات CSS
    body += cards_html
    body += """
    <style>
    @keyframes slideInUp {
        from { opacity: 0; transform: translateY(20px); }
        to { opacity: 1; transform: translateY(0); }
    }
    @keyframes pulse {
        0%, 100% { opacity: 1; }
        50% { opacity: 0.6; }
    }
    .pulse-anim {
        animation: pulse 1.5s ease-in-out infinite;
    }
    .pending-card:hover {
        transform: translateY(-2px);
        box-shadow: 0 8px 24px rgba(99,102,241,0.15);
        transition: all 0.3s;
    }
    </style>
    """
    
    return page("my_pending_sales", body=body)
# ===================================================================


# ============================================================
# النسخ الاحتياطي التلقائي (خلفية)
# ============================================================
BACKUP_DIR = os.path.join(BASE_DIR, "backups", "auto")
os.makedirs(BACKUP_DIR, exist_ok=True)

import threading
_backup_lock = threading.Lock()
_last_backup_time = 0
_backup_timer = None

def _create_zip_backup_internal():
    """دالة مساعدة: تنشئ ZIP كامل وترجع (ok, path)"""
    try:
        import zipfile
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        temp_db = os.path.join(BACKUP_DIR, "_temp_" + ts + ".db")
        src = sqlite3.connect(DB_PATH, timeout=30)
        dst = sqlite3.connect(temp_db)
        with dst:
            src.backup(dst)
        dst.close()
        src.close()
        
        bak_file = os.path.join(BACKUP_DIR, "matari_event_" + ts + ".zip")
        with zipfile.ZipFile(bak_file, 'w', zipfile.ZIP_DEFLATED) as zf:
            zf.write(temp_db, "matari.db")
            if os.path.exists(os.path.join(BASE_DIR, "web.py")):
                zf.write(os.path.join(BASE_DIR, "web.py"), "web.py")
            static_dir = os.path.join(BASE_DIR, "static")
            if os.path.exists(static_dir):
                for root, dirs, files in os.walk(static_dir):
                    for file in files:
                        full_path = os.path.join(root, file)
                        rel_path = os.path.relpath(full_path, BASE_DIR)
                        zf.write(full_path, rel_path)
        try: os.remove(temp_db)
        except: pass
        log.info("ZIP للحدث تم إنشاؤه: %s", bak_file)
        return True, bak_file
    except Exception as e:
        log.error(f"فشل ZIP للحدث: {e}")
        return False, str(e)

def _backup_bot_creds():
    """التوكن والآيدي: من متغيرات البيئة أولاً، ثم من إعدادات الموقع، ثم الافتراضي."""
    token = os.environ.get("BACKUP_BOT_TOKEN") or ""
    chat_id = os.environ.get("BACKUP_CHAT_ID") or ""
    if not token or not chat_id:
        try:
            with app.app_context():
                token = token or get_setting("BACKUP_BOT_TOKEN", "") or ""
                chat_id = chat_id or get_setting("BACKUP_CHAT_ID", "") or ""
        except Exception:
            pass
    if not token:
        token = DEFAULT_SETTINGS.get("BACKUP_BOT_TOKEN", "")
    if not chat_id:
        chat_id = DEFAULT_SETTINGS.get("BACKUP_CHAT_ID", "")
    return token, chat_id


def _backup_send_ok(bak_file, caption="نسخة احتياطية جديدة"):
    """يرسل الملف ويتحقق من رد تيليجرام فعلياً. يرجع (True/False, الرسالة)."""
    import requests
    token, chat_id = _backup_bot_creds()
    if not token or not chat_id or "ضع_" in token:
        msg = "BACKUP_BOT_TOKEN أو BACKUP_CHAT_ID غير مهيأ"
        log.warning("[BACKUP] %s", msg)
        return False, msg
    size = os.path.getsize(bak_file)
    if size > 49 * 1024 * 1024:
        msg = "حجم النسخة %d MB أكبر من حد تيليجرام (50MB)" % (size // (1024 * 1024))
        log.warning("[BACKUP] %s", msg)
        return False, msg
    try:
        with open(bak_file, "rb") as f:
            r = requests.post(
                "https://api.telegram.org/bot%s/sendDocument" % token,
                data={"chat_id": chat_id, "caption": caption + " - " + os.path.basename(bak_file)},
                files={"document": f}, timeout=180)
        body = {}
        try:
            body = r.json()
        except Exception:
            pass
        if r.ok and body.get("ok"):
            log.info("[BACKUP] تم إرسال %s إلى تيليجرام", os.path.basename(bak_file))
            return True, "تم الإرسال"
        msg = "رفض تيليجرام الإرسال (%s): %s" % (r.status_code, str(body.get("description", ""))[:200])
        log.warning("[BACKUP] %s", msg)
        return False, msg
    except Exception as e:
        # نخفي التوكن من رسالة الخطأ لأنها تحتوي الرابط كامل
        text = str(e).replace(token, "***")
        log.warning("[BACKUP] فشل الإرسال: %s", text)
        return False, text


def _send_backup_to_telegram(bak_file):
    """يرسل ملف النسخة إلى تيليجرام في الخلفية، ويسجل النتيجة الحقيقية."""
    try:
        _backup_send_ok(bak_file)
    except Exception as e:
        log.warning("[BACKUP] خطأ غير متوقع: %s", str(e).replace(os.environ.get("BACKUP_BOT_TOKEN") or "@@", "***")[:300])


def _delayed_backup_sender():
    """دالة داخلية تنتظر 5 ثواني قبل إرسال النسخة (حماية من إغراق البوت)."""
    import time as _time
    global _last_backup_time
    _time.sleep(5)  # انتظار 5 ثواني فقط
    with _backup_lock:
        # لو حصل حدث جديد خلال الـ 5 ثواني، نلغي الإرسال ده وننتظر الحدث الجديد
        if _time.time() - _last_backup_time < 5:
            return
    # استدعاء دالة النسخ (التي تُنشئ ZIP) ثم إرساله
    ok, bak_file = _create_zip_backup_internal()
    if ok:
        _send_backup_to_telegram(bak_file)


def make_safe_backup():
    """ينشئ نسخة احتياطية ZIP كاملة (DB + web.py + static)"""
    global _last_backup_time, _backup_timer
    with _backup_lock:
        _last_backup_time = __import__("time").time()
        if _backup_timer:
            _backup_timer.cancel()
        _backup_timer = threading.Timer(5, _delayed_backup_sender)
        _backup_timer.daemon = True
        _backup_timer.start()
    
    try:
        import zipfile, shutil
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        
        # 1. نسخة آمنة من DB (في ملف مؤقت)
        temp_db = os.path.join(BACKUP_DIR, "_temp_" + ts + ".db")
        src = sqlite3.connect(DB_PATH, timeout=30)
        dst = sqlite3.connect(temp_db)
        with dst:
            src.backup(dst)
        dst.close()
        src.close()
        
        # 2. إنشاء ZIP
        bak_file = os.path.join(BACKUP_DIR, "matari_store_" + ts + ".zip")
        with zipfile.ZipFile(bak_file, 'w', zipfile.ZIP_DEFLATED) as zf:
            zf.write(temp_db, "matari.db")
            if os.path.exists(os.path.join(BASE_DIR, "web.py")):
                zf.write(os.path.join(BASE_DIR, "web.py"), "web.py")
            static_dir = os.path.join(BASE_DIR, "static")
            if os.path.exists(static_dir):
                for root, dirs, files in os.walk(static_dir):
                    for file in files:
                        full_path = os.path.join(root, file)
                        rel_path = os.path.relpath(full_path, BASE_DIR)
                        zf.write(full_path, rel_path)
        
        # حذف ملف DB المؤقت
        try: os.remove(temp_db)
        except: pass
        
        log.info("نسخة احتياطية ZIP تم إنشاؤها: %s", bak_file)
        
        # مسح النسخ القديمة (نحتفظ بآخر 10 نسخ فقط)
        files = sorted([f for f in os.listdir(BACKUP_DIR) if f.endswith(".zip")])
        if len(files) > 10:
            for old in files[:-10]:
                try: os.remove(os.path.join(BACKUP_DIR, old))
                except: pass
        return True, bak_file
    except Exception as e:
        log.error("فشل النسخ الاحتياطي: %s", e)
        return False, str(e)

def daily_backup_worker():
    """Thread يشتغل كل 24 ساعة لعمل نسخة."""
    import time as _time
    _time.sleep(10) # انتظار بدء السيرفر
    while True:
        try:
            make_safe_backup()
        except: pass
        _time.sleep(86400) # 24 ساعة

# إضافة المسار لتحميل النسخ على الهاتف
@app.route("/admin/backup/auto_download")
@admin_required
def admin_backup_auto_download():
    ok, res = make_safe_backup()
    if not ok:
        flash("فشل إنشاء النسخة: " + str(res), "error")
        return redirect(url_for("admin_settings"))
    from flask import send_file
    return send_file(res, as_attachment=True, download_name="matari_store_backup.db")

# ============================================================
# التهيئة والتشغيل (يعمل مع gunicorn على Render وكذلك مع python web.py)
# ============================================================
def ensure_schema():
    """تتأكد من وجود جميع الأعمدة والجداول المطلوبة، وتضيف أي ناقص تلقائياً.
    تشتغل في كل مرة يقوم فيها التطبيق (Restart)، بدون الاعتماد على auto_fix_db."""
    try:
        con = sqlite3.connect(DB_PATH, timeout=30)
        con.row_factory = sqlite3.Row
        
        # قائمة بكل الجداول والأعمدة المطلوبة
        needed_columns = [
            # جدول users
            ("users", "avatar", "TEXT"),
            ("users", "captcha_passed", "INTEGER DEFAULT 0"),
            ("users", "last_bonus", "TEXT"),
            ("users", "total_spent", "REAL DEFAULT 0"),
            ("users", "bad_coupons", "INTEGER DEFAULT 0"),
            ("users", "referral_earnings", "REAL DEFAULT 0.0"),
            ("users", "custom_id", "TEXT"),
            # جدول numbers
            ("numbers", "seen_by_buyer", "INTEGER DEFAULT 0"),
            ("numbers", "request_time", "TEXT"),
            ("numbers", "two_fa_password", "TEXT"),
            ("numbers", "is_premium", "INTEGER DEFAULT 0"),
            ("numbers", "paid_price", "REAL"),
            ("numbers", "session_string", "TEXT"),
            ("numbers", "last_code", "TEXT"),
            # جدول ticket_messages
            ("ticket_messages", "is_read", "INTEGER DEFAULT 0"),
            # جدول announcements - الأعمدة المهمة
            ("announcements", "text_color", "TEXT DEFAULT '#e8e8f5'"),
            ("announcements", "font_size", "TEXT DEFAULT '15px'"),
            ("announcements", "icon", "TEXT DEFAULT 'bell'"),
            ("announcements", "icon_name", "TEXT DEFAULT 'bell'"),
            ("announcements", "is_active", "INTEGER DEFAULT 1"),
            ("announcements", "btn_text", "TEXT DEFAULT ''"),
            ("announcements", "btn_url", "TEXT DEFAULT ''"),
            # جدول buy_prices
            ("buy_prices", "code", "TEXT DEFAULT ''"),
            ("buy_prices", "flag", "TEXT DEFAULT ''"),
        ]
        
        added = 0
        for table, col, decl in needed_columns:
            try:
                cols = [r[1] for r in con.execute(f"PRAGMA table_info({table})")]
                if not cols:
                    # الجدول مش موجود، نتخطاه (init_db هتنشئه)
                    continue
                if col not in cols:
                    con.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
                    added += 1
                    log.info(f"[ENSURE-SCHEMA] added {table}.{col}")
            except sqlite3.OperationalError as e:
                log.warning(f"[ENSURE-SCHEMA] error on {table}.{col}: {e}")
        
        # إنشاء جداول ناقصة
        con.execute("CREATE TABLE IF NOT EXISTS pending_sellers (number_id INTEGER, user_id INTEGER, created_at TEXT)")
        con.execute("CREATE TABLE IF NOT EXISTS pending_balance (user_id INTEGER, amount REAL, number_id INTEGER, created_at TEXT)")
        con.execute("CREATE TABLE IF NOT EXISTS code_logs (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, number_id INTEGER, phone TEXT, code TEXT, platform TEXT, created_at TEXT DEFAULT (datetime('now')))")
        
        con.commit()
        con.close()
        
        if added > 0:
            log.info(f"[ENSURE-SCHEMA] Fixed {added} columns.")
        else:
            log.info("[ENSURE-SCHEMA] Database is up to date.")
        return True
    except Exception as e:
        log.exception(f"[ENSURE-SCHEMA] Fatal error: {e}")
        return False


# ============================================================
# الإصلاح الذاتي للمخطط (Self-Healing Schema) + إدارة قاعدة البيانات
# ============================================================
# تعمل: عند التشغيل (bootstrap_database) + قبل كل طلب إذا تغير ملف الداتابيز
# (مثلاً بعد استعادة نسخة قديمة) — وتعمل بنفس الطريقة مع Flask dev و Gunicorn.
# لا تحذف أي بيانات أبداً. كل عملية إعادة بناء تأخذ نسخة احتياطية أولاً وتتم داخل transaction.
_SCHEMA_LOCK = threading.RLock()
_schema_sig_seen = None
_pending_features = []
_last_heal_report = {"at": None, "ok": None, "actions": [], "warnings": []}
_db_last_action = {"title": "", "ok": None, "lines": []}

_SQL_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_SQL_TYPES = ("TEXT", "INTEGER", "REAL", "NUMERIC", "BLOB")

# جداول النظام الجديدة (تُنشأ تلقائياً من الإصلاح الذاتي)
META_SCHEMA = """
CREATE TABLE IF NOT EXISTS db_changelog(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  action TEXT NOT NULL,
  table_name TEXT,
  column_name TEXT,
  details TEXT,
  source TEXT DEFAULT 'system',
  created_at TEXT DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS feature_registry(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  feature_name TEXT NOT NULL,
  table_name TEXT,
  column_name TEXT,
  status TEXT DEFAULT 'active',
  created_at TEXT DEFAULT (datetime('now'))
);
"""

# أعمدة يحتاجها الكود ولم تكن في تعريف SCHEMA القديم (تُضاف لو ناقصة)
EXTRA_COLUMNS = [
    ("users", "telegram_id", "INTEGER"),
    ("numbers", "hidden_for_buyer", "INTEGER DEFAULT 0"),
    ("users", "avatar", "TEXT"),
    ("users", "captcha_passed", "INTEGER DEFAULT 0"),
    ("users", "last_bonus", "TEXT"),
    ("users", "total_spent", "REAL DEFAULT 0"),
    ("users", "bad_coupons", "INTEGER DEFAULT 0"),
    ("users", "referral_earnings", "REAL DEFAULT 0.0"),
    ("users", "custom_id", "TEXT"),
    ("numbers", "seen_by_buyer", "INTEGER DEFAULT 0"),
    ("numbers", "request_time", "TEXT"),
    ("numbers", "two_fa_password", "TEXT"),
    ("numbers", "is_premium", "INTEGER DEFAULT 0"),
    ("numbers", "paid_price", "REAL"),
    ("numbers", "session_string", "TEXT"),
    ("numbers", "last_code", "TEXT"),
    ("ticket_messages", "is_read", "INTEGER DEFAULT 0"),
    ("announcements", "text_color", "TEXT DEFAULT '#e8e8f5'"),
    ("announcements", "font_size", "TEXT DEFAULT '15px'"),
    ("announcements", "icon", "TEXT DEFAULT 'bell'"),
    ("announcements", "icon_name", "TEXT DEFAULT 'bell'"),
    ("announcements", "btn_text", "TEXT DEFAULT ''"),
    ("announcements", "btn_url", "TEXT DEFAULT ''"),
    ("buy_prices", "code", "TEXT DEFAULT ''"),
    ("buy_prices", "flag", "TEXT DEFAULT ''"),
]

# الميزات المعروفة في الموقع (تُسجَّل تلقائياً في feature_registry)
REGISTERED_FEATURES = [
    ("الإشعارات", "announcements", None),
    ("زر الإشعار - الرابط", "announcements", "btn_url"),
    ("زر الإشعار - النص", "announcements", "btn_text"),
    ("مراقبة الأكواد", "code_logs", None),
    ("أسعار الشراء", "buy_prices", None),
    ("سجل تغييرات قاعدة البيانات", "db_changelog", None),
    ("سجل الميزات", "feature_registry", None),
    ("النسخ الاحتياطي", None, None),
]


def register_feature(feature_name, table_name=None, column_name=None):
    """ديكوريتور: يسجل الميزة في feature_registry تلقائياً عند التهيئة القادمة.
    مثال:  @register_feature("الكوبونات", "coupons")"""
    def deco(fn):
        _pending_features.append((feature_name, table_name, column_name))
        return fn
    return deco


def _qid(name):
    """اقتباس اسم الجدول/العمود لـ SQL (يهرب علامات التنصيص)."""
    return '"' + str(name).replace('"', '""') + '"'


def _validate_ident(name):
    if not _SQL_IDENT.match(str(name or "")):
        return "اسم غير صالح: '%s' (حروف إنجليزية وأرقام و _ فقط، ويبدأ بحرف)" % (name or "")
    if str(name).lower().startswith("sqlite_"):
        return "الأسماء التي تبدأ بـ sqlite_ محجوزة"
    return None


def _table_cols(con, name):
    rows = con.execute("PRAGMA table_info(%s)" % _qid(name)).fetchall()
    return [{"name": r[1], "type": (r[2] or "").upper(), "notnull": int(r[3]),
             "dflt": r[4], "pk": int(r[5])} for r in rows]


def _norm_dflt(v):
    """توحيد القيمة الافتراضية للمقارنة ('0' و 0.0 و "0" تعتبر متساوية)."""
    if v is None:
        return None
    s = str(v).strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "'\"":
        s = s[1:-1]
    try:
        return float(s)
    except ValueError:
        return s.upper()


def _column_decl(col):
    """تعريف العمود لـ ALTER TABLE ADD COLUMN (SQLite لا تقبل افتراضيات ديناميكية)."""
    parts = [col["type"] or "TEXT"]
    warn = None
    dflt = col["dflt"]
    if dflt is not None:
        d = str(dflt).strip()
        if d.startswith("(") or d.upper() in ("CURRENT_TIMESTAMP", "CURRENT_DATE", "CURRENT_TIME"):
            warn = "افتراضي ديناميكي (%s) لا يُضاف عبر ALTER — تُرك العمود بدون افتراضي" % d
        else:
            parts.append("DEFAULT " + d)
            if col["notnull"]:
                parts.append("NOT NULL")
    elif col["notnull"]:
        warn = "عمود NOT NULL بدون افتراضي — أُضيف بدون NOT NULL"
    return " ".join(parts), warn


def _sql_literal(value):
    v = (value or "").strip()
    if not v:
        return None
    if re.match(r"^-?\d+(\.\d+)?$", v):
        return v
    return "'" + v.replace("'", "''") + "'"


def _db_file_signature():
    try:
        st = os.stat(DB_PATH)
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def _reference_schema():
    """يبني المخطط المرجعي من SCHEMA داخل ذاكرة مؤقتة (بدون لمس الداتابيز)."""
    mem = sqlite3.connect(":memory:")
    try:
        mem.executescript(SCHEMA)
        tables = {}
        names = [r[0] for r in mem.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY rowid")]
        for name in names:
            sql = mem.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()[0]
            tables[name] = {"sql": sql, "cols": _table_cols(mem, name)}
        indexes = [(r[0], r[1]) for r in mem.execute(
            "SELECT tbl_name, sql FROM sqlite_master WHERE type='index' AND sql IS NOT NULL")]
        return tables, indexes
    finally:
        mem.close()


def _col_drift(rc, hc):
    """يرجع سبب الاختلاف بين عمود المرجع والعمود الفعلي، أو None لو متطابقين."""
    if rc["type"] != hc["type"]:
        return "النوع %s ≠ %s" % (hc["type"] or "-", rc["type"] or "-")
    if bool(rc["notnull"]) != bool(hc["notnull"]):
        return "NOT NULL مختلف"
    if bool(rc["pk"]) != bool(hc["pk"]):
        return "المفتاح الأساسي مختلف"
    if _norm_dflt(rc["dflt"]) != _norm_dflt(hc["dflt"]):
        return "القيمة الافتراضية %s ≠ %s" % (hc["dflt"], rc["dflt"])
    return None


def _backup_db_file(tag):
    """نسخة احتياطية من ملف الداتابيز قبل أي إعادة بناء."""
    os.makedirs(BACKUP_DIR, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = os.path.join(BACKUP_DIR, "pre_%s_%s.db" % (tag, ts))
    src = sqlite3.connect(DB_PATH, timeout=30)
    dst = sqlite3.connect(path)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    _prune_files(BACKUP_DIR, "pre_", ".db", keep=10)
    return path


def _prune_files(folder, prefix, suffix, keep):
    try:
        files = sorted(f for f in os.listdir(folder) if f.startswith(prefix) and f.endswith(suffix))
        for old in files[:-keep] if keep else files:
            try:
                os.remove(os.path.join(folder, old))
            except OSError:
                pass
    except OSError:
        pass


def _changelog(con, action, table=None, column=None, details="", source="system"):
    try:
        con.execute("INSERT INTO db_changelog(action, table_name, column_name, details, source) "
                    "VALUES(?,?,?,?,?)", (action, table, column, str(details)[:500], source))
    except sqlite3.OperationalError as e:
        log.warning("[SELF-HEAL] تعذر كتابة سجل التغييرات: %s", e)


def _heal_record(con, report, action, table, column, details):
    msg = "%s: %s%s — %s" % (action, table, ("." + column) if column else "", details)
    report["actions"].append(msg)
    log.info("[SELF-HEAL] %s", msg)
    _changelog(con, action, table, column, details, source="self_heal")


def _heal_warn(report, msg):
    report["warnings"].append(msg)
    log.warning("[SELF-HEAL] %s", msg)


def _rebuild_table(con, tname, ref, ref_indexes, report):
    """يعيد بناء جدول بالتعريف المرجعي مع نقل كل البيانات. داخل transaction: أي خطأ = تراجع كامل."""
    tmp = "_heal_old_" + tname
    old_cols = _table_cols(con, tname)
    old_names = {c["name"] for c in old_cols}
    old_idx = [(r[0], r[1]) for r in con.execute(
        "SELECT name, sql FROM sqlite_master WHERE type='index' AND tbl_name=? AND sql IS NOT NULL",
        (tname,)).fetchall()]
    ref_idx_sql = [sql for tbl, sql in ref_indexes if tbl == tname]

    con.commit()
    con.execute("PRAGMA legacy_alter_table=ON")   # حتى لا تتغير مراجع المفاتيح في الجداول الأخرى
    try:
        con.execute("BEGIN IMMEDIATE")
        for iname, _sql in old_idx:
            con.execute("DROP INDEX IF EXISTS %s" % _qid(iname))
        con.execute("ALTER TABLE %s RENAME TO %s" % (_qid(tname), _qid(tmp)))
        con.execute(ref["sql"])
        new_names = [c["name"] for c in _table_cols(con, tname)]
        for oc in old_cols:
            if oc["name"] not in new_names:
                decl, warn = _column_decl(oc)
                con.execute("ALTER TABLE %s ADD COLUMN %s %s" % (_qid(tname), _qid(oc["name"]), decl))
                new_names.append(oc["name"])
                if warn:
                    _heal_warn(report, "%s.%s: %s" % (tname, oc["name"], warn))
        common = [n for n in new_names if n in old_names]
        cl = ", ".join(_qid(n) for n in common)
        con.execute("INSERT INTO %s (%s) SELECT %s FROM %s" % (_qid(tname), cl, cl, _qid(tmp)))
        con.execute("DROP TABLE %s" % _qid(tmp))
        for _name, sql in old_idx:
            try:
                con.execute(sql)
            except sqlite3.OperationalError:
                pass
        for sql in ref_idx_sql:
            try:
                con.execute(sql)
            except sqlite3.OperationalError:
                pass
        con.commit()
        _heal_record(con, report, "rebuild_table", tname, None,
                     "أُعيد بناء الجدول بالتعريف الحديث وانتقلت بياناته كاملة (%d عموداً)" % len(common))
        return True
    except Exception as e:
        try:
            con.rollback()
        except Exception:
            pass
        _heal_warn(report, "فشلت إعادة بناء %s وتم التراجع بدون أي تغيير: %s" % (tname, e))
        return False
    finally:
        con.execute("PRAGMA legacy_alter_table=OFF")


def _flush_features(con):
    items = list(REGISTERED_FEATURES) + list(_pending_features)
    for fname, tname, cname in items:
        exists = con.execute(
            "SELECT 1 FROM feature_registry WHERE feature_name=? AND IFNULL(table_name,'')=IFNULL(?,'') "
            "AND IFNULL(column_name,'')=IFNULL(?,'')", (fname, tname, cname)).fetchone()
        if not exists:
            con.execute("INSERT INTO feature_registry(feature_name, table_name, column_name, status) "
                        "VALUES(?,?,?,'active')", (fname, tname, cname))
            log.info("[FEATURE] سُجلت ميزة جديدة: %s (%s.%s)", fname, tname, cname)


def self_heal_schema(force_rebuild=False):
    """الإصلاح الذاتي: يقارن SCHEMA بالداتابيز الفعلية ويضيف الجداول والأعمدة الناقصة
    ويعيد بناء ما اختلف نوعه أو افتراضيه. آمن للتكرار، ولا يحذف أي بيانات.
    force_rebuild=True يعيد بناء كل جداول SCHEMA مع الاحتفاظ بالبيانات (زر إعادة البناء)."""
    global _schema_sig_seen, _last_heal_report
    report = {"at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "ok": True,
              "actions": [], "warnings": []}
    with _SCHEMA_LOCK:
        con = None
        try:
            os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)
            tables, ref_indexes = _reference_schema()
            con = sqlite3.connect(DB_PATH, timeout=30)
            con.execute("PRAGMA foreign_keys=OFF")
            con.executescript(META_SCHEMA)           # db_changelog و feature_registry
            con.commit()

            existing = {r[0] for r in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}

            # 1) الجداول الناقصة
            for tname, ref in tables.items():
                if tname not in existing:
                    con.execute(ref["sql"].replace("CREATE TABLE ", "CREATE TABLE IF NOT EXISTS ", 1))
                    _heal_record(con, report, "create_table", tname, None, "جدول ناقص — تم إنشاؤه")
                    existing.add(tname)
            con.commit()

            # 2) الأعمدة الناقصة من المرجع + الأعمدة الإضافية المعروفة
            for tname, ref in tables.items():
                have = {c["name"] for c in _table_cols(con, tname)}
                for rc in ref["cols"]:
                    if rc["name"] in have or rc["pk"]:
                        continue
                    decl, warn = _column_decl(rc)
                    con.execute("ALTER TABLE %s ADD COLUMN %s %s" % (_qid(tname), _qid(rc["name"]), decl))
                    _heal_record(con, report, "add_column", tname, rc["name"], "عمود ناقص — أُضيف (%s)" % decl)
                    if warn:
                        _heal_warn(report, "%s.%s: %s" % (tname, rc["name"], warn))
            for tname, cname, decl in EXTRA_COLUMNS:
                if tname not in existing:
                    continue
                if cname not in {c["name"] for c in _table_cols(con, tname)}:
                    con.execute("ALTER TABLE %s ADD COLUMN %s %s" % (_qid(tname), _qid(cname), decl))
                    _heal_record(con, report, "add_column", tname, cname, "عمود ناقص — أُضيف (%s)" % decl)
            con.commit()

            # 3) الاختلافات في النوع / الافتراضي / NOT NULL → إعادة بناء آمنة
            plan = []
            for tname, ref in tables.items():
                if force_rebuild:
                    plan.append((tname, "إعادة بناء يدوية"))
                    continue
                have = {c["name"]: c for c in _table_cols(con, tname)}
                for rc in ref["cols"]:
                    hc = have.get(rc["name"])
                    if hc is None:
                        if rc["pk"]:
                            plan.append((tname, "المفتاح الأساسي %s مفقود" % rc["name"]))
                            break
                        continue
                    reason = _col_drift(rc, hc)
                    if reason:
                        plan.append((tname, "%s: %s" % (rc["name"], reason)))
                        break

            if plan:
                backup = _backup_db_file("heal")
                _heal_record(con, report, "backup", "*", None, "نسخة احتياطية قبل إعادة البناء: " + os.path.basename(backup))
                seen = set()
                for tname, reason in plan:
                    if tname in seen:
                        continue
                    seen.add(tname)
                    _heal_record(con, report, "drift", tname, None, reason)
                    _rebuild_table(con, tname, tables[tname], ref_indexes, report)

            # 4) الأعمدة الإضافية المعروفة (بعد إعادة البناء) + الميزات
            _flush_features(con)
            con.commit()
            if not report["actions"]:
                log.info("[SELF-HEAL] قاعدة البيانات محدثة ولا تحتاج أي إصلاح.")
        except Exception as e:
            report["ok"] = False
            _heal_warn(report, "خطأ فادح في الإصلاح الذاتي: %s" % e)
            log.exception("[SELF-HEAL] fatal")
            try:
                if con:
                    con.rollback()
            except Exception:
                pass
        finally:
            if con:
                try:
                    con.close()
                except Exception:
                    pass
            _schema_sig_seen = _db_file_signature()
            _last_heal_report = report
    return report


@app.before_request
def _self_heal_before_request():
    """يتحقق قبل كل طلب: لو تغير ملف الداتابيز (استعادة نسخة مثلاً) يُعاد الإصلاح الذاتي."""
    global _schema_sig_seen
    sig = _db_file_signature()
    if sig is None or sig == _schema_sig_seen:
        return None
    try:
        self_heal_schema()
    except Exception:
        log.exception("[SELF-HEAL] before_request")
    return None


# ----------------- النسخ اللقطية (Snapshot) -----------------
def create_snapshot_zip():
    """ZIP يحتوي: قاعدة البيانات كاملة + web.py + مجلد static + ملف MANIFEST."""
    import zipfile
    os.makedirs(BACKUP_DIR, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    tmp_db = os.path.join(BACKUP_DIR, "_snap_tmp_%s.db" % ts)
    src = sqlite3.connect(DB_PATH, timeout=30)
    dst = sqlite3.connect(tmp_db)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    path = os.path.join(BACKUP_DIR, "snapshot_%s.zip" % ts)
    try:
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.write(tmp_db, "matari.db")
            wp = os.path.join(BASE_DIR, "web.py")
            if os.path.exists(wp):
                zf.write(wp, "web.py")
            static_dir = os.path.join(BASE_DIR, "static")
            if os.path.isdir(static_dir):
                for root, _dirs, files in os.walk(static_dir):
                    for f in files:
                        full = os.path.join(root, f)
                        zf.write(full, os.path.relpath(full, BASE_DIR))
            zf.writestr("MANIFEST.txt", "created_at=%s\nsource_db=%s\n" % (ts, DB_PATH))
    finally:
        try:
            os.remove(tmp_db)
        except OSError:
            pass
    _prune_files(BACKUP_DIR, "snapshot_", ".zip", keep=20)
    log.info("[SNAPSHOT] أُنشئت نسخة الأمان: %s", path)
    return path




def send_snapshot_to_telegram(path, token, chat_id):
    """يرسل ملف النسخة إلى تيليجرام عبر BACKUP_BOT_TOKEN و BACKUP_CHAT_ID."""
    try:
        import requests
        if not token or not chat_id or "ضع_" in token:
            return False, "BACKUP_BOT_TOKEN أو BACKUP_CHAT_ID غير مهيأ"
        if os.path.getsize(path) > 49 * 1024 * 1024:
            return False, "حجم الملف أكبر من حد تيليجرام (50MB)"
        with open(path, "rb") as f:
            r = requests.post(
                "https://api.telegram.org/bot%s/sendDocument" % token,
                data={"chat_id": chat_id, "caption": "🛡 نسخة أمان MATARI — " + os.path.basename(path)},
                files={"document": f}, timeout=180)
        ok = r.ok and bool(r.json().get("ok"))
        log.info("[SNAPSHOT] إرسال تيليجرام: %s", "نجح" if ok else "فشل")
        return ok, ("تم الإرسال إلى تيليجرام" if ok else "رفض تيليجرام الإرسال")
    except Exception as e:
        log.warning("[SNAPSHOT] فشل الإرسال: %s", e)
        return False, str(e)


# ----------------- معلومات الداتابيز للعرض -----------------
def _db_table_overview():
    con = sqlite3.connect(DB_PATH, timeout=30)
    try:
        names = [r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        out = []
        for n in names:
            try:
                cols = _table_cols(con, n)
                cnt = con.execute("SELECT COUNT(*) FROM %s" % _qid(n)).fetchone()[0]
            except sqlite3.Error:
                cols, cnt = [], "?"
            out.append({"name": n, "rows": cnt, "cols": cols})
        return out
    finally:
        con.close()


def _db_changelog_rows(limit=50):
    con = sqlite3.connect(DB_PATH, timeout=30)
    try:
        rows = con.execute("SELECT created_at, action, table_name, column_name, details, source "
                           "FROM db_changelog ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return rows
    except sqlite3.Error:
        return []
    finally:
        con.close()


def _set_db_action(ok, title, lines):
    global _db_last_action
    _db_last_action = {"title": title, "ok": ok, "lines": [str(x) for x in lines][:80]}


def _db_add_column_safe(table, col, ctype, default):
    con = sqlite3.connect(DB_PATH, timeout=30)
    try:
        if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
            raise ValueError("الجدول غير موجود")
        if col in {c["name"] for c in _table_cols(con, table)}:
            raise ValueError("العمود موجود بالفعل")
        decl = ctype
        lit = _sql_literal(default)
        if lit is not None:
            decl += " DEFAULT " + lit
        con.execute("ALTER TABLE %s ADD COLUMN %s %s" % (_qid(table), _qid(col), decl))
        _changelog(con, "add_column", table, col, "يدوياً من لوحة الإدارة: " + decl, source="admin")
        con.commit()
        return decl
    finally:
        con.close()


def _db_add_table_safe(name, specs):
    con = sqlite3.connect(DB_PATH, timeout=30)
    try:
        if con.execute("SELECT 1 FROM sqlite_master WHERE name=?", (name,)).fetchone():
            raise ValueError("الاسم مستخدم بالفعل")
        parts = ["id INTEGER PRIMARY KEY AUTOINCREMENT"]
        for cname, ctype, dflt in specs:
            parts.append("%s %s%s" % (_qid(cname), ctype, (" DEFAULT " + dflt) if dflt else ""))
        parts.append("created_at TEXT DEFAULT (datetime('now'))")
        con.execute("CREATE TABLE %s (%s)" % (_qid(name), ", ".join(parts)))
        _changelog(con, "create_table", name, None, "يدوياً: " + ", ".join(s[0] for s in specs), source="admin")
        con.commit()
    finally:
        con.close()


_db_table_re = re.compile(
    r"^([A-Za-z_][A-Za-z0-9_]{0,63})\s+(TEXT|INTEGER|REAL|NUMERIC|BLOB)"
    r"(?:\s+DEFAULT\s+(-?\d+(?:\.\d+)?|'[^']*'))?$", re.IGNORECASE)


def _db_manager_css():
    return """<style>
.dbm-wrap{max-width:1100px;margin:0 auto;padding:0 12px 40px}
.dbm-hero{background:linear-gradient(135deg,rgba(99,102,241,.28),rgba(16,185,129,.18));border:1px solid var(--border);border-radius:20px;padding:22px;margin-bottom:18px;backdrop-filter:blur(14px);-webkit-backdrop-filter:blur(14px);box-shadow:0 8px 30px rgba(0,0,0,.25)}
.dbm-title{font-size:22px;font-weight:900;margin:0 0 6px}
.dbm-sub{color:var(--muted);font-size:13px;line-height:1.7}
.dbm-section{background:linear-gradient(145deg,var(--card),var(--card2));border:1px solid var(--border);border-radius:18px;padding:18px;margin-bottom:18px;backdrop-filter:blur(10px);-webkit-backdrop-filter:blur(10px)}
.dbm-h{font-size:16px;font-weight:900;margin:0 0 12px;color:var(--text)}
.dbm-stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin-bottom:18px}
.dbm-stat{background:linear-gradient(145deg,var(--card),var(--card2));border:1px solid var(--border);border-radius:16px;padding:14px}
.dbm-stat b{display:block;font-size:24px;font-weight:900;background:linear-gradient(90deg,#818cf8,#10b981);-webkit-background-clip:text;background-clip:text;color:transparent}
.dbm-stat span{font-size:12px;color:var(--muted)}
.dbm-actions{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:10px;margin-bottom:18px}
.dbm-actions form,.dbm-actions a{margin:0}
.dbm-btn{width:100%;padding:12px;border-radius:12px;border:1px solid var(--border);background:linear-gradient(135deg,rgba(99,102,241,.25),rgba(99,102,241,.08));color:var(--text);font-weight:800;cursor:pointer;text-decoration:none;display:flex;align-items:center;justify-content:center;gap:6px;font-size:14px}
.dbm-btn.green{background:linear-gradient(135deg,rgba(16,185,129,.3),rgba(16,185,129,.08))}
.dbm-btn.red{background:linear-gradient(135deg,rgba(239,68,68,.3),rgba(239,68,68,.08))}
.dbm-btn.amber{background:linear-gradient(135deg,rgba(245,158,11,.3),rgba(245,158,11,.08))}
.dbm-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(270px,1fr));gap:14px}
.dbm-card{background:rgba(255,255,255,.03);border:1px solid var(--border);border-radius:16px;padding:14px;backdrop-filter:blur(8px);-webkit-backdrop-filter:blur(8px)}
.dbm-card h4{margin:0 0 6px;font-size:15px;font-weight:900;color:#a5b4fc;direction:ltr;text-align:left;word-break:break-all}
.dbm-meta{font-size:12px;color:var(--muted);margin-bottom:8px}
.dbm-cols{width:100%;border-collapse:collapse;font-size:12px}
.dbm-cols td,.dbm-cols th{padding:5px 4px;border-bottom:1px solid var(--border);text-align:right;vertical-align:top;word-break:break-all}
.dbm-cols th{color:var(--muted);font-weight:700}
.dbm-tag{display:inline-block;padding:1px 6px;border-radius:8px;background:rgba(16,185,129,.15);color:#10b981;font-size:10px;font-weight:800}
.dbm-form{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:10px;align-items:end}
.dbm-form label{font-size:12px;color:var(--muted);font-weight:700;display:block;margin-bottom:4px}
.dbm-form input,.dbm-form select,.dbm-form textarea{width:100%;background:var(--bg2);color:var(--text);border:1px solid var(--border);border-radius:10px;padding:10px;font-size:14px;box-sizing:border-box;font-family:inherit}
.dbm-form textarea{min-height:90px;direction:ltr;font-family:monospace}
.dbm-log{max-height:420px;overflow:auto}
.dbm-log-row{padding:9px 10px;border-radius:10px;background:var(--bg2);margin-bottom:6px;border-right:3px solid #6366f1;font-size:12px;line-height:1.6;word-break:break-word}
.dbm-note{font-size:12px;color:var(--muted);margin-top:8px;line-height:1.7}
.dbm-result{border-radius:16px;padding:14px;margin-bottom:18px;border:1px solid var(--border)}
.dbm-result.ok{background:rgba(16,185,129,.1);border-color:rgba(16,185,129,.35)}
.dbm-result.bad{background:rgba(239,68,68,.1);border-color:rgba(239,68,68,.35)}
.dbm-result ul{margin:8px 0 0;padding-right:18px;font-size:13px;line-height:1.8}
@media (max-width:600px){.dbm-title{font-size:18px}.dbm-section{padding:14px}.dbm-form{grid-template-columns:1fr}}
</style>"""


def _render_db_manager(tables, changelog, action, heal):
    total_rows = 0
    for t in tables:
        if isinstance(t["rows"], int):
            total_rows += t["rows"]
    last_heal = heal.get("at") or "لم يُنفذ بعد"
    h = []
    h.append('<div class="dbm-wrap">')
    h.append('<div class="dbm-hero"><div class="dbm-title"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="display:inline-block;vertical-align:middle;margin-left:8px;"><ellipse cx="12" cy="5" rx="9" ry="3"/><path d="M21 12c0 1.66-4 3-9 3s-9-1.34-9-3"/><path d="M3 5v14c0 1.66 4 3 9 3s9-1.34 9-3V5"/></svg> إدارة قاعدة البيانات</div>'
             '<div class="dbm-sub">فحص وإصلاح وإضافة جداول وأعمدة ونسخ احتياطية، بدون حذف أي بيانات. '
             'كل تغيير يُسجَّل في سجل التغييرات.</div></div>')

    if action.get("title"):
        cls = "ok" if action.get("ok") else "bad"
        items = "".join("<li>%s</li>" % esc(x) for x in action.get("lines", []))
        h.append('<div class="dbm-result %s"><b>%s %s</b><ul>%s</ul></div>' % (
            cls, "نجح" if action.get("ok") else "تحذير", esc(action["title"]), items))

    h.append('<div class="dbm-stats">')
    h.append('<div class="dbm-stat"><b>%d</b><span>عدد الجداول</span></div>' % len(tables))
    h.append('<div class="dbm-stat"><b>%s</b><span>إجمالي الصفوف</span></div>' % total_rows)
    h.append('<div class="dbm-stat"><b>%d</b><span>سجل التغييرات</span></div>' % len(changelog))
    h.append('<div class="dbm-stat"><b style="font-size:13px">%s</b><span>آخر إصلاح تلقائي</span></div>' % esc(last_heal))
    h.append('</div>')

    h.append('<div class="dbm-section"><div class="dbm-h"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="display:inline-block;vertical-align:middle;margin-left:8px;"><polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/></svg> الإجراءات</div><div class="dbm-actions">')
    h.append('<form method="POST" action="/admin/database/heal"><button class="dbm-btn green" type="submit"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="display:inline-block;vertical-align:middle;margin-left:6px;"><path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76z"/></svg> إصلاح تلقائي</button></form>')
    h.append('<form method="POST" action="/admin/database/rebuild" onsubmit="return confirm(\'سيُعاد بناء كل الجداول مع الاحتفاظ بالبيانات، وتُؤخذ نسخة احتياطية أولاً. متابعة؟\')"><button class="dbm-btn amber" type="submit"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="display:inline-block;vertical-align:middle;margin-left:6px;"><polyline points="23 4 23 10 17 10"/><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/></svg> إعادة بناء الجداول</button></form>')
    h.append('<form method="POST" action="/admin/database/integrity"><button class="dbm-btn" type="submit"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="display:inline-block;vertical-align:middle;margin-left:6px;"><circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/></svg> فحص سلامة الداتابيز</button></form>')
    h.append('<form method="POST" action="/admin/database/backup"><button class="dbm-btn" type="submit"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="display:inline-block;vertical-align:middle;margin-left:6px;"><path d="M19 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11l5 5v11a2 2 0 0 1-2 2z"/><polyline points="17 21 17 13 7 13 7 21"/><polyline points="7 3 7 8 15 8"/></svg> نسخة احتياطية الآن</button></form>')
    h.append('<form method="POST" action="/admin/database/snapshot"><button class="dbm-btn green" type="submit"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="display:inline-block;vertical-align:middle;margin-left:6px;"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/></svg> حفظ نسخة أمان (+ تيليجرام)</button></form>')
    h.append('<a class="dbm-btn red" href="/admin/backup/restore"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="display:inline-block;vertical-align:middle;margin-left:6px;"><polyline points="23 4 23 10 17 10"/><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/></svg> استعادة نسخة</a>')
    h.append('<a class="dbm-btn" href="/admin"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="display:inline-block;vertical-align:middle;margin-left:6px;"><line x1="19" y1="12" x2="5" y2="12"/><polyline points="12 19 5 12 12 5"/></svg> رجوع للوحة</a>')
    h.append('</div><div class="dbm-note">زر الاستعادة يفتح صفحة الاستعادة الموجودة. بعد أي استعادة يعمل الإصلاح الذاتي تلقائياً عند أول طلب.</div></div>')

    h.append('<div class="dbm-section"><div class="dbm-h"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="display:inline-block;vertical-align:middle;margin-left:6px;"><path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2"/><rect x="8" y="2" width="8" height="4" rx="1" ry="1"/></svg> الجداول والأعمدة</div><div class="dbm-grid">')
    for t in tables:
        rows_html = ""
        for c in t["cols"]:
            tags = ' <span class="dbm-tag">PK</span>' if c["pk"] else ""
            dflt = "" if c["dflt"] is None else str(c["dflt"])
            rows_html += "<tr><td>%s%s</td><td>%s</td><td>%s</td></tr>" % (
                esc(c["name"]), tags, esc(c["type"] or "-"), esc(dflt) or "—")
        h.append('<div class="dbm-card"><h4>%s</h4><div class="dbm-meta"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="display:inline-block;vertical-align:middle;margin-left:4px;"><line x1="18" y1="20" x2="18" y2="10"/><line x1="12" y1="20" x2="12" y2="4"/><line x1="6" y1="20" x2="6" y2="14"/></svg> %s صف · %d عمود</div>'
                 '<table class="dbm-cols"><tr><th>العمود</th><th>النوع</th><th>افتراضي</th></tr>%s</table></div>'
                 % (esc(t["name"]), esc(t["rows"]), len(t["cols"]), rows_html))
    h.append('</div></div>')

    h.append('<div class="dbm-section"><div class="dbm-h"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="display:inline-block;vertical-align:middle;margin-left:8px;"><circle cx="12" cy="12" r="10"/><line x1="12" y1="8" x2="12" y2="16"/><line x1="8" y1="12" x2="16" y2="12"/></svg> إضافة عمود جديد</div>'
             '<form method="POST" action="/admin/database/add_column" class="dbm-form">'
             '<div><label>الجدول</label><select name="table" required>')
    for t in tables:
        h.append('<option value="%s">%s</option>' % (esc(t["name"]), esc(t["name"])))
    h.append('</select></div>'
             '<div><label>اسم العمود</label><input name="column" required placeholder="new_column"></div>'
             '<div><label>النوع</label><select name="ctype">'
             '<option>TEXT</option><option>INTEGER</option><option>REAL</option><option>NUMERIC</option><option>BLOB</option>'
             '</select></div>'
             '<div><label>القيمة الافتراضية (اختياري)</label><input name="default" placeholder="مثال: 0 أو active"></div>'
             '<div><button class="dbm-btn green" type="submit">إضافة العمود</button></div>'
             '</form></div>')

    h.append('<div class="dbm-section"><div class="dbm-h"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="display:inline-block;vertical-align:middle;margin-left:8px;"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="12" y1="18" x2="12" y2="12"/><line x1="9" y1="15" x2="15" y2="15"/></svg> إضافة جدول جديد</div>'
             '<form method="POST" action="/admin/database/add_table" class="dbm-form" style="grid-template-columns:1fr">'
             '<div><label>اسم الجدول</label><input name="name" required placeholder="my_table"></div>'
             '<div><label>الأعمدة (سطر لكل عمود)، الصيغة: اسم النوع [DEFAULT قيمة]</label>'
             '<textarea name="columns" placeholder="title TEXT DEFAULT &#39;&#39;&#10;amount REAL DEFAULT 0"></textarea></div>'
             '<div><button class="dbm-btn green" type="submit">إنشاء الجدول</button></div>'
             '<div class="dbm-note">يُضاف تلقائياً عمود id (مفتاح أساسي) وعمود created_at. الجدول لا يُحذف من هنا.</div>'
             '</form></div>')

    h.append('<div class="dbm-section"><div class="dbm-h"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="display:inline-block;vertical-align:middle;margin-left:8px;"><path d="M4 2v20l4-4 4 4 4-4 4 4V2z"/><line x1="8" y1="7" x2="16" y2="7"/><line x1="8" y1="11" x2="16" y2="11"/><line x1="8" y1="15" x2="13" y2="15"/></svg> سجل التغييرات (آخر 50)</div><div class="dbm-log">')
    if not changelog:
        h.append('<div class="dbm-note">لا توجد تغييرات مسجلة بعد.</div>')
    for row in changelog:
        created, act, tname, cname, details, source = row
        target = (tname or "") + (("." + cname) if cname else "")
        h.append('<div class="dbm-log-row"><b>%s</b> · %s · <span style="color:var(--muted)">%s</span><br>%s<br>'
                 '<span style="color:var(--muted)">%s · %s</span></div>' % (
                     esc(act), esc(target or "—"), esc(source or ""), esc(details or ""),
                     esc(created or ""), esc(source or "")))
    h.append('</div></div>')
    h.append('</div>')
    return _db_manager_css() + "".join(h)


# ----------------- المسارات -----------------
@app.route("/admin/database")
@admin_required
@register_feature("إدارة قاعدة البيانات", "db_changelog")
def admin_database():
    try:
        tables = _db_table_overview()
    except Exception as e:
        log.exception("admin_database overview")
        tables = []
        _set_db_action(False, "تعذر قراءة الداتابيز", [str(e)])
    body = _render_db_manager(tables, _db_changelog_rows(50), _db_last_action, _last_heal_report)
    return page("admin_database", body=body)


@app.route("/admin/database/heal", methods=["POST"])
@admin_required
def admin_database_heal():
    rep = self_heal_schema()
    lines = list(rep["actions"]) + ["⚠️ " + w for w in rep["warnings"]]
    if not lines:
        lines = ["قاعدة البيانات سليمة ومحدثة ولا تحتاج أي إصلاح."]
    _set_db_action(rep["ok"] and not rep["warnings"], "نتيجة الإصلاح التلقائي", lines)
    return redirect(url_for("admin_database"))


@app.route("/admin/database/rebuild", methods=["POST"])
@admin_required
def admin_database_rebuild():
    rep = self_heal_schema(force_rebuild=True)
    lines = list(rep["actions"]) + ["⚠️ " + w for w in rep["warnings"]]
    _set_db_action(rep["ok"] and not rep["warnings"], "نتيجة إعادة بناء الجداول", lines or ["لا شيء للتنفيذ"])
    return redirect(url_for("admin_database"))


@app.route("/admin/database/integrity", methods=["POST"])
@admin_required
def admin_database_integrity():
    con = sqlite3.connect(DB_PATH, timeout=30)
    try:
        res = [r[0] for r in con.execute("PRAGMA integrity_check").fetchall()]
        fk = con.execute("PRAGMA foreign_key_check").fetchall()
    finally:
        con.close()
    ok = res == ["ok"]
    lines = ["integrity_check: " + ("ok " if ok else "; ".join(res[:20]))]
    lines.append("foreign_key_check: " + ("لا توجد مشاكل " if not fk else "%d مشكلة" % len(fk)))
    _set_db_action(ok and not fk, "نتيجة فحص السلامة", lines)
    return redirect(url_for("admin_database"))


@app.route("/admin/database/backup", methods=["POST"])
@admin_required
def admin_database_backup():
    ok, res = make_safe_backup()
    _set_db_action(ok, "نسخة احتياطية", [("تم إنشاء: " + os.path.basename(res)) if ok else ("فشل: " + str(res))])
    return redirect(url_for("admin_database"))


@app.route("/admin/database/snapshot", methods=["POST"])
@admin_required
def admin_database_snapshot():
    try:
        path = create_snapshot_zip()
    except Exception as e:
        log.exception("snapshot")
        _set_db_action(False, "نسخة الأمان", ["فشل إنشاء النسخة: %s" % e])
        return redirect(url_for("admin_database"))
    token, chat_id = _backup_bot_creds()
    threading.Thread(target=send_snapshot_to_telegram, args=(path, token, chat_id), daemon=True).start()
    _set_db_action(True, "نسخة الأمان", [
        "تم حفظ النسخة محلياً: backups/auto/" + os.path.basename(path),
        "جاري الإرسال إلى تيليجرام في الخلفية (تحقق من السجل إن لم تصل)."])
    return redirect(url_for("admin_database"))


@app.route("/admin/database/add_column", methods=["POST"])
@admin_required
def admin_database_add_column():
    table = request.form.get("table", "").strip()
    col = request.form.get("column", "").strip()
    ctype = request.form.get("ctype", "TEXT").strip().upper()
    default = request.form.get("default", "")
    err = _validate_ident(table) or _validate_ident(col)
    if not err and ctype not in _SQL_TYPES:
        err = "نوع غير مدعوم"
    if err:
        _set_db_action(False, "إضافة عمود", [err])
        return redirect(url_for("admin_database"))
    try:
        decl = _db_add_column_safe(table, col, ctype, default)
        _set_db_action(True, "إضافة عمود", ["أُضيف %s.%s (%s) " % (table, col, decl)])
    except Exception as e:
        _set_db_action(False, "إضافة عمود", [str(e)])
    return redirect(url_for("admin_database"))


@app.route("/admin/database/add_table", methods=["POST"])
@admin_required
def admin_database_add_table():
    name = request.form.get("name", "").strip()
    spec = request.form.get("columns", "")
    err = _validate_ident(name)
    specs, seen = [], set(["id", "created_at"])
    if not err:
        for raw in spec.splitlines():
            line = raw.strip()
            if not line:
                continue
            m = _db_table_re.match(line)
            if not m:
                err = "سطر غير صالح: " + line
                break
            cname, ctype, dflt = m.group(1), m.group(2).upper(), m.group(3)
            e2 = _validate_ident(cname)
            if e2 or cname.lower() in seen:
                err = e2 or ("عمود مكرر: " + cname)
                break
            seen.add(cname.lower())
            specs.append((cname, ctype, dflt))
        if not err and not specs:
            err = "أضف عموداً واحداً على الأقل"
    if err:
        _set_db_action(False, "إنشاء جدول", [err])
        return redirect(url_for("admin_database"))
    try:
        _db_add_table_safe(name, specs)
        _set_db_action(True, "إنشاء جدول", ["أُنشئ الجدول %s بـ %d عمود " % (name, len(specs))])
    except Exception as e:
        _set_db_action(False, "إنشاء جدول", [str(e)])
    return redirect(url_for("admin_database"))


# ============================================================

# ============================================================
# Page & Link Builder + Dev History + تحسين السلاسة (Smooth Navigation)
# ============================================================
import html as _html_mod
from html.parser import HTMLParser as _PBHTMLParser








































































# ---------- تحسين السلاسة (CSS + JS) ----------
SMOOTH_CSS = """
.back-bar { display:flex; justify-content:flex-start; margin:10px 16px 2px; }
.back-pill { display:inline-flex; align-items:center; gap:6px; padding:6px 12px; border-radius:12px;
  text-decoration:none; color:var(--text); font-size:12px; font-weight:800;
  background: var(--card); border:1px solid var(--border); transition: transform .15s ease, background .2s ease; }
.back-pill svg { color: var(--primary2); flex-shrink:0; }
.back-pill:hover { transform: translate3d(2px,0,0); background: var(--card2); }
.back-pill:active { transform: scale(.97); }
@media (max-width:600px) { .back-bar { margin:8px 12px 0; } }

@view-transition { navigation: auto; }
::view-transition-old(root), ::view-transition-new(root) {
  animation-duration: .22s; animation-timing-function: cubic-bezier(.2,.7,.2,1);
}
@keyframes mtPageIn { from { opacity: 0; transform: translate3d(0,8px,0); } to { opacity: 1; transform: translate3d(0,0,0); } }
body.mt-ready .container { animation: mtPageIn .28s cubic-bezier(.2,.7,.2,1) both; }
html { -webkit-tap-highlight-color: transparent; scroll-behavior: smooth; }
a, button, .btn { -webkit-tap-highlight-color: transparent; }
img { content-visibility: auto; }
@media (prefers-reduced-motion: reduce) {
html { scroll-behavior: auto; }
body.mt-ready .container, ::view-transition-old(root), ::view-transition-new(root) {
    animation: none !important; transition: none !important; }
}

.bottom-nav a { transition: transform .12s ease, background .15s ease, color .15s ease; border-radius: 14px; -webkit-tap-highlight-color: transparent; }
.bottom-nav a:active, .bottom-nav a.is-tapped { transform: scale(.9); background: rgba(99,102,241,.22); color: #818cf8; }
"""

SMOOTH_JS = """
(function(){
  document.body && document.body.classList.add('mt-ready');
  var seen = {};
  var SKIP = /\\/logout|\\/admin|\\/buy\\/|\\/deposit|\\/my\\/delete|\\/transfer|\\/p\\/[^\\/]*\\/edit/;
  function internal(a){
    if(!a || !a.href) return false;
    try { var u = new URL(a.href); } catch(e){ return false; }
    if(u.origin !== location.origin || a.target || a.hasAttribute('download')) return false;
    if(u.pathname === location.pathname) return false;
    if(SKIP.test(u.pathname)) return false;
    return true;
  }
  function prefetch(a){
    if(!internal(a) || seen[a.href]) return;
    seen[a.href] = 1;
    var l = document.createElement('link');
    l.rel = 'prefetch'; l.href = a.href; l.as = 'document';
    document.head.appendChild(l);
  }
  function near(e){ return e.target && e.target.closest ? e.target.closest('a') : null; }
  document.addEventListener('pointerover', function(e){ prefetch(near(e)); }, {passive:true});
  document.addEventListener('touchstart', function(e){ prefetch(near(e)); }, {passive:true});
})();
(function(){
  if (window.__spaBound) return;
  window.__spaBound = true;
  var SPA_PATHS = ['/', '/store', '/dashboard','/deposit','/support','/referral','/vip','/profile','/my/numbers','/sell','/about','/transfer'];
  var IDS = ['pageHead','pageMain','topNavWrap','botNavWrap'];
  var busy = false;
  function allowed(a){
    if (!a || !a.href) return null;
    var u;
    try { u = new URL(a.href, location.href); } catch (e) { return null; }
    if (u.origin !== location.origin || a.target || a.hasAttribute('download')) return null;
    if (a.closest && a.closest('#storeMain')) return null;
    if (SPA_PATHS.indexOf(u.pathname) === -1) return null;
    if (u.pathname === location.pathname && u.search === location.search) return null;
    return u;
  }
  function runScripts(root){
    root.querySelectorAll('script').forEach(function(old){
      var s = document.createElement('script');
      s.textContent = old.textContent;
      old.parentNode.replaceChild(s, old);
    });
  }
  function swap(html, u){
    var doc = new DOMParser().parseFromString(html, 'text/html');
    for (var i = 0; i < IDS.length; i++) {
      if (!doc.getElementById(IDS[i]) || !document.getElementById(IDS[i])) return false;
    }
    /*MTSLIDE*/ var __mtFrom = null;
    try { var __on = document.querySelector('.bottom-nav'), __oa = __on && __on.querySelector('a.active');
      if (__on && __oa) { var __nr = __on.getBoundingClientRect(), __ar = __oa.getBoundingClientRect();
        var __cx = __ar.left + __ar.width / 2;
        __mtFrom = (getComputedStyle(__on).direction === 'rtl' ? (__nr.right - __cx) : (__cx - __nr.left)) - 28; } } catch (e) {}
    IDS.forEach(function(id){
      var cur = document.getElementById(id);
      cur.innerHTML = doc.getElementById(id).innerHTML;
      runScripts(cur);
    });
    if (doc.title) document.title = doc.title; try { var _lbl = sessionStorage.getItem('mtNavLabel') || ''; sessionStorage.removeItem('mtNavLabel'); if (_lbl && window.mtToast) window.mtToast(_lbl); } catch (err) {}
    try { var __nn = document.querySelector('.bottom-nav');
      if (__nn && __mtFrom !== null) { __nn.style.setProperty('--from', __mtFrom + 'px'); __nn.classList.add('mt-slide'); } } catch (e) {}
    history.pushState({spa: true}, '', u.href);
    window.scrollTo(0, 0);
    return true;
  }
  document.addEventListener('click', function(e){
    if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    var a = e.target && e.target.closest ? e.target.closest('#pageHead a[href], #pageMain a[href], #topNavWrap a[href], #botNavWrap a[href]') : null;
    if (!a) return;
    var u = allowed(a);
    if (!u) return;
    e.preventDefault();
    if (busy) return;
    busy = true;
    var main = document.getElementById('pageMain');
    if (main) main.style.opacity = '0.5';
    fetch(u.href, {credentials: 'same-origin'})
      .then(function(r){ if (!r.ok || r.redirected) throw new Error('nav'); return r.text(); })
      .then(function(html){ if (!swap(html, u)) location.href = u.href; })
      .catch(function(){ location.href = u.href; })
      .then(function(){
        busy = false;
        var m = document.getElementById('pageMain');
        if (m) m.style.opacity = '';
      });
  });
  window.addEventListener('popstate', function(){
    if (SPA_PATHS.indexOf(location.pathname) !== -1) location.reload();
  });
})();

(function(){
  if (window.__backBound) return;
  window.__backBound = true;
  document.addEventListener('click', function(e){
    var a = e.target && e.target.closest ? e.target.closest('a.back-pill[data-back]') : null;
    if (!a) return;
    e.preventDefault();
    if (history.length > 1) { history.back(); }
    else { location.href = a.getAttribute('href'); }
  });
})();

document.addEventListener('pointerdown', function(e){
  var a = e.target && e.target.closest ? e.target.closest('.bottom-nav a') : null;
  if (!a) return;
  a.classList.add('is-tapped');
  setTimeout(function(){ a.classList.remove('is-tapped'); }, 400);
}, {passive: true});

(function(){
  function mtToastShow(label){
    var old=document.getElementById('mtToast'); if(old) old.remove();
    var t=document.createElement('div'); t.id='mtToast';
    t.setAttribute('style','position:fixed;left:50%;bottom:96px;transform:translateX(-50%);z-index:99998;padding:9px 16px;border-radius:14px;background:rgba(20,20,40,.92);color:#e8e8f5;font-family:Cairo,sans-serif;font-weight:800;font-size:13px;border:1px solid rgba(129,140,248,.35);box-shadow:0 8px 24px rgba(0,0,0,.4);pointer-events:none;transition:opacity .3s ease;white-space:nowrap');
    t.textContent='تم فتح '+label;
    document.body.appendChild(t);
    setTimeout(function(){ t.style.opacity='0'; },1100);
    setTimeout(function(){ t.remove(); },1500);
  }
  window.mtToast=mtToastShow;
  document.addEventListener('click', function(e){
    var a=e.target&&e.target.closest?e.target.closest('a[href]'):null;
    if(!a||a.target||e.defaultPrevented||e.button!==0) return;
    var label=(a.textContent||'').replace(/\\s+/g,' ').trim().slice(0,30);
    if(!label) return;
    mtToastShow(label);
  }, true);
  try{
    var pending=sessionStorage.getItem('mtNavLabel');
    if(pending){
      sessionStorage.removeItem('mtNavLabel');
      if(document.readyState==='loading'){ document.addEventListener('DOMContentLoaded',function(){ mtToastShow(pending); }); }
      else { mtToastShow(pending); }
    }
  }catch(err){}
})();
"""

























































# ============================================================
# الحذف الجماعي: أكواد المراقبة، الفاوتشرات، الكوبونات، الأرقام المباعة
# قبل كل حذف تُؤخذ نسخة احتياطية كاملة وتُرسل لتيليجرام، فلا يضيع شي.
# ============================================================
BULK_KINDS = {
    "codes": ("سجل الأكواد", "code_logs"),
    "vouchers": ("الفاوتشرات", "vouchers"),
    "coupons": ("الكوبونات", "coupons"),
    "sold": ("الأرقام المباعة", "numbers"),
    "inventory": ("الأرقام المضافة (المتاحة)", "numbers"),
    "all_numbers": ("كل الأرقام المسجلة", "numbers"),
    "pending": ("الأرقام غير المؤكدة", "numbers"),
}


def _bulk_rows(kind):
    """يرجع (العناصر، مفتاح الصف، عنوان العمود) لكل نوع."""
    if kind == "codes":
        rows = db().execute("SELECT cl.id, cl.phone, cl.code, cl.platform, cl.created_at, u.username "
                            "FROM code_logs cl LEFT JOIN users u ON u.user_id=cl.user_id "
                            "ORDER BY cl.id DESC LIMIT 300").fetchall()
        return [(str(r["id"]), "%s | %s | %s | %s" % (r["created_at"], r["username"] or "-", r["phone"], r["code"]))
                for r in rows]
    if kind == "vouchers":
        rows = db().execute("SELECT id, code, amount, is_used, created_at FROM vouchers "
                            "ORDER BY id DESC LIMIT 300").fetchall()
        return [(str(r["id"]), "%s | $%.2f | %s" % (r["code"], float(r["amount"]),
                 "مستخدم" if r["is_used"] else "غير مستخدم")) for r in rows]
    if kind == "coupons":
        rows = db().execute("SELECT code, percent, max_uses, used_count FROM coupons "
                            "ORDER BY rowid DESC LIMIT 300").fetchall()
        return [(r["code"], "%s | خصم %s%% | استخدام %s/%s" % (r["code"], r["percent"],
                 r["used_count"], r["max_uses"])) for r in rows]
    if kind == "all_numbers":
        rows = db().execute("SELECT id, phone, country, platform, status, price FROM numbers "
                            "ORDER BY id DESC LIMIT 300").fetchall()
        return [(str(r["id"]), "%s | %s | %s | %s | $%.2f" % (r["phone"], r["country"], r["platform"],
                 r["status"], float(r["price"] or 0))) for r in rows]
    if kind == "pending":
        rows = db().execute("SELECT id, phone, country, platform, price FROM numbers "
                            "WHERE status='pending' ORDER BY id DESC LIMIT 300").fetchall()
        return [(str(r["id"]), "%s | %s | %s | $%.2f" % (r["phone"], r["country"], r["platform"],
                 float(r["price"] or 0))) for r in rows]
    if kind == "inventory":
        rows = db().execute("SELECT id, phone, country, platform, price FROM numbers "
                            "WHERE status='available' ORDER BY id DESC LIMIT 300").fetchall()
        return [(str(r["id"]), "%s | %s | $%.2f" % (r["phone"], r["country"], float(r["price"] or 0)))
                for r in rows]
    if kind == "sold":
        rows = db().execute("SELECT id, phone, country, platform, paid_price, sold_at FROM numbers "
                            "WHERE status='sold' ORDER BY id DESC LIMIT 300").fetchall()
        return [(str(r["id"]), "%s | %s | %s | $%.2f" % (r["phone"], r["country"], r["platform"],
                 float(r["paid_price"] or 0))) for r in rows]
    return []


def _bulk_total(kind):
    q = {"codes": "SELECT COUNT(*) c FROM code_logs",
         "vouchers": "SELECT COUNT(*) c FROM vouchers",
         "coupons": "SELECT COUNT(*) c FROM coupons",
         "sold": "SELECT COUNT(*) c FROM numbers WHERE status='sold'",
         "inventory": "SELECT COUNT(*) c FROM numbers WHERE status='available'",
         "all_numbers": "SELECT COUNT(*) c FROM numbers",
         "pending": "SELECT COUNT(*) c FROM numbers WHERE status='pending'"}[kind]
    return db().execute(q).fetchone()["c"]


def _bulk_snapshot(label, count):
    """نسخة كاملة قبل الحذف (تُكتب محلياً وتُرسل لتيليجرام في الخلفية)."""
    ok, path = _create_zip_backup_internal()
    if ok:
        threading.Thread(target=_send_backup_to_telegram, args=(path,), daemon=True).start()
    return ok, path


@app.route("/admin/bulk-delete")
@admin_required
def admin_bulk_delete_page():
    kind = request.args.get("kind", "codes")
    if kind not in BULK_KINDS:
        kind = "codes"
    q = (request.args.get("q") or "").strip()[:80]
    label, _tbl = BULK_KINDS[kind]
    tabs = ""
    for k, (lbl, _t) in BULK_KINDS.items():
        active = "background:var(--primary);color:#fff;" if k == kind else "background:var(--card);color:var(--text);"
        tabs += ('<a href="/admin/bulk-delete?kind=%s" style="padding:9px 12px;border-radius:12px;'
                 'border:1px solid var(--border);text-decoration:none;font-weight:800;font-size:12px;%s">%s</a>'
                 % (k, active, esc(lbl)))
    items = _bulk_rows(kind)
    total = _bulk_total(kind)
    if q:
        items = [(k, t) for k, t in items if q.lower() in t.lower()]
    rows_html = ""
    for key, text in items:
        rows_html += ('<div style="display:flex;align-items:center;gap:8px;border-bottom:1px solid var(--border);padding-left:8px">'
                      '<label style="display:flex;gap:10px;align-items:center;padding:10px;flex:1;font-size:13px;'
                      'word-break:break-all;cursor:pointer">'
                      '<input type="checkbox" name="keys" value="%s" class="bulk-cb" style="width:18px;height:18px;flex-shrink:0">'
                      '<span>%s</span></label>'
                      '<button type="submit" formaction="/admin/bulk-delete/%s?single=%s" name="mode" value="selected" '
                      'formnovalidate onclick="return confirm(\'حذف هذا العنصر؟ نسخة احتياطية أولاً.\')" '
                      'style="flex-shrink:0;margin-inline-end:8px;padding:6px 10px;border-radius:10px;border:1px solid rgba(239,68,68,.35);'
                      'background:rgba(239,68,68,.15);color:#ef4444;font-weight:800;font-size:12px;cursor:pointer">حذف</button>'
                      '</div>' % (esc(key), esc(text), kind, esc(key)))
    if not rows_html:
        rows_html = '<div style="padding:20px;text-align:center;color:var(--muted)">لا توجد عناصر.</div>'
    search_form = ('<form method="GET" action="/admin/bulk-delete" style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:12px">'
                   '<input type="hidden" name="kind" value="%s">'
                   '<input name="q" value="%s" placeholder="بحث بالرقم أو الدولة أو المنصة أو الكود" '
                   'style="flex:1;min-width:200px;background:var(--bg2);color:var(--text);border:1px solid var(--border);border-radius:12px;padding:10px">'
                   '<button class="btn btn-sm" type="submit">بحث</button>'
                   '%s</form>') % (kind, esc(q), ('<a class="btn btn-sm btn-ghost" href="/admin/bulk-delete?kind=%s">مسح البحث</a>' % kind) if q else "")
    delete_all_btn = ("" if q else
        '<button class="btn btn-sm" type="submit" name="mode" value="all" formnovalidate '
        'style="background:rgba(239,68,68,.15);color:#ef4444;border:1px solid rgba(239,68,68,.35)" '
        'onclick="return bulkConfirm(\'all\')">حذف الكل في هذا القسم</button>')
    body = ('<div class="container" style="max-width:900px">'
            '<div class="section-title">الحذف الجماعي</div>'
            '<div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:12px">' + tabs + '</div>'
            + search_form +
            '<div class="card" style="padding:12px;margin-bottom:12px;font-size:13px;color:var(--muted);line-height:1.8">'
            + esc(label) + ': ' + str(total) + ' عنصر، المعروض ' + str(len(items)) + '. قبل كل حذف تُؤخذ نسخة احتياطية كاملة.'
            '</div>'
            '<form method="POST" action="/admin/bulk-delete/' + kind + '" id="bulkForm" class="card" style="padding:0;overflow:hidden">'
            '<div style="display:flex;gap:8px;flex-wrap:wrap;padding:12px;border-bottom:1px solid var(--border)">'
            '<label style="display:flex;gap:6px;align-items:center;font-weight:800;font-size:13px">'
            '<input type="checkbox" onchange="document.querySelectorAll(\'.bulk-cb\').forEach(function(c){c.checked=this.checked}.bind(this))"> تحديد الكل</label>'
            '<button class="btn btn-sm" type="submit" name="mode" value="selected" formnovalidate '
            'onclick="return bulkConfirm(\'selected\')">حذف المحدد</button>'
            + delete_all_btn +
            '</div>'
            + rows_html +
            '</form>'
            '<div style="margin-top:14px"><a href="/admin" class="btn btn-ghost btn-sm">رجوع للوحة</a></div>'
            '</div>'
            '<script>function bulkConfirm(m){'
            'var n=document.querySelectorAll(".bulk-cb:checked").length;'
            'if(m==="selected"){ if(!n){alert("اختر عنصراً أولاً");return false;}'
            'return confirm("حذف "+n+" عنصر؟ سيتم أخذ نسخة احتياطية أولاً."); }'
            'return confirm("حذف كل العناصر في هذا القسم؟ سيتم أخذ نسخة احتياطية أولاً.");}'
            '</script>')
    return page("admin_bulk_delete", body=body)


@app.route("/admin/bulk-delete/<kind>", methods=["POST"])
@admin_required
def admin_bulk_delete_run(kind):
    if kind not in BULK_KINDS:
        abort(404)
    label, _tbl = BULK_KINDS[kind]
    mode = request.form.get("mode", "selected")
    keys = [k for k in request.form.getlist("keys") if k][:5000]
    if request.args.get("single", "").isdigit():
        keys = [request.args.get("single")]
        mode = "selected"
    if mode == "selected" and not keys:
        flash("لم تختر أي عنصر.", "error")
        return redirect(url_for("admin_bulk_delete_page", kind=kind))

    if mode == "all":
        count = _bulk_total(kind)
    else:
        count = len(keys)

    ok, path = _bulk_snapshot(label, count)
    if not ok:
        flash("فشلت النسخة الاحتياطية قبل الحذف، تم إلغاء العملية لحماية البيانات.", "error")
        return redirect(url_for("admin_bulk_delete_page", kind=kind))

    try:
        if kind == "codes":
            if mode == "all":
                db().execute("DELETE FROM code_logs")
            else:
                ids = [int(k) for k in keys if k.isdigit()]
                db().executemany("DELETE FROM code_logs WHERE id=?", [(i,) for i in ids])
        elif kind == "vouchers":
            if mode == "all":
                db().execute("DELETE FROM vouchers")
            else:
                ids = [int(k) for k in keys if k.isdigit()]
                db().executemany("DELETE FROM vouchers WHERE id=?", [(i,) for i in ids])
        elif kind == "coupons":
            if mode == "all":
                db().execute("DELETE FROM coupons")
            else:
                codes = [k[:64] for k in keys]
                db().executemany("DELETE FROM coupons WHERE code=?", [(c,) for c in codes])
        elif kind == "sold":
            if mode == "all":
                db().execute("DELETE FROM numbers WHERE status='sold'")
            else:
                ids = [int(k) for k in keys if k.isdigit()]
                db().executemany("DELETE FROM numbers WHERE id=? AND status='sold'", [(i,) for i in ids])
        elif kind == "inventory":
            if mode == "all":
                db().execute("DELETE FROM numbers WHERE status='available'")
            else:
                ids = [int(k) for k in keys if k.isdigit()]
                db().executemany("DELETE FROM numbers WHERE id=? AND status='available'", [(i,) for i in ids])
        elif kind == "all_numbers":
            if mode == "all":
                db().execute("DELETE FROM numbers")
            else:
                ids = [int(k) for k in keys if k.isdigit()]
                db().executemany("DELETE FROM numbers WHERE id=?", [(i,) for i in ids])
        elif kind == "pending":
            if mode == "all":
                db().execute("DELETE FROM numbers WHERE status='pending'")
            else:
                ids = [int(k) for k in keys if k.isdigit()]
                db().executemany("DELETE FROM numbers WHERE id=? AND status='pending'", [(i,) for i in ids])
        db().commit()
    except Exception as e:
        db().rollback()
        log.exception("[BULK] فشل الحذف: %s", e)
        flash("حدث خطأ أثناء الحذف: " + str(e), "error")
        return redirect(url_for("admin_bulk_delete_page", kind=kind))

    try:
        audit("bulk_delete", "kind=%s mode=%s count=%s backup=%s" % (kind, mode, count, os.path.basename(path)))
    except Exception:
        pass
    flash("تم حذف %d عنصر من %s. النسخة الاحتياطية: %s" % (count, label, os.path.basename(path)), "success")
    return redirect(url_for("admin_bulk_delete_page", kind=kind))



# ============================================================
# الختوم (Stamps): كل رقم يقدر ياخذ ختوم متعددة، والأدمن يحدد الختوم بحرية
# ============================================================
_STAMP_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def _stamp_chips_html(number_id):
    rows = db().execute("SELECT s.name, s.color FROM number_stamps ns JOIN stamps s ON s.id=ns.stamp_id "
                        "WHERE ns.number_id=? ORDER BY s.id", (number_id,)).fetchall()
    if not rows:
        return ""
    chips = ""
    for r in rows:
        c = r["color"] if _STAMP_COLOR_RE.match(r["color"] or "") else "#f59e0b"
        chips += ('<span style="display:inline-flex;align-items:center;font-size:10px;font-weight:800;'
                  'padding:3px 8px;border-radius:20px;color:%s;border:1px solid %s66;background:%s22;'
                  'margin:2px 3px 2px 0;">%s</span>' % (c, c, c, esc(r["name"])))
    return '<div style="display:flex;flex-wrap:wrap;margin-top:4px;">' + chips + '</div>'


def _stamp_names_text(number_id):
    rows = db().execute("SELECT s.name FROM number_stamps ns JOIN stamps s ON s.id=ns.stamp_id "
                        "WHERE ns.number_id=? ORDER BY s.id", (number_id,)).fetchall()
    return "، ".join(r["name"] for r in rows)


@app.route("/admin/stamps/<int:sid>/delete", methods=["POST"])
@admin_required
def admin_stamps_delete(sid):
    row = db().execute("SELECT name FROM stamps WHERE id=?", (sid,)).fetchone()
    if not row:
        abort(404)
    db().execute("DELETE FROM number_stamps WHERE stamp_id=?", (sid,))
    db().execute("DELETE FROM stamps WHERE id=?", (sid,))
    db().commit()
    audit("stamp_delete", row["name"])
    flash("تم حذف الختم: " + row["name"], "success")
    return redirect(url_for("admin_stamps_page"))


@app.route("/admin/stamps/apply", methods=["POST"])
@admin_required
def admin_stamps_apply():
    action = request.form.get("action", "add")
    nums = [int(x) for x in request.form.getlist("numbers") if x.isdigit()][:5000]
    sids = [int(x) for x in request.form.getlist("stamp_ids") if x.isdigit()][:200]
    if not nums or not sids:
        flash("اختر رقماً واحداً على الأقل وختماً واحداً على الأقل.", "error")
        return redirect(url_for("admin_stamps_page"))
    try:
        if action == "remove":
            db().executemany("DELETE FROM number_stamps WHERE number_id=? AND stamp_id=?",
                             [(n, s) for n in nums for s in sids])
            verb = "إزالة"
        else:
            db().executemany("INSERT OR IGNORE INTO number_stamps(number_id, stamp_id) VALUES(?,?)",
                             [(n, s) for n in nums for s in sids])
            verb = "إضافة"
        db().commit()
        audit("stamp_apply", "%s numbers=%d stamps=%s" % (action, len(nums), sids))
        flash("تم %s الختوم لـ %d رقم." % (verb, len(nums)), "success")
    except Exception as e:
        db().rollback()
        log.exception("[STAMPS] %s", e)
        flash("حدث خطأ: " + str(e), "error")
    return redirect(url_for("admin_stamps_page"))


# ============================================================
# الختوم بصيغة SVG: كل ختم له شكل ولون، والأدمن يقدر يصنع ختماً من شكل جاهز أو يلصق SVG
# الختم الذهبي "مميز" هو ختم عادي من نفس النظام، ويظهر في مكان واحد فوق البطاقة.
# ============================================================
import math as _math
from html.parser import HTMLParser as _SVGHTMLParser

_STAMP_SHAPES = [("seal", "ختم دائري"), ("star", "نجمة"), ("shield", "درع"), ("crown", "تاج"), ("ribbon", "شريط")]
_SVG_DROP_TAGS = {"script", "foreignobject", "style", "iframe", "object", "embed", "use", "image",
                  "a", "animate", "set", "animatetransform", "animatemotion", "handler", "feimage"}
_SVG_ALLOWED_TAGS = {"svg", "g", "path", "circle", "ellipse", "rect", "line", "polyline", "polygon", "text",
                     "tspan", "defs", "lineargradient", "radialgradient", "stop", "clippath", "title"}
_SVG_TAG_FIX = {"lineargradient": "linearGradient", "radialgradient": "radialGradient", "clippath": "clipPath"}
_SVG_ATTR_FIX = {"viewbox": "viewBox", "gradientunits": "gradientUnits", "gradienttransform": "gradientTransform",
                 "clippathunits": "clipPathUnits", "text-anchor": "text-anchor"}
_SVG_ALLOWED_ATTRS = {"viewbox", "xmlns", "fill", "stroke", "stroke-width", "stroke-linecap", "stroke-linejoin",
                      "opacity", "fill-opacity", "stroke-opacity", "d", "cx", "cy", "r", "rx", "ry", "x", "y",
                      "x1", "y1", "x2", "y2", "width", "height", "points", "transform", "font-size", "font-weight",
                      "font-family", "text-anchor", "id", "offset", "stop-color", "stop-opacity", "fx", "fy",
                      "gradientunits", "gradienttransform", "letter-spacing", "dx", "dy", "clip-path", "style",
                      "class", "clippathunits", "rotate"}
_SVG_BAD_VALUE = re.compile(r"javascript\s*:|vbscript\s*:|expression\s*\(|url\s*\(\s*['\"]?(?!#)", re.I)


class _SVGSanitizer(_SVGHTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out = []
        self.drop = 0

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in _SVG_DROP_TAGS:
            self.drop += 1
            return
        if self.drop or tag not in _SVG_ALLOWED_TAGS:
            return
        parts = []
        for key, val in attrs:
            k = (key or "").lower()
            v = val or ""
            if k.startswith("on") or k not in _SVG_ALLOWED_ATTRS:
                continue
            if _SVG_BAD_VALUE.search(v):
                continue
            parts.append(' %s="%s"' % (_SVG_ATTR_FIX.get(k, k), _html_mod.escape(v, quote=True)))
        self.out.append("<%s%s>" % (_SVG_TAG_FIX.get(tag, tag), "".join(parts)))

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in _SVG_DROP_TAGS:
            if self.drop:
                self.drop -= 1
            return
        if self.drop or tag not in _SVG_ALLOWED_TAGS:
            return
        self.out.append("</%s>" % _SVG_TAG_FIX.get(tag, tag))

    def handle_data(self, data):
        if not self.drop:
            self.out.append(_html_mod.escape(data, quote=False))


def _svg_sanitize(markup):
    """ينظف كود SVG الملصوق ويرجع نسخة آمنة، أو None إذا كان غير صالح."""
    raw = str(markup or "").strip()[:20000]
    if not raw:
        return None
    p = _SVGSanitizer()
    p.feed(raw)
    p.close()
    clean = "".join(p.out).strip()
    if not clean.lower().startswith("<svg") or "</svg>" not in clean.lower():
        return None
    return clean


def _stamp_color(c):
    return c if _STAMP_COLOR_RE.match(c or "") else "#f59e0b"


def _stamp_shade(hexc, factor):
    r, g, b = (int(hexc[i:i + 2], 16) for i in (1, 3, 5))
    def f(v):
        return max(0, min(255, int(v * factor if factor < 1 else v + (255 - v) * (factor - 1))))
    return "#%02x%02x%02x" % (f(r), f(g), f(b))


def _star_points(cx=50, cy=52, R=46, r=20, n=5):
    pts = []
    for i in range(n * 2):
        ang = _math.pi / n * i - _math.pi / 2
        rad = R if i % 2 == 0 else r
        pts.append("%.1f,%.1f" % (cx + rad * _math.cos(ang), cy + rad * _math.sin(ang)))
    return " ".join(pts)


def _stamp_generate_svg(name, color, shape, uid):
    c = _stamp_color(color)
    light, dark = _stamp_shade(c, 1.35), _stamp_shade(c, 0.6)
    gid = "stg" + re.sub(r"[^A-Za-z0-9]", "", str(uid))
    label = esc(name)[:8] or "*"
    fs = 15 if len(label) <= 3 else (12 if len(label) <= 6 else 9)
    defs = ('<defs><linearGradient id="%s" x1="0%%" y1="0%%" x2="100%%" y2="100%%">'
            '<stop offset="0%%" stop-color="%s"/><stop offset="100%%" stop-color="%s"/></linearGradient></defs>'
            % (gid, light, dark))
    fill = 'fill="url(#%s)"' % gid
    if shape == "star":
        body = '<polygon points="%s" %s stroke="#fff" stroke-width="1.2" stroke-opacity=".6"/>' % (_star_points(), fill)
        ty = 60
    elif shape == "shield":
        body = ('<path d="M50 4 L92 18 L92 50 C92 74 74 90 50 96 C26 90 8 74 8 50 L8 18 Z" %s '
                'stroke="#fff" stroke-width="1.5" stroke-opacity=".6"/>' % fill)
        ty = 58
    elif shape == "crown":
        body = ('<path d="M10 72 L16 34 L36 52 L50 22 L64 52 L84 34 L90 72 Z" %s stroke="#fff" stroke-width="1.2" stroke-opacity=".6"/>'
                '<rect x="10" y="72" width="80" height="10" rx="3" %s/>' % (fill, fill))
        ty = 90
    elif shape == "ribbon":
        body = ('<polygon points="18,62 26,84 34,70 42,84 50,62" fill="%s" opacity=".7"/>'
                '<polygon points="82,62 74,84 66,70 58,84 50,62" fill="%s" opacity=".7"/>'
                '<rect x="6" y="20" width="88" height="46" rx="8" %s stroke="#fff" stroke-width="1.2" stroke-opacity=".6"/>'
                % (dark, dark, fill))
        ty = 52
    else:
        body = ('<circle cx="50" cy="50" r="46" %s/>'
                '<circle cx="50" cy="50" r="40" fill="none" stroke="#fff" stroke-width="1.5" opacity=".7"/>' % fill)
        ty = 56
    text = ('<text x="50" y="%d" text-anchor="middle" font-family="Cairo, sans-serif" font-weight="900" '
            'font-size="%d" fill="#fff">%s</text>' % (ty, fs, label))
    return ('<svg viewBox="0 0 100 100" xmlns="http://www.w3.org/2000/svg" '
            'style="width:100%;height:100%;display:block">' + defs + body + text + '</svg>')


def _g(row, key):
    try:
        return row[key]
    except (KeyError, IndexError, TypeError):
        return None


def _stamp_row_svg(row, uid="x"):
    custom = _g(row, "svg")
    if custom:
        clean = _svg_sanitize(custom)
        if clean:
            head = clean.split(">", 1)[0]
            if "style=" in head:
                return clean
            return clean.replace("<svg", '<svg style="width:100%;height:100%;display:block"', 1)
    return _stamp_generate_svg(_g(row, "name") or "", _g(row, "color"), _g(row, "shape") or "seal", uid)


def _stamp_badges_html(n):
    """كل الختوم في مكان واحد فوق البطاقة: الختوم المعينة + الختم الذهبي إذا الرقم مميز."""
    try:
        nid = n["id"]
    except (KeyError, IndexError, TypeError):
        return ""
    rows = [dict(r) for r in db().execute(
        "SELECT s.* FROM number_stamps ns JOIN stamps s ON s.id=ns.stamp_id WHERE ns.number_id=? "
        "ORDER BY s.id", (nid,)).fetchall()]
    try:
        prem = bool(n["is_premium"])
    except (KeyError, IndexError, TypeError):
        prem = False
    names = {r["name"] for r in rows}
    if not rows:
        return ""
    out = ""
    for r in rows:
        svg = _stamp_row_svg(r, uid="%s_%s" % (nid, r["id"]))
        out += ('<span title="%s" style="display:inline-flex;width:26px;height:26px;margin-inline-start:4px;'
                'vertical-align:middle;filter:drop-shadow(0 2px 4px rgba(0,0,0,.45));">%s</span>'
                % (esc(r["name"]), svg))
    return '<span style="display:inline-flex;align-items:center;">' + out + '</span>'


def _stamps_bootstrap():
    d = db()
    d.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_users_tg ON users(telegram_id)")
    if get_setting("COUNTRY_FIX_2", "") != "1":
        for _r in d.execute("SELECT id, phone, country FROM numbers WHERE country='دول أخرى' OR country IS NULL OR country=''").fetchall():
            _c = _tg_country(_r["phone"]) if _r["phone"] else "دول أخرى"
            if _c and _c != "دول أخرى":
                d.execute("UPDATE numbers SET country=? WHERE id=?", (_c, _r["id"]))
        d.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('COUNTRY_FIX_2','1')")
    if get_setting("PRICE_CAP_050", "") != "1":
        d.execute("UPDATE buy_prices SET price=0.50 WHERE price>0.50")
        d.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('PRICE_CAP_050','1')")
    _ncols = [r[1] for r in d.execute("PRAGMA table_info(numbers)").fetchall()]
    if "hidden_for_buyer" not in _ncols:
        d.execute("ALTER TABLE numbers ADD COLUMN hidden_for_buyer INTEGER DEFAULT 0")
    d.execute("INSERT OR IGNORE INTO stamps(name, color, shape) VALUES('مميز', '#f59e0b', 'seal')")
    sid = d.execute("SELECT id FROM stamps WHERE name='مميز'").fetchone()["id"]
    d.execute("INSERT OR IGNORE INTO number_stamps(number_id, stamp_id) SELECT id, ? FROM numbers WHERE is_premium=1",
              (sid,))
    d.commit()


@app.route("/admin/stamps")
@admin_required
def admin_stamps_page():
    kind = request.args.get("kind", "all")
    if kind not in ("all", "available", "sold"):
        kind = "all"
    stamps = db().execute("SELECT * FROM stamps ORDER BY id").fetchall()
    where = "" if kind == "all" else " WHERE status='%s'" % kind
    nums = db().execute("SELECT id, phone, country, platform, status FROM numbers" + where +
                        " ORDER BY id DESC LIMIT 200").fetchall()
    type_rows = ""
    for st in stamps:
        type_rows += ('<div style="display:flex;align-items:center;justify-content:space-between;gap:8px;'
                      'padding:8px 10px;border-bottom:1px solid var(--border)">'
                      '<span style="display:flex;align-items:center;gap:8px;font-weight:900;font-size:13px">'
                      '<span style="display:inline-flex;width:30px;height:30px">%s</span>%s</span>'
                      '<form method="POST" action="/admin/stamps/%d/delete" style="margin:0" '
                      'onsubmit="return confirm(\'حذف هذا الختم من كل الأرقام؟\')">'
                      '<button class="btn btn-sm" type="submit" style="background:rgba(239,68,68,.15);color:#ef4444;'
                      'border:1px solid rgba(239,68,68,.35)">حذف</button></form></div>'
                      % (_stamp_row_svg(dict(st), uid="p%d" % st["id"]), esc(st["name"]), st["id"]))
    if not type_rows:
        type_rows = '<div style="padding:12px;color:var(--muted);font-size:13px">لا توجد ختوم بعد.</div>'
    checks = "".join('<label style="display:inline-flex;gap:6px;align-items:center;font-size:13px;font-weight:700;'
                     'margin:4px 10px 4px 0"><input type="checkbox" name="stamp_ids" value="%d"> %s</label>'
                     % (st["id"], esc(st["name"])) for st in stamps)
    num_rows = ""
    for n in nums:
        num_rows += ('<label style="display:flex;gap:10px;align-items:center;padding:9px 10px;'
                     'border-bottom:1px solid var(--border);font-size:13px;cursor:pointer;word-break:break-all">'
                     '<input type="checkbox" name="numbers" value="%d" class="stamp-num" style="width:18px;height:18px;flex-shrink:0">'
                     '<span style="flex:1">%s | %s | %s</span></label>'
                     % (n["id"], esc(n["phone"]), esc(n["country"]), esc(n["platform"])))
    if not num_rows:
        num_rows = '<div style="padding:14px;color:var(--muted);text-align:center">لا توجد أرقام.</div>'
    tabs = ""
    for k, lbl in (("all", "الكل"), ("available", "المتاحة"), ("sold", "المباعة")):
        act = "background:var(--primary);color:#fff;" if k == kind else "background:var(--card);color:var(--text);"
        tabs += ('<a href="/admin/stamps?kind=%s" style="padding:8px 12px;border-radius:12px;border:1px solid var(--border);'
                 'text-decoration:none;font-weight:800;font-size:13px;%s">%s</a>' % (k, act, lbl))
    shape_opts = "".join('<option value="%s">%s</option>' % (k, esc(lbl)) for k, lbl in _STAMP_SHAPES)
    body = ('<div class="container" style="max-width:900px">'
            '<div class="section-title">الختوم</div>'
            '<div class="card" style="padding:0;margin-bottom:14px;overflow:hidden">'
            '<div style="padding:12px;font-weight:900;border-bottom:1px solid var(--border)">أنواع الختوم</div>'
            + type_rows +
            '<form method="POST" action="/admin/stamps/new" style="display:grid;gap:8px;padding:12px">'
            '<div style="display:flex;gap:8px;flex-wrap:wrap">'
            '<input name="name" required maxlength="30" placeholder="اسم الختم" '
            'style="flex:1;min-width:160px;background:var(--bg2);color:var(--text);border:1px solid var(--border);border-radius:10px;padding:10px">'
            '<input type="color" name="color" value="#f59e0b" style="width:60px;height:42px;border:0;background:none">'
            '<select name="shape" style="background:var(--bg2);color:var(--text);border:1px solid var(--border);border-radius:10px;padding:10px">'
            + shape_opts + '</select></div>'
            '<textarea name="svg" rows="4" dir="ltr" placeholder="اختياري: الصق كود SVG هنا (يُنظف تلقائياً)" '
            'style="background:var(--bg2);color:var(--text);border:1px solid var(--border);border-radius:10px;padding:10px;font-family:monospace"></textarea>'
            '<button class="btn btn-sm" type="submit" style="justify-self:start">إضافة ختم</button></form></div>'
            '<div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:10px">' + tabs + '</div>'
            '<form method="POST" action="/admin/stamps/apply" class="card" style="padding:0;overflow:hidden">'
            '<div style="padding:12px;border-bottom:1px solid var(--border)">'
            '<div style="font-weight:900;margin-bottom:6px">اختر الختوم</div>' + checks + '</div>'
            '<div style="display:flex;gap:8px;flex-wrap:wrap;padding:12px;border-bottom:1px solid var(--border)">'
            '<label style="display:flex;gap:6px;align-items:center;font-weight:800;font-size:13px">'
            '<input type="checkbox" onchange="document.querySelectorAll(\'.stamp-num\').forEach(function(c){c.checked=this.checked}.bind(this))"> تحديد كل الأرقام</label>'
            '<button class="btn btn-sm" type="submit" name="action" value="add">إضافة الختوم للمحدد</button>'
            '<button class="btn btn-sm btn-ghost" type="submit" name="action" value="remove">إزالة الختوم من المحدد</button>'
            '</div>' + num_rows + '</form>'
            '<div style="margin-top:14px"><a href="/admin" class="btn btn-ghost btn-sm">رجوع للوحة</a></div></div>')
    return page("admin_stamps", body=body)


@app.route("/admin/stamps/new", methods=["POST"])
@admin_required
def admin_stamps_new():
    name = (request.form.get("name") or "").strip()[:30]
    color = _stamp_color(request.form.get("color", "#f59e0b"))
    shape = request.form.get("shape", "seal")
    if shape not in [k for k, _ in _STAMP_SHAPES]:
        shape = "seal"
    raw_svg = (request.form.get("svg") or "").strip()
    clean_svg = None
    if raw_svg:
        clean_svg = _svg_sanitize(raw_svg)
        if not clean_svg:
            flash("كود SVG غير صالح. تأكد أنه يبدأ بـ <svg> وينتهي بـ </svg>.", "error")
            return redirect(url_for("admin_stamps_page"))
    if not name:
        flash("اكتب اسم الختم.", "error")
        return redirect(url_for("admin_stamps_page"))
    try:
        db().execute("INSERT INTO stamps(name, color, shape, svg) VALUES(?,?,?,?)", (name, color, shape, clean_svg))
        db().commit()
        audit("stamp_create", "%s shape=%s custom=%s" % (name, shape, bool(clean_svg)))
        flash("تمت إضافة الختم: " + name, "success")
    except sqlite3.IntegrityError:
        flash("هذا الختم موجود بالفعل.", "error")
    return redirect(url_for("admin_stamps_page"))



# ============================================================
# صفحة الأخطاء والإصلاح الذكي (أدمن)
# ============================================================
@app.route("/admin/errors")
@admin_required
def admin_errors_page():
    try:
        rows = db().execute("SELECT * FROM error_log ORDER BY id DESC LIMIT 60").fetchall()
    except sqlite3.Error:
        self_heal_schema()
        rows = db().execute("SELECT * FROM error_log ORDER BY id DESC LIMIT 60").fetchall()
    kinds = {}
    for r in rows:
        kinds[r["error_type"]] = kinds.get(r["error_type"], 0) + 1
    summary = "".join('<span style="display:inline-block;margin:4px 6px 4px 0;padding:6px 12px;border-radius:12px;'
                      'background:var(--card);border:1px solid var(--border);font-size:13px;font-weight:800">'
                      '%s: %d</span>' % (esc(k), v) for k, v in kinds.items()) or \
              '<span style="color:var(--muted);font-size:13px">لا توجد أخطاء مسجلة. ممتاز.</span>'
    items = ""
    for r in rows:
        badge = ("تم الإصلاح" if r["fixed"] else "يحتاج مراجعة")
        color = "#10b981" if r["fixed"] else "#f59e0b"
        items += ('<div class="card" style="padding:12px;margin-bottom:10px;font-size:13px;line-height:1.7">'
                  '<div style="display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap">'
                  '<b>%s · %s</b><span style="color:%s;font-weight:800">%s</span></div>'
                  '<div style="color:var(--muted);word-break:break-all" dir="ltr">%s %s</div>'
                  '<div style="word-break:break-word">%s</div>'
                  '<div style="color:var(--muted)">الإجراء: %s</div></div>'
                  % (esc(r["created_at"]), esc(r["error_type"]), color, badge,
                     esc(r["method"]), esc(r["path"]), esc(r["message"]), esc(r["action"] or "")))
    if not rows:
        items = '<div class="card" style="text-align:center;color:var(--muted)">لا توجد سجلات.</div>'
    body = ('<div class="container" style="max-width:820px">'
            '<div class="section-title">الأخطاء والإصلاح الذكي</div>'
            '<div class="card" style="padding:14px;margin-bottom:12px">'
            '<div style="font-weight:900;margin-bottom:8px">ملخص الأخطاء</div>' + summary + '</div>'
            '<div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:14px">'
            '<form method="POST" action="/admin/errors/smart-fix" style="margin:0">'
            '<button class="btn" type="submit">فحص وإصلاح ذكي الآن</button></form>'
            '<form method="POST" action="/admin/errors/clear" style="margin:0" '
            'onsubmit="return confirm(\'مسح سجل الأخطاء؟\')">'
            '<button class="btn btn-ghost" type="submit">مسح السجل</button></form>'
            '<a href="/admin/database" class="btn btn-ghost">قاعدة البيانات</a>'
            '<a href="/admin" class="btn btn-ghost">رجوع للوحة</a></div>'
            + items + '</div>')
    return page("admin_errors", body=body)


@app.route("/admin/errors/smart-fix", methods=["POST"])
@admin_required
def admin_errors_smart_fix():
    rep = self_heal_schema()
    con = sqlite3.connect(DB_PATH, timeout=30)
    try:
        integ = con.execute("PRAGMA integrity_check").fetchone()[0]
        con.execute("ANALYZE")
        con.execute("PRAGMA optimize")
        con.commit()
    finally:
        con.close()
    audit("smart_fix", "actions=%d integrity=%s" % (len(rep["actions"]), integ))
    flash("تم الفحص: خطوات الإصلاح %d، فحص السلامة: %s" % (len(rep["actions"]), integ),
          "success" if integ == "ok" else "error")
    return redirect(url_for("admin_errors_page"))


@app.route("/admin/errors/clear", methods=["POST"])
@admin_required
def admin_errors_clear():
    db().execute("DELETE FROM error_log")
    db().commit()
    audit("errors_clear", "")
    flash("تم مسح سجل الأخطاء.", "success")
    return redirect(url_for("admin_errors_page"))


# ============================================================
# ترحيب صوتي عند تسجيل الدخول أو إنشاء الحساب (5 ثواني)
# ============================================================
_WELCOME_TEXT = {
    "login": "يا هلا وغلا بك في المطري ستور، نورت الموقع، نتمنى لك تجربة ممتعة",
    "register": "أهلاً بك في عائلة المطري ستور، تم إنشاء حسابك بنجاح، نتمنى لك تجربة ممتعة",
}


def _auth_loader_html(name):
    """عند تسجيل الدخول/إنشاء الحساب: بطاقة وسط الشاشة 5 ثواني فيها شعار الموقع،
    واسم الموقع، ومميزات الموقع، وشريط تقدم، ونص (جاري تسجيل الدخول / جاري إنشاء الحساب).
    الصوت: الملف اللي رفعه الأدمن من الإعدادات (إن وجد)."""
    import json as _json
    label = "جاري إنشاء الحساب..." if name == "register" else "جاري تسجيل الدخول..."
    audio = get_setting("WELCOME_AUDIO", "") or ""
    if not audio.startswith("/static/audio/"):
        audio = ""
    logo_url = _site_icon_url("site_logo")
    if logo_url:
        logo = ('<img src="' + logo_url + '" style="width:110px;height:110px;object-fit:contain;'
                'mix-blend-mode:screen;background:transparent">')
    else:
        logo = ico("star", 56)
    items = [
        ("star", "أرقام واتساب وتيليجرام جاهزة للتفعيل"),
        ("shield", "استلام الكود تلقائياً وبسرعة"),
        ("settings", "شحن رصيدك بأكثر من طريقة دفع"),
        ("globe", "دعم فني متواصل لمساعدتك"),
        ("star", "ختوم مميزة وعروض حصرية"),
    ]
    lis = "".join(
        '<div style="display:flex;align-items:center;gap:10px;font-size:14px;font-weight:700;color:#e8e8f5;'
        'opacity:0;animation:mtSlideIn .55s ease forwards;animation-delay:' + str(round(0.2 + i * 0.7, 1)) + 's">'
        + ico(ic, 18) + '<span>' + t + '</span></div>' for i, (ic, t) in enumerate(items))
    card = ('<div style="display:flex;flex-direction:column;align-items:center;gap:14px;max-width:340px;width:90%;'
            'padding:22px 20px;border-radius:22px;background:linear-gradient(145deg,rgba(30,30,60,.95),rgba(12,12,28,.95));'
            'border:1px solid rgba(129,140,248,.35);box-shadow:0 20px 50px rgba(0,0,0,.5);font-family:Cairo,sans-serif">'
            + logo +
            '<div style="font-size:24px;font-weight:900;letter-spacing:1px;background:linear-gradient(90deg,#818cf8,#10b981);'
            '-webkit-background-clip:text;background-clip:text;color:transparent">Matari Store</div>'
            '<div style="display:grid;gap:10px;width:100%;margin-top:4px">' + lis + '</div>'
            '<div style="width:100%;height:6px;border-radius:6px;background:rgba(255,255,255,.08);overflow:hidden">'
            '<div style="height:100%;width:0;background:linear-gradient(90deg,#6366f1,#10b981);animation:mtBar 5s linear forwards"></div></div>'
            '<div style="display:flex;align-items:center;gap:8px;font-size:13px;font-weight:800;color:#c7d2fe">'
            '<span style="display:inline-flex;animation:mtSpin 1s linear infinite">' + ico("settings", 16) + '</span>'
            + label + '</div></div>')
    return (
        '<style>@keyframes mtSpin{to{transform:rotate(360deg)}}@keyframes mtBar{to{width:100%}}'
        '@keyframes mtSlideIn{from{opacity:0;transform:translateX(70px)}to{opacity:1;transform:translateX(0)}}</style>'
        '<script>(function(){'
        'if(window.__mtAuthBound)return;window.__mtAuthBound=true;'
        'var OVERLAY=' + _json.dumps(card, ensure_ascii=False) + ';'
        'var AUDIO=' + _json.dumps(audio) + ';'
        'function init(){'
        'var form=document.querySelector(\'form[method="POST"],form[method="post"]\');'
        'if(!form)return;'
        'form.addEventListener("submit",function(e){'
        'e.preventDefault();'
        'var ov=document.createElement("div");ov.id="mtAuthLoader";'
        'ov.setAttribute("style","position:fixed;inset:0;z-index:99999;display:flex;align-items:center;'
        'justify-content:center;background:rgba(5,5,15,.88);backdrop-filter:blur(8px);-webkit-backdrop-filter:blur(8px)");'
        'ov.innerHTML=OVERLAY;'
        'document.body.appendChild(ov);'
        'if(AUDIO){try{var au=new Audio(AUDIO);au.play();}catch(err){}}'
        'var wait=new Promise(function(r){setTimeout(r,5000);});'
        'var req=fetch(form.action||location.href,{method:"POST",body:new FormData(form),'
        'credentials:"same-origin",redirect:"follow"})'
        '.then(function(r){return r.text().then(function(h){return {url:r.url,html:h};});})'
        '.catch(function(){return null;});'
        'Promise.all([wait,req]).then(function(res){'
        'var resp=res[1];'
        'if(!resp){location.href=form.action||location.href;return;}'
        'var dest=new URL(resp.url,location.href).pathname;'
        'if(dest!==location.pathname){location.href=resp.url;return;}'
        'document.open();document.write(resp.html);document.close();'
        '});'
        '});'
        '}'
        'if(document.readyState==="loading"){document.addEventListener("DOMContentLoaded",init);}else{init();}'
        '})();</script>'
    )


@app.route("/favicon.ico")
def _favicon():
    url = _site_icon_url("site_logo")
    if url:
        return redirect(url)
    return ("", 204)


# ============================================================
# صوت الترحيب من الأدمن: يرفع ملف صوتك (MBC أو غيره) ويشتغل عند الدخول/التسجيل
# ============================================================
_WELCOME_EXT = {"mp3", "wav", "ogg", "m4a"}


@app.route("/admin/welcome-sound")
@admin_required
def admin_welcome_sound_page():
    cur = get_setting("WELCOME_AUDIO", "") or ""
    player = ('<audio controls src="%s" style="width:100%%;margin-top:10px"></audio>' % esc(cur)) if cur else \
             '<div style="color:var(--muted);font-size:13px">لا يوجد صوت مرفوع الآن، شاشة التحميل تظهر بدون صوت.</div>'
    body = ('<div class="container" style="max-width:640px">'
            '<div class="section-title">صوت الترحيب</div>'
            '<div class="card" style="padding:18px;margin-bottom:14px">'
            '<div style="font-weight:900;margin-bottom:8px">الصوت الحالي</div>' + player +
            ('<form method="POST" action="/admin/welcome-sound/remove" style="margin-top:12px">'
             '<button class="btn btn-sm" type="submit" style="background:rgba(239,68,68,.15);color:#ef4444;'
             'border:1px solid rgba(239,68,68,.35)">حذف الصوت</button></form>' if cur else "") +
            '</div>'
            '<form method="POST" action="/admin/welcome-sound" enctype="multipart/form-data" class="card" style="padding:18px">'
            '<div style="font-weight:900;margin-bottom:8px">رفع صوت جديد</div>'
            '<input type="file" name="audio" accept=".mp3,.wav,.ogg,.m4a,audio/*" required style="width:100%;margin-bottom:12px">'
            '<div style="font-size:12px;color:var(--muted);margin-bottom:12px">الصيغ: mp3، wav، ogg، m4a. الحد 5 ميغا. '
            'يشتغل مع شاشة 5 ثواني عند تسجيل الدخول وإنشاء الحساب.</div>'
            '<button class="btn" type="submit">رفع وحفظ</button></form>'
            '<div style="margin-top:14px"><a href="/admin" class="btn btn-ghost btn-sm">رجوع للوحة</a></div></div>')
    return page("admin_welcome_sound", body=body)


@app.route("/admin/welcome-sound", methods=["POST"])
@admin_required
def admin_welcome_sound_upload():
    f = request.files.get("audio")
    if not f or not f.filename:
        flash("اختر ملف صوت.", "error")
        return redirect(url_for("admin_welcome_sound_page"))
    ext = f.filename.rsplit(".", 1)[-1].lower() if "." in f.filename else ""
    if ext not in _WELCOME_EXT:
        flash("صيغة غير مدعومة. استخدم mp3 أو wav أو ogg أو m4a.", "error")
        return redirect(url_for("admin_welcome_sound_page"))
    data = f.read(5 * 1024 * 1024 + 1)
    if len(data) > 5 * 1024 * 1024:
        flash("الملف أكبر من 5 ميغا.", "error")
        return redirect(url_for("admin_welcome_sound_page"))
    folder = os.path.join(BASE_DIR, "static", "audio")
    os.makedirs(folder, exist_ok=True)
    for old in os.listdir(folder):
        if old.startswith("welcome_"):
            try:
                os.remove(os.path.join(folder, old))
            except OSError:
                pass
    name = "welcome_%s.%s" % (datetime.now().strftime("%Y%m%d%H%M%S"), ext)
    with open(os.path.join(folder, name), "wb") as out:
        out.write(data)
    set_setting("WELCOME_AUDIO", "/static/audio/" + name)
    audit("welcome_sound_upload", name)
    flash("تم رفع صوت الترحيب.", "success")
    return redirect(url_for("admin_welcome_sound_page"))


@app.route("/admin/welcome-sound/remove", methods=["POST"])
@admin_required
def admin_welcome_sound_remove():
    folder = os.path.join(BASE_DIR, "static", "audio")
    if os.path.isdir(folder):
        for old in os.listdir(folder):
            if old.startswith("welcome_"):
                try:
                    os.remove(os.path.join(folder, old))
                except OSError:
                    pass
    set_setting("WELCOME_AUDIO", "")
    audit("welcome_sound_remove", "")
    flash("تم حذف صوت الترحيب.", "success")
    return redirect(url_for("admin_welcome_sound_page"))


SELL_STOPPED_TEXT = "قسم بيع الأرقام متوقف مؤقتاً، جرب لاحقاً."


def _sell_enabled():
    return (get_setting("SELL_ENABLED", "1") or "1") == "1"


@app.before_request
def _sell_guard():
    if request.path == "/sell" or request.path.startswith("/sell/"):
        if not _sell_enabled():
            body = ('<div class="container" style="max-width:520px;padding-top:40px;text-align:center">'
                    '<div class="card" style="padding:32px 22px">'
                    '<div style="display:flex;justify-content:center;margin-bottom:14px;color:#f59e0b">'
                    + ico("shield", 56) + '</div>'
                    '<div style="font-size:20px;font-weight:900;margin-bottom:8px">بيع الأرقام متوقف</div>'
                    '<div style="color:var(--muted);font-size:14px;line-height:1.8">' + SELL_STOPPED_TEXT + '</div>'
                    '<a href="/dashboard" class="btn btn-sm" style="margin-top:18px;display:inline-flex">رجوع للوحة</a>'
                    '</div></div>')
            return page("sell_closed", body=body)
    return None


@app.route("/admin/sell-control", methods=["GET", "POST"])
@admin_required
def admin_sell_control():
    if request.method == "POST":
        on = request.form.get("enabled") == "on"
        set_setting("SELL_ENABLED", "1" if on else "0")
        audit("sell_toggle", "on" if on else "off")
        flash("تم تشغيل قسم بيع الأرقام." if on else "تم إيقاف قسم بيع الأرقام.", "success")
        return redirect(url_for("admin_sell_control"))
    on = _sell_enabled()
    body = ('<div class="container" style="max-width:520px">'
            '<div class="section-title">قسم بيع الأرقام</div>'
            '<form method="POST" class="card" style="padding:22px;text-align:center">'
            '<div style="font-weight:900;margin-bottom:6px">الحالة: ' + ("شغال" if on else "متوقف") + '</div>'
            '<div style="color:var(--muted);font-size:13px;margin-bottom:16px">'
            'عند الإيقاف يشوف الزبون رسالة "متوقف مؤقتاً" بدل القسم.</div>'
            '<label style="display:inline-flex;gap:10px;align-items:center;font-weight:800;cursor:pointer">'
            '<input type="checkbox" name="enabled"' + (" checked" if on else "") + ' style="width:20px;height:20px"> '
            'القسم شغال</label>'
            '<div style="margin-top:18px"><button class="btn" type="submit">حفظ</button></div></form>'
            '<div style="margin-top:14px"><a href="/admin" class="btn btn-ghost btn-sm">رجوع للوحة</a></div></div>')
    return page("admin_sell_control", body=body)


# ============================================================
# اللغة: عربي / English (تُحفظ في كوكي، ولا تحتاج تسجيل دخول)
# ============================================================
_I18N = {
    "ar": {"home": "الرئيسية", "store": "المتجر", "account": "حسابي", "support": "الدعم"},
    "en": {"home": "Home", "store": "Store", "account": "Account", "support": "Support"},
}


def _cur_lang():
    try:
        l = request.cookies.get("lang", "ar")
    except RuntimeError:
        l = "ar"
    return l if l in _I18N else "ar"


def _tr(key):
    lg = _cur_lang()
    return _I18N[lg].get(key, _I18N["ar"].get(key, key))


@app.route("/lang/<code>")
def set_lang(code):
    code = code if code in _I18N else "ar"
    ref = request.referrer or "/"
    if not ref.startswith(request.host_url):
        ref = "/"
    resp = redirect(ref)
    resp.set_cookie("lang", code, max_age=31536000, samesite="Lax")
    return resp


# SEC_HARDEN_V16
# كوكي الجلسة Secure على Render فقط (على Termux بدون https ما يشتغل الدخول لو فعّلناه)
if os.environ.get("RENDER") or os.environ.get("MATARI_COOKIE_SECURE") == "1":
    app.config["SESSION_COOKIE_SECURE"] = True
if not app.config.get("MAX_CONTENT_LENGTH"):
    app.config["MAX_CONTENT_LENGTH"] = 100 * 1024 * 1024


def _safe_next(u):
    """يقبل فقط مسار داخلي مثل /store. يرفض //evil.com وروابط خارجية وjavascript:"""
    try:
        u = (u or "").strip()
        if (u.startswith("/") and not u.startswith("//") and "\\" not in u
                and not any(ord(ch) < 32 for ch in u) and len(u) < 500):
            return u
    except Exception:
        pass
    return url_for("dashboard")


@app.before_request
def _sec_csrf_origin():
    """أي POST/PUT/DELETE جاي من موقع ثاني (Origin مختلف) يُرفض. الـ API والويبهوك بدون Origin فما تتأثر."""
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        o = request.headers.get("Origin")
        if o and o.split("://", 1)[-1] != request.host:
            log.warning("[SEC] CSRF origin مرفوض: %s -> %s", o[:80], request.path[:80])
            return "forbidden", 403
    return None


@app.after_request
def _sec_headers(resp):
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    resp.headers.setdefault("Permissions-Policy", "geolocation=(), payment=()")
    if request.is_secure or request.headers.get("X-Forwarded-Proto", "").lower() == "https":
        resp.headers.setdefault("Strict-Transport-Security", "max-age=15552000")
    return resp


@app.after_request
def _static_cache(resp):
    if request.path.startswith("/static/"):
        resp.headers["Cache-Control"] = "public, max-age=86400"
    return resp


# ============================================================
# الترجمة الذكية: تترجم نصوص الواجهة تلقائياً عند اختيار English
# (تغطي العبارات الشائعة في الموقع + أسماء الدول والمنصات)
# ============================================================
_EN_TEXTS = {
    "رجوع": "Back", "رجوع للوحة": "Back to dashboard", "الرجوع للرئيسية": "Back to home",
    "لوحة المستخدم": "Dashboard", "لوحة الإدارة": "Admin panel", "المتجر": "Store", "الرئيسية": "Home",
    "حسابي": "Account", "الدعم": "Support", "الدعم الفني": "Technical support",
    "تسجيل الدخول": "Login", "إنشاء حساب": "Sign up", "إنشاء الحساب": "Create account",
    "تسجيل الخروج": "Logout", "اسم المستخدم": "Username", "كلمة المرور": "Password",
    "كلمة السر": "Password", "كلمة السر:": "Password:", "البريد الإلكتروني": "Email",
    "حفظ حسابي (تسجيل دائم)": "Keep me signed in", "حفظ": "Save", "حذف": "Delete", "تعديل": "Edit",
    "إضافة": "Add", "بحث": "Search", "نسخ": "Copy", "📋 نسخ كلمة السر": "📋 Copy password",
    "الكود": "Code", "الكود:": "Code:", "سحب الكود الآن": "Fetch code now", "طلب كود": "Request code",
    "إعادة الطلب بعد": "Retry in", "الأرقام": "Numbers", "الرقم": "Number", "لا أرقام": "No numbers",
    "لا توجد أرقام": "No numbers", "لا توجد أرقام متاحة": "No numbers available", "متاح": "Available",
    "مباع": "Sold", "المباعة": "Sold", "الأرقام المباعة": "Sold numbers", "الحالة": "Status",
    "الدولة": "Country", "المنصة": "Platform", "السعر": "Price", "الرصيد": "Balance",
    "إجمالي رصيدي": "My total balance", "إجمالي": "Total", "الإجمالي": "Total", "إيرادات": "Revenue",
    "المشتريات": "Purchases", "شحن": "Top up", "شحن الآن": "Top up now", "اشحن الآن": "Top up now",
    "اشحن رصيدك الآن": "Top up your balance now", "تحويل": "Transfer", "بيع رقم": "Sell number",
    "عرض للبيع": "For sale", "شراء": "Buy", "شراء الآن": "Buy now", "تصفح المتجر": "Browse store",
    "احصل على رقم": "Get a number", "توجه للشراء": "Go to buy", "واتساب": "WhatsApp",
    "تيليجرام": "Telegram", "الإحالات": "Referrals", "اربح من دعوة أصدقائك": "Earn by inviting friends",
    "مستويات VIP": "VIP levels", "خصومات حصرية": "Exclusive discounts",
    "تواصل معنا الآن": "Contact us now", "الإشعارات": "Notifications",
    "لا يوجد إشعارات": "No notifications", "الكوبونات": "Coupons", "الفاوتشرات": "Vouchers",
    "نشط": "Active", "محظور": "Banned", "أدمن": "Admin", "مميز": "Premium", "جديد": "New",
    "عرض محدود": "Limited offer", "خصم": "Discount", "تأكيد": "Confirm", "تحقق": "Verify",
    "إلغاء": "Cancel", "إغلاق": "Close", "التاريخ": "Date", "الوقت المتبقي لسحب الكود": "Time left to fetch the code",
    "خطأ": "Error", "حاول مرة أخرى": "Try again", "لا توجد تذاكر بعد": "No tickets yet",
    "لا توجد رسائل بعد. ابدأ المحادثة.": "No messages yet. Start the chat.",
    "صيانة": "Maintenance", "صيانة مؤقتة": "Temporary maintenance",
    "نعتذر عن إيقاف المتجر مؤقتاً": "Sorry, the store is temporarily closed",
    "سنعود قريباً بإذن الله": "We will be back soon", "بيانات الدخول": "Login details",
    "اسم المستخدم أو الآيدي": "Username or ID", "تحديث": "Update", "جاري التحديث...": "Updating...",
    "جاري تسجيل الدخول...": "Signing in...", "جاري إنشاء الحساب...": "Creating account...",
    "جاري رفع الملف...": "Uploading file...", "المستخدمون": "Users", "الإعدادات": "Settings",
    "الإحصائيات": "Statistics", "أسعار شراء الأرقام": "Number buy prices",
    "مراقبة الأكواد": "Code monitor", "سجل الأكواد": "Code log", "الأكواد": "Codes",
    "لا توجد أكواد مستلمة بعد": "No codes received yet", "إشعار الإدارة": "Admin notice",
    "إدارة الإشعارات": "Manage notices", "دليل استخدام الموقع": "Site user guide",
    "مرحباً بك في متجر مطري": "Welcome to Matari Store",
    "نقدم لك أفضل الأرقام الموثوقة": "We offer the most trusted numbers",
    "مع تسليم فوري وسحب أكواد تلقائي": "Instant delivery and automatic code retrieval",
    "أحدث الأرقام": "Latest numbers", "الشحن": "Top-up", "شحن حسابي (يدوي)": "Manual top-up",
    "مستواك": "Your level", "اليوم": "Today", "نقل لي": "Transfer to me", "التحقق البشري": "Human check",
    "أدخل الكود الظاهر": "Enter the displayed code", "ترحيبي": "Welcome",
    "على جميع الأرقام": "On all numbers", "لفترة محدودة جداً": "For a very limited time",
    "اليمن": "Yemen", "مصر": "Egypt", "السعودية": "Saudi Arabia", "العراق": "Iraq", "تركيا": "Turkey",
    "الإمارات": "UAE", "الكويت": "Kuwait", "الأردن": "Jordan", "أمريكا": "USA", "روسيا": "Russia",
    "ماليزيا": "Malaysia", "الهند": "India", "بريطانيا": "UK", "فرنسا": "France", "ألمانيا": "Germany",
    "إندونيسيا": "Indonesia", "الصين": "China", "اليابان": "Japan", "كندا": "Canada",
    "البرازيل": "Brazil", "المغرب": "Morocco", "الجزائر": "Algeria", "تونس": "Tunisia",
    "ليبيا": "Libya", "السودان": "Sudan", "لبنان": "Lebanon", "سوريا": "Syria", "قطر": "Qatar",
    "البحرين": "Bahrain", "عُمان": "Oman", "فلسطين": "Palestine", "إيطاليا": "Italy", "إسبانيا": "Spain",
    "هولندا": "Netherlands", "السويد": "Sweden", "أوكرانيا": "Ukraine", "باكستان": "Pakistan",
    "بنغلاديش": "Bangladesh", "الفلبين": "Philippines", "تايلاند": "Thailand", "فيتنام": "Vietnam",
    "أستراليا": "Australia", "المكسيك": "Mexico", "الأرجنتين": "Argentina", "جنوب أفريقيا": "South Africa",
    "نيجيريا": "Nigeria", "كينيا": "Kenya", "كوريا الجنوبية": "South Korea",
    "بيع الأرقام متوقف": "Number sales are paused",
    "قسم بيع الأرقام متوقف مؤقتاً، جرب لاحقاً.": "The number sales section is temporarily paused, please try later.",
    "شحن بكود فاوتشر": "Top up with a voucher code",
    "أدخل الكود واستلم الرصيد فوراً": "Enter the code and receive the balance instantly",
    "جيب": "Jib", "ون كاش": "OneCash",
    "محفظة إلكترونية يمنية": "Yemeni e-wallet",
    "دفع بالعملات الرقمية USDT": "Pay with USDT crypto",
    "رصيدك الحالي": "Your current balance", "العملة": "Currency",
    "إنهاء الجلسة": "End session", "استلام المكافأة اليومية": "Claim daily reward",
    "روابط سريعة": "Quick links", "تنبيه المخزون المنخفض": "Low stock alert",
    "نسخ الكود": "Copy code", "تم النسخ": "Copied",
    'عرض أرقامي': 'View my numbers',
    'أرقامي قيد المراجعة': 'My numbers under review',
    'إحصائياتي': 'My statistics',
    'إحصائيات': 'Statistics',
    'أرقامي': 'My numbers',
    'كل أرقامي': 'All my numbers',
    'إجمالي المشتريات': 'Total purchases',
    'أرباح الإحالات': 'Referral earnings',
    'الآيدي:': 'ID:',
    'المبلغ ($)': 'Amount ($)',
    'المكافأة اليومية': 'Daily reward',
    'بمجرد طلب الكود، سيتم تسجيل الخروج من حسابك على جهازك الشخصي لضمان عدم استرجاع الرقم.': 'Once you request the code, you will be logged out of your account on this device so the number cannot be recovered.',
    'بيع رقم تيليجرام': 'Sell Telegram number',
    'تحويل الآن': 'Transfer now',
    'تحويل رصيد': 'Balance transfer',
    'تصفح جميع الأرقام المتاحة للبيع مقسمة حسب المنصة (واتساب/تيليجرام) والدولة.': 'Browse all numbers available for sale, split by platform (WhatsApp/Telegram) and country.',
    'تلقائياً إلى رصيدك.': 'automatically to your balance.',
    'جميع الأرقام التي اشتريتها موجودة هنا، مع إمكانية سحب الكود في أي وقت.': 'All the numbers you bought are here, with the option to fetch the code at any time.',
    'جميع بياناتك مشفرة ومحمية بأعلى معايير الأمان في الموقع.': 'All your data is encrypted and protected by the highest security standards on the site.',
    'رجوع للحساب': 'Back to account',
    'رجوع للشات': 'Back to chat',
    'رسوم التحويل:': 'Transfer fee:',
    'رصيدك الحالي:': 'Your current balance:',
    'رقم الهاتف (بالصيغة الدولية)': 'Phone number (international format)',
    'ستصلك إشعارات فورية عند وصول الكود أو عند إتمام أي عملية بنجاح.': 'You will receive instant notifications when the code arrives or any operation completes successfully.',
    'سجل الأرقام المعلقة': 'Pending numbers log',
    'سجل التذاكر': 'Tickets log',
    'سحب الكود': 'Fetch code',
    'شارك الرابط مع أصدقائك على وسائل التواصل الاجتماعي.': 'Share the link with your friends on social media.',
    'شارك رابط الإحالة الخاص بك، واربح': 'Share your referral link and earn',
    'شارك رابطك مع أصدقائك واربح مكافأة مالية عند شراء أول رقم.': 'Share your link with friends and earn a reward when they buy their first number.',
    'شحن الرصيد': 'Top up balance',
    'طلب كود التحقق': 'Request verification code',
    'عرض أسعار الشراء لكل دولة': 'View buy prices by country',
    'عند تسجيل أي صديق من خلال الرابط وشراءه أول رقم، ستضاف لك مكافأة': 'When a friend registers through the link and buys their first number, a reward is added to you',
    'عند شراء أول رقم.': 'when they buy their first number.',
    'قم ببيع رقمك للبوت وسنقوم بربطه فوراً. سيتم تسجيل الخروج من جهازك تلقائياً لحماية حسابك.': 'Sell your number to the bot and we will link it instantly. You will be logged out of your device automatically to protect your account.',
    'كلما اشتريت أكثر، ترتفع رتبتك وتحصل على خصومات حصرية تلقائية.': 'The more you buy, the higher your rank and the more exclusive discounts you get automatically.',
    'كيف يعمل النظام؟': 'How does the system work?',
    'لا توجد أرقام قيد المراجعة حالياً.': 'No numbers under review right now.',
    'لكل عملية': 'For every operation',
    'لوحة التحكم الخاصة بك حيث ترى رصيدك وأرقامك المشتراة وإحصائياتك.': 'Your control panel where you see your balance, purchased numbers and statistics.',
    'متصل الآن': 'Online now',
    'مرحباً بك في متجري، يمكنك التحويل على الآيدي أدناه.': 'Welcome to my store, you can transfer using the ID below.',
    'مفتوحة': 'Open',
    'مكافآت': 'Rewards',
    'ملاحظة أمنية:': 'Security note:',
    'ملاحظة هامة': 'Important note',
    'مُحالون': 'Referred',
    'نسخ رابط الإحالة': 'Copy referral link',
    'نضمن لك حماية أرقامك وعدم استرجاعها من قبل البائع الأصلي.': 'We guarantee your numbers are protected and cannot be recovered by the original seller.',
    'نظام الإحالات': 'Referral system',
    'كيف يعمل': 'How it works',
    'آيدي التحويل': 'Transfer ID',
    'آيدي المستلم': 'Recipient ID',
    'آيديك (شاركه ليصلك رصيد)': 'Your ID (share it to receive balance)',
    'الأمان': 'Security',
    'البحث': 'Search',
    'الحماية': 'Protection',
    'الشراء': 'Buying',
    'أو': 'or',
    'اختر طريقة الشحن المناسبة لك': 'Choose the right top-up method',
    'سيتم تحديث المتجر قريباً إن شاء الله.': 'The store will be updated soon, God willing.',
    'كل ما تحتاج معرفته عن أقسام MATARI STORE': 'Everything you need to know about MATARI STORE sections',
    'أرسل رصيد لأي صديق باستخدام الآيدي الخاص به داخل الموقع.': 'Send balance to any friend using their ID on the site.',
    'أضف رصيد لحسابك باستخدام فودافون كاش، جيب، ون كاش، بينانس، أو كود شحن.': 'Add balance to your account using Vodafone Cash, Jeeb, OneCash, Binance, or a voucher code.',
    'إذا واجهت أي مشكلة، افتح تذكرة جديدة وسيرد عليك فريق الدعم.': 'If you have any problem, open a new ticket and our support team will reply.',
    'احصل على مكافأة مجانية كل 24 ساعة بمجرد الضغط على زر الاستلام.': 'Get a free reward every 24 hours by pressing the claim button.',
    'اختر الرقم الذي تريده واضغط شراء ليتم خصم السعر من رصيدك فوراً.': 'Choose the number you want and press Buy to deduct the price from your balance instantly.',
    'استخدم مربع البحث للعثور على رقم أو دولة معينة بسرعة.': 'Use the search box to quickly find a number or a specific country.',
    'اضغط على الرقم لتدخل صفحته وتضغط زر سحب الكود ليظهر لك فوراً.': 'Tap the number to open its page and press Fetch code to see it instantly.',
    'الصفحة الرئيسية التي تعرض أحدث الأرقام المتاحة وأهم الميزات.': 'The home page showing the latest available numbers and key features.',
    'خصم 0% · إجمالي: $0.00': 'Discount 0% · Total: $0.00',
}


def _trans_js():
    import json as _json
    exact = dict(_EN_TEXTS)
    long_keys = {k: v for k, v in _EN_TEXTS.items() if len(k) >= 10}
    return ('<script>(function(){'
            'var EXACT=' + _json.dumps(exact, ensure_ascii=False) + ';'
            'var LONG=' + _json.dumps(long_keys, ensure_ascii=False) + ';'
            + _TRANS_RUNNER +
            '})();</script>')


_TRANS_RUNNER = r"""
var lk = Object.keys(LONG).sort(function(a,b){ return b.length - a.length; });
var AR = /[\u0600-\u06FF]/;
function tr(text){
  var t = text.trim();
  if (EXACT.hasOwnProperty(t)) return text.replace(t, EXACT[t]);
  var out = text;
  for (var i = 0; i < lk.length; i++) {
    if (out.indexOf(lk[i]) !== -1) out = out.split(lk[i]).join(LONG[lk[i]]);
  }
  return out;
}
function walk(root){
  if (!root) return;
  var w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, null);
  var list = [], n;
  while ((n = w.nextNode())) {
    var p = n.parentNode;
    if (!p || p.nodeName === 'SCRIPT' || p.nodeName === 'STYLE' || p.nodeName === 'TEXTAREA') continue;
    if (AR.test(n.nodeValue)) list.push(n);
  }
  list.forEach(function(x){ x.nodeValue = tr(x.nodeValue); });
  if (root.querySelectorAll) {
    root.querySelectorAll('[placeholder],[title],[aria-label]').forEach(function(el){
      ['placeholder','title','aria-label'].forEach(function(a){
        var v = el.getAttribute(a);
        if (v && AR.test(v)) el.setAttribute(a, tr(v));
      });
    });
  }
}
window.mtTranslate = walk;
function start(){
  walk(document.body);
  var mo = new MutationObserver(function(muts){
    muts.forEach(function(m){
      m.addedNodes.forEach(function(node){
        if (node.nodeType === 1) walk(node);
        else if (node.nodeType === 3 && AR.test(node.nodeValue)) node.nodeValue = tr(node.nodeValue);
      });
    });
  });
  mo.observe(document.body, {childList: true, subtree: true});
}
if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
else start();
"""


def _low_stock_banner():
    try:
        rows = db().execute("SELECT country, platform, COUNT(*) c FROM numbers WHERE status='available' "
                            "GROUP BY country, platform HAVING c < 3 ORDER BY c ASC").fetchall()
    except sqlite3.Error:
        return ""
    if not rows:
        return ""
    items = "".join('<span style="display:inline-block;padding:4px 10px;border-radius:12px;background:rgba(245,158,11,.15);'
                    'font-size:12px;font-weight:800;margin:2px">%s - %s: %d</span>'
                    % (esc(r["country"]), esc(r["platform"]), r["c"]) for r in rows[:12])
    return ('<div class="container" style="margin-top:8px"><div class="card" style="padding:12px;'
            'border:1px solid rgba(245,158,11,.45);background:rgba(245,158,11,.06)">'
            '<b style="color:#f59e0b">تنبيه المخزون المنخفض</b>'
            '<div style="margin-top:6px">' + items + '</div></div></div>')


# ============================================================
# جسر البوت: حساب واحد للموقع والبوت (يحتاج متغير BRIDGE_SECRET)
# ============================================================
def _bridge_ok():
    import hmac
    key = os.environ.get("BRIDGE_SECRET", "")
    if not key:
        return False
    return hmac.compare_digest(request.headers.get("X-Bridge-Key", ""), key)


def _bridge_out(row):
    return {"ok": True, "linked": True, "user_id": row["user_id"], "username": row["username"],
            "custom_id": row["custom_id"],
            "balance": float(row["balance"] or 0), "is_admin": bool(row["is_admin"]),
            "is_banned": bool(row["is_banned"])}


@app.route("/api/bridge/login", methods=["POST"])
def bridge_login():
    if not _bridge_ok():
        return jsonify({"ok": False, "error": "forbidden"}), 403
    d = request.get_json(silent=True) or {}
    tg = d.get("telegram_id")
    ident = (d.get("username") or "").strip()
    pw = d.get("password") or ""
    if not tg or not ident or not pw:
        return jsonify({"ok": False, "error": "missing"}), 400
    if _lk_wait(ident, use_ip=False):
        return jsonify({"ok": False, "error": "locked"}), 429
    row = db().execute("SELECT * FROM users WHERE username=? OR email=?", (ident, ident.lower())).fetchone()
    if not row or not check_password_hash(row["password_hash"], pw):
        _lk_fail(ident, "bridge", use_ip=False)
        return jsonify({"ok": False, "error": "bad_credentials"}), 401
    if row["is_banned"]:
        return jsonify({"ok": False, "error": "banned"}), 403
    taken = db().execute("SELECT user_id FROM users WHERE telegram_id=? AND user_id<>?",
                         (int(tg), row["user_id"])).fetchone()
    if taken:
        return jsonify({"ok": False, "error": "telegram_taken"}), 409
    db().execute("UPDATE users SET telegram_id=? WHERE user_id=?", (int(tg), row["user_id"]))
    db().commit()
    row = db().execute("SELECT * FROM users WHERE user_id=?", (row["user_id"],)).fetchone()
    audit("bridge_login", "tg=%s user=%s" % (tg, row["username"]))
    return jsonify(_bridge_out(row))


@app.route("/api/bridge/register", methods=["POST"])
def bridge_register():
    if not _bridge_ok():
        return jsonify({"ok": False, "error": "forbidden"}), 403
    d = request.get_json(silent=True) or {}
    tg = d.get("telegram_id")
    user = (d.get("username") or "").strip()[:30]
    email = (d.get("email") or "").strip()
    pw = d.get("password") or ""
    if not tg or not user or not email or len(pw) < 6:
        return jsonify({"ok": False, "error": "missing"}), 400
    if db().execute("SELECT user_id FROM users WHERE telegram_id=?", (int(tg),)).fetchone():
        return jsonify({"ok": False, "error": "telegram_taken"}), 409
    res = create_user(user, email, pw)
    if not res:
        return jsonify({"ok": False, "error": "exists"}), 409
    uid = res[0]
    db().execute("UPDATE users SET telegram_id=? WHERE user_id=?", (int(tg), uid))
    db().commit()
    row = db().execute("SELECT * FROM users WHERE user_id=?", (uid,)).fetchone()
    audit("bridge_register", "tg=%s user=%s" % (tg, user))
    return jsonify(_bridge_out(row))


@app.route("/api/bridge/me")
def bridge_me():
    if not _bridge_ok():
        return jsonify({"ok": False, "error": "forbidden"}), 403
    tg = request.args.get("telegram_id", type=int)
    row = db().execute("SELECT * FROM users WHERE telegram_id=?", (tg,)).fetchone() if tg else None
    if not row:
        return jsonify({"ok": False, "linked": False}), 404
    return jsonify(_bridge_out(row))


@app.route("/api/bridge/transfer", methods=["POST"])
def bridge_transfer():
    """تحويل رصيد من حساب البوت (الراسل بالتيليجرام) إلى مستخدم بالآيدي المخصص. نفس قواعد /transfer."""
    if not _bridge_ok():
        return jsonify({"ok": False, "error": "forbidden"}), 403
    d = request.get_json(silent=True) or {}
    tg = d.get("telegram_id")
    to_custom = str(d.get("to_custom_id") or "").strip()
    try:
        amt = round(float(d.get("amount") or 0), 2)
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "bad_amount"}), 400
    if not tg or not to_custom:
        return jsonify({"ok": False, "error": "missing"}), 400
    me = db().execute("SELECT * FROM users WHERE telegram_id=?", (int(tg),)).fetchone()
    if not me:
        return jsonify({"ok": False, "error": "not_linked"}), 404
    fee = get_fee()
    if amt <= fee:
        return jsonify({"ok": False, "error": "amount_too_small", "fee": fee}), 400
    target = db().execute("SELECT * FROM users WHERE custom_id=?", (to_custom,)).fetchone()
    if not target:
        return jsonify({"ok": False, "error": "target_not_found"}), 404
    if target["user_id"] == me["user_id"]:
        return jsonify({"ok": False, "error": "self_transfer"}), 400
    if target["is_banned"]:
        return jsonify({"ok": False, "error": "target_banned"}), 403
    total = round(amt + fee, 4)
    if me["balance"] < total:
        return jsonify({"ok": False, "error": "insufficient", "needed": total}), 402
    net = round(amt - fee, 4)
    con = db()
    try:
        con.execute("BEGIN")
        upd = con.execute("UPDATE users SET balance=balance-? WHERE user_id=? AND balance>=?",
                          (total, me["user_id"], total)).rowcount
        if upd != 1:
            con.execute("ROLLBACK")
            return jsonify({"ok": False, "error": "insufficient"}), 402
        con.execute("UPDATE users SET balance=balance+? WHERE user_id=?", (net, target["user_id"]))
        con.execute("INSERT INTO transfers(from_id,to_id,amount,fee) VALUES(?,?,?,?)",
                    (me["user_id"], target["user_id"], amt, fee))
        con.commit()
    except Exception:
        try:
            con.execute("ROLLBACK")
        except Exception:
            pass
        return jsonify({"ok": False, "error": "tx_failed"}), 500
    make_safe_backup()
    audit("transfer_out", "bridge to=%s amt=%s fee=%s" % (to_custom, amt, fee))
    return jsonify({"ok": True, "net": net, "fee": fee, "to": target["username"],
                    "target_tg": target["telegram_id"]})



# ============================================================
# الرد التلقائي في الدعم الفني (FAQ): كلمات مفتاحية -> إجابة جاهزة
# ============================================================
_FAQ_DEFAULTS = [
    ("شحن,رصيد,ايداع,اشحن,فاوتشر", "لشحن رصيدك: ادخل حسابي ثم شحن واختر الطريقة (جيب، ون كاش، بينانس، او كود فاوتشر). بينانس يتأكد تلقائياً، والباقي يضاف بعد مراجعة الادارة."),
    ("كود,otp,سحب,ما وصل,ماجاني", "لسحب الكود: حسابي ثم أرقامي، افتح الرقم واضغط سحب الكود الآن. تأكد انك طلبت الكود من التطبيق اولاً، والسحب متاح 3 ايام من الشراء."),
    ("سعر,اسعار,بكم", "اسعار الارقام تظهر في المتجر حسب الدولة والمنصة، وتقدر تستخدم كوبون خصم او مستويات VIP."),
    ("بيع,ابيع,بيع رقم", "لبيع رقم تيليجرام: ادخل المتجر واضغط بيع رقم، اكتب الرقم وادخل الكود. بعد مراجعة الادارة يضاف المبلغ لرصيدك خلال 24 ساعة."),
    ("تحويل,حول,ارسال رصيد", "تحويل الرصيد: حسابي ثم تحويل، ادخل آيدي المستلم (8 ارقام) والمبلغ. توجد رسوم تحويل بسيطة تظهر في الصفحة."),
    ("كوبون,خصم", "ادخل كود الخصم في صفحة تأكيد الشراء واضغط تطبيق."),
    ("احاله,رابط الدعوه", "رابط الاحالة في حسابي ثم الاحالات، وتحصل على مكافأة عند تسجيل صديقك."),
    ("مكافاه,هديه,يومي", "المكافأة اليومية من حسابي، زر استلام المكافأة مرة كل يوم."),
]


def _bot_split(text):
    t = str(text or "")
    for p in ("[bot] ", "🤖 رد تلقائي: ", "🤖 رد تلقائي:", "🤖 ", "🤖"):
        if t.startswith(p):
            return True, t[len(p):].strip()
    return False, t


_BOT_SVG = ('<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" '
            'stroke-linecap="round" stroke-linejoin="round"><rect x="4" y="8" width="16" height="12" rx="3"/>'
            '<path d="M12 8V5"/><circle cx="12" cy="4" r="1"/><circle cx="9" cy="14" r="1" fill="currentColor"/>'
            '<circle cx="15" cy="14" r="1" fill="currentColor"/><path d="M2 13v3M22 13v3"/></svg>')


def _bot_text_html(text):
    is_bot, clean = _bot_split(text)
    if not is_bot:
        return esc(text)
    return ('<span style="display:inline-flex;align-items:center;gap:5px;font-size:10px;font-weight:900;color:#06b6d4;'
            'background:rgba(6,182,212,.14);border:1px solid rgba(6,182,212,.35);padding:2px 8px;border-radius:20px;'
            'margin-bottom:6px">' + _BOT_SVG + 'رد آلي</span><span style="display:block">' + esc(clean) + '</span>')


def _faq_norm(t):
    t = str(t or "").lower()
    t = re.sub(r"[\u064B-\u0652\u0640]", "", t)
    for a, b in (("أ", "ا"), ("إ", "ا"), ("آ", "ا"), ("ة", "ه"), ("ى", "ي")):
        t = t.replace(a, b)
    return t


def _faq_ensure():
    con = db()
    con.execute("CREATE TABLE IF NOT EXISTS support_faq(id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "keywords TEXT NOT NULL, answer TEXT NOT NULL, is_active INTEGER DEFAULT 1, "
                "hits INTEGER DEFAULT 0, created_at TEXT DEFAULT (datetime('now')))")
    if "title" not in [r[1] for r in con.execute("PRAGMA table_info(support_faq)")]:
        con.execute("ALTER TABLE support_faq ADD COLUMN title TEXT DEFAULT ''")
    con.commit()
    if get_setting("FAQ_SEEDED", "") != "1":
        for k, a in _FAQ_DEFAULTS:
            con.execute("INSERT INTO support_faq(keywords, answer) VALUES(?,?)", (k, a))
        con.commit()
        set_setting("FAQ_SEEDED", "1")
    # FAQ_TITLES_V1: عناوين أزرار الأسئلة السريعة للردود الافتراضية (مرة واحدة، لا تكرر عنواناً موجوداً)
    if get_setting("FAQ_TITLES_V1", "") != "1":
        _tl = ("شحن", "سحب الكود", "الأسعار", "بيع رقم", "تحويل رصيد", "كوبون خصم", "الإحالة", "المكافأة اليومية")
        _tt = {a: t for (k, a), t in zip(_FAQ_DEFAULTS, _tl)}
        _rows = con.execute("SELECT id, title, answer FROM support_faq").fetchall()
        _used = set(_faq_norm(r["title"]).strip() for r in _rows if (r["title"] or "").strip())
        for r in _rows:
            t = _tt.get(r["answer"])
            if t and not (r["title"] or "").strip() and _faq_norm(t).strip() not in _used:
                con.execute("UPDATE support_faq SET title=? WHERE id=?", (t, r["id"]))
                _used.add(_faq_norm(t).strip())
        con.commit()
        set_setting("FAQ_TITLES_V1", "1")


def _faq_auto_reply(tid, text):
    """يرد تلقائياً لو وجد تطابقاً. لا يكسر الدعم أبداً لو حصل خطأ."""
    try:
        if get_setting("FAQ_ENABLED", "1") != "1":
            return
        _faq_ensure()
        nt = _faq_norm(text)
        best, best_score = None, 0
        for r in db().execute("SELECT * FROM support_faq WHERE is_active=1").fetchall():
            score = 0
            for k in re.split(r"[,،\n]", r["keywords"] or ""):
                k = _faq_norm(k).strip()
                if k and k in nt:
                    score += len(k)
            if score > best_score:
                best, best_score = r, score
        if best:
            db().execute("INSERT INTO ticket_messages(ticket_id, sender, text, is_read) VALUES(?,?,?,1)",
                         (tid, "admin", "[bot] " + best["answer"]))
            db().execute("UPDATE support_faq SET hits=hits+1 WHERE id=?", (best["id"],))
            db().commit()
    except Exception as e:
        log.warning("[FAQ] فشل الرد التلقائي: %s", e)


@app.route("/support/faq/<int:fid>", methods=["POST"])
@login_required
def support_faq_pick(fid):
    u = current_user()
    _faq_ensure()
    r = db().execute("SELECT * FROM support_faq WHERE id=? AND is_active=1", (fid,)).fetchone()
    if r and (r["title"] or "").strip():
        t = db().execute("SELECT id FROM tickets WHERE user_id=? AND status='open' ORDER BY id DESC LIMIT 1",
                         (u["user_id"],)).fetchone()
        if not t:
            cur = db().execute("INSERT INTO tickets(user_id,subject,message,status) VALUES(?,?,?,'open')",
                               (u["user_id"], "محادثة دعم", ""))
            tid = cur.lastrowid
        else:
            tid = t["id"]
        db().execute("INSERT INTO ticket_messages(ticket_id, sender, text, is_read) VALUES(?,?,?,1)",
                     (tid, "user", r["title"]))
        db().execute("INSERT INTO ticket_messages(ticket_id, sender, text, is_read) VALUES(?,?,?,1)",
                     (tid, "admin", "[bot] " + r["answer"]))
        db().execute("UPDATE support_faq SET hits=hits+1 WHERE id=?", (fid,))
        db().commit()
    return redirect(url_for("support"))


@app.route("/admin/faq", methods=["GET", "POST"])
@admin_required
def admin_faq():
    _faq_ensure()
    if request.method == "POST":
        act = request.form.get("action", "")
        fid = request.form.get("id", "")
        if act == "add":
            title = request.form.get("title", "").strip()[:60]
            ans = request.form.get("answer", "").strip()[:800]
            kw = request.form.get("keywords", "").strip()[:300]
            if title and ans:
                db().execute("INSERT INTO support_faq(keywords, answer, title) VALUES(?,?,?)", (kw, ans, title))
                db().commit()
                flash("تمت إضافة الزر.", "success")
            else:
                flash("اسم الزر والإجابة مطلوبان.", "error")
        elif act == "delete" and fid.isdigit():
            db().execute("DELETE FROM support_faq WHERE id=?", (int(fid),))
            db().commit()
            flash("تم الحذف.", "success")
        elif act == "toggle" and fid.isdigit():
            db().execute("UPDATE support_faq SET is_active=1-is_active WHERE id=?", (int(fid),))
            db().commit()
        elif act == "edit" and fid.isdigit():
            title = request.form.get("title", "").strip()[:60]
            ans = request.form.get("answer", "").strip()[:800]
            kw = request.form.get("keywords", "").strip()[:300]
            if ans:
                db().execute("UPDATE support_faq SET title=?, answer=?, keywords=? WHERE id=?",
                             (title, ans, kw, int(fid)))
                db().commit()
                flash("تم الحفظ.", "success")
        elif act == "global":
            set_setting("FAQ_ENABLED", "1" if request.form.get("enabled") == "on" else "0")
            flash("تم حفظ حالة الرد بالكلمات.", "success")
        return redirect(url_for("admin_faq"))
    on = get_setting("FAQ_ENABLED", "1") == "1"
    rows = db().execute("SELECT * FROM support_faq ORDER BY id").fetchall()
    inp = "width:100%;background:var(--bg2);color:var(--text);border:1px solid var(--border);border-radius:10px;padding:10px;margin-bottom:8px;font-family:inherit"
    items = ""
    for r in rows:
        st = "شغال" if r["is_active"] else "متوقف"
        items += ('<div class="card" style="padding:12px;margin-bottom:10px">'
                  '<form method="POST" style="margin:0"><input type="hidden" name="action" value="edit">'
                  '<input type="hidden" name="id" value="' + str(r["id"]) + '">'
                  '<input name="title" value="' + esc(r["title"] or "") + '" maxlength="60" placeholder="اسم الزر (فاضي = ما يظهر كزر)" style="' + inp + '">'
                  '<textarea name="answer" rows="3" maxlength="800" style="' + inp + '">' + esc(r["answer"]) + '</textarea>'
                  '<input name="keywords" value="' + esc(r["keywords"] or "") + '" maxlength="300" placeholder="كلمات للرد التلقائي (اختياري)" style="' + inp + '">'
                  '<div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">'
                  '<button class="btn btn-sm" type="submit">حفظ</button>'
                  '<span style="color:var(--muted);font-size:12px">استُخدم ' + str(r["hits"]) + ' مرة · ' + st + '</span></div></form>'
                  '<div style="display:flex;gap:8px;margin-top:8px">'
                  '<form method="POST" style="margin:0"><input type="hidden" name="action" value="toggle">'
                  '<input type="hidden" name="id" value="' + str(r["id"]) + '">'
                  '<button class="btn btn-sm btn-ghost" type="submit">تشغيل/إيقاف</button></form>'
                  '<form method="POST" style="margin:0" onsubmit="return confirm(\'حذف؟\')">'
                  '<input type="hidden" name="action" value="delete"><input type="hidden" name="id" value="' + str(r["id"]) + '">'
                  '<button class="btn btn-sm" type="submit" style="background:rgba(239,68,68,.15);color:#ef4444;'
                  'border:1px solid rgba(239,68,68,.35)">حذف</button></form></div></div>')
    if not items:
        items = '<div class="card" style="text-align:center;color:var(--muted)">لا توجد أزرار.</div>'
    body = ('<div class="container" style="max-width:720px"><div class="section-title">أزرار الدعم والرد التلقائي</div>'
            '<form method="POST" class="card" style="padding:14px;margin-bottom:14px">'
            '<div style="font-weight:900;margin-bottom:8px">إضافة زر جديد</div>'
            '<input type="hidden" name="action" value="add">'
            '<input name="title" required maxlength="60" placeholder="اسم الزر (مثال: ما وصلني الكود)" style="' + inp + '">'
            '<textarea name="answer" required rows="3" maxlength="800" placeholder="الرد اللي يجي للمستخدم" style="' + inp + '"></textarea>'
            '<input name="keywords" maxlength="300" placeholder="اختياري: كلمات مفتاحية للرد التلقائي (كود,otp,سحب)" style="' + inp + '">'
            '<button class="btn" type="submit">إضافة</button></form>'
            '<form method="POST" class="card" style="padding:14px;margin-bottom:14px;display:flex;gap:12px;align-items:center">'
            '<input type="hidden" name="action" value="global">'
            '<label style="display:flex;gap:8px;align-items:center;font-weight:800"><input type="checkbox" name="enabled"'
            + (" checked" if on else "") + ' style="width:18px;height:18px"> الرد التلقائي بالكلمات شغال</label>'
            '<button class="btn btn-sm" type="submit">حفظ</button></form>'
            + items +
            '<div style="margin-top:12px"><a href="/admin" class="btn btn-ghost btn-sm">رجوع للوحة</a></div></div>')
    return page("admin_faq", body=body)


# ===== SOCIAL-LOGIN (Google + Telegram) =====
# لحذف الميزة: احذف هذه الكتلة كلها وسطرَي {_social_buttons_html()} من قالبي login و register.
# الإعدادات من متغيرات البيئة: SITE_URL, GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET,
# TG_LOGIN_BOT_TOKEN, TG_LOGIN_BOT_USERNAME. بدونها لا يظهر أي زر.
import hmac as _hmac, hashlib as _hashlib
from urllib.parse import urlencode as _sl_urlencode, quote as _sl_quote


def _sl_get(name):
    # SL-ADMIN-SETTINGS: متغير البيئة له الأولوية، وإلا القيمة من إعدادات الأدمن
    v = (os.environ.get(name) or "").strip()
    if v:
        return v
    try:
        return (get_setting(name, "") or "").strip()
    except Exception:
        return ""


def _sl_cfg():
    return {
        "base": _sl_get("SITE_URL").rstrip("/"),
        "g_id": _sl_get("GOOGLE_CLIENT_ID"),
        "g_secret": _sl_get("GOOGLE_CLIENT_SECRET"),
        "tg_token": _sl_get("TG_LOGIN_BOT_TOKEN"),
        "tg_bot": _sl_get("TG_LOGIN_BOT_USERNAME").lstrip("@"),
    }


def _sl_ensure():
    con = db()
    con.execute("CREATE TABLE IF NOT EXISTS user_oauth(id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "provider TEXT NOT NULL, provider_uid TEXT NOT NULL, user_id INTEGER NOT NULL, "
                "email TEXT DEFAULT '', created_at TEXT DEFAULT CURRENT_TIMESTAMP, "
                "UNIQUE(provider, provider_uid))")
    con.commit()


def _social_buttons_html():
    # SL-UI-V2: تصميم موحّد لأزرار الدخول السريع
    try:
        c = _sl_cfg()
        if not c["base"]:
            return ""
        ref = (request.args.get("ref") or "").strip()[:64]
        q = ("?ref=" + _sl_quote(ref, safe="")) if ref else ""
        btns = ""
        if c["g_id"] and c["g_secret"]:
            btns += ('<a class="sl-btn sl-g" href="/auth/google' + q + '">'
                     '<svg width="20" height="20" viewBox="0 0 48 48"><path fill="#EA4335" d="M24 9.5c3.5 0 6.6 1.2 9.1 3.6l6.8-6.8C35.9 2.4 30.4 0 24 0 14.6 0 6.5 5.4 2.6 13.2l7.9 6.1C12.4 13.6 17.7 9.5 24 9.5z"/>'
                     '<path fill="#4285F4" d="M46.1 24.5c0-1.6-.1-3.1-.4-4.5H24v9h12.4c-.5 2.9-2.2 5.3-4.6 6.9l7.4 5.7c4.3-4 6.9-9.9 6.9-17.1z"/>'
                     '<path fill="#FBBC05" d="M10.5 28.7c-.5-1.4-.8-2.9-.8-4.7s.3-3.3.8-4.7l-7.9-6.1C.9 16.4 0 20.1 0 24s.9 7.6 2.6 10.8l7.9-6.1z"/>'
                     '<path fill="#34A853" d="M24 48c6.5 0 11.9-2.1 15.9-5.8l-7.4-5.7c-2.1 1.4-4.8 2.3-8.5 2.3-6.3 0-11.6-4.1-13.5-9.8l-7.9 6.1C6.5 42.6 14.6 48 24 48z"/></svg>'
                     '<span>Google</span></a>')
        bot_id = c["tg_token"].split(":")[0] if ":" in c["tg_token"] else ""
        js = ""
        if bot_id.isdigit() and c["tg_bot"]:
            btns += ('<button type="button" class="sl-btn sl-t" onclick="matariTgLogin()">'
                     '<svg width="20" height="20" viewBox="0 0 24 24" fill="#fff"><path d="M9.78 18.65l.28-4.23 7.68-6.92c.34-.31-.07-.46-.52-.19L7.74 13.3 3.64 12c-.88-.25-.89-.86.2-1.3l15.97-6.16c.73-.33 1.43.18 1.15 1.3l-2.72 12.81c-.19.91-.74 1.13-1.5.71L12.6 16.3l-1.99 1.93c-.23.23-.42.42-.83.42z"/></svg>'
                     '<span>Telegram</span></button>')
            js = _tgl_js()
        if not btns:
            return ""
        css = ('<style>.sl-wrap{margin-top:18px}'
               '.sl-div{display:flex;align-items:center;gap:10px;color:#6b8ab8;font-size:12px;font-weight:700}'
               '.sl-div:before,.sl-div:after{content:"";flex:1;height:1px;background:rgba(107,138,184,.3)}'
               '.sl-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:10px;margin-top:12px}'
               '.sl-btn{display:flex;align-items:center;justify-content:center;gap:9px;height:48px;border-radius:14px;'
               'border:1px solid rgba(255,255,255,.12);font-weight:800;font-size:14px;text-decoration:none;cursor:pointer;'
               'font-family:inherit;transition:transform .15s,box-shadow .15s;box-sizing:border-box}'
               '.sl-btn:hover{box-shadow:0 6px 18px rgba(0,212,255,.25)}.sl-btn:active{transform:scale(.97)}'
               '.sl-g{background:#fff;color:#1f1f1f}'
               '.sl-t{background:linear-gradient(135deg,#2AABEE,#229ED9);color:#fff;border-color:transparent}</style>')
        return (css + '<div class="sl-wrap"><div class="sl-div"><span>أو المتابعة عبر</span></div>'
                '<div class="sl-grid">' + btns + '</div></div>' + js)
    except Exception:
        log.exception("[SOCIAL] buttons")
        return ""


def _sl_login_or_create(provider, puid, display, email=""):
    _sl_ensure()
    puid = str(puid)
    row = db().execute("SELECT user_id FROM user_oauth WHERE provider=? AND provider_uid=?",
                       (provider, puid)).fetchone()
    ref_code = (session.get("oauth_ref") or "").strip()
    uid = None
    custom_id = None
    if row:
        u = get_user(row["user_id"])
        if u:
            if is_banned(u):
                flash("حسابك محظور.", "error")
                return redirect(url_for("login"))
            uid = u["user_id"]
    if uid is None:
        referred_by = None
        if ref_code:
            rr = db().execute("SELECT user_id FROM users WHERE username=?", (ref_code,)).fetchone()
            if rr:
                referred_by = rr["user_id"]
        base = re.sub(r"[^A-Za-z0-9_]", "", display or "")[:14]
        if len(base) < 3:
            base = (base + "user")[:14]
        for _ in range(10):
            uname = base + str(random.randint(1000, 9999))
            uid, _rk, custom_id = create_user(uname, uname.lower() + "@matari.local",
                                              secrets.token_urlsafe(24), referred_by)
            if uid:
                break
        if not uid:
            flash("تعذّر إنشاء الحساب، حاول مرة ثانية.", "error")
            return redirect(url_for("login"))
        if row:
            db().execute("UPDATE user_oauth SET user_id=? WHERE provider=? AND provider_uid=?",
                         (uid, provider, puid))
        else:
            db().execute("INSERT INTO user_oauth(provider, provider_uid, user_id, email) VALUES(?,?,?,?)",
                         (provider, puid, uid, (email or "")[:120]))
        db().commit()
        if referred_by and get_setting("REFERRAL_ENABLED", "1") == "1":
            try:
                reward = float(get_setting("REFERRAL_REWARD", "0.001"))
                db().execute("UPDATE users SET balance=balance+?, referral_earnings=referral_earnings+? WHERE user_id=?",
                             (reward, reward, referred_by))
                db().commit()
            except Exception:
                log.exception("[SOCIAL] referral credit")
    session.clear()
    session["user_id"] = uid
    session.permanent = True
    if custom_id:
        flash("أهلاً بيك! آيديك: %s" % custom_id, "success")
    return redirect(url_for("dashboard"))


@app.route("/auth/google")
def auth_google():
    c = _sl_cfg()
    if not (c["base"] and c["g_id"] and c["g_secret"]):
        flash("الدخول عبر Google غير مفعّل.", "error")
        return redirect(url_for("login"))
    st = secrets.token_urlsafe(24)
    session["sl_state"] = st
    ref = (request.args.get("ref") or "").strip()[:64]
    if ref:
        session["oauth_ref"] = ref
    qs = _sl_urlencode({"client_id": c["g_id"], "redirect_uri": c["base"] + "/auth/google/callback",
                        "response_type": "code", "scope": "openid email profile",
                        "state": st, "prompt": "select_account"})
    return redirect("https://accounts.google.com/o/oauth2/v2/auth?" + qs)


@app.route("/auth/google/callback")
def auth_google_callback():
    c = _sl_cfg()
    st = session.pop("sl_state", "")
    got = request.args.get("state", "")
    if (not (c["base"] and c["g_id"] and c["g_secret"]) or request.args.get("error")
            or not st or not _hmac.compare_digest(st, got)):
        flash("فشل الدخول عبر Google، حاول مرة ثانية.", "error")
        return redirect(url_for("login"))
    try:
        import requests
        tr = requests.post("https://oauth2.googleapis.com/token", data={
            "code": request.args.get("code", ""), "client_id": c["g_id"], "client_secret": c["g_secret"],
            "redirect_uri": c["base"] + "/auth/google/callback", "grant_type": "authorization_code"}, timeout=12)
        tok = (tr.json() or {}).get("access_token")
        if not tok:
            raise ValueError("no token")
        ir = requests.get("https://openidconnect.googleapis.com/v1/userinfo",
                          headers={"Authorization": "Bearer " + tok}, timeout=12)
        info = ir.json() or {}
        sub = str(info.get("sub") or "")
        if not sub:
            raise ValueError("no sub")
    except Exception as e:
        log.warning("[SOCIAL] google exchange failed: %s", type(e).__name__)
        flash("فشل الدخول عبر Google، حاول مرة ثانية.", "error")
        return redirect(url_for("login"))
    em = str(info.get("email") or "")
    name = str(info.get("given_name") or em.split("@")[0] or "user")
    return _sl_login_or_create("google", sub, name, em)


@app.route("/auth/telegram")
def auth_telegram():
    c = _sl_cfg()
    if not (c["tg_token"] and c["tg_bot"]):
        flash("الدخول عبر تلغرام غير مفعّل.", "error")
        return redirect(url_for("login"))
    data = {}
    for k in ("id", "first_name", "last_name", "username", "photo_url", "auth_date"):
        v = request.args.get(k)
        if v is not None:
            data[k] = v
    h = request.args.get("hash", "")
    check = "\n".join("%s=%s" % (k, data[k]) for k in sorted(data))
    calc = _hmac.new(_hashlib.sha256(c["tg_token"].encode()).digest(), check.encode(), _hashlib.sha256).hexdigest()
    try:
        fresh = abs(time.time() - int(data.get("auth_date", "0"))) <= 600
    except ValueError:
        fresh = False
    if not (h and _hmac.compare_digest(calc, h) and fresh and data.get("id", "").isdigit()):
        flash("فشل التحقق من تلغرام، حاول مرة ثانية.", "error")
        return redirect(url_for("login"))
    ref = (request.args.get("ref") or "").strip()[:64]
    if ref:
        session["oauth_ref"] = ref
    name = data.get("username") or data.get("first_name") or "tg"
    return _sl_login_or_create("telegram", data["id"], name, "")
@app.route("/admin/social-check")
@admin_required
def admin_social_check():
    # SL-CHECK: فحص إعداد الدخول السريع (لا يطبع أي سر)
    from urllib.parse import urlparse as _sl_urlparse
    c = _sl_cfg()
    rows = []

    def add(ok, title, detail=""):
        icon = "✅" if ok is True else ("❌" if ok is False else "ℹ️")
        rows.append('<div class="r"><b>%s %s</b><div class="d">%s</div></div>' % (icon, esc(title), esc(detail)))

    base = c["base"]
    add(bool(base), "رابط الموقع SITE_URL", base or "غير مضبوط")
    if base:
        now_host = _sl_urlparse(request.host_url).netloc.lower()
        want_host = _sl_urlparse(base).netloc.lower()
        add(now_host == want_host, "أنت فاتح الصفحة من نفس رابط الموقع؟", "الحالي: %s | المضبوط: %s" % (now_host, want_host))
        add(base.startswith("https://"), "الرابط https", base.split(":")[0])
    add(bool(c["g_id"]), "Google Client ID", "موجود" if c["g_id"] else "غير مضبوط")
    add(bool(c["g_secret"]), "Google Client Secret", "موجود" if c["g_secret"] else "غير مضبوط")
    if base:
        add(None, "Redirect URI المطلوب في Google Cloud (انسخه بالضبط)", base + "/auth/google/callback")
    tok = c["tg_token"]
    ubot = c["tg_bot"]
    add(bool(ubot), "يوزر بوت الدخول", ("@" + ubot) if ubot else "غير مضبوط")
    fmt_ok = bool(re.fullmatch(r"[0-9]{6,12}:[A-Za-z0-9_-]{30,}", tok))
    add(fmt_ok, "صيغة توكن بوت الدخول", "طول=%d" % len(tok) if tok else "غير مضبوط")
    if fmt_ok:
        bot_id = tok.split(":")[0]
        real_user = ""
        try:
            import requests
            gm = requests.get("https://api.telegram.org/bot" + tok + "/getMe", timeout=8).json()
            if gm.get("ok"):
                real_user = str((gm.get("result") or {}).get("username") or "")
            add(bool(real_user), "التوكن يعمل عند تلغرام (getMe)", ("البوت: @" + real_user) if real_user else "تلغرام رفض التوكن، انسخه من BotFather من جديد")
        except Exception as e:
            add(False, "الاتصال بتلغرام", type(e).__name__)
        if real_user and ubot:
            add(real_user.lower() == ubot.lower(), "اليوزر المضبوط يطابق صاحب التوكن", "التوكن تابع لـ @%s | المضبوط @%s" % (real_user, ubot))
        if base:
            dom = _sl_urlparse(base).netloc
            add(None, "الدومين اللي لازم تسجّله في BotFather بالأمر /setdomain", "%s (للبوت @%s)" % (dom, real_user or ubot))
            try:
                import requests
                rr = requests.get("https://oauth.telegram.org/auth", params={"bot_id": bot_id, "origin": base, "embed": "1", "request_access": "write"},
                                  timeout=8, headers={"User-Agent": "Mozilla/5.0"})
                if "Bot domain invalid" in rr.text:
                    add(False, "تلغرام يقبل هذا الدومين لهذا البوت؟", "لا: Bot domain invalid. أعد /setdomain بالدومين أعلاه للبوت الصحيح")
                else:
                    add(True, "تلغرام يقبل هذا الدومين لهذا البوت؟", "يبدو مقبولاً (فحص تقريبي)")
            except Exception as e:
                add(None, "فحص قبول الدومين", "تعذّر: " + type(e).__name__)
    html = ('<!doctype html><html dir="rtl" lang="ar"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1"><title>فحص الدخول السريع</title>'
            '<style>body{margin:0;padding:16px;background:#0b0f1a;color:#e8eefc;font-family:system-ui,sans-serif}'
            '.r{background:#121a2b;border:1px solid #223;border-radius:12px;padding:12px 14px;margin:10px 0}'
            '.d{color:#9fb0d0;font-size:13px;margin-top:6px;direction:ltr;text-align:right;word-break:break-all}'
            'a{color:#6cb6ff}</style></head><body><h2>فحص الدخول السريع</h2>'
            + "".join(rows) + '<p><a href="/admin/settings">الرجوع للإعدادات</a></p></body></html>')
    return Response(html, mimetype="text/html")


# ===== TGL-BOT-LOGIN: الدخول عبر بوت تلغرام (ويبهوك، بدون /setdomain) =====
# يستخدم نفس TG_LOGIN_BOT_TOKEN وTG_LOGIN_BOT_USERNAME وSITE_URL. لا يحتاج أي ملف خارجي.
_TGL_WH = {}


def _tgl_ensure():
    con = db()
    con.execute("CREATE TABLE IF NOT EXISTS tg_login_tokens(token TEXT PRIMARY KEY, code TEXT NOT NULL, "
                "status TEXT NOT NULL DEFAULT 'pending', tg_id TEXT DEFAULT '', tg_name TEXT DEFAULT '', "
                "created_at INTEGER NOT NULL, used INTEGER NOT NULL DEFAULT 0)")
    con.commit()


def _tgl_secrets():
    k = _sl_cfg()["tg_token"].encode()
    return (_hmac.new(k, b"tgl-path", _hashlib.sha256).hexdigest()[:40],
            _hmac.new(k, b"tgl-hdr", _hashlib.sha256).hexdigest()[:40])


def _tgl_api(method, payload):
    try:
        import requests
        r = requests.post("https://api.telegram.org/bot" + _sl_cfg()["tg_token"] + "/" + method, json=payload, timeout=8)
        return r.json() or {}
    except Exception as e:
        log.warning("[TGL] %s failed: %s", method, type(e).__name__)
        return {}


def _tgl_ensure_webhook(force=False):
    c = _sl_cfg()
    if not (c["base"] and c["tg_token"]):
        return False
    if _tgl_poll_mode():  # TGL-POLL: لا ويبهوك على localhost (يتعارض مع getUpdates)
        return True
    p, h = _tgl_secrets()
    want = c["base"] + "/tg/login-webhook/" + p
    key = (want, h)
    if not force and _TGL_WH.get("k") == key:
        return True
    if not force:
        info = _tgl_api("getWebhookInfo", {}).get("result") or {}
        if info.get("url") == want:
            _TGL_WH["k"] = key
            return True
    r = _tgl_api("setWebhook", {"url": want, "secret_token": h,
                                "allowed_updates": ["message", "callback_query"], "drop_pending_updates": True})
    ok = bool(r.get("ok"))
    if ok:
        _TGL_WH["k"] = key
    return ok


# ===== TGL-POLL: استقبال تحديثات بوت الدخول بدون ويبهوك (يعمل على Termux/localhost) =====
# الويبهوك يحتاج رابطاً عاماً https. على localhost نستخدم getUpdates داخل web.py نفسه.
# لحذف الميزة: احذف هذه الكتلة وكتلة التشغيل قرب نهاية الملف وأسطر TGL-POLL الصغيرة.
_TGL_POLL = {"started": False, "err": "", "stop": False}


def _tgl_poll_mode():
    m = (os.environ.get("TGL_MODE") or "").strip().lower()
    if m == "poll":
        return True
    if m == "webhook":
        return False
    base = _sl_cfg()["base"].lower()
    if not base.startswith("https://"):
        return True
    return bool(re.search(r"://(localhost|127\.|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|0\.0\.0\.0)", base))


def _tgl_longpoll():
    import requests
    offset = None
    cleared = ""
    warned = ""
    time.sleep(4)
    while not _TGL_POLL.get("stop"):
        try:
            with app.app_context():
                tok = _sl_cfg()["tg_token"]
                pm = _tgl_poll_mode()
            if not tok or not pm:
                time.sleep(10)
                continue
            if tok == (os.environ.get("BOT_TOKEN") or "").strip():
                _TGL_POLL["err"] = "same_token"
                if warned != "same":
                    log.warning("[TGL] TG_LOGIN_BOT_TOKEN هو نفس BOT_TOKEN لبوت المتجر، اصنع بوتاً مخصصاً للدخول من BotFather")
                    warned = "same"
                time.sleep(30)
                continue
            if cleared != tok:
                with app.app_context():
                    _tgl_api("deleteWebhook", {"drop_pending_updates": False})
                cleared = tok
                offset = None
            r = requests.post("https://api.telegram.org/bot" + tok + "/getUpdates",
                              json={"offset": offset, "timeout": 25, "allowed_updates": ["message", "callback_query"]}, timeout=35)
            d = r.json() or {}
            if not d.get("ok"):
                code = d.get("error_code")
                _TGL_POLL["err"] = "%s %s" % (code or "", str(d.get("description") or "")[:80])
                if warned != str(code):
                    log.warning("[TGL] getUpdates فشل: %s", _TGL_POLL["err"])
                    warned = str(code)
                time.sleep(15 if code == 409 else 5)
                continue
            _TGL_POLL["err"] = ""
            warned = ""
            for u in d.get("result") or []:
                offset = u["update_id"] + 1
                try:
                    with app.app_context():
                        _tgl_handle(u)
                except Exception:
                    log.exception("[TGL] poll handle")
        except Exception as e:
            log.warning("[TGL] poll loop: %s", type(e).__name__)
            time.sleep(5)


def _tgl_start_poller():
    if _TGL_POLL["started"]:
        return
    if os.environ.get("MATARI_AUTOPAY", "1") != "1" or os.environ.get("MATARI_TGL_POLL", "1") != "1":
        return
    _TGL_POLL["started"] = True
    import threading
    threading.Thread(target=_tgl_longpoll, daemon=True, name="tgl-poll").start()
    log.info("[TGL] تم تشغيل مستقبل بوت الدخول (getUpdates)")
# ===== END TGL-POLL =====


def _tgl_js():
    return r'''<script>
function matariTgLogin(){
  var ref=new URLSearchParams(location.search).get("ref")||"";
  var ov=document.createElement("div");
  ov.style.cssText="position:fixed;inset:0;z-index:99999;background:rgba(5,8,16,.88);display:flex;align-items:center;justify-content:center;padding:18px";
  var card=document.createElement("div");
  card.dir="rtl";
  card.style.cssText="background:#101a2e;border:1px solid rgba(255,255,255,.12);border-radius:18px;padding:20px;max-width:360px;width:100%;color:#e8eefc;text-align:center;font-family:inherit";
  ov.appendChild(card);
  function el(tag,txt,css){var e=document.createElement(tag);if(txt){e.textContent=txt;}if(css){e.style.cssText=css;}card.appendChild(e);return e;}
  el("div","الدخول عبر تلغرام","font-size:18px;font-weight:900;margin-bottom:10px");
  var info=el("div","جارٍ التجهيز...","font-size:14px;color:#9fb0d0;line-height:1.8");
  document.body.appendChild(ov);
  var timer=null;
  function close(){if(timer){clearInterval(timer);}if(ov.parentNode){ov.parentNode.removeChild(ov);}}
  function addClose(){var b=el("button","إغلاق","margin-top:14px;padding:10px 22px;border-radius:12px;border:1px solid rgba(255,255,255,.2);background:transparent;color:#e8eefc;font-weight:700;cursor:pointer");b.type="button";b.onclick=close;}
  fetch("/auth/tgbot/start"+(ref?("?ref="+encodeURIComponent(ref)):""),{credentials:"same-origin"}).then(function(r){return r.json();}).then(function(d){
    if(!d.ok){info.textContent=d.msg||"تعذّر البدء، حاول لاحقاً.";addClose();return;}
    info.textContent="1) اضغط الزر وافتح البوت ثم Start";
    var a=el("a","فتح تلغرام","display:block;margin:14px 0;padding:13px;border-radius:14px;background:linear-gradient(135deg,#2AABEE,#229ED9);color:#fff;font-weight:800;text-decoration:none");
    a.href=d.url;a.target="_blank";a.rel="noopener";
    el("div","2) البوت بيسألك تؤكد، وأكّد فقط إذا كان الرمز هذا:","font-size:14px;color:#9fb0d0");
    el("div",d.code,"font-size:34px;font-weight:900;letter-spacing:8px;margin:10px 0;direction:ltr");
    var st=el("div","بانتظار التأكيد...","font-size:13px;color:#6b8ab8");
    timer=setInterval(function(){
      fetch("/auth/tgbot/poll",{credentials:"same-origin"}).then(function(r){return r.json();}).then(function(p){
        if(p.s==="ok"){clearInterval(timer);st.textContent="تم! جارٍ الدخول...";location.href=p.to||"/";}
        else if(p.s==="denied"){clearInterval(timer);st.textContent="تم رفض الطلب من تلغرام.";}
        else if(p.s==="expired"||p.s==="none"){clearInterval(timer);st.textContent="انتهت صلاحية الطلب، أغلق وحاول من جديد.";}
        else if(p.s==="asked"){st.textContent="بانتظار ضغطة التأكيد في تلغرام...";}
      }).catch(function(){});
    },2000);
    addClose();
  }).catch(function(){info.textContent="تعذّر الاتصال بالسيرفر.";addClose();});
}
</script>'''


@app.route("/auth/tgbot/start")
def tgl_start():
    c = _sl_cfg()
    if not (c["base"] and c["tg_token"] and c["tg_bot"]):
        return jsonify({"ok": False, "msg": "الدخول عبر تلغرام غير مفعّل."})
    if _TGL_POLL.get("err") == "same_token":  # TGL-POLL
        return jsonify({"ok": False, "msg": "إعداد بوت الدخول ناقص: يلزم بوت مخصص للدخول بتوكن مختلف عن بوت المتجر."})
    _tgl_ensure()
    now = int(time.time())
    con = db()
    con.execute("DELETE FROM tg_login_tokens WHERE created_at < ?", (now - 3600,))
    if con.execute("SELECT COUNT(*) FROM tg_login_tokens WHERE created_at > ?", (now - 60,)).fetchone()[0] > 120:
        return jsonify({"ok": False, "msg": "ضغط عالي، حاول بعد دقيقة."})
    ref = (request.args.get("ref") or "").strip()[:64]
    if ref:
        session["oauth_ref"] = ref
    tok = secrets.token_urlsafe(16)
    code = "%04d" % secrets.randbelow(10000)
    con.execute("INSERT INTO tg_login_tokens(token, code, created_at) VALUES(?,?,?)", (tok, code, now))
    con.commit()
    session["tgl_token"] = tok
    _tgl_ensure_webhook()
    return jsonify({"ok": True, "url": "https://t.me/%s?start=login_%s" % (c["tg_bot"], tok), "code": code})


@app.route("/auth/tgbot/poll")
def tgl_poll():
    tok = session.get("tgl_token") or ""
    if not tok:
        return jsonify({"s": "none"})
    _tgl_ensure()
    row = db().execute("SELECT status, tg_id, tg_name, created_at, used FROM tg_login_tokens WHERE token=?", (tok,)).fetchone()
    if not row or int(time.time()) - int(row["created_at"]) > 600:
        return jsonify({"s": "expired"})
    st = row["status"]
    if st == "denied":
        return jsonify({"s": "denied"})
    if st == "done" and not row["used"]:
        cur = db().execute("UPDATE tg_login_tokens SET used=1 WHERE token=? AND used=0 AND status='done'", (tok,))
        db().commit()
        if cur.rowcount == 1:
            resp = _sl_login_or_create("telegram", row["tg_id"], row["tg_name"] or "tg", "")
            return jsonify({"s": "ok", "to": resp.location or "/"})
    return jsonify({"s": "asked" if st == "asked" else "pending"})


def _tgl_handle(u):
    _tgl_ensure()
    site = get_setting("SITE_NAME", "MATARI STORE")
    now = int(time.time())
    msg = u.get("message")
    if msg:
        chat = msg.get("chat") or {}
        frm = msg.get("from") or {}
        if chat.get("type") != "private":
            return
        cid = chat.get("id")
        m = re.fullmatch(r"/start\s+login_([A-Za-z0-9_-]{16,40})", (msg.get("text") or "").strip())
        if not m:
            _tgl_api("sendMessage", {"chat_id": cid, "text": "أهلاً 👋\nللدخول إلى %s افتح الموقع واضغط زر Telegram." % site})
            return
        tok = m.group(1)
        row = db().execute("SELECT code, status, created_at FROM tg_login_tokens WHERE token=?", (tok,)).fetchone()
        if not row or now - int(row["created_at"]) > 600 or row["status"] != "pending":
            _tgl_api("sendMessage", {"chat_id": cid, "text": "انتهت صلاحية طلب الدخول. ارجع للموقع وابدأ من جديد."})
            return
        name = str(frm.get("username") or frm.get("first_name") or "tg")
        db().execute("UPDATE tg_login_tokens SET status='asked', tg_id=?, tg_name=? WHERE token=? AND status='pending'",
                     (str(frm.get("id")), name, tok))
        db().commit()
        _tgl_api("sendMessage", {
            "chat_id": cid,
            "text": "طلب دخول إلى %s\n\nرمز التأكيد: %s\n\nإذا كان هذا الرمز ظاهراً أمامك الآن في صفحة الموقع، اضغط ✅ تأكيد.\nوإذا لم تطلب الدخول بنفسك، اضغط ❌ رفض." % (site, row["code"]),
            "reply_markup": {"inline_keyboard": [[{"text": "✅ تأكيد", "callback_data": "tgl_ok:" + tok},
                                                   {"text": "❌ رفض", "callback_data": "tgl_no:" + tok}]]}})
        return
    cb = u.get("callback_query")
    if cb:
        frm = cb.get("from") or {}
        m = re.fullmatch(r"tgl_(ok|no):([A-Za-z0-9_-]{16,40})", cb.get("data") or "")
        if not m:
            return
        tok = m.group(2)
        row = db().execute("SELECT status, tg_id, created_at FROM tg_login_tokens WHERE token=?", (tok,)).fetchone()
        if (not row or row["status"] != "asked" or str(frm.get("id")) != row["tg_id"]
                or now - int(row["created_at"]) > 600):
            _tgl_api("answerCallbackQuery", {"callback_query_id": cb.get("id"), "text": "الطلب غير صالح أو منتهي."})
            return
        new_status = "done" if m.group(1) == "ok" else "denied"
        db().execute("UPDATE tg_login_tokens SET status=? WHERE token=? AND status='asked'", (new_status, tok))
        db().commit()
        _tgl_api("answerCallbackQuery", {"callback_query_id": cb.get("id")})
        mm = cb.get("message") or {}
        if mm.get("message_id") and (mm.get("chat") or {}).get("id"):
            _tgl_api("editMessageText", {"chat_id": mm["chat"]["id"], "message_id": mm["message_id"],
                                         "text": "✅ تم تأكيد الدخول. ارجع للموقع." if new_status == "done" else "❌ تم رفض الطلب."})


@app.route("/tg/login-webhook/<sec>", methods=["POST"])
def tgl_webhook(sec):
    c = _sl_cfg()
    if not c["tg_token"]:
        return "no", 404
    p, h = _tgl_secrets()
    if not (_hmac.compare_digest(sec, p) and _hmac.compare_digest(request.headers.get("X-Telegram-Bot-Api-Secret-Token", ""), h)):
        return "forbidden", 403
    try:
        _tgl_handle(request.get_json(silent=True) or {})
    except Exception:
        log.exception("[TGL] handle")
    return "ok"


@app.route("/admin/tg-webhook")
@admin_required
def admin_tg_webhook():
    ok = _tgl_ensure_webhook(force=True)
    info = _tgl_api("getWebhookInfo", {}).get("result") or {}
    rows = [("تسجيل الويبهوك", "✅ تم" if ok else "❌ فشل (تأكد من التوكن وSITE_URL)"),
            ("الويبهوك مسجّل عند تلغرام", "✅ نعم" if info.get("url") else "❌ لا"),
            ("تحديثات معلّقة", str(info.get("pending_update_count", "?"))),
            ("آخر خطأ من تلغرام", str(info.get("last_error_message") or "لا يوجد")),
            ("وضع الاستقبال (TGL-POLL)", "getUpdates (بدون ويبهوك)" if _tgl_poll_mode() else "ويبهوك"),
            ("حالة الاستقبال", ("✅ يعمل" if not _TGL_POLL.get("err") else "❌ " + ("نفس توكن بوت المتجر، استخدم بوتاً مخصصاً" if _TGL_POLL["err"] == "same_token" else _TGL_POLL["err"])) if _tgl_poll_mode() else "—")]
    body = "".join('<div style="background:#121a2b;border:1px solid #223;border-radius:12px;padding:12px 14px;margin:10px 0"><b>%s</b><div style="color:#9fb0d0;font-size:13px;margin-top:6px;word-break:break-all">%s</div></div>' % (esc(a), esc(b)) for a, b in rows)
    html = ('<!doctype html><html dir="rtl" lang="ar"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>ويبهوك الدخول</title></head><body style="margin:0;padding:16px;background:#0b0f1a;color:#e8eefc;font-family:system-ui,sans-serif">'
            '<h2>ويبهوك دخول تلغرام</h2>' + body + '<p><a style="color:#6cb6ff" href="/admin/settings">الرجوع للإعدادات</a></p></body></html>')
    return Response(html, mimetype="text/html")
# ===== END TGL-BOT-LOGIN =====


# ===== END SOCIAL-LOGIN =====


def bootstrap_database():
    """تهيئة آمنة وقابلة للتكرار: تنشئ المجلدات والجداول والأعمدة الناقصة."""
    for d in ("static/icons", "static/avatars"):
        os.makedirs(os.path.join(BASE_DIR, d), exist_ok=True)
    os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)

    # init_db آمنة للتكرار (CREATE IF NOT EXISTS + INSERT OR IGNORE)
    # ملاحظة: لم نعد نفحص وجود الملف قبلها، لأن الاتصال بـ sqlite ينشئ ملفاً فارغاً
    try:
        init_db()
        log.info("قاعدة البيانات جاهزة: %s", DB_PATH)
    except Exception:
        log.exception("فشل init_db")
    
    # تأكد من الأعمدة المطلوبة (حتى لو auto_fix_db فشلت)
    try:
        ensure_schema()
    except Exception:
        log.exception("فشل ensure_schema")

    # الإصلاح الذاتي الشامل (يضيف الجداول/الأعمدة الناقصة ويعيد بناء ما اختلف)
    try:
        self_heal_schema()
    except Exception:
        log.exception("فشل self_heal_schema")

    try:
        with app.app_context():
            _stamps_bootstrap()
    except Exception:
        log.exception("فشل تهيئة الختوم")


    for name, fn in (("auto_fix_db", auto_fix_db),
                     ("seed_buy_prices", seed_buy_prices),
                     ("run_migrations", run_migrations)):
        try:
            fn()
        except Exception:
            log.exception("فشل %s", name)


try:
    bootstrap_database()
except Exception:
    log.exception("فشل تهيئة التطبيق")

# الدفع التلقائي للبائعين: يشتغل مرة واحدة فقط (استخدم worker واحد في Procfile)
if os.environ.get("MATARI_AUTOPAY", "1") == "1":
    try:
        start_auto_pay_worker()
    except Exception:
        log.exception("فشل تشغيل worker الدفع التلقائي")

    # تشغيل خلفية النسخ الاحتياطي اليومي
    import threading
    threading.Thread(target=daily_backup_worker, daemon=True).start()

# ── بوت تيليجرام داخل نفس العملية: نفس قاعدة البيانات = مزامنة كاملة مع الموقع ──
# يعمل فقط إذا ضبطت BOT_TOKEN في متغيرات البيئة (ولإيقافه ضع MATARI_BOT=0)
if os.environ.get("BOT_TOKEN", "").strip() and os.environ.get("MATARI_BOT", "1") == "1":
    try:
        import bot as _matari_bot
        _matari_bot.DB_PATH = DB_PATH          # نفس مسار القاعدة بالضبط
        _matari_bot.start_in_background()
        log.info("تم تشغيل بوت تيليجرام داخل الموقع (قاعدة بيانات مشتركة)")
    except Exception:
        log.exception("فشل تشغيل بوت تيليجرام")

# ── استوديو التصميم (ملحق مستقل: لحذفه احذف هذه الكتلة فقط) ──
# ── استوديو التصميم (مدمج داخل web.py) DESIGNER-EMBEDDED ──
try:
    import types as _dz_types
    _DZ_SRC = __import__('base64').b64decode(
    'IyAtKi0gY29kaW5nOiB1dGYtOCAtKi0KIyA9PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09'
    'PT09PT09PT09PT0KIyBNQVRBUkkgU1RPUkUgLSBkZXNpZ25lcl9leHQucHkgICjYp9iz2KrZiNiv2YrZiCDYp9mE2KrYtdmF2YrZ'
    'hSkKIyDZhdmE2K3ZgiDZhdiz2KrZgtmEOiDZhNinINmK2LnYr9mR2YQg2KzYr9in2YjZhCDYp9mE2YLYp9i52K/YqS4g2YrYrdmB'
    '2Lgg2YHZiiDYrNiv2YjZhCBzZXR0aW5ncyDZgdmC2LcuCiMg2KfZhNiq2LHYp9is2Lk6INin2K3YsNmBINiz2LfYsSDYp9mE2KfY'
    's9iq2K/Yudin2KEg2YXZhiB3ZWIucHkg2KPZiCDYp9it2LDZgSDZh9iw2Kcg2KfZhNmF2YTZgS4KIyA9PT09PT09PT09PT09PT09'
    'PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT0KaW1wb3J0IGpzb24sIHJlLCB0aW1lCgpDRkdfS0VZ'
    'ID0gIlVJX0RFU0lHTkVSIgpQUkVWX0tFWSA9ICJVSV9ERVNJR05FUl9QUkVWIgpfSEVYID0gcmUuY29tcGlsZShyIl4jWzAtOWEt'
    'ZkEtRl17Nn0kIikKX1JBRElVUyA9IHJlLmNvbXBpbGUociJeXGR7MSwyfXB4JCIpCkZPTlRTID0gewogICAgIkNhaXJvIjogIidD'
    'YWlybycsJ0ludGVyJywtYXBwbGUtc3lzdGVtLHNhbnMtc2VyaWYiLAogICAgIlRhamF3YWwiOiAiJ1RhamF3YWwnLCdDYWlybycs'
    'LWFwcGxlLXN5c3RlbSxzYW5zLXNlcmlmIiwKICAgICJTeXN0ZW0iOiAiLWFwcGxlLXN5c3RlbSwnU2Vnb2UgVUknLFJvYm90byxz'
    'YW5zLXNlcmlmIiwKfQojINmF2KrYutmK2LHYp9iqINiq2Y/Yt9io2ZHZgiDYudmE2Ykg2KfZhNir2YrZhSDYp9mE2K/Yp9mD2YYg'
    '2YHZgti3ICjYp9mE2YHYp9iq2K0g2YrYqNmC2Ykg2YPZhdinINmH2YgpCkRBUktfS0VZUyA9IFsiYmciLCAiYmcyIiwgImNhcmQi'
    'LCAiY2FyZDIiLCAiYm9yZGVyIiwgInRleHQiLCAibXV0ZWQiXQojINmF2KrYutmK2LHYp9iqINiq2Y/Yt9io2ZHZgiDYudmE2Ykg'
    '2KfZhNir2YrZhdmK2YYKQUxMX0tFWVMgPSBbInByaW1hcnkiLCAicHJpbWFyeTIiLCAiZzEiLCAiZzIiLCAiZzMiLCAic3VjY2Vz'
    'cyIsICJkYW5nZXIiLCAid2FybiJdCkRFRkFVTFRTID0gewogICAgImJnIjogIiMwZjBmMWEiLCAiYmcyIjogIiMxNTE1MmEiLCAi'
    'Y2FyZCI6ICIjMWExYTMwIiwgImNhcmQyIjogIiMyMzIzNDAiLAogICAgImJvcmRlciI6ICIjMmQyZDRhIiwgInRleHQiOiAiI2U4'
    'ZThmNSIsICJtdXRlZCI6ICIjODg4OGFhIiwKICAgICJwcmltYXJ5IjogIiM2MzY2ZjEiLCAicHJpbWFyeTIiOiAiIzgxOGNmOCIs'
    'CiAgICAiZzEiOiAiIzYzNjZmMSIsICJnMiI6ICIjOGI1Y2Y2IiwgImczIjogIiMwNmI2ZDQiLAogICAgInN1Y2Nlc3MiOiAiIzEw'
    'Yjk4MSIsICJkYW5nZXIiOiAiI2VmNDQ0NCIsICJ3YXJuIjogIiNmNTllMGIiLAogICAgInJhZGl1cyI6ICIxNnB4IiwgImZvbnQi'
    'OiAiQ2Fpcm8iLCAiZXh0cmFfY3NzIjogIiIsCn0KCmRlZiBfcHIobmFtZSwgcCwgcDIsIGcxLCBnMiwgZzMsIGJnLCBiZzIsIGNh'
    'cmQsIGNhcmQyLCBib3JkZXIsIHRleHQsIG11dGVkKToKICAgIHJldHVybiB7Im5hbWUiOiBuYW1lLCAicHJpbWFyeSI6IHAsICJw'
    'cmltYXJ5MiI6IHAyLCAiZzEiOiBnMSwgImcyIjogZzIsICJnMyI6IGczLAogICAgICAgICAgICAiYmciOiBiZywgImJnMiI6IGJn'
    'MiwgImNhcmQiOiBjYXJkLCAiY2FyZDIiOiBjYXJkMiwgImJvcmRlciI6IGJvcmRlciwgInRleHQiOiB0ZXh0LCAibXV0ZWQiOiBt'
    'dXRlZH0KCiMg2KvZitmF2KfYqiDYrNin2YfYstipOiDZg9mEINir2YrZhSDZiti62YrZkdixINin2YTYo9iz2KfYs9mKINmI2KfZ'
    'hNiq2K/YsdisINmI2KfZhNiu2YTZgdmK2KfYqiDZiNin2YTYqNi32KfZgtin2Kog2YjYp9mE2K3Yr9mI2K8g2YjYp9mE2YbYtSDZ'
    'hdi52KfZiyAo2YXYqti32KfYqNmC2KkpClBSRVNFVFMgPSB7CiAgICAidmlvbGV0IjogX3ByKCLYqNmG2YHYs9is2YogKNin2YTY'
    'o9iz2KfYs9mKKSIsICIjNjM2NmYxIiwgIiM4MThjZjgiLCAiIzYzNjZmMSIsICIjOGI1Y2Y2IiwgIiMwNmI2ZDQiLCAiIzBmMGYx'
    'YSIsICIjMTUxNTJhIiwgIiMxYTFhMzAiLCAiIzIzMjM0MCIsICIjMmQyZDRhIiwgIiNlOGU4ZjUiLCAiIzg4ODhhYSIpLAogICAg'
    'Im9jZWFuIjogX3ByKCLYo9iy2LHZgiDZhdit2YrYt9mKIiwgIiMzYjgyZjYiLCAiIzYwYTVmYSIsICIjM2I4MmY2IiwgIiM2MzY2'
    'ZjEiLCAiIzA2YjZkNCIsICIjMGExMDIwIiwgIiMwZjE4MzAiLCAiIzEzMWQzOCIsICIjMWEyNzQ3IiwgIiMyNjM2NWUiLCAiI2U2'
    'ZWRmOCIsICIjODA5M2I1IiksCiAgICAiZW1lcmFsZCI6IF9wcigi2KPYrti22LEg2LLZhdix2K/ZiiIsICIjMTBiOTgxIiwgIiMz'
    'NGQzOTkiLCAiIzEwYjk4MSIsICIjMTRiOGE2IiwgIiMwNmI2ZDQiLCAiIzA5MTMwZiIsICIjMGUxYzE2IiwgIiMxMjI0MWMiLCAi'
    'IzFhMzAyNyIsICIjMjQ0NzNhIiwgIiNlNmY1ZWUiLCAiIzdmYTM5MyIpLAogICAgImZpcmUiOiBfcHIoItij2K3ZhdixINmG2KfY'
    'sdmKIiwgIiNlZjQ0NDQiLCAiI2Y4NzE3MSIsICIjZWY0NDQ0IiwgIiNmOTczMTYiLCAiI2Y1OWUwYiIsICIjMTcwYjBiIiwgIiMy'
    'MTEwMTAiLCAiIzJhMTQxNCIsICIjMzYxYjFiIiwgIiM0ZDI2MjYiLCAiI2Y4ZTllOSIsICIjYjU4YThhIiksCiAgICAicm9zZSI6'
    'IF9wcigi2YjYsdiv2YoiLCAiI2VjNDg5OSIsICIjZjQ3MmI2IiwgIiNlYzQ4OTkiLCAiI2Q5NDZlZiIsICIjOGI1Y2Y2IiwgIiMx'
    'NjBhMTQiLCAiIzIwMGYxZCIsICIjMmExNDI1IiwgIiMzNzFiMzEiLCAiIzRmMjY0NSIsICIjZjllOGY0IiwgIiNiOThhYWMiKSwK'
    'ICAgICJnb2xkIjogX3ByKCLYsNmH2KjZiiIsICIjZjU5ZTBiIiwgIiNmYmJmMjQiLCAiI2Y1OWUwYiIsICIjZjk3MzE2IiwgIiNl'
    'ZjQ0NDQiLCAiIzE0MTAwYSIsICIjMWUxNzEwIiwgIiMyNzFlMTQiLCAiIzMzMjcxYSIsICIjNGEzYTI0IiwgIiNmOGYwZTQiLCAi'
    'I2I1YTI4MyIpLAogICAgImN5YW4iOiBfcHIoItiz2YXYp9mI2YoiLCAiIzA2YjZkNCIsICIjMjJkM2VlIiwgIiMwNmI2ZDQiLCAi'
    'IzNiODJmNiIsICIjNjM2NmYxIiwgIiMwODE0MWEiLCAiIzBkMWUyNyIsICIjMTEyODMyIiwgIiMxNzM1M2YiLCAiIzIxNDU1MiIs'
    'ICIjZTRmNWY4IiwgIiM3ZmE1YjAiKSwKICAgICJyb3lhbCI6IF9wcigi2LDZh9io2Yog2YXZhNmD2YoiLCAiI2Q0YWYzNyIsICIj'
    'ZjBkMDYwIiwgIiNhNjdjMDAiLCAiI2M5YTIyNyIsICIjZTZjMzVjIiwgIiMwYjA5MDUiLCAiIzE0MTAwYSIsICIjMWExNTBjIiwg'
    'IiMyNDFkMTAiLCAiIzNkMzIxOCIsICIjZjdmMGRjIiwgIiNhODlhNzQiKSwKICAgICJzaWx2ZXIiOiBfcHIoItmB2LbZiiIsICIj'
    'OTRhM2I4IiwgIiNjYmQ1ZTEiLCAiIzQ3NTU2OSIsICIjNjQ3NDhiIiwgIiM5NGEzYjgiLCAiIzBiMGQxMCIsICIjMTIxNTFhIiwg'
    'IiMxODFjMjIiLCAiIzIwMjUyZCIsICIjMzIzOTQ0IiwgIiNmMWY1ZjkiLCAiIzhiOTVhNSIpLAogICAgImJ1cmd1bmR5IjogX3By'
    'KCLYudmG2KfYqNmKIiwgIiNiZTEyM2MiLCAiI2ZiNzE4NSIsICIjOWYxMjM5IiwgIiNiZTEyM2MiLCAiI2UxMWQ0OCIsICIjMTIw'
    'NjBhIiwgIiMxYzBhMTAiLCAiIzI2MGUxNiIsICIjMzIxMjFkIiwgIiM0YTFjMmIiLCAiI2ZiZTllZSIsICIjYjA4Nzk0IiksCiAg'
    'ICAiYmxhY2tyZWQiOiBfcHIoItij2LPZiNivINmI2KPYrdmF2LEiLCAiI2UxMWQyZSIsICIjZmY0ZDVlIiwgIiNlMTFkMmUiLCAi'
    'I2ZmM2IzMCIsICIjZmY3YTAwIiwgIiMwNzA3MDciLCAiIzEwMTAxMCIsICIjMTYxNjE2IiwgIiMxZjFmMWYiLCAiIzJlMmUyZSIs'
    'ICIjZjVmNWY1IiwgIiM4YThhOGEiKSwKICAgICJzdW5zZXQiOiBfcHIoIti62LHZiNioINio2LHYqtmC2KfZhNmKIiwgIiNmOTcz'
    'MTYiLCAiI2ZiOTIzYyIsICIjZjk3MzE2IiwgIiNlZjQ0NDQiLCAiI2VjNDg5OSIsICIjMTUwYzA3IiwgIiMxZjEzMGIiLCAiIzI4'
    'MTkxMCIsICIjMzQyMTE2IiwgIiM0ZDMyMWYiLCAiI2Y5ZWRlMyIsICIjYjU5NjdjIiksCn0KCgpkZWYgY2xlYW5fY2ZnKHJhdyk6'
    'CiAgICAiIiLZitiq2K3ZgtmCINmF2YYg2YPZhCDZgtmK2YXYqdibINij2Yog2YLZitmF2Kkg2LrZitixINi12KfZhNit2Kkg2KrZ'
    'j9mH2YXZhCAo2YTYpyDYqtiv2K7ZhCBDU1Mg2KPYqNiv2KfZiykuIiIiCiAgICBvdXQgPSB7fQogICAgaWYgbm90IGlzaW5zdGFu'
    'Y2UocmF3LCBkaWN0KToKICAgICAgICByZXR1cm4gb3V0CiAgICBmb3IgayBpbiBEQVJLX0tFWVMgKyBBTExfS0VZUzoKICAgICAg'
    'ICB2ID0gcmF3LmdldChrKQogICAgICAgIGlmIGlzaW5zdGFuY2Uodiwgc3RyKSBhbmQgX0hFWC5tYXRjaCh2LnN0cmlwKCkpOgog'
    'ICAgICAgICAgICBvdXRba10gPSB2LnN0cmlwKCkubG93ZXIoKQogICAgciA9IHJhdy5nZXQoInJhZGl1cyIpCiAgICBpZiBpc2lu'
    'c3RhbmNlKHIsIHN0cikgYW5kIF9SQURJVVMubWF0Y2goci5zdHJpcCgpKToKICAgICAgICBvdXRbInJhZGl1cyJdID0gci5zdHJp'
    'cCgpCiAgICBmID0gcmF3LmdldCgiZm9udCIpCiAgICBpZiBmIGluIEZPTlRTOgogICAgICAgIG91dFsiZm9udCJdID0gZgogICAg'
    'Y3NzID0gcmF3LmdldCgiZXh0cmFfY3NzIikKICAgIGlmIGlzaW5zdGFuY2UoY3NzLCBzdHIpOgogICAgICAgIGNzcyA9IGNzcy5y'
    'ZXBsYWNlKCI8IiwgIiIpLnJlcGxhY2UoIj4iLCAiIilbOjYwMDBdCiAgICAgICAgY3NzID0gcmUuc3ViKHIiQGltcG9ydFteO10q'
    'Oz8iLCAiIiwgY3NzLCBmbGFncz1yZS5JKQogICAgICAgIGNzcyA9IHJlLnN1YihyImV4cHJlc3Npb25ccypcKHxqYXZhc2NyaXB0'
    'OiIsICIiLCBjc3MsIGZsYWdzPXJlLkkpCiAgICAgICAgaWYgY3NzLnN0cmlwKCk6CiAgICAgICAgICAgIG91dFsiZXh0cmFfY3Nz'
    'Il0gPSBjc3MKICAgIHJldHVybiBvdXQKCgpkZWYgYnVpbGRfY3NzKGNmZyk6CiAgICBjZmcgPSBjbGVhbl9jZmcoY2ZnKQogICAg'
    'aWYgbm90IGNmZzoKICAgICAgICByZXR1cm4gIiIKICAgIGFsbHYsIGRhcmsgPSBbXSwgW10KICAgIGZvciBrIGluIEFMTF9LRVlT'
    'OgogICAgICAgIGlmIGsgaW4gKCJnMSIsICJnMiIsICJnMyIpOgogICAgICAgICAgICBjb250aW51ZQogICAgICAgIGlmIGsgaW4g'
    'Y2ZnOgogICAgICAgICAgICBhbGx2LmFwcGVuZCgiLS0lczolcyIgJSAoaywgY2ZnW2tdKSkKICAgIGlmIGFueShrIGluIGNmZyBm'
    'b3IgayBpbiAoImcxIiwgImcyIiwgImczIikpOgogICAgICAgIGcgPSBbY2ZnLmdldChrLCBERUZBVUxUU1trXSkgZm9yIGsgaW4g'
    'KCJnMSIsICJnMiIsICJnMyIpXQogICAgICAgIGFsbHYuYXBwZW5kKCItLWdyYWRpZW50OmxpbmVhci1ncmFkaWVudCgxMzVkZWcs'
    'JXMsJXMsJXMpIiAlIHR1cGxlKGcpKQogICAgaWYgInJhZGl1cyIgaW4gY2ZnOgogICAgICAgIGFsbHYuYXBwZW5kKCItLXJhZGl1'
    'czolcyIgJSBjZmdbInJhZGl1cyJdKQogICAgaWYgImZvbnQiIGluIGNmZzoKICAgICAgICBhbGx2LmFwcGVuZCgiLS1mb250OiVz'
    'IiAlIEZPTlRTW2NmZ1siZm9udCJdXSkKICAgIGZvciBrIGluIERBUktfS0VZUzoKICAgICAgICBpZiBrIGluIGNmZzoKICAgICAg'
    'ICAgICAgZGFyay5hcHBlbmQoIi0tJXM6JXMiICUgKGssIGNmZ1trXSkpCiAgICBjc3MgPSAiIgogICAgaWYgYWxsdjoKICAgICAg'
    'ICBjc3MgKz0gIjpyb290eyVzfSIgJSAiOyIuam9pbihhbGx2KQogICAgaWYgZGFyazoKICAgICAgICBjc3MgKz0gJzpyb290Om5v'
    'dChbZGF0YS10aGVtZT0ibGlnaHQiXSl7JXN9JyAlICI7Ii5qb2luKGRhcmspCiAgICBpZiAiZXh0cmFfY3NzIiBpbiBjZmc6CiAg'
    'ICAgICAgY3NzICs9IGNmZ1siZXh0cmFfY3NzIl0KICAgIHJldHVybiBjc3MKCgojIE5BVi1TVFlMRVMgLyBUT1AtU1RZTEVTOiDY'
    'o9i02LHYt9ipINiz2YHZhNmK2Kkg2YjYudmE2YjZitipINis2KfZh9iy2KkgKENTUyDYr9in2K7ZhCDYp9mE2LXZhtiv2YjZgiDY'
    'p9mE2YXYrti12LUg2KjZitmGINi52YTYp9mF2KrZitmGKQpOQVZfU1RZTEVTID0gWygnbnZfcGlsbCcsICfZg9io2LPZiNmE2Kkn'
    'LCAnLmJvdHRvbS1uYXYgYXtwb3NpdGlvbjpyZWxhdGl2ZTt6LWluZGV4OjE7bWluLXdpZHRoOjA7Zm9udC13ZWlnaHQ6NzAwO2Zv'
    'bnQtc2l6ZTptaW4oMTAuNXB4LDIuN3Z3KTtiYWNrZ3JvdW5kOnRyYW5zcGFyZW50Oy13ZWJraXQtdGFwLWhpZ2hsaWdodC1jb2xv'
    'cjp0cmFuc3BhcmVudH0uYm90dG9tLW5hdiBhIHNwYW57ZGlzcGxheTpibG9jayAhaW1wb3J0YW50O3Zpc2liaWxpdHk6dmlzaWJs'
    'ZSAhaW1wb3J0YW50O29wYWNpdHk6MSAhaW1wb3J0YW50O3doaXRlLXNwYWNlOm5vd3JhcDtsaW5lLWhlaWdodDoxLjJ9LmJvdHRv'
    'bS1uYXYgYSBzdmd7ZGlzcGxheTpibG9jayAhaW1wb3J0YW50O3Zpc2liaWxpdHk6dmlzaWJsZSAhaW1wb3J0YW50O29wYWNpdHk6'
    'MSAhaW1wb3J0YW50fS5ib3R0b20tbmF2IGEuYWN0aXZlIHN2Z3thbmltYXRpb246bm9uZSAhaW1wb3J0YW50fS5ib3R0b20tbmF2'
    'e2xlZnQ6MTJweDtyaWdodDoxMnB4O2JvdHRvbTpjYWxjKDEwcHggKyBlbnYoc2FmZS1hcmVhLWluc2V0LWJvdHRvbSkpO2hlaWdo'
    'dDo2NnB4O3BhZGRpbmc6MCA2cHg7Z2FwOjRweDtib3JkZXI6MXB4IHNvbGlkIHZhcigtLWJvcmRlcik7Ym9yZGVyLXJhZGl1czoy'
    'NnB4O2JhY2tncm91bmQ6dmFyKC0tY2FyZCk7Ym94LXNoYWRvdzowIDEwcHggMjhweCByZ2JhKDAsMCwwLC4zNSk7b3ZlcmZsb3c6'
    'aGlkZGVufS5ib3R0b20tbmF2IGF7aGVpZ2h0OjUycHg7Ym9yZGVyLXJhZGl1czoyMHB4ICFpbXBvcnRhbnQ7Y29sb3I6dmFyKC0t'
    'bXV0ZWQpfS5ib3R0b20tbmF2IGEuYWN0aXZle2JhY2tncm91bmQ6dmFyKC0tZ3JhZGllbnQsdmFyKC0tcHJpbWFyeSkpICFpbXBv'
    'cnRhbnQ7Y29sb3I6I2ZmZjtib3gtc2hhZG93OjAgNnB4IDE2cHggcmdiYSg5OSwxMDIsMjQxLC40KX0uYm90dG9tLW5hdiBhLmFj'
    'dGl2ZSBzdmd7dHJhbnNmb3JtOm5vbmUgIWltcG9ydGFudDtmaWx0ZXI6bm9uZX1ib2R5e3BhZGRpbmctYm90dG9tOjEwNHB4fScp'
    'LCAoJ252X3RvcGxpbmUnLCAn2K7YtyDYudmE2YjZiicsICcuYm90dG9tLW5hdiBhe3Bvc2l0aW9uOnJlbGF0aXZlO3otaW5kZXg6'
    'MTttaW4td2lkdGg6MDtmb250LXdlaWdodDo3MDA7Zm9udC1zaXplOm1pbigxMC41cHgsMi43dncpO2JhY2tncm91bmQ6dHJhbnNw'
    'YXJlbnQ7LXdlYmtpdC10YXAtaGlnaGxpZ2h0LWNvbG9yOnRyYW5zcGFyZW50fS5ib3R0b20tbmF2IGEgc3BhbntkaXNwbGF5OmJs'
    'b2NrICFpbXBvcnRhbnQ7dmlzaWJpbGl0eTp2aXNpYmxlICFpbXBvcnRhbnQ7b3BhY2l0eToxICFpbXBvcnRhbnQ7d2hpdGUtc3Bh'
    'Y2U6bm93cmFwO2xpbmUtaGVpZ2h0OjEuMn0uYm90dG9tLW5hdiBhIHN2Z3tkaXNwbGF5OmJsb2NrICFpbXBvcnRhbnQ7dmlzaWJp'
    'bGl0eTp2aXNpYmxlICFpbXBvcnRhbnQ7b3BhY2l0eToxICFpbXBvcnRhbnR9LmJvdHRvbS1uYXYgYS5hY3RpdmUgc3Zne2FuaW1h'
    'dGlvbjpub25lICFpbXBvcnRhbnR9LmJvdHRvbS1uYXZ7aGVpZ2h0OjY0cHg7YmFja2dyb3VuZDp2YXIoLS1jYXJkKTtib3JkZXIt'
    'dG9wOjFweCBzb2xpZCB2YXIoLS1ib3JkZXIpfS5ib3R0b20tbmF2IGF7Ym9yZGVyLXJhZGl1czowICFpbXBvcnRhbnQ7Y29sb3I6'
    'dmFyKC0tbXV0ZWQpfS5ib3R0b20tbmF2IGEuYWN0aXZle2NvbG9yOnZhcigtLXByaW1hcnkyKTtib3gtc2hhZG93Omluc2V0IDAg'
    'M3B4IDAgdmFyKC0tcHJpbWFyeTIpfS5ib3R0b20tbmF2IGEuYWN0aXZlOjpiZWZvcmV7Y29udGVudDoiIjtwb3NpdGlvbjphYnNv'
    'bHV0ZTtsZWZ0OjA7cmlnaHQ6MDt0b3A6MDtib3R0b206MDt6LWluZGV4Oi0xO3BvaW50ZXItZXZlbnRzOm5vbmU7YmFja2dyb3Vu'
    'ZDpsaW5lYXItZ3JhZGllbnQoMTgwZGVnLHZhcigtLXByaW1hcnkpLHRyYW5zcGFyZW50IDg1JSk7b3BhY2l0eTouMjJ9LmJvdHRv'
    'bS1uYXYgYS5hY3RpdmUgc3Zne3RyYW5zZm9ybTpub25lICFpbXBvcnRhbnQ7ZmlsdGVyOmRyb3Atc2hhZG93KDAgMCA2cHggdmFy'
    'KC0tcHJpbWFyeSkpfScpLCAoJ252X2xpZnQnLCAn2LfZgdmIJywgJy5ib3R0b20tbmF2IGF7cG9zaXRpb246cmVsYXRpdmU7ei1p'
    'bmRleDoxO21pbi13aWR0aDowO2ZvbnQtd2VpZ2h0OjcwMDtmb250LXNpemU6bWluKDEwLjVweCwyLjd2dyk7YmFja2dyb3VuZDp0'
    'cmFuc3BhcmVudDstd2Via2l0LXRhcC1oaWdobGlnaHQtY29sb3I6dHJhbnNwYXJlbnR9LmJvdHRvbS1uYXYgYSBzcGFue2Rpc3Bs'
    'YXk6YmxvY2sgIWltcG9ydGFudDt2aXNpYmlsaXR5OnZpc2libGUgIWltcG9ydGFudDtvcGFjaXR5OjEgIWltcG9ydGFudDt3aGl0'
    'ZS1zcGFjZTpub3dyYXA7bGluZS1oZWlnaHQ6MS4yfS5ib3R0b20tbmF2IGEgc3Zne2Rpc3BsYXk6YmxvY2sgIWltcG9ydGFudDt2'
    'aXNpYmlsaXR5OnZpc2libGUgIWltcG9ydGFudDtvcGFjaXR5OjEgIWltcG9ydGFudH0uYm90dG9tLW5hdiBhLmFjdGl2ZSBzdmd7'
    'YW5pbWF0aW9uOm5vbmUgIWltcG9ydGFudH0uYm90dG9tLW5hdntsZWZ0OjEycHg7cmlnaHQ6MTJweDtib3R0b206Y2FsYygxMHB4'
    'ICsgZW52KHNhZmUtYXJlYS1pbnNldC1ib3R0b20pKTtoZWlnaHQ6NjRweDtwYWRkaW5nOjAgNHB4O2JvcmRlcjoxcHggc29saWQg'
    'dmFyKC0tYm9yZGVyKTtib3JkZXItcmFkaXVzOjI0cHg7YmFja2dyb3VuZDp2YXIoLS1jYXJkKTtib3gtc2hhZG93OjAgMTBweCAy'
    'NnB4IHJnYmEoMCwwLDAsLjM1KTtvdmVyZmxvdzp2aXNpYmxlfS5ib3R0b20tbmF2IGF7Ym9yZGVyLXJhZGl1czoxOHB4ICFpbXBv'
    'cnRhbnQ7Y29sb3I6dmFyKC0tbXV0ZWQpfS5ib3R0b20tbmF2IGEuYWN0aXZle2NvbG9yOnZhcigtLXByaW1hcnkyKX0uYm90dG9t'
    'LW5hdiBhLmFjdGl2ZSBzdmd7Ym94LXNpemluZzpjb250ZW50LWJveDt3aWR0aDoyMnB4O2hlaWdodDoyMnB4O3BhZGRpbmc6OXB4'
    'O2JvcmRlci1yYWRpdXM6NTAlO2NvbG9yOiNmZmY7YmFja2dyb3VuZDp2YXIoLS1ncmFkaWVudCx2YXIoLS1wcmltYXJ5KSk7Ym9y'
    'ZGVyOjVweCBzb2xpZCB2YXIoLS1iZyk7Ym94LXNoYWRvdzowIDZweCAxNnB4IHJnYmEoOTksMTAyLDI0MSwuNSk7dHJhbnNmb3Jt'
    'OnRyYW5zbGF0ZVkoLTE2cHgpICFpbXBvcnRhbnQ7ZmlsdGVyOm5vbmV9LmJvdHRvbS1uYXYgYS5hY3RpdmUgc3Bhbntmb250LXdl'
    'aWdodDo5MDB9Ym9keXtwYWRkaW5nLWJvdHRvbToxMDhweH0nKSwgKCdudl9nbGFzcycsICfYstis2KfYrCcsICIuYm90dG9tLW5h'
    'diBhe3Bvc2l0aW9uOnJlbGF0aXZlO3otaW5kZXg6MTttaW4td2lkdGg6MDtmb250LXdlaWdodDo3MDA7Zm9udC1zaXplOm1pbigx'
    'MC41cHgsMi43dncpO2JhY2tncm91bmQ6dHJhbnNwYXJlbnQ7LXdlYmtpdC10YXAtaGlnaGxpZ2h0LWNvbG9yOnRyYW5zcGFyZW50'
    'fS5ib3R0b20tbmF2IGEgc3BhbntkaXNwbGF5OmJsb2NrICFpbXBvcnRhbnQ7dmlzaWJpbGl0eTp2aXNpYmxlICFpbXBvcnRhbnQ7'
    'b3BhY2l0eToxICFpbXBvcnRhbnQ7d2hpdGUtc3BhY2U6bm93cmFwO2xpbmUtaGVpZ2h0OjEuMn0uYm90dG9tLW5hdiBhIHN2Z3tk'
    'aXNwbGF5OmJsb2NrICFpbXBvcnRhbnQ7dmlzaWJpbGl0eTp2aXNpYmxlICFpbXBvcnRhbnQ7b3BhY2l0eToxICFpbXBvcnRhbnR9'
    'LmJvdHRvbS1uYXYgYS5hY3RpdmUgc3Zne2FuaW1hdGlvbjpub25lICFpbXBvcnRhbnR9LmJvdHRvbS1uYXZ7bGVmdDoxMnB4O3Jp'
    'Z2h0OjEycHg7Ym90dG9tOmNhbGMoMTBweCArIGVudihzYWZlLWFyZWEtaW5zZXQtYm90dG9tKSk7aGVpZ2h0OjY2cHg7cGFkZGlu'
    'ZzowIDZweDtnYXA6NHB4O2JvcmRlcjoxcHggc29saWQgcmdiYSgyNTUsMjU1LDI1NSwuMjIpO2JvcmRlci1yYWRpdXM6MjZweDti'
    'YWNrZ3JvdW5kOnJnYmEoMjAsMjYsNDMsLjYyKSAhaW1wb3J0YW50Oy13ZWJraXQtYmFja2Ryb3AtZmlsdGVyOmJsdXIoMThweCkg'
    'c2F0dXJhdGUoMS42KTtiYWNrZHJvcC1maWx0ZXI6Ymx1cigxOHB4KSBzYXR1cmF0ZSgxLjYpO2JveC1zaGFkb3c6MCAxMnB4IDMw'
    'cHggcmdiYSgwLDAsMCwuMyk7b3ZlcmZsb3c6aGlkZGVufVtkYXRhLXRoZW1lPSdsaWdodCddIC5ib3R0b20tbmF2e2JhY2tncm91'
    'bmQ6cmdiYSgyNTUsMjU1LDI1NSwuNzIpICFpbXBvcnRhbnQ7Ym9yZGVyLWNvbG9yOnJnYmEoMCwwLDAsLjA4KX0uYm90dG9tLW5h'
    'diBhe2hlaWdodDo1MnB4O2JvcmRlci1yYWRpdXM6MjBweCAhaW1wb3J0YW50O2NvbG9yOiNjOWQxZWE7Ym9yZGVyOjFweCBzb2xp'
    'ZCB0cmFuc3BhcmVudH1bZGF0YS10aGVtZT0nbGlnaHQnXSAuYm90dG9tLW5hdiBhe2NvbG9yOiM0NzUwNmJ9LmJvdHRvbS1uYXYg'
    'YS5hY3RpdmV7Y29sb3I6I2ZmZjtiYWNrZ3JvdW5kOmxpbmVhci1ncmFkaWVudCgxODBkZWcscmdiYSgyNTUsMjU1LDI1NSwuMjgp'
    'LHJnYmEoMjU1LDI1NSwyNTUsLjA4KSkgIWltcG9ydGFudDtib3JkZXItY29sb3I6cmdiYSgyNTUsMjU1LDI1NSwuMyk7Ym94LXNo'
    'YWRvdzppbnNldCAwIDFweCAwIHJnYmEoMjU1LDI1NSwyNTUsLjQ1KX1bZGF0YS10aGVtZT0nbGlnaHQnXSAuYm90dG9tLW5hdiBh'
    'LmFjdGl2ZXtjb2xvcjojMGYxNzMwO2JhY2tncm91bmQ6cmdiYSg5OSwxMDIsMjQxLC4xNikgIWltcG9ydGFudDtib3JkZXItY29s'
    'b3I6cmdiYSg5OSwxMDIsMjQxLC4zNSl9LmJvdHRvbS1uYXYgYS5hY3RpdmUgc3Zne3RyYW5zZm9ybTpub25lICFpbXBvcnRhbnQ7'
    'ZmlsdGVyOm5vbmV9Ym9keXtwYWRkaW5nLWJvdHRvbToxMDRweH0iKSwgKCdudl9kb3QnLCAn2YbZgti32KknLCAnLmJvdHRvbS1u'
    'YXYgYXtwb3NpdGlvbjpyZWxhdGl2ZTt6LWluZGV4OjE7bWluLXdpZHRoOjA7Zm9udC13ZWlnaHQ6NzAwO2ZvbnQtc2l6ZTptaW4o'
    'MTAuNXB4LDIuN3Z3KTtiYWNrZ3JvdW5kOnRyYW5zcGFyZW50Oy13ZWJraXQtdGFwLWhpZ2hsaWdodC1jb2xvcjp0cmFuc3BhcmVu'
    'dH0uYm90dG9tLW5hdiBhIHNwYW57ZGlzcGxheTpibG9jayAhaW1wb3J0YW50O3Zpc2liaWxpdHk6dmlzaWJsZSAhaW1wb3J0YW50'
    'O29wYWNpdHk6MSAhaW1wb3J0YW50O3doaXRlLXNwYWNlOm5vd3JhcDtsaW5lLWhlaWdodDoxLjJ9LmJvdHRvbS1uYXYgYSBzdmd7'
    'ZGlzcGxheTpibG9jayAhaW1wb3J0YW50O3Zpc2liaWxpdHk6dmlzaWJsZSAhaW1wb3J0YW50O29wYWNpdHk6MSAhaW1wb3J0YW50'
    'fS5ib3R0b20tbmF2IGEuYWN0aXZlIHN2Z3thbmltYXRpb246bm9uZSAhaW1wb3J0YW50fS5ib3R0b20tbmF2e2hlaWdodDo2MnB4'
    'O2JhY2tncm91bmQ6dmFyKC0tY2FyZCk7Ym9yZGVyLXRvcDoxcHggc29saWQgdmFyKC0tYm9yZGVyKX0uYm90dG9tLW5hdiBhe2Jv'
    'cmRlci1yYWRpdXM6MCAhaW1wb3J0YW50O2NvbG9yOnZhcigtLW11dGVkKX0uYm90dG9tLW5hdiBhLmFjdGl2ZXtjb2xvcjp2YXIo'
    'LS1wcmltYXJ5Mil9LmJvdHRvbS1uYXYgYS5hY3RpdmU6OmFmdGVye2NvbnRlbnQ6IiI7cG9zaXRpb246YWJzb2x1dGU7Ym90dG9t'
    'OjVweDtsZWZ0OjUwJTt3aWR0aDo2cHg7aGVpZ2h0OjZweDttYXJnaW4tbGVmdDotM3B4O2JvcmRlci1yYWRpdXM6NTAlO2JhY2tn'
    'cm91bmQ6dmFyKC0tcHJpbWFyeTIpO2JveC1zaGFkb3c6MCAwIDhweCB2YXIoLS1wcmltYXJ5Mil9LmJvdHRvbS1uYXYgYS5hY3Rp'
    'dmUgc3Zne3RyYW5zZm9ybTpub25lICFpbXBvcnRhbnQ7ZmlsdGVyOmRyb3Atc2hhZG93KDAgMCA2cHggdmFyKC0tcHJpbWFyeSkp'
    'fScpLCAoJ252X2lzbGFuZCcsICfYrNiy2YrYsdipINiv2YrZhtin2YXZitmD2YrYqScsICIuYm90dG9tLW5hdiBhe3Bvc2l0aW9u'
    'OnJlbGF0aXZlO3otaW5kZXg6MTttaW4td2lkdGg6MDtmb250LXdlaWdodDo3MDA7Zm9udC1zaXplOm1pbigxMC41cHgsMi43dncp'
    'O2JhY2tncm91bmQ6dHJhbnNwYXJlbnQ7LXdlYmtpdC10YXAtaGlnaGxpZ2h0LWNvbG9yOnRyYW5zcGFyZW50fS5ib3R0b20tbmF2'
    'IGEgc3BhbntkaXNwbGF5OmJsb2NrICFpbXBvcnRhbnQ7dmlzaWJpbGl0eTp2aXNpYmxlICFpbXBvcnRhbnQ7b3BhY2l0eToxICFp'
    'bXBvcnRhbnQ7d2hpdGUtc3BhY2U6bm93cmFwO2xpbmUtaGVpZ2h0OjEuMn0uYm90dG9tLW5hdiBhIHN2Z3tkaXNwbGF5OmJsb2Nr'
    'ICFpbXBvcnRhbnQ7dmlzaWJpbGl0eTp2aXNpYmxlICFpbXBvcnRhbnQ7b3BhY2l0eToxICFpbXBvcnRhbnR9LmJvdHRvbS1uYXYg'
    'YS5hY3RpdmUgc3Zne2FuaW1hdGlvbjpub25lICFpbXBvcnRhbnR9LmJvdHRvbS1uYXZ7bGVmdDoxMnB4O3JpZ2h0OjEycHg7Ym90'
    'dG9tOmNhbGMoMTBweCArIGVudihzYWZlLWFyZWEtaW5zZXQtYm90dG9tKSk7aGVpZ2h0OjY0cHg7cGFkZGluZzowIDZweDtnYXA6'
    'NHB4O2JvcmRlcjoxcHggc29saWQgcmdiYSgyNTUsMjU1LDI1NSwuMTQpO2JvcmRlci1yYWRpdXM6MzJweDtiYWNrZ3JvdW5kOnJn'
    'YmEoMTIsMTQsMjQsLjg0KSAhaW1wb3J0YW50Oy13ZWJraXQtYmFja2Ryb3AtZmlsdGVyOmJsdXIoMjBweCkgc2F0dXJhdGUoMS42'
    'KTtiYWNrZHJvcC1maWx0ZXI6Ymx1cigyMHB4KSBzYXR1cmF0ZSgxLjYpO2JveC1zaGFkb3c6MCAxNHB4IDM0cHggcmdiYSgwLDAs'
    'MCwuNCk7b3ZlcmZsb3c6aGlkZGVufVtkYXRhLXRoZW1lPSdsaWdodCddIC5ib3R0b20tbmF2e2JhY2tncm91bmQ6cmdiYSgyNTUs'
    'MjU1LDI1NSwuODgpICFpbXBvcnRhbnQ7Ym9yZGVyLWNvbG9yOnJnYmEoMCwwLDAsLjA4KX0uYm90dG9tLW5hdiBhe2ZsZXg6MTto'
    'ZWlnaHQ6NTBweDtib3JkZXItcmFkaXVzOjI1cHggIWltcG9ydGFudDtjb2xvcjojYWFiMmNjO3RyYW5zaXRpb246ZmxleCAuNHMg'
    'Y3ViaWMtYmV6aWVyKC40LDAsLjIsMSksYmFja2dyb3VuZCAuM3MsY29sb3IgLjNzfVtkYXRhLXRoZW1lPSdsaWdodCddIC5ib3R0'
    'b20tbmF2IGF7Y29sb3I6IzViNjQ4MH0uYm90dG9tLW5hdiBhLmFjdGl2ZXtmbGV4OjIuMjtmbGV4LWRpcmVjdGlvbjpyb3c7Z2Fw'
    'OjZweDtiYWNrZ3JvdW5kOnZhcigtLWdyYWRpZW50LHZhcigtLXByaW1hcnkpKSAhaW1wb3J0YW50O2NvbG9yOiNmZmYgIWltcG9y'
    'dGFudDtib3gtc2hhZG93OjAgNnB4IDE4cHggcmdiYSg5OSwxMDIsMjQxLC40NSl9LmJvdHRvbS1uYXYgYS5hY3RpdmUgc3Bhbntm'
    'b250LXNpemU6MTJweH0uYm90dG9tLW5hdiBhLmFjdGl2ZSBzdmd7dHJhbnNmb3JtOm5vbmUgIWltcG9ydGFudDtmaWx0ZXI6bm9u'
    'ZX1ib2R5e3BhZGRpbmctYm90dG9tOjEwNHB4fSIpLCAoJ252X25lb25iYXInLCAn2YbZitmI2YYg2YXYqtiv2LHYrCcsICcuYm90'
    'dG9tLW5hdiBhe3Bvc2l0aW9uOnJlbGF0aXZlO3otaW5kZXg6MTttaW4td2lkdGg6MDtmb250LXdlaWdodDo3MDA7Zm9udC1zaXpl'
    'Om1pbigxMC41cHgsMi43dncpO2JhY2tncm91bmQ6dHJhbnNwYXJlbnQ7LXdlYmtpdC10YXAtaGlnaGxpZ2h0LWNvbG9yOnRyYW5z'
    'cGFyZW50fS5ib3R0b20tbmF2IGEgc3BhbntkaXNwbGF5OmJsb2NrICFpbXBvcnRhbnQ7dmlzaWJpbGl0eTp2aXNpYmxlICFpbXBv'
    'cnRhbnQ7b3BhY2l0eToxICFpbXBvcnRhbnQ7d2hpdGUtc3BhY2U6bm93cmFwO2xpbmUtaGVpZ2h0OjEuMn0uYm90dG9tLW5hdiBh'
    'IHN2Z3tkaXNwbGF5OmJsb2NrICFpbXBvcnRhbnQ7dmlzaWJpbGl0eTp2aXNpYmxlICFpbXBvcnRhbnQ7b3BhY2l0eToxICFpbXBv'
    'cnRhbnR9LmJvdHRvbS1uYXYgYS5hY3RpdmUgc3Zne2FuaW1hdGlvbjpub25lICFpbXBvcnRhbnR9LmJvdHRvbS1uYXZ7bGVmdDox'
    'MnB4O3JpZ2h0OjEycHg7Ym90dG9tOmNhbGMoMTBweCArIGVudihzYWZlLWFyZWEtaW5zZXQtYm90dG9tKSk7aGVpZ2h0OjY2cHg7'
    'cGFkZGluZzowIDZweDtib3JkZXI6MnB4IHNvbGlkIHRyYW5zcGFyZW50O2JvcmRlci1yYWRpdXM6MjZweDtiYWNrZ3JvdW5kOmxp'
    'bmVhci1ncmFkaWVudCh2YXIoLS1jYXJkKSx2YXIoLS1jYXJkKSkgcGFkZGluZy1ib3gsdmFyKC0tZ3JhZGllbnQsbGluZWFyLWdy'
    'YWRpZW50KDEzNWRlZywjNjM2NmYxLCMwNmI2ZDQpKSBib3JkZXItYm94ICFpbXBvcnRhbnQ7Ym94LXNoYWRvdzowIDAgMjJweCBy'
    'Z2JhKDk5LDEwMiwyNDEsLjMpLDAgMTBweCAyNnB4IHJnYmEoMCwwLDAsLjM1KTtvdmVyZmxvdzpoaWRkZW59LmJvdHRvbS1uYXYg'
    'YXtib3JkZXItcmFkaXVzOjE4cHggIWltcG9ydGFudDtjb2xvcjp2YXIoLS1tdXRlZCl9LmJvdHRvbS1uYXYgYS5hY3RpdmV7Y29s'
    'b3I6dmFyKC0tcHJpbWFyeTIpfS5ib3R0b20tbmF2IGEuYWN0aXZlOjphZnRlcntjb250ZW50OiIiO3Bvc2l0aW9uOmFic29sdXRl'
    'O2JvdHRvbTo1cHg7bGVmdDo1MCU7d2lkdGg6MjJweDtoZWlnaHQ6M3B4O21hcmdpbi1sZWZ0Oi0xMXB4O2JvcmRlci1yYWRpdXM6'
    'M3B4O2JhY2tncm91bmQ6dmFyKC0tZ3JhZGllbnQsdmFyKC0tcHJpbWFyeTIpKTtib3gtc2hhZG93OjAgMCAxMHB4IHZhcigtLXBy'
    'aW1hcnkpfS5ib3R0b20tbmF2IGEuYWN0aXZlIHN2Z3t0cmFuc2Zvcm06bm9uZSAhaW1wb3J0YW50O2ZpbHRlcjpkcm9wLXNoYWRv'
    'dygwIDAgN3B4IHZhcigtLXByaW1hcnkpKX1ib2R5e3BhZGRpbmctYm90dG9tOjEwNHB4fScpLCAoJ252X3NvZnQnLCAn2YbYp9i5'
    '2YUg2LrYp9im2LEnLCAnLmJvdHRvbS1uYXYgYXtwb3NpdGlvbjpyZWxhdGl2ZTt6LWluZGV4OjE7bWluLXdpZHRoOjA7Zm9udC13'
    'ZWlnaHQ6NzAwO2ZvbnQtc2l6ZTptaW4oMTAuNXB4LDIuN3Z3KTtiYWNrZ3JvdW5kOnRyYW5zcGFyZW50Oy13ZWJraXQtdGFwLWhp'
    'Z2hsaWdodC1jb2xvcjp0cmFuc3BhcmVudH0uYm90dG9tLW5hdiBhIHNwYW57ZGlzcGxheTpibG9jayAhaW1wb3J0YW50O3Zpc2li'
    'aWxpdHk6dmlzaWJsZSAhaW1wb3J0YW50O29wYWNpdHk6MSAhaW1wb3J0YW50O3doaXRlLXNwYWNlOm5vd3JhcDtsaW5lLWhlaWdo'
    'dDoxLjJ9LmJvdHRvbS1uYXYgYSBzdmd7ZGlzcGxheTpibG9jayAhaW1wb3J0YW50O3Zpc2liaWxpdHk6dmlzaWJsZSAhaW1wb3J0'
    'YW50O29wYWNpdHk6MSAhaW1wb3J0YW50fS5ib3R0b20tbmF2IGEuYWN0aXZlIHN2Z3thbmltYXRpb246bm9uZSAhaW1wb3J0YW50'
    'fS5ib3R0b20tbmF2e2xlZnQ6MTJweDtyaWdodDoxMnB4O2JvdHRvbTpjYWxjKDEwcHggKyBlbnYoc2FmZS1hcmVhLWluc2V0LWJv'
    'dHRvbSkpO2hlaWdodDo2NnB4O3BhZGRpbmc6MCA4cHg7Z2FwOjRweDtib3JkZXI6MDtib3JkZXItcmFkaXVzOjI4cHg7YmFja2dy'
    'b3VuZDp2YXIoLS1jYXJkKTtib3gtc2hhZG93OjhweCA4cHggMThweCByZ2JhKDAsMCwwLC4zNSksLTRweCAtNHB4IDEycHggcmdi'
    'YSgyNTUsMjU1LDI1NSwuMDQpO292ZXJmbG93OmhpZGRlbn0uYm90dG9tLW5hdiBhe2hlaWdodDo1MnB4O2JvcmRlci1yYWRpdXM6'
    'MjBweCAhaW1wb3J0YW50O2NvbG9yOnZhcigtLW11dGVkKX0uYm90dG9tLW5hdiBhLmFjdGl2ZXtjb2xvcjp2YXIoLS1wcmltYXJ5'
    'Mik7YmFja2dyb3VuZDp2YXIoLS1iZzIpICFpbXBvcnRhbnQ7Ym94LXNoYWRvdzppbnNldCAzcHggM3B4IDhweCByZ2JhKDAsMCww'
    'LC40NSksaW5zZXQgLTJweCAtMnB4IDZweCByZ2JhKDI1NSwyNTUsMjU1LC4wNSl9LmJvdHRvbS1uYXYgYS5hY3RpdmUgc3Zne3Ry'
    'YW5zZm9ybTpub25lICFpbXBvcnRhbnQ7ZmlsdGVyOmRyb3Atc2hhZG93KDAgMCA1cHggdmFyKC0tcHJpbWFyeSkpfWJvZHl7cGFk'
    'ZGluZy1ib3R0b206MTA0cHh9JyksICgnbnZfdGludCcsICfYuNmEINmF2YTZiNmGJywgJy5ib3R0b20tbmF2IGF7cG9zaXRpb246'
    'cmVsYXRpdmU7ei1pbmRleDoxO21pbi13aWR0aDowO2ZvbnQtd2VpZ2h0OjcwMDtmb250LXNpemU6bWluKDEwLjVweCwyLjd2dyk7'
    'YmFja2dyb3VuZDp0cmFuc3BhcmVudDstd2Via2l0LXRhcC1oaWdobGlnaHQtY29sb3I6dHJhbnNwYXJlbnR9LmJvdHRvbS1uYXYg'
    'YSBzcGFue2Rpc3BsYXk6YmxvY2sgIWltcG9ydGFudDt2aXNpYmlsaXR5OnZpc2libGUgIWltcG9ydGFudDtvcGFjaXR5OjEgIWlt'
    'cG9ydGFudDt3aGl0ZS1zcGFjZTpub3dyYXA7bGluZS1oZWlnaHQ6MS4yfS5ib3R0b20tbmF2IGEgc3Zne2Rpc3BsYXk6YmxvY2sg'
    'IWltcG9ydGFudDt2aXNpYmlsaXR5OnZpc2libGUgIWltcG9ydGFudDtvcGFjaXR5OjEgIWltcG9ydGFudH0uYm90dG9tLW5hdiBh'
    'LmFjdGl2ZSBzdmd7YW5pbWF0aW9uOm5vbmUgIWltcG9ydGFudH0uYm90dG9tLW5hdntoZWlnaHQ6NjRweDtiYWNrZ3JvdW5kOnZh'
    'cigtLWNhcmQpO2JvcmRlci10b3A6MXB4IHNvbGlkIHZhcigtLWJvcmRlcik7Ym9yZGVyLXJhZGl1czoyMnB4IDIycHggMCAwO2Jv'
    'eC1zaGFkb3c6MCAtNnB4IDIycHggcmdiYSgwLDAsMCwuMjUpfS5ib3R0b20tbmF2IGF7Ym9yZGVyLXJhZGl1czowICFpbXBvcnRh'
    'bnQ7Y29sb3I6dmFyKC0tbXV0ZWQpfS5ib3R0b20tbmF2IGEuYWN0aXZle2NvbG9yOnZhcigtLXByaW1hcnkyKX0uYm90dG9tLW5h'
    'diBhLmFjdGl2ZTo6YmVmb3Jle2NvbnRlbnQ6IiI7cG9zaXRpb246YWJzb2x1dGU7bGVmdDo4cHg7cmlnaHQ6OHB4O3RvcDo4cHg7'
    'Ym90dG9tOjhweDt6LWluZGV4Oi0xO2JvcmRlci1yYWRpdXM6MTZweDtiYWNrZ3JvdW5kOnZhcigtLXByaW1hcnkpO29wYWNpdHk6'
    'LjI7cG9pbnRlci1ldmVudHM6bm9uZX0uYm90dG9tLW5hdiBhLmFjdGl2ZSBzcGFue2ZvbnQtd2VpZ2h0OjkwMH0uYm90dG9tLW5h'
    'diBhLmFjdGl2ZSBzdmd7dHJhbnNmb3JtOm5vbmUgIWltcG9ydGFudDtmaWx0ZXI6bm9uZX0nKSwgKCdudl9kb2NrJywgJ9iv2YjZ'
    'gycsICcuYm90dG9tLW5hdiBhe3Bvc2l0aW9uOnJlbGF0aXZlO3otaW5kZXg6MTttaW4td2lkdGg6MDtmb250LXdlaWdodDo3MDA7'
    'Zm9udC1zaXplOm1pbigxMC41cHgsMi43dncpO2JhY2tncm91bmQ6dHJhbnNwYXJlbnQ7LXdlYmtpdC10YXAtaGlnaGxpZ2h0LWNv'
    'bG9yOnRyYW5zcGFyZW50fS5ib3R0b20tbmF2IGEgc3BhbntkaXNwbGF5OmJsb2NrICFpbXBvcnRhbnQ7dmlzaWJpbGl0eTp2aXNp'
    'YmxlICFpbXBvcnRhbnQ7b3BhY2l0eToxICFpbXBvcnRhbnQ7d2hpdGUtc3BhY2U6bm93cmFwO2xpbmUtaGVpZ2h0OjEuMn0uYm90'
    'dG9tLW5hdiBhIHN2Z3tkaXNwbGF5OmJsb2NrICFpbXBvcnRhbnQ7dmlzaWJpbGl0eTp2aXNpYmxlICFpbXBvcnRhbnQ7b3BhY2l0'
    'eToxICFpbXBvcnRhbnR9LmJvdHRvbS1uYXYgYS5hY3RpdmUgc3Zne2FuaW1hdGlvbjpub25lICFpbXBvcnRhbnR9LmJvdHRvbS1u'
    'YXZ7bGVmdDoxMnB4O3JpZ2h0OjEycHg7Ym90dG9tOmNhbGMoMTBweCArIGVudihzYWZlLWFyZWEtaW5zZXQtYm90dG9tKSk7aGVp'
    'Z2h0OjY2cHg7cGFkZGluZzowIDhweDtib3JkZXI6MXB4IHNvbGlkIHZhcigtLWJvcmRlcik7Ym9yZGVyLXJhZGl1czozMHB4O2Jh'
    'Y2tncm91bmQ6dmFyKC0tY2FyZCk7Ym94LXNoYWRvdzowIDEycHggMzBweCByZ2JhKDAsMCwwLC40KTtvdmVyZmxvdzp2aXNpYmxl'
    'fS5ib3R0b20tbmF2IGF7Ym9yZGVyLXJhZGl1czoyMHB4ICFpbXBvcnRhbnQ7Y29sb3I6dmFyKC0tbXV0ZWQpfS5ib3R0b20tbmF2'
    'IGEuYWN0aXZle2NvbG9yOnZhcigtLXByaW1hcnkyKX0uYm90dG9tLW5hdiBhLmFjdGl2ZSBzdmd7dHJhbnNmb3JtOnRyYW5zbGF0'
    'ZVkoLTlweCkgc2NhbGUoMS4zKSAhaW1wb3J0YW50O2ZpbHRlcjpkcm9wLXNoYWRvdygwIDZweCA4cHggcmdiYSgwLDAsMCwuNDUp'
    'KTt0cmFuc2l0aW9uOnRyYW5zZm9ybSAuM3MgY3ViaWMtYmV6aWVyKC4zNCwxLjU2LC42NCwxKX0uYm90dG9tLW5hdiBhLmFjdGl2'
    'ZSBzcGFue3RyYW5zZm9ybTp0cmFuc2xhdGVZKC0zcHgpO2ZvbnQtd2VpZ2h0OjkwMH0uYm90dG9tLW5hdiBhLmFjdGl2ZTo6YWZ0'
    'ZXJ7Y29udGVudDoiIjtwb3NpdGlvbjphYnNvbHV0ZTtib3R0b206NHB4O2xlZnQ6NTAlO3dpZHRoOjVweDtoZWlnaHQ6NXB4O21h'
    'cmdpbi1sZWZ0Oi0yLjVweDtib3JkZXItcmFkaXVzOjUwJTtiYWNrZ3JvdW5kOnZhcigtLXByaW1hcnkyKTtib3gtc2hhZG93OjAg'
    'MCA4cHggdmFyKC0tcHJpbWFyeTIpfWJvZHl7cGFkZGluZy1ib3R0b206MTA4cHh9JyksICgnbnZfYnViYmxlJywgJ9mB2YLYp9i5'
    '2Kkg2YbZiNiq2LQnLCAnLmJvdHRvbS1uYXYgYXtwb3NpdGlvbjpyZWxhdGl2ZTt6LWluZGV4OjE7bWluLXdpZHRoOjA7Zm9udC13'
    'ZWlnaHQ6NzAwO2ZvbnQtc2l6ZTptaW4oMTAuNXB4LDIuN3Z3KTtiYWNrZ3JvdW5kOnRyYW5zcGFyZW50Oy13ZWJraXQtdGFwLWhp'
    'Z2hsaWdodC1jb2xvcjp0cmFuc3BhcmVudDtib3JkZXItcmFkaXVzOjE4cHggIWltcG9ydGFudDtjb2xvcjp2YXIoLS1tdXRlZCl9'
    'LmJvdHRvbS1uYXYgYSBzcGFue2Rpc3BsYXk6YmxvY2sgIWltcG9ydGFudDt2aXNpYmlsaXR5OnZpc2libGUgIWltcG9ydGFudDtv'
    'cGFjaXR5OjEgIWltcG9ydGFudDt3aGl0ZS1zcGFjZTpub3dyYXA7bGluZS1oZWlnaHQ6MS4yfS5ib3R0b20tbmF2IGEgc3Zne2Rp'
    'c3BsYXk6YmxvY2sgIWltcG9ydGFudDt2aXNpYmlsaXR5OnZpc2libGUgIWltcG9ydGFudDtvcGFjaXR5OjEgIWltcG9ydGFudH0u'
    'Ym90dG9tLW5hdnstLW46MjstLWk6MX0uYm90dG9tLW5hdjpoYXMoYTpudGgtY2hpbGQoMykpey0tbjozfS5ib3R0b20tbmF2Omhh'
    'cyhhOm50aC1jaGlsZCg0KSl7LS1uOjR9LmJvdHRvbS1uYXY6aGFzKGE6bnRoLWNoaWxkKDUpKXstLW46NX0uYm90dG9tLW5hdjpo'
    'YXMoYTpudGgtY2hpbGQoNikpey0tbjo2fS5ib3R0b20tbmF2OmhhcyhhOm50aC1jaGlsZCgyKS5hY3RpdmUpey0taToyfS5ib3R0'
    'b20tbmF2OmhhcyhhOm50aC1jaGlsZCgzKS5hY3RpdmUpey0taTozfS5ib3R0b20tbmF2OmhhcyhhOm50aC1jaGlsZCg0KS5hY3Rp'
    'dmUpey0taTo0fS5ib3R0b20tbmF2OmhhcyhhOm50aC1jaGlsZCg1KS5hY3RpdmUpey0taTo1fS5ib3R0b20tbmF2OmhhcyhhOm50'
    'aC1jaGlsZCg2KS5hY3RpdmUpey0taTo2fS5ib3R0b20tbmF2e2xlZnQ6MTJweDtyaWdodDoxMnB4O2JvdHRvbTpjYWxjKDEwcHgg'
    'KyBlbnYoc2FmZS1hcmVhLWluc2V0LWJvdHRvbSkpO2hlaWdodDo2NHB4O3BhZGRpbmc6MCA0cHg7Ym9yZGVyOjA7Ym9yZGVyLXJh'
    'ZGl1czoyMnB4O2JhY2tncm91bmQ6dmFyKC0tY2FyZCk7Ym94LXNoYWRvdzowIDEwcHggMjhweCByZ2JhKDAsMCwwLC4zNSk7b3Zl'
    'cmZsb3c6dmlzaWJsZX0uYm90dG9tLW5hdjo6YmVmb3Jle2NvbnRlbnQ6IiI7cG9zaXRpb246YWJzb2x1dGU7ei1pbmRleDowO3Bv'
    'aW50ZXItZXZlbnRzOm5vbmU7dG9wOi0yNHB4O3dpZHRoOjU2cHg7aGVpZ2h0OjU2cHg7Ym94LXNpemluZzpib3JkZXItYm94O2Jv'
    'cmRlci1yYWRpdXM6NTAlO2JhY2tncm91bmQ6dmFyKC0tY2FyZCk7Ym9yZGVyOjZweCBzb2xpZCB2YXIoLS1iZyk7Ym94LXNoYWRv'
    'dzowIDZweCAxNnB4IHJnYmEoMCwwLDAsLjMpO2luc2V0LWlubGluZS1zdGFydDpjYWxjKCh2YXIoLS1pKSAtIC41KSAqIDEwMCUg'
    'LyB2YXIoLS1uKSAtIDI4cHgpO3RyYW5zaXRpb246aW5zZXQtaW5saW5lLXN0YXJ0IC41cyBjdWJpYy1iZXppZXIoLjM0LDEuMywu'
    'NjQsMSk7YW5pbWF0aW9uOm10UG9wIC40NXMgY3ViaWMtYmV6aWVyKC4zNCwxLjU2LC42NCwxKSBib3RofS5ib3R0b20tbmF2Lm10'
    'LXNsaWRlOjpiZWZvcmV7YW5pbWF0aW9uOm10U2wgLjU1cyBjdWJpYy1iZXppZXIoLjM0LDEuMywuNjQsMSkgYm90aH0uYm90dG9t'
    'LW5hdjpub3QoOmhhcyhhLmFjdGl2ZSkpOjpiZWZvcmV7ZGlzcGxheTpub25lfUBrZXlmcmFtZXMgbXRQb3B7MCV7dHJhbnNmb3Jt'
    'OnNjYWxlKDApfTEwMCV7dHJhbnNmb3JtOnNjYWxlKDEpfX1Aa2V5ZnJhbWVzIG10U2x7MCV7aW5zZXQtaW5saW5lLXN0YXJ0OnZh'
    'cigtLWZyb20pO3RyYW5zZm9ybTp0cmFuc2xhdGVZKDApIHNjYWxlKDEpfTM1JXt0cmFuc2Zvcm06dHJhbnNsYXRlWSgxMnB4KSBz'
    'Y2FsZSguODYpfTEwMCV7dHJhbnNmb3JtOnRyYW5zbGF0ZVkoMCkgc2NhbGUoMSl9fUBrZXlmcmFtZXMgbXRJY3swJXtvcGFjaXR5'
    'OjA7dHJhbnNmb3JtOnRyYW5zbGF0ZVkoLTIwcHgpIHNjYWxlKC40KX0xMDAle29wYWNpdHk6MTt0cmFuc2Zvcm06dHJhbnNsYXRl'
    'WSgtMjBweCkgc2NhbGUoMSl9fS5ib3R0b20tbmF2IGEuYWN0aXZle2NvbG9yOnZhcigtLXByaW1hcnkyKX0uYm90dG9tLW5hdiBh'
    'LmFjdGl2ZSBzdmd7Y29sb3I6dmFyKC0tcHJpbWFyeTIpO2ZpbHRlcjpub25lO3RyYW5zZm9ybTp0cmFuc2xhdGVZKC0yMHB4KTth'
    'bmltYXRpb246bXRJYyAuNHMgLjJzIGN1YmljLWJlemllciguMzQsMS41NiwuNjQsMSkgYm90aCAhaW1wb3J0YW50fS5ib3R0b20t'
    'bmF2IGEuYWN0aXZlIHNwYW57Zm9udC13ZWlnaHQ6OTAwfWJvZHl7cGFkZGluZy1ib3R0b206MTA4cHh9JyksICgnbnZfYnViYmxl'
    'X2cnLCAn2YHZgtin2LnYqSDZhdiq2K/Ysdis2KknLCAnLmJvdHRvbS1uYXYgYXtwb3NpdGlvbjpyZWxhdGl2ZTt6LWluZGV4OjE7'
    'bWluLXdpZHRoOjA7Zm9udC13ZWlnaHQ6NzAwO2ZvbnQtc2l6ZTptaW4oMTAuNXB4LDIuN3Z3KTtiYWNrZ3JvdW5kOnRyYW5zcGFy'
    'ZW50Oy13ZWJraXQtdGFwLWhpZ2hsaWdodC1jb2xvcjp0cmFuc3BhcmVudDtib3JkZXItcmFkaXVzOjE4cHggIWltcG9ydGFudDtj'
    'b2xvcjp2YXIoLS1tdXRlZCl9LmJvdHRvbS1uYXYgYSBzcGFue2Rpc3BsYXk6YmxvY2sgIWltcG9ydGFudDt2aXNpYmlsaXR5OnZp'
    'c2libGUgIWltcG9ydGFudDtvcGFjaXR5OjEgIWltcG9ydGFudDt3aGl0ZS1zcGFjZTpub3dyYXA7bGluZS1oZWlnaHQ6MS4yfS5i'
    'b3R0b20tbmF2IGEgc3Zne2Rpc3BsYXk6YmxvY2sgIWltcG9ydGFudDt2aXNpYmlsaXR5OnZpc2libGUgIWltcG9ydGFudDtvcGFj'
    'aXR5OjEgIWltcG9ydGFudH0uYm90dG9tLW5hdnstLW46MjstLWk6MX0uYm90dG9tLW5hdjpoYXMoYTpudGgtY2hpbGQoMykpey0t'
    'bjozfS5ib3R0b20tbmF2OmhhcyhhOm50aC1jaGlsZCg0KSl7LS1uOjR9LmJvdHRvbS1uYXY6aGFzKGE6bnRoLWNoaWxkKDUpKXst'
    'LW46NX0uYm90dG9tLW5hdjpoYXMoYTpudGgtY2hpbGQoNikpey0tbjo2fS5ib3R0b20tbmF2OmhhcyhhOm50aC1jaGlsZCgyKS5h'
    'Y3RpdmUpey0taToyfS5ib3R0b20tbmF2OmhhcyhhOm50aC1jaGlsZCgzKS5hY3RpdmUpey0taTozfS5ib3R0b20tbmF2Omhhcyhh'
    'Om50aC1jaGlsZCg0KS5hY3RpdmUpey0taTo0fS5ib3R0b20tbmF2OmhhcyhhOm50aC1jaGlsZCg1KS5hY3RpdmUpey0taTo1fS5i'
    'b3R0b20tbmF2OmhhcyhhOm50aC1jaGlsZCg2KS5hY3RpdmUpey0taTo2fS5ib3R0b20tbmF2e2xlZnQ6MTJweDtyaWdodDoxMnB4'
    'O2JvdHRvbTpjYWxjKDEwcHggKyBlbnYoc2FmZS1hcmVhLWluc2V0LWJvdHRvbSkpO2hlaWdodDo2NHB4O3BhZGRpbmc6MCA0cHg7'
    'Ym9yZGVyOjA7Ym9yZGVyLXJhZGl1czoyMnB4O2JhY2tncm91bmQ6dmFyKC0tY2FyZCk7Ym94LXNoYWRvdzowIDEwcHggMjhweCBy'
    'Z2JhKDAsMCwwLC4zNSk7b3ZlcmZsb3c6dmlzaWJsZX0uYm90dG9tLW5hdjo6YmVmb3Jle2NvbnRlbnQ6IiI7cG9zaXRpb246YWJz'
    'b2x1dGU7ei1pbmRleDowO3BvaW50ZXItZXZlbnRzOm5vbmU7dG9wOi0yNHB4O3dpZHRoOjU2cHg7aGVpZ2h0OjU2cHg7Ym94LXNp'
    'emluZzpib3JkZXItYm94O2JvcmRlci1yYWRpdXM6NTAlO2JhY2tncm91bmQ6dmFyKC0tZ3JhZGllbnQsdmFyKC0tcHJpbWFyeSkp'
    'O2JvcmRlcjo2cHggc29saWQgdmFyKC0tYmcpO2JveC1zaGFkb3c6MCA2cHggMTZweCByZ2JhKDAsMCwwLC4zKTtpbnNldC1pbmxp'
    'bmUtc3RhcnQ6Y2FsYygodmFyKC0taSkgLSAuNSkgKiAxMDAlIC8gdmFyKC0tbikgLSAyOHB4KTt0cmFuc2l0aW9uOmluc2V0LWlu'
    'bGluZS1zdGFydCAuNXMgY3ViaWMtYmV6aWVyKC4zNCwxLjMsLjY0LDEpO2FuaW1hdGlvbjptdFBvcCAuNDVzIGN1YmljLWJlemll'
    'ciguMzQsMS41NiwuNjQsMSkgYm90aH0uYm90dG9tLW5hdi5tdC1zbGlkZTo6YmVmb3Jle2FuaW1hdGlvbjptdFNsIC41NXMgY3Vi'
    'aWMtYmV6aWVyKC4zNCwxLjMsLjY0LDEpIGJvdGh9LmJvdHRvbS1uYXY6bm90KDpoYXMoYS5hY3RpdmUpKTo6YmVmb3Jle2Rpc3Bs'
    'YXk6bm9uZX1Aa2V5ZnJhbWVzIG10UG9wezAle3RyYW5zZm9ybTpzY2FsZSgwKX0xMDAle3RyYW5zZm9ybTpzY2FsZSgxKX19QGtl'
    'eWZyYW1lcyBtdFNsezAle2luc2V0LWlubGluZS1zdGFydDp2YXIoLS1mcm9tKTt0cmFuc2Zvcm06dHJhbnNsYXRlWSgwKSBzY2Fs'
    'ZSgxKX0zNSV7dHJhbnNmb3JtOnRyYW5zbGF0ZVkoMTJweCkgc2NhbGUoLjg2KX0xMDAle3RyYW5zZm9ybTp0cmFuc2xhdGVZKDAp'
    'IHNjYWxlKDEpfX1Aa2V5ZnJhbWVzIG10SWN7MCV7b3BhY2l0eTowO3RyYW5zZm9ybTp0cmFuc2xhdGVZKC0yMHB4KSBzY2FsZSgu'
    'NCl9MTAwJXtvcGFjaXR5OjE7dHJhbnNmb3JtOnRyYW5zbGF0ZVkoLTIwcHgpIHNjYWxlKDEpfX0uYm90dG9tLW5hdiBhLmFjdGl2'
    'ZXtjb2xvcjp2YXIoLS1wcmltYXJ5Mil9LmJvdHRvbS1uYXYgYS5hY3RpdmUgc3Zne2NvbG9yOiNmZmY7ZmlsdGVyOm5vbmU7dHJh'
    'bnNmb3JtOnRyYW5zbGF0ZVkoLTIwcHgpO2FuaW1hdGlvbjptdEljIC40cyAuMnMgY3ViaWMtYmV6aWVyKC4zNCwxLjU2LC42NCwx'
    'KSBib3RoICFpbXBvcnRhbnR9LmJvdHRvbS1uYXYgYS5hY3RpdmUgc3Bhbntmb250LXdlaWdodDo5MDB9Ym9keXtwYWRkaW5nLWJv'
    'dHRvbToxMDhweH0nKSwgKCdhbl9tYWdpYycsICfYs9it2LEg2KfZhNiv2KfYptix2KknLCAiQHN1cHBvcnRzIHNlbGVjdG9yKDpo'
    'YXMoYSkpey5ib3R0b20tbmF2IGF7cG9zaXRpb246cmVsYXRpdmU7ei1pbmRleDoxO2ZvbnQtd2VpZ2h0OjcwMDttaW4td2lkdGg6'
    'MH0uYm90dG9tLW5hdiBhIHN2Z3tkaXNwbGF5OmJsb2NrICFpbXBvcnRhbnQ7dmlzaWJpbGl0eTp2aXNpYmxlICFpbXBvcnRhbnQ7'
    'b3BhY2l0eToxICFpbXBvcnRhbnR9LmJvdHRvbS1uYXY6aGFzKGE6bnRoLWNoaWxkKDUpKSBhe2ZvbnQtc2l6ZTptaW4oMTAuNXB4'
    'LGNhbGMoKDEwMHZ3IC0gMjRweCkvNDIuMikpfS5ib3R0b20tbmF2OmhhcyhhOm50aC1jaGlsZCg2KSkgYXtmb250LXNpemU6bWlu'
    'KDEwLjVweCxjYWxjKCgxMDB2dyAtIDI0cHgpLzUwLjYpKX0uYm90dG9tLW5hdnstLW46MjstLWk6MDstLWc6NXB4fS5ib3R0b20t'
    'bmF2OmhhcyhhOm50aC1jaGlsZCg1KSl7LS1nOjBweH0uYm90dG9tLW5hdjpoYXMoYTpudGgtY2hpbGQoMykpey0tbjozfS5ib3R0'
    'b20tbmF2OmhhcyhhOm50aC1jaGlsZCg0KSl7LS1uOjR9LmJvdHRvbS1uYXY6aGFzKGE6bnRoLWNoaWxkKDUpKXstLW46NX0uYm90'
    'dG9tLW5hdjpoYXMoYTpudGgtY2hpbGQoNikpey0tbjo2fS5ib3R0b20tbmF2OmhhcyhhOm50aC1jaGlsZCgxKS5hY3RpdmUpey0t'
    'aTowfS5ib3R0b20tbmF2OmhhcyhhOm50aC1jaGlsZCgyKS5hY3RpdmUpey0taToxfS5ib3R0b20tbmF2OmhhcyhhOm50aC1jaGls'
    'ZCgzKS5hY3RpdmUpey0taToyfS5ib3R0b20tbmF2OmhhcyhhOm50aC1jaGlsZCg0KS5hY3RpdmUpey0taTozfS5ib3R0b20tbmF2'
    'OmhhcyhhOm50aC1jaGlsZCg1KS5hY3RpdmUpey0taTo0fS5ib3R0b20tbmF2OmhhcyhhOm50aC1jaGlsZCg2KS5hY3RpdmUpey0t'
    'aTo1fS5ib3R0b20tbmF2LFtkYXRhLXRoZW1lPSdsaWdodCddIC5ib3R0b20tbmF2e2xlZnQ6MTJweDtyaWdodDoxMnB4O2JvdHRv'
    'bTpjYWxjKDEwcHggKyBlbnYoc2FmZS1hcmVhLWluc2V0LWJvdHRvbSkpO2hlaWdodDo2OHB4O3BhZGRpbmc6MDtib3JkZXI6MXB4'
    'IHNvbGlkIHZhcigtLWJvcmRlcik7Ym9yZGVyLXJhZGl1czoyNHB4O2JhY2tncm91bmQ6dmFyKC0tY2FyZCkgIWltcG9ydGFudDti'
    'b3gtc2hhZG93OjAgMTBweCAyOHB4IHJnYmEoMCwwLDAsLjMpfS5ib3R0b20tbmF2OjpiZWZvcmV7Y29udGVudDonJztwb3NpdGlv'
    'bjphYnNvbHV0ZTt6LWluZGV4OjA7cG9pbnRlci1ldmVudHM6bm9uZTtvcGFjaXR5OjA7dG9wOi0yNHB4O3dpZHRoOjUycHg7aGVp'
    'Z2h0OjUycHg7Ym94LXNpemluZzpib3JkZXItYm94O2JvcmRlci1yYWRpdXM6NTAlO2JvcmRlcjo2cHggc29saWQgdmFyKC0tYmcp'
    'O2JhY2tncm91bmQ6dmFyKC0tZ3JhZGllbnQpO2JveC1zaGFkb3c6MCA4cHggMThweCByZ2JhKDk5LDEwMiwyNDEsLjQ1KTtpbnNl'
    'dC1pbmxpbmUtc3RhcnQ6Y2FsYyh2YXIoLS1pKSoxMDAlL3ZhcigtLW4pICsgKDEwMCUvdmFyKC0tbikgLSA1MnB4KS8yKTthbmlt'
    'YXRpb246YW5Qb3AgLjVzIGN1YmljLWJlemllciguMzQsMS41NiwuNjQsMSkgYm90aH0uYm90dG9tLW5hdjpoYXMoYS5hY3RpdmUp'
    'OjpiZWZvcmV7b3BhY2l0eToxfS5ib3R0b20tbmF2Lm10LXNsaWRlOjpiZWZvcmV7YW5pbWF0aW9uOmFuU2xDIC41NXMgY3ViaWMt'
    'YmV6aWVyKC4zNCwxLjMsLjY0LDEpIGJvdGh9QGtleWZyYW1lcyBhblBvcHswJXt0cmFuc2Zvcm06c2NhbGUoMCl9MTAwJXt0cmFu'
    'c2Zvcm06c2NhbGUoMSl9fUBrZXlmcmFtZXMgYW5TbEN7MCV7aW5zZXQtaW5saW5lLXN0YXJ0OmNhbGModmFyKC0tZnJvbSkgKyAy'
    'cHgpfX1odG1sIC5ib3R0b20tbmF2IGF7Y29sb3I6dmFyKC0tbXV0ZWQpfWh0bWwgLmJvdHRvbS1uYXYgYS5hY3RpdmV7Y29sb3I6'
    'dmFyKC0tcHJpbWFyeSl9aHRtbCAuYm90dG9tLW5hdiBhIHNwYW46bGFzdC1jaGlsZHtwb3NpdGlvbjphYnNvbHV0ZTtib3R0b206'
    'OXB4O29wYWNpdHk6MDt0cmFuc2Zvcm06dHJhbnNsYXRlWSg2cHgpO2Rpc3BsYXk6YmxvY2t9aHRtbCAuYm90dG9tLW5hdiBhLmFj'
    'dGl2ZSBzcGFuOmxhc3QtY2hpbGR7b3BhY2l0eToxO3RyYW5zZm9ybTpub25lO2FuaW1hdGlvbjphbkxibCAuNXMgLjEycyBib3Ro'
    'fUBrZXlmcmFtZXMgYW5MYmx7MCV7b3BhY2l0eTowO3RyYW5zZm9ybTp0cmFuc2xhdGVZKDhweCl9MTAwJXtvcGFjaXR5OjE7dHJh'
    'bnNmb3JtOm5vbmV9fWh0bWwgLmJvdHRvbS1uYXYgYS5hY3RpdmUgc3Zne2NvbG9yOiNmZmY7ZmlsdGVyOm5vbmU7dHJhbnNmb3Jt'
    'OnRyYW5zbGF0ZVkoLTMxcHgpO2FuaW1hdGlvbjphbkljbyAuNTVzIGN1YmljLWJlemllciguMzQsMS41NiwuNjQsMSkgYm90aH1A'
    'a2V5ZnJhbWVzIGFuSWNvezAle3RyYW5zZm9ybTp0cmFuc2xhdGVZKDApIHNjYWxlKC43KX0xMDAle3RyYW5zZm9ybTp0cmFuc2xh'
    'dGVZKC0zMXB4KSBzY2FsZSgxKX19fSIpLCAoJ2FuX3BpbGxncm93JywgJ9mD2KjYs9mI2YTYqSDYqtiq2YXYr9ivJywgIkBzdXBw'
    'b3J0cyBzZWxlY3Rvcig6aGFzKGEpKXsuYm90dG9tLW5hdixbZGF0YS10aGVtZT0nbGlnaHQnXSAuYm90dG9tLW5hdntsZWZ0OjEy'
    'cHg7cmlnaHQ6MTJweDtib3R0b206Y2FsYygxMHB4ICsgZW52KHNhZmUtYXJlYS1pbnNldC1ib3R0b20pKTtoZWlnaHQ6NjRweDtw'
    'YWRkaW5nOjAgOHB4O2dhcDo0cHg7anVzdGlmeS1jb250ZW50OmNlbnRlcjtib3JkZXI6MXB4IHNvbGlkIHZhcigtLWJvcmRlcik7'
    'Ym9yZGVyLXJhZGl1czozMnB4O2JhY2tncm91bmQ6dmFyKC0tY2FyZCkgIWltcG9ydGFudDtib3gtc2hhZG93OjAgMTBweCAyOHB4'
    'IHJnYmEoMCwwLDAsLjMpfWh0bWwgLmJvdHRvbS1uYXYgYXtmbGV4OjEgMSAwO2hlaWdodDo0NnB4O2ZsZXgtZGlyZWN0aW9uOnJv'
    'dztnYXA6MDtib3JkZXItcmFkaXVzOjIzcHg7b3ZlcmZsb3c6aGlkZGVuO2NvbG9yOnZhcigtLW11dGVkKTtmb250LXdlaWdodDo3'
    'MDA7bWluLXdpZHRoOjB9aHRtbCAuYm90dG9tLW5hdiBhIHN2Z3tkaXNwbGF5OmJsb2NrICFpbXBvcnRhbnQ7ZmxleC1zaHJpbms6'
    'MH1odG1sIC5ib3R0b20tbmF2IGEuYWN0aXZle2ZsZXg6Mi42IDEgMDtnYXA6N3B4O2JhY2tncm91bmQ6dmFyKC0tZ3JhZGllbnQp'
    'O2NvbG9yOiNmZmY7Ym94LXNoYWRvdzowIDZweCAxNnB4IHJnYmEoOTksMTAyLDI0MSwuNCk7YW5pbWF0aW9uOmFuR3JvdyAuNXMg'
    'Y3ViaWMtYmV6aWVyKC4zNCwxLjMsLjY0LDEpIGJvdGh9aHRtbCAuYm90dG9tLW5hdiBhLmFjdGl2ZSBzdmd7ZmlsdGVyOm5vbmU7'
    'YW5pbWF0aW9uOm5vbmU7dHJhbnNmb3JtOm5vbmV9aHRtbCAuYm90dG9tLW5hdiBhIHNwYW46bGFzdC1jaGlsZHttYXgtd2lkdGg6'
    'MDtvcGFjaXR5OjA7d2hpdGUtc3BhY2U6bm93cmFwO292ZXJmbG93OmhpZGRlbjtmb250LXNpemU6MTFweH1odG1sIC5ib3R0b20t'
    'bmF2IGEuYWN0aXZlIHNwYW46bGFzdC1jaGlsZHttYXgtd2lkdGg6OTBweDtvcGFjaXR5OjE7YW5pbWF0aW9uOmFuRmFkZSAuNXMg'
    'LjA4cyBib3RofUBrZXlmcmFtZXMgYW5Hcm93ezAle2ZsZXgtZ3JvdzoxfTEwMCV7ZmxleC1ncm93OjIuNn19QGtleWZyYW1lcyBh'
    'bkZhZGV7MCV7bWF4LXdpZHRoOjA7b3BhY2l0eTowfTEwMCV7bWF4LXdpZHRoOjkwcHg7b3BhY2l0eToxfX19IiksICgnYW5fZmxv'
    'd2xpbmUnLCAn2K7YtyDZhdiq2K/ZgdmCJywgIkBzdXBwb3J0cyBzZWxlY3Rvcig6aGFzKGEpKXsuYm90dG9tLW5hdiBhe3Bvc2l0'
    'aW9uOnJlbGF0aXZlO3otaW5kZXg6MTtmb250LXdlaWdodDo3MDA7bWluLXdpZHRoOjB9LmJvdHRvbS1uYXYgYSBzdmd7ZGlzcGxh'
    'eTpibG9jayAhaW1wb3J0YW50O3Zpc2liaWxpdHk6dmlzaWJsZSAhaW1wb3J0YW50O29wYWNpdHk6MSAhaW1wb3J0YW50fS5ib3R0'
    'b20tbmF2OmhhcyhhOm50aC1jaGlsZCg1KSkgYXtmb250LXNpemU6bWluKDEwLjVweCxjYWxjKCgxMDB2dyAtIDI0cHgpLzQyLjIp'
    'KX0uYm90dG9tLW5hdjpoYXMoYTpudGgtY2hpbGQoNikpIGF7Zm9udC1zaXplOm1pbigxMC41cHgsY2FsYygoMTAwdncgLSAyNHB4'
    'KS81MC42KSl9LmJvdHRvbS1uYXZ7LS1uOjI7LS1pOjA7LS1nOjVweH0uYm90dG9tLW5hdjpoYXMoYTpudGgtY2hpbGQoNSkpey0t'
    'ZzowcHh9LmJvdHRvbS1uYXY6aGFzKGE6bnRoLWNoaWxkKDMpKXstLW46M30uYm90dG9tLW5hdjpoYXMoYTpudGgtY2hpbGQoNCkp'
    'ey0tbjo0fS5ib3R0b20tbmF2OmhhcyhhOm50aC1jaGlsZCg1KSl7LS1uOjV9LmJvdHRvbS1uYXY6aGFzKGE6bnRoLWNoaWxkKDYp'
    'KXstLW46Nn0uYm90dG9tLW5hdjpoYXMoYTpudGgtY2hpbGQoMSkuYWN0aXZlKXstLWk6MH0uYm90dG9tLW5hdjpoYXMoYTpudGgt'
    'Y2hpbGQoMikuYWN0aXZlKXstLWk6MX0uYm90dG9tLW5hdjpoYXMoYTpudGgtY2hpbGQoMykuYWN0aXZlKXstLWk6Mn0uYm90dG9t'
    'LW5hdjpoYXMoYTpudGgtY2hpbGQoNCkuYWN0aXZlKXstLWk6M30uYm90dG9tLW5hdjpoYXMoYTpudGgtY2hpbGQoNSkuYWN0aXZl'
    'KXstLWk6NH0uYm90dG9tLW5hdjpoYXMoYTpudGgtY2hpbGQoNikuYWN0aXZlKXstLWk6NX0uYm90dG9tLW5hdixbZGF0YS10aGVt'
    'ZT0nbGlnaHQnXSAuYm90dG9tLW5hdntsZWZ0OjA7cmlnaHQ6MDtib3R0b206MDtoZWlnaHQ6NjZweDtwYWRkaW5nOjAgMCBlbnYo'
    'c2FmZS1hcmVhLWluc2V0LWJvdHRvbSk7Ym94LXNpemluZzpjb250ZW50LWJveDtib3JkZXI6MDtib3JkZXItcmFkaXVzOjA7YmFj'
    'a2dyb3VuZDp2YXIoLS1jYXJkKSAhaW1wb3J0YW50O2JveC1zaGFkb3c6MCAtNnB4IDI0cHggcmdiYSgwLDAsMCwuMjUpfS5ib3R0'
    'b20tbmF2OjphZnRlcntjb250ZW50OicnO3Bvc2l0aW9uOmFic29sdXRlO3BvaW50ZXItZXZlbnRzOm5vbmU7dG9wOjA7bGVmdDow'
    'O3JpZ2h0OjA7aGVpZ2h0OjJweDtiYWNrZ3JvdW5kOmxpbmVhci1ncmFkaWVudCg5MGRlZyx2YXIoLS1wcmltYXJ5KSwjMDZiNmQ0'
    'LHZhcigtLXByaW1hcnkyKSx2YXIoLS1wcmltYXJ5KSwjMDZiNmQ0LHZhcigtLXByaW1hcnkyKSx2YXIoLS1wcmltYXJ5KSk7YmFj'
    'a2dyb3VuZC1zaXplOjIwMCUgMTAwJTthbmltYXRpb246YW5GbG93IDNzIGxpbmVhciBpbmZpbml0ZX1Aa2V5ZnJhbWVzIGFuRmxv'
    'd3t0b3tiYWNrZ3JvdW5kLXBvc2l0aW9uOjEwMCUgMH19LmJvdHRvbS1uYXY6OmJlZm9yZXtjb250ZW50OicnO3Bvc2l0aW9uOmFi'
    'c29sdXRlO3otaW5kZXg6MDtwb2ludGVyLWV2ZW50czpub25lO29wYWNpdHk6MDt0b3A6MDtoZWlnaHQ6M3B4O3dpZHRoOmNhbGMo'
    'MTAwJS92YXIoLS1uKSouNCk7Ym9yZGVyLXJhZGl1czowIDAgNnB4IDZweDtiYWNrZ3JvdW5kOnZhcigtLXByaW1hcnkyKTtib3gt'
    'c2hhZG93OjAgMCAxNHB4IDNweCB2YXIoLS1wcmltYXJ5KTtpbnNldC1pbmxpbmUtc3RhcnQ6Y2FsYyh2YXIoLS1pKSoxMDAlL3Zh'
    'cigtLW4pICsgMTAwJS92YXIoLS1uKSouMyk7YW5pbWF0aW9uOmFuUG9wMiAuNDVzIGVhc2UgYm90aH0uYm90dG9tLW5hdjpoYXMo'
    'YS5hY3RpdmUpOjpiZWZvcmV7b3BhY2l0eToxfS5ib3R0b20tbmF2Lm10LXNsaWRlOjpiZWZvcmV7YW5pbWF0aW9uOmFuU2wyIC41'
    'cyBjdWJpYy1iZXppZXIoLjM0LDEuMywuNjQsMSkgYm90aH1Aa2V5ZnJhbWVzIGFuUG9wMnswJXt0cmFuc2Zvcm06c2NhbGVYKDAp'
    'fTEwMCV7dHJhbnNmb3JtOnNjYWxlWCgxKX19QGtleWZyYW1lcyBhblNsMnswJXtpbnNldC1pbmxpbmUtc3RhcnQ6Y2FsYyh2YXIo'
    'LS1mcm9tKSArIDI4cHggLSAxMDAlL3ZhcigtLW4pKi4yKX19aHRtbCAuYm90dG9tLW5hdiBhe2NvbG9yOnZhcigtLW11dGVkKX1o'
    'dG1sIC5ib3R0b20tbmF2IGEuYWN0aXZle2NvbG9yOnZhcigtLXByaW1hcnkyKX1odG1sIC5ib3R0b20tbmF2IGEuYWN0aXZlIHN2'
    'Z3t0cmFuc2Zvcm06dHJhbnNsYXRlWSgtMnB4KTtmaWx0ZXI6ZHJvcC1zaGFkb3coMCAwIDZweCB2YXIoLS1wcmltYXJ5KSk7YW5p'
    'bWF0aW9uOm5vbmV9QG1lZGlhIChwcmVmZXJzLXJlZHVjZWQtbW90aW9uOnJlZHVjZSl7LmJvdHRvbS1uYXYsLmJvdHRvbS1uYXY6'
    'OmFmdGVyLC5uYXYsLm5hdjo6YmVmb3JlLC5uYXY6OmFmdGVye2FuaW1hdGlvbjpub25lICFpbXBvcnRhbnR9fX0iKSwgKCdhbl9i'
    'dWJibGUnLCAn2YHZgtin2LnYqSDYp9mE2KPZitmC2YjZhtipJywgIkBzdXBwb3J0cyBzZWxlY3Rvcig6aGFzKGEpKXsuYm90dG9t'
    'LW5hdixbZGF0YS10aGVtZT0nbGlnaHQnXSAuYm90dG9tLW5hdntsZWZ0OjEycHg7cmlnaHQ6MTJweDtib3R0b206Y2FsYygxMHB4'
    'ICsgZW52KHNhZmUtYXJlYS1pbnNldC1ib3R0b20pKTtoZWlnaHQ6NjhweDtwYWRkaW5nOjA7Ym9yZGVyOjFweCBzb2xpZCB2YXIo'
    'LS1ib3JkZXIpO2JvcmRlci1yYWRpdXM6MjZweDtiYWNrZ3JvdW5kOnZhcigtLWNhcmQpICFpbXBvcnRhbnQ7Ym94LXNoYWRvdzow'
    'IDEwcHggMjhweCByZ2JhKDAsMCwwLC4zKX1odG1sIC5ib3R0b20tbmF2IGF7Y29sb3I6dmFyKC0tbXV0ZWQpO2ZvbnQtd2VpZ2h0'
    'OjcwMDttaW4td2lkdGg6MH1odG1sIC5ib3R0b20tbmF2IGEgc3Zne2Rpc3BsYXk6YmxvY2sgIWltcG9ydGFudDt2aXNpYmlsaXR5'
    'OnZpc2libGUgIWltcG9ydGFudDtvcGFjaXR5OjEgIWltcG9ydGFudH1odG1sIC5ib3R0b20tbmF2IGEuYWN0aXZle2NvbG9yOnZh'
    'cigtLXByaW1hcnkpfWh0bWwgLmJvdHRvbS1uYXYgYS5hY3RpdmUgc3Zne3dpZHRoOjQwcHg7aGVpZ2h0OjQwcHg7cGFkZGluZzo5'
    'cHg7Ym94LXNpemluZzpib3JkZXItYm94O2JvcmRlci1yYWRpdXM6NTAlO2JhY2tncm91bmQ6dmFyKC0tZ3JhZGllbnQpO2NvbG9y'
    'OiNmZmY7ZmlsdGVyOm5vbmU7dHJhbnNmb3JtOnRyYW5zbGF0ZVkoLTEycHgpO2JveC1zaGFkb3c6MCA4cHggMTZweCByZ2JhKDk5'
    'LDEwMiwyNDEsLjQ1KTthbmltYXRpb246YW5CdWIgLjU1cyBjdWJpYy1iZXppZXIoLjM0LDEuNTYsLjY0LDEpIGJvdGh9aHRtbCAu'
    'Ym90dG9tLW5hdiBhLmFjdGl2ZSBzcGFuOmxhc3QtY2hpbGR7dHJhbnNmb3JtOnRyYW5zbGF0ZVkoLThweCl9QGtleWZyYW1lcyBh'
    'bkJ1YnswJXt0cmFuc2Zvcm06dHJhbnNsYXRlWSg4cHgpIHNjYWxlKC40KTtvcGFjaXR5Oi4yfTEwMCV7dHJhbnNmb3JtOnRyYW5z'
    'bGF0ZVkoLTEycHgpIHNjYWxlKDEpO29wYWNpdHk6MX19fSIpLCAoJ2FuX2RvdGp1bXAnLCAn2YbZgti32Kkg2YLYp9mB2LLYqScs'
    'ICJAc3VwcG9ydHMgc2VsZWN0b3IoOmhhcyhhKSl7LmJvdHRvbS1uYXYsW2RhdGEtdGhlbWU9J2xpZ2h0J10gLmJvdHRvbS1uYXZ7'
    'bGVmdDowO3JpZ2h0OjA7Ym90dG9tOjA7aGVpZ2h0OjY2cHg7cGFkZGluZzowIDAgZW52KHNhZmUtYXJlYS1pbnNldC1ib3R0b20p'
    'O2JveC1zaXppbmc6Y29udGVudC1ib3g7Ym9yZGVyOjA7Ym9yZGVyLXRvcDoxcHggc29saWQgdmFyKC0tYm9yZGVyKTtib3JkZXIt'
    'cmFkaXVzOjIycHggMjJweCAwIDA7YmFja2dyb3VuZDp2YXIoLS1jYXJkKSAhaW1wb3J0YW50fWh0bWwgLmJvdHRvbS1uYXYgYXtj'
    'b2xvcjp2YXIoLS1tdXRlZCk7Zm9udC13ZWlnaHQ6NzAwO21pbi13aWR0aDowfWh0bWwgLmJvdHRvbS1uYXYgYS5hY3RpdmV7Y29s'
    'b3I6dmFyKC0tcHJpbWFyeSl9aHRtbCAuYm90dG9tLW5hdiBhLmFjdGl2ZSBzdmd7ZmlsdGVyOmRyb3Atc2hhZG93KDAgMCA3cHgg'
    'dmFyKC0tcHJpbWFyeSkpO2FuaW1hdGlvbjphbkp1bXAgLjZzIGN1YmljLWJlemllciguMzQsMS41NiwuNjQsMSkgYm90aH1odG1s'
    'IC5ib3R0b20tbmF2IGEuYWN0aXZlOjphZnRlcntjb250ZW50OicnO3Bvc2l0aW9uOmFic29sdXRlO2JvdHRvbTo1cHg7d2lkdGg6'
    'NXB4O2hlaWdodDo1cHg7Ym9yZGVyLXJhZGl1czo1MCU7YmFja2dyb3VuZDp2YXIoLS1wcmltYXJ5KTtib3gtc2hhZG93OjAgMCA4'
    'cHggdmFyKC0tcHJpbWFyeSk7YW5pbWF0aW9uOmFuRG90IC41cyAuMXMgYm90aH1Aa2V5ZnJhbWVzIGFuSnVtcHswJXt0cmFuc2Zv'
    'cm06dHJhbnNsYXRlWSgwKX00MCV7dHJhbnNmb3JtOnRyYW5zbGF0ZVkoLTEycHgpfTEwMCV7dHJhbnNmb3JtOnRyYW5zbGF0ZVko'
    'LTNweCl9fUBrZXlmcmFtZXMgYW5Eb3R7MCV7dHJhbnNmb3JtOnNjYWxlKDApfTEwMCV7dHJhbnNmb3JtOnNjYWxlKDEpfX19Iiks'
    'ICgnYW5fc2hpbmViYXInLCAn2YTZhdi52KfZhicsICJAc3VwcG9ydHMgc2VsZWN0b3IoOmhhcyhhKSl7LmJvdHRvbS1uYXYsW2Rh'
    'dGEtdGhlbWU9J2xpZ2h0J10gLmJvdHRvbS1uYXZ7bGVmdDoxMnB4O3JpZ2h0OjEycHg7Ym90dG9tOmNhbGMoMTBweCArIGVudihz'
    'YWZlLWFyZWEtaW5zZXQtYm90dG9tKSk7aGVpZ2h0OjY2cHg7cGFkZGluZzowO2JvcmRlcjoxcHggc29saWQgdmFyKC0tYm9yZGVy'
    'KTtib3JkZXItcmFkaXVzOjI0cHg7YmFja2dyb3VuZDp2YXIoLS1jYXJkKSAhaW1wb3J0YW50O2JveC1zaGFkb3c6MCAxMHB4IDI4'
    'cHggcmdiYSgwLDAsMCwuMyk7b3ZlcmZsb3c6aGlkZGVufS5ib3R0b20tbmF2OjphZnRlcntjb250ZW50OicnO3Bvc2l0aW9uOmFi'
    'c29sdXRlO3BvaW50ZXItZXZlbnRzOm5vbmU7dG9wOjA7Ym90dG9tOjA7d2lkdGg6NDAlO2xlZnQ6LTUwJTtiYWNrZ3JvdW5kOmxp'
    'bmVhci1ncmFkaWVudCgxMDBkZWcsdHJhbnNwYXJlbnQscmdiYSgyNTUsMjU1LDI1NSwuMTYpLHRyYW5zcGFyZW50KTt0cmFuc2Zv'
    'cm06c2tld1goLTIwZGVnKTthbmltYXRpb246YW5TaGluZSA0LjVzIGVhc2UtaW4tb3V0IGluZmluaXRlfUBrZXlmcmFtZXMgYW5T'
    'aGluZXswJSw1NSV7bGVmdDotNTAlfTEwMCV7bGVmdDoxMzAlfX1odG1sIC5ib3R0b20tbmF2IGF7cG9zaXRpb246cmVsYXRpdmU7'
    'ei1pbmRleDoxO2NvbG9yOnZhcigtLW11dGVkKTtmb250LXdlaWdodDo3MDA7bWluLXdpZHRoOjB9aHRtbCAuYm90dG9tLW5hdiBh'
    'LmFjdGl2ZXtjb2xvcjp2YXIoLS1wcmltYXJ5Mil9aHRtbCAuYm90dG9tLW5hdiBhLmFjdGl2ZSBzdmd7ZmlsdGVyOmRyb3Atc2hh'
    'ZG93KDAgMCA2cHggdmFyKC0tcHJpbWFyeSkpO2FuaW1hdGlvbjpub25lO3RyYW5zZm9ybTp0cmFuc2xhdGVZKC0ycHgpfWh0bWwg'
    'LmJvdHRvbS1uYXYgYS5hY3RpdmU6OmJlZm9yZXtjb250ZW50OicnO3Bvc2l0aW9uOmFic29sdXRlO2JvdHRvbTo3cHg7d2lkdGg6'
    'MjJweDtoZWlnaHQ6M3B4O2JvcmRlci1yYWRpdXM6M3B4O2JhY2tncm91bmQ6dmFyKC0tZ3JhZGllbnQpO2JveC1zaGFkb3c6MCAw'
    'IDEwcHggdmFyKC0tcHJpbWFyeSk7YW5pbWF0aW9uOmFuQmFyIC40NXMgYm90aH1Aa2V5ZnJhbWVzIGFuQmFyezAle3dpZHRoOjB9'
    'MTAwJXt3aWR0aDoyMnB4fX1AbWVkaWEgKHByZWZlcnMtcmVkdWNlZC1tb3Rpb246cmVkdWNlKXsuYm90dG9tLW5hdiwuYm90dG9t'
    'LW5hdjo6YWZ0ZXIsLm5hdiwubmF2OjpiZWZvcmUsLm5hdjo6YWZ0ZXJ7YW5pbWF0aW9uOm5vbmUgIWltcG9ydGFudH19fSIpLCAo'
    'J2FuX2dyYWRib3JkZXInLCAn2KXYt9in2LEg2YXYqtit2LHZgycsICdAc3VwcG9ydHMgc2VsZWN0b3IoOmhhcyhhKSl7aHRtbCAu'
    'Ym90dG9tLW5hdi5ib3R0b20tbmF2e2xlZnQ6MTJweDtyaWdodDoxMnB4O2JvdHRvbTpjYWxjKDEwcHggKyBlbnYoc2FmZS1hcmVh'
    'LWluc2V0LWJvdHRvbSkpO2hlaWdodDo2NnB4O3BhZGRpbmc6MDtib3JkZXI6MnB4IHNvbGlkIHRyYW5zcGFyZW50O2JvcmRlci1y'
    'YWRpdXM6MjZweDtiYWNrZ3JvdW5kOmxpbmVhci1ncmFkaWVudCh2YXIoLS1jYXJkKSx2YXIoLS1jYXJkKSkgcGFkZGluZy1ib3gs'
    'bGluZWFyLWdyYWRpZW50KDkwZGVnLHZhcigtLXByaW1hcnkpLCMwNmI2ZDQsdmFyKC0tcHJpbWFyeTIpLHZhcigtLXByaW1hcnkp'
    'LCMwNmI2ZDQsdmFyKC0tcHJpbWFyeTIpLHZhcigtLXByaW1hcnkpKSBib3JkZXItYm94O2JhY2tncm91bmQtc2l6ZToxMDAlIDEw'
    'MCUsMjAwJSAxMDAlO2JveC1zaGFkb3c6MCAxMHB4IDI4cHggcmdiYSgwLDAsMCwuMyk7YW5pbWF0aW9uOmFuQmQgNHMgbGluZWFy'
    'IGluZmluaXRlfUBrZXlmcmFtZXMgYW5CZHt0b3tiYWNrZ3JvdW5kLXBvc2l0aW9uOjAgMCwxMDAlIDB9fWh0bWwgLmJvdHRvbS1u'
    'YXYgYXtjb2xvcjp2YXIoLS1tdXRlZCk7Zm9udC13ZWlnaHQ6NzAwO21pbi13aWR0aDowfWh0bWwgLmJvdHRvbS1uYXYgYS5hY3Rp'
    'dmV7Y29sb3I6dmFyKC0tcHJpbWFyeTIpfWh0bWwgLmJvdHRvbS1uYXYgYS5hY3RpdmUgc3Zne2ZpbHRlcjpkcm9wLXNoYWRvdygw'
    'IDAgN3B4IHZhcigtLXByaW1hcnkpKTt0cmFuc2Zvcm06dHJhbnNsYXRlWSgtMnB4KTthbmltYXRpb246YW5KdW1wMiAuNXMgY3Vi'
    'aWMtYmV6aWVyKC4zNCwxLjU2LC42NCwxKSBib3RofUBrZXlmcmFtZXMgYW5KdW1wMnswJXt0cmFuc2Zvcm06dHJhbnNsYXRlWSg0'
    'cHgpIHNjYWxlKC44KX0xMDAle3RyYW5zZm9ybTp0cmFuc2xhdGVZKC0ycHgpIHNjYWxlKDEpfX1AbWVkaWEgKHByZWZlcnMtcmVk'
    'dWNlZC1tb3Rpb246cmVkdWNlKXsuYm90dG9tLW5hdiwuYm90dG9tLW5hdjo6YWZ0ZXIsLm5hdiwubmF2OjpiZWZvcmUsLm5hdjo6'
    'YWZ0ZXJ7YW5pbWF0aW9uOm5vbmUgIWltcG9ydGFudH19fScpXQpUT1BfU1RZTEVTID0gWygndHBfZ2xhc3MnLCAn2LLYrNin2Kwg'
    '2LnYp9im2YUnLCAiLm5hdnt0b3A6OHB4O21hcmdpbjo4cHggMTJweCAwO3BhZGRpbmc6MTBweCAxNHB4O2JvcmRlcjoxcHggc29s'
    'aWQgcmdiYSgyNTUsMjU1LDI1NSwuMik7Ym9yZGVyLXJhZGl1czoyNnB4O2JhY2tncm91bmQ6cmdiYSgyMCwyNiw0MywuNjIpOy13'
    'ZWJraXQtYmFja2Ryb3AtZmlsdGVyOmJsdXIoMThweCk7YmFja2Ryb3AtZmlsdGVyOmJsdXIoMThweCk7Ym94LXNoYWRvdzowIDEw'
    'cHggMjhweCByZ2JhKDAsMCwwLC4zKX1bZGF0YS10aGVtZT0nbGlnaHQnXSAubmF2e2JhY2tncm91bmQ6cmdiYSgyNTUsMjU1LDI1'
    'NSwuNzUpO2JvcmRlci1jb2xvcjpyZ2JhKDAsMCwwLC4wOCl9Lm5hdiAuYnJhbmQtdGV4dHt3aGl0ZS1zcGFjZTpub3dyYXB9Iiks'
    'ICgndHBfbGluZScsICfYrti3INmF2KrYr9ix2KwnLCAnLm5hdntib3JkZXItYm90dG9tOjA7YmFja2dyb3VuZDp2YXIoLS1jYXJk'
    'KX0ubmF2OjphZnRlcntjb250ZW50OiIiO3Bvc2l0aW9uOmFic29sdXRlO2xlZnQ6MDtyaWdodDowO2JvdHRvbTowO2hlaWdodDoz'
    'cHg7YmFja2dyb3VuZDp2YXIoLS1ncmFkaWVudCx2YXIoLS1wcmltYXJ5KSk7cG9pbnRlci1ldmVudHM6bm9uZX0ubmF2IC5icmFu'
    'ZC10ZXh0e3doaXRlLXNwYWNlOm5vd3JhcH0nKSwgKCd0cF9jdXJ2ZScsICfZhdmG2K3ZhtmKJywgJy5uYXZ7Ym9yZGVyLXJhZGl1'
    'czowIDAgMjZweCAyNnB4O2JhY2tncm91bmQ6dmFyKC0tY2FyZCk7Ym9yZGVyLWJvdHRvbToycHggc29saWQgdmFyKC0tcHJpbWFy'
    'eSk7Ym94LXNoYWRvdzowIDhweCAyNHB4IHJnYmEoMCwwLDAsLjM1KX0ubmF2IC5icmFuZC10ZXh0e3doaXRlLXNwYWNlOm5vd3Jh'
    'cH0nKSwgKCd0cF9jYXJkJywgJ9io2LfYp9mC2Kkg2LnYp9im2YXYqScsICcubmF2e3RvcDo4cHg7bWFyZ2luOjhweCAxMHB4IDA7'
    'cGFkZGluZzoxMHB4IDE0cHg7Ym9yZGVyOjFweCBzb2xpZCB2YXIoLS1ib3JkZXIpO2JvcmRlci1yYWRpdXM6MThweDtiYWNrZ3Jv'
    'dW5kOnZhcigtLWNhcmQpO2JveC1zaGFkb3c6MCA2cHggMjBweCByZ2JhKDAsMCwwLC4yOCl9Lm5hdiAuYnJhbmQtdGV4dHt3aGl0'
    'ZS1zcGFjZTpub3dyYXB9JyksICgndHBfdGludCcsICfYqtiv2LHYrCDZh9in2K/YpicsICcubmF2e2JhY2tncm91bmQ6dmFyKC0t'
    'Y2FyZCk7Ym9yZGVyLWJvdHRvbToxcHggc29saWQgdmFyKC0tcHJpbWFyeSk7Ym94LXNoYWRvdzowIDRweCAxOHB4IHJnYmEoMCww'
    'LDAsLjMpO292ZXJmbG93OmhpZGRlbn0ubmF2OjpiZWZvcmV7Y29udGVudDoiIjtwb3NpdGlvbjphYnNvbHV0ZTtsZWZ0OjA7cmln'
    'aHQ6MDt0b3A6MDtib3R0b206MDtiYWNrZ3JvdW5kOnZhcigtLWdyYWRpZW50LHZhcigtLXByaW1hcnkpKTtvcGFjaXR5Oi4xNjtw'
    'b2ludGVyLWV2ZW50czpub25lfS5uYXYgLmJyYW5kLXRleHR7d2hpdGUtc3BhY2U6bm93cmFwfScpLCAoJ3RwX2lzbGFuZCcsICfY'
    'rNiy2YrYsdipJywgJy5uYXZ7dG9wOjhweDttYXJnaW46OHB4IDEycHggMDtwYWRkaW5nOjlweCAxNnB4O2JvcmRlcjoycHggc29s'
    'aWQgdHJhbnNwYXJlbnQ7Ym9yZGVyLXJhZGl1czozMHB4O2JhY2tncm91bmQ6bGluZWFyLWdyYWRpZW50KHZhcigtLWNhcmQpLHZh'
    'cigtLWNhcmQpKSBwYWRkaW5nLWJveCx2YXIoLS1ncmFkaWVudCxsaW5lYXItZ3JhZGllbnQoMTM1ZGVnLCM2MzY2ZjEsIzA2YjZk'
    'NCkpIGJvcmRlci1ib3g7Ym94LXNoYWRvdzowIDEwcHggMjhweCByZ2JhKDAsMCwwLC4zNSl9Lm5hdiAuYnJhbmQtdGV4dHt3aGl0'
    'ZS1zcGFjZTpub3dyYXB9JyksICgndHBfYXVyb3JhJywgJ9i02YHZgiDZhtin2LnZhScsICcubmF2e2JhY2tncm91bmQ6dmFyKC0t'
    'Y2FyZCk7Ym9yZGVyLWJvdHRvbToxcHggc29saWQgdmFyKC0tYm9yZGVyKTtvdmVyZmxvdzpoaWRkZW59Lm5hdjo6YmVmb3Jle2Nv'
    'bnRlbnQ6IiI7cG9zaXRpb246YWJzb2x1dGU7bGVmdDowO3JpZ2h0OjA7dG9wOjA7Ym90dG9tOjA7cG9pbnRlci1ldmVudHM6bm9u'
    'ZTtiYWNrZ3JvdW5kOnJhZGlhbC1ncmFkaWVudChjaXJjbGUgYXQgMCAwLHZhcigtLWcxLCM2MzY2ZjEpLHRyYW5zcGFyZW50IDU1'
    'JSkscmFkaWFsLWdyYWRpZW50KGNpcmNsZSBhdCAxMDAlIDEwMCUsdmFyKC0tZzMsIzA2YjZkNCksdHJhbnNwYXJlbnQgNTUlKTtv'
    'cGFjaXR5Oi4zfS5uYXYgLmJyYW5kLXRleHR7d2hpdGUtc3BhY2U6bm93cmFwfScpLCAoJ3RwX25lb25saW5lJywgJ9iu2Lcg2YXY'
    'qtmI2YfYrCcsICcubmF2e2JvcmRlci1ib3R0b206MDtiYWNrZ3JvdW5kOnZhcigtLWNhcmQpfS5uYXY6OmFmdGVye2NvbnRlbnQ6'
    'IiI7cG9zaXRpb246YWJzb2x1dGU7bGVmdDo4JTtyaWdodDo4JTtib3R0b206MDtoZWlnaHQ6MnB4O2JvcmRlci1yYWRpdXM6MnB4'
    'O2JhY2tncm91bmQ6dmFyKC0tZ3JhZGllbnQsdmFyKC0tcHJpbWFyeSkpO2JveC1zaGFkb3c6MCAwIDE0cHggMnB4IHZhcigtLXBy'
    'aW1hcnkpO3BvaW50ZXItZXZlbnRzOm5vbmV9Lm5hdiAuYnJhbmQtdGV4dHt3aGl0ZS1zcGFjZTpub3dyYXB9JyksICgndHBfY2xl'
    'YXInLCAn2LTZgdin2YEg2LnYtdix2YonLCAiLm5hdntiYWNrZ3JvdW5kOnJnYmEoMTUsMTUsMjYsLjM1KTstd2Via2l0LWJhY2tk'
    'cm9wLWZpbHRlcjpibHVyKDE2cHgpIHNhdHVyYXRlKDEuNSk7YmFja2Ryb3AtZmlsdGVyOmJsdXIoMTZweCkgc2F0dXJhdGUoMS41'
    'KTtib3JkZXItYm90dG9tOjFweCBzb2xpZCByZ2JhKDI1NSwyNTUsMjU1LC4wOCl9W2RhdGEtdGhlbWU9J2xpZ2h0J10gLm5hdnti'
    'YWNrZ3JvdW5kOnJnYmEoMjU1LDI1NSwyNTUsLjU1KTtib3JkZXItYm90dG9tLWNvbG9yOnJnYmEoMCwwLDAsLjA2KX0ubmF2IC5i'
    'cmFuZC10ZXh0e3doaXRlLXNwYWNlOm5vd3JhcDtiYWNrZ3JvdW5kOnZhcigtLWdyYWRpZW50LGxpbmVhci1ncmFkaWVudCg5MGRl'
    'ZywjNjM2NmYxLCMwNmI2ZDQpKTstd2Via2l0LWJhY2tncm91bmQtY2xpcDp0ZXh0O2JhY2tncm91bmQtY2xpcDp0ZXh0Oy13ZWJr'
    'aXQtdGV4dC1maWxsLWNvbG9yOnRyYW5zcGFyZW50fSIpLCAoJ3RwX3BpbGxzb2Z0JywgJ9mD2KjYs9mI2YTYqSDZhtin2LnZhdip'
    'JywgJy5uYXZ7dG9wOjhweDttYXJnaW46OHB4IDE0cHggMDtwYWRkaW5nOjEwcHggMTZweDtib3JkZXI6MDtib3JkZXItcmFkaXVz'
    'Ojk5OXB4O2JhY2tncm91bmQ6dmFyKC0tY2FyZCk7Ym94LXNoYWRvdzo2cHggNnB4IDE2cHggcmdiYSgwLDAsMCwuMzUpLC0zcHgg'
    'LTNweCAxMHB4IHJnYmEoMjU1LDI1NSwyNTUsLjA0KX0ubmF2IC5icmFuZC10ZXh0e3doaXRlLXNwYWNlOm5vd3JhcH0nKSwgKCdh'
    'dF9mbG93JywgJ9iu2Lcg2YXYqtiv2YHZgicsICJodG1sIC5uYXYubmF2e3RvcDowO3BhZGRpbmc6MTJweCAxNnB4O2JvcmRlcjow'
    'O2JvcmRlci1ib3R0b206MXB4IHNvbGlkIHZhcigtLWJvcmRlcik7YmFja2dyb3VuZDp2YXIoLS1jYXJkKTtib3gtc2hhZG93OjAg'
    'NnB4IDIwcHggcmdiYSgwLDAsMCwuMjIpfS5uYXY6OmFmdGVye2NvbnRlbnQ6Jyc7cG9zaXRpb246YWJzb2x1dGU7cG9pbnRlci1l'
    'dmVudHM6bm9uZTtsZWZ0OjA7cmlnaHQ6MDtib3R0b206LTFweDtoZWlnaHQ6MnB4O2JhY2tncm91bmQ6bGluZWFyLWdyYWRpZW50'
    'KDkwZGVnLHZhcigtLXByaW1hcnkpLCMwNmI2ZDQsdmFyKC0tcHJpbWFyeTIpLHZhcigtLXByaW1hcnkpLCMwNmI2ZDQsdmFyKC0t'
    'cHJpbWFyeTIpLHZhcigtLXByaW1hcnkpKTtiYWNrZ3JvdW5kLXNpemU6MjAwJSAxMDAlO2FuaW1hdGlvbjphbkZsb3cgM3MgbGlu'
    'ZWFyIGluZmluaXRlfUBrZXlmcmFtZXMgYW5GbG93e3Rve2JhY2tncm91bmQtcG9zaXRpb246MTAwJSAwfX0ubmF2IC5icmFuZC10'
    'ZXh0e3doaXRlLXNwYWNlOm5vd3JhcH1AbWVkaWEgKHByZWZlcnMtcmVkdWNlZC1tb3Rpb246cmVkdWNlKXsuYm90dG9tLW5hdiwu'
    'Ym90dG9tLW5hdjo6YWZ0ZXIsLm5hdiwubmF2OjpiZWZvcmUsLm5hdjo6YWZ0ZXJ7YW5pbWF0aW9uOm5vbmUgIWltcG9ydGFudH19'
    'IiksICgnYXRfZ3JhZGJvcmRlcicsICfYpdi32KfYsSDZhdiq2K3YsdmDJywgJ2h0bWwgLm5hdi5uYXZ7dG9wOjhweDttYXJnaW46'
    'OHB4IDEycHggMDtwYWRkaW5nOjEwcHggMTRweDtib3JkZXI6MnB4IHNvbGlkIHRyYW5zcGFyZW50O2JvcmRlci1yYWRpdXM6MjRw'
    'eDtiYWNrZ3JvdW5kOmxpbmVhci1ncmFkaWVudCh2YXIoLS1jYXJkKSx2YXIoLS1jYXJkKSkgcGFkZGluZy1ib3gsbGluZWFyLWdy'
    'YWRpZW50KDkwZGVnLHZhcigtLXByaW1hcnkpLCMwNmI2ZDQsdmFyKC0tcHJpbWFyeTIpLHZhcigtLXByaW1hcnkpLCMwNmI2ZDQs'
    'dmFyKC0tcHJpbWFyeTIpLHZhcigtLXByaW1hcnkpKSBib3JkZXItYm94O2JhY2tncm91bmQtc2l6ZToxMDAlIDEwMCUsMjAwJSAx'
    'MDAlO2JveC1zaGFkb3c6MCA4cHggMjJweCByZ2JhKDAsMCwwLC4yOCk7YW5pbWF0aW9uOmFuQmQgNHMgbGluZWFyIGluZmluaXRl'
    'fUBrZXlmcmFtZXMgYW5CZHt0b3tiYWNrZ3JvdW5kLXBvc2l0aW9uOjAgMCwxMDAlIDB9fS5uYXYgLmJyYW5kLXRleHR7d2hpdGUt'
    'c3BhY2U6bm93cmFwfUBtZWRpYSAocHJlZmVycy1yZWR1Y2VkLW1vdGlvbjpyZWR1Y2Upey5ib3R0b20tbmF2LC5ib3R0b20tbmF2'
    'OjphZnRlciwubmF2LC5uYXY6OmJlZm9yZSwubmF2OjphZnRlcnthbmltYXRpb246bm9uZSAhaW1wb3J0YW50fX0nKSwgKCdhdF9z'
    'aGluZScsICfZhNmF2LnYp9mGINiy2KzYp9is2YonLCAiaHRtbCAubmF2Lm5hdnt0b3A6OHB4O21hcmdpbjo4cHggMTJweCAwO3Bh'
    'ZGRpbmc6MTBweCAxNHB4O2JvcmRlcjoxcHggc29saWQgcmdiYSgyNTUsMjU1LDI1NSwuMik7Ym9yZGVyLXJhZGl1czoyNnB4O292'
    'ZXJmbG93OmhpZGRlbjtiYWNrZ3JvdW5kOnJnYmEoMjAsMjYsNDMsLjYyKTstd2Via2l0LWJhY2tkcm9wLWZpbHRlcjpibHVyKDE4'
    'cHgpO2JhY2tkcm9wLWZpbHRlcjpibHVyKDE4cHgpO2JveC1zaGFkb3c6MCAxMHB4IDI4cHggcmdiYSgwLDAsMCwuMyl9W2RhdGEt'
    'dGhlbWU9J2xpZ2h0J10gLm5hdi5uYXZ7YmFja2dyb3VuZDpyZ2JhKDI1NSwyNTUsMjU1LC43NSk7Ym9yZGVyLWNvbG9yOnJnYmEo'
    'MCwwLDAsLjA4KX0ubmF2OjphZnRlcntjb250ZW50OicnO3Bvc2l0aW9uOmFic29sdXRlO3BvaW50ZXItZXZlbnRzOm5vbmU7dG9w'
    'OjA7Ym90dG9tOjA7d2lkdGg6MzUlO2xlZnQ6LTUwJTtiYWNrZ3JvdW5kOmxpbmVhci1ncmFkaWVudCgxMDBkZWcsdHJhbnNwYXJl'
    'bnQscmdiYSgyNTUsMjU1LDI1NSwuMTgpLHRyYW5zcGFyZW50KTt0cmFuc2Zvcm06c2tld1goLTIwZGVnKTthbmltYXRpb246YW5T'
    'aGluZSA1cyBlYXNlLWluLW91dCBpbmZpbml0ZX1Aa2V5ZnJhbWVzIGFuU2hpbmV7MCUsNTUle2xlZnQ6LTUwJX0xMDAle2xlZnQ6'
    'MTMwJX19Lm5hdiAuYnJhbmQtdGV4dHt3aGl0ZS1zcGFjZTpub3dyYXB9QG1lZGlhIChwcmVmZXJzLXJlZHVjZWQtbW90aW9uOnJl'
    'ZHVjZSl7LmJvdHRvbS1uYXYsLmJvdHRvbS1uYXY6OmFmdGVyLC5uYXYsLm5hdjo6YmVmb3JlLC5uYXY6OmFmdGVye2FuaW1hdGlv'
    'bjpub25lICFpbXBvcnRhbnR9fSIpLCAoJ2F0X2F1cm9yYScsICfYtNmB2YIg2YXYqtit2LHZgycsICJodG1sIC5uYXYubmF2e3Rv'
    'cDo4cHg7bWFyZ2luOjhweCAxMnB4IDA7cGFkZGluZzoxMHB4IDE0cHg7Ym9yZGVyOjFweCBzb2xpZCB2YXIoLS1ib3JkZXIpO2Jv'
    'cmRlci1yYWRpdXM6MjJweDtiYWNrZ3JvdW5kOnZhcigtLWNhcmQpO2JveC1zaGFkb3c6MCA4cHggMjJweCByZ2JhKDAsMCwwLC4y'
    'NSl9Lm5hdjo6YmVmb3Jle2NvbnRlbnQ6Jyc7cG9zaXRpb246YWJzb2x1dGU7aW5zZXQ6MDt6LWluZGV4Oi0xO3BvaW50ZXItZXZl'
    'bnRzOm5vbmU7Ym9yZGVyLXJhZGl1czppbmhlcml0O2JhY2tncm91bmQ6bGluZWFyLWdyYWRpZW50KDExMGRlZyxyZ2JhKDk5LDEw'
    'MiwyNDEsLjM4KSxyZ2JhKDYsMTgyLDIxMiwuMykscmdiYSgyMzYsNzIsMTUzLC4zKSxyZ2JhKDk5LDEwMiwyNDEsLjM4KSk7YmFj'
    'a2dyb3VuZC1zaXplOjMwMCUgMTAwJTthbmltYXRpb246YW5BdXIgOHMgZWFzZS1pbi1vdXQgaW5maW5pdGUgYWx0ZXJuYXRlfUBr'
    'ZXlmcmFtZXMgYW5BdXJ7dG97YmFja2dyb3VuZC1wb3NpdGlvbjoxMDAlIDB9fS5uYXYgLmJyYW5kLXRleHR7d2hpdGUtc3BhY2U6'
    'bm93cmFwfUBtZWRpYSAocHJlZmVycy1yZWR1Y2VkLW1vdGlvbjpyZWR1Y2Upey5ib3R0b20tbmF2LC5ib3R0b20tbmF2OjphZnRl'
    'ciwubmF2LC5uYXY6OmJlZm9yZSwubmF2OjphZnRlcnthbmltYXRpb246bm9uZSAhaW1wb3J0YW50fX0iKSwgKCdhdF9uZW9uJywg'
    'J9mG2YrZiNmGINmG2KfYqNi2JywgJ2h0bWwgLm5hdi5uYXZ7dG9wOjhweDttYXJnaW46OHB4IDEycHggMDtwYWRkaW5nOjEwcHgg'
    'MTRweDtib3JkZXI6MXB4IHNvbGlkIHZhcigtLXByaW1hcnkpO2JvcmRlci1yYWRpdXM6MjBweDtiYWNrZ3JvdW5kOnZhcigtLWNh'
    'cmQpO2FuaW1hdGlvbjphblB1bHNlIDNzIGVhc2UtaW4tb3V0IGluZmluaXRlfUBrZXlmcmFtZXMgYW5QdWxzZXswJSwxMDAle2Jv'
    'eC1zaGFkb3c6MCAwIDZweCByZ2JhKDk5LDEwMiwyNDEsLjM1KSxpbnNldCAwIDAgOHB4IHJnYmEoOTksMTAyLDI0MSwuMTIpfTUw'
    'JXtib3gtc2hhZG93OjAgMCAxOHB4IHJnYmEoOTksMTAyLDI0MSwuNzUpLGluc2V0IDAgMCAxNHB4IHJnYmEoOTksMTAyLDI0MSwu'
    'MjUpfX0ubmF2IC5icmFuZC10ZXh0e3doaXRlLXNwYWNlOm5vd3JhcH1AbWVkaWEgKHByZWZlcnMtcmVkdWNlZC1tb3Rpb246cmVk'
    'dWNlKXsuYm90dG9tLW5hdiwuYm90dG9tLW5hdjo6YWZ0ZXIsLm5hdiwubmF2OjpiZWZvcmUsLm5hdjo6YWZ0ZXJ7YW5pbWF0aW9u'
    'Om5vbmUgIWltcG9ydGFudH19JyldCgoKZGVmIHJlZ2lzdGVyKGFwcCwgZGIsIGdldF9zZXR0aW5nLCBzZXRfc2V0dGluZywgYWRt'
    'aW5fcmVxdWlyZWQsIHBhZ2UsIGVzYywgaXNfYWRtaW4sIGN1cnJlbnRfdXNlciwgYXVkaXQ9Tm9uZSwgbG9nPU5vbmUpOgogICAg'
    'ZnJvbSBmbGFzayBpbXBvcnQgcmVxdWVzdCwganNvbmlmeSwgcmVkaXJlY3QsIGZsYXNoLCBSZXNwb25zZQoKICAgIGNhY2hlID0g'
    'eyJ0IjogMCwgImNzcyI6ICIifQoKICAgIGRlZiBsb2FkX2NmZyhrZXk9Q0ZHX0tFWSk6CiAgICAgICAgdHJ5OgogICAgICAgICAg'
    'ICByZXR1cm4gY2xlYW5fY2ZnKGpzb24ubG9hZHMoZ2V0X3NldHRpbmcoa2V5LCAiIikgb3IgInt9IikpCiAgICAgICAgZXhjZXB0'
    'IEV4Y2VwdGlvbjoKICAgICAgICAgICAgcmV0dXJuIHt9CgogICAgZGVmIHB1Ymxpc2hlZF9jc3MoKToKICAgICAgICBub3cgPSB0'
    'aW1lLnRpbWUoKQogICAgICAgIGlmIG5vdyAtIGNhY2hlWyJ0Il0gPiA1OgogICAgICAgICAgICB0cnk6CiAgICAgICAgICAgICAg'
    'ICBjYWNoZVsiY3NzIl0gPSBidWlsZF9jc3MobG9hZF9jZmcoKSkKICAgICAgICAgICAgZXhjZXB0IEV4Y2VwdGlvbjoKICAgICAg'
    'ICAgICAgICAgIGNhY2hlWyJjc3MiXSA9ICIiCiAgICAgICAgICAgIGNhY2hlWyJ0Il0gPSBub3cKICAgICAgICByZXR1cm4gY2Fj'
    'aGVbImNzcyJdCgogICAgIyAtLS0tLS0tLS0tINit2YLZhiBDU1Mg2KfZhNmF2YbYtNmI2LEg2YHZiiDZg9mEINi12YHYrdin2Kog'
    'SFRNTCAtLS0tLS0tLS0tCiAgICBAYXBwLmFmdGVyX3JlcXVlc3QKICAgIGRlZiBfZGVzaWduZXJfaW5qZWN0KHJlc3ApOgogICAg'
    'ICAgIHRyeToKICAgICAgICAgICAgaWYgcmVzcC5kaXJlY3RfcGFzc3Rocm91Z2ggb3IgcmVzcC5zdGF0dXNfY29kZSAhPSAyMDA6'
    'CiAgICAgICAgICAgICAgICByZXR1cm4gcmVzcAogICAgICAgICAgICBpZiBub3QgKHJlc3AubWltZXR5cGUgb3IgIiIpLnN0YXJ0'
    'c3dpdGgoInRleHQvaHRtbCIpOgogICAgICAgICAgICAgICAgcmV0dXJuIHJlc3AKICAgICAgICAgICAgY3NzID0gcHVibGlzaGVk'
    'X2NzcygpCiAgICAgICAgICAgIGlmIG5vdCBjc3M6CiAgICAgICAgICAgICAgICByZXR1cm4gcmVzcAogICAgICAgICAgICBib2R5'
    'ID0gcmVzcC5nZXRfZGF0YShhc190ZXh0PVRydWUpCiAgICAgICAgICAgIGlmICI8L2hlYWQ+IiBub3QgaW4gYm9keToKICAgICAg'
    'ICAgICAgICAgIHJldHVybiByZXNwCiAgICAgICAgICAgIGJvZHkgPSBib2R5LnJlcGxhY2UoIjwvaGVhZD4iLCAnPHN0eWxlIGlk'
    'PSJkei1wdWJsaXNoZWQiPiVzPC9zdHlsZT48L2hlYWQ+JyAlIGNzcywgMSkKICAgICAgICAgICAgcmVzcC5zZXRfZGF0YShib2R5'
    'KQogICAgICAgIGV4Y2VwdCBFeGNlcHRpb246CiAgICAgICAgICAgIGlmIGxvZzoKICAgICAgICAgICAgICAgIGxvZy5leGNlcHRp'
    'b24oImRlc2lnbmVyIGluamVjdCBmYWlsZWQiKQogICAgICAgIHJldHVybiByZXNwCgogICAgZGVmIHNhbWVfb3JpZ2luKCk6CiAg'
    'ICAgICAgbyA9IHJlcXVlc3QuaGVhZGVycy5nZXQoIk9yaWdpbiIpCiAgICAgICAgcmV0dXJuIChub3Qgbykgb3Igby5zcGxpdCgi'
    'Oi8vIiwgMSlbLTFdID09IHJlcXVlc3QuaG9zdAoKICAgICMgLS0tLS0tLS0tLSBBUEkgLS0tLS0tLS0tLQogICAgQGFwcC5yb3V0'
    'ZSgiL2FkbWluL2Rlc2lnbmVyL2NzcyIsIG1ldGhvZHM9WyJQT1NUIl0pCiAgICBAYWRtaW5fcmVxdWlyZWQKICAgIGRlZiBkZXNp'
    'Z25lcl9jc3MoKToKICAgICAgICBpZiBub3Qgc2FtZV9vcmlnaW4oKToKICAgICAgICAgICAgcmV0dXJuIGpzb25pZnkob2s9RmFs'
    'c2UpLCA0MDMKICAgICAgICBkYXRhID0gcmVxdWVzdC5nZXRfanNvbihzaWxlbnQ9VHJ1ZSkgb3Ige30KICAgICAgICByZXR1cm4g'
    'anNvbmlmeShvaz1UcnVlLCBjc3M9YnVpbGRfY3NzKGRhdGEpKQoKICAgIEBhcHAucm91dGUoIi9hZG1pbi9kZXNpZ25lci9zYXZl'
    'IiwgbWV0aG9kcz1bIlBPU1QiXSkKICAgIEBhZG1pbl9yZXF1aXJlZAogICAgZGVmIGRlc2lnbmVyX3NhdmUoKToKICAgICAgICBp'
    'ZiBub3Qgc2FtZV9vcmlnaW4oKToKICAgICAgICAgICAgcmV0dXJuIGpzb25pZnkob2s9RmFsc2UsIGVycm9yPSJvcmlnaW4iKSwg'
    'NDAzCiAgICAgICAgZGF0YSA9IHJlcXVlc3QuZ2V0X2pzb24oc2lsZW50PVRydWUpIG9yIHt9CiAgICAgICAgY2ZnID0gY2xlYW5f'
    'Y2ZnKGRhdGEpCiAgICAgICAgb2xkID0gZ2V0X3NldHRpbmcoQ0ZHX0tFWSwgIiIpCiAgICAgICAgaWYgb2xkOgogICAgICAgICAg'
    'ICBzZXRfc2V0dGluZyhQUkVWX0tFWSwgb2xkKQogICAgICAgIHNldF9zZXR0aW5nKENGR19LRVksIGpzb24uZHVtcHMoY2ZnLCBl'
    'bnN1cmVfYXNjaWk9RmFsc2UpKQogICAgICAgIGNhY2hlWyJ0Il0gPSAwCiAgICAgICAgaWYgYXVkaXQ6CiAgICAgICAgICAgIHRy'
    'eToKICAgICAgICAgICAgICAgIGF1ZGl0KCJkZXNpZ25lcl9zYXZlIiwgItiq2K3Yr9mK2Ksg2KrYtdmF2YrZhSDYp9mE2YXZiNmC'
    '2LkiKQogICAgICAgICAgICBleGNlcHQgRXhjZXB0aW9uOgogICAgICAgICAgICAgICAgcGFzcwogICAgICAgIHJldHVybiBqc29u'
    'aWZ5KG9rPVRydWUsIHNhdmVkPWxlbihjZmcpKQoKICAgIEBhcHAucm91dGUoIi9hZG1pbi9kZXNpZ25lci9yZXNldCIsIG1ldGhv'
    'ZHM9WyJQT1NUIl0pCiAgICBAYWRtaW5fcmVxdWlyZWQKICAgIGRlZiBkZXNpZ25lcl9yZXNldCgpOgogICAgICAgIGlmIG5vdCBz'
    'YW1lX29yaWdpbigpOgogICAgICAgICAgICByZXR1cm4ganNvbmlmeShvaz1GYWxzZSksIDQwMwogICAgICAgIG9sZCA9IGdldF9z'
    'ZXR0aW5nKENGR19LRVksICIiKQogICAgICAgIGlmIG9sZDoKICAgICAgICAgICAgc2V0X3NldHRpbmcoUFJFVl9LRVksIG9sZCkK'
    'ICAgICAgICBzZXRfc2V0dGluZyhDRkdfS0VZLCAie30iKQogICAgICAgIGNhY2hlWyJ0Il0gPSAwCiAgICAgICAgcmV0dXJuIGpz'
    'b25pZnkob2s9VHJ1ZSkKCiAgICBAYXBwLnJvdXRlKCIvYWRtaW4vZGVzaWduZXIvdW5kbyIsIG1ldGhvZHM9WyJQT1NUIl0pCiAg'
    'ICBAYWRtaW5fcmVxdWlyZWQKICAgIGRlZiBkZXNpZ25lcl91bmRvKCk6CiAgICAgICAgaWYgbm90IHNhbWVfb3JpZ2luKCk6CiAg'
    'ICAgICAgICAgIHJldHVybiBqc29uaWZ5KG9rPUZhbHNlKSwgNDAzCiAgICAgICAgcHJldiA9IGdldF9zZXR0aW5nKFBSRVZfS0VZ'
    'LCAiIikKICAgICAgICBpZiBub3QgcHJldjoKICAgICAgICAgICAgcmV0dXJuIGpzb25pZnkob2s9RmFsc2UsIGVycm9yPSJub19w'
    'cmV2IikKICAgICAgICBjdXIgPSBnZXRfc2V0dGluZyhDRkdfS0VZLCAiIikKICAgICAgICBzZXRfc2V0dGluZyhDRkdfS0VZLCBw'
    'cmV2KQogICAgICAgIHNldF9zZXR0aW5nKFBSRVZfS0VZLCBjdXIpCiAgICAgICAgY2FjaGVbInQiXSA9IDAKICAgICAgICByZXR1'
    'cm4ganNvbmlmeShvaz1UcnVlKQoKICAgICMgLS0tLS0tLS0tLSDYp9mE2LXZgdit2KkgLS0tLS0tLS0tLQogICAgTEFCRUxTID0g'
    'WwogICAgICAgICgicHJpbWFyeSIsICLYp9mE2YTZiNmGINin2YTYsdim2YrYs9mKIiksICgicHJpbWFyeTIiLCAi2KfZhNmE2YjZ'
    'hiDYp9mE2KvYp9mG2YjZiiIpLAogICAgICAgICgiZzEiLCAi2KrYr9ix2KwgMSIpLCAoImcyIiwgItiq2K/YsdisIDIiKSwgKCJn'
    'MyIsICLYqtiv2LHYrCAzIiksCiAgICAgICAgKCJiZyIsICLYp9mE2K7ZhNmB2YrYqSIpLCAoImJnMiIsICLYrtmE2YHZitipINir'
    '2KfZhtmK2KkiKSwgKCJjYXJkIiwgItin2YTYqNi32KfZgtin2KoiKSwgKCJjYXJkMiIsICLYqNi32KfZgtin2KogMiIpLAogICAg'
    'ICAgICgiYm9yZGVyIiwgItin2YTYrdiv2YjYryIpLCAoInRleHQiLCAi2KfZhNmG2LUiKSwgKCJtdXRlZCIsICLZhti1INiu2KfZ'
    'gdiqIiksCiAgICAgICAgKCJzdWNjZXNzIiwgItmG2KzYp9itIiksICgiZGFuZ2VyIiwgItiu2LfYsSIpLCAoIndhcm4iLCAi2KrZ'
    'htio2YrZhyIpLAogICAgXQogICAgUEFHRVMgPSBbKCIvIiwgItin2YTYsdim2YrYs9mK2KkiKSwgKCIvc3RvcmUiLCAi2KfZhNmF'
    '2KrYrNixIiksICgiL3Byb2ZpbGUiLCAi2K3Ys9in2KjZiiIpLCAoIi9zdXBwb3J0IiwgItin2YTYr9i52YUiKV0KCiAgICBAYXBw'
    'LnJvdXRlKCIvYWRtaW4vZGVzaWduZXIiKQogICAgQGFkbWluX3JlcXVpcmVkCiAgICBkZWYgYWRtaW5fZGVzaWduZXIoKToKICAg'
    'ICAgICBjZmcgPSBsb2FkX2NmZygpCiAgICAgICAgY3VyID0gZGljdChERUZBVUxUUykKICAgICAgICBjdXIudXBkYXRlKGNmZykK'
    'ICAgICAgICByb3dzID0gIiIKICAgICAgICBmb3IgaywgbGFiZWwgaW4gTEFCRUxTOgogICAgICAgICAgICByb3dzICs9ICgKICAg'
    'ICAgICAgICAgICAgICc8bGFiZWwgc3R5bGU9ImRpc3BsYXk6ZmxleDthbGlnbi1pdGVtczpjZW50ZXI7anVzdGlmeS1jb250ZW50'
    'OnNwYWNlLWJldHdlZW47Z2FwOjEwcHg7JwogICAgICAgICAgICAgICAgJ2JhY2tncm91bmQ6dmFyKC0tYmcyKTtib3JkZXI6MXB4'
    'IHNvbGlkIHZhcigtLWJvcmRlcik7Ym9yZGVyLXJhZGl1czoxMnB4O3BhZGRpbmc6OHB4IDEycHgiPicKICAgICAgICAgICAgICAg'
    'ICc8c3BhbiBzdHlsZT0iZm9udC1zaXplOjEzcHgiPiVzPC9zcGFuPicKICAgICAgICAgICAgICAgICc8aW5wdXQgdHlwZT0iY29s'
    'b3IiIGRhdGEtaz0iJXMiIHZhbHVlPSIlcyIgc3R5bGU9IndpZHRoOjQ0cHg7aGVpZ2h0OjM0cHg7Ym9yZGVyOjA7YmFja2dyb3Vu'
    'ZDpub25lIj48L2xhYmVsPicKICAgICAgICAgICAgICAgICUgKGxhYmVsLCBrLCBlc2MoY3VyW2tdKSkKICAgICAgICAgICAgKQog'
    'ICAgICAgIGZvbnRzID0gIiIuam9pbignPG9wdGlvbiB2YWx1ZT0iJXMiJXM+JXM8L29wdGlvbj4nICUgKGYsICIgc2VsZWN0ZWQi'
    'IGlmIGN1clsiZm9udCJdID09IGYgZWxzZSAiIiwgZikgZm9yIGYgaW4gRk9OVFMpCiAgICAgICAgcGFnZXMgPSAiIi5qb2luKCc8'
    'b3B0aW9uIHZhbHVlPSIlcyI+JXM8L29wdGlvbj4nICUgKHAsIG4pIGZvciBwLCBuIGluIFBBR0VTKQogICAgICAgIHByZXNldHNf'
    'aHRtbCA9ICIiLmpvaW4oCiAgICAgICAgICAgICc8YnV0dG9uIHR5cGU9ImJ1dHRvbiIgY2xhc3M9ImR6LXByZXNldCIgZGF0YS1w'
    'PSIlcyIgc3R5bGU9InBhZGRpbmc6MTJweCA2cHg7Ym9yZGVyLXJhZGl1czoxMnB4O2JvcmRlcjoxcHggc29saWQgdmFyKC0tYm9y'
    'ZGVyKTsnCiAgICAgICAgICAgICdiYWNrZ3JvdW5kOmxpbmVhci1ncmFkaWVudCgxMzVkZWcsJXMsJXMsJXMpO2NvbG9yOiNmZmY7'
    'Zm9udC13ZWlnaHQ6ODAwO2ZvbnQtc2l6ZToxMnB4O3RleHQtc2hhZG93OjAgMXB4IDNweCAjMDAwODtjdXJzb3I6cG9pbnRlciI+'
    'JXM8L2J1dHRvbj4nCiAgICAgICAgICAgICUgKGVzYyhwaWQpLCB2WyJnMSJdLCB2WyJnMiJdLCB2WyJnMyJdLCBlc2ModlsibmFt'
    'ZSJdKSkgZm9yIHBpZCwgdiBpbiBQUkVTRVRTLml0ZW1zKCkpCiAgICAgICAgbmF2X2h0bWwgPSAnPGJ1dHRvbiB0eXBlPSJidXR0'
    'b24iIGNsYXNzPSJkei1uYXYiIGRhdGEtbj0ib3JpZyIgc3R5bGU9InBhZGRpbmc6MTJweCA2cHg7Ym9yZGVyLXJhZGl1czoxMnB4'
    'O2JvcmRlcjoxcHggc29saWQgdmFyKC0tYm9yZGVyKTtiYWNrZ3JvdW5kOnZhcigtLWJnMik7Y29sb3I6dmFyKC0tdGV4dCk7Zm9u'
    'dC13ZWlnaHQ6ODAwO2ZvbnQtc2l6ZToxMnB4O2N1cnNvcjpwb2ludGVyIj7Yp9mE2KPYtdmE2Yo8L2J1dHRvbj4nICsgIiIuam9p'
    'bigKICAgICAgICAgICAgJzxidXR0b24gdHlwZT0iYnV0dG9uIiBjbGFzcz0iZHotbmF2IiBkYXRhLW49IiVzIiBzdHlsZT0icGFk'
    'ZGluZzoxMnB4IDZweDtib3JkZXItcmFkaXVzOjEycHg7Ym9yZGVyOjFweCBzb2xpZCB2YXIoLS1ib3JkZXIpO2JhY2tncm91bmQ6'
    'dmFyKC0tY2FyZCk7Y29sb3I6dmFyKC0tdGV4dCk7Zm9udC13ZWlnaHQ6ODAwO2ZvbnQtc2l6ZToxMnB4O2N1cnNvcjpwb2ludGVy'
    'Ij4lczwvYnV0dG9uPicKICAgICAgICAgICAgJSAoaSwgbikgZm9yIGksIG4sIGMgaW4gTkFWX1NUWUxFUykKICAgICAgICB0b3Bf'
    'aHRtbCA9ICc8YnV0dG9uIHR5cGU9ImJ1dHRvbiIgY2xhc3M9ImR6LXRvcCIgZGF0YS1uPSJvcmlnIiBzdHlsZT0icGFkZGluZzox'
    'MnB4IDZweDtib3JkZXItcmFkaXVzOjEycHg7Ym9yZGVyOjFweCBzb2xpZCB2YXIoLS1ib3JkZXIpO2JhY2tncm91bmQ6dmFyKC0t'
    'YmcyKTtjb2xvcjp2YXIoLS10ZXh0KTtmb250LXdlaWdodDo4MDA7Zm9udC1zaXplOjEycHg7Y3Vyc29yOnBvaW50ZXIiPtin2YTY'
    'o9i12YTZijwvYnV0dG9uPicgKyAiIi5qb2luKAogICAgICAgICAgICAnPGJ1dHRvbiB0eXBlPSJidXR0b24iIGNsYXNzPSJkei10'
    'b3AiIGRhdGEtbj0iJXMiIHN0eWxlPSJwYWRkaW5nOjEycHggNnB4O2JvcmRlci1yYWRpdXM6MTJweDtib3JkZXI6MXB4IHNvbGlk'
    'IHZhcigtLWJvcmRlcik7YmFja2dyb3VuZDp2YXIoLS1jYXJkKTtjb2xvcjp2YXIoLS10ZXh0KTtmb250LXdlaWdodDo4MDA7Zm9u'
    'dC1zaXplOjEycHg7Y3Vyc29yOnBvaW50ZXIiPiVzPC9idXR0b24+JwogICAgICAgICAgICAlIChpLCBuKSBmb3IgaSwgbiwgYyBp'
    'biBUT1BfU1RZTEVTKQogICAgICAgIGlucCA9ICJ3aWR0aDoxMDAlO3BhZGRpbmc6MTFweDtiYWNrZ3JvdW5kOnZhcigtLWJnMik7'
    'Y29sb3I6dmFyKC0tdGV4dCk7Ym9yZGVyOjFweCBzb2xpZCB2YXIoLS1ib3JkZXIpO2JvcmRlci1yYWRpdXM6MTBweCIKICAgICAg'
    'ICBib2R5ID0gJycnPGRpdiBjbGFzcz0iY29udGFpbmVyIiBzdHlsZT0ibWF4LXdpZHRoOjkwMHB4Ij4KPGRpdiBjbGFzcz0ic2Vj'
    'dGlvbi10aXRsZSI+2KfYs9iq2YjYr9mK2Ygg2KfZhNiq2LXZhdmK2YU8L2Rpdj4KPGEgaHJlZj0iL2FkbWluIiBjbGFzcz0iYnRu'
    'IGJ0bi1naG9zdCBidG4tc20iIHN0eWxlPSJtYXJnaW4tYm90dG9tOjE0cHgiPtix2KzZiNi5PC9hPgo8ZGl2IGNsYXNzPSJjYXJk'
    'IiBzdHlsZT0icGFkZGluZzoxMnB4O21hcmdpbi1ib3R0b206MTRweCI+CiAgPGRpdiBzdHlsZT0iZGlzcGxheTpmbGV4O2dhcDo4'
    'cHg7bWFyZ2luLWJvdHRvbTo4cHgiPgogICAgPHNlbGVjdCBpZD0iZHpQYWdlIiBzdHlsZT0iJShpbnApcyI+JShwYWdlcylzPC9z'
    'ZWxlY3Q+CiAgICA8YnV0dG9uIGNsYXNzPSJidG4gYnRuLXNtIiBpZD0iZHpSZWxvYWQiIHR5cGU9ImJ1dHRvbiI+2KrYrdiv2YrY'
    'qzwvYnV0dG9uPgogIDwvZGl2PgogIDxpZnJhbWUgaWQ9ImR6RnJhbWUiIHNyYz0iLyIgc3R5bGU9IndpZHRoOjEwMCUlO2hlaWdo'
    'dDozNjBweDtib3JkZXI6MXB4IHNvbGlkIHZhcigtLWJvcmRlcik7Ym9yZGVyLXJhZGl1czoxMnB4O2JhY2tncm91bmQ6IzAwMCI+'
    'PC9pZnJhbWU+CjwvZGl2Pgo8ZGl2IGNsYXNzPSJjYXJkIiBzdHlsZT0icGFkZGluZzoxNHB4O21hcmdpbi1ib3R0b206MTRweCI+'
    'CiAgPGgzIHN0eWxlPSJtYXJnaW4tYm90dG9tOjEwcHgiPtir2YrZhdin2Kog2KzYp9mH2LLYqSAo2YTZhNmF2YjZgti5INmD2KfZ'
    'hdmEKTwvaDM+CiAgPGRpdiBzdHlsZT0iZGlzcGxheTpncmlkO2dyaWQtdGVtcGxhdGUtY29sdW1uczpyZXBlYXQoYXV0by1maXQs'
    'bWlubWF4KDExMHB4LDFmcikpO2dhcDo4cHgiPiUocHJlc2V0c19odG1sKXM8L2Rpdj4KICA8cCBzdHlsZT0iZm9udC1zaXplOjEx'
    'cHg7Y29sb3I6dmFyKC0tbXV0ZWQpO21hcmdpbi10b3A6OHB4Ij7Yp9iu2KrYsSDYq9mK2YXYp9mLINmE2KrYsdin2Ycg2YHZiiDY'
    'p9mE2YXYudin2YrZhtip2Iwg2KvZhSDYp9i22LrYtyDCq9it2YHYuCDZiNmG2LTYscK7INmE2YrYuNmH2LEg2YTZhNis2YXZiti5'
    'LjwvcD4KPC9kaXY+CjxkaXYgY2xhc3M9ImNhcmQiIHN0eWxlPSJwYWRkaW5nOjE0cHg7bWFyZ2luLWJvdHRvbToxNHB4Ij4KICA8'
    'aDMgc3R5bGU9Im1hcmdpbi1ib3R0b206MTBweCI+2KfZhNij2YTZiNin2YY8L2gzPgogIDxkaXYgc3R5bGU9ImRpc3BsYXk6Z3Jp'
    'ZDtncmlkLXRlbXBsYXRlLWNvbHVtbnM6cmVwZWF0KGF1dG8tZml0LG1pbm1heCgyMDBweCwxZnIpKTtnYXA6OHB4Ij4lKHJvd3Mp'
    'czwvZGl2PgogIDxwIHN0eWxlPSJmb250LXNpemU6MTFweDtjb2xvcjp2YXIoLS1tdXRlZCk7bWFyZ2luLXRvcDo4cHgiPtij2YTZ'
    'iNin2YYg2KfZhNiu2YTZgdmK2Kkg2YjYp9mE2YbYtSDYqtmP2LfYqNmO2ZHZgiDYudmE2Ykg2KfZhNir2YrZhSDYp9mE2K/Yp9mD'
    '2YYg2YHZgti32Iwg2YjYp9mE2KvZitmFINin2YTZgdin2KrYrSDZitio2YLZiSDZg9mF2Kcg2YfZiC48L3A+CjwvZGl2Pgo8ZGl2'
    'IGNsYXNzPSJjYXJkIiBzdHlsZT0icGFkZGluZzoxNHB4O21hcmdpbi1ib3R0b206MTRweCI+CiAgPGgzIHN0eWxlPSJtYXJnaW4t'
    'Ym90dG9tOjEwcHgiPtin2YTYtNix2YrYtyDYp9mE2LPZgdmE2Yo8L2gzPgogIDxkaXYgc3R5bGU9ImRpc3BsYXk6Z3JpZDtncmlk'
    'LXRlbXBsYXRlLWNvbHVtbnM6cmVwZWF0KGF1dG8tZml0LG1pbm1heCg5MHB4LDFmcikpO2dhcDo4cHgiPiUobmF2X2h0bWwpczwv'
    'ZGl2PgogIDxwIHN0eWxlPSJmb250LXNpemU6MTFweDtjb2xvcjp2YXIoLS1tdXRlZCk7bWFyZ2luLXRvcDo4cHgiPtin2K7Yqtix'
    'INi02YPZhNin2Ysg2YTYqtix2KfZhyDZgdmKINin2YTZhdi52KfZitmG2KnYjCDCq9in2YTYo9i12YTZisK7INmK2LHYrNmR2Lkg'
    '2KfZhNi02LHZiti3INin2YTZgtiv2YrZhdiMINir2YUgwqvYrdmB2Lgg2YjZhti02LHCuyDZhNiq2LfYqNmK2YLZhyDYudmE2Ykg'
    '2KfZhNis2YXZiti5LjwvcD4KPC9kaXY+CjxkaXYgY2xhc3M9ImNhcmQiIHN0eWxlPSJwYWRkaW5nOjE0cHg7bWFyZ2luLWJvdHRv'
    'bToxNHB4Ij4KICA8aDMgc3R5bGU9Im1hcmdpbi1ib3R0b206MTBweCI+2KfZhNi02LHZiti3INin2YTYudmE2YjZijwvaDM+CiAg'
    'PGRpdiBzdHlsZT0iZGlzcGxheTpncmlkO2dyaWQtdGVtcGxhdGUtY29sdW1uczpyZXBlYXQoYXV0by1maXQsbWlubWF4KDkwcHgs'
    'MWZyKSk7Z2FwOjhweCI+JSh0b3BfaHRtbClzPC9kaXY+CiAgPHAgc3R5bGU9ImZvbnQtc2l6ZToxMXB4O2NvbG9yOnZhcigtLW11'
    'dGVkKTttYXJnaW4tdG9wOjhweCI+wqvYp9mE2KPYtdmE2YrCuyDZitix2KzZkdi5INin2YTYtNix2YrYtyDYp9mE2LnZhNmI2Yog'
    '2KfZhNmC2K/ZitmF2Iwg2KvZhSDCq9it2YHYuCDZiNmG2LTYscK7INmE2KrYt9io2YrZgtmHINi52YTZiSDYp9mE2KzZhdmK2Lku'
    'PC9wPgo8L2Rpdj4KPGRpdiBjbGFzcz0iY2FyZCIgc3R5bGU9InBhZGRpbmc6MTRweDttYXJnaW4tYm90dG9tOjE0cHg7ZGlzcGxh'
    'eTpncmlkO2dhcDoxMHB4Ij4KICA8aDM+2KfZhNi02YPZhDwvaDM+CiAgPGxhYmVsPtin2LPYqtiv2KfYsdipINin2YTYstmI2KfZ'
    'itinOiA8YiBpZD0iZHpSdiI+JShyYWRpdXMpczwvYj4KICAgIDxpbnB1dCB0eXBlPSJyYW5nZSIgaWQ9ImR6UmFkaXVzIiBtaW49'
    'IjAiIG1heD0iMzIiIHZhbHVlPSIlKHJudW0pcyIgc3R5bGU9IndpZHRoOjEwMCUlIj48L2xhYmVsPgogIDxsYWJlbD7Yp9mE2K7Y'
    'tyA8c2VsZWN0IGlkPSJkekZvbnQiIHN0eWxlPSIlKGlucClzIj4lKGZvbnRzKXM8L3NlbGVjdD48L2xhYmVsPgogIDxsYWJlbD5D'
    'U1Mg2YXYrti12LUgKNin2K7YqtmK2KfYsdmK2Iwg2YrZj9i52LHYtiDZgdmKINin2YTZhdi52KfZitmG2Kkg2YXYqNin2LTYsdip'
    'KQogICAgPHRleHRhcmVhIGlkPSJkekNzcyIgcm93cz0iNSIgc3R5bGU9IiUoaW5wKXM7Zm9udC1mYW1pbHk6bW9ub3NwYWNlO2Rp'
    'cmVjdGlvbjpsdHIiIHBsYWNlaG9sZGVyPSIuY2FyZHtib3gtc2hhZG93OjAgNHB4IDIwcHggIzAwMDZ9Ij4lKGNzcylzPC90ZXh0'
    'YXJlYT48L2xhYmVsPgo8L2Rpdj4KPGRpdiBjbGFzcz0iY2FyZCIgc3R5bGU9InBhZGRpbmc6MTRweDtkaXNwbGF5OmdyaWQ7Z2Fw'
    'OjEwcHgiPgogIDxkaXYgc3R5bGU9ImRpc3BsYXk6ZmxleDtnYXA6OHB4O2ZsZXgtd3JhcDp3cmFwIj4KICAgIDxidXR0b24gY2xh'
    'c3M9ImJ0biIgaWQ9ImR6U2F2ZSIgdHlwZT0iYnV0dG9uIiBzdHlsZT0iZmxleDoxIj7YrdmB2Lgg2YjZhti02LE8L2J1dHRvbj4K'
    'ICAgIDxidXR0b24gY2xhc3M9ImJ0biBidG4tZ2hvc3QiIGlkPSJkelVuZG8iIHR5cGU9ImJ1dHRvbiIgc3R5bGU9ImZsZXg6MSI+'
    '2KrYsdin2KzYuSDZhNmE2YbYs9iu2Kkg2KfZhNiz2KfYqNmC2Kk8L2J1dHRvbj4KICAgIDxidXR0b24gY2xhc3M9ImJ0biBidG4t'
    'Z2hvc3QiIGlkPSJkelJlc2V0IiB0eXBlPSJidXR0b24iIHN0eWxlPSJmbGV4OjEiPtin2YTYp9mB2KrYsdin2LbZijwvYnV0dG9u'
    'PgogIDwvZGl2PgogIDxkaXYgc3R5bGU9ImRpc3BsYXk6ZmxleDtnYXA6OHB4O2ZsZXgtd3JhcDp3cmFwIj4KICAgIDxidXR0b24g'
    'Y2xhc3M9ImJ0biBidG4tZ2hvc3QgYnRuLXNtIiBpZD0iZHpDb3B5IiB0eXBlPSJidXR0b24iIHN0eWxlPSJmbGV4OjEiPtmG2LPY'
    'riDYp9mE2KXYudiv2KfYr9in2Ko8L2J1dHRvbj4KICAgIDxidXR0b24gY2xhc3M9ImJ0biBidG4tZ2hvc3QgYnRuLXNtIiBpZD0i'
    'ZHpQYXN0ZSIgdHlwZT0iYnV0dG9uIiBzdHlsZT0iZmxleDoxIj7ZhNi12YIg2KXYudiv2KfYr9in2Ko8L2J1dHRvbj4KICA8L2Rp'
    'dj4KICA8ZGl2IGlkPSJkek1zZyIgc3R5bGU9ImZvbnQtc2l6ZToxM3B4O2NvbG9yOnZhcigtLW11dGVkKSI+PC9kaXY+CjwvZGl2'
    'Pgo8L2Rpdj4KPHNjcmlwdD4KKGZ1bmN0aW9uKCl7CiAgdmFyIERFRj0lKGRlZnMpcywgc3RhdGU9JShzdGF0ZSlzLCBQUkU9JShw'
    'cmVzZXRzKXMsIHRtcj1udWxsOwogIHZhciBmcmFtZT1kb2N1bWVudC5nZXRFbGVtZW50QnlJZCgnZHpGcmFtZScpLCBtc2c9ZG9j'
    'dW1lbnQuZ2V0RWxlbWVudEJ5SWQoJ2R6TXNnJyk7CiAgZnVuY3Rpb24gc2F5KHQsb2spe21zZy50ZXh0Q29udGVudD10O21zZy5z'
    'dHlsZS5jb2xvcj1vaz09PWZhbHNlPyd2YXIoLS1kYW5nZXIpJzoob2s/J3ZhcigtLXN1Y2Nlc3MpJzondmFyKC0tbXV0ZWQpJyk7'
    'fQogIGZ1bmN0aW9uIGNvbGxlY3QoKXsKICAgIHZhciBvPXt9OwogICAgZG9jdW1lbnQucXVlcnlTZWxlY3RvckFsbCgnW2RhdGEt'
    'a10nKS5mb3JFYWNoKGZ1bmN0aW9uKGkpe29baS5kYXRhc2V0LmtdPWkudmFsdWU7fSk7CiAgICBvLnJhZGl1cz1kb2N1bWVudC5n'
    'ZXRFbGVtZW50QnlJZCgnZHpSYWRpdXMnKS52YWx1ZSsncHgnOwogICAgby5mb250PWRvY3VtZW50LmdldEVsZW1lbnRCeUlkKCdk'
    'ekZvbnQnKS52YWx1ZTsKICAgIG8uZXh0cmFfY3NzPWRvY3VtZW50LmdldEVsZW1lbnRCeUlkKCdkekNzcycpLnZhbHVlOwogICAg'
    'cmV0dXJuIG87CiAgfQogIGZ1bmN0aW9uIGFwcGx5KG8pewogICAgZG9jdW1lbnQucXVlcnlTZWxlY3RvckFsbCgnW2RhdGEta10n'
    'KS5mb3JFYWNoKGZ1bmN0aW9uKGkpe2lmKG9baS5kYXRhc2V0LmtdKWkudmFsdWU9b1tpLmRhdGFzZXQua107fSk7CiAgICBpZihv'
    'LnJhZGl1cyl7ZG9jdW1lbnQuZ2V0RWxlbWVudEJ5SWQoJ2R6UmFkaXVzJykudmFsdWU9cGFyc2VJbnQoby5yYWRpdXMpO2RvY3Vt'
    'ZW50LmdldEVsZW1lbnRCeUlkKCdkelJ2JykudGV4dENvbnRlbnQ9by5yYWRpdXM7fQogICAgaWYoby5mb250KWRvY3VtZW50Lmdl'
    'dEVsZW1lbnRCeUlkKCdkekZvbnQnKS52YWx1ZT1vLmZvbnQ7CiAgICBpZih0eXBlb2Ygby5leHRyYV9jc3M9PT0nc3RyaW5nJylk'
    'b2N1bWVudC5nZXRFbGVtZW50QnlJZCgnZHpDc3MnKS52YWx1ZT1vLmV4dHJhX2NzczsKICB9CiAgZnVuY3Rpb24gcG9zdCh1cmws'
    'ZGF0YSl7cmV0dXJuIGZldGNoKHVybCx7bWV0aG9kOidQT1NUJyxoZWFkZXJzOnsnQ29udGVudC1UeXBlJzonYXBwbGljYXRpb24v'
    'anNvbid9LGNyZWRlbnRpYWxzOidzYW1lLW9yaWdpbicsYm9keTpKU09OLnN0cmluZ2lmeShkYXRhfHx7fSl9KS50aGVuKGZ1bmN0'
    'aW9uKHIpe3JldHVybiByLmpzb24oKTt9KTt9CiAgZnVuY3Rpb24gcHJldmlldygpewogICAgY2xlYXJUaW1lb3V0KHRtcik7CiAg'
    'ICB0bXI9c2V0VGltZW91dChmdW5jdGlvbigpewogICAgICBwb3N0KCcvYWRtaW4vZGVzaWduZXIvY3NzJyxjb2xsZWN0KCkpLnRo'
    'ZW4oZnVuY3Rpb24oail7CiAgICAgICAgaWYoIWoub2spcmV0dXJuOwogICAgICAgIHRyeXsKICAgICAgICAgIHZhciBkPWZyYW1l'
    'LmNvbnRlbnREb2N1bWVudCwgcz1kLmdldEVsZW1lbnRCeUlkKCdkei1saXZlJyk7CiAgICAgICAgICBpZighcyl7cz1kLmNyZWF0'
    'ZUVsZW1lbnQoJ3N0eWxlJyk7cy5pZD0nZHotbGl2ZSc7ZC5oZWFkLmFwcGVuZENoaWxkKHMpO30KICAgICAgICAgIHMudGV4dENv'
    'bnRlbnQ9ai5jc3M7CiAgICAgICAgfWNhdGNoKGUpe3NheSgn2KrYudiw2ZHYsdiqINin2YTZhdi52KfZitmG2Kkg2KfZhNit2YrY'
    'qdiMINin2LbYuti3INiq2K3Yr9mK2KsnLGZhbHNlKTt9CiAgICAgIH0pOwogICAgfSwyNTApOwogIH0KICBkb2N1bWVudC5xdWVy'
    'eVNlbGVjdG9yQWxsKCdbZGF0YS1rXScpLmZvckVhY2goZnVuY3Rpb24oaSl7aS5hZGRFdmVudExpc3RlbmVyKCdpbnB1dCcscHJl'
    'dmlldyk7fSk7CiAgZG9jdW1lbnQuZ2V0RWxlbWVudEJ5SWQoJ2R6UmFkaXVzJykuYWRkRXZlbnRMaXN0ZW5lcignaW5wdXQnLGZ1'
    'bmN0aW9uKCl7ZG9jdW1lbnQuZ2V0RWxlbWVudEJ5SWQoJ2R6UnYnKS50ZXh0Q29udGVudD10aGlzLnZhbHVlKydweCc7cHJldmll'
    'dygpO30pOwogIGRvY3VtZW50LmdldEVsZW1lbnRCeUlkKCdkekZvbnQnKS5hZGRFdmVudExpc3RlbmVyKCdjaGFuZ2UnLHByZXZp'
    'ZXcpOwogIGRvY3VtZW50LmdldEVsZW1lbnRCeUlkKCdkekNzcycpLmFkZEV2ZW50TGlzdGVuZXIoJ2lucHV0JyxwcmV2aWV3KTsK'
    'ICBmcmFtZS5hZGRFdmVudExpc3RlbmVyKCdsb2FkJyxwcmV2aWV3KTsKICBkb2N1bWVudC5xdWVyeVNlbGVjdG9yQWxsKCcuZHot'
    'cHJlc2V0JykuZm9yRWFjaChmdW5jdGlvbihiKXtiLmFkZEV2ZW50TGlzdGVuZXIoJ2NsaWNrJyxmdW5jdGlvbigpe3ZhciBwPVBS'
    'RVt0aGlzLmRhdGFzZXQucF07aWYoIXApcmV0dXJuO2FwcGx5KHApO3ByZXZpZXcoKTtzYXkoJ9iq2YUg2KfYrtiq2YrYp9ixINir'
    '2YrZhSDCqycrcC5uYW1lKyfCuyDigJQg2KfYtti62Lcg2K3Zgdi4INmI2YbYtNixINmE2KrYt9io2YrZgtmHINi52YTZiSDYp9mE'
    '2YXZiNmC2LknLHRydWUpO30pO30pOwogIHZhciBOQVZTPSUobmF2cylzOwogIGZ1bmN0aW9uIHJtTmF2KHYpe3ZhciBhPXYuaW5k'
    'ZXhPZignLypOQVYqLycpLGI9di5pbmRleE9mKCcvKkVORE5BViovJyk7aWYoYTwwfHxiPGEpcmV0dXJuIHY7cmV0dXJuICh2LnNs'
    'aWNlKDAsYSkrdi5zbGljZShiKzEwKSkudHJpbSgpO30KICBkb2N1bWVudC5xdWVyeVNlbGVjdG9yQWxsKCcuZHotbmF2JykuZm9y'
    'RWFjaChmdW5jdGlvbihidG4pe2J0bi5hZGRFdmVudExpc3RlbmVyKCdjbGljaycsZnVuY3Rpb24oKXsKICAgIHZhciB0YT1kb2N1'
    'bWVudC5nZXRFbGVtZW50QnlJZCgnZHpDc3MnKSwgaWQ9dGhpcy5kYXRhc2V0Lm4sIGJhc2U9cm1OYXYodGEudmFsdWUpLCBjc3M9'
    'aWQ9PT0nb3JpZyc/Jyc6TkFWU1tpZF07CiAgICB0YS52YWx1ZT0oYmFzZSsoY3NzP1N0cmluZy5mcm9tQ2hhckNvZGUoMTApKycv'
    'Kk5BViovJytjc3MrJy8qRU5ETkFWKi8nOicnKSkudHJpbSgpOwogICAgdGEuZGlzcGF0Y2hFdmVudChuZXcgRXZlbnQoJ2lucHV0'
    'JykpOwogICAgc2F5KGlkPT09J29yaWcnPyfYsdis2Lkg2KfZhNi02LHZiti3INin2YTYo9i12YTZiiDZgdmKINin2YTZhdi52KfZ'
    'itmG2KnYjCDYp9i22LrYtyDYrdmB2Lgg2YjZhti02LEnOifYqtmFINin2K7YqtmK2KfYsSDYp9mE2LTYsdmK2LfYjCDYp9i22LrY'
    'tyDYrdmB2Lgg2YjZhti02LEg2YTYqti32KjZitmC2YcnLHRydWUpOwogIH0pO30pOwogIHZhciBUT1BTPSUodG9wcylzOwogIGZ1'
    'bmN0aW9uIHJtVG9wKHYpe3ZhciBhPXYuaW5kZXhPZignLypUT1AqLycpLGI9di5pbmRleE9mKCcvKkVORFRPUCovJyk7aWYoYTww'
    'fHxiPGEpcmV0dXJuIHY7cmV0dXJuICh2LnNsaWNlKDAsYSkrdi5zbGljZShiKzEwKSkudHJpbSgpO30KICBkb2N1bWVudC5xdWVy'
    'eVNlbGVjdG9yQWxsKCcuZHotdG9wJykuZm9yRWFjaChmdW5jdGlvbihidG4pe2J0bi5hZGRFdmVudExpc3RlbmVyKCdjbGljaycs'
    'ZnVuY3Rpb24oKXsKICAgIHZhciB0YT1kb2N1bWVudC5nZXRFbGVtZW50QnlJZCgnZHpDc3MnKSwgaWQ9dGhpcy5kYXRhc2V0Lm4s'
    'IGJhc2U9cm1Ub3AodGEudmFsdWUpLCBjc3M9aWQ9PT0nb3JpZyc/Jyc6VE9QU1tpZF07CiAgICB0YS52YWx1ZT0oYmFzZSsoY3Nz'
    'P1N0cmluZy5mcm9tQ2hhckNvZGUoMTApKycvKlRPUCovJytjc3MrJy8qRU5EVE9QKi8nOicnKSkudHJpbSgpOwogICAgdGEuZGlz'
    'cGF0Y2hFdmVudChuZXcgRXZlbnQoJ2lucHV0JykpOwogICAgc2F5KGlkPT09J29yaWcnPyfYsdis2Lkg2KfZhNi02LHZiti3INin'
    '2YTYudmE2YjZiiDYp9mE2KPYtdmE2Yog2YHZiiDYp9mE2YXYudin2YrZhtip2Iwg2KfYtti62Lcg2K3Zgdi4INmI2YbYtNixJzon'
    '2KrZhSDYp9iu2KrZitin2LEg2KfZhNi02LHZiti3INin2YTYudmE2YjZitiMINin2LbYuti3INit2YHYuCDZiNmG2LTYsSDZhNiq'
    '2LfYqNmK2YLZhycsdHJ1ZSk7CiAgfSk7fSk7CiAgZG9jdW1lbnQuZ2V0RWxlbWVudEJ5SWQoJ2R6UGFnZScpLmFkZEV2ZW50TGlz'
    'dGVuZXIoJ2NoYW5nZScsZnVuY3Rpb24oKXtmcmFtZS5zcmM9dGhpcy52YWx1ZTt9KTsKICBkb2N1bWVudC5nZXRFbGVtZW50QnlJ'
    'ZCgnZHpSZWxvYWQnKS5hZGRFdmVudExpc3RlbmVyKCdjbGljaycsZnVuY3Rpb24oKXtmcmFtZS5jb250ZW50V2luZG93LmxvY2F0'
    'aW9uLnJlbG9hZCgpO30pOwogIGRvY3VtZW50LmdldEVsZW1lbnRCeUlkKCdkelNhdmUnKS5hZGRFdmVudExpc3RlbmVyKCdjbGlj'
    'aycsZnVuY3Rpb24oKXsKICAgIHBvc3QoJy9hZG1pbi9kZXNpZ25lci9zYXZlJyxjb2xsZWN0KCkpLnRoZW4oZnVuY3Rpb24oail7'
    'c2F5KGoub2s/J9iq2YUg2KfZhNit2YHYuCDZiNin2YTZhti02LEg4pyFJzon2YHYtNmEINin2YTYrdmB2LgnLCEhai5vayk7fSku'
    'Y2F0Y2goZnVuY3Rpb24oKXtzYXkoJ9mB2LTZhCDYp9mE2KfYqti12KfZhCcsZmFsc2UpO30pOwogIH0pOwogIGRvY3VtZW50Lmdl'
    'dEVsZW1lbnRCeUlkKCdkelVuZG8nKS5hZGRFdmVudExpc3RlbmVyKCdjbGljaycsZnVuY3Rpb24oKXsKICAgIHBvc3QoJy9hZG1p'
    'bi9kZXNpZ25lci91bmRvJykudGhlbihmdW5jdGlvbihqKXtpZihqLm9rKXtzYXkoJ9iq2YXYqiDYp9mE2LnZiNiv2Kkg2YTZhNmG'
    '2LPYrtipINin2YTYs9in2KjZgtip2Iwg2K3Yr9mR2Ksg2KfZhNi12YHYrdipJyx0cnVlKTt9ZWxzZXtzYXkoJ9mE2Kcg2KrZiNis'
    '2K8g2YbYs9iu2Kkg2LPYp9io2YLYqScsZmFsc2UpO319KTsKICB9KTsKICBkb2N1bWVudC5nZXRFbGVtZW50QnlJZCgnZHpSZXNl'
    'dCcpLmFkZEV2ZW50TGlzdGVuZXIoJ2NsaWNrJyxmdW5jdGlvbigpewogICAgaWYoIWNvbmZpcm0oJ9il2LHYrNin2Lkg2KfZhNiq'
    '2LXZhdmK2YUg2KfZhNin2YHYqtix2KfYttmKINmE2YTYrNmF2YrYudifJykpcmV0dXJuOwogICAgcG9zdCgnL2FkbWluL2Rlc2ln'
    'bmVyL3Jlc2V0JykudGhlbihmdW5jdGlvbihqKXtpZihqLm9rKXthcHBseShERUYpO3NheSgn2KrZhSDYp9mE2LHYrNmI2Lkg2YTZ'
    'hNin2YHYqtix2KfYttmKJyx0cnVlKTtmcmFtZS5jb250ZW50V2luZG93LmxvY2F0aW9uLnJlbG9hZCgpO319KTsKICB9KTsKICBk'
    'b2N1bWVudC5nZXRFbGVtZW50QnlJZCgnZHpDb3B5JykuYWRkRXZlbnRMaXN0ZW5lcignY2xpY2snLGZ1bmN0aW9uKCl7CiAgICB2'
    'YXIgdD1KU09OLnN0cmluZ2lmeShjb2xsZWN0KCkpOwogICAgKG5hdmlnYXRvci5jbGlwYm9hcmQ/bmF2aWdhdG9yLmNsaXBib2Fy'
    'ZC53cml0ZVRleHQodCk6UHJvbWlzZS5yZWplY3QoKSkudGhlbihmdW5jdGlvbigpe3NheSgn2KrZhSDYp9mE2YbYs9iuJyx0cnVl'
    'KTt9KS5jYXRjaChmdW5jdGlvbigpe3Byb21wdCgn2KfZhtiz2K4g2KfZhNil2LnYr9in2K/Yp9iqOicsdCk7fSk7CiAgfSk7CiAg'
    'ZG9jdW1lbnQuZ2V0RWxlbWVudEJ5SWQoJ2R6UGFzdGUnKS5hZGRFdmVudExpc3RlbmVyKCdjbGljaycsZnVuY3Rpb24oKXsKICAg'
    'IHZhciB0PXByb21wdCgn2KfZhNi12YIg2KfZhNil2LnYr9in2K/Yp9iqINmH2YbYpzonKTsgaWYoIXQpcmV0dXJuOwogICAgdHJ5'
    'e2FwcGx5KEpTT04ucGFyc2UodCkpO3ByZXZpZXcoKTtzYXkoJ9iq2YUg2KfZhNiq2LfYqNmK2YIg2LnZhNmJINin2YTZhdi52KfZ'
    'itmG2KnYjCDYp9i22LrYtyDYrdmB2Lgg2YTZhNmG2LTYsScsdHJ1ZSk7fWNhdGNoKGUpe3NheSgn2KXYudiv2KfYr9in2Kog2LrZ'
    'itixINi12KfZhNit2KknLGZhbHNlKTt9CiAgfSk7Cn0pKCk7Cjwvc2NyaXB0PicnJyAlIHsKICAgICAgICAgICAgImlucCI6IGlu'
    'cCwgInBhZ2VzIjogcGFnZXMsICJyb3dzIjogcm93cywgImZvbnRzIjogZm9udHMsICJwcmVzZXRzX2h0bWwiOiBwcmVzZXRzX2h0'
    'bWwsCiAgICAgICAgICAgICJwcmVzZXRzIjoganNvbi5kdW1wcyhQUkVTRVRTLCBlbnN1cmVfYXNjaWk9RmFsc2UpLnJlcGxhY2Uo'
    'IjwiLCAiXFx1MDAzYyIpLAogICAgICAgICAgICAicmFkaXVzIjogZXNjKGN1clsicmFkaXVzIl0pLCAicm51bSI6IGludChjdXJb'
    'InJhZGl1cyJdLnJlcGxhY2UoInB4IiwgIiIpKSwKICAgICAgICAgICAgImNzcyI6IGVzYyhjdXJbImV4dHJhX2NzcyJdKSwKICAg'
    'ICAgICAgICAgIm5hdl9odG1sIjogbmF2X2h0bWwsCiAgICAgICAgICAgICJ0b3BfaHRtbCI6IHRvcF9odG1sLAogICAgICAgICAg'
    'ICAidG9wcyI6IGpzb24uZHVtcHMoe2k6IGMgZm9yIGksIG4sIGMgaW4gVE9QX1NUWUxFU30sIGVuc3VyZV9hc2NpaT1GYWxzZSku'
    'cmVwbGFjZSgiPCIsICJcdTAwM2MiKSwKICAgICAgICAgICAgIm5hdnMiOiBqc29uLmR1bXBzKHtpOiBjIGZvciBpLCBuLCBjIGlu'
    'IE5BVl9TVFlMRVN9LCBlbnN1cmVfYXNjaWk9RmFsc2UpLnJlcGxhY2UoIjwiLCAiXHUwMDNjIiksCiAgICAgICAgICAgICJkZWZz'
    'IjoganNvbi5kdW1wcyhERUZBVUxUUywgZW5zdXJlX2FzY2lpPUZhbHNlKS5yZXBsYWNlKCI8IiwgIlxcdTAwM2MiKSwKICAgICAg'
    'ICAgICAgInN0YXRlIjoganNvbi5kdW1wcyhjZmcsIGVuc3VyZV9hc2NpaT1GYWxzZSkucmVwbGFjZSgiPCIsICJcXHUwMDNjIiks'
    'CiAgICAgICAgfQogICAgICAgIHJldHVybiBwYWdlKCJhZG1pbl9kZXNpZ25lciIsIGJvZHk9Ym9keSkKCiAgICBpZiBsb2c6CiAg'
    'ICAgICAgbG9nLmluZm8oImRlc2lnbmVyX2V4dDog2KrZhSDYqtiz2KzZitmEINin2LPYqtmI2K/ZitmIINin2YTYqti12YXZitmF'
    'IikKCiMgTkFWQ0xFQU4KCiMgTkFWQUREMQoKIyBOQVZXT1cKCiMgTkFWV09XMgoKIyBOQVZXQVZFCgojIE5BVldBVkU2CgojIE5B'
    'VkZJTkFMCgojIE5BVk5PVENICgojIE5BVlBSTzIKCiMgTkFWUFJPMwoKIyBOQVZQUk80CgojIE5BVkFOSU0xCg=='
).decode('utf-8')
    _dz = _dz_types.ModuleType('designer_ext')
    _dz.__file__ = __file__
    exec(compile(_DZ_SRC, 'designer_ext(embedded)', 'exec'), _dz.__dict__)
    _dz.register(app, db, get_setting, set_setting, admin_required, page, esc, is_admin, current_user, audit=audit, log=log)
except Exception:
    log.exception("فشل تحميل الاستوديو المدمج")

# ===== ACCOUNT-VAULT: خزنة الحسابات (حفظ تلقائي دائم + استعادة ذكية لا تكتب فوق شيء) =====
# تحفظ كل الحسابات (يدوي/جوجل/تلغرام) في ملف داخل مجلد vault/ بجانب القاعدة. لحذف الميزة احذف هذه الكتلة وكتلة التشغيل بعدها.
# الملف يحوي كلمات مرور مشفّرة وأرصدة: لا تشاركه ولا ترفعه على GitHub.
import json as _vj, hashlib as _vh, glob as _vglob, shutil as _vshutil
_VAULT = {"stop": False, "started": False, "hash": "", "saved": "", "note": "", "restored": ""}
_VAULT_DDL = ("CREATE TABLE IF NOT EXISTS user_oauth(id INTEGER PRIMARY KEY AUTOINCREMENT, provider TEXT NOT NULL, "
              "provider_uid TEXT NOT NULL, user_id INTEGER NOT NULL, email TEXT DEFAULT '', "
              "created_at TEXT DEFAULT CURRENT_TIMESTAMP, UNIQUE(provider, provider_uid))")


def _vault_dir():
    d = os.environ.get("MATARI_VAULT_DIR") or os.path.join(os.path.dirname(DB_PATH) or BASE_DIR, "vault")
    os.makedirs(d, exist_ok=True)
    try:
        os.chmod(d, 0o700)
    except Exception:
        pass
    return d


def _vault_conn():
    con = sqlite3.connect(DB_PATH, timeout=15)
    con.row_factory = sqlite3.Row
    return con


def _vault_core(con):
    users = [dict(r) for r in con.execute("SELECT * FROM users ORDER BY user_id")]
    try:
        oauth = [dict(r) for r in con.execute("SELECT provider, provider_uid, user_id, email FROM user_oauth ORDER BY id")]
    except Exception:
        oauth = []
    return {"users": users, "oauth": oauth}


def _vault_digest(core):
    return _vh.sha256(_vj.dumps(core, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def _vault_n(core):
    return sum(1 for u in core["users"] if not u.get("is_admin"))


def _vault_read(path):
    try:
        with open(path, encoding="utf-8") as f:
            d = _vj.load(f)
        if d.get("sha256") != _vault_digest({"users": d["users"], "oauth": d["oauth"]}):
            return None
        return d
    except Exception:
        return None


def _vault_write(path, core):
    d = {"version": 1, "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"), "sha256": _vault_digest(core)}
    d.update(core)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        _vj.dump(d, f, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except Exception:
        pass


def _vault_snapshot(force=False):
    con = _vault_conn()
    try:
        core = _vault_core(con)
    finally:
        con.close()
    dg = _vault_digest(core)
    if dg == _VAULT["hash"] and not force:
        return "same"
    vd = _vault_dir()
    main = os.path.join(vd, "accounts.json")
    old = _vault_read(main) if os.path.exists(main) else None
    if old is not None:
        if _vault_n(core) < _vault_n(old) and not force:
            _VAULT["note"] = "hold"
            return "hold"
        if force:
            _vshutil.copy2(main, os.path.join(vd, "accounts_before_force_%s.json" % time.strftime("%Y%m%d_%H%M%S")))
    _vault_write(main, core)
    _VAULT.update(hash=dg, saved=time.strftime("%Y-%m-%d %H:%M:%S"), note="")
    day = os.path.join(vd, "accounts_%s.json" % time.strftime("%Y%m%d"))
    if not os.path.exists(day):
        _vshutil.copy2(main, day)
        for p in sorted(_vglob.glob(os.path.join(vd, "accounts_2???????.json")))[:-14]:
            try:
                os.remove(p)
            except Exception:
                pass
    return "saved"


def _vault_restore(source=None):
    vd = _vault_dir()
    cands = [source] if source else [os.path.join(vd, "accounts.json")] + sorted(_vglob.glob(os.path.join(vd, "accounts_2???????.json")), reverse=True)
    d = None
    for p in cands:
        if p and os.path.exists(p):
            d = _vault_read(p)
            if d:
                break
    if not d:
        return {"ok": False, "msg": "لا توجد خزنة سليمة للاستعادة"}
    con = _vault_conn()
    added = skipped = 0
    try:
        con.execute(_VAULT_DDL)
        cols = [r["name"] for r in con.execute("PRAGMA table_info(users)")]
        idmap = {}
        for u in d["users"]:
            if u.get("is_admin"):
                continue
            uname, mail = (u.get("username") or ""), (u.get("email") or "")
            if con.execute("SELECT 1 FROM users WHERE lower(username)=lower(?) OR lower(email)=lower(?)", (uname, mail)).fetchone():
                skipped += 1
                continue
            row = {k: v for k, v in u.items() if k in cols}
            if con.execute("SELECT 1 FROM users WHERE user_id=?", (u.get("user_id"),)).fetchone():
                row.pop("user_id", None)
                row["referred_by"] = None
            try:
                con.execute("INSERT INTO users(%s) VALUES(%s)" % (",".join(row), ",".join("?" * len(row))), list(row.values()))
            except sqlite3.IntegrityError:
                skipped += 1
                continue
            nid = con.execute("SELECT user_id FROM users WHERE lower(username)=lower(?)", (uname,)).fetchone()["user_id"]
            idmap[u.get("user_id")] = nid
            added += 1
        for o in d["oauth"]:
            nid = idmap.get(o.get("user_id"))
            if nid:
                con.execute("INSERT OR IGNORE INTO user_oauth(provider, provider_uid, user_id, email) VALUES(?,?,?,?)",
                            (o.get("provider"), o.get("provider_uid"), nid, o.get("email") or ""))
        try:
            con.execute("INSERT INTO audit_log(user_id, action, details) VALUES(NULL,?,?)", ("vault_restore", "added=%d skipped=%d" % (added, skipped)))
        except Exception:
            pass
        con.commit()
    finally:
        con.close()
    _VAULT["restored"] = time.strftime("%Y-%m-%d %H:%M:%S")
    return {"ok": True, "added": added, "skipped": skipped}


def _vault_autorestore():
    if os.environ.get("MATARI_VAULT_AUTORESTORE", "1") != "1":
        return
    con = _vault_conn()
    try:
        n = con.execute("SELECT COUNT(*) FROM users WHERE is_admin=0").fetchone()[0]
    finally:
        con.close()
    if n == 0:
        r = _vault_restore()
        log.warning("[VAULT] موقع بلا مستخدمين: استعادة تلقائية من الخزنة: %s", r)
        if not r.get("ok") or not r.get("added"):
            _vx_autorestore()


def _vault_loop():
    time.sleep(8)
    try:
        _vault_autorestore()
    except Exception:
        log.exception("[VAULT] autorestore")
    while not _VAULT["stop"]:
        try:
            _vault_snapshot()
            _vx_tick()
        except Exception:
            log.exception("[VAULT] snapshot")
        time.sleep(60)


def _vault_start():
    if _VAULT["started"]:
        return
    if os.environ.get("MATARI_AUTOPAY", "1") != "1" or os.environ.get("MATARI_VAULT", "1") != "1":
        return
    _VAULT["started"] = True
    threading.Thread(target=_vault_loop, daemon=True, name="vault").start()
    log.info("[VAULT] تم تشغيل خزنة الحسابات")


# VAULT_REMOTE_V15
# نسخة الحسابات (vault/accounts.json) تنشفّر وتنرفع لشات تيليجرام (BACKUP_BOT_TOKEN + BACKUP_CHAT_ID) وتنثبّت (pin).
# لو الداتابيز والملف المحلي ضاعوا (استضافة جديدة) ترجع الحسابات تلقائياً من آخر نسخة مثبّتة.
# مفتاح التشفير: متغير البيئة MATARI_VAULT_KEY (أو MATARI_SECRET). بدونه ما يتم أي رفع.
import zlib as _vz
_VX = {"last_attempt": 0, "uploaded_digest": "", "uploaded_at": "", "remote_n": None, "note": "", "restored": ""}
_VX_MAGIC = b"MVLT1"


def _vx_secret():
    return os.environ.get("MATARI_VAULT_KEY") or os.environ.get("MATARI_SECRET") or ""


def _vx_keys(secret, salt):
    k = _vh.pbkdf2_hmac("sha256", secret.encode("utf-8"), salt, 200000, 64)
    return k[:32], k[32:]


def _vx_xor(data, enc_key, nonce):
    n = len(data)
    if n == 0:
        return b""
    ks = bytearray()
    i = 0
    while len(ks) < n:
        ks += _hmac.new(enc_key, nonce + i.to_bytes(8, "big"), _vh.sha256).digest()
        i += 1
    return (int.from_bytes(data, "big") ^ int.from_bytes(bytes(ks[:n]), "big")).to_bytes(n, "big")


def _vx_enc(plain, secret):
    salt, nonce = os.urandom(16), os.urandom(16)
    ek, mk = _vx_keys(secret, salt)
    ct = _vx_xor(_vz.compress(plain, 6), ek, nonce)
    head = _VX_MAGIC + salt + nonce + ct
    return head + _hmac.new(mk, head, _vh.sha256).digest()


def _vx_dec(blob, secret):
    try:
        if len(blob) < 5 + 16 + 16 + 32 or blob[:5] != _VX_MAGIC:
            return None
        salt, nonce = blob[5:21], blob[21:37]
        ct, tag = blob[37:-32], blob[-32:]
        ek, mk = _vx_keys(secret, salt)
        if not _hmac.compare_digest(tag, _hmac.new(mk, blob[:-32], _vh.sha256).digest()):
            return None
        return _vz.decompressobj().decompress(_vx_xor(ct, ek, nonce), 200 * 1024 * 1024)
    except Exception:
        return None


def _vx_api():
    return (os.environ.get("MATARI_TG_API") or "https://api.telegram.org").rstrip("/")


def _vx_tg(token, method, fields=None, fname=None, fbytes=None):
    import urllib.request
    url = _vx_api() + "/bot" + token + "/" + method
    boundary = "----vx" + secrets.token_hex(12)
    body = b""
    for k, v in (fields or {}).items():
        body += ("--" + boundary + "\r\nContent-Disposition: form-data; name=\"" + k + "\"\r\n\r\n" + str(v) + "\r\n").encode("utf-8")
    if fbytes is not None:
        body += ("--" + boundary + "\r\nContent-Disposition: form-data; name=\"document\"; filename=\"" + fname +
                 "\"\r\nContent-Type: application/octet-stream\r\n\r\n").encode("utf-8") + fbytes + b"\r\n"
    body += ("--" + boundary + "--\r\n").encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "multipart/form-data; boundary=" + boundary})
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            d = _vj.loads(r.read().decode("utf-8"))
    except Exception as e:
        raise RuntimeError(str(e).replace(token, "***")[:200])
    if not d.get("ok"):
        raise RuntimeError("telegram: " + str(d.get("description", ""))[:150])
    return d["result"]


def _vx_download(token, file_path):
    import urllib.request
    url = _vx_api() + "/file/bot" + token + "/" + file_path
    try:
        with urllib.request.urlopen(url, timeout=90) as r:
            data = r.read(60 * 1024 * 1024 + 1)
    except Exception as e:
        raise RuntimeError(str(e).replace(token, "***")[:200])
    if len(data) > 60 * 1024 * 1024:
        raise RuntimeError("الملف أكبر من المتوقع")
    return data


def _vx_creds():
    token, chat = _backup_bot_creds()
    if not token or not chat or "ضع_" in token:
        return None, None
    return token, str(chat)


def _vx_latest(token, chat):
    r = _vx_tg(token, "getChat", {"chat_id": chat})
    pm = r.get("pinned_message") or {}
    doc = pm.get("document") or {}
    cap = pm.get("caption") or ""
    if not doc.get("file_id") or "MATARI_VAULT" not in cap:
        return None
    m = re.search(r"users=(\d+)", cap)
    return {"file_id": doc["file_id"], "users": int(m.group(1)) if m else 0}


def _vx_tick(force=False):
    """يرفع نسخة مشفّرة لو تغيّرت الحسابات (كل 10 دقايق كحد أدنى). ما يرمي أخطاء."""
    try:
        now = time.time()
        if not force and now - _VX["last_attempt"] < 600:
            return "wait"
        _VX["last_attempt"] = now
        main = os.path.join(_vault_dir(), "accounts.json")
        d = _vault_read(main) if os.path.exists(main) else None
        if not d:
            _VX["note"] = "ما فيه خزنة محلية سليمة بعد"
            return "nolocal"
        n = _vault_n(d)
        if n == 0:
            _VX["note"] = "ما فيه مستخدمين: ما انرفع شي (حماية من الكتابة فوق نسخة سليمة)"
            return "empty"
        if not force and d["sha256"] == _VX["uploaded_digest"]:
            return "same"
        secret = _vx_secret()
        if not secret:
            _VX["note"] = "ما فيه مفتاح تشفير: اضبط MATARI_VAULT_KEY ثم أعد تشغيل السيرفر"
            return "nokey"
        token, chat = _vx_creds()
        if not token:
            _VX["note"] = "BACKUP_BOT_TOKEN / BACKUP_CHAT_ID غير مضبوطين"
            return "nobot"
        if _VX["remote_n"] is None:
            lat = _vx_latest(token, chat)
            _VX["remote_n"] = lat["users"] if lat else 0
        if not force and n < _VX["remote_n"]:
            _VX["note"] = "عدد الحسابات المحلي (%d) أقل من آخر نسخة في تيليجرام (%d): ما رفعت. استخدم زر الرفع الإجباري إذا الحذف مقصود" % (n, _VX["remote_n"])
            return "hold"
        with open(main, "rb") as f:
            raw = f.read()
        blob = _vx_enc(raw, secret)
        if len(blob) > 45 * 1024 * 1024:
            _VX["note"] = "حجم النسخة أكبر من حد تيليجرام"
            return "big"
        cap = "MATARI_VAULT users=%d digest=%s" % (n, d["sha256"][:12])
        res = _vx_tg(token, "sendDocument", {"chat_id": chat, "caption": cap},
                     "vault_" + time.strftime("%Y%m%d_%H%M%S") + ".mvlt", blob)
        _VX["uploaded_digest"] = d["sha256"]
        _VX["uploaded_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        _VX["remote_n"] = n
        try:
            _vx_tg(token, "pinChatMessage", {"chat_id": chat, "message_id": res["message_id"], "disable_notification": "true"})
            _VX["note"] = "تم الرفع والتثبيت"
        except Exception as e:
            _VX["note"] = "انرفعت النسخة لكن التثبيت فشل (الاسترجاع التلقائي يحتاج التثبيت): " + str(e)[:120]
        return "ok"
    except Exception as e:
        _VX["note"] = "خطأ: " + str(e)[:160]
        log.warning("[VAULTX] %s", _VX["note"])
        return "error"


def _vx_restore_remote():
    secret = _vx_secret()
    if not secret:
        return {"ok": False, "msg": "ما فيه مفتاح تشفير (MATARI_VAULT_KEY)"}
    token, chat = _vx_creds()
    if not token:
        return {"ok": False, "msg": "BACKUP_BOT_TOKEN / BACKUP_CHAT_ID غير مضبوطين"}
    lat = _vx_latest(token, chat)
    if not lat:
        return {"ok": False, "msg": "ما لقيت نسخة مثبّتة في تيليجرام"}
    fi = _vx_tg(token, "getFile", {"file_id": lat["file_id"]})
    plain = _vx_dec(_vx_download(token, fi["file_path"]), secret)
    if plain is None:
        return {"ok": False, "msg": "فشل فك التشفير: المفتاح غلط أو الملف تالف"}
    path = os.path.join(_vault_dir(), "remote_restore.json")
    try:
        with open(path, "wb") as f:
            f.write(plain)
        try:
            os.chmod(path, 0o600)
        except Exception:
            pass
        if _vault_read(path) is None:
            return {"ok": False, "msg": "الملف المسترجع تالف (البصمة ما تطابق)"}
        r = _vault_restore(source=path)
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
    if r.get("ok"):
        _VX["restored"] = time.strftime("%Y-%m-%d %H:%M:%S")
        _VX["uploaded_digest"] = ""
        _VX["remote_n"] = lat["users"]
    return r


def _vx_autorestore():
    try:
        r = _vx_restore_remote()
        log.warning("[VAULTX] استعادة تلقائية من تيليجرام: %s", r)
    except Exception as e:
        _VX["note"] = "فشل الاسترجاع التلقائي: " + str(e)[:160]
        log.warning("[VAULTX] %s", _VX["note"])


@app.route("/admin/vault", methods=["GET", "POST"])
@admin_required
def admin_vault():
    if request.method == "POST":
        if not _chat_origin_ok():
            return "forbidden", 403
        act = request.form.get("act", "")
        if act == "backup":
            _vx_tick(force=True)
            flash(_VX["note"] or "تم", "success" if _VX["note"].startswith("تم") else "error")
        elif act == "restore":
            try:
                r = _vx_restore_remote()
                if r.get("ok"):
                    flash("تمت الاستعادة: أُضيف " + str(r.get("added")) + " حساب وتخطّى " + str(r.get("skipped")) + " موجود.", "success")
                else:
                    flash(r.get("msg", "فشلت الاستعادة"), "error")
            except Exception as e:
                flash("خطأ: " + str(e)[:150], "error")
        return redirect(url_for("admin_vault"))
    token, chat = _vx_creds()
    d = None
    try:
        p = os.path.join(_vault_dir(), "accounts.json")
        d = _vault_read(p) if os.path.exists(p) else None
    except Exception:
        d = None
    rows = [
        ("مفتاح التشفير", "مضبوط" if _vx_secret() else "غير مضبوط (MATARI_VAULT_KEY)"),
        ("بوت ورفع تيليجرام", "جاهز" if token else "غير مضبوط (BACKUP_BOT_TOKEN / BACKUP_CHAT_ID)"),
        ("الخزنة المحلية", ("%d حساب، آخر حفظ %s" % (_vault_n(d), d.get("saved_at", ""))) if d else "لا يوجد"),
        ("آخر رفع لتيليجرام", _VX["uploaded_at"] or "لم يحدث بعد"),
        ("عدد الحسابات في آخر نسخة", "—" if _VX["remote_n"] is None else str(_VX["remote_n"])),
        ("آخر استعادة", _VX["restored"] or "—"),
        ("الحالة", _VX["note"] or "—"),
    ]
    trs = "".join("<tr><td style=\"font-weight:700\">" + esc(a) + "</td><td>" + esc(b) + "</td></tr>" for a, b in rows)
    body = ("<div class=\"container\" style=\"max-width:720px\"><div class=\"section-title\">نسخة الحسابات في تيليجرام</div>"
            "<a href=\"/admin\" class=\"btn btn-ghost btn-sm\" style=\"margin-bottom:16px\">رجوع</a>"
            "<div class=\"table-wrap\"><table class=\"table\">" + trs + "</table></div>"
            "<div style=\"display:flex;gap:10px;flex-wrap:wrap;margin-top:16px\">"
            "<form method=\"post\"><input type=\"hidden\" name=\"act\" value=\"backup\"><button class=\"btn btn-primary\">رفع نسخة الآن</button></form>"
            "<form method=\"post\" onsubmit=\"return confirm('تستعيد الحسابات الناقصة من آخر نسخة في تيليجرام؟ ما يكتب فوق حسابات موجودة.')\">"
            "<input type=\"hidden\" name=\"act\" value=\"restore\"><button class=\"btn btn-ghost\">استعادة من تيليجرام</button></form></div>"
            "<div style=\"font-size:12px;color:var(--muted);margin-top:14px;line-height:1.8\">النسخة مشفّرة بمفتاحك قبل ما تطلع من السيرفر. احفظ MATARI_VAULT_KEY في مكان آمن: بدونه ما ينفك التشفير.</div></div>")
    return page("admin_vault", body=body, active="")


# ACCOUNT-VAULT-START
try:
    _vault_start()
except Exception:
    log.exception("فشل تشغيل خزنة الحسابات")
# ===== نهاية ACCOUNT-VAULT =====

# ===== BOTTOM-NAV-CUSTOM: قائمة سفلية قابلة للتعديل الكامل من /admin/bottom-nav =====
import json as _bn_json
_BNAV_KEY = "BOTTOM_NAV_CFG"
_BNAV_ICONS = [("home","الرئيسية"),("store","متجر"),("cart","سلة"),("user","مستخدم"),("users","مستخدمون"),("phone","هاتف"),("gift","هدية"),("ticket","تذكرة"),("star","نجمة"),("chart","إحصائيات"),("settings","إعدادات"),("send","إرسال"),("wallet","محفظة"),("credit-card","بطاقة"),("shield","درع"),("globe","عالم"),("message","رسالة"),("search","بحث"),("list","قائمة"),("key","مفتاح"),("dollar","دولار"),("clock","ساعة")]
_BNAV_DEFAULT = [{"label":"الرئيسية","href":"/","icon":"home"},{"label":"المتجر","href":"/store","icon":"store"},{"label":"حسابي","href":"/dashboard","icon":"user"},{"label":"الدعم","href":"/support","icon":"message"}]
_BNAV_HREF_RE = re.compile(r"^/[A-Za-z0-9_\-/.?=&%]{0,78}$")
_BNAV_STORE_SVG = '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M6 2L3 6v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2V6l-3-4z"/><line x1="3" y1="6" x2="21" y2="6"/><path d="M16 10a4 4 0 0 1-8 0"/></svg>'


def _bnav_icon(name, size=22):
    if name == "store":
        return _BNAV_STORE_SVG
    return ico(name, size) or ico("star", size)


def _bnav_clean(raw):
    if not isinstance(raw, list):
        return None
    valid = {k for k, _ in _BNAV_ICONS}
    out = []
    for it in raw[:6]:
        if not isinstance(it, dict):
            continue
        label = str(it.get("label", "")).strip()[:14]
        href = str(it.get("href", "")).strip()
        icon = str(it.get("icon", "star"))
        if not label or href.startswith("//") or not _BNAV_HREF_RE.match(href):
            continue
        out.append({"label": label, "href": href, "icon": icon if icon in valid else "star"})
    return out if len(out) >= 2 else None


def _bnav_load():
    raw = (get_setting(_BNAV_KEY, "") or "").strip()
    if not raw:
        return None
    try:
        return _bnav_clean(_bn_json.loads(raw))
    except Exception:
        return None


def _bnav_render(u, active, items):
    amap = {"/": "home", "/store": "store", "/dashboard": "dashboard", "/support": "support"}
    path = request.path
    out = ['<nav class="bottom-nav">']
    for it in items:
        base = it["href"].split("?")[0]
        act = bool((amap.get(base) and amap.get(base) == active) or path == base)
        cnt = 0
        if u:
            try:
                if base == "/dashboard":
                    cnt = db().execute("SELECT COUNT(*) c FROM numbers WHERE buyer_id=? AND seen_by_buyer=0", (u["user_id"],)).fetchone()["c"]
                elif base == "/support":
                    cnt = db().execute("SELECT COUNT(*) c FROM ticket_messages tm JOIN tickets t ON t.id=tm.ticket_id WHERE t.user_id=? AND tm.sender='admin' AND tm.is_read=0", (u["user_id"],)).fetchone()["c"]
            except Exception:
                cnt = 0
        badge = ""
        if cnt > 0:
            badge = '<span style="position:absolute;top:4px;right:25%;background:#ef4444;color:#fff;font-size:10px;font-weight:900;min-width:16px;height:16px;border-radius:10px;display:flex;align-items:center;justify-content:center;padding:0 4px;box-shadow:0 0 10px rgba(239,68,68,.6)">' + str(cnt) + '</span>'
        out.append('<a href="' + esc(it["href"]) + '"' + (' class="active"' if act else '') + ' style="position:relative">' + _bnav_icon(it["icon"]) + badge + '<span>' + esc(it["label"]) + '</span></a>')
    out.append('</nav>')
    return "".join(out)


_bottom_nav_orig = _bottom_nav


def _bottom_nav(u, active=""):
    try:
        items = _bnav_load()
        if items:
            return _bnav_render(u, active, items)
    except Exception:
        log.exception("[BNAV] فشل رسم القائمة المخصصة، رجعنا للأصلية")
    return _bottom_nav_orig(u, active)


@app.route("/admin/bottom-nav", methods=["GET", "POST"])
@admin_required
def admin_bottom_nav():
    if request.method == "POST":
        if request.form.get("action") == "reset":
            set_setting(_BNAV_KEY, "")
            flash("رجعت القائمة السفلية للوضع الافتراضي.", "success")
            return redirect(url_for("admin_bottom_nav"))
        labels = request.form.getlist("label")
        hrefs = request.form.getlist("href")
        icons = request.form.getlist("icon")
        raw = []
        for i in range(min(len(labels), 6)):
            if request.form.get("on_%d" % i) != "1":
                continue
            raw.append({"label": labels[i], "href": hrefs[i] if i < len(hrefs) else "", "icon": icons[i] if i < len(icons) else "star"})
        items = _bnav_clean(raw)
        if not items:
            flash("فعّل عنصرين على الأقل، لكل واحد اسم ورابط يبدأ بـ / (مثال: /store).", "error")
        else:
            set_setting(_BNAV_KEY, _bn_json.dumps(items, ensure_ascii=False))
            try:
                audit("bottom_nav_save", "items=%d" % len(items))
            except Exception:
                pass
            flash("تم حفظ القائمة السفلية (%d أزرار)." % len(items), "success")
        return redirect(url_for("admin_bottom_nav"))
    cur = _bnav_load() or _BNAV_DEFAULT
    inp = "width:100%;background:var(--bg2);color:var(--text);border:1px solid var(--border);border-radius:10px;padding:10px;font-family:inherit;box-sizing:border-box"
    rows = ""
    for i in range(6):
        it = cur[i] if i < len(cur) else {"label": "", "href": "", "icon": "star"}
        opts = "".join('<option value="%s"%s>%s</option>' % (k, " selected" if k == it["icon"] else "", esc(n)) for k, n in _BNAV_ICONS)
        rows += ('<div class="card" style="padding:12px;margin-bottom:10px">'
                 '<label style="display:flex;gap:8px;align-items:center;font-weight:900;margin-bottom:8px">'
                 '<input type="checkbox" name="on_%d" value="1"%s style="width:18px;height:18px"> الزر %d</label>'
                 '<div style="display:grid;grid-template-columns:1fr 1fr;gap:8px">'
                 '<input name="label" value="%s" maxlength="14" placeholder="الاسم (حتى 14 حرف)" style="%s">'
                 '<input name="href" value="%s" placeholder="/store" dir="ltr" style="%s">'
                 '</div><select name="icon" style="%s;margin-top:8px">%s</select></div>'
                 % (i, " checked" if i < len(cur) else "", i + 1, esc(it["label"]), inp, esc(it["href"]), inp, inp, opts))
    body = ('<div class="container" style="max-width:640px"><div class="section-title">القائمة السفلية</div>'
            '<form method="POST">' + rows +
            '<button class="btn" type="submit" style="width:100%">حفظ القائمة</button></form>'
            '<form method="POST" onsubmit="return confirm(\'الرجوع للقائمة الافتراضية؟\')" style="margin-top:10px">'
            '<input type="hidden" name="action" value="reset"><button class="btn btn-ghost" type="submit" style="width:100%">رجوع للافتراضي</button></form>'
            '<div style="font-size:12px;color:var(--muted);margin-top:12px;line-height:1.8">الروابط داخلية فقط وتبدأ بـ / مثل /store و /deposit و /sell و /referral. من 2 إلى 6 أزرار. أشكال الانزلاق تناسب 4 أزرار، وأشكال التمويج تشتغل مع 6.</div>'
            '<div style="margin-top:12px"><a href="/admin" class="btn btn-ghost btn-sm">رجوع للوحة</a></div></div>')
    return page("admin_bottom_nav", body=body)
# ===== نهاية BOTTOM-NAV-CUSTOM =====

# TGL-POLL: تشغيل مستقبل بوت الدخول
try:
    _tgl_start_poller()
except Exception:
    log.exception("فشل تشغيل مستقبل بوت الدخول")

# ===== USER-CHAT: دردشة بين المستخدمين (/chat) + زر 🤖 للدعم + إدارتها من /admin/chat =====
# جداول جديدة فقط (إضافة لا تعديل): chat_messages, chat_blocks, chat_mutes, chat_reports. لحذف الميزة احذف هذه الكتلة.
_CHAT_READY = {"ok": False}
_CHAT_FIND = {}
_CHAT_URL = re.compile(r"(https?://|www\.|t\.me/|wa\.me/|[\w-]+\.(com|net|org|me|io|ly|cc|xyz|app|info|shop|store)\b)", re.I)
try:
    _I18N["ar"]["support"] = "دردشة"
    _I18N["en"]["support"] = "Chat"
except Exception:
    pass


def _chat_ensure():
    if _CHAT_READY["ok"]:
        return
    db().executescript("""
CREATE TABLE IF NOT EXISTS chat_messages(id INTEGER PRIMARY KEY AUTOINCREMENT, sender_id INTEGER NOT NULL, to_id INTEGER,
  text TEXT NOT NULL, created_at TEXT DEFAULT (datetime('now')), is_read INTEGER DEFAULT 0, deleted INTEGER DEFAULT 0, reports INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS idx_chat_room ON chat_messages(to_id, id);
CREATE TABLE IF NOT EXISTS chat_blocks(user_id INTEGER NOT NULL, blocked_id INTEGER NOT NULL, PRIMARY KEY(user_id, blocked_id));
CREATE TABLE IF NOT EXISTS chat_mutes(user_id INTEGER PRIMARY KEY, until TEXT NOT NULL, reason TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS chat_rings(user_id INTEGER PRIMARY KEY, ring TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS chat_reports(msg_id INTEGER NOT NULL, reporter_id INTEGER NOT NULL, PRIMARY KEY(msg_id, reporter_id));
""")
    db().commit()
    _CHAT_READY["ok"] = True


def _chat_origin_ok():
    o = request.headers.get("Origin")
    return (not o) or o.split("://", 1)[-1] == request.host


def _chat_on():
    return get_setting("CHAT_ENABLED", "1") == "1"


def _chat_unread(uid):
    try:
        _chat_ensure()
        return db().execute("SELECT COUNT(*) c FROM chat_messages WHERE to_id=? AND is_read=0 AND deleted=0", (uid,)).fetchone()["c"]
    except Exception:
        return 0


_chat_prev_nav = _bottom_nav


def _bottom_nav(u, active=""):
    html = _chat_prev_nav(u, active)
    try:
        if _chat_on():
            m = re.search(r'<a href="/support"(.*?)</a>', html, re.S)
            if m:
                a = m.group(0).replace('href="/support"', 'href="/chat"', 1)
                a = re.sub(r"<span>[^<]*</span>\s*</a>$", "<span>" + _tr("support") + "</span></a>", a)
                n = _chat_unread(u["user_id"]) if u else 0
                if n > 0 and "border-radius:10px" not in a and "border-radius: 10px" not in a:
                    a = a.replace("<span>" + _tr("support") + "</span></a>",
                                  '<span style="position:absolute;top:4px;right:25%;background:#ef4444;color:#fff;font-size:10px;font-weight:900;min-width:16px;height:16px;border-radius:10px;display:flex;align-items:center;justify-content:center;padding:0 4px">' + str(n) + "</span><span>" + _tr("support") + "</span></a>")
                html = html.replace(m.group(0), a, 1)
    except Exception:
        log.exception("[CHAT] nav")
    return html


def _chat_send_check(u, text, to_id):
    if not _chat_on():
        return "الدردشة متوقفة حالياً."
    if u["is_banned"]:
        return "حسابك محظور."
    if db().execute("SELECT 1 FROM chat_mutes WHERE user_id=? AND until>datetime('now')", (u["user_id"],)).fetchone():
        return "تم كتمك مؤقتاً من الدردشة."
    if not (1 <= len(text) <= 500):
        return "الرسالة من 1 إلى 500 حرف."
    if db().execute("SELECT 1 FROM chat_messages WHERE sender_id=? AND created_at>datetime('now','-1 seconds')", (u["user_id"],)).fetchone():
        return "أبطئ قليلاً."
    if db().execute("SELECT COUNT(*) c FROM chat_messages WHERE sender_id=? AND created_at>datetime('now','-1 minutes')", (u["user_id"],)).fetchone()["c"] >= 12:
        return "رسائل كثيرة بسرعة، انتظر دقيقة."
    if not u["is_admin"] and get_setting("CHAT_LINKS", "0") != "1" and _CHAT_URL.search(text):
        return "الروابط غير مسموحة في الدردشة."
    if to_id is not None:
        t = db().execute("SELECT user_id, is_banned FROM users WHERE user_id=?", (to_id,)).fetchone()
        if not t or t["is_banned"] or to_id == u["user_id"]:
            return "لا يمكن مراسلة هذا المستخدم."
        if db().execute("SELECT 1 FROM chat_blocks WHERE (user_id=? AND blocked_id=?) OR (user_id=? AND blocked_id=?)", (to_id, u["user_id"], u["user_id"], to_id)).fetchone():
            return "لا يمكن مراسلة هذا المستخدم."
    return None


@app.route("/chat/send", methods=["POST"])
@login_required
def chat_send():
    _chat_ensure()
    if not _chat_origin_ok():
        return jsonify(ok=False, msg="طلب مرفوض"), 403
    u = current_user()
    d = request.get_json(silent=True) or {}
    text = re.sub(r"[ \t]+", " ", str(d.get("text", ""))).strip()
    text = re.sub(r"\n{3,}", "\n\n", text)
    room = str(d.get("room", "pub"))
    to_id = None
    if room != "pub":
        try:
            to_id = int(room)
        except Exception:
            return jsonify(ok=False, msg="غرفة غير صحيحة")
    err = _chat_send_check(u, text, to_id)
    if err:
        return jsonify(ok=False, msg=err)
    db().execute("INSERT INTO chat_messages(sender_id, to_id, text) VALUES(?,?,?)", (u["user_id"], to_id, text))
    db().commit()
    return jsonify(ok=True)


@app.route("/chat/poll")
@login_required
def chat_poll():
    _chat_ensure()
    u = current_user()
    if not _chat_on():
        return jsonify(ok=False, msg="الدردشة متوقفة حالياً.")
    room = request.args.get("room", "pub")
    try:
        after = int(request.args.get("after", "0") or 0)
    except Exception:
        after = 0
    sel = "SELECT m.id, m.sender_id, m.text, m.created_at, us.username, us.is_admin, us.avatar FROM chat_messages m JOIN users us ON us.user_id=m.sender_id WHERE m.deleted=0 AND m.id>? "
    if room == "pub":
        rows = db().execute(sel + "AND m.to_id IS NULL AND m.sender_id NOT IN (SELECT blocked_id FROM chat_blocks WHERE user_id=?) ORDER BY m.id " + ("ASC" if after else "DESC") + " LIMIT 80", (after, u["user_id"])).fetchall()
    else:
        try:
            pid = int(room)
        except Exception:
            return jsonify(ok=False, msg="غرفة غير صحيحة")
        rows = db().execute(sel + "AND ((m.sender_id=? AND m.to_id=?) OR (m.sender_id=? AND m.to_id=?)) ORDER BY m.id " + ("ASC" if after else "DESC") + " LIMIT 80", (after, u["user_id"], pid, pid, u["user_id"])).fetchall()
        db().execute("UPDATE chat_messages SET is_read=1 WHERE to_id=? AND sender_id=? AND is_read=0", (u["user_id"], pid))
        db().commit()
    rows = list(rows)
    if not after:
        rows.reverse()
    rm = _chat_ring_map([r["sender_id"] for r in rows])
    return jsonify(ok=True, msgs=[{"rg": _ring_rg_js(rm.get(r["sender_id"], "")), "id": r["id"], "name": r["username"], "uid": r["sender_id"], "av": (r["avatar"] or ""), "adm": bool(r["is_admin"]), "me": r["sender_id"] == u["user_id"], "text": r["text"], "t": r["created_at"]} for r in rows])


@app.route("/chat/convos")
@login_required
def chat_convos():
    _chat_ensure()
    u = current_user()
    me = u["user_id"]
    rows = db().execute("""SELECT CASE WHEN sender_id=? THEN to_id ELSE sender_id END AS pid, MAX(id) AS lid,
        SUM(CASE WHEN to_id=? AND is_read=0 THEN 1 ELSE 0 END) AS unread
        FROM chat_messages WHERE to_id IS NOT NULL AND deleted=0 AND (sender_id=? OR to_id=?) GROUP BY pid ORDER BY lid DESC LIMIT 30""", (me, me, me, me)).fetchall()
    out = []
    for r in rows:
        us = db().execute("SELECT username, avatar FROM users WHERE user_id=?", (r["pid"],)).fetchone()
        lm = db().execute("SELECT text FROM chat_messages WHERE id=?", (r["lid"],)).fetchone()
        if us and lm:
            out.append({"id": r["pid"], "name": us["username"], "av": (us["avatar"] or ""), "rg": _ring_rg_js(_chat_ring_map([r["pid"]]).get(r["pid"], "")), "last": lm["text"][:60], "unread": r["unread"] or 0})
    return jsonify(ok=True, convos=out)


@app.route("/chat/find")
@login_required
def chat_find():
    _chat_ensure()
    u = current_user()
    now = time.time()
    hist = [t for t in _CHAT_FIND.get(u["user_id"], []) if now - t < 60]
    if len(hist) >= 20:
        return jsonify(ok=False, msg="محاولات كثيرة، انتظر دقيقة.")
    hist.append(now)
    _CHAT_FIND[u["user_id"]] = hist
    q = (request.args.get("q") or "").strip()[:60]
    uid = request.args.get("uid")
    if uid:
        try:
            r = db().execute("SELECT user_id, username FROM users WHERE user_id=? AND is_banned=0", (int(uid),)).fetchone()
        except Exception:
            r = None
    else:
        r = db().execute("SELECT user_id, username FROM users WHERE (custom_id=? OR lower(username)=lower(?)) AND is_banned=0", (q, q)).fetchone() if q else None
    if not r or r["user_id"] == u["user_id"]:
        return jsonify(ok=False, msg="لم أجد مستخدماً بهذا الآيدي أو الاسم.")
    return jsonify(ok=True, id=r["user_id"], name=r["username"])


# CHAT_SEARCH_V16
_CHAT_SRCH = {}


@app.route("/chat/search")
@login_required
def chat_search():
    _chat_ensure()
    u = current_user()
    me = u["user_id"]
    now = time.time()
    hist = [t for t in _CHAT_SRCH.get(me, []) if now - t < 60]
    if len(hist) >= 40:
        return jsonify(ok=False, msg="محاولات كثيرة، انتظر دقيقة.")
    hist.append(now)
    _CHAT_SRCH[me] = hist
    q = (request.args.get("q") or "").strip()[:40]
    if len(q) < 2:
        return jsonify(ok=True, users=[])
    eq = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    rows = db().execute(
        "SELECT user_id, username, avatar, is_admin FROM users WHERE is_banned=0 AND user_id<>? "
        "AND (custom_id=? OR username LIKE ? ESCAPE '\\') "
        "AND NOT EXISTS (SELECT 1 FROM chat_blocks b WHERE (b.user_id=? AND b.blocked_id=users.user_id) OR (b.user_id=users.user_id AND b.blocked_id=?)) "
        "ORDER BY CASE WHEN lower(username)=lower(?) OR custom_id=? THEN 0 WHEN username LIKE ? ESCAPE '\\' THEN 1 ELSE 2 END, username LIMIT 8",
        (me, q, "%" + eq + "%", me, me, q, q, eq + "%")).fetchall()
    rmap = _chat_ring_map([r["user_id"] for r in rows]) if rows else {}
    out = [{"id": r["user_id"], "name": r["username"], "av": (r["avatar"] or ""), "rg": _ring_rg_js(rmap.get(r["user_id"], "")), "adm": bool(r["is_admin"])} for r in rows]
    return jsonify(ok=True, users=out)


@app.route("/chat/del/<int:mid>", methods=["POST"])
@login_required
def chat_del(mid):
    _chat_ensure()
    if not _chat_origin_ok():
        return jsonify(ok=False), 403
    u = current_user()
    m = db().execute("SELECT sender_id FROM chat_messages WHERE id=?", (mid,)).fetchone()
    if not m or (m["sender_id"] != u["user_id"] and not u["is_admin"]):
        return jsonify(ok=False)
    db().execute("UPDATE chat_messages SET deleted=1 WHERE id=?", (mid,))
    db().commit()
    return jsonify(ok=True)


@app.route("/chat/report/<int:mid>", methods=["POST"])
@login_required
def chat_report(mid):
    _chat_ensure()
    if not _chat_origin_ok():
        return jsonify(ok=False), 403
    u = current_user()
    m = db().execute("SELECT sender_id, to_id FROM chat_messages WHERE id=? AND deleted=0", (mid,)).fetchone()
    if not m or m["sender_id"] == u["user_id"] or (m["to_id"] is not None and m["to_id"] != u["user_id"]):
        return jsonify(ok=False)
    db().execute("INSERT OR IGNORE INTO chat_reports(msg_id, reporter_id) VALUES(?,?)", (mid, u["user_id"]))
    db().execute("UPDATE chat_messages SET reports=(SELECT COUNT(*) FROM chat_reports WHERE msg_id=?) WHERE id=?", (mid, mid))
    db().commit()
    return jsonify(ok=True)


@app.route("/chat/block/<int:uid>", methods=["POST"])
@login_required
def chat_block(uid):
    _chat_ensure()
    if not _chat_origin_ok():
        return jsonify(ok=False), 403
    u = current_user()
    if uid == u["user_id"]:
        return jsonify(ok=False)
    if db().execute("SELECT 1 FROM chat_blocks WHERE user_id=? AND blocked_id=?", (u["user_id"], uid)).fetchone():
        db().execute("DELETE FROM chat_blocks WHERE user_id=? AND blocked_id=?", (u["user_id"], uid))
        blocked = False
    else:
        db().execute("INSERT OR IGNORE INTO chat_blocks(user_id, blocked_id) VALUES(?,?)", (u["user_id"], uid))
        blocked = True
    db().commit()
    return jsonify(ok=True, blocked=blocked)


_CHAT_RINGS = ("", "gold", "neon", "fire", "ocean", "emerald", "royal", "rainbow", "ice", "dark")


def _chat_ring_map(ids):
    try:
        ids = list({int(i) for i in ids})
        if not ids:
            return {}
        q = ",".join("?" * len(ids))
        return {r["user_id"]: r["ring"] for r in db().execute("SELECT user_id, ring FROM chat_rings WHERE user_id IN (%s)" % q, ids)}
    except Exception:
        return {}


_RING_DEF = {
    "gold": ("ذهبي", "conic-gradient(#fde68a,#f59e0b,#b45309,#fde68a,#f59e0b,#fde68a)", "#f59e0b", 0),
    "neon": ("نيون", "conic-gradient(#22d3ee,#6366f1,#a855f7,#22d3ee)", "#6366f1", 1),
    "fire": ("ناري", "conic-gradient(#ef4444,#f97316,#facc15,#ef4444)", "#f97316", 1),
    "ocean": ("محيط", "conic-gradient(#06b6d4,#3b82f6,#1e3a8a,#06b6d4)", "#3b82f6", 0),
    "emerald": ("زمردي", "conic-gradient(#34d399,#059669,#a7f3d0,#34d399)", "#10b981", 0),
    "royal": ("ملكي", "conic-gradient(#c084fc,#ec4899,#7c3aed,#c084fc)", "#a855f7", 1),
    "rainbow": ("ألوان", "conic-gradient(#ef4444,#f59e0b,#eab308,#22c55e,#06b6d4,#3b82f6,#d946ef,#ef4444)", "#a855f7", 1),
    "ice": ("جليدي", "conic-gradient(#e0f2fe,#7dd3fc,#ffffff,#7dd3fc,#e0f2fe)", "#7dd3fc", 0),
    "dark": ("ظلام", "conic-gradient(#111111,#6b7280,#111111,#9ca3af,#111111)", "#6b7280", 0),
}


def user_ring(uid):
    try:
        _chat_ensure()
        return _chat_ring_map([uid]).get(int(uid), "")
    except Exception:
        return ""


# RING_FEATURE_V1: إطارات بروفايل مخصصة (SVG/PNG) + صفحة /admin/rings
_RING_DIR = os.path.join(BASE_DIR, "static", "rings")
_RING_TBL = {"ok": False}
_RING_BAD = re.compile(r"<\s*script|<\s*iframe|<\s*foreignObject|<\s*object|<\s*embed|\son[a-z]+\s*=|javascript:", re.I)
_RING_KEY_RE = re.compile(r"^[a-z0-9_]{2,20}$")
# RING_GIF_V3
# RING_JPG_V4
# RING_LIMIT_V5
_RING_CONF = "return confirm('حذف هذا الإطار؟')"
_RING_JS = """<script>function ringPrev(){var t=document.getElementById('rsvg').value.trim();var f=document.getElementById('rfile').files[0];var im=document.getElementById('rprev');if(f){im.src=URL.createObjectURL(f);}else if(t){im.src='data:image/svg+xml;charset=utf-8,'+encodeURIComponent(t);}else{im.removeAttribute('src');}}</script>"""


def _ring_ensure():
    if _RING_TBL["ok"]:
        return
    c = db()
    c.execute("CREATE TABLE IF NOT EXISTS custom_rings(key TEXT PRIMARY KEY, name TEXT NOT NULL, svg_code TEXT DEFAULT '', img_file TEXT DEFAULT '', enabled INTEGER DEFAULT 1, created_at TEXT DEFAULT (datetime('now')))")
    cols = [r["name"] for r in c.execute("PRAGMA table_info(custom_rings)")]
    for col in ("svg_code", "img_file"):
        if col not in cols:
            c.execute("ALTER TABLE custom_rings ADD COLUMN " + col + " TEXT DEFAULT ''")
    c.commit()
    _RING_TBL["ok"] = True


def _ring_custom_all():
    try:
        if "_ring_cache" in g:
            return g._ring_cache
    except Exception:
        pass
    out = {}
    try:
        _ring_ensure()
        for r in db().execute("SELECT key, name, svg_code, img_file, enabled FROM custom_rings ORDER BY rowid"):
            out[r["key"]] = {"name": r["name"], "svg": r["svg_code"] or "", "img": r["img_file"] or "", "enabled": bool(r["enabled"])}
    except Exception:
        out = {}
    try:
        g._ring_cache = out
    except Exception:
        pass
    return out


def _ring_off():
    try:
        if "_ring_off_cache" in g:
            return g._ring_off_cache
    except Exception:
        pass
    try:
        off = set(x for x in (get_setting("RING_OFF", "") or "").split(",") if x)
    except Exception:
        off = set()
    try:
        g._ring_off_cache = off
    except Exception:
        pass
    return off


def _ring_all_defs(include_off=False):
    off = _ring_off()
    d = {}
    for k, v in _RING_DEF.items():
        if include_off or k not in off:
            d[k] = (v[0], v[1], v[2], v[3], "", "")
    for k, c in _ring_custom_all().items():
        if include_off or c["enabled"]:
            d[k] = (c["name"], "", "#a855f7", 0, c["svg"], c["img"])
    return d


def _ring_pick_keys():
    return list(_ring_all_defs().keys())


def _ring_custom_src(c):
    if c["img"]:
        return "/static/rings/" + esc(c["img"])
    if c["svg"]:
        import base64
        return "data:image/svg+xml;base64," + base64.b64encode(c["svg"].encode("utf-8")).decode("ascii")
    return ""


def _ring_custom_html(avatar, username, size, c, margin=""):
    src = _ring_custom_src(c)
    if not src:
        return ""
    w = max(2, round(size * 0.1))
    T = size + w * 2 + 4
    if avatar:
        inner = '<img src="/static/avatars/' + esc(avatar) + '" alt="" style="width:100%;height:100%;object-fit:cover;display:block">'
    else:
        inner = esc((username or "?")[:1].upper())
    return ('<div style="position:relative;flex-shrink:0;width:' + str(T) + 'px;height:' + str(T) + 'px;display:flex;align-items:center;justify-content:center;' + margin + '">'
            '<div style="position:relative;width:' + str(size) + 'px;height:' + str(size) + 'px;border-radius:50%;overflow:hidden;background:var(--bg2);'
            'display:flex;align-items:center;justify-content:center;color:#fff;font-weight:900;font-size:' + str(int(size * 0.4)) + 'px">' + inner + '</div>'
            '<img src="' + src + '" alt="" style="position:absolute;top:0;left:0;width:100%;height:100%;pointer-events:none;object-fit:contain"></div>')


def _ring_clean_svg(s):
    s = (s or "").strip()
    if not s:
        return ""
    if len(s) > 60000:
        raise ValueError("كود SVG كبير جداً (الحد 60 ألف حرف).")
    if "<svg" not in s.lower():
        raise ValueError("الكود لازم يحتوي وسم svg.")
    if _RING_BAD.search(s):
        raise ValueError("الكود فيه عناصر غير مسموحة (script أو on... أو javascript:).")
    if "xmlns=" not in s[:600]:
        s = re.sub(r"<svg\b", '<svg xmlns="http://www.w3.org/2000/svg"', s, count=1, flags=re.I)
    return s


def _ring_admin_action(act):
    c = db()
    key = (request.form.get("key") or "").strip().lower()
    if act == "add":
        name = (request.form.get("name") or "").strip()[:30]
        if not name:
            raise ValueError("اكتب اسم الإطار.")
        if not _RING_KEY_RE.match(key):
            raise ValueError("المفتاح: حروف إنجليزية صغيرة وأرقام و _ فقط (من 2 إلى 20).")
        if key in _RING_DEF or key in _CHAT_RINGS:
            raise ValueError("المفتاح محجوز لإطار افتراضي.")
        if c.execute("SELECT 1 FROM custom_rings WHERE key=?", (key,)).fetchone():
            raise ValueError("المفتاح مستخدم من قبل.")
        svg = ""
        img = ""
        f = request.files.get("file")
        if f and f.filename:
            raw = f.read(2097153)
            if len(raw) > 2097152:
                raise ValueError("الملف أكبر من 2 ميغابايت.")
            if raw[:8] == b"\x89PNG\r\n\x1a\n":
                ext = "png"
            elif raw[:6] in (b"GIF87a", b"GIF89a"):
                ext = "gif"
            elif raw[:3] == b"\xff\xd8\xff":
                ext = "jpg"
            else:
                try:
                    txt = raw.decode("utf-8-sig")
                except Exception:
                    raise ValueError("الملف لازم يكون PNG أو GIF أو JPEG أو SVG.")
                svg = _ring_clean_svg(txt)
                if not svg:
                    raise ValueError("ملف SVG فارغ.")
                ext = "svg"
                raw = svg.encode("utf-8")
            os.makedirs(_RING_DIR, exist_ok=True)
            img = key + "_" + secrets.token_hex(4) + "." + ext
            with open(os.path.join(_RING_DIR, img), "wb") as fh:
                fh.write(raw)
        else:
            svg = _ring_clean_svg(request.form.get("svg"))
        if not svg and not img:
            raise ValueError("ارفع صورة أو الصق كود SVG.")
        c.execute("INSERT INTO custom_rings(key, name, svg_code, img_file, enabled) VALUES(?,?,?,?,1)", (key, name, svg, img))
        c.commit()
        try:
            audit("ring_add", key)
        except Exception:
            pass
        return "تم حفظ الإطار: " + esc(name)
    if act == "delete":
        r = c.execute("SELECT img_file FROM custom_rings WHERE key=?", (key,)).fetchone()
        if not r:
            raise ValueError("الإطار غير موجود.")
        c.execute("DELETE FROM custom_rings WHERE key=?", (key,))
        try:
            c.execute("DELETE FROM chat_rings WHERE ring=?", (key,))
        except Exception:
            pass
        c.commit()
        fn = r["img_file"] or ""
        if fn and re.match(r"^[a-z0-9_]+\.(png|svg|gif|jpg)$", fn):
            try:
                os.remove(os.path.join(_RING_DIR, fn))
            except OSError:
                pass
        try:
            audit("ring_delete", key)
        except Exception:
            pass
        return "تم حذف الإطار."
    if act == "toggle":
        if key in _RING_DEF:
            off = set(_ring_off())
            if key in off:
                off.discard(key)
                msg = "تم تفعيل الإطار."
            else:
                off.add(key)
                msg = "تم تعطيل الإطار."
            set_setting("RING_OFF", ",".join(sorted(off)))
            return msg
        r = c.execute("SELECT enabled FROM custom_rings WHERE key=?", (key,)).fetchone()
        if not r:
            raise ValueError("الإطار غير موجود.")
        nv = 0 if r["enabled"] else 1
        c.execute("UPDATE custom_rings SET enabled=? WHERE key=?", (nv, key))
        c.commit()
        return "تم تفعيل الإطار." if nv else "تم تعطيل الإطار."
    if act in ("card_save", "card_reset"):
        return _ring_card_action(act)
    raise ValueError("إجراء غير معروف.")


# RING_CARD_V7: تخصيص صندوق البروفايل (صورة/إطار/مناسبات) من /admin/rings
# RING_LAYER_V9
# RING_INSET_V10
# RING_SHAPE_V11_OFF
# RING_WRAP_V12
# RING_WRAP_V13
_RING_CARD_KEY = "CARD_DECOR"
_RING_CARD_MAX = 2097152
_RING_CARD_FILE_RE = r"^card_[a-z0-9_]+\.(png|svg|gif|jpg)$"
_RING_CARD_JS = """<script>
function cpSrc(){var f=document.getElementById('cfile').files[0];var t=document.getElementById('csvg').value.trim();if(f){return URL.createObjectURL(f);}if(t){return 'data:image/svg+xml;charset=utf-8,'+encodeURIComponent(t);}return document.getElementById('cpCur').value;}
function cardPrev(){
var src=cpSrc();var mode=document.getElementById('cmode').value;var h=document.getElementById('ch').value;var fit=document.getElementById('cfit').value;var op=document.getElementById('cop').value;
document.getElementById('chv').textContent=h;document.getElementById('copv').textContent=op;
document.getElementById('cpBan').style.height=h+'px';
var is_=document.getElementById('cis').value;var it_=document.getElementById('cit').value;var ib_=document.getElementById('cib').value;
document.getElementById('cis_v').textContent=is_;document.getElementById('cit_v').textContent=it_;document.getElementById('cib_v').textContent=ib_;
var pc=document.getElementById('cpCard');var fm=(mode==='frame');pc.style.overflow=(mode==='wrap')?'visible':'hidden';
var wr_=(mode==='wrap');document.getElementById('cpCover').style.display=wr_?'block':'none';pc.style.background=wr_?'none':'';pc.style.isolation=wr_?'isolate':'';document.getElementById('cpFrame').style.zIndex=wr_?'-1':'0';
pc.style.padding=fm?(it_+'px '+is_+'% '+ib_+'px'):'0';
document.getElementById('cpBan').style.borderRadius=(fm&&(is_>0||it_>0||ib_>0))?'14px':'0';
var bg=document.getElementById('cbg').value;var c1=document.getElementById('cc1').value;var c2=document.getElementById('cc2').value;var ban=document.getElementById('cpBan');
if(bg==='color'){ban.style.background='linear-gradient(120deg,'+c1+','+c2+')';}else if(bg==='none'){ban.style.background='none';}else{ban.style.background='linear-gradient(120deg, rgba(99,102,241,0.55), rgba(168,85,247,0.45) 55%, rgba(6,182,212,0.4))';}
var bi=document.getElementById('cpBanImg');var fr=document.getElementById('cpFrame');var info=document.getElementById('cpInfo');
bi.style.display='none';fr.style.display='none';info.textContent='';
if(!src){info.textContent='لا توجد صورة: التصميم الافتراضي';return;}
var el=(mode==='frame'||mode==='wrap')?fr:bi;el.src=src;el.style.display='block';el.style.objectFit=fit;el.style.opacity=(op/100);
fr.style.left='0';fr.style.top='0';fr.style.width='100%';fr.style.height='100%';
if(mode==='wrap'){var wl=parseFloat(document.getElementById('cwl').value)/100;var wr=parseFloat(document.getElementById('cwr').value)/100;var wt=parseFloat(document.getElementById('cwt').value)/100;var wb=parseFloat(document.getElementById('cwb').value)/100;var kw=1-wl-wr;var kh=1-wt-wb;
if(kw>0.2&&kh>0.2){fr.style.left=(-wl/kw*100)+'%';fr.style.top=(-wt/kh*100)+'%';fr.style.width=(100/kw)+'%';fr.style.height=(100/kh)+'%';fr.style.objectFit='fill';}}

var f=document.getElementById('cfile').files[0];var im=new Image();
im.onload=function(){var r=im.naturalWidth/im.naturalHeight;var m='الأبعاد: '+im.naturalWidth+'x'+im.naturalHeight;if(f){m+=' | الحجم: '+Math.round(f.size/1024)+' KB';if(f.size>2097152){m+=' | أكبر من 2 ميغا، لن يُحفظ';}}
if(mode==='banner'&&r<1.6){m+=' | الصورة شبه مربعة: جرّب وضع إطار أو ملاءمة احتواء';}
if(mode==='frame'&&r>3){m+=' | الصورة عريضة جداً لوضع إطار';}
info.textContent=m;};
im.onerror=function(){info.textContent='تعذر قراءة الصورة';};
im.src=src;}
function cardAuto(){
var src=cpSrc();var info=document.getElementById('cpInfo');
if(!src){info.textContent='ارفع صورة أولاً';return;}
var im=new Image();
im.onload=function(){
try{
var W=240;var H=Math.round(240*im.naturalHeight/im.naturalWidth);if(H<40){H=40;}if(H>600){H=600;}
var cv=document.createElement('canvas');cv.width=W;cv.height=H;var cx=cv.getContext('2d');cx.drawImage(im,0,0,W,H);
var d=cx.getImageData(0,0,W,H).data;var minA=255;var i;
for(i=3;i<d.length;i+=4){if(d[i]<minA){minA=d[i];}}
if(minA>200){info.textContent='الصورة غير شفافة، الضبط التلقائي غير ممكن';return;}
var isop=function(x,y){return d[(y*W+x)*4+3]>40;};
var x1=Math.round(W*0.25);var x2=Math.round(W*0.75);var y1=Math.round(H*0.25);var y2=Math.round(H*0.75);
var x;var y;
var med=function(a){a.sort(function(p,q){return p-q;});return a.length?a[Math.floor(a.length/2)]:0;};
var thick=function(get,len){for(var p=0;p<len;p++){var ok=true;for(var k=0;k<10&&p+k<len;k++){if(get(p+k)){ok=false;break;}}if(ok){return p;}}return len;};
var ta=[];var ba=[];var la=[];var ra=[];var hh=Math.floor(H/2);var hw=Math.floor(W/2);
for(x=Math.round(W*0.15);x<Math.round(W*0.85);x+=2){ta.push(thick(function(i){return isop(x,i);},hh));ba.push(thick(function(i){return isop(x,H-1-i);},hh));}
for(y=Math.round(H*0.15);y<Math.round(H*0.85);y+=2){la.push(thick(function(i){return isop(i,y);},hw));ra.push(thick(function(i){return isop(W-1-i,y);},hw));}
var tp=med(ta);var bt=med(ba);var lf=med(la);var rt=med(ra);
var vs=Math.min(30,Math.round(Math.max(lf,rt)/W*100)+2);
var vt=Math.min(120,Math.round(tp/H*284)+4);
var vb=Math.min(120,Math.round(bt/H*284)+4);
document.getElementById('cmode').value='wrap';document.getElementById('cfit').value='fill';
document.getElementById('cwl').value=Math.max(0,Math.min(45,lf/W*100-0.5)).toFixed(1);document.getElementById('cwr').value=Math.max(0,Math.min(45,rt/W*100-0.5)).toFixed(1);
document.getElementById('cwt').value=Math.max(0,Math.min(45,tp/H*100-0.5)).toFixed(1);document.getElementById('cwb').value=Math.max(0,Math.min(45,bt/H*100-0.5)).toFixed(1);
document.getElementById('cis').value=vs;document.getElementById('cit').value=vt;document.getElementById('cib').value=vb;
cardPrev();
setTimeout(function(){info.textContent='ضبط تلقائي: الإطار يغلّف الصندوق من كل الجوانب ويخرج عنه (قياس الإطار: جوانب '+vs+'% | أعلى '+vt+' | أسفل '+vb+')';},400);
}catch(e){info.textContent='تعذر تحليل الصورة';}};
im.onerror=function(){info.textContent='تعذر قراءة الصورة';};
im.src=src;}
cardPrev();
</script>"""


def _ring_card_cfg():
    import json as _rj
    try:
        raw = get_setting(_RING_CARD_KEY, "") or ""
        d = _rj.loads(raw) if raw else {}
    except Exception:
        d = {}
    if not isinstance(d, dict):
        d = {}

    def _i(v, lo, hi, df):
        try:
            return max(lo, min(hi, int(v)))
        except Exception:
            return df
    img = d.get("img")
    if not (isinstance(img, str) and re.match(_RING_CARD_FILE_RE, img)):
        img = ""
    _bg = d.get("bg") if d.get("bg") in ("default", "color", "none") else "default"
    _c1 = d.get("c1") if isinstance(d.get("c1"), str) and re.match(r"^#[0-9a-fA-F]{6}$", d.get("c1")) else "#6366f1"
    _c2 = d.get("c2") if isinstance(d.get("c2"), str) and re.match(r"^#[0-9a-fA-F]{6}$", d.get("c2")) else "#a855f7"
    fd = d.get("from") if isinstance(d.get("from"), str) else ""
    td = d.get("to") if isinstance(d.get("to"), str) else ""
    return {"on": 1 if d.get("on", 1) else 0,
            "mode": d.get("mode") if d.get("mode") in ("banner", "frame", "wrap") else "banner",
            "img": img, "h": _i(d.get("h"), 60, 220, 84), "op": _i(d.get("op"), 10, 100, 100),
            "fit": d.get("fit") if d.get("fit") in ("cover", "contain", "fill") else "cover",
            "from": fd, "to": td, "bg": _bg, "c1": _c1, "c2": _c2, "set": bool(d),
            "is": _i(d.get("is"), 0, 30, 0), "it": _i(d.get("it"), 0, 120, 0), "ib": _i(d.get("ib"), 0, 120, 0),
            "wl": _ring_fl(d.get("wl")), "wr": _ring_fl(d.get("wr")), "wt": _ring_fl(d.get("wt")), "wb": _ring_fl(d.get("wb"))}


def _ring_card_active(cfg):
    import datetime as _dtm
    if not cfg or not cfg["on"] or not cfg["img"]:
        return False
    t = _dtm.datetime.now().strftime("%Y-%m-%d")
    if cfg["from"] and t < cfg["from"]:
        return False
    if cfg["to"] and t > cfg["to"]:
        return False
    return True


def _ring_card_parts():
    bh = "height:84px;"
    bimg = ""
    frame = ""
    try:
        cfg = _ring_card_cfg()
        if _ring_card_active(cfg):
            src = "/static/rings/" + esc(cfg["img"])
            st = "position:absolute;top:0;left:0;width:100%;height:100%;object-fit:" + cfg["fit"] + ";opacity:" + str(cfg["op"] / 100.0) + ";"
            if cfg["mode"] == "wrap":
                pass
            elif cfg["mode"] == "frame":
                frame = '<img src="' + src + '" alt="" style="' + st + 'pointer-events:none;z-index:0">'
            else:
                bh = "height:" + str(cfg["h"]) + "px;"
                bimg = '<img src="' + src + '" alt="" style="' + st + 'z-index:1">'
    except Exception:
        pass
    return bh, bimg, frame


# RING_CARD_BG_V8: خلفية الشريط (البنفسجي الافتراضي / لون مخصص / بدون)
def _ring_card_parts2():
    bh, bimg, frame = _ring_card_parts()
    bgc = "background:linear-gradient(120deg, rgba(99,102,241,0.55), rgba(168,85,247,0.45) 55%, rgba(6,182,212,0.4));"
    circ = ('<div style="position:absolute; top:-30px; right:-20px; width:110px; height:110px; border-radius:50%; background:rgba(255,255,255,0.12);"></div>'
            '<div style="position:absolute; bottom:-45px; left:-25px; width:120px; height:120px; border-radius:50%; background:rgba(255,255,255,0.08);"></div>'
            '<div style="position:absolute; top:16px; left:38%; width:8px; height:8px; border-radius:50%; background:rgba(255,255,255,0.35);"></div>'
            '<div style="position:absolute; top:44px; right:30%; width:5px; height:5px; border-radius:50%; background:rgba(255,255,255,0.3);"></div>')
    try:
        cfg = _ring_card_cfg()
        if cfg["set"]:
            if cfg["mode"] == "banner":
                bh = "height:" + str(cfg["h"]) + "px;"
            if cfg["bg"] == "color":
                bgc = "background:linear-gradient(120deg," + cfg["c1"] + "," + cfg["c2"] + ");"
            elif cfg["bg"] == "none":
                bgc = "background:none;"
                circ = ""
    except Exception:
        pass
    return bh, bimg, frame, bgc, circ


# RING_INSET_V10: هوامش المحتوى داخل الإطار
def _ring_card_pad():
    try:
        cfg = _ring_card_cfg()
        if cfg["set"] and cfg["mode"] == "frame" and _ring_card_active(cfg) and (cfg["is"] or cfg["it"] or cfg["ib"]):
            return "padding:" + str(cfg["it"]) + "px " + str(cfg["is"]) + "% " + str(cfg["ib"]) + "px;"
    except Exception:
        pass
    return ""


# RING_WRAP_V12: إطار محيط ذكي (يغلّف الصندوق ويخرج عنه)
def _ring_fl(v):
    try:
        return max(0.0, min(45.0, round(float(v), 1)))
    except Exception:
        return 0.0


def _ring_card_wrap():
    try:
        cfg = _ring_card_cfg()
        if cfg["set"] and cfg["mode"] == "wrap" and _ring_card_active(cfg):
            l = cfg["wl"] / 100.0
            r = cfg["wr"] / 100.0
            t = cfg["wt"] / 100.0
            b = cfg["wb"] / 100.0
            if l + r < 0.8 and t + b < 0.8:
                kw = 1.0 - l - r
                kh = 1.0 - t - b
                a = l / kw
                c2 = r / kw
                ta = t / kh
                ba = b / kh
                sm = (a + c2) / (1.0 + a + c2)
                m_l = a * (1.0 - sm) * 100.0
                m_r = c2 * (1.0 - sm) * 100.0
                mt = int(round(ta * 284))
                mb = int(round(ba * 284))
                src = "/static/rings/" + esc(cfg["img"])
                img = ('<img src="' + src + '" alt="" style="position:absolute;left:' + str(round(-a * 100.0, 2)) + '%;top:' + str(round(-ta * 100.0, 2)) +
                       '%;width:' + str(round(100.0 / kw, 2)) + '%;height:' + str(round(100.0 / kh, 2)) + '%;object-fit:fill;opacity:' + str(cfg["op"] / 100.0) +
                       ';pointer-events:none;z-index:-1">')
                css = ("overflow:visible;isolation:isolate;background:none;border-radius:10px;margin:" + str(mt) + "px max(0px,calc(" + str(round(m_r, 2)) + "% - 14px)) " + str(mb + 20) + "px max(0px,calc(" + str(round(m_l, 2)) + "% - 14px));")
                cover = '<div style="position:absolute;top:0;left:0;right:0;bottom:0;border-radius:10px;background:linear-gradient(160deg, var(--card) 0%, var(--card2) 100%);z-index:0"></div>'
                return cover + img, css
    except Exception:
        pass
    return "", ""


def _ring_card_action(act):
    import json as _rj
    import datetime as _dtm
    old = _ring_card_cfg()

    def _rm(fn):
        if fn and re.match(_RING_CARD_FILE_RE, fn):
            try:
                os.remove(os.path.join(_RING_DIR, fn))
            except OSError:
                pass

    if act == "card_reset":
        _rm(old["img"])
        set_setting(_RING_CARD_KEY, "")
        return "تم إرجاع صندوق البروفايل للتصميم الافتراضي."
    raw = None
    ext = ""
    f = request.files.get("file")
    if f and f.filename:
        raw = f.read(_RING_CARD_MAX + 1)
        if len(raw) > _RING_CARD_MAX:
            raise ValueError("الملف أكبر من 2 ميغابايت.")
        if raw[:8] == b"\x89PNG\r\n\x1a\n":
            ext = "png"
        elif raw[:6] in (b"GIF87a", b"GIF89a"):
            ext = "gif"
        elif raw[:3] == b"\xff\xd8\xff":
            ext = "jpg"
        else:
            try:
                txt = raw.decode("utf-8-sig")
            except Exception:
                raise ValueError("الملف لازم يكون PNG أو GIF أو JPEG أو SVG.")
            svg = _ring_clean_svg(txt)
            if not svg:
                raise ValueError("ملف SVG فارغ.")
            raw = svg.encode("utf-8")
            ext = "svg"
    elif (request.form.get("svg") or "").strip():
        raw = _ring_clean_svg(request.form.get("svg")).encode("utf-8")
        ext = "svg"
    img = old["img"]
    if raw is not None:
        os.makedirs(_RING_DIR, exist_ok=True)
        newf = "card_" + secrets.token_hex(4) + "." + ext
        with open(os.path.join(_RING_DIR, newf), "wb") as fh:
            fh.write(raw)
        _rm(old["img"])
        img = newf

    def _num(k, lo, hi, df):
        try:
            return max(lo, min(hi, int(request.form.get(k, df))))
        except Exception:
            return df

    def _dv(k):
        v = (request.form.get(k) or "").strip()
        try:
            _dtm.datetime.strptime(v, "%Y-%m-%d")
            return v
        except Exception:
            return ""
    mode = request.form.get("mode", "banner")
    fit = request.form.get("fit", "cover")
    cfg = {"on": 1 if request.form.get("on") == "1" else 0,
           "mode": mode if mode in ("banner", "frame", "wrap") else "banner",
           "img": img, "h": _num("h", 60, 220, 84), "op": _num("op", 10, 100, 100),
           "fit": fit if fit in ("cover", "contain", "fill") else "cover",
           "from": _dv("d_from"), "to": _dv("d_to"),
           "bg": (request.form.get("bg") if request.form.get("bg") in ("default", "color", "none") else "default"),
           "c1": (request.form.get("c1") if re.match(r"^#[0-9a-fA-F]{6}$", request.form.get("c1") or "") else "#6366f1"),
           "c2": (request.form.get("c2") if re.match(r"^#[0-9a-fA-F]{6}$", request.form.get("c2") or "") else "#a855f7"),
           "is": _num("ins_s", 0, 30, 0), "it": _num("ins_t", 0, 120, 0), "ib": _num("ins_b", 0, 120, 0),
           "wl": _ring_fl(request.form.get("w_l")), "wr": _ring_fl(request.form.get("w_r")),
           "wt": _ring_fl(request.form.get("w_t")), "wb": _ring_fl(request.form.get("w_b"))}
    if cfg["from"] and cfg["to"] and cfg["from"] > cfg["to"]:
        raise ValueError("تاريخ البداية بعد تاريخ النهاية.")
    set_setting(_RING_CARD_KEY, _rj.dumps(cfg, ensure_ascii=False))
    try:
        audit("card_decor_save", cfg["mode"])
    except Exception:
        pass
    return "تم حفظ تصميم صندوق البروفايل."


def _ring_card_form():
    cfg = _ring_card_cfg()
    inp = "width:100%;background:var(--bg2);color:var(--text);border:1px solid var(--border);border-radius:10px;padding:10px;font-family:inherit;box-sizing:border-box"
    lb = '<label style="display:block;font-size:12px;color:var(--muted);margin:8px 0 4px">'
    if not cfg["img"]:
        stt = "افتراضي (ما فيه صورة مخصصة)"
    elif not cfg["on"]:
        stt = "معطّل"
    elif _ring_card_active(cfg):
        stt = "نشط الآن"
    else:
        stt = "خارج فترة المناسبة (مخزّن وما يظهر الحين)"
    cur = ("/static/rings/" + esc(cfg["img"])) if cfg["img"] else ""

    def sel(v, c):
        return " selected" if v == c else ""
    prev = ('<div style="padding:34px 44px 8px"><div id="cpCard" style="position:relative;overflow:hidden;border-radius:22px;border:1px solid var(--border);background:var(--card);max-width:340px;min-height:284px;box-sizing:border-box;margin:0 auto 6px;text-align:center">'
            '<div id="cpCover" style="display:none;position:absolute;top:0;left:0;right:0;bottom:0;border-radius:10px;background:linear-gradient(160deg, var(--card) 0%, var(--card2) 100%);z-index:0"></div><div id="cpBan" style="position:relative;z-index:2;overflow:hidden;height:' + str(cfg["h"]) + 'px;background:linear-gradient(120deg, rgba(99,102,241,0.55), rgba(168,85,247,0.45) 55%, rgba(6,182,212,0.4))">'
            '<img id="cpBanImg" alt="" style="display:none;position:absolute;top:0;left:0;width:100%;height:100%;z-index:1"></div>'
            '<img id="cpFrame" alt="" style="display:none;position:absolute;top:0;left:0;width:100%;height:100%;pointer-events:none;z-index:0">'
            '<div style="padding:0 16px 14px"><div style="margin-top:-36px;position:relative;z-index:2;width:72px;height:72px;border-radius:50%;margin-left:auto;margin-right:auto;background:var(--bg2);border:3px solid var(--primary2);display:flex;align-items:center;justify-content:center;font-size:30px;font-weight:900;color:var(--primary2)">A</div>'
            '<div style="font-size:20px;font-weight:900;margin-top:8px;position:relative;z-index:1">admin</div></div></div>'
            '</div><div id="cpInfo" style="font-size:11px;color:var(--muted);text-align:center;min-height:16px;margin-bottom:8px"></div>'
            '<input type="hidden" id="cpCur" value="' + cur + '">')
    form = ('<form method="POST" enctype="multipart/form-data"><input type="hidden" name="action" value="card_save">'
            + lb + 'الوضع</label><select id="cmode" name="mode" onchange="cardPrev()" style="' + inp + '">'
            '<option value="banner"' + sel(cfg["mode"], "banner") + '>شريط علوي (مكان الشريط الملوّن)</option>'
            '<option value="frame"' + sel(cfg["mode"], "frame") + '>إطار فوق الصندوق كله</option>'
            '<option value="wrap"' + sel(cfg["mode"], "wrap") + '>إطار محيط ذكي (يغلّف الصندوق ويخرج عنه)</option></select>'
            + lb + 'ارتفاع الشريط: <span id="chv">' + str(cfg["h"]) + '</span> px (لوضع الشريط)</label>'
            '<input id="ch" type="range" name="h" min="60" max="220" value="' + str(cfg["h"]) + '" oninput="cardPrev()" style="width:100%">'
            + lb + 'ملاءمة الصورة</label><select id="cfit" name="fit" onchange="cardPrev()" style="' + inp + '">'
            '<option value="cover"' + sel(cfg["fit"], "cover") + '>تغطية (قص الزوائد)</option>'
            '<option value="contain"' + sel(cfg["fit"], "contain") + '>احتواء (الصورة كاملة)</option>'
            '<option value="fill"' + sel(cfg["fit"], "fill") + '>تمديد لملء المساحة</option></select>'
            + '<div style="font-size:12px;color:var(--muted);margin:10px 0 2px">حواف الصندوق داخل الإطار (كل ما زاد الرقم صغر الصندوق من هالجهة)</div><div style="font-size:11px;color:var(--muted)">يسار</div><input id="cwl" type="range" name="w_l" min="0" max="45" step="0.5" value="' + str(cfg["wl"]) + '" oninput="cardPrev()" style="width:100%">'
            '<div style="font-size:11px;color:var(--muted)">يمين</div><input id="cwr" type="range" name="w_r" min="0" max="45" step="0.5" value="' + str(cfg["wr"]) + '" oninput="cardPrev()" style="width:100%">'
            '<div style="font-size:11px;color:var(--muted)">أعلى</div><input id="cwt" type="range" name="w_t" min="0" max="45" step="0.5" value="' + str(cfg["wt"]) + '" oninput="cardPrev()" style="width:100%">'
            '<div style="font-size:11px;color:var(--muted)">أسفل</div><input id="cwb" type="range" name="w_b" min="0" max="45" step="0.5" value="' + str(cfg["wb"]) + '" oninput="cardPrev()" style="width:100%">'
            + lb + 'هوامش المحتوى داخل الإطار (وضع إطار): جوانب <span id="cis_v">' + str(cfg["is"]) + '</span>% | أعلى <span id="cit_v">' + str(cfg["it"]) + '</span>px | أسفل <span id="cib_v">' + str(cfg["ib"]) + '</span>px</label>'
            '<input id="cis" type="range" name="ins_s" min="0" max="30" value="' + str(cfg["is"]) + '" oninput="cardPrev()" style="width:100%">'
            '<input id="cit" type="range" name="ins_t" min="0" max="120" value="' + str(cfg["it"]) + '" oninput="cardPrev()" style="width:100%">'
            '<input id="cib" type="range" name="ins_b" min="0" max="120" value="' + str(cfg["ib"]) + '" oninput="cardPrev()" style="width:100%">'
            '<button type="button" class="btn btn-ghost btn-sm" onclick="cardAuto()" style="width:100%;margin:6px 0">ضبط تلقائي حسب الصورة</button>'
            + lb + 'خلفية الشريط (البنفسجي القديم)</label><select id="cbg" name="bg" onchange="cardPrev()" style="' + inp + '">'
            '<option value="default"' + sel(cfg["bg"], "default") + '>البنفسجي الافتراضي</option>'
            '<option value="color"' + sel(cfg["bg"], "color") + '>لونان من اختياري</option>'
            '<option value="none"' + sel(cfg["bg"], "none") + '>بدون (إخفاء الشريط الملوّن)</option></select>'
            '<div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-top:6px">'
            '<input id="cc1" type="color" name="c1" value="' + cfg["c1"] + '" oninput="cardPrev()" style="width:100%;height:40px;padding:2px;background:var(--bg2);border:1px solid var(--border);border-radius:8px;cursor:pointer">'
            '<input id="cc2" type="color" name="c2" value="' + cfg["c2"] + '" oninput="cardPrev()" style="width:100%;height:40px;padding:2px;background:var(--bg2);border:1px solid var(--border);border-radius:8px;cursor:pointer"></div>'
            + lb + 'الشفافية: <span id="copv">' + str(cfg["op"]) + '</span>%</label>'
            '<input id="cop" type="range" name="op" min="10" max="100" value="' + str(cfg["op"]) + '" oninput="cardPrev()" style="width:100%">'
            + lb + 'مناسبة مؤقتة (اختياري): من تاريخ / إلى تاريخ</label>'
            '<div style="display:grid;grid-template-columns:1fr 1fr;gap:8px">'
            '<input type="date" name="d_from" value="' + esc(cfg["from"]) + '" style="' + inp + '">'
            '<input type="date" name="d_to" value="' + esc(cfg["to"]) + '" style="' + inp + '"></div>'
            + lb + 'رفع صورة (PNG أو GIF أو JPEG أو SVG، حتى 2 ميغا)</label>'
            '<input id="cfile" type="file" name="file" accept=".png,.gif,.jpg,.jpeg,.svg,image/png,image/gif,image/jpeg,image/svg+xml" onchange="cardPrev();cardAuto()" style="' + inp + '">'
            + lb + 'أو الصق كود SVG</label>'
            '<textarea id="csvg" name="svg" rows="4" dir="ltr" oninput="cardPrev()" placeholder="&lt;svg ...&gt;&lt;/svg&gt;" style="' + inp + ';font-family:monospace;font-size:12px"></textarea>'
            '<label style="display:flex;gap:8px;align-items:center;font-weight:900;margin:10px 0"><input type="checkbox" name="on" value="1"' + (" checked" if cfg["on"] else "") + ' style="width:18px;height:18px"> مفعّل</label>'
            '<button class="btn" type="submit" style="width:100%">حفظ تصميم الصندوق</button></form>'
            '<form method="POST" onsubmit="' + _RING_CONF + '" style="margin-top:8px"><input type="hidden" name="action" value="card_reset">'
            '<button class="btn btn-ghost" type="submit" style="width:100%">إرجاع للتصميم الافتراضي</button></form>')
    return ('<div class="card" style="padding:14px;margin-bottom:14px"><h3 style="font-size:16px;margin-bottom:4px">صندوق البروفايل (صفحة الحساب)</h3>'
            '<div style="font-size:12px;color:var(--muted);margin-bottom:10px">الحالة: ' + stt + '</div>' + prev + form + '</div>' + _RING_CARD_JS)


def _ring_row_html(pv, name, key, kind, is_off, deletable):
    h = ('<div class="card" style="padding:10px 12px;margin-bottom:8px;display:flex;align-items:center;gap:10px' + (";opacity:.55" if is_off else "") + '">' + pv +
         '<div style="flex:1;min-width:0"><div style="font-weight:900">' + esc(name) + '</div>'
         '<div style="font-size:11px;color:var(--muted)" dir="ltr">' + esc(key) + ' | ' + kind + (" | off" if is_off else "") + '</div></div>'
         '<form method="POST" style="margin:0"><input type="hidden" name="action" value="toggle"><input type="hidden" name="key" value="' + esc(key) + '">'
         '<button class="btn btn-ghost btn-sm" type="submit">' + ("تفعيل" if is_off else "تعطيل") + '</button></form>')
    if deletable:
        h += ('<form method="POST" style="margin:0" onsubmit="' + _RING_CONF + '"><input type="hidden" name="action" value="delete">'
              '<input type="hidden" name="key" value="' + esc(key) + '"><button class="btn btn-sm" type="submit" style="background:var(--danger)">حذف</button></form>')
    return h + '</div>'


@app.route("/admin/rings", methods=["GET", "POST"])
@admin_required
def admin_rings():
    _ring_ensure()
    _chat_ensure()
    if request.method == "POST":
        if not _chat_origin_ok():
            return "طلب مرفوض", 403
        try:
            flash(_ring_admin_action(request.form.get("action", "")), "success")
        except ValueError as e:
            flash(str(e), "error")
        return redirect(url_for("admin_rings"))
    inp = "width:100%;background:var(--bg2);color:var(--text);border:1px solid var(--border);border-radius:10px;padding:10px;font-family:inherit;box-sizing:border-box"
    off = _ring_off()
    cust = _ring_custom_all()
    rows = ""
    for k, v in _RING_DEF.items():
        pv = ('<div style="width:48px;height:48px;border-radius:50%;background:' + v[1] + ';display:flex;align-items:center;justify-content:center;flex-shrink:0">'
              '<div style="width:36px;height:36px;border-radius:50%;background:var(--bg2)"></div></div>')
        rows += _ring_row_html(pv, v[0], k, "default", k in off, False)
    for k, c in cust.items():
        pv = ('<div style="position:relative;width:48px;height:48px;flex-shrink:0"><div style="position:absolute;top:6px;left:6px;width:36px;height:36px;border-radius:50%;background:var(--bg2)"></div>'
              '<img src="' + _ring_custom_src(c) + '" alt="" style="position:absolute;top:0;left:0;width:100%;height:100%"></div>')
        rows += _ring_row_html(pv, c["name"], k, "custom", not c["enabled"], True)
    addf = ('<div class="card" style="padding:14px;margin-bottom:14px"><h3 style="font-size:16px;margin-bottom:10px">إضافة إطار جديد</h3>'
            '<form method="POST" enctype="multipart/form-data"><input type="hidden" name="action" value="add">'
            '<div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-bottom:8px">'
            '<input name="name" maxlength="30" placeholder="اسم الإطار" required style="' + inp + '">'
            '<input name="key" maxlength="20" placeholder="key (a-z 0-9 _)" dir="ltr" required style="' + inp + '"></div>'
            '<label style="font-size:12px;color:var(--muted)">رفع صورة PNG أو GIF أو JPEG أو SVG</label>'
            '<input id="rfile" type="file" name="file" accept=".png,.gif,.jpg,.jpeg,.svg,image/png,image/gif,image/jpeg,image/svg+xml" onchange="ringPrev()" style="' + inp + ';margin:4px 0 8px">'
            '<label style="font-size:12px;color:var(--muted)">أو الصق كود SVG</label>'
            '<textarea id="rsvg" name="svg" rows="5" dir="ltr" oninput="ringPrev()" placeholder="&lt;svg ...&gt;&lt;/svg&gt;" style="' + inp + ';margin:4px 0 8px;font-family:monospace;font-size:12px"></textarea>'
            '<div style="display:flex;justify-content:center;margin-bottom:10px"><div style="position:relative;width:96px;height:96px">'
            '<div style="position:absolute;top:12px;left:12px;width:72px;height:72px;border-radius:50%;background:var(--bg2)"></div>'
            '<img id="rprev" alt="" style="position:absolute;top:0;left:0;width:100%;height:100%"></div></div>'
            '<button class="btn" type="submit" style="width:100%">حفظ الإطار</button></form></div>')
    body = ('<div class="container" style="max-width:640px"><div class="section-title">إطارات البروفايل</div>' + _ring_card_form() + addf +
            '<div style="font-weight:900;margin:6px 2px 8px">الإطارات (' + str(len(_RING_DEF)) + ' افتراضية + ' + str(len(cust)) + ' مخصصة)</div>' + rows +
            '<div style="margin-top:12px"><a href="/admin" class="btn btn-ghost btn-sm">رجوع للوحة</a></div></div>' + _RING_JS)
    return page("admin_rings", body=body)


def _ring_html(avatar, username, size, rg, margin=""):
    _cd = _ring_custom_all().get(rg)
    if _cd is not None:
        if not _cd["enabled"]:
            return ""
        return _ring_custom_html(avatar, username, size, _cd, margin)
    if rg in _ring_off():
        return ""
    R = _RING_DEF.get(rg)
    if not R:
        return ""
    w = max(2, round(size * 0.1))
    T = size + w * 2 + 4
    if avatar:
        inner = '<img src="/static/avatars/' + esc(avatar) + '" alt="" style="width:100%;height:100%;object-fit:cover;display:block">'
    else:
        inner = esc((username or "?")[:1].upper())
    return ('<div style="position:relative;flex-shrink:0;width:%dpx;height:%dpx;display:flex;align-items:center;justify-content:center;%s">'
            '<div class="%s" style="position:absolute;top:0;left:0;right:0;bottom:0;border-radius:50%%;background:%s;box-shadow:0 0 %dpx %s88"></div>'
            '<div style="position:relative;width:%dpx;height:%dpx;border-radius:50%%;overflow:hidden;box-shadow:0 0 0 2px var(--card);background:var(--bg2);'
            'display:flex;align-items:center;justify-content:center;color:#fff;font-weight:900;font-size:%dpx">%s</div></div>'
            % (T, T, margin, "chRingSpin" if R[3] else "", R[1], w * 3, R[2], size, size, int(size * 0.4), inner))


def ring_or(old_html, avatar, username, size, uid, margin=""):
    rg = user_ring(uid)
    return _ring_html(avatar, username, size, rg, margin) or old_html


def _ring_picker_html(u):
    cur = user_ring(u["user_id"])
    cells = ""
    for k in [""] + _ring_pick_keys():
        if k:
            pic = _ring_html(u["avatar"], u["username"], 30, k)
            nm = _ring_all_defs()[k][0]
        else:
            pic = _ring_html("", "", 0, "") or (
                ('<img src="/static/avatars/' + esc(u["avatar"]) + '" alt="" style="width:30px;height:30px;border-radius:50%;object-fit:cover;display:block">')
                if u["avatar"] else
                '<div style="width:30px;height:30px;border-radius:50%;background:var(--bg2);display:flex;align-items:center;justify-content:center;font-weight:900">' + esc((u["username"] or "?")[:1].upper()) + '</div>')
            nm = "بدون"
        on = (k == cur)
        cells += ('<div data-r="%s" onclick="pickRing(this.dataset.r)" style="cursor:pointer;padding:4px 2px;border-radius:12px;border:2px solid %s;background:%s;'
                  'display:flex;flex-direction:column;align-items:center;gap:3px">%s<div style="font-size:10px;color:var(--muted)">%s</div></div>'
                  % (k, "var(--primary)" if on else "transparent", "var(--bg2)" if on else "transparent", pic, nm))
    return ('<div class="card" style="margin-bottom:20px;">'
            '<h3 style="font-size:16px;margin-bottom:6px;">إطار الصورة</h3>'
            '<div style="font-size:12px;color:var(--muted);margin-bottom:12px">يظهر حول صورتك في كل مكان بالموقع</div>'
            '<div style="display:grid;grid-template-columns:repeat(5,1fr);gap:6px;justify-items:center">' + cells + '</div>'
            '<script>function pickRing(k){fetch("/chat/ring",{method:"POST",headers:{"Content-Type":"application/json"},credentials:"same-origin",'
            'body:JSON.stringify({ring:k})}).then(function(r){return r.json();}).then(function(j){if(j.ok){location.reload();}else{alert(j.msg||"خطأ");}});}</script>'
            '</div>')


@app.route("/chat/ring", methods=["POST"])
@login_required
def chat_ring():
    _chat_ensure()
    if not _chat_origin_ok():
        return jsonify(ok=False, msg="طلب مرفوض"), 403
    u = current_user()
    k = str((request.get_json(silent=True) or {}).get("ring", ""))
    if k and k not in _ring_pick_keys():
        return jsonify(ok=False, msg="إطار غير صحيح")
    if k:
        db().execute("INSERT INTO chat_rings(user_id, ring) VALUES(?,?) ON CONFLICT(user_id) DO UPDATE SET ring=excluded.ring", (u["user_id"], k))
    else:
        db().execute("DELETE FROM chat_rings WHERE user_id=?", (u["user_id"],))
    db().commit()
    return jsonify(ok=True)


@app.route("/chat/profile/<int:uid>")
@login_required
def chat_profile(uid):
    _chat_ensure()
    u = current_user()
    r = db().execute("SELECT user_id, username, is_admin, created_at, avatar FROM users WHERE user_id=? AND is_banned=0", (uid,)).fetchone()
    if not r:
        return jsonify(ok=False, msg="المستخدم غير موجود")
    n = db().execute("SELECT COUNT(*) c FROM chat_messages WHERE sender_id=? AND to_id IS NULL AND deleted=0", (uid,)).fetchone()["c"]
    bl = db().execute("SELECT 1 FROM chat_blocks WHERE user_id=? AND blocked_id=?", (u["user_id"], uid)).fetchone()
    return jsonify(ok=True, name=r["username"], av=(r["avatar"] or ""), rg=_ring_rg_js(_chat_ring_map([uid]).get(uid, "")), adm=bool(r["is_admin"]), since=(r["created_at"] or "")[:10], msgs=n, me=(uid == u["user_id"]), blocked=bool(bl))


# CHAT_UI_V14
# CHAT_SUPPORT_V15
_CHAT_PAGE = """<div class="container" style="max-width:720px;padding:8px 10px 0">
<div style="display:none">
  <div class="section-title" style="margin:0">دردشة <svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="display:inline-block;vertical-align:middle;flex-shrink:0"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/><path d="M8 10h.01M12 10h.01M16 10h.01"/></svg></div>
  
</div>
<details id="chNote" style="font-size:12px;line-height:1.7;color:var(--muted);background:var(--card);border:1px solid var(--border);border-radius:12px;padding:6px 12px;margin-bottom:6px"><summary style="cursor:pointer;font-weight:800;color:var(--text)"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="display:inline-block;vertical-align:middle;flex-shrink:0"><path d="M10.3 3.9L1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/><path d="M12 9v4M12 17h.01"/></svg> لا تشارك كلمة المرور أو أكواد التفعيل أو بيانات الدفع مع أي شخص.</summary><div style="margin-top:6px">الإدارة لا تطلبها منك أبداً. للتواصل مع الإدارة اضغط <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="display:inline-block;vertical-align:middle;flex-shrink:0"><rect x="4" y="8" width="16" height="12" rx="3"/><path d="M12 8V5M2 13v3M22 13v3M9 13v1M15 13v1M9 17h6"/><circle cx="12" cy="4" r="1"/></svg> داخل صندوق الدردشة.</div></details>
<div style="display:flex;gap:8px;margin-bottom:10px">
  <button id="tPub" type="button" class="btn" style="flex:1;padding:11px 8px">عامة</button>
  <button id="tDm" type="button" class="btn btn-ghost" style="flex:1;padding:11px 8px">رسائل خاصة <span id="dmN"></span></button>
  <div style="position:relative"><button id="chBgBtn" type="button" aria-label="الخلفية" title="خلفية الدردشة" style="width:40px;height:40px;border-radius:50%;display:flex;align-items:center;justify-content:center;background:var(--card);border:1px solid var(--border);color:var(--primary2);padding:0;cursor:pointer"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="13.5" cy="6.5" r="1"/><circle cx="17.5" cy="10.5" r="1"/><circle cx="8.5" cy="7.5" r="1"/><circle cx="6.5" cy="12.5" r="1"/><path d="M12 2C6.5 2 2 6.5 2 12s4.5 10 10 10c.9 0 1.5-.7 1.5-1.5 0-.4-.2-.8-.4-1.1-.3-.3-.4-.7-.4-1.1 0-.8.7-1.5 1.5-1.5H16c3.3 0 6-2.7 6-6 0-4.9-4.5-8.8-10-8.8z"/></svg></button><div id="chBgPop" style="display:none;position:absolute;left:0;top:46px;z-index:50;background:var(--card);border:1px solid var(--border);border-radius:16px;padding:10px;box-shadow:0 10px 30px rgba(0,0,0,.45);gap:10px;flex-wrap:wrap;width:196px;direction:rtl"></div></div>
</div>
<div id="chList" style="display:none">
  <style>#chFind:focus{outline:none;border-color:var(--primary2)}</style>
  <div class="card" style="padding:10px;margin-bottom:10px;display:flex;gap:8px;align-items:center">
    <input id="chFind" autocomplete="off" maxlength="40" placeholder="ابحث بالاسم أو الآيدي..." style="flex:1;min-width:0;padding:12px 16px;background:var(--bg2);color:var(--text);border:1px solid var(--border);border-radius:24px">
    <button id="chGo" type="button" aria-label="بحث" style="width:44px;height:44px;border-radius:50%;border:0;flex-shrink:0;display:flex;align-items:center;justify-content:center;background:var(--gradient);color:#fff;padding:0;cursor:pointer"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><circle cx="11" cy="11" r="7"/><path d="M21 21l-4.3-4.3"/></svg></button>
  </div>
  <div id="chRes" style="display:none;gap:8px"></div>
  <div id="chConvos" style="display:grid;gap:8px"></div>
</div>
<div id="chRoom">
  <div id="chHead" style="display:none;align-items:center;justify-content:space-between;gap:8px;margin-bottom:8px">
    <button id="chBack" type="button" class="btn btn-ghost btn-sm">رجوع</button>
    <b id="chName"></b>
    <button id="chBlk" type="button" class="btn btn-ghost btn-sm">حظر</button>
  </div>
  <div id="chWrap" class="chWrap" data-bg="doodle">
  <div id="chBox" style="height:60vh;min-height:220px;overflow-y:auto;overscroll-behavior:contain;background:transparent;border-radius:16px;padding:8px 10px 78px;position:relative;z-index:1"></div>
  <button id="chDown" type="button" aria-label="للأسفل" style="display:none;position:absolute;left:12px;bottom:16px;z-index:6;width:40px;height:40px;border-radius:50%;align-items:center;justify-content:center;background:var(--card);border:1px solid var(--border);color:var(--text);padding:0;box-shadow:0 4px 14px rgba(0,0,0,.4);cursor:pointer"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M6 9l6 6 6-6"/></svg></button>
  <a href="/support" class="chSup" title="التواصل مع الدعم" style="position:absolute;right:22px;bottom:18px;z-index:5;filter:drop-shadow(0 2px 6px rgba(0,0,0,.45));direction:rtl;display:flex;flex-direction:column;align-items:center;gap:2px;text-decoration:none"><span style="width:34px;height:34px;border-radius:50%;display:flex;align-items:center;justify-content:center;background:var(--card);border:2px solid var(--primary);color:var(--primary)"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="4" y="8" width="16" height="12" rx="3"/><path d="M12 8V5M2 13v3M22 13v3M9 13v1M15 13v1M9 17h6"/><circle cx="12" cy="4" r="1"/></svg></span><span style="font-size:10px;font-weight:800;color:var(--text)">الدعم</span></a>
  </div>
  <style>.refresh-float-btn,.refresh-float-btn-force{display:none!important}@keyframes chSpin{to{transform:rotate(360deg)}}@keyframes chBotFloat{0%,100%{transform:translateY(0)}50%{transform:translateY(-4px)}}@keyframes chBotPulse{0%{box-shadow:0 0 0 0 rgba(120,120,255,.5)}70%{box-shadow:0 0 0 9px rgba(120,120,255,0)}100%{box-shadow:0 0 0 0 rgba(120,120,255,0)}}.chSup{animation:chBotFloat 2.6s ease-in-out infinite}.chSup span:first-child{animation:chBotPulse 2.6s ease-out infinite}.chRingSpin{animation:chSpin 4s linear infinite}@media(prefers-reduced-motion:reduce){.chSup,.chSup span:first-child,.chRingSpin{animation:none}}.chWrap{position:relative;border:1px solid var(--border);border-radius:16px;overflow:hidden;background:linear-gradient(160deg,#0e1326,#151b3d 55%,#0c1a2c)}.chWrap::before{content:"";position:absolute;top:0;right:0;bottom:0;left:0;z-index:0;pointer-events:none;background:#fff;opacity:.1;-webkit-mask-image:url("data:image/svg+xml,%3Csvg xmlns=%22http://www.w3.org/2000/svg%22 width=%22260%22 height=%22260%22 viewBox=%220 0 260 260%22 fill=%22none%22 stroke=%22%23000%22 stroke-width=%221.5%22 stroke-linecap=%22round%22 stroke-linejoin=%22round%22%3E%3Cg transform=%22translate(14 12) rotate(-12 12 12) scale(0.9)%22%3E%3Cpath d=%22M20.8 4.6a5.5 5.5 0 0 0-7.8 0L12 5.7l-1-1.1a5.5 5.5 0 0 0-7.8 7.8l1 1.1L12 21.2l7.8-7.7 1-1.1a5.5 5.5 0 0 0 0-7.8z%22/%3E%3C/g%3E%3Cg transform=%22translate(92 6) rotate(10 12 12) scale(0.8)%22%3E%3Cpath d=%22M12 2l3.1 6.3 6.9 1-5 4.9 1.2 6.8L12 17.8 5.8 21l1.2-6.8-5-4.9 6.9-1z%22/%3E%3C/g%3E%3Cg transform=%22translate(168 14) rotate(-8 12 12) scale(0.95)%22%3E%3Cpath d=%22M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z%22/%3E%3C/g%3E%3Cg transform=%22translate(226 8) rotate(15 12 12) scale(0.9)%22%3E%3Cpath d=%22M22 2L11 13M22 2l-7 20-4-9-9-4 20-7z%22/%3E%3C/g%3E%3Cg transform=%22translate(50 52) rotate(6 12 12) scale(1)%22%3E%3Cpath d=%22M18 10h-1.3A8 8 0 1 0 9 20h9a5 5 0 0 0 0-10z%22/%3E%3C/g%3E%3Cg transform=%22translate(128 56) rotate(-10 12 12) scale(0.95)%22%3E%3Cpath d=%22M23 19a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4l2-3h6l2 3h4a2 2 0 0 1 2 2z%22/%3E%3Ccircle cx=%2212%22 cy=%2213%22 r=%224%22/%3E%3C/g%3E%3Cg transform=%22translate(200 62) rotate(12 12 12) scale(0.85)%22%3E%3Cpath d=%22M9 18V5l12-2v13%22/%3E%3Ccircle cx=%226%22 cy=%2218%22 r=%223%22/%3E%3Ccircle cx=%2218%22 cy=%2216%22 r=%223%22/%3E%3C/g%3E%3Cg transform=%22translate(8 98) rotate(8 12 12) scale(0.95)%22%3E%3Crect x=%223%22 y=%228%22 width=%2218%22 height=%224%22/%3E%3Crect x=%225%22 y=%2212%22 width=%2214%22 height=%229%22/%3E%3Cpath d=%22M12 8v13M12 8H7.5a2.5 2.5 0 0 1 0-5C11 3 12 8 12 8zM12 8h4.5a2.5 2.5 0 0 0 0-5C13 3 12 8 12 8z%22/%3E%3C/g%3E%3Cg transform=%22translate(84 102) rotate(-14 12 12) scale(0.9)%22%3E%3Cpath d=%22M13 2L3 14h9l-1 8 10-12h-9z%22/%3E%3C/g%3E%3Cg transform=%22translate(150 100) rotate(6 12 12) scale(0.85)%22%3E%3Cpath d=%22M18 8h1a4 4 0 0 1 0 8h-1M2 8h16v9a4 4 0 0 1-4 4H6a4 4 0 0 1-4-4zM6 1v3M10 1v3M14 1v3%22/%3E%3C/g%3E%3Cg transform=%22translate(218 108) rotate(-6 12 12) scale(0.9)%22%3E%3Ccircle cx=%2212%22 cy=%2212%22 r=%2210%22/%3E%3Cpath d=%22M8 14s1.5 2 4 2 4-2 4-2M9 9h.01M15 9h.01%22/%3E%3C/g%3E%3Cg transform=%22translate(40 148) rotate(10 12 12) scale(0.85)%22%3E%3Ccircle cx=%2212%22 cy=%2212%22 r=%224%22/%3E%3Cpath d=%22M12 1v2M12 21v2M4.2 4.2l1.4 1.4M18.4 18.4l1.4 1.4M1 12h2M21 12h2M4.2 19.8l1.4-1.4M18.4 5.6l1.4-1.4%22/%3E%3C/g%3E%3Cg transform=%22translate(112 150) rotate(14 12 12) scale(0.7)%22%3E%3Cpath d=%22M20.8 4.6a5.5 5.5 0 0 0-7.8 0L12 5.7l-1-1.1a5.5 5.5 0 0 0-7.8 7.8l1 1.1L12 21.2l7.8-7.7 1-1.1a5.5 5.5 0 0 0 0-7.8z%22/%3E%3C/g%3E%3Cg transform=%22translate(176 146) rotate(-10 12 12) scale(0.9)%22%3E%3Cpath d=%22M12 2l3.1 6.3 6.9 1-5 4.9 1.2 6.8L12 17.8 5.8 21l1.2-6.8-5-4.9 6.9-1z%22/%3E%3C/g%3E%3Cg transform=%22translate(238 152) rotate(12 12 12) scale(0.7)%22%3E%3Cpath d=%22M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z%22/%3E%3C/g%3E%3Cg transform=%22translate(10 196) rotate(-18 12 12) scale(0.85)%22%3E%3Cpath d=%22M22 2L11 13M22 2l-7 20-4-9-9-4 20-7z%22/%3E%3C/g%3E%3Cg transform=%22translate(70 198) rotate(-6 12 12) scale(0.9)%22%3E%3Cpath d=%22M18 10h-1.3A8 8 0 1 0 9 20h9a5 5 0 0 0 0-10z%22/%3E%3C/g%3E%3Cg transform=%22translate(142 196) rotate(10 12 12) scale(0.8)%22%3E%3Cpath d=%22M23 19a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4l2-3h6l2 3h4a2 2 0 0 1 2 2z%22/%3E%3Ccircle cx=%2212%22 cy=%2213%22 r=%224%22/%3E%3C/g%3E%3Cg transform=%22translate(204 198) rotate(-12 12 12) scale(0.8)%22%3E%3Crect x=%223%22 y=%228%22 width=%2218%22 height=%224%22/%3E%3Crect x=%225%22 y=%2212%22 width=%2214%22 height=%229%22/%3E%3Cpath d=%22M12 8v13M12 8H7.5a2.5 2.5 0 0 1 0-5C11 3 12 8 12 8zM12 8h4.5a2.5 2.5 0 0 0 0-5C13 3 12 8 12 8z%22/%3E%3C/g%3E%3Cg transform=%22translate(250 206) rotate(8 12 12) scale(0.7)%22%3E%3Cpath d=%22M9 18V5l12-2v13%22/%3E%3Ccircle cx=%226%22 cy=%2218%22 r=%223%22/%3E%3Ccircle cx=%2218%22 cy=%2216%22 r=%223%22/%3E%3C/g%3E%3Ccircle cx=%2264%22 cy=%2216%22 r=%221.6%22/%3E%3Ccircle cx=%22120%22 cy=%2224%22 r=%221.6%22/%3E%3Ccircle cx=%22196%22 cy=%2236%22 r=%221.6%22/%3E%3Ccircle cx=%2228%22 cy=%2276%22 r=%221.6%22/%3E%3Ccircle cx=%22108%22 cy=%2280%22 r=%221.6%22/%3E%3Ccircle cx=%22176%22 cy=%2286%22 r=%221.6%22/%3E%3Ccircle cx=%22250%22 cy=%2286%22 r=%221.6%22/%3E%3Ccircle cx=%2260%22 cy=%22124%22 r=%221.6%22/%3E%3Ccircle cx=%22140%22 cy=%22128%22 r=%221.6%22/%3E%3Ccircle cx=%22204%22 cy=%22134%22 r=%221.6%22/%3E%3Ccircle cx=%2224%22 cy=%22176%22 r=%221.6%22/%3E%3Ccircle cx=%2296%22 cy=%22178%22 r=%221.6%22/%3E%3Ccircle cx=%22176%22 cy=%22178%22 r=%221.6%22/%3E%3Ccircle cx=%22240%22 cy=%22184%22 r=%221.6%22/%3E%3Ccircle cx=%2250%22 cy=%22236%22 r=%221.6%22/%3E%3Ccircle cx=%22120%22 cy=%22238%22 r=%221.6%22/%3E%3Ccircle cx=%22190%22 cy=%22240%22 r=%221.6%22/%3E%3Ccircle cx=%22236%22 cy=%22238%22 r=%221.6%22/%3E%3C/svg%3E");mask-image:url("data:image/svg+xml,%3Csvg xmlns=%22http://www.w3.org/2000/svg%22 width=%22260%22 height=%22260%22 viewBox=%220 0 260 260%22 fill=%22none%22 stroke=%22%23000%22 stroke-width=%221.5%22 stroke-linecap=%22round%22 stroke-linejoin=%22round%22%3E%3Cg transform=%22translate(14 12) rotate(-12 12 12) scale(0.9)%22%3E%3Cpath d=%22M20.8 4.6a5.5 5.5 0 0 0-7.8 0L12 5.7l-1-1.1a5.5 5.5 0 0 0-7.8 7.8l1 1.1L12 21.2l7.8-7.7 1-1.1a5.5 5.5 0 0 0 0-7.8z%22/%3E%3C/g%3E%3Cg transform=%22translate(92 6) rotate(10 12 12) scale(0.8)%22%3E%3Cpath d=%22M12 2l3.1 6.3 6.9 1-5 4.9 1.2 6.8L12 17.8 5.8 21l1.2-6.8-5-4.9 6.9-1z%22/%3E%3C/g%3E%3Cg transform=%22translate(168 14) rotate(-8 12 12) scale(0.95)%22%3E%3Cpath d=%22M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z%22/%3E%3C/g%3E%3Cg transform=%22translate(226 8) rotate(15 12 12) scale(0.9)%22%3E%3Cpath d=%22M22 2L11 13M22 2l-7 20-4-9-9-4 20-7z%22/%3E%3C/g%3E%3Cg transform=%22translate(50 52) rotate(6 12 12) scale(1)%22%3E%3Cpath d=%22M18 10h-1.3A8 8 0 1 0 9 20h9a5 5 0 0 0 0-10z%22/%3E%3C/g%3E%3Cg transform=%22translate(128 56) rotate(-10 12 12) scale(0.95)%22%3E%3Cpath d=%22M23 19a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4l2-3h6l2 3h4a2 2 0 0 1 2 2z%22/%3E%3Ccircle cx=%2212%22 cy=%2213%22 r=%224%22/%3E%3C/g%3E%3Cg transform=%22translate(200 62) rotate(12 12 12) scale(0.85)%22%3E%3Cpath d=%22M9 18V5l12-2v13%22/%3E%3Ccircle cx=%226%22 cy=%2218%22 r=%223%22/%3E%3Ccircle cx=%2218%22 cy=%2216%22 r=%223%22/%3E%3C/g%3E%3Cg transform=%22translate(8 98) rotate(8 12 12) scale(0.95)%22%3E%3Crect x=%223%22 y=%228%22 width=%2218%22 height=%224%22/%3E%3Crect x=%225%22 y=%2212%22 width=%2214%22 height=%229%22/%3E%3Cpath d=%22M12 8v13M12 8H7.5a2.5 2.5 0 0 1 0-5C11 3 12 8 12 8zM12 8h4.5a2.5 2.5 0 0 0 0-5C13 3 12 8 12 8z%22/%3E%3C/g%3E%3Cg transform=%22translate(84 102) rotate(-14 12 12) scale(0.9)%22%3E%3Cpath d=%22M13 2L3 14h9l-1 8 10-12h-9z%22/%3E%3C/g%3E%3Cg transform=%22translate(150 100) rotate(6 12 12) scale(0.85)%22%3E%3Cpath d=%22M18 8h1a4 4 0 0 1 0 8h-1M2 8h16v9a4 4 0 0 1-4 4H6a4 4 0 0 1-4-4zM6 1v3M10 1v3M14 1v3%22/%3E%3C/g%3E%3Cg transform=%22translate(218 108) rotate(-6 12 12) scale(0.9)%22%3E%3Ccircle cx=%2212%22 cy=%2212%22 r=%2210%22/%3E%3Cpath d=%22M8 14s1.5 2 4 2 4-2 4-2M9 9h.01M15 9h.01%22/%3E%3C/g%3E%3Cg transform=%22translate(40 148) rotate(10 12 12) scale(0.85)%22%3E%3Ccircle cx=%2212%22 cy=%2212%22 r=%224%22/%3E%3Cpath d=%22M12 1v2M12 21v2M4.2 4.2l1.4 1.4M18.4 18.4l1.4 1.4M1 12h2M21 12h2M4.2 19.8l1.4-1.4M18.4 5.6l1.4-1.4%22/%3E%3C/g%3E%3Cg transform=%22translate(112 150) rotate(14 12 12) scale(0.7)%22%3E%3Cpath d=%22M20.8 4.6a5.5 5.5 0 0 0-7.8 0L12 5.7l-1-1.1a5.5 5.5 0 0 0-7.8 7.8l1 1.1L12 21.2l7.8-7.7 1-1.1a5.5 5.5 0 0 0 0-7.8z%22/%3E%3C/g%3E%3Cg transform=%22translate(176 146) rotate(-10 12 12) scale(0.9)%22%3E%3Cpath d=%22M12 2l3.1 6.3 6.9 1-5 4.9 1.2 6.8L12 17.8 5.8 21l1.2-6.8-5-4.9 6.9-1z%22/%3E%3C/g%3E%3Cg transform=%22translate(238 152) rotate(12 12 12) scale(0.7)%22%3E%3Cpath d=%22M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z%22/%3E%3C/g%3E%3Cg transform=%22translate(10 196) rotate(-18 12 12) scale(0.85)%22%3E%3Cpath d=%22M22 2L11 13M22 2l-7 20-4-9-9-4 20-7z%22/%3E%3C/g%3E%3Cg transform=%22translate(70 198) rotate(-6 12 12) scale(0.9)%22%3E%3Cpath d=%22M18 10h-1.3A8 8 0 1 0 9 20h9a5 5 0 0 0 0-10z%22/%3E%3C/g%3E%3Cg transform=%22translate(142 196) rotate(10 12 12) scale(0.8)%22%3E%3Cpath d=%22M23 19a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4l2-3h6l2 3h4a2 2 0 0 1 2 2z%22/%3E%3Ccircle cx=%2212%22 cy=%2213%22 r=%224%22/%3E%3C/g%3E%3Cg transform=%22translate(204 198) rotate(-12 12 12) scale(0.8)%22%3E%3Crect x=%223%22 y=%228%22 width=%2218%22 height=%224%22/%3E%3Crect x=%225%22 y=%2212%22 width=%2214%22 height=%229%22/%3E%3Cpath d=%22M12 8v13M12 8H7.5a2.5 2.5 0 0 1 0-5C11 3 12 8 12 8zM12 8h4.5a2.5 2.5 0 0 0 0-5C13 3 12 8 12 8z%22/%3E%3C/g%3E%3Cg transform=%22translate(250 206) rotate(8 12 12) scale(0.7)%22%3E%3Cpath d=%22M9 18V5l12-2v13%22/%3E%3Ccircle cx=%226%22 cy=%2218%22 r=%223%22/%3E%3Ccircle cx=%2218%22 cy=%2216%22 r=%223%22/%3E%3C/g%3E%3Ccircle cx=%2264%22 cy=%2216%22 r=%221.6%22/%3E%3Ccircle cx=%22120%22 cy=%2224%22 r=%221.6%22/%3E%3Ccircle cx=%22196%22 cy=%2236%22 r=%221.6%22/%3E%3Ccircle cx=%2228%22 cy=%2276%22 r=%221.6%22/%3E%3Ccircle cx=%22108%22 cy=%2280%22 r=%221.6%22/%3E%3Ccircle cx=%22176%22 cy=%2286%22 r=%221.6%22/%3E%3Ccircle cx=%22250%22 cy=%2286%22 r=%221.6%22/%3E%3Ccircle cx=%2260%22 cy=%22124%22 r=%221.6%22/%3E%3Ccircle cx=%22140%22 cy=%22128%22 r=%221.6%22/%3E%3Ccircle cx=%22204%22 cy=%22134%22 r=%221.6%22/%3E%3Ccircle cx=%2224%22 cy=%22176%22 r=%221.6%22/%3E%3Ccircle cx=%2296%22 cy=%22178%22 r=%221.6%22/%3E%3Ccircle cx=%22176%22 cy=%22178%22 r=%221.6%22/%3E%3Ccircle cx=%22240%22 cy=%22184%22 r=%221.6%22/%3E%3Ccircle cx=%2250%22 cy=%22236%22 r=%221.6%22/%3E%3Ccircle cx=%22120%22 cy=%22238%22 r=%221.6%22/%3E%3Ccircle cx=%22190%22 cy=%22240%22 r=%221.6%22/%3E%3Ccircle cx=%22236%22 cy=%22238%22 r=%221.6%22/%3E%3C/svg%3E");-webkit-mask-size:260px 260px;mask-size:260px 260px}[data-theme="light"] .chWrap::before{background:#1e293b;opacity:.1}[data-theme="light"] .chWrap[data-bg="doodle"]{background:linear-gradient(160deg,#e6ecff,#f1e7ff 55%,#e2f3ff)}.chWrap[data-bg="aurora"]{background:linear-gradient(150deg,#1b1147,#3b1d7a 45%,#0e5a7a)}.chWrap[data-bg="night"]{background:#05060a}.chWrap[data-bg="sunset"]{background:linear-gradient(160deg,#3a1244,#8a2a5c 50%,#c2552d)}.chWrap[data-bg="forest"]{background:linear-gradient(160deg,#08201c,#0f4a3c 55%,#1c6b4a)}.chWrap[data-bg="plain"]{background:var(--bg2)}.chWrap[data-bg="plain"]::before{display:none}.chSendBtn{width:48px;height:48px;border-radius:50%;border:0;flex-shrink:0;display:flex;align-items:center;justify-content:center;background:var(--gradient);color:#fff;box-shadow:0 4px 14px rgba(99,102,241,.45);opacity:.78;transition:transform .15s,opacity .2s;cursor:pointer;padding:0}.chSendBtn.on{opacity:1}.chSendBtn:active{transform:scale(.88)}.chSendBtn svg{transform:scaleX(-1)}html.chLock,html.chLock body{overflow:hidden;overscroll-behavior:none}html.chKb .bottom-nav,html.chKb #chNote,html.chKb #topNavWrap,html.chKb #pageHead{display:none!important}html.chLock body.mt-ready .container{animation:none!important;transform:none!important}html.chKb #chRoom{position:fixed;left:0;right:0;top:0;z-index:9000;display:flex!important;flex-direction:column;background:var(--bg);padding:6px 8px;box-sizing:border-box}html.chKb #chRoom .chWrap{flex:1 1 0;min-height:0}html.chKb #chBox{height:100%!important;min-height:0!important}html.chKb .chTabs{display:none!important}#chIn:focus{outline:none;border-color:var(--primary2)}.chSw{width:40px;height:40px;border-radius:50%;border:2px solid var(--border);cursor:pointer;padding:0}.chSw.sel{border-color:var(--primary2);box-shadow:0 0 0 2px var(--primary2)}</style>
  <div id="chBar" style="display:flex;gap:8px;margin-top:8px;align-items:center">
    <input id="chIn" maxlength="500" autocomplete="off" placeholder="اكتب رسالة..." style="flex:1;min-width:0;padding:13px 18px;background:var(--card);color:var(--text);border:1px solid var(--border);border-radius:26px">
    <button id="chSend" type="button" class="chSendBtn" aria-label="إرسال"><svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M22 2L11 13"/><path d="M22 2l-7 20-4-9-9-4 20-7z"/></svg></button>
  </div>
</div>
<div id="chMsg" style="font-size:13px;margin-top:4px;min-height:0"></div>
</div>
<script>
(function(){
  var ME=__ME__, ADMIN=__ADMIN__, OPEN=__WITH__, room='pub', last=0, tmr=null, first=true, view='pub';
  var $=function(i){return document.getElementById(i);};
  function el(t,css,txt){var e=document.createElement(t);if(css)e.style.cssText=css;if(txt!=null)e.textContent=txt;return e;}
  function post(u,d){return fetch(u,{method:'POST',headers:{'Content-Type':'application/json'},credentials:'same-origin',body:JSON.stringify(d||{})}).then(function(r){return r.json();});}
  function get(u){return fetch(u,{credentials:'same-origin'}).then(function(r){return r.json();});}
  function say(t,ok){var m=$('chMsg');m.textContent=t||'';m.style.color=ok?'var(--success)':'var(--danger)';if(typeof fit==='function')fit();}
  function fmt(t){try{return new Date(String(t).replace(' ','T')+'Z').toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'});}catch(e){return '';}}
  var RINGS={
    gold:{n:'ذهبي',g:'conic-gradient(#fde68a,#f59e0b,#b45309,#fde68a,#f59e0b,#fde68a)',glow:'#f59e0b'},
    neon:{n:'نيون',g:'conic-gradient(#22d3ee,#6366f1,#a855f7,#22d3ee)',glow:'#6366f1',spin:1},
    fire:{n:'ناري',g:'conic-gradient(#ef4444,#f97316,#facc15,#ef4444)',glow:'#f97316',spin:1},
    ocean:{n:'محيط',g:'conic-gradient(#06b6d4,#3b82f6,#1e3a8a,#06b6d4)',glow:'#3b82f6'},
    emerald:{n:'زمردي',g:'conic-gradient(#34d399,#059669,#a7f3d0,#34d399)',glow:'#10b981'},
    royal:{n:'ملكي',g:'conic-gradient(#c084fc,#ec4899,#7c3aed,#c084fc)',glow:'#a855f7',spin:1},
    rainbow:{n:'ألوان',g:'conic-gradient(#ef4444,#f59e0b,#eab308,#22c55e,#06b6d4,#3b82f6,#d946ef,#ef4444)',glow:'#a855f7',spin:1},
    ice:{n:'جليدي',g:'conic-gradient(#e0f2fe,#7dd3fc,#ffffff,#7dd3fc,#e0f2fe)',glow:'#7dd3fc'},
    dark:{n:'ظلام',g:'conic-gradient(#111111,#6b7280,#111111,#9ca3af,#111111)',glow:'#6b7280'}
  };
  function av(n,sz,img,rg){
    var d=avBase(n,sz,img), R=RINGS[rg];
    if(!R&&typeof rg==='string'&&rg.indexOf('c:')===0){
      var w2=Math.max(2,Math.round(sz*0.1)), T2=sz+w2*2+4;
      var o2=el('div','position:relative;flex-shrink:0;width:'+T2+'px;height:'+T2+'px;display:flex;align-items:center;justify-content:center');
      var im2=document.createElement('img');im2.alt='';im2.src=rg.slice(2);
      im2.style.cssText='position:absolute;top:0;left:0;width:100%;height:100%;pointer-events:none;object-fit:contain;z-index:2';
      d.style.position='relative';o2.appendChild(d);o2.appendChild(im2);return o2;
    }
    if(!R)return d;
    var w=Math.max(2,Math.round(sz*0.1)), T=sz+w*2+4;
    var o=el('div','position:relative;flex-shrink:0;width:'+T+'px;height:'+T+'px;display:flex;align-items:center;justify-content:center');
    var r=el('div','position:absolute;top:0;left:0;right:0;bottom:0;border-radius:50%;background:'+R.g+';box-shadow:0 0 '+(w*3)+'px '+R.glow+'88');
    if(R.spin)r.className='chRingSpin';
    d.style.position='relative';d.style.boxShadow='0 0 0 2px var(--card)';
    o.appendChild(r);o.appendChild(d);return o;
  }
  function hue(n){var h=0;for(var i=0;i<n.length;i++)h=(h*31+n.charCodeAt(i))%360;return h;}
  function avBase(n,sz,img){
    var L=(n||'?').charAt(0).toUpperCase();
    var d=el('div','width:'+sz+'px;height:'+sz+'px;border-radius:50%;overflow:hidden;flex-shrink:0;display:flex;align-items:center;justify-content:center;font-weight:900;font-size:'+Math.round(sz*0.45)+'px;color:#fff;background:linear-gradient(135deg,hsl('+hue(n)+',70%,52%),hsl('+((hue(n)+45)%360)+',70%,38%))',L);
    if(img){var im=document.createElement('img');im.alt='';im.style.cssText='width:100%;height:100%;object-fit:cover;display:block';im.onerror=function(){d.textContent=L;};im.src='/static/avatars/'+encodeURIComponent(img);d.textContent='';d.appendChild(im);}
    return d;
  }
  function stat(k,v){var d=el('div','flex:1;background:var(--bg2);border:1px solid var(--border);border-radius:12px;padding:10px 6px');d.appendChild(el('div','font-size:15px;font-weight:900',v));d.appendChild(el('div','font-size:11px;color:var(--muted);margin-top:2px',k));return d;}
  function prof(uid){
    if(!uid)return;
    get('/chat/profile/'+uid).then(function(j){
      if(!j.ok){say(j.msg||'تعذّر عرض الملف',false);return;}
      var ov=el('div','position:fixed;top:0;left:0;right:0;bottom:0;background:rgba(0,0,0,.6);z-index:9999;display:flex;align-items:center;justify-content:center;padding:16px');
      var c=el('div','width:100%;max-width:320px;background:var(--card);border:1px solid var(--border);border-radius:22px;padding:24px 18px 18px;text-align:center;box-shadow:0 12px 40px rgba(0,0,0,.5)');
      var a;function big(rg){var x=av(j.name,88,j.av,rg);x.style.margin='0 auto 12px';x.style.borderRadius='50%';x.style.boxShadow='0 6px 20px rgba(0,0,0,.35)';if(a)c.replaceChild(x,a);else c.appendChild(x);a=x;}big(j.rg);
      c.appendChild(el('div','font-size:21px;font-weight:900;word-break:break-word',j.name));
      if(j.adm)c.appendChild(el('div','display:inline-block;margin-top:6px;font-size:11px;font-weight:900;padding:3px 12px;border-radius:12px;background:var(--success);color:#fff','الإدارة'));
      var row=el('div','display:flex;gap:8px;margin:16px 0 14px');row.appendChild(stat('عضو منذ',j.since||'-'));row.appendChild(stat('رسائل عامة',String(j.msgs)));c.appendChild(row);
      if(j.me){var ea=el('a','display:block;margin:0 0 14px;font-size:12px;color:var(--primary2);text-decoration:none','تغيير إطار الصورة من تعديل البروفايل');ea.href='/profile/edit';c.appendChild(ea);}
      function close(){ov.remove();if(window.__chRingChanged){window.__chRingChanged=0;enter(room,$('chName').textContent);}}
      if(!j.me){
        var bm=el('button','width:100%;margin-bottom:8px','مراسلة خاصة');bm.type='button';bm.className='btn';bm.onclick=function(){close();show('dm');enter(String(uid),j.name);};c.appendChild(bm);
        var bb=el('button','width:100%;margin-bottom:8px',j.blocked?'إلغاء الحظر':'حظر المستخدم');bb.type='button';bb.className='btn btn-ghost';bb.onclick=function(){post('/chat/block/'+uid).then(function(k){if(k.ok){say(k.blocked?'تم حظر المستخدم':'أُلغي الحظر',true);close();}});};c.appendChild(bb);
      }
      var bc=el('button','width:100%','إغلاق');bc.type='button';bc.className='btn btn-ghost';bc.onclick=close;c.appendChild(bc);
      ov.onclick=function(e){if(e.target===ov)close();};ov.appendChild(c);document.body.appendChild(ov);
    });
  }
  var lastM=null,lastDay='';
  var WD=['الأحد','الاثنين','الثلاثاء','الأربعاء','الخميس','الجمعة','السبت'];
  function pd(t){var d=new Date(String(t).replace(' ','T')+'Z');return isNaN(d.getTime())?null:d;}
  function dkey(d){return d.getFullYear()+'-'+d.getMonth()+'-'+d.getDate();}
  function dlabel(d){
    var n=new Date(), a=new Date(n.getFullYear(),n.getMonth(),n.getDate()), b=new Date(d.getFullYear(),d.getMonth(),d.getDate());
    var diff=Math.round((a-b)/86400000);
    if(diff===0)return 'اليوم';
    if(diff===1)return 'أمس';
    if(diff>1&&diff<7)return WD[d.getDay()];
    var mm=d.getMonth()+1, dd=d.getDate();
    return d.getFullYear()+'/'+(mm<10?'0':'')+mm+'/'+(dd<10?'0':'')+dd;
  }
  function addMsg(box,m){
    var d=pd(m.t), k=d?dkey(d):'';
    if(d&&k!==lastDay){
      var s=el('div','display:flex;justify-content:center;margin:12px 0 6px');
      s.appendChild(el('span','font-size:11px;font-weight:800;color:#fff;background:rgba(15,20,40,.55);border:1px solid rgba(255,255,255,.14);-webkit-backdrop-filter:blur(6px);backdrop-filter:blur(6px);border-radius:12px;padding:3px 12px',dlabel(d)));
      box.appendChild(s);lastDay=k;lastM=null;
    }
    var grp=!!(lastM&&lastM.d&&d&&lastM.uid===m.uid&&(d-lastM.d)>=0&&(d-lastM.d)<300000);
    box.appendChild(bubble(m,grp));
    lastM={uid:m.uid,d:d};
  }
  function bubble(m,grp){
    var mine=m.me, w=el('div','display:flex;flex-direction:column;align-items:'+(mine?'flex-end':'flex-start')+';margin:'+(grp?'2px':'8px')+' 0 2px');
    var rad=grp?'16px':(mine?'16px 16px 4px 16px':'16px 16px 16px 4px');
    var b=el('div','max-width:84%;padding:'+(grp?'6px 12px':'8px 12px')+';border-radius:'+rad+';background:'+(mine?'var(--gradient)':'var(--card)')+';color:'+(mine?'#fff':'var(--text)')+';border:1px solid '+(mine?'rgba(255,255,255,.18)':'var(--border)')+';box-shadow:0 2px 6px rgba(0,0,0,.22)');
    if(!grp){
      var h=el('div','display:flex;align-items:center;gap:7px;margin-bottom:5px;cursor:pointer');
      h.appendChild(av(m.name,26,m.av,m.rg));
      var nm=el('span','font-size:12px;font-weight:800',m.name);if(m.adm&&!mine)nm.style.color='var(--success)';h.appendChild(nm);
      if(m.adm)h.appendChild(el('span','font-size:9px;font-weight:900;padding:1px 7px;border-radius:8px;background:var(--success);color:#fff','الإدارة'));
      h.onclick=function(){prof(m.uid);};
      b.appendChild(h);
    }
    b.appendChild(el('div','font-size:14px;line-height:1.6;white-space:pre-wrap;word-break:break-word',m.text));
    var f=el('div','display:flex;gap:10px;align-items:center;margin-top:4px;font-size:10px;opacity:.8');
    f.appendChild(el('span','',fmt(m.t)));
    if(!mine){var r=el('a','cursor:pointer;text-decoration:underline','إبلاغ');r.onclick=function(){if(confirm('إبلاغ الإدارة عن هذه الرسالة؟'))post('/chat/report/'+m.id).then(function(j){say(j.ok?'تم إرسال البلاغ للإدارة':'تعذّر الإبلاغ',!!j.ok);});};f.appendChild(r);}
    if(mine||ADMIN){var d2=el('a','cursor:pointer;text-decoration:underline','حذف');d2.onclick=function(){post('/chat/del/'+m.id).then(function(j){if(j.ok)w.remove();});};f.appendChild(d2);}
    b.appendChild(f);w.appendChild(b);return w;
  }
  function poll(){
    clearTimeout(tmr);
    get('/chat/poll?room='+room+'&after='+last).then(function(j){
      if(!j.ok){if(j.msg)say(j.msg,false);return;}
      var box=$('chBox'), near=first||(box.scrollHeight-box.scrollTop-box.clientHeight<90);
      j.msgs.forEach(function(m){addMsg(box,m);if(m.id>last)last=m.id;});
      if(near&&j.msgs.length)box.scrollTop=box.scrollHeight;
      first=false;
    }).catch(function(){}).then(function(){tmr=setTimeout(poll,document.hidden?9000:3500);});
  }
  function enter(r,name){
    room=r;last=0;first=true;lastM=null;lastDay='';$('chBox').innerHTML='';say('');
    $('chHead').style.display=(r==='pub')?'none':'flex';$('chName').textContent=name||'';$('chName').style.cssText='cursor:pointer;text-decoration:underline';$('chName').onclick=function(){if(r!=='pub')prof(parseInt(r,10));};
    fit();poll();
  }
  function show(v){
    view=v;lockSet(v!=='list');
    $('chList').style.display=(v==='list')?'block':'none';
    $('chRoom').style.display=(v==='list')?'none':'block';
    $('tPub').className='btn'+(v==='pub'?'':' btn-ghost');$('tDm').className='btn'+(v==='pub'?' btn-ghost':'');
  }
  function loadConvos(){
    get('/chat/convos').then(function(j){
      var box=$('chConvos');box.innerHTML='';var tot=0;
      if(!j.ok||!j.convos.length){box.appendChild(el('div','text-align:center;color:var(--muted);font-size:13px;padding:14px','لا توجد محادثات بعد.'));}
      else j.convos.forEach(function(c){
        tot+=c.unread;
        var r=el('div','padding:12px;background:var(--card);border:1px solid var(--border);border-radius:12px;cursor:pointer;display:flex;justify-content:space-between;align-items:center;gap:8px');
        var l=el('div','min-width:0');l.appendChild(el('b','',c.name));l.appendChild(el('div','font-size:12px;color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:60vw',c.last));
        var lw=el('div','display:flex;align-items:center;gap:10px;min-width:0');lw.appendChild(av(c.name,40,c.av,c.rg));lw.appendChild(l);r.appendChild(lw);if(c.unread)r.appendChild(el('span','background:#ef4444;color:#fff;border-radius:10px;padding:2px 8px;font-size:11px;font-weight:900',String(c.unread)));
        r.onclick=function(){show('dm');enter(String(c.id),c.name);};box.appendChild(r);
      });
      $('dmN').textContent=tot?('('+tot+')'):'';
    });
  }
  $('tPub').onclick=function(){show('pub');enter('pub','');};
  $('tDm').onclick=function(){show('list');clearTimeout(tmr);loadConvos();};
  $('chBack').onclick=function(){show('list');clearTimeout(tmr);loadConvos();};
  var stk=0, stm=null;
  function note(res,t){res.innerHTML='';res.appendChild(el('div','text-align:center;color:var(--muted);font-size:13px;padding:16px',t));}
  function hl(box,name,q){
    var i=q?name.toLowerCase().indexOf(q.toLowerCase()):-1;
    if(i<0){box.textContent=name;return;}
    box.appendChild(document.createTextNode(name.slice(0,i)));
    box.appendChild(el('span','color:var(--primary2)',name.slice(i,i+q.length)));
    box.appendChild(document.createTextNode(name.slice(i+q.length)));
  }
  function doSearch(){
    var v=$('chFind').value.trim(), res=$('chRes'), cv=$('chConvos');
    clearTimeout(stm);
    if(!v){stk++;res.innerHTML='';res.style.display='none';cv.style.display='grid';return;}
    cv.style.display='none';res.style.display='grid';
    if(v.length<2){stk++;note(res,'اكتب حرفين على الأقل');return;}
    var my=++stk;note(res,'جاري البحث...');
    get('/chat/search?q='+encodeURIComponent(v)).then(function(j){
      if(my!==stk)return;
      if(!j.ok){note(res,j.msg||'تعذّر البحث');return;}
      if(!j.users.length){note(res,'لا توجد نتائج');return;}
      res.innerHTML='';
      j.users.forEach(function(x){
        var r=el('div','padding:10px 12px;background:var(--card);border:1px solid var(--border);border-radius:14px;cursor:pointer;display:flex;align-items:center;justify-content:space-between;gap:8px');
        var l=el('div','display:flex;align-items:center;gap:10px;min-width:0');
        l.appendChild(av(x.name,40,x.av,x.rg));
        var t=el('div','min-width:0');var nm=el('b','word-break:break-word');hl(nm,x.name,v);t.appendChild(nm);
        if(x.adm)t.appendChild(el('div','font-size:10px;font-weight:900;color:var(--success);margin-top:2px','الإدارة'));
        l.appendChild(t);r.appendChild(l);
        r.appendChild(el('span','font-size:12px;font-weight:800;padding:6px 12px;border-radius:12px;background:var(--gradient);color:#fff;flex-shrink:0','مراسلة'));
        r.onclick=function(){$('chFind').value='';doSearch();say('');show('dm');enter(String(x.id),x.name);};
        res.appendChild(r);
      });
    }).catch(function(){if(my===stk)note(res,'فشل الاتصال');});
  }
  $('chGo').onclick=doSearch;
  $('chFind').addEventListener('input',function(){clearTimeout(stm);stm=setTimeout(doSearch,300);});
  $('chFind').addEventListener('keydown',function(e){if(e.key==='Enter'){e.preventDefault();doSearch();}});
  $('chBlk').onclick=function(){
    if(room==='pub')return;
    post('/chat/block/'+room).then(function(j){if(j.ok)say(j.blocked?'تم حظر المستخدم':'أُلغي الحظر',true);});
  };
  var sending=false;
  function sync(){var b=$('chSend');if(b)b.className='chSendBtn'+(($('chIn').value.trim())?' on':'');}
  function send(){
    var i=$('chIn'), t=i.value.trim();if(!t||sending)return;
    sending=true;
    post('/chat/send',{room:room,text:t}).then(function(j){if(j.ok){i.value='';sync();say('');first=true;poll();try{i.focus();}catch(e){}}else say(j.msg||'تعذّر الإرسال',false);}).catch(function(){say('فشل الاتصال',false);}).then(function(){sending=false;});
  }
  $('chSend').onclick=send;
  $('chSend').addEventListener('mousedown',function(e){e.preventDefault();});
  $('chIn').addEventListener('input',sync);
  var BGS=[['doodle','دودل','linear-gradient(160deg,#0e1326,#151b3d 55%,#0c1a2c)'],['aurora','شفق','linear-gradient(150deg,#1b1147,#3b1d7a 45%,#0e5a7a)'],['night','ليلي','#05060a'],['sunset','غروب','linear-gradient(160deg,#3a1244,#8a2a5c 50%,#c2552d)'],['forest','غابة','linear-gradient(160deg,#08201c,#0f4a3c 55%,#1c6b4a)'],['plain','سادة','var(--bg2)']];
  function setBg(k){
    var ok=false;BGS.forEach(function(x){if(x[0]===k)ok=true;});if(!ok)k='doodle';
    $('chWrap').setAttribute('data-bg',k);
    var sw=document.querySelectorAll('#chBgPop .chSw');for(var n=0;n<sw.length;n++){sw[n].className='chSw'+(sw[n].getAttribute('data-k')===k?' sel':'');}
    try{localStorage.setItem('chBg',k);}catch(e){}
  }
  (function(){
    var pop=$('chBgPop');
    BGS.forEach(function(x){var b=el('button','background:'+x[2]);b.type='button';b.className='chSw';b.setAttribute('data-k',x[0]);b.setAttribute('aria-label',x[1]);b.title=x[1];b.onclick=function(e){e.stopPropagation();setBg(x[0]);pop.style.display='none';};pop.appendChild(b);});
    $('chBgBtn').onclick=function(e){e.stopPropagation();pop.style.display=(pop.style.display==='flex')?'none':'flex';};
    document.addEventListener('click',function(e){if(pop.style.display==='flex'&&!pop.contains(e.target))pop.style.display='none';});
    var k='doodle';try{k=localStorage.getItem('chBg')||'doodle';}catch(e){}
    setBg(k);
  })();
  (function(){
    var sb=$('chDown'), bx=$('chBox');
    bx.addEventListener('scroll',function(){sb.style.display=(bx.scrollHeight-bx.scrollTop-bx.clientHeight>180)?'flex':'none';});
    sb.onclick=function(){if(bx.scrollTo)bx.scrollTo({top:bx.scrollHeight,behavior:'smooth'});else bx.scrollTop=bx.scrollHeight;};
  })();
  $('chIn').addEventListener('keydown',function(e){if(e.key==='Enter'){e.preventDefault();send();}});
  function fit(){
    var b=$('chBox'), rm=$('chRoom');
    if(!b||!rm||rm.style.display==='none')return;
    if(document.documentElement.classList.contains('chKb')){placeKb();b.scrollTop=b.scrollHeight;return;}
    if(rm.style.top||rm.style.height){rm.style.top='';rm.style.height='';}
    var vv=window.visualViewport, vh=vv?(vv.height+(vv.offsetTop||0)):window.innerHeight;
    var nv=document.querySelector('.bottom-nav'), lim=vh;
    if(nv&&nv.offsetHeight){var nt=nv.getBoundingClientRect().top;if(nt>0&&nt<lim)lim=nt;}
    var top=b.getBoundingClientRect().top;
    var bar=$('chBar'), msg=$('chMsg');
    var rest=(bar?bar.offsetHeight+8:0)+(msg?msg.offsetHeight+4:0);
    var near=(b.scrollHeight-b.scrollTop-b.clientHeight<90);
    b.style.height=Math.max(120,Math.floor(lim-top-rest-8))+'px';
    if(near)b.scrollTop=b.scrollHeight;
  }
  function lockSet(on){
    var h=document.documentElement;
    if(on){h.classList.add('chLock');window.scrollTo(0,0);}else{h.classList.remove('chLock');h.classList.remove('chKb');}
    setTimeout(fit,0);
  }
  (function(){
    var h=document.documentElement, i=$('chIn'), bt=null;
    i.addEventListener('focus',function(){clearTimeout(bt);if(h.classList.contains('chLock')){h.classList.add('chKb');var m1=$('chMsg'),r1=$('chRoom');if(m1&&r1&&m1.parentNode!==r1)r1.appendChild(m1);window.scrollTo(0,0);fit();setTimeout(fit,50);setTimeout(fit,350);kbSeen=false;setTimeout(kbCheck,1300);}});
    i.addEventListener('blur',function(){bt=setTimeout(function(){h.classList.remove('chKb');var m2=$('chMsg'),r2=$('chRoom');if(m2&&r2&&m2.parentNode===r2)r2.parentNode.insertBefore(m2,r2.nextSibling);setTimeout(fit,50);},150);});
    function clean(){h.classList.remove('chLock');h.classList.remove('chKb');}
    window.addEventListener('pagehide',clean);
    var lk=setInterval(function(){if(!document.getElementById('chBox')){clearInterval(lk);clean();}},400);
  })();
  var H0=0, kbSeen=false;
  function curH(){var vv=window.visualViewport;return vv?vv.height:window.innerHeight;}
  function baseH(){var vv=window.visualViewport;return Math.max(window.innerHeight,vv?vv.height:0);}
  H0=baseH();
  function kbOpen(){return curH()<H0-120;}
  function exitKb(blur){
    var h=document.documentElement;
    h.classList.remove('chKb');
    var m2=$('chMsg'),r2=$('chRoom');if(m2&&r2&&m2.parentNode===r2)r2.parentNode.insertBefore(m2,r2.nextSibling);
    if(blur){try{$('chIn').blur();}catch(e){}}
    setTimeout(fit,50);
  }
  function kbCheck(){
    var h=document.documentElement;
    if(h.classList.contains('chKb')&&!kbOpen())exitKb(true);
  }
  function kbWatch(){
    var h=document.documentElement, on=h.classList.contains('chKb');
    if(!on&&!kbOpen()&&curH()>H0)H0=curH();
    if(kbOpen()){
      kbSeen=true;
      if(!on&&h.classList.contains('chLock')&&document.activeElement===$('chIn')){
        h.classList.add('chKb');var m1=$('chMsg'),r1=$('chRoom');if(m1&&r1&&m1.parentNode!==r1)r1.appendChild(m1);fit();
      }
    }else if(on&&kbSeen){kbSeen=false;exitKb(true);}
  }
  window.addEventListener('resize',kbWatch);
  if(window.visualViewport)window.visualViewport.addEventListener('resize',kbWatch);
  window.addEventListener('orientationchange',function(){H0=0;setTimeout(function(){H0=baseH();},600);});
  function placeKb(){
    var r=$('chRoom'), vv=window.visualViewport;
    if(!r)return;
    r.style.top=(vv?(vv.offsetTop||0):0)+'px';
    r.style.height=Math.floor(vv?vv.height:window.innerHeight)+'px';
  }
  (function(){
    var t=$('tPub');if(t&&t.parentNode)t.parentNode.classList.add('chTabs');
    if(window.visualViewport)window.visualViewport.addEventListener('scroll',function(){if(document.documentElement.classList.contains('chKb'))placeKb();});
  })();
  window.addEventListener('resize',fit);
  window.addEventListener('load',fit);
  window.addEventListener('orientationchange',function(){setTimeout(fit,300);});
  if(window.visualViewport)window.visualViewport.addEventListener('resize',fit);
  if($('chNote'))$('chNote').addEventListener('toggle',fit);
  show('pub');
  if(OPEN>0){get('/chat/find?uid='+OPEN).then(function(j){if(j.ok){show('dm');enter(String(j.id),j.name);}else enter('pub','');});}
  else enter('pub','');
  get('/chat/convos').then(function(j){if(j.ok){var n=0;j.convos.forEach(function(c){n+=c.unread;});$('dmN').textContent=n?('('+n+')'):'';}});
})();
</script>"""


@app.route("/chat")
@login_required
def chat_page():
    _chat_ensure()
    u = current_user()
    if not _chat_on():
        return page("chat", active="support", body='<div class="container"><div class="card" style="padding:24px;text-align:center">الدردشة متوقفة حالياً. للتواصل مع الإدارة استخدم <a href="/support">الدعم <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="display:inline-block;vertical-align:middle;flex-shrink:0"><rect x="4" y="8" width="16" height="12" rx="3"/><path d="M12 8V5M2 13v3M22 13v3M9 13v1M15 13v1M9 17h6"/><circle cx="12" cy="4" r="1"/></svg></a></div></div>')
    try:
        w = int(request.args.get("with", "0") or 0)
    except Exception:
        w = 0
    body = _CHAT_PAGE.replace("__ME__", str(int(u["user_id"]))).replace("__ADMIN__", "1" if u["is_admin"] else "0").replace("__WITH__", str(w))
    return page("chat", active="support", body=body)


@app.route("/admin/user-chat", methods=["GET", "POST"])
@admin_required
def admin_user_chat():
    _chat_ensure()
    if request.method == "POST":
        if not _chat_origin_ok():
            abort(403)
        act = request.form.get("action", "")
        if act == "settings":
            set_setting("CHAT_ENABLED", "1" if request.form.get("enabled") == "on" else "0")
            set_setting("CHAT_LINKS", "1" if request.form.get("links") == "on" else "0")
            flash("تم حفظ إعدادات الدردشة.", "success")
        elif act == "del":
            db().execute("UPDATE chat_messages SET deleted=1 WHERE id=?", (int(request.form.get("id", "0") or 0),))
            db().commit()
            flash("تم حذف الرسالة.", "success")
        elif act in ("mute", "mute_user"):
            ident = (request.form.get("uid") or "").strip()
            r = db().execute("SELECT user_id, username FROM users WHERE user_id=? OR custom_id=? OR lower(username)=lower(?)", (int(ident) if ident.isdigit() else -1, ident, ident)).fetchone()
            try:
                hrs = max(1, min(int(request.form.get("hours", "24") or 24), 24 * 365))
            except Exception:
                hrs = 24
            if r and not db().execute("SELECT is_admin FROM users WHERE user_id=?", (r["user_id"],)).fetchone()["is_admin"]:
                db().execute("INSERT INTO chat_mutes(user_id, until, reason) VALUES(?, datetime('now', ?), ?) ON CONFLICT(user_id) DO UPDATE SET until=excluded.until, reason=excluded.reason", (r["user_id"], "+%d hours" % hrs, "admin"))
                db().commit()
                try:
                    audit("chat_mute", "user=%s hours=%d" % (r["username"], hrs))
                except Exception:
                    pass
                flash("تم كتم %s لمدة %d ساعة." % (r["username"], hrs), "success")
            else:
                flash("المستخدم غير موجود أو لا يمكن كتمه.", "error")
        elif act == "unmute":
            db().execute("DELETE FROM chat_mutes WHERE user_id=?", (int(request.form.get("uid", "0") or 0),))
            db().commit()
            flash("أُلغي الكتم.", "success")
        return redirect(url_for("admin_user_chat"))
    inp = "background:var(--bg2);color:var(--text);border:1px solid var(--border);border-radius:10px;padding:10px;font-family:inherit"

    def rowhtml(r):
        to = ("إلى " + esc(r["tname"])) if r["to_id"] is not None else "عامة"
        return ('<div style="padding:10px;background:var(--bg2);border:1px solid var(--border);border-radius:12px;margin-bottom:8px">'
                '<div style="font-size:12px;color:var(--muted)">#%d · <b>%s</b> · %s · بلاغات: %d · %s</div>'
                '<div style="margin:6px 0;white-space:pre-wrap;word-break:break-word">%s</div>'
                '<form method="POST" style="display:flex;gap:6px;flex-wrap:wrap"><input type="hidden" name="id" value="%d"><input type="hidden" name="uid" value="%d">'
                '<button class="btn btn-sm" name="action" value="del">حذف</button>'
                '<button class="btn btn-ghost btn-sm" name="action" value="mute">كتم المرسل 24 ساعة</button></form></div>'
                % (r["id"], esc(r["sname"]), to, r["reports"], esc(r["created_at"]), esc(r["text"]), r["id"], r["sender_id"]))
    q = ("SELECT m.id, m.sender_id, m.to_id, m.text, m.created_at, m.reports, s.username sname, t.username tname FROM chat_messages m "
         "JOIN users s ON s.user_id=m.sender_id LEFT JOIN users t ON t.user_id=m.to_id WHERE m.deleted=0 ")
    reported = "".join(rowhtml(r) for r in db().execute(q + "AND m.reports>0 ORDER BY m.reports DESC, m.id DESC LIMIT 40")) or '<div style="color:var(--muted)">لا توجد بلاغات.</div>'
    recent = "".join(rowhtml(r) for r in db().execute(q + "AND m.to_id IS NULL ORDER BY m.id DESC LIMIT 40")) or '<div style="color:var(--muted)">لا توجد رسائل عامة.</div>'
    mutes = "".join('<form method="POST" style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:6px"><span>%s حتى %s</span><input type="hidden" name="uid" value="%d"><button class="btn btn-ghost btn-sm" name="action" value="unmute">إلغاء الكتم</button></form>'
                    % (esc(r["username"]), esc(r["until"]), r["user_id"]) for r in db().execute("SELECT c.user_id, c.until, u.username FROM chat_mutes c JOIN users u ON u.user_id=c.user_id WHERE c.until>datetime('now')")) or '<div style="color:var(--muted)">لا يوجد مكتومون.</div>'
    on = _chat_on()
    links = get_setting("CHAT_LINKS", "0") == "1"
    body = ('<div class="container" style="max-width:760px"><div class="section-title">إدارة الدردشة</div>'
            '<a href="/admin" class="btn btn-ghost btn-sm" style="margin-bottom:14px">رجوع</a>'
            '<div class="card" style="padding:14px;margin-bottom:14px"><form method="POST" style="display:grid;gap:10px"><input type="hidden" name="action" value="settings">'
            '<label><input type="checkbox" name="enabled"%s> تفعيل الدردشة بين المستخدمين</label>'
            '<label><input type="checkbox" name="links"%s> السماح بالروابط (غير مفضّل: تُستعمل في الاحتيال)</label>'
            '<button class="btn">حفظ</button></form></div>'
            '<div class="card" style="padding:14px;margin-bottom:14px"><h3 style="margin-bottom:8px">كتم مستخدم</h3>'
            '<form method="POST" style="display:flex;gap:8px;flex-wrap:wrap"><input type="hidden" name="action" value="mute_user">'
            '<input name="uid" placeholder="آيدي أو اسم المستخدم" required style="flex:2;%s"><input name="hours" value="24" style="flex:1;width:70px;%s"><button class="btn">كتم (ساعات)</button></form>'
            '<div style="margin-top:10px">%s</div></div>'
            '<div class="card" style="padding:14px;margin-bottom:14px"><h3 style="margin-bottom:8px">الرسائل المُبلَّغ عنها</h3>%s</div>'
            '<div class="card" style="padding:14px"><h3 style="margin-bottom:8px">آخر الرسائل العامة</h3>%s</div></div>'
            % (" checked" if on else "", " checked" if links else "", inp, inp, mutes, reported, recent))
    return page("admin_user_chat", body=body)
# CHATSVG1
# CHATPROF1
# CHATPROF2
# CHATRING1
# CHATRING2
# CHATRING_ALL_V2
# CHAT_BG_V14
# CHAT_LOCK_V15
# CHAT_KB_V17
# CHAT_KBEXIT_V18
def _ring_rg_js(rg):
    try:
        if not rg:
            return ""
        c = _ring_custom_all().get(rg)
        if c is not None:
            if not c["enabled"]:
                return ""
            if c["img"]:
                return "c:/static/rings/" + c["img"]
            if c["svg"]:
                return "c:/chat/ringsvg/" + rg
            return ""
        if rg in _ring_off():
            return ""
        return rg
    except Exception:
        return rg or ""


@app.route("/chat/ringsvg/<key>")
def chat_ringsvg(key):
    c = _ring_custom_all().get(key)
    if not c or not c["enabled"] or not c["svg"]:
        return "", 404
    resp = Response(c["svg"], mimetype="image/svg+xml")
    resp.headers["Cache-Control"] = "public, max-age=300"
    resp.headers["Content-Security-Policy"] = "default-src 'none'; img-src data:; style-src 'unsafe-inline'"
    return resp


# ===== END USER-CHAT =====


if __name__ == "__main__":
    log.info("تشغيل السيرفر المحلي على المنفذ %s", PORT)
    app.run(host="0.0.0.0", port=PORT, debug=False, threaded=True)
