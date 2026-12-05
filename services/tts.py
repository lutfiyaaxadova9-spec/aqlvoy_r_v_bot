import asyncio
import logging
from pathlib import Path
import subprocess

import edge_tts

from services.media import _parse_duration_seconds, get_ffmpeg_executable

logger = logging.getLogger(__name__)

VOICE_PRESETS: dict[str, tuple[str, str]] = {
    "uz_female": ("🇺🇿 O'zbekcha (Ayol — Madina)", "uz-UZ-MadinaNeural"),
    "uz_male": ("🇺🇿 O'zbekcha (Erkak — Sardor)", "uz-UZ-SardorNeural"),
    "ru_female": ("🇷🇺 Ruscha (Svetlana)", "ru-RU-SvetlanaNeural"),
    "en_female": ("🇬🇧 Inglizcha (Jenny)", "en-US-JennyNeural"),
    "none": ("🔇 Ovozsiz (faqat subtitr)", ""),
}


def get_audio_duration_seconds(audio_path: Path) -> float | None:
    """FFmpeg yordamida audio fayl davomiyligini (soniyada) aniqlaydi."""
    if not audio_path.exists() or audio_path.stat().st_size == 0:
        return None
    ffmpeg_exe = get_ffmpeg_executable()
    result = subprocess.run(
        [ffmpeg_exe, "-i", str(audio_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    return _parse_duration_seconds(result.stderr)


def _http_proxy_only(proxy_url: str | None) -> str | None:
    """edge-tts aiohttp uchun faqat HTTP/HTTPS proksini qaytaradi."""
    if not proxy_url:
        return None
    lower = proxy_url.strip().lower()
    if lower.startswith(("http://", "https://")):
        return proxy_url.strip()
    return None


async def _save_tts_audio(
    text: str,
    voice_name: str,
    output_path: Path,
    proxy_url: str | None = None,
    rate: str = "+0%",
    pitch: str = "+0Hz",
) -> None:
    kwargs: dict = {"rate": rate, "pitch": pitch}
    http_proxy = _http_proxy_only(proxy_url)
    if http_proxy:
        kwargs["proxy"] = http_proxy
    communicate = edge_tts.Communicate(text, voice_name, **kwargs)
    await communicate.save(str(output_path))


def synthesize_speech_direct(
    text: str,
    output_path: Path,
    voice_name: str,
    rate: str = "+0%",
    pitch: str = "+0Hz",
    proxy_url: str | None = None,
) -> float | None:
    """Berilgan edge-tts ovoz nomi, tezlik va ohang bilan MP3 nutq yaratadi."""
    cleaned = " ".join((text or "").split())
    if not cleaned or not voice_name:
        return None

    output_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        asyncio.run(
            _save_tts_audio(
                cleaned,
                voice_name,
                output_path,
                proxy_url=proxy_url,
                rate=rate,
                pitch=pitch,
            )
        )
    except Exception as exc:
        logger.warning("TTS ovoz yaratishda xato (%s): %s", voice_name, exc)
        if output_path.exists():
            output_path.unlink(missing_ok=True)
        return None

    if not output_path.exists() or output_path.stat().st_size == 0:
        return None

    duration = get_audio_duration_seconds(output_path)
    if duration is None or duration <= 0:
        word_count = max(1, len(cleaned.split()))
        return max(2.5, word_count * 0.45)
    return duration


def synthesize_speech(
    text: str,
    output_path: Path,
    voice_key: str = "uz_female",
    proxy_url: str | None = None,
) -> float | None:
    """Matnni nutqqa aylantirib MP3 saqlaydi va davomiyligini qaytaradi.

    Ovoz o'chirilgan bo'lsa yoki tarmoq xatosi bo'lsa None qaytaradi.
    """
    preset = VOICE_PRESETS.get(voice_key)
    if not preset or not preset[1]:
        return None
    return synthesize_speech_direct(
        text=text,
        output_path=output_path,
        voice_name=preset[1],
        proxy_url=proxy_url,
    )
