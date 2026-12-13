import html
import logging
from pathlib import Path
import tempfile
import time

import requests
from telebot import TeleBot
from telebot.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from handlers.helpers import safe_delete_message, safe_edit_message
from handlers.session import clear_story_state, get_session
from services.cartoon_ai import CartoonScript, build_cartoon_script
from services.cartoon_video import create_cartoon_video
from services.fairytale import CHARACTER_VOICE_PROFILES
from services.media import MAX_VIDEO_NOTE_DURATION, MediaError
from services.story_video import VIDEO_FORMATS
from services.voice_clone import is_local_clone_voice_available

logger = logging.getLogger(__name__)

MOOD_LABELS: dict[str, str] = {
    "calm": "🌙 Sokin ertak",
    "magic": "✨ Sehrli",
    "adventure": "🧭 Sarguzasht",
    "happy": "☀️ Quvnoq",
    "dramatic": "🎭 Hayajonli",
}


def _build_cartoon_format_keyboard(
    elevenlabs_available: bool = False,
    use_elevenlabs: bool = False,
    clone_available: bool = False,
    use_clone: bool = False,
) -> InlineKeyboardMarkup:
    markup = InlineKeyboardMarkup(row_width=1)
    if clone_available:
        clone_state = "✅ Yoqilgan" if use_clone else "⚪️ O'chirilgan"
        markup.add(
            InlineKeyboardButton(
                f"🎙 Klonlangan ovoz (clean_voice.wav): {clone_state}",
                callback_data="cartoon:toggle_clone",
            )
        )
    if elevenlabs_available:
        el_state = "✅ Yoqilgan" if use_elevenlabs else "⚪️ O'chirilgan"
        markup.add(
            InlineKeyboardButton(
                f"🎙 Shaxsiy ovoz (ElevenLabs): {el_state}",
                callback_data="cartoon:toggle_el",
            )
        )
    for fmt_key, (label, _) in VIDEO_FORMATS.items():
        markup.add(InlineKeyboardButton(label, callback_data=f"cartoon:fmt:{fmt_key}"))
    markup.add(InlineKeyboardButton("❌ Bekor qilish", callback_data="cartoon:cancel"))
    return markup


def _build_cartoon_result_keyboard(duration: int) -> InlineKeyboardMarkup:
    markup = InlineKeyboardMarkup(row_width=1)
    if duration <= MAX_VIDEO_NOTE_DURATION:
        markup.add(
            InlineKeyboardButton("🔵 Dumaloq videoga aylantirish", callback_data="make_video_note")
        )
    markup.add(InlineKeyboardButton("🎥 Yangi 3D multfilm yaratish", callback_data="cartoon:start"))
    return markup


def _format_cartoon_preview(script: CartoonScript) -> str:
    lines = [
        f"🎥 3D Multfilm ssenariysi tayyor: «{script.title}»",
        f"🎞 Sahnalar: {len(script.scenes)} ta • 🎵 Musiqa: {MOOD_LABELS.get(script.mood, script.mood)}",
        "",
        "🎭 Qahramonlar va ovozlar:",
    ]
    for speaker, prof_key in list(script.character_voices.items())[:8]:
        prof = CHARACTER_VOICE_PROFILES.get(prof_key, CHARACTER_VOICE_PROFILES["narrator"])
        lines.append(f"• {speaker} → {prof.label}")

    lines.append("\n📐 Endi ovoz va video formatini tanlang (subtitrsiz, harakatli 3D multfilm):")
    return "\n".join(lines)


def start_cartoon_preview(
    bot: TeleBot,
    chat_id: int,
    story_text: str,
    gemini_api_key: str | None = None,
    proxy_url: str | None = None,
    elevenlabs_available: bool = False,
) -> None:
    """Ertak matnidan 3D multfilm ssenariysini tuzib, format tanlash tugmalarini chiqaradi."""
    status_msg = bot.send_message(chat_id, "🧠 Ertak 3D multfilm sahnalariga ajratilmoqda...")
    try:
        script = build_cartoon_script(
            story_text,
            gemini_api_key=gemini_api_key,
            proxy_url=proxy_url,
        )
        clone_available = is_local_clone_voice_available()
        session = get_session(chat_id)
        session.cartoon_text = story_text
        session.cartoon_script = script
        session.cartoon_use_clone = clone_available
        session.cartoon_use_elevenlabs = False
        session.mode = "cartoon_format"

        safe_edit_message(
            bot,
            chat_id,
            status_msg.message_id,
            _format_cartoon_preview(script),
            reply_markup=_build_cartoon_format_keyboard(
                elevenlabs_available=elevenlabs_available,
                use_elevenlabs=session.cartoon_use_elevenlabs,
                clone_available=clone_available,
                use_clone=session.cartoon_use_clone,
            ),
        )
    except MediaError as exc:
        safe_edit_message(bot, chat_id, status_msg.message_id, f"❌ {exc}")
    except Exception:
        logger.exception("3D multfilm ssenariysini tuzishda xato")
        safe_edit_message(
            bot,
            chat_id,
            status_msg.message_id,
            "❌ Ertakni 3D multfilmga tayyorlashda kutilmagan xatolik yuz berdi.",
        )


def _generate_and_send_cartoon_video(
    bot: TeleBot,
    chat_id: int,
    proxy_url: str | None = None,
    gemini_api_key: str | None = None,
    hf_token: str | None = None,
    elevenlabs_api_key: str | None = None,
    elevenlabs_voice_id: str | None = None,
) -> None:
    session = get_session(chat_id)
    story_text = session.cartoon_text
    format_key = session.cartoon_format
    script: CartoonScript | None = session.cartoon_script
    clone_available = is_local_clone_voice_available()
    elevenlabs_available = bool(elevenlabs_api_key and elevenlabs_voice_id)

    prefer_cloned_voice = bool(session.cartoon_use_clone and clone_available)
    prefer_elevenlabs = bool(session.cartoon_use_elevenlabs and elevenlabs_available)

    clear_story_state(chat_id)

    if not story_text.strip() and script is None:
        bot.send_message(
            chat_id,
            "❌ Ertak matni topilmadi. /multfilm buyrug'i bilan qaytadan boshlang.",
        )
        return

    status_msg = bot.send_message(
        chat_id,
        "🎥 3D multfilm yaratish boshlandi! Har bir sahna alohida chizilib jonlantirilmoqda...",
    )
    last_update = [0.0]

    def on_progress(text: str) -> None:
        now = time.monotonic()
        if now - last_update[0] >= 2.0:
            last_update[0] = now
            safe_edit_message(bot, chat_id, status_msg.message_id, text)

    try:
        bot.send_chat_action(chat_id, "upload_video")
        with tempfile.TemporaryDirectory(prefix="aqlvoy_cartoon_run_") as tmp_dir:
            output_video = Path(tmp_dir) / "cartoon_3d.mp4"
            result = create_cartoon_video(
                story_text=story_text,
                output_path=output_video,
                format_key=format_key,
                proxy_url=proxy_url,
                gemini_api_key=gemini_api_key,
                hf_token=hf_token,
                elevenlabs_api_key=elevenlabs_api_key,
                elevenlabs_voice_id=elevenlabs_voice_id,
                prefer_elevenlabs=prefer_elevenlabs,
                prefer_cloned_voice=prefer_cloned_voice,
                script=script,
                progress_callback=on_progress,
            )

            if result.used_cloned_voice:
                voice_note = "🎙 Klonlangan ovoz (clean_voice.wav)"
            elif result.used_elevenlabs:
                voice_note = "🎙 Shaxsiy ovoz (ElevenLabs)"
            elif result.used_tts:
                voice_note = "🎭 Qahramon ovozlari"
            else:
                voice_note = "🔇 Ovozsiz"

            music_note = " • 🎵 Fon musiqasi" if result.used_music else ""
            caption = (
                f"🎥 <b>{html.escape(result.title)}</b>\n"
                f"📐 Format: {format_key} ({result.width}x{result.height})\n"
                f"🎞 Sahnalar: {result.scene_count} ta • ⏱ {result.duration} soniya\n"
                f"{voice_note}{music_note}"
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
                    parse_mode="HTML",
                    reply_markup=_build_cartoon_result_keyboard(result.duration),
                    supports_streaming=True,
                    timeout=180,
                )

        safe_delete_message(bot, chat_id, status_msg.message_id)
    except MediaError as exc:
        safe_edit_message(bot, chat_id, status_msg.message_id, f"❌ {exc}")
    except requests.exceptions.RequestException:
        logger.exception("Tayyor 3D multfilmni Telegram'ga yuklashda tarmoq xatosi")
        safe_edit_message(
            bot,
            chat_id,
            status_msg.message_id,
            "❌ 3D multfilm yaratildi, lekin Telegram'ga yuklash vaqti tugadi yoki tarmoq uzildi.",
        )
    except Exception:
        logger.exception("3D multfilm yaratishda kutilmagan xato")
        safe_edit_message(
            bot,
            chat_id,
            status_msg.message_id,
            "❌ 3D multfilm yaratishda kutilmagan xatolik yuz berdi.",
        )


def register_cartoon_handlers(
    bot: TeleBot,
    proxy_url: str | None = None,
    gemini_api_key: str | None = None,
    hf_token: str | None = None,
    elevenlabs_api_key: str | None = None,
    elevenlabs_voice_id: str | None = None,
) -> None:
    """🎥 3D Multfilm buyrug'i va handlerlarini ro'yxatdan o'tkazadi."""
    from handlers.start import BOTTOM_MENU_TEXTS

    elevenlabs_available = bool(elevenlabs_api_key and elevenlabs_voice_id)

    @bot.message_handler(commands=["multfilm", "cartoon"])
    def handle_cartoon_command(message: Message) -> None:
        chat_id = message.chat.id
        clear_story_state(chat_id)
        session = get_session(chat_id)
        session.mode = "cartoon_text"
        bot.reply_to(
            message,
            "🎥 3D Multfilm yaratish boshlandi!\n\n"
            "Menga o'zbek tilidagi ertak matnini yuboring. Aqlvoy:\n"
            "• Ertakni sahnalarga ajratadi\n"
            "• Har bir sahna uchun alohida 3D rasm yaratadi\n"
            "• Qahramonlarni haqiqiy harakatga keltiradi (subtitrsiz)\n"
            "• Qahramonlarga mos ovoz va fon musiqasi qo'shadi\n\n"
            "Bekor qilish: /cancel",
        )

    @bot.message_handler(
        content_types=["text"],
        func=lambda m: bool(
            m.text
            and not m.text.lstrip().startswith("/")
            and m.text.strip() not in BOTTOM_MENU_TEXTS
            and get_session(m.chat.id).mode == "cartoon_text"
        ),
    )
    def handle_cartoon_text_input(message: Message) -> None:
        story_text = (message.text or "").strip()
        if len(story_text) < 5:
            bot.reply_to(message, "Iltimos, kamida bir nechta so'zdan iborat ertak matnini yuboring.")
            return
        start_cartoon_preview(
            bot=bot,
            chat_id=message.chat.id,
            story_text=story_text,
            gemini_api_key=gemini_api_key,
            proxy_url=proxy_url,
            elevenlabs_available=elevenlabs_available,
        )

    @bot.callback_query_handler(func=lambda call: bool(call.data and call.data.startswith("cartoon:")))
    def handle_cartoon_callback(call: CallbackQuery) -> None:
        msg = call.message
        if not msg:
            return
        chat_id = msg.chat.id
        action = call.data.split(":", 1)[1]
        session = get_session(chat_id)
        clone_available = is_local_clone_voice_available()

        if action == "start":
            clear_story_state(chat_id)
            session = get_session(chat_id)
            session.mode = "cartoon_text"
            bot.answer_callback_query(call.id)
            bot.send_message(
                chat_id,
                "🎥 3D Multfilm yaratish!\n\n"
                "Ertak matnini yuboring (bekor qilish: /cancel):",
            )
            return

        if action == "cancel":
            clear_story_state(chat_id)
            bot.answer_callback_query(call.id, "Bekor qilindi")
            safe_edit_message(bot, chat_id, msg.message_id, "❌ 3D multfilm yaratish bekor qilindi.")
            return

        if action in ("toggle_clone", "toggle_el"):
            if not session.cartoon_script:
                bot.answer_callback_query(call.id, "Ssenariy topilmadi.", show_alert=True)
                return
            if action == "toggle_clone" and not clone_available:
                bot.answer_callback_query(
                    call.id,
                    "data/voices/clean_voice.wav fayli topilmadi.",
                    show_alert=True,
                )
                return
            if action == "toggle_el" and not elevenlabs_available:
                bot.answer_callback_query(call.id, "ElevenLabs sozlanmagan.", show_alert=True)
                return

            if action == "toggle_clone":
                session.cartoon_use_clone = not session.cartoon_use_clone
                if session.cartoon_use_clone:
                    session.cartoon_use_elevenlabs = False
                answer_text = (
                    "Klonlangan ovoz yoqildi"
                    if session.cartoon_use_clone
                    else "Standart qahramon ovozlari tanlandi"
                )
            else:
                session.cartoon_use_elevenlabs = not session.cartoon_use_elevenlabs
                if session.cartoon_use_elevenlabs:
                    session.cartoon_use_clone = False
                answer_text = (
                    "ElevenLabs ovozi yoqildi"
                    if session.cartoon_use_elevenlabs
                    else "Standart qahramon ovozlari tanlandi"
                )

            bot.answer_callback_query(call.id, answer_text)
            safe_edit_message(
                bot,
                chat_id,
                msg.message_id,
                _format_cartoon_preview(session.cartoon_script),
                reply_markup=_build_cartoon_format_keyboard(
                    elevenlabs_available=elevenlabs_available,
                    use_elevenlabs=session.cartoon_use_elevenlabs,
                    clone_available=clone_available,
                    use_clone=session.cartoon_use_clone,
                ),
            )
            return

        if action.startswith("fmt:"):
            fmt_key = action.split(":", 1)[1]
            if fmt_key not in VIDEO_FORMATS:
                bot.answer_callback_query(call.id, "Noto'g'ri format.", show_alert=True)
                return
            if not session.cartoon_text.strip() and session.cartoon_script is None:
                bot.answer_callback_query(call.id, "Avval ertak matnini yuboring.", show_alert=True)
                return
            session.cartoon_format = fmt_key
            bot.answer_callback_query(call.id, "3D multfilm tayyorlanmoqda!")
            safe_delete_message(bot, chat_id, msg.message_id)
            _generate_and_send_cartoon_video(
                bot=bot,
                chat_id=chat_id,
                proxy_url=proxy_url,
                gemini_api_key=gemini_api_key,
                hf_token=hf_token,
                elevenlabs_api_key=elevenlabs_api_key,
                elevenlabs_voice_id=elevenlabs_voice_id,
            )