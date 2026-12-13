from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from PIL import Image
import pytest

from bot import configure_bot_commands, create_bot
from config import load_settings
from handlers.image_tools import is_image_document
from handlers.session import get_session, reset_all_sessions
from handlers.start import (
    MENU_CANCEL,
    MENU_HELP,
    MENU_IMAGE,
    MENU_INSTAGRAM,
    MENU_STORY,
    MENU_VIDEO_NOTE,
    build_bottom_menu_keyboard,
)
from services.image_processor import (
    RATIO_SIZES,
    apply_image_effect,
    render_story_slide,
)
from services.media import MediaError
from services.story_ai import enhance_story_with_gemini, split_story_into_scenes
from services.story_video import StoryVideoResult, create_story_video, estimate_silent_duration
from services.tts import synthesize_speech


@pytest.fixture(autouse=True)
def _clean_sessions():
    reset_all_sessions()
    yield
    reset_all_sessions()


def _make_sample_image(path: Path, size: tuple[int, int] = (320, 200)) -> Path:
    img = Image.new("RGB", size, (40, 120, 200))
    img.save(path, format="PNG")
    return path


def test_load_settings_with_gemini_key(monkeypatch):
    monkeypatch.setenv("BOT_TOKEN", "123456:TEST_TOKEN")
    monkeypatch.setenv("GEMINI_API_KEY", "  AIzaTestKey123  ")
    settings = load_settings()
    assert settings.gemini_api_key == "AIzaTestKey123"


def test_create_bot_registers_story_and_photo_handlers():
    bot = create_bot("123456:TEST_TOKEN")
    commands = set()
    content_types = set()
    for handler in bot.message_handlers:
        filters = handler.get("filters", {})
        commands.update(filters.get("commands") or [])
        content_types.update(filters.get("content_types") or [])

    assert {"start", "help", "story", "cancel"}.issubset(commands)
    assert {"photo", "video", "document", "text"}.issubset(content_types)


def test_is_image_document():
    img_mime = SimpleNamespace(document=SimpleNamespace(mime_type="image/png", file_name="a.bin"))
    img_ext = SimpleNamespace(
        document=SimpleNamespace(mime_type="application/octet-stream", file_name="photo.WEBP")
    )
    txt_doc = SimpleNamespace(document=SimpleNamespace(mime_type="text/plain", file_name="note.txt"))

    assert is_image_document(img_mime) is True
    assert is_image_document(img_ext) is True
    assert is_image_document(txt_doc) is False


@pytest.mark.parametrize(
    "action",
    ["bw", "sepia", "vintage", "blur", "sharpen", "bright", "mirror", "rotate", "frame"],
)
def test_apply_image_effect_filters(tmp_path, action):
    src = _make_sample_image(tmp_path / "src.png", size=(300, 200))
    dst = tmp_path / f"out_{action}.jpg"

    result = apply_image_effect(src, dst, action=action)
    assert result.exists()
    with Image.open(result) as out_img:
        if action == "rotate":
            assert out_img.size == (200, 300)
        elif action == "frame":
            assert out_img.width > 300 and out_img.height > 200
        else:
            assert out_img.size == (300, 200)


@pytest.mark.parametrize(("action", "expected_size"), list(RATIO_SIZES.items()))
def test_apply_image_effect_ratios(tmp_path, action, expected_size):
    src = _make_sample_image(tmp_path / "src.png", size=(400, 300))
    dst = tmp_path / f"{action}.jpg"

    apply_image_effect(src, dst, action=action)
    with Image.open(dst) as out_img:
        assert out_img.size == expected_size


def test_apply_image_effect_caption_and_errors(tmp_path):
    src = _make_sample_image(tmp_path / "src.png", size=(600, 400))
    dst = tmp_path / "captioned.png"

    apply_image_effect(src, dst, action="caption", text="O'zbekiston — go'zal diyor!")
    assert dst.exists() and dst.stat().st_size > 0

    with pytest.raises(MediaError, match="bo'sh"):
        apply_image_effect(src, dst, action="caption", text="   ")

    with pytest.raises(MediaError, match="Noma'lum"):
        apply_image_effect(src, dst, action="unknown_fx")


def test_render_story_slide_with_and_without_image(tmp_path):
    src = _make_sample_image(tmp_path / "bg.png", size=(500, 300))
    slide_with_img = tmp_path / "slide1.png"
    slide_no_img = tmp_path / "slide2.png"

    render_story_slide(
        output_path=slide_with_img,
        text="Birinchi sahna matni.",
        target_size=(720, 1280),
        scene_index=0,
        total_scenes=2,
        source_image_path=src,
    )
    render_story_slide(
        output_path=slide_no_img,
        text="Ikkinchi sahna rasmsiz fon bilan.",
        target_size=(720, 1280),
        scene_index=1,
        total_scenes=2,
        source_image_path=None,
    )

    for p in (slide_with_img, slide_no_img):
        with Image.open(p) as im:
            assert im.size == (720, 1280)


def test_split_story_into_scenes():
    story = (
        "Qadim zamonda bir dono ustoz yashagan ekan. U har kuni shogirdlariga saboq berar ekan.\n\n"
        "Bir kuni shogirdlaridan biri savol so'rabdi. Ustoz esa tabassum bilan javob beribdi."
    )
    scenes = split_story_into_scenes(story, max_scenes=4)
    assert 2 <= len(scenes) <= 4
    assert "dono ustoz" in scenes[0].text
    assert split_story_into_scenes("") == []


def test_split_story_respects_max_scenes():
    long_story = "\n".join(f"{i}-gap juda qiziqarli voqea haqida." for i in range(1, 15))
    scenes = split_story_into_scenes(long_story, max_scenes=5)
    assert len(scenes) == 5


def test_enhance_story_with_gemini_success_and_fallback(monkeypatch):
    def fake_post(url, json, timeout, proxies):
        return SimpleNamespace(
            status_code=200,
            json=lambda: {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": '[{"text": "Sahna 1", "image_prompt": "sunrise over mountains"}]'
                                }
                            ]
                        }
                    }
                ]
            },
        )

    monkeypatch.setattr("services.story_ai.requests.post", fake_post)
    scenes = enhance_story_with_gemini("Tog'lar haqida hikoya", api_key="test-key")
    assert scenes is not None
    assert len(scenes) == 1
    assert scenes[0].text == "Sahna 1"
    assert scenes[0].image_prompt == "sunrise over mountains"

    def fail_post(url, json, timeout, proxies):
        return SimpleNamespace(status_code=500, text="Server error")

    monkeypatch.setattr("services.story_ai.requests.post", fail_post)
    assert enhance_story_with_gemini("Hikoya", api_key="test-key") is None


def test_synthesize_speech_none_and_error_fallback(monkeypatch, tmp_path):
    out = tmp_path / "voice.mp3"
    assert synthesize_speech("Salom dunyo", out, voice_key="none") is None

    async def fail_save(*args, **kwargs):
        raise RuntimeError("network offline")

    monkeypatch.setattr("services.tts._save_tts_audio", fail_save)
    assert synthesize_speech("Salom dunyo", out, voice_key="uz_female") is None
    assert not out.exists()


def test_create_story_video_real_ffmpeg(tmp_path):
    """Haqiqiy FFmpeg bilan 2 sahnali hikoya videosi yaratish testi."""
    src_img = _make_sample_image(tmp_path / "photo.png", size=(480, 480))
    out_mp4 = tmp_path / "story.mp4"

    result = create_story_video(
        story_text="Quyoshli tong otdi.\nYangi sarguzasht boshlandi.",
        output_path=out_mp4,
        format_key="1:1",
        voice_key="none",
        image_paths=[src_img],
    )

    assert result.file_path == out_mp4
    assert out_mp4.exists() and out_mp4.stat().st_size > 0
    assert result.scene_count == 2
    assert (result.width, result.height) == (720, 720)
    assert result.duration >= 6
    assert result.used_tts is False
    assert estimate_silent_duration("Bir ikki uch") >= 3.2


def test_photo_handler_and_image_callback_flow(monkeypatch, tmp_path):
    bot = create_bot("123456:TEST_TOKEN")
    bot.reply_to = MagicMock()
    bot.send_message = MagicMock(return_value=SimpleNamespace(message_id=10))
    bot.send_chat_action = MagicMock()
    bot.get_file = MagicMock(return_value=SimpleNamespace(file_path="photos/test.jpg"))
    bot.answer_callback_query = MagicMock()
    bot.delete_message = MagicMock()

    sample = _make_sample_image(tmp_path / "in.png", size=(160, 120))
    bot.download_file = MagicMock(return_value=sample.read_bytes())
    sent_photos = []

    def fake_send_photo(chat_id, photo_file, **kwargs):
        sent_photos.append((chat_id, len(photo_file.read()), kwargs))
        return SimpleNamespace(
            photo=[SimpleNamespace(file_id="edited_id", file_size=500)],
        )

    bot.send_photo = fake_send_photo

    photo_handler = next(
        h["function"]
        for h in bot.message_handlers
        if "photo" in (h.get("filters", {}).get("content_types") or [])
    )
    photo_msg = SimpleNamespace(
        chat=SimpleNamespace(id=501),
        message_id=1,
        photo=[SimpleNamespace(file_id="orig_id", file_size=1024)],
    )
    photo_handler(photo_msg)
    bot.reply_to.assert_called_once()
    assert get_session(501).last_photo_file_id == "orig_id"

    img_cb = next(
        h["function"]
        for h in bot.callback_query_handlers
        if h["filters"]["func"](SimpleNamespace(data="img:bw"))
    )
    img_cb(
        SimpleNamespace(
            id="cb1",
            data="img:bw",
            message=SimpleNamespace(
                chat=SimpleNamespace(id=501),
                message_id=2,
                photo=None,
                reply_to_message=photo_msg,
            ),
        )
    )
    assert len(sent_photos) == 1
    assert sent_photos[0][0] == 501
    assert get_session(501).last_photo_file_id == "edited_id"


def test_story_wizard_end_to_end(monkeypatch, tmp_path):
    bot = create_bot("123456:TEST_TOKEN")
    bot.reply_to = MagicMock()
    bot.send_message = MagicMock(return_value=SimpleNamespace(message_id=88))
    bot.edit_message_text = MagicMock()
    bot.delete_message = MagicMock()
    bot.answer_callback_query = MagicMock()
    bot.send_chat_action = MagicMock()
    bot.send_video = MagicMock()

    captured = {}

    def fake_create_story_video(
        story_text,
        output_path,
        format_key="9:16",
        voice_key="uz_female",
        image_paths=None,
        proxy_url=None,
        gemini_api_key=None,
        progress_callback=None,
    ):
        captured["story_text"] = story_text
        captured["format_key"] = format_key
        captured["voice_key"] = voice_key
        output_path.write_bytes(b"fake-mp4-video")
        return StoryVideoResult(
            file_path=output_path,
            duration=12,
            scene_count=2,
            width=720,
            height=1280,
            used_tts=True,
            used_ai=False,
        )

    monkeypatch.setattr("handlers.story_video.create_story_video", fake_create_story_video)

    story_cmd = next(
        h["function"]
        for h in bot.message_handlers
        if "story" in (h.get("filters", {}).get("commands") or [])
    )
    story_cmd(SimpleNamespace(chat=SimpleNamespace(id=777), message_id=1, text="/story"))
    assert get_session(777).mode == "story_text"

    story_text_handler = next(
        h["function"]
        for h in bot.message_handlers
        if h.get("filters", {}).get("func") is not None
        and "text" in (h.get("filters", {}).get("content_types") or [])
        and h["filters"]["func"](SimpleNamespace(chat=SimpleNamespace(id=777), text="Birinchi gap."))
    )
    story_text_handler(
        SimpleNamespace(
            chat=SimpleNamespace(id=777),
            message_id=2,
            text="Birinchi sahna matni. Ikkinchi sahna matni.",
        )
    )
    assert get_session(777).mode == "story_photos"

    story_cb = next(
        h["function"]
        for h in bot.callback_query_handlers
        if h["filters"]["func"](SimpleNamespace(data="story:skip_photos"))
    )

    msg_stub = SimpleNamespace(chat=SimpleNamespace(id=777), message_id=50)
    story_cb(SimpleNamespace(id="c1", data="story:skip_photos", message=msg_stub))
    assert get_session(777).mode == "story_format"

    story_cb(SimpleNamespace(id="c2", data="story:fmt:9:16", message=msg_stub))
    assert get_session(777).mode == "story_voice"

    story_cb(SimpleNamespace(id="c3", data="story:voice:uz_female", message=msg_stub))

    assert captured["format_key"] == "9:16"
    assert captured["voice_key"] == "uz_female"
    assert "Birinchi sahna" in captured["story_text"]
    bot.send_video.assert_called_once()
    assert get_session(777).mode is None


def test_bottom_menu_keyboard_and_button_handlers():
    keyboard = build_bottom_menu_keyboard()
    assert keyboard.resize_keyboard is True
    assert keyboard.is_persistent is True

    bot = create_bot("123456:TEST_TOKEN")
    bot.reply_to = MagicMock()
    bot.send_message = MagicMock()

    start_cmd = next(
        h["function"]
        for h in bot.message_handlers
        if "start" in (h.get("filters", {}).get("commands") or [])
    )
    start_cmd(
        SimpleNamespace(
            chat=SimpleNamespace(id=901),
            message_id=1,
            from_user=SimpleNamespace(first_name="Ali"),
        )
    )
    assert bot.reply_to.call_args.kwargs["reply_markup"] is not None

    menu_handler = next(
        h["function"]
        for h in bot.message_handlers
        if h.get("filters", {}).get("func") is not None
        and "text" in (h.get("filters", {}).get("content_types") or [])
        and h["filters"]["func"](SimpleNamespace(chat=SimpleNamespace(id=901), text=MENU_STORY))
    )

    menu_handler(SimpleNamespace(chat=SimpleNamespace(id=901), message_id=2, text=MENU_STORY))
    assert get_session(901).mode == "story_text"

    menu_handler(SimpleNamespace(chat=SimpleNamespace(id=901), message_id=3, text=MENU_CANCEL))
    assert get_session(901).mode is None

    for btn in (MENU_IMAGE, MENU_VIDEO_NOTE, MENU_INSTAGRAM, MENU_HELP):
        menu_handler(SimpleNamespace(chat=SimpleNamespace(id=901), message_id=4, text=btn))

    assert bot.send_message.called
    assert bot.reply_to.call_count >= 5


def test_configure_bot_commands_registers_expected_commands():
    bot = create_bot("123456:TEST_TOKEN")
    bot.set_my_commands = MagicMock()
    configure_bot_commands(bot)
    bot.set_my_commands.assert_called_once()
    cmds = bot.set_my_commands.call_args.args[0]
    assert [c.command for c in cmds] == [
        "start",
        "ai",
        "ertak",
        "multfilm",
        "ovoz",
        "story",
        "image",
        "help",
        "cancel",
    ]

