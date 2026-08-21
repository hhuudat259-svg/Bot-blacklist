import json
import logging
import os
from http.server import BaseHTTPRequestHandler
import redis.asyncio as redis
from telegram import Update, ChatMember
from telegram.constants import ChatAction, ParseMode
from telegram.ext import (
    Application,
    ChatMemberHandler,
    CommandHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

# ====== CẤU HÌNH BIẾN MÔI TRƯỜNG ======
# 1. Biến môi trường BOT_TOKEN_BLACKLIST
BOT_TOKEN = os.getenv("BOT_TOKEN_BLACKLIST", "")

# Lấy ADMIN_IDS từ ENV (Dạng: "123456789,987654321")
ADMIN_IDS = set()
raw_admin_ids = os.getenv("ADMIN_IDS", "")
if raw_admin_ids:
    ADMIN_IDS = {int(x.strip()) for x in raw_admin_ids.split(",") if x.strip().isdigit()}

# Key đặt tên trên Redis tương ứng thay cho file json
BLACKLIST_KEY = "bot:blacklist"
PROTECTED_CHATS_KEY = "bot:protected_chats"

# Khởi tạo Async Redis Connection (Tương thích Redis Cloud / Upstash Redis)
REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379")
redis_client = redis.from_url(REDIS_URL, decode_responses=True)
# ======================================


# ====== CORE HELPERS XỬ LÝ REDIS ======

async def get_blacklist() -> set:
    """Lấy danh sách ID bị cấm từ Redis"""
    members = await redis_client.smembers(BLACKLIST_KEY)
    return {int(uid) for uid in members}

async def add_to_blacklist(user_id: int):
    """Thêm user vào blacklist trên Redis"""
    await redis_client.sadd(BLACKLIST_KEY, str(user_id))

async def remove_from_blacklist(user_id: int):
    """Bỏ user khỏi blacklist trên Redis"""
    await redis_client.srem(BLACKLIST_KEY, str(user_id))

async def get_protected_chats() -> dict:
    """Lấy danh sách chat được bảo vệ từ Redis (Hash)"""
    return await redis_client.hgetall(PROTECTED_CHATS_KEY)

async def set_protected_chat(chat_id: int, title: str):
    """Thêm hoặc cập nhật group/channel bảo vệ"""
    await redis_client.hset(PROTECTED_CHATS_KEY, str(chat_id), title)

async def delete_protected_chat(chat_id: int):
    """Xoá group/channel khỏi danh sách bảo vệ"""
    await redis_client.hdel(PROTECTED_CHATS_KEY, str(chat_id))

def is_admin(user_id: int) -> bool:
    return user_id in ADMIN_IDS


# ---------- Lệnh quản lý blacklist ----------

async def cmd_addblack(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    # 4. ChatAction.TYPING trước khi xử lý
    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action=ChatAction.TYPING)

    if not context.args:
        # 4. Tin nhắn gửi bằng parse_mode="HTML"
        await update.message.reply_text("Dùng: <code>/addblack &lt;user_id&gt;</code>", parse_mode=ParseMode.HTML)
        return
    try:
        uid = int(context.args[0])
    except ValueError:
        await update.message.reply_text("<b>user_id phải là số.</b>", parse_mode=ParseMode.HTML)
        return

    await add_to_blacklist(uid)
    bl_count = await redis_client.scard(BLACKLIST_KEY)
    await update.message.reply_text(f"✅ Đã thêm <code>{uid}</code> vào blacklist. (Tổng: <b>{bl_count}</b>)", parse_mode=ParseMode.HTML)


async def cmd_removeblack(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action=ChatAction.TYPING)

    if not context.args:
        await update.message.reply_text("Dùng: <code>/removeblack &lt;user_id&gt;</code>", parse_mode=ParseMode.HTML)
        return
    try:
        uid = int(context.args[0])
    except ValueError:
        await update.message.reply_text("<b>user_id phải là số.</b>", parse_mode=ParseMode.HTML)
        return

    await remove_from_blacklist(uid)
    bl_count = await redis_client.scard(BLACKLIST_KEY)
    await update.message.reply_text(f"✅ Đã xoá <code>{uid}</code> khỏi blacklist. (Tổng: <b>{bl_count}</b>)", parse_mode=ParseMode.HTML)


async def cmd_listblack(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action=ChatAction.TYPING)

    bl_set = await get_blacklist()
    if not bl_set:
        await update.message.reply_text("<i>Blacklist đang trống.</i>", parse_mode=ParseMode.HTML)
        return
    text = "\n".join(f"• <code>{uid}</code>" for uid in sorted(bl_set))
    await update.message.reply_text(f"📋 <b>Blacklist ({len(bl_set)}):</b>\n{text}", parse_mode=ParseMode.HTML)


async def handle_forwarded_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action=ChatAction.TYPING)

    msg = update.message
    fwd_user = None
    if msg.forward_from:
        fwd_user = msg.forward_from
    elif getattr(msg, "forward_origin", None) and getattr(msg.forward_origin, "sender_user", None):
        fwd_user = msg.forward_origin.sender_user

    if not fwd_user:
        await msg.reply_text(
            "🔴 <b>Không lấy được user_id từ tin nhắn này.</b>\n"
            "Có thể người đó đã ẩn thông tin forward (Privacy settings).\n"
            "Hãy dùng <code>/addblack &lt;user_id&gt;</code> thủ công thay thế.",
            parse_mode=ParseMode.HTML
        )
        return

    await add_to_blacklist(fwd_user.id)
    bl_count = await redis_client.scard(BLACKLIST_KEY)
    await msg.reply_text(
        f"✅ Đã thêm <b>{fwd_user.full_name}</b> (id: <code>{fwd_user.id}</code>) vào blacklist. (Tổng: <b>{bl_count}</b>)",
        parse_mode=ParseMode.HTML
    )


# ---------- Tự động đăng ký group/channel ----------

async def handle_bot_added(update: Update, context: ContextTypes.DEFAULT_TYPE):
    my_update = update.my_chat_member
    if my_update is None:
        return

    chat = my_update.chat
    new_status = my_update.new_chat_member.status

    if new_status in (ChatMember.ADMINISTRATOR, ChatMember.MEMBER):
        title = chat.title or str(chat.id)
        await set_protected_chat(chat.id, title)
        logger.info(f"Đã lưu Redis bảo vệ: {title} ({chat.id}) - status={new_status}")

        for admin_id in ADMIN_IDS:
            try:
                note = "✅ Đã thêm vào danh sách bảo vệ." if new_status == ChatMember.ADMINISTRATOR \
                    else "🔴 Bot đã được thêm nhưng CHƯA phải admin -> cần cấp quyền 'Ban users' để kick hoạt động."
                await context.bot.send_message(
                    chat_id=admin_id,
                    text=f"🆕 <b>Bot vừa được thêm vào:</b> {chat.title} (id: <code>{chat.id}</code>)\n{note}",
                    parse_mode=ParseMode.HTML
                )
            except Exception:
                pass

    elif new_status in (ChatMember.LEFT, ChatMember.BANNED):
        await delete_protected_chat(chat.id)
        logger.info(f"Bot đã rời/bị kick khỏi {chat.title} ({chat.id}) -> đã xoá trên Redis")


async def cmd_check(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if chat.type not in ("group", "supergroup", "channel"):
        return

    await context.bot.send_chat_action(chat_id=chat.id, action=ChatAction.TYPING)

    try:
        me = await context.bot.get_chat_member(chat.id, context.bot.id)
    except Exception as e:
        await context.bot.send_message(chat_id=chat.id, text=f"🔴 <b>Không kiểm tra được:</b> {e}", parse_mode=ParseMode.HTML)
        return

    if me.status == ChatMember.ADMINISTRATOR:
        title = chat.title or str(chat.id)
        await set_protected_chat(chat.id, title)
        await context.bot.send_message(chat_id=chat.id, text="✅ <b>Đã có quyền admin</b>", parse_mode=ParseMode.HTML)
    else:
        await context.bot.send_message(chat_id=chat.id, text="🔴 <b>Chưa phát hiện quyền admin, vui lòng cấp quyền admin</b>", parse_mode=ParseMode.HTML)


async def cmd_listchats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action=ChatAction.TYPING)

    p_chats = await get_protected_chats()
    if not p_chats:
        await update.message.reply_text("<i>Chưa có group/channel nào được bảo vệ.</i>", parse_mode=ParseMode.HTML)
        return
    text = "\n".join(f"• <code>{cid}</code> — <b>{title}</b>" for cid, title in p_chats.items())
    await update.message.reply_text(f"🛡️ <b>Đang bảo vệ ({len(p_chats)}):</b>\n{text}", parse_mode=ParseMode.HTML)


async def cmd_removechat(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action=ChatAction.TYPING)

    if not context.args:
        await update.message.reply_text("Dùng: <code>/removechat &lt;chat_id&gt;</code>", parse_mode=ParseMode.HTML)
        return
    cid = context.args[0]
    
    deleted = await redis_client.hdel(PROTECTED_CHATS_KEY, cid)
    if deleted > 0:
        await update.message.reply_text(f"✅ Đã bỏ <code>{cid}</code> khỏi danh sách bảo vệ.", parse_mode=ParseMode.HTML)
    else:
        await update.message.reply_text("🔴 <b>Không tìm thấy chat_id này trong danh sách.</b>", parse_mode=ParseMode.HTML)


async def cmd_addchat(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action=ChatAction.TYPING)

    if not context.args:
        await update.message.reply_text("Dùng: <code>/addchat &lt;chat_id&gt;</code>\n<i>(chat_id group/channel dạng số âm)</i>", parse_mode=ParseMode.HTML)
        return
    try:
        cid = int(context.args[0])
    except ValueError:
        await update.message.reply_text("<b>chat_id phải là số.</b>", parse_mode=ParseMode.HTML)
        return

    try:
        chat = await context.bot.get_chat(cid)
        me = await context.bot.get_chat_member(cid, context.bot.id)
        if me.status != ChatMember.ADMINISTRATOR:
            await update.message.reply_text(
                f"🔴 Bot chưa phải admin ở <b>'{chat.title}'</b>. Hãy cấp quyền admin (Ban users) trước khi thêm.",
                parse_mode=ParseMode.HTML
            )
            return
    except Exception as e:
        await update.message.reply_text(f"🔴 Không truy cập được chat_id <code>{cid}</code>: {e}", parse_mode=ParseMode.HTML)
        return

    title = chat.title or str(cid)
    await set_protected_chat(cid, title)
    await update.message.reply_text(f"✅ Đã thêm <b>'{title}'</b> (id: <code>{cid}</code>) vào danh sách bảo vệ.", parse_mode=ParseMode.HTML)


# ---------- Xử lý sự kiện join Group ----------

async def handle_chat_member_update(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_member_update = update.chat_member
    if chat_member_update is None:
        return

    chat_id = chat_member_update.chat.id
    chat_title = chat_member_update.chat.title

    is_protected = await redis_client.hexists(PROTECTED_CHATS_KEY, str(chat_id))
    if not is_protected:
        return

    old_status = chat_member_update.old_chat_member.status
    new_status = chat_member_update.new_chat_member.status
    user = chat_member_update.new_chat_member.user

    just_joined = old_status in (ChatMember.LEFT, ChatMember.BANNED) and new_status == ChatMember.MEMBER
    if not just_joined:
        return

    logger.info(f"User {user.id} ({user.full_name}) vừa vào '{chat_title}' ({chat_id}).")

    is_blacklisted = await redis_client.sismember(BLACKLIST_KEY, str(user.id))
    if is_blacklisted:
        logger.info(f"User {user.id} nằm trong blacklist -> KICK khỏi '{chat_title}'")
        try:
            await context.bot.ban_chat_member(chat_id=chat_id, user_id=user.id)
            await context.bot.unban_chat_member(chat_id=chat_id, user_id=user.id)
            await context.bot.send_message(
                chat_id=chat_id,
                text=f"🔴 <b>{user.full_name}</b> đã bị kick (nằm trong danh sách chặn).",
                parse_mode=ParseMode.HTML
            )
        except Exception as e:
            logger.error(f"Kick user {user.id} khỏi '{chat_title}' thất bại: {e}")


# ====== CẤU HÌNH SERVERLESS WEBHOOK CHO VERCEL ======

def build_application():
    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("addblack", cmd_addblack))
    app.add_handler(CommandHandler("removeblack", cmd_removeblack))
    app.add_handler(CommandHandler("listblack", cmd_listblack))
    app.add_handler(CommandHandler("listchats", cmd_listchats))
    app.add_handler(CommandHandler("removechat", cmd_removechat))
    app.add_handler(CommandHandler("addchat", cmd_addchat))
    app.add_handler(CommandHandler("check", cmd_check))

    app.add_handler(MessageHandler(filters.FORWARDED & filters.ChatType.PRIVATE, handle_forwarded_message))
    app.add_handler(ChatMemberHandler(handle_bot_added, ChatMemberHandler.MY_CHAT_MEMBER))
    app.add_handler(ChatMemberHandler(handle_chat_member_update, ChatMemberHandler.CHAT_MEMBER))

    return app

application = build_application()

class handler(BaseHTTPRequestHandler):
    async def process_request(self):
        content_length = int(self.headers.get('Content-Length', 0))
        post_data = self.rfile.read(content_length)

        if post_data:
            data = json.loads(post_data.decode('utf-8'))
            update = Update.de_json(data, application.bot)

            # Vercel Serverless Lifecycle Handling
            async with application:
                await application.start()
                await application.process_update(update)
                await application.stop()

    def do_POST(self):
        import asyncio
        asyncio.run(self.process_request())
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"OK")

    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"Bot Telegram Status: OK")
