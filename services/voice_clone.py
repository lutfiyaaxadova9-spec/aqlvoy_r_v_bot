from dataclasses import dataclass
import logging
from pathlib import Path
import shutil
import subprocess
import tempfile

from gradio_client import handle_file

from services.hf_media import _extract_file_path, _is_quota_error, _make_gradio_client
from services.media import MAX_TELEGRAM_UPLOAD_BYTES, MediaError, get_ffmpeg_executable
from services.tts import (
    get_audio_duration_seconds,
    synthesize_speech_direct,
    synthesize_speech_with_elevenlabs,
)

logger = logging.getLogger(__name__)

DEFAULT_CLONE_VOICE_PATH = Path("data/voices/clean_voice.wav")
SEED_VC_SPACE = "Plachta/Seed-VC"
MAX_CLONE_TEXT_CHARS = 2500
BASE_UZBEK_VOICE = "uz-UZ-MadinaNeural"


@dataclass(frozen=True)
class VoiceCloneResult:
    """Klonlangan ovozli xabar (.ogg) natijasi."""

    file_path: Path
    duration: int
    provider: str
    reference_path: Path | None = None


def is_local_clone_voice_available(reference_wav: Path = DEFAULT_CLONE_VOICE_PATH) -> bool:
    """data/voices/clean_voice.wav fayli mavjud va bo'sh emasligini tekshiradi."""
    ref = Path(reference_wav)
    return ref.exists() and ref.stat().st_size > 0


def _convert_to_telegram_ogg(
    ffmpeg_exe: str,
    input_audio: Path,
    output_ogg: Path,
) -> Path:
    """Audio faylni Telegram voice message (.ogg, Opus, 48kHz, mono) formatiga o'tkazadi."""
    if not input_audio.exists() or input_audio.stat().st_size == 0:
        raise MediaError("Konvertatsiya uchun kiruvchi audio fayl topilmadi.")

    output_ogg.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ffmpeg_exe,
        "-y",
        "-i",
        str(input_audio),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "48000",
        "-c:a",
        "libopus",
        "-b:a",
        "48k",
        "-vbr",
        "on",
        "-application",
        "voip",
        str(output_ogg),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if res.returncode != 0 or not output_ogg.exists() or output_ogg.stat().st_size == 0:
        logger.error("OGG voice konvertatsiyada FFmpeg xatosi: %s", res.stderr[-800:])
        raise MediaError("Ovozli xabarni .ogg formatiga o'tkazishda xatolik yuz berdi.")
    return output_ogg


def _extract_seed_vc_full_audio(result: object) -> Path | None:
    """Seed-VC qaytargan (stream_audio, full_audio) juftligidan to'liq audioni oladi."""
    if isinstance(result, (list, tuple)) and len(result) >= 2:
        full_candidate = _extract_file_path(result[1])
        if full_candidate is not None:
            return full_candidate
    return _extract_file_path(result)


def _clone_with_seed_vc(
    source_audio: Path,
    target_voice_wav: Path,
    output_audio: Path,
    hf_token: str | None = None,
    proxy_url: str | None = None,
) -> Path:
    """O'zbekcha nutqni Plachta/Seed-VC orqali clean_voice.wav ovoz tembriga o'tkazadi."""
    if not target_voice_wav.exists() or target_voice_wav.stat().st_size == 0:
        raise MediaError(
            f"Ovoz namunasi topilmadi: {target_voice_wav}. "
            "Avval clean_voice.wav faylini data/voices/ papkasiga joylang."
        )

    quota_hit = False
    last_error: Exception | None = None
    client = _make_gradio_client(
        SEED_VC_SPACE,
        hf_token=hf_token,
        proxy_url=proxy_url,
        download_dir=output_audio.parent / "seed_vc_dl",
    )

    attempts = (
        (
            "/predict_1",
            {
                "source_audio_path": handle_file(str(source_audio)),
                "target_audio_path": handle_file(str(target_voice_wav)),
                "diffusion_steps": 25,
                "length_adjust": 1.0,
                "inference_cfg_rate": 0.7,
                "f0_condition": False,
                "auto_f0_adjust": True,
                "pitch_shift": 0,
            },
        ),
        (
            "/predict",
            {
                "source_audio_path": handle_file(str(source_audio)),
                "target_audio_path": handle_file(str(target_voice_wav)),
                "diffusion_steps": 30,
                "length_adjust": 1.0,
                "intelligebility_cfg_rate": 0.0,
                "similarity_cfg_rate": 0.7,
                "top_p": 0.9,
                "temperature": 1.0,
                "repetition_penalty": 1.0,
                "convert_style": False,
                "anonymization_only": False,
            },
        ),
    )

    for api_name, kwargs in attempts:
        try:
            result = client.predict(api_name=api_name, **kwargs)
            audio_path = _extract_seed_vc_full_audio(result)
            if audio_path is not None:
                output_audio.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(audio_path, output_audio)
                return output_audio
        except Exception as exc:
            last_error = exc
            if _is_quota_error(exc):
                quota_hit = True
            logger.warning("Seed-VC ovoz klonlashda xato (%s): %s", api_name, exc)

    if quota_hit:
        hint = (
            " .env fayliga bepul HF_TOKEN qo'shing."
            if not hf_token
            else " ZeroGPU kunlik bepul limiti tugagan bo'lishi mumkin."
        )
        raise MediaError(f"Bepul ovoz klonlash GPU limiti tugadi yoki navbat band.{hint}")

    raise MediaError(f"Ovoz klonlash xizmati javob bermadi: {last_error or 'noma’lum xato'}")


def synthesize_cloned_voice_wav(
    text: str,
    output_wav_path: Path,
    reference_wav: Path = DEFAULT_CLONE_VOICE_PATH,
    hf_token: str | None = None,
    proxy_url: str | None = None,
) -> float | None:
    """Matnni clean_voice.wav ovozida o'qib, WAV audio yaratadi (multfilm va sahnalar uchun)."""
    cleaned = " ".join((text or "").split())
    if len(cleaned) < 2:
        return None

    ref_path = Path(reference_wav)
    if not ref_path.exists() or ref_path.stat().st_size == 0:
        raise MediaError(
            f"Ovoz namunasi topilmadi ({ref_path}). Avval clean_voice.wav faylini joylang."
        )

    with tempfile.TemporaryDirectory(prefix="aqlvoy_vclone_wav_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        base_mp3 = tmp_path / "uzbek_base.mp3"
        base_dur = synthesize_speech_direct(
            text=cleaned,
            output_path=base_mp3,
            voice_name=BASE_UZBEK_VOICE,
            rate="-3%",
            pitch="+8Hz",
            proxy_url=proxy_url,
        )
        if base_dur is None or not base_mp3.exists() or base_mp3.stat().st_size == 0:
            raise MediaError("O'zbekcha nutqni sintez qilib bo'lmadi. Internet aloqasini tekshiring.")

        _clone_with_seed_vc(
            source_audio=base_mp3,
            target_voice_wav=ref_path,
            output_audio=output_wav_path,
            hf_token=hf_token,
            proxy_url=proxy_url,
        )

    return get_audio_duration_seconds(output_wav_path)


def synthesize_cloned_voice_ogg(
    text: str,
    output_ogg_path: Path,
    reference_wav: Path = DEFAULT_CLONE_VOICE_PATH,
    hf_token: str | None = None,
    proxy_url: str | None = None,
    elevenlabs_api_key: str | None = None,
    elevenlabs_voice_id: str | None = None,
) -> VoiceCloneResult:
    """Matnni clean_voice.wav ovozida o'qib, Telegram .ogg (voice message) yaratadi."""
    cleaned = " ".join((text or "").split())
    if len(cleaned) < 2:
        raise MediaError("O'qish uchun kamida bir nechta harf yoki so'zdan iborat matn yuboring.")
    if len(cleaned) > MAX_CLONE_TEXT_CHARS:
        raise MediaError(
            f"Matn juda uzun (maksimal {MAX_CLONE_TEXT_CHARS} belgi). Qisqaroq bo'lib yuboring."
        )

    ffmpeg_exe = get_ffmpeg_executable()

    with tempfile.TemporaryDirectory(prefix="aqlvoy_vclone_") as tmp_dir:
        tmp_path = Path(tmp_dir)

        if elevenlabs_api_key and elevenlabs_voice_id:
            el_mp3 = tmp_path / "elevenlabs_out.mp3"
            dur = synthesize_speech_with_elevenlabs(
                text=cleaned,
                output_path=el_mp3,
                api_key=elevenlabs_api_key,
                voice_id=elevenlabs_voice_id,
                proxy_url=proxy_url,
                model_id="eleven_v3",
                language_code="uz",
            )
            if dur is not None and el_mp3.exists() and el_mp3.stat().st_size > 0:
                _convert_to_telegram_ogg(ffmpeg_exe, el_mp3, output_ogg_path)
                final_dur = get_audio_duration_seconds(output_ogg_path) or dur
                return VoiceCloneResult(
                    file_path=output_ogg_path,
                    duration=max(1, int(round(final_dur))),
                    provider="elevenlabs",
                    reference_path=Path(reference_wav) if Path(reference_wav).exists() else None,
                )

        ref_path = Path(reference_wav)
        if not ref_path.exists() or ref_path.stat().st_size == 0:
            raise MediaError(
                f"Ovoz namunasi topilmadi ({ref_path}). Avval clean_voice.wav faylini joylang."
            )

        base_mp3 = tmp_path / "uzbek_base.mp3"
        base_dur = synthesize_speech_direct(
            text=cleaned,
            output_path=base_mp3,
            voice_name=BASE_UZBEK_VOICE,
            rate="-3%",
            pitch="+8Hz",
            proxy_url=proxy_url,
        )
        if base_dur is None or not base_mp3.exists() or base_mp3.stat().st_size == 0:
            raise MediaError("O'zbekcha nutqni sintez qilib bo'lmadi. Internet aloqasini tekshiring.")

        cloned_wav = tmp_path / "cloned_out.wav"
        _clone_with_seed_vc(
            source_audio=base_mp3,
            target_voice_wav=ref_path,
            output_audio=cloned_wav,
            hf_token=hf_token,
            proxy_url=proxy_url,
        )
        _convert_to_telegram_ogg(ffmpeg_exe, cloned_wav, output_ogg_path)

    if not output_ogg_path.exists() or output_ogg_path.stat().st_size == 0:
        raise MediaError("Ovozli xabar (.ogg) yaratilmadi.")
    if output_ogg_path.stat().st_size > MAX_TELEGRAM_UPLOAD_BYTES:
        raise MediaError("Yaratilgan ovozli xabar 50 MB limitidan oshib ketdi.")

    final_dur = get_audio_duration_seconds(output_ogg_path) or 1.0
    return VoiceCloneResult(
        file_path=output_ogg_path,
        duration=max(1, int(round(final_dur))),
        provider="seed_vc",
        reference_path=ref_path,
    )