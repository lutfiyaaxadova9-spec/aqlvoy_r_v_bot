from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from bot import create_bot
from config import load_settings
from handlers.video_note import is_video_document
from services.media import (
    MAX_TELEGRAM_DOWNLOAD_BYTES,
    MediaError,
    VideoNoteResult,
    convert_to_video_note,
    download_instagram_video,
    extract_instagram_url,
    get_ffmpeg_executable,
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "https://www.instagram.com/reel/C9xYz12345/?igsh=abc",
            "https://www.instagram.com/reel/C9xYz12345/?igsh=abc",
        ),
        (
            "Mana video: https://instagram.com/p/AbCdEf123/.",
            "https://instagram.com/p/AbCdEf123/",
        ),
        (
            "https://m.instagram.com/tv/TV12345/",
            "https://m.instagram.com/tv/TV12345/",
        ),
        (
            "https://instagr.am/stories/testuser/987654321/",
            "https://instagr.am/stories/testuser/987654321/",
        ),
        ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", None),
        ("Oddiy matn havolasiz", None),
        ("", None),
    ],
)
def test_extract_instagram_url(text, expected):
    assert extract_instagram_url(text) == expected


def test_load_settings_with_cookies(monkeypatch):
    monkeypatch.setenv("BOT_TOKEN", "123456:TEST_TOKEN")
    monkeypatch.setenv("INSTAGRAM_COOKIES_FILE", "  cookies.txt  ")
    settings = load_settings()
    assert settings.instagram_cookies_file == "cookies.txt"


def test_is_video_document():
    video_mime_msg = SimpleNamespace(
        document=SimpleNamespace(mime_type="video/mp4", file_name="clip.bin")
    )
    video_ext_msg = SimpleNamespace(
        document=SimpleNamespace(mime_type="application/octet-stream", file_name="clip.MOV")
    )
    pdf_msg = SimpleNamespace(
        document=SimpleNamespace(mime_type="application/pdf", file_name="doc.pdf")
    )

    assert is_video_document(video_mime_msg) is True
    assert is_video_document(video_ext_msg) is True
    assert is_video_document(pdf_msg) is False


def test_create_bot_registers_all_handlers():
    bot = create_bot("123456:TEST_TOKEN")
    content_types = set()
    for handler in bot.message_handlers:
        content_types.update(handler.get("filters", {}).get("content_types") or [])

    assert {"text", "video", "document"}.issubset(content_types)
    assert len(bot.callback_query_handlers) >= 1


def test_convert_to_video_note_missing_input(tmp_path):
    with pytest.raises(MediaError, match="topilmadi"):
        convert_to_video_note(tmp_path / "missing.mp4", tmp_path / "out.mp4")


def test_convert_to_video_note_builds_ffmpeg_command_and_trims(monkeypatch, tmp_path):
    input_path = tmp_path / "input.mp4"
    input_path.write_bytes(b"fake-video-bytes")
    output_path = tmp_path / "output.mp4"

    captured_cmd = {}

    def fake_run(cmd, capture_output, text, check):
        captured_cmd["cmd"] = cmd
        output_path.write_bytes(b"fake-output-mp4")
        return SimpleNamespace(
            returncode=0,
            stderr="Duration: 00:01:15.50, start: 0.000000, bitrate: 500 kb/s",
        )

    monkeypatch.setattr("services.media.get_ffmpeg_executable", lambda: "ffmpeg")
    monkeypatch.setattr("services.media.subprocess.run", fake_run)

    result = convert_to_video_note(input_path, output_path)

    assert result.file_path == output_path
    assert result.duration == 60
    assert result.length == 480
    assert result.was_trimmed is True
    assert "crop=min(iw\\,ih):min(iw\\,ih),scale=480:480,setsar=1" in captured_cmd["cmd"]
    assert "-t" in captured_cmd["cmd"]


def test_convert_to_video_note_real_ffmpeg(tmp_path):
    """Haqiqiy ffmpeg bilan sintetik videoni 1:1 dumaloq video formatiga aylantirish."""
    ffmpeg_exe = get_ffmpeg_executable()
    input_path = tmp_path / "rect.mp4"
    output_path = tmp_path / "note.mp4"

    import subprocess

    gen = subprocess.run(
        [
            ffmpeg_exe,
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=blue:s=640x360:d=1",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=44100:cl=stereo",
            "-t",
            "1",
            "-c:v",
            "libx264",
            "-c:a",
            "aac",
            str(input_path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert gen.returncode == 0, gen.stderr

    result = convert_to_video_note(input_path, output_path)
    assert result.file_path.exists()
    assert result.file_path.stat().st_size > 0
    assert result.length == 480
    assert result.was_trimmed is False


def test_download_instagram_video_success(monkeypatch, tmp_path):
    downloaded_file = tmp_path / "abc123.mp4"
    captured_opts = {}

    class FakeYDL:
        def __init__(self, opts):
            self.opts = opts
            captured_opts.update(opts)

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def extract_info(self, url, download):
            downloaded_file.write_bytes(b"mp4data")
            return {"id": "abc123", "ext": "mp4", "title": "Test Reel", "duration": 14.7}

        def prepare_filename(self, info):
            return str(downloaded_file)

    monkeypatch.setattr("services.media.get_ffmpeg_executable", lambda: "ffmpeg")
    monkeypatch.setattr("services.media.yt_dlp.YoutubeDL", FakeYDL)

    result = download_instagram_video(
        "https://www.instagram.com/reel/abc123/",
        tmp_path,
        proxy_url="socks5://127.0.0.1:1080",
    )
    assert result.file_path == downloaded_file
    assert result.title == "Test Reel"
    assert result.duration == 15
    assert captured_opts["proxy"] == "socks5://127.0.0.1:1080"


def test_video_handler_rejects_oversized_file():
    bot = create_bot("123456:TEST_TOKEN")
    bot.send_message = MagicMock()

    video_handler = next(
        h["function"]
        for h in bot.message_handlers
        if "video" in (h.get("filters", {}).get("content_types") or [])
    )

    msg = SimpleNamespace(
        chat=SimpleNamespace(id=101),
        message_id=55,
        video=SimpleNamespace(
            file_id="big_file",
            file_size=MAX_TELEGRAM_DOWNLOAD_BYTES + 1,
        ),
    )
    video_handler(msg)

    bot.send_message.assert_called_once()
    assert "20 MB" in bot.send_message.call_args.args[1]


def test_video_handler_converts_and_sends_video_note(monkeypatch):
    bot = create_bot("123456:TEST_TOKEN")
    bot.send_message = MagicMock(return_value=SimpleNamespace(message_id=99))
    bot.send_chat_action = MagicMock()
    bot.get_file = MagicMock(return_value=SimpleNamespace(file_path="videos/file.mp4"))
    bot.download_file = MagicMock(return_value=b"raw-video")
    bot.send_video_note = MagicMock()
    bot.delete_message = MagicMock()

    def fake_convert(input_path, output_path):
        output_path.write_bytes(b"converted-note")
        return VideoNoteResult(file_path=output_path, duration=12, length=480, was_trimmed=False)

    monkeypatch.setattr("handlers.video_note.convert_to_video_note", fake_convert)

    video_handler = next(
        h["function"]
        for h in bot.message_handlers
        if "video" in (h.get("filters", {}).get("content_types") or [])
    )

    msg = SimpleNamespace(
        chat=SimpleNamespace(id=101),
        message_id=55,
        video=SimpleNamespace(file_id="small_file", file_size=1024),
    )
    video_handler(msg)

    bot.send_video_note.assert_called_once()
    kwargs = bot.send_video_note.call_args.kwargs
    assert kwargs["duration"] == 12
    assert kwargs["length"] == 480
    bot.delete_message.assert_called_once_with(101, 99)


def test_instagram_handler_downloads_and_sends_video(monkeypatch):
    monkeypatch.setattr("telebot.apihelper.proxy", None)
    bot = create_bot("123456:TEST_TOKEN", proxy_url="http://127.0.0.1:8080")
    bot.reply_to = MagicMock(return_value=SimpleNamespace(message_id=77))
    bot.send_chat_action = MagicMock()
    bot.send_video = MagicMock()
    bot.delete_message = MagicMock()
    captured_proxy = {}

    def fake_download(url, output_dir, cookies_file=None, proxy_url=None):
        captured_proxy["proxy_url"] = proxy_url
        file_path = output_dir / "reel.mp4"
        file_path.write_bytes(b"reel-bytes")
        from services.media import DownloadedVideo

        return DownloadedVideo(file_path=file_path, title="Ajoyib video", duration=20)

    monkeypatch.setattr("handlers.instagram.download_instagram_video", fake_download)

    ig_handler = next(
        h["function"]
        for h in bot.message_handlers
        if h.get("filters", {}).get("func") is not None
        and "text" in (h.get("filters", {}).get("content_types") or [])
    )

    msg = SimpleNamespace(
        chat=SimpleNamespace(id=202),
        message_id=10,
        text="https://www.instagram.com/reel/XYZ123/",
    )
    ig_handler(msg)

    assert captured_proxy["proxy_url"] == "http://127.0.0.1:8080"
    bot.send_video.assert_called_once()
    kwargs = bot.send_video.call_args.kwargs
    assert kwargs["duration"] == 20
    assert "Ajoyib video" in kwargs["caption"]
    assert kwargs["reply_markup"] is not None
    bot.delete_message.assert_called_once_with(202, 77)
    monkeypatch.undo()


def test_instagram_filter_respects_active_text_modes():
    from handlers.session import get_session, reset_all_sessions

    reset_all_sessions()
    try:
        bot = create_bot("123456:TEST_TOKEN")
        ig_filter = next(
            h["filters"]["func"]
            for h in bot.message_handlers
            if h.get("filters", {}).get("func") is not None
            and "text" in (h.get("filters", {}).get("content_types") or [])
        )
        msg = SimpleNamespace(
            chat=SimpleNamespace(id=808),
            text="https://www.instagram.com/reel/XYZ123/",
        )
        assert ig_filter(msg) is True

        get_session(808).mode = "assistant"
        assert ig_filter(msg) is False

        get_session(808).mode = "awaiting_image_caption"
        assert ig_filter(msg) is False

        get_session(808).mode = None
        assert ig_filter(msg) is True
    finally:
        reset_all_sessions()
