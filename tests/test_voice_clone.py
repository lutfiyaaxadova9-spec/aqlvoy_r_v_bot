from pathlib import Path
import subprocess
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from bot import create_bot
from handlers.session import get_session, reset_all_sessions
from handlers.start import MENU_CANCEL, MENU_CARTOON, MENU_STORY, MENU_VOICE_CLONE
from services.media import MediaError, get_ffmpeg_executable
from services.voice_clone import (
    _convert_to_telegram_ogg,
    synthesize_cloned_voice_ogg,
)


@pytest.fixture(autouse=True)
def _clean_sessions():
    reset_all_sessions()
    yield
    reset_all_sessions()


def _make_sample_audio(ffmpeg_exe: str, path: Path, fmt_args: list[str], duration: float = 0.8) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            ffmpeg_exe,
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:duration={duration}",
            *fmt_args,
            str(path),
        ],
        capture_output=True,
        check=True,
    )
    return path


def test_convert_to_telegram_ogg_real_ffmpeg(tmp_path):
    ffmpeg_exe = get_ffmpeg_executable()
    src_wav = _make_sample_audio(
        ffmpeg_exe,
        tmp_path / "in.wav",
        ["-ar", "24000", "-ac", "1", "-c:a", "pcm_s16le"],
    )
    out_ogg = tmp_path / "voice.ogg"

    result = _convert_to_telegram_ogg(ffmpeg_exe, src_wav, out_ogg)
    assert result.exists() and result.stat().st_size > 0
    assert result.read_bytes()[:4] == b"OggS"


def test_synthesize_cloned_voice_ogg_seed_vc_real_ffmpeg(monkeypatch, tmp_path):
    ffmpeg_exe = get_ffmpeg_executable()
    ref_wav = _make_sample_audio(
        ffmpeg_exe,
        tmp_path / "clean_voice.wav",
        ["-ar", "24000", "-ac", "1", "-c:a", "pcm_s16le"],
    )
    fake_cloned_wav = _make_sample_audio(
        ffmpeg_exe,
        tmp_path / "seed_vc_out.wav",
        ["-ar", "24000", "-ac", "1", "-c:a", "pcm_s16le"],
        duration=1.1,
    )

    def fake_tts(text, output_path, voice_name, rate="+0%", pitch="+0Hz", proxy_url=None):
        _make_sample_audio(ffmpeg_exe, output_path, ["-c:a", "libmp3lame"], duration=1.0)
        return 1.0

    class FakeSeedVCClient:
        def predict(self, api_name, **kwargs):
            return (str(fake_cloned_wav), str(fake_cloned_wav))

    monkeypatch.setattr("services.voice_clone.synthesize_speech_direct", fake_tts)
    monkeypatch.setattr("services.voice_clone._make_gradio_client", lambda *a, **kw: FakeSeedVCClient())
    monkeypatch.setattr("services.voice_clone.handle_file", lambda p: p)

    out_ogg = tmp_path / "reply.ogg"
    result = synthesize_cloned_voice_ogg(
        text="Assalomu alaykum, bolajonlar!",
        output_ogg_path=out_ogg,
        reference_wav=ref_wav,
        hf_token="hf_test",
    )

    assert result.provider == "seed_vc"
    assert result.file_path.exists() and result.file_path.stat().st_size > 0
    assert result.file_path.read_bytes()[:4] == b"OggS"
    assert result.duration >= 1


def test_synthesize_cloned_voice_ogg_elevenlabs_v3_uzbek(monkeypatch, tmp_path):
    ffmpeg_exe = get_ffmpeg_executable()
    captured = {}

    def fake_el(text, output_path, api_key, voice_id, proxy_url=None, model_id="eleven_v3", language_code="uz"):
        captured["model_id"] = model_id
        captured["language_code"] = language_code
        _make_sample_audio(ffmpeg_exe, output_path, ["-c:a", "libmp3lame"], duration=1.2)
        return 1.2

    monkeypatch.setattr("services.voice_clone.synthesize_speech_with_elevenlabs", fake_el)

    out_ogg = tmp_path / "el_reply.ogg"
    result = synthesize_cloned_voice_ogg(
        text="Bir bor ekan, bir yo'q ekan.",
        output_ogg_path=out_ogg,
        elevenlabs_api_key="el_key",
        elevenlabs_voice_id="el_voice",
    )

    assert captured == {"model_id": "eleven_v3", "language_code": "uz"}
    assert result.provider == "elevenlabs"
    assert result.file_path.read_bytes()[:4] == b"OggS"


def test_synthesize_cloned_voice_ogg_quota_and_validation(monkeypatch, tmp_path):
    with pytest.raises(MediaError, match="kamida"):
        synthesize_cloned_voice_ogg(" ", tmp_path / "empty.ogg")

    with pytest.raises(MediaError, match="Ovoz namunasi topilmadi"):
        synthesize_cloned_voice_ogg(
            "Salom",
            tmp_path / "missing_ref.ogg",
            reference_wav=tmp_path / "does_not_exist.wav",
        )

    ffmpeg_exe = get_ffmpeg_executable()
    ref_wav = _make_sample_audio(
        ffmpeg_exe,
        tmp_path / "ref.wav",
        ["-ar", "24000", "-ac", "1", "-c:a", "pcm_s16le"],
    )

    def fake_tts(text, output_path, voice_name, rate="+0%", pitch="+0Hz", proxy_url=None):
        _make_sample_audio(ffmpeg_exe, output_path, ["-c:a", "libmp3lame"], duration=0.8)
        return 0.8

    class QuotaClient:
        def predict(self, api_name, **kwargs):
            raise RuntimeError("Exceeded ZeroGPU quota")

    monkeypatch.setattr("services.voice_clone.synthesize_speech_direct", fake_tts)
    monkeypatch.setattr("services.voice_clone._make_gradio_client", lambda *a, **kw: QuotaClient())
    monkeypatch.setattr("services.voice_clone.handle_file", lambda p: p)

    with pytest.raises(MediaError, match="GPU limiti"):
        synthesize_cloned_voice_ogg("Salom dunyo", tmp_path / "quota.ogg", reference_wav=ref_wav)


def test_voice_clone_handler_sends_ogg_voice_and_preserves_other_modes(monkeypatch, tmp_path):
    bot = create_bot("123456:TEST_TOKEN")
    bot.reply_to = MagicMock(return_value=SimpleNamespace(message_id=99))
    bot.send_message = MagicMock()
    bot.send_chat_action = MagicMock()
    bot.send_voice = MagicMock()
    bot.delete_message = MagicMock()

    ffmpeg_exe = get_ffmpeg_executable()

    def fake_synth(text, output_ogg_path, **kwargs):
        _make_sample_audio(ffmpeg_exe, output_ogg_path, ["-c:a", "libopus"], duration=1.0)
        return SimpleNamespace(file_path=output_ogg_path, duration=1, provider="seed_vc")

    monkeypatch.setattr("handlers.voice_clone.synthesize_cloned_voice_ogg", fake_synth)

    commands = set()
    for handler in bot.message_handlers:
        commands.update(handler.get("filters", {}).get("commands") or [])
    assert {"ovoz", "clone", "multfilm", "story", "ertak"}.issubset(commands)

    menu_handler = next(
        h["function"]
        for h in bot.message_handlers
        if h.get("filters", {}).get("func") is not None
        and "text" in (h.get("filters", {}).get("content_types") or [])
        and h["filters"]["func"](SimpleNamespace(chat=SimpleNamespace(id=555), text=MENU_VOICE_CLONE))
    )

    menu_handler(SimpleNamespace(chat=SimpleNamespace(id=555), message_id=1, text=MENU_VOICE_CLONE))
    assert get_session(555).mode == "voice_clone_text"

    text_handler = next(
        h["function"]
        for h in bot.message_handlers
        if h.get("filters", {}).get("func") is not None
        and "text" in (h.get("filters", {}).get("content_types") or [])
        and h["filters"]["func"](SimpleNamespace(chat=SimpleNamespace(id=555), text="Salom, men Aqlvoyman"))
    )
    text_handler(SimpleNamespace(chat=SimpleNamespace(id=555), message_id=2, text="Salom, men Aqlvoyman"))

    bot.send_voice.assert_called_once()
    sent_voice_file = bot.send_voice.call_args.args[1]
    assert sent_voice_file.name.endswith(".ogg")
    assert get_session(555).mode == "voice_clone_text"

    # Boshqa rejimlar o'z holicha ishlaydi
    menu_handler(SimpleNamespace(chat=SimpleNamespace(id=555), message_id=3, text=MENU_STORY))
    assert get_session(555).mode == "story_text"
    menu_handler(SimpleNamespace(chat=SimpleNamespace(id=555), message_id=4, text=MENU_CARTOON))
    assert get_session(555).mode == "cartoon_text"
    menu_handler(SimpleNamespace(chat=SimpleNamespace(id=555), message_id=5, text=MENU_CANCEL))
    assert get_session(555).mode is None
