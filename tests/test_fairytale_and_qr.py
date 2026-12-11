from pathlib import Path
import subprocess
from types import SimpleNamespace
from unittest.mock import MagicMock

from PIL import Image
import pytest

from bot import create_bot
from handlers.session import get_session, reset_all_sessions
from handlers.start import MENU_FAIRYTALE
from services.fairytale import (
    AudioFairytaleResult,
    CHARACTER_VOICE_PROFILES,
    NARRATOR_SPEAKER,
    analyze_fairytale,
    assign_character_voices,
    create_audio_fairytale,
    cycle_character_voice,
)
from services.fairytale_store import get_fairytale, save_fairytale
from services.media import MediaError, get_ffmpeg_executable
from services.qr_code import build_fairytale_qr_payload, generate_fairytale_qr_image


@pytest.fixture(autouse=True)
def _clean_sessions():
    reset_all_sessions()
    yield
    reset_all_sessions()


def test_analyze_fairytale_detects_characters_and_assigns_distinct_voices():
    tale = (
        "Zumrad va Bo'ri\n"
        "Bir bor ekan, bir yo'q ekan, o'rmonda kichik bir qizcha yashar ekan.\n"
        "— Qayerga ketyapsan, qizim? — so'radi Kampir.\n"
        "Zumrad: — Buvijonimga non olib ketyapman.\n"
        "Bo'ri dedi: «Men ham sen bilan boraman!»\n"
    )
    analysis = analyze_fairytale(tale)

    assert analysis.title == "Zumrad va Bo'ri"
    assert NARRATOR_SPEAKER in analysis.character_voices
    assert "Kampir" in analysis.character_voices
    assert "Zumrad" in analysis.character_voices
    assert "Bo'ri" in analysis.character_voices

    # Har bir qahramon alohida ovoz profiliga ega bo'lishi kerak
    non_narrator_profiles = [
        v for k, v in analysis.character_voices.items() if k != NARRATOR_SPEAKER
    ]
    assert len(non_narrator_profiles) == len(set(non_narrator_profiles))
    assert analysis.character_voices["Kampir"] == "female_elder"
    assert analysis.character_voices["Bo'ri"] == "male_deep"


def test_analyze_fairytale_short_text_raises():
    with pytest.raises(MediaError, match="juda qisqa"):
        analyze_fairytale("Hi")


def test_assign_character_voices_and_cycle():
    voices = assign_character_voices(["Hikoyachi", "Tulki", "Chol", "Malika"])
    assert voices["Hikoyachi"] == "narrator"
    assert voices["Tulki"] == "playful"
    assert voices["Chol"] == "wise_elder"
    assert voices["Malika"] == "female_young"

    next_prof = cycle_character_voice("narrator")
    assert next_prof in CHARACTER_VOICE_PROFILES
    assert next_prof != "narrator"


def test_analyze_fairytale_with_gemini_mock(monkeypatch):
    def fake_post(url, json, timeout, proxies):
        return SimpleNamespace(
            status_code=200,
            json=lambda: {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": (
                                        '{"title": "Oltin baliq", '
                                        '"characters": {"Hikoyachi": "narrator", "Chol": "wise_elder"}, '
                                        '"segments": [{"speaker": "Hikoyachi", "text": "Dengiz bo\'yida chol yashardi."}, '
                                        '{"speaker": "Chol", "text": "Ey oltin baliq!"}]}'
                                    )
                                }
                            ]
                        }
                    }
                ]
            },
        )

    monkeypatch.setattr("services.fairytale.requests.post", fake_post)
    analysis = analyze_fairytale("Chol va oltin baliq haqida ertak", gemini_api_key="fake-key")
    assert analysis.used_ai is True
    assert analysis.title == "Oltin baliq"
    assert analysis.character_voices["Chol"] == "wise_elder"
    assert len(analysis.segments) == 2


def test_create_audio_fairytale_real_ffmpeg(monkeypatch, tmp_path):
    """Haqiqiy FFmpeg bilan qahramon ovoz bo'laklarini bitta MP3 ga birlashtirish."""
    ffmpeg_exe = get_ffmpeg_executable()

    def fake_tts_direct(text, output_path, voice_name, rate="+0%", pitch="+0Hz", proxy_url=None):
        gen = subprocess.run(
            [
                ffmpeg_exe,
                "-y",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:duration=0.4",
                "-c:a",
                "libmp3lame",
                str(output_path),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert gen.returncode == 0, gen.stderr
        return 0.4

    monkeypatch.setattr("services.fairytale.synthesize_speech_direct", fake_tts_direct)

    analysis = analyze_fairytale("Zumrad: Salom!\nKampir: Xush kelibsan!")
    out_mp3 = tmp_path / "ertak.mp3"
    result = create_audio_fairytale(analysis, out_mp3)

    assert result.file_path == out_mp3
    assert out_mp3.exists() and out_mp3.stat().st_size > 0
    assert result.segment_count == 2
    assert result.duration >= 1


def test_fairytale_store_and_qr_code(tmp_path):
    store_file = tmp_path / "fairytales.json"
    tale_id = save_fairytale(
        title="Tulki va Turna",
        text="Tulki turnani mehmonga chaqirdi.",
        character_voices={"Hikoyachi": "narrator", "Tulki": "playful"},
        audio_file_id="AUDIO_FILE_123",
        duration=45,
        store_path=store_file,
    )
    loaded = get_fairytale(tale_id, store_path=store_file)
    assert loaded is not None
    assert loaded["title"] == "Tulki va Turna"
    assert loaded["audio_file_id"] == "AUDIO_FILE_123"

    payload = build_fairytale_qr_payload(
        title="Tulki va Turna",
        tale_id=tale_id,
        bot_username="aqlvoy_test_bot",
    )
    assert payload == f"https://t.me/aqlvoy_test_bot?start=ertak_{tale_id}"

    qr_png = tmp_path / "qr.png"
    generate_fairytale_qr_image(payload, qr_png, title="Tulki va Turna")
    assert qr_png.exists() and qr_png.stat().st_size > 0
    with Image.open(qr_png) as img:
        assert img.width == 620 and img.height > 600


def test_fairytale_handlers_and_qr_deeplink_flow(monkeypatch, tmp_path):
    store_file = tmp_path / "store.json"
    monkeypatch.setattr("handlers.fairytale.save_fairytale", lambda **kw: save_fairytale(**kw, store_path=store_file))
    monkeypatch.setattr("handlers.start.get_fairytale", lambda tid: get_fairytale(tid, store_path=store_file))

    bot = create_bot("123456:TEST_TOKEN")
    bot.reply_to = MagicMock()
    bot.send_message = MagicMock(return_value=SimpleNamespace(message_id=31))
    bot.edit_message_text = MagicMock()
    bot.delete_message = MagicMock()
    bot.answer_callback_query = MagicMock()
    bot.send_chat_action = MagicMock()
    bot.get_me = MagicMock(return_value=SimpleNamespace(username="aqlvoy_demo_bot"))
    bot.send_audio = MagicMock(
        return_value=SimpleNamespace(audio=SimpleNamespace(file_id="SAVED_AUDIO_99"))
    )
    bot.send_photo = MagicMock()

    def fake_create_audio(analysis, output_path, proxy_url=None, progress_callback=None):
        output_path.write_bytes(b"fake-mp3-bytes")
        return AudioFairytaleResult(
            file_path=output_path,
            title=analysis.title,
            duration=18,
            segment_count=len(analysis.segments),
            character_voices=dict(analysis.character_voices),
            used_ai=False,
        )

    monkeypatch.setattr("handlers.fairytale.create_audio_fairytale", fake_create_audio)

    # 1. Pastki menyudan "🧚 Ovozli ertak" tugmasi bosiladi
    menu_handler = next(
        h["function"]
        for h in bot.message_handlers
        if h.get("filters", {}).get("func") is not None
        and "text" in (h.get("filters", {}).get("content_types") or [])
        and h["filters"]["func"](SimpleNamespace(chat=SimpleNamespace(id=303), text=MENU_FAIRYTALE))
    )
    menu_handler(SimpleNamespace(chat=SimpleNamespace(id=303), message_id=1, text=MENU_FAIRYTALE))
    assert get_session(303).mode == "fairytale_text"

    # 2. Foydalanuvchi ertak matnini yuboradi
    tale_input_handler = next(
        h["function"]
        for h in bot.message_handlers
        if h.get("filters", {}).get("func") is not None
        and "text" in (h.get("filters", {}).get("content_types") or [])
        and h["filters"]["func"](SimpleNamespace(chat=SimpleNamespace(id=303), text="Zumrad: Salom!"))
    )
    tale_input_handler(
        SimpleNamespace(
            chat=SimpleNamespace(id=303),
            message_id=2,
            text="Zumrad: Assalomu alaykum!\nKampir: Va alaykum assalom!",
        )
    )
    assert get_session(303).mode == "fairytale_review"

    # 3. Qahramon ovozini almashtirish va ovozli ertak + QR yaratish
    ertak_cb = next(
        h["function"]
        for h in bot.callback_query_handlers
        if h["filters"]["func"](SimpleNamespace(data="ertak:render"))
    )
    msg_stub = SimpleNamespace(chat=SimpleNamespace(id=303), message_id=31)
    ertak_cb(SimpleNamespace(id="cb_cycle", data="ertak:cycle:0", message=msg_stub))
    ertak_cb(SimpleNamespace(id="cb_render", data="ertak:render", message=msg_stub))

    bot.send_audio.assert_called_once()
    bot.send_photo.assert_called_once()
    assert "QR-kod" in bot.send_photo.call_args.kwargs["caption"]
    assert get_session(303).mode is None

    # 4. QR-kod skanerlanganda /start ertak_<id> orqali ertak qayta yuboriladi
    import json

    saved_records = json.loads(store_file.read_text(encoding="utf-8"))
    tale_id = next(iter(saved_records.keys()))

    start_cmd = next(
        h["function"]
        for h in bot.message_handlers
        if "start" in (h.get("filters", {}).get("commands") or [])
    )
    bot.send_audio.reset_mock()
    start_cmd(
        SimpleNamespace(
            chat=SimpleNamespace(id=404),
            message_id=5,
            text=f"/start ertak_{tale_id}",
            from_user=SimpleNamespace(first_name="Madina"),
        )
    )
    bot.send_audio.assert_called_once()
    assert bot.send_audio.call_args.args[1] == "SAVED_AUDIO_99"

    # 5. Topilmagan ertak ID uchun tushunarli xabar va HTML escape tekshiruvi
    bot.reply_to.reset_mock()
    start_cmd(
        SimpleNamespace(
            chat=SimpleNamespace(id=404),
            message_id=6,
            text="/start ertak_nonexistent",
            from_user=SimpleNamespace(first_name="Madina"),
        )
    )
    assert "topilmadi" in bot.reply_to.call_args.args[1]

    bot.reply_to.reset_mock()
    start_cmd(
        SimpleNamespace(
            chat=SimpleNamespace(id=404),
            message_id=7,
            text="/start",
            from_user=SimpleNamespace(first_name="Ali_1 <test>*"),
        )
    )
    assert bot.reply_to.call_args.kwargs.get("parse_mode") == "HTML"
    assert "Ali_1 &lt;test&gt;*" in bot.reply_to.call_args.args[1]
