from dataclasses import dataclass
import os
from urllib.parse import urlparse
from dotenv import load_dotenv


PLACEHOLDER_TOKENS = {"", "your_telegram_bot_token_here"}
SUPPORTED_PROXY_SCHEMES = {"http", "https", "socks4", "socks4a", "socks5", "socks5h"}


@dataclass(frozen=True)
class Settings:
    """Application settings loaded from environment variables."""

    bot_token: str
    log_level: str = "INFO"
    instagram_cookies_file: str | None = None
    proxy_url: str | None = None
    healthcheck_port: int | None = None
    gemini_api_key: str | None = None


def parse_optional_port(raw_port: str | None) -> int | None:
    """Parse optional PORT environment variable for cloud healthchecks."""
    if not raw_port:
        return None
    cleaned = raw_port.strip()
    if not cleaned:
        return None
    try:
        port = int(cleaned)
    except ValueError as exc:
        raise ValueError("PORT noto'g'ri formatda. 1 dan 65535 gacha son kiriting.") from exc
    if not (1 <= port <= 65535):
        raise ValueError("PORT 1 dan 65535 gacha bo'lishi kerak.")
    return port


def validate_proxy_url(proxy_url: str | None) -> str | None:
    """Validate optional PROXY_URL format and supported scheme."""
    if not proxy_url:
        return None

    cleaned = proxy_url.strip()
    if not cleaned:
        return None

    parsed = urlparse(cleaned)
    scheme = parsed.scheme.lower()
    if scheme not in SUPPORTED_PROXY_SCHEMES or not parsed.netloc:
        raise ValueError(
            "PROXY_URL noto'g'ri formatda. Qo'llab-quvvatlanadigan misollar: "
            "http://127.0.0.1:8080 yoki socks5://127.0.0.1:1080"
        )
    return cleaned


def load_settings(env_path: str | None = None) -> Settings:
    """Load and validate bot settings from the environment or .env file."""
    load_dotenv(dotenv_path=env_path, override=False)

    token = os.getenv("BOT_TOKEN", "").strip()
    if token in PLACEHOLDER_TOKENS:
        raise ValueError(
            "BOT_TOKEN topilmadi. .env fayliga @BotFather dan olingan tokenni kiriting."
        )

    log_level = os.getenv("LOG_LEVEL", "INFO").strip().upper() or "INFO"
    cookies_file = os.getenv("INSTAGRAM_COOKIES_FILE", "").strip() or None
    proxy_url = validate_proxy_url(os.getenv("PROXY_URL"))
    healthcheck_port = parse_optional_port(os.getenv("PORT"))
    gemini_api_key = os.getenv("GEMINI_API_KEY", "").strip() or None
    return Settings(
        bot_token=token,
        log_level=log_level,
        instagram_cookies_file=cookies_file,
        proxy_url=proxy_url,
        healthcheck_port=healthcheck_port,
        gemini_api_key=gemini_api_key,
    )
