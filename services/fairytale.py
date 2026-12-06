from dataclasses import dataclass
import json
import logging
from pathlib import Path
import re
import subprocess
import tempfile
from typing import Callable

import requests

from services.media import MAX_TELEGRAM_UPLOAD_BYTES, MediaError, get_ffmpeg_executable
from services.tts import get_audio_duration_seconds, synthesize_speech_direct

logger = logging.getLogger(__name__)

NARRATOR_SPEAKER = "Hikoyachi"
MAX_FAIRYTALE_SEGMENTS = 40

SPEECH_VERBS_RE = (
    r"(?:dedi|debdi|deya|deydi|aytibdi|aytdi|so['’`]?radi|so['’`]?rabdi|"
    r"javob\s+berdi|javob\s+beribdi|qichqirdi|qichqiribdi|shivirlabdi|"
    r"kulibdi|kuldi|yig['’`]?labdi|baqirdi|baqiribdi|xursand\s+bo['’`]?libdi)"
)

COLON_DIALOGUE_RE = re.compile(
    r"^\s*([A-ZА-ЯЎҚҒҲ][A-Za-zА-Яа-яЎўҚқҒғҲҳ'’`\-]{1,28})\s*:\s*(.+)$"
)

TRAILING_ATTR_RE = re.compile(
    rf"^(?:[—–\-«\"']\s*)?(.+?)[»\"']?\s*[,.!?…]*\s*[—–\-]+\s*"
    rf"(?:deb\s+)?{SPEECH_VERBS_RE}\s+([A-Za-zА-Яа-яЎўҚқҒғҲҳ'’`\-]+(?:\s+[A-Za-zА-Яа-яЎўҚқҒғҲҳ'’`\-]+)?)\s*[.!?…]*$",
    re.IGNORECASE,
)

TRAILING_ATTR_ALT_RE = re.compile(
    rf"^(?:[—–\-«\"']\s*)?(.+?)[»\"']?\s*[,.!?…]*\s*[—–\-]+\s*"
    rf"([A-ZА-ЯЎҚҒҲ][A-Za-zА-Яа-яЎўҚқҒғҲҳ'’`\-]+)\s+(?:deb\s+)?{SPEECH_VERBS_RE}\s*[.!?…]*$",
    re.IGNORECASE,
)

LEADING_ATTR_RE = re.compile(
    rf"^\s*([A-Za-zА-Яа-яЎўҚқҒғҲҳ'’`\-]+(?:\s+[A-Za-zА-Яа-яЎўҚқҒғҲҳ'’`\-]+)?)\s+"
    rf"(?:shunday\s+)?{SPEECH_VERBS_RE}\s*:\s*[—–\-«\"']?\s*(.+?)[»\"']?\s*$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class VoiceProfile:
    """Qahramon uchun Edge-TTS ovoz profili."""

    key: str
    label: str
    voice_name: str
    rate: str
    pitch: str


CHARACTER_VOICE_PROFILES: dict[str, VoiceProfile] = {
    "narrator": VoiceProfile(
        key="narrator",
        label="🎙 Hikoyachi (Sardor)",
        voice_name="uz-UZ-SardorNeural",
        rate="-4%",
        pitch="-2Hz",
    ),
    "female_young": VoiceProfile(
        key="female_young",
        label="👧 Yosh qiz / Malika",
        voice_name="uz-UZ-MadinaNeural",
        rate="+4%",
        pitch="+18Hz",
    ),
    "female_warm": VoiceProfile(
        key="female_warm",
        label="👩 Ayol / Ona",
        voice_name="uz-UZ-MadinaNeural",
        rate="+0%",
        pitch="+4Hz",
    ),
    "female_elder": VoiceProfile(
        key="female_elder",
        label="👵 Kampir / Momo",
        voice_name="uz-UZ-MadinaNeural",
        rate="-10%",
        pitch="-16Hz",
    ),
    "male_young": VoiceProfile(
        key="male_young",
        label="🧑 Yigit / Shahzoda",
        voice_name="uz-UZ-SardorNeural",
        rate="+5%",
        pitch="+14Hz",
    ),
    "male_deep": VoiceProfile(
        key="male_deep",
        label="🐺 Yo'g'on ovoz (Bo'ri/Dev)",
        voice_name="uz-UZ-SardorNeural",
        rate="-10%",
        pitch="-22Hz",
    ),
    "playful": VoiceProfile(
        key="playful",
        label="🦊 Sho'x ovoz (Tulki/Quyon)",
        voice_name="uz-UZ-MadinaNeural",
        rate="+10%",
        pitch="+26Hz",
    ),
    "wise_elder": VoiceProfile(
        key="wise_elder",
        label="👴 Chol / Donishmand",
        voice_name="uz-UZ-SardorNeural",
        rate="-12%",
        pitch="-12Hz",
    ),
}

PROFILE_CYCLE_ORDER: tuple[str, ...] = tuple(CHARACTER_VOICE_PROFILES.keys())

ROLE_KEYWORDS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("kampir", "momo", "buvi", "yalmog", "enaga"), "female_elder"),
    (("chol", "bobo", "ota", "boboy", "donishmand", "ustoz", "podshoh", "shoh"), "wise_elder"),
    (("bo'ri", "bori", "ayiq", "dev", "sher", "ajdar", "yo'lbars", "qaroqchi"), "male_deep"),
    (("tulki", "quyon", "qush", "bulbul", "xo'roz", "olmaxon", "bola", "kuchuk", "mushuk"), "playful"),
    (("zumrad", "malika", "qiz", "pari", "oygul", "gul", "shirin", "layli"), "female_young"),
    (("qimmat", "ona", "oyi", "opa", "xola", "ayol", "malikasi"), "female_warm"),
    (("shahzoda", "yigit", "botir", "ali", "farhod", "tohir", "shogird", "akar", "uka"), "male_young"),
)

KNOWN_CHARACTER_WORDS = {
    "zumrad",
    "qimmat",
    "kampir",
    "chol",
    "bo'ri",
    "bori",
    "tulki",
    "ayiq",
    "quyon",
    "sher",
    "malika",
    "shahzoda",
    "podshoh",
    "dev",
    "sehrgar",
    "baliqchi",
    "bulbul",
    "xo'roz",
    "ona",
    "ota",
    "qiz",
    "bola",
    "yigit",
    "ustoz",
    "shogird",
}


@dataclass(frozen=True)
class FairytaleSegment:
    """Ertakning bitta nutq bo'lagi (qahramon + matn)."""

    speaker: str
    text: str


@dataclass(frozen=True)
class FairytaleAnalysis:
    """Ertak tahlili: sarlavha, bo'laklar va qahramonlar ovoz xaritasi."""

    title: str
    segments: list[FairytaleSegment]
    character_voices: dict[str, str]
    used_ai: bool = False


@dataclass(frozen=True)
class AudioFairytaleResult:
    """Yaratilgan ovozli ertak natijasi."""

    file_path: Path
    title: str
    duration: int
    segment_count: int
    character_voices: dict[str, str]
    used_ai: bool = False


def _normalize_speaker_name(raw_name: str) -> str:
    cleaned = re.sub(r"[^A-Za-zА-Яа-яЎўҚқҒғҲҳ'’`\- ]", "", raw_name or "").strip()
    if not cleaned:
        return NARRATOR_SPEAKER

    words = cleaned.split()
    # "yovuz kampir" kabi 2 so'zli nomlarda ma'lum qahramon so'zini ajratib olamiz
    if len(words) > 1:
        for w in reversed(words):
            if w.lower() in KNOWN_CHARACTER_WORDS:
                cleaned = w
                break
        else:
            cleaned = words[-1]

    lower = cleaned.lower()
    if lower in ("muallif", "hikoyachi", "narrator", "author"):
        return NARRATOR_SPEAKER
    return cleaned[0].upper() + cleaned[1:]


def _guess_profile_for_speaker(speaker: str, used_profiles: set[str]) -> str:
    if speaker == NARRATOR_SPEAKER:
        return "narrator"

    lower = speaker.lower()
    for keywords, profile_key in ROLE_KEYWORDS:
        if any(kw in lower for kw in keywords):
            if profile_key not in used_profiles:
                return profile_key

    # Agar asosiy mos profil band bo'lsa yoki nom noma'lum bo'lsa, bo'sh profildan tanlaymiz
    fallback_order = [
        "female_young",
        "male_young",
        "playful",
        "female_elder",
        "male_deep",
        "female_warm",
        "wise_elder",
    ]
    for candidate in fallback_order:
        if candidate not in used_profiles:
            return candidate
    return fallback_order[len(used_profiles) % len(fallback_order)]


def assign_character_voices(speakers: list[str]) -> dict[str, str]:
    """Har bir aniqlangan qahramonga takrorlanmaydigan alohida ovoz profili biriktiradi."""
    mapping: dict[str, str] = {}
    used_profiles: set[str] = set()

    for speaker in speakers:
        if speaker in mapping:
            continue
        profile_key = _guess_profile_for_speaker(speaker, used_profiles)
        mapping[speaker] = profile_key
        if speaker != NARRATOR_SPEAKER:
            used_profiles.add(profile_key)

    return mapping


def _extract_title(text: str) -> tuple[str, bool]:
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    if not lines:
        return "Aqlvoy ertagi", False
    first = lines[0]
    is_heading = (
        len(lines) > 1
        and len(first) <= 60
        and ":" not in first
        and not first.startswith(("—", "–", "-", "«", '"'))
        and not TRAILING_ATTR_RE.match(first)
        and not TRAILING_ATTR_ALT_RE.match(first)
        and not LEADING_ATTR_RE.match(first)
    )
    if is_heading:
        return first.rstrip(".,!?"), True
    words = first.split()[:5]
    snippet = " ".join(words).rstrip(".,!?:;")
    return (f"{snippet}..." if len(first.split()) > 5 else (snippet or "Aqlvoy ertagi")), False


def _parse_line_segments(line: str) -> list[FairytaleSegment]:
    stripped = line.strip()
    if not stripped:
        return []

    # 1) "Zumrad: — Salom!" ko'rinishidagi skript satri
    colon_match = COLON_DIALOGUE_RE.match(stripped)
    if colon_match:
        speaker = _normalize_speaker_name(colon_match.group(1))
        speech = colon_match.group(2).lstrip("—–- ").strip()
        if speech:
            return [FairytaleSegment(speaker=speaker, text=speech)]

    # 2) "— Matn, — dedi Tulki." ko'rinishidagi dialog
    trailing_match = TRAILING_ATTR_RE.match(stripped)
    if trailing_match:
        speech = trailing_match.group(1).strip("«»\"' ")
        speaker = _normalize_speaker_name(trailing_match.group(2))
        if speech:
            return [FairytaleSegment(speaker=speaker, text=speech)]

    trailing_alt = TRAILING_ATTR_ALT_RE.match(stripped)
    if trailing_alt:
        speech = trailing_alt.group(1).strip("«»\"' ")
        speaker = _normalize_speaker_name(trailing_alt.group(2))
        if speech:
            return [FairytaleSegment(speaker=speaker, text=speech)]

    # 3) "Kampir aytdi: «Matn»" ko'rinishidagi dialog
    leading_match = LEADING_ATTR_RE.match(stripped)
    if leading_match:
        speaker = _normalize_speaker_name(leading_match.group(1))
        speech = leading_match.group(2).strip("«»\"' ")
        if speech:
            return [FairytaleSegment(speaker=speaker, text=speech)]

    # 4) Oddiy hikoya matni
    return [FairytaleSegment(speaker=NARRATOR_SPEAKER, text=stripped)]


def _analyze_locally(story_text: str) -> FairytaleAnalysis:
    title, has_heading = _extract_title(story_text)
    raw_lines = [ln.strip() for ln in story_text.splitlines() if ln.strip()]

    body_lines = raw_lines[1:] if has_heading else raw_lines

    segments: list[FairytaleSegment] = []
    for line in body_lines:
        parsed = _parse_line_segments(line)
        for seg in parsed:
            if segments and segments[-1].speaker == seg.speaker and len(segments[-1].text) < 220:
                segments[-1] = FairytaleSegment(
                    speaker=seg.speaker,
                    text=f"{segments[-1].text} {seg.text}",
                )
            else:
                segments.append(seg)

    if not segments:
        segments = [FairytaleSegment(speaker=NARRATOR_SPEAKER, text=story_text.strip())]

    segments = segments[:MAX_FAIRYTALE_SEGMENTS]
    unique_speakers = list(dict.fromkeys(seg.speaker for seg in segments))
    character_voices = assign_character_voices(unique_speakers)
    return FairytaleAnalysis(
        title=title,
        segments=segments,
        character_voices=character_voices,
        used_ai=False,
    )


def _analyze_with_gemini(
    story_text: str,
    api_key: str,
    proxy_url: str | None = None,
) -> FairytaleAnalysis | None:
    prompt = (
        "Siz ertaklar bo'yicha ovoz rejissyorisiz. Quyidagi ertak matnidagi barcha qahramonlarni "
        "va muallif (Hikoyachi) nutqini ajratib bering.\n"
        f"Mavjud ovoz profillari: {', '.join(CHARACTER_VOICE_PROFILES.keys())}.\n"
        "Javobni faqat JSON obyekt shaklida qaytaring:\n"
        '- "title": ertak nomi (o\'zbek tilida)\n'
        '- "characters": {"Qahramon nomi": "profil_kaliti"} (masalan {"Hikoyachi": "narrator", "Zumrad": "female_young"})\n'
        '- "segments": [{"speaker": "Qahramon nomi", "text": "matn"}] (tartib bilan, matnni saqlab)\n\n'
        f"Ertak:\n{story_text}"
    )

    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"gemini-3.5-flash-lite:generateContent?key={api_key}"
    )
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json"},
    }
    proxies = {"http": proxy_url, "https": proxy_url} if proxy_url else None

    try:
        resp = requests.post(url, json=payload, timeout=30, proxies=proxies)
        if resp.status_code != 200:
            logger.warning("Gemini ertak tahlili xatosi (%s): %s", resp.status_code, resp.text[:250])
            return None
        data = resp.json()
        raw = data["candidates"][0]["content"]["parts"][0]["text"]
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            return None

        raw_segments = parsed.get("segments") or []
        segments: list[FairytaleSegment] = []
        for item in raw_segments[:MAX_FAIRYTALE_SEGMENTS]:
            if not isinstance(item, dict):
                continue
            speaker = _normalize_speaker_name(str(item.get("speaker") or NARRATOR_SPEAKER))
            seg_text = str(item.get("text") or "").strip()
            if seg_text:
                segments.append(FairytaleSegment(speaker=speaker, text=seg_text))

        if not segments:
            return None

        unique_speakers = list(dict.fromkeys(seg.speaker for seg in segments))
        default_voices = assign_character_voices(unique_speakers)
        ai_chars = parsed.get("characters") or {}
        if isinstance(ai_chars, dict):
            for raw_sp, raw_prof in ai_chars.items():
                sp = _normalize_speaker_name(str(raw_sp))
                if sp in default_voices and str(raw_prof) in CHARACTER_VOICE_PROFILES:
                    default_voices[sp] = str(raw_prof)

        title = str(parsed.get("title") or "").strip() or _extract_title(story_text)[0]
        return FairytaleAnalysis(
            title=title[:80],
            segments=segments,
            character_voices=default_voices,
            used_ai=True,
        )
    except Exception as exc:
        logger.warning("Gemini ertak tahlilida xato: %s", exc)
        return None


def analyze_fairytale(
    story_text: str,
    gemini_api_key: str | None = None,
    proxy_url: str | None = None,
) -> FairytaleAnalysis:
    """Ertak matnini tahlil qilib, qahramonlar va ovoz xaritasini aniqlaydi."""
    cleaned = (story_text or "").strip()
    if len(cleaned) < 5:
        raise MediaError("Ertak matni juda qisqa. Kamida bir nechta so'zdan iborat ertak yuboring.")

    if gemini_api_key:
        ai_result = _analyze_with_gemini(cleaned, api_key=gemini_api_key, proxy_url=proxy_url)
        if ai_result is not None:
            return ai_result

    return _analyze_locally(cleaned)


def cycle_character_voice(current_profile_key: str) -> str:
    """Qahramon uchun keyingi ovoz profiliga o'tkazadi."""
    if current_profile_key not in PROFILE_CYCLE_ORDER:
        return PROFILE_CYCLE_ORDER[0]
    idx = PROFILE_CYCLE_ORDER.index(current_profile_key)
    return PROFILE_CYCLE_ORDER[(idx + 1) % len(PROFILE_CYCLE_ORDER)]


def _merge_audio_segments(ffmpeg_exe: str, segment_paths: list[Path], output_path: Path) -> None:
    """Barcha qahramon ovoz bo'laklarini 0.35s pauza bilan bitta MP3 faylga birlashtiradi."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    cmd: list[str] = [ffmpeg_exe, "-y"]
    filter_parts: list[str] = []
    concat_inputs: list[str] = []

    for idx, seg_path in enumerate(segment_paths):
        cmd.extend(["-i", str(seg_path)])
        pad_filter = "apad=pad_dur=0.35," if idx < len(segment_paths) - 1 else ""
        filter_parts.append(
            f"[{idx}:a]{pad_filter}aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo[a{idx}]"
        )
        concat_inputs.append(f"[a{idx}]")

    filter_complex = ";".join(filter_parts) + f";{''.join(concat_inputs)}concat=n={len(segment_paths)}:v=0:a=1[outa]"
    cmd.extend(
        [
            "-filter_complex",
            filter_complex,
            "-map",
            "[outa]",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "128k",
            str(output_path),
        ]
    )

    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if result.returncode != 0 or not output_path.exists() or output_path.stat().st_size == 0:
        logger.error("Ovozli ertakni birlashtirishda FFmpeg xatosi: %s", result.stderr[-1000:])
        raise MediaError("Ovozli ertak audiosini birlashtirishda xatolik yuz berdi.")


def create_audio_fairytale(
    analysis: FairytaleAnalysis,
    output_path: Path,
    proxy_url: str | None = None,
    progress_callback: Callable[[str], None] | None = None,
) -> AudioFairytaleResult:
    """Har bir qahramon uchun alohida ovoz yaratib, tayyor MP3 ovozli ertak yig'adi."""
    if not analysis.segments:
        raise MediaError("Ertak bo'laklari topilmadi.")

    ffmpeg_exe = get_ffmpeg_executable()
    segment_files: list[Path] = []

    with tempfile.TemporaryDirectory(prefix="aqlvoy_ertak_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        total = len(analysis.segments)

        for idx, segment in enumerate(analysis.segments):
            if progress_callback:
                progress_callback(f"🎙 {idx + 1}/{total}: {segment.speaker} ovozi yozilmoqda...")

            profile_key = analysis.character_voices.get(segment.speaker, "narrator")
            profile = CHARACTER_VOICE_PROFILES.get(
                profile_key, CHARACTER_VOICE_PROFILES["narrator"]
            )
            seg_mp3 = tmp_path / f"seg_{idx:03d}.mp3"
            dur = synthesize_speech_direct(
                text=segment.text,
                output_path=seg_mp3,
                voice_name=profile.voice_name,
                rate=profile.rate,
                pitch=profile.pitch,
                proxy_url=proxy_url,
            )
            if dur is not None and seg_mp3.exists() and seg_mp3.stat().st_size > 0:
                segment_files.append(seg_mp3)

        if not segment_files:
            raise MediaError(
                "Ertak uchun ovoz yaratib bo'lmadi. Internet aloqasi yoki TTS xizmatini tekshiring."
            )

        if progress_callback:
            progress_callback("🎧 Qahramon ovozlari bitta ertakka birlashtirilmoqda...")
        _merge_audio_segments(ffmpeg_exe, segment_files, output_path)

    if output_path.stat().st_size > MAX_TELEGRAM_UPLOAD_BYTES:
        raise MediaError("Ovozli ertak fayli 50 MB dan oshib ketdi. Qisqaroq ertak yuboring.")

    duration = get_audio_duration_seconds(output_path)
    return AudioFairytaleResult(
        file_path=output_path,
        title=analysis.title,
        duration=max(1, int(round(duration))) if duration else max(1, len(segment_files) * 3),
        segment_count=len(segment_files),
        character_voices=dict(analysis.character_voices),
        used_ai=analysis.used_ai,
    )
