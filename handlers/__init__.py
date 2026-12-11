from pathlib import Path
from typing import Iterable

from telebot import TeleBot

from handlers.access import register_access_handlers
from handlers.assistant import register_assistant_handlers
from handlers.fairytale import register_fairytale_handlers
from handlers.image_tools import register_image_handlers
from handlers.instagram import register_instagram_handlers
from handlers.start import (
    register_bottom_menu_handlers,
    register_fallback_handlers,
    register_start_handlers,
)
from handlers.story_video import register_story_handlers
from handlers.video_note import register_video_note_handlers


def register_all_handlers(
    bot: TeleBot,
    instagram_cookies_file: str | None = None,
    proxy_url: str | None = None,
    gemini_api_key: str | None = None,
    owner_ids: Iterable[int] = (),
    approved_user_ids: Iterable[int] = (),
    access_store_path: Path | str | None = None,
) -> None:
    """Register all bot handler modules in priority order."""
    register_access_handlers(
        bot,
        owner_ids=owner_ids,
        approved_user_ids=approved_user_ids,
        access_store_path=access_store_path,
    )
    register_start_handlers(bot)
    register_instagram_handlers(
        bot,
        cookies_file=instagram_cookies_file,
        proxy_url=proxy_url,
    )
    register_bottom_menu_handlers(bot, gemini_api_key=gemini_api_key)
    register_image_handlers(bot)
    register_fairytale_handlers(
        bot,
        proxy_url=proxy_url,
        gemini_api_key=gemini_api_key,
    )
    register_story_handlers(
        bot,
        proxy_url=proxy_url,
        gemini_api_key=gemini_api_key,
    )
    register_assistant_handlers(
        bot,
        proxy_url=proxy_url,
        gemini_api_key=gemini_api_key,
    )
    register_video_note_handlers(bot)
    register_fallback_handlers(
        bot,
        proxy_url=proxy_url,
        gemini_api_key=gemini_api_key,
    )
