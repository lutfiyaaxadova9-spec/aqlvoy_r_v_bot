from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import signal
import sys
import threading
from typing import Iterable
from urllib.parse import urlparse

import requests
from telebot import TeleBot, apihelper
from telebot.types import BotCommand, BotCommandScopeChat

from config import load_settings
from handlers import register_all_handlers

SESSION_TTL_SECONDS = 300
CONNECT_TIMEOUT_SECONDS = 30
READ_TIMEOUT_SECONDS = 180
LOG_FORMAT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
DEFAULT_LOG_FILE = Path("logs/bot.log")
LOG_MAX_BYTES = 5 * 1024 * 1024
LOG_BACKUP_COUNT = 3


class _HealthcheckHandler(BaseHTTPRequestHandler):
    """Minimal HTTP handler for PaaS healthchecks (Render, Koyeb, etc.)."""

    def do_GET(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(b"OK")

    def do_HEAD(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()

    def log_message(self, format: str, *args) -> None:
        return


def start_healthcheck_server(port: int) -> ThreadingHTTPServer:
    """Start a background HTTP server on 0.0.0.0:<port> for platform healthchecks."""
    server = ThreadingHTTPServer(("0.0.0.0", port), _HealthcheckHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    logging.info("Healthcheck HTTP serveri %s-portda ishga tushirildi.", port)
    return server


def mask_proxy_url(proxy_url: str) -> str:
    """Hide username/password credentials when logging a proxy URL."""
    parsed = urlparse(proxy_url)
    if not parsed.username and not parsed.password:
        return proxy_url
    host = parsed.hostname or ""
    port = f":{parsed.port}" if parsed.port else ""
    return f"{parsed.scheme}://***@{host}{port}{parsed.path}"


def configure_telegram_network(proxy_url: str | None = None) -> None:
    """Configure TeleBot HTTP session TTL, timeouts, and optional HTTP/SOCKS proxy."""
    apihelper.SESSION_TIME_TO_LIVE = SESSION_TTL_SECONDS
    apihelper.CONNECT_TIMEOUT = CONNECT_TIMEOUT_SECONDS
    apihelper.READ_TIMEOUT = READ_TIMEOUT_SECONDS
    if proxy_url:
        apihelper.proxy = {"http": proxy_url, "https": proxy_url}
    else:
        apihelper.proxy = None


def configure_bot_commands(bot: TeleBot, owner_ids: Iterable[int] = ()) -> None:
    """Register Telegram chat Menu commands shown next to the input box."""
    commands = [
        BotCommand("start", "Bosh menyu va pastki tugmalar"),
        BotCommand("ai", "AI asistent bilan suhbat"),
        BotCommand("ertak", "Ovozli ertak va QR-kod yaratish"),
        BotCommand("multfilm", "Ertakdan harakatli 3D multfilm yaratish"),
        BotCommand("ovoz", "Matnni klonlangan ovozda (.ogg) o'qitish"),
        BotCommand("story", "Hikoyadan video yaratish"),
        BotCommand("image", "Rasm ishlash qo'llanmasi"),
        BotCommand("help", "Barcha imkoniyatlar va yordam"),
        BotCommand("cancel", "Joriy jarayonni bekor qilish"),
    ]
    try:
        bot.set_my_commands(commands)
    except Exception as exc:
        logging.warning("Telegram Menu buyruqlarini sozlab bo'lmadi: %s", exc)

    owner_commands = commands + [
        BotCommand("admin", "Ruxsatlar va taklifnomalar paneli"),
        BotCommand("invite", "Tasdiqlashli taklif havolasi yaratish"),
        BotCommand("invite_instant", "Darhol ruxsatli taklif yaratish"),
    ]
    for owner_id in owner_ids:
        try:
            bot.set_my_commands(owner_commands, scope=BotCommandScopeChat(owner_id))
        except Exception as exc:
            logging.warning("Admin (%s) menyu buyruqlarini sozlab bo'lmadi: %s", owner_id, exc)


def create_bot(
    token: str,
    instagram_cookies_file: str | None = None,
    proxy_url: str | None = None,
    gemini_api_key: str | None = None,
    hf_token: str | None = None,
    elevenlabs_api_key: str | None = None,
    elevenlabs_voice_id: str | None = None,
    owner_ids: Iterable[int] = (),
    approved_user_ids: Iterable[int] = (),
    access_store_path: Path | str | None = None,
) -> TeleBot:
    """Create and configure a TeleBot instance with all handlers registered."""
    configure_telegram_network(proxy_url=proxy_url)
    bot = TeleBot(token, use_class_middlewares=True)
    register_all_handlers(
        bot,
        instagram_cookies_file=instagram_cookies_file,
        proxy_url=proxy_url,
        gemini_api_key=gemini_api_key,
        hf_token=hf_token,
        elevenlabs_api_key=elevenlabs_api_key,
        elevenlabs_voice_id=elevenlabs_voice_id,
        owner_ids=owner_ids,
        approved_user_ids=approved_user_ids,
        access_store_path=access_store_path,
    )
    return bot


def configure_logging(log_level: str, log_file: Path | str | None = DEFAULT_LOG_FILE) -> None:
    """Configure console logging and optional rotating file logging."""
    level = getattr(logging, log_level.upper(), logging.INFO)
    logging.basicConfig(level=level, format=LOG_FORMAT)
    root_logger = logging.getLogger()
    root_logger.setLevel(level)

    if not log_file:
        return

    log_path = Path(log_file)
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        resolved = str(log_path.resolve())
        already_attached = any(
            isinstance(handler, RotatingFileHandler)
            and getattr(handler, "baseFilename", None) == resolved
            for handler in root_logger.handlers
        )
        if not already_attached:
            file_handler = RotatingFileHandler(
                log_path,
                maxBytes=LOG_MAX_BYTES,
                backupCount=LOG_BACKUP_COUNT,
                encoding="utf-8",
            )
            file_handler.setFormatter(logging.Formatter(LOG_FORMAT))
            root_logger.addHandler(file_handler)
    except OSError as exc:
        logging.warning("Log faylini ochib bo'lmadi (%s): %s", log_path, exc)


def register_shutdown_signals(bot: TeleBot) -> None:
    """Stop polling gracefully when SIGTERM is received in the main thread."""
    if threading.current_thread() is not threading.main_thread():
        return
    if not hasattr(signal, "SIGTERM"):
        return

    def _handle_sigterm(signum, frame) -> None:
        logging.info("To'xtatish signali (%s) olindi, bot yopilmoqda...", signum)
        bot.stop_polling()

    signal.signal(signal.SIGTERM, _handle_sigterm)


def main() -> int:
    try:
        settings = load_settings()
    except ValueError as exc:
        print(f"Sozlama xatosi: {exc}", file=sys.stderr)
        return 1

    configure_logging(settings.log_level, log_file=DEFAULT_LOG_FILE)

    if settings.proxy_url:
        logging.info("Proksi yoqildi: %s", mask_proxy_url(settings.proxy_url))

    if not settings.owner_ids:
        logging.warning(
            "OWNER_IDS sozlanmagan! Yangi foydalanuvchilar tasdiqlanmaydi va admin buyruqlari ishlamaydi."
        )

    health_server: ThreadingHTTPServer | None = None
    if settings.healthcheck_port is not None:
        health_server = start_healthcheck_server(settings.healthcheck_port)

    bot = create_bot(
        settings.bot_token,
        instagram_cookies_file=settings.instagram_cookies_file,
        proxy_url=settings.proxy_url,
        gemini_api_key=settings.gemini_api_key,
        hf_token=settings.hf_token,
        elevenlabs_api_key=settings.elevenlabs_api_key,
        elevenlabs_voice_id=settings.elevenlabs_voice_id,
        owner_ids=settings.owner_ids,
        approved_user_ids=settings.approved_user_ids,
        access_store_path=settings.access_store_path,
    )
    register_shutdown_signals(bot)
    configure_bot_commands(bot, owner_ids=settings.owner_ids)
    logging.info("Aqlvoy bot ishga tushirildi...")
    try:
        bot.infinity_polling(skip_pending=True)
    except KeyboardInterrupt:
        logging.info("Aqlvoy bot to'xtatildi.")
        return 0
    except apihelper.ApiTelegramException as exc:
        if exc.error_code == 409:
            logging.error(
                "Telegram API 409 Conflict (%s): xuddi shu BOT_TOKEN bilan bot boshqa joyda allaqachon ishlab turibdi. "
                "Avval boshqa nusxani to'xtating.",
                exc.description,
            )
        elif exc.error_code == 401:
            logging.error(
                "Telegram API 401 Unauthorized: BOT_TOKEN noto'g'ri yoki bekor qilingan."
            )
        else:
            logging.error("Telegram API xatosi (%s): %s", exc.error_code, exc.description)
        return 1
    except requests.exceptions.RequestException as exc:
        hint = (
            "Proksi manzilini va ishlayotganini tekshiring."
            if settings.proxy_url
            else "VPN yoqing yoki .env fayliga PROXY_URL qo'shing (masalan: socks5://127.0.0.1:1080)."
        )
        logging.error(
            "Telegram API (api.telegram.org) bilan bog'lanib bo'lmadi: %s. %s",
            exc,
            hint,
        )
        return 1
    finally:
        if health_server is not None:
            health_server.shutdown()
            health_server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
