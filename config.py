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
    hf_token: str | None = None
    elevenlabs_api_key: str | None = None
    elevenlabs_voice_id: str | None = None
    owner_ids: tuple[int, ...] = ()
    approved_user_ids: tuple[int, ...] = ()
    access_store_path: str | None = None


def parse_user_id_list(raw_ids: str | None, env_name: str = "OWNER_IDS") -> tuple[int, ...]:
    """Parse a comma-separated list of positive Telegram numeric user IDs."""
    if not raw_ids:
        return ()
    cleaned = raw_ids.strip()
    if not cleaned:
        return ()

    parsed: list[int] = []
    seen: set[int] = set()
    for part in cleaned.split(","):
        token = part.strip()
        if not token:
            continue
        try:
            user_id = int(token)
        except ValueError as exc:
            raise ValueError(
                f"{env_name} noto'g'ri formatda: '{token}'. "
                "Vergul bilan ajratilgan raqamli Telegram ID kiriting."
            ) from exc
        if user_id <= 0:
            raise ValueError(f"{env_name} ichidagi Telegram ID musbat son bo'lishi kerak.")
        if user_id not in seen:
            seen.add(user_id)
            parsed.append(user_id)
    return tuple(parsed)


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
    hf_token = os.getenv("HF_TOKEN", "").strip() or None
    elevenlabs_api_key = os.getenv("ELEVENLABS_API_KEY", "").strip() or None
    elevenlabs_voice_id = os.getenv("ELEVENLABS_VOICE_ID", "").strip() or None
    raw_owner_ids = os.getenv("OWNER_IDS")
    if not (raw_owner_ids and raw_owner_ids.strip()):
        raw_owner_ids = os.getenv("OWNER_ID")
    owner_ids = parse_user_id_list(raw_owner_ids, env_name="OWNER_IDS")
    approved_user_ids = parse_user_id_list(
        os.getenv("APPROVED_USER_IDS"),
        env_name="APPROVED_USER_IDS",
    )
    access_store_path = os.getenv("ACCESS_STORE_PATH", "").strip() or None
    return Settings(
        bot_token=token,
        log_level=log_level,
        instagram_cookies_file=cookies_file,
        proxy_url=proxy_url,
        healthcheck_port=healthcheck_port,
        gemini_api_key=gemini_api_key,
        hf_token=hf_token,
        elevenlabs_api_key=elevenlabs_api_key,
        elevenlabs_voice_id=elevenlabs_voice_id,
        owner_ids=owner_ids,
        approved_user_ids=approved_user_ids,
        access_store_path=access_store_path,
    )
