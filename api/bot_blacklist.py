import json
import logging
import os
from telegram import Update, ChatMember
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

# ====== CẤU HÌNH ======
BOT_TOKEN = "DÁN_TOKEN_CỦA_BẠN_VÀO_ĐÂY"

ADMIN_IDS = {123456789}            # user_id của bạn (Telegram), có thể thêm nhiều id
BLACKLIST_FILE = "blacklist.json"
PROTECTED_CHATS_FILE = "protected_chats.json"   # danh sách group/channel cần bảo vệ (lưu động)
# =======================


def load_blacklist() -> set:
    if os.path.exists(BLACKLIST_FILE):
        with open(BLACKLIST_FILE, "r", encoding="utf-8") as f:
            return set(json.load(f))
    return set()


def save_blacklist(blacklist: set):
    with open(BLACKLIST_FILE, "w", encoding="utf-8") as f:
        json.dump(list(blacklist), f)


def load_protected_chats() -> dict:
    """dict: {chat_id(str): title} để dễ /listchats hiện tên"""
    if os.path.exists(PROTECTED_CHATS_FILE):
        with open(PROTECTED_CHATS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_protected_chats(chats: dict):
    with open(PROTECTED_CHATS_FILE, "w", encoding="utf-8") as f:
        json.dump(chats, f, ensure_ascii=False)


blacklist = load_blacklist()
protected_chats = load_protected_chats()   # {chat_id_str: title}


def is_admin(user_id: int) -> bool:
    return user_id in ADMIN_IDS


# ---------- Lệnh quản lý blacklist (dùng trong chat RIÊNG với bot) ----------

async def cmd_addblack(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    if not context.args:
        await update.message.reply_text("Dùng: /addblack <user_id>")
        return
    try:
        uid = int(context.args[0])
    except ValueError:
        await update.message.reply_text("user_id phải là số.")
        return
    blacklist.add(uid)
    save_blacklist(blacklist)
    await update.message.reply_text(f"✅ Đã thêm {uid} vào blacklist. (Tổng: {len(blacklist)})")


async def cmd_removeblack(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    if not context.args:
        await update.message.reply_text("Dùng: /removeblack <user_id>")
        return
    try:
        uid = int(context.args[0])
    except ValueError:
        await update.message.reply_text("user_id phải là số.")
        return
    blacklist.discard(uid)
    save_blacklist(blacklist)
    await update.message.reply_text(f"✅ Đã xoá {uid} khỏi blacklist. (Tổng: {len(blacklist)})")


async def cmd_listblack(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    if not blacklist:
        await update.message.reply_text("Blacklist đang trống.")
        return
    text = "\n".join(str(uid) for uid in sorted(blacklist))
    await update.message.reply_text(f"📋 Blacklist ({len(blacklist)}):\n{text}")


async def handle_forwarded_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Nhận tin nhắn forward trong chat riêng -> tự động thêm user_id vào blacklist."""
    if not is_admin(update.effective_user.id):
        return
    msg = update.message

    # Tuỳ phiên bản Telegram/PTB, thông tin forward có thể nằm ở forward_origin (mới) hoặc forward_from (cũ)
    fwd_user = None
    if msg.forward_from:
        fwd_user = msg.forward_from
    elif getattr(msg, "forward_origin", None) and getattr(msg.forward_origin, "sender_user", None):
        fwd_user = msg.forward_origin.sender_user

    if not fwd_user:
        await msg.reply_text(
            "⚠️ Không lấy được user_id từ tin nhắn này.\n"
            "Có thể người đó đã ẩn thông tin forward (Privacy settings).\n"
            "Hãy dùng /addblack <user_id> thủ công thay thế."
        )
        return

    blacklist.add(fwd_user.id)
    save_blacklist(blacklist)
    await msg.reply_text(
        f"✅ Đã thêm {fwd_user.full_name} (id: {fwd_user.id}) vào blacklist. (Tổng: {len(blacklist)})"
    )


# ---------- Tự động đăng ký group/channel khi bot được add vào ----------

async def handle_bot_added(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Được gọi khi trạng thái CỦA CHÍNH BOT thay đổi trong 1 chat (được add, được lên admin, bị kick...)."""
    my_update = update.my_chat_member
    if my_update is None:
        return

    chat = my_update.chat
    new_status = my_update.new_chat_member.status

    if new_status in (ChatMember.ADMINISTRATOR, ChatMember.MEMBER):
        # Ghi nhận chat này vào danh sách bảo vệ (chỉ thật sự hoạt động tốt nếu bot là admin)
        protected_chats[str(chat.id)] = chat.title or str(chat.id)
        save_protected_chats(protected_chats)
        logger.info(f"Đã đăng ký bảo vệ: {chat.title} ({chat.id}) - status={new_status}")

        # Báo cho admin biết qua DM (nếu admin đã /start với bot trước đó)
        for admin_id in ADMIN_IDS:
            try:
                note = "✅ Đã thêm vào danh sách bảo vệ." if new_status == ChatMember.ADMINISTRATOR \
                    else "⚠️ Bot đã được thêm nhưng CHƯA phải admin -> cần cấp quyền 'Ban users' để kick hoạt động."
                await context.bot.send_message(
                    chat_id=admin_id,
                    text=f"🆕 Bot vừa được thêm vào: {chat.title} (id: {chat.id})\n{note}",
                )
            except Exception:
                pass  # admin chưa /start với bot thì bỏ qua

    elif new_status in (ChatMember.LEFT, ChatMember.BANNED):
        protected_chats.pop(str(chat.id), None)
        save_protected_chats(protected_chats)
        logger.info(f"Bot đã rời/bị kick khỏi {chat.title} ({chat.id}) -> bỏ khỏi danh sách bảo vệ")


# ---------- Lệnh /check dùng NGAY BÊN TRONG group/channel ----------

async def cmd_check(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Gõ /check trong group hoặc channel để bot tự kiểm tra quyền admin của chính nó tại đó.
    Nếu đã là admin -> tự động thêm chat này vào danh sách bảo vệ luôn."""
    chat = update.effective_chat
    if chat.type not in ("group", "supergroup", "channel"):
        return  # /check chỉ có tác dụng trong group/channel, bỏ qua nếu dùng ở DM

    try:
        me = await context.bot.get_chat_member(chat.id, context.bot.id)
    except Exception as e:
        await context.bot.send_message(chat_id=chat.id, text=f"❌ Không kiểm tra được: {e}")
        return

    if me.status == ChatMember.ADMINISTRATOR:
        protected_chats[str(chat.id)] = chat.title or str(chat.id)
        save_protected_chats(protected_chats)
        await context.bot.send_message(chat_id=chat.id, text="✅️ Đã có quyền admin")
    else:
        await context.bot.send_message(chat_id=chat.id, text="🔴 Chưa phát hiện quyền admin, vui lòng cấp quyền admin")


# ---------- Lệnh quản lý danh sách group/channel cần bảo vệ ----------

async def cmd_listchats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    if not protected_chats:
        await update.message.reply_text("Chưa có group/channel nào được bảo vệ.")
        return
    text = "\n".join(f"{cid} — {title}" for cid, title in protected_chats.items())
    await update.message.reply_text(f"🛡️ Đang bảo vệ ({len(protected_chats)}):\n{text}")


async def cmd_removechat(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    if not context.args:
        await update.message.reply_text("Dùng: /removechat <chat_id>")
        return
    cid = context.args[0]
    if protected_chats.pop(cid, None) is not None:
        save_protected_chats(protected_chats)
        await update.message.reply_text(f"✅ Đã bỏ {cid} khỏi danh sách bảo vệ.")
    else:
        await update.message.reply_text("Không tìm thấy chat_id này trong danh sách.")


async def cmd_addchat(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Thêm thủ công 1 group/channel vào danh sách bảo vệ bằng chat_id.
    Dùng cho trường hợp bot đã được add làm admin TỪ TRƯỚC khi chạy script,
    nên không có event my_chat_member để tự động ghi nhận."""
    if not is_admin(update.effective_user.id):
        return
    if not context.args:
        await update.message.reply_text("Dùng: /addchat <chat_id>\n(chat_id group/channel dạng số âm, ví dụ -1001234567890)")
        return
    try:
        cid = int(context.args[0])
    except ValueError:
        await update.message.reply_text("chat_id phải là số.")
        return

    try:
        chat = await context.bot.get_chat(cid)
        me = await context.bot.get_chat_member(cid, context.bot.id)
        if me.status != ChatMember.ADMINISTRATOR:
            await update.message.reply_text(
                f"⚠️ Bot chưa phải admin ở '{chat.title}'. "
                f"Hãy cấp quyền admin (Ban users) trước khi thêm."
            )
            return
    except Exception as e:
        await update.message.reply_text(f"❌ Không truy cập được chat_id {cid}: {e}")
        return

    protected_chats[str(cid)] = chat.title or str(cid)
    save_protected_chats(protected_chats)
    await update.message.reply_text(f"✅ Đã thêm '{chat.title}' (id: {cid}) vào danh sách bảo vệ.")


# ---------- Xử lý sự kiện join Group A ----------

async def handle_chat_member_update(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_member_update = update.chat_member
    if chat_member_update is None:
        return

    chat_id = chat_member_update.chat.id
    chat_title = chat_member_update.chat.title
    if str(chat_id) not in protected_chats:
        return

    old_status = chat_member_update.old_chat_member.status
    new_status = chat_member_update.new_chat_member.status
    user = chat_member_update.new_chat_member.user

    just_joined = old_status in (ChatMember.LEFT, ChatMember.BANNED) and new_status == ChatMember.MEMBER
    if not just_joined:
        return

    logger.info(f"User {user.id} ({user.full_name}) vừa vào '{chat_title}' ({chat_id}).")

    if user.id in blacklist:
        logger.info(f"User {user.id} nằm trong blacklist -> KICK khỏi '{chat_title}'")
        try:
            await context.bot.ban_chat_member(chat_id=chat_id, user_id=user.id)
            await context.bot.unban_chat_member(chat_id=chat_id, user_id=user.id)
            await context.bot.send_message(
                chat_id=chat_id,
                text=f"⚠️ {user.full_name} đã bị kick (nằm trong danh sách chặn).",
            )
        except Exception as e:
            logger.error(f"Kick user {user.id} khỏi '{chat_title}' thất bại: {e}")
    else:
        logger.info(f"User {user.id} không nằm trong blacklist -> OK")


def main():
    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("addblack", cmd_addblack))
    app.add_handler(CommandHandler("removeblack", cmd_removeblack))
    app.add_handler(CommandHandler("listblack", cmd_listblack))
    app.add_handler(CommandHandler("listchats", cmd_listchats))
    app.add_handler(CommandHandler("removechat", cmd_removechat))
    app.add_handler(CommandHandler("addchat", cmd_addchat))

    # Tin nhắn forward trong chat riêng (private chat) với bot
    app.add_handler(MessageHandler(filters.FORWARDED & filters.ChatType.PRIVATE, handle_forwarded_message))

    # Bot tự nhận diện khi được thêm vào group/channel mới
    app.add_handler(ChatMemberHandler(handle_bot_added, ChatMemberHandler.MY_CHAT_MEMBER))

    app.add_handler(ChatMemberHandler(handle_chat_member_update, ChatMemberHandler.CHAT_MEMBER))

    logger.info("Bot đang chạy...")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
