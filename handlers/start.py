import html

from telebot import TeleBot
from telebot.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
)

from handlers.assistant import reply_with_assistant, send_assistant_intro
from handlers.session import clear_assistant_history, clear_story_state, get_session
from services.fairytale_store import get_fairytale

MENU_AI = "🤖 AI Asistent"
MENU_FAIRYTALE = "🧚 Ovozli ertak"
MENU_CARTOON = "🎥 3D Multfilm"
MENU_VOICE_CLONE = "🎙 Ovoz klonlash"
MENU_STORY = "🎬 Hikoyadan video"
MENU_IMAGE = "🖼 Rasm ishlash"
MENU_VIDEO_NOTE = "🔵 Dumaloq video"
MENU_INSTAGRAM = "📥 Instagram video"
MENU_HELP = "ℹ️ Yordam"
MENU_CANCEL = "❌ Bekor qilish"

BOTTOM_MENU_TEXTS = {
    MENU_AI,
    MENU_FAIRYTALE,
    MENU_CARTOON,
    MENU_VOICE_CLONE,
    MENU_STORY,
    MENU_IMAGE,
    MENU_VIDEO_NOTE,
    MENU_INSTAGRAM,
    MENU_HELP,
    MENU_CANCEL,
}


def build_bottom_menu_keyboard() -> ReplyKeyboardMarkup:
    """Chat pastki qismida doimiy ko'rinadigan funksiyalar menyusini yaratadi."""
    markup = ReplyKeyboardMarkup(resize_keyboard=True, is_persistent=True)
    markup.row(KeyboardButton(MENU_AI), KeyboardButton(MENU_FAIRYTALE))
    markup.row(KeyboardButton(MENU_CARTOON), KeyboardButton(MENU_VOICE_CLONE))
    markup.row(KeyboardButton(MENU_STORY), KeyboardButton(MENU_IMAGE))
    markup.row(KeyboardButton(MENU_VIDEO_NOTE), KeyboardButton(MENU_INSTAGRAM))
    markup.row(KeyboardButton(MENU_HELP), KeyboardButton(MENU_CANCEL))
    return markup


def _send_image_guide(bot: TeleBot, chat_id: int) -> None:
    bot.send_message(
        chat_id,
        "🖼 Rasm ishlash uchun chatga oddiy rasm (yoki rasm fayli) yuboring.\n"
        "Bot sizga Qora-oq, Sepia, Vintage, Xiralashtirish, Tiniqlashtirish, Yorqin, "
        "Ko'zgu, 90° aylantirish, Ramka, 9:16 / 1:1 / 16:9 formatlash, "
        "Matn yozish va Rasmdan hikoya-video yaratish tugmalarini chiqaradi.",
        reply_markup=build_bottom_menu_keyboard(),
    )


def _send_help_text(bot: TeleBot, message: Message) -> None:
    bot.reply_to(
        message,
        "Yordam va buyruqlar:\n"
        "/start — Bosh menyu va pastki tugmalar\n"
        "/ai — AI asistent bilan erkin suhbat va yordam\n"
        "/ertak — Ertak qahramonlariga alohida ovoz berish va QR-kod yaratish\n"
        "/multfilm — Ertakdan harakatli 3D multfilm yaratish\n"
        "/ovoz — Matnni klonlangan ovozda (.ogg) o'qib berish\n"
        "/story — Hikoya asosida video yaratishni boshlash\n"
        "/image — Rasm ishlash bo'yicha yo'riqnoma\n"
        "/cancel — Joriy jarayonni bekor qilish\n"
        "/help — Buyruqlar ro'yxati\n\n"
        "Qanday ishlatiladi?\n"
        "• 🧚 Ovozli ertak — ertak matnini yuboring, Aqlvoy qahramonlarni aniqlab har biriga alohida ovoz beradi va QR-kod yaratadi!\n"
        "• 🖼 Rasm yuboring — tahrirlash menyusi ochiladi (filtrlar, formatlash, matn yozish, hikoyaga ulash).\n"
        "• 🎬 Hikoyadan video — hikoya matnini yuboring, xohlasangiz rasm qo'shing, format va ovozni tanlang — video tayyor!\n"
        "• 🔵 Dumaloq video — oddiy video yuborsangiz, kvadrat (1:1) dumaloq videoga o'tkaziladi.\n"
        "• 📥 Instagram video — Reels/Post havola yuboring, video yuklab beriladi.\n\n"
        "Cheklovlar:\n"
        "• Telegram orqali kiruvchi rasm/video limiti: 20 MB gacha.\n"
        "• Dumaloq video maksimal davomiyligi: 60 soniya.",
        reply_markup=build_bottom_menu_keyboard(),
    )


def _extract_start_payload(text: str | None) -> str | None:
    parts = (text or "").strip().split(maxsplit=1)
    if len(parts) < 2:
        return None
    return parts[1].strip() or None


def register_start_handlers(bot: TeleBot) -> None:
    """Register basic /start, /help, /image, and /cancel command handlers."""

    @bot.message_handler(commands=["start"])
    def handle_start(message: Message) -> None:
        clear_story_state(message.chat.id)
        payload = _extract_start_payload(getattr(message, "text", None))
        if payload and payload.startswith("ertak_"):
            tale_id = payload[len("ertak_") :]
            record = get_fairytale(tale_id)
            if record:
                title = record.get("title") or "Ovozli ertak"
                chars = ", ".join((record.get("character_voices") or {}).keys())
                audio_file_id = record.get("audio_file_id")
                if audio_file_id:
                    bot.send_audio(
                        message.chat.id,
                        audio_file_id,
                        title=title,
                        performer="Aqlvoy Ertakchi",
                        caption=f"🧚 {title}\n🎭 Qahramonlar: {chars}",
                        reply_markup=build_bottom_menu_keyboard(),
                    )
                else:
                    bot.reply_to(
                        message,
                        f"🧚 {title}\n\n{record.get('text', '')[:3500]}",
                        reply_markup=build_bottom_menu_keyboard(),
                    )
                return
            bot.reply_to(
                message,
                "⚠️ Bu QR-kod bo'yicha saqlangan ertak topilmadi.\n\n"
                "Yangi ovozli ertak yaratish uchun /ertak buyrug'idan foydalaning.",
                reply_markup=build_bottom_menu_keyboard(),
            )
            return

        raw_name = message.from_user.first_name if message.from_user else "do'st"
        user_name = html.escape(raw_name or "do'st")
        bot.reply_to(
            message,
            f"Assalomu alaykum, {user_name}! Men Aqlvoy botman.\n\n"
            "Imkoniyatlarim:\n"
            "1. 🧚 <b>Ovozli ertak va QR-kod</b>: /ertak — ertak matnini yuboring, qahramonlarni aniqlab, "
            "har biriga alohida ovoz beraman va QR-kod yarataman.\n"
            "2. 🖼 <b>Rasm ishlash</b>: Menga rasm yuboring — filtrlar, o'lchamlar (9:16, 1:1, 16:9), ramka va matn qo'shishingiz mumkin.\n"
            "3. 🎬 <b>Hikoyadan video</b>: /story — hikoyani sahnalarga bo'lib, ovozli va subtitrli MP4 video yarataman.\n"
            "4. 🔵 <b>Qo'shimcha</b>: Dumaloq video (<code>video_note</code>) va Instagram video yuklash.\n\n"
            "Pastdagi funksiyalar menyusidan kerakli bo'limni tanlang!",
            reply_markup=build_bottom_menu_keyboard(),
            parse_mode="HTML",
        )

    @bot.message_handler(commands=["help"])
    def handle_help(message: Message) -> None:
        _send_help_text(bot, message)

    @bot.message_handler(commands=["image"])
    def handle_image_command(message: Message) -> None:
        _send_image_guide(bot, message.chat.id)

    @bot.message_handler(commands=["cancel"])
    def handle_cancel(message: Message) -> None:
        clear_story_state(message.chat.id)
        clear_assistant_history(message.chat.id)
        bot.reply_to(
            message,
            "✅ Joriy amal bekor qilindi. Pastdagi menyudan kerakli funksiyani tanlashingiz mumkin.",
            reply_markup=build_bottom_menu_keyboard(),
        )

    @bot.callback_query_handler(func=lambda call: call.data == "help:image")
    def handle_image_help_callback(call: CallbackQuery) -> None:
        bot.answer_callback_query(call.id)
        if call.message:
            _send_image_guide(bot, call.message.chat.id)


def register_bottom_menu_handlers(
    bot: TeleBot,
    gemini_api_key: str | None = None,
) -> None:
    """Pastki doimiy funksiyalar menyusi tugmalarini qayta ishlaydi."""

    @bot.message_handler(
        content_types=["text"],
        func=lambda m: bool(m.text and m.text.strip() in BOTTOM_MENU_TEXTS),
    )
    def handle_bottom_menu_button(message: Message) -> None:
        choice = (message.text or "").strip()
        chat_id = message.chat.id

        if choice == MENU_AI:
            send_assistant_intro(bot, chat_id, gemini_api_key=gemini_api_key)
            return

        if choice == MENU_FAIRYTALE:
            clear_story_state(chat_id)
            session = get_session(chat_id)
            session.mode = "fairytale_text"
            bot.reply_to(
                message,
                "🧚 Ovozli ertak va QR-kod yaratish boshlandi!\n\n"
                "Menga ertak matnini yuboring. Aqlvoy qahramonlarni aniqlab, "
                "har biriga alohida ovoz beradi va QR-kod yaratadi.\n\n"
                "Bekor qilish: /cancel",
                reply_markup=build_bottom_menu_keyboard(),
            )
            return

        if choice == MENU_CARTOON:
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
                reply_markup=build_bottom_menu_keyboard(),
            )
            return

        if choice == MENU_VOICE_CLONE:
            clear_story_state(chat_id)
            session = get_session(chat_id)
            session.mode = "voice_clone_text"
            bot.reply_to(
                message,
                "🎙 Ovoz klonlash rejimi yoqildi!\n\n"
                "Menga o'zbek tilida matn yuboring — uni saqlangan qiz bola ovozida "
                "(clean_voice.wav) o'qib, ovozli xabar (.ogg) ko'rinishida qaytaraman.\n\n"
                "Chiqish: /cancel",
                reply_markup=build_bottom_menu_keyboard(),
            )
            return

        if choice == MENU_STORY:
            clear_story_state(chat_id)
            session = get_session(chat_id)
            session.mode = "story_text"
            bot.reply_to(
                message,
                "🎬 Hikoya asosida video yaratish boshlandi!\n\n"
                "Menga hikoyangiz matnini yuboring (1 yoki bir nechta paragraf).\n"
                "Har bir paragraf yoki gap alohida sahnaga aylanadi.\n\n"
                "Bekor qilish: /cancel",
                reply_markup=build_bottom_menu_keyboard(),
            )
            return

        if choice == MENU_IMAGE:
            clear_story_state(chat_id)
            _send_image_guide(bot, chat_id)
            return

        if choice == MENU_VIDEO_NOTE:
            clear_story_state(chat_id)
            bot.reply_to(
                message,
                "🔵 Dumaloq video yaratish uchun menga oddiy video (yoki video fayl, 20 MB gacha) yuboring.\n"
                "Bot uni 1:1 formatda, maksimal 60 soniyalik Telegram dumaloq videosiga aylantiradi.",
                reply_markup=build_bottom_menu_keyboard(),
            )
            return

        if choice == MENU_INSTAGRAM:
            clear_story_state(chat_id)
            bot.reply_to(
                message,
                "📥 Instagram'dan video yuklash uchun Reels, Post yoki IGTV havolasini yuboring.\n"
                "Masalan: https://www.instagram.com/reel/...",
                reply_markup=build_bottom_menu_keyboard(),
            )
            return

        if choice == MENU_HELP:
            _send_help_text(bot, message)
            return

        if choice == MENU_CANCEL:
            clear_story_state(chat_id)
            clear_assistant_history(chat_id)
            bot.reply_to(
                message,
                "✅ Joriy jarayon bekor qilindi. Yangi rasm yuborishingiz yoki menyudan tanlashingiz mumkin.",
                reply_markup=build_bottom_menu_keyboard(),
            )


def register_fallback_handlers(
    bot: TeleBot,
    proxy_url: str | None = None,
    gemini_api_key: str | None = None,
) -> None:
    """Boshqa handlerlarga mos kelmagan matnli xabarlar uchun AI asistent yoki yo'riqnoma."""

    @bot.message_handler(content_types=["text"])
    def handle_other_text(message: Message) -> None:
        text = (message.text or "").strip()
        if gemini_api_key and text and not text.startswith("/"):
            reply_with_assistant(
                bot,
                message,
                gemini_api_key=gemini_api_key,
                proxy_url=proxy_url,
            )
            return

        if len(text) >= 15 and not text.startswith("/"):
            session = get_session(message.chat.id)
            session.pending_quick_story_text = text
            markup = InlineKeyboardMarkup(row_width=1)
            markup.add(
                InlineKeyboardButton(
                    "🧚 Ovozli ertak + QR-kod yaratish",
                    callback_data="ertak:from_last_text",
                ),
                InlineKeyboardButton(
                    "🎬 Hikoya-video yaratish",
                    callback_data="story:from_last_text",
                ),
            )
            bot.reply_to(
                message,
                "📖 Yuborgan matningiz bilan nima yaratmoqchisiz?\n"
                "Yoki pastdagi menyudan boshqa bo'limni tanlang:",
                reply_markup=markup,
            )
            return

        bot.reply_to(
            message,
            "Menga tahrirlash uchun rasm yuboring yoki pastdagi menyudan kerakli funksiyani tanlang.\n"
            "Yordam uchun /help ni bosing.",
            reply_markup=build_bottom_menu_keyboard(),
        )
