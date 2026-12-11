import logging
from pathlib import Path
import tempfile

from telebot import TeleBot
from telebot.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from handlers.helpers import safe_delete_message, safe_edit_message
from handlers.session import clear_story_state, get_session
from services.image_processor import IMAGE_ACTION_LABELS, apply_image_effect
from services.media import MAX_TELEGRAM_DOWNLOAD_BYTES, MediaError

logger = logging.getLogger(__name__)

IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp", ".bmp")
MAX_STORY_PHOTOS = 10


def is_image_document(message: Message) -> bool:
    """Hujjat sifatida yuborilgan fayl rasm ekanligini tekshiradi."""
    doc = getattr(message, "document", None)
    if not doc:
        return False
    mime = (doc.mime_type or "").lower()
    if mime.startswith("image/"):
        return True
    file_name = (doc.file_name or "").lower()
    return file_name.endswith(IMAGE_EXTENSIONS)


def build_image_edit_keyboard() -> InlineKeyboardMarkup:
    """Rasmni qayta ishlash tugmalari menyusini yaratadi."""
    markup = InlineKeyboardMarkup(row_width=3)
    markup.add(
        InlineKeyboardButton("⚫ Qora-oq", callback_data="img:bw"),
        InlineKeyboardButton("🟤 Sepia", callback_data="img:sepia"),
        InlineKeyboardButton("🎞 Vintage", callback_data="img:vintage"),
    )
    markup.add(
        InlineKeyboardButton("💧 Xiralashtirish", callback_data="img:blur"),
        InlineKeyboardButton("✨ Tiniqlashtirish", callback_data="img:sharpen"),
        InlineKeyboardButton("☀️ Yorqin", callback_data="img:bright"),
    )
    markup.add(
        InlineKeyboardButton("🪞 Ko'zgu", callback_data="img:mirror"),
        InlineKeyboardButton("🔄 90°", callback_data="img:rotate"),
        InlineKeyboardButton("🖼 Ramka", callback_data="img:frame"),
    )
    markup.add(
        InlineKeyboardButton("📱 9:16", callback_data="img:ratio_9_16"),
        InlineKeyboardButton("🟦 1:1", callback_data="img:ratio_1_1"),
        InlineKeyboardButton("📺 16:9", callback_data="img:ratio_16_9"),
    )
    markup.add(
        InlineKeyboardButton("✍️ Matn yozish", callback_data="img:caption"),
        InlineKeyboardButton("🎬 Hikoya-video", callback_data="img:to_story"),
    )
    return markup


def _build_story_photos_keyboard(photo_count: int) -> InlineKeyboardMarkup:
    markup = InlineKeyboardMarkup(row_width=1)
    if photo_count > 0:
        markup.add(
            InlineKeyboardButton(
                f"✅ {photo_count} ta rasm bilan davom etish",
                callback_data="story:photos_done",
            ),
            InlineKeyboardButton("🗑 Rasmlarni tozalash", callback_data="story:clear_photos"),
        )
    else:
        markup.add(
            InlineKeyboardButton("🎨 Rasmsiz davom etish", callback_data="story:skip_photos"),
        )
    markup.add(InlineKeyboardButton("❌ Bekor qilish", callback_data="story:cancel"))
    return markup


def _extract_image_from_message(message: Message | None) -> tuple[str, int | None] | None:
    """Xabar ichidan eng yuqori sifatli rasm file_id va hajmini ajratib oladi."""
    if not message:
        return None
    photos = getattr(message, "photo", None)
    if photos:
        best = photos[-1]
        return best.file_id, getattr(best, "file_size", None)
    if is_image_document(message):
        doc = message.document
        return doc.file_id, getattr(doc, "file_size", None)
    return None


def _resolve_target_photo(message: Message, chat_id: int) -> tuple[str, int | None] | None:
    """Callback xabaridan, reply qilingan xabardan yoki sessiyadan rasmni topadi."""
    direct = _extract_image_from_message(message)
    if direct:
        return direct
    replied = _extract_image_from_message(getattr(message, "reply_to_message", None))
    if replied:
        return replied
    session = get_session(chat_id)
    if session.last_photo_file_id:
        return session.last_photo_file_id, session.last_photo_file_size
    return None


def _process_and_send_image(
    bot: TeleBot,
    chat_id: int,
    file_id: str,
    file_size: int | None,
    action: str,
    caption_text: str | None = None,
    reply_to_message_id: int | None = None,
) -> None:
    """Rasmni Telegram'dan yuklab olib, tanlangan effekt bilan qayta yuboradi."""
    if file_size and file_size > MAX_TELEGRAM_DOWNLOAD_BYTES:
        bot.send_message(
            chat_id,
            "❌ Rasm hajmi 20 MB dan katta. Kichikroq rasm yuboring.",
            reply_to_message_id=reply_to_message_id,
        )
        return

    status_msg = bot.send_message(
        chat_id,
        "⏳ Rasm qayta ishlanmoqda...",
        reply_to_message_id=reply_to_message_id,
    )

    try:
        bot.send_chat_action(chat_id, "upload_photo")
        file_info = bot.get_file(file_id)
        if not file_info.file_path:
            raise MediaError("Telegram'dan rasm manzilini olib bo'lmadi.")

        raw_bytes = bot.download_file(file_info.file_path)
        with tempfile.TemporaryDirectory(prefix="aqlvoy_img_") as tmp_dir:
            tmp_path = Path(tmp_dir)
            input_path = tmp_path / "input_image"
            output_path = tmp_path / "processed.jpg"
            input_path.write_bytes(raw_bytes)

            apply_image_effect(
                input_path=input_path,
                output_path=output_path,
                action=action,
                text=caption_text,
            )

            label = IMAGE_ACTION_LABELS.get(action, "✨ Natija")
            with output_path.open("rb") as out_file:
                sent = bot.send_photo(
                    chat_id,
                    out_file,
                    caption=f"{label} tayyor! Yana o'zgartirishingiz yoki hikoya-videoga qo'shishingiz mumkin:",
                    reply_to_message_id=reply_to_message_id,
                    reply_markup=build_image_edit_keyboard(),
                )
            sent_photo = _extract_image_from_message(sent)
            if sent_photo:
                session = get_session(chat_id)
                session.last_photo_file_id, session.last_photo_file_size = sent_photo

        safe_delete_message(bot, chat_id, status_msg.message_id)
    except MediaError as exc:
        safe_edit_message(bot, chat_id, status_msg.message_id, f"❌ {exc}")
    except Exception:
        logger.exception("Rasmni qayta ishlashda kutilmagan xato (%s)", action)
        safe_edit_message(
            bot,
            chat_id,
            status_msg.message_id,
            "❌ Rasmni qayta ishlashda kutilmagan xatolik yuz berdi.",
        )


def _handle_incoming_image(bot: TeleBot, message: Message, file_id: str, file_size: int | None) -> None:
    chat_id = message.chat.id
    session = get_session(chat_id)

    if session.mode == "story_photos":
        if file_size and file_size > MAX_TELEGRAM_DOWNLOAD_BYTES:
            bot.reply_to(message, "❌ Bu rasm 20 MB dan katta, iltimos kichikroq rasm yuboring.")
            return
        if len(session.story_photo_ids) >= MAX_STORY_PHOTOS:
            bot.reply_to(
                message,
                f"ℹ️ Maksimal {MAX_STORY_PHOTOS} ta rasm qabul qilinadi. Davom etish tugmasini bosing.",
                reply_markup=_build_story_photos_keyboard(len(session.story_photo_ids)),
            )
            return
        session.story_photo_ids.append((file_id, file_size))
        count = len(session.story_photo_ids)
        bot.reply_to(
            message,
            f"✅ {count}-rasm hikoyaga qo'shildi. Yana rasm yuborishingiz yoki davom etishingiz mumkin:",
            reply_markup=_build_story_photos_keyboard(count),
        )
        return

    session.last_photo_file_id = file_id
    session.last_photo_file_size = file_size
    bot.reply_to(
        message,
        "🖼 Rasm qabul qilindi! Quyidagi amallardan birini tanlang:",
        reply_markup=build_image_edit_keyboard(),
    )


def register_image_handlers(bot: TeleBot) -> None:
    """Rasmni tahrirlash va rasmga matn yozish handlerlarini ro'yxatdan o'tkazadi."""
    from handlers.start import BOTTOM_MENU_TEXTS

    @bot.message_handler(content_types=["photo"])
    def handle_photo_message(message: Message) -> None:
        extracted = _extract_image_from_message(message)
        if not extracted:
            return
        _handle_incoming_image(bot, message, extracted[0], extracted[1])

    @bot.message_handler(content_types=["document"], func=is_image_document)
    def handle_image_document(message: Message) -> None:
        extracted = _extract_image_from_message(message)
        if not extracted:
            return
        _handle_incoming_image(bot, message, extracted[0], extracted[1])

    @bot.callback_query_handler(func=lambda call: bool(call.data and call.data.startswith("img:")))
    def handle_image_callback(call: CallbackQuery) -> None:
        msg = call.message
        if not msg:
            return
        chat_id = msg.chat.id
        action = call.data.split(":", 1)[1]

        photo_info = _resolve_target_photo(msg, chat_id)
        if not photo_info:
            bot.answer_callback_query(
                call.id,
                "Rasm topilmadi. Iltimos, yangidan rasm yuboring.",
                show_alert=True,
            )
            return

        file_id, file_size = photo_info
        session = get_session(chat_id)
        session.last_photo_file_id = file_id
        session.last_photo_file_size = file_size

        if action == "caption":
            session.mode = "awaiting_image_caption"
            bot.answer_callback_query(call.id, "Matnni yuboring")
            bot.send_message(
                chat_id,
                "✍️ Rasmga yoziladigan matnni yuboring (bekor qilish uchun /cancel):",
            )
            return

        if action == "to_story":
            clear_story_state(chat_id)
            session = get_session(chat_id)
            session.story_photo_ids = [(file_id, file_size)]
            session.mode = "story_text"
            bot.answer_callback_query(call.id, "Hikoya matnini yuboring")
            bot.send_message(
                chat_id,
                "🎬 Rasm hikoya loyihasiga qo'shildi!\n\n"
                "Endi video uchun hikoya matnini yuboring (bir nechta gap yoki paragraf yozishingiz mumkin).\n"
                "Bekor qilish: /cancel",
            )
            return

        if action not in IMAGE_ACTION_LABELS:
            bot.answer_callback_query(call.id, "Noma'lum amal.", show_alert=True)
            return

        bot.answer_callback_query(call.id, f"{IMAGE_ACTION_LABELS[action]} bajarilmoqda...")
        _process_and_send_image(
            bot=bot,
            chat_id=chat_id,
            file_id=file_id,
            file_size=file_size,
            action=action,
        )

    @bot.message_handler(
        content_types=["text"],
        func=lambda m: bool(
            m.text
            and not m.text.lstrip().startswith("/")
            and m.text.strip() not in BOTTOM_MENU_TEXTS
            and get_session(m.chat.id).mode == "awaiting_image_caption"
        ),
    )
    def handle_image_caption_text(message: Message) -> None:
        chat_id = message.chat.id
        session = get_session(chat_id)
        session.mode = None

        if not session.last_photo_file_id:
            bot.reply_to(message, "❌ Tahrirlash uchun rasm topilmadi. Avval rasm yuboring.")
            return

        _process_and_send_image(
            bot=bot,
            chat_id=chat_id,
            file_id=session.last_photo_file_id,
            file_size=session.last_photo_file_size,
            action="caption",
            caption_text=message.text,
            reply_to_message_id=message.message_id,
        )
