from telebot import TeleBot

from handlers.instagram import register_instagram_handlers
from handlers.start import register_fallback_handlers, register_start_handlers
from handlers.video_note import register_video_note_handlers


def register_all_handlers(
    bot: TeleBot,
    instagram_cookies_file: str | None = None,
    proxy_url: str | None = None,
) -> None:
    """Register all bot handler modules in priority order."""
    register_start_handlers(bot)
    register_instagram_handlers(
        bot,
        cookies_file=instagram_cookies_file,
        proxy_url=proxy_url,
    )
    register_video_note_handlers(bot)
    register_fallback_handlers(bot)
