import base64
from dataclasses import dataclass
import json
import logging
from pathlib import Path
import re

import requests

logger = logging.getLogger(__name__)

SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?…])\s+")
MAX_WORDS_PER_SCENE = 28
DEFAULT_MAX_SCENES = 8


@dataclass(frozen=True)
class StoryScene:
    """Hikoya videosining bitta sahnasi."""

    text: str
    image_prompt: str = ""


def _chunk_paragraph(paragraph: str, max_words: int = MAX_WORDS_PER_SCENE) -> list[str]:
    """Uzun paragrafni o'qishga qulay qisqa sahna matnlariga bo'ladi."""
    sentences = [s.strip() for s in SENTENCE_SPLIT_RE.split(paragraph.strip()) if s.strip()]
    if not sentences:
        return []

    chunks: list[str] = []
    current_words: list[str] = []
    for sentence in sentences:
        words = sentence.split()
        if current_words and len(current_words) + len(words) > max_words:
            chunks.append(" ".join(current_words))
            current_words = list(words)
        else:
            current_words.extend(words)

    if current_words:
        chunks.append(" ".join(current_words))
    return chunks


def split_story_into_scenes(
    story_text: str,
    max_scenes: int = DEFAULT_MAX_SCENES,
) -> list[StoryScene]:
    """Hikoya matnini sahnalarga ajratadi (mahalliy algoritm)."""
    raw = (story_text or "").strip()
    if not raw:
        return []

    paragraphs = [p.strip() for p in re.split(r"\n+", raw) if p.strip()]
    parts: list[str] = []
    for paragraph in paragraphs:
        parts.extend(_chunk_paragraph(paragraph))

    if not parts:
        parts = [raw]

    while len(parts) > max_scenes:
        # Eng qisqa qo'shni juftlikni birlashtiramiz
        best_idx = min(
            range(len(parts) - 1),
            key=lambda i: len(parts[i]) + len(parts[i + 1]),
        )
        parts[best_idx : best_idx + 2] = [f"{parts[best_idx]} {parts[best_idx + 1]}"]

    return [StoryScene(text=part) for part in parts]


def _gemini_proxies(proxy_url: str | None) -> dict[str, str] | None:
    if not proxy_url:
        return None
    return {"http": proxy_url, "https": proxy_url}


def enhance_story_with_gemini(
    story_text: str,
    api_key: str,
    max_scenes: int = 6,
    proxy_url: str | None = None,
) -> list[StoryScene] | None:
    """Ixtiyoriy: Gemini API orqali hikoyani sahnalarga bo'lib, rasm promptlari yaratadi."""
    cleaned = (story_text or "").strip()
    if not cleaned or not api_key:
        return None

    prompt = (
        "Siz hikoyachi va video ssenariychisiz. Quyidagi hikoya yoki g'oyani "
        f"3 dan {max_scenes} tagacha qisqa video sahnalariga ajrating.\n"
        "Agar foydalanuvchi qisqa g'oya bergan bo'lsa, uni ta'sirli qisqa hikoya qilib yozing. "
        "Agar tayyor hikoya berilgan bo'lsa, ma'nosini saqlab sahnalarga bo'ling.\n"
        "Javobni faqat JSON massiv ko'rinishida qaytaring, har bir elementda:\n"
        '- "text": sahna uchun o\'zbek tilidagi qisqa va ravon matn (1-2 gap)\n'
        '- "image_prompt": shu sahna uchun ingliz tilidagi batafsil vizual tavsif\n\n'
        f"Hikoya:\n{cleaned}"
    )

    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"gemini-3.5-flash-lite:generateContent?key={api_key}"
    )
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json"},
    }

    try:
        resp = requests.post(
            url,
            json=payload,
            timeout=30,
            proxies=_gemini_proxies(proxy_url),
        )
        if resp.status_code != 200:
            logger.warning("Gemini hikoya API xatosi (%s): %s", resp.status_code, resp.text[:300])
            return None
        data = resp.json()
        raw_text = data["candidates"][0]["content"]["parts"][0]["text"]
        parsed = json.loads(raw_text)
        if not isinstance(parsed, list):
            return None
        scenes: list[StoryScene] = []
        for item in parsed[:max_scenes]:
            if not isinstance(item, dict):
                continue
            scene_text = str(item.get("text") or "").strip()
            image_prompt = str(item.get("image_prompt") or "").strip()
            if scene_text:
                scenes.append(StoryScene(text=scene_text, image_prompt=image_prompt))
        return scenes or None
    except Exception as exc:
        logger.warning("Gemini hikoya qayta ishlashda xato: %s", exc)
        return None


def generate_scene_image_with_gemini(
    image_prompt: str,
    output_path: Path,
    api_key: str,
    proxy_url: str | None = None,
) -> Path | None:
    """Ixtiyoriy: Gemini rasm yaratish modeli orqali sahna rasmini generatsiya qiladi."""
    if not image_prompt or not api_key:
        return None

    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"gemini-2.5-flash-image:generateContent?key={api_key}"
    )
    payload = {
        "contents": [
            {
                "parts": [
                    {
                        "text": (
                            "Cinematic digital illustration, single head per character, "
                            "separated bodies, no duplicate heads, no merged limbs, "
                            f"clean 3D animation render, no text: {image_prompt}"
                        )
                    }
                ]
            }
        ],
        "generationConfig": {"responseModalities": ["TEXT", "IMAGE"]},
    }

    try:
        resp = requests.post(
            url,
            json=payload,
            timeout=45,
            proxies=_gemini_proxies(proxy_url),
        )
        if resp.status_code != 200:
            logger.debug("Gemini rasm API javobi (%s): %s", resp.status_code, resp.text[:250])
            return None
        data = resp.json()
        parts = data["candidates"][0]["content"]["parts"]
        for part in parts:
            inline = part.get("inlineData") or part.get("inline_data")
            if inline and inline.get("data"):
                output_path.parent.mkdir(parents=True, exist_ok=True)
                output_path.write_bytes(base64.b64decode(inline["data"]))
                return output_path
    except Exception as exc:
        logger.debug("Gemini rasm yaratishda xato: %s", exc)
    return None
