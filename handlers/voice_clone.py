import logging
from pathlib import Path
import tempfile

import requests
from telebot import TeleBot
from telebot.types import Message

from handlers.helpers import safe_delete_message, safe_edit_message
from handlers.session import clear_story_state, get_session
from services.media import MediaError
from services.voice_clone import synthesize_cloned_voice_ogg

logger = logging.getLogger(__name__)


def register_voice_clone_handlers(
    bot: TeleBot,
    proxy_url: str | None = None,
    hf_token: str | None = None,
    elevenlabs_api_key: str | None = None,
    elevenlabs_voice_id: str | None = None,
) -> None:
    """🎙 Ovoz klonlash (/ovoz) handlerlarini ro'yxatdan o'tkazadi."""
    from handlers.start import BOTTOM_MENU_TEXTS, build_bottom_menu_keyboard

    @bot.message_handler(commands=["ovoz", "clone"])
    def handle_voice_clone_command(message: Message) -> None:
        chat_id = message.chat.id
        clear_story_state(chat_id)
        session = get_session(chat_id)
        session.mode = "voice_clone_text"
        bot.reply_to(
            message,
            "🎙 Ovoz klonlash rejimi yoqildi!\n\n"
            "Menga o'zbek tilida matn yuboring — uni saqlangan qiz bola ovozida "
            "(clean_voice.wav) o'qib, ovozli xabar (.ogg) ko'rinishida qaytaraman.\n\n"
            "Ketma-ket bir nechta matn yuborishingiz mumkin.\n"
            "Chiqish: /cancel",
            reply_markup=build_bottom_menu_keyboard(),
        )

    @bot.message_handler(
        content_types=["text"],
        func=lambda m: bool(
            m.text
            and not m.text.lstrip().startswith("/")
            and m.text.strip() not in BOTTOM_MENU_TEXTS
            and get_session(m.chat.id).mode == "voice_clone_text"
        ),
    )
    def handle_voice_clone_text_input(message: Message) -> None:
        text = (message.text or "").strip()
        chat_id = message.chat.id
        status_msg = bot.reply_to(message, "🎙 Matn klonlangan ovozda o'qilmoqda...")
        try:
            bot.send_chat_action(chat_id, "record_voice")
            with tempfile.TemporaryDirectory(prefix="aqlvoy_vclone_run_") as tmp_dir:
                out_ogg = Path(tmp_dir) / "voice_clone.ogg"
                result = synthesize_cloned_voice_ogg(
                    text=text,
                    output_ogg_path=out_ogg,
                    hf_token=hf_token,
                    proxy_url=proxy_url,
                    elevenlabs_api_key=elevenlabs_api_key,
                    elevenlabs_voice_id=elevenlabs_voice_id,
                )
                bot.send_chat_action(chat_id, "upload_voice")
                with result.file_path.open("rb") as voice_file:
                    bot.send_voice(
                        chat_id,
                        voice_file,
                        duration=result.duration,
                        reply_to_message_id=message.message_id,
                        timeout=120,
                    )
            safe_delete_message(bot, chat_id, status_msg.message_id)
        except MediaError as exc:
            safe_edit_message(bot, chat_id, status_msg.message_id, f"❌ {exc}")
        except requests.exceptions.RequestException:
            logger.exception("Klonlangan ovozli xabarni Telegram'ga yuklashda tarmoq xatosi")
            safe_edit_message(
                bot,
                chat_id,
                status_msg.message_id,
                "❌ Ovoz yaratildi, lekin Telegram'ga yuklashda tarmoq xatosi yuz berdi.",
            )
        except Exception:
            logger.exception("Ovoz klonlashda kutilmagan xato")
            safe_edit_message(
                bot,
                chat_id,
                status_msg.message_id,
                "❌ Ovoz klonlashda kutilmagan xatolik yuz berdi.",
            )
