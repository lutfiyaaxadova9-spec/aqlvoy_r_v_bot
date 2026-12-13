from dataclasses import dataclass
import logging
from pathlib import Path
import subprocess
import tempfile
from typing import Callable, Sequence

from services.image_processor import render_story_slide
from services.media import MAX_TELEGRAM_UPLOAD_BYTES, MediaError, get_ffmpeg_executable
from services.story_ai import (
    StoryScene,
    enhance_story_with_gemini,
    generate_scene_image_with_gemini,
    split_story_into_scenes,
)
from services.tts import synthesize_speech

logger = logging.getLogger(__name__)

VIDEO_FORMATS: dict[str, tuple[str, tuple[int, int]]] = {
    "9:16": ("📱 9:16 (Reels / Shorts / Stories)", (720, 1280)),
    "16:9": ("📺 16:9 (YouTube / Gorizontal)", (1280, 720)),
    "1:1": ("🟦 1:1 (Kvadrat / Instagram)", (720, 720)),
}

DEFAULT_FPS = 24
MIN_SCENE_DURATION = 3.2
MAX_SILENT_SCENE_DURATION = 9.0


@dataclass(frozen=True)
class StoryVideoResult:
    """Hikoya asosida yaratilgan video natijasi."""

    file_path: Path
    duration: int
    scene_count: int
    width: int
    height: int
    used_tts: bool = False
    used_ai: bool = False


def estimate_silent_duration(text: str) -> float:
    """Matn uzunligiga qarab ovozsiz sahna davomiyligini hisoblaydi."""
    words = len((text or "").split())
    return round(min(MAX_SILENT_SCENE_DURATION, max(MIN_SCENE_DURATION, words * 0.42 + 1.6)), 2)


def _render_scene_clip(
    ffmpeg_exe: str,
    slide_path: Path,
    output_clip: Path,
    duration: float,
    size: tuple[int, int],
    scene_index: int,
    audio_path: Path | None = None,
    fps: int = DEFAULT_FPS,
    is_last: bool = False,
) -> None:
    """Bitta slayd + audiodan silliq zoom effektli, qora ekransiz MP4 sahna klipini yaratadi."""
    w, h = size
    outro_hold = 0.8 if is_last else 0.0
    final_duration = duration + outro_hold
    total_frames = max(fps, int(round(duration * fps)))

    # Juft sahnalarda sekin yaqinlashish, toq sahnalarda biroz kattaroq kadrdan sekinlashish
    if scene_index % 2 == 0:
        zoom_expr = "min(zoom+0.0007,1.08)"
    else:
        zoom_expr = "if(lte(on,1),1.08,max(1.0,zoom-0.0007))"

    tpad_part = (
        f"tpad=stop_mode=clone:stop_duration={outro_hold:.2f},"
        if outro_hold > 0
        else ""
    )
    vf = (
        f"scale={w * 2}:{h * 2}:flags=lanczos,"
        f"zoompan=z='{zoom_expr}':d={total_frames}:"
        f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={w}x{h}:fps={fps},"
        f"{tpad_part}"
        "setpts=PTS-STARTPTS,format=yuv420p"
    )

    cmd: list[str] = [ffmpeg_exe, "-y", "-i", str(slide_path)]
    if audio_path is not None and audio_path.exists() and audio_path.stat().st_size > 0:
        cmd.extend(["-i", str(audio_path), "-af", "apad=pad_dur=1.5,asetpts=PTS-STARTPTS"])
    else:
        cmd.extend(["-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo"])

    cmd.extend(
        [
            "-t",
            f"{final_duration:.2f}",
            "-vf",
            vf,
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "27",
            "-maxrate",
            "1000k",
            "-bufsize",
            "2000k",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "96k",
            "-ar",
            "44100",
            "-ac",
            "2",
            "-movflags",
            "+faststart",
            str(output_clip),
        ]
    )

    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if result.returncode != 0 or not output_clip.exists() or output_clip.stat().st_size == 0:
        logger.error(
            "Sahna klipini yaratishda FFmpeg xatosi (kod %s): %s",
            result.returncode,
            result.stderr[-1000:],
        )
        raise MediaError("Hikoya videosini yig'ishda FFmpeg xatosi yuz berdi.")


def _concat_clips(ffmpeg_exe: str, clip_paths: Sequence[Path], output_path: Path) -> None:
    """Bir xil parametrli sahna kliplarini bitta MP4 videoga birlashtiradi."""
    if len(clip_paths) == 1:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(clip_paths[0].read_bytes())
        return

    list_file = clip_paths[0].parent / "concat_list.txt"
    lines = [
        "file '" + p.resolve().as_posix().replace("'", "'\\''") + "'"
        for p in clip_paths
    ]
    list_file.write_text("\n".join(lines), encoding="utf-8")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ffmpeg_exe,
        "-y",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(list_file),
        "-c",
        "copy",
        "-avoid_negative_ts",
        "make_zero",
        "-movflags",
        "+faststart",
        str(output_path),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if result.returncode != 0 or not output_path.exists() or output_path.stat().st_size == 0:
        logger.error("Videoni birlashtirishda FFmpeg xatosi: %s", result.stderr[-1000:])
        raise MediaError("Sahnalarni bitta videoga birlashtirib bo'lmadi.")


def create_story_video(
    story_text: str,
    output_path: Path,
    format_key: str = "9:16",
    voice_key: str = "uz_female",
    image_paths: Sequence[Path] | None = None,
    proxy_url: str | None = None,
    gemini_api_key: str | None = None,
    progress_callback: Callable[[str], None] | None = None,
) -> StoryVideoResult:
    """Hikoya matni va rasmlar asosida ovozli, subtitrli MP4 video yaratadi."""
    if format_key not in VIDEO_FORMATS:
        raise MediaError(f"Noto'g'ri video formati: {format_key}")

    target_size = VIDEO_FORMATS[format_key][1]
    ffmpeg_exe = get_ffmpeg_executable()

    used_ai = False
    scenes: list[StoryScene] | None = None
    if gemini_api_key:
        if progress_callback:
            progress_callback("🤖 AI hikoyani sahnalarga ajratmoqda...")
        scenes = enhance_story_with_gemini(
            story_text,
            api_key=gemini_api_key,
            proxy_url=proxy_url,
        )
        if scenes:
            used_ai = True

    if not scenes:
        scenes = split_story_into_scenes(story_text)

    if not scenes:
        raise MediaError("Hikoya matni bo'sh. Kamida bir nechta so'z yuboring.")

    user_images = [Path(p) for p in (image_paths or []) if Path(p).exists()]
    clip_paths: list[Path] = []
    total_duration = 0.0
    used_tts = False

    with tempfile.TemporaryDirectory(prefix="aqlvoy_story_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        total_scenes = len(scenes)

        for idx, scene in enumerate(scenes):
            if progress_callback:
                progress_callback(f"🎬 {idx + 1}/{total_scenes}-sahna tayyorlanmoqda...")

            source_img: Path | None = None
            if user_images:
                source_img = user_images[idx % len(user_images)]
            elif gemini_api_key and scene.image_prompt:
                ai_img_path = tmp_path / f"ai_scene_{idx:03d}.png"
                generated = generate_scene_image_with_gemini(
                    scene.image_prompt,
                    output_path=ai_img_path,
                    api_key=gemini_api_key,
                    proxy_url=proxy_url,
                )
                if generated is not None:
                    source_img = generated
                    used_ai = True

            slide_path = tmp_path / f"slide_{idx:03d}.png"
            render_story_slide(
                output_path=slide_path,
                text=scene.text,
                target_size=target_size,
                scene_index=idx,
                total_scenes=total_scenes,
                source_image_path=source_img,
            )

            audio_path = tmp_path / f"voice_{idx:03d}.mp3"
            audio_dur = synthesize_speech(
                text=scene.text,
                output_path=audio_path,
                voice_key=voice_key,
                proxy_url=proxy_url,
            )
            if audio_dur is not None:
                used_tts = True
                scene_duration = max(MIN_SCENE_DURATION, audio_dur + 0.55)
                active_audio: Path | None = audio_path
            else:
                scene_duration = estimate_silent_duration(scene.text)
                active_audio = None

            is_last = idx == total_scenes - 1
            clip_path = tmp_path / f"clip_{idx:03d}.mp4"
            _render_scene_clip(
                ffmpeg_exe=ffmpeg_exe,
                slide_path=slide_path,
                output_clip=clip_path,
                duration=scene_duration,
                size=target_size,
                scene_index=idx,
                audio_path=active_audio,
                is_last=is_last,
            )
            clip_paths.append(clip_path)
            total_duration += scene_duration + (0.8 if is_last else 0.0)

        if progress_callback:
            progress_callback("🎞 Sahnalarni bitta videoga birlashtirmoqda...")
        _concat_clips(ffmpeg_exe, clip_paths, output_path)

    if not output_path.exists() or output_path.stat().st_size == 0:
        raise MediaError("Hikoya videosi yaratilmadi.")

    if output_path.stat().st_size > MAX_TELEGRAM_UPLOAD_BYTES:
        raise MediaError(
            "Yaratilgan video hajmi 50 MB dan oshib ketdi. Qisqaroq hikoya bilan urinib ko'ring."
        )

    return StoryVideoResult(
        file_path=output_path,
        duration=max(1, int(round(total_duration))),
        scene_count=len(scenes),
        width=target_size[0],
        height=target_size[1],
        used_tts=used_tts,
        used_ai=used_ai,
    )
