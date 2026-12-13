import asyncio
import logging
from pathlib import Path
import subprocess

import edge_tts
import requests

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


def synthesize_speech_with_elevenlabs(
    text: str,
    output_path: Path,
    api_key: str,
    voice_id: str,
    proxy_url: str | None = None,
    model_id: str = "eleven_v3",
    language_code: str | None = "uz",
) -> float | None:
    """Ixtiyoriy: ElevenLabs API orqali shaxsiy ovozda (masalan, oilaviy ovoz) MP3 yaratadi."""
    cleaned = " ".join((text or "").split())
    if not cleaned or not api_key or not voice_id:
        return None

    url = f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id.strip()}"
    headers = {
        "xi-api-key": api_key.strip(),
        "Content-Type": "application/json",
        "Accept": "audio/mpeg",
    }
    payload: dict = {
        "text": cleaned,
        "model_id": model_id,
        "voice_settings": {
            "stability": 0.5,
            "similarity_boost": 0.78,
        },
    }
    if language_code:
        payload["language_code"] = language_code
    proxies = {"http": proxy_url, "https": proxy_url} if proxy_url else None

    try:
        resp = requests.post(url, json=payload, headers=headers, timeout=45, proxies=proxies)
        if resp.status_code != 200 or not resp.content:
            logger.warning("ElevenLabs TTS xatosi (%s): %s", resp.status_code, resp.text[:250])
            return None
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(resp.content)
    except Exception as exc:
        logger.warning("ElevenLabs TTS so'rovida xato: %s", exc)
        return None

    duration = get_audio_duration_seconds(output_path)
    if duration is None or duration <= 0:
        word_count = max(1, len(cleaned.split()))
        return max(2.5, word_count * 0.45)
    return duration


def synthesize_voice_line(
    text: str,
    output_path: Path,
    voice_name: str,
    rate: str = "+0%",
    pitch: str = "+0Hz",
    proxy_url: str | None = None,
    elevenlabs_api_key: str | None = None,
    elevenlabs_voice_id: str | None = None,
    prefer_elevenlabs: bool = False,
) -> tuple[float | None, bool]:
    """Yagona ovoz provayderi: kerak bo'lganda ElevenLabs, aks holda bepul edge-tts ishlatadi."""
    if prefer_elevenlabs and elevenlabs_api_key and elevenlabs_voice_id:
        dur = synthesize_speech_with_elevenlabs(
            text=text,
            output_path=output_path,
            api_key=elevenlabs_api_key,
            voice_id=elevenlabs_voice_id,
            proxy_url=proxy_url,
        )
        if dur is not None:
            return dur, True

    dur = synthesize_speech_direct(
        text=text,
        output_path=output_path,
        voice_name=voice_name,
        rate=rate,
        pitch=pitch,
        proxy_url=proxy_url,
    )
    return dur, False
