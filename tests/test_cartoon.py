import subprocess
from types import SimpleNamespace
from unittest.mock import MagicMock

from PIL import Image
import pytest

from bot import create_bot
from config import load_settings
from handlers.session import get_session, reset_all_sessions
from handlers.start import MENU_CARTOON, MENU_STORY
from services.cartoon_ai import (
    CartoonDialogueLine,
    CartoonScene,
    CartoonScript,
    build_cartoon_script,
)
from services.cartoon_video import create_cartoon_video
from services.fairytale import NARRATOR_SPEAKER
from services.hf_media import (
    DEFAULT_NEGATIVE_PROMPT,
    animate_scene_to_video,
    generate_cartoon_scene_image,
)
from services.media import MediaError, get_ffmpeg_executable
from services.music import ensure_mood_music
from services.tts import synthesize_voice_line


@pytest.fixture(autouse=True)
def _clean_sessions():
    reset_all_sessions()
    yield
    reset_all_sessions()


def test_load_settings_optional_hf_and_elevenlabs(monkeypatch):
    monkeypatch.setenv("BOT_TOKEN", "123456:TEST_TOKEN")
    monkeypatch.setenv("HF_TOKEN", "  hf_test_token  ")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "  el_key_123  ")
    monkeypatch.setenv("ELEVENLABS_VOICE_ID", "  voice_abc  ")

    settings = load_settings()
    assert settings.hf_token == "hf_test_token"
    assert settings.elevenlabs_api_key == "el_key_123"
    assert settings.elevenlabs_voice_id == "voice_abc"


def test_build_cartoon_script_local_fallback():
    tale = (
        "Zumrad va Tulki\n"
        "Bir kuni Zumrad o'rmonga yo'l oldi.\n"
        "— Qayerga ketyapsan? — so'radi Tulki.\n"
        "Zumrad: — Buvimning oldiga ketyapman!"
    )
    script = build_cartoon_script(tale)

    assert script.used_ai is False
    assert script.title == "Zumrad va Tulki"
    assert len(script.scenes) >= 2
    assert "Zumrad" in script.character_voices
    assert "Tulki" in script.character_voices
    assert script.character_voices["Zumrad"] != script.character_voices["Tulki"]
    for scene in script.scenes:
        img_low = scene.image_prompt.lower()
        mot_low = scene.motion_prompt.lower()
        assert "no text" in img_low
        assert "3d" in img_low
        assert "single head per character" in img_low
        assert "separated bodies" in img_low
        assert "no duplicate heads" in img_low
        assert "no merged limbs" in img_low
        assert "clean 3d animation render" in img_low
        assert "single head per character" in mot_low
        assert "separated bodies" in mot_low
        assert scene.motion_prompt


def test_build_cartoon_script_with_gemini_mock(monkeypatch):
    payload_json = (
        '{"title": "Quyoncha sarguzashti", "mood": "adventure", '
        '"character_sheets": {"Quyon": "cute white 3D Pixar rabbit in blue vest"}, '
        '"characters": {"Hikoyachi": "narrator", "Quyon": "playful"}, '
        '"scenes": ['
        '{"mood": "happy", "image_prompt": "Quyon hopping in sunny forest", '
        '"motion_prompt": "Quyon jumps joyfully along the trail", '
        '"lines": [{"speaker": "Hikoyachi", "text": "Tongda quyoncha yo\'lga chiqdi."}, '
        '{"speaker": "Quyon", "text": "Bugun ajoyib kun!"}]}'
        "]}"
    )

    def fake_post(url, json, timeout, proxies):
        return SimpleNamespace(
            status_code=200,
            json=lambda: {"candidates": [{"content": {"parts": [{"text": payload_json}]}}]},
        )

    monkeypatch.setattr("services.cartoon_ai.requests.post", fake_post)
    script = build_cartoon_script("Quyoncha haqida ertak", gemini_api_key="fake-gemini")

    assert script.used_ai is True
    assert script.title == "Quyoncha sarguzashti"
    assert script.mood == "adventure"
    assert script.character_voices["Quyon"] == "playful"
    assert "no text" in script.scenes[0].image_prompt.lower()
    assert "only 1 single character" in script.scenes[0].image_prompt.lower()
    assert "single head per character" in script.scenes[0].image_prompt.lower()
    assert "single head per character" in script.scenes[0].motion_prompt.lower()
    assert "cute white 3d pixar rabbit" in script.scenes[0].image_prompt.lower()
    assert len(script.scenes[0].lines) == 2

    neg_low = DEFAULT_NEGATIVE_PROMPT.lower()
    for required_neg in (
        "two heads",
        "duplicate head",
        "merged bodies",
        "siamese",
        "extra limbs",
        "deformed anatomy",
        "black screen",
    ):
        assert required_neg in neg_low


def test_hf_image_and_video_generation_mock_and_quota_error(monkeypatch, tmp_path):
    sample_png = tmp_path / "dl_img.png"
    Image.new("RGB", (128, 128), (90, 140, 220)).save(sample_png, format="PNG")

    ffmpeg_exe = get_ffmpeg_executable()
    sample_mp4 = tmp_path / "dl_vid.mp4"
    subprocess.run(
        [
            ffmpeg_exe,
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=blue:s=128x128:d=1.2",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(sample_mp4),
        ],
        capture_output=True,
        check=True,
    )

    class FakeClient:
        def __init__(self, space_id, **kwargs):
            self.space_id = space_id

        def predict(self, **kwargs):
            if "FLUX" in self.space_id:
                return ({"path": str(sample_png)}, 123)
            return ({"video": {"path": str(sample_mp4)}}, 42)

    monkeypatch.setattr("services.hf_media.Client", FakeClient)
    monkeypatch.setattr("services.hf_media.handle_file", lambda p: p)

    out_img = tmp_path / "scene.png"
    res_img = generate_cartoon_scene_image("3D rabbit", out_img, hf_token="hf_test")
    assert res_img.exists() and res_img.stat().st_size > 0

    out_vid = tmp_path / "scene.mp4"
    res_vid = animate_scene_to_video(out_img, "rabbit walking", out_vid, hf_token="hf_test")
    assert res_vid.exists() and res_vid.stat().st_size > 0

    # ZeroGPU quota xatosi: zaxira Pollinations muvaffaqiyatli bo'lsa rasm qaytadi,
    # zaxira ham ishlamasa yashirilmasdan aniq MediaError qaytarishi kerak
    class QuotaClient:
        def __init__(self, space_id, **kwargs):
            pass

        def predict(self, **kwargs):
            raise RuntimeError("You have exceeded your ZeroGPU quota")

    def fake_pollinations_ok(image_prompt, output_path, width, height, proxy_url=None):
        output_path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (width, height), (100, 180, 240)).save(output_path, format="PNG")
        return output_path

    monkeypatch.setattr("services.hf_media.Client", QuotaClient)
    monkeypatch.setattr("services.hf_media._generate_image_with_pollinations", fake_pollinations_ok)
    fallback_img = generate_cartoon_scene_image("3D rabbit", tmp_path / "fallback.png")
    assert fallback_img.exists() and fallback_img.stat().st_size > 0

    monkeypatch.setattr("services.hf_media._generate_image_with_pollinations", lambda *a, **kw: None)
    with pytest.raises(MediaError, match="GPU limiti"):
        generate_cartoon_scene_image("3D rabbit", tmp_path / "fail.png")
    with pytest.raises(MediaError, match="GPU limiti"):
        animate_scene_to_video(out_img, "rabbit walking", tmp_path / "fail.mp4")


def test_synthesize_voice_line_elevenlabs_and_fallback(monkeypatch, tmp_path):
    called = {"edge": 0, "el": 0}

    def fake_edge(text, output_path, voice_name, rate="+0%", pitch="+0Hz", proxy_url=None):
        called["edge"] += 1
        output_path.write_bytes(b"fake-mp3")
        return 1.5

    def fake_el(text, output_path, api_key, voice_id, proxy_url=None, model_id="eleven_multilingual_v2"):
        called["el"] += 1
        output_path.write_bytes(b"fake-el-mp3")
        return 2.0

    monkeypatch.setattr("services.tts.synthesize_speech_direct", fake_edge)
    monkeypatch.setattr("services.tts.synthesize_speech_with_elevenlabs", fake_el)

    dur1, used_el1 = synthesize_voice_line(
        "Salom",
        tmp_path / "a.mp3",
        voice_name="uz-UZ-MadinaNeural",
        prefer_elevenlabs=False,
    )
    assert dur1 == 1.5 and used_el1 is False and called["edge"] == 1

    dur2, used_el2 = synthesize_voice_line(
        "Salom qizim",
        tmp_path / "b.mp3",
        voice_name="uz-UZ-MadinaNeural",
        elevenlabs_api_key="el_key",
        elevenlabs_voice_id="el_voice",
        prefer_elevenlabs=True,
    )
    assert dur2 == 2.0 and used_el2 is True and called["el"] == 1


def test_create_cartoon_video_real_ffmpeg_pipeline(monkeypatch, tmp_path):
    """Haqiqiy FFmpeg bilan harakatli klip, qahramon ovozlari va fon musiqasini yig'ish."""
    ffmpeg_exe = get_ffmpeg_executable()

    def fake_gen_img(image_prompt, output_path, format_key="9:16", **kwargs):
        output_path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (320, 320), (80, 150, 210)).save(output_path, format="PNG")
        return output_path

    def fake_anim_vid(image_path, motion_prompt, output_path, format_key="9:16", duration=4.0, **kwargs):
        output_path.parent.mkdir(parents=True, exist_ok=True)
        # Qisqa 1.5s harakatli video yaratib, ping-pong sinxronlashni ham tekshiramiz
        subprocess.run(
            [
                ffmpeg_exe,
                "-y",
                "-f",
                "lavfi",
                "-i",
                "testsrc2=size=320x320:rate=24:duration=1.5",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                str(output_path),
            ],
            capture_output=True,
            check=True,
        )
        return output_path

    def fake_voice_line(text, output_path, voice_name, **kwargs):
        output_path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [
                ffmpeg_exe,
                "-y",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=520:duration=1.2",
                "-c:a",
                "libmp3lame",
                str(output_path),
            ],
            capture_output=True,
            check=True,
        )
        return 1.2, False

    monkeypatch.setattr("services.cartoon_video.generate_cartoon_scene_image", fake_gen_img)
    monkeypatch.setattr("services.cartoon_video.animate_scene_to_video", fake_anim_vid)
    monkeypatch.setattr("services.cartoon_video.synthesize_voice_line", fake_voice_line)

    script = CartoonScript(
        title="Oltin qush",
        mood="happy",
        character_sheets={"Qush": "golden 3D bird"},
        character_voices={NARRATOR_SPEAKER: "narrator", "Qush": "playful"},
        scenes=[
            CartoonScene(
                index=0,
                lines=[
                    CartoonDialogueLine(NARRATOR_SPEAKER, "Bog'da oltin qush uchardi."),
                    CartoonDialogueLine("Qush", "Salom do'stlar!"),
                ],
                image_prompt="3D golden bird flying in garden, no text",
                motion_prompt="golden bird flapping wings and singing",
                mood="happy",
            )
        ],
        used_ai=True,
    )

    music_file = ensure_mood_music("happy", music_dir=tmp_path / "music", ffmpeg_exe=ffmpeg_exe)
    assert music_file.exists()

    out_mp4 = tmp_path / "cartoon_final.mp4"
    result = create_cartoon_video(
        story_text="Bog'da oltin qush uchardi.",
        output_path=out_mp4,
        format_key="1:1",
        script=script,
    )

    assert result.file_path.exists() and result.file_path.stat().st_size > 0
    assert result.width == 720 and result.height == 720
    assert result.scene_count == 1
    assert result.used_tts is True
    assert result.used_music is True
    assert result.used_ai is True

    # Boshlanish (t=0) va tugash (oxirgi) kadrlar qora emas, rasm/sahna ustida ekanini tekshiramiz
    for extra_args in ([], ["-sseof", "-0.12"]):
        probe_frame = subprocess.run(
            [
                ffmpeg_exe,
                *extra_args,
                "-i",
                str(out_mp4),
                "-vframes",
                "1",
                "-vf",
                "scale=16:16,format=rgb24",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "rgb24",
                "pipe:1",
            ],
            capture_output=True,
            check=True,
        )
        avg_luma = sum(probe_frame.stdout) / len(probe_frame.stdout)
        assert avg_luma > 30.0


def test_cartoon_video_replaces_black_start_and_end_frames_with_scene_image(monkeypatch, tmp_path):
    """Agar AI xom video boshi yoki oxirida qora kadr qaytarsa ham, final video rasm bilan boshlanib rasm ustida tugaydi."""
    ffmpeg_exe = get_ffmpeg_executable()

    def fake_gen_img(image_prompt, output_path, format_key="9:16", **kwargs):
        output_path.parent.mkdir(parents=True, exist_ok=True)
        # Yorqin moviy/oltin rangli aniq sahna rasmi
        Image.new("RGB", (320, 320), (110, 175, 235)).save(output_path, format="PNG")
        return output_path

    def fake_anim_black_edges(image_path, motion_prompt, output_path, format_key="9:16", duration=4.0, **kwargs):
        output_path.parent.mkdir(parents=True, exist_ok=True)
        # Boshi (0.4s) qora, o'rtasi yorqin (0.8s), oxiri (0.4s) qora bo'lgan xom video
        subprocess.run(
            [
                ffmpeg_exe,
                "-y",
                "-f",
                "lavfi",
                "-i",
                "color=c=black:s=320x320:r=24:d=0.4",
                "-f",
                "lavfi",
                "-i",
                "color=c=0x55AAFF:s=320x320:r=24:d=0.8",
                "-f",
                "lavfi",
                "-i",
                "color=c=black:s=320x320:r=24:d=0.4",
                "-filter_complex",
                "[0:v][1:v][2:v]concat=n=3:v=1:a=0,format=yuv420p[v]",
                "-map",
                "[v]",
                "-c:v",
                "libx264",
                str(output_path),
            ],
            capture_output=True,
            check=True,
        )
        return output_path

    def fake_voice_line(text, output_path, voice_name, **kwargs):
        output_path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [
                ffmpeg_exe,
                "-y",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=480:duration=1.0",
                "-c:a",
                "libmp3lame",
                str(output_path),
            ],
            capture_output=True,
            check=True,
        )
        return 1.0, False

    monkeypatch.setattr("services.cartoon_video.generate_cartoon_scene_image", fake_gen_img)
    monkeypatch.setattr("services.cartoon_video.animate_scene_to_video", fake_anim_black_edges)
    monkeypatch.setattr("services.cartoon_video.synthesize_voice_line", fake_voice_line)

    script = CartoonScript(
        title="Yorug' sahna",
        mood="happy",
        character_sheets={"Quyon": "white 3D rabbit"},
        character_voices={NARRATOR_SPEAKER: "narrator"},
        scenes=[
            CartoonScene(
                index=0,
                lines=[CartoonDialogueLine(NARRATOR_SPEAKER, "Quyoncha bog'da o'ynadi.")],
                image_prompt="3D white rabbit, single head per character, separated bodies, no text",
                motion_prompt="rabbit hopping, single head per character, no text",
                mood="happy",
            )
        ],
        used_ai=False,
    )

    out_mp4 = tmp_path / "no_black.mp4"
    result = create_cartoon_video(
        story_text="Quyoncha bog'da o'ynadi.",
        output_path=out_mp4,
        format_key="1:1",
        script=script,
    )
    assert result.file_path.exists()

    for extra_args in ([], ["-sseof", "-0.12"]):
        probe = subprocess.run(
            [
                ffmpeg_exe,
                *extra_args,
                "-i",
                str(out_mp4),
                "-vframes",
                "1",
                "-vf",
                "scale=16:16,format=rgb24",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "rgb24",
                "pipe:1",
            ],
            capture_output=True,
            check=True,
        )
        avg_luma = sum(probe.stdout) / len(probe.stdout)
        assert avg_luma > 80.0


def test_cartoon_handlers_do_not_break_story_or_fairytale(monkeypatch):
    bot = create_bot(
        "123456:TEST_TOKEN",
        elevenlabs_api_key="el_key",
        elevenlabs_voice_id="el_voice",
    )
    bot.reply_to = MagicMock()
    bot.send_message = MagicMock(return_value=SimpleNamespace(message_id=55))
    bot.edit_message_text = MagicMock()
    bot.answer_callback_query = MagicMock()
    bot.delete_message = MagicMock()
    bot.send_chat_action = MagicMock()

    commands = set()
    for handler in bot.message_handlers:
        commands.update(handler.get("filters", {}).get("commands") or [])
    assert {"multfilm", "cartoon", "story", "ertak"}.issubset(commands)

    menu_handler = next(
        h["function"]
        for h in bot.message_handlers
        if h.get("filters", {}).get("func") is not None
        and "text" in (h.get("filters", {}).get("content_types") or [])
        and h["filters"]["func"](SimpleNamespace(chat=SimpleNamespace(id=777), text=MENU_CARTOON))
    )

    # 1. MENU_CARTOON bosilganda cartoon_text rejimiga o'tadi
    menu_handler(SimpleNamespace(chat=SimpleNamespace(id=777), message_id=1, text=MENU_CARTOON))
    assert get_session(777).mode == "cartoon_text"

    # 2. MENU_STORY hamon o'z holicha story_text rejimiga o'tadi
    menu_handler(SimpleNamespace(chat=SimpleNamespace(id=777), message_id=2, text=MENU_STORY))
    assert get_session(777).mode == "story_text"

    # 3. Cartoon text input ssenariy preview + format tugmalarini chiqaradi
    menu_handler(SimpleNamespace(chat=SimpleNamespace(id=777), message_id=3, text=MENU_CARTOON))
    cartoon_text_handler = next(
        h["function"]
        for h in bot.message_handlers
        if h.get("filters", {}).get("func") is not None
        and "text" in (h.get("filters", {}).get("content_types") or [])
        and h["filters"]["func"](SimpleNamespace(chat=SimpleNamespace(id=777), text="Bir bor ekan, quyon bor ekan."))
    )
    cartoon_text_handler(
        SimpleNamespace(chat=SimpleNamespace(id=777), message_id=4, text="Bir bor ekan, quyon bor ekan.")
    )
    assert get_session(777).mode == "cartoon_format"
    markup = bot.edit_message_text.call_args.kwargs["reply_markup"]
    btn_callbacks = [b.callback_data for row in markup.keyboard for b in row]
    assert "cartoon:toggle_el" in btn_callbacks
    assert "cartoon:fmt:9:16" in btn_callbacks
