import logging
from pathlib import Path
import tempfile

from telebot import TeleBot
from telebot.types import CallbackQuery, Message

from handlers.helpers import safe_delete_message, safe_edit_message
from services.media import (
    MAX_TELEGRAM_DOWNLOAD_BYTES,
    MediaError,
    convert_to_video_note,
)

logger = logging.getLogger(__name__)

VIDEO_EXTENSIONS = (".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v")


def is_video_document(message: Message) -> bool:
    """Hujjat sifatida yuborilgan fayl video ekanligini tekshiradi."""
    doc = getattr(message, "document", None)
    if not doc:
        return False
    mime = (doc.mime_type or "").lower()
    if mime.startswith("video/"):
        return True
    file_name = (doc.file_name or "").lower()
    return file_name.endswith(VIDEO_EXTENSIONS)


def _process_video_to_note(
    bot: TeleBot,
    chat_id: int,
    file_id: str,
    file_size: int | None,
    reply_to_message_id: int | None = None,
) -> None:
    """Telegram faylini yuklab olib, dumaloq video sifatida qayta yuboradi."""
    if file_size and file_size > MAX_TELEGRAM_DOWNLOAD_BYTES:
        bot.send_message(
            chat_id,
            "❌ Video hajmi juda katta (Telegram botlari 20 MB gacha bo'lgan fayllarni yuklab ola oladi).",
            reply_to_message_id=reply_to_message_id,
        )
        return

    status_msg = bot.send_message(
        chat_id,
        "⏳ Video dumaloq formatga o'tkazilmoqda...",
        reply_to_message_id=reply_to_message_id,
    )

    try:
        bot.send_chat_action(chat_id, "record_video_note")
        file_info = bot.get_file(file_id)
        if not file_info.file_path:
            raise MediaError("Telegram'dan video fayl manzilini olib bo'lmadi.")

        downloaded_bytes = bot.download_file(file_info.file_path)

        with tempfile.TemporaryDirectory(prefix="aqlvoy_vnote_") as tmp_dir:
            tmp_path = Path(tmp_dir)
            input_path = tmp_path / "input_video.mp4"
            output_path = tmp_path / "video_note.mp4"
            input_path.write_bytes(downloaded_bytes)

            result = convert_to_video_note(input_path=input_path, output_path=output_path)

            bot.send_chat_action(chat_id, "upload_video_note")
            with result.file_path.open("rb") as note_file:
                bot.send_video_note(
                    chat_id,
                    note_file,
                    duration=result.duration,
                    length=result.length,
                    reply_to_message_id=reply_to_message_id,
                    timeout=180,
                )

        safe_delete_message(bot, chat_id, status_msg.message_id)
        if result.was_trimmed:
            bot.send_message(
                chat_id,
                "ℹ️ Telegram dumaloq video limiti 60 soniya bo'lgani uchun videoning birinchi 60 soniyasi olindi.",
            )
    except MediaError as exc:
        safe_edit_message(bot, chat_id, status_msg.message_id, f"❌ {exc}")
    except Exception:
        logger.exception("Dumaloq videoga o'tkazishda kutilmagan xato")
        safe_edit_message(
            bot,
            chat_id,
            status_msg.message_id,
            "❌ Videoni dumaloq formatga o'tkazishda xatolik yuz berdi.",
        )


def register_video_note_handlers(bot: TeleBot) -> None:
    """Oddiy videoni dumaloq video formatiga aylantiruvchi handlerlarni ro'yxatdan o'tkazadi."""

    @bot.message_handler(content_types=["video"])
    def handle_video_message(message: Message) -> None:
        video = message.video
        if not video:
            return
        _process_video_to_note(
            bot=bot,
            chat_id=message.chat.id,
            file_id=video.file_id,
            file_size=video.file_size,
            reply_to_message_id=message.message_id,
        )

    @bot.message_handler(content_types=["document"], func=is_video_document)
    def handle_video_document(message: Message) -> None:
        doc = message.document
        if not doc:
            return
        _process_video_to_note(
            bot=bot,
            chat_id=message.chat.id,
            file_id=doc.file_id,
            file_size=doc.file_size,
            reply_to_message_id=message.message_id,
        )

    @bot.callback_query_handler(func=lambda call: call.data == "make_video_note")
    def handle_make_video_note_callback(call: CallbackQuery) -> None:
        msg = call.message
        if not msg or not getattr(msg, "video", None):
            bot.answer_callback_query(call.id, "Video topilmadi.", show_alert=True)
            return

        bot.answer_callback_query(call.id, "Dumaloq video tayyorlanmoqda...")
        _process_video_to_note(
            bot=bot,
            chat_id=msg.chat.id,
            file_id=msg.video.file_id,
            file_size=msg.video.file_size,
            reply_to_message_id=msg.message_id,
        )
