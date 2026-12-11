import logging
from pathlib import Path
import tempfile
import time

import requests
from telebot import TeleBot
from telebot.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from handlers.helpers import safe_delete_message, safe_edit_message
from handlers.session import clear_story_state, get_session
from services.fairytale import (
    CHARACTER_VOICE_PROFILES,
    FairytaleAnalysis,
    analyze_fairytale,
    create_audio_fairytale,
    cycle_character_voice,
)
from services.fairytale_store import save_fairytale
from services.media import MediaError
from services.qr_code import build_fairytale_qr_payload, generate_fairytale_qr_image

logger = logging.getLogger(__name__)

MAX_CHARACTER_BUTTONS = 6
_BOT_USERNAME_CACHE: dict[int, str | None] = {}


def _get_bot_username(bot: TeleBot) -> str | None:
    bot_id = id(bot)
    if bot_id in _BOT_USERNAME_CACHE:
        return _BOT_USERNAME_CACHE[bot_id]
    try:
        me = bot.get_me()
        username = getattr(me, "username", None)
        _BOT_USERNAME_CACHE[bot_id] = username
        return username
    except Exception:
        return None


def _format_analysis_summary(analysis: FairytaleAnalysis) -> str:
    lines = [
        f"🧚 Ertak: {analysis.title}",
        f"📜 Nutq bo'laklari: {len(analysis.segments)} ta",
        "",
        "🎭 Aniqlangan qahramonlar va ovozlar:",
    ]
    for speaker, profile_key in analysis.character_voices.items():
        profile = CHARACTER_VOICE_PROFILES.get(profile_key, CHARACTER_VOICE_PROFILES["narrator"])
        lines.append(f"• {speaker} → {profile.label}")

    lines.append("\nOvozni o'zgartirish uchun qahramon tugmasini bosing yoki ertakni yarating:")
    return "\n".join(lines)


def _build_fairytale_review_keyboard(analysis: FairytaleAnalysis) -> InlineKeyboardMarkup:
    markup = InlineKeyboardMarkup(row_width=1)
    markup.add(
        InlineKeyboardButton(
            "🎙 Ovozli ertak va QR-kod yaratish",
            callback_data="ertak:render",
        )
    )
    speakers = list(analysis.character_voices.keys())[:MAX_CHARACTER_BUTTONS]
    for idx, speaker in enumerate(speakers):
        profile_key = analysis.character_voices[speaker]
        profile = CHARACTER_VOICE_PROFILES.get(profile_key, CHARACTER_VOICE_PROFILES["narrator"])
        markup.add(
            InlineKeyboardButton(
                f"🎛 {speaker}: {profile.label}",
                callback_data=f"ertak:cycle:{idx}",
            )
        )
    markup.add(InlineKeyboardButton("❌ Bekor qilish", callback_data="ertak:cancel"))
    return markup


def start_fairytale_review(
    bot: TeleBot,
    chat_id: int,
    story_text: str,
    gemini_api_key: str | None = None,
    proxy_url: str | None = None,
) -> None:
    """Ertakni tahlil qilib, aniqlangan qahramonlar va ovoz sozlamalarini ko'rsatadi."""
    status_msg = bot.send_message(chat_id, "🔍 Ertak qahramonlari aniqlanmoqda...")
    try:
        analysis = analyze_fairytale(
            story_text,
            gemini_api_key=gemini_api_key,
            proxy_url=proxy_url,
        )
        session = get_session(chat_id)
        session.fairytale_text = story_text
        session.fairytale_analysis = analysis
        session.mode = "fairytale_review"

        safe_edit_message(
            bot,
            chat_id,
            status_msg.message_id,
            _format_analysis_summary(analysis),
            reply_markup=_build_fairytale_review_keyboard(analysis),
        )
    except MediaError as exc:
        safe_edit_message(bot, chat_id, status_msg.message_id, f"❌ {exc}")
    except Exception:
        logger.exception("Ertakni tahlil qilishda kutilmagan xato")
        safe_edit_message(
            bot,
            chat_id,
            status_msg.message_id,
            "❌ Ertakni tahlil qilishda kutilmagan xatolik yuz berdi.",
        )


def _render_and_send_fairytale(
    bot: TeleBot,
    chat_id: int,
    proxy_url: str | None = None,
) -> None:
    session = get_session(chat_id)
    analysis: FairytaleAnalysis | None = session.fairytale_analysis
    story_text = session.fairytale_text

    if not analysis or not story_text.strip():
        bot.send_message(chat_id, "❌ Ertak ma'lumotlari topilmadi. /ertak bilan qaytadan boshlang.")
        return

    clear_story_state(chat_id)
    status_msg = bot.send_message(chat_id, "🎙 Qahramonlar ovozi yozilmoqda...")
    last_update = [0.0]

    def on_progress(text: str) -> None:
        now = time.monotonic()
        if now - last_update[0] >= 1.8:
            last_update[0] = now
            safe_edit_message(bot, chat_id, status_msg.message_id, text)

    try:
        bot.send_chat_action(chat_id, "upload_audio")
        with tempfile.TemporaryDirectory(prefix="aqlvoy_ertak_out_") as tmp_dir:
            tmp_path = Path(tmp_dir)
            audio_path = tmp_path / "ovozli_ertak.mp3"
            result = create_audio_fairytale(
                analysis=analysis,
                output_path=audio_path,
                proxy_url=proxy_url,
                progress_callback=on_progress,
            )

            chars_summary = ", ".join(result.character_voices.keys())
            audio_caption = (
                f"🧚 {result.title}\n"
                f"🎭 Qahramonlar: {chars_summary}\n"
                f"⏱ Davomiyligi: {result.duration} soniya • 🎙 {result.segment_count} ta bo'lak"
            )
            with result.file_path.open("rb") as audio_file:
                sent_audio = bot.send_audio(
                    chat_id,
                    audio_file,
                    duration=result.duration,
                    title=result.title,
                    performer="Aqlvoy Ertakchi",
                    caption=audio_caption,
                    timeout=180,
                )

            sent_audio_obj = getattr(sent_audio, "audio", None)
            audio_file_id = getattr(sent_audio_obj, "file_id", None)
            tale_id = save_fairytale(
                title=result.title,
                text=story_text,
                character_voices=result.character_voices,
                audio_file_id=audio_file_id,
                duration=result.duration,
            )

            bot_username = _get_bot_username(bot)
            qr_payload = build_fairytale_qr_payload(
                title=result.title,
                tale_id=tale_id,
                bot_username=bot_username,
                fallback_text=story_text,
            )
            subtitle = (
                f"Skanerlang va @{bot_username} da tinglang"
                if bot_username and audio_file_id
                else "Aqlvoy Ovozli Ertak QR-kodi"
            )
            qr_path = tmp_path / "ertak_qr.png"
            generate_fairytale_qr_image(
                payload=qr_payload,
                output_path=qr_path,
                title=result.title,
                subtitle=subtitle,
            )

            qr_caption = (
                f"📱 «{result.title}» ertagi uchun QR-kod tayyor!\n"
                + (
                    f"Skanerlanganda @{bot_username} da ertak avtomatik ochiladi."
                    if bot_username and audio_file_id
                    else "Ertak ma'lumoti QR-kodga joylandi."
                )
            )
            bot.send_chat_action(chat_id, "upload_photo")
            with qr_path.open("rb") as qr_file:
                bot.send_photo(chat_id, qr_file, caption=qr_caption)

        safe_delete_message(bot, chat_id, status_msg.message_id)
    except MediaError as exc:
        safe_edit_message(bot, chat_id, status_msg.message_id, f"❌ {exc}")
    except requests.exceptions.RequestException:
        logger.exception("Ovozli ertakni Telegram'ga yuklashda tarmoq xatosi")
        safe_edit_message(
            bot,
            chat_id,
            status_msg.message_id,
            "❌ Ovozli ertak yaratildi, lekin Telegram'ga yuklashda tarmoq xatosi yuz berdi. Qayta urinib ko'ring.",
        )
    except Exception:
        logger.exception("Ovozli ertak va QR-kod yaratishda kutilmagan xato")
        safe_edit_message(
            bot,
            chat_id,
            status_msg.message_id,
            "❌ Ovozli ertak yaratishda kutilmagan xatolik yuz berdi.",
        )


def register_fairytale_handlers(
    bot: TeleBot,
    proxy_url: str | None = None,
    gemini_api_key: str | None = None,
) -> None:
    """Ertak qahramonlarini aniqlash, ovozli ertak va QR-kod handlerlarini ro'yxatdan o'tkazadi."""
    from handlers.start import BOTTOM_MENU_TEXTS

    @bot.message_handler(commands=["ertak"])
    def handle_ertak_command(message: Message) -> None:
        chat_id = message.chat.id
        clear_story_state(chat_id)
        session = get_session(chat_id)
        session.mode = "fairytale_text"
        bot.reply_to(
            message,
            "🧚 Ovozli ertak va QR-kod yaratish!\n\n"
            "Menga ertak matnini yuboring. Aqlvoy qahramonlarni avtomatik aniqlab, "
            "har biriga alohida ovoz beradi va yakunda QR-kod ham yaratadi.\n\n"
            "Misol:\n"
            "Zumrad va Qimmat\n"
            "— Qayerga ketyapsan, qizim? — so'radi Kampir.\n"
            "— O'rmonga ketyapman, — javob berdi Zumrad.\n\n"
            "Bekor qilish: /cancel",
        )

    @bot.message_handler(
        content_types=["text"],
        func=lambda m: bool(
            m.text
            and not m.text.lstrip().startswith("/")
            and m.text.strip() not in BOTTOM_MENU_TEXTS
            and get_session(m.chat.id).mode == "fairytale_text"
        ),
    )
    def handle_fairytale_text_input(message: Message) -> None:
        story_text = (message.text or "").strip()
        if len(story_text) < 5:
            bot.reply_to(message, "Iltimos, kamida bir nechta so'zdan iborat ertak matnini yuboring.")
            return
        start_fairytale_review(
            bot=bot,
            chat_id=message.chat.id,
            story_text=story_text,
            gemini_api_key=gemini_api_key,
            proxy_url=proxy_url,
        )

    @bot.callback_query_handler(func=lambda call: bool(call.data and call.data.startswith("ertak:")))
    def handle_fairytale_callback(call: CallbackQuery) -> None:
        msg = call.message
        if not msg:
            return
        chat_id = msg.chat.id
        action = call.data.split(":", 1)[1]
        session = get_session(chat_id)

        if action == "from_last_text":
            pending = (session.pending_quick_story_text or "").strip()
            if not pending:
                bot.answer_callback_query(call.id, "Matn topilmadi.", show_alert=True)
                return
            clear_story_state(chat_id)
            get_session(chat_id).pending_quick_story_text = None
            bot.answer_callback_query(call.id, "Qahramonlar aniqlanmoqda...")
            start_fairytale_review(
                bot=bot,
                chat_id=chat_id,
                story_text=pending,
                gemini_api_key=gemini_api_key,
                proxy_url=proxy_url,
            )
            return

        if action == "cancel":
            clear_story_state(chat_id)
            bot.answer_callback_query(call.id, "Bekor qilindi")
            safe_edit_message(bot, chat_id, msg.message_id, "❌ Ovozli ertak yaratish bekor qilindi.")
            return

        if action.startswith("cycle:"):
            analysis: FairytaleAnalysis | None = session.fairytale_analysis
            if not analysis:
                bot.answer_callback_query(call.id, "Ertak sessiyasi topilmadi.", show_alert=True)
                return
            try:
                idx = int(action.split(":", 1)[1])
                speakers = list(analysis.character_voices.keys())
                speaker = speakers[idx]
            except (ValueError, IndexError):
                bot.answer_callback_query(call.id, "Qahramon topilmadi.", show_alert=True)
                return

            new_profile_key = cycle_character_voice(analysis.character_voices[speaker])
            analysis.character_voices[speaker] = new_profile_key
            new_profile = CHARACTER_VOICE_PROFILES[new_profile_key]
            bot.answer_callback_query(call.id, f"{speaker}: {new_profile.label}")
            safe_edit_message(
                bot,
                chat_id,
                msg.message_id,
                _format_analysis_summary(analysis),
                reply_markup=_build_fairytale_review_keyboard(analysis),
            )
            return

        if action == "render":
            if not session.fairytale_analysis:
                bot.answer_callback_query(call.id, "Avval ertak matnini yuboring.", show_alert=True)
                return
            bot.answer_callback_query(call.id, "Ovozli ertak tayyorlanmoqda!")
            safe_delete_message(bot, chat_id, msg.message_id)
            _render_and_send_fairytale(bot=bot, chat_id=chat_id, proxy_url=proxy_url)
