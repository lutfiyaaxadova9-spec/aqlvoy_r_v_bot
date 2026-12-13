from dataclasses import dataclass
import logging
from pathlib import Path
import subprocess
import tempfile
from typing import Callable

from services.cartoon_ai import CartoonScene, CartoonScript, build_cartoon_script
from services.fairytale import (
    CHARACTER_VOICE_PROFILES,
    _merge_audio_segments,
)
from services.hf_media import animate_scene_to_video, generate_cartoon_scene_image
from services.media import (
    MAX_TELEGRAM_UPLOAD_BYTES,
    MediaError,
    _parse_duration_seconds,
    get_ffmpeg_executable,
)
from services.music import mix_background_music
from services.story_video import (
    DEFAULT_FPS,
    VIDEO_FORMATS,
    _concat_clips,
    estimate_silent_duration,
)
from services.tts import get_audio_duration_seconds, synthesize_voice_line
from services.voice_clone import (
    is_local_clone_voice_available,
    synthesize_cloned_voice_wav,
)

logger = logging.getLogger(__name__)

MIN_CARTOON_SCENE_DURATION = 3.5
INTRO_HOLD_SECONDS = 0.45
OUTRO_HOLD_SECONDS = 1.0
DARK_FRAME_LUMA_THRESHOLD = 18.0


@dataclass(frozen=True)
class CartoonVideoResult:
    """Yaratilgan harakatli 3D multfilm videosi natijasi."""

    file_path: Path
    title: str
    duration: int
    scene_count: int
    width: int
    height: int
    mood: str
    character_voices: dict[str, str]
    used_ai: bool = False
    used_tts: bool = False
    used_music: bool = False
    used_elevenlabs: bool = False
    used_cloned_voice: bool = False


def _probe_media_duration(ffmpeg_exe: str, media_path: Path) -> float | None:
    if not media_path.exists() or media_path.stat().st_size == 0:
        return None
    res = subprocess.run(
        [ffmpeg_exe, "-i", str(media_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    return _parse_duration_seconds(res.stderr)


def _synthesize_scene_audio(
    ffmpeg_exe: str,
    scene: CartoonScene,
    character_voices: dict[str, str],
    tmp_path: Path,
    proxy_url: str | None = None,
    hf_token: str | None = None,
    elevenlabs_api_key: str | None = None,
    elevenlabs_voice_id: str | None = None,
    prefer_elevenlabs: bool = False,
    prefer_cloned_voice: bool = False,
) -> tuple[Path | None, float, bool, bool]:
    """Sahna ichidagi barcha qahramon dialoglarini ovozlashtirib bitta audio faylga birlashtiradi."""
    line_files: list[Path] = []
    used_elevenlabs = False
    used_cloned = False

    if prefer_cloned_voice and is_local_clone_voice_available():
        scene_text = " ".join(
            line.text.strip() for line in scene.lines if line.text.strip()
        ) or scene.full_text
        cloned_wav = tmp_path / f"scene_{scene.index:03d}_cloned.wav"
        try:
            dur = synthesize_cloned_voice_wav(
                text=scene_text,
                output_wav_path=cloned_wav,
                hf_token=hf_token,
                proxy_url=proxy_url,
            )
            if dur is not None and cloned_wav.exists() and cloned_wav.stat().st_size > 0:
                audio_dur = dur if dur > 0 else estimate_silent_duration(scene_text)
                return cloned_wav, audio_dur, False, True
        except Exception as exc:
            logger.warning(
                "3D multfilm sahnasida klonlangan ovoz ishlamadi, standart ovozga o'tilmoqda: %s",
                exc,
            )

    for line_idx, line in enumerate(scene.lines):
        profile_key = character_voices.get(line.speaker, "narrator")
        profile = CHARACTER_VOICE_PROFILES.get(
            profile_key, CHARACTER_VOICE_PROFILES["narrator"]
        )
        line_mp3 = tmp_path / f"scene_{scene.index:03d}_line_{line_idx:03d}.mp3"
        dur, used_el = synthesize_voice_line(
            text=line.text,
            output_path=line_mp3,
            voice_name=profile.voice_name,
            rate=profile.rate,
            pitch=profile.pitch,
            proxy_url=proxy_url,
            elevenlabs_api_key=elevenlabs_api_key,
            elevenlabs_voice_id=elevenlabs_voice_id,
            prefer_elevenlabs=prefer_elevenlabs,
        )
        if used_el:
            used_elevenlabs = True
        if dur is not None and line_mp3.exists() and line_mp3.stat().st_size > 0:
            line_files.append(line_mp3)

    if not line_files:
        return None, estimate_silent_duration(scene.full_text), used_elevenlabs, used_cloned

    merged_audio = tmp_path / f"scene_{scene.index:03d}_voice.mp3"
    if len(line_files) == 1:
        merged_audio.write_bytes(line_files[0].read_bytes())
    else:
        _merge_audio_segments(ffmpeg_exe, line_files, merged_audio)

    measured = get_audio_duration_seconds(merged_audio)
    audio_dur = measured if (measured is not None and measured > 0) else estimate_silent_duration(scene.full_text)
    return merged_audio, audio_dur, used_elevenlabs, used_cloned


def _is_frame_dark(ffmpeg_exe: str, video_path: Path, at_end: bool = False) -> bool:
    """Video boshi yoki oxiridagi kadr qora/juda qorong'i ekanligini tekshiradi."""
    if not video_path.exists() or video_path.stat().st_size == 0:
        return False
    cmd = [ffmpeg_exe]
    if at_end:
        cmd.extend(["-sseof", "-0.15"])
    cmd.extend(
        [
            "-i",
            str(video_path),
            "-vframes",
            "1",
            "-vf",
            "scale=16:16,format=rgb24",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "pipe:1",
        ]
    )
    res = subprocess.run(cmd, capture_output=True, check=False)
    sample = res.stdout or b""
    if len(sample) < 16 * 16 * 3:
        return False
    avg_luma = sum(sample) / len(sample)
    return avg_luma < DARK_FRAME_LUMA_THRESHOLD


def _sync_animated_clip(
    ffmpeg_exe: str,
    raw_video: Path,
    output_clip: Path,
    target_duration: float,
    size: tuple[int, int],
    audio_path: Path | None = None,
    fps: int = DEFAULT_FPS,
    scene_image: Path | None = None,
    is_first: bool = False,
    is_last: bool = False,
) -> None:
    """AI yaratgan harakatli klipni qora ekransiz, aniq o'lcham va ovoz bilan moslaydi."""
    w, h = size
    raw_dur = _probe_media_duration(ffmpeg_exe, raw_video) or target_duration
    has_scene_img = (
        scene_image is not None and scene_image.exists() and scene_image.stat().st_size > 0
    )

    intro_hold = (
        min(INTRO_HOLD_SECONDS, max(0.0, target_duration - 1.5))
        if (is_first and has_scene_img)
        else 0.0
    )
    outro_hold = (
        min(OUTRO_HOLD_SECONDS, max(0.0, target_duration - intro_hold - 1.5))
        if is_last
        else 0.0
    )
    motion_dur = max(1.0, target_duration - intro_hold - outro_hold)

    skip_dark_start = (
        is_first
        and raw_dur > 1.2
        and _is_frame_dark(ffmpeg_exe, raw_video, at_end=False)
    )
    outro_use_image = (
        outro_hold > 0
        and has_scene_img
        and _is_frame_dark(ffmpeg_exe, raw_video, at_end=True)
    )

    base_scale = (
        f"scale={w}:{h}:force_original_aspect_ratio=increase,"
        f"crop={w}:{h},setsar=1,fps={fps}"
    )
    lead_trim = "trim=start=0.25,setpts=PTS-STARTPTS," if skip_dark_start else "setpts=PTS-STARTPTS,"
    effective_raw_dur = max(0.5, raw_dur - (0.25 if skip_dark_start else 0.0))

    filter_parts: list[str] = []
    if effective_raw_dur + 0.15 < motion_dur:
        loops_needed = max(1, int(motion_dur / max(0.8, effective_raw_dur * 2.0)) + 1)
        loop_part = f"loop=loop={loops_needed}:size=32767:start=0," if loops_needed > 1 else ""
        filter_parts.append(
            f"[0:v]{lead_trim}{base_scale},split[fwd][rev_src];"
            f"[rev_src]reverse[rev];"
            f"[fwd][rev]concat=n=2:v=1:a=0,{loop_part}"
            f"trim=duration={motion_dur:.2f},setpts=PTS-STARTPTS[v_motion]"
        )
    else:
        filter_parts.append(
            f"[0:v]{lead_trim}{base_scale},"
            f"trim=duration={motion_dur:.2f},setpts=PTS-STARTPTS[v_motion]"
        )

    cmd: list[str] = [ffmpeg_exe, "-y", "-i", str(raw_video)]
    has_audio_file = audio_path is not None and audio_path.exists() and audio_path.stat().st_size > 0
    if has_audio_file:
        cmd.extend(["-i", str(audio_path)])
    else:
        cmd.extend(["-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo"])

    next_input_idx = 2
    concat_inputs: list[str] = []

    if intro_hold > 0 and scene_image is not None:
        cmd.extend(["-loop", "1", "-t", f"{intro_hold:.2f}", "-i", str(scene_image)])
        filter_parts.append(
            f"[{next_input_idx}:v]{base_scale},"
            f"trim=duration={intro_hold:.2f},setpts=PTS-STARTPTS[v_intro]"
        )
        concat_inputs.append("[v_intro]")
        next_input_idx += 1

    if outro_hold > 0 and not outro_use_image:
        filter_parts.append(
            f"[v_motion]tpad=stop_mode=clone:stop_duration={outro_hold:.2f},"
            f"trim=duration={motion_dur + outro_hold:.2f},setpts=PTS-STARTPTS[v_motion_hold]"
        )
        concat_inputs.append("[v_motion_hold]")
    else:
        concat_inputs.append("[v_motion]")

    if outro_use_image and scene_image is not None:
        cmd.extend(["-loop", "1", "-t", f"{outro_hold:.2f}", "-i", str(scene_image)])
        filter_parts.append(
            f"[{next_input_idx}:v]{base_scale},"
            f"trim=duration={outro_hold:.2f},setpts=PTS-STARTPTS[v_outro]"
        )
        concat_inputs.append("[v_outro]")
        next_input_idx += 1

    if len(concat_inputs) > 1:
        joined = "".join(concat_inputs)
        filter_parts.append(
            f"{joined}concat=n={len(concat_inputs)}:v=1:a=0,"
            "setpts=PTS-STARTPTS,format=yuv420p[outv]"
        )
    else:
        src_label = concat_inputs[0]
        filter_parts.append(f"{src_label}setpts=PTS-STARTPTS,format=yuv420p[outv]")

    if has_audio_file:
        filter_parts.append("[1:a]apad=pad_dur=2.0,asetpts=PTS-STARTPTS[outa]")
    else:
        filter_parts.append("[1:a]asetpts=PTS-STARTPTS[outa]")

    cmd.extend(["-filter_complex", ";".join(filter_parts), "-map", "[outv]", "-map", "[outa]"])
    cmd.extend(
        [
            "-t",
            f"{target_duration:.2f}",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "25",
            "-maxrate",
            "1400k",
            "-bufsize",
            "2800k",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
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
        logger.error("3D klipni moslashda FFmpeg xatosi: %s", result.stderr[-1000:])
        raise MediaError("3D multfilm sahna klipini qayta ishlashda FFmpeg xatosi yuz berdi.")


def create_cartoon_video(
    story_text: str,
    output_path: Path,
    format_key: str = "9:16",
    proxy_url: str | None = None,
    gemini_api_key: str | None = None,
    hf_token: str | None = None,
    elevenlabs_api_key: str | None = None,
    elevenlabs_voice_id: str | None = None,
    prefer_elevenlabs: bool = False,
    prefer_cloned_voice: bool = False,
    script: CartoonScript | None = None,
    progress_callback: Callable[[str], None] | None = None,
) -> CartoonVideoResult:
    """Ertak matnidan subtitrsiz, qahramonlari harakatlanadigan, ovoz va musiqali 3D multfilm yaratadi."""
    if format_key not in VIDEO_FORMATS:
        raise MediaError(f"Noto'g'ri video formati: {format_key}")

    target_size = VIDEO_FORMATS[format_key][1]
    ffmpeg_exe = get_ffmpeg_executable()

    if script is None:
        if progress_callback:
            progress_callback("🧠 AI ertakni 3D multfilm sahnalariga ajratmoqda...")
        script = build_cartoon_script(
            story_text,
            gemini_api_key=gemini_api_key,
            proxy_url=proxy_url,
        )

    if not script.scenes:
        raise MediaError("Multfilm uchun sahnalar yaratib bo'lmadi.")

    clip_paths: list[Path] = []
    total_duration = 0.0
    used_tts = False
    used_elevenlabs = False
    used_cloned_voice = False
    total_scenes = len(script.scenes)

    with tempfile.TemporaryDirectory(prefix="aqlvoy_cartoon_") as tmp_dir:
        tmp_path = Path(tmp_dir)

        for idx, scene in enumerate(script.scenes):
            if progress_callback:
                voice_status = (
                    "klonlangan ovoz yozilmoqda"
                    if prefer_cloned_voice
                    else "qahramon ovozlari yozilmoqda"
                )
                progress_callback(
                    f"🎙 {idx + 1}/{total_scenes}-sahna: {voice_status}..."
                )
            scene_audio, audio_dur, el_used, clone_used = _synthesize_scene_audio(
                ffmpeg_exe=ffmpeg_exe,
                scene=scene,
                character_voices=script.character_voices,
                tmp_path=tmp_path,
                proxy_url=proxy_url,
                hf_token=hf_token,
                elevenlabs_api_key=elevenlabs_api_key,
                elevenlabs_voice_id=elevenlabs_voice_id,
                prefer_elevenlabs=prefer_elevenlabs,
                prefer_cloned_voice=prefer_cloned_voice,
            )
            if scene_audio is not None:
                used_tts = True
            if el_used:
                used_elevenlabs = True
            if clone_used:
                used_cloned_voice = True

            is_first = idx == 0
            is_last = idx == total_scenes - 1
            scene_duration = max(MIN_CARTOON_SCENE_DURATION, audio_dur + 0.55)
            if is_first:
                scene_duration += INTRO_HOLD_SECONDS
            if is_last:
                scene_duration += OUTRO_HOLD_SECONDS

            if progress_callback:
                progress_callback(
                    f"🎨 {idx + 1}/{total_scenes}-sahna: 3D multfilm rasmi chizilmoqda..."
                )
            scene_img = tmp_path / f"scene_img_{idx:03d}.png"
            generate_cartoon_scene_image(
                image_prompt=scene.image_prompt,
                output_path=scene_img,
                format_key=format_key,
                hf_token=hf_token,
                gemini_api_key=gemini_api_key,
                proxy_url=proxy_url,
            )

            if progress_callback:
                progress_callback(
                    f"🎥 {idx + 1}/{total_scenes}-sahna: qahramonlar harakatga keltirilmoqda..."
                )
            raw_ai_video = tmp_path / f"scene_raw_{idx:03d}.mp4"
            animate_scene_to_video(
                image_path=scene_img,
                motion_prompt=scene.motion_prompt,
                output_path=raw_ai_video,
                format_key=format_key,
                duration=min(6.0, scene_duration),
                hf_token=hf_token,
                proxy_url=proxy_url,
            )

            synced_clip = tmp_path / f"scene_synced_{idx:03d}.mp4"
            _sync_animated_clip(
                ffmpeg_exe=ffmpeg_exe,
                raw_video=raw_ai_video,
                output_clip=synced_clip,
                target_duration=scene_duration,
                size=target_size,
                audio_path=scene_audio,
                scene_image=scene_img,
                is_first=is_first,
                is_last=is_last,
            )
            clip_paths.append(synced_clip)
            total_duration += scene_duration

        if progress_callback:
            progress_callback("🎞 Sahnalarni birlashtirib, fon musiqasi qo'shilmoqda...")
        merged_video = tmp_path / "merged_no_bgm.mp4"
        _concat_clips(ffmpeg_exe, clip_paths, merged_video)

        used_music = False
        try:
            mix_background_music(
                ffmpeg_exe=ffmpeg_exe,
                video_path=merged_video,
                output_path=output_path,
                mood=script.mood,
                duration_seconds=total_duration,
            )
            used_music = True
        except Exception as exc:
            logger.warning("Fon musiqasi qo'shishda xato (musiqasiz davom etiladi): %s", exc)
            output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path.write_bytes(merged_video.read_bytes())

    if not output_path.exists() or output_path.stat().st_size == 0:
        raise MediaError("3D multfilm videosi yaratilmadi.")

    if output_path.stat().st_size > MAX_TELEGRAM_UPLOAD_BYTES:
        raise MediaError(
            "Yaratilgan multfilm hajmi 50 MB dan oshib ketdi. Qisqaroq ertak bilan urinib ko'ring."
        )

    return CartoonVideoResult(
        file_path=output_path,
        title=script.title,
        duration=max(1, int(round(total_duration))),
        scene_count=total_scenes,
        width=target_size[0],
        height=target_size[1],
        mood=script.mood,
        character_voices=dict(script.character_voices),
        used_ai=script.used_ai,
        used_tts=used_tts,
        used_music=used_music,
        used_elevenlabs=used_elevenlabs,
        used_cloned_voice=used_cloned_voice,
    )