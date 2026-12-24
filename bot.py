
# الترخيص بواسطه: @TopVeGa
# العلامة التجارية: VEGA & SOUND 
# حقوق الطبع والنشر: © 2015 - 2025
print("""

──██████──────██████───█████████████──────██████████████───████████████████────
──██──██──────██──██───██─────────██────██────────────██───██────────────██────
──██──██──────██──██───██──█████████───██───████████████───██───███████──██────
──██──██──────██──██───██──██──────────██──██──────────────██───██───██──██────
──██──██──────██──██───██──█▉──────────██──██──────────────██───██───██──██────
──██──██──────██──██───██──██──────────██──██──────────────██───██───██──██────
──██──██──────██──█▉───██──██──────────██──██──────────────██───██───██──██────
──██──██──────██──██───██──█████████───██──█▉───███████────██───███████──██────
──██───██────██───██───██─────────██───██──██───██────██───██────────────██────
───██───██──██───██────██──█████████───██──██───████──██───██───███████──██────
────██───████───██─────██──██──────────██──██─────██──██───██───██───██──██────
─────██───██───██──────██──██──────────██───██────██──██───██───██───██──██────
──────██──────██───────██──██───────────██───██───██──██───██───██───██──██────
───────██────██────────██──█████████─────██──███████──██───██───██───██──██────
────────██──██─────────██─────────█▉──────██──────────██───██───██───██──██────
─────────████──────────█████████████───────████████████────███████───██████────
""")
import os
from pathlib import Path
import asyncio
import aiosqlite
import sqlite3
import zipfile
from datetime import datetime, timezone, timedelta
import html
import re
import json
from urllib.parse import urlparse
import logging
import unicodedata
from dotenv import load_dotenv

from aiogram import Bot, Dispatcher, Router, F
from aiogram.filters import CommandStart
from aiogram.types import (
    Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton,
    BusinessConnection, BusinessMessagesDeleted, ChatMemberUpdated, CopyTextButton,
    KeyboardButton, ReplyKeyboardMarkup, BufferedInputFile
)
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode

load_dotenv()
# الترخيص بواسطه: @TopVeGa
# العلامة التجارية: VEGA & SOUND 
# حقوق الطبع والنشر: © 2015 - 2025
TOKEN = os.getenv("BOT_TOKEN", "9180355905:AAEzSZDWDy9bPT1z0PUC1IJSyDqTFFyNs1s").strip()
OWNER_ID_RAW = os.getenv("OWNER_ID", "8746098444").strip()
BOT_NAME = os.getenv("BOT_NAME", "BUSINESS").strip() or "BUSINESS"
DB = os.getenv("DB_PATH", "nexus_code.db")
BOT_CHANNEL_URL = os.getenv("BOT_CHANNEL_URL", "https://t.me/RJ_F7").strip()
DEVELOPER_CHANNEL_URL = os.getenv("DEVELOPER_CHANNEL_URL", "https://t.me/RJ_F7").strip()
DEVELOPER_URL = os.getenv("DEVELOPER_URL", "https://t.me/RJ_F5").strip()
PROTECTED_MUTE_USER_IDS = ()
PROTECTED_MUTE_USER_ID_SET = set(PROTECTED_MUTE_USER_IDS)
# الترخيص بواسطه: @TopVeGa
# العلامة التجارية: VEGA & SOUND 
# حقوق الطبع والنشر: © 2015 - 2025
if not TOKEN:
    raise RuntimeError("ضع BOT_TOKEN داخل ملف .env")
try:
    OWNER_ID = int(OWNER_ID_RAW)
except ValueError as exc:
    raise RuntimeError("ضع OWNER_ID رقميًا داخل ملف .env") from exc
PROTECTED_MUTE_USER_ID_SET.add(OWNER_ID)

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s"
)
logger = logging.getLogger("nexus_bot")

router = Router()
WELCOME_COOLDOWN = timedelta(hours=1)

# الترخيص بواسطه: @TopVeGa
# العلامة التجارية: VEGA & SOUND 
# حقوق الطبع والنشر: © 2015 - 2025
class ReplySG(StatesGroup):
    add_trigger = State()
    add_response = State()
    ask_buttons = State()
    btn_label = State()
    btn_type = State()
    btn_color = State()
    btn_value = State()
    ask_more = State()
    edit_trigger = State()
    edit_response = State()

class WordSG(StatesGroup):
    add_word = State()
    edit_word = State()

class ForceSG(StatesGroup):
    add_channel = State()
    add_title = State()
    edit_channel = State()
    edit_title = State()

class BroadcastSG(StatesGroup):
    add_text = State()

class BotBroadcastSG(StatesGroup):
    add_text = State()

class ChannelBroadcastSG(StatesGroup):
    add_text = State()

class WelcomeSG(StatesGroup):
    set_text = State()
    ask_image = State()
    ask_mode = State()
    set_sticker = State()
    set_image = State()

class MuteSG(StatesGroup):
    chat_id = State()

class AdminSG(StatesGroup):
    add_admin = State()
    ban_user_id = State()
    unban_user_id = State()
    edit_user_id = State()
    edit_user_name = State()
    bot_welcome_image = State()
    edit_bot_message = State()
    restore_backup = State()

class SubscriptionSG(StatesGroup):
    user_id = State()
    duration = State()

class SocialSG(StatesGroup):
    choose = State()
    value = State()

class MediaSG(StatesGroup):
    dashboard_video = State()

class PaymentSG(StatesGroup):
    network = State()
    value = State()

class LiveBioSG(StatesGroup):
    add_verse = State()
    
PAYMENT_METHODS = {
    "bybit": {"name": "باي بيت", "emoji": "5199662703332836840", "fallback": "💳", "prompt": "أرسل البيانات (الأيدي/الرقم/العنوان) لـ باي بيت الآن:", "aliases": ("باي بيت", "بايبيت", "Bybit", "Paybit")},
    "binance": {"name": "Binance", "emoji": "5454205576512818013", "fallback": "🟡", "prompt": "أرسل البيانات (الأيدي/الرقم/العنوان) لـ Binance الآن:", "aliases": ("Binance", "باينانس", "بينانس")},
    "shamcash": {"name": "شام كاش", "emoji": "5974562373619424507", "fallback": "💸", "prompt": "أرسل عنوان شام كاش الآن (الحروف والأرقام فقط):", "aliases": ("شام كاش", "شامكاش", "Sham Cash", "ShamCash"), "alnum_only": True},
    "iraqi_master": {"name": "ماستر عراقي", "emoji": "5190642511802022990", "fallback": "💳", "prompt": "أرسل البيانات (الأيدي/الرقم/العنوان) لـ ماستر عراقي الآن:", "aliases": ("ماستر عراقي", "ماسترعراقي", "Master Iraqi", "Iraqi Master")},
    "zaincash": {"name": "زين كاش", "emoji": "5226459773091731013", "fallback": "📱", "prompt": "أرسل البيانات (الأيدي/الرقم/العنوان) لـ زين كاش الآن:", "aliases": ("زين كاش", "زينكاش", "Zain Cash", "ZainCash")},
    "asiasel": {"name": "آسياسيل", "emoji": "5388668704902895822", "fallback": "📱", "prompt": "أرسل البيانات (الأيدي/الرقم/العنوان) لـ آسياسيل الآن:", "aliases": ("آسياسيل", "اسيا سيل", "اساسيل", "Asiacell")},
    "orange": {"name": "اورنج كاش", "emoji": "5836714629455157161", "fallback": "🟠", "prompt": "أرسل البيانات (الأيدي/الرقم/العنوان) لـ اورنج كاش الآن:", "aliases": ("اورنج كاش", "اورنج", "أورنج كاش", "أورنج", "Orange Cash", "Orange")},
    "we": {"name": "وي كاش", "emoji": "5837128389424585193", "fallback": "🟣", "prompt": "أرسل البيانات (الأيدي/الرقم/العنوان) لـ وي كاش الآن:", "aliases": ("وي كاش", "وي", "WE Cash", "WE", "We Cash", "We")},
    "etisalat": {"name": "اتصالات كاش", "emoji": "5836811137370297987", "fallback": "📶", "prompt": "أرسل البيانات (الأيدي/الرقم/العنوان) لـ اتصالات كاش الآن:", "aliases": ("اتصالات كاش", "اتصالات", "اتصلات كاش", "اتصلات", "Etisalat Cash", "Etisalat", "EG")},
    "vodafone": {"name": "فودافون كاش", "emoji": "5834628314731387616", "fallback": "📱", "prompt": "أرسل البيانات (الأيدي/الرقم/العنوان) لـ فودافون كاش الآن:", "aliases": ("فودافون", "فودافون كاش", "فودا", "Vodafone", "Vodafone Cash", "Voda")},
    "tonkeeper": {"name": "تون كيبر", "emoji": "5424905554432631390", "fallback": "💎", "prompt": "أرسل البيانات (الأيدي/الرقم/العنوان) لـ Tonkeeper الآن:", "aliases": ("تون كيبر", "تونكيبر", "Tonkeeper", "Ton Keeper")},
    "gram": {"name": "GRAM (TON)", "emoji": "5240164592826469263", "fallback": "🪙", "prompt": "أرسل البيانات (الأيدي/الرقم/العنوان) لـ Gram (TON) الآن:", "network_required": True, "network_prompt": "أرسل اسم الشبكة لعملة Gram (TON) أولًا:\nمثال: TRC20 أو ERC20 أو BEP20 أو TON", "aliases": ("GRAM", "GRAM TON", "GRAM (TON)", "جرام", "جرام تون", "جرام (تون)")},
    "usdt": {"name": "USDT", "emoji": "5080137014775383220", "fallback": "💵", "prompt": "أرسل البيانات (الأيدي/الرقم/العنوان) لـ USDT الآن:", "network_required": True, "network_prompt": "أرسل اسم الشبكة لعملة USDT أولًا:\nمثال: TRC20 أو ERC20 أو BEP20 أو TON", "aliases": ("USDT", "تيثر", "Tether")},
}
PAYMENT_ENTRY_ORDER = ("bybit", "binance", "shamcash", "iraqi_master", "zaincash", "asiasel", "egypt_group", "tonkeeper", "gram", "usdt")
PAYMENT_EGYPT_ORDER = ("orange", "we", "etisalat", "vodafone")
PAYMENT_CUSTOMER_NAMES = {
    "orange": "اورنج كاش",
    "we": "وي كاش",
    "etisalat": "اتصالات كاش",
    "vodafone": "فودافون كاش",
}
PAYMENT_GROUP = {"name": "شبكات مصرية", "emoji": "5976310790381115423", "fallback": "📱"}

def normalize_payment_phrase(value):
    value = (value or "").strip().casefold().translate(str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ى": "ي"}))
    return re.sub(r"[^\w]", "", value, flags=re.UNICODE)

PAYMENT_TRIGGER_MAP = {
    normalize_payment_phrase(alias): key
    for key, info in PAYMENT_METHODS.items()
    for alias in info["aliases"]
}

def match_payment_method(value):
    return PAYMENT_TRIGGER_MAP.get(normalize_payment_phrase(value))

# الترخيص بواسطه: @TopVeGa
# العلامة التجارية: VEGA & SOUND 
# حقوق الطبع والنشر: © 2015 - 2025
async def db():
    conn = await aiosqlite.connect(DB)
    conn.row_factory = aiosqlite.Row
    return conn

async def fetchone(conn, query, params=()):
    cur = await conn.execute(query, params)
    return await cur.fetchone()

async def init_db():
    conn = await db()
    await conn.executescript("""
    CREATE TABLE IF NOT EXISTS settings(
        owner_id INTEGER PRIMARY KEY,
        enabled INTEGER DEFAULT 1,
        welcome TEXT DEFAULT '',
        media_file_id TEXT DEFAULT '',
        media_type TEXT DEFAULT '',
        dashboard_video_file_id TEXT DEFAULT '',
        dashboard_video_type TEXT DEFAULT '',
        welcome_enabled INTEGER DEFAULT 1,
        welcome_mode TEXT DEFAULT 'always',
        social_enabled INTEGER DEFAULT 1,
        social_tiktok TEXT DEFAULT '',
        social_instagram TEXT DEFAULT '',
        social_telegram TEXT DEFAULT '',
        social_facebook TEXT DEFAULT '',
        social_youtube TEXT DEFAULT '',
        media_enabled INTEGER DEFAULT 1,
        media_delete_types TEXT DEFAULT '[]'
        ,welcome_sticker_file_id TEXT DEFAULT '',
        welcome_image_file_id TEXT DEFAULT '',
        welcome_image_type TEXT DEFAULT '',
        bot_welcome_image_file_id TEXT DEFAULT '',
        bot_welcome_image_type TEXT DEFAULT '',
        track_deleted_enabled INTEGER DEFAULT 1,
        track_edited_enabled INTEGER DEFAULT 1,
        transfer_enabled INTEGER DEFAULT 1,
        calculator_enabled INTEGER DEFAULT 1,
        currency_enabled INTEGER DEFAULT 1,
        live_clock_enabled INTEGER DEFAULT 0,
        live_clock_style INTEGER DEFAULT 0,
        live_bio_enabled INTEGER DEFAULT 0,
        live_bio_religion TEXT DEFAULT '',
        live_bio_verses TEXT DEFAULT '',
        live_bio_custom_verses TEXT DEFAULT '{}',
        live_bio_custom_texts TEXT DEFAULT '[]',
        live_bio_mode TEXT DEFAULT 'custom',
        live_bio_mode_migrated INTEGER DEFAULT 0,
        live_bio_interval_minutes INTEGER DEFAULT 360,
        live_bio_custom_interval_minutes INTEGER DEFAULT 360,
        live_bio_religious_interval_minutes INTEGER DEFAULT 360,
        live_bio_last_updated INTEGER DEFAULT 0,
        live_bio_index INTEGER DEFAULT 0,
        bot_force_enabled INTEGER DEFAULT 1,
        bot_access_mode TEXT DEFAULT 'free',
        bot_trial_hours INTEGER DEFAULT 24,
        account_force_enabled INTEGER DEFAULT 1,
        replies_enabled INTEGER DEFAULT 1,
        words_enabled INTEGER DEFAULT 1,
        muted_enabled INTEGER DEFAULT 1,
        payment_enabled INTEGER DEFAULT 1,
        broadcast_enabled INTEGER DEFAULT 1
    );
    CREATE TABLE IF NOT EXISTS business(
        connection_id TEXT PRIMARY KEY,
        user_id INTEGER,
        enabled INTEGER DEFAULT 1,
        can_reply INTEGER DEFAULT 0,
        original_name TEXT DEFAULT '',
        original_last_name TEXT DEFAULT NULL,
        clock_enabled INTEGER DEFAULT 0,
        clock_style INTEGER DEFAULT 0,
        can_edit_name INTEGER DEFAULT 0
    );
    CREATE TABLE IF NOT EXISTS payment_wallets(
        owner_id INTEGER NOT NULL,
        wallet_key TEXT NOT NULL,
        wallet_value TEXT NOT NULL DEFAULT '',
        network TEXT NOT NULL DEFAULT '',
        enabled INTEGER NOT NULL DEFAULT 1,
        updated_at TEXT NOT NULL DEFAULT '',
        PRIMARY KEY(owner_id, wallet_key)
    );
    CREATE TABLE IF NOT EXISTS customers(
        connection_id TEXT,
        chat_id INTEGER,
        first_name TEXT,
        username TEXT,
        last_seen TEXT,
        last_welcome TEXT DEFAULT '',
        last_subscription_prompt_id INTEGER DEFAULT 0,
        PRIMARY KEY(connection_id, chat_id)
    );
    CREATE TABLE IF NOT EXISTS bot_users(
        user_number INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER UNIQUE NOT NULL,
        first_name TEXT DEFAULT '',
        username TEXT DEFAULT '',
        first_seen TEXT NOT NULL,
        blocked INTEGER DEFAULT 0
    );
    CREATE TABLE IF NOT EXISTS bot_subscriptions(
        user_id INTEGER PRIMARY KEY,
        expires_at TEXT NOT NULL,
        trial INTEGER DEFAULT 0,
        created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS bot_channels(
        chat_id INTEGER PRIMARY KEY,
        title TEXT DEFAULT '',
        username TEXT DEFAULT '',
        added_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS replies(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        owner_id INTEGER,
        trigger TEXT,
        response TEXT
    );
    CREATE TABLE IF NOT EXISTS reply_buttons(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        reply_id INTEGER,
        label TEXT,
        btn_type TEXT,
        btn_color TEXT DEFAULT 'primary',
        icon_custom_emoji_id TEXT DEFAULT '',
        btn_value TEXT,
        position INTEGER DEFAULT 0
    );
    CREATE TABLE IF NOT EXISTS banned_words(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        owner_id INTEGER,
        word TEXT
    );
    CREATE TABLE IF NOT EXISTS muted(
        connection_id TEXT,
        chat_id INTEGER,
        PRIMARY KEY(connection_id, chat_id)
    );
    CREATE TABLE IF NOT EXISTS violations(
        connection_id TEXT,
        chat_id INTEGER,
        owner_id INTEGER,
        count INTEGER DEFAULT 0,
        last_word TEXT DEFAULT '',
        updated_at TEXT,
        PRIMARY KEY(connection_id, chat_id)
    );
    CREATE TABLE IF NOT EXISTS force_channels(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        owner_id INTEGER,
        channel TEXT,
        title TEXT,
        scope TEXT DEFAULT 'account'
    );
    CREATE TABLE IF NOT EXISTS admins(
        user_id INTEGER PRIMARY KEY,
        added_at TEXT
    );
    CREATE TABLE IF NOT EXISTS bot_messages(
        message_key TEXT PRIMARY KEY,
        text TEXT NOT NULL DEFAULT ''
    );
    CREATE TABLE IF NOT EXISTS account_messages(
        owner_id INTEGER NOT NULL,
        message_key TEXT NOT NULL,
        text TEXT NOT NULL DEFAULT '',
        PRIMARY KEY(owner_id, message_key)
    );
    CREATE TABLE IF NOT EXISTS tracking_logs(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        owner_id INTEGER NOT NULL,
        connection_id TEXT NOT NULL,
        chat_id INTEGER NOT NULL,
        message_id INTEGER NOT NULL,
        event_type TEXT NOT NULL,
        old_text TEXT DEFAULT '',
        new_text TEXT DEFAULT '',
        media_type TEXT DEFAULT '',
        media_file_id TEXT DEFAULT '',
        created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS tracked_messages(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        connection_id TEXT,
        chat_id INTEGER,
        message_id INTEGER,
        sender_id INTEGER,
        sender_name TEXT,
        sender_username TEXT,
        text_content TEXT,
        media_type TEXT,
        media_file_id TEXT,
        created_at TEXT,
        UNIQUE(connection_id, chat_id, message_id)
    );
    """)
    try:
        await conn.execute("ALTER TABLE reply_buttons ADD COLUMN icon_custom_emoji_id TEXT DEFAULT ''")
    except Exception:
        pass
    for column, definition in [
        ("dashboard_video_file_id", "TEXT DEFAULT ''"),
        ("dashboard_video_type", "TEXT DEFAULT ''"),
        ("welcome_enabled", "INTEGER DEFAULT 1"),
        ("welcome_mode", "TEXT DEFAULT 'always'"),
        ("social_enabled", "INTEGER DEFAULT 1"),
        ("social_tiktok", "TEXT DEFAULT ''"),
        ("social_instagram", "TEXT DEFAULT ''"),
        ("social_telegram", "TEXT DEFAULT ''"),
        ("social_facebook", "TEXT DEFAULT ''"),
        ("social_youtube", "TEXT DEFAULT ''"),
        ("media_enabled", "INTEGER DEFAULT 1"),
        ("media_delete_types", "TEXT DEFAULT '[]'"),
        ("welcome_sticker_file_id", "TEXT DEFAULT ''"),
        ("welcome_image_file_id", "TEXT DEFAULT ''"),
        ("welcome_image_type", "TEXT DEFAULT ''"),
        ("bot_welcome_image_file_id", "TEXT DEFAULT ''"),
        ("bot_welcome_image_type", "TEXT DEFAULT ''"),
        ("track_deleted_enabled", "INTEGER DEFAULT 1"),
        ("track_edited_enabled", "INTEGER DEFAULT 1"),
        ("transfer_enabled", "INTEGER DEFAULT 1"),
        ("calculator_enabled", "INTEGER DEFAULT 1"),
        ("currency_enabled", "INTEGER DEFAULT 1"),
        ("live_clock_enabled", "INTEGER DEFAULT 0"),
        ("live_clock_style", "INTEGER DEFAULT 0"),
        ("live_bio_enabled", "INTEGER DEFAULT 0"),
        ("live_bio_religion", "TEXT DEFAULT ''"),
        ("live_bio_verses", "TEXT DEFAULT ''"),
        ("live_bio_custom_verses", "TEXT DEFAULT '{}'"),
        ("live_bio_custom_texts", "TEXT DEFAULT '[]'"),
        ("live_bio_mode", "TEXT DEFAULT 'custom'"),
        ("live_bio_mode_migrated", "INTEGER DEFAULT 0"),
        ("live_bio_interval_minutes", "INTEGER DEFAULT 360"),
        ("live_bio_custom_interval_minutes", "INTEGER DEFAULT 0"),
        ("live_bio_religious_interval_minutes", "INTEGER DEFAULT 0"),
        ("live_bio_last_updated", "INTEGER DEFAULT 0"),
        ("live_bio_index", "INTEGER DEFAULT 0"),
        ("bot_force_enabled", "INTEGER DEFAULT 1"),
        ("bot_access_mode", "TEXT DEFAULT 'free'"),
        ("bot_trial_hours", "INTEGER DEFAULT 24"),
        ("account_force_enabled", "INTEGER DEFAULT 1"),
        ("replies_enabled", "INTEGER DEFAULT 1"),
        ("words_enabled", "INTEGER DEFAULT 1"),
        ("muted_enabled", "INTEGER DEFAULT 1"),
        ("payment_enabled", "INTEGER DEFAULT 1"),
        ("broadcast_enabled", "INTEGER DEFAULT 1"),
    ]:
        try:
            await conn.execute(f"ALTER TABLE settings ADD COLUMN {column} {definition}")
        except Exception:
            pass
    await conn.execute(
        "UPDATE settings SET live_bio_custom_interval_minutes=COALESCE(NULLIF(live_bio_interval_minutes, 0), 360) "
        "WHERE live_bio_custom_interval_minutes IS NULL OR live_bio_custom_interval_minutes<=0"
    )
    await conn.execute(
        "UPDATE settings SET live_bio_religious_interval_minutes=COALESCE(NULLIF(live_bio_interval_minutes, 0), 360) "
        "WHERE live_bio_religious_interval_minutes IS NULL OR live_bio_religious_interval_minutes<=0"
    )
    for column, definition in [
        ("original_name", "TEXT DEFAULT ''"),
        ("original_last_name", "TEXT DEFAULT NULL"),
        ("clock_enabled", "INTEGER DEFAULT 0"),
        ("clock_style", "INTEGER DEFAULT 0"),
        ("can_edit_name", "INTEGER DEFAULT 0"),
        ("can_edit_bio", "INTEGER DEFAULT 0"),
    ]:
        try:
            await conn.execute(f"ALTER TABLE business ADD COLUMN {column} {definition}")
        except Exception:
            pass
    try:
        await conn.execute("ALTER TABLE bot_users ADD COLUMN blocked INTEGER DEFAULT 0")
    except Exception:
        pass
    try:
        await conn.execute("ALTER TABLE customers ADD COLUMN last_subscription_prompt_id INTEGER DEFAULT 0")
    except Exception:
        pass
    try:
        await conn.execute("ALTER TABLE force_channels ADD COLUMN scope TEXT DEFAULT 'account'")
    except Exception:
        pass
    try:
        bio_rows = await conn.execute_fetchall(
            "SELECT owner_id, live_bio_religion, live_bio_verses, live_bio_custom_verses FROM settings"
        )
        for bio_row in bio_rows:
            religion = bio_row["live_bio_religion"] or ""
            if religion not in LIVE_BIO_NAMES:
                continue
            try:
                custom_map = json.loads(bio_row["live_bio_custom_verses"] or "{}")
            except (TypeError, ValueError, json.JSONDecodeError):
                custom_map = {}
            if not isinstance(custom_map, dict):
                custom_map = {}
            if religion in custom_map:
                continue
            try:
                old_verses = json.loads(bio_row["live_bio_verses"] or "[]")
            except (TypeError, ValueError, json.JSONDecodeError):
                old_verses = []
            defaults = set(LIVE_BIO_DEFAULTS.get(religion, []))
            custom_map[religion] = [
                str(item).strip() for item in old_verses
                if str(item).strip() and str(item).strip() not in defaults
            ] if isinstance(old_verses, list) else []
            await conn.execute(
                "UPDATE settings SET live_bio_custom_verses=? WHERE owner_id=?",
                (json.dumps(custom_map, ensure_ascii=False), bio_row["owner_id"]),
            )
    except Exception:
        logger.exception("Failed to migrate old live-bio custom entries")

    try:
        mode_rows = await conn.execute_fetchall(
            "SELECT owner_id, live_bio_religion, live_bio_mode, live_bio_mode_migrated FROM settings"
        )
        for mode_row in mode_rows:
            if mode_row["live_bio_mode_migrated"]:
                continue
            religion = mode_row["live_bio_religion"] or ""
            mode = "religious" if religion in LIVE_BIO_NAMES else (mode_row["live_bio_mode"] or "custom")
            await conn.execute(
                "UPDATE settings SET live_bio_mode=?, live_bio_mode_migrated=1 WHERE owner_id=?",
                (mode, mode_row["owner_id"]),
            )
    except Exception:
        logger.exception("Failed to migrate live-bio mode")

    await conn.execute(
        "UPDATE force_channels SET scope='bot' WHERE owner_id=? AND (scope IS NULL OR scope='account')",
        (OWNER_ID,)
    )
    await conn.execute(
        "INSERT OR IGNORE INTO settings(owner_id, enabled, welcome) VALUES(?, ?, ?)",
        (OWNER_ID, 1, "")
    )
    await conn.commit()
    await conn.close()

async def is_admin(user_id: int) -> bool:
    conn = await db()
    row = await fetchone(
        conn,
        "SELECT 1 FROM business WHERE user_id=? AND enabled=1 LIMIT 1",
        (user_id,)
    )
    if not row:
        row = await fetchone(conn, "SELECT 1 FROM admins WHERE user_id=?", (user_id,))
    if not row and user_id == OWNER_ID:
        row = True
    await conn.close()
    return bool(row)

async def is_account_linked(user_id: int) -> bool:
    """هل لدى المستخدم اتصال Telegram Business مفعّل بهذا البوت؟"""
    conn = await db()
    row = await fetchone(
        conn,
        "SELECT 1 FROM business WHERE user_id=? AND enabled=1 LIMIT 1",
        (user_id,)
    )
    await conn.close()
    return bool(row)

async def get_setting(key: str):
    conn = await db()
    row = await fetchone(conn, f"SELECT {key} FROM settings WHERE owner_id=?", (OWNER_ID,))
    await conn.close()
    return row[key] if row else None

async def set_setting(key: str, value):
    conn = await db()
    await conn.execute(f"UPDATE settings SET {key}=? WHERE owner_id=?", (value, OWNER_ID))
    await conn.commit()
    await conn.close()

BOT_MESSAGE_DEFAULTS = {
    "welcome": "<blockquote><tg-emoji emoji-id='5985478698722136468'>👋</tg-emoji> <b>أهلاً بك يا {name}</b>\n\n<tg-emoji emoji-id='6032999834772139200'>👤</tg-emoji> أنا مساعدك الشخصي لإدارة حسابك باحترافية وهدوء.</blockquote>",
    "bot_force_sub": BOT_FORCE_SUB_TEXT if "BOT_FORCE_SUB_TEXT" in globals() else "يجب الاشتراك في القنوات التالية:",
    "account_force_sub": ACCOUNT_FORCE_SUB_TEXT if "ACCOUNT_FORCE_SUB_TEXT" in globals() else "لإكمال المحادثة، اشترك أولاً في القنوات التالية:",
    "link_help": "<b>اربط حسابك خلال دقائق</b>\n\nاتبع التعليمات الموجودة بالأسفل.",
}

# الترخيص بواسطه: @TopVeGa
# العلامة التجارية: VEGA & SOUND 
# حقوق الطبع والنشر: © 2015 - 2025

async def get_bot_message(key):
    conn = await db()
    row = await fetchone(conn, "SELECT text FROM bot_messages WHERE message_key=?", (key,))
    await conn.close()
    if row and row["text"]:
        return row["text"]
    return BOT_MESSAGE_DEFAULTS.get(key, "")

async def set_bot_message(key, text):
    conn = await db()
    await conn.execute("INSERT INTO bot_messages(message_key,text) VALUES(?,?) ON CONFLICT(message_key) DO UPDATE SET text=excluded.text", (key, text))
    await conn.commit(); await conn.close()

async def get_account_message(owner_id, key):
    conn=await db(); row=await fetchone(conn, "SELECT text FROM account_messages WHERE owner_id=? AND message_key=?", (owner_id,key)); await conn.close()
    return row["text"] if row and row["text"] else await get_bot_message(key)

async def set_account_message(owner_id, key, text):
    conn=await db(); await conn.execute("INSERT INTO account_messages(owner_id,message_key,text) VALUES(?,?,?) ON CONFLICT(owner_id,message_key) DO UPDATE SET text=excluded.text", (owner_id,key,text)); await conn.commit(); await conn.close()

async def ensure_account_settings(owner_id: int):
    conn = await db()
    await conn.execute("INSERT OR IGNORE INTO settings(owner_id, enabled, welcome) VALUES(?, 1, '')", (owner_id,))
    await conn.commit()
    await conn.close()

async def settings_owner(user_id: int) -> int:
    return user_id if await is_account_linked(user_id) else OWNER_ID

async def get_account_setting(owner_id: int, key: str):
    conn = await db()
    row = await fetchone(conn, f"SELECT {key} FROM settings WHERE owner_id=?", (owner_id,))
    await conn.close()
    return row[key] if row else None

async def set_account_setting(owner_id: int, key: str, value):
    await ensure_account_settings(owner_id)
    conn = await db()
    await conn.execute(f"UPDATE settings SET {key}=? WHERE owner_id=?", (value, owner_id))
    await conn.commit()
    await conn.close()
# الترخيص بواسطه: @TopVeGa
# العلامة التجارية: VEGA & SOUND 
# حقوق الطبع والنشر: © 2015 - 2025
BTN_STYLE_MAP = {
    "danger": "danger",
    "success": "success",
    "primary": "primary",
}

STYLE_LABEL = {
    "danger": "أحمر",
    "success": "أخضر",
    "primary": "أزرق",
}

def safe_html(v):
    return html.escape(str(v or ""), quote=False)

# الترخيص بواسطه: @TopVeGa
# العلامة التجارية: VEGA & SOUND 
# حقوق الطبع والنشر: © 2015 - 2025

BOT_OK_EMOJI = "6206479140040743133"
BOT_DANGER_EMOJI = "6206110936789423908"
BOT_INFO_EMOJI = "5904219717073114606"
BOT_HOME_EMOJI = "5445365692004071819"
BOT_USER_EMOJI = "5985478698722136468"

def fancy_success(text):
    return f"<blockquote><tg-emoji emoji-id='{BOT_OK_EMOJI}'>✅</tg-emoji> <b>{text}</b></blockquote>"

def fancy_error(text):
    return f"<blockquote><tg-emoji emoji-id='{BOT_DANGER_EMOJI}'>⚠️</tg-emoji> <b>{text}</b></blockquote>"

def fancy_info(text):
    return f"<blockquote><tg-emoji emoji-id='{BOT_INFO_EMOJI}'>✦</tg-emoji> <b>{text}</b></blockquote>"

async def edit_or_replace(call, text, reply_markup=None):
    try:
        await call.message.edit_text(text, reply_markup=reply_markup, parse_mode="HTML")
    except Exception:
        try:
            await call.message.delete()
        except Exception:
            pass
        await call.message.answer(text, reply_markup=reply_markup, parse_mode="HTML")

def public_kb(user_id=None):
    rows = []
    channel_row = []
    if BOT_CHANNEL_URL:
        channel_row.append(InlineKeyboardButton(
            text="قناة البوت", url=BOT_CHANNEL_URL,
            style="primary", icon_custom_emoji_id="5258093637450866522"
        ))
    if DEVELOPER_CHANNEL_URL:
        channel_row.append(InlineKeyboardButton(
            text="قناة المطور", url=DEVELOPER_CHANNEL_URL,
            style="primary", icon_custom_emoji_id="5258260149037965799"
        ))
    if channel_row:
        rows.append(channel_row)
    if DEVELOPER_URL:
        rows.append([InlineKeyboardButton(
            text="𓏺 فيجا .", url=DEVELOPER_URL,
            style="danger", icon_custom_emoji_id="6206155797722830770"
        )])
    rows.append([InlineKeyboardButton(
        text="لوحة التحكم", callback_data="control_panel",
        style="primary", icon_custom_emoji_id="5445128296276718145"
    )])
    if user_id == OWNER_ID:
        rows.append([InlineKeyboardButton(text="لوحة الأدمن", callback_data="admin_panel", style="primary", icon_custom_emoji_id="5850591539939516868")])
    return InlineKeyboardMarkup(inline_keyboard=rows)

def link_help_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="اذهب للاعدادات", url="tg://settings", style="primary", icon_custom_emoji_id="5447389837076231920")],
        [InlineKeyboardButton(text="رجوع", callback_data="public_home",
                              style="danger", icon_custom_emoji_id="5445365692004071819")]
    ])

# الترخيص بواسطه: @TopVeGa
# العلامة التجارية: VEGA & SOUND 
# حقوق الطبع والنشر: © 2015 - 2025

async def delete_biz_msg(bot, bc_id, chat_id, message_id):
    try:
        await bot.delete_business_messages(
            business_connection_id=bc_id,
            message_ids=[message_id]
        )
    except Exception:
        logger.warning("Failed to delete business message", exc_info=True)

# الترخيص بواسطه: @TopVeGa
# العلامة التجارية: VEGA & SOUND 
# حقوق الطبع والنشر: © 2015 - 2025

async def required_subs(bot, user_id, owner_id=OWNER_ID, scope="account"):
    conn = await db()
    rows = await conn.execute_fetchall(
        "SELECT channel, title FROM force_channels WHERE owner_id=? AND scope=? ORDER BY id",
        (owner_id, scope)
    )
    await conn.close()
    missing = []
    for row in rows:
        try:
            member = await bot.get_chat_member(chat_id=row["channel"], user_id=user_id)
            if member.status in {"left", "kicked"}:
                missing.append((row["channel"], row["title"]))
        except Exception:
            logger.warning("Could not verify required channel %s", row["channel"], exc_info=True)
    return missing

def sub_kb(channels):
    rows = []
    for ch, title in channels:
        if str(ch).startswith("@"):
            rows.append([InlineKeyboardButton(
                text=f"اشترك في {title}",
                url=f"https://t.me/{str(ch)[1:]}",
                style="primary", icon_custom_emoji_id="6041685260687642937"
            )])
    return InlineKeyboardMarkup(inline_keyboard=rows) if rows else None

def bot_sub_kb(channels):
    rows = []
    for ch, title in channels:
        if str(ch).startswith("@"):
            rows.append([InlineKeyboardButton(
                text=f"اشترك في {title}",
                url=f"https://t.me/{str(ch)[1:]}",
                style="primary", icon_custom_emoji_id="5444988177263654261"
            )])
    rows.append([InlineKeyboardButton(
        text="تحقق من الاشتراك",
        callback_data="bot_force_verify",
        style="success",
        icon_custom_emoji_id="6206479140040743133"
    )])
    return InlineKeyboardMarkup(inline_keyboard=rows)

BOT_FORCE_SUB_TEXT = (
    "<blockquote><tg-emoji emoji-id='6206110936789423908'>⚠️</tg-emoji> "
    "<b>خطوة واحدة تفصلك عن البدء</b>\n\n"
    "اشترك في القنوات المطلوبة ثم اضغط زر التحقق بالأسفل.</blockquote>"
)

ACCOUNT_FORCE_SUB_TEXT = (
    "<blockquote><tg-emoji emoji-id='6206110936789423908'>⚠️</tg-emoji> "
    "<b>لإكمال المحادثة</b>\n\nاشترك أولاً في القنوات التالية ثم أرسل رسالتك مرة أخرى.</blockquote>"
 )

# الترخيص بواسطه: @TopVeGa
# العلامة التجارية: VEGA & SOUND 
# حقوق الطبع والنشر: © 2015 - 2025
def try_calculate(text):
    if not text:
        return None
    t = text.strip()
    if not re.fullmatch(r"[\d\s\.\+\-\*/\(\)×÷]+", t):
        return None
    t = t.replace("×", "*").replace("÷", "/")
    if not re.search(r"[\+\-\*/]", t):
        return None
    if len(re.findall(r"\d", t)) < 2:
        return None
    try:
        if "__" in t or "import" in t:
            return None
        result = eval(t, {"__builtins__": {}}, {})
        if isinstance(result, (int, float)):
            if isinstance(result, float) and result.is_integer():
                result = int(result)
            return f"{t.strip()} = {result}"
    except Exception:
        return None
    return None

CURRENCY_EMOJIS = {"ton": "5077829135573714360", "usd": "5879991085001871624", "egp": "6050934734752582943"}
ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")

def parse_currency_request(value):
    value = (value or "").strip().lower().translate(ARABIC_DIGITS)
    m = re.fullmatch(r"(\d+(?:[.,]\d+)?)\s*(ton|t|تون|ت|usd|usdt|ustd|u|\$|dollar|dollars|دولار|دولر|egp|ج|جنيه|جنية|مصرى|مصري)", value)
    if not m:
        return None
    amount = float(m.group(1).replace(",", "."))
    unit = m.group(2)
    currency = "ton" if unit in {"ton", "t", "تون", "ت"} else "usd" if unit in {"usd", "usdt", "ustd", "u", "$", "dollar", "dollars", "دولار", "دولر"} else "egp"
    return amount, currency

async def fetch_live_prices():
    import math
    import urllib.request

    def load(url):
        request = urllib.request.Request(
            url,
            headers={"User-Agent": f"{BOT_NAME}/1.0", "Accept": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=12) as response:
            if response.status != 200:
                raise RuntimeError(f"HTTP {response.status}")
            return json.loads(response.read().decode("utf-8"))

    async def try_sources(sources, label):
        errors = []
        for url, extract in sources:
            try:
                data = await asyncio.to_thread(load, url)
                value = float(extract(data))
                if not math.isfinite(value) or value <= 0:
                    raise ValueError("قيمة سعر غير صالحة")
                return value
            except Exception as exc:
                errors.append(f"{url}: {exc}")
        raise RuntimeError(f"تعذر جلب {label}: " + " | ".join(errors))

    ton_sources = [
        (
            "https://tonapi.io/v2/rates?tokens=ton&currencies=usd",
            lambda data: data["rates"]["TON"]["prices"]["USD"],
        ),
        (
            "https://api.coingecko.com/api/v3/simple/price?ids=the-open-network&vs_currencies=usd",
            lambda data: data["the-open-network"]["usd"],
        ),
    ]
    fx_sources = [
        (
            "https://open.er-api.com/v6/latest/USD",
            lambda data: data["rates"]["EGP"] if data.get("result") != "error" else None,
        ),
        (
            "https://api.exchangerate-api.com/v4/latest/USD",
            lambda data: data["rates"]["EGP"],
        ),
    ]
    try:
        ton_usd, usd_egp = await asyncio.gather(
            try_sources(ton_sources, "سعر TON بالدولار"),
            try_sources(fx_sources, "سعر الدولار بالجنيه"),
        )
        return {
            "ton_usd": ton_usd,
            "usd_egp": usd_egp,
            "ton_egp": ton_usd * usd_egp,
        }
    except Exception:
        logger.exception("Failed to fetch live currency prices")
        return None

def fmt_price(value):
    return f"{value:,.2f}".rstrip("0").rstrip(".")

def currency_prices_text(amount, currency, prices):
    if currency == "ton":
        return {
            "ton": amount,
            "usd": amount * prices["ton_usd"],
            "egp": amount * prices["ton_egp"],
        }
    if currency == "usd":
        return {
            "ton": amount / prices["ton_usd"],
            "usd": amount,
            "egp": amount * prices["usd_egp"],
        }
    return {
        "ton": amount / prices["ton_egp"],
        "usd": amount / prices["usd_egp"],
        "egp": amount,
    }

def fmt_currency_value(key, value):
    decimals = {"usd": 1, "ton": 2, "egp": 2}.get(key, 2)
    return f"{value:,.{decimals}f}".rstrip("0").rstrip(".")

def currency_keyboard(values, requested):
    labels = {"ton": "TON", "usd": "USD", "egp": "EGP"}
    styles = {"ton": "primary", "usd": "primary", "egp": "primary"}
    order = [requested] + [x for x in ("ton", "usd", "egp") if x != requested]
    rows = []
    for key in order:
        shown = fmt_currency_value(key, values[key])
        rows.append([InlineKeyboardButton(
            text=f"{labels[key]}: {shown} {labels[key]}",
            copy_text=CopyTextButton(text=f"{shown} {labels[key]}"),
            style=styles[key]
        )])
    return InlineKeyboardMarkup(inline_keyboard=rows)

def currency_header(amount, currency):
    labels = {"ton": "Ton", "usd": "USD", "egp": "EGP"}
    return f"<blockquote><b>• 𝖢𝗎𝗋𝗋𝖾𝗇𝗍 𝗉𝗋𝗂𝖼𝖾 𝗈𝖿  : {fmt_price(amount)} {labels[currency]}</b></blockquote>"

def currency_tool_kb(enabled):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"{'تعطيل' if enabled else 'تفعيل'} الرد على أسعار العملات", callback_data="currency_toggle", style="danger" if enabled else "success", icon_custom_emoji_id="6206110936789423908" if enabled else "6206479140040743133")],
        [InlineKeyboardButton(text="عرض الأسعار الآن", callback_data="currency_show", style="primary", icon_custom_emoji_id="5902206159095339799")],
        [InlineKeyboardButton(text="رجوع", callback_data="home", style="danger", icon_custom_emoji_id="5445365692004071819")]
    ])

SECTION_EMOJI_IDS = {
    "💳": "5199662703332836840",
    "💬": "6050674936475818773",
    "🚫": "6039522349517115015",
    "🔇": "6206110936789423908",
    "👋": "5985478698722136468",
    "📝": "5904219717073114606",
}

def custom_emoji(emoji, emoji_id=None):
    emoji_id = emoji_id or SECTION_EMOJI_IDS.get(emoji) or BOT_INFO_EMOJI
    return f"<tg-emoji emoji-id='{emoji_id}'>{emoji}</tg-emoji>"

def section_message(title, emoji, *lines):
    title_block=f"<blockquote><b>{custom_emoji(emoji)} {title}</b></blockquote>"
    body="\n\n".join(f"<blockquote><b>{line}</b></blockquote>" for line in lines if line)
    return title_block + ("\n\n" + body if body else "")

# الترخيص بواسطه: @TopVeGa
# العلامة التجارية: VEGA & SOUND 
# حقوق الطبع والنشر: © 2015 - 2025
def main_kb(is_admin_user=False, is_owner=False):
    rows = [
        [InlineKeyboardButton(text="التفعيل والتعطيل", callback_data="toggle", style="primary", icon_custom_emoji_id="5258476306152038031")],
        [InlineKeyboardButton(text="إدارة رسالة الترحيب", callback_data="welcome", style="primary", icon_custom_emoji_id="5985478698722136468"), InlineKeyboardButton(text="إدارة الردود التلقائية", callback_data="replies", style="primary", icon_custom_emoji_id="5258093637450866522")],
        [InlineKeyboardButton(text="الكلمات الممنوعة", callback_data="words", style="primary", icon_custom_emoji_id="5260342697075416641"), InlineKeyboardButton(text="إدارة المكتومين", callback_data="muted", style="primary", icon_custom_emoji_id="5258318620722733379")],
        [InlineKeyboardButton(text="اشتراك الإجباري", callback_data="account_force", style="primary", icon_custom_emoji_id="5260268501515377807"), InlineKeyboardButton(text="الإذاعة للعملاء", callback_data="broadcast", style="primary", icon_custom_emoji_id="5445180664812968189")],
        [InlineKeyboardButton(text="إدارة السوشيال ميديا", callback_data="social_media", style="primary", icon_custom_emoji_id="5447602197439218445"), InlineKeyboardButton(text="إدارة الميديا", callback_data="media_manager", style="primary", icon_custom_emoji_id="5445059250382469069")],
        [InlineKeyboardButton(text="طرق الدفع", callback_data="payment_home", style="primary", icon_custom_emoji_id="5258204546391351475"), InlineKeyboardButton(text="أسعار العملات", callback_data="currency_tool", style="primary", icon_custom_emoji_id="5902206159095339799")],
        [InlineKeyboardButton(text="أكواد التحويل", callback_data="transfer_tool", style="primary", icon_custom_emoji_id="5444860552310457690"), InlineKeyboardButton(text="الآلة الحاسبة", callback_data="calculator_tool", style="primary", icon_custom_emoji_id="5935938364086685805")],
        [InlineKeyboardButton(text="الساعة الحية", callback_data="live_clock", style="primary", icon_custom_emoji_id="5850317551090800862"), InlineKeyboardButton(text="تخصيص أشكال الرسائل", callback_data="account_messages", style="primary", icon_custom_emoji_id="5985478698722136468")],
        [InlineKeyboardButton(text="رصد الحذف والتعديل", callback_data="tracking", style="primary", icon_custom_emoji_id="5904219717073114606")]
    ]
    if is_owner:
        rows.append([InlineKeyboardButton(text="إدارة الأدمنية", callback_data="admin_panel", style="primary", icon_custom_emoji_id="5850591539939516868")])
    return InlineKeyboardMarkup(inline_keyboard=rows)

def toggle_kb(enabled):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text="تعطيل" if enabled else "تفعيل",
            callback_data="toggle_switch",
            style="danger" if enabled else "success",
            icon_custom_emoji_id="6206110936789423908" if enabled else "6206479140040743133"
        )],
        [InlineKeyboardButton(text="رجوع", callback_data="home", style="danger", icon_custom_emoji_id="5445365692004071819")]
    ])

def back_kb(callback_data="home"):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="رجوع", callback_data=callback_data, style="danger", icon_custom_emoji_id="5445365692004071819")]
    ])

def cancel_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="إلغاء", callback_data="home", style="danger", icon_custom_emoji_id="5447647474984449520")]
    ])

def confirm_kb(action, item_id):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="نعم، تأكيد", callback_data=f"confirm_{action}_{item_id}", style="success", icon_custom_emoji_id="6206479140040743133")],
        [InlineKeyboardButton(text="إلغاء", callback_data="home", style="danger", icon_custom_emoji_id="5447647474984449520")]
    ])

def replies_kb(enabled=True):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"{'تعطيل' if enabled else 'تفعيل'} قسم الردود التلقائية", callback_data="section_toggle_replies", style="danger" if enabled else "success", icon_custom_emoji_id="6206110936789423908" if enabled else "6206479140040743133")],
        [InlineKeyboardButton(text="حذف رد", callback_data="reply_del_list", style="danger", icon_custom_emoji_id="6039522349517115015"), InlineKeyboardButton(text="إضافة رد جديد", callback_data="reply_add", style="primary", icon_custom_emoji_id="6039450962865688331")],
        [InlineKeyboardButton(text="عرض الردود", callback_data="reply_list", style="primary", icon_custom_emoji_id="6037397706505195857"), InlineKeyboardButton(text="تعديل رد", callback_data="reply_edit_list", style="primary", icon_custom_emoji_id="5904219717073114606")],
        [InlineKeyboardButton(text="رجوع", callback_data="home", style="danger", icon_custom_emoji_id="5445365692004071819")]
    ])

def reply_ask_btn_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="نعم، إضافة أزرار", callback_data="reply_yes_btn", style="primary", icon_custom_emoji_id="6039450962865688331")],
        [InlineKeyboardButton(text="لا، حفظ الرد", callback_data="reply_no_btn", style="primary", icon_custom_emoji_id="6030445631921721471")]
    ])

def reply_btn_type_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="زر نص", callback_data="btn_type_text", style="primary", icon_custom_emoji_id="5445128296276718145")],
        [InlineKeyboardButton(text="زر رابط", callback_data="btn_type_url", style="primary", icon_custom_emoji_id="5778455936410588193")],
        [InlineKeyboardButton(text="زر نسخ", callback_data="btn_type_copy", style="primary", icon_custom_emoji_id="5467397594332275071")],
        [InlineKeyboardButton(text="إلغاء", callback_data="home", style="danger", icon_custom_emoji_id="5447647474984449520")]
    ])

def reply_btn_color_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="أحمر", callback_data="btn_color_danger", style="danger", icon_custom_emoji_id="5936035511951958098")],
        [InlineKeyboardButton(text="أخضر", callback_data="btn_color_success", style="success", icon_custom_emoji_id="5935967441015282912")],
        [InlineKeyboardButton(text="أزرق", callback_data="btn_color_primary", style="primary", icon_custom_emoji_id="5936274131744988204")],
        [InlineKeyboardButton(text="إلغاء", callback_data="home", style="danger", icon_custom_emoji_id="5447647474984449520")]
    ])

def reply_more_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="إضافة زر آخر", callback_data="reply_add_more_btn", style="primary", icon_custom_emoji_id="6039450962865688331")],
        [InlineKeyboardButton(text="حفظ الرد", callback_data="reply_save_btn", style="primary", icon_custom_emoji_id="5963087934696459905")]
    ])

def reply_edit_kb(rid):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="تعديل الكلمة المفتاحية", callback_data=f"redit_trigger_{rid}", style="primary", icon_custom_emoji_id="5888880224195581055")],
        [InlineKeyboardButton(text="تعديل نص الرد", callback_data=f"redit_response_{rid}", style="primary", icon_custom_emoji_id="6039587087559168309")],
        [InlineKeyboardButton(text="حذف كل الأزرار", callback_data=f"redit_clearbtns_{rid}", style="danger", icon_custom_emoji_id="6039522349517115015")],
        [InlineKeyboardButton(text="رجوع", callback_data="reply_edit_list", style="danger", icon_custom_emoji_id="5447647474984449520")]
    ])

def words_kb(enabled=True):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"{'تعطيل' if enabled else 'تفعيل'} قسم الكلمات الممنوعة", callback_data="section_toggle_words", style="danger" if enabled else "success", icon_custom_emoji_id="6206110936789423908" if enabled else "6206479140040743133")],
        [InlineKeyboardButton(text="حذف كلمة", callback_data="word_del_list", style="danger", icon_custom_emoji_id="5258130763148172425"), InlineKeyboardButton(text="إضافة كلمة", callback_data="word_add", style="primary", icon_custom_emoji_id="5258362429389152256")],
        [InlineKeyboardButton(text="عرض الكلمات", callback_data="word_list", style="primary", icon_custom_emoji_id="5258043150110301407"), InlineKeyboardButton(text="تعديل كلمة", callback_data="word_edit_list", style="primary", icon_custom_emoji_id="5257991477358763590")],
        [InlineKeyboardButton(text="رجوع", callback_data="home", style="danger", icon_custom_emoji_id="5445365692004071819")]
    ])

def muted_kb(enabled=True):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"{'تعطيل' if enabled else 'تفعيل'} قسم المكتومين", callback_data="section_toggle_muted", style="danger" if enabled else "success", icon_custom_emoji_id="6206110936789423908" if enabled else "6206479140040743133")],
        [InlineKeyboardButton(text="كتم عميل", callback_data="mute_add", style="danger", icon_custom_emoji_id="6039522349517115015"), InlineKeyboardButton(text="رفع كتم", callback_data="mute_unmute_list", style="success", icon_custom_emoji_id="5444988177263654261")],
        [InlineKeyboardButton(text="عرض المكتومين", callback_data="mute_list", style="primary", icon_custom_emoji_id="5445255929819854310")],
        [InlineKeyboardButton(text="رجوع", callback_data="home", style="danger", icon_custom_emoji_id="5445365692004071819")]
    ])

def force_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="إضافة قناة", callback_data="force_add", style="primary", icon_custom_emoji_id="5258108352008823107")],
        [InlineKeyboardButton(text="عرض القنوات", callback_data="force_list", style="primary", icon_custom_emoji_id="5260687681733533075")],
        [InlineKeyboardButton(text="تعديل قناة", callback_data="force_edit_list", style="primary", icon_custom_emoji_id="5888620056551625531")],
        [InlineKeyboardButton(text="حذف قناة", callback_data="force_del_list", style="danger", icon_custom_emoji_id="6039522349515015")],
        [InlineKeyboardButton(text="رجوع", callback_data="admin_panel", style="danger", icon_custom_emoji_id="5445365692004071819")]
    ])

def force_edit_kb(fid):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="تعديل المعرف", callback_data=f"fedit_channel_{fid}", style="primary", icon_custom_emoji_id="5888620056551625531")],
        [InlineKeyboardButton(text="تعديل العنوان", callback_data=f"fedit_title_{fid}", style="primary", icon_custom_emoji_id="5447389837076231920")],
        [InlineKeyboardButton(text="رجوع", callback_data="force_edit_list", style="danger", icon_custom_emoji_id="5445365692004071819")]
    ])

def welcome_kb(enabled=True, mode="always"):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"{'تعطيل' if enabled else 'تفعيل'} رسالة الترحيب", callback_data="welcome_toggle", style="danger" if enabled else "success", icon_custom_emoji_id="6206110936789423908" if enabled else "6206479140040743133")],
        [InlineKeyboardButton(text="تغيير رسالة الترحيب", callback_data="welcome_set", style="primary", icon_custom_emoji_id="6039614175917903752"), InlineKeyboardButton(text="إعدادات رسالة الترحيب", callback_data="welcome_settings", style="primary", icon_custom_emoji_id="5447389837076231920")],
        [InlineKeyboardButton(text=f"الحالة: {'عند عدم الاتصال فقط' if mode == 'offline' else 'دائماً'}", callback_data="welcome_mode", style="primary", icon_custom_emoji_id="5116590266232341370" if mode == "offline" else "5445279663809130789")],
        [InlineKeyboardButton(text="رجوع", callback_data="home", style="danger", icon_custom_emoji_id="5445365692004071819")]
    ])

def welcome_settings_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="تغيير الترحيب", callback_data="welcome_set", style="primary", icon_custom_emoji_id="6039614175917903752")],
        [InlineKeyboardButton(text="إضافة/تغيير الملصق", callback_data="welcome_sticker", style="primary", icon_custom_emoji_id="6039420807900303010"), InlineKeyboardButton(text="حذف الملصق", callback_data="welcome_sticker_delete", style="danger", icon_custom_emoji_id="6039522349517115015")],
        [InlineKeyboardButton(text="حذف صورة الترحيب", callback_data="welcome_image_delete", style="danger", icon_custom_emoji_id="6039522349517115015")],
        [InlineKeyboardButton(text="معاينة الترحيب", callback_data="welcome_preview", style="primary", icon_custom_emoji_id="6037397706505195857")],
        [InlineKeyboardButton(text="رجوع", callback_data="welcome", style="danger", icon_custom_emoji_id="5445365692004071819")]
    ])

def broadcast_kb(enabled=True):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"{'تعطيل' if enabled else 'تفعيل'} قسم الإذاعة", callback_data="section_toggle_broadcast", style="danger" if enabled else "success", icon_custom_emoji_id="6206110936789423908" if enabled else "6206479140040743133")],
        [InlineKeyboardButton(text="إرسال رسالة للعملاء", callback_data="broadcast_send", style="primary", icon_custom_emoji_id="6032653721853234759")],
        [InlineKeyboardButton(text="رجوع", callback_data="home", style="danger", icon_custom_emoji_id="5445365692004071819")]
    ])

def tracking_kb(deleted=True, edited=True):
    check="6206479140040743133"; off="6206110936789423908"
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"{'تعطيل' if edited else 'تفعيل'} رصد التعديل", callback_data="tracking_toggle_edited", style="danger" if edited else "success", icon_custom_emoji_id=off if edited else check), InlineKeyboardButton(text=f"{'تعطيل' if deleted else 'تفعيل'} رصد الحذف", callback_data="tracking_toggle_deleted", style="danger" if deleted else "success", icon_custom_emoji_id=off if deleted else check)],
        [InlineKeyboardButton(text="عرض المعدلة", callback_data="tracking_edited", style="primary", icon_custom_emoji_id="6039420807900303010"), InlineKeyboardButton(text="عرض المحذوفة", callback_data="tracking_deleted", style="primary", icon_custom_emoji_id="5445283164207479914")],
        [InlineKeyboardButton(text="مسح السجل", callback_data="tracking_clear", style="danger", icon_custom_emoji_id="6039522349517115015")],
        [InlineKeyboardButton(text="رجوع", callback_data="home", style="danger", icon_custom_emoji_id="5445365692004071819")]
    ])

def admin_panel_kb():
    buttons = [
        ("قسم الاشتراكات", "admin_subscription_section", "primary", "5260268501515377807"),
        ("قسم الاشتراك الإجباري", "admin_force_section", "primary", "5260268501515377807"),
        ("قسم المستخدمين والحظر", "admin_users_section", "danger", "6039522349515015"),
        ("قسم النسخ الاحتياطية", "admin_backup_section", "success", "6206479140040743133"),
        ("قسم الإذاعة", "admin_broadcast_section", "primary", "6032653721853234759"),
        ("قسم إعدادات البوت", "admin_settings_section", "primary", "6039348811363520645"),
        ("تركي ستيشن", "turkey_station", "danger", "6039522349515015"),
        ("رجوع", "home", "danger", "5445365692004071819"),
    ]
    rows = []
    for i in range(0, len(buttons), 2):
        rows.append([InlineKeyboardButton(text=t, callback_data=c, style=s, icon_custom_emoji_id=e)
                     for t, c, s, e in buttons[i:i + 2]])
    return InlineKeyboardMarkup(inline_keyboard=rows)

async def is_bot_user_blocked(user_id: int) -> bool:
    conn = await db()
    row = await fetchone(conn, "SELECT blocked FROM bot_users WHERE user_id=?", (user_id,))
    await conn.close()
    return bool(row and row["blocked"])

async def show_main(call):
    is_admin_user = await is_admin(call.from_user.id)
    is_owner = call.from_user.id == OWNER_ID
    mode = await get_setting("bot_access_mode") or "free"
    account_status = "مجاني بالكامل"
    remaining = "غير محدودة"
    if call.from_user.id != OWNER_ID:
        conn = await db(); row = await fetchone(conn, "SELECT expires_at, trial FROM bot_subscriptions WHERE user_id=?", (call.from_user.id,)); await conn.close()
        if row:
            try:
                expires = datetime.fromisoformat(row["expires_at"]); delta = expires - datetime.now(timezone.utc)
                if delta.total_seconds() > 0:
                    account_status = "نسخة تجريبية" if row["trial"] else "نسخة مدفوعة"
                    remaining = format_remaining(delta)
                else:
                    account_status = "لا يوجد اشتراك فعال"; remaining = "منتهية"
            except Exception:
                account_status = "لا يوجد اشتراك فعال"; remaining = "غير متاحة"
        else:
            if mode == "paid":
                account_status = "لا يوجد اشتراك فعال"; remaining = "غير متاحة"
    text = (
        "<blockquote><b><tg-emoji emoji-id='5985478698722136468'>👋</tg-emoji> مرحبًا بك في لوحة التحكم</b>\n\n"
        f"<tg-emoji emoji-id='5769406891289481208'>💎</tg-emoji> <b>حالة الحساب: {account_status}</b>\n"
        f"<tg-emoji emoji-id='5850317551090800862'>⏰</tg-emoji> <b>المدة المتبقية: {remaining}</b></blockquote>"
    )
    try:
        await call.message.edit_text(text, reply_markup=main_kb(is_admin_user, is_owner), parse_mode="HTML")
    except Exception:
        await call.message.answer(text, reply_markup=main_kb(is_admin_user, is_owner), parse_mode="HTML")

def format_remaining(delta):
    total = max(0, int(delta.total_seconds())); days, rem = divmod(total, 86400); hours, rem = divmod(rem, 3600); minutes = rem // 60
    parts=[]
    if days: parts.append(f"{days} يوم")
    if hours: parts.append(f"{hours} ساعة")
    if minutes and not days: parts.append(f"{minutes} دقيقة")
    return " و ".join(parts) or "أقل من دقيقة"

def parse_subscription_duration(value):
    raw=(value or "").strip().lower()
    raw=raw.translate(str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789"))
    if raw.isdigit():
        days=int(raw)
        return (timedelta(days=days), f"{days} يوم") if days > 0 else None
    import re as _re
    m=_re.fullmatch(r"(\d+)\s*([hwdm])", raw)
    if not m: return None
    n=int(m.group(1)); unit=m.group(2)
    if n <= 0: return None
    labels={"h":("ساعة",timedelta(hours=n)), "w":("أسبوع",timedelta(weeks=n)), "d":("يوم",timedelta(days=n)), "m":("شهر",timedelta(days=30*n))}
    label, span=labels[unit]
    return span, f"{n} {label}"

def subscription_notice(duration_label, expires, trial=False):
    title = "تم تفعيل النسخة التجريبية تلقائيًا لك" if trial else "تم تفعيل النسخة المدفوعة في البوت لك"
    return (f"<blockquote><b><tg-emoji emoji-id='6206378324273403309'>🎉</tg-emoji> {title}</b>\n\n"
            f"<tg-emoji emoji-id='5408910404732595664'>🕐</tg-emoji> <b>المدة : {safe_html(duration_label)}</b>\n\n"
            f"<tg-emoji emoji-id='5235895962269935073'>📅</tg-emoji> <b>تاريخ الانتهاء : {safe_html(expires.strftime('%Y-%m-%d %H:%M'))}</b></blockquote>")

async def show_public_home(target):
    display_name = safe_html(getattr(target.from_user, "first_name", "صديقي") or "صديقي")
    text = (
        f"<b><tg-emoji emoji-id='6041921818896372382'>👋</tg-emoji> أهلاً بك يا {display_name} في نظام الإدارة المتقدم.</b>\n\n"
        "<blockquote><tg-emoji emoji-id='6032994772321309200'>👤</tg-emoji> أنا مساعدك الشخصي لتأمين وحماية حسابك وإدارة ردودك باحترافية تامة.</blockquote>"
    )
    image_id = await get_setting("bot_welcome_image_file_id")
    if image_id:
        await target.answer_photo(image_id, caption=text, reply_markup=public_kb(getattr(target.from_user, "id", None)), parse_mode="HTML")
    else:
        await target.answer(text, reply_markup=public_kb(getattr(target.from_user, "id", None)), parse_mode="HTML")

async def paid_access_allowed(user_id):
    if user_id == OWNER_ID or (await get_setting("bot_access_mode") or "free") != "paid": return True
    conn=await db(); row=await fetchone(conn, "SELECT expires_at FROM bot_subscriptions WHERE user_id=?", (user_id,)); await conn.close()
    if not row: return False
    try: return datetime.fromisoformat(row["expires_at"]) > datetime.now(timezone.utc)
    except Exception: return False

async def activate_first_trial(user_id):
    if user_id == OWNER_ID or (await get_setting("bot_access_mode") or "free") != "paid":
        return None
    raw_hours = await get_setting("bot_trial_hours")
    try:
        hours = max(1, int(raw_hours or 24))
    except (TypeError, ValueError):
        hours = 24
    now = datetime.now(timezone.utc)
    expires = now + timedelta(hours=hours)
    conn = await db()
    cursor = await conn.execute(
        "INSERT OR IGNORE INTO bot_subscriptions(user_id, expires_at, trial, created_at) VALUES(?, ?, 1, ?)",
        (user_id, expires.isoformat(), now.isoformat()),
    )
    await conn.commit()
    await conn.close()
    return (hours, expires) if cursor.rowcount == 1 else None

async def send_paid_gate(target):
    text="<tg-emoji emoji-id='6037254263187443802'>💬</tg-emoji> عذراً، لا يوجد لديك اشتراك مفعل في البوت.\n\n<tg-emoji emoji-id='6035191085452497972'>👤</tg-emoji> لمعرفة الاسعار ادخل للمطور اكتب <b>&lt; اسعار &gt;</b>"
    kb=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="الـمـطـور  𓏺 فيجا 𓏺", url=DEVELOPER_URL, style="primary", icon_custom_emoji_id="5913410302841458295")]])
    await target.answer(text, reply_markup=kb, parse_mode="HTML")

@router.message(CommandStart())
async def start(message: Message, state: FSMContext):
    await state.clear()
    if message.from_user and message.from_user.id != OWNER_ID and await is_bot_user_blocked(message.from_user.id):
        await message.answer("تم حظرك من استخدام البوت.")
        return
    is_first_start = False
    first_trial = None
    first_start_number = None
    if message.from_user and message.from_user.id != OWNER_ID:
        conn = await db()
        cursor = await conn.execute(
            "INSERT OR IGNORE INTO bot_users(user_id, first_name, username, first_seen) VALUES(?, ?, ?, ?)",
            (
                message.from_user.id,
                message.from_user.first_name or "",
                message.from_user.username or "",
                datetime.now(timezone.utc).isoformat(),
            )
        )
        is_first_start = cursor.rowcount == 1
        if is_first_start:
            row = await fetchone(conn, "SELECT COUNT(*) AS c FROM bot_users WHERE user_id!=?", (OWNER_ID,))
            first_start_number = row["c"] if row else None
        await conn.commit()
        await conn.close()
        if is_first_start:
            first_trial = await activate_first_trial(message.from_user.id)

    if message.from_user and not await paid_access_allowed(message.from_user.id):
        await send_paid_gate(message)
        return

    if is_first_start and first_start_number is not None:
        start_name = safe_html(message.from_user.full_name or message.from_user.first_name or "غير معروف")
        start_username = f"@{safe_html(message.from_user.username)}" if message.from_user.username else "غير متوفر"
        start_text = (
            "<blockquote><tg-emoji emoji-id='5985478698722136468'>👤</tg-emoji> "
            f"<b>مستخدم جديد دخل البوت رقم {first_start_number}</b>\n\n"
            f"الاسم: {start_name}\n"
            f"اليوزر: {start_username}\n"
            f"الآيدي: <code>{message.from_user.id}</code></blockquote>"
        )
        start_kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(
                text="فتح بروفايل المستخدم",
                url=f"tg://user?id={message.from_user.id}",
                style="primary",
                icon_custom_emoji_id="5452085950022707790"
            )
        ]])
        try:
            await message.bot.send_message(
                chat_id=OWNER_ID,
                text=start_text,
                reply_markup=start_kb,
                parse_mode="HTML"
            )
        except Exception:
            logger.exception("Failed to send first /start notice")
    missing_bot_subs = await required_subs(message.bot, message.from_user.id, OWNER_ID, scope="bot") if (await get_setting("bot_force_enabled") or 0) else []
    if missing_bot_subs:
        await message.answer(
            await get_bot_message("bot_force_sub"),
            reply_markup=bot_sub_kb(missing_bot_subs),
            parse_mode="HTML"
        )
        return
    if first_trial:
        hours, expires = first_trial
        await message.answer(subscription_notice(f"{hours} ساعة", expires, trial=True), parse_mode="HTML")
    await show_public_home(message)

@router.callback_query(F.data == "bot_force_verify")
async def bot_force_verify(call: CallbackQuery, state: FSMContext):
    missing_bot_subs = await required_subs(call.bot, call.from_user.id, OWNER_ID, scope="bot")
    if missing_bot_subs:
        await call.message.edit_text(
            await get_bot_message("bot_force_sub"),
            reply_markup=bot_sub_kb(missing_bot_subs),
            parse_mode="HTML"
        )
        await call.answer("لم يكتمل الاشتراك في كل القنوات.", show_alert=True)
        return
    await state.clear()
    await edit_or_replace(call, "تم التحقق من الاشتراك بنجاح.", public_kb(call.from_user.id))
    await call.answer("تم التحقق بنجاح.")

@router.callback_query(F.data == "public_home")
async def public_home(call: CallbackQuery, state: FSMContext):
    await state.clear()
    display_name = safe_html(call.from_user.first_name or "صديقي")
    home_text = (
        f"<b><tg-emoji emoji-id='6041921818896372382'>👋</tg-emoji> أهلاً بك يا {display_name} في نظام الإدارة المتقدم.</b>\n\n"
        "<blockquote><tg-emoji emoji-id='6032994772321309200'>👤</tg-emoji> أنا مساعدك الشخصي لتأمين وحماية حسابك وإدارة ردودك باحترافية تامة.</blockquote>"
    )
    image_id = await get_setting("bot_welcome_image_file_id")
    try:
        await call.message.delete()
    except Exception:
        pass
    if image_id:
        await call.message.answer_photo(image_id, caption=home_text, reply_markup=public_kb(call.from_user.id), parse_mode="HTML")
    else:
        await call.message.answer(home_text, reply_markup=public_kb(call.from_user.id), parse_mode="HTML")
    await call.answer()

@router.callback_query(F.data == "control_panel")
async def control_panel(call: CallbackQuery, state: FSMContext, bot: Bot):
    user_id = call.from_user.id
    if not await paid_access_allowed(user_id):
        await send_paid_gate(call.message)
        await call.answer()
        return
    missing_bot_subs = await required_subs(bot, user_id, OWNER_ID, scope="bot") if (await get_setting("bot_force_enabled") or 0) else []
    if missing_bot_subs:
        await edit_or_replace(call, BOT_FORCE_SUB_TEXT, bot_sub_kb(missing_bot_subs))
        await call.answer("اشترك أولاً في القنوات المطلوبة.", show_alert=True)
        return
    if not await is_account_linked(user_id):
        try:
            bot_info = await bot.get_me()
            bot_username = f"@{bot_info.username}" if bot_info.username else "يوزر البوت"
        except Exception:
            bot_username = "يوزر البوت"
        link_text = (
            "<b><tg-emoji emoji-id='5769248574499983619'>🔄</tg-emoji> اربط حسابك خلال دقائق:</b>\n\n"
            "<blockquote>"
            "<tg-emoji emoji-id='5364021841801262907'>1️⃣</tg-emoji> انسخ يوزر البوت: " + safe_html(bot_username) + "\n"
            "<tg-emoji emoji-id='5363858809137677324'>2️⃣</tg-emoji> اضغط على زر 'اذهب للاعدادات' بالأسفل.\n"
            "<tg-emoji emoji-id='5363938558090425835'>3️⃣</tg-emoji> توجه إلى خيار 'المحادثة الآلية'.\n"
            "<tg-emoji emoji-id='5363839335755953463'>4️⃣</tg-emoji> الصق يوزر البوت في حقل الإضافة."
            "</blockquote>"
        )
        dashboard_video = await get_setting("dashboard_video_file_id")
        if dashboard_video:
            try:
                await call.message.delete()
            except Exception:
                pass
            await call.message.answer_video(dashboard_video, caption=link_text, reply_markup=link_help_kb(), parse_mode="HTML")
        else:
            await edit_or_replace(call, link_text, link_help_kb())
        await call.answer("اربط حسابك أولاً.", show_alert=True)
        return
    if not await is_admin(user_id):
        await edit_or_replace(call, "تم ربط الحساب بنجاح، لكن لوحة التحكم متاحة للمالك أو الأدمن فقط.", link_help_kb())
        await call.answer()
        return
    await state.clear()
    await show_main(call)
    await call.answer()

@router.callback_query(F.data == "home")
async def home(call: CallbackQuery, state: FSMContext):
    if not await is_admin(call.from_user.id):
        await edit_or_replace(call, f"<tg-emoji emoji-id='6041921818896372382'>👋</tg-emoji> أهلاً بك يا {safe_html(call.from_user.first_name or 'صديقي')} في نظام الإدارة المتقدم.\n\n<blockquote><tg-emoji emoji-id='6032994772321309200'>👤</tg-emoji> أنا مساعدك الشخصي لتأمين وحماية حسابك وإدارة ردودك باحترافية تامة.</blockquote>", public_kb(call.from_user.id))
        await call.answer()
        return
    await state.clear()
    await show_main(call)
    await call.answer()

def social_kb(enabled=True):
    toggle_style = "danger" if enabled else "success"
    toggle_emoji = "6206110936789423908" if enabled else "6206479140040743133"
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"{'إلغاء تفعيل' if enabled else 'تفعيل'} قسم السوشيال ميديا", callback_data="social_toggle", style=toggle_style, icon_custom_emoji_id=toggle_emoji)],
        [InlineKeyboardButton(text="تيك توك", callback_data="social_edit_tiktok", style="primary", icon_custom_emoji_id="5426903221031414307"), InlineKeyboardButton(text="انستقرام", callback_data="social_edit_instagram", style="primary", icon_custom_emoji_id="5429308145019136708")],
        [InlineKeyboardButton(text="تليجرام", callback_data="social_edit_telegram", style="primary", icon_custom_emoji_id="5426990524831642021"), InlineKeyboardButton(text="فيسبوك", callback_data="social_edit_facebook", style="primary", icon_custom_emoji_id="5429591007270283448")],
        [InlineKeyboardButton(text="يوتيوب", callback_data="social_edit_youtube", style="primary", icon_custom_emoji_id="5427158904729513162")],
        [InlineKeyboardButton(text="رجوع", callback_data="home", style="danger", icon_custom_emoji_id="5445365692004071819")]
    ])

async def render_social(call, owner_id=None):
    owner_id = owner_id or await settings_owner(call.from_user.id)
    await ensure_account_settings(owner_id)
    conn = await db()
    row = await fetchone(conn, "SELECT social_enabled, social_tiktok, social_instagram, social_telegram, social_facebook, social_youtube FROM settings WHERE owner_id=?", (owner_id,))
    await conn.close()
    vals = {k: (row[k] or "غير مضاف") for k in ("social_tiktok", "social_instagram", "social_telegram", "social_facebook", "social_youtube")}
    text = ("<tg-emoji emoji-id='5447602197439218445'>📱</tg-emoji> <b>إدارة السوشيال ميديا</b>\n\n<blockquote>" f"الحالة: <b>{'مفعّل' if row['social_enabled'] else 'معطّل'}</b>\n" f"تقدر تضيف روابط حساباتك على منصات التواصل، وهيظهر رابط المنصة للعميل عند الطلب.\n\nتيك توك: {safe_html(vals['social_tiktok'])}\nانستقرام: {safe_html(vals['social_instagram'])}\nتليجرام: {safe_html(vals['social_telegram'])}\nفيسبوك: {safe_html(vals['social_facebook'])}\nيوتيوب: {safe_html(vals['social_youtube'])}</blockquote>")
    await call.message.edit_text(text, reply_markup=social_kb(bool(row['social_enabled'])), parse_mode="HTML")

@router.callback_query(F.data == "social_media")
async def social_media(call: CallbackQuery):
    if not await is_admin(call.from_user.id): return
    await render_social(call)
    await call.answer()

@router.callback_query(F.data == "social_toggle")
async def social_toggle(call: CallbackQuery):
    owner = await settings_owner(call.from_user.id)
    current = await get_account_setting(owner, "social_enabled") or 0
    await set_account_setting(owner, "social_enabled", 0 if current else 1)
    await render_social(call)
    await call.answer("تم تحديث الحالة")

@router.callback_query(F.data.startswith("social_edit_"))
async def social_edit(call: CallbackQuery, state: FSMContext):
    if not await is_admin(call.from_user.id): return
    platform = call.data[len("social_edit_"):]
    await state.update_data(social_platform=platform, social_owner=await settings_owner(call.from_user.id))
    await state.set_state(SocialSG.value)
    await call.message.edit_text(f"أرسل رابط حساب {platform} أو اكتب <code>حذف</code>.", reply_markup=cancel_kb(), parse_mode="HTML")
    await call.answer()

def valid_social_url(platform, value):
    try:
        parsed = urlparse(value.strip())
        host = (parsed.netloc or "").lower().split(":")[0].removeprefix("www.")
        if parsed.scheme not in {"http", "https"} or not host:
            return False
        domains = {
            "tiktok": ("tiktok.com",),
            "instagram": ("instagram.com",),
            "telegram": ("t.me", "telegram.me", "telegram.org"),
            "facebook": ("facebook.com", "fb.com"),
            "youtube": ("youtube.com", "youtu.be"),
        }
        return any(host == domain or host.endswith("." + domain) for domain in domains.get(platform, ()))
    except Exception:
        return False

@router.message(SocialSG.value)
async def social_save(message: Message, state: FSMContext):
    if not await is_admin(message.from_user.id): return
    data = await state.get_data(); value = (message.text or "").strip()
    value = "" if value == "حذف" else value
    platform = data.get("social_platform")
    if platform not in {"tiktok", "instagram", "telegram", "facebook", "youtube"} or not value and (message.text or "").strip() != "حذف":
        await message.answer("أرسل رابطاً صحيحاً أو اكتب حذف."); return
    if value and not valid_social_url(platform, value):
        names = {"tiktok": "تيك توك", "instagram": "انستقرام", "telegram": "تليجرام", "facebook": "فيسبوك", "youtube": "يوتيوب"}
        await message.answer(f"الرابط لا يبدو رابط {names.get(platform, platform)} صحيحاً. أرسل رابط المنصة نفسها أو اكتب حذف.")
        return
    await set_account_setting(data.get("social_owner"), f"social_{platform}", value)
    await state.clear(); await message.answer("تم حفظ حساب السوشيال ميديا.", reply_markup=back_kb("social_media"), parse_mode="HTML")


def payment_menu_keyboard(keys, group=False):
    rows = []
    buttons = []
    for key in keys:
        if key == "egypt_group":
            info = PAYMENT_GROUP
            callback = "payment_egypt"
        else:
            info = PAYMENT_METHODS[key]
            callback = f"payment_wallet_{key}"
        buttons.append(InlineKeyboardButton(
            text=info["name"], callback_data=callback, style="primary",
            icon_custom_emoji_id=info["emoji"],
        ))
    rows.extend([buttons[i:i + 2] for i in range(0, len(buttons), 2)])
    back_callback = "payment_home" if group else "home"
    rows.append([InlineKeyboardButton(text="رجوع", callback_data=back_callback, style="danger", icon_custom_emoji_id="5445365692004071819")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def payment_section_keyboard(keys, enabled=True):
    base=payment_menu_keyboard(keys)
    base.inline_keyboard.insert(0, [InlineKeyboardButton(text=f"{'تعطيل' if enabled else 'تفعيل'} قسم طرق الدفع", callback_data="section_toggle_payment", style="danger" if enabled else "success", icon_custom_emoji_id="6206110936789423908" if enabled else "6206479140040743133")])
    return base

def payment_manage_keyboard(key, enabled):
    info = PAYMENT_METHODS[key]
    back_callback = "payment_egypt" if key in PAYMENT_EGYPT_ORDER else "payment_home"
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text=f"حالة الرد التلقائي: {'مفعل' if enabled else 'معطل'}",
                callback_data=f"payment_toggle_{key}",
                style="success" if enabled else "danger",
                icon_custom_emoji_id="6206479140040743133" if enabled else "6206110936789423908",
            ),
            InlineKeyboardButton(
                text="تعديل البيانات", callback_data=f"payment_edit_{key}",
                style="primary", icon_custom_emoji_id="6050674936475818773",
            ),
        ],
        [InlineKeyboardButton(text="رجوع", callback_data=back_callback, style="danger", icon_custom_emoji_id="5445365692004071819")],
    ])


async def get_payment_wallet(owner_id, key):
    conn = await db()
    row = await fetchone(conn, "SELECT wallet_value, network, enabled FROM payment_wallets WHERE owner_id=? AND wallet_key=?", (owner_id, key))
    await conn.close()
    return row


async def save_payment_wallet(owner_id, key, value, network=""):
    conn = await db()
    await conn.execute(
        "INSERT INTO payment_wallets(owner_id, wallet_key, wallet_value, network, enabled, updated_at) VALUES(?, ?, ?, ?, 1, ?) "
        "ON CONFLICT(owner_id, wallet_key) DO UPDATE SET wallet_value=excluded.wallet_value, network=excluded.network, updated_at=excluded.updated_at",
        (owner_id, key, value, network, datetime.now(timezone.utc).isoformat()),
    )
    await conn.commit()
    await conn.close()


async def toggle_payment_wallet(owner_id, key):
    row = await get_payment_wallet(owner_id, key)
    enabled = 0 if (int(row["enabled"]) if row else 1) else 1
    conn = await db()
    await conn.execute(
        "INSERT INTO payment_wallets(owner_id, wallet_key, enabled, updated_at) VALUES(?, ?, ?, ?) "
        "ON CONFLICT(owner_id, wallet_key) DO UPDATE SET enabled=excluded.enabled, updated_at=excluded.updated_at",
        (owner_id, key, enabled, datetime.now(timezone.utc).isoformat()),
    )
    await conn.commit()
    await conn.close()
    return bool(enabled)


async def payment_wallet_panel(owner_id, key):
    row = await get_payment_wallet(owner_id, key)
    info = PAYMENT_METHODS[key]
    name = safe_html(info["name"])
    icon = f"<tg-emoji emoji-id='{info['emoji']}'>{info['fallback']}</tg-emoji>"
    value = safe_html(row["wallet_value"] if row else "")
    network = safe_html(row["network"] if row else "")
    enabled = bool(row["enabled"]) if row else True
    lines = [
        f"<blockquote><b>╕═══ {icon} المحفظة {name} ══╒</b></blockquote>",
        "<blockquote><b><tg-emoji emoji-id='5447389837076231920'>📌</tg-emoji> العنوان/القيمة الحالية:</b></blockquote>",
    ]
    if network:
        lines.append(f"<blockquote><b>الشبكة: <code>{network}</code></b></blockquote>")
    lines.append(f"<blockquote><b>{f'<code>{value}</code>' if value else 'لم يتم التعيين بعد'}</b></blockquote>")
    if value:
        lines.append(f"<blockquote><b>نوع البيانات تلقائيًا: {payment_data_type_label(classify_payment_value(row['wallet_value'], key))}</b></blockquote>")
    lines.extend([
        "<blockquote><b>اختر من الأسفل لتعديل أو تعطيل هذه المحفظة فقط:</b></blockquote>",
        "<blockquote><b>╘═════════════════════════╛</b></blockquote>",
    ])
    return "\n".join(lines), payment_manage_keyboard(key, enabled)


def classify_payment_value(value, wallet_key=None):
    raw = (value or "").strip()
    digit_map = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
    normalized = raw.translate(digit_map)
    compact_phone = re.sub(r"[\s().-]", "", normalized)
    if re.fullmatch(r"\+?\d{7,15}", compact_phone):
        if compact_phone.startswith(("+", "00")) or (compact_phone.startswith("0") and len(compact_phone.lstrip("+")) >= 10):
            return "phone"

    lowered = normalized.casefold()
    if "@" in lowered or "http://" in lowered or "https://" in lowered or lowered.startswith("www."):
        return "address"
    if re.fullmatch(r"0x[a-f0-9]{20,}", normalized, flags=re.IGNORECASE):
        return "address"
    if re.fullmatch(r"(?:EQ|UQ)[A-Za-z0-9_-]{30,}", normalized):
        return "address"
    if re.fullmatch(r"T[A-Za-z0-9]{30,}", normalized):
        return "address"
    if re.fullmatch(r"bc1[a-z0-9]{20,}", normalized, flags=re.IGNORECASE):
        return "address"
    if len(normalized) >= 25 and re.fullmatch(r"[A-Za-z0-9_-]+", normalized) and re.search(r"[A-Za-z]", normalized) and re.search(r"[0-9]", normalized):
        return "address"
    return "id"


def payment_data_type_label(kind):
    return {"phone": "رقم الهاتف", "address": "العنوان", "id": "ID"}.get(kind, "ID")


def payment_customer_text(key, wallet):
    info = PAYMENT_METHODS[key]
    name = safe_html(PAYMENT_CUSTOMER_NAMES.get(key, info["name"]))
    icon = f"<tg-emoji emoji-id='{info['emoji']}'>{info['fallback']}</tg-emoji>"
    raw_value = wallet["wallet_value"] or ""
    value = safe_html(raw_value)
    data_label = payment_data_type_label(classify_payment_value(raw_value, key))
    network = safe_html(wallet["network"] or "")
    separator = "━━━━━━━━━━━━━━━━━━━━"
    sections = [
        f"<blockquote><b>{name} {icon}</b></blockquote>",
    ]
    if network:
        sections.append(f"<blockquote><b>الشبكة: <code>{network}</code></b></blockquote>")
    sections.extend([
        f"<blockquote><b>{data_label}: <code>{value}</code> <tg-emoji emoji-id='5303068786922893194'>✨</tg-emoji></b></blockquote>",
        f"<blockquote><b>{separator}</b></blockquote>",
        "<blockquote><b>أرسل لقطة شاشة للدفع من فضلك <tg-emoji emoji-id='5300978181526798066'>👤</tg-emoji></b></blockquote>",
    ])
    return "\n".join(sections)


def payment_customer_keyboard(wallet_value):
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(
            text="Click to copy",
            copy_text=CopyTextButton(text=wallet_value),
            style="primary",
        )
    ]])


async def send_payment_details(message, key, wallet, business_connection_id=None):
    wallet_value = wallet["wallet_value"]
    kwargs = {
        "chat_id": message.chat.id,
        "text": payment_customer_text(key, wallet),
        "reply_markup": payment_customer_keyboard(wallet_value),
        "parse_mode": "HTML",
    }
    if business_connection_id:
        kwargs["business_connection_id"] = business_connection_id
    await message.bot.send_message(**kwargs)


@router.callback_query(F.data.startswith("bpay_"))
async def business_payment_choice(call: CallbackQuery):
    key=call.data.removeprefix("bpay_")
    bc_id=getattr(call.message, "business_connection_id", None)
    if key not in PAYMENT_METHODS or not bc_id:
        await call.answer("تعذر تحديد طريقة الدفع.", show_alert=True); return
    conn=await db(); row=await fetchone(conn, "SELECT user_id FROM business WHERE connection_id=?", (bc_id,)); await conn.close()
    if not row: await call.answer(); return
    if not call.from_user or call.from_user.id != row["user_id"]:
        await call.answer()
        return
    wallet=await get_payment_wallet(row["user_id"], key)
    if not wallet or not wallet["enabled"] or not wallet["wallet_value"]: await call.answer("الطريقة غير متاحة حالياً.", show_alert=True); return
    try:
        await call.message.delete()
    except Exception: pass
    await send_payment_details(call.message, key, wallet, business_connection_id=bc_id)
    await call.answer()

@router.callback_query(F.data == "payment_home")
async def payment_home(call: CallbackQuery, state: FSMContext):
    if not await is_admin(call.from_user.id):
        await call.answer("هذه الخاصية للأدمن فقط.", show_alert=True)
        return
    await state.clear()
    await call.message.edit_text(
        section_message("طرق الدفع", "💳", "أضف بيانات وسائل الدفع الخاصة بك ليتم إرسالها تلقائياً عند طلب الدفع.", "اختار وسيلة الدفع التي تريد إدارتها."),
        reply_markup=payment_section_keyboard(PAYMENT_ENTRY_ORDER, bool(await get_account_setting(await settings_owner(call.from_user.id), "payment_enabled") if await get_account_setting(await settings_owner(call.from_user.id), "payment_enabled") is not None else 1)), parse_mode="HTML",
    )
    await call.answer()


@router.callback_query(F.data == "payment_egypt")
async def payment_egypt(call: CallbackQuery, state: FSMContext):
    if not await is_admin(call.from_user.id):
        await call.answer("هذه الخاصية للأدمن فقط.", show_alert=True)
        return
    await state.clear()
    await call.message.edit_text(
        "<blockquote><b>الشبكات المصرية</b></blockquote>\nاختر الشبكة:",
        reply_markup=payment_menu_keyboard(PAYMENT_EGYPT_ORDER, group=True), parse_mode="HTML",
    )
    await call.answer()


@router.callback_query(F.data.startswith("payment_wallet_"))
async def payment_wallet_open(call: CallbackQuery, state: FSMContext):
    if not await is_admin(call.from_user.id):
        await call.answer("هذه الخاصية للأدمن فقط.", show_alert=True)
        return
    key = call.data.removeprefix("payment_wallet_")
    if key not in PAYMENT_METHODS:
        await call.answer("وسيلة الدفع غير معروفة.", show_alert=True)
        return
    await state.clear()
    owner = await settings_owner(call.from_user.id)
    text, keyboard = await payment_wallet_panel(owner, key)
    await edit_or_replace(call, text, keyboard)
    await call.answer()


@router.callback_query(F.data.startswith("payment_toggle_"))
async def payment_wallet_toggle(call: CallbackQuery):
    if not await is_admin(call.from_user.id):
        await call.answer("هذه الخاصية للأدمن فقط.", show_alert=True)
        return
    key = call.data.removeprefix("payment_toggle_")
    if key not in PAYMENT_METHODS:
        await call.answer("وسيلة الدفع غير معروفة.", show_alert=True)
        return
    owner = await settings_owner(call.from_user.id)
    await toggle_payment_wallet(owner, key)
    text, keyboard = await payment_wallet_panel(owner, key)
    await edit_or_replace(call, text, keyboard)
    await call.answer("تم تحديث حالة المحفظة.")


@router.callback_query(F.data.startswith("payment_edit_"))
async def payment_wallet_edit(call: CallbackQuery, state: FSMContext):
    if not await is_admin(call.from_user.id):
        await call.answer("هذه الخاصية للأدمن فقط.", show_alert=True)
        return
    key = call.data.removeprefix("payment_edit_")
    if key not in PAYMENT_METHODS:
        await call.answer("وسيلة الدفع غير معروفة.", show_alert=True)
        return
    info = PAYMENT_METHODS[key]
    await state.clear()
    await state.update_data(payment_owner=await settings_owner(call.from_user.id), payment_key=key)
    if info.get("network_required"):
        await state.set_state(PaymentSG.network)
        prompt = info["network_prompt"]
    else:
        await state.update_data(payment_network="")
        await state.set_state(PaymentSG.value)
        prompt = info["prompt"]
    await call.message.edit_text(
        f"<tg-emoji emoji-id='6050674936475818773'>💬</tg-emoji> {safe_html(prompt)}",
        reply_markup=cancel_kb(), parse_mode="HTML",
    )
    await call.answer()


@router.message(PaymentSG.network)
async def payment_network_receive(message: Message, state: FSMContext):
    if not message.from_user or not await is_admin(message.from_user.id):
        return
    network = (message.text or "").strip()
    data = await state.get_data()
    key = data.get("payment_key")
    if key not in PAYMENT_METHODS or not PAYMENT_METHODS[key].get("network_required"):
        await state.clear()
        await message.answer("انتهت جلسة الإعداد؛ افتح طرق الدفع وحاول مرة أخرى.")
        return
    if not network or len(network) > 32 or not all(ch.isalnum() or ch in " ._-" for ch in network):
        await message.answer("أرسل اسم شبكة صحيحًا، مثل TRC20 أو ERC20 أو BEP20 أو TON.")
        return
    await state.update_data(payment_network=network)
    await state.set_state(PaymentSG.value)
    await message.answer(
        f"<tg-emoji emoji-id='6050674936475818773'>💬</tg-emoji> تم حفظ الشبكة مؤقتًا. أرسل البيانات (الأيدي/الرقم/العنوان) لـ {safe_html(PAYMENT_METHODS[key]['name'])} الآن:",
        parse_mode="HTML",
    )


@router.message(PaymentSG.value)
async def payment_value_receive(message: Message, state: FSMContext):
    if not message.from_user or not await is_admin(message.from_user.id):
        return
    value = (message.text or "").strip()
    data = await state.get_data()
    key = data.get("payment_key")
    owner = data.get("payment_owner")
    if key not in PAYMENT_METHODS or not owner:
        await state.clear()
        await message.answer("انتهت جلسة الإعداد؛ افتح طرق الدفع وحاول مرة أخرى.")
        return
    if not value or len(value) > 256:
        await message.answer("أرسل قيمة من 1 إلى 256 حرفًا/رقمًا.")
        return
    if PAYMENT_METHODS[key].get("alnum_only") and not value.isalnum():
        await message.answer("عنوان شام كاش يقبل الحروف والأرقام فقط، بدون مسافات أو رموز.")
        return
    network = data.get("payment_network", "") if PAYMENT_METHODS[key].get("network_required") else ""
    await save_payment_wallet(owner, key, value, network)
    await state.clear()
    await message.answer("تم حفظ بيانات المحفظة.", reply_markup=back_kb(f"payment_wallet_{key}"), parse_mode="HTML")

def single_tool_kb(label, enabled, toggle_callback, icon):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text=f"{'تعطيل' if enabled else 'تفعيل'} {label}",
            callback_data=toggle_callback,
            style="danger" if enabled else "success",
            icon_custom_emoji_id="6206110936789423908" if enabled else "6206479140040743133"
        )],
        [InlineKeyboardButton(text="رجوع", callback_data="home", style="danger", icon_custom_emoji_id="5445365692004071819")]
    ])

@router.callback_query(F.data == "transfer_tool")
async def transfer_tool(call: CallbackQuery):
    if not await is_admin(call.from_user.id):
        return
    owner = await settings_owner(call.from_user.id)
    enabled = bool(await get_account_setting(owner, "transfer_enabled") or 0)
    await call.message.edit_text(
        f"<tg-emoji emoji-id='5444860552310457690'>🔄</tg-emoji> <b>أكواد التحويل</b>\n\n<blockquote>الحالة الحالية: <b>{'مفعّلة' if enabled else 'معطّلة'}</b>\n\nتقدر تستقبل طلبات تحويل الرصيد من العملاء تلقائيًا.\n\nاكتب رقم الهاتف ثم المبلغ مثل: <code>01000000000 100</code></blockquote>",
        reply_markup=single_tool_kb("أكواد التحويل", enabled, "transfer_toggle", "5444860552310457690"),
        parse_mode="HTML"
    )
    await call.answer()

@router.callback_query(F.data == "transfer_toggle")
async def transfer_toggle(call: CallbackQuery):
    owner = await settings_owner(call.from_user.id)
    cur = await get_account_setting(owner, "transfer_enabled") or 0
    await set_account_setting(owner, "transfer_enabled", 0 if cur else 1)
    await transfer_tool(call)

@router.callback_query(F.data == "calculator_tool")
async def calculator_tool(call: CallbackQuery):
    if not await is_admin(call.from_user.id):
        return
    owner = await settings_owner(call.from_user.id)
    enabled = bool(await get_account_setting(owner, "calculator_enabled") or 0)
    await call.message.edit_text(
        f"<tg-emoji emoji-id='5935938364086685805'>🧮</tg-emoji> <b>الآلة الحاسبة</b>\n\n<blockquote>الحالة الحالية: <b>{'مفعّلة' if enabled else 'معطّلة'}</b>\n\nاكتب عملية حسابية وسيقوم البوت بإرسال النتيجة فورًا.\n\nمثال: <code>25*4</code> أو <code>100/2</code></blockquote>",
        reply_markup=single_tool_kb("الآلة الحاسبة", enabled, "calculator_toggle", "5935938364086685805"),
        parse_mode="HTML"
    )
    await call.answer()

@router.callback_query(F.data == "calculator_toggle")
async def calculator_toggle(call: CallbackQuery):
    owner = await settings_owner(call.from_user.id)
    cur = await get_account_setting(owner, "calculator_enabled") or 0
    await set_account_setting(owner, "calculator_enabled", 0 if cur else 1)
    await calculator_tool(call)

def media_kb(enabled, types):
    def b(label, key):
        active = key in types
        return InlineKeyboardButton(text=label, callback_data=f"media_type_{key}", style="success" if active else "danger", icon_custom_emoji_id="6206479140040743133" if active else "6206110936789423908")
    toggle_emoji = "6206110936789423908" if enabled else "6206479140040743133"
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"{'تعطيل' if enabled else 'تفعيل'} إدارة الميديا", callback_data="media_toggle", style="danger" if enabled else "success", icon_custom_emoji_id=toggle_emoji)],
        [b("الرسائل النصية", "text"), b("الصور", "photo")], [b("الفيديو", "video"), b("الملصقات", "sticker")],
        [b("الملفات", "document"), b("الصوتيات", "audio")], [b("البصمات", "voice"), b("الرسائل المتحركة", "animation")],
        [InlineKeyboardButton(text="رجوع", callback_data="home", style="danger", icon_custom_emoji_id="5445365692004071819")]
    ])

@router.callback_query(F.data == "media_manager")
async def media_manager(call: CallbackQuery):
    if not await is_admin(call.from_user.id): return
    owner = await settings_owner(call.from_user.id); await ensure_account_settings(owner)
    enabled = await get_account_setting(owner, "media_enabled") or 0
    raw = await get_account_setting(owner, "media_delete_types") or "[]"
    try: types = set(json.loads(raw))
    except Exception: types = set()
    await call.message.edit_text("<tg-emoji emoji-id='5445059250382469069'>📷</tg-emoji> <b>إدارة الميديا</b>\n\n<blockquote>تقدر تتحكم في أنواع الرسائل التي يسمح بها العملاء.\n\nاضغط على أي زر لتغيير الحالة. عند التفعيل تُحذف رسائل العملاء من هذا النوع تلقائيًا.</blockquote>", reply_markup=media_kb(bool(enabled), types), parse_mode="HTML"); await call.answer()

@router.callback_query(F.data == "media_toggle")
async def media_toggle(call: CallbackQuery):
    owner = await settings_owner(call.from_user.id); cur = await get_account_setting(owner, "media_enabled") or 0
    await set_account_setting(owner, "media_enabled", 0 if cur else 1); await media_manager(call); await call.answer()

@router.callback_query(F.data.startswith("media_type_"))
async def media_type_toggle(call: CallbackQuery):
    owner = await settings_owner(call.from_user.id); key = call.data[len("media_type_"):]
    raw = await get_account_setting(owner, "media_delete_types") or "[]"
    try: types = set(json.loads(raw))
    except Exception: types = set()
    types.remove(key) if key in types else types.add(key)
    await set_account_setting(owner, "media_delete_types", json.dumps(sorted(types))); await media_manager(call); await call.answer()

@router.callback_query(F.data == "admin_dashboard_video")
async def media_dashboard_video(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != OWNER_ID: return
    await state.set_state(MediaSG.dashboard_video)
    await call.message.edit_text("أرسل فيديو لوحة التحكم الآن.", reply_markup=cancel_kb()); await call.answer()

@router.message(MediaSG.dashboard_video)
async def media_dashboard_video_save(message: Message, state: FSMContext):
    if message.from_user.id != OWNER_ID: return
    if not message.video: await message.answer("أرسل فيديو فقط."); return
    await set_setting("dashboard_video_file_id", message.video.file_id)
    await set_setting("dashboard_video_type", "video")

    await set_setting("media_file_id", "")
    await set_setting("media_type", "")
    await state.clear()
    await message.answer("تم تحديث فيديو لوحة التحكم.", reply_markup=back_kb("admin_settings_section"), parse_mode="HTML")


@router.callback_query(F.data == "toggle")
async def toggle(call: CallbackQuery):
    if not await is_admin(call.from_user.id):
        return
    conn = await db()
    row = await fetchone(conn, "SELECT enabled FROM settings WHERE owner_id=?", (OWNER_ID,))
    await conn.close()
    await call.message.edit_text(
        f"<tg-emoji emoji-id='5258476306152038031'>⚙️</tg-emoji> <b>التفعيل والتعطيل</b>\n\nالحالة الحالية: <b>{'مفعّل' if row and row['enabled'] else 'متوقف'}</b>\n\nتقدر تتحكم في تشغيل أو إيقاف البوت بالكامل من الزر الموجود بالأسفل.\n\nاختار الإجراء المطلوب:",
        reply_markup=toggle_kb(bool(row and row['enabled'])), parse_mode="HTML"
    )
    await call.answer()

async def set_bot_enabled(call: CallbackQuery, enabled: int):
    if not await is_admin(call.from_user.id):
        await call.answer("اربط حسابك أولاً.", show_alert=True)
        return
    conn = await db()
    await conn.execute("UPDATE settings SET enabled=? WHERE owner_id=?", (enabled, OWNER_ID))
    await conn.commit()
    await conn.close()
    await call.message.edit_text(
        f"<b>التفعيل والتعطيل</b>\n\nتم الآن: <b>{'تفعيل البوت' if enabled else 'تعطيل البوت'}</b>",
        reply_markup=toggle_kb(bool(enabled)), parse_mode="HTML"
    )
    await call.answer("تم الحفظ.")

@router.callback_query(F.data == "toggle_switch")
async def toggle_switch(call: CallbackQuery):
    conn = await db()
    row = await fetchone(conn, "SELECT enabled FROM settings WHERE owner_id=?", (OWNER_ID,))
    await conn.close()
    await set_bot_enabled(call, 0 if row and row["enabled"] else 1)

@router.callback_query(F.data == "toggle_on")
async def toggle_on(call: CallbackQuery):
    await set_bot_enabled(call, 1)

@router.callback_query(F.data == "toggle_off")
async def toggle_off(call: CallbackQuery):
    await set_bot_enabled(call, 0)


@router.callback_query(F.data == "section_toggle_broadcast")
async def section_toggle_broadcast(call: CallbackQuery):
    if not await is_admin(call.from_user.id): return
    owner=await settings_owner(call.from_user.id); cur=await get_account_setting(owner, "broadcast_enabled") or 0
    new=0 if cur else 1; await set_account_setting(owner, "broadcast_enabled", new)
    await call.message.edit_reply_markup(reply_markup=broadcast_kb(bool(new)))
    await call.answer("تم تفعيل قسم الإذاعة" if new else "تم تعطيل قسم الإذاعة")

@router.callback_query(F.data == "section_toggle_payment")
async def section_toggle_payment(call: CallbackQuery):
    if not await is_admin(call.from_user.id): return
    owner=await settings_owner(call.from_user.id); cur=await get_account_setting(owner, "payment_enabled") or 0
    new=0 if cur else 1; await set_account_setting(owner, "payment_enabled", new)
    await call.message.edit_reply_markup(reply_markup=payment_section_keyboard(PAYMENT_ENTRY_ORDER, bool(new)))
    await call.answer("تم تفعيل قسم طرق الدفع" if new else "تم تعطيل قسم طرق الدفع")

@router.callback_query(F.data.startswith("section_toggle_"))
async def section_toggle(call: CallbackQuery):
    key=call.data.removeprefix("section_toggle_")
    if key not in {"replies","words","muted","payment","broadcast"} or not await is_admin(call.from_user.id): return
    owner=await settings_owner(call.from_user.id); cur=await get_account_setting(owner, f"{key}_enabled") or 0
    await set_account_setting(owner, f"{key}_enabled", 0 if cur else 1)
    await call.answer(f"تم {'تفعيل' if not cur else 'تعطيل'} القسم")
    builders={"replies":replies_kb, "words":words_kb, "muted":muted_kb}
    if key in builders:
        await call.message.edit_reply_markup(reply_markup=builders[key](not bool(cur)))

@router.callback_query(F.data == "replies")
async def replies_menu(call: CallbackQuery, state: FSMContext):
    if not await is_admin(call.from_user.id):
        return
    await state.clear()
    owner = await settings_owner(call.from_user.id)
    conn = await db()
    rows = await conn.execute_fetchall("SELECT COUNT(*) c FROM replies WHERE owner_id=?", (owner,))
    await conn.close()
    await call.message.edit_text(
        section_message("إدارة الردود التلقائية", "💬", f"عدد الردود: {rows[0]['c']}", "أضف أو عدّل الردود التلقائية من الأزرار بالأسفل."),
        reply_markup=replies_kb(bool(await get_account_setting(await settings_owner(call.from_user.id), "replies_enabled") if await get_account_setting(await settings_owner(call.from_user.id), "replies_enabled") is not None else 1)), parse_mode="HTML"
    )
    await call.answer()

@router.callback_query(F.data == "reply_add")
async def reply_add(call: CallbackQuery, state: FSMContext):
    if not await is_admin(call.from_user.id):
        return
    await state.update_data(reply_owner=await settings_owner(call.from_user.id))
    await state.set_state(ReplySG.add_trigger)
    await call.message.edit_text(
        "<b>إضافة رد جديد</b>\n\nالخطوة 1 من 2\nأرسل الكلمة المفتاحية.",
        reply_markup=cancel_kb(), parse_mode="HTML"
    )
    await call.answer()

@router.message(ReplySG.add_trigger)
async def reply_get_trigger(message: Message, state: FSMContext):
    if not await is_admin(message.from_user.id):
        return
    trigger = (message.text or "").strip()
    if not trigger:
        await message.answer("اكتب كلمة صحيحة.")
        return
    await state.update_data(trigger=trigger.lower())
    await state.set_state(ReplySG.add_response)
    await message.answer(
        "<b>الخطوة 2 من 2</b>\n\n"
        "أرسل نص الرد (يدعم الخط العريض، المائل، الاقتباسات، الإيموجي المميز).",
        reply_markup=cancel_kb(), parse_mode="HTML"
    )

@router.message(ReplySG.add_response)
async def reply_get_response(message: Message, state: FSMContext):
    if not await is_admin(message.from_user.id):
        return
    response = message.html_text or message.text or ""
    response = response.strip()
    if not response:
        await message.answer("اكتب رداً صحيحاً.")
        return
    await state.update_data(response=response, buttons=[])
    await state.set_state(ReplySG.ask_buttons)
    await message.answer(
        "<b>هل تريد إضافة أزرار تفاعلية؟</b>",
        reply_markup=reply_ask_btn_kb(), parse_mode="HTML"
    )

@router.callback_query(F.data == "reply_yes_btn")
async def reply_yes_btn(call: CallbackQuery, state: FSMContext):
    if not await is_admin(call.from_user.id):
        return
    await state.set_state(ReplySG.btn_label)
    await call.message.edit_text(
        "<b>إضافة زر</b>\n\nأرسل اسم الزر.\n"
        "ولإضافة إيموجي مميز، اكتب اسم الزر وضع الإيموجي بعده في نفس الرسالة.\n"
        "مثال: <code>نسخ الكود</code> ثم أرسل الإيموجي المميز بجانبه.",
        reply_markup=cancel_kb(), parse_mode="HTML"
    )
    await call.answer()

@router.callback_query(F.data == "reply_no_btn")
async def reply_no_btn(call: CallbackQuery, state: FSMContext):
    if not await is_admin(call.from_user.id):
        return
    await save_reply(call.message, state)

async def save_reply(message, state):
    data = await state.get_data()
    trigger = data.get("trigger")
    response = data.get("response")
    buttons = data.get("buttons", [])
    owner = data.get("reply_owner") or await settings_owner(message.from_user.id)
    conn = await db()
    cur = await conn.execute(
        "INSERT INTO replies(owner_id, trigger, response) VALUES(?, ?, ?)",
        (owner, trigger, response)
    )
    rid = cur.lastrowid
    for i, b in enumerate(buttons):
        await conn.execute(
            "INSERT INTO reply_buttons(reply_id, label, btn_type, btn_color, icon_custom_emoji_id, btn_value, position) "
            "VALUES(?, ?, ?, ?, ?, ?, ?)",
            (rid, b["label"], b["type"], b.get("color", "primary"),
             b.get("icon_custom_emoji_id", ""), b["value"], i)
        )
    await conn.commit()
    await conn.close()
    await state.clear()
    btns_info = ""
    if buttons:
        btns_info = "\n\n<b>الأزرار:</b>\n" + "\n".join([
            f"{b['label']} ({b['type']})" for b in buttons
        ])
    await message.answer(
        f"<b>تم حفظ الرد.</b>\n\nالكلمة: <code>{trigger}</code>\nالرد: {response}{btns_info}",
        reply_markup=back_kb("replies"), parse_mode="HTML"
    )

@router.message(ReplySG.btn_label)
async def reply_btn_label(message: Message, state: FSMContext):
    if not await is_admin(message.from_user.id):
        return
    label = (message.html_text or message.text or "").strip()
    if not label:
        await message.answer("اكتب اسماً صحيحاً.")
        return
    emoji_id = ""
    emoji_match = re.search(r"emoji-id\s*=\s*['\"]?(\d{6,})|\|\s*(\d{6,})$", label, re.I)
    if emoji_match:
        emoji_id = next((group for group in emoji_match.groups() if group), "")
        label = re.sub(r"\s*<tg-emoji[^>]*>.*?</tg-emoji>\s*", " ", label, flags=re.I)
        label = re.sub(r"\s*\|\s*\d{6,}\s*$", "", label).strip()
    else:
        for entity in (message.entities or []):
            if entity.type == "custom_emoji" and entity.custom_emoji_id:
                emoji_id = entity.custom_emoji_id
                break
        label = re.sub(r"\s*<tg-emoji[^>]*>.*?</tg-emoji>\s*", " ", label, flags=re.I).strip()
        if not label:
            label = (message.text or "").strip()
            if message.entities and emoji_id:
                label = re.sub(r"\s+", " ", label).strip()
    if not label:
        await message.answer("اكتب اسم الزر بجانب الإيموجي المميز.")
        return
    await state.update_data(current_btn_label=label, current_btn_emoji_id=emoji_id)
    await state.set_state(ReplySG.btn_type)
    await message.answer(
        f"<b>اسم الزر:</b> {label}\n\nاختر النوع:",
        reply_markup=reply_btn_type_kb(), parse_mode="HTML"
    )

@router.callback_query(F.data.startswith("btn_type_"))
async def reply_btn_type(call: CallbackQuery, state: FSMContext):
    if not await is_admin(call.from_user.id):
        return
    btn_type = call.data.split("btn_type_")[1]
    await state.update_data(current_btn_type=btn_type)
    names = {"text": "نص", "url": "رابط", "copy": "نسخ"}
    await state.set_state(ReplySG.btn_color)
    await call.message.edit_text(
        f"<b>نوع الزر:</b> {names.get(btn_type, btn_type)}\n\nاختر لون الزر:",
        reply_markup=reply_btn_color_kb(), parse_mode="HTML"
    )
    await call.answer()
    if btn_type == "url":
        hint = "أرسل الرابط (يجب أن يبدأ بـ http:// أو https://)."
    elif btn_type == "copy":
        hint = "أرسل النص الذي سيتم نسخه عند الضغط."
    else:
        hint = "أرسل النص الذي سيُرسل للعميل عند الضغط."
    await call.message.edit_text(
        f"<b>النوع:</b> {names.get(btn_type, btn_type)}\n\n{hint}",
        reply_markup=cancel_kb(), parse_mode="HTML"
    )
    await call.answer()

@router.callback_query(F.data.startswith("btn_color_"))
async def reply_btn_color(call: CallbackQuery, state: FSMContext):
    if not await is_admin(call.from_user.id):
        return
    color_key = call.data.split("btn_color_")[1]
    await state.update_data(current_btn_color=color_key)
    await state.set_state(ReplySG.btn_value)
    data = await state.get_data()
    btype = data.get("current_btn_type")
    if btype == "url":
        hint = "أرسل الرابط (يجب أن يبدأ بـ http:// أو https://)."
    elif btype == "copy":
        hint = "أرسل النص الذي سيتم نسخه عند الضغط."
    else:
        hint = "أرسل النص الذي سيُرسل للعميل عند الضغط."
    style = BTN_STYLE_MAP.get(color_key, "primary")
    await call.message.edit_text(
        f"<b>اللون:</b> {STYLE_LABEL.get(style, style)}\n\n{hint}",
        reply_markup=cancel_kb(), parse_mode="HTML"
    )
    await call.answer()

@router.message(ReplySG.btn_value)
async def reply_btn_value(message: Message, state: FSMContext):
    if not await is_admin(message.from_user.id):
        return
    value = (message.text or "").strip()
    if not value:
        await message.answer("اكتب قيمة صحيحة.")
        return
    data = await state.get_data()
    btype = data.get("current_btn_type")
    color = data.get("current_btn_color", "primary")
    if btype == "url" and not (value.startswith("http://") or value.startswith("https://")):
        await message.answer("الرابط يجب أن يبدأ بـ http:// أو https://")
        return
    style = BTN_STYLE_MAP.get(color, "primary")
    btn = {
        "label": data.get("current_btn_label"),
        "type": btype,
        "color": style,
        "icon_custom_emoji_id": data.get("current_btn_emoji_id", ""),
        "value": value,
    }
    buttons = data.get("buttons", [])
    buttons.append(btn)
    await state.update_data(buttons=buttons)
    await state.set_state(ReplySG.ask_more)
    type_name = {"text": "نص", "url": "رابط", "copy": "نسخ"}.get(btype, btype)
    await message.answer(
        f"<b>تم إضافة الزر:</b>\n"
        f"الاسم: {btn['label']}\n"
        f"النوع: {type_name}\n"
        f"عدد الأزرار الآن: <b>{len(buttons)}</b>\n\n"
        "هل تريد إضافة زر آخر؟",
        reply_markup=reply_more_kb(), parse_mode="HTML"
    )

@router.callback_query(F.data == "reply_add_more_btn")
async def reply_add_more(call: CallbackQuery, state: FSMContext):
    if not await is_admin(call.from_user.id):
        return
    await state.set_state(ReplySG.btn_label)
    await call.message.edit_text(
        "<b>إضافة زر جديد</b>\n\nأرسل اسم الزر.",
        reply_markup=cancel_kb(), parse_mode="HTML"
    )
    await call.answer()

@router.callback_query(F.data == "reply_save_btn")
async def reply_save_btn(call: CallbackQuery, state: FSMContext):
    if not await is_admin(call.from_user.id):
        return
    await call.answer("جاري الحفظ...")
    await save_reply(call.message, state)

@router.callback_query(F.data == "reply_list")
async def reply_list(call: CallbackQuery):
    if not await is_admin(call.from_user.id):
        return
    owner = await settings_owner(call.from_user.id)
    conn = await db()
    rows = await conn.execute_fetchall(
        "SELECT id, trigger, response FROM replies WHERE owner_id=? ORDER BY id DESC", (owner,)
    )
    if not rows:
        await conn.close()
        await call.message.edit_text("لا توجد ردود.", reply_markup=replies_kb(bool(await get_account_setting(await settings_owner(call.from_user.id), "replies_enabled") if await get_account_setting(await settings_owner(call.from_user.id), "replies_enabled") is not None else 1)), parse_mode="HTML")
        await call.answer()
        return
    parts = []
    for r in rows:
        btns = await conn.execute_fetchall(
            "SELECT label, btn_type, btn_color FROM reply_buttons WHERE reply_id=? ORDER BY position",
            (r["id"],)
        )
        part = f"<b>#{r['id']}</b>\nالكلمة: <code>{r['trigger']}</code>\nالرد: {r['response']}"
        if btns:
            part += "\n<b>الأزرار:</b>\n" + "\n".join([
                f"{b['label']} ({b['btn_type']})" for b in btns
            ])
        parts.append(part)
    await conn.close()
    await call.message.edit_text(
        "<b>قائمة الردود</b>\n\n" + "\n\n".join(parts),
        reply_markup=replies_kb(bool(await get_account_setting(await settings_owner(call.from_user.id), "replies_enabled") if await get_account_setting(await settings_owner(call.from_user.id), "replies_enabled") is not None else 1)), parse_mode="HTML"
    )
    await call.answer()

@router.callback_query(F.data == "reply_edit_list")
async def reply_edit_list(call: CallbackQuery):
    if not await is_admin(call.from_user.id):
        return
    owner = await settings_owner(call.from_user.id)
    conn = await db()
    rows = await conn.execute_fetchall(
        "SELECT id, trigger FROM replies WHERE owner_id=? ORDER BY id DESC LIMIT 30", (owner,)
    )
    await conn.close()
    if not rows:
        await call.message.edit_text("لا توجد ردود للتعديل.", reply_markup=replies_kb(bool(await get_account_setting(await settings_owner(call.from_user.id), "replies_enabled") if await get_account_setting(await settings_owner(call.from_user.id), "replies_enabled") is not None else 1)), parse_mode="HTML")
        return
    kb = [[InlineKeyboardButton(text=f"#{r['id']} - {r['trigger']}", callback_data=f"redit_{r['id']}", style="primary", icon_custom_emoji_id="5888880224195581055")] for r in rows]
    kb.append([InlineKeyboardButton(text="رجوع", callback_data="replies", style="danger", icon_custom_emoji_id="5445365692004071819")])
    await call.message.edit_text(
        "<b>اختر الرد:</b>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=kb), parse_mode="HTML"
    )
    await call.answer()

@router.callback_query(
    F.data.startswith("redit_") & ~F.data.startswith("redit_trigger_")
    & ~F.data.startswith("redit_response_") & ~F.data.startswith("redit_clearbtns_")
)
async def reply_edit_menu(call: CallbackQuery):
    if not await is_admin(call.from_user.id):
        return
    rid = int(call.data.split("_")[-1])
    owner = await settings_owner(call.from_user.id)
    conn = await db()
    row = await fetchone(conn,
        "SELECT id, trigger, response FROM replies WHERE id=? AND owner_id=?", (rid, owner))
    if not row:
        await conn.close()
        await call.answer("غير موجود.", show_alert=True)
        return
    btns = await conn.execute_fetchall(
        "SELECT label, btn_type, btn_color FROM reply_buttons WHERE reply_id=? ORDER BY position", (rid,))
    await conn.close()
    btns_txt = "\n\n<b>الأزرار:</b>\n" + "\n".join([
        f"{b['label']} ({b['btn_type']})" for b in btns
    ]) if btns else "\n\nلا توجد أزرار."
    await call.message.edit_text(
        f"<b>تعديل الرد #{rid}</b>\n\nالكلمة: <code>{row['trigger']}</code>\nالرد: {row['response']}{btns_txt}",
        reply_markup=reply_edit_kb(rid), parse_mode="HTML"
    )
    await call.answer()

@router.callback_query(F.data.startswith("redit_trigger_"))
async def redit_trigger(call: CallbackQuery, state: FSMContext):
    if not await is_admin(call.from_user.id):
        return
    rid = int(call.data.split("_")[-1])
    await state.update_data(edit_rid=rid)
    await state.set_state(ReplySG.edit_trigger)
    await call.message.edit_text(
        "<b>تعديل الكلمة المفتاحية</b>\n\nأرسل الكلمة الجديدة.",
        reply_markup=cancel_kb(), parse_mode="HTML"
    )
    await call.answer()

@router.message(ReplySG.edit_trigger)
async def redit_trigger_save(message: Message, state: FSMContext):
    if not await is_admin(message.from_user.id):
        return
    text = (message.text or "").strip().lower()
    if not text:
        await message.answer("اكتب كلمة صحيحة.")
        return
    data = await state.get_data()
    owner = await settings_owner(message.from_user.id)
    conn = await db()
    await conn.execute("UPDATE replies SET trigger=? WHERE id=? AND owner_id=?",
                       (text, data.get("edit_rid"), owner))
    await conn.commit()
    await conn.close()
    await state.clear()
    await message.answer(f"تم التعديل: <code>{text}</code>", reply_markup=back_kb("replies"), parse_mode="HTML")

@router.callback_query(F.data.startswith("redit_response_"))
async def redit_response(call: CallbackQuery, state: FSMContext):
    if not await is_admin(call.from_user.id):
        return
    rid = int(call.data.split("_")[-1])
    await state.update_data(edit_rid=rid)
    await state.set_state(ReplySG.edit_response)
    await call.message.edit_text(
        "<b>تعديل نص الرد</b>\n\nأرسل النص الجديد.",
        reply_markup=cancel_kb(), parse_mode="HTML"
    )
    await call.answer()

@router.message(ReplySG.edit_response)
async def redit_response_save(message: Message, state: FSMContext):
    if not await is_admin(message.from_user.id):
        return
    text = message.html_text or message.text or ""
    text = text.strip()
    if not text:
        await message.answer("اكتب رداً صحيحاً.")
        return
    data = await state.get_data()
    owner = await settings_owner(message.from_user.id)
    conn = await db()
    await conn.execute("UPDATE replies SET response=? WHERE id=? AND owner_id=?",
                       (text, data.get("edit_rid"), owner))
    await conn.commit()
    await conn.close()
    await state.clear()
    await message.answer("تم تعديل نص الرد.", reply_markup=back_kb("replies"), parse_mode="HTML")

@router.callback_query(F.data.startswith("redit_clearbtns_"))
async def redit_clear(call: CallbackQuery):
    if not await is_admin(call.from_user.id):
        return
    rid = int(call.data.split("_")[-1])
    conn = await db()
    await conn.execute("DELETE FROM reply_buttons WHERE reply_id=?", (rid,))
    await conn.commit()
    await conn.close()
    await call.answer("تم حذف الأزرار.", show_alert=True)
    call.data = f"redit_{rid}"
    await reply_edit_menu(call)

@router.callback_query(F.data == "reply_del_list")
async def reply_del_list(call: CallbackQuery):
    if not await is_admin(call.from_user.id):
        return
    owner = await settings_owner(call.from_user.id)
    conn = await db()
    rows = await conn.execute_fetchall(
        "SELECT id, trigger FROM replies WHERE owner_id=? ORDER BY id DESC LIMIT 30", (owner,))
    await conn.close()
    if not rows:
        await call.message.edit_text("لا توجد ردود.", reply_markup=replies_kb(bool(await get_account_setting(await settings_owner(call.from_user.id), "replies_enabled") if await get_account_setting(await settings_owner(call.from_user.id), "replies_enabled") is not None else 1)), parse_mode="HTML")
        return
    kb = [[InlineKeyboardButton(text=f"#{r['id']} - {r['trigger']}", callback_data=f"rdel_{r['id']}", style="danger", icon_custom_emoji_id="6039522349517115015")] for r in rows]
    kb.append([InlineKeyboardButton(text="رجوع", callback_data="replies", style="danger", icon_custom_emoji_id="5445365692004071819")])
    await call.message.edit_text(
        "<b>اختر الرد للحذف:</b>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=kb), parse_mode="HTML"
    )
    await call.answer()

@router.callback_query(F.data.startswith("rdel_"))
async def reply_del_confirm(call: CallbackQuery):
    if not await is_admin(call.from_user.id):
        return
    rid = int(call.data.split("_")[-1])
    conn = await db()
    row = await fetchone(conn, "SELECT trigger FROM replies WHERE id=? AND owner_id=?", (rid, await settings_owner(call.from_user.id)))
    await conn.close()
    if not row:
        await call.answer("غير موجود.", show_alert=True)
        return
    await call.message.edit_text(
        f"<b>تأكيد الحذف</b>\n\n<code>{row['trigger']}</code>",
        reply_markup=confirm_kb("rdel", str(rid)), parse_mode="HTML"
    )
    await call.answer()


@router.callback_query(F.data == "words")
async def words_menu(call: CallbackQuery, state: FSMContext):
    if not await is_admin(call.from_user.id):
        return
    await state.clear()
    conn = await db()
    rows = await conn.execute_fetchall("SELECT COUNT(*) c FROM banned_words WHERE owner_id=?", (await settings_owner(call.from_user.id),))
    await conn.close()
    await call.message.edit_text(
        section_message("الكلمات الممنوعة", "🚫", f"عدد الكلمات: {rows[0]['c']}", "أضف الكلمات التي تريد منعها أو عدّل القائمة من الأسفل."),
        reply_markup=words_kb(bool(await get_account_setting(await settings_owner(call.from_user.id), "words_enabled") if await get_account_setting(await settings_owner(call.from_user.id), "words_enabled") is not None else 1)), parse_mode="HTML"
    )
    await call.answer()

@router.callback_query(F.data == "word_add")
async def word_add(call: CallbackQuery, state: FSMContext):
    if not await is_admin(call.from_user.id):
        return
    await state.set_state(WordSG.add_word)
    await call.message.edit_text(
        "<b>إضافة كلمة ممنوعة</b>\n\nأرسل الكلمة.",
        reply_markup=cancel_kb(), parse_mode="HTML"
    )
    await call.answer()

@router.message(WordSG.add_word)
async def word_save(message: Message, state: FSMContext):
    if not await is_admin(message.from_user.id):
        return
    w = (message.text or "").strip().lower()
    if not w:
        await message.answer("اكتب كلمة صحيحة.")
        return
    conn = await db()
    await conn.execute("INSERT INTO banned_words(owner_id, word) VALUES(?, ?)", (await settings_owner(message.from_user.id), w))
    await conn.commit()
    await conn.close()
    await state.clear()
    await message.answer(f"تمت الإضافة: <code>{w}</code>", reply_markup=back_kb("words"), parse_mode="HTML")

@router.callback_query(F.data == "word_list")
async def word_list(call: CallbackQuery):
    if not await is_admin(call.from_user.id):
        return
    conn = await db()
    rows = await conn.execute_fetchall(
        "SELECT id, word FROM banned_words WHERE owner_id=? ORDER BY id DESC", (await settings_owner(call.from_user.id),))
    await conn.close()
    body = "\n".join([f"<b>#{r['id']}</b> - <code>{r['word']}</code>" for r in rows]) or "لا توجد كلمات."
    await call.message.edit_text(
        "<b>قائمة الكلمات</b>\n\n" + body, reply_markup=words_kb(bool(await get_account_setting(await settings_owner(call.from_user.id), "words_enabled") if await get_account_setting(await settings_owner(call.from_user.id), "words_enabled") is not None else 1)), parse_mode="HTML"
    )
    await call.answer()

@router.callback_query(F.data == "word_edit_list")
async def word_edit_list(call: CallbackQuery):
    if not await is_admin(call.from_user.id):
        return
    conn = await db()
    rows = await conn.execute_fetchall(
        "SELECT id, word FROM banned_words WHERE owner_id=? ORDER BY id DESC LIMIT 30", (await settings_owner(call.from_user.id),))
    await conn.close()
    if not rows:
        await call.message.edit_text("لا توجد كلمات.", reply_markup=words_kb(bool(await get_account_setting(await settings_owner(call.from_user.id), "words_enabled") if await get_account_setting(await settings_owner(call.from_user.id), "words_enabled") is not None else 1)), parse_mode="HTML")
        return
    kb = [[InlineKeyboardButton(text=f"#{r['id']} - {r['word']}", callback_data=f"wedit_{r['id']}", style="primary", icon_custom_emoji_id="5257991477358763590")] for r in rows]
    kb.append([InlineKeyboardButton(text="رجوع", callback_data="words", style="danger", icon_custom_emoji_id="5445365692004071819")])
    await call.message.edit_text(
        "<b>اختر الكلمة:</b>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=kb), parse_mode="HTML"
    )
    await call.answer()

@router.callback_query(F.data.startswith("wedit_"))
async def word_edit(call: CallbackQuery, state: FSMContext):
    if not await is_admin(call.from_user.id):
        return
    wid = int(call.data.split("_")[-1])
    await state.update_data(edit_wid=wid)
    await state.set_state(WordSG.edit_word)
    await call.message.edit_text(
        "<b>تعديل الكلمة</b>\n\nأرسل الكلمة الجديدة.",
        reply_markup=cancel_kb(), parse_mode="HTML"
    )
    await call.answer()

@router.message(WordSG.edit_word)
async def word_edit_save(message: Message, state: FSMContext):
    if not await is_admin(message.from_user.id):
        return
    w = (message.text or "").strip().lower()
    if not w:
        await message.answer("اكتب كلمة صحيحة.")
        return
    data = await state.get_data()
    conn = await db()
    await conn.execute("UPDATE banned_words SET word=? WHERE id=? AND owner_id=?",
                       (w, data.get("edit_wid"), await settings_owner(message.from_user.id)))
    await conn.commit()
    await conn.close()
    await state.clear()
    await message.answer(f"تم التعديل: <code>{w}</code>", reply_markup=back_kb("words"), parse_mode="HTML")

@router.callback_query(F.data == "word_del_list")
async def word_del_list(call: CallbackQuery):
    if not await is_admin(call.from_user.id):
        return
    conn = await db()
    rows = await conn.execute_fetchall(
        "SELECT id, word FROM banned_words WHERE owner_id=? ORDER BY id DESC LIMIT 30", (await settings_owner(call.from_user.id),))
    await conn.close()
    if not rows:
        await call.message.edit_text("لا توجد كلمات.", reply_markup=words_kb(bool(await get_account_setting(await settings_owner(call.from_user.id), "words_enabled") if await get_account_setting(await settings_owner(call.from_user.id), "words_enabled") is not None else 1)), parse_mode="HTML")
        return
    kb = [[InlineKeyboardButton(text=f"#{r['id']} - {r['word']}", callback_data=f"wdel_{r['id']}", style="danger", icon_custom_emoji_id="5258130763148172425")] for r in rows]
    kb.append([InlineKeyboardButton(text="رجوع", callback_data="words", style="danger", icon_custom_emoji_id="5445365692004071819")])
    await call.message.edit_text(
        "<b>اختر الكلمة للحذف:</b>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=kb), parse_mode="HTML"
    )
    await call.answer()

@router.callback_query(F.data.startswith("wdel_"))
async def word_del_confirm(call: CallbackQuery):
    if not await is_admin(call.from_user.id):
        return
    wid = int(call.data.split("_")[-1])
    conn = await db()
    row = await fetchone(conn, "SELECT word FROM banned_words WHERE id=? AND owner_id=?", (wid, await settings_owner(call.from_user.id)))
    await conn.close()
    if not row:
        await call.answer("غير موجودة.", show_alert=True)
        return
    await call.message.edit_text(
        f"<b>تأكيد الحذف</b>\n\n<code>{row['word']}</code>",
        reply_markup=confirm_kb("wdel", str(wid)), parse_mode="HTML"
    )
    await call.answer()


@router.callback_query(F.data == "muted")
async def muted_menu(call: CallbackQuery, state: FSMContext):
    if not await is_admin(call.from_user.id):
        return
    await state.clear()
    conn = await db()
    rows = await conn.execute_fetchall(
        "SELECT COUNT(*) c FROM muted WHERE connection_id IN "
        "(SELECT connection_id FROM business WHERE user_id=?) "
        "AND chat_id NOT IN (?)",
        (OWNER_ID, OWNER_ID))
    await conn.close()
    await call.message.edit_text(
        section_message("إدارة المكتومين", "🔇", f"عدد المكتومين: {rows[0]['c']}", "للكتم: اكتب كلمة (كتم) في الشات.", "لإلغاء الكتم: اكتب كلمة (الغاء الكتم) في الشات."),
        reply_markup=muted_kb(bool(await get_account_setting(await settings_owner(call.from_user.id), "muted_enabled") if await get_account_setting(await settings_owner(call.from_user.id), "muted_enabled") is not None else 1)), parse_mode="HTML"
    )
    await call.answer()

@router.callback_query(F.data == "mute_add")
async def mute_add(call: CallbackQuery, state: FSMContext):
    if not await is_admin(call.from_user.id): return
    await state.set_state(MuteSG.chat_id)
    await call.message.edit_text("<b>كتم عميل</b>\n\nأرسل آيدي العميل أو آيدي محادثة Business المراد كتمه.", reply_markup=cancel_kb(), parse_mode="HTML")
    await call.answer()

@router.message(MuteSG.chat_id)
async def mute_add_save(message: Message, state: FSMContext):
    if not await is_admin(message.from_user.id): return
    try: cid=int((message.text or '').strip())
    except: await message.answer("أرسل آيدي رقمي صحيح."); return
    if cid == OWNER_ID:
        await state.clear()
        await message.answer("<blockquote><b>هذا الحساب محمي ولا يمكن كتمه.</b></blockquote>", reply_markup=back_kb("muted"), parse_mode="HTML")
        return
    conn=await db(); rows=await conn.execute_fetchall("SELECT connection_id FROM business WHERE user_id=? AND enabled=1", (message.from_user.id,))
    if not rows:
        await conn.close(); await state.clear(); await message.answer("لا يوجد حساب Business مرتبط.", reply_markup=back_kb("muted"), parse_mode="HTML"); return
    for row in rows:
        await conn.execute("INSERT OR IGNORE INTO muted(connection_id, chat_id) VALUES(?, ?)", (row["connection_id"], cid))
    await conn.commit(); await conn.close(); await state.clear(); await message.answer(f"تم كتم العميل <code>{cid}</code>.", reply_markup=back_kb("muted"), parse_mode="HTML")

@router.callback_query(F.data == "mute_list")
async def mute_list(call: CallbackQuery):
    if not await is_admin(call.from_user.id):
        return
    conn = await db()
    rows = await conn.execute_fetchall(
        "SELECT chat_id FROM muted WHERE connection_id IN "
        "(SELECT connection_id FROM business WHERE user_id=?) "
        "AND chat_id NOT IN (?)",
        (call.from_user.id, call.from_user.id))
    await conn.close()
    body = "\n".join([f"<code>{r['chat_id']}</code>" for r in rows]) or "فارغة."
    await call.message.edit_text(
        "<b>المكتومين</b>\n\n" + body, reply_markup=muted_kb(bool(await get_account_setting(await settings_owner(call.from_user.id), "muted_enabled") if await get_account_setting(await settings_owner(call.from_user.id), "muted_enabled") is not None else 1)), parse_mode="HTML"
    )
    await call.answer()

@router.callback_query(F.data == "mute_unmute_list")
async def mute_unmute_list(call: CallbackQuery):
    if not await is_admin(call.from_user.id):
        return
    conn = await db()
    rows = await conn.execute_fetchall(
        "SELECT chat_id FROM muted WHERE connection_id IN "
        "(SELECT connection_id FROM business WHERE user_id=?) "
        "AND chat_id NOT IN (?)",
        (call.from_user.id, call.from_user.id))
    await conn.close()
    if not rows:
        await call.message.edit_text("لا يوجد مكتومين.", reply_markup=muted_kb(bool(await get_account_setting(await settings_owner(call.from_user.id), "muted_enabled") if await get_account_setting(await settings_owner(call.from_user.id), "muted_enabled") is not None else 1)), parse_mode="HTML")
        return
    kb = [[InlineKeyboardButton(text=str(r["chat_id"]), callback_data=f"munmute_{r['chat_id']}", style="primary", icon_custom_emoji_id="5444988177263654261")] for r in rows]
    kb.append([InlineKeyboardButton(text="رجوع", callback_data="muted", style="danger", icon_custom_emoji_id="5445365692004071819")])
    await call.message.edit_text(
        "<b>اختر العميل:</b>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=kb), parse_mode="HTML"
    )
    await call.answer()

@router.callback_query(F.data.startswith("munmute_"))
async def mute_unmute(call: CallbackQuery):
    if not await is_admin(call.from_user.id):
        return
    cid = int(call.data.split("_")[-1])
    conn = await db()
    await conn.execute("DELETE FROM muted WHERE chat_id=?", (cid,))
    await conn.commit()
    await conn.close()
    await call.answer("تم رفع الكتم.")
    await mute_unmute_list(call)


def account_force_kb(enabled=True):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"{'تعطيل' if enabled else 'تفعيل'} الاشتراك الإجباري", callback_data="account_force_toggle", style="danger" if enabled else "success", icon_custom_emoji_id="6206110936789423908" if enabled else "6206479140040743133")],
        [InlineKeyboardButton(text="حذف قناة من الحساب", callback_data="account_force_del_list", style="danger", icon_custom_emoji_id="6039522349517115015"), InlineKeyboardButton(text="إضافة قناة للحساب", callback_data="account_force_add", style="primary", icon_custom_emoji_id="5778455936410588193")],
        [InlineKeyboardButton(text="عرض قنوات الحساب", callback_data="account_force_list", style="primary", icon_custom_emoji_id="6039391078136681499")],
        [InlineKeyboardButton(text="رجوع", callback_data="home", style="danger", icon_custom_emoji_id="5895383238473421210")]
    ])

@router.callback_query(F.data == "account_force")
async def account_force(call: CallbackQuery, state: FSMContext):
    if not await is_account_linked(call.from_user.id): return
    owner=call.from_user.id; conn=await db(); row=await fetchone(conn, "SELECT COUNT(*) c FROM force_channels WHERE owner_id=? AND scope='account'", (owner,)); await conn.close()
    enabled=bool(await get_account_setting(owner, "account_force_enabled") if await get_account_setting(owner, "account_force_enabled") is not None else 1)
    await call.message.edit_text(f"<b>الاشتراك الإجباري للحساب</b>\n\n<blockquote>الحالة: <b>{'مفعّل' if enabled else 'معطّل'}</b>\nعدد القنوات: <b>{row['c']}</b>\nهذه القنوات تخص حسابك فقط.</blockquote>", reply_markup=account_force_kb(enabled), parse_mode="HTML"); await call.answer()

@router.callback_query(F.data == "account_force_toggle")
async def account_force_toggle(call: CallbackQuery):
    if not await is_account_linked(call.from_user.id): return
    owner=call.from_user.id; cur=await get_account_setting(owner, "account_force_enabled") or 0
    await set_account_setting(owner, "account_force_enabled", 0 if cur else 1)
    await call.message.edit_text("<b>تم تحديث حالة الاشتراك الإجباري للحساب.</b>", reply_markup=back_kb("account_force"), parse_mode="HTML")

@router.callback_query(F.data == "account_force_add")
async def account_force_add(call: CallbackQuery, state: FSMContext):
    if not await is_account_linked(call.from_user.id): return
    await state.update_data(force_owner=call.from_user.id, force_scope="account"); await state.set_state(ForceSG.add_channel)
    await call.message.edit_text("<b>إضافة قناة للحساب</b>\n\nأرسل @username أو -100...", reply_markup=cancel_kb(), parse_mode="HTML"); await call.answer()

@router.callback_query(F.data == "account_force_list")
async def account_force_list(call: CallbackQuery):
    owner=call.from_user.id; conn=await db(); rows=await conn.execute_fetchall("SELECT id, title, channel FROM force_channels WHERE owner_id=? AND scope='account' ORDER BY id", (owner,)); await conn.close()
    body="\n\n".join(f"<b>#{r['id']} {safe_html(r['title'])}</b>\n<code>{safe_html(r['channel'])}</code>" for r in rows) or "لا توجد قنوات."
    await call.message.edit_text("<b>قنوات الاشتراك الإجباري للحساب</b>\n\n"+body, reply_markup=account_force_kb(), parse_mode="HTML"); await call.answer()

@router.callback_query(F.data == "account_force_del_list")
async def account_force_del_list(call: CallbackQuery):
    if not await is_account_linked(call.from_user.id):
        return
    conn = await db()
    rows = await conn.execute_fetchall("SELECT id, title FROM force_channels WHERE owner_id=? AND scope='account' ORDER BY id", (call.from_user.id,))
    await conn.close()
    if not rows:
        await call.message.edit_text("لا توجد قنوات لحذفها.", reply_markup=account_force_kb(), parse_mode="HTML")
        await call.answer()
        return
    kb = [[InlineKeyboardButton(text=f"#{r['id']} - {r['title']}", callback_data=f"afdel_{r['id']}", style="danger", icon_custom_emoji_id="6039522349517115015")] for r in rows]
    kb.append([InlineKeyboardButton(text="رجوع", callback_data="account_force", style="danger", icon_custom_emoji_id="5445365692004071819")])
    await call.message.edit_text("<b>اختر قناة الحذف:</b>", reply_markup=InlineKeyboardMarkup(inline_keyboard=kb), parse_mode="HTML")
    await call.answer()

@router.callback_query(F.data.startswith("afdel_"))
async def account_force_del_confirm(call: CallbackQuery):
    if not await is_account_linked(call.from_user.id):
        return
    fid = int(call.data.split("_")[-1])
    conn = await db()
    row = await fetchone(conn, "SELECT title FROM force_channels WHERE id=? AND owner_id=? AND scope='account'", (fid, call.from_user.id))
    await conn.close()
    if not row:
        await call.answer("القناة غير موجودة.", show_alert=True)
        return
    await call.message.edit_text(f"<b>تأكيد حذف القناة</b>\n\n{safe_html(row['title'])}", reply_markup=confirm_kb("afdel", str(fid)), parse_mode="HTML")
    await call.answer()

@router.callback_query(F.data == "force")
async def force_menu(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != OWNER_ID:
        return
    await state.clear()
    conn = await db()
    rows = await conn.execute_fetchall("SELECT COUNT(*) c FROM force_channels WHERE owner_id=? AND scope='bot'", (OWNER_ID,))
    await conn.close()
    await call.message.edit_text(
        f"<b>الاشتراك الإجباري</b>\n\nعدد القنوات: <b>{rows[0]['c']}</b>\n\n"
        "يجب أن يكون البوت مشرفاً في القناة.",
        reply_markup=force_kb(), parse_mode="HTML"
    )
    await call.answer()

@router.callback_query(F.data == "force_add")
async def force_add(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != OWNER_ID:
        return
    await state.update_data(force_owner=OWNER_ID, force_scope="bot")
    await state.set_state(ForceSG.add_channel)
    await call.message.edit_text(
        "<b>إضافة قناة</b>\n\nالخطوة 1 من 2\nأرسل المعرف:\n"
        "<code>@username</code> أو <code>-1001234567890</code>",
        reply_markup=cancel_kb(), parse_mode="HTML"
    )
    await call.answer()

@router.message(ForceSG.add_channel)
async def force_get_channel(message: Message, state: FSMContext):
    if not await is_admin(message.from_user.id):
        return
    ch = (message.text or "").strip()
    if not ch:
        await message.answer("اكتب معرف صحيح.")
        return
    try:
        channel_chat = await message.bot.get_chat(chat_id=ch)
        channel_title = channel_chat.title or channel_chat.full_name or ch
    except Exception:
        await message.answer(
            "لم أستطع الوصول إلى القناة. تأكد أن البوت مشرف فيها وأن المعرف صحيح، ثم أرسل المعرف مرة أخرى.",
            reply_markup=cancel_kb(), parse_mode="HTML"
        )
        return
    data = await state.get_data()
    return_callback = "account_force" if data.get("force_scope") == "account" else "force"
    conn = await db()
    await conn.execute(
        "INSERT INTO force_channels(owner_id, channel, title, scope) VALUES(?, ?, ?, ?)",
        (data.get("force_owner", OWNER_ID), ch, channel_title, data.get("force_scope", "account"))
    )
    await conn.commit()
    await conn.close()
    await state.clear()
    await message.answer(
        f"تمت إضافة القناة تلقائياً باسم: <b>{safe_html(channel_title)}</b>\n\n"
        f"المعرف: <code>{safe_html(ch)}</code>",
        reply_markup=back_kb(return_callback), parse_mode="HTML"
    )

@router.message(ForceSG.add_title)
async def force_get_title(message: Message, state: FSMContext):
    if not await is_admin(message.from_user.id):
        return
    title = (message.text or "").strip()
    if not title:
        await message.answer("اكتب عنواناً صحيحاً.")
        return
    data = await state.get_data()
    return_callback = "account_force" if data.get("force_scope") == "account" else "force"
    conn = await db()
    await conn.execute(
        "INSERT INTO force_channels(owner_id, channel, title, scope) VALUES(?, ?, ?, ?)",
        (data.get("force_owner", OWNER_ID), data.get("channel"), title, data.get("force_scope", "account")))
    await conn.commit()
    await conn.close()
    await state.clear()
    await message.answer(
        f"تمت الإضافة.\n\nالمعرف: <code>{data.get('channel')}</code>\nالعنوان: {title}",
        reply_markup=back_kb(return_callback), parse_mode="HTML"
    )

@router.callback_query(F.data == "force_list")
async def force_list(call: CallbackQuery):
    if call.from_user.id != OWNER_ID:
        return
    conn = await db()
    rows = await conn.execute_fetchall(
        "SELECT id, channel, title FROM force_channels WHERE owner_id=? AND scope='bot'", (OWNER_ID,))
    await conn.close()
    body = "\n\n".join([
        f"<b>#{r['id']}</b>\nالمعرف: <code>{r['channel']}</code>\nالعنوان: {r['title']}"
        for r in rows
    ]) or "لا توجد قنوات."
    await call.message.edit_text(
        "<b>قنوات الاشتراك الإجباري</b>\n\n" + body,
        reply_markup=force_kb(), parse_mode="HTML"
    )
    await call.answer()

@router.callback_query(F.data == "force_edit_list")
async def force_edit_list(call: CallbackQuery):
    if call.from_user.id != OWNER_ID:
        return
    conn = await db()
    rows = await conn.execute_fetchall(
        "SELECT id, title FROM force_channels WHERE owner_id=? AND scope='bot'", (OWNER_ID,))
    await conn.close()
    if not rows:
        await call.message.edit_text("لا توجد قنوات.", reply_markup=force_kb(), parse_mode="HTML")
        return
    kb = [[InlineKeyboardButton(text=f"#{r['id']} - {r['title']}", callback_data=f"fedit_{r['id']}", style="primary", icon_custom_emoji_id="5888620056551625531")] for r in rows]
    kb.append([InlineKeyboardButton(text="رجوع", callback_data="force", style="danger", icon_custom_emoji_id="5445365692004071819")])
    await call.message.edit_text(
        "<b>اختر القناة:</b>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=kb), parse_mode="HTML"
    )
    await call.answer()

@router.callback_query(
    F.data.startswith("fedit_") & ~F.data.startswith("fedit_channel_") & ~F.data.startswith("fedit_title_")
)
async def force_edit_menu(call: CallbackQuery):
    if call.from_user.id != OWNER_ID:
        return
    fid = int(call.data.split("_")[-1])
    conn = await db()
    row = await fetchone(conn,
        "SELECT channel, title FROM force_channels WHERE id=? AND owner_id=? AND scope='bot'", (fid, OWNER_ID))
    await conn.close()
    if not row:
        await call.answer("غير موجودة.", show_alert=True)
        return
    await call.message.edit_text(
        f"<b>تعديل القناة #{fid}</b>\n\nالمعرف: <code>{row['channel']}</code>\nالعنوان: {row['title']}",
        reply_markup=force_edit_kb(fid), parse_mode="HTML"
    )
    await call.answer()

@router.callback_query(F.data.startswith("fedit_channel_"))
async def force_edit_channel(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != OWNER_ID:
        return
    fid = int(call.data.split("_")[-1])
    await state.update_data(edit_fid=fid)
    await state.set_state(ForceSG.edit_channel)
    await call.message.edit_text(
        "<b>تعديل المعرف</b>\n\nأرسل المعرف الجديد.",
        reply_markup=cancel_kb(), parse_mode="HTML"
    )
    await call.answer()

@router.message(ForceSG.edit_channel)
async def force_edit_channel_save(message: Message, state: FSMContext):
    if not await is_admin(message.from_user.id):
        return
    ch = (message.text or "").strip()
    if not ch:
        await message.answer("اكتب معرف صحيح.")
        return
    data = await state.get_data()
    conn = await db()
    await conn.execute("UPDATE force_channels SET channel=? WHERE id=? AND owner_id=? AND scope='bot'",
                       (ch, data.get("edit_fid"), OWNER_ID))
    await conn.commit()
    await conn.close()
    await state.clear()
    await message.answer(f"تم التعديل: <code>{ch}</code>", reply_markup=back_kb("force"), parse_mode="HTML")

@router.callback_query(F.data.startswith("fedit_title_"))
async def force_edit_title(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != OWNER_ID:
        return
    fid = int(call.data.split("_")[-1])
    await state.update_data(edit_fid=fid)
    await state.set_state(ForceSG.edit_title)
    await call.message.edit_text(
        "<b>تعديل العنوان</b>\n\nأرسل العنوان الجديد.",
        reply_markup=cancel_kb(), parse_mode="HTML"
    )
    await call.answer()

@router.message(ForceSG.edit_title)
async def force_edit_title_save(message: Message, state: FSMContext):
    if not await is_admin(message.from_user.id):
        return
    title = (message.text or "").strip()
    if not title:
        await message.answer("اكتب عنواناً صحيحاً.")
        return
    data = await state.get_data()
    conn = await db()
    await conn.execute("UPDATE force_channels SET title=? WHERE id=? AND owner_id=? AND scope='bot'",
                       (title, data.get("edit_fid"), OWNER_ID))
    await conn.commit()
    await conn.close()
    await state.clear()
    await message.answer(f"تم التعديل: <code>{title}</code>", reply_markup=back_kb("force"), parse_mode="HTML")

@router.callback_query(F.data == "force_del_list")
async def force_del_list(call: CallbackQuery):
    if call.from_user.id != OWNER_ID:
        return
    conn = await db()
    rows = await conn.execute_fetchall(
        "SELECT id, title FROM force_channels WHERE owner_id=? AND scope='bot'", (OWNER_ID,))
    await conn.close()
    if not rows:
        await call.message.edit_text("لا توجد قنوات.", reply_markup=force_kb(), parse_mode="HTML")
        return
    kb = [[InlineKeyboardButton(text=f"#{r['id']} - {r['title']}", callback_data=f"fdel_{r['id']}", style="danger", icon_custom_emoji_id="6039522349517115015")] for r in rows]
    kb.append([InlineKeyboardButton(text="رجوع", callback_data="force", style="danger", icon_custom_emoji_id="5445365692004071819")])
    await call.message.edit_text(
        "<b>اختر القناة للحذف:</b>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=kb), parse_mode="HTML"
    )
    await call.answer()

@router.callback_query(F.data.startswith("fdel_"))
async def force_del_confirm(call: CallbackQuery):
    if call.from_user.id != OWNER_ID:
        return
    fid = int(call.data.split("_")[-1])
    conn = await db()
    row = await fetchone(conn,
        "SELECT title FROM force_channels WHERE id=? AND owner_id=? AND scope='bot'", (fid, OWNER_ID))
    await conn.close()
    if not row:
        await call.answer("غير موجودة.", show_alert=True)
        return
    await call.message.edit_text(
        f"<b>تأكيد الحذف</b>\n\n{row['title']}",
        reply_markup=confirm_kb("fdel", str(fid)), parse_mode="HTML"
    )
    await call.answer()


@router.callback_query(F.data.startswith("confirm_"))
async def confirm_action(call: CallbackQuery):
    if not await is_admin(call.from_user.id):
        return
    parts = call.data.split("_")
    action = parts[1]
    item_id = int(parts[2])
    if action == "afdel" and not await is_account_linked(call.from_user.id):
        await call.answer("هذه العملية للحساب المرتبط فقط.", show_alert=True)
        return
    if action == "fdel" and call.from_user.id != OWNER_ID:
        await call.answer("هذه العملية للمالك فقط.", show_alert=True)
        return
    conn = await db()
    if action == "rdel":
        owner = await settings_owner(call.from_user.id)
        await conn.execute("DELETE FROM replies WHERE id=? AND owner_id=?", (item_id, owner))
        await conn.execute("DELETE FROM reply_buttons WHERE reply_id=?", (item_id,))
    elif action == "wdel":
        await conn.execute("DELETE FROM banned_words WHERE id=? AND owner_id=?", (item_id, await settings_owner(call.from_user.id)))
    elif action == "fdel":
        await conn.execute("DELETE FROM force_channels WHERE id=? AND owner_id=? AND scope='bot'", (item_id, OWNER_ID))
    elif action == "afdel":
        await conn.execute("DELETE FROM force_channels WHERE id=? AND owner_id=? AND scope='account'", (item_id, call.from_user.id))
    elif action == "adel":
        await conn.execute("DELETE FROM admins WHERE user_id=?", (item_id,))
    await conn.commit()
    await conn.close()
    await call.answer("تم الحذف.")
    await show_main(call)


@router.callback_query(F.data == "broadcast")
async def broadcast_menu(call: CallbackQuery, state: FSMContext):
    if not await is_admin(call.from_user.id):
        return
    await state.clear()
    conn = await db()
    rows = await conn.execute_fetchall(
        "SELECT COUNT(*) c FROM customers WHERE connection_id IN "
        "(SELECT connection_id FROM business WHERE user_id=?)", (await settings_owner(call.from_user.id),))
    await conn.close()
    await call.message.edit_text(
        f"<b>الإذاعة للعملاء</b>\n\nعدد العملاء: <b>{rows[0]['c']}</b>",
        reply_markup=broadcast_kb(bool(await get_account_setting(await settings_owner(call.from_user.id), "broadcast_enabled") if await get_account_setting(await settings_owner(call.from_user.id), "broadcast_enabled") is not None else 1)), parse_mode="HTML"
    )
    await call.answer()

@router.callback_query(F.data == "broadcast_send")
async def broadcast_send(call: CallbackQuery, state: FSMContext):
    if not await is_admin(call.from_user.id):
        return
    await state.set_state(BroadcastSG.add_text)
    await call.message.edit_text(
        "<b>إرسال رسالة جماعية</b>\n\nأرسل النص أو الصورة أو الفيديو.\n"
        "التنسيق الكامل (عريض/مائل/اقتباس/إيموجي مميز) مدعوم.",
        reply_markup=cancel_kb(), parse_mode="HTML"
    )
    await call.answer()

@router.message(BroadcastSG.add_text)
async def broadcast_do(message: Message, state: FSMContext):
    if not await is_admin(message.from_user.id):
        return
    text = message.html_text or message.caption or ""
    text = text.strip()
    if not text and not message.photo and not message.video and not message.voice and not message.audio:
        await message.answer("اكتب نصاً أو أرسل ميديا.")
        return
    conn = await db()
    rows = await conn.execute_fetchall(
        "SELECT connection_id, chat_id FROM customers WHERE connection_id IN "
        "(SELECT connection_id FROM business WHERE user_id=?)", (await settings_owner(message.from_user.id),))
    await conn.close()
    sent = 0
    for r in rows:
        try:
            if message.photo:
                await message.bot.send_photo(
                    chat_id=r["chat_id"], photo=message.photo[-1].file_id,
                    caption=text or None, business_connection_id=r["connection_id"],
                    parse_mode="HTML"
                )
            elif message.video:
                await message.bot.send_video(
                    chat_id=r["chat_id"], video=message.video.file_id,
                    caption=text or None, business_connection_id=r["connection_id"],
                    parse_mode="HTML"
                )
            elif message.voice:
                await message.bot.send_voice(
                    chat_id=r["chat_id"], voice=message.voice.file_id,
                    caption=text or None, business_connection_id=r["connection_id"],
                    parse_mode="HTML"
                )
            elif message.audio:
                await message.bot.send_audio(
                    chat_id=r["chat_id"], audio=message.audio.file_id,
                    caption=text or None, business_connection_id=r["connection_id"],
                    parse_mode="HTML"
                )
            else:
                await message.bot.send_message(
                    chat_id=r["chat_id"], text=text,
                    business_connection_id=r["connection_id"], parse_mode="HTML"
                )
            sent += 1
        except Exception:
            pass
    await state.clear()
    await message.answer(f"تم الإرسال إلى {sent} عميل.", reply_markup=back_kb("admin_broadcast_section"), parse_mode="HTML")

@router.callback_query(F.data == "admin_channel_broadcast")
async def admin_channel_broadcast(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != OWNER_ID:
        await call.answer("هذه الخاصية للمالك فقط.", show_alert=True)
        return
    conn = await db()
    row = await fetchone(conn, "SELECT COUNT(*) c FROM bot_channels")
    await conn.close()
    await state.set_state(ChannelBroadcastSG.add_text)
    await call.message.edit_text(
        f"<b>إذاعة القنوات المرفوع فيها البوت</b>\n\nعدد القنوات: <b>{row['c'] if row else 0}</b>\n\nأرسل النص أو الصورة أو الفيديو أو الصوت أو الملف.",
        reply_markup=cancel_kb(), parse_mode="HTML"
    )
    await call.answer()

@router.message(ChannelBroadcastSG.add_text)
async def admin_channel_broadcast_do(message: Message, state: FSMContext):
    if not message.from_user or message.from_user.id != OWNER_ID:
        return
    text = (message.html_text or message.caption or "").strip()
    if not text and not any((message.photo, message.video, message.voice, message.audio, message.document, message.animation)):
        await message.answer("اكتب نصاً أو أرسل ميديا.")
        return
    conn = await db()
    rows = await conn.execute_fetchall("SELECT chat_id FROM bot_channels ORDER BY added_at")
    await conn.close()
    sent = 0
    for row in rows:
        try:
            chat_id = row["chat_id"]
            if message.photo:
                await message.bot.send_photo(chat_id=chat_id, photo=message.photo[-1].file_id, caption=text or None, parse_mode="HTML")
            elif message.video:
                await message.bot.send_video(chat_id=chat_id, video=message.video.file_id, caption=text or None, parse_mode="HTML")
            elif message.voice:
                await message.bot.send_voice(chat_id=chat_id, voice=message.voice.file_id, caption=text or None, parse_mode="HTML")
            elif message.audio:
                await message.bot.send_audio(chat_id=chat_id, audio=message.audio.file_id, caption=text or None, parse_mode="HTML")
            elif message.document:
                await message.bot.send_document(chat_id=chat_id, document=message.document.file_id, caption=text or None, parse_mode="HTML")
            elif message.animation:
                await message.bot.send_animation(chat_id=chat_id, animation=message.animation.file_id, caption=text or None, parse_mode="HTML")
            else:
                await message.bot.send_message(chat_id=chat_id, text=text, parse_mode="HTML")
            sent += 1
        except Exception:
            logger.warning("Failed to send channel broadcast to %s", row["chat_id"], exc_info=True)
    await state.clear()
    await message.answer(f"تم إرسال الإذاعة إلى <b>{sent}</b> قناة.", reply_markup=back_kb("admin_broadcast_section"), parse_mode="HTML")

@router.callback_query(F.data == "admin_bot_broadcast")
async def admin_bot_broadcast(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != OWNER_ID:
        await call.answer("هذه الخاصية للمالك فقط.", show_alert=True)
        return
    await state.set_state(BotBroadcastSG.add_text)
    conn = await db()
    row = await fetchone(conn, "SELECT COUNT(*) c FROM bot_users WHERE user_id!=?", (OWNER_ID,))
    await conn.close()
    await call.message.edit_text(
        f"<b>إذاعة مستخدمي البوت</b>\n\nعدد المستخدمين: <b>{row['c'] if row else 0}</b>\n\n"
        "أرسل النص أو الصورة أو الفيديو أو الصوت أو البصمة لإرسالها لمستخدمي البوت فقط.",
        reply_markup=cancel_kb(), parse_mode="HTML"
    )
    await call.answer()

@router.message(BotBroadcastSG.add_text)
async def admin_bot_broadcast_do(message: Message, state: FSMContext):
    if message.from_user.id != OWNER_ID:
        return
    text = (message.html_text or message.caption or "").strip()
    if not text and not any((message.photo, message.video, message.voice, message.audio, message.document, message.animation)):
        await message.answer("اكتب نصاً أو أرسل ميديا.")
        return

    conn = await db()
    rows = await conn.execute_fetchall(
        "SELECT user_id FROM bot_users WHERE user_id!=? ORDER BY user_number", (OWNER_ID,)
    )
    await conn.close()
    sent = 0
    for row in rows:
        try:
            if message.photo:
                await message.bot.send_photo(chat_id=row["user_id"], photo=message.photo[-1].file_id, caption=text or None, parse_mode="HTML")
            elif message.video:
                await message.bot.send_video(chat_id=row["user_id"], video=message.video.file_id, caption=text or None, parse_mode="HTML")
            elif message.voice:
                await message.bot.send_voice(chat_id=row["user_id"], voice=message.voice.file_id, caption=text or None, parse_mode="HTML")
            elif message.audio:
                await message.bot.send_audio(chat_id=row["user_id"], audio=message.audio.file_id, caption=text or None, parse_mode="HTML")
            elif message.document:
                await message.bot.send_document(chat_id=row["user_id"], document=message.document.file_id, caption=text or None, parse_mode="HTML")
            elif message.animation:
                await message.bot.send_animation(chat_id=row["user_id"], animation=message.animation.file_id, caption=text or None, parse_mode="HTML")
            else:
                await message.bot.send_message(chat_id=row["user_id"], text=text, parse_mode="HTML")
            sent += 1
        except Exception:
            logger.warning("Failed to send bot broadcast to %s", row["user_id"], exc_info=True)
    await state.clear()
    await message.answer(
        f"تم إرسال إذاعة البوت إلى <b>{sent}</b> مستخدم.",
        reply_markup=back_kb("admin_broadcast_section"), parse_mode="HTML"
    )

# الترخيص بواسطه: @TopVeGa
# العلامة التجارية: VEGA & SOUND 
# حقوق الطبع والنشر: © 2015 - 2025
@router.callback_query(F.data == "welcome")
async def welcome_menu(call: CallbackQuery, state: FSMContext):
    if not await is_admin(call.from_user.id): return
    await state.clear()
    owner = await settings_owner(call.from_user.id); await ensure_account_settings(owner)
    conn = await db(); row = await fetchone(conn, "SELECT welcome, welcome_enabled, welcome_mode, welcome_sticker_file_id, welcome_image_file_id FROM settings WHERE owner_id=?", (owner,)); await conn.close()
    cur = row["welcome"] or "لا يوجد"
    sticker_status = "مضاف" if row["welcome_sticker_file_id"] else "غير مضاف"
    image_status = "مضافة" if row["welcome_image_file_id"] else "غير مضافة"
    await call.message.edit_text(
        section_message("رسالة الترحيب", "👋", f"الحالة: {'مفعّلة' if row['welcome_enabled'] else 'معطّلة'}", f"الوضع: {'عند عدم الاتصال فقط' if row['welcome_mode']=='offline' else 'دائماً'}", f"النص الحالي: {cur}", f"الملصق المصاحب: {sticker_status}", f"الصورة المصاحبة: {image_status}", "يمكنك إضافة نص وصورة وملصق، وسيتم إرسال الصورة مع النص والملصق كرسائل منفصلة."),
        reply_markup=welcome_kb(bool(row['welcome_enabled']), row['welcome_mode']),
        parse_mode="HTML"
    )
    await call.answer()

@router.callback_query(F.data == "welcome_toggle")
async def welcome_toggle(call: CallbackQuery):
    owner = await settings_owner(call.from_user.id); cur = await get_account_setting(owner, "welcome_enabled") or 0
    new_value = 0 if cur else 1
    await set_account_setting(owner, "welcome_enabled", new_value)
    mode = await get_account_setting(owner, "welcome_mode") or "always"
    await call.message.edit_reply_markup(reply_markup=welcome_kb(bool(new_value), mode))
    await call.answer("تم تعطيل رسالة الترحيب" if not new_value else "تم تفعيل رسالة الترحيب")

@router.callback_query(F.data == "welcome_mode")
async def welcome_mode(call: CallbackQuery):
    owner = await settings_owner(call.from_user.id); cur = await get_account_setting(owner, "welcome_mode") or "always"
    new_mode = "always" if cur == "offline" else "offline"
    await set_account_setting(owner, "welcome_mode", new_mode)
    enabled = bool(await get_account_setting(owner, "welcome_enabled") or 0)
    await call.message.edit_reply_markup(reply_markup=welcome_kb(enabled, new_mode))
    await call.answer("<tg-emoji emoji-id='6206479140040743133'>✅</tg-emoji> تم تحديث وضع رسالة الترحيب")

@router.callback_query(F.data == "welcome_set")
async def welcome_set(call: CallbackQuery, state: FSMContext):
    if not await is_admin(call.from_user.id):
        return
    await state.set_state(WelcomeSG.set_text)
    await call.message.edit_text(
        "<b>تعديل رسالة الترحيب</b>\n\nأرسل النص الجديد.\n"
        "يمكنك إرسال نص منسق باستخدام تيليجرام، وسيتم إرسال الملصق بشكل منفصل إذا تمت إضافته.",
        reply_markup=cancel_kb(), parse_mode="HTML"
    )
    await call.answer()

@router.message(WelcomeSG.set_text)
async def welcome_save(message: Message, state: FSMContext):
    if not await is_admin(message.from_user.id):
        return
    text = message.html_text or message.text or ""
    text = text.strip()
    if not text:
        await message.answer("<tg-emoji emoji-id='6206110936789423908'>⚠️</tg-emoji> من فضلك اكتب نصاً صحيحاً.")
        return
    await set_account_setting(await settings_owner(message.from_user.id), "welcome", text)
    await state.set_state(WelcomeSG.ask_image)
    await message.answer(
        "هل تريد إضافة صورة ترحيب؟",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="نعم", callback_data="welcome_image_yes", style="success", icon_custom_emoji_id="6206479140040743133"), InlineKeyboardButton(text="لا", callback_data="welcome_image_no", style="danger", icon_custom_emoji_id="6206110936789423908")]
        ]), parse_mode="HTML"
    )

@router.callback_query(F.data == "welcome_image_yes")
async def welcome_image_yes(call: CallbackQuery, state: FSMContext):
    if not await is_admin(call.from_user.id):
        return
    await state.set_state(WelcomeSG.set_image)
    await call.message.edit_text("أرسل صورة الترحيب الآن.", reply_markup=cancel_kb(), parse_mode="HTML")
    await call.answer()

@router.callback_query(F.data == "welcome_image_no")
async def welcome_image_no(call: CallbackQuery, state: FSMContext):
    if not await is_admin(call.from_user.id):
        return
    await state.set_state(WelcomeSG.ask_mode)
    await call.message.edit_text("اختر حالة إرسال الترحيب:", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="دائماً", callback_data="welcome_mode_always", style="primary"), InlineKeyboardButton(text="عند عدم الاتصال فقط", callback_data="welcome_mode_offline", style="primary")]]), parse_mode="HTML")
    await call.answer()

@router.callback_query(F.data.startswith("welcome_mode_"))
async def welcome_mode_select(call: CallbackQuery, state: FSMContext):
    if not await is_admin(call.from_user.id): return
    mode = call.data.removeprefix("welcome_mode_")
    await set_account_setting(await settings_owner(call.from_user.id), "welcome_mode", mode)
    await state.set_state(WelcomeSG.set_sticker)
    await call.message.edit_text("هل تريد إضافة ملصق مصاحب للترحيب؟ أرسل الملصق الآن أو اضغط إلغاء للمتابعة بدون ملصق.", reply_markup=cancel_kb(), parse_mode="HTML")
    await call.answer()

@router.callback_query(F.data == "welcome_settings")
async def welcome_settings(call: CallbackQuery):
    if not await is_admin(call.from_user.id): return
    await call.message.edit_text("<b>إعدادات رسالة الترحيب</b>\n\n<blockquote>من هنا تقدر تغيّر النص أو تحذف الصورة والملصق أو تشاهد معاينة الترحيب كما سيصل للعميل.</blockquote>", reply_markup=welcome_settings_kb(), parse_mode="HTML")
    await call.answer()

@router.callback_query(F.data == "welcome_preview")
async def welcome_preview(call: CallbackQuery):
    if not await is_admin(call.from_user.id): return
    owner=await settings_owner(call.from_user.id)
    conn=await db(); row=await fetchone(conn, "SELECT welcome, welcome_image_file_id, welcome_sticker_file_id FROM settings WHERE owner_id=?", (owner,)); await conn.close()
    text=row["welcome"] or "لا يوجد نص ترحيب محفوظ"
    if row["welcome_image_file_id"]:
        await call.message.answer_photo(row["welcome_image_file_id"], caption=text, parse_mode="HTML")
    else:
        await call.message.answer(text, parse_mode="HTML")
    if row["welcome_sticker_file_id"]:
        await call.message.answer_sticker(row["welcome_sticker_file_id"])
    await call.answer("تم إرسال المعاينة")

@router.callback_query(F.data == "welcome_sticker")
async def welcome_sticker(call: CallbackQuery, state: FSMContext):
    if not await is_admin(call.from_user.id):
        return
    await state.set_state(WelcomeSG.set_sticker)
    await call.message.edit_text(
        "<b>إضافة ملصق للترحيب</b>\n\nأرسل الملصق العادي الآن.\n"
        "سيتم إرساله للعميل كرسالة مستقلة بعد نص الترحيب.",
        reply_markup=cancel_kb(), parse_mode="HTML"
    )
    await call.answer()

@router.message(WelcomeSG.set_sticker)
async def welcome_sticker_save(message: Message, state: FSMContext):
    if not await is_admin(message.from_user.id):
        return
    if not message.sticker:
        await message.answer("أرسل ملصقاً عادياً من فضلك.")
        return
    owner = await settings_owner(message.from_user.id)
    await set_account_setting(owner, "welcome_sticker_file_id", message.sticker.file_id)
    await state.clear()
    await message.answer("<tg-emoji emoji-id='6206479140040743133'>✅</tg-emoji> تم حفظ ملصق الترحيب بنجاح.", reply_markup=back_kb("welcome"), parse_mode="HTML")

# الترخيص بواسطه: @TopVeGa
# العلامة التجارية: VEGA & SOUND 
# حقوق الطبع والنشر: © 2015 - 2025
@router.callback_query(F.data == "tracking")
async def tracking_menu(call: CallbackQuery, state: FSMContext):
    if not await is_admin(call.from_user.id): return
    await state.clear(); owner=await settings_owner(call.from_user.id)
    deleted=bool(await get_account_setting(owner,"track_deleted_enabled") if await get_account_setting(owner,"track_deleted_enabled") is not None else 1)
    edited=bool(await get_account_setting(owner,"track_edited_enabled") if await get_account_setting(owner,"track_edited_enabled") is not None else 1)
    await call.message.edit_text(section_message("رصد الحذف والتعديل", "📝", "يراقب البوت رسائل العملاء التي تم تعديلها أو حذفها من شات الـ Business، ويحفظها في سجل خاص بحسابك.", "تقدر تفعّل أو تعطّل كل نوع وتعرض السجل من الأسفل."), reply_markup=tracking_kb(deleted, edited), parse_mode="HTML"); await call.answer()

async def render_tracking(call):
    owner=await settings_owner(call.from_user.id)
    d=bool(await get_account_setting(owner,"track_deleted_enabled") or 0); e=bool(await get_account_setting(owner,"track_edited_enabled") or 0)
    await call.message.edit_reply_markup(reply_markup=tracking_kb(d,e))

@router.callback_query(F.data == "tracking_toggle_deleted")
async def tracking_toggle_deleted(call: CallbackQuery):
    owner=await settings_owner(call.from_user.id); cur=await get_account_setting(owner,"track_deleted_enabled") or 0
    await set_account_setting(owner,"track_deleted_enabled",0 if cur else 1); await render_tracking(call); await call.answer("<tg-emoji emoji-id='6206479140040743133'>✅</tg-emoji> تم تحديث إعداد رصد الحذف")

@router.callback_query(F.data == "tracking_toggle_edited")
async def tracking_toggle_edited(call: CallbackQuery):
    owner=await settings_owner(call.from_user.id); cur=await get_account_setting(owner,"track_edited_enabled") or 0
    await set_account_setting(owner,"track_edited_enabled",0 if cur else 1); await render_tracking(call); await call.answer("<tg-emoji emoji-id='6206479140040743133'>✅</tg-emoji> تم تحديث إعداد رصد التعديل")

async def show_tracking_logs(call, event_type):
    owner=await settings_owner(call.from_user.id); conn=await db()
    rows=await conn.execute_fetchall("SELECT * FROM tracking_logs WHERE owner_id=? AND event_type=? ORDER BY id DESC LIMIT 20",(owner,event_type)); await conn.close()
    title="المحذوفة" if event_type=="deleted" else "المعدلة"
    if not rows: text=f"<b>سجل الرسائل {title}</b>\n\nلا توجد سجلات." 
    else:
        lines=[f"<b>آخر الرسائل {title}</b>"]
        for r in rows:
            body=r["old_text"] if event_type=="deleted" else f"قبل: {r['old_text']}\nبعد: {r['new_text']}"
            lines.append(f"\n<b>#{r['id']}</b>\n{tracking_identity('', '', r['chat_id'])}\n{safe_html(body[:500])}")
        text="\n".join(lines)
    await call.message.edit_text(text, reply_markup=tracking_kb(bool(await get_account_setting(owner,"track_deleted_enabled") or 0), bool(await get_account_setting(owner,"track_edited_enabled") or 0)), parse_mode="HTML"); await call.answer()

@router.callback_query(F.data == "tracking_deleted")
async def tracking_deleted(call: CallbackQuery): await show_tracking_logs(call,"deleted")
@router.callback_query(F.data == "tracking_edited")
async def tracking_edited(call: CallbackQuery): await show_tracking_logs(call,"edited")
@router.callback_query(F.data == "tracking_clear")
async def tracking_clear(call: CallbackQuery):
    owner=await settings_owner(call.from_user.id)
    conn=await db(); await conn.execute("DELETE FROM tracking_logs WHERE owner_id=?",(owner,)); await conn.commit(); await conn.close()
    deleted=bool(await get_account_setting(owner,"track_deleted_enabled") or 0); edited=bool(await get_account_setting(owner,"track_edited_enabled") or 0)
    await call.message.edit_text("<b>رصد الحذف والتعديل</b>\n\n<blockquote>تم مسح سجل هذا الحساب فقط.</blockquote>", reply_markup=tracking_kb(deleted, edited), parse_mode="HTML")
    await call.answer("<tg-emoji emoji-id='6206479140040743133'>✅</tg-emoji> تم مسح السجل بنجاح")

# الترخيص بواسطه: @TopVeGa
# العلامة التجارية: VEGA & SOUND 
# حقوق الطبع والنشر: © 2015 - 2025
@router.callback_query(F.data == "admin_panel")
async def admin_panel(call: CallbackQuery, state: FSMContext):
    if not await is_admin(call.from_user.id):
        await call.answer("هذه اللوحة للأدمنية فقط.", show_alert=True)
        return
    await state.clear()
    await edit_or_replace(call, "<b>لوحة الأدمن</b>\n\nإعدادات البوت وإدارته فقط:", admin_panel_kb())
    await call.answer()

def admin_subsection_kb(buttons):
    rows = []
    for i in range(0, len(buttons), 2):
        rows.append([
            InlineKeyboardButton(text=t, callback_data=c, style=s, icon_custom_emoji_id=e)
            for t, c, s, e in buttons[i:i + 2]
        ])
    rows.append([InlineKeyboardButton(text="رجوع للوحة الأدمن", callback_data="admin_panel", style="danger", icon_custom_emoji_id="5445365692004071819")])
    return InlineKeyboardMarkup(inline_keyboard=rows)

@router.callback_query(F.data == "admin_force_section")
async def admin_force_section(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != OWNER_ID:
        await call.answer("هذا القسم للمالك فقط.", show_alert=True)
        return
    await state.clear()
    conn = await db()
    row = await fetchone(conn, "SELECT COUNT(*) c FROM force_channels WHERE owner_id=? AND scope='bot'", (OWNER_ID,))
    await conn.close()
    force_enabled = bool(await get_setting("bot_force_enabled") or 0)
    await call.message.edit_text(
        f"<b>قسم الاشتراك الإجباري</b>\n\nعدد القنوات: <b>{row['c'] if row else 0}</b>",
        reply_markup=admin_subsection_kb([
            (f"{'تعطيل' if force_enabled else 'تفعيل'} الاشتراك الإجباري", "admin_force_toggle", "danger" if force_enabled else "success", "6206110936789423908" if force_enabled else "6206479140040743133"),
            ("إضافة قناة", "force_add", "primary", "5778455936410588193"),
            ("عرض القنوات", "force_list", "primary", "5766902139376898645"),
            ("تعديل قناة", "force_edit_list", "primary", "5888620056551625531"),
            ("حذف قناة", "force_del_list", "danger", "6030864215139422409"),
        ]), parse_mode="HTML"
    )
    await call.answer()

@router.callback_query(F.data == "admin_users_section")
async def admin_users_section(call: CallbackQuery):
    if call.from_user.id != OWNER_ID:
        await call.answer("هذا القسم للمالك فقط.", show_alert=True)
        return
    await call.message.edit_text(
        "<b>قسم المستخدمين والحظر</b>\n\nاختر العملية المطلوبة:",
        reply_markup=admin_subsection_kb([
            ("حظر مستخدم", "user_ban_list", "danger", "6039522349517115015"),
            ("فك حظر مستخدم", "user_unban_list", "success", "6206479140040743133"),
            ("تغيير اسم حساب فعليًا", "user_name_edit", "primary", "6039614175917903752"),
            ("الحسابات المرتبطة بالبوت", "admin_linked_accounts", "primary", "5850591539939516868"),
        ]), parse_mode="HTML"
    )
    await call.answer()

@router.callback_query(F.data == "admin_backup_section")
async def admin_backup_section(call: CallbackQuery):
    if call.from_user.id != OWNER_ID:
        await call.answer("هذا القسم للمالك فقط.", show_alert=True)
        return
    await call.message.edit_text(
        "<b>قسم النسخ الاحتياطية</b>\n\nاختر إنشاء نسخة أو استعادة نسخة محفوظة.",
        reply_markup=admin_subsection_kb([
            ("إنشاء نسخة احتياطية", "admin_backup", "primary", "6032653721853234759"),
            ("استعادة نسخة احتياطية", "admin_restore", "success", "6206479140040743133"),
        ]), parse_mode="HTML"
    )
    await call.answer()

@router.callback_query(F.data == "admin_broadcast_section")
async def admin_broadcast_section(call: CallbackQuery):
    if call.from_user.id != OWNER_ID:
        await call.answer("هذا القسم للمالك فقط.", show_alert=True)
        return
    await call.message.edit_text(
        "<b>قسم الإذاعة</b>\n\nاختر نوع الإذاعة:",
        reply_markup=admin_subsection_kb([
            ("إذاعة مستخدمي البوت", "admin_bot_broadcast", "primary", "6039422865189638057"),
            ("إذاعة القنوات", "admin_channel_broadcast", "primary", "6032653721853234759"),
        ]), parse_mode="HTML"
    )
    await call.answer()

@router.callback_query(F.data == "account_messages")
async def account_messages_menu(call: CallbackQuery):
    if not await is_account_linked(call.from_user.id): return
    await call.message.edit_text("<blockquote><b>تخصيص أشكال الرسائل</b>\n\nمن هنا يمكنك تعديل رسائل حسابك فقط. استخدم الاقتباس حول العنوان واترك سطرًا فارغًا بين الفقرات إذا أردت.</blockquote>", reply_markup=InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="تعديل رسالة اشتراك الحساب", callback_data="accountmsg_account_force_sub", style="primary", icon_custom_emoji_id="5260268501515377807")],
        [InlineKeyboardButton(text="تعديل رسالة الترحيب", callback_data="accountmsg_welcome", style="primary", icon_custom_emoji_id="5985478698722136468")],
        [InlineKeyboardButton(text="رجوع", callback_data="home", style="danger", icon_custom_emoji_id="5445365692004071819")]
    ]), parse_mode="HTML")
    await call.answer()

@router.callback_query(F.data.startswith("accountmsg_"))
async def account_message_start(call: CallbackQuery, state: FSMContext):
    if not await is_account_linked(call.from_user.id): return
    key=call.data.removeprefix("accountmsg_")
    await state.update_data(account_message_key=key)
    await state.set_state(AdminSG.edit_bot_message)
    owner=await settings_owner(call.from_user.id)
    current=(await get_account_setting(owner, "welcome") or await get_bot_message("welcome")) if key == "welcome" else await get_account_message(owner, key)
    await call.message.edit_text(f"<blockquote><b>تعديل رسالة الحساب</b>\n\nالرسالة الحالية:</blockquote>\n{current}\n\nأرسل النص الجديد، ويمكنك استخدام <code>&lt;blockquote&gt;</code> حول العنوان فقط وترك سطر فارغ بين الفقرات.", reply_markup=cancel_kb(), parse_mode="HTML")
    await call.answer()

@router.callback_query(F.data == "admin_settings_section")
async def admin_settings_section(call: CallbackQuery):
    if call.from_user.id != OWNER_ID:
        await call.answer("هذا القسم للمالك فقط.", show_alert=True)
        return
    await call.message.edit_text(
        "<b>قسم إعدادات البوت</b>\n\nاختر الإعداد المطلوب:",
        reply_markup=admin_subsection_kb([
            ("الإحصائيات", "admin_stats", "primary", "5778145208411624388"),
            ("حالة البوت", "admin_status", "primary", "6039348811363520645"),
            ("فيديو لوحة التحكم", "admin_dashboard_video", "primary", "5769248574499983619"),
            ("صورة ترحيب البوت", "admin_bot_welcome_image", "primary", "6037397706505195857"),
            ("تعديل رسائل البوت", "admin_messages_section", "primary", "5985478698722136468"),
        ]), parse_mode="HTML"
    )
    await call.answer()

@router.callback_query(F.data == "admin_force_toggle")
async def admin_force_toggle(call: CallbackQuery):
    if call.from_user.id != OWNER_ID: return
    current = int(await get_setting("bot_force_enabled") or 0)
    await set_setting("bot_force_enabled", 0 if current else 1)
    await call.answer("تم تفعيل الاشتراك الإجباري" if not current else "تم تعطيل الاشتراك الإجباري")
    await call.message.edit_text("<b>تم تحديث حالة الاشتراك الإجباري.</b>", reply_markup=back_kb("admin_panel"), parse_mode="HTML")

def subscription_admin_kb(mode):
    toggle_text = "تفعيل الوضع المدفوع" if mode == "free" else "تفعيل الوضع المجاني"
    toggle_cb = "access_paid" if mode == "free" else "access_free"
    toggle_style = "danger" if mode == "free" else "success"
    toggle_icon = "6206110936789423908" if mode == "free" else "6206479140040743133"
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=toggle_text, callback_data=toggle_cb, style=toggle_style, icon_custom_emoji_id=toggle_icon)],
        [InlineKeyboardButton(text="إضافة اشتراك مدفوع", callback_data="sub_paid_add", style="primary", icon_custom_emoji_id="5260268501515377807"), InlineKeyboardButton(text="حذف اشتراك مدفوع", callback_data="sub_paid_delete", style="danger", icon_custom_emoji_id="6039522349517115015")],
        [InlineKeyboardButton(text="عرض الحسابات المدفوعة", callback_data="sub_paid_list", style="primary", icon_custom_emoji_id="6037397706505195857"), InlineKeyboardButton(text="إضافة فترة تجريبية", callback_data="sub_trial", style="success", icon_custom_emoji_id="6039450962865688331")],
        [InlineKeyboardButton(text="رجوع للوحة الأدمن", callback_data="admin_panel", style="danger", icon_custom_emoji_id="5445365692004071819")]
    ])

@router.callback_query(F.data == "admin_subscription_section")
async def admin_subscription_section(call: CallbackQuery):
    if call.from_user.id != OWNER_ID: return
    mode=await get_setting("bot_access_mode") or "free"
    mode_text = "مدفوع" if mode == "paid" else "مجاني"
    await call.message.edit_text(f"<blockquote><b>قسم الاشتراكات</b>\n\nوضع البوت الحالي: <b>{mode_text}</b>\nاختار العملية المطلوبة من الأزرار التالية.</blockquote>", reply_markup=subscription_admin_kb(mode), parse_mode="HTML")
    await call.answer()

async def set_access_mode(call, mode):
    if call.from_user.id != OWNER_ID: return
    await set_setting("bot_access_mode", mode)
    await admin_subscription_section(call)

@router.callback_query(F.data == "access_paid")
async def access_paid(call: CallbackQuery): await set_access_mode(call, "paid")
@router.callback_query(F.data == "access_free")
async def access_free(call: CallbackQuery): await set_access_mode(call, "free")

@router.callback_query(F.data.in_({"sub_paid_add", "sub_paid_delete", "sub_trial"}))
async def subscription_start(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != OWNER_ID: return
    action=call.data.removeprefix("sub_")
    await state.update_data(subscription_action=action)
    await state.set_state(SubscriptionSG.user_id)
    prompt = "أرسل ID المستخدم لإضافة الاشتراك المدفوع." if action == "paid_add" else "أرسل ID المستخدم لحذف الاشتراك المدفوع." if action == "paid_delete" else "أرسل ID المستخدم لإضافة فترة تجريبية."
    await call.message.edit_text(f"<blockquote><b>{prompt}</b></blockquote>", reply_markup=cancel_kb(), parse_mode="HTML")
    await call.answer()

@router.callback_query(F.data == "sub_paid_list")
async def subscription_paid_list(call: CallbackQuery):
    if call.from_user.id != OWNER_ID: return
    conn=await db(); rows=await conn.execute_fetchall("SELECT user_id, expires_at FROM bot_subscriptions WHERE trial=0 ORDER BY expires_at DESC", ()); await conn.close()
    if not rows: body="لا توجد حسابات مدفوعة حالياً."
    else:
        lines=[]
        for row in rows:
            try: expiry=datetime.fromisoformat(row["expires_at"]).strftime("%Y-%m-%d %H:%M")
            except Exception: expiry=row["expires_at"]
            lines.append(f"<b>• <code>{row['user_id']}</code> — ينتهي: {expiry}</b>")
        body="\n".join(lines)
    await call.message.edit_text(f"<blockquote><b>الحسابات المدفوعة</b>\n\n{body}</blockquote>", reply_markup=back_kb("admin_subscription_section"), parse_mode="HTML")
    await call.answer()

@router.message(SubscriptionSG.user_id)
async def subscription_user_id(message: Message, state: FSMContext):
    if message.from_user.id != OWNER_ID: return
    try: uid=int((message.text or '').strip())
    except: await message.answer("أرسل ID رقمي صحيح."); return
    data=await state.get_data(); action=data.get("subscription_action")
    if action == "paid_delete":
        conn=await db(); await conn.execute("DELETE FROM bot_subscriptions WHERE user_id=? AND trial=0", (uid,)); await conn.commit(); await conn.close(); await state.clear()
        await message.answer(f"<blockquote><b>تم حذف الاشتراك المدفوع للمستخدم <code>{uid}</code>.</b></blockquote>", reply_markup=back_kb("admin_subscription_section"), parse_mode="HTML"); return
    if action == "trial":
        span, label = timedelta(hours=24), "24 ساعة"
        expires=datetime.now(timezone.utc)+span
        conn=await db(); await conn.execute("INSERT INTO bot_subscriptions(user_id,expires_at,trial,created_at) VALUES(?,?,1,?) ON CONFLICT(user_id) DO UPDATE SET expires_at=excluded.expires_at,trial=1", (uid,expires.isoformat(),datetime.now(timezone.utc).isoformat())); await conn.commit(); await conn.close(); await state.clear()
        try: await message.bot.send_message(chat_id=uid, text=subscription_notice(label, expires, True), parse_mode="HTML")
        except Exception: pass
        await message.answer(f"<blockquote><b>تم تفعيل الفترة التجريبية لمدة 24 ساعة للمستخدم <code>{uid}</code>.</b></blockquote>", reply_markup=back_kb("admin_subscription_section"), parse_mode="HTML"); return
    await state.update_data(subscription_user_id=uid); await state.set_state(SubscriptionSG.duration)
    await message.answer("<blockquote><b>أرسل المدة، مثال: <code>7</code> أيام أو <code>1h</code> ساعة أو <code>1w</code> أسبوع أو <code>1m</code> شهر.</b></blockquote>", reply_markup=cancel_kb(), parse_mode="HTML")

@router.message(SubscriptionSG.duration)
async def subscription_duration_save(message: Message, state: FSMContext):
    if message.from_user.id != OWNER_ID: return
    parsed=parse_subscription_duration(message.text)
    if not parsed:
        await message.answer("المدة غير صحيحة. استخدم رقم الأيام أو الصيغة 1h أو 1w أو 1m."); return
    span,label=parsed; data=await state.get_data(); uid=data.get("subscription_user_id"); trial=data.get("subscription_action") == "trial"
    expires=datetime.now(timezone.utc)+span
    conn=await db(); await conn.execute("INSERT INTO bot_subscriptions(user_id,expires_at,trial,created_at) VALUES(?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET expires_at=excluded.expires_at,trial=excluded.trial", (uid,expires.isoformat(),int(trial),datetime.now(timezone.utc).isoformat())); await conn.commit(); await conn.close(); await state.clear()
    notice=subscription_notice(label, expires, trial)
    try: await message.bot.send_message(chat_id=uid, text=notice, parse_mode="HTML")
    except Exception: pass
    await message.answer(f"<blockquote><b>تم تفعيل {'الفترة التجريبية' if trial else 'الاشتراك المدفوع'} للمستخدم <code>{uid}</code>.</b></blockquote>", reply_markup=back_kb("admin_subscription_section"), parse_mode="HTML")

@router.callback_query(F.data == "admin_messages_section")
async def admin_messages_section(call: CallbackQuery):
    if call.from_user.id != OWNER_ID:
        await call.answer("هذا القسم للمالك فقط.", show_alert=True)
        return
    await call.message.edit_text(
        "<b>قسم رسائل البوت</b>\n\nاختر الرسالة التي تريد تعديلها:",
        reply_markup=admin_subsection_kb([
            ("تعديل ترحيب البوت", "editmsg_welcome", "primary", "5985478698722136468"),
            ("تعديل رسالة الاشتراك", "editmsg_bot_force_sub", "primary", "5260268501515377807"),
            ("تعديل اشتراك الحساب", "editmsg_account_force_sub", "primary", "5260268501515377807"),
            ("تعديل رسالة الربط", "editmsg_link_help", "primary", "5769248574499983619"),
            ("حذف صورة الترحيب", "admin_bot_welcome_image_delete", "danger", "6039522349517115015"),
        ]), parse_mode="HTML"
    )
    await call.answer()

@router.callback_query(F.data == "admin_bot_welcome_image")
async def admin_bot_welcome_image(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != OWNER_ID:
        await call.answer("هذه الخاصية للمالك فقط.", show_alert=True)
        return
    await state.set_state(AdminSG.bot_welcome_image)
    await edit_or_replace(call, "<b>صورة ترحيب البوت</b>\n\nأرسل الصورة الآن، وستظهر في رسالة /start العامة للبوت.", cancel_kb())
    await call.answer()

@router.message(AdminSG.bot_welcome_image)
async def admin_bot_welcome_image_save(message: Message, state: FSMContext):
    if message.from_user.id != OWNER_ID:
        return
    if not message.photo:
        await message.answer("<tg-emoji emoji-id='6206110936789423908'>⚠️</tg-emoji> من فضلك أرسل صورة فقط.")
        return
    await set_setting("bot_welcome_image_file_id", message.photo[-1].file_id)
    await set_setting("bot_welcome_image_type", "photo")
    await state.clear()
    await message.answer("<tg-emoji emoji-id='6206479140040743133'>✅</tg-emoji> تم حفظ صورة ترحيب البوت العامة بنجاح.", reply_markup=back_kb("admin_settings_section"), parse_mode="HTML")

@router.callback_query(F.data == "admin_bot_welcome_image_delete")
async def admin_bot_welcome_image_delete(call: CallbackQuery):
    if call.from_user.id != OWNER_ID:
        await call.answer("هذه الخاصية للمالك فقط.", show_alert=True)
        return
    await set_setting("bot_welcome_image_file_id", "")
    await set_setting("bot_welcome_image_type", "")
    await call.message.edit_text("تم حذف صورة ترحيب البوت بنجاح.", reply_markup=back_kb("admin_messages_section"), parse_mode="HTML")
    await call.answer("<tg-emoji emoji-id='6206479140040743133'>✅</tg-emoji> تم حذف صورة ترحيب البوت بنجاح.", show_alert=True)

@router.callback_query(F.data.startswith("editmsg_"))
async def edit_bot_message_start(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != OWNER_ID: return
    key=call.data[len("editmsg_"):]
    await state.update_data(bot_message_key=key); await state.set_state(AdminSG.edit_bot_message)
    current=await get_bot_message(key)
    await call.message.edit_text(f"<b>تعديل رسالة البوت</b>\n\nالرسالة الحالية:\n{current}\n\nأرسل النص الجديد. استخدم {{name}} داخل رسالة الترحيب لاسم المستخدم.", reply_markup=cancel_kb(), parse_mode="HTML"); await call.answer()

@router.message(AdminSG.edit_bot_message)
async def edit_bot_message_save(message: Message, state: FSMContext):
    data=await state.get_data()
    if message.from_user.id != OWNER_ID and not data.get("account_message_key"): return
    text=(message.html_text or message.text or "").strip()
    if not text: await message.answer("<tg-emoji emoji-id='6206110936789423908'>⚠️</tg-emoji> من فضلك أرسل نصاً صحيحاً."); return
    if data.get("account_message_key"):
        owner=await settings_owner(message.from_user.id); key=data.get("account_message_key")
        if key == "welcome":
            await set_account_setting(owner, "welcome", text)
        else:
            await set_account_message(owner, key, text)
        await state.clear()
        await message.answer("<blockquote><b>تم حفظ رسالة حسابك فقط بنجاح.</b></blockquote>", reply_markup=back_kb("account_messages"), parse_mode="HTML")
        return
    await set_bot_message(data.get("bot_message_key"),text); await state.clear()
    await message.answer("<tg-emoji emoji-id='6206479140040743133'>✅</tg-emoji> تم حفظ رسالة البوت العامة بنجاح.", reply_markup=back_kb("admin_messages_section"), parse_mode="HTML")

class StationSG(StatesGroup):
    user_id = State()
    confirm = State()

class UserModerationSG(StatesGroup):
    user_id = State()

@router.callback_query(F.data == "turkey_station")
async def turkey_station(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != OWNER_ID: return
    await state.set_state(StationSG.user_id)
    await call.message.edit_text("<b>تركي ستيشن</b>\n\nأرسل ID صاحب الحساب المرتبط.\nسيتم تنظيف بيانات البوت والرسائل التي يملك صلاحية حذفها وتعطيل الاتصالات الخاصة به. Telegram لا يسمح للبوت بالخروج من كل القنوات أو مسح كل محادثات المستخدم بالكامل.", reply_markup=cancel_kb(), parse_mode="HTML")
    await call.answer()

@router.message(StationSG.user_id)
async def turkey_station_preview(message: Message, state: FSMContext):
    if message.from_user.id != OWNER_ID: return
    try: uid=int((message.text or "").strip())
    except Exception:
        await message.answer("أرسل ID رقمي صحيح."); return
    conn=await db(); row=await fetchone(conn, "SELECT COUNT(*) c FROM business WHERE user_id=? AND enabled=1", (uid,)); await conn.close()
    if not row or not row["c"]:
        await message.answer("لا يوجد حساب Business مرتبط بهذا الـ ID.", reply_markup=admin_panel_kb(), parse_mode="HTML"); await state.clear(); return
    await state.update_data(station_user_id=uid); await state.set_state(StationSG.confirm)
    await message.answer(f"سيتم تنظيف بيانات البوت للحساب <code>{uid}</code> وتعطيل اتصالاته. هل تؤكد؟", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="نعم، تنفيذ", callback_data=f"station_execute_{uid}", style="danger", icon_custom_emoji_id="6206479140040743133")],[InlineKeyboardButton(text="إلغاء", callback_data="admin_panel", style="primary", icon_custom_emoji_id="5447647474984449520")]]), parse_mode="HTML")

@router.callback_query(F.data.startswith("station_execute_"))
async def turkey_station_execute(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != OWNER_ID: return
    uid=int(call.data.split("_")[-1]); conn=await db()
    rows=await conn.execute_fetchall("SELECT connection_id FROM business WHERE user_id=?", (uid,))
    for r in rows:
        await conn.execute("DELETE FROM customers WHERE connection_id=?", (r["connection_id"],))
        await conn.execute("DELETE FROM tracked_messages WHERE connection_id=?", (r["connection_id"],))
        await conn.execute("DELETE FROM tracking_logs WHERE connection_id=?", (r["connection_id"],))
        await conn.execute("DELETE FROM muted WHERE connection_id=?", (r["connection_id"],))
        await conn.execute("DELETE FROM violations WHERE connection_id=?", (r["connection_id"],))
        await conn.execute("UPDATE business SET enabled=0, clock_enabled=0 WHERE connection_id=?", (r["connection_id"],))
    await conn.commit(); await conn.close(); await state.clear()
    await call.message.edit_text("تم تنظيف بيانات البوت وتعطيل اتصال الحساب. لا يمكن للبوت تنفيذ الخروج من القنوات أو حذف كل محادثات Telegram بسبب حدود Bot API.", reply_markup=back_kb("admin_users_section"), parse_mode="HTML"); await call.answer("تم التنفيذ")

async def moderation_list(call: CallbackQuery, blocked: bool):
    if call.from_user.id != OWNER_ID:
        await call.answer("هذه الخاصية للمالك فقط.", show_alert=True)
        return
    conn=await db(); rows=await conn.execute_fetchall("SELECT user_id, first_name, username FROM bot_users WHERE blocked=? AND user_id!=? ORDER BY user_number", (1 if blocked else 0, OWNER_ID)); await conn.close()
    if not rows:
        await call.message.edit_text("لا توجد نتائج.", reply_markup=admin_panel_kb(), parse_mode="HTML"); await call.answer(); return
    prefix="user_unban" if blocked else "user_ban"
    kb=[[InlineKeyboardButton(text=f"{r['first_name'] or r['user_id']} ({r['user_id']})", callback_data=f"{prefix}_{r['user_id']}", style="success" if blocked else "danger", icon_custom_emoji_id="6206479140040743133" if blocked else "6039522349517115015")] for r in rows]
    kb.append([InlineKeyboardButton(text="رجوع", callback_data="admin_panel", style="danger", icon_custom_emoji_id="5445365692004071819")])
    await call.message.edit_text("اختر المستخدم:", reply_markup=InlineKeyboardMarkup(inline_keyboard=kb), parse_mode="HTML"); await call.answer()

@router.callback_query(F.data == "user_ban_list")
async def user_ban_list(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != OWNER_ID:
        await call.answer("هذه الخاصية للمالك فقط.", show_alert=True)
        return
    await state.set_state(AdminSG.ban_user_id)
    await call.message.edit_text(
        "<b>حظر مستخدم من البوت</b>\n\nأرسل ID المستخدم الذي تريد حظره.",
        reply_markup=cancel_kb(), parse_mode="HTML"
    )
    await call.answer()

@router.callback_query(F.data == "user_unban_list")
async def user_unban_list(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != OWNER_ID:
        await call.answer("هذه الخاصية للمالك فقط.", show_alert=True)
        return
    await state.set_state(AdminSG.unban_user_id)
    await call.message.edit_text(
        "<b>إلغاء حظر مستخدم</b>\n\nأرسل ID المستخدم الذي تريد فك حظره.",
        reply_markup=cancel_kb(), parse_mode="HTML"
    )
    await call.answer()

@router.message(AdminSG.ban_user_id)
async def ban_user_by_id(message: Message, state: FSMContext):
    if not message.from_user or message.from_user.id != OWNER_ID:
        return
    try:
        uid = int((message.text or "").strip())
    except (TypeError, ValueError):
        await message.answer("أرسل ID رقمي صحيح.")
        return
    if uid <= 0:
        await message.answer("أرسل ID مستخدم صحيح.")
        return
    if uid == OWNER_ID:
        await state.clear()
        await message.answer("لا يمكن حظر مالك البوت.", reply_markup=admin_panel_kb(), parse_mode="HTML")
        return
    conn = await db()
    await conn.execute(
        "INSERT INTO bot_users(user_id, first_name, username, first_seen, blocked) "
        "VALUES(?, '', '', ?, 1) "
        "ON CONFLICT(user_id) DO UPDATE SET blocked=1",
        (uid, datetime.now(timezone.utc).isoformat())
    )
    await conn.commit()
    await conn.close()
    await state.clear()
    await message.answer(
        f"تم حظر المستخدم <code>{uid}</code> من استخدام البوت.",
        reply_markup=back_kb("admin_users_section"), parse_mode="HTML"
    )

@router.message(AdminSG.unban_user_id)
async def unban_user_by_id(message: Message, state: FSMContext):
    if not message.from_user or message.from_user.id != OWNER_ID:
        return
    try:
        uid = int((message.text or "").strip())
    except (TypeError, ValueError):
        await message.answer("أرسل ID رقمي صحيح.")
        return
    if uid <= 0:
        await message.answer("أرسل ID مستخدم صحيح.")
        return
    conn = await db()
    cursor = await conn.execute("UPDATE bot_users SET blocked=0 WHERE user_id=?", (uid,))
    await conn.commit()
    await conn.close()
    await state.clear()
    if cursor.rowcount:
        text = f"تم إلغاء حظر المستخدم <code>{uid}</code>."
    else:
        text = f"لم أجد المستخدم <code>{uid}</code> في قائمة المحظورين."
    await message.answer(text, reply_markup=back_kb("admin_users_section"), parse_mode="HTML")

@router.callback_query(F.data.startswith("user_ban_"))
async def user_ban(call: CallbackQuery):
    if call.from_user.id != OWNER_ID:
        await call.answer("هذه الخاصية للمالك فقط.", show_alert=True)
        return
    try:
        uid = int(call.data.rsplit("_", 1)[1])
    except (TypeError, ValueError):
        await call.answer("معرّف المستخدم غير صحيح.", show_alert=True)
        return
    if uid == OWNER_ID:
        await call.answer("لا يمكن حظر مالك البوت.", show_alert=True)
        return
    conn=await db()
    cursor = await conn.execute("UPDATE bot_users SET blocked=1 WHERE user_id=? AND user_id!=?", (uid, OWNER_ID))
    await conn.commit(); await conn.close()
    await call.answer("تم حظر المستخدم." if cursor.rowcount else "المستخدم غير موجود.", show_alert=not bool(cursor.rowcount))
    await moderation_list(call, False)

@router.callback_query(F.data.startswith("user_unban_"))
async def user_unban(call: CallbackQuery):
    if call.from_user.id != OWNER_ID:
        await call.answer("هذه الخاصية للمالك فقط.", show_alert=True)
        return
    try:
        uid = int(call.data.rsplit("_", 1)[1])
    except (TypeError, ValueError):
        await call.answer("معرّف المستخدم غير صحيح.", show_alert=True)
        return
    conn=await db(); cursor = await conn.execute("UPDATE bot_users SET blocked=0 WHERE user_id=?", (uid,)); await conn.commit(); await conn.close()
    await call.answer("تم إلغاء الحظر." if cursor.rowcount else "المستخدم غير موجود.", show_alert=not bool(cursor.rowcount))
    await moderation_list(call, True)

@router.callback_query(F.data == "admin_add")
async def admin_add(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != OWNER_ID:
        return
    await state.set_state(AdminSG.add_admin)
    await call.message.edit_text(
        "<b>إضافة أدمن</b>\n\nأرسل ID المستخدم.",
        reply_markup=cancel_kb(), parse_mode="HTML"
    )
    await call.answer()

@router.message(AdminSG.add_admin)
async def admin_add_save(message: Message, state: FSMContext):
    if message.from_user.id != OWNER_ID:
        return
    try:
        uid = int((message.text or "").strip())
    except Exception:
        await message.answer("اكتب ID رقمي صحيح.")
        return
    conn = await db()
    if uid == OWNER_ID:
        await state.clear(); await message.answer("المالك موجود بالفعل ولا يحتاج إضافة.", reply_markup=admin_panel_kb(), parse_mode="HTML"); return
    conn = await db()
    await conn.execute("INSERT INTO admins(user_id, added_at) VALUES(?, ?) ON CONFLICT(user_id) DO NOTHING", (uid, datetime.now(timezone.utc).isoformat()))
    await conn.commit(); await conn.close(); await state.clear()
    await message.answer(f"تمت إضافة الأدمن: <code>{uid}</code> ويمكنه الآن فتح لوحة الأدمن.", reply_markup=back_kb("admin_users_section"), parse_mode="HTML")

@router.callback_query(F.data == "user_name_edit")
async def user_name_edit(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != OWNER_ID:
        await call.answer("هذه الخاصية للمالك فقط.", show_alert=True)
        return
    await state.set_state(AdminSG.edit_user_id)
    await call.message.edit_text(
        "<b>تغيير اسم حساب Telegram فعليًا</b>\n\n"
        "أرسل ID صاحب حساب Telegram Business المرتبط بالبوت.",
        reply_markup=cancel_kb(), parse_mode="HTML"
    )
    await call.answer()

@router.message(AdminSG.edit_user_id)
async def user_name_edit_id(message: Message, state: FSMContext):
    if not message.from_user or message.from_user.id != OWNER_ID:
        return
    try:
        uid = int((message.text or "").strip())
    except (TypeError, ValueError):
        await message.answer("أرسل ID رقمي صحيح.")
        return
    if uid <= 0 or uid == OWNER_ID:
        await message.answer("أرسل ID مستخدم صحيح، ولا يمكن تغيير اسم مالك البوت.")
        return
    await state.update_data(edit_user_id=uid)
    await state.set_state(AdminSG.edit_user_name)
    await message.answer(
        f"تم استلام ID: <code>{uid}</code>\n\n"
        "أرسل الاسم الجديد الذي سيظهر فعليًا في حساب Telegram "
        "(من 1 إلى 64 حرفًا).",
        reply_markup=cancel_kb(), parse_mode="HTML"
    )

@router.message(AdminSG.edit_user_name)
async def user_name_edit_save(message: Message, state: FSMContext):
    if not message.from_user or message.from_user.id != OWNER_ID:
        return
    new_name = (message.text or "").strip()
    if not new_name:
        await message.answer("أرسل الاسم الجديد كنص.")
        return
    if len(new_name) > 64:
        await message.answer("الاسم طويل جدًا. الحد الأقصى 64 حرفًا.")
        return
    data = await state.get_data()
    uid = data.get("edit_user_id")
    if not uid:
        await state.clear()
        await message.answer("انتهت العملية، ابدأ من لوحة الأدمن مرة أخرى.", reply_markup=admin_panel_kb(), parse_mode="HTML")
        return
    conn = await db()
    row = await fetchone(
        conn,
        "SELECT connection_id FROM business WHERE user_id=? AND enabled=1 "
        "ORDER BY rowid DESC LIMIT 1",
        (uid,)
    )
    await conn.close()
    if not row:
        await state.clear()
        await message.answer(
            "لم أجد اتصال Telegram Business مفعّل لهذا الـID.\n"
            "يجب أن يكون الحساب مرتبطًا بالبوت أولًا.",
            reply_markup=admin_panel_kb(), parse_mode="HTML"
        )
        return

    try:
        current = await refresh_business_connection(message.bot, row["connection_id"])
    except Exception:
        logger.exception("Failed to refresh business connection before name update")
        current = None
    if not current or not current.is_enabled or not (current.rights and current.rights.can_edit_name):
        await state.clear()
        await message.answer(
            "لا يمكن تغيير الاسم فعليًا. الحساب غير متصل أو البوت لا يملك "
            "صلاحية تعديل اسم الحساب.",
            reply_markup=admin_panel_kb(), parse_mode="HTML"
        )
        return

    last_name = current.user.last_name or ""
    changed = await set_business_name(message.bot, row["connection_id"], new_name, last_name)
    await state.clear()
    if not changed:
        await message.answer(
            "فشل تغيير الاسم من Telegram. تأكد من صلاحيات Business وحاول مرة أخرى.",
            reply_markup=admin_panel_kb(), parse_mode="HTML"
        )
        return
    await message.answer(
        f"تم تغيير اسم حساب Telegram فعليًا للـID <code>{uid}</code> إلى: "
        f"<b>{safe_html(new_name)}</b>",
        reply_markup=back_kb("admin_users_section"), parse_mode="HTML"
    )

@router.callback_query(F.data == "admin_list")
async def admin_list(call: CallbackQuery):
    if call.from_user.id != OWNER_ID:
        return
    conn = await db()
    rows = await conn.execute_fetchall("SELECT user_id FROM admins ORDER BY added_at")
    await conn.close()
    body = "\n".join([f"<code>{r['user_id']}</code>" for r in rows]) or "لا يوجد أدمنية."
    await call.message.edit_text(
        f"<b>الأدمنية</b>\n\nالمالك: <code>{OWNER_ID}</code>\n\n{body}",
        reply_markup=admin_panel_kb(), parse_mode="HTML"
    )
    await call.answer()

@router.callback_query(F.data == "admin_del_list")
async def admin_del_list(call: CallbackQuery):
    if call.from_user.id != OWNER_ID:
        return
    conn = await db()
    rows = await conn.execute_fetchall("SELECT user_id FROM admins ORDER BY added_at")
    await conn.close()
    if not rows:
        await call.message.edit_text("لا يوجد أدمنية.", reply_markup=admin_panel_kb(), parse_mode="HTML")
        return
    kb = [[InlineKeyboardButton(text=str(r["user_id"]), callback_data=f"adel_{r['user_id']}", style="danger", icon_custom_emoji_id="5893192487324880883")] for r in rows]
    kb.append([InlineKeyboardButton(text="رجوع", callback_data="admin_panel", style="danger", icon_custom_emoji_id="5445365692004071819")])
    await call.message.edit_text(
        "<b>اختر الأدمن للحذف:</b>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=kb), parse_mode="HTML"
    )
    await call.answer()
# الترخيص بواسطه: @TopVeGa
# العلامة التجارية: VEGA & SOUND 
# حقوق الطبع والنشر: © 2015 - 2025
@router.callback_query(F.data.startswith("adel_"))
async def admin_del_confirm(call: CallbackQuery):
    if call.from_user.id != OWNER_ID:
        return
    uid = int(call.data.split("_")[-1])
    await call.message.edit_text(
        f"<b>تأكيد الحذف</b>\n\n<code>{uid}</code>",
        reply_markup=confirm_kb("adel", str(uid)), parse_mode="HTML"
    )
    await call.answer()
# الترخيص بواسطه: @TopVeGa
# العلامة التجارية: VEGA & SOUND 
# حقوق الطبع والنشر: © 2015 - 2025
@router.callback_query(F.data == "admin_customers")
async def admin_customers(call: CallbackQuery):
    if call.from_user.id != OWNER_ID:
        return
    conn = await db()
    rows = await conn.execute_fetchall(
        "SELECT chat_id, first_name, username, last_seen FROM customers "
        "WHERE connection_id IN (SELECT connection_id FROM business WHERE user_id=?) "
        "ORDER BY last_seen DESC LIMIT 50", (OWNER_ID,))
    await conn.close()
    if not rows:
        await call.message.edit_text("لا يوجد عملاء.", reply_markup=admin_panel_kb(), parse_mode="HTML")
        return
    lines = ["<b>العملاء</b>\n"]
    for r in rows:
        lines.append(
            f"<code>{r['chat_id']}</code> - {safe_html(r['first_name'])} "
            f"(@{safe_html(r['username']) or '-'})"
        )
    await call.message.edit_text(
        "\n".join(lines),
        reply_markup=admin_panel_kb(), parse_mode="HTML"
    )
    await call.answer()
# الترخيص بواسطه: @TopVeGa
# العلامة التجارية: VEGA & SOUND 
# حقوق الطبع والنشر: © 2015 - 2025
@router.callback_query(F.data == "admin_stats")
async def admin_stats(call: CallbackQuery):
    if call.from_user.id != OWNER_ID:
        return
    conn = await db()
    linked = await fetchone(conn, "SELECT COUNT(DISTINCT user_id) c FROM business WHERE enabled=1")
    bot_users_count = await fetchone(conn, "SELECT COUNT(*) c FROM bot_users WHERE user_id!=?", (OWNER_ID,))
    bot_channels_count = await fetchone(conn, "SELECT COUNT(*) c FROM bot_channels")
    admins_count = await fetchone(conn, "SELECT COUNT(*) c FROM admins")
    await conn.close()
    txt = (
        f"<b>إحصائيات {BOT_NAME}</b>\n\n"
        f"الحسابات المرتبطة: <b>{linked['c']}</b>\n"
        f"القنوات التي البوت مرفوع فيها: <b>{bot_channels_count['c']}</b>\n"
        f"مستخدمو البوت الحاليون: <b>{bot_users_count['c']}</b>\n"
        f"الأدمنية: <b>{admins_count['c']}</b>"
    )
    await call.message.edit_text(txt, reply_markup=admin_panel_kb(), parse_mode="HTML")
    await call.answer()
# الترخيص بواسطه: @TopVeGa
# العلامة التجارية: VEGA & SOUND 
# حقوق الطبع والنشر: © 2015 - 2025
@router.callback_query(F.data == "admin_backup")
async def admin_backup(call: CallbackQuery):
    if call.from_user.id != OWNER_ID:
        return
    backup_path = f"{DB}.backup_{int(datetime.now().timestamp())}"
    try:
        source = sqlite3.connect(DB)
        target = sqlite3.connect(backup_path)
        try:
            source.backup(target)
        finally:
            target.close()
            source.close()
        with open(backup_path, "rb") as f:
            from aiogram.types import BufferedInputFile
            doc = BufferedInputFile(
                f.read(),
                filename=f"{BOT_NAME}_backup_{datetime.now().strftime('%Y%m%d_%H%M%S')}.db"
            )
        await call.message.answer_document(
            doc,
            caption=(
                "<tg-emoji emoji-id='6206479140040743133'>✅</tg-emoji> النسخة الاحتياطية جاهزة.\n"
                "تشمل العملاء، الاتصالات، الربط، الإعدادات، الردود، الكلمات والمكتومين."
            ),
            reply_markup=back_kb("admin_backup_section"),
            parse_mode="HTML"
        )
        await call.answer("تم إنشاء وإرسال النسخة الاحتياطية.")
    except Exception as e:
        logger.exception("Failed to create backup")
        await call.answer(f"فشل: {e}", show_alert=True)
    finally:
        try:
            if os.path.exists(backup_path):
                os.remove(backup_path)
        except Exception:
            logger.exception("Failed to remove temporary backup")

@router.callback_query(F.data == "admin_restore")
async def admin_restore_start(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != OWNER_ID:
        return
    await state.set_state(AdminSG.restore_backup)
    await call.message.edit_text(
        "<b>استعادة نسخة احتياطية</b>\n\n"
        "أرسل الآن ملف النسخة الاحتياطية بصيغة <code>.db</code> أو <code>.zip</code>.\n"
        "سيتم فحصه أولاً، ولن يتم استبدال البيانات إذا كان الملف تالفاً.",
        reply_markup=cancel_kb(), parse_mode="HTML"
    )
    await call.answer()

@router.message(AdminSG.restore_backup)
async def admin_restore_save(message: Message, state: FSMContext):
    if not message.from_user or message.from_user.id != OWNER_ID:
        return
    if not message.document:
        await message.answer("من فضلك أرسل ملف النسخة الاحتياطية بصيغة .db أو .zip أو اضغط إلغاء.")
        return

    temp_path = f"{DB}.restore_{message.message_id}.tmp"
    extracted_path = f"{DB}.restore_{message.message_id}.extracted"
    checked_path = f"{DB}.restore_{message.message_id}.checked"
    try:
        await message.bot.download(message.document.file_id, destination=temp_path)
        restore_path = temp_path
        filename = (message.document.file_name or "").lower()
        if filename.endswith(".zip"):
            with zipfile.ZipFile(temp_path, "r") as archive:
                db_members = [
                    info for info in archive.infolist()
                    if not info.is_dir() and info.filename.lower().endswith(".db")
                ]
                if len(db_members) != 1:
                    raise ValueError("ملف ZIP يجب أن يحتوي على قاعدة بيانات DB واحدة فقط")
                with archive.open(db_members[0], "r") as source, open(extracted_path, "wb") as target_file:
                    import shutil
                    shutil.copyfileobj(source, target_file)
            restore_path = extracted_path

        source = sqlite3.connect(restore_path)
        try:
            integrity = source.execute("PRAGMA integrity_check").fetchone()[0]
            required = {"business", "customers", "settings", "bot_users"}
            source_tables = {
                row[0] for row in source.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            if integrity != "ok" or not required.issubset(source_tables):
                raise ValueError("الملف تالف أو ليس نسخة احتياطية صالحة لهذا البوت")
        finally:
            source.close()

        import shutil
        shutil.copy2(restore_path, checked_path)
        os.replace(checked_path, DB)


        await init_db()
        await state.clear()
        await message.answer(
            "<tg-emoji emoji-id='6206479140040743133'>✅</tg-emoji> تمت استعادة النسخة الاحتياطية بالكامل.\n"
            "تم مسح بيانات البوت القديمة ووضع بيانات النسخة مكانها، وسيبدأ تسجيل البيانات الجديدة داخلها.",
            reply_markup=back_kb("admin_backup_section"), parse_mode="HTML"
        )
    except Exception as e:
        logger.exception("Failed to selectively restore backup")
        await message.answer(f"<tg-emoji emoji-id='6206110936789423908'>⚠️</tg-emoji> لم تتم الاستعادة: {safe_html(e)}", parse_mode="HTML")
    finally:
        for path in (temp_path, extracted_path, checked_path):
            try:
                if os.path.exists(path):
                    os.remove(path)
            except Exception:
                logger.exception("Failed to remove temporary restore file")

@router.callback_query(F.data == "admin_clear_customers")
async def admin_clear_customers(call: CallbackQuery):
    if call.from_user.id != OWNER_ID:
        return
    conn = await db()
    await conn.execute("DELETE FROM customers")
    await conn.commit()
    await conn.close()
    await call.answer("تم تصفير العملاء.", show_alert=True)

@router.callback_query(F.data == "admin_clear_muted")
async def admin_clear_muted(call: CallbackQuery):
    if call.from_user.id != OWNER_ID:
        return
    conn = await db()
    await conn.execute("DELETE FROM muted")
    await conn.commit()
    await conn.close()
    await call.answer("تم تصفير المكتومين.", show_alert=True)

@router.callback_query(F.data == "admin_clear_words")
async def admin_clear_words(call: CallbackQuery):
    if call.from_user.id != OWNER_ID:
        return
    conn = await db()
    await conn.execute("DELETE FROM banned_words WHERE owner_id=?", (OWNER_ID,))
    await conn.commit()
    await conn.close()
    await call.answer("تم تصفير الكلمات.", show_alert=True)

@router.callback_query(F.data == "admin_clear_replies")
async def admin_clear_replies(call: CallbackQuery):
    if call.from_user.id != OWNER_ID:
        return
    conn = await db()
    await conn.execute("DELETE FROM replies WHERE owner_id=?", (OWNER_ID,))
    await conn.execute("DELETE FROM reply_buttons WHERE reply_id NOT IN (SELECT id FROM replies)")
    await conn.commit()
    await conn.close()
    await call.answer("تم تصفير الردود.", show_alert=True)

@router.callback_query(F.data == "admin_status")
async def admin_status(call: CallbackQuery):
    if call.from_user.id != OWNER_ID:
        return
    conn = await db()
    row = await fetchone(conn, "SELECT enabled FROM settings WHERE owner_id=?", (OWNER_ID,))
    biz = await conn.execute_fetchall("SELECT COUNT(*) c FROM business")
    await conn.close()
    status = "مفعّل" if row["enabled"] else "متوقف"
    await call.message.edit_text(
        f"<b>حالة البوت</b>\n\n"
        f"الحالة: <b>{status}</b>\n"
        f"الاتصالات: <b>{biz[0]['c']}</b>\n"
        f"البوت يعمل بشكل طبيعي.",
        reply_markup=admin_panel_kb(), parse_mode="HTML"
    )
    await call.answer()

@router.callback_query(F.data == "admin_linked_accounts")
async def admin_linked_accounts(call: CallbackQuery):
    if call.from_user.id != OWNER_ID:
        await call.answer("هذه الخاصية للمالك فقط.", show_alert=True)
        return
    conn = await db()
    rows = await conn.execute_fetchall(
        "SELECT connection_id, user_id, original_name AS name, "
        "original_last_name AS last_name, enabled, can_reply, can_edit_name "
        "FROM business ORDER BY user_id, connection_id"
    )
    await conn.close()
    if not rows:
        body = "لا توجد حسابات مرتبطة محفوظة في قاعدة البيانات الحالية."
    else:
        entries = []
        for index, row in enumerate(rows, 1):
            status = "مفعّل" if row["enabled"] else "غير مفعّل"
            full_name = " ".join(
                part for part in (row["name"], row["last_name"]) if part
            ).strip() or "بدون اسم"
            entries.append(
                f"<b>الحساب رقم {index}: {safe_html(full_name)}</b>\n"
                f"الآيدي: <code>{row['user_id']}</code>\n"
                f"الحالة: <b>{status}</b>\n"
                f"صلاحية الرد: {'نعم' if row['can_reply'] else 'لا'}\n"
                f"صلاحية تعديل الاسم: {'نعم' if row['can_edit_name'] else 'لا'}"
            )
        body = "\n\n".join(entries)
        if len(body) > 3800:
            body = body[:3800] + "\n\n… القائمة طويلة، استخدم زر ملف TXT لعرض الكل."
    text = (
        f"<b>الحسابات المرتبطة بالبوت</b>\n\n"
        f"عدد الاتصالات المحفوظة: <b>{len(rows)}</b>\n\n{body}"
    )
    markup = admin_subsection_kb([
        ("تحديث القائمة", "admin_linked_accounts", "primary", "5778145208411624388"),
        ("إرسال ملف TXT", "admin_linked_accounts_txt", "success", "6032653721853234759"),
    ])
    await edit_or_replace(call, text, markup)
    await call.answer("تم عرض الحسابات المحفوظة.")

@router.callback_query(F.data == "admin_linked_accounts_txt")
async def admin_linked_accounts_txt(call: CallbackQuery):
    if call.from_user.id != OWNER_ID:
        await call.answer("هذه الخاصية للمالك فقط.", show_alert=True)
        return

    conn = await db()
    rows = await conn.execute_fetchall(
        "SELECT user_id, MAX(original_name) AS first_name, "
        "MAX(original_last_name) AS last_name, MAX(enabled) AS enabled, "
        "MAX(can_reply) AS can_reply, MAX(can_edit_name) AS can_edit_name, "
        "COUNT(*) AS connections "
        "FROM business GROUP BY user_id ORDER BY user_id"
    )
    await conn.close()

    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    lines = [
        "تقرير الحسابات المرتبطة بالبوت",
        f"تاريخ الإنشاء: {now}",
        "ملاحظة: هذا التقرير لا يحتوي على رموز دخول أو جلسات أو محتوى رسائل.",
        "=" * 60,
        "",
    ]
    if not rows:
        lines.append("لا توجد حسابات مرتبطة حاليًا.")
    else:
        lines.extend([f"إجمالي الحسابات: {len(rows)}", ""])
        for index, row in enumerate(rows, 1):
            full_name = " ".join(
                part for part in (row["first_name"], row["last_name"]) if part
            ).strip() or "بدون اسم"
            lines.extend([
                f"الحساب رقم {index}",
                f"الاسم: {full_name}",
                f"المعرّف الرقمي: {row['user_id']}",
                f"الحالة: {'مفعّل' if row['enabled'] else 'غير مفعّل'}",
                f"صلاحية الرد: {'نعم' if row['can_reply'] else 'لا'}",
                f"صلاحية تعديل الاسم: {'نعم' if row['can_edit_name'] else 'لا'}",
                f"عدد الاتصالات: {row['connections']}",
                "-" * 40,
            ])

    document = BufferedInputFile(
        "\n".join(lines).encode("utf-8"),
        filename="linked_accounts.txt",
    )
    try:
        await call.bot.send_document(
            chat_id=OWNER_ID,
            document=document,
            caption="تقرير الحسابات المرتبطة بالبوت (بيانات غير حساسة).",
        )
        await call.answer("تم إرسال ملف الحسابات.")
    except Exception:
        logger.exception("Failed to send linked accounts TXT report")
        await call.answer("تعذر إرسال الملف، حاول مرة أخرى.", show_alert=True)

# الترخيص بواسطه: @TopVeGa
# العلامة التجارية: VEGA & SOUND 
# حقوق الطبع والنشر: © 2015 - 2025
LIVE_BIO_CHECK_INTERVAL = timedelta(minutes=1)
LIVE_BIO_EMOJIS = {
    "islam": "5233557335397389550",
    "christian": "4902349923049014048",
}
LIVE_BIO_NAMES = {"islam": "الإسلام", "christian": "المسيحية"}


LIVE_BIO_DEFAULTS = {
    "christian": [
        "ٱلرَّبُّ رَاعِيَّ فَلَا يُعْوِزُنِي شَيْءٌ.",
        "أَيْضًا إِذَا سِرْتُ فِي وَادِي ظِلِّ ٱلْمَوْتِ لَا أَخَافُ شَرًّا، لِأَنَّكَ أَنْتَ مَعِي. عَصَاكَ وَعُكَّازُكَ هُمَا يُعَزِّيَانِنِي.",
        "اَلرَّبُّ نُورِي وَخَلَاصِي، مِمَّنْ أَخَافُ؟ ٱلرَّبُّ حِصْنُ حَيَاتِي، مِمَّنْ أَرْتَعِبُ؟",
        "ذُوقُوا وَٱنْظُرُوا مَا أَطْيَبَ ٱلرَّبَّ! طُوبَى لِلرَّجُلِ ٱلْمُتَوَكِّلِ عَلَيْهِ.",
        "قَرِيبٌ هُوَ ٱلرَّبُّ مِنَ ٱلْمُنْكَسِرِي ٱلْقُلُوبِ، وَيُخَلِّصُ ٱلْمُنْسَحِقِي ٱلرُّوحِ.",
        "وَتَلَذَّذْ بِٱلرَّبِّ فَيُعْطِيَكَ سُؤْلَ قَلْبِكَ.",
        "سَلِّمْ لِلرَّبِّ طَرِيقَكَ وَٱتَّكِلْ عَلَيْهِ وَهُوَ يُجْرِي،",
        "ٱللهُ لَنَا مَلْجَأٌ وَقُوَّةٌ. عَوْنًا فِي ٱلضِّيْقَاتِ وُجِدَ شَدِيدًا.",
        "قَلْبًا نَقِيًّا ٱخْلُقْ فِيَّ يَا ٱللهُ، وَرُوحًا مُسْتَقِيمًا جَدِّدْ فِي دَاخِلِي.",
        "أَلْقِ عَلَى ٱلرَّبِّ هَمَّكَ فَهُوَ يَعُولُكَ. لَا يَدَعُ ٱلصِّدِّيقَ يَتَزَعْزَعُ إِلَى ٱلْأَبَدِ.",
        "اَلسَّاكِنُ فِي سِتْرِ ٱلْعَلِيِّ، فِي ظِلِّ ٱلْقَدِيرِ يَبِيتُ.",
        "أَقُولُ لِلرَّبِّ: «مَلْجَإِي وَحِصْنِي. إِلَهِي فَأَتَّكِلُ عَلَيْهِ».",
        "لِأَنَّهُ يُوصِي مَلَائِكَتَهُ بِكَ لِكَيْ يَحْفَظُوكَ فِي كُلِّ طُرُقِكَ.",
        "ٱلرَّبُّ رَحِيمٌ وَرَؤُوفٌ، طَوِيلُ ٱلرُّوحِ وَكَثِيرُ ٱلرَّحْمَةِ.",
        "كَبُعْدِ ٱلْمَشْرِقِ مِنَ ٱلْمَغْرِبِ أَبْعَدَ عَنَّا مَعَاصِيَنَا.",
        "ٱلرَّبُّ لِي فَلَا أَخَافُ. مَاذَا يَصْنَعُ بِي ٱلْإِنْسَانُ؟",
        "سِرَاجٌ لِرِجْلِي كَلَامُكَ وَنُورٌ لِسَبِيلِي.",
        "أَرْفَعُ عَيْنَيَّ إِلَى ٱلْجِبَالِ، مِنْ حَيْثُ يَأْتِي عَوْنِي!",
        "مَعُونَتِي مِنْ عِنْدِ ٱلرَّبِّ، صَانِعِ ٱلسَّمَاوَاتِ وَٱلْأَرْضِ.",
        "تَوَكَّلْ عَلَى ٱلرَّبِّ بِكُلِّ قَلْبِكَ، وَعَلَى فَهْمِكَ لَا تَعْتَمِدْ.",
        "فِي كُلِّ طُرُقِكَ ٱعْرِفْهُ، وَهُوَ يُقَوِّمُ سُبُلَكَ.",
        "أَلْقِ عَلَى ٱلرَّبِّ أَعْمَالَكَ فَتُثَبَّتَ أَفْكَارُكَ.",
        "قَلْبُ ٱلْإِنْسَانِ يُفَكِّرُ فِي طَرِيقِهِ، وَٱلرَّبُّ يَهْدِي خَطْوَتَهُ.",
        "ٱلْقَلْبُ ٱلْفَرْحَانُ يُطَيِّبُ ٱلْجِسْمَ، وَٱلرُّوحُ ٱلْمُنْسَحِقَةُ تُجَفِّفُ ٱلْعَظْمَ.",
        "اِسْمُ ٱلرَّبِّ بُرْجٌ حَصِينٌ، يَرْكُضُ إِلَيْهِ ٱلصِّدِّيقُ وَيَتَمَنَّعُ.",
        "لَا تَخَفْ لِأَنِّي مَعَكَ. لَا تَتَلَفَّتْ لِأَنِّي إِلَهُكَ. قَدْ أَيَّدْتُكَ وَأَعَنْتُكَ وَعَضَدْتُكَ بِيَمِينِ بِرِّي.",
        "تَرَاءَى لِي ٱلرَّبُّ مِنْ بَعِيدٍ: «وَمَحَبَّةً أَبَدِيَّةً أَحْبَبْتُكِ، مِنْ أَجْلِ ذَلِكَ أَدَمْتُ لَكِ ٱلرَّحْمَةَ.",
        "طُوبَى لِصَانِعِي ٱلسَّلَامِ، لِأَنَّهُمْ أَبْنَاءَ ٱللهِ يُدْعَوْنَ.",
        "لَكِنِ ٱطْلُبُوا أَوَّلًا مَلَكُوتَ ٱللهِ وَبِرَّهُ، وَهَذِهِ كُلُّهَا تُزَادُ لَكُمْ.",
        "فَلَا تَهْتَمُّوا لِلْغَدِ، لِأَنَّ ٱلْغَدَ يَهْتَمُّ بِمَا لِنَفْسِهِ. يَكْفِي ٱلْيَوْمَ شَرُّهُ.",
        "«اِسْأَلُوا تُعْطَوْا. اُطْلُبُوا تَجِدُوا. اِقْرَعُوا يُفْتَحْ لَكُمْ.",
        "تَعَالَوْا إِلَيَّ يا جَمِيعَ ٱلْمُتْعَبِينَ وَٱلثَّقِيلِي ٱلْأَحْمَالِ، وَأَنَا أُرِيحُكُمْ.",
        "اِحْمِلُوا نِيرِي عَلَيْكُمْ وَتَعَلَّمُوا مِنِّي، لِأَنِّي وَدِيعٌ وَمُتَوَاضِعُ ٱلْقَلْبِ، فَتَجِدُوا رَاحَةً لِنُفُوسِكُمْ.",
        "وَعَلِّمُوهُمْ أَنْ يَحْفَظُوا جَمِيعَ مَا أَوْصَيْتُكُمْ بِهِ. وَهَا أَنَا مَعَكُمْ كُلَّ ٱلْأَيَّامِ إِلَى ٱنْقِضَاءِ ٱلدَّهْرِ». آمِينَ.",
        "لِأَنَّهُ لَيْسَ شَيْءٌ غَيْرَ مُمْكِنٍ لَدَى ٱللهِ».",
        "وَكَمَا تُرِيدُونَ أَنْ يَفْعَلَ ٱلنَّاسُ بِكُمُ ٱفْعَلُوا أَنْتُمْ أَيْضًا بِهِمْ هَكَذَا.",
        "وَأَنَا أَقُولُ لَكُمُ: ٱسْأَلُوا تُعْطَوْا، اُطْلُبُوا تَجِدُوا، اِقْرَعُوا يُفْتَحْ لَكُمْ.",
        "«لَا تَخَفْ، أَيُّهَا ٱلْقَطِيعُ ٱلصَّغِيرُ، لِأَنَّ أَبَاكُمْ قَدْ سُرَّ أَنْ يُعْطِيَكُمُ ٱلْمَلَكُوتَ.",
        "فَقَالَ لَهُمْ يَسُوعُ: «أَنَا هُوَ خُبْزُ ٱلْحَيَاةِ. مَنْ يُقْبِلْ إِلَيَّ فَلَا يَجُوعُ، وَمَنْ يُؤْمِنْ بِي فَلَا يَعْطَشُ أَبَدًا.",
        "وَتَعْرِفُونَ ٱلْحَقَّ، وَٱلْحَقُّ يُحَرِّرُكُمْ».",
        "أَنَا هُوَ ٱلرَّاعِي ٱلصَّالِحُ، وَٱلرَّاعِي ٱلصَّالِحُ يَبْذِلُ نَفْسَهُ عَنِ ٱلْخِرَافِ.",
        "وَأَنَا أُعْطِيهَا حَيَاةً أَبَدِيَّةً، وَلَنْ تَهْلِكَ إِلَى ٱلْأَبَدِ، وَلَا يَخْطَفُهَا أَحَدٌ مِنْ يَدِي.",
        "قَالَ لَهَا يَسُوعُ: «أَنَا هُوَ ٱلْقِيَامَةُ وَٱلْحَيَاةُ. مَنْ آمَنَ بِي وَلَوْ مَاتَ فَسَيَحْيَا،",
        "«لَا تَضْطَرِبْ قُلُوبُكُمْ. أَنْتُمْ تُؤْمِنُونَ بِٱللهِ فَآمِنُوا بِي.",
        "قَالَ لَهُ يَسُوعُ: «أَنَا هُوَ ٱلطَّرِيقُ وَٱلْحَقُّ وَٱلْحَيَاةُ. لَيْسَ أَحَدٌ يَأْتِي إِلَى ٱلْآبِ إِلَّا بِي.",
        "كَمَا أَحَبَّنِي ٱلْآبُ كَذَلِكَ أَحْبَبْتُكُمْ أَنَا. اُثْبُتُوا فِي مَحَبَّتِي.",
        "«هَذِهِ هِيَ وَصِيَّتِي أَنْ تُحِبُّوا بَعْضُكُمْ بَعْضًا كَمَا أَحْبَبْتُكُمْ.",
        "وَهَذِهِ هِيَ ٱلْحَيَاةُ ٱلْأَبَدِيَّةُ: أَنْ يَعْرِفُوكَ أَنْتَ ٱلْإِلَهَ ٱلْحَقِيقِيَّ وَحْدَكَ وَيَسُوعَ ٱلْمَسِيحَ ٱلَّذِي أَرْسَلْتَهُ.",
        "فَإِذْ قَدْ تَبَرَّرْنَا بِٱلْإِيمَانِ لَنَا سَلَامٌ مَعَ ٱللهِ بِرَبِّنَا يَسُوعَ ٱلْمَسِيحِ،",
        "وَٱلرَّجَاءُ لَا يُخْزِي، لِأَنَّ مَحَبَّةَ ٱللهِ قَدِ ٱنْسَكَبَتْ فِي قُلُوبِنَا بِٱلرُّوحِ ٱلْقُدُسِ ٱلْمُعْطَى لَنَا.",
        "وَلَكِنَّ ٱللهَ بَيَّنَ مَحَبَّتَهُ لَنَا، لِأَنَّهُ وَنَحْنُ بَعْدُ خُطَاةٌ مَاتَ ٱلْمَسِيحُ لِأَجْلِنَا.",
        "فَمَاذَا نَقُولُ لِهَذَا؟ إِنْ كَانَ ٱللهُ مَعَنَا، فَمَنْ عَلَيْنَا؟",
        "وَلَا عُلْوَ وَلَا عُمْقَ، وَلَا خَلِيقَةَ أُخْرَى، تَقْدِرُ أَنْ تَفْصِلَنَا عَنْ مَحَبَّةِ ٱللهِ ٱلَّتِي فِي ٱلْمَسِيحِ يَسُوعَ رَبِّنَا.",
        "فَرِحِينَ فِي ٱلرَّجَاءِ، صَابِرِينَ فِي ٱلضِّيْقِ، مُواظِبِينَ عَلَى ٱلصَّلَاةِ،",
        "وَلْيَمْلَأْكُمْ إِلَهُ ٱلرَّجَاءِ كُلَّ سُرُورٍ وَسَلَامٍ فِي ٱلْإِيمَانِ، لِتَزْدَادُوا فِي ٱلرَّجَاءِ بِقُوَّةِ ٱلرُّوحِ ٱلْقُدُسِ.",
        "ٱلْمَحَبَّةُ تَتَأَنَّى وَتَرْفُقُ. ٱلْمَحَبَّةُ لَا تَحْسِدُ. ٱلْمَحَبَّةُ لَا تَتَفَاخَرُ، وَلَا تَنْتَفِخُ،",
        "وَلَا تُقَبِّحُ، وَلَا تَطْلُبُ مَا لِنَفْسِهَا، وَلَا تَحْتَدُّ، وَلَا تَظُنُّ ٱلسُّؤَ،",
        "وَتَحْتَمِلُ كُلَّ شَيْءٍ، وَتُصَدِّقُ كُلَّ شَيْءٍ، وَتَرْجُو كُلَّ شَيْءٍ، وَتَصْبِرُ عَلَى كُلِّ شَيْءٍ.",
        "أَمَّا ٱلْآنَ فَيَثْبُتُ: ٱلْإِيمَانُ وَٱلرَّجَاءُ وَٱلْمَحَبَّةُ، هَذِهِ ٱلثَّلَاثَةُ وَلَكِنَّ أَعْظَمَهُنَّ ٱلْمَحَبَّةُ.",
        "لِتَصِرْ كُلُّ أُمُورِكُمْ فِي مَحَبَّةٍ.",
        "لِأَنَّنَا بِٱلْإِيمَانِ نَسْلُكُ لَا بِٱلْعِيَانِ.",
        "لِأَنَّكُمْ بِٱلنِّعْمَةِ مُخَلَّصُونَ، بِٱلْإِيمَانِ، وَذَلِكَ لَيْسَ مِنْكُمْ. هُوَ عَطِيَّةُ ٱللهِ.",
        "وَكُونُوا لُطَفَاءَ بَعْضُكُمْ نَحْوَ بَعْضٍ، شَفُوقِينَ، مُتَسَامِحِينَ كَمَا سَامَحَكُمُ ٱللهُ أَيْضًا فِي ٱلْمَسِيحِ.",
        "اِفْرَحُوا فِي ٱلرَّبِّ كُلَّ حِينٍ، وَأَقُولُ أَيْضًا: ٱفْرَحُوا.",
        "لَا تَهْتَمُّوا بِشَيْءٍ، بَلْ فِي كُلِّ شَيْءٍ بِٱلصَّلَاةِ وَٱلدُّعَاءِ مَعَ ٱلشُّكْرِ، لِتُعْلَمْ طِلْبَاتُكُمْ لَدَى ٱللهِ.",
        "وَسَلَامُ ٱللهِ ٱلَّذِي يَفُوقُ كُلَّ عَقْلٍ، يَحْفَظُ قُلُوبَكُمْ وَأَفْكَارَكُمْ فِي ٱلْمَسِيحِ يَسُوعَ.",
        "أَسْتَطِيعُ كُلَّ شَيْءٍ فِي ٱلْمَسِيحِ ٱلَّذِي يُقَوِّينِي.",
        "فَٱلْبَسُوا كَمُخْتَارِي ٱللهِ ٱلْقِدِّيسِينَ ٱلْمَحْبُوبِينَ أَحْشَاءَ رَأْفَاتٍ، وَلُطْفًا، وَتَوَاضُعًا، وَوَدَاعَةً، وَطُولَ أَنَاةٍ،",
        "وَعَلَى جَمِيعِ هَذِهِ ٱلْبَسُوا ٱلْمَحَبَّةَ ٱلَّتِي هِيَ رِبَاطُ ٱلْكَمَالِ.",
        "وَلْيَمْلِكْ فِي قُلُوبِكُمْ سَلَامُ ٱللهِ ٱلَّذِي إِلَيْهِ دُعِيتُمْ فِي جَسَدٍ وَاحِدٍ، وَكُونُوا شَاكِرِينَ.",
        "ٱفْرَحُوا كُلَّ حِينٍ.",
        "صَلُّوا بِلَا ٱنْقِطَاعٍ.",
        "ٱشْكُرُوا فِي كُلِّ شَيْءٍ، لِأَنَّ هَذِهِ هِيَ مَشِيئَةُ ٱللهِ فِي ٱلْمَسِيحِ يَسُوعَ مِنْ جِهَتِكُمْ.",
        "لِأَنَّ ٱللهَ لَمْ يُعْطِنَا رُوحَ ٱلْفَشَلِ، بَلْ رُوحَ ٱلْقُوَّةِ وَٱلْمَحَبَّةِ وَٱلنُّصْحِ.",
        "فَلْنَتَقَدَّمْ بِثِقَةٍ إِلَى عَرْشِ ٱلنِّعْمَةِ لِكَيْ نَنَالَ رَحْمَةً وَنَجِدَ نِعْمَةً عَوْنًا فِي حِينِهِ.",
        "مُلْقِينَ كُلَّ هَمِّكُمْ عَلَيْهِ، لِأَنَّهُ هُوَ يَعْتَنِي بِكُمْ.",
        "وَمَنْ لَا يُحِبُّ لَمْ يَعْرِفِ ٱللهَ، لِأَنَّ ٱللهَ مَحَبَّةٌ.",
        "لِأَنَّهُ مِثْلُ ٱرْتِفَاعِ ٱلسَّمَاوَاتِ فَوْقَ ٱلْأَرْضِ قَوِيَتْ رَحْمَتُهُ عَلَى خَائِفِيهِ.",
        "اَلرَّبُّ حَنَّانٌ وَرَحِيمٌ، طَوِيلُ ٱلرُّوحِ وَكَثِيرُ ٱلرَّحْمَةِ.",
        "يَشْفِي ٱلْمُنْكَسِرِي ٱلْقُلُوبِ، وَيَجْبُرُ كَسْرَهُمْ.",
        "هَذَا هُوَ ٱلْيَوْمُ ٱلَّذِي صَنَعُهُ ٱلرَّبُّ، نَبْتَهِجُ وَنَفْرَحُ فِيهِ.",
        "كَثِيرَةٌ هِيَ بَلَايَا ٱلصِّدِّيقِ، وَمِنْ جَمِيعِهَا يُنَجِّيهِ ٱلرَّبُّ.",
        "رَبِّ ٱلْوَلَدَ فِي طَرِيقِهِ، فَمَتَى شَاخَ أَيْضًا لَا يَحِيدُ عَنْهُ.",
        "اَلْعِزُّ وَٱلْبَهَاءُ لِبَاسُهَا، وَتَضْحَكُ عَلَى ٱلزَّمَنِ ٱلْآتِي.",
        "هُوَذَا ٱللهُ خَلَاصِي فَأَطْمَئِنُّ وَلَا أَرْتَعِبُ، لِأَنَّ يَاهَ يَهْوَهَ قُوَّتِي وَتَرْنِيمَتِي وَقَدْ صَارَ لِي خَلَاصًا».",
        "ذُو ٱلرَّأْيِ ٱلْمُمَكَّنِ تَحْفَظُهُ سَالِمًا سَالِمًا، لِأَنَّهُ عَلَيْكَ مُتَوَكِّلٌ.",
        "تَوَكَّلُوا عَلَى ٱلرَّبِّ إِلَى ٱلْأَبَدِ، لِأَنَّ فِي يَاهَ ٱلرَّبِّ صَخْرَ ٱلدُّهُورِ.",
        "يُعْطِي ٱلْمُعْيِيَ قُدْرَةً، وَلِعَدِيمِ ٱلْقُوَّةِ يُكَثِّرُ شِدَّةً.",
        "لِأَنِّي أَنَا ٱلرَّبُّ إِلَهُكَ ٱلْمُمْسِكُ بِيَمِينِكَ، ٱلْقَائِلُ لَكَ: لَا تَخَفْ. أَنَا أُعِينُكَ.",
        "اُدْعُنِي فَأُجِيبَكَ وَأُخْبِرَكَ بِعَظَائِمَ وَعَوَائِصَ لَمْ تَعْرِفْهَا.",
        "إِنَّهُ مِنْ إِحْسَانَاتِ ٱلرَّبِّ أَنَّنَا لَمْ نَفْنَ، لِأَنَّ مَرَاحِمَهُ لَا تَزُولُ.",
        "«طُوبَى لِلْمَسَاكِينِ بِٱلرُّوحِ، لِأَنَّ لَهُمْ مَلَكُوتَ ٱلسَّمَاوَاتِ.",
        "طُوبَى لِلْحَزَانَى، لِأَنَّهُمْ يَتَعَزَّوْنَ.",
        "طُوبَى لِلْجِيَاعِ وَٱلْعِطَاشِ إِلَى ٱلْبِرِّ، لِأَنَّهُمْ يُشْبَعُونَ.",
        "طُوبَى لِلْأَنْقِيَاءِ ٱلْقَلْبِ، لِأَنَّهُمْ يُعَايِنُونَ ٱللهَ.",
        "فَلْيُضِئْ نُورُكُمْ هَكَذَا قُدَّامَ ٱلنَّاسِ، لِكَيْ يَرَوْا أَعْمَالَكُمُ ٱلْحَسَنَةَ، وَيُمَجِّدُوا أَبَاكُمُ ٱلَّذِي فِي ٱلسَّمَاوَاتِ.",
        "فَنَظَرَ إِلَيْهِمْ يَسُوعُ وَقَالَ لَهُمْ: «هَذَا عِنْدَ ٱلنَّاسِ غَيْرُ مُسْتَطَاعٍ، وَلَكِنْ عِنْدَ ٱللهِ كُلُّ شَيْءٍ مُسْتَطَاعٌ».",
        "فَقَالَ: «غَيْرُ ٱلْمُسْتَطَاعِ عِنْدَ ٱلنَّاسِ مُسْتَطَاعٌ عِنْدَ ٱللهِ».",
        "فَقَالَ يَسُوعُ لِلْيَهُودِ ٱلَّذِينَ آمَنُوا بِهِ: «إِنَّكُمْ إِنْ ثَبَتُّمْ فِي كَلَامِي فَبِالْحَقِيقَةِ تَكُونُونَ تَلَامِيذِي،",
        "وَمَهْمَا سَأَلْتُمْ بِٱسْمِي فَذَلِكَ أَفْعَلُهُ لِيَتَمَجَّدَ ٱلْآبُ بِٱلِٱبْنِ."
    ],
    "islam": [
        "اللَّهُمَّ إِنِّي أَسْأَلُكَ رِضَاكَ وَالْجَنَّةَ، وَأَعُوذُ بِكَ مِنْ سَخَطِكَ وَالنَّارِ.",
        "اللَّهُمَّ بَارِكْ لِي فِي رِزْقِي، وَوَسِّعْ عَلَيَّ مِنْ فَضْلِكَ.",
        "اللَّهُمَّ اغْفِرْ لِي ذُنُوبِي، وَارْحَمْنِي، وَاهْدِنِي إِلَى صِرَاطِكَ الْمُسْتَقِيمِ.",
        "اللَّهُمَّ اغْفِرْ لِوَالِدَيَّ، وَارْحَمْهُمَا كَمَا رَبَّيَانِي صَغِيرًا.",
        "اللَّهُمَّ عَافِنِي فِي بَدَنِي، وَسَمْعِي، وَبَصَرِي، وَاجْعَلْنِي مِنَ الشَّاكِرِينَ.",
        "اللَّهُمَّ اهْدِ قَلْبِي، وَسَدِّدْ لِسَانِي، وَأَصْلِحْ لِي شَأْنِي كُلَّهُ.",
        "اللَّهُمَّ ارْزُقْنِي صَبْرًا جَمِيلًا، وَفَرَجًا قَرِيبًا، وَيَقِينًا صَادِقًا.",
        "اللَّهُمَّ أَذْهِبْ عَنِّي الْهَمَّ وَالْحَزَنَ، وَأَبْدِلْنِي سَكِينَةً وَطُمَأْنِينَةً.",
        "اللَّهُمَّ اجْعَلْ قَلْبِي مُطْمَئِنًّا بِذِكْرِكَ، وَعَامِرًا بِحُبِّكَ وَطَاعَتِكَ.",
        "اللَّهُمَّ تَقَبَّلْ عَمَلِي، وَأَخْلِصْ نِيَّتِي، وَاجْعَلْهُ خَالِصًا لِوَجْهِكَ الْكَرِيمِ.",
        "اللَّهُمَّ ارْزُقْنِي حَلَالًا طَيِّبًا، وَقَنِّعْنِي بِمَا رَزَقْتَنِي، وَبَارِكْ لِي فِيهِ.",
        "اللَّهُمَّ اكْفِنِي بِحَلَالِكَ عَنْ حَرَامِكَ، وَأَغْنِنِي بِفَضْلِكَ عَمَّنْ سِوَاكَ.",
        "اللَّهُمَّ اجْعَلْ لِي مِنْ كُلِّ هَمٍّ فَرَجًا، وَمِنْ كُلِّ ضِيقٍ مَخْرَجًا، وَارْزُقْنِي مِنْ حَيْثُ لَا أَحْتَسِبُ.",
        "اللَّهُمَّ لَا تَكِلْنِي إِلَى نَفْسِي طَرْفَةَ عَيْنٍ، وَتَوَلَّنِي بِلُطْفِكَ وَرَحْمَتِكَ.",
        "اللَّهُمَّ إِنِّي أَسْأَلُكَ الْعَفْوَ وَالْعَافِيَةَ، وَالسَّلَامَةَ فِي الدِّينِ وَالدُّنْيَا وَالْآخِرَةِ.",
        "اللَّهُمَّ نَقِّ قَلْبِي مِنَ الرِّيَاءِ، وَعَمَلِي مِنَ الْخَطَأِ، وَلِسَانِي مِنَ الْكَذِبِ.",
        "اللَّهُمَّ زَيِّنْ قَلْبِي بِالْإِيمَانِ، وَحَبِّبْ إِلَيَّ الطَّاعَةَ، وَكَرِّهْ إِلَيَّ الْمَعْصِيَةَ.",
        "اللَّهُمَّ اجْعَلْنِي مِنَ التَّوَّابِينَ، وَاجْعَلْنِي مِنَ الْمُتَطَهِّرِينَ.",
        "اللَّهُمَّ ارْزُقْنِي لِسَانًا ذَاكِرًا، وَقَلْبًا خَاشِعًا، وَعَمَلًا صَالِحًا مُتَقَبَّلًا.",
        "اللَّهُمَّ ثَبِّتْنِي عَلَى الْحَقِّ، وَاصْرِفْ عَنِّي الْفِتَنَ مَا ظَهَرَ مِنْهَا وَمَا بَطَنَ.",
        "اللَّهُمَّ أَصْلِحْ لِي دِينِي وَدُنْيَايَ، وَاجْعَلِ الْآخِرَةَ خَيْرًا لِي وَمَآبًا.",
        "اللَّهُمَّ أَعِنِّي عَلَى ذِكْرِكَ وَشُكْرِكَ وَحُسْنِ عِبَادَتِكَ.",
        "اللَّهُمَّ إِنِّي أَسْأَلُكَ عِلْمًا نَافِعًا، وَرِزْقًا طَيِّبًا، وَعَمَلًا مُتَقَبَّلًا.",
        "اللَّهُمَّ افْتَحْ لِي أَبْوَابَ رَحْمَتِكَ، وَيَسِّرْ لِي أَبْوَابَ الْخَيْرِ.",
        "اللَّهُمَّ بَارِكْ لِي فِي وَقْتِي، وَأَعِنِّي عَلَى اسْتِغْلَالِهِ فِيمَا يُرْضِيكَ.",
        "اللَّهُمَّ اجْعَلْ غَدِي أَفْضَلَ مِنْ يَوْمِي، وَاجْعَلْ خَيْرَ أَيَّامِي يَوْمَ أَلْقَاكَ.",
        "اللَّهُمَّ احْفَظْنِي وَأَهْلِي مِنْ كُلِّ سُوءٍ، وَأَحِطْنَا بِرِعَايَتِكَ وَأَمَانِكَ.",
        "اللَّهُمَّ أَلِّفْ بَيْنَ قُلُوبِنَا، وَأَصْلِحْ ذَاتَ بَيْنِنَا، وَاهْدِنَا سُبُلَ السَّلَامِ.",
        "اللَّهُمَّ ارْزُقْنِي حُسْنَ الْخُلُقِ، وَطِيبَ الْكَلَامِ، وَسَلَامَةَ الصَّدْرِ.",
        "اللَّهُمَّ اجْعَلْنِي سَبَبًا لِلْخَيْرِ، وَاصْرِفْ بِي الشَّرَّ، وَانْفَعْ بِي عِبَادَكَ.",
        "اللَّهُمَّ اغْفِرْ لِلْمُؤْمِنِينَ وَالْمُؤْمِنَاتِ، وَارْحَمْ أَحْيَاءَهُمْ وَأَمْوَاتَهُمْ.",
        "اللَّهُمَّ ارْحَمْ ضَعْفِي، وَاجْبُرْ كَسْرِي، وَآمِنْ خَوْفِي، وَفَرِّجْ كَرْبِي.",
        "اللَّهُمَّ إِنِّي أَسْأَلُكَ رَحْمَةً تَغْنِينِي بِهَا عَنْ رَحْمَةِ مَنْ سِوَاكَ.",
        "اللَّهُمَّ اجْعَلْنِي رَاضِيًا بِقَضَائِكَ، مُطْمَئِنًّا بِحُكْمِكَ، حَامِدًا لِنِعْمَتِكَ.",
        "اللَّهُمَّ إِنِّي أَسْأَلُكَ خَيْرَ هَذَا الْيَوْمِ، وَأَعُوذُ بِكَ مِنْ شَرِّهِ وَشَرِّ مَا بَعْدَهُ.",
        "اللَّهُمَّ اجْعَلْنِي مِمَّنْ يَسْتَمِعُونَ الْقَوْلَ فَيَتَّبِعُونَ أَحْسَنَهُ.",
        "اللَّهُمَّ بَصِّرْنِي بِعُيُوبِي، وَأَلْهِمْنِي إِصْلَاحَهَا، وَلَا تَشْغَلْنِي بِعُيُوبِ النَّاسِ.",
        "اللَّهُمَّ طَهِّرْ قَلْبِي مِنَ الْحِقْدِ وَالْحَسَدِ، وَامْلَأْهُ رَحْمَةً وَمَحَبَّةً.",
        "اللَّهُمَّ اجْعَلْنِي لَيِّنًا فِي الْحَقِّ، حَكِيمًا فِي قَوْلِي، عَادِلًا فِي حُكْمِي.",
        "اللَّهُمَّ قَوِّ إِيمَانِي، وَزِدْنِي هُدًى، وَاجْعَلْنِي مِنْ عِبَادِكَ الصَّالِحِينَ.",
        "اللَّهُمَّ أَحْسِنْ خَاتِمَتِي، وَاجْعَلْ آخِرَ كَلَامِي مِنَ الدُّنْيَا شَهَادَةَ الْحَقِّ.",
        "اللَّهُمَّ أَدْخِلْنِي الْجَنَّةَ بِرَحْمَتِكَ، وَنَجِّنِي مِنَ النَّارِ بِعَفْوِكَ.",
        "اللَّهُمَّ اجْعَلْ قَبْرِي رَوْضَةً مِنْ رِيَاضِ الْجَنَّةِ، وَنَوِّرْهُ بِنُورِكَ.",
        "اللَّهُمَّ يَسِّرْ لِي أَمْرِي، وَاشْرَحْ لِي صَدْرِي، وَاحْلُلْ عُقْدَةً مِنْ لِسَانِي.",
        "اللَّهُمَّ أَلْهِمْنِي رُشْدِي، وَقِنِي شَرَّ نَفْسِي، وَوَفِّقْنِي لِمَا تُحِبُّ وَتَرْضَى.",
        "اللَّهُمَّ اجْعَلْنِي مِنَ الْمُحْسِنِينَ، وَأَحْسِنْ إِلَيَّ كَمَا أَحْسَنْتَ إِلَى عِبَادِكَ.",
        "اللَّهُمَّ ارْزُقْنِي صِدْقَ التَّوَكُّلِ عَلَيْكَ، وَحُسْنَ الظَّنِّ بِكَ، وَدَوَامَ الِافْتِقَارِ إِلَيْكَ.",
        "اللَّهُمَّ لَا تَحْرِمْنِي خَيْرَ مَا عِنْدَكَ بِشَرِّ مَا عِنْدِي، وَاغْفِرْ لِي وَتُبْ عَلَيَّ.",
        "اللَّهُمَّ اجْعَلْنِي مِنَ الصَّابِرِينَ عِنْدَ الْبَلَاءِ، وَالشَّاكِرِينَ عِنْدَ الرَّخَاءِ.",
        "اللَّهُمَّ بَدِّلْ خَوْفِي أَمْنًا، وَحُزْنِي فَرَحًا، وَضِيقِي سَعَةً مِنْ فَضْلِكَ.",
        "اللَّهُمَّ أَنْزِلْ عَلَى قَلْبِي سَكِينَةً، وَعَلَى رُوحِي طُمَأْنِينَةً، وَعَلَى أَيَّامِي بَرَكَةً.",
        "اللَّهُمَّ ارْزُقْنِي صُحْبَةً صَالِحَةً تُذَكِّرُنِي بِكَ، وَتُعِينُنِي عَلَى طَاعَتِكَ.",
        "اللَّهُمَّ اجْعَلْ بَيْتِي بَيْتَ مَوَدَّةٍ وَرَحْمَةٍ وَذِكْرٍ، وَأَبْعِدْ عَنَّا الشِّقَاقَ.",
        "اللَّهُمَّ بَارِكْ لِي فِي أَهْلِي وَأَوْلَادِي، وَاحْفَظْهُمْ مِنْ كُلِّ مَكْرُوهٍ.",
        "اللَّهُمَّ ارْزُقْنِي بَرَّ وَالِدَيَّ، وَاجْزِهِمَا عَنِّي خَيْرَ الْجَزَاءِ.",
        "اللَّهُمَّ اشْفِ مَرْضَانَا، وَارْحَمْ مَوْتَانَا، وَعَافِ مُبْتَلَانَا، وَفُكَّ أَسْرَ مَأْسُورِنَا.",
        "اللَّهُمَّ إِنِّي أَسْأَلُكَ شِفَاءً لَا يُغَادِرُ سَقَمًا، وَعَافِيَةً تَامَّةً وَدَائِمَةً.",
        "اللَّهُمَّ كُنْ لِلْمَظْلُومِينَ نَاصِرًا، وَلِلْمَكْرُوبِينَ فَرَجًا، وَلِلْمُحْتَاجِينَ عَوْنًا.",
        "اللَّهُمَّ اجْمَعْ كَلِمَةَ الْمُسْلِمِينَ عَلَى الْحَقِّ، وَأَصْلِحْ أَحْوَالَهُمْ وَارْزُقْهُمُ السَّلَامَ.",
        "اللَّهُمَّ احْفَظْ بِلَادَنَا وَبِلَادَ الْمُسْلِمِينَ، وَادْفَعْ عَنَّا الْفِتَنَ وَالْحُرُوبَ.",
        "اللَّهُمَّ أَطْعِمْ جَائِعَنَا، وَاكْسُ عَارِيَنَا، وَارْحَمْ فَقِيرَنَا، وَأَغْنِ مُحْتَاجَنَا.",
        "اللَّهُمَّ اجْعَلْنِي مِمَّنْ يَعْفُونَ عَمَّنْ ظَلَمَهُمْ، وَيَصِلُونَ مَنْ قَطَعَهُمْ، وَيُحْسِنُونَ إِلَى مَنْ أَسَاءَ.",
        "اللَّهُمَّ أَعِذْنِي مِنْ شَرِّ نَفْسِي، وَمِنْ شَرِّ الشَّيْطَانِ، وَمِنْ كُلِّ سُوءٍ.",
        "اللَّهُمَّ إِنِّي أَعُوذُ بِكَ مِنَ الْهَمِّ وَالْحَزَنِ، وَالْعَجْزِ وَالْكَسَلِ، وَضَلَعِ الدَّيْنِ وَغَلَبَةِ الرِّجَالِ.",
        "اللَّهُمَّ أَعِذْنِي مِنْ قَلْبٍ لَا يَخْشَعُ، وَعَيْنٍ لَا تَدْمَعُ، وَدُعَاءٍ لَا يُسْمَعُ.",
        "اللَّهُمَّ احْفَظْنِي مِنْ فِتْنَةِ الدُّنْيَا، وَزَيِّنْ لِي طَاعَتَكَ، وَهَوِّنْ عَلَيَّ مَشَقَّةَ الْخَيْرِ.",
        "اللَّهُمَّ اجْعَلْنِي مِنَ الْمُتَحَابِّينَ فِيكَ، وَالْمُتَنَاصِحِينَ لِوَجْهِكَ، وَالْمُتَعَاوِنِينَ عَلَى الْبِرِّ.",
        "اللَّهُمَّ أَصْلِحْ لِي مَا بَيْنِي وَبَيْنَكَ، وَأَصْلِحْ لِي مَا بَيْنِي وَبَيْنَ النَّاسِ.",
        "اللَّهُمَّ ارْزُقْنِي حِكْمَةً فِي قَوْلِي، وَبَصِيرَةً فِي أَمْرِي، وَإِخْلَاصًا فِي عَمَلِي.",
        "اللَّهُمَّ اجْعَلْنِي شَاكِرًا لِنِعَمِكَ، حَافِظًا لِحُدُودِكَ، مُقْبِلًا عَلَى طَاعَتِكَ.",
        "اللَّهُمَّ اكْتُبْ لِي الْخَيْرَ حَيْثُ كَانَ، ثُمَّ ارْضِنِي بِهِ وَبَارِكْ لِي فِيهِ.",
        "اللَّهُمَّ لَا تَجْعَلِ الدُّنْيَا أَكْبَرَ هَمِّنَا، وَلَا مَبْلَغَ عِلْمِنَا، وَاجْعَلِ الْآخِرَةَ هَمَّنَا.",
        "اللَّهُمَّ اجْعَلْنِي أَكْثَرَ ذِكْرًا لَكَ، وَأَكْثَرَ شُكْرًا لَكَ، وَأَحْسَنَ عِبَادَةً لَكَ.",
        "اللَّهُمَّ إِنِّي أَسْأَلُكَ الثَّبَاتَ فِي الْأَمْرِ، وَالْعَزِيمَةَ عَلَى الرُّشْدِ، وَحُسْنَ الْخَاتِمَةِ.",
        "اللَّهُمَّ ارْزُقْنِي تَوْبَةً نَصُوحًا، وَقَلْبًا مُنِيبًا، وَعَمَلًا يَرْفَعُ دَرَجَتِي عِنْدَكَ.",
        "اللَّهُمَّ اغْسِلْ خَطَايَايَ بِالْمَاءِ وَالثَّلْجِ وَالْبَرَدِ، وَنَقِّنِي مِنَ الذُّنُوبِ.",
        "اللَّهُمَّ أَعِنِّي عَلَى غَضِّ بَصَرِي، وَحِفْظِ لِسَانِي، وَصِيَانَةِ قَلْبِي.",
        "اللَّهُمَّ اجْعَلْنِي مِفْتَاحًا لِلْخَيْرِ، مِغْلَاقًا لِلشَّرِّ، مُبَارَكًا أَيْنَمَا كُنْتُ.",
        "اللَّهُمَّ اجْعَلْ مَا أَخْفَيْتُهُ مِنَ الْعَمَلِ أَصْلَحَ مِمَّا أَظْهَرْتُ، وَاغْفِرْ تَقْصِيرِي.",
        "اللَّهُمَّ بَارِكْ فِي سَعْيِي، وَوَفِّقْنِي فِي عَمَلِي، وَافْتَحْ لِي أَبْوَابَ الرِّزْقِ الْحَلَالِ.",
        "اللَّهُمَّ أَلْهِمْنِي الْقَوْلَ السَّدِيدَ، وَالْعَمَلَ الرَّشِيدَ، وَالْقَصْدَ الْحَمِيدَ.",
        "اللَّهُمَّ إِنِّي أَسْأَلُكَ رِزْقًا وَاسِعًا، وَقَلْبًا قَانِعًا، وَعَيْشًا هَنِيئًا.",
        "اللَّهُمَّ صَرِّفْ عَنِّي كُلَّ مَا يُبْعِدُنِي عَنْكَ، وَقَرِّبْنِي إِلَيْكَ بِمَا تُحِبُّ.",
        "اللَّهُمَّ اجْعَلْنِي أَرْجُو رَحْمَتَكَ، وَأَخْشَى عَذَابَكَ، وَأُحْسِنُ الظَّنَّ بِكَ.",
        "اللَّهُمَّ أَكْرِمْنِي بِحُبِّكَ، وَحُبِّ مَنْ يُحِبُّكَ، وَحُبِّ عَمَلٍ يُقَرِّبُنِي إِلَى حُبِّكَ.",
        "اللَّهُمَّ اجْعَلْنِي مِنْ أَهْلِ الْقُرْآنِ، وَارْزُقْنِي تِلَاوَتَهُ وَتَدَبُّرَهُ وَالْعَمَلَ بِهِ.",
        "اللَّهُمَّ نَوِّرْ قَلْبِي بِالْإِيمَانِ، وَزَيِّنْ حَيَاتِي بِالْقُرْآنِ، وَاجْعَلْهُ شَفِيعًا لِي.",
        "اللَّهُمَّ أَعِذْنِي مِنْ عَذَابِ الْقَبْرِ، وَمِنْ فِتْنَةِ الْمَحْيَا وَالْمَمَاتِ، وَمِنْ فِتْنَةِ الْمَسِيحِ الدَّجَّالِ.",
        "اللَّهُمَّ إِنِّي أَسْأَلُكَ الْهُدَى وَالتُّقَى، وَالْعَفَافَ وَالْغِنَى.",
        "اللَّهُمَّ اهْدِنِي وَسَدِّدْنِي، وَاجْعَلْ هِدَايَتِي سَبَبًا لِصَلَاحِ أَمْرِي.",
        "اللَّهُمَّ ارْزُقْنِي قَلْبًا سَلِيمًا، وَصَدْرًا وَاسِعًا، وَنَفْسًا رَاضِيَةً.",
        "اللَّهُمَّ اجْعَلْنِي أَمِينًا فِي عَمَلِي، صَادِقًا فِي وَعْدِي، وَفِيًّا فِي عَهْدِي.",
        "اللَّهُمَّ أَصْلِحْ أَحْوَالَنَا، وَاجْمَعْنَا عَلَى الْمَوَدَّةِ، وَاصْرِفْ عَنَّا الْخُصُومَةَ وَالْفُرْقَةَ.",
        "اللَّهُمَّ اجْعَلْنِي عَوْنًا لِمَنْ احْتَاجَ إِلَيَّ، وَرَحْمَةً لِمَنْ ضَعُفَ، وَنُورًا لِمَنْ اهْتَدَى.",
        "اللَّهُمَّ ارْزُقْنِي قُوَّةً عَلَى الطَّاعَةِ، وَصَبْرًا عَنِ الْمَعْصِيَةِ، وَشُكْرًا عِنْدَ النِّعْمَةِ.",
        "اللَّهُمَّ اجْعَلْنِي أُحِبُّ لِلنَّاسِ مَا أُحِبُّ لِنَفْسِي، وَأَكْرَهُ لَهُمْ مَا أَكْرَهُ لَهَا.",
        "اللَّهُمَّ لَا تَجْعَلْ فِي قَلْبِي غِلًّا لِلَّذِينَ آمَنُوا، وَارْزُقْنِي صَفَاءَ النَّفْسِ.",
        "اللَّهُمَّ احْفَظْنِي مِنَ الْكِبْرِ وَالْعُجْبِ، وَارْزُقْنِي تَوَاضُعًا وَإِخْلَاصًا.",
        "اللَّهُمَّ اجْعَلْنِي مُبَادِرًا إِلَى الْخَيْرِ، سَرِيعًا إِلَى التَّوْبَةِ، بَعِيدًا عَنِ الْغَفْلَةِ.",
        "اللَّهُمَّ إِنِّي أَسْأَلُكَ فَرَحًا لَا يَزُولُ، وَرَاحَةً لَا تَنْقَطِعُ، وَقُرْبًا مِنْكَ دَائِمًا."
    ]
}

def normalize_live_bio_religion(religion):
    value = str(religion or "").strip().lower()
    aliases = {
        "مسلم": "islam", "الإسلام": "islam", "اسلام": "islam",
        "مسيحي": "christian", "المسيحية": "christian",
    }
    value = aliases.get(value, value)
    return value if value in LIVE_BIO_NAMES else ""

def bio_verses_for(religion):
    religion = normalize_live_bio_religion(religion)
    return [str(item).strip() for item in LIVE_BIO_DEFAULTS.get(religion, [])
            if str(item).strip() and len(str(item).strip()) <= 140]


LIVE_BIO_INTERVAL_CHOICES = {
    15: "15 دقيقة", 30: "30 دقيقة", 60: "ساعة", 180: "3 ساعات",
    360: "6 ساعات", 720: "12 ساعة", 1440: "24 ساعة",
}


async def get_live_bio_data(owner_id):
    await ensure_account_settings(owner_id)
    conn = await db()
    row = await fetchone(
        conn,
        "SELECT live_bio_enabled, live_bio_religion, live_bio_verses, live_bio_custom_verses, "
        "live_bio_custom_texts, live_bio_mode, live_bio_interval_minutes, "
        "live_bio_custom_interval_minutes, live_bio_religious_interval_minutes, "
        "live_bio_last_updated, live_bio_index "
        "FROM settings WHERE owner_id=?",
        (owner_id,),
    )
    await conn.close()
    if not row:
        return {"enabled": False, "religion": "", "verses": [], "religious_verses": [],
                "custom_verses": [], "custom_by_religion": {}, "custom_texts": [],
                "mode": "custom", "interval_minutes": 360,
                "custom_interval_minutes": 360, "religious_interval_minutes": 360,
                "last_updated": 0, "index": 0}

    religion = normalize_live_bio_religion(row["live_bio_religion"])
    try:
        custom_by_religion = json.loads(row["live_bio_custom_verses"] or "{}")
    except (TypeError, ValueError, json.JSONDecodeError):
        custom_by_religion = {}
    if not isinstance(custom_by_religion, dict):
        custom_by_religion = {}
    custom_by_religion = {
        key: [str(v).strip() for v in custom_by_religion.get(key, [])
              if str(v).strip() and len(str(v).strip()) <= 140]
        for key in LIVE_BIO_NAMES
        if isinstance(custom_by_religion.get(key, []), list)
    }
    custom_verses = list(custom_by_religion.get(religion, []))
    religious_verses = bio_verses_for(religion)
    try:
        custom_texts = json.loads(row["live_bio_custom_texts"] or "[]")
    except (TypeError, ValueError, json.JSONDecodeError):
        custom_texts = []
    if not isinstance(custom_texts, list):
        custom_texts = []
    custom_texts = [str(v).strip() for v in custom_texts if str(v).strip() and len(str(v).strip()) <= 140]
    mode = row["live_bio_mode"] if row["live_bio_mode"] in ("custom", "religious") else "custom"
    try:
        interval_minutes = int(row["live_bio_interval_minutes"] or 360)
    except (TypeError, ValueError):
        interval_minutes = 360
    try:
        custom_interval_minutes = int(row["live_bio_custom_interval_minutes"] or interval_minutes)
    except (TypeError, ValueError):
        custom_interval_minutes = interval_minutes
    try:
        religious_interval_minutes = int(row["live_bio_religious_interval_minutes"] or interval_minutes)
    except (TypeError, ValueError):
        religious_interval_minutes = interval_minutes
    return {
        "enabled": bool(row["live_bio_enabled"]), "religion": religion,
        "verses": religious_verses, "religious_verses": religious_verses,
        "custom_verses": custom_verses, "custom_by_religion": custom_by_religion,
        "custom_texts": custom_texts, "mode": mode,
        "interval_minutes": religious_interval_minutes if mode == "religious" else custom_interval_minutes,
        "custom_interval_minutes": custom_interval_minutes,
        "religious_interval_minutes": religious_interval_minutes,
        "last_updated": int(row["live_bio_last_updated"] or 0),
        "index": int(row["live_bio_index"] or 0),
    }

# الترخيص بواسطه: @TopVeGa
# العلامة التجارية: VEGA & SOUND 
# حقوق الطبع والنشر: © 2015 - 2025
async def set_live_bio_data(owner_id, *, enabled=None, religion=None, custom_by_religion=None,
                            custom_texts=None, mode=None, interval_minutes=None, interval_mode=None,
                            last_updated=None, index=None):
    await ensure_account_settings(owner_id)
    conn = await db()
    values = []
    assignments = []
    if enabled is not None:
        assignments.append("live_bio_enabled=?"); values.append(int(bool(enabled)))
    if religion is not None:
        assignments.append("live_bio_religion=?"); values.append(religion)
    if custom_by_religion is not None:
        assignments.append("live_bio_custom_verses=?")
        values.append(json.dumps(custom_by_religion, ensure_ascii=False))
    if custom_texts is not None:
        assignments.append("live_bio_custom_texts=?")
        values.append(json.dumps(custom_texts, ensure_ascii=False))
    if mode is not None:
        assignments.extend(["live_bio_mode=?", "live_bio_mode_migrated=1"])
        values.append(mode)
    if interval_minutes is not None:
        interval_column = "live_bio_religious_interval_minutes" if interval_mode == "religious" else "live_bio_custom_interval_minutes"
        assignments.append(f"{interval_column}=?"); values.append(int(interval_minutes))
        assignments.append("live_bio_interval_minutes=?"); values.append(int(interval_minutes))
    if last_updated is not None:
        assignments.append("live_bio_last_updated=?"); values.append(int(last_updated))
    if index is not None:
        assignments.append("live_bio_index=?"); values.append(int(index))
    if assignments:
        values.append(owner_id)
        await conn.execute(f"UPDATE settings SET {', '.join(assignments)} WHERE owner_id=?", values)
        await conn.commit()
    await conn.close()

# الترخيص بواسطه: @TopVeGa
# العلامة التجارية: VEGA & SOUND 
# حقوق الطبع والنشر: © 2015 - 2025
def live_bio_keyboard(data):
    enabled = data["enabled"]
    mode = data["mode"]
    if enabled and mode == "custom":
        toggle_label, toggle_style = "تعطيل البايو", "danger"
    elif enabled:
        toggle_label, toggle_style = "استخدام البايو العادي", "primary"
    elif mode == "custom":
        toggle_label, toggle_style = "تفعيل البايو", "success"
    else:
        toggle_label, toggle_style = "تفعيل البايو العادي", "success"
    rows = [
        [InlineKeyboardButton(text=toggle_label, callback_data="live_bio_toggle", style=toggle_style, icon_custom_emoji_id="6206110936789423908" if enabled else "6206479140040743133")],
        [InlineKeyboardButton(text="إضافة بايو", callback_data="live_bio_add", style="primary", icon_custom_emoji_id="5886473311637999700"), InlineKeyboardButton(text="حذف بايو", callback_data="live_bio_delete", style="danger", icon_custom_emoji_id="5879896690210639947")],
        [InlineKeyboardButton(text="عرض الكل", callback_data="live_bio_list", style="primary", icon_custom_emoji_id="6037397706505195857")],
        [InlineKeyboardButton(text=f"ضبط مدة التغيير ({LIVE_BIO_INTERVAL_CHOICES.get(data['custom_interval_minutes'], str(data['custom_interval_minutes']) + ' دقيقة')})", callback_data="live_bio_duration_custom", style="primary", icon_custom_emoji_id="5850317551090800862")],
        [InlineKeyboardButton(text="بايو ديني", callback_data="live_bio_religious", style="primary", icon_custom_emoji_id="5769248574499983619")],
        [InlineKeyboardButton(text="رجوع", callback_data="home", style="danger", icon_custom_emoji_id="5445365692004071819")],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def religious_bio_keyboard(data):
    religion = data["religion"]
    if religion not in LIVE_BIO_NAMES:
        return religious_bio_choice_keyboard("live_bio")
    enabled_here = data["enabled"] and data["mode"] == "religious"
    if enabled_here:
        toggle_label, toggle_style = "تعطيل البايو الديني", "danger"
    elif data["enabled"]:
        toggle_label, toggle_style = "استخدام البايو الديني", "primary"
    else:
        toggle_label, toggle_style = "تفعيل البايو الديني", "success"
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=toggle_label, callback_data="live_bio_religious_toggle", style=toggle_style, icon_custom_emoji_id="5769248574499983619")],
        [InlineKeyboardButton(text="تغيير الديانة", callback_data="live_bio_change", style="primary", icon_custom_emoji_id="5233557335397389550")],
        [InlineKeyboardButton(text=f"ضبط مدة التغيير ({LIVE_BIO_INTERVAL_CHOICES.get(data['religious_interval_minutes'], str(data['religious_interval_minutes']) + ' دقيقة')})", callback_data="live_bio_duration_religious", style="primary", icon_custom_emoji_id="5850317551090800862")],
        [InlineKeyboardButton(text="رجوع", callback_data="live_bio", style="danger", icon_custom_emoji_id="5445365692004071819")],
    ])

# الترخيص بواسطه: @TopVeGa
# العلامة التجارية: VEGA & SOUND 
# حقوق الطبع والنشر: © 2015 - 2025
def religious_bio_choice_keyboard(back_callback):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="مسلم", callback_data="live_bio_religion_islam", style="primary", icon_custom_emoji_id=LIVE_BIO_EMOJIS["islam"]),
         InlineKeyboardButton(text="مسيحي", callback_data="live_bio_religion_christian", style="primary", icon_custom_emoji_id=LIVE_BIO_EMOJIS["christian"])],
        [InlineKeyboardButton(text="رجوع", callback_data=back_callback, style="danger", icon_custom_emoji_id="5445365692004071819")],
    ])


async def render_live_bio(call, owner_id=None):
    owner_id = owner_id or await settings_owner(call.from_user.id)
    data = await get_live_bio_data(owner_id)
    mode_name = "البايو العادي" if data["mode"] == "custom" else f"البايو الديني — {LIVE_BIO_NAMES.get(data['religion'], 'لم تُحدد الديانة')}"
    text = (
        "<tg-emoji emoji-id='5769248574499983619'>✍️</tg-emoji> <b>البايو الحي</b>\n\n"
        f"الحالة: <b>{'مفعّل' if data['enabled'] else 'معطّل'}</b>\n"
        f"النوع الحالي: <b>{html.escape(mode_name)}</b>\n"
        f"البايوهات العادية المحفوظة: <b>{len(data['custom_texts'])}</b>\n"
        f"مدة تغيير البايو العادي: <b>{LIVE_BIO_INTERVAL_CHOICES.get(data['custom_interval_minutes'], str(data['custom_interval_minutes']) + ' دقيقة')}</b>"
    )
    await call.message.edit_text(text, reply_markup=live_bio_keyboard(data), parse_mode="HTML")


async def render_religious_bio(call, owner_id=None):
    owner_id = owner_id or await settings_owner(call.from_user.id)
    data = await get_live_bio_data(owner_id)
    if data["religion"] in LIVE_BIO_NAMES:
        text = (
            f"<b>البايو الديني — {LIVE_BIO_NAMES[data['religion']]}</b>\n\n"
            f"الحالة: <b>{'مفعّل' if data['enabled'] and data['mode'] == 'religious' else 'غير مفعّل'}</b>\n"
            f"النصوص الجاهزة: <b>{len(data['religious_verses'])}</b>\n"
            f"مدة التغيير: <b>{LIVE_BIO_INTERVAL_CHOICES.get(data['religious_interval_minutes'], str(data['religious_interval_minutes']) + ' دقيقة')}</b>\n\n"
            "البايو الديني جاهز؛ تقدر تفعّله أو تغيّر الديانة."
        )
    else:
        text = "<b>البايو الديني</b>\n\nاختار: مسلم أم مسيحي؟"
    await call.message.edit_text(text, reply_markup=religious_bio_keyboard(data), parse_mode="HTML")


async def live_bio_content(data, mode=None):
    mode = mode or data["mode"]
    if mode == "religious":
        if data["religion"] not in LIVE_BIO_NAMES:
            return []
        return data["religious_verses"]
    return data["custom_texts"]


async def get_editable_bio_connection(bot, owner_id):
    conn = await db()
    rows = await conn.execute_fetchall(
        "SELECT connection_id FROM business WHERE user_id=? AND enabled=1 ORDER BY can_edit_bio DESC",
        (owner_id,),
    )
    await conn.close()
    for row in rows:
        try:
            current = await refresh_business_connection(bot, row["connection_id"])
            rights = current.rights
            if current.is_enabled and rights and getattr(rights, "can_edit_bio", False):
                return row["connection_id"]
        except Exception:
            logger.exception("Could not refresh business bio rights for owner %s", owner_id)
    return None
# الترخيص بواسطه: @TopVeGa
# العلامة التجارية: VEGA & SOUND 
# حقوق الطبع والنشر: © 2015 - 2025

def telegram_bio_limit(text):
    text = unicodedata.normalize("NFKC", str(text or "").strip())
    text = " ".join(ch for ch in text.split())
    result = []
    units = 0
    for ch in text:
        size = len(ch.encode("utf-16-le")) // 2
        if units + size > 140:
            break
        result.append(ch)
        units += size
    return "".join(result)

async def set_business_bio(bot, connection_id, bio):
    bio_text = telegram_bio_limit(bio)
    try:
        result = await bot.set_business_account_bio(
            business_connection_id=connection_id, bio=bio_text
        )
        return bool(result)
    except Exception:
        plain_text = telegram_bio_limit("".join(
            ch for ch in bio_text if unicodedata.category(ch) != "Mn"
        ))
        if plain_text and plain_text != bio_text:
            try:
                result = await bot.set_business_account_bio(
                    business_connection_id=connection_id, bio=plain_text
                )
                return bool(result)
            except Exception:
                logger.exception("Failed to update business account bio after Arabic fallback")
        else:
            logger.exception("Failed to update business account bio")
        return False


async def apply_live_bio(bot, owner_id, advance=False, connection_id=None):
    data = await get_live_bio_data(owner_id)
    items = await live_bio_content(data)
    if not data["enabled"] or not items:
        return False
    if connection_id is None:
        connection_id = await get_editable_bio_connection(bot, owner_id)
    if not connection_id:
        return False
    index = data["index"] % len(items)
    if await set_business_bio(bot, connection_id, items[index]):
        now = int(datetime.now(timezone.utc).timestamp())
        await set_live_bio_data(owner_id,
                                index=(index + 1) % len(items) if advance else index,
                                last_updated=now)
        return True
    return False


async def _toggle_live_bio(call, target_mode):
    owner = await settings_owner(call.from_user.id)
    data = await get_live_bio_data(owner)
    if data["enabled"] and data["mode"] == target_mode:
        await set_live_bio_data(owner, enabled=False)
        connection_id = await get_editable_bio_connection(call.bot, owner)
        cleared = bool(connection_id and await set_business_bio(call.bot, connection_id, ""))
        if target_mode == "religious":
            await render_religious_bio(call, owner)
        else:
            await render_live_bio(call, owner)
        if cleared:
            await call.answer("تم تعطيل البايو ومسح النص الحالي.")
        else:
            await call.answer("تم إيقاف التغيير، لكن تعذر مسح البايو. تأكد من صلاحية can_edit_bio.", show_alert=True)
        return

    items = await live_bio_content(data, target_mode)
    if target_mode == "religious" and data["religion"] not in LIVE_BIO_NAMES:
        await render_religious_bio(call, owner)
        await call.answer("اختار مسلم أو مسيحي أولاً.", show_alert=True)
        return
    if not items:
        await call.answer("أضف بايو واحدًا على الأقل أولاً.", show_alert=True)
        return
    connection_id = await get_editable_bio_connection(call.bot, owner)
    if not connection_id:
        await call.answer("لا يوجد اتصال Business بصلاحية تعديل البايو. فعّل can_edit_bio.", show_alert=True)
        return
    await set_live_bio_data(owner, mode=target_mode, enabled=True, index=0, last_updated=0)
    applied = await apply_live_bio(call.bot, owner, advance=True, connection_id=connection_id)
    if not applied:
        await set_live_bio_data(owner, mode=data["mode"], enabled=data["enabled"], index=data["index"], last_updated=data["last_updated"])
        await call.answer("تعذر تحديث البايو؛ لم يتم تغيير الوضع.", show_alert=True)
        return
    if target_mode == "religious":
        await render_religious_bio(call, owner)
    else:
        await render_live_bio(call, owner)
    await call.answer("تم تفعيل البايو وتحديثه فورًا.")


@router.callback_query(F.data == "live_bio")
async def live_bio(call: CallbackQuery):
    if not await is_admin(call.from_user.id):
        return
    await render_live_bio(call)
    await call.answer()


@router.callback_query(F.data == "live_bio_toggle")
async def live_bio_toggle(call: CallbackQuery):
    if not await is_admin(call.from_user.id):
        return
    await _toggle_live_bio(call, "custom")


@router.callback_query(F.data == "live_bio_religious")
async def live_bio_religious(call: CallbackQuery):
    if not await is_admin(call.from_user.id):
        return
    await render_religious_bio(call)
    await call.answer()


@router.callback_query(F.data == "live_bio_change")
async def live_bio_change(call: CallbackQuery):
    if not await is_admin(call.from_user.id):
        return
    await call.message.edit_text(
        "اختار الديانة الجديدة للبايو الديني:",
        reply_markup=religious_bio_choice_keyboard("live_bio_religious"),
    )
    await call.answer()

# الترخيص بواسطه: @TopVeGa
# العلامة التجارية: VEGA & SOUND 
# حقوق الطبع والنشر: © 2015 - 2025

@router.callback_query(F.data == "live_bio_religious_toggle")
async def live_bio_religious_toggle(call: CallbackQuery):
    if not await is_admin(call.from_user.id):
        return
    await _toggle_live_bio(call, "religious")


@router.callback_query(F.data.startswith("live_bio_religion_"))
async def live_bio_choose_religion(call: CallbackQuery):
    if not await is_admin(call.from_user.id):
        return
    religion = call.data.removeprefix("live_bio_religion_")
    if religion not in LIVE_BIO_NAMES:
        await call.answer("اختيار غير صالح.", show_alert=True); return
    owner = await settings_owner(call.from_user.id)
    data = await get_live_bio_data(owner)
    await set_live_bio_data(owner, religion=religion, mode="religious", index=0, last_updated=0)
    updated = True
    if data["enabled"]:
        updated = await apply_live_bio(call.bot, owner, advance=True)
        if not updated:
            await set_live_bio_data(
                owner,
                religion=data["religion"],
                mode=data["mode"],
                index=data["index"],
                last_updated=data["last_updated"],
            )
    await render_religious_bio(call, owner)
    if data["enabled"] and not updated:
        await call.answer("لم أستطع تحديث البايو الآن؛ تحقق من اتصال Business وصلاحية تعديل البايو.", show_alert=True)
    elif data["enabled"]:
        await call.answer(f"تم اختيار {LIVE_BIO_NAMES[religion]} وتحديث البايو فورًا.")
    else:
        await call.answer(f"تم اختيار {LIVE_BIO_NAMES[religion]}.")


@router.callback_query(F.data == "live_bio_add")
async def live_bio_add(call: CallbackQuery, state: FSMContext):
    if not await is_admin(call.from_user.id):
        return
    await state.update_data(bio_kind="custom")
    await state.set_state(LiveBioSG.add_verse)
    await call.message.edit_text("أرسل نص البايو العادي (بحد أقصى 140 حرفًا).", reply_markup=cancel_kb())
    await call.answer()


@router.callback_query(F.data == "live_bio_religious_add")
async def live_bio_religious_add(call: CallbackQuery, state: FSMContext):
    if not await is_admin(call.from_user.id):
        return
    await render_religious_bio(call)
    await call.answer("النصوص الدينية جاهزة؛ من هنا التفعيل أو تغيير الديانة فقط.", show_alert=True)


@router.message(LiveBioSG.add_verse)
async def live_bio_add_save(message: Message, state: FSMContext):
    if not await is_admin(message.from_user.id):
        return
    value = (message.text or "").strip()
    if not value or len(value) > 140:
        await message.answer("أرسل نصًا صحيحًا لا يتجاوز 140 حرفًا.")
        return
    state_data = await state.get_data()
    kind = state_data.get("bio_kind", "custom")
    if kind == "religious":
        await state.clear()
        await message.answer("النصوص الدينية جاهزة في قسم البايو الديني ولا تُضاف يدويًا.", reply_markup=back_kb("live_bio_religious"))
        return
    owner = await settings_owner(message.from_user.id)
    data = await get_live_bio_data(owner)
    if value in data["custom_texts"]:
        await state.clear(); await message.answer("البايو موجود بالفعل.", reply_markup=back_kb("live_bio")); return
    custom_texts = list(data["custom_texts"]) + [value]
    new_index = len(custom_texts) - 1
    await set_live_bio_data(owner, custom_texts=custom_texts, mode="custom", index=new_index, last_updated=0)
    return_to = "live_bio"
    active_in_kind = data["enabled"]
    await state.clear()
    applied = True
    if active_in_kind:
        applied = await apply_live_bio(message.bot, owner, advance=False)
    confirmation = "تمت إضافة النص للحساب."
    if active_in_kind:
        confirmation += "\n" + ("وتم تطبيقه فورًا." if applied else "تعذر تطبيقه الآن؛ راجع صلاحية تعديل البايو.")
    await message.answer(confirmation, reply_markup=back_kb(return_to))
# الترخيص بواسطه: @TopVeGa
# العلامة التجارية: VEGA & SOUND 
# حقوق الطبع والنشر: © 2015 - 2025

async def render_bio_text_list(call, owner_id, kind="custom", page=0):
    data = await get_live_bio_data(owner_id)
    items = data["custom_texts"] if kind == "custom" else data["religious_verses"]
    return_to = "live_bio" if kind == "custom" else "live_bio_religious"
    title = "البايوهات المحفوظة" if kind == "custom" else ("آيات الكتاب المقدس" if data["religion"] == "christian" else "الأدعية الإسلامية")
    if not items:
        await call.message.edit_text("لا توجد نصوص محفوظة.", reply_markup=back_kb(return_to))
        return
    per_page = 5
    pages = (len(items) + per_page - 1) // per_page
    page = max(0, min(int(page), pages - 1))
    text = f"<b>{title}</b> — {page + 1}/{pages}\n\n" + "\n\n".join(html.escape(item, quote=False) for item in items[page*per_page:(page+1)*per_page])
    prefix = "live_bio_regular_list_page_" if kind == "custom" else "live_bio_religious_list_page_"
    rows = []
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(text="السابق", callback_data=f"{prefix}{page-1}", style="primary"))
    if page + 1 < pages:
        nav.append(InlineKeyboardButton(text="التالي", callback_data=f"{prefix}{page+1}", style="primary"))
    if nav:
        rows.append(nav)
    rows.append([InlineKeyboardButton(text="رجوع", callback_data=return_to, style="danger", icon_custom_emoji_id="5445365692004071819")])
    await call.message.edit_text(text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows), parse_mode="HTML")


async def render_bio_delete_list(call, owner_id, kind="custom", page=0):
    data = await get_live_bio_data(owner_id)
    items = data["custom_texts"] if kind == "custom" else data["custom_verses"]
    return_to = "live_bio" if kind == "custom" else "live_bio_religious"
    if not items:
        message = "لا توجد بايوهات أضفتها لحذفها." if kind == "custom" else "لا توجد إضافات دينية لهذا الحساب لحذفها. النصوص الافتراضية تبقى متاحة."
        await call.message.edit_text(message, reply_markup=back_kb(return_to))
        return
    per_page = 8
    pages = (len(items) + per_page - 1) // per_page
    page = max(0, min(int(page), pages - 1))
    start = page * per_page
    del_prefix = "live_bio_regular_del_" if kind == "custom" else "live_bio_religious_del_"
    page_prefix = "live_bio_regular_delete_page_" if kind == "custom" else "live_bio_religious_delete_page_"
    rows = [[InlineKeyboardButton(text=item[:45], callback_data=f"{del_prefix}{start+i}", style="danger", icon_custom_emoji_id="5879896690210639947")] for i, item in enumerate(items[start:start+per_page])]
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(text="السابق", callback_data=f"{page_prefix}{page-1}", style="primary"))
    if page + 1 < pages:
        nav.append(InlineKeyboardButton(text="التالي", callback_data=f"{page_prefix}{page+1}", style="primary"))
    if nav:
        rows.append(nav)
    rows.append([InlineKeyboardButton(text="رجوع", callback_data=return_to, style="danger", icon_custom_emoji_id="5445365692004071819")])
    await call.message.edit_text(f"اختر النص الذي تريد حذفه ({page+1}/{pages}):", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@router.callback_query(F.data == "live_bio_list")
async def live_bio_list(call: CallbackQuery):
    if not await is_admin(call.from_user.id): return
    await render_bio_text_list(call, await settings_owner(call.from_user.id), "custom", 0)
    await call.answer()


@router.callback_query(F.data.startswith("live_bio_regular_list_page_"))
async def live_bio_regular_list_page(call: CallbackQuery):
    if not await is_admin(call.from_user.id): return
    await render_bio_text_list(call, await settings_owner(call.from_user.id), "custom", int(call.data.rsplit("_", 1)[-1]))
    await call.answer()


@router.callback_query(F.data == "live_bio_religious_list")
async def live_bio_religious_list(call: CallbackQuery):
    if not await is_admin(call.from_user.id): return
    await render_religious_bio(call)
    await call.answer("النصوص الدينية جاهزة؛ لا تحتاج لإدارة قائمة يدوية.", show_alert=True)


@router.callback_query(F.data.startswith("live_bio_religious_list_page_"))
async def live_bio_religious_list_page(call: CallbackQuery):
    if not await is_admin(call.from_user.id): return
    await render_religious_bio(call)
    await call.answer("النصوص الدينية جاهزة؛ لا تحتاج لإدارة قائمة يدوية.", show_alert=True)


@router.callback_query(F.data == "live_bio_delete")
async def live_bio_delete(call: CallbackQuery):
    if not await is_admin(call.from_user.id): return
    await render_bio_delete_list(call, await settings_owner(call.from_user.id), "custom", 0)
    await call.answer()


@router.callback_query(F.data.startswith("live_bio_regular_delete_page_"))
async def live_bio_regular_delete_page(call: CallbackQuery):
    if not await is_admin(call.from_user.id): return
    await render_bio_delete_list(call, await settings_owner(call.from_user.id), "custom", int(call.data.rsplit("_", 1)[-1]))
    await call.answer()


@router.callback_query(F.data == "live_bio_religious_delete")
async def live_bio_religious_delete(call: CallbackQuery):
    if not await is_admin(call.from_user.id): return
    await render_religious_bio(call)
    await call.answer("النصوص الدينية جاهزة؛ لا توجد إضافات يدوية لحذفها.", show_alert=True)


@router.callback_query(F.data.startswith("live_bio_religious_delete_page_"))
async def live_bio_religious_delete_page(call: CallbackQuery):
    if not await is_admin(call.from_user.id): return
    await render_religious_bio(call)
    await call.answer("النصوص الدينية جاهزة؛ لا توجد إضافات يدوية لحذفها.", show_alert=True)


async def delete_bio_entry(call, kind, index):
    owner = await settings_owner(call.from_user.id)
    data = await get_live_bio_data(owner)
    notice = "تم حذف النص."
    show_alert = False
    if kind == "custom":
        items = list(data["custom_texts"])
        return_to = "live_bio"
        if not 0 <= index < len(items):
            await call.answer("البايو غير موجود.", show_alert=True); return
        items.pop(index)
        await set_live_bio_data(owner, custom_texts=items)
        if data["enabled"] and data["mode"] == "custom":
            if items:
                await set_live_bio_data(owner, index=data["index"] % len(items), last_updated=0)
                if not await apply_live_bio(call.bot, owner, advance=False):
                    notice = "حُذف النص، لكن تعذّر تحديث البايو الحالي. راجع صلاحية can_edit_bio."
                    show_alert = True
            else:
                await set_live_bio_data(owner, enabled=False)
                connection_id = await get_editable_bio_connection(call.bot, owner)
                cleared = bool(connection_id and await set_business_bio(call.bot, connection_id, ""))
                if not cleared:
                    notice = "حُذف آخر بايو وأُوقف التغيير، لكن تعذّر مسح البايو الحالي. راجع صلاحية can_edit_bio."
                    show_alert = True
    else:
        items = list(data["custom_verses"])
        return_to = "live_bio_religious"
        if not 0 <= index < len(items):
            await call.answer("الإضافة غير موجودة.", show_alert=True); return
        items.pop(index)
        custom_map = dict(data["custom_by_religion"])
        custom_map[data["religion"]] = items
        await set_live_bio_data(owner, custom_by_religion=custom_map)
        updated = await get_live_bio_data(owner)
        await set_live_bio_data(owner, index=updated["index"] % len(updated["religious_verses"]) if updated["religious_verses"] else 0, last_updated=0)
        if data["enabled"] and data["mode"] == "religious":
            if not await apply_live_bio(call.bot, owner, advance=False):
                notice = "حُذفت الإضافة، لكن تعذّر تحديث البايو الحالي. راجع صلاحية can_edit_bio."
                show_alert = True
    if kind == "religious":
        await render_religious_bio(call, owner)
    else:
        await render_live_bio(call, owner)
    await call.answer(notice, show_alert=show_alert)


@router.callback_query(F.data.startswith("live_bio_regular_del_"))
async def live_bio_regular_del(call: CallbackQuery):
    if not await is_admin(call.from_user.id): return
    await delete_bio_entry(call, "custom", int(call.data.rsplit("_", 1)[-1]))


@router.callback_query(F.data.startswith("live_bio_religious_del_"))
async def live_bio_religious_del(call: CallbackQuery):
    if not await is_admin(call.from_user.id): return
    await render_religious_bio(call)
    await call.answer("النصوص الدينية جاهزة ولا تُحذف من هذا القسم.", show_alert=True)


@router.callback_query(F.data == "live_bio_duration")
async def live_bio_duration(call: CallbackQuery):
    await show_live_bio_duration(call, "custom")
@router.callback_query(F.data == "live_bio_duration_custom")
async def live_bio_custom_duration(call: CallbackQuery):
    await show_live_bio_duration(call, "custom")
@router.callback_query(F.data == "live_bio_duration_religious")
async def live_bio_religious_duration(call: CallbackQuery):
    await show_live_bio_duration(call, "religious")
async def show_live_bio_duration(call: CallbackQuery, mode):
    if not await is_admin(call.from_user.id): return
    data = await get_live_bio_data(await settings_owner(call.from_user.id))
    interval_key = "religious_interval_minutes" if mode == "religious" else "custom_interval_minutes"
    back_callback = "live_bio_religious" if mode == "religious" else "live_bio"
    bio_label = "الديني" if mode == "religious" else "العادي"
    rows = [[InlineKeyboardButton(text=label, callback_data=f"live_bio_duration_set_{mode}_{minutes}", style="success" if minutes == data[interval_key] else "primary")] for minutes, label in LIVE_BIO_INTERVAL_CHOICES.items()]
    rows.append([InlineKeyboardButton(text="رجوع", callback_data=back_callback, style="danger", icon_custom_emoji_id="5445365692004071819")])
    await call.message.edit_text(f"اختار المدة بين كل تغيير للبايو {bio_label}:", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await call.answer()
@router.callback_query(F.data.startswith("live_bio_duration_"))
async def live_bio_set_duration(call: CallbackQuery):
    if not await is_admin(call.from_user.id): return
    try:
        parts = call.data.split("_")
        if len(parts) == 6 and parts[3] == "set":
            interval_mode = parts[4]
            minutes = int(parts[5])
        else:
            interval_mode = "custom"
            minutes = int(parts[-1])
    except ValueError:
        await call.answer("المدة غير صالحة.", show_alert=True); return
    if interval_mode not in ("custom", "religious") or minutes not in LIVE_BIO_INTERVAL_CHOICES:
        await call.answer("اختار مدة من القائمة.", show_alert=True); return
    owner = await settings_owner(call.from_user.id)
    data = await get_live_bio_data(owner)
    update_fields = {"interval_minutes": minutes, "interval_mode": interval_mode}
    if data["mode"] == interval_mode:
        update_fields["last_updated"] = int(datetime.now(timezone.utc).timestamp())
    await set_live_bio_data(owner, **update_fields)
    if interval_mode == "religious":
        await render_religious_bio(call, owner)
    else:
        await render_live_bio(call, owner)
    await call.answer(f"تم ضبط المدة: {LIVE_BIO_INTERVAL_CHOICES[minutes]}.")

# الترخيص بواسطه: @TopVeGa
# العلامة التجارية: VEGA & SOUND 
# حقوق الطبع والنشر: © 2015 - 2025

async def live_bio_worker(bot):
    while True:
        await asyncio.sleep(LIVE_BIO_CHECK_INTERVAL.total_seconds())
        try:
            conn = await db()
            rows = await conn.execute_fetchall(
                "SELECT owner_id, live_bio_mode, live_bio_interval_minutes, "
                "live_bio_custom_interval_minutes, live_bio_religious_interval_minutes, "
                "live_bio_last_updated FROM settings WHERE live_bio_enabled=1"
            )
            await conn.close()
            now = int(datetime.now(timezone.utc).timestamp())
            for row in rows:
                interval_value = (
                    row["live_bio_religious_interval_minutes"]
                    if row["live_bio_mode"] == "religious"
                    else row["live_bio_custom_interval_minutes"]
                )
                interval = max(1, int(interval_value or row["live_bio_interval_minutes"] or 360)) * 60
                last_updated = int(row["live_bio_last_updated"] or 0)
                if now - last_updated < interval:
                    continue
                try:
                    await apply_live_bio(bot, row["owner_id"], advance=True)
                except Exception:
                    logger.exception("Live bio update failed for owner %s", row["owner_id"])
        except Exception:
            logger.exception("Live bio worker cycle failed")

# الترخيص بواسطه: @TopVeGa
# العلامة التجارية: VEGA & SOUND 
# حقوق الطبع والنشر: © 2015 - 2025
CLOCK_OFFSET_MINUTES = 0
CLOCK_DIGITS = ["𝟶𝟷𝟸𝟹𝟺𝟻𝟼𝟽𝟾𝟿", "𝟢𝟣𝟤𝟥𝟦𝟧𝟨𝟩𝟪𝟫", "𝟬𝟭𝟮𝟯𝟰𝟱𝟲𝟳𝟴𝟵", "𝟎𝟏𝟐𝟑𝟒𝟓𝟔𝟕𝟖𝟗"]

def format_clock_time(hour24, minute, style):
    hour12 = hour24 % 12 or 12 
    raw = f"{hour12}:{minute:02d}"
    digits = CLOCK_DIGITS[int(style) % len(CLOCK_DIGITS)]
    trans = str.maketrans("0123456789", digits)
    return raw.translate(trans)

def clock_text(style):
    now = datetime.now(timezone(timedelta(hours=3))) + timedelta(minutes=CLOCK_OFFSET_MINUTES)
    return format_clock_time(now.hour, now.minute, style)

def clean_clock_suffix(name):
    if not name:
        return ""
    digit_sets = CLOCK_DIGITS + ["𝟙𝟚𝟛𝟜𝟝𝟞𝟟𝟠𝟡𝟘"]
    digit_chars = "".join(digit_sets) + "0123456789"
    digit_class = re.escape(digit_chars)
    period = r"(?:\s*(?:[صم]|AM|PM))?"
    cleaned = re.sub(rf"\s+[{digit_class}]{{1,2}}:[{digit_class}]{{2}}{period}$", "", str(name), flags=re.IGNORECASE)
    cleaned = re.sub(rf"\s+[{digit_class}]{{1,2}}$", "", cleaned)
    return cleaned.strip()

def live_clock_kb(enabled, style=0):
    rows = [[InlineKeyboardButton(text=f"{'تعطيل' if enabled else 'تفعيل'} الساعة الحية", callback_data="live_clock_toggle", style="danger" if enabled else "success", icon_custom_emoji_id="6206479140040743133" if enabled else "6206110936789423908")]]
    for i in range(0, len(CLOCK_DIGITS), 2):
        rows.append([InlineKeyboardButton(text=f"{clock_text(i)}", callback_data=f"clock_style_{i}", style="primary" if i != style else "success", icon_custom_emoji_id="6206479140040743133" if i == style else "5904219717073114606"), InlineKeyboardButton(text=f"{clock_text(i+1)}", callback_data=f"clock_style_{i+1}", style="primary" if i+1 != style else "success", icon_custom_emoji_id="6206479140040743133" if i+1 == style else "5904219717073114606")])
    rows.append([InlineKeyboardButton(text="رجوع", callback_data="home", style="danger", icon_custom_emoji_id="5445365692004071819")])
    return InlineKeyboardMarkup(inline_keyboard=rows)

async def set_business_name(bot, connection_id, first_name, last_name):
    try:
        await bot.set_business_account_name(
            business_connection_id=connection_id,
            first_name=first_name,
            last_name=last_name,
        )
        return True
    except Exception:
        logger.exception("Failed to update business account name")
        return False
# الترخيص بواسطه: @TopVeGa
# العلامة التجارية: VEGA & SOUND 
# حقوق الطبع والنشر: © 2015 - 2025
async def refresh_business_connection(bot, connection_id):
    current = await bot.get_business_connection(business_connection_id=connection_id)
    enabled = int(bool(current.is_enabled))
    can_edit_name = int(bool(current.rights and current.rights.can_edit_name))
    conn = await db()
    await conn.execute(
        "UPDATE business SET enabled=?, can_edit_name=?, can_edit_bio=? WHERE connection_id=?",
        (enabled, can_edit_name, int(bool(getattr(current.rights, "can_edit_bio", False))), connection_id),
    )
    await conn.commit()
    await conn.close()
    return current

@router.callback_query(F.data == "live_clock")
async def live_clock(call: CallbackQuery):
    owner = call.from_user.id
    conn = await db(); row = await fetchone(conn, "SELECT clock_enabled, clock_style FROM business WHERE user_id=? AND enabled=1 LIMIT 1", (owner,)); await conn.close()
    enabled = bool(row and row["clock_enabled"]); style = int(row["clock_style"] if row else 0)
    await call.message.edit_text(section_message("الساعة الحية", "⏰", "يضع البوت الساعة الحالية في خانة الاسم الأخير لحسابك ويحدّثها تلقائياً كل دقيقة.", "اكتب اسمك في خانة الاسم الأول، وعند التعطيل يعود الاسم الأخير الأصلي."), reply_markup=live_clock_kb(enabled, style), parse_mode="HTML")
    await call.answer()

@router.callback_query(F.data.startswith("clock_style_"))
async def clock_style(call: CallbackQuery):
    owner = call.from_user.id
    try:
        style = int(call.data.rsplit("_", 1)[-1])
    except (TypeError, ValueError):
        await call.answer("اختيار شكل الساعة غير صالح.", show_alert=True)
        return
    if not 0 <= style < len(CLOCK_DIGITS):
        await call.answer("اختيار شكل الساعة غير صالح.", show_alert=True)
        return

    conn = await db()
    await conn.execute(
        "UPDATE business SET clock_style=? WHERE user_id=? AND enabled=1",
        (style, owner),
    )
    await conn.commit()
    row = await fetchone(
        conn,
        "SELECT connection_id, clock_enabled FROM business WHERE user_id=? AND enabled=1 LIMIT 1",
        (owner,),
    )
    await conn.close()
    if row and row["clock_enabled"]:
        try:
            current = await refresh_business_connection(call.bot, row["connection_id"])
            if current.is_enabled and current.rights and current.rights.can_edit_name:
                await set_business_name(
                    call.bot,
                    row["connection_id"],
                    clean_clock_suffix(current.user.first_name or "") or " ",
                    clock_text(style),
                )
        except Exception:
            logger.exception("Failed to refresh business name while changing clock style")

    await call.message.edit_reply_markup(
        reply_markup=live_clock_kb(bool(row and row["clock_enabled"]), style)
    )
    await call.answer("تم اختيار شكل الساعة")
# الترخيص بواسطه: @TopVeGa
# العلامة التجارية: VEGA & SOUND 
# حقوق الطبع والنشر: © 2015 - 2025

@router.callback_query(F.data == "live_clock_toggle")
async def live_clock_toggle(call: CallbackQuery):
    owner = call.from_user.id
    conn = await db()
    row = await fetchone(
        conn,
        "SELECT connection_id, original_name, original_last_name, clock_enabled, clock_style, can_edit_name, enabled "
        "FROM business WHERE user_id=? ORDER BY enabled DESC LIMIT 1",
        (owner,),
    )
    await conn.close()
    if not row:
        await call.answer(
            "لا يوجد اتصال محفوظ لهذا الحساب. أعد ربط البوت بحساب Telegram Business.",
            show_alert=True,
        )
        return

    try:
        current = await refresh_business_connection(call.bot, row["connection_id"])
    except Exception:
        logger.exception("Failed to refresh Telegram Business connection before enabling live clock")
        await call.answer(
            "تعذر التحقق من اتصال Telegram الآن؛ لم أرفض الصلاحية. حاول مرة أخرى بعد قليل.",
            show_alert=True,
        )
        return

    if not current.is_enabled:
        await call.answer(
            "اتصال Telegram Business غير مفعّل حاليًا. أعد تفعيله ثم حاول مجددًا.",
            show_alert=True,
        )
        return
    if not (current.rights and current.rights.can_edit_name):
        await call.answer(
            "تيليجرام لا يرسل للبوت صلاحية تعديل اسم الحساب. راجع صلاحية تعديل الاسم في إعدادات Telegram Business.",
            show_alert=True,
        )
        return
    new_enabled = 0 if row["clock_enabled"] else 1
    # اترك الاسم الأول كما هو؛ نظّف فقط ساعة قديمة من الإصدارات السابقة.
    if new_enabled:
        first_name = clean_clock_suffix(current.user.first_name or row["original_name"] or "") or " "
        original_last_name = current.user.last_name or ""
        last_name = clock_text(row["clock_style"])
    else:
        first_name = clean_clock_suffix(row["original_name"] or current.user.first_name or "") or " "
        original_last_name = row["original_last_name"]
    
        if original_last_name is None:
            original_last_name = current.user.last_name or ""
        last_name = original_last_name
    conn = await db()
    if new_enabled:
        await conn.execute(
            "UPDATE business SET clock_enabled=1, original_name=?, original_last_name=? WHERE connection_id=?",
            (first_name, original_last_name, row["connection_id"]),
        )
    else:
        await conn.execute(
            "UPDATE business SET clock_enabled=0 WHERE connection_id=?",
            (row["connection_id"],),
        )
    await conn.commit()
    await conn.close()
    if await set_business_name(call.bot, row["connection_id"], first_name, last_name):
        await call.answer("تم تفعيل الساعة" if new_enabled else "تم تعطيل الساعة")
    else:
        conn = await db()
        await conn.execute("UPDATE business SET clock_enabled=? WHERE connection_id=?", (int(not new_enabled), row["connection_id"]))
        await conn.commit()
        await conn.close()
        await call.answer("تعذر تعديل اسم الحساب من Telegram.", show_alert=True)
    await live_clock(call)

async def live_clock_worker(bot):
    while True:
        conn = await db()
        rows = await conn.execute_fetchall(
            "SELECT connection_id, original_name, clock_style "
            "FROM business WHERE enabled=1 AND clock_enabled=1"
        )
        await conn.close()

        for row in rows:
            try:
                current = await bot.get_business_connection(
                    business_connection_id=row["connection_id"]
                )
                can_edit = bool(current.rights and current.rights.can_edit_name)
                if not current.is_enabled or not can_edit:
                    logger.warning("Live clock skipped for %s: connection disabled or name permission missing", row["connection_id"])
                    continue
                await set_business_name(
                    bot,
                    row["connection_id"],
                    clean_clock_suffix(current.user.first_name or "") or " ",
                    clock_text(row["clock_style"]),
                )
            except Exception:

                logger.exception("Live clock update failed for connection %s", row["connection_id"])

        now = datetime.now(timezone.utc)
        delay = 60 - now.second - (now.microsecond / 1_000_000)
        await asyncio.sleep(max(0.2, delay))

@router.business_connection()
async def business_connection(update: BusinessConnection):
    rights = update.rights
    is_enabled = bool(update.is_enabled)
    can_reply = bool(getattr(rights, "can_reply", False))
    can_edit_name = bool(getattr(rights, "can_edit_name", False))
    can_edit_bio = bool(getattr(rights, "can_edit_bio", False))
    conn = await db()
    await conn.execute("""
        INSERT INTO business(connection_id, user_id, enabled, can_reply, original_name, original_last_name, can_edit_name, can_edit_bio)
        VALUES(?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(connection_id) DO UPDATE SET
        user_id=excluded.user_id,
        enabled=excluded.enabled,
        can_reply=excluded.can_reply,
        original_name=CASE WHEN business.clock_enabled=1 THEN business.original_name ELSE excluded.original_name END,
        original_last_name=CASE WHEN business.clock_enabled=1 THEN business.original_last_name ELSE excluded.original_last_name END,
        can_edit_name=excluded.can_edit_name,
        can_edit_bio=excluded.can_edit_bio
    """, (
        update.id, update.user.id, int(is_enabled),
        int(can_reply),
        update.user.first_name or "",
        update.user.last_name or "",
        int(can_edit_name),
        int(can_edit_bio)
    ))
    await conn.commit()
    await conn.close()
    await ensure_account_settings(update.user.id)
    if is_enabled:
        await set_account_setting(update.user.id, "enabled", 1)
    else:
        await set_account_setting(update.user.id, "enabled", 0)

    if is_enabled:
        txt = (
            "<tg-emoji emoji-id='5890925363067886150'>✨</tg-emoji> "
            "تم ربط حسابك بالبوت بنجاح!\n"
            + ("يمكنك الآن الدخول إلى لوحة التحكم والبدء." if can_reply else
               "لكن صلاحية الرد غير مفعلة. افتح إعدادات Telegram Business وفعّل صلاحية الرد على الرسائل.")
        )
        owner_txt = f"تم ربط حساب جديد بالبوت.\nالآيدي: {update.user.id}\nاليوزر: @{update.user.username or '-'}\nالاسم: {safe_html(update.user.first_name or '')}\nمعرف الاتصال: {update.id}"
    else:
        txt = "<tg-emoji emoji-id='5341498036868634459'>⚠️</tg-emoji> تم إلغاء ربط حسابك بالبوت."
        owner_txt = f"تم إلغاء ربط حساب بالبوت.\nالمستخدم: {update.user.id}\nاليوزر: @{update.user.username or '-'}\nالاسم: {safe_html(update.user.first_name or '')}\nمعرف الاتصال: {update.id}"
    if await paid_access_allowed(update.user.id):
        try:
            await update.bot.send_message(chat_id=update.user.id, text=txt, parse_mode="HTML")
        except Exception:
            logger.exception("Failed to send connection notice to user %s", update.user.id)
    if update.user.id != OWNER_ID:
        try:
            rights_note = "\nتحذير: صلاحية الرد غير مفعلة." if is_enabled and not can_reply else ""
            await update.bot.send_message(chat_id=OWNER_ID, text=owner_txt + rights_note)
        except Exception:
            logger.exception("Failed to send connection notice to owner")

@router.my_chat_member()
async def bot_chat_member_updated(update: ChatMemberUpdated, bot: Bot):
    if update.chat.type != "channel":
        return
    if not update.new_chat_member or update.new_chat_member.user.id != bot.id:
        return
    status = getattr(update.new_chat_member.status, "value", update.new_chat_member.status) or ""
    status = str(status).lower()
    title = update.chat.title or "بدون اسم"
    username = f"@{update.chat.username}" if update.chat.username else str(update.chat.id)
    conn = await db()
    old = await fetchone(conn, "SELECT chat_id FROM bot_channels WHERE chat_id=?", (update.chat.id,))
    active = status in {"administrator", "member"}
    if not active:
        await conn.execute("DELETE FROM bot_channels WHERE chat_id=?", (update.chat.id,))
        await conn.commit(); await conn.close()
        try:
            await bot.send_message(chat_id=OWNER_ID, text=(f"<blockquote><b>تم تنزيل البوت من قناة</b>\n\nالقناة: <b>{safe_html(title)}</b>\nالمعرف: <code>{safe_html(username)}</code></blockquote>"), parse_mode="HTML")
        except Exception:
            logger.exception("Failed to send channel-removed notice")
        return
    if status == "administrator":
        await conn.execute(
            "INSERT INTO bot_channels(chat_id, title, username, added_at) VALUES(?, ?, ?, ?) "
            "ON CONFLICT(chat_id) DO UPDATE SET title=excluded.title, username=excluded.username",
            (update.chat.id, title, update.chat.username or "", datetime.now(timezone.utc).isoformat())
        )
    await conn.commit(); await conn.close()
    if not old:
        try:
            role = "أدمن" if status == "administrator" else "عضو"
            await bot.send_message(chat_id=OWNER_ID, text=(f"<blockquote><b>تم رفع البوت في قناة جديدة</b>\n\nالقناة: <b>{safe_html(title)}</b>\nالمعرف: <code>{safe_html(username)}</code>\nالصلاحية: <b>{role}</b></blockquote>"), parse_mode="HTML")
        except Exception:
            logger.exception("Failed to send channel-added notice")

# الترخيص بواسطه: @TopVeGa
# العلامة التجارية: VEGA & SOUND 
# حقوق الطبع والنشر: © 2015 - 2025
async def conn2_update_subscription_prompt(connection_id, chat_id, message_id):
    conn = await db()
    await conn.execute("UPDATE customers SET last_subscription_prompt_id=? WHERE connection_id=? AND chat_id=?", (message_id, connection_id, chat_id))
    await conn.commit()
    await conn.close()


async def get_profile_details(bot, user_id, fallback_name="", fallback_username=""):
    name = fallback_name or "غير معروف"
    username = fallback_username or ""
    try:
        chat = await bot.get_chat(user_id)
        name = getattr(chat, "full_name", None) or getattr(chat, "first_name", None) or name
        username = getattr(chat, "username", None) or username
    except Exception:
        pass
    username_text = f"@{safe_html(username)}" if username else "غير متوفر"
    return safe_html(name), username_text, str(user_id)


def profile_copy_kb(name, username, user_id):
    username_value = f"@{username}" if username and username != "غير متوفر" else "غير متوفر"
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text="نسخ اليوزر", copy_text=CopyTextButton(text=username_value),
                style="primary", icon_custom_emoji_id="6028171274939797252"
            ),
            InlineKeyboardButton(
                text="نسخ الآيدي", copy_text=CopyTextButton(text=str(user_id)),
                style="primary", icon_custom_emoji_id="5873044297523140571"
            ),
        ],
        [InlineKeyboardButton(
            text="نسخ الاسم", copy_text=CopyTextButton(text=name),
            style="primary", icon_custom_emoji_id="5778145208411624388"
        )],
    ])


async def send_profile_card(message, target_user_id, fallback_name="", fallback_username=""):
    name, username_text, user_id_text = await get_profile_details(
        message.bot, target_user_id, fallback_name, fallback_username
    )
    caption = (
        "<b><tg-emoji emoji-id='5873044297523140571'>🆔</tg-emoji> معلومات الحساب</b>\n\n"
        f"<tg-emoji emoji-id='5778145208411624388'>👤</tg-emoji> الاسم: {name}\n"
        f"<tg-emoji emoji-id='6028171274939797252'>🔗</tg-emoji> اليوزر: {username_text}\n"
        f"<tg-emoji emoji-id='5873044297523140571'>🆔</tg-emoji> الايدي: <code>{user_id_text}</code>"
    )
    reply_markup = profile_copy_kb(name, username_text, user_id_text)
    try:
        photos = await message.bot.get_user_profile_photos(user_id=target_user_id, limit=1)
        if photos.total_count and photos.photos:
            await message.bot.send_photo(
                chat_id=message.chat.id,
                photo=photos.photos[0][-1].file_id,
                caption=caption,
                reply_markup=reply_markup,
                business_connection_id=message.business_connection_id,
                parse_mode="HTML",
            )
            return
    except Exception:
        logger.exception("Failed to fetch profile photo for %s", target_user_id)
    await message.bot.send_message(
        chat_id=message.chat.id,
        text=caption,
        reply_markup=reply_markup,
        business_connection_id=message.business_connection_id,
        parse_mode="HTML",
    )


def build_reply_kb(buttons, use_icons=True, use_copy_buttons=True):
    built = []
    for button in buttons:
        label = button["label"] or "زر"
        emoji_id = button["icon_custom_emoji_id"] or None
        base = {
            "text": label,
            "style": BTN_STYLE_MAP.get(button["btn_color"], "primary"),
        }
        if use_icons and button["btn_type"] != "copy":
            base["icon_custom_emoji_id"] = emoji_id or "5445128296276718145"
        try:
            if button["btn_type"] == "url":
                base["url"] = button["btn_value"]
            elif button["btn_type"] == "copy" and use_copy_buttons:
                base["copy_text"] = CopyTextButton(text=button["btn_value"])
            else:
                base["callback_data"] = f"rcopy_{button['id']}" if button["btn_type"] == "copy" else f"rtext_{button['id']}"
            built.append(InlineKeyboardButton(**base))
        except Exception:
            base.pop("icon_custom_emoji_id", None)
            base.pop("copy_text", None)
            if button["btn_type"] == "copy":
                base["callback_data"] = f"rcopy_{button['id']}"
            built.append(InlineKeyboardButton(**base))
    rows = [built[i:i + 2] for i in range(0, len(built), 2)]
    return InlineKeyboardMarkup(inline_keyboard=rows) if rows else None


@router.callback_query(F.data == "currency_tool")
async def currency_tool(call: CallbackQuery):
    owner = await settings_owner(call.from_user.id)
    enabled = bool(await get_account_setting(owner, "currency_enabled") if await get_account_setting(owner, "currency_enabled") is not None else 1)
    await call.message.edit_text("<tg-emoji emoji-id='6050934734752582943'>💱</tg-emoji> <b>أسعار العملات الحية</b>\n\n<blockquote>اعرف قيمة أي مبلغ بعملة TON أو الدولار أو الجنيه المصري، وسيحوّلها لك تلقائيًا حسب السعر الحالي.\n\nمثال: 1ton أو 1$ أو 1جنيه.</blockquote>", reply_markup=currency_tool_kb(enabled), parse_mode="HTML")
    await call.answer()

@router.callback_query(F.data == "currency_toggle")
async def currency_toggle(call: CallbackQuery):
    owner = await settings_owner(call.from_user.id)
    cur = await get_account_setting(owner, "currency_enabled") or 0
    await set_account_setting(owner, "currency_enabled", 0 if cur else 1)
    await currency_tool(call)

@router.callback_query(F.data.startswith("currency_"))
async def currency_refresh_button(call: CallbackQuery):
    if call.data == "currency_show":
        await currency_show(call)
        return
    await call.answer()

@router.callback_query(F.data == "currency_show")
async def currency_show(call: CallbackQuery):
    prices = await fetch_live_prices()
    if not prices:
        await call.answer("تعذر جلب السعر الحالي، حاول بعد قليل.", show_alert=True)
        return
    values = currency_prices_text(1, "ton", prices)
    await call.message.edit_text(currency_header(1, "ton"), reply_markup=currency_keyboard(values, "ton"), parse_mode="HTML")
    await call.answer()

@router.business_message()
async def business_message(message: Message):
    bc_id = message.business_connection_id
    if not bc_id or not message.chat:
        return

    conn = await db()
    biz = await fetchone(conn,
        "SELECT user_id, enabled, can_reply FROM business WHERE connection_id=?", (bc_id,))
    if not biz:
        await conn.close()
        return

    if not biz["enabled"]:
        await conn.close()
        return
    if not biz["can_reply"]:
        await conn.close()
        logger.warning(
            "Business connection %s is enabled but can_reply is disabled; "
            "enable reply permission in Telegram Business settings", bc_id
        )
        return
    if not await paid_access_allowed(biz["user_id"]):
        await conn.close()
        return
    tracked_text = message.html_text or message.text or message.caption or ""
    tracked_media_type = ""
    tracked_media_file_id = ""
    if message.photo:
        tracked_media_type = "photo"
        tracked_media_file_id = message.photo[-1].file_id
    elif message.video:
        tracked_media_type = "video"
        tracked_media_file_id = message.video.file_id
    elif message.voice:
        tracked_media_type = "voice"
        tracked_media_file_id = message.voice.file_id
    elif message.audio:
        tracked_media_type = "audio"
        tracked_media_file_id = message.audio.file_id
    elif message.document:
        tracked_media_type = "document"
        tracked_media_file_id = message.document.file_id
    elif message.animation:
        tracked_media_type = "animation"
        tracked_media_file_id = message.animation.file_id
    elif message.sticker:
        tracked_media_type = "sticker"
        tracked_media_file_id = message.sticker.file_id
    await conn.execute("""
        INSERT OR REPLACE INTO tracked_messages(
            connection_id, chat_id, message_id, sender_id,
            sender_name, sender_username, text_content,
            media_type, media_file_id, created_at
        ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        bc_id, message.chat.id, message.message_id,
        message.from_user.id if message.from_user else message.chat.id,
        message.from_user.first_name if message.from_user else "",
        message.from_user.username if message.from_user else "",
        tracked_text, tracked_media_type, tracked_media_file_id,
        datetime.now(timezone.utc).isoformat()
    ))
    await conn.commit()

    text_raw = message.text or message.caption or ""
    text = text_raw.lower().strip()
    customer_exists = await fetchone(conn, "SELECT 1 FROM customers WHERE connection_id=? AND chat_id=?", (bc_id, message.chat.id))
    await conn.execute("""
        INSERT INTO customers(connection_id, chat_id, first_name, username, last_seen)
        VALUES(?, ?, ?, ?, ?)
        ON CONFLICT(connection_id, chat_id) DO UPDATE SET
        first_name=excluded.first_name,
        username=excluded.username,
        last_seen=excluded.last_seen
    """, (
        bc_id, message.chat.id, message.chat.first_name or "",
        message.chat.username or "", datetime.now(timezone.utc).isoformat()
    ))
    await conn.commit()
    transfer_request = parse_transfer_request(text_raw) if (await get_account_setting(biz["user_id"], "transfer_enabled")) else None
    if transfer_request:
        phone, amount = transfer_request
        await conn.close()
        try:
            await send_transfer_codes(message, phone, amount, business_connection_id=bc_id)
        except Exception:
            logger.exception("Failed to send transfer codes")
        return

    account_owner_id = biz["user_id"]
    is_account_owner_chat = message.chat.id == account_owner_id
    is_owner_message = bool(message.from_user and message.from_user.id == account_owner_id) or is_account_owner_chat
    is_mute_protected = bool(
        message.chat.id in PROTECTED_MUTE_USER_ID_SET
        or (message.from_user and message.from_user.id in PROTECTED_MUTE_USER_ID_SET)
    )
    owner_command = (text or "").strip().lstrip("/")
    if is_owner_message and owner_command in {"حسابي", "id", "ايدي", "آيدي"}:
        target_user_id = account_owner_id if owner_command == "حسابي" else message.chat.id
        fallback_name = ""
        fallback_username = ""
        if target_user_id == message.chat.id:
            fallback_name = (
                getattr(message.chat, "full_name", None)
                or getattr(message.chat, "first_name", None)
                or ""
            )
            fallback_username = getattr(message.chat, "username", None) or ""
        await delete_biz_msg(message.bot, bc_id, message.chat.id, message.message_id)
        await conn.close()
        try:
            await send_profile_card(message, target_user_id, fallback_name, fallback_username)
        except Exception:
            logger.exception("Failed to send profile card for %s", target_user_id)
        return

    muted = await fetchone(conn,
        "SELECT 1 FROM muted WHERE connection_id=? AND chat_id=?", (bc_id, message.chat.id))
    if muted and (await get_account_setting(biz["user_id"], "muted_enabled") if await get_account_setting(biz["user_id"], "muted_enabled") is not None else 1) and not is_owner_message and not is_mute_protected:
        await conn.close()
        await delete_biz_msg(message.bot, bc_id, message.chat.id, message.message_id)
        return

    settings = await fetchone(conn,
        "SELECT enabled, welcome, welcome_enabled, welcome_mode, welcome_sticker_file_id, welcome_image_file_id, welcome_image_type FROM settings WHERE owner_id=?",
        (account_owner_id,))
    if not settings or not settings["enabled"]:
        await conn.close()
        return
    try:
        delete_types = set(json.loads(await get_account_setting(biz["user_id"], "media_delete_types") or "[]"))
    except Exception:
        delete_types = set()
    incoming_type = tracked_media_type or ("text" if (message.text or message.caption) else "")
    if (not is_owner_message and await get_account_setting(biz["user_id"], "media_enabled")) and incoming_type in delete_types:
        await conn.close()
        await delete_biz_msg(message.bot, bc_id, message.chat.id, message.message_id)
        return

    customer_user_id = message.from_user.id if message.from_user else message.chat.id

    previous_prompt = await fetchone(conn, "SELECT last_subscription_prompt_id FROM customers WHERE connection_id=? AND chat_id=?", (bc_id, message.chat.id))
    previous_prompt_id = previous_prompt["last_subscription_prompt_id"] if previous_prompt else 0

    missing = [] if is_owner_message or not (await get_account_setting(account_owner_id, "account_force_enabled") if await get_account_setting(account_owner_id, "account_force_enabled") is not None else 1) else await required_subs(message.bot, customer_user_id, account_owner_id, scope="account")
    if missing:
        await conn.close()
        await delete_biz_msg(message.bot, bc_id, message.chat.id, message.message_id)
        subscription_text = await get_account_message(account_owner_id, "account_force_sub")
        try:
            if previous_prompt_id:
                await delete_biz_msg(message.bot, bc_id, message.chat.id, previous_prompt_id)
            sent_prompt = await message.bot.send_message(
                chat_id=message.chat.id,
                text=subscription_text,
                reply_markup=sub_kb(missing),
                business_connection_id=bc_id,
                parse_mode="HTML",
            )
            await conn2_update_subscription_prompt(bc_id, message.chat.id, sent_prompt.message_id)
        except Exception:
            logger.exception("Failed to send mandatory-subscription prompt")
        return

    if previous_prompt_id:
        await delete_biz_msg(message.bot, bc_id, message.chat.id, previous_prompt_id)
        await conn.execute("UPDATE customers SET last_subscription_prompt_id=0 WHERE connection_id=? AND chat_id=?", (bc_id, message.chat.id))
        await conn.commit()

    command_text = re.sub(r"[\s.!؟!?،؛:]+$", "", text).strip()
    if is_owner_message and command_text in {"كتم"}:
        if is_mute_protected:
            await conn.close()
            await delete_biz_msg(message.bot, bc_id, message.chat.id, message.message_id)
            try:
                await message.bot.send_message(
                    chat_id=message.chat.id,
                    text="هذا الحساب محمي ولا يمكن كتمه.",
                    business_connection_id=bc_id
                )
            except Exception:
                pass
            return
        await conn.execute(
            "INSERT OR IGNORE INTO muted(connection_id, chat_id) VALUES(?, ?)",
            (bc_id, message.chat.id))
        await conn.commit()
        await conn.close()
        await delete_biz_msg(message.bot, bc_id, message.chat.id, message.message_id)
        try:
            await message.bot.send_message(
                chat_id=message.chat.id,
                text="تم كتم العميل.",
                business_connection_id=bc_id
            )
        except Exception:
            pass
        return

    if is_owner_message and command_text in {"الغاء الكتم", "إلغاء الكتم"}:
        await conn.execute(
            "DELETE FROM muted WHERE connection_id=? AND chat_id=?",
            (bc_id, message.chat.id))
        await conn.commit()
        await conn.close()
        await delete_biz_msg(message.bot, bc_id, message.chat.id, message.message_id)
        try:
            await message.bot.send_message(
                chat_id=message.chat.id,
                text="تم إلغاء كتم العميل.",
                business_connection_id=bc_id
            )
        except Exception:
            pass
        return

    if text and not is_owner_message and not is_mute_protected:
        banned = await conn.execute_fetchall(
            "SELECT word FROM banned_words WHERE owner_id=?", (account_owner_id,))
        matched_word = next((row["word"] for row in banned if re.search(r"(?<!\w)" + re.escape(row["word"].lower()) + r"(?!\w)", text)), None)
        if matched_word:
            now_iso = datetime.now(timezone.utc).isoformat()
            await conn.execute("""INSERT INTO violations(connection_id, chat_id, owner_id, count, last_word, updated_at)
                VALUES(?, ?, ?, 1, ?, ?) ON CONFLICT(connection_id, chat_id) DO UPDATE SET
                count=count+1, last_word=excluded.last_word, updated_at=excluded.updated_at""",
                (bc_id, message.chat.id, account_owner_id, matched_word, now_iso))
            violation = await fetchone(conn, "SELECT count FROM violations WHERE connection_id=? AND chat_id=?", (bc_id, message.chat.id))
            count = violation["count"]
            await delete_biz_msg(message.bot, bc_id, message.chat.id, message.message_id)
            if count >= 4:
                await conn.execute("INSERT OR IGNORE INTO muted(connection_id, chat_id) VALUES(?, ?)", (bc_id, message.chat.id))
                await conn.commit(); await conn.close()
                notice = "<blockquote><tg-emoji emoji-id='6206110936789423908'>🔇</tg-emoji> <b>تم تفعيل الكتم التلقائي</b>\nتكرر استخدام كلمة ممنوعة 4 مرات.</blockquote>"
            else:
                await conn.commit(); await conn.close()
                notice = f"<blockquote><tg-emoji emoji-id='6206110936789423908'>⚠️</tg-emoji> <b>تنبيه رقم {count}/4</b>\nهذه الكلمة غير مسموح بها.</blockquote>"
            try:
                await message.bot.send_message(chat_id=message.chat.id, text=notice, business_connection_id=bc_id)
            except Exception:
                pass
            return

    if is_owner_message and normalize_payment_phrase(text_raw) in {normalize_payment_phrase("طرق دفعي"), normalize_payment_phrase("طرق الدفع")}:
        wallets = []
        for key in PAYMENT_METHODS:
            wallet = await get_payment_wallet(account_owner_id, key)
            if wallet and wallet["enabled"] and wallet["wallet_value"]:
                wallets.append(key)
        await delete_biz_msg(message.bot, bc_id, message.chat.id, message.message_id)
        await conn.close()
        if wallets:
            buttons=[]
            for key in wallets:
                info=PAYMENT_METHODS[key]
                buttons.append([InlineKeyboardButton(text=info["name"], callback_data=f"bpay_{key}", style="primary", icon_custom_emoji_id=info["emoji"])])
            await message.bot.send_message(chat_id=message.chat.id, text="<b>طرق الدفع المتاحة</b>\n\nاختر الطريقة المطلوبة:", reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons), business_connection_id=bc_id, parse_mode="HTML")
        else:
            await message.bot.send_message(chat_id=message.chat.id, text="لا توجد طرق دفع مضافة حالياً.", business_connection_id=bc_id)
        return
    payment_key = match_payment_method(text_raw) if is_owner_message and (await get_account_setting(account_owner_id, "payment_enabled") if await get_account_setting(account_owner_id, "payment_enabled") is not None else 1) else None
    if payment_key:
        wallet = await get_payment_wallet(account_owner_id, payment_key)
        if wallet and wallet["enabled"] and wallet["wallet_value"]:
            await delete_biz_msg(message.bot, bc_id, message.chat.id, message.message_id)
            await conn.close()
            try:
                await send_payment_details(message, payment_key, wallet, business_connection_id=bc_id)
            except Exception:
                logger.exception("Failed to send payment wallet details")
            return

    if text and text in {"تيك توك", "تيكتوك", "انستقرام", "انستجرام", "تليجرام", "فيسبوك", "يوتيوب"} and (await get_account_setting(account_owner_id, "social_enabled")):
        platform_map={"تيك توك":"tiktok","تيكتوك":"tiktok","انستقرام":"instagram","انستجرام":"instagram","تليجرام":"telegram","فيسبوك":"facebook","يوتيوب":"youtube"}
        key=platform_map[text]; link=await get_account_setting(account_owner_id, "social_"+key)
        if link:
            await conn.close()
            icons={"tiktok":"5426903221031414307","instagram":"5429308145019136708","telegram":"5426990524831642021","facebook":"5429591007270283448","youtube":"5427158904729513162"}
            await message.bot.send_message(chat_id=message.chat.id, text=f"رابط حساب {text}:", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=text, url=link, style="primary", icon_custom_emoji_id=icons[key])]]), business_connection_id=bc_id)
            return
    currency_request = parse_currency_request(text_raw) if (await get_account_setting(account_owner_id, "currency_enabled")) else None
    if currency_request:
        amount, requested = currency_request
        prices = await fetch_live_prices()
        if prices:
            values = currency_prices_text(amount, requested, prices)
            await conn.close()
            await message.bot.send_message(chat_id=message.chat.id, text=currency_header(amount, requested), reply_markup=currency_keyboard(values, requested), business_connection_id=bc_id, parse_mode="HTML")
            return
        await conn.close()
        try:
            await message.bot.send_message(
                chat_id=message.chat.id,
                text="تعذر جلب سعر العملة الآن. حاول مرة أخرى بعد قليل.",
                business_connection_id=bc_id,
            )
        except Exception:
            logger.warning("Could not report currency price fetch failure", exc_info=True)
        return

    calc_result = try_calculate(text_raw) if (await get_account_setting(account_owner_id, "calculator_enabled")) else None
    if calc_result:
        await conn.close()
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(
                text="نسخ الإجابة",
                copy_text=CopyTextButton(text=calc_result),
                style="primary"
            )]
        ])
        try:
            await message.bot.send_message(
                chat_id=message.chat.id,
                text=f"<b>{safe_html(calc_result)}</b>",
                reply_markup=kb,
                business_connection_id=bc_id,
                parse_mode="HTML"
            )
        except Exception:
            pass
        return


    if text and (await get_account_setting(account_owner_id, "replies_enabled") if await get_account_setting(account_owner_id, "replies_enabled") is not None else 1):
        replies = await conn.execute_fetchall(
            "SELECT id, trigger, response FROM replies "
            "WHERE owner_id=? ORDER BY id ASC",
            (account_owner_id,))
        for row in replies:
            if text == row["trigger"].lower().strip():
                await delete_biz_msg(message.bot, bc_id, message.chat.id, message.message_id)
                btns = await conn.execute_fetchall(
                    "SELECT id, label, btn_type, btn_color, icon_custom_emoji_id, btn_value FROM reply_buttons "
                    "WHERE reply_id=? ORDER BY position", (row["id"],))
                await conn.close()


                ikb = build_reply_kb(btns)

                try:
                    if ikb:
                        await message.bot.send_message(
                            chat_id=message.chat.id,
                            text=row["response"],
                            reply_markup=ikb,
                            business_connection_id=bc_id,
                            parse_mode="HTML"
                        )
                    else:
                        await message.bot.send_message(
                            chat_id=message.chat.id,
                            text=row["response"],
                            business_connection_id=bc_id,
                            parse_mode="HTML"
                        )
                except Exception:
                    logger.exception("Failed to send automatic reply for trigger %s", row["trigger"])
                    try:
                        fallback_kb = build_reply_kb(btns, use_icons=False, use_copy_buttons=False)
                        await message.bot.send_message(
                            chat_id=message.chat.id,
                            text=row["response"],
                            reply_markup=fallback_kb,
                            business_connection_id=bc_id,
                            parse_mode="HTML"
                        )
                    except Exception:
                        logger.exception("Failed to send automatic reply text")
                return


    welcome = settings["welcome"] if settings["welcome_enabled"] else ""
    welcome_sticker_id = settings["welcome_sticker_file_id"] if settings["welcome_enabled"] else ""
    welcome_image_id = settings["welcome_image_file_id"] if settings["welcome_enabled"] else ""
  
    media_id = ""
    media_type = ""

    sender_is_owner = bool(message.from_user and message.from_user.id == account_owner_id)
    if (welcome or welcome_sticker_id or welcome_image_id) and not sender_is_owner:
    
        owner_is_recently_active = False
        if settings["welcome_mode"] == "offline":
            owner_last = await fetchone(
                conn,
                "SELECT created_at FROM tracked_messages "
                "WHERE connection_id=? AND sender_id=? "
                "ORDER BY created_at DESC LIMIT 1",
                (bc_id, account_owner_id),
            )
            if owner_last and owner_last["created_at"]:
                try:
                    owner_last_dt = datetime.fromisoformat(owner_last["created_at"])
                    owner_is_recently_active = (datetime.now(timezone.utc) - owner_last_dt) < timedelta(minutes=5)
                except Exception:
                    owner_is_recently_active = False
        cust = await fetchone(conn,
            "SELECT last_welcome FROM customers WHERE connection_id=? AND chat_id=?",
            (bc_id, message.chat.id))
        now = datetime.now(timezone.utc)
        last = cust["last_welcome"] if cust and cust["last_welcome"] else ""
        can_send = True
        if last:
            try:
                last_dt = datetime.fromisoformat(last)
                if now - last_dt < WELCOME_COOLDOWN:
                    can_send = False
            except Exception:
                pass

        if can_send and not owner_is_recently_active:
            await conn.execute(
                "UPDATE customers SET last_welcome=? WHERE connection_id=? AND chat_id=?",
                (now.isoformat(), bc_id, message.chat.id))
            await conn.commit()
            await conn.close()
            try:
                if welcome_image_id:
                    await message.bot.send_photo(chat_id=message.chat.id, photo=welcome_image_id, caption=welcome or None, business_connection_id=bc_id, parse_mode="HTML")
                elif media_id and media_type == "photo":
                    await message.bot.send_photo(
                        chat_id=message.chat.id, photo=media_id,
                        caption=welcome or None, business_connection_id=bc_id,
                        parse_mode="HTML"
                    )
                elif media_id and media_type == "video":
                    await message.bot.send_video(
                        chat_id=message.chat.id, video=media_id,
                        caption=welcome or None, business_connection_id=bc_id,
                        parse_mode="HTML"
                    )
                elif welcome:
                    await message.bot.send_message(
                        chat_id=message.chat.id, text=welcome,
                        business_connection_id=bc_id, parse_mode="HTML"
                    )
                if welcome_sticker_id:
                    await message.bot.send_sticker(
                        chat_id=message.chat.id, sticker=welcome_sticker_id,
                        business_connection_id=bc_id
                    )
            except Exception:
                pass
            return

    await conn.close()

@router.callback_query(F.data == "welcome_image")
async def welcome_image(call: CallbackQuery, state: FSMContext):
    if not await is_admin(call.from_user.id):
        return
    await state.set_state(WelcomeSG.set_image)
    await call.message.edit_text("<b>إضافة صورة الترحيب</b>\n\nأرسل صورة الآن.", reply_markup=cancel_kb(), parse_mode="HTML")
    await call.answer()

@router.message(WelcomeSG.set_image)
async def welcome_image_save(message: Message, state: FSMContext):
    if not await is_admin(message.from_user.id):
        return
    if not message.photo:
        await message.answer("<tg-emoji emoji-id='6206110936789423908'>⚠️</tg-emoji> من فضلك أرسل صورة فقط.")
        return
    owner=await settings_owner(message.from_user.id)
    await set_account_setting(owner, "welcome_image_file_id", message.photo[-1].file_id)
    await set_account_setting(owner, "welcome_image_type", "photo")
    await state.set_state(WelcomeSG.ask_mode)
    await message.answer("تم حفظ الصورة. اختر حالة إرسال الترحيب:", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="دائماً", callback_data="welcome_mode_always", style="primary"), InlineKeyboardButton(text="عند عدم الاتصال فقط", callback_data="welcome_mode_offline", style="primary")]]), parse_mode="HTML")

@router.callback_query(F.data == "welcome_image_delete")
async def welcome_image_delete(call: CallbackQuery):
    if not await is_admin(call.from_user.id):
        return
    owner = await settings_owner(call.from_user.id)
    await set_account_setting(owner, "welcome_image_file_id", "")
    await set_account_setting(owner, "welcome_image_type", "")
    conn = await db(); row = await fetchone(conn, "SELECT welcome_enabled, welcome_mode FROM settings WHERE owner_id=?", (owner,)); await conn.close()
    await call.answer("تم حذف صورة الترحيب")
    await call.message.edit_text("تم حذف صورة الترحيب بنجاح.", reply_markup=back_kb("welcome"), parse_mode="HTML")

@router.callback_query(F.data == "welcome_sticker_delete")
async def welcome_sticker_delete(call: CallbackQuery):
    if not await is_admin(call.from_user.id):
        return
    owner = await settings_owner(call.from_user.id)
    await set_account_setting(owner, "welcome_sticker_file_id", "")
    conn = await db(); row = await fetchone(conn, "SELECT welcome_enabled, welcome_mode FROM settings WHERE owner_id=?", (owner,)); await conn.close()
    await call.answer("تم حذف ملصق الترحيب")
    await call.message.edit_text("تم حذف ملصق الترحيب بنجاح.", reply_markup=back_kb("welcome"), parse_mode="HTML")

# الترخيص بواسطه: @TopVeGa
# العلامة التجارية: VEGA & SOUND 
# حقوق الطبع والنشر: © 2015 - 2025
def tracking_identity(name, username, sender_id):
    username_text = f"@{safe_html(username)}" if username else "غير متوفر"
    return (
        f"<tg-emoji emoji-id='5778145208411624388'>👤</tg-emoji> الاسم: {safe_html(name) or 'غير معروف'}\n"
        f"<tg-emoji emoji-id='6028171274939797252'>🔗</tg-emoji> اليوزر: {username_text}\n"
        f"<tg-emoji emoji-id='5891207662678317861'>👤</tg-emoji> آيدي: <code>{sender_id}</code>"
    )


MEDIA_TYPE_LABELS = {
    "photo": "صورة",
    "sticker": "ملصق",
    "video": "فيديو",
    "voice": "رسالة صوتية",
    "audio": "ملف صوتي",
    "document": "ملف",
    "animation": "رسالة متحركة",
}


def tracked_message_display(text_content, media_type):
    label = MEDIA_TYPE_LABELS.get(media_type or "")
    text_content = text_content or ""
    if label and text_content:
        return f"{label}\nالنص المرفق: {text_content}"
    if label:
        return label
    return text_content or "(بدون نص)"


@router.edited_business_message()
async def edited_business_message(message: Message):
    bc_id = message.business_connection_id
    if not bc_id or not message.chat:
        return

    conn = await db()
    biz = await fetchone(conn,
        "SELECT user_id FROM business WHERE connection_id=?", (bc_id,))
    if not biz:
        await conn.close()
        return

    owner_id = biz["user_id"]
    if not (await get_account_setting(owner_id, "track_edited_enabled") or 0):
        await conn.close(); return

    old = await fetchone(conn,
        "SELECT text_content FROM tracked_messages WHERE connection_id=? AND chat_id=? AND message_id=?",
        (bc_id, message.chat.id, message.message_id))

    old_text = old["text_content"] if old else "(غير معروف)"

  
    new_text = message.html_text or message.text or message.caption or ""
    await conn.execute("""
        INSERT INTO tracked_messages(connection_id, chat_id, message_id, sender_id,
        sender_name, sender_username, text_content, media_type, media_file_id, created_at)
        VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(connection_id, chat_id, message_id) DO UPDATE SET
        text_content=excluded.text_content
    """, (
        bc_id, message.chat.id, message.message_id,
        message.from_user.id if message.from_user else message.chat.id,
        message.from_user.first_name if message.from_user else "",
        message.from_user.username if message.from_user else "",
        new_text, "", "", datetime.now(timezone.utc).isoformat()
    ))
    await conn.execute("INSERT INTO tracking_logs(owner_id,connection_id,chat_id,message_id,event_type,old_text,new_text,media_type,media_file_id,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)", (biz["user_id"],bc_id,message.chat.id,message.message_id,"edited",old_text,new_text,"","",datetime.now(timezone.utc).isoformat()))
    await conn.commit()
    await conn.close()

    sender_name = message.from_user.first_name if message.from_user else ""
    sender_username = message.from_user.username if message.from_user else ""
    sender_id = message.from_user.id if message.from_user else message.chat.id
    if sender_id == owner_id:
        return

    txt = (
        "<tg-emoji emoji-id='5771847914477326786'>✏️</tg-emoji> <b>تم تعديل رسالة</b>\n\n"
        f"{tracking_identity(sender_name, sender_username, sender_id)}\n\n"
        f"<tg-emoji emoji-id='6030622631818956594'>💬</tg-emoji> قبل التعديل:\n{old_text or '(بدون نص)'}\n\n"
        f"<tg-emoji emoji-id='6030784887093464891'>💬</tg-emoji> بعد التعديل:\n{new_text or '(بدون نص)'}"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text="فتح بروفايل العميل",
            url=f"tg://user?id={sender_id}", style="primary",
            icon_custom_emoji_id="5452085950022707790"
        )]
    ])
    try:
        await message.bot.send_message(
            chat_id=owner_id, text=txt, reply_markup=kb, parse_mode="HTML")
    except Exception:
        logger.exception("Failed to send edit notice")

print("""

──██████──────██████───█████████████──────██████████████───████████████████────
──██──██──────██──██───██─────────██────██────────────██───██────────────██────
──██──██──────██──██───██──█████████───██───████████████───██───███████──██────
──██──██──────██──██───██──██──────────██──██──────────────██───██───██──██────
──██──██──────██──██───██──█▉──────────██──██──────────────██───██───██──██────
──██──██──────██──██───██──██──────────██──██──────────────██───██───██──██────
──██──██──────██──█▉───██──██──────────██──██──────────────██───██───██──██────
──██──██──────██──██───██──█████████───██──█▉───███████────██───███████──██────
──██───██────██───██───██─────────██───██──██───██────██───██────────────██────
───██───██──██───██────██──█████████───██──██───████──██───██───███████──██────
────██───████───██─────██──██──────────██──██─────██──██───██───██───██──██────
─────██───██───██──────██──██──────────██───██────██──██───██───██───██──██────
──────██──────██───────██──██───────────██───██───██──██───██───██───██──██────
───────██────██────────██──█████████─────██──███████──██───██───██───██──██────
────────██──██─────────██─────────█▉──────██──────────██───██───██───██──██────
─────────████──────────█████████████───────████████████────███████───██████────
""")

@router.deleted_business_messages()
async def deleted_business_messages(update: BusinessMessagesDeleted):
    bc_id = update.business_connection_id
    if not bc_id or not update.chat:
        return

    conn = await db()
    biz = await fetchone(conn,
        "SELECT user_id FROM business WHERE connection_id=?", (bc_id,))
    if not biz:
        await conn.close()
        return

    owner_id = biz["user_id"]
    if not (await get_account_setting(owner_id, "track_deleted_enabled") or 0):
        await conn.close(); return

    for msg_id in update.message_ids:
        row = await fetchone(conn,
            "SELECT * FROM tracked_messages WHERE connection_id=? AND chat_id=? AND message_id=?",
            (bc_id, update.chat.id, msg_id))
        if not row:
            continue

        sender_name = row["sender_name"] or ""
        sender_username = row["sender_username"] or ""
        sender_id = row["sender_id"] or update.chat.id
        if sender_id == owner_id:
            await conn.execute("DELETE FROM tracked_messages WHERE id=?", (row["id"],))
            continue
        text_content = row["text_content"] or ""
        media_type = row["media_type"] or ""
        media_file_id = row["media_file_id"] or ""

        last_row = await fetchone(conn,
            "SELECT text_content, media_type FROM tracked_messages "
            "WHERE connection_id=? AND chat_id=? AND message_id<>? AND sender_id=? "
            "ORDER BY created_at DESC LIMIT 1",
            (bc_id, update.chat.id, msg_id, sender_id))
        deleted_display = tracked_message_display(text_content, media_type)
        last_text = tracked_message_display(
            last_row["text_content"], last_row["media_type"]
        ) if last_row else "(لا توجد رسالة سابقة)"
        txt = (
            "<tg-emoji emoji-id='5873044297523140571'>🗑️</tg-emoji> <b>تم حذف رسالة</b>\n\n"
            f"{tracking_identity(sender_name, sender_username, sender_id)}\n\n"
            f"<tg-emoji emoji-id='6030512294109122096'>💬</tg-emoji> الرسالة المحذوفة:\n{deleted_display}\n\n"
            f"<tg-emoji emoji-id='6030512294109122096'>💬</tg-emoji> آخر رسالة بعتها:\n{last_text}"
        )
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(
                text="فتح بروفايل العميل",
                url=f"tg://user?id={sender_id}", style="primary",
                icon_custom_emoji_id="5452085950022707790"
            )]
        ])

        await conn.execute("INSERT INTO tracking_logs(owner_id,connection_id,chat_id,message_id,event_type,old_text,new_text,media_type,media_file_id,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)", (owner_id,bc_id,update.chat.id,msg_id,"deleted",text_content,"",media_type,media_file_id,datetime.now(timezone.utc).isoformat()))

        try:
            if media_file_id:
                if media_type == "photo":
                    await update.bot.send_photo(chat_id=owner_id, photo=media_file_id)
                elif media_type == "video":
                    await update.bot.send_video(chat_id=owner_id, video=media_file_id)
                elif media_type == "voice":
                    await update.bot.send_voice(chat_id=owner_id, voice=media_file_id)
                elif media_type == "audio":
                    await update.bot.send_audio(chat_id=owner_id, audio=media_file_id)
                elif media_type == "document":
                    await update.bot.send_document(chat_id=owner_id, document=media_file_id)
                elif media_type == "animation":
                    await update.bot.send_animation(chat_id=owner_id, animation=media_file_id)
                elif media_type == "sticker":
                    await update.bot.send_sticker(chat_id=owner_id, sticker=media_file_id)
        except Exception:
            logger.exception("Failed to send deleted media")

  
        try:
            await update.bot.send_message(
                chat_id=owner_id, text=txt, reply_markup=kb, parse_mode="HTML")
        except Exception:
            logger.exception("Failed to send delete notice")

      
        await conn.execute("DELETE FROM tracked_messages WHERE id=?", (row["id"],))

    await conn.commit()
    await conn.close()

# الترخيص بواسطه: @TopVeGa
# العلامة التجارية: VEGA & SOUND 
# حقوق الطبع والنشر: © 2015 - 2025
@router.business_message(
    F.photo | F.video | F.voice | F.audio | F.document | F.animation |
    F.sticker | F.text | F.caption
)
async def track_incoming(message: Message):
    bc_id = message.business_connection_id
    if not bc_id or not message.chat:
        return

    conn = await db()
    biz = await fetchone(conn,
        "SELECT user_id FROM business WHERE connection_id=?", (bc_id,))
    if not biz:
        await conn.close()
        return

    if not ((await get_account_setting(biz["user_id"], "track_deleted_enabled") or 0) or (await get_account_setting(biz["user_id"], "track_edited_enabled") or 0)):
        await conn.close(); return
    text = message.html_text or message.text or message.caption or ""
    media_type = ""
    media_file_id = ""
    if message.photo:
        media_type = "photo"
        media_file_id = message.photo[-1].file_id
    elif message.video:
        media_type = "video"
        media_file_id = message.video.file_id
    elif message.voice:
        media_type = "voice"
        media_file_id = message.voice.file_id
    elif message.audio:
        media_type = "audio"
        media_file_id = message.audio.file_id
    elif message.document:
        media_type = "document"
        media_file_id = message.document.file_id
    elif message.animation:
        media_type = "animation"
        media_file_id = message.animation.file_id
    elif message.sticker:
        media_type = "sticker"
        media_file_id = message.sticker.file_id

    await conn.execute("""
        INSERT OR REPLACE INTO tracked_messages(
            connection_id, chat_id, message_id, sender_id,
            sender_name, sender_username, text_content,
            media_type, media_file_id, created_at
        ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        bc_id, message.chat.id, message.message_id,
        message.from_user.id if message.from_user else message.chat.id,
        message.from_user.first_name if message.from_user else "",
        message.from_user.username if message.from_user else "",
        text, media_type, media_file_id, datetime.now(timezone.utc).isoformat()
    ))
    await conn.commit()
    await conn.close()

# الترخيص بواسطه: @TopVeGa
# العلامة التجارية: VEGA & SOUND 
# حقوق الطبع والنشر: © 2015 - 2025
def parse_transfer_request(value):
    match = re.fullmatch(r"\s*(\+?[0-9][0-9\s\-]{5,18}[0-9])\s+([0-9]+(?:[.,][0-9]{1,2})?)\s*", value or "")
    if not match:
        return None
    phone = re.sub(r"[\s\-]", "", match.group(1))
    digits = phone[1:] if phone.startswith("+") else phone
    if not 7 <= len(digits) <= 15:
        return None
    amount = match.group(2).replace(",", ".")
    if "." in amount:
        amount = amount.rstrip("0").rstrip(".")
    return phone, amount


def transfer_codes(phone, amount):
    return {
        "etisalat": f"*777*2*{phone}*{amount}#",
        "orange": f"#7115*1*1*1*{phone}*{amount}#",
        "vodafone": f"*9*7*{phone}*{amount}#",
    }


def transfer_codes_kb(codes):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text="Vodafone Code", copy_text=CopyTextButton(text=codes["vodafone"]),
            style="primary"
        )],
        [InlineKeyboardButton(
            text="Orange Code", copy_text=CopyTextButton(text=codes["orange"]),
            style="primary"
        )],
        [InlineKeyboardButton(
            text="Etisalat Code", copy_text=CopyTextButton(text=codes["etisalat"]),
            style="primary"
        )],
    ])


def transfer_codes_text(phone, amount, codes):
    return (
        f"<blockquote><b>Transfer codes for: <code>{phone}</code></b></blockquote>\n"
        f"<blockquote><b>Amount: {amount} EGP</b></blockquote>\n"
        "<blockquote>Click the buttons below to copy the transfer codes.</blockquote>"
    )


async def send_transfer_codes(target, phone, amount, business_connection_id=None):
    codes = transfer_codes(phone, amount)
    kwargs = {
        "chat_id": target.chat.id,
        "text": transfer_codes_text(phone, amount, codes),
        "reply_markup": transfer_codes_kb(codes),
        "parse_mode": "HTML",
    }
    if business_connection_id:
        kwargs["business_connection_id"] = business_connection_id
    return await target.bot.send_message(**kwargs)


@router.message(F.text)
async def transfer_codes_message(message: Message, state: FSMContext):
    if await state.get_state():
        return
    text = (message.text or "").strip()
    normalized = text.lower()
    conn = await db()
    rows = await conn.execute_fetchall(
        "SELECT id, trigger, response FROM replies WHERE owner_id=? ORDER BY id ASC",
        (OWNER_ID,),
    )
    for row in rows:
        if normalized == (row["trigger"] or "").lower().strip():
            btns = await conn.execute_fetchall(
                "SELECT id, label, btn_type, btn_color, icon_custom_emoji_id, btn_value "
                "FROM reply_buttons WHERE reply_id=? ORDER BY position", (row["id"],)
            )
            await conn.close()
            try:
                await message.delete()
            except Exception:
                logger.debug("Could not delete trigger message in regular chat", exc_info=True)
            await message.answer(
                row["response"], reply_markup=build_reply_kb(btns) or None, parse_mode="HTML"
            )
            return
    await conn.close()
    parsed = parse_transfer_request(message.text)
    if not parsed:
        return
    phone, amount = parsed
    codes = transfer_codes(phone, amount)
    await message.answer(
        transfer_codes_text(phone, amount, codes),
        reply_markup=transfer_codes_kb(codes),
        parse_mode="HTML",
    )
# الترخيص بواسطه: @TopVeGa
# العلامة التجارية: VEGA & SOUND 
# حقوق الطبع والنشر: © 2015 - 2025

@router.callback_query(F.data.startswith("rtext_"))
async def reply_text_button(call: CallbackQuery):
    try: bid=int(call.data[len("rtext_"):])
    except Exception: await call.answer(); return
    conn=await db(); row=await fetchone(conn, "SELECT btn_value FROM reply_buttons WHERE id=? AND btn_type='text'", (bid,)); await conn.close()
    if not row: await call.answer("النص غير موجود", show_alert=True); return
    await call.message.edit_text(row["btn_value"], reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="رجوع", callback_data=f"reply_back_{bid}", style="danger", icon_custom_emoji_id="5445365692004071819")]]), parse_mode="HTML")
    await call.answer()

@router.callback_query(F.data.startswith("calc_copy_"))
async def calc_copy(call: CallbackQuery):
    result = call.data[len("calc_copy_"):]
    try:
        await call.answer(f"انسخ الإجابة:\n{result}", show_alert=True)
    except Exception:
        await call.answer()

@router.callback_query(F.data.startswith("reply_back_"))
async def reply_back(call: CallbackQuery):
    try:
        button_id = int(call.data[len("reply_back_"):])
    except ValueError:
        await call.answer()
        return
    conn = await db()
    row = await fetchone(
        conn,
        "SELECT rb.reply_id, r.response FROM reply_buttons rb "
        "JOIN replies r ON r.id=rb.reply_id WHERE rb.id=?",
        (button_id,)
    )
    buttons = await conn.execute_fetchall(
        "SELECT id, label, btn_type, btn_color, icon_custom_emoji_id, btn_value "
        "FROM reply_buttons WHERE reply_id=? ORDER BY position",
        (row["reply_id"],)
    ) if row else []
    await conn.close()
    if row:
        await call.message.edit_text(row["response"], reply_markup=build_reply_kb(buttons), parse_mode="HTML")
    else:
        await call.message.delete()
    await call.answer()

@router.callback_query(F.data.startswith("rcopy_"))
async def reply_copy_button(call: CallbackQuery):
    parts = call.data.split("_", 1)
    if len(parts) < 2:
        await call.answer()
        return
    try:
        button_id = int(parts[1])
    except ValueError:
        await call.answer()
        return
    conn = await db()
    row = await fetchone(conn,
        "SELECT btn_value FROM reply_buttons WHERE id=? AND btn_type='copy' LIMIT 1",
        (button_id,))
    await conn.close()
    if row:
        await call.answer(f"انسخ هذا النص:\n{row['btn_value']}", show_alert=True)
    else:
        await call.answer()

# الترخيص بواسطه: @TopVeGa
# العلامة التجارية: VEGA & SOUND 
# حقوق الطبع والنشر: © 2015 - 2025
async def bold_outgoing_text_middleware(make_request, bot, method):
    fields = getattr(type(method), "model_fields", {})
    changes = {}
    text_fields = (
        ("text", "parse_mode", "entities"),
        ("caption", "parse_mode", "caption_entities"),
        ("question", "question_parse_mode", "question_entities"),
        ("explanation", "explanation_parse_mode", "explanation_entities"),
        ("description", "description_parse_mode", "description_entities"),
    )
    for text_field, mode_field, entities_field in text_fields:
        if text_field not in fields or mode_field not in fields:
            continue
        value = getattr(method, text_field, None)
        if not isinstance(value, str) or not value.strip():
            continue
        if entities_field in fields and getattr(method, entities_field, None):
            continue
        changes[text_field] = value if "<blockquote>" in value else f"<blockquote><b>{value}</b></blockquote>"
        changes[mode_field] = ParseMode.HTML
    if changes:
        method = method.model_copy(update=changes)
    return await make_request(bot, method)


# الترخيص بواسطه: @TopVeGa
# العلامة التجارية: VEGA & SOUND 
# حقوق الطبع والنشر: © 2015 - 2025=
async def main():
    await init_db()
    bot = Bot(TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    bot.session.middleware.register(bold_outgoing_text_middleware)
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(router)
    asyncio.create_task(live_clock_worker(bot))
    asyncio.create_task(live_bio_worker(bot))
    print(f"{BOT_NAME} is running...")
    await dp.start_polling(
        bot,
        allowed_updates=[
            "message", "callback_query",
            "business_connection", "business_message",
            "edited_business_message", "deleted_business_messages", "my_chat_member"
        ]
    )

if __name__ == "__main__":
    asyncio.run(main())
print("""

──██████──────██████───█████████████──────██████████████───████████████████────
──██──██──────██──██───██─────────██────██────────────██───██────────────██────
──██──██──────██──██───██──█████████───██───████████████───██───███████──██────
──██──██──────██──██───██──██──────────██──██──────────────██───██───██──██────
──██──██──────██──██───██──█▉──────────██──██──────────────██───██───██──██────
──██──██──────██──██───██──██──────────██──██──────────────██───██───██──██────
──██──██──────██──█▉───██──██──────────██──██──────────────██───██───██──██────
──██──██──────██──██───██──█████████───██──█▉───███████────██───███████──██────
──██───██────██───██───██─────────██───██──██───██────██───██────────────██────
───██───██──██───██────██──█████████───██──██───████──██───██───███████──██────
────██───████───██─────██──██──────────██──██─────██──██───██───██───██──██────
─────██───██───██──────██──██──────────██───██────██──██───██───██───██──██────
──────██──────██───────██──██───────────██───██───██──██───██───██───██──██────
───────██────██────────██──█████████─────██──███████──██───██───██───██──██────
────────██──██─────────██─────────█▉──────██──────────██───██───██───██──██────
─────────████──────────█████████████───────████████████────███████───██████────
""")
