from dataclasses import dataclass
import logging
from pathlib import Path
import re
import shutil
import subprocess

import imageio_ffmpeg
import yt_dlp

logger = logging.getLogger(__name__)

MAX_TELEGRAM_DOWNLOAD_BYTES = 20 * 1024 * 1024  # Telegram Bot API getFile limiti (20 MB)
MAX_TELEGRAM_UPLOAD_BYTES = 50 * 1024 * 1024  # Telegram Bot API yuklash limiti (50 MB)
MAX_VIDEO_NOTE_DURATION = 60  # Telegram dumaloq video maksimal davomiyligi (soniya)
VIDEO_NOTE_LENGTH = 480  # Kvadrat o'lcham (px)

INSTAGRAM_URL_RE = re.compile(
    r"https?://(?:www\.|m\.)?(?:instagram\.com|instagr\.am)/"
    r"(?:reel|reels|p|tv|stories|share)/[^\s<>\"']+",
    re.IGNORECASE,
)
DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")


class MediaError(Exception):
    """Foydalanuvchiga ko'rsatish mumkin bo'lgan media qayta ishlash xatosi."""


@dataclass(frozen=True)
class DownloadedVideo:
    """Yuklab olingan Instagram videosi ma'lumotlari."""

    file_path: Path
    title: str
    duration: int | None = None


@dataclass(frozen=True)
class VideoNoteResult:
    """Konvertatsiya qilingan dumaloq video natijasi."""

    file_path: Path
    duration: int | None
    length: int
    was_trimmed: bool = False


def extract_instagram_url(text: str | None) -> str | None:
    """Matn ichidan birinchi Instagram havolasini ajratib oladi."""
    if not text:
        return None
    match = INSTAGRAM_URL_RE.search(text)
    if not match:
        return None
    return match.group(0).rstrip(".,);!?")


def get_ffmpeg_executable() -> str:
    """Tizimdagi yoki imageio-ffmpeg ichidagi ffmpeg dasturini topadi."""
    system_ffmpeg = shutil.which("ffmpeg")
    if system_ffmpeg:
        return system_ffmpeg

    try:
        ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as exc:
        raise MediaError("FFmpeg topilmadi. Video konvertatsiyasi ishlamaydi.") from exc

    if not ffmpeg_exe or not Path(ffmpeg_exe).exists():
        raise MediaError("FFmpeg fayli topilmadi. Iltimos, imageio-ffmpeg ni tekshiring.")
    return ffmpeg_exe


def _parse_duration_seconds(ffmpeg_stderr: str) -> float | None:
    """FFmpeg stderr chiqishidan video davomiyligini (soniyada) ajratib oladi."""
    match = DURATION_RE.search(ffmpeg_stderr or "")
    if not match:
        return None
    hours, minutes, seconds = match.groups()
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def _find_downloaded_file(output_dir: Path, prepared_path: Path | None) -> Path | None:
    """Yuklab olingan video faylini papkadan topadi."""
    if prepared_path and prepared_path.exists() and prepared_path.is_file():
        return prepared_path
    if prepared_path:
        mp4_candidate = prepared_path.with_suffix(".mp4")
        if mp4_candidate.exists() and mp4_candidate.is_file():
            return mp4_candidate

    candidates = [
        p for p in output_dir.iterdir()
        if p.is_file() and not p.name.endswith(".part")
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda p: p.stat().st_size)


def download_instagram_video(
    url: str,
    output_dir: Path,
    cookies_file: str | None = None,
    proxy_url: str | None = None,
) -> DownloadedVideo:
    """Instagram havolasidan videoni yt-dlp yordamida yuklab oladi."""
    output_dir.mkdir(parents=True, exist_ok=True)
    ffmpeg_exe = get_ffmpeg_executable()

    ydl_opts: dict = {
        "format": "bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4]/bv*+ba/b",
        "merge_output_format": "mp4",
        "outtmpl": str(output_dir / "%(id)s.%(ext)s"),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "socket_timeout": 30,
        "max_filesize": MAX_TELEGRAM_UPLOAD_BYTES,
        "ffmpeg_location": ffmpeg_exe,
    }

    if proxy_url:
        ydl_opts["proxy"] = proxy_url

    if cookies_file:
        cookie_path = Path(cookies_file)
        if cookie_path.is_file():
            ydl_opts["cookiefile"] = str(cookie_path)
        else:
            logger.warning("Ko'rsatilgan cookies fayli topilmadi: %s", cookies_file)

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)
            if not info:
                raise MediaError("Instagram'dan video ma'lumotlarini olib bo'lmadi.")

            if "entries" in info and info["entries"]:
                entries = [entry for entry in info["entries"] if entry]
                if not entries:
                    raise MediaError("Ushbu havolada video topilmadi.")
                info = entries[0]

            prepared = Path(ydl.prepare_filename(info))
            file_path = _find_downloaded_file(output_dir, prepared)
    except MediaError:
        raise
    except yt_dlp.utils.DownloadError as exc:
        logger.warning("Instagram yuklash xatosi (%s): %s", url, exc)
        err_text = str(exc).lower()
        if "login" in err_text or "cookies" in err_text or "private" in err_text:
            raise MediaError(
                "Bu videoni yuklab bo'lmadi (akkaunt yopiq yoki Instagram avtorizatsiya talab qilmoqda)."
            ) from exc
        if "file is larger than max-filesize" in err_text:
            raise MediaError(
                "Video hajmi 50 MB dan katta bo'lgani uchun Telegram orqali yuborib bo'lmaydi."
            ) from exc
        raise MediaError(
            "Instagram videosini yuklab bo'lmadi. Havola to'g'riligini va post ochiq ekanligini tekshiring."
        ) from exc
    except Exception as exc:
        logger.exception("Instagram yuklashda kutilmagan xato: %s", url)
        raise MediaError("Videoni yuklashda kutilmagan xatolik yuz berdi.") from exc

    if not file_path or not file_path.exists():
        raise MediaError("Yuklab olingan video fayli topilmadi.")

    if file_path.stat().st_size > MAX_TELEGRAM_UPLOAD_BYTES:
        raise MediaError(
            "Video hajmi 50 MB dan katta bo'lgani uchun Telegram orqali yuborib bo'lmaydi."
        )

    title = str(info.get("title") or info.get("description") or "Instagram video").strip()
    if len(title) > 120:
        title = title[:117] + "..."

    raw_duration = info.get("duration")
    duration = int(round(raw_duration)) if isinstance(raw_duration, (int, float)) else None

    return DownloadedVideo(file_path=file_path, title=title, duration=duration)


def convert_to_video_note(
    input_path: Path,
    output_path: Path,
    max_duration: int = MAX_VIDEO_NOTE_DURATION,
    size: int = VIDEO_NOTE_LENGTH,
) -> VideoNoteResult:
    """Oddiy videoni Telegram dumaloq video (1:1 MP4, <=60s) formatiga o'tkazadi."""
    if not input_path.exists():
        raise MediaError("Kiruvchi video fayli topilmadi.")

    ffmpeg_exe = get_ffmpeg_executable()
    output_path.parent.mkdir(parents=True, exist_ok=True)

    video_filter = f"crop=min(iw\\,ih):min(iw\\,ih),scale={size}:{size},setsar=1"
    cmd = [
        ffmpeg_exe,
        "-y",
        "-i",
        str(input_path),
        "-t",
        str(max_duration),
        "-vf",
        video_filter,
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "26",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "96k",
        "-ac",
        "2",
        "-movflags",
        "+faststart",
        str(output_path),
    ]

    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        logger.error("FFmpeg xatosi (kod %s): %s", result.returncode, result.stderr[-1000:])
        raise MediaError("Videoni dumaloq formatga o'tkazishda xatolik yuz berdi.")

    if not output_path.exists() or output_path.stat().st_size == 0:
        raise MediaError("Dumaloq video fayli yaratilmadi.")

    if output_path.stat().st_size > MAX_TELEGRAM_UPLOAD_BYTES:
        raise MediaError(
            "Konvertatsiya qilingan video hajmi 50 MB dan oshib ketdi. Qisqaroq video yuboring."
        )

    raw_duration = _parse_duration_seconds(result.stderr)
    was_trimmed = bool(raw_duration is not None and raw_duration > max_duration)
    out_duration: int | None = None
    if raw_duration is not None:
        out_duration = max(1, min(max_duration, int(round(raw_duration))))

    return VideoNoteResult(
        file_path=output_path,
        duration=out_duration,
        length=size,
        was_trimmed=was_trimmed,
    )
