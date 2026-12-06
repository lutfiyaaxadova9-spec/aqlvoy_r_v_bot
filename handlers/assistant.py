import logging

from telebot import TeleBot
from telebot.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from handlers.session import clear_assistant_history, clear_story_state, get_session
from services.assistant import AssistantError, MAX_ASSISTANT_HISTORY, ask_gemini_assistant

logger = logging.getLogger(__name__)

TELEGRAM_MAX_MESSAGE_LENGTH = 4000


def _split_telegram_text(text: str, limit: int = TELEGRAM_MAX_MESSAGE_LENGTH) -> list[str]:
    """Uzun AI javobini Telegram xabar chegarasiga mos bo'laklarga ajratadi."""
    cleaned = (text or "").strip()
    if len(cleaned) <= limit:
        return [cleaned] if cleaned else []

    chunks: list[str] = []
    remaining = cleaned
    while len(remaining) > limit:
        split_at = remaining.rfind("\n", 0, limit)
        if split_at <= 0:
            split_at = remaining.rfind(" ", 0, limit)
        if split_at <= 0:
            split_at = limit
        chunks.append(remaining[:split_at].strip())
        remaining = remaining[split_at:].strip()
    if remaining:
        chunks.append(remaining)
    return chunks


def _assistant_inline_markup() -> InlineKeyboardMarkup:
    markup = InlineKeyboardMarkup(row_width=1)
    markup.add(
        InlineKeyboardButton("🧹 Suhbat tarixini tozalash", callback_data="ai:clear"),
    )
    return markup


def send_assistant_intro(
    bot: TeleBot,
    chat_id: int,
    gemini_api_key: str | None,
) -> None:
    """AI asistent rejimini yoqadi va foydalanuvchiga yo'riqnoma yuboradi."""
    from handlers.start import build_bottom_menu_keyboard

    clear_story_state(chat_id)
    session = get_session(chat_id)
    session.mode = "assistant"

    if not gemini_api_key:
        bot.send_message(
            chat_id,
            "⚠️ AI asistent uchun `GEMINI_API_KEY` sozlanmagan.",
            reply_markup=build_bottom_menu_keyboard(),
        )
        return

    bot.send_message(
        chat_id,
        "🤖 AI Asistent rejimi yoqildi!\n\n"
        "Menga istalgan savolingizni yozing — matn yozish, tarjima, g'oya, dasturlash yoki kundalik savollarda yordam beraman.\n\n"
        "Suhbatni tozalash uchun pastdagi tugmadan foydalaning yoki chiqish uchun /cancel ni bosing.",
        reply_markup=_assistant_inline_markup(),
    )


def reply_with_assistant(
    bot: TeleBot,
    message: Message,
    gemini_api_key: str | None,
    proxy_url: str | None = None,
) -> None:
    """Foydalanuvchi xabariga Gemini AI asistent orqali javob beradi."""
    from handlers.start import build_bottom_menu_keyboard

    chat_id = message.chat.id
    user_text = (message.text or "").strip()
    if not user_text:
        return

    if not gemini_api_key:
        bot.reply_to(
            message,
            "⚠️ AI asistent uchun `GEMINI_API_KEY` sozlanmagan.",
            reply_markup=build_bottom_menu_keyboard(),
        )
        return

    session = get_session(chat_id)
    try:
        bot.send_chat_action(chat_id, "typing")
    except Exception:
        logger.debug("Typing holatini yuborib bo'lmadi.")

    try:
        reply = ask_gemini_assistant(
            user_text,
            api_key=gemini_api_key,
            history=session.assistant_history,
            proxy_url=proxy_url,
        )
    except AssistantError as exc:
        bot.reply_to(message, f"⚠️ {exc}", reply_markup=build_bottom_menu_keyboard())
        return

    session.assistant_history.append({"role": "user", "text": user_text})
    session.assistant_history.append({"role": "model", "text": reply})
    session.assistant_history = session.assistant_history[-MAX_ASSISTANT_HISTORY:]

    chunks = _split_telegram_text(reply)
    for idx, chunk in enumerate(chunks):
        markup = build_bottom_menu_keyboard() if idx == len(chunks) - 1 else None
        if idx == 0:
            bot.reply_to(message, chunk, reply_markup=markup)
        else:
            bot.send_message(chat_id, chunk, reply_markup=markup)


def register_assistant_handlers(
    bot: TeleBot,
    proxy_url: str | None = None,
    gemini_api_key: str | None = None,
) -> None:
    """/ai buyrug'i va AI asistent suhbat handlerlarini ro'yxatdan o'tkazadi."""
    from handlers.start import BOTTOM_MENU_TEXTS, build_bottom_menu_keyboard

    @bot.message_handler(commands=["ai"])
    def handle_ai_command(message: Message) -> None:
        send_assistant_intro(bot, message.chat.id, gemini_api_key=gemini_api_key)

    @bot.callback_query_handler(func=lambda call: call.data == "ai:clear")
    def handle_ai_clear_callback(call: CallbackQuery) -> None:
        bot.answer_callback_query(call.id, "Suhbat tarixi tozalandi")
        if call.message:
            clear_assistant_history(call.message.chat.id)
            bot.send_message(
                call.message.chat.id,
                "🧹 AI asistent suhbat tarixi tozalandi. Yangi savolingizni yuborishingiz mumkin.",
                reply_markup=build_bottom_menu_keyboard(),
            )

    @bot.message_handler(
        content_types=["text"],
        func=lambda m: (
            bool(m.text)
            and not m.text.strip().startswith("/")
            and m.text.strip() not in BOTTOM_MENU_TEXTS
            and get_session(m.chat.id).mode == "assistant"
        ),
    )
    def handle_assistant_message(message: Message) -> None:
        reply_with_assistant(
            bot,
            message,
            gemini_api_key=gemini_api_key,
            proxy_url=proxy_url,
        )
