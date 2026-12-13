import logging
import math
from pathlib import Path
import struct
import subprocess
import tempfile
import wave

from services.media import MediaError, get_ffmpeg_executable

logger = logging.getLogger(__name__)

MUSIC_DIR = Path("assets/music")
SAMPLE_RATE = 22050

# Har bir ertak kayfiyati uchun musiqiy akkordlar va temp (Hz chastotalar)
MOOD_PATTERNS: dict[str, tuple[float, list[tuple[float, float, float]]]] = {
    # Yumshoq, sokin ertak (C major / Am arpeggio)
    "calm": (
        0.55,
        [
            (261.63, 329.63, 392.00),
            (220.00, 261.63, 329.63),
            (174.61, 220.00, 261.63),
            (196.00, 246.94, 392.00),
        ],
    ),
    # Sehrli ertak (Lydian/celesta uslubi)
    "magic": (
        0.48,
        [
            (293.66, 369.99, 440.00),
            (329.63, 392.00, 493.88),
            (261.63, 329.63, 493.88),
            (293.66, 369.99, 523.25),
        ],
    ),
    # Sarguzasht va harakatli (ritmik, jonli)
    "adventure": (
        0.34,
        [
            (220.00, 261.63, 329.63),
            (246.94, 293.66, 392.00),
            (261.63, 329.63, 392.00),
            (293.66, 349.23, 440.00),
        ],
    ),
    # Quvnoq, shodlik (yorqin G major)
    "happy": (
        0.38,
        [
            (392.00, 493.88, 587.33),
            (329.63, 392.00, 493.88),
            (261.63, 329.63, 392.00),
            (293.66, 369.99, 440.00),
        ],
    ),
    # Hayajonli / dramatik (yumshoq minor)
    "dramatic": (
        0.50,
        [
            (196.00, 233.08, 293.66),
            (174.61, 207.65, 261.63),
            (155.56, 196.00, 233.08),
            (146.83, 185.00, 220.00),
        ],
    ),
}


def _synthesize_music_wav(wav_path: Path, mood: str) -> None:
    """Berilgan kayfiyat uchun yumshoq musiqa qutisi (music-box/pad) halqasini WAV da yaratadi."""
    step_sec, chords = MOOD_PATTERNS.get(mood, MOOD_PATTERNS["magic"])
    notes: list[tuple[float, float]] = []
    # 4 ta akkord x 4 ta nota = 16 bosqichli uzluksiz halqa
    for chord in chords:
        notes.append((chord[0], chord[1]))
        notes.append((chord[1], chord[2]))
        notes.append((chord[2], chord[0] * 2.0))
        notes.append((chord[1], chord[0]))

    total_duration = len(notes) * step_sec
    total_samples = int(total_duration * SAMPLE_RATE)
    step_samples = max(1, int(step_sec * SAMPLE_RATE))

    samples = bytearray()
    for i in range(total_samples):
        note_idx = min(len(notes) - 1, i // step_samples)
        local_t = (i % step_samples) / SAMPLE_RATE
        f_main, f_harm = notes[note_idx]

        # Yumshoq attack/decay konverti
        attack = min(1.0, local_t / 0.04)
        decay = math.exp(-3.2 * local_t / max(0.2, step_sec))
        env = attack * decay

        # Asosiy ohang + iliq oktava garmonikasi + yumshoq pad
        val = (
            0.55 * math.sin(2.0 * math.pi * f_main * local_t)
            + 0.25 * math.sin(2.0 * math.pi * f_harm * local_t)
            + 0.12 * math.sin(2.0 * math.pi * (f_main * 0.5) * local_t)
        ) * env

        # Boshi va oxirini silliq tutashtiramiz (loop clicksiz bo'lishi uchun)
        t_global = i / SAMPLE_RATE
        edge_fade = 1.0
        if t_global < 0.06:
            edge_fade = t_global / 0.06
        elif total_duration - t_global < 0.06:
            edge_fade = max(0.0, (total_duration - t_global) / 0.06)

        pcm = max(-32767, min(32767, int(val * edge_fade * 14000)))
        samples.extend(struct.pack("<h", pcm))

    wav_path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(bytes(samples))


def ensure_mood_music(
    mood: str,
    music_dir: Path = MUSIC_DIR,
    ffmpeg_exe: str | None = None,
) -> Path:
    """Kayfiyatga mos MP3 fon musiqasini qaytaradi (yo'q bo'lsa yaratib saqlaydi)."""
    normalized = mood if mood in MOOD_PATTERNS else "magic"
    target_mp3 = music_dir / f"{normalized}.mp3"
    if target_mp3.exists() and target_mp3.stat().st_size > 0:
        return target_mp3

    exe = ffmpeg_exe or get_ffmpeg_executable()
    target_mp3.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="aqlvoy_music_") as tmp_dir:
        raw_wav = Path(tmp_dir) / f"{normalized}.wav"
        _synthesize_music_wav(raw_wav, normalized)
        cmd = [
            exe,
            "-y",
            "-i",
            str(raw_wav),
            "-af",
            "lowpass=f=1800,aecho=0.8:0.75:35:0.22,aresample=44100",
            "-ac",
            "2",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "128k",
            str(target_mp3),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if res.returncode != 0 or not target_mp3.exists() or target_mp3.stat().st_size == 0:
            logger.warning("Fon musiqasini yaratishda FFmpeg xatosi: %s", res.stderr[-500:])
            raise MediaError("Fon musiqasini tayyorlab bo'lmadi.")
    return target_mp3


def mix_background_music(
    ffmpeg_exe: str,
    video_path: Path,
    output_path: Path,
    mood: str,
    duration_seconds: float,
    music_dir: Path = MUSIC_DIR,
) -> Path:
    """Video ovozi ostiga ertak kayfiyatiga mos fon musiqasini yumshoq aralashtiradi."""
    music_path = ensure_mood_music(mood, music_dir=music_dir, ffmpeg_exe=ffmpeg_exe)
    fade_out_start = max(0.0, duration_seconds - 1.2)

    # Video oqimini qayta kodlamasdan (-c:v copy), ovozni musiqaga yumshoq qo'shamiz
    filter_complex = (
        f"[1:a]aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo,"
        f"volume=0.14,afade=t=in:st=0:d=0.8,afade=t=out:st={fade_out_start:.2f}:d=1.2[bgm];"
        f"[0:a]aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo[voice];"
        f"[bgm][voice]sidechaincompress=threshold=0.02:ratio=6:attack=30:release=350[ducked];"
        f"[voice][ducked]amix=inputs=2:duration=first:dropout_transition=2:normalize=0[outa]"
    )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ffmpeg_exe,
        "-y",
        "-i",
        str(video_path),
        "-stream_loop",
        "-1",
        "-i",
        str(music_path),
        "-filter_complex",
        filter_complex,
        "-map",
        "0:v:0",
        "-map",
        "[outa]",
        "-c:v",
        "copy",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-shortest",
        "-movflags",
        "+faststart",
        str(output_path),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if result.returncode != 0 or not output_path.exists() or output_path.stat().st_size == 0:
        logger.error("Musiqa aralashtirishda FFmpeg xatosi: %s", result.stderr[-1000:])
        raise MediaError("Videoga fon musiqasini qo'shishda xatolik yuz berdi.")
    return output_path
