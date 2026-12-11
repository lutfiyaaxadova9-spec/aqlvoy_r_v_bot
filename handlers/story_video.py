import logging
from pathlib import Path
import tempfile
import time

import requests
from telebot import TeleBot
from telebot.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from handlers.helpers import safe_delete_message, safe_edit_message
from handlers.image_tools import _build_story_photos_keyboard
from handlers.session import clear_story_state, get_session
from services.media import MAX_VIDEO_NOTE_DURATION, MediaError
from services.story_ai import split_story_into_scenes
from services.story_video import VIDEO_FORMATS, create_story_video
from services.tts import VOICE_PRESETS

logger = logging.getLogger(__name__)


def _build_format_keyboard() -> InlineKeyboardMarkup:
    markup = InlineKeyboardMarkup(row_width=1)
    for fmt_key, (label, _) in VIDEO_FORMATS.items():
        markup.add(InlineKeyboardButton(label, callback_data=f"story:fmt:{fmt_key}"))
    markup.add(InlineKeyboardButton("❌ Bekor qilish", callback_data="story:cancel"))
    return markup


def _build_voice_keyboard() -> InlineKeyboardMarkup:
    markup = InlineKeyboardMarkup(row_width=1)
    for voice_key, (label, _) in VOICE_PRESETS.items():
        markup.add(InlineKeyboardButton(label, callback_data=f"story:voice:{voice_key}"))
    markup.add(InlineKeyboardButton("❌ Bekor qilish", callback_data="story:cancel"))
    return markup


def _build_result_keyboard(duration: int) -> InlineKeyboardMarkup:
    markup = InlineKeyboardMarkup(row_width=1)
    if duration <= MAX_VIDEO_NOTE_DURATION:
        markup.add(
            InlineKeyboardButton("🔵 Dumaloq videoga aylantirish", callback_data="make_video_note")
        )
    markup.add(InlineKeyboardButton("🎬 Yangi hikoya yaratish", callback_data="story:start"))
    return markup


def _prompt_for_photos(bot: TeleBot, chat_id: int, story_text: str) -> None:
    session = get_session(chat_id)
    session.story_text = story_text
    session.mode = "story_photos"

    scenes = split_story_into_scenes(story_text)
    photo_count = len(session.story_photo_ids)
    extra_hint = (
        f"\n📎 Sizda hozir {photo_count} ta biriktirilgan rasm bor. Yana rasm yuborishingiz yoki davom etishingiz mumkin."
        if photo_count > 0
        else "\nEndi sahnalar uchun 1 yoki bir nechta rasm yuboring, yoki rasmsiz chiroyli fonlar bilan davom eting:"
    )
    bot.send_message(
        chat_id,
        f"📖 Hikoya qabul qilindi ({len(scenes)} ta sahnaga ajratiladi).{extra_hint}",
        reply_markup=_build_story_photos_keyboard(photo_count),
    )


def _download_session_photos(
    bot: TeleBot,
    photo_items: list[tuple[str, int | None]],
    target_dir: Path,
) -> list[Path]:
    downloaded: list[Path] = []
    for idx, (file_id, _) in enumerate(photo_items):
        try:
            file_info = bot.get_file(file_id)
            if not file_info.file_path:
                continue
            raw = bot.download_file(file_info.file_path)
            img_path = target_dir / f"user_photo_{idx:02d}.jpg"
            img_path.write_bytes(raw)
            downloaded.append(img_path)
        except Exception as exc:
            logger.warning("Hikoya rasmini yuklab bo'lmadi (%s): %s", file_id, exc)
    return downloaded


def _generate_and_send_story_video(
    bot: TeleBot,
    chat_id: int,
    proxy_url: str | None = None,
    gemini_api_key: str | None = None,
) -> None:
    session = get_session(chat_id)
    story_text = session.story_text
    photo_items = list(session.story_photo_ids)
    format_key = session.story_format
    voice_key = session.story_voice

    clear_story_state(chat_id)

    if not story_text.strip():
        bot.send_message(chat_id, "❌ Hikoya matni topilmadi. /story buyrug'i bilan qaytadan boshlang.")
        return

    status_msg = bot.send_message(chat_id, "⏳ Hikoya videosi tayyorlanmoqda...")
    last_update = [0.0]

    def on_progress(text: str) -> None:
        now = time.monotonic()
        if now - last_update[0] >= 2.0:
            last_update[0] = now
            safe_edit_message(bot, chat_id, status_msg.message_id, text)

    try:
        bot.send_chat_action(chat_id, "upload_video")
        with tempfile.TemporaryDirectory(prefix="aqlvoy_story_run_") as tmp_dir:
            tmp_path = Path(tmp_dir)
            photos_dir = tmp_path / "photos"
            photos_dir.mkdir(parents=True, exist_ok=True)
            image_paths = _download_session_photos(bot, photo_items, photos_dir)

            output_video = tmp_path / "story_video.mp4"
            result = create_story_video(
                story_text=story_text,
                output_path=output_video,
                format_key=format_key,
                voice_key=voice_key,
                image_paths=image_paths,
                proxy_url=proxy_url,
                gemini_api_key=gemini_api_key,
                progress_callback=on_progress,
            )

            tts_note = "🔊 Ovozli" if result.used_tts else "🔇 Ovozsiz (subtitrli)"
            ai_note = " • 🤖 AI" if result.used_ai else ""
            caption = (
                f"🎬 Hikoya videosi tayyor!\n"
                f"📐 Format: {format_key} ({result.width}x{result.height})\n"
                f"🎞 Sahnalar: {result.scene_count} ta • ⏱ {result.duration} soniya\n"
                f"{tts_note}{ai_note}"
            )
            bot.send_chat_action(chat_id, "upload_video")
            with result.file_path.open("rb") as video_file:
                bot.send_video(
                    chat_id,
                    video_file,
                    duration=result.duration,
                    width=result.width,
                    height=result.height,
                    caption=caption,
                    reply_markup=_build_result_keyboard(result.duration),
                    supports_streaming=True,
                    timeout=180,
                )

        safe_delete_message(bot, chat_id, status_msg.message_id)
    except MediaError as exc:
        safe_edit_message(bot, chat_id, status_msg.message_id, f"❌ {exc}")
    except requests.exceptions.RequestException:
        logger.exception("Tayyor hikoya videosini Telegram'ga yuklashda tarmoq xatosi")
        safe_edit_message(
            bot,
            chat_id,
            status_msg.message_id,
            "❌ Video yaratildi, lekin Telegram'ga yuklash vaqti tugadi yoki tarmoq uzildi. Qisqaroq matn bilan qayta urinib ko'ring.",
        )
    except Exception:
        logger.exception("Hikoya videosini yaratishda kutilmagan xato")
        safe_edit_message(
            bot,
            chat_id,
            status_msg.message_id,
            "❌ Hikoya videosini yaratishda kutilmagan xatolik yuz berdi.",
        )


def register_story_handlers(
    bot: TeleBot,
    proxy_url: str | None = None,
    gemini_api_key: str | None = None,
) -> None:
    """Hikoyalar asosida video yaratish handlerlarini ro'yxatdan o'tkazadi."""
    from handlers.start import BOTTOM_MENU_TEXTS

    @bot.message_handler(commands=["story"])
    def handle_story_command(message: Message) -> None:
        chat_id = message.chat.id
        clear_story_state(chat_id)
        session = get_session(chat_id)
        session.mode = "story_text"
        bot.reply_to(
            message,
            "🎬 Hikoya asosida video yaratish boshlandi!\n\n"
            "Menga hikoyangiz matnini yuboring (1 yoki bir nechta paragraf).\n"
            "Har bir paragraf yoki gap alohida sahnaga aylanadi.\n\n"
            "Bekor qilish: /cancel",
        )

    @bot.message_handler(
        content_types=["text"],
        func=lambda m: bool(
            m.text
            and not m.text.lstrip().startswith("/")
            and m.text.strip() not in BOTTOM_MENU_TEXTS
            and get_session(m.chat.id).mode == "story_text"
        ),
    )
    def handle_story_text_input(message: Message) -> None:
        story_text = (message.text or "").strip()
        if len(story_text) < 5:
            bot.reply_to(message, "Iltimos, kamida bir nechta so'zdan iborat hikoya matnini yuboring.")
            return
        _prompt_for_photos(bot, message.chat.id, story_text)

    @bot.callback_query_handler(func=lambda call: bool(call.data and call.data.startswith("story:")))
    def handle_story_callback(call: CallbackQuery) -> None:
        msg = call.message
        if not msg:
            return
        chat_id = msg.chat.id
        action = call.data.split(":", 1)[1]
        session = get_session(chat_id)

        if action == "start":
            clear_story_state(chat_id)
            session = get_session(chat_id)
            session.mode = "story_text"
            bot.answer_callback_query(call.id)
            bot.send_message(
                chat_id,
                "🎬 Hikoya asosida video yaratish!\n\n"
                "Hikoyangiz matnini yuboring (bekor qilish: /cancel):",
            )
            return

        if action == "from_last_text":
            pending = (session.pending_quick_story_text or "").strip()
            if not pending:
                bot.answer_callback_query(call.id, "Matn topilmadi.", show_alert=True)
                return
            clear_story_state(chat_id)
            session = get_session(chat_id)
            session.pending_quick_story_text = None
            bot.answer_callback_query(call.id, "Hikoya qabul qilindi")
            _prompt_for_photos(bot, chat_id, pending)
            return

        if action == "cancel":
            clear_story_state(chat_id)
            bot.answer_callback_query(call.id, "Bekor qilindi")
            safe_edit_message(bot, chat_id, msg.message_id, "❌ Hikoya video yaratish bekor qilindi.")
            return

        if action == "clear_photos":
            session.story_photo_ids = []
            bot.answer_callback_query(call.id, "Rasmlar tozalandi")
            safe_edit_message(
                bot,
                chat_id,
                msg.message_id,
                "🗑 Biriktirilgan rasmlar tozalandi. Yangi rasm yuboring yoki rasmsiz davom eting:",
                reply_markup=_build_story_photos_keyboard(0),
            )
            return

        if action in ("skip_photos", "photos_done"):
            if action == "skip_photos":
                session.story_photo_ids = []
            if not session.story_text.strip():
                bot.answer_callback_query(call.id, "Avval hikoya matnini yuboring.", show_alert=True)
                return
            session.mode = "story_format"
            bot.answer_callback_query(call.id)
            safe_edit_message(
                bot,
                chat_id,
                msg.message_id,
                "📐 Video formatini tanlang:",
                reply_markup=_build_format_keyboard(),
            )
            return

        if action.startswith("fmt:"):
            fmt_key = action.split(":", 1)[1]
            if fmt_key not in VIDEO_FORMATS:
                bot.answer_callback_query(call.id, "Noto'g'ri format.", show_alert=True)
                return
            session.story_format = fmt_key
            session.mode = "story_voice"
            bot.answer_callback_query(call.id)
            safe_edit_message(
                bot,
                chat_id,
                msg.message_id,
                "🎙 Hikoya uchun ovoz turini tanlang:",
                reply_markup=_build_voice_keyboard(),
            )
            return

        if action.startswith("voice:"):
            voice_key = action.split(":", 1)[1]
            if voice_key not in VOICE_PRESETS:
                bot.answer_callback_query(call.id, "Noto'g'ri ovoz.", show_alert=True)
                return
            session.story_voice = voice_key
            bot.answer_callback_query(call.id, "Video yaratish boshlandi!")
            safe_delete_message(bot, chat_id, msg.message_id)
            _generate_and_send_story_video(
                bot=bot,
                chat_id=chat_id,
                proxy_url=proxy_url,
                gemini_api_key=gemini_api_key,
            )
