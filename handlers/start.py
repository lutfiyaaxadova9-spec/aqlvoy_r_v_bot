from telebot import TeleBot
from telebot.types import Message


def register_start_handlers(bot: TeleBot) -> None:
    """Register basic /start and /help command handlers."""

    @bot.message_handler(commands=["start"])
    def handle_start(message: Message) -> None:
        user_name = message.from_user.first_name if message.from_user else "do'st"
        bot.reply_to(
            message,
            f"Assalomu alaykum, {user_name}! Men Aqlvoy botman.\n\n"
            "Men quyidagi ikki vazifani bajaraman:\n"
            "1. Instagram video havolasini yuborsangiz (Reels, Post, IGTV) — videoni yuklab beraman.\n"
            "2. Oddiy video (yoki video fayl) yuborsangiz — Telegram dumaloq video (video note) formatiga aylantirib beraman.\n\n"
            "Batafsil ma'lumot uchun /help buyrug'ini bosing.",
        )

    @bot.message_handler(commands=["help"])
    def handle_help(message: Message) -> None:
        bot.reply_to(
            message,
            "Yordam:\n"
            "/start — Botni ishga tushirish\n"
            "/help — Buyruqlar ro'yxati\n\n"
            "Foydalanish:\n"
            "• Instagram havola yuboring — video yuklab olinadi va uni 1 tugma bilan dumaloq videoga ham aylantirishingiz mumkin.\n"
            "• Oddiy video yuboring — kvadrat (1:1) dumaloq video formatiga o'tkaziladi.\n\n"
            "Cheklovlar:\n"
            "• Oddiy video yuklash limiti: 20 MB gacha.\n"
            "• Dumaloq video maksimal davomiyligi: 60 soniya (uzunroq bo'lsa, birinchi 60 soniyasi olinadi).",
        )


def register_fallback_handlers(bot: TeleBot) -> None:
    """Boshqa handlerlarga mos kelmagan matnli xabarlar uchun yo'riqnoma."""

    @bot.message_handler(content_types=["text"])
    def handle_other_text(message: Message) -> None:
        bot.reply_to(
            message,
            "Iltimos, menga Instagram video havolasini (Reels/Post) yoki oddiy video yuboring.\n"
            "Yordam uchun /help ni bosing.",
        )
