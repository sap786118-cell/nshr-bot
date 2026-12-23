import os
import re
import html
import asyncio
import datetime
import sqlite3
from contextlib import closing
from aiohttp import web
from pyrogram import Client, filters
from pyrogram.enums import ParseMode, MessageEntityType, ChatType
from pyrogram.errors import FloodWait, MessageNotModified
from pyrogram.types import InlineKeyboardMarkup, InlineKeyboardButton

# --- إعدادات الحساب والربط ---
API_ID = int((os.environ.get("API_ID") or "33057479").strip())
API_HASH = (os.environ.get("API_HASH") or "0adc25ac386d50e8ee9f3b987863c4c0").strip()
OWNER_USERNAME = (os.environ.get("OWNER_USERNAME") or "sclza").lstrip("@").strip()
OWNER_ID = (os.environ.get("OWNER_ID") or "").strip()
BOT_USERNAME = (os.environ.get("BOT_USERNAME") or "toSclbot").lstrip("@").strip()
BOT_TOKEN = (
    os.environ.get("BOT_TOKEN")
    or "8996776697:AAFquiMkylAqhbf_G5FbGYXSVnVa9LZ4k3A"
).strip()

DB_FILE = "autoposter_persistent.db"
DEFAULT_TARGET = "@YourTargetGroupOrChannel"
DIVIDER = "──────────────────────"

COMMANDS = [
    "poster",
    "start",
    "add",
    "queue",
    "channel",
    "interval",
    "clear_sent",
    "add_admin",
    "del_admin",
    "admins",
    "set_emoji",
    "clear_emojis",
    "cancel",
    "myid",
]

EMOJI_SLOTS = {
    "title": "عنوان اللوحة",
    "owner": "شارة المالك",
    "target": "هدف النشر",
    "timer": "الفاصل الزمني",
    "queue": "الطابور",
    "ok": "تأكيد العملية",
    "err": "تنبيه أو خطأ",
}

ACTIVE_STATES = {}

app = Client("my_telegram_account", api_id=API_ID, api_hash=API_HASH)
control_bot = (
    Client(
        "control_bot_memory",
        api_id=API_ID,
        api_hash=API_HASH,
        bot_token=BOT_TOKEN,
        in_memory=True,
    )
    if BOT_TOKEN
    else None
)


# --- خادم الويب (aiohttp) لفتح المنفذ فوراً على Render ---
async def start_web_server():
    async def home(request):
        return web.Response(text=f"Auto-Poster Bot (@{BOT_USERNAME}) is active!")

    web_app = web.Application()
    web_app.router.add_get("/", home)

    runner = web.AppRunner(web_app)
    await runner.setup()
    port = int((os.environ.get("PORT") or "10000").strip())
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()
    print(f"Web server listening on 0.0.0.0:{port}", flush=True)
    return runner


# --- قاعدة البيانات ---
def get_db():
    conn = sqlite3.connect(DB_FILE, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with closing(get_db()) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS posts_queue (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                content TEXT,
                content_format TEXT DEFAULT 'plain',
                media_type TEXT DEFAULT 'text',
                media_path TEXT,
                status TEXT DEFAULT 'pending',
                created_at TEXT
            )
        """)
        cols = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(posts_queue)").fetchall()
        }
        if "content_format" not in cols:
            conn.execute(
                "ALTER TABLE posts_queue ADD COLUMN content_format TEXT DEFAULT 'plain'"
            )
        conn.execute("""
            CREATE TABLE IF NOT EXISTS admins (
                admin_id INTEGER PRIMARY KEY
            )
        """)
        conn.commit()


init_db()


def esc(value):
    return html.escape(str("" if value is None else value))


def set_setting(key, value):
    with closing(get_db()) as conn:
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
        conn.commit()


def delete_setting(key):
    with closing(get_db()) as conn:
        conn.execute("DELETE FROM settings WHERE key = ?", (key,))
        conn.commit()


def get_setting(key, default=None):
    with closing(get_db()) as conn:
        row = conn.execute(
            "SELECT value FROM settings WHERE key = ?", (key,)
        ).fetchone()
    if row and row["value"] is not None and row["value"] != "":
        return row["value"]
    return default


def ce(slot):
    eid = get_setting(f"emoji_{slot}", "")
    if eid and str(eid).isdigit():
        return f'<emoji id="{eid}">▪</emoji> '
    return ""


def clear_all_emojis():
    for slot in EMOJI_SLOTS:
        delete_setting(f"emoji_{slot}")


def extract_custom_emoji_id(message):
    if not message:
        return None
    entities = list(message.entities or []) + list(message.caption_entities or [])
    for ent in entities:
        if ent.type == MessageEntityType.CUSTOM_EMOJI and getattr(
            ent, "custom_emoji_id", None
        ):
            return str(ent.custom_emoji_id)
    raw = (message.text or "").strip()
    if raw.isdigit() and len(raw) >= 10:
        return raw
    return None


def is_owner(user):
    if not user or getattr(user, "is_bot", False):
        return False
    if getattr(user, "is_self", False):
        return True
    if OWNER_ID and OWNER_ID.isdigit() and str(user.id) == OWNER_ID:
        return True
    target = OWNER_USERNAME.lstrip("@").strip().lower()
    if target:
        if user.username and user.username.lstrip("@").lower() == target:
            return True
        for u in getattr(user, "usernames", None) or []:
            uname = getattr(u, "username", None)
            if uname and uname.lstrip("@").lower() == target:
                return True
    return False


def is_admin(user):
    if not user or getattr(user, "is_bot", False):
        return False
    if is_owner(user):
        return True
    with closing(get_db()) as conn:
        row = conn.execute(
            "SELECT 1 FROM admins WHERE admin_id = ?", (user.id,)
        ).fetchone()
    return bool(row)


def list_admin_ids():
    with closing(get_db()) as conn:
        rows = conn.execute("SELECT admin_id FROM admins ORDER BY admin_id ASC").fetchall()
    return [row["admin_id"] for row in rows]


def state_key(scope, uid):
    return f"{scope}_{uid}"


def set_state(scope, uid, state, chat_id=None):
    k = state_key(scope, uid)
    chat_str = str(chat_id) if chat_id is not None else ""
    ACTIVE_STATES[k] = (state, chat_str)
    set_setting(f"state_{k}", state)
    set_setting(f"state_chat_{k}", chat_str)


def get_state(scope, uid):
    k = state_key(scope, uid)
    if k in ACTIVE_STATES:
        return ACTIVE_STATES[k]
    state = get_setting(f"state_{k}", "") or ""
    chat_str = get_setting(f"state_chat_{k}", "") or ""
    ACTIVE_STATES[k] = (state, chat_str)
    return ACTIVE_STATES[k]


def parse_chat_id(target):
    if target is None:
        return None
    t = str(target).strip()
    if not t:
        return None
    if (t.startswith("-") and t[1:].isdigit()) or t.isdigit():
        return int(t)
    return t


def format_duration(raw_seconds):
    try:
        s = int(raw_seconds)
    except (TypeError, ValueError):
        return str(raw_seconds)
    if s % 3600 == 0 and s >= 3600:
        return f"{s} ثانية ({s // 3600} ساعة)"
    if s % 60 == 0 and s >= 60:
        return f"{s} ثانية ({s // 60} دقيقة)"
    return f"{s} ثانية"


def get_queue_counts():
    with closing(get_db()) as conn:
        pending = conn.execute(
            "SELECT COUNT(*) FROM posts_queue WHERE status = 'pending'"
        ).fetchone()[0]
        sent = conn.execute(
            "SELECT COUNT(*) FROM posts_queue WHERE status = 'sent'"
        ).fetchone()[0]
        failed = conn.execute(
            "SELECT COUNT(*) FROM posts_queue WHERE status = 'failed'"
        ).fetchone()[0]
    return pending, sent, failed


def get_next_post_preview():
    with closing(get_db()) as conn:
        post = conn.execute(
            "SELECT * FROM posts_queue WHERE status = 'pending' ORDER BY id ASC LIMIT 1"
        ).fetchone()
    if not post:
        return None

    raw = post["content"] or ""
    cleaned = re.sub(r'<emoji\s+id="\d+">.*?</emoji>', "[رمز مميز]", raw)
    cleaned = re.sub(r"<[^>]+>", "", cleaned).strip()
    if len(cleaned) > 180:
        cleaned = cleaned[:180] + "..."

    type_map = {"text": "نص", "photo": "صورة", "video": "فيديو"}
    mtype = type_map.get(post["media_type"] or "text", "نص")
    return post["id"], mtype, cleaned


def clear_sent_posts():
    with closing(get_db()) as conn:
        rows = conn.execute(
            "SELECT media_path FROM posts_queue "
            "WHERE status = 'sent' AND media_path IS NOT NULL AND media_path != ''"
        ).fetchall()
        deleted = conn.execute("DELETE FROM posts_queue WHERE status = 'sent'").rowcount
        conn.commit()

    downloads_abs = os.path.abspath("downloads")
    for row in rows:
        path = row["media_path"]
        if path and os.path.exists(path):
            try:
                os.remove(path)
                parent = os.path.abspath(os.path.dirname(path))
                if (
                    parent != downloads_abs
                    and parent.startswith(downloads_abs + os.sep)
                    and not os.listdir(parent)
                ):
                    os.rmdir(parent)
            except OSError:
                pass
    return deleted


def extract_content_and_format(message, strip_command=False):
    source = message.text if message.text else message.caption
    if not source:
        return "", "plain"

    plain_str = str(source)
    if strip_command:
        plain_parts = plain_str.split(None, 1)
        if len(plain_parts) < 2 or not plain_parts[1].strip():
            return "", "plain"
        html_str = getattr(source, "html", None)
        if html_str:
            html_parts = html_str.split(None, 1)
            if len(html_parts) > 1 and html_parts[0].startswith("/"):
                return html_parts[1].strip(), "html"
        return esc(plain_parts[1].strip()), "html"

    html_str = getattr(source, "html", None)
    if html_str is not None:
        return html_str, "html"
    return esc(plain_str), "html"


# --- القوائم والأزرار ---
def main_menu_kb(user):
    role_label = "لوحة المالك" if is_owner(user) else "لوحة المشرف"
    rows = []
    if is_admin(user):
        rows.append([InlineKeyboardButton(role_label, callback_data="poster_admin")])
    rows.extend([
        [
            InlineKeyboardButton("+ إضافة منشور", callback_data="poster_add"),
            InlineKeyboardButton("حالة الطابور", callback_data="poster_queue"),
        ],
        [
            InlineKeyboardButton("هدف النشر", callback_data="poster_channel"),
            InlineKeyboardButton("الفاصل الزمني", callback_data="poster_interval"),
        ],
        [
            InlineKeyboardButton("معاينة القادم", callback_data="poster_preview"),
            InlineKeyboardButton("تحديث الحالة", callback_data="poster_refresh"),
        ],
    ])
    return InlineKeyboardMarkup(rows)


def admin_menu_kb(user):
    rows = [
        [
            InlineKeyboardButton("تعيين الهدف", callback_data="poster_channel"),
            InlineKeyboardButton("ضبط الفاصل", callback_data="poster_interval"),
        ],
        [
            InlineKeyboardButton("معاينة الطابور", callback_data="poster_queue"),
            InlineKeyboardButton("تفريغ المرسل", callback_data="poster_clear_sent"),
        ],
    ]
    if is_owner(user):
        rows.append([
            InlineKeyboardButton("إدارة المشرفين", callback_data="poster_admins"),
            InlineKeyboardButton("الرموز المميزة", callback_data="poster_emojis"),
        ])
    rows.append([InlineKeyboardButton("‹ القائمة الرئيسية", callback_data="poster_home")])
    return InlineKeyboardMarkup(rows)


def admins_menu_kb():
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("+ إضافة مشرف", callback_data="poster_add_admin"),
            InlineKeyboardButton("− إزالة مشرف", callback_data="poster_del_admin"),
        ],
        [InlineKeyboardButton("عرض المشرفين", callback_data="poster_list_admins")],
        [InlineKeyboardButton("‹ لوحة المالك", callback_data="poster_admin")],
    ])


def emojis_menu_kb():
    items = list(EMOJI_SLOTS.items())
    rows = []
    for i in range(0, len(items), 2):
        row = []
        for slot, label in items[i : i + 2]:
            status = "مضبوط" if get_setting(f"emoji_{slot}", "") else "فارغ"
            row.append(
                InlineKeyboardButton(
                    f"{label} · {status}",
                    callback_data=f"poster_emoji_{slot}",
                )
            )
        rows.append(row)
    rows.append([InlineKeyboardButton("مسح جميع الرموز", callback_data="poster_clear_emojis")])
    rows.append([InlineKeyboardButton("‹ لوحة المالك", callback_data="poster_admin")])
    return InlineKeyboardMarkup(rows)


def back_menu_kb(back_to="poster_home", label="‹ رجوع"):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(label, callback_data=back_to)]
    ])


def cancel_menu_kb(back_to="poster_home"):
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("× إلغاء", callback_data="poster_cancel"),
            InlineKeyboardButton("الرئيسية", callback_data=back_to),
        ]
    ])


# --- نصوص الواجهة ---
def build_panel_text(user, with_commands=True):
    current_channel = get_setting("target_channel", DEFAULT_TARGET)
    interval_sec = get_setting("post_interval", "3600")
    pending, sent, failed = get_queue_counts()
    role = "المالك" if is_owner(user) else "مشرف"
    uname = f"@{esc(user.username)}" if user.username else "بدون يوزر"

    lines = [
        f"{ce('title')}<b>لوحة النشر التلقائي (@{esc(BOT_USERNAME)})</b>",
        DIVIDER,
        f"{ce('owner')}<b>الصلاحية:</b> {role} ({uname})",
        f"{ce('target')}<b>الهدف الحالي:</b> <code>{esc(current_channel)}</code>",
        f"{ce('timer')}<b>الفاصل الزمني:</b> <code>{esc(format_duration(interval_sec))}</code>",
        f"{ce('queue')}<b>الطابور:</b> معلق <code>{pending}</code> · مرسل <code>{sent}</code> · فشل <code>{failed}</code>",
    ]

    if with_commands:
        lines.extend([
            DIVIDER,
            "<b>الأوامر السريعة:</b>",
            "• <code>/add</code> — إضافة منشور (نص أو صورة أو فيديو)",
            "• <code>/queue</code> — عرض حالة الطابور والمعاينة",
            "• <code>/channel</code> — تعيين قناة أو مجموعة النشر",
            "• <code>/interval</code> — ضبط الفاصل الزمني بالثواني",
            "• <code>/clear_sent</code> — تفريغ المرسل وحذف ملفاته",
        ])
        if is_owner(user):
            lines.extend([
                "• <code>/add_admin</code> — إضافة مشرف بالـ ID",
                "• <code>/del_admin</code> — إزالة مشرف بالـ ID",
                "• <code>/admins</code> — عرض قائمة المشرفين",
                "• <code>/set_emoji</code> — حفظ إيموجي تيليجرام مميز",
                "• <code>/clear_emojis</code> — مسح الرموز المميزة",
            ])
        lines.extend([
            "• <code>/myid</code> — عرض ID حسابك وحالة المالك",
            "• <code>/cancel</code> — إلغاء العملية الحالية",
        ])

    return "\n".join(lines)


def build_queue_text():
    pending, sent, failed = get_queue_counts()
    preview = get_next_post_preview()
    lines = [
        f"{ce('queue')}<b>حالة طابور النشر</b>",
        DIVIDER,
        f"• بانتظار النشر: <code>{pending}</code>",
        f"• تم نشره: <code>{sent}</code>",
        f"• فشل النشر: <code>{failed}</code>",
    ]
    if preview:
        pid, mtype, text = preview
        lines.extend([
            DIVIDER,
            f"<b>المنشور التالي (#{pid} · {mtype}):</b>",
            esc(text) if text else "وسائط بدون وصف.",
        ])
    return "\n".join(lines)


def build_emojis_text():
    lines = [
        f"{ce('title')}<b>إدارة الرموز المميزة</b>",
        DIVIDER,
        "اختر موضعاً ثم أرسل إيموجي تيليجرام مميز من لوحة الإيموجيات أو أرسل معرّفه الرقمي.",
        "",
    ]
    for slot, label in EMOJI_SLOTS.items():
        eid = get_setting(f"emoji_{slot}", "")
        mark = f"{ce(slot)}مضبوط (<code>{esc(eid)}</code>)" if eid else "غير مضبوط"
        lines.append(f"• <b>{label}</b> (<code>{slot}</code>): {mark}")
    return "\n".join(lines)


def build_admins_text():
    admins = list_admin_ids()
    lines = [
        f"{ce('owner')}<b>قائمة المشرفين</b>",
        DIVIDER,
        f"• المالك: <code>@{esc(OWNER_USERNAME)}</code>",
    ]
    if admins:
        for aid in admins:
            lines.append(f"• مشرف: <code>{aid}</code>")
    else:
        lines.append("• لا يوجد مشرفون إضافيون حالياً.")
    return "\n".join(lines)


async def respond(message, text, reply_markup=None, edit_self=False):
    user = message.from_user
    kwargs = {"parse_mode": ParseMode.HTML}
    if reply_markup is not None:
        kwargs["reply_markup"] = reply_markup
    if edit_self and user and getattr(user, "is_self", False):
        try:
            await message.edit_text(text, **kwargs)
            return
        except MessageNotModified:
            return
    await message.reply_text(text, **kwargs)


async def safe_edit_callback(call, text, reply_markup=None):
    try:
        await call.message.edit_text(
            text, parse_mode=ParseMode.HTML, reply_markup=reply_markup
        )
    except MessageNotModified:
        pass


# --- منطق معالجة المدخلات المشترك بين Userbot و Bot ---
async def process_state_input(message, scope, user, is_bot_mode=False):
    uid = str(user.id)
    state, state_chat = get_state(scope, uid)
    if not state or not is_admin(user):
        return False
    if state_chat and str(message.chat.id) != state_chat:
        return False

    home_kb = main_menu_kb(user) if is_bot_mode else None
    admin_kb = admin_menu_kb(user) if is_bot_mode else None
    admins_kb = admins_menu_kb() if is_bot_mode else None
    emojis_kb = emojis_menu_kb() if is_bot_mode else None

    if state == "awaiting_post":
        media_type = "text"
        media_path = ""
        content, content_format = extract_content_and_format(message, strip_command=False)

        if message.photo or message.video:
            download_dir = os.path.join("downloads", f"{scope}_{message.chat.id}_{message.id}")
            os.makedirs(download_dir, exist_ok=True)
            media_type = "photo" if message.photo else "video"
            media_path = await message.download(file_name=f"{download_dir}/") or ""
            if not media_path:
                await respond(
                    message,
                    f"{ce('err')}تعذر تنزيل الوسائط، حاول إرسالها مرة أخرى.",
                    reply_markup=cancel_menu_kb() if is_bot_mode else None,
                )
                return True

        if not content.strip() and not media_path:
            await respond(
                message,
                f"{ce('err')}أرسل نصاً أو صورة أو فيديو لإضافته للطابور.",
                reply_markup=cancel_menu_kb() if is_bot_mode else None,
            )
            return True

        with closing(get_db()) as conn:
            conn.execute(
                "INSERT INTO posts_queue (content, content_format, media_type, media_path, status, created_at) "
                "VALUES (?, ?, ?, ?, 'pending', ?)",
                (
                    content,
                    content_format,
                    media_type,
                    media_path,
                    datetime.datetime.now().isoformat(),
                ),
            )
            conn.commit()
        set_state(scope, uid, "")
        await respond(
            message,
            f"{ce('ok')}تمت إضافة المنشور إلى الطابور بنجاح.",
            reply_markup=home_kb,
        )
        return True

    if state == "awaiting_channel":
        target = (message.text or "").strip()
        if not target:
            await respond(
                message,
                f"{ce('err')}أرسل معرفاً صحيحاً للقناة أو المجموعة.",
                reply_markup=cancel_menu_kb() if is_bot_mode else None,
            )
            return True
        set_setting("target_channel", target)
        set_state(scope, uid, "")
        await respond(
            message,
            f"{ce('ok')}تم تحديث هدف النشر إلى: <code>{esc(target)}</code>",
            reply_markup=home_kb,
        )
        return True

    if state == "awaiting_interval":
        raw = (message.text or "").strip()
        if not raw.isdigit() or int(raw) < 10:
            await respond(
                message,
                f"{ce('err')}أرسل رقماً صحيحاً بالثواني (10 ثوانٍ أو أكثر).",
                reply_markup=cancel_menu_kb() if is_bot_mode else None,
            )
            return True
        set_setting("post_interval", str(int(raw)))
        set_state(scope, uid, "")
        await respond(
            message,
            f"{ce('ok')}تم ضبط الفاصل الزمني إلى <code>{esc(format_duration(int(raw)))}</code>.",
            reply_markup=home_kb,
        )
        return True

    if state == "awaiting_admin_id" and is_owner(user):
        raw = (message.text or "").strip()
        if not raw.isdigit():
            await respond(
                message,
                f"{ce('err')}أرسل ID رقمياً صحيحاً.",
                reply_markup=cancel_menu_kb("poster_admins") if is_bot_mode else None,
            )
            return True
        with closing(get_db()) as conn:
            conn.execute(
                "INSERT OR IGNORE INTO admins (admin_id) VALUES (?)",
                (int(raw),),
            )
            conn.commit()
        set_state(scope, uid, "")
        await respond(
            message,
            f"{ce('ok')}تمت إضافة المشرف <code>{int(raw)}</code> بنجاح.",
            reply_markup=admins_kb or admin_kb,
        )
        return True

    if state == "awaiting_del_admin_id" and is_owner(user):
        raw = (message.text or "").strip()
        if not raw.isdigit():
            await respond(
                message,
                f"{ce('err')}أرسل ID رقمياً صحيحاً.",
                reply_markup=cancel_menu_kb("poster_admins") if is_bot_mode else None,
            )
            return True
        with closing(get_db()) as conn:
            removed = conn.execute(
                "DELETE FROM admins WHERE admin_id = ?",
                (int(raw),),
            ).rowcount
            conn.commit()
        set_state(scope, uid, "")
        msg = (
            f"{ce('ok')}تمت إزالة المشرف <code>{int(raw)}</code>."
            if removed
            else f"{ce('err')}المعرّف <code>{int(raw)}</code> غير موجود في قائمة المشرفين."
        )
        await respond(message, msg, reply_markup=admins_kb or admin_kb)
        return True

    if state.startswith("awaiting_emoji:") and is_owner(user):
        slot = state.split(":", 1)[1]
        if slot not in EMOJI_SLOTS:
            set_state(scope, uid, "")
            return True
        eid = extract_custom_emoji_id(message)
        if not eid:
            await respond(
                message,
                f"{ce('err')}لم يتم العثور على إيموجي تيليجرام مميز في الرسالة. أرسل إيموجي مميز من قائمة تيليجرام أو معرّفه الرقمي.",
                reply_markup=cancel_menu_kb("poster_emojis") if is_bot_mode else None,
            )
            return True
        set_setting(f"emoji_{slot}", eid)
        set_state(scope, uid, "")
        await respond(
            message,
            f"{ce('ok')}تم حفظ الرمز المميز لموضع <b>{EMOJI_SLOTS[slot]}</b>:\n{ce(slot)}معرّف الرمز: <code>{esc(eid)}</code>",
            reply_markup=emojis_kb,
        )
        return True

    return False


# --- أوامر الحساب الشخصي (Userbot) ---
@app.on_message(filters.command("myid") & (filters.private | filters.me))
async def user_myid_cmd(client, message):
    user = message.from_user
    if not user:
        return
    await respond(
        message,
        f"• ID: <code>{user.id}</code>\n"
        f"• Username: <code>@{esc(user.username or 'بدون يوزر')}</code>\n"
        f"• المالك؟ <code>{'نعم' if is_owner(user) else 'لا'}</code>\n"
        f"• OWNER_USERNAME: <code>@{esc(OWNER_USERNAME)}</code>",
        edit_self=True,
    )


@app.on_message(filters.command(["poster", "start"]))
async def user_panel_cmd(client, message):
    user = message.from_user
    if not user or getattr(user, "is_bot", False):
        return
    if not is_admin(user):
        if message.chat.type == ChatType.PRIVATE:
            print(
                f"Denied /poster from id={user.id}, username=@{user.username} (expected @{OWNER_USERNAME})",
                flush=True,
            )
        return
    set_state("user", str(user.id), "")
    await respond(message, build_panel_text(user, with_commands=True), edit_self=True)


@app.on_message(filters.command("cancel"))
async def user_cancel_cmd(client, message):
    user = message.from_user
    if not user or not is_admin(user):
        return
    set_state("user", str(user.id), "")
    await respond(message, f"{ce('ok')}تم إلغاء العملية الحالية.", edit_self=True)


@app.on_message(filters.command("queue"))
async def user_queue_cmd(client, message):
    user = message.from_user
    if not user or not is_admin(user):
        return
    await respond(message, build_queue_text(), edit_self=True)


@app.on_message(filters.command("add"))
async def user_add_cmd(client, message):
    user = message.from_user
    if not user or not is_admin(user):
        return
    uid = str(user.id)
    content, content_format = extract_content_and_format(message, strip_command=True)

    if content or message.photo or message.video:
        media_type = "text"
        media_path = ""
        if message.photo or message.video:
            download_dir = os.path.join("downloads", f"user_{message.chat.id}_{message.id}")
            os.makedirs(download_dir, exist_ok=True)
            media_type = "photo" if message.photo else "video"
            media_path = await message.download(file_name=f"{download_dir}/") or ""
            if not media_path:
                await respond(message, f"{ce('err')}تعذر تنزيل الوسائط، حاول مجدداً.")
                return

        if not content.strip() and not media_path:
            await respond(message, f"{ce('err')}أرسل نصاً أو وسائط صالحة بعد الأمر.")
            return

        with closing(get_db()) as conn:
            conn.execute(
                "INSERT INTO posts_queue (content, content_format, media_type, media_path, status, created_at) "
                "VALUES (?, ?, ?, ?, 'pending', ?)",
                (
                    content,
                    content_format,
                    media_type,
                    media_path,
                    datetime.datetime.now().isoformat(),
                ),
            )
            conn.commit()
        set_state("user", uid, "")
        await respond(message, f"{ce('ok')}تمت إضافة المنشور إلى الطابور بنجاح.")
        return

    set_state("user", uid, "awaiting_post", message.chat.id)
    await respond(
        message,
        f"{ce('title')}<b>إضافة منشور للطابور</b>\n{DIVIDER}\n"
        "أرسل الآن نص المنشور أو صورة/فيديو مع وصف، أو أرسل <code>/cancel</code> للإلغاء.",
        edit_self=True,
    )


@app.on_message(filters.command("channel"))
async def user_channel_cmd(client, message):
    user = message.from_user
    if not user or not is_admin(user):
        return
    uid = str(user.id)
    if message.command and len(message.command) > 1:
        target = message.command[1].strip()
        set_setting("target_channel", target)
        set_state("user", uid, "")
        await respond(message, f"{ce('ok')}تم تحديث هدف النشر إلى: <code>{esc(target)}</code>")
        return
    set_state("user", uid, "awaiting_channel", message.chat.id)
    await respond(
        message,
        f"{ce('target')}<b>تعيين هدف النشر</b>\n{DIVIDER}\n"
        "أرسل معرف القناة/المجموعة مثل <code>@ChannelUsername</code> أو الـ ID الرقمي، أو <code>/cancel</code> للإلغاء.",
        edit_self=True,
    )


@app.on_message(filters.command("interval"))
async def user_interval_cmd(client, message):
    user = message.from_user
    if not user or not is_admin(user):
        return
    uid = str(user.id)
    if message.command and len(message.command) > 1:
        raw = message.command[1].strip()
        if not raw.isdigit() or int(raw) < 10:
            await respond(message, f"{ce('err')}أرسل رقماً صحيحاً بالثواني (10 أو أكثر).")
            return
        set_setting("post_interval", str(int(raw)))
        set_state("user", uid, "")
        await respond(
            message,
            f"{ce('ok')}تم ضبط الفاصل الزمني إلى <code>{esc(format_duration(int(raw)))}</code>.",
        )
        return
    set_state("user", uid, "awaiting_interval", message.chat.id)
    await respond(
        message,
        f"{ce('timer')}<b>ضبط الفاصل الزمني</b>\n{DIVIDER}\n"
        "أرسل عدد الثواني بين كل دورة نشر (مثال: <code>3600</code>)، أو <code>/cancel</code> للإلغاء.",
        edit_self=True,
    )


@app.on_message(filters.command("clear_sent"))
async def user_clear_sent_cmd(client, message):
    user = message.from_user
    if not user or not is_admin(user):
        return
    deleted = clear_sent_posts()
    await respond(
        message,
        f"{ce('ok')}تم حذف <code>{deleted}</code> منشوراً مرسلاً مع ملفاته.",
        edit_self=True,
    )


@app.on_message(filters.command("add_admin"))
async def user_add_admin_cmd(client, message):
    user = message.from_user
    if not user or not is_admin(user):
        return
    if not is_owner(user):
        await respond(message, f"{ce('err')}هذا الأمر متاح للمالك فقط.")
        return
    uid = str(user.id)
    if message.command and len(message.command) > 1:
        raw = message.command[1].strip()
        if not raw.isdigit():
            await respond(message, f"{ce('err')}أرسل ID رقمياً صحيحاً.")
            return
        with closing(get_db()) as conn:
            conn.execute("INSERT OR IGNORE INTO admins (admin_id) VALUES (?)", (int(raw),))
            conn.commit()
        set_state("user", uid, "")
        await respond(message, f"{ce('ok')}تمت إضافة المشرف <code>{int(raw)}</code>.")
        return
    set_state("user", uid, "awaiting_admin_id", message.chat.id)
    await respond(
        message,
        f"{ce('owner')}<b>إضافة مشرف جديد</b>\n{DIVIDER}\n"
        "أرسل الـ ID الرقمي للحساب، أو <code>/cancel</code> للإلغاء.",
        edit_self=True,
    )


@app.on_message(filters.command("del_admin"))
async def user_del_admin_cmd(client, message):
    user = message.from_user
    if not user or not is_admin(user):
        return
    if not is_owner(user):
        await respond(message, f"{ce('err')}هذا الأمر متاح للمالك فقط.")
        return
    uid = str(user.id)
    if message.command and len(message.command) > 1:
        raw = message.command[1].strip()
        if not raw.isdigit():
            await respond(message, f"{ce('err')}أرسل ID رقمياً صحيحاً.")
            return
        with closing(get_db()) as conn:
            removed = conn.execute(
                "DELETE FROM admins WHERE admin_id = ?", (int(raw),)
            ).rowcount
            conn.commit()
        set_state("user", uid, "")
        msg = (
            f"{ce('ok')}تمت إزالة المشرف <code>{int(raw)}</code>."
            if removed
            else f"{ce('err')}المعرّف غير موجود."
        )
        await respond(message, msg)
        return
    set_state("user", uid, "awaiting_del_admin_id", message.chat.id)
    await respond(
        message,
        f"{ce('owner')}<b>إزالة مشرف</b>\n{DIVIDER}\n"
        "أرسل الـ ID الرقمي للمشرف المراد إزالته، أو <code>/cancel</code> للإلغاء.",
        edit_self=True,
    )


@app.on_message(filters.command("admins"))
async def user_admins_cmd(client, message):
    user = message.from_user
    if not user or not is_admin(user):
        return
    if not is_owner(user):
        await respond(message, f"{ce('err')}هذا الأمر متاح للمالك فقط.")
        return
    await respond(message, build_admins_text(), edit_self=True)


@app.on_message(filters.command("set_emoji"))
async def user_set_emoji_cmd(client, message):
    user = message.from_user
    if not user or not is_admin(user):
        return
    if not is_owner(user):
        await respond(message, f"{ce('err')}هذا الأمر متاح للمالك فقط.")
        return
    uid = str(user.id)
    if not message.command or len(message.command) < 2:
        await respond(message, build_emojis_text(), edit_self=True)
        return

    slot = message.command[1].strip().lower()
    if slot not in EMOJI_SLOTS:
        slots_str = " · ".join(f"<code>{k}</code>" for k in EMOJI_SLOTS)
        await respond(message, f"{ce('err')}اسم الموضع غير صحيح. المتاح:\n{slots_str}")
        return

    eid = extract_custom_emoji_id(message) or extract_custom_emoji_id(
        message.reply_to_message
    )
    if eid:
        set_setting(f"emoji_{slot}", eid)
        set_state("user", uid, "")
        await respond(
            message,
            f"{ce('ok')}تم حفظ الرمز المميز لموضع <b>{EMOJI_SLOTS[slot]}</b>:\n{ce(slot)}<code>{esc(eid)}</code>",
        )
        return

    set_state("user", uid, f"awaiting_emoji:{slot}", message.chat.id)
    await respond(
        message,
        f"{ce('title')}<b>تعيين رمز: {EMOJI_SLOTS[slot]}</b>\n{DIVIDER}\n"
        "أرسل الآن إيموجي تيليجرام مميز (أو معرّفه الرقمي)، أو <code>/cancel</code> للإلغاء.",
        edit_self=True,
    )


@app.on_message(filters.command("clear_emojis"))
async def user_clear_emojis_cmd(client, message):
    user = message.from_user
    if not user or not is_admin(user):
        return
    if not is_owner(user):
        await respond(message, f"{ce('err')}هذا الأمر متاح للمالك فقط.")
        return
    clear_all_emojis()
    await respond(message, f"{ce('ok')}تم مسح جميع الرموز المميزة.", edit_self=True)


@app.on_message(~filters.command(COMMANDS))
async def user_state_inputs(client, message):
    user = message.from_user
    if not user or getattr(user, "is_bot", False):
        return
    await process_state_input(message, "user", user, is_bot_mode=False)


# --- لوحة الأزرار الشفافة ---
def setup_control_bot(bot):
    @bot.on_message(filters.command(["start", "poster"]) & filters.private)
    async def bot_panel_cmd(client, message):
        user = message.from_user
        if not user or not is_admin(user):
            await respond(message, "هذه اللوحة مخصصة للمالك والمشرفين فقط.")
            return
        set_state("bot", str(user.id), "")
        await respond(
            message,
            build_panel_text(user, with_commands=False),
            reply_markup=main_menu_kb(user),
        )

    @bot.on_message(filters.command("myid") & filters.private)
    async def bot_myid_cmd(client, message):
        user = message.from_user
        if not user:
            return
        await respond(
            message,
            f"• ID: <code>{user.id}</code>\n"
            f"• Username: <code>@{esc(user.username or 'بدون يوزر')}</code>\n"
            f"• المالك؟ <code>{'نعم' if is_owner(user) else 'لا'}</code>",
            reply_markup=main_menu_kb(user) if is_admin(user) else None,
        )

    @bot.on_message(filters.command("cancel") & filters.private)
    async def bot_cancel_cmd(client, message):
        user = message.from_user
        if not user or not is_admin(user):
            return
        set_state("bot", str(user.id), "")
        await respond(
            message,
            f"{ce('ok')}تم إلغاء العملية الحالية.",
            reply_markup=main_menu_kb(user),
        )

    @bot.on_callback_query(filters.regex("^poster_"))
    async def bot_callbacks(client, call):
        user = call.from_user
        if not user or not is_admin(user):
            await call.answer("غير مصرح.", show_alert=True)
            return

        data = call.data
        uid = str(user.id)

        if data in ("poster_home", "poster_refresh"):
            set_state("bot", uid, "")
            await call.answer("تم التحديث" if data == "poster_refresh" else None)
            await safe_edit_callback(
                call,
                build_panel_text(user, with_commands=False),
                reply_markup=main_menu_kb(user),
            )

        elif data == "poster_cancel":
            set_state("bot", uid, "")
            await call.answer("تم الإلغاء")
            await safe_edit_callback(
                call,
                build_panel_text(user, with_commands=False),
                reply_markup=main_menu_kb(user),
            )

        elif data == "poster_admin":
            set_state("bot", uid, "")
            await call.answer()
            await safe_edit_callback(
                call,
                f"{ce('owner')}<b>إعدادات الإدارة والنشر</b>\n{DIVIDER}\nاختر الإجراء المطلوب:",
                reply_markup=admin_menu_kb(user),
            )

        elif data == "poster_add":
            set_state("bot", uid, "awaiting_post", call.message.chat.id)
            await call.answer()
            await safe_edit_callback(
                call,
                f"{ce('title')}<b>إضافة منشور للطابور</b>\n{DIVIDER}\n"
                "أرسل الآن نص المنشور، أو صورة / فيديو مع وصف:",
                reply_markup=cancel_menu_kb("poster_home"),
            )

        elif data in ("poster_queue", "poster_preview"):
            set_state("bot", uid, "")
            await call.answer()
            await safe_edit_callback(
                call,
                build_queue_text(),
                reply_markup=back_menu_kb("poster_home", "‹ القائمة الرئيسية"),
            )

        elif data == "poster_channel":
            set_state("bot", uid, "awaiting_channel", call.message.chat.id)
            await call.answer()
            await safe_edit_callback(
                call,
                f"{ce('target')}<b>تعيين قناة أو مجموعة النشر</b>\n{DIVIDER}\n"
                "أرسل المعرف مثل <code>@ChannelUsername</code> أو الـ ID الرقمي:",
                reply_markup=cancel_menu_kb("poster_home"),
            )

        elif data == "poster_interval":
            set_state("bot", uid, "awaiting_interval", call.message.chat.id)
            await call.answer()
            await safe_edit_callback(
                call,
                f"{ce('timer')}<b>ضبط الفاصل الزمني</b>\n{DIVIDER}\n"
                "أرسل عدد الثواني بين كل دورة نشر (مثال: <code>3600</code> لكل ساعة):",
                reply_markup=cancel_menu_kb("poster_home"),
            )

        elif data == "poster_clear_sent":
            deleted = clear_sent_posts()
            await call.answer(f"تم حذف {deleted} منشور")
            await safe_edit_callback(
                call,
                f"{ce('ok')}تم تفريغ <code>{deleted}</code> منشوراً مرسلاً مع ملفاته، مع الإبقاء على الطابور المعلق.",
                reply_markup=admin_menu_kb(user),
            )

        elif data == "poster_admins":
            if not is_owner(user):
                await call.answer("متاح للمالك فقط.", show_alert=True)
                return
            set_state("bot", uid, "")
            await call.answer()
            await safe_edit_callback(
                call,
                build_admins_text(),
                reply_markup=admins_menu_kb(),
            )

        elif data == "poster_list_admins":
            if not is_owner(user):
                await call.answer("متاح للمالك فقط.", show_alert=True)
                return
            await call.answer()
            await safe_edit_callback(
                call,
                build_admins_text(),
                reply_markup=admins_menu_kb(),
            )

        elif data == "poster_add_admin":
            if not is_owner(user):
                await call.answer("متاح للمالك فقط.", show_alert=True)
                return
            set_state("bot", uid, "awaiting_admin_id", call.message.chat.id)
            await call.answer()
            await safe_edit_callback(
                call,
                f"{ce('owner')}<b>إضافة مشرف جديد</b>\n{DIVIDER}\nأرسل الـ ID الرقمي للحساب:",
                reply_markup=cancel_menu_kb("poster_admins"),
            )

        elif data == "poster_del_admin":
            if not is_owner(user):
                await call.answer("متاح للمالك فقط.", show_alert=True)
                return
            set_state("bot", uid, "awaiting_del_admin_id", call.message.chat.id)
            await call.answer()
            await safe_edit_callback(
                call,
                f"{ce('owner')}<b>إزالة مشرف</b>\n{DIVIDER}\nأرسل الـ ID الرقمي للمشرف:",
                reply_markup=cancel_menu_kb("poster_admins"),
            )

        elif data == "poster_emojis":
            if not is_owner(user):
                await call.answer("متاح للمالك فقط.", show_alert=True)
                return
            set_state("bot", uid, "")
            await call.answer()
            await safe_edit_callback(
                call,
                build_emojis_text(),
                reply_markup=emojis_menu_kb(),
            )

        elif data == "poster_clear_emojis":
            if not is_owner(user):
                await call.answer("متاح للمالك فقط.", show_alert=True)
                return
            clear_all_emojis()
            await call.answer("تم مسح الرموز")
            await safe_edit_callback(
                call,
                build_emojis_text(),
                reply_markup=emojis_menu_kb(),
            )

        elif data.startswith("poster_emoji_"):
            if not is_owner(user):
                await call.answer("متاح للمالك فقط.", show_alert=True)
                return
            slot = data[len("poster_emoji_") :]
            if slot not in EMOJI_SLOTS:
                await call.answer("موضع غير صالح", show_alert=True)
                return
            set_state("bot", uid, f"awaiting_emoji:{slot}", call.message.chat.id)
            await call.answer()
            await safe_edit_callback(
                call,
                f"{ce('title')}<b>تعيين رمز: {EMOJI_SLOTS[slot]}</b>\n{DIVIDER}\n"
                "أرسل الآن إيموجي تيليجرام مميز من قائمة الإيموجيات أو أرسل معرّفه الرقمي:",
                reply_markup=cancel_menu_kb("poster_emojis"),
            )

        else:
            await call.answer()

    @bot.on_message(filters.private & ~filters.command(["start", "poster", "cancel", "myid"]))
    async def bot_state_inputs(client, message):
        user = message.from_user
        if not user or getattr(user, "is_bot", False):
            return
        await process_state_input(message, "bot", user, is_bot_mode=True)


if control_bot is not None:
    setup_control_bot(control_bot)


# --- حلقة النشر التلقائي في الخلفية (تعمل بالحساب الشخصي) ---
async def auto_posting_loop():
    await asyncio.sleep(10)
    while True:
        interval = 3600
        extra_wait = 0
        try:
            saved_interval = str(get_setting("post_interval", "3600"))
            if saved_interval.isdigit() and int(saved_interval) >= 10:
                interval = int(saved_interval)

            target_channel = get_setting("target_channel", DEFAULT_TARGET)
            targets = [target_channel] if target_channel else [DEFAULT_TARGET]

            if not targets or targets == [DEFAULT_TARGET]:
                print("Target channel is not set yet. Use /channel to configure it.", flush=True)
                await asyncio.sleep(interval)
                continue

            with closing(get_db()) as conn:
                post = conn.execute(
                    "SELECT * FROM posts_queue WHERE status = 'pending' ORDER BY id ASC LIMIT 1"
                ).fetchone()

            if post:
                post_id = post["id"]
                content = post["content"] or ""
                content_format = (
                    post["content_format"]
                    if "content_format" in post.keys() and post["content_format"]
                    else "plain"
                )
                parse_mode = (
                    ParseMode.HTML if content_format == "html" else ParseMode.DISABLED
                )
                media_type = post["media_type"] or "text"
                media_path = post["media_path"] or ""

                sent_success = False
                missing_media = False

                for chat in targets:
                    chat_id = parse_chat_id(chat)
                    if chat_id is None:
                        continue
                    try:
                        if media_type == "video":
                            if media_path and os.path.exists(media_path):
                                await app.send_video(
                                    chat_id=chat_id,
                                    video=media_path,
                                    caption=content,
                                    parse_mode=parse_mode,
                                    supports_streaming=True,
                                )
                                sent_success = True
                            elif content.strip():
                                await app.send_message(
                                    chat_id=chat_id, text=content, parse_mode=parse_mode
                                )
                                sent_success = True
                            else:
                                print(f"Missing video file for post #{post_id}.", flush=True)
                                missing_media = True
                        elif media_type == "photo":
                            if media_path and os.path.exists(media_path):
                                await app.send_photo(
                                    chat_id=chat_id,
                                    photo=media_path,
                                    caption=content,
                                    parse_mode=parse_mode,
                                )
                                sent_success = True
                            elif content.strip():
                                await app.send_message(
                                    chat_id=chat_id, text=content, parse_mode=parse_mode
                                )
                                sent_success = True
                            else:
                                print(f"Missing photo file for post #{post_id}.", flush=True)
                                missing_media = True
                        elif content.strip():
                            await app.send_message(
                                chat_id=chat_id, text=content, parse_mode=parse_mode
                            )
                            sent_success = True
                        else:
                            missing_media = True

                        if sent_success:
                            await asyncio.sleep(3)
                    except FloodWait as e:
                        extra_wait = max(extra_wait, int(e.value) + 1)
                        print(f"FloodWait on {chat}: waiting {extra_wait}s", flush=True)
                        break
                    except Exception as e:
                        print(f"Post error on {chat}: {e}", flush=True)

                if sent_success:
                    with closing(get_db()) as conn:
                        conn.execute(
                            "UPDATE posts_queue SET status = 'sent' WHERE id = ?",
                            (post_id,),
                        )
                        conn.commit()
                elif missing_media:
                    with closing(get_db()) as conn:
                        conn.execute(
                            "UPDATE posts_queue SET status = 'failed' WHERE id = ?",
                            (post_id,),
                        )
                        conn.commit()

        except Exception as e:
            print(f"Auto-posting loop error: {e}", flush=True)

        await asyncio.sleep(max(interval, extra_wait))


async def main():
    os.makedirs("downloads", exist_ok=True)
    runner = await start_web_server()
    started_user = False
    started_bot = False
    loop_task = None

    try:
        if control_bot is not None:
            try:
                await control_bot.start()
                started_bot = True
                bot_me = await control_bot.get_me()
                print(
                    f"Control bot active: @{bot_me.username} (configured @{BOT_USERNAME})",
                    flush=True,
                )
            except Exception as e:
                print(f"Control bot failed to start: {e}", flush=True)
        else:
            print("BOT_TOKEN not set; running in Userbot command mode.", flush=True)

        if os.path.exists("my_telegram_account.session"):
            try:
                await app.start()
                started_user = True
                me = await app.get_me()
                print(
                    f"Userbot active: id={me.id}, username=@{me.username} | OWNER_USERNAME=@{OWNER_USERNAME}",
                    flush=True,
                )
                loop_task = asyncio.create_task(auto_posting_loop())
            except Exception as e:
                print(f"Userbot failed to start: {e}", flush=True)
        else:
            print(
                "No my_telegram_account.session found; running control bot only.",
                flush=True,
            )

        await asyncio.Event().wait()
    finally:
        if loop_task is not None:
            loop_task.cancel()
            try:
                await loop_task
            except asyncio.CancelledError:
                pass
        if started_bot and control_bot is not None:
            await control_bot.stop()
        if started_user:
            await app.stop()
        await runner.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
