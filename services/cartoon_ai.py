from dataclasses import dataclass
import json
import logging
import re

import requests

from services.fairytale import (
    CHARACTER_VOICE_PROFILES,
    NARRATOR_SPEAKER,
    _analyze_locally,
    _normalize_speaker_name,
    assign_character_voices,
)
from services.media import MediaError
from services.story_ai import split_story_into_scenes

logger = logging.getLogger(__name__)

GEMINI_CARTOON_MODEL = "gemini-3.5-flash-lite"
DEFAULT_CARTOON_MAX_SCENES = 5
ALLOWED_MOODS = ("calm", "magic", "adventure", "happy", "dramatic")

ANATOMY_SAFETY_CLAUSE = (
    "single head per character, separated bodies, no duplicate heads, "
    "no merged limbs, clean 3D animation render"
)

STYLE_IMAGE_SUFFIX = (
    "3D Pixar and Disney style animated cartoon film still, expressive charming characters, "
    f"{ANATOMY_SAFETY_CLAUSE}, "
    "cinematic storybook lighting, rich textures, vibrant colors, no text, no subtitles, "
    "no speech bubbles, no watermark"
)
STYLE_MOTION_SUFFIX = (
    "smooth 3D animated cartoon movie motion, characters walking, running, gesturing and "
    "speaking expressively with natural body movement, lively facial animation, "
    f"{ANATOMY_SAFETY_CLAUSE}, no text, no subtitles"
)

LOCAL_CHARACTER_VISUALS: dict[str, str] = {
    "zumrad": "cute 8-year-old Uzbek girl with dark braids, red floral embroidered vest and warm smile",
    "qimmat": "young girl with dark hair and bright green dress, expressive face",
    "kampir": "kind elderly grandmother with white headscarf and traditional patterned robe",
    "chol": "friendly elderly grandfather with white beard, skullcap and warm coat",
    "bo'ri": "stylized 3D cartoon gray wolf with big expressive eyes and fluffy tail",
    "bori": "stylized 3D cartoon gray wolf with big expressive eyes and fluffy tail",
    "tulki": "clever orange 3D cartoon fox with fluffy white-tipped tail and bright eyes",
    "quyon": "adorable white and cream 3D cartoon rabbit with long floppy ears",
    "ayiq": "big friendly brown 3D cartoon bear with soft fur",
    "sher": "noble golden 3D cartoon lion with fluffy mane",
    "malika": "graceful young 3D cartoon princess in shimmering turquoise gown",
    "shahzoda": "brave young 3D cartoon prince in royal blue embroidered tunic",
    "podshoh": "wise king with golden crown and velvet cape in 3D cartoon style",
    "baliq": "glowing magical golden fish in sparkling blue water, 3D cartoon style",
    "bulbul": "colorful little songbird in 3D cartoon style",
    "xo'roz": "brightly feathered 3D cartoon rooster with red comb",
}


@dataclass(frozen=True)
class CartoonDialogueLine:
    """3D multfilm sahnasidagi bitta nutq bo'lagi."""

    speaker: str
    text: str


@dataclass(frozen=True)
class CartoonScene:
    """3D multfilmning bitta harakatli sahnasi."""

    index: int
    lines: list[CartoonDialogueLine]
    image_prompt: str
    motion_prompt: str
    mood: str = "magic"

    @property
    def full_text(self) -> str:
        return " ".join(line.text for line in self.lines if line.text).strip()


@dataclass(frozen=True)
class CartoonScript:
    """Ertak asosida yaratilgan to'liq 3D multfilm ssenariysi."""

    title: str
    mood: str
    character_sheets: dict[str, str]
    character_voices: dict[str, str]
    scenes: list[CartoonScene]
    used_ai: bool = False


def _sanitize_mood(raw_mood: str | None) -> str:
    cleaned = (raw_mood or "").strip().lower()
    if cleaned in ALLOWED_MOODS:
        return cleaned
    for allowed in ALLOWED_MOODS:
        if allowed in cleaned:
            return allowed
    return "magic"


def _build_full_image_prompt(
    scene_prompt: str,
    character_sheets: dict[str, str],
) -> str:
    base = re.sub(r"\s+", " ", (scene_prompt or "").strip())
    lower_base = base.lower()
    mentioned_chars = [
        char_name
        for char_name in character_sheets
        if char_name != NARRATOR_SPEAKER and char_name.lower() in lower_base
    ]
    missing_sheets: list[str] = []
    for char_name, desc in character_sheets.items():
        if char_name == NARRATOR_SPEAKER or not desc:
            continue
        desc_head = desc.split(",")[0].strip().lower()
        if desc_head and desc_head in lower_base:
            continue
        if char_name.lower() in lower_base or not mentioned_chars:
            missing_sheets.append(f"{char_name} ({desc})")

    if not mentioned_chars:
        missing_sheets = missing_sheets[:2]

    char_count = len(mentioned_chars) if mentioned_chars else len(missing_sheets)
    parts = [base] if base else ["Enchanted fairy tale forest clearing in sunlight"]
    if char_count == 1:
        parts.append("only 1 single character alone in frame")
    elif char_count > 1:
        parts.append(
            f"exactly {char_count} distinct separated characters standing apart with clear space between them"
        )
    if missing_sheets:
        parts.append("Characters appearance: " + "; ".join(missing_sheets[:3]))
    if "no text" not in lower_base:
        parts.append(STYLE_IMAGE_SUFFIX)
    elif "single head per character" not in lower_base:
        parts.append(ANATOMY_SAFETY_CLAUSE)
    return ", ".join(parts)


def _build_full_motion_prompt(motion_prompt: str) -> str:
    base = re.sub(r"\s+", " ", (motion_prompt or "").strip())
    if not base:
        base = "Characters move naturally, walking and talking expressively with lively gestures"
    lower_base = base.lower()
    if "no text" not in lower_base:
        return f"{base}, {STYLE_MOTION_SUFFIX}"
    if "single head per character" not in lower_base:
        return f"{base}, {ANATOMY_SAFETY_CLAUSE}"
    return base


def _local_character_sheets(speakers: list[str]) -> dict[str, str]:
    sheets: dict[str, str] = {}
    for speaker in speakers:
        if speaker == NARRATOR_SPEAKER:
            continue
        lower = speaker.lower()
        matched = next(
            (desc for kw, desc in LOCAL_CHARACTER_VISUALS.items() if kw in lower),
            f"charming 3D cartoon fairy tale character named {speaker} with expressive face",
        )
        sheets[speaker] = matched
    return sheets


def _build_local_cartoon_script(
    story_text: str,
    max_scenes: int = DEFAULT_CARTOON_MAX_SCENES,
) -> CartoonScript:
    """Gemini bo'lmaganda mahalliy tahlil asosida 3D multfilm ssenariysini tuzadi."""
    fairytale = _analyze_locally(story_text)
    sheets = _local_character_sheets(list(fairytale.character_voices.keys()))

    # Har bir sahnaga 1-2 nutq bo'lagi to'g'ri keladigan qilib guruhlaymiz
    segments = fairytale.segments
    if len(segments) <= max_scenes:
        grouped = [[seg] for seg in segments]
    else:
        # Matnni max_scenes gacha sahnaga bir tekis bo'lamiz
        chunk_size = max(1, (len(segments) + max_scenes - 1) // max_scenes)
        grouped = [segments[i : i + chunk_size] for i in range(0, len(segments), chunk_size)]
        if len(grouped) > max_scenes:
            scenes_raw = split_story_into_scenes(story_text, max_scenes=max_scenes)
            grouped = [
                [
                    _analyze_locally(sc.text).segments[0]
                    if _analyze_locally(sc.text).segments
                    else fairytale.segments[0]
                ]
                for sc in scenes_raw
            ]

    scenes: list[CartoonScene] = []
    for idx, group in enumerate(grouped[:max_scenes]):
        lines = [CartoonDialogueLine(speaker=seg.speaker, text=seg.text) for seg in group]
        active_chars = [
            f"{ln.speaker} ({sheets[ln.speaker]})"
            for ln in lines
            if ln.speaker in sheets
        ]
        if not active_chars and sheets:
            first_char = next(iter(sheets))
            active_chars = [f"{first_char} ({sheets[first_char]})"]

        char_desc = "; ".join(dict.fromkeys(active_chars)) or "cute 3D cartoon fairy tale hero"
        has_dialogue = any(ln.speaker != NARRATOR_SPEAKER for ln in lines)
        action_verb = (
            "talking expressively, gesturing with hands, walking and reacting happily"
            if has_dialogue
            else "walking and running cheerfully through an enchanted fairy tale world"
        )
        img_prompt = _build_full_image_prompt(
            f"Scene {idx + 1} of fairy tale '{fairytale.title}', {char_desc}, colorful storybook setting",
            sheets,
        )
        mot_prompt = _build_full_motion_prompt(
            f"{char_desc} {action_verb}, dynamic camera gently tracking the movement"
        )
        scenes.append(
            CartoonScene(
                index=idx,
                lines=lines,
                image_prompt=img_prompt,
                motion_prompt=mot_prompt,
                mood="magic",
            )
        )

    return CartoonScript(
        title=fairytale.title,
        mood="magic",
        character_sheets=sheets,
        character_voices=dict(fairytale.character_voices),
        scenes=scenes,
        used_ai=False,
    )


def _generate_script_with_gemini(
    story_text: str,
    api_key: str,
    max_scenes: int = DEFAULT_CARTOON_MAX_SCENES,
    proxy_url: str | None = None,
) -> CartoonScript | None:
    prompt = (
        "Siz 3D Pixar uslubidagi multfilm ssenariy muallifi va rejissyorisiz. "
        "Foydalanuvchi o'zbek tilida ertak yoki ertak g'oyasini beradi.\n"
        f"Uni 3 dan {max_scenes} tagacha qisqa, dinamik 3D multfilm sahnalariga ajrating.\n"
        "MUHIM QOIDALAR:\n"
        "1. Har bir sahnadagi o'zbekcha nutq qisqa va jonli bo'lsin (1-2 gap, jami ~8-18 so'z), chunki har bir sahna ~4-6 soniya davom etadi.\n"
        "2. Videoda HECH QANDAY subtitr yoki yozuv bo'lmasligi kerak — rasm promptlarida ham matn bo'lmasin.\n"
        "3. Qahramonlar har bir sahnada bir xil ko'rinishda bo'lishi uchun 'character_sheets' bo'limida har bir qahramonning aniq inglizcha 3D tashqi ko'rinishini yozing.\n"
        "4. 'motion_prompt' da qahramonlarning aniq harakatini yozing (masalan: walking along the path, running fast, talking with hand gestures, jumping joyfully, turning head).\n"
        f"5. Mavjud ovoz profillari: {', '.join(CHARACTER_VOICE_PROFILES.keys())}.\n"
        f"6. Musiqa kayfiyati ('mood'): {', '.join(ALLOWED_MOODS)}.\n"
        "7. Anatomiya va kadr tozaligi: har bir sahnada iloji boricha 1 ta asosiy qahramon (only 1 single character) yoki aniq ajratilgan 2 ta personaj (masalan, 'exactly 2 separated characters standing apart') bo'lsin; image_prompt va motion_prompt da 'single head per character, separated bodies, no duplicate heads, no merged limbs, clean 3D animation render' shartlari bo'lsin.\n\n"
        "Faqat JSON obyekt qaytaring:\n"
        "{\n"
        '  "title": "Ertak nomi (o\'zbek tilida)",\n'
        '  "mood": "magic",\n'
        '  "character_sheets": {"Qahramon": "consistent English 3D Pixar appearance description"},\n'
        '  "characters": {"Hikoyachi": "narrator", "Qahramon": "profil_kaliti"},\n'
        '  "scenes": [\n'
        "    {\n"
        '      "mood": "happy",\n'
        '      "image_prompt": "Detailed English 3D Pixar animated frame description using the character sheet appearance, no text",\n'
        '      "motion_prompt": "Detailed English character action and camera movement (walking, running, talking, gesturing)",\n'
        '      "lines": [{"speaker": "Hikoyachi or Qahramon", "text": "O\'zbekcha qisqa matn"}]\n'
        "    }\n"
        "  ]\n"
        "}\n\n"
        f"Ertak:\n{story_text}"
    )

    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"{GEMINI_CARTOON_MODEL}:generateContent?key={api_key}"
    )
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json"},
    }
    proxies = {"http": proxy_url, "https": proxy_url} if proxy_url else None

    try:
        resp = requests.post(url, json=payload, timeout=35, proxies=proxies)
        if resp.status_code != 200:
            logger.warning(
                "Gemini 3D multfilm ssenariysi xatosi (%s): %s",
                resp.status_code,
                resp.text[:250],
            )
            return None

        data = resp.json()
        raw_text = data["candidates"][0]["content"]["parts"][0]["text"]
        parsed = json.loads(raw_text)
        if not isinstance(parsed, dict):
            return None

        raw_sheets = parsed.get("character_sheets") or {}
        character_sheets: dict[str, str] = {}
        if isinstance(raw_sheets, dict):
            for raw_name, raw_desc in raw_sheets.items():
                name = _normalize_speaker_name(str(raw_name))
                desc = str(raw_desc or "").strip()
                if name != NARRATOR_SPEAKER and desc:
                    character_sheets[name] = desc

        raw_scenes = parsed.get("scenes") or []
        scenes: list[CartoonScene] = []
        all_speakers: list[str] = []

        for idx, item in enumerate(raw_scenes[:max_scenes]):
            if not isinstance(item, dict):
                continue
            raw_lines = item.get("lines") or []
            lines: list[CartoonDialogueLine] = []
            if isinstance(raw_lines, list):
                for raw_ln in raw_lines:
                    if not isinstance(raw_ln, dict):
                        continue
                    sp = _normalize_speaker_name(str(raw_ln.get("speaker") or NARRATOR_SPEAKER))
                    txt = str(raw_ln.get("text") or "").strip()
                    if txt:
                        lines.append(CartoonDialogueLine(speaker=sp, text=txt))
                        if sp not in all_speakers:
                            all_speakers.append(sp)

            if not lines:
                fallback_txt = str(item.get("text") or "").strip()
                if fallback_txt:
                    lines.append(CartoonDialogueLine(speaker=NARRATOR_SPEAKER, text=fallback_txt))
                    if NARRATOR_SPEAKER not in all_speakers:
                        all_speakers.append(NARRATOR_SPEAKER)

            if not lines:
                continue

            img_prompt = _build_full_image_prompt(
                str(item.get("image_prompt") or ""),
                character_sheets,
            )
            mot_prompt = _build_full_motion_prompt(str(item.get("motion_prompt") or ""))
            scene_mood = _sanitize_mood(str(item.get("mood") or parsed.get("mood") or "magic"))
            scenes.append(
                CartoonScene(
                    index=len(scenes),
                    lines=lines,
                    image_prompt=img_prompt,
                    motion_prompt=mot_prompt,
                    mood=scene_mood,
                )
            )

        if not scenes:
            return None

        character_voices = assign_character_voices(all_speakers or [NARRATOR_SPEAKER])
        ai_chars = parsed.get("characters") or {}
        if isinstance(ai_chars, dict):
            for raw_sp, raw_prof in ai_chars.items():
                sp = _normalize_speaker_name(str(raw_sp))
                if sp in character_voices and str(raw_prof) in CHARACTER_VOICE_PROFILES:
                    character_voices[sp] = str(raw_prof)

        title = str(parsed.get("title") or "").strip() or "Aqlvoy 3D Multfilm"
        overall_mood = _sanitize_mood(str(parsed.get("mood") or scenes[0].mood))
        return CartoonScript(
            title=title[:80],
            mood=overall_mood,
            character_sheets=character_sheets,
            character_voices=character_voices,
            scenes=scenes,
            used_ai=True,
        )
    except Exception as exc:
        logger.warning("Gemini 3D multfilm ssenariy xatosi: %s", exc)
        return None


def build_cartoon_script(
    story_text: str,
    gemini_api_key: str | None = None,
    max_scenes: int = DEFAULT_CARTOON_MAX_SCENES,
    proxy_url: str | None = None,
) -> CartoonScript:
    """O'zbekcha ertak matnidan 3D multfilm ssenariysi va harakat promptlarini yaratadi."""
    cleaned = (story_text or "").strip()
    if len(cleaned) < 5:
        raise MediaError("Ertak matni juda qisqa. Kamida bir nechta so'zdan iborat ertak yuboring.")

    if gemini_api_key:
        ai_script = _generate_script_with_gemini(
            cleaned,
            api_key=gemini_api_key,
            max_scenes=max_scenes,
            proxy_url=proxy_url,
        )
        if ai_script is not None:
            return ai_script

    return _build_local_cartoon_script(cleaned, max_scenes=max_scenes)
