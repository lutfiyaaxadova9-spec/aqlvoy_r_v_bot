from dataclasses import dataclass, field
import threading
from typing import Any


@dataclass
class UserSession:
    """Har bir chat uchun joriy rasm, hikoya-video va ovozli ertak holati."""

    mode: str | None = None
    last_photo_file_id: str | None = None
    last_photo_file_size: int | None = None
    story_text: str = ""
    story_photo_ids: list[tuple[str, int | None]] = field(default_factory=list)
    story_format: str = "9:16"
    story_voice: str = "uz_female"
    pending_quick_story_text: str | None = None
    fairytale_text: str = ""
    fairytale_analysis: Any = None
    cartoon_text: str = ""
    cartoon_format: str = "9:16"
    cartoon_script: Any = None
    cartoon_use_clone: bool = False
    cartoon_use_elevenlabs: bool = False
    assistant_history: list[dict[str, str]] = field(default_factory=list)


_LOCK = threading.Lock()
_SESSIONS: dict[int, UserSession] = {}


def get_session(chat_id: int) -> UserSession:
    """Chat sessiyasini qaytaradi (yo'q bo'lsa yangisini yaratadi)."""
    with _LOCK:
        session = _SESSIONS.get(chat_id)
        if session is None:
            session = UserSession()
            _SESSIONS[chat_id] = session
        return session


def clear_story_state(chat_id: int) -> UserSession:
    """Faqat hikoya va kutish rejimini tozalaydi, oxirgi rasm ma'lumotini saqlab qoladi."""
    with _LOCK:
        session = _SESSIONS.get(chat_id)
        if session is None:
            session = UserSession()
            _SESSIONS[chat_id] = session
        session.mode = None
        session.story_text = ""
        session.story_photo_ids = []
        session.story_format = "9:16"
        session.story_voice = "uz_female"
        session.fairytale_text = ""
        session.fairytale_analysis = None
        session.cartoon_text = ""
        session.cartoon_format = "9:16"
        session.cartoon_script = None
        session.cartoon_use_clone = False
        session.cartoon_use_elevenlabs = False
        return session


def clear_assistant_history(chat_id: int) -> UserSession:
    """Chat uchun AI asistent suhbat tarixini tozalaydi."""
    with _LOCK:
        session = _SESSIONS.get(chat_id)
        if session is None:
            session = UserSession()
            _SESSIONS[chat_id] = session
        session.assistant_history = []
        return session


def reset_all_sessions() -> None:
    """Testlar uchun barcha sessiyalarni tozalaydi."""
    with _LOCK:
        _SESSIONS.clear()
