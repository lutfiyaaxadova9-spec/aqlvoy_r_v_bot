import html
import logging
from pathlib import Path
from typing import Iterable

from telebot import TeleBot
from telebot.handler_backends import BaseMiddleware, CancelUpdate
from telebot.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    ReplyKeyboardRemove,
)

from handlers.helpers import safe_edit_message
from handlers.start import build_bottom_menu_keyboard
from services.access_control import (
    DEFAULT_ACCESS_STORE_PATH,
    STATUS_APPROVED,
    STATUS_PENDING,
    STATUS_REJECTED,
    STATUS_REVOKED,
    approve_user,
    create_invite,
    extract_invite_code,
    get_user_record,
    is_owner,
    is_user_allowed,
    list_invites,
    list_users,
    redeem_invite,
    revoke_invite,
    set_user_status,
)

logger = logging.getLogger(__name__)

RESTRICTED_ACCESS_TEXT = (
    "🔒 Assalomu alaykum! Aqlvoy bot hozircha faqat taklifnoma va bot egasining tasdig'i asosida ishlaydi.\n\n"
    "Botdan foydalanish uchun bot egasidan taklif havolasi yoki taklif kodini oling.\n"
    "Agar sizda taklif kodi bo'lsa, uni shu chatga yuboring."
)

PENDING_ACCESS_TEXT = (
    "⏳ So'rovingiz qabul qilingan va hozir bot egasi tomonidan ko'rib chiqilmoqda.\n\n"
    "Tasdiqlanganingizdan so'ng sizga xabar yuboriladi va barcha imkoniyatlar ochiladi."
)

DENIED_ACCESS_TEXT = (
    "🔒 Kechirasiz, sizning botdan foydalanish ruxsatingiz hozircha faol emas.\n\n"
    "Qayta kirish uchun bot egasidan yangi taklif havolasi yoki taklif kodi so'rang."
)


def _format_user_display(user) -> tuple[str, str | None]:
    if user is None:
        return "Foydalanuvchi", None
    first = (getattr(user, "first_name", None) or "").strip()
    last = (getattr(user, "last_name", None) or "").strip()
    full_name = " ".join(part for part in (first, last) if part) or "Foydalanuvchi"
    username = (getattr(user, "username", None) or "").strip() or None
    return full_name, username


def _format_record_label(record: dict) -> str:
    uid = record.get("user_id")
    full_name = record.get("full_name") or f"User {uid}"
    username = record.get("username")
    handle = f" (@{username})" if username else ""
    return f"{full_name}{handle} [ID: {uid}]"


def _get_bot_username(bot: TeleBot) -> str | None:
    cached = getattr(bot, "_aqlvoy_username", None)
    if cached:
        return cached
    try:
        me = bot.get_me()
        username = (getattr(me, "username", None) or "").strip() or None
        if username:
            setattr(bot, "_aqlvoy_username", username)
        return username
    except Exception:
        return None


def _build_invite_message(bot: TeleBot, invite: dict) -> str:
    code = invite["code"]
    safe_code = html.escape(code)
    max_uses = invite.get("max_uses", 1)
    mode_label = (
        "🛡 2 bosqichli (bot egasi tasdig'i bilan)"
        if invite.get("requires_approval", True)
        else "⚡ Darhol ruxsat beruvchi"
    )
    username = _get_bot_username(bot)
    lines = [
        "🎟 Yangi taklifnoma yaratildi!",
        f"• Turi: {mode_label}",
        f"• Foydalanish limiti: {max_uses} marta",
        f"• Taklif kodi: <code>{safe_code}</code>",
    ]
    if username:
        safe_username = html.escape(username)
        lines.append(
            f"• Taklif havolasi: https://t.me/{safe_username}?start=invite_{safe_code}"
        )
    else:
        lines.append(f"• Botga yuborish buyrug'i: <code>/start invite_{safe_code}</code>")
    return "\n".join(lines)


def _build_owner_review_keyboard(user_id: int) -> InlineKeyboardMarkup:
    markup = InlineKeyboardMarkup(row_width=2)
    markup.add(
        InlineKeyboardButton("✅ Tasdiqlash", callback_data=f"access:approve:{user_id}"),
        InlineKeyboardButton("❌ Rad etish", callback_data=f"access:reject:{user_id}"),
    )
    return markup


def _build_admin_panel_keyboard() -> InlineKeyboardMarkup:
    markup = InlineKeyboardMarkup(row_width=2)
    markup.add(
        InlineKeyboardButton("🛡 Tasdiqlashli taklif (1 ta)", callback_data="access:new:strict:1"),
        InlineKeyboardButton("👥 Tasdiqlashli taklif (5 ta)", callback_data="access:new:strict:5"),
    )
    markup.add(
        InlineKeyboardButton("⚡ Darhol ruxsatli taklif (1 ta)", callback_data="access:new:instant:1"),
    )
    markup.add(
        InlineKeyboardButton("⏳ Kutilayotganlar", callback_data="access:list:pending"),
        InlineKeyboardButton("✅ Ruxsat etilganlar", callback_data="access:list:approved"),
    )
    markup.add(
        InlineKeyboardButton("🎟 Faol takliflar", callback_data="access:list:invites"),
    )
    return markup


def _build_admin_summary_text(store_path: Path | str | None) -> str:
    pending_count = len(list_users(status=STATUS_PENDING, store_path=store_path))
    approved_count = len(list_users(status=STATUS_APPROVED, store_path=store_path))
    active_invites = len(list_invites(include_inactive=False, store_path=store_path))
    return (
        "🛡 Aqlvoy ruxsat boshqaruv paneli\n\n"
        f"• ⏳ Tasdiq kutayotganlar: {pending_count}\n"
        f"• ✅ Tasdiqlangan foydalanuvchilar: {approved_count}\n"
        f"• 🎟 Faol taklifnomalar: {active_invites}\n\n"
        "Kerakli amalni tanlang yoki buyruqlardan foydalaning:\n"
        "/invite [soni] — tasdiqlashli taklif\n"
        "/invite_instant [soni] — darhol ruxsatli taklif\n"
        "/approve <user_id> · /revoke_user <user_id>"
    )


def _notify_owners_pending(
    bot: TeleBot,
    owner_ids: tuple[int, ...],
    user_record: dict,
    invite_code: str,
) -> None:
    if not owner_ids:
        logger.warning(
            "Yangi pending foydalanuvchi (%s), lekin OWNER_IDS sozlanmagan.",
            user_record.get("user_id"),
        )
        return

    uid = int(user_record["user_id"])
    label = _format_record_label(user_record)
    text = (
        "🔔 Yangi kirish so'rovi (taklifnoma orqali)\n\n"
        f"👤 Foydalanuvchi: {label}\n"
        f"🎟 Taklif kodi: {invite_code}\n\n"
        "Botdan foydalanishga ruxsat berasizmi?"
    )
    markup = _build_owner_review_keyboard(uid)
    for owner_id in owner_ids:
        try:
            bot.send_message(owner_id, text, reply_markup=markup)
        except Exception as exc:
            logger.warning("Bot egasiga (%s) bildirishnoma yuborilmadi: %s", owner_id, exc)


def _notify_owners_instant_join(
    bot: TeleBot,
    owner_ids: tuple[int, ...],
    user_record: dict,
    invite_code: str,
) -> None:
    if not owner_ids:
        return
    uid = int(user_record["user_id"])
    label = _format_record_label(user_record)
    markup = InlineKeyboardMarkup()
    markup.add(InlineKeyboardButton("🚫 Ruxsatni olish", callback_data=f"access:revoke_user:{uid}"))
    text = (
        "⚡ Darhol ruxsatli taklifnoma ishlatildi\n\n"
        f"👤 Foydalanuvchi: {label}\n"
        f"🎟 Taklif kodi: {invite_code}\n"
        "Holat: ✅ Ruxsat berildi"
    )
    for owner_id in owner_ids:
        try:
            bot.send_message(owner_id, text, reply_markup=markup)
        except Exception as exc:
            logger.warning("Bot egasiga (%s) bildirishnoma yuborilmadi: %s", owner_id, exc)


def _send_restricted_notice(
    bot: TeleBot,
    message: Message,
    store_path: Path | str | None,
) -> None:
    user_id = getattr(getattr(message, "from_user", None), "id", None)
    record = get_user_record(user_id, store_path=store_path)
    status = record.get("status") if record else None

    if status == STATUS_PENDING:
        text = PENDING_ACCESS_TEXT
    elif status in {STATUS_REJECTED, STATUS_REVOKED}:
        text = DENIED_ACCESS_TEXT
    else:
        text = RESTRICTED_ACCESS_TEXT

    bot.send_message(
        message.chat.id,
        text,
        reply_markup=ReplyKeyboardRemove(),
    )


def _process_invite_attempt(
    bot: TeleBot,
    message: Message,
    code: str,
    *,
    owner_ids: tuple[int, ...],
    store_path: Path | str | None,
) -> None:
    user = getattr(message, "from_user", None)
    user_id = getattr(user, "id", None)
    if user_id is None:
        return

    full_name, username = _format_user_display(user)
    result = redeem_invite(
        code,
        user_id,
        username=username,
        full_name=full_name,
        store_path=store_path,
    )

    if result.outcome == STATUS_PENDING and result.user:
        bot.send_message(
            message.chat.id,
            "⏳ Taklifnoma qabul qilindi!\n\n"
            "So'rovingiz bot egasiga yuborildi. Tasdiqlanganingizdan so'ng sizga xabar beriladi.",
            reply_markup=ReplyKeyboardRemove(),
        )
        _notify_owners_pending(bot, owner_ids, result.user, code)
        return

    if result.outcome == STATUS_APPROVED and result.user:
        bot.send_message(
            message.chat.id,
            f"✅ Xush kelibsiz, {full_name}! Sizga darhol ruxsat berildi.\n\n"
            "Boshlash uchun /start ni bosing yoki pastki menyudan bo'lim tanlang.",
            reply_markup=build_bottom_menu_keyboard(),
        )
        _notify_owners_instant_join(bot, owner_ids, result.user, code)
        return

    if result.outcome == "already_pending":
        bot.send_message(
            message.chat.id,
            PENDING_ACCESS_TEXT,
            reply_markup=ReplyKeyboardRemove(),
        )
        return

    if result.outcome == "already_approved":
        bot.send_message(
            message.chat.id,
            "✅ Sizga allaqachon ruxsat berilgan. /start ni bosib davom etishingiz mumkin.",
            reply_markup=build_bottom_menu_keyboard(),
        )
        return

    error_messages = {
        "revoked": "❌ Bu taklifnoma bekor qilingan. Bot egasidan yangi taklifnoma so'rang.",
        "exhausted": "❌ Bu taklifnomadan foydalanish limiti tugagan. Bot egasidan yangi taklifnoma so'rang.",
        "invalid": "❌ Taklif kodi topilmadi yoki noto'g'ri. Kodni tekshirib qayta yuboring.",
    }
    bot.send_message(
        message.chat.id,
        error_messages.get(result.outcome, RESTRICTED_ACCESS_TEXT),
        reply_markup=ReplyKeyboardRemove(),
    )


class AccessControlMiddleware(BaseMiddleware):
    """Enforces invitation-only and owner-approved access before feature handlers run."""

    def __init__(
        self,
        bot: TeleBot,
        *,
        owner_ids: Iterable[int] = (),
        approved_user_ids: Iterable[int] = (),
        store_path: Path | str | None = DEFAULT_ACCESS_STORE_PATH,
    ) -> None:
        super().__init__()
        self.bot = bot
        self.owner_ids = tuple(int(uid) for uid in owner_ids)
        self.approved_user_ids = tuple(int(uid) for uid in approved_user_ids)
        self.store_path = store_path
        self.update_sensitive = True
        self.update_types = ["message", "callback_query"]

    def pre_process_message(self, message: Message, data: dict):
        user_id = getattr(getattr(message, "from_user", None), "id", None)
        if is_user_allowed(
            user_id,
            owner_ids=self.owner_ids,
            approved_user_ids=self.approved_user_ids,
            store_path=self.store_path,
        ):
            return None

        if user_id is None:
            return CancelUpdate()

        text = getattr(message, "text", None)
        invite_code = extract_invite_code(text, store_path=self.store_path)
        if invite_code:
            _process_invite_attempt(
                self.bot,
                message,
                invite_code,
                owner_ids=self.owner_ids,
                store_path=self.store_path,
            )
            return CancelUpdate()

        _send_restricted_notice(self.bot, message, self.store_path)
        return CancelUpdate()

    def post_process_message(self, message: Message, data: dict, exception) -> None:
        return None

    def pre_process_callback_query(self, call: CallbackQuery, data: dict):
        user_id = getattr(getattr(call, "from_user", None), "id", None)
        if is_user_allowed(
            user_id,
            owner_ids=self.owner_ids,
            approved_user_ids=self.approved_user_ids,
            store_path=self.store_path,
        ):
            return None

        try:
            self.bot.answer_callback_query(
                call.id,
                "🔒 Botdan foydalanish faqat ruxsat etilgan foydalanuvchilar uchun.",
                show_alert=True,
            )
        except Exception:
            pass
        return CancelUpdate()

    def post_process_callback_query(self, call: CallbackQuery, data: dict, exception) -> None:
        return None


def _parse_int_arg(text: str | None, default: int | None = None) -> int | None:
    parts = (text or "").strip().split(maxsplit=1)
    if len(parts) < 2:
        return default
    try:
        return int(parts[1].strip())
    except ValueError:
        return None


def _parse_str_arg(text: str | None) -> str | None:
    parts = (text or "").strip().split(maxsplit=1)
    if len(parts) < 2:
        return None
    return parts[1].strip() or None


def register_access_handlers(
    bot: TeleBot,
    *,
    owner_ids: Iterable[int] = (),
    approved_user_ids: Iterable[int] = (),
    access_store_path: Path | str | None = DEFAULT_ACCESS_STORE_PATH,
) -> AccessControlMiddleware:
    """Register access control middleware and owner-only invite/approval handlers."""
    owners = tuple(int(uid) for uid in owner_ids)
    approved = tuple(int(uid) for uid in approved_user_ids)

    middleware = AccessControlMiddleware(
        bot,
        owner_ids=owners,
        approved_user_ids=approved,
        store_path=access_store_path,
    )
    bot.setup_middleware(middleware)

    def _require_owner_message(message: Message) -> int | None:
        uid = getattr(getattr(message, "from_user", None), "id", None)
        if not is_owner(uid, owners):
            bot.reply_to(message, "⛔ Bu buyruq faqat bot egasi uchun.")
            return None
        return int(uid)

    def _create_and_send_invite(
        chat_id: int,
        owner_id: int,
        *,
        max_uses: int,
        requires_approval: bool,
    ) -> None:
        invite = create_invite(
            created_by=owner_id,
            max_uses=max_uses,
            requires_approval=requires_approval,
            store_path=access_store_path,
        )
        bot.send_message(
            chat_id,
            _build_invite_message(bot, invite),
            parse_mode="HTML",
        )

    @bot.message_handler(commands=["admin"])
    def handle_admin_panel(message: Message) -> None:
        if _require_owner_message(message) is None:
            return
        bot.reply_to(
            message,
            _build_admin_summary_text(access_store_path),
            reply_markup=_build_admin_panel_keyboard(),
        )

    @bot.message_handler(commands=["invite"])
    def handle_invite_command(message: Message) -> None:
        owner_id = _require_owner_message(message)
        if owner_id is None:
            return
        max_uses = _parse_int_arg(getattr(message, "text", None), default=1)
        if max_uses is None or max_uses < 1:
            bot.reply_to(message, "Ishlatish: /invite [soni] (masalan: /invite 1 yoki /invite 5)")
            return
        _create_and_send_invite(
            message.chat.id,
            owner_id,
            max_uses=max_uses,
            requires_approval=True,
        )

    @bot.message_handler(commands=["invite_instant"])
    def handle_invite_instant_command(message: Message) -> None:
        owner_id = _require_owner_message(message)
        if owner_id is None:
            return
        max_uses = _parse_int_arg(getattr(message, "text", None), default=1)
        if max_uses is None or max_uses < 1:
            bot.reply_to(
                message,
                "Ishlatish: /invite_instant [soni] (masalan: /invite_instant 1)",
            )
            return
        _create_and_send_invite(
            message.chat.id,
            owner_id,
            max_uses=max_uses,
            requires_approval=False,
        )

    @bot.message_handler(commands=["approve"])
    def handle_approve_command(message: Message) -> None:
        owner_id = _require_owner_message(message)
        if owner_id is None:
            return
        target_id = _parse_int_arg(getattr(message, "text", None))
        if target_id is None or target_id <= 0:
            bot.reply_to(message, "Ishlatish: /approve <user_id>")
            return
        record = approve_user(target_id, approved_by=owner_id, store_path=access_store_path)
        bot.reply_to(
            message,
            f"✅ Foydalanuvchi tasdiqlandi: {_format_record_label(record)}",
        )
        try:
            bot.send_message(
                target_id,
                "✅ Tabriklaymiz! Bot egasi sizga ruxsat berdi.\n"
                "Boshlash uchun /start ni bosing yoki pastki menyudan foydalaning.",
                reply_markup=build_bottom_menu_keyboard(),
            )
        except Exception:
            pass

    @bot.message_handler(commands=["revoke_user"])
    def handle_revoke_user_command(message: Message) -> None:
        owner_id = _require_owner_message(message)
        if owner_id is None:
            return
        target_id = _parse_int_arg(getattr(message, "text", None))
        if target_id is None or target_id <= 0:
            bot.reply_to(message, "Ishlatish: /revoke_user <user_id>")
            return
        if is_owner(target_id, owners):
            bot.reply_to(message, "⚠️ Bot egasining ruxsatini bekor qilib bo'lmaydi.")
            return
        record = set_user_status(
            target_id,
            STATUS_REVOKED,
            actor_id=owner_id,
            store_path=access_store_path,
        )
        if not record:
            bot.reply_to(message, f"ID {target_id} bo'yicha foydalanuvchi topilmadi.")
            return
        bot.reply_to(
            message,
            f"🚫 Foydalanuvchi ruxsati bekor qilindi: {_format_record_label(record)}",
        )

    @bot.message_handler(commands=["revoke_invite"])
    def handle_revoke_invite_command(message: Message) -> None:
        if _require_owner_message(message) is None:
            return
        code = _parse_str_arg(getattr(message, "text", None))
        if not code:
            bot.reply_to(message, "Ishlatish: /revoke_invite <KOD>")
            return
        invite = revoke_invite(code, store_path=access_store_path)
        if not invite:
            bot.reply_to(message, f"Taklif kodi topilmadi: {code.upper()}")
            return
        bot.reply_to(
            message,
            f"🚫 Taklifnoma bekor qilindi: <code>{html.escape(invite['code'])}</code>",
            parse_mode="HTML",
        )

    @bot.callback_query_handler(func=lambda call: bool(call.data and call.data.startswith("access:")))
    def handle_access_callback(call: CallbackQuery) -> None:
        owner_id = getattr(getattr(call, "from_user", None), "id", None)
        if not is_owner(owner_id, owners):
            bot.answer_callback_query(call.id, "⛔ Faqat bot egasi uchun.", show_alert=True)
            return

        msg = call.message
        if not msg:
            bot.answer_callback_query(call.id)
            return

        parts = call.data.split(":")
        action = parts[1] if len(parts) > 1 else ""

        if action == "panel":
            bot.answer_callback_query(call.id)
            safe_edit_message(
                bot,
                msg.chat.id,
                msg.message_id,
                _build_admin_summary_text(access_store_path),
                reply_markup=_build_admin_panel_keyboard(),
            )
            return

        if action == "new" and len(parts) >= 4:
            mode = parts[2]
            try:
                max_uses = max(1, int(parts[3]))
            except ValueError:
                max_uses = 1
            bot.answer_callback_query(call.id, "Taklifnoma yaratildi")
            _create_and_send_invite(
                msg.chat.id,
                int(owner_id),
                max_uses=max_uses,
                requires_approval=(mode != "instant"),
            )
            return

        if action == "approve" and len(parts) >= 3:
            target_id = int(parts[2])
            record = approve_user(target_id, approved_by=int(owner_id), store_path=access_store_path)
            bot.answer_callback_query(call.id, "✅ Tasdiqlandi")
            markup = InlineKeyboardMarkup(row_width=2)
            markup.add(
                InlineKeyboardButton("🚫 Ruxsatni olish", callback_data=f"access:revoke_user:{target_id}"),
                InlineKeyboardButton("🛠 Admin panel", callback_data="access:panel"),
            )
            safe_edit_message(
                bot,
                msg.chat.id,
                msg.message_id,
                f"✅ Tasdiqlandi: {_format_record_label(record)}",
                reply_markup=markup,
            )
            try:
                bot.send_message(
                    target_id,
                    "✅ Tabriklaymiz! Bot egasi kirish so'rovingizni tasdiqladi.\n"
                    "Endi /start ni bosib Aqlvoy botning barcha imkoniyatlaridan foydalanishingiz mumkin!",
                    reply_markup=build_bottom_menu_keyboard(),
                )
            except Exception:
                pass
            return

        if action == "reject" and len(parts) >= 3:
            target_id = int(parts[2])
            record = set_user_status(
                target_id,
                STATUS_REJECTED,
                actor_id=int(owner_id),
                store_path=access_store_path,
            )
            bot.answer_callback_query(call.id, "❌ Rad etildi")
            label = _format_record_label(record) if record else f"User {target_id}"
            markup = InlineKeyboardMarkup(row_width=2)
            markup.add(
                InlineKeyboardButton("✅ Baribir tasdiqlash", callback_data=f"access:approve:{target_id}"),
                InlineKeyboardButton("🛠 Admin panel", callback_data="access:panel"),
            )
            safe_edit_message(
                bot,
                msg.chat.id,
                msg.message_id,
                f"❌ Rad etildi: {label}",
                reply_markup=markup,
            )
            try:
                bot.send_message(
                    target_id,
                    "❌ Kechirasiz, hozircha kirish so'rovingiz tasdiqlanmadi.",
                    reply_markup=ReplyKeyboardRemove(),
                )
            except Exception:
                pass
            return

        if action == "revoke_user" and len(parts) >= 3:
            target_id = int(parts[2])
            if is_owner(target_id, owners):
                bot.answer_callback_query(call.id, "Bot egasini bekor qilib bo'lmaydi", show_alert=True)
                return
            record = set_user_status(
                target_id,
                STATUS_REVOKED,
                actor_id=int(owner_id),
                store_path=access_store_path,
            )
            bot.answer_callback_query(call.id, "🚫 Ruxsat bekor qilindi")
            label = _format_record_label(record) if record else f"User {target_id}"
            markup = InlineKeyboardMarkup(row_width=2)
            markup.add(
                InlineKeyboardButton("♻️ Qayta tiklash", callback_data=f"access:approve:{target_id}"),
                InlineKeyboardButton("🛠 Admin panel", callback_data="access:panel"),
            )
            safe_edit_message(
                bot,
                msg.chat.id,
                msg.message_id,
                f"🚫 Ruxsat bekor qilindi: {label}",
                reply_markup=markup,
            )
            return

        if action == "revoke_invite" and len(parts) >= 3:
            code = parts[2]
            revoke_invite(code, store_path=access_store_path)
            bot.answer_callback_query(call.id, f"🚫 {code} bekor qilindi")
            action = "list"
            parts = ["access", "list", "invites"]

        if action == "list" and len(parts) >= 3:
            kind = parts[2]
            bot.answer_callback_query(call.id)
            markup = InlineKeyboardMarkup(row_width=2)
            if kind == "pending":
                pending = list_users(status=STATUS_PENDING, store_path=access_store_path)
                if not pending:
                    text = "⏳ Hozircha tasdiq kutayotgan foydalanuvchilar yo'q."
                else:
                    lines = ["⏳ Tasdiq kutayotgan foydalanuvchilar:\n"]
                    for u in pending[:10]:
                        uid = int(u["user_id"])
                        lines.append(f"• {_format_record_label(u)} (kod: {u.get('invite_code') or '-'})")
                        markup.add(
                            InlineKeyboardButton(f"✅ {uid}", callback_data=f"access:approve:{uid}"),
                            InlineKeyboardButton(f"❌ {uid}", callback_data=f"access:reject:{uid}"),
                        )
                    if len(pending) > 10:
                        lines.append(f"\n… va yana {len(pending) - 10} ta so'rov")
                    text = "\n".join(lines)
            elif kind == "approved":
                approved_users = list_users(status=STATUS_APPROVED, store_path=access_store_path)
                if not approved_users:
                    text = "✅ Hozircha ro'yxatda tasdiqlangan foydalanuvchilar yo'q."
                else:
                    lines = ["✅ Tasdiqlangan foydalanuvchilar:\n"]
                    for u in approved_users[:10]:
                        uid = int(u["user_id"])
                        lines.append(f"• {_format_record_label(u)}")
                        markup.add(
                            InlineKeyboardButton(
                                f"🚫 Olib tashlash ({uid})",
                                callback_data=f"access:revoke_user:{uid}",
                            )
                        )
                    if len(approved_users) > 10:
                        lines.append(f"\n… va yana {len(approved_users) - 10} ta foydalanuvchi")
                    text = "\n".join(lines)
            else:
                invites = list_invites(include_inactive=False, store_path=access_store_path)
                if not invites:
                    text = "🎟 Hozircha faol taklifnomalar yo'q."
                else:
                    lines = ["🎟 Faol taklifnomalar:\n"]
                    for inv in invites[:10]:
                        inv_code = inv["code"]
                        inv_mode = "Tasdiqlashli" if inv.get("requires_approval", True) else "Darhol"
                        lines.append(
                            f"• {inv_code} ({inv_mode}, {inv.get('uses', 0)}/{inv.get('max_uses', 1)})"
                        )
                        markup.add(
                            InlineKeyboardButton(
                                f"🚫 Bekor qilish ({inv_code})",
                                callback_data=f"access:revoke_invite:{inv_code}",
                            )
                        )
                    if len(invites) > 10:
                        lines.append(f"\n… va yana {len(invites) - 10} ta taklifnoma")
                    text = "\n".join(lines)

            markup.add(InlineKeyboardButton("⬅️ Orqaga", callback_data="access:panel"))
            safe_edit_message(bot, msg.chat.id, msg.message_id, text, reply_markup=markup)
            return

        bot.answer_callback_query(call.id)

    return middleware
