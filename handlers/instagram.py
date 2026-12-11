import logging
from pathlib import Path
import tempfile

from telebot import TeleBot
from telebot.types import InlineKeyboardButton, InlineKeyboardMarkup, Message

from handlers.helpers import safe_delete_message, safe_edit_message
from handlers.session import get_session
from services.media import MediaError, download_instagram_video, extract_instagram_url

logger = logging.getLogger(__name__)


def _build_video_note_keyboard() -> InlineKeyboardMarkup:
    markup = InlineKeyboardMarkup()
    markup.add(
        InlineKeyboardButton(
            text="🔵 Dumaloq videoga aylantirish",
            callback_data="make_video_note",
        )
    )
    return markup


TEXT_INPUT_MODES = {"assistant", "awaiting_image_caption", "fairytale_text", "story_text"}


def register_instagram_handlers(
    bot: TeleBot,
    cookies_file: str | None = None,
    proxy_url: str | None = None,
) -> None:
    """Instagram video havolalarini yuklab oluvchi handlerlarni ro'yxatdan o'tkazadi."""

    @bot.message_handler(
        content_types=["text"],
        func=lambda m: bool(
            m.text
            and not m.text.lstrip().startswith("/")
            and get_session(m.chat.id).mode not in TEXT_INPUT_MODES
            and extract_instagram_url(m.text)
        ),
    )
    def handle_instagram_link(message: Message) -> None:
        url = extract_instagram_url(message.text)
        if not url:
            return

        chat_id = message.chat.id
        status_msg = bot.reply_to(message, "⏳ Instagram videosi yuklab olinmoqda...")

        try:
            bot.send_chat_action(chat_id, "upload_video")
            with tempfile.TemporaryDirectory(prefix="aqlvoy_ig_") as tmp_dir:
                downloaded = download_instagram_video(
                    url=url,
                    output_dir=Path(tmp_dir),
                    cookies_file=cookies_file,
                    proxy_url=proxy_url,
                )
                with downloaded.file_path.open("rb") as video_file:
                    bot.send_video(
                        chat_id,
                        video_file,
                        duration=downloaded.duration,
                        caption=f"🎬 {downloaded.title}",
                        reply_to_message_id=message.message_id,
                        reply_markup=_build_video_note_keyboard(),
                        supports_streaming=True,
                        timeout=180,
                    )
            safe_delete_message(bot, chat_id, status_msg.message_id)
        except MediaError as exc:
            safe_edit_message(bot, chat_id, status_msg.message_id, f"❌ {exc}")
        except Exception:
            logger.exception("Instagram havolasini qayta ishlashda xato: %s", url)
            safe_edit_message(
                bot,
                chat_id,
                status_msg.message_id,
                "❌ Videoni yuklab olishda kutilmagan xatolik yuz berdi. Keyinroq qayta urinib ko'ring.",
            )
