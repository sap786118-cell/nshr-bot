import os
import asyncio
import datetime
import sqlite3
import urllib.parse
from pyrogram import Client, filters
from pyrogram.types import InlineKeyboardMarkup, InlineKeyboardButton

# --- الإعدادات الأساسية ---
BOT_TOKEN = "8320644245:AAG3YcjEIQQBMAP1chmHCG_c_ogXTuo02QY"
API_ID = 33057479
API_HASH = "0adc25ac386d50e8ee9f3b987863c4c0"
OWNER_USERNAME = "sclza"

app = Client("ai_pro_bot", api_id=API_ID, api_hash=API_HASH, bot_token=BOT_TOKEN)
DB_FILE = "bot_database.db"


# --- إعداد قاعدة البيانات ---
def init_db():
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS users (
            user_id TEXT PRIMARY KEY,
            name TEXT,
            credits INTEGER DEFAULT 3,
            sub_until TEXT,
            state TEXT
        )
    ''')
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS codes (
            code TEXT PRIMARY KEY,
            days INTEGER,
            max_uses INTEGER,
            used_by TEXT DEFAULT ''
        )
    ''')
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS admins (
            admin_id INTEGER PRIMARY KEY
        )
    ''')
    conn.commit()
    conn.close()


init_db()


def get_db_connection():
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    return conn


def is_owner(user):
    return bool(user and user.username and user.username.lstrip("@").lower() == OWNER_USERNAME.lower())


def is_admin(user):
    if not user:
        return False
    if is_owner(user):
        return True
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT 1 FROM admins WHERE admin_id = ?", (user.id,))
    result = cursor.fetchone()
    conn.close()
    return bool(result)


def ensure_user(user):
    user_id = str(user.id)
    name = user.first_name or "مستخدم"
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM users WHERE user_id = ?", (user_id,))
    row = cursor.fetchone()
    if not row:
        cursor.execute(
            "INSERT INTO users (user_id, name, credits, sub_until, state) VALUES (?, ?, ?, ?, ?)",
            (user_id, name, 3, None, None),
        )
        conn.commit()
        cursor.execute("SELECT * FROM users WHERE user_id = ?", (user_id,))
        row = cursor.fetchone()
    conn.close()
    return row


def has_active_sub(sub_until):
    if not sub_until:
        return False
    try:
        return datetime.datetime.now() < datetime.datetime.fromisoformat(sub_until)
    except ValueError:
        return False


# --- القوائم والأزرار المحسّنة ---
def main_menu(user):
    keyboard = []
    if is_admin(user):
        role_label = "👑 لوحة تحكم المالك" if is_owner(user) else "🛠️ لوحة تحكم المشرف"
        keyboard.append([InlineKeyboardButton(role_label, callback_data="admin_panel")])

    keyboard.extend([
        [
            InlineKeyboardButton("🎨 توليد صورة", callback_data="gen_image"),
            InlineKeyboardButton("🎬 توليد فيديو", callback_data="gen_video"),
        ],
        [
            InlineKeyboardButton("👤 حسابي", callback_data="my_account"),
            InlineKeyboardButton("🎟️ تفعيل كود", callback_data="redeem_code"),
        ],
        [
            InlineKeyboardButton("💳 طلب اشتراك", callback_data="buy_sub"),
        ],
    ])
    return InlineKeyboardMarkup(keyboard)


def back_menu():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🏠 القائمة الرئيسية", callback_data="back_main")]
    ])


def admin_menu(user):
    rows = [
        [
            InlineKeyboardButton("🎟️ إنشاء كود", callback_data="adm_create_code"),
            InlineKeyboardButton("📋 الأكواد النشطة", callback_data="adm_list_codes"),
        ],
        [
            InlineKeyboardButton("📢 إذاعة عامة", callback_data="adm_broadcast"),
            InlineKeyboardButton("📊 الإحصائيات", callback_data="adm_stats"),
        ],
    ]
    if is_owner(user):
        rows.append([InlineKeyboardButton("👥 إدارة المشرفين", callback_data="adm_manage_admins")])
    rows.append([InlineKeyboardButton("🏠 القائمة الرئيسية", callback_data="back_main")])
    return InlineKeyboardMarkup(rows)


def admin_back_menu():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🛠️ لوحة التحكم", callback_data="admin_panel")],
        [InlineKeyboardButton("🏠 القائمة الرئيسية", callback_data="back_main")],
    ])


# --- الأوامر والرسائل ---
@app.on_message(filters.command("start"))
async def start_command(client, message):
    user = message.from_user
    if not user:
        return
    ensure_user(user)

    conn = get_db_connection()
    conn.execute("UPDATE users SET state = NULL WHERE user_id = ?", (str(user.id),))
    conn.commit()
    conn.close()

    welcome_text = (
        f"✨ أهلاً بك يا **{user.first_name or 'مستخدم'}**\n\n"
        "النظام جاهز ويعمل بقاعدة بيانات مستقرة.\n"
        "اختر الخدمة المطلوبة من الأزرار بالأسفل:"
    )
    await message.reply_text(welcome_text, reply_markup=main_menu(user))


@app.on_callback_query()
async def callback_handler(client, call):
    user = call.from_user
    if not user:
        await call.answer()
        return

    await call.answer()
    user_id = str(user.id)
    row = ensure_user(user)
    credits = row["credits"]
    sub_until = row["sub_until"]
    data = call.data

    conn = get_db_connection()
    cursor = conn.cursor()

    if data == "back_main":
        cursor.execute("UPDATE users SET state = NULL WHERE user_id = ?", (user_id,))
        conn.commit()
        conn.close()
        await call.message.edit_text("🏠 **القائمة الرئيسية:**", reply_markup=main_menu(user))

    elif data == "my_account":
        cursor.execute("UPDATE users SET state = NULL WHERE user_id = ?", (user_id,))
        conn.commit()
        conn.close()

        if has_active_sub(sub_until):
            sub_date = datetime.datetime.fromisoformat(sub_until)
            sub_status = f"🟢 نشط حتى `{sub_date.strftime('%Y-%m-%d')}`"
        elif sub_until:
            sub_status = "⚠️ منتهي"
        else:
            sub_status = "❌ غير مشترك"

        acc_text = (
            "👤 **بيانات حسابك:**\n\n"
            f"• الاسم: **{user.first_name or 'مستخدم'}**\n"
            f"• المعرف: `{user.id}`\n"
            f"• الرصيد المجاني: **{credits}**\n"
            f"• الاشتراك: {sub_status}"
        )
        await call.message.edit_text(acc_text, reply_markup=back_menu())

    elif data == "gen_image":
        cursor.execute("UPDATE users SET state = 'waiting_for_image_prompt' WHERE user_id = ?", (user_id,))
        conn.commit()
        conn.close()
        await call.message.edit_text(
            "🎨 **توليد صورة**\n\nأرسل وصف الصورة التي تريد إنشاءها الآن:",
            reply_markup=back_menu(),
        )

    elif data == "gen_video":
        cursor.execute("UPDATE users SET state = 'waiting_for_video_prompt' WHERE user_id = ?", (user_id,))
        conn.commit()
        conn.close()
        await call.message.edit_text(
            "🎬 **توليد فيديو**\n\nأرسل وصف الفيديو المطلوب الآن:",
            reply_markup=back_menu(),
        )

    elif data == "redeem_code":
        cursor.execute("UPDATE users SET state = 'waiting_for_code' WHERE user_id = ?", (user_id,))
        conn.commit()
        conn.close()
        await call.message.edit_text(
            "🎟️ **تفعيل كود اشتراك**\n\nأرسل الكود الخاص بك لتفعيله:",
            reply_markup=back_menu(),
        )

    elif data == "buy_sub":
        cursor.execute("UPDATE users SET state = NULL WHERE user_id = ?", (user_id,))
        conn.commit()
        conn.close()
        await call.message.edit_text(
            f"💳 **الاشتراكات والتواصل**\n\nللحصول على اشتراك أو كود تفعيل، تواصل مع المالك:\n👑 @{OWNER_USERNAME}",
            reply_markup=back_menu(),
        )

    elif data == "admin_panel":
        cursor.execute("UPDATE users SET state = NULL WHERE user_id = ?", (user_id,))
        conn.commit()
        conn.close()
        if not is_admin(user):
            await call.message.edit_text("⛔ هذا القسم مخصص للإدارة فقط.", reply_markup=back_menu())
            return
        panel_title = "👑 **لوحة تحكم المالك**" if is_owner(user) else "🛠️ **لوحة تحكم المشرف**"
        await call.message.edit_text(f"{panel_title}\n\nاختر الإجراء المطلوب:", reply_markup=admin_menu(user))

    elif data == "adm_stats":
        conn.close()
        if not is_admin(user):
            return
        stats_conn = get_db_connection()
        stats_cur = stats_conn.cursor()
        stats_cur.execute("SELECT COUNT(*) FROM users")
        total_users = stats_cur.fetchone()[0]
        stats_cur.execute("SELECT COUNT(*) FROM codes")
        active_codes = stats_cur.fetchone()[0]
        stats_cur.execute("SELECT COUNT(*) FROM admins")
        total_admins = stats_cur.fetchone()[0]
        stats_conn.close()

        await call.message.edit_text(
            "📊 **إحصائيات النظام**\n\n"
            f"• عدد المستخدمين: `{total_users}`\n"
            f"• عدد الأكواد: `{active_codes}`\n"
            f"• عدد المشرفين الإضافيين: `{total_admins}`",
            reply_markup=admin_back_menu(),
        )

    elif data == "adm_create_code":
        if not is_admin(user):
            conn.close()
            return
        cursor.execute("UPDATE users SET state = 'admin_making_code' WHERE user_id = ?", (user_id,))
        conn.commit()
        conn.close()
        await call.message.edit_text(
            "🎟️ **إنشاء كود جديد**\n\nأرسل بالصيغة التالية:\n`الكود, عدد_الأيام, عدد_الاستخدامات`\n\nمثال: `VIP2026, 30, 10`",
            reply_markup=admin_back_menu(),
        )

    elif data == "adm_list_codes":
        if not is_admin(user):
            conn.close()
            return
        cursor.execute("SELECT * FROM codes")
        codes = cursor.fetchall()
        conn.close()

        if not codes:
            text = "📋 لا توجد أكواد مسجلة حالياً."
        else:
            text = "📋 **قائمة الأكواد:**\n\n"
            for c in codes:
                used_list = [x for x in (c["used_by"] or "").split(",") if x]
                remaining = max(0, c["max_uses"] - len(used_list))
                text += f"• `{c['code']}` — {c['days']} يوم — متبقي: `{remaining}`\n"

        await call.message.edit_text(text, reply_markup=admin_back_menu())

    elif data == "adm_manage_admins":
        if not is_owner(user):
            conn.close()
            await call.message.edit_text("⛔ إدارة المشرفين متاحة للمالك فقط.", reply_markup=admin_back_menu())
            return
        cursor.execute("UPDATE users SET state = 'admin_adding_admin' WHERE user_id = ?", (user_id,))
        conn.commit()
        conn.close()
        await call.message.edit_text(
            "👥 **إضافة مشرف جديد**\n\nأرسل الـ ID الرقمي للمستخدم المراد إضافته كمشرف:",
            reply_markup=admin_back_menu(),
        )

    elif data == "adm_broadcast":
        if not is_admin(user):
            conn.close()
            return
        cursor.execute("UPDATE users SET state = 'admin_waiting_broadcast' WHERE user_id = ?", (user_id,))
        conn.commit()
        conn.close()
        await call.message.edit_text(
            "📢 **إذاعة عامة**\n\nأرسل الرسالة أو الوسائط التي تريد إرسالها لجميع المستخدمين:",
            reply_markup=admin_back_menu(),
        )
    else:
        conn.close()


@app.on_message(filters.video)
async def handle_incoming_video(client, message):
    if not message.video:
        return
    file_id = message.video.file_id
    file_size_mb = round((message.video.file_size or 0) / (1024 * 1024), 2)
    duration = message.video.duration or 0

    await message.reply_text(
        "📥 **تم استلام الفيديو**\n\n"
        f"• المدة: `{duration}` ثانية\n"
        f"• الحجم: `{file_size_mb}` MB\n"
        f"• المعرف (`file_id`):\n`{file_id}`"
    )


@app.on_message(~filters.command("start") & ~filters.video)
async def message_handler(client, message):
    user = message.from_user
    if not user:
        return

    user_id = str(user.id)
    row = ensure_user(user)
    state = row["state"]
    credits = row["credits"]
    sub_until = row["sub_until"]

    if not state:
        return

    conn = get_db_connection()
    cursor = conn.cursor()

    if state == "admin_making_code" and is_admin(user):
        try:
            parts = [p.strip() for p in (message.text or "").split(",")]
            if len(parts) != 3:
                raise ValueError("Invalid format")
            code_str = parts[0]
            days = int(parts[1])
            max_uses = int(parts[2])
            if not code_str or days <= 0 or max_uses <= 0:
                raise ValueError("Invalid values")

            cursor.execute(
                "INSERT OR REPLACE INTO codes (code, days, max_uses, used_by) VALUES (?, ?, ?, ?)",
                (code_str, days, max_uses, ""),
            )
            cursor.execute("UPDATE users SET state = NULL WHERE user_id = ?", (user_id,))
            conn.commit()
            conn.close()
            await message.reply_text(
                f"✅ تم إنشاء الكود `{code_str}` لمدة `{days}` يوم و `{max_uses}` استخدام.",
                reply_markup=admin_menu(user),
            )
        except Exception:
            conn.close()
            await message.reply_text(
                "❌ صيغة غير صحيحة. أرسل بهذا الشكل:\n`الكود, الأيام, الاستخدامات`",
                reply_markup=admin_back_menu(),
            )
        return

    elif state == "admin_adding_admin" and is_owner(user):
        try:
            new_admin_id = int((message.text or "").strip())
            cursor.execute("INSERT OR IGNORE INTO admins (admin_id) VALUES (?)", (new_admin_id,))
            cursor.execute("UPDATE users SET state = NULL WHERE user_id = ?", (user_id,))
            conn.commit()
            conn.close()
            await message.reply_text(
                f"✅ تمت إضافة المشرف `{new_admin_id}` بنجاح.",
                reply_markup=admin_menu(user),
            )
        except Exception:
            conn.close()
            await message.reply_text(
                "❌ أرسل معرفاً رقمياً صحيحاً للمستخدم.",
                reply_markup=admin_back_menu(),
            )
        return

    elif state == "admin_waiting_broadcast" and is_admin(user):
        cursor.execute("UPDATE users SET state = NULL WHERE user_id = ?", (user_id,))
        cursor.execute("SELECT user_id FROM users")
        all_users = cursor.fetchall()
        conn.commit()
        conn.close()

        success, failed = 0, 0
        status_msg = await message.reply_text("⏳ جاري إرسال الإذاعة...")
        for target in all_users:
            try:
                await message.copy(chat_id=int(target["user_id"]))
                success += 1
                await asyncio.sleep(0.03)
            except Exception:
                failed += 1

        await status_msg.edit_text(
            f"✅ اكتملت الإذاعة\n• نجح: `{success}`\n• فشل: `{failed}`",
            reply_markup=admin_menu(user),
        )
        return

    elif state == "waiting_for_image_prompt":
        prompt = (message.text or "").strip()
        if not prompt:
            conn.close()
            await message.reply_text("⚠️ أرسل وصفاً نصياً للصورة.", reply_markup=back_menu())
            return

        active_sub = has_active_sub(sub_until)
        if not active_sub and credits <= 0:
            cursor.execute("UPDATE users SET state = NULL WHERE user_id = ?", (user_id,))
            conn.commit()
            conn.close()
            await message.reply_text(
                "❌ انتهى رصيدك المجاني ولا يوجد اشتراك نشط.",
                reply_markup=main_menu(user),
            )
            return

        if not active_sub:
            cursor.execute("UPDATE users SET credits = credits - 1 WHERE user_id = ?", (user_id,))
        cursor.execute("UPDATE users SET state = NULL WHERE user_id = ?", (user_id,))
        conn.commit()
        conn.close()

        wait_msg = await message.reply_text("⏳ جاري توليد الصورة...")
        try:
            encoded = urllib.parse.quote(prompt)
            img_url = f"https://image.pollinations.ai/prompt/{encoded}?width=1024&height=1024&nologo=true"
            await client.send_photo(
                chat_id=message.chat.id,
                photo=img_url,
                caption=f"🎨 الوصف: {prompt}",
                reply_markup=main_menu(user),
            )
            await wait_msg.delete()
        except Exception as e:
            if not active_sub:
                refund_conn = get_db_connection()
                refund_conn.execute("UPDATE users SET credits = credits + 1 WHERE user_id = ?", (user_id,))
                refund_conn.commit()
                refund_conn.close()
            await wait_msg.edit_text(f"❌ تعذر توليد الصورة: {e}", reply_markup=main_menu(user))

    elif state == "waiting_for_video_prompt":
        prompt = (message.text or "").strip()
        cursor.execute("UPDATE users SET state = NULL WHERE user_id = ?", (user_id,))
        conn.commit()
        conn.close()

        if not prompt:
            await message.reply_text("⚠️ أرسل وصفاً نصياً للفيديو.", reply_markup=main_menu(user))
            return

        if not has_active_sub(sub_until):
            await message.reply_text(
                "⚠️ توليد الفيديو يتطلب اشتراكاً نشطاً.",
                reply_markup=main_menu(user),
            )
            return

        wait_msg = await message.reply_text("🎬 جاري تجهيز الفيديو...")
        try:
            sample_mp4_url = "https://www.w3schools.com/html/mov_bbb.mp4"
            await client.send_video(
                chat_id=message.chat.id,
                video=sample_mp4_url,
                caption=f"🎬 الوصف: {prompt}",
                supports_streaming=True,
                reply_markup=main_menu(user),
            )
            await wait_msg.delete()
        except Exception as e:
            await wait_msg.edit_text(f"❌ تعذر إرسال الفيديو: {e}", reply_markup=main_menu(user))

    elif state == "waiting_for_code":
        code_input = (message.text or "").strip()
        cursor.execute("UPDATE users SET state = NULL WHERE user_id = ?", (user_id,))

        if not code_input:
            conn.commit()
            conn.close()
            await message.reply_text("❌ أرسل كوداً صحيحاً.", reply_markup=main_menu(user))
            return

        cursor.execute("SELECT * FROM codes WHERE code = ?", (code_input,))
        c_info = cursor.fetchone()

        if not c_info:
            conn.commit()
            conn.close()
            await message.reply_text("❌ الكود غير صحيح.", reply_markup=main_menu(user))
            return

        used_list = [x for x in (c_info["used_by"] or "").split(",") if x]
        if user_id in used_list:
            conn.commit()
            conn.close()
            await message.reply_text("⚠️ لقد استخدمت هذا الكود مسبقاً.", reply_markup=main_menu(user))
            return

        if len(used_list) >= c_info["max_uses"]:
            conn.commit()
            conn.close()
            await message.reply_text("❌ تم استنفاد الحد الأقصى لاستخدام هذا الكود.", reply_markup=main_menu(user))
            return

        used_list.append(user_id)
        cursor.execute("UPDATE codes SET used_by = ? WHERE code = ?", (",".join(used_list), code_input))

        days = c_info["days"]
        base_date = (
            datetime.datetime.fromisoformat(sub_until)
            if has_active_sub(sub_until)
            else datetime.datetime.now()
        )
        new_sub_date = base_date + datetime.timedelta(days=days)
        cursor.execute("UPDATE users SET sub_until = ? WHERE user_id = ?", (new_sub_date.isoformat(), user_id))
        conn.commit()
        conn.close()

        await message.reply_text(
            f"🎉 تم تفعيل الاشتراك لمدة **{days}** يوم حتى `{new_sub_date.strftime('%Y-%m-%d')}`.",
            reply_markup=main_menu(user),
        )
    else:
        conn.close()


if __name__ == "__main__":
    print("البوت يعمل الآن...")
    app.run()
