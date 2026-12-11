import json
import os
from pathlib import Path
import secrets
import threading

DEFAULT_STORE_PATH = Path("data/fairytales.json")
_STORE_LOCK = threading.Lock()


def _load_all(store_path: Path) -> dict[str, dict]:
    if not store_path.exists():
        return {}
    try:
        raw = json.loads(store_path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def save_fairytale(
    title: str,
    text: str,
    character_voices: dict[str, str],
    audio_file_id: str | None = None,
    duration: int | None = None,
    store_path: Path = DEFAULT_STORE_PATH,
) -> str:
    """Ertak ma'lumotlarini saqlaydi va QR-kod deep-link uchun qisqa ID qaytaradi."""
    tale_id = secrets.token_hex(5)
    record = {
        "id": tale_id,
        "title": title,
        "text": text,
        "character_voices": character_voices,
        "audio_file_id": audio_file_id,
        "duration": duration,
    }
    with _STORE_LOCK:
        store_path.parent.mkdir(parents=True, exist_ok=True)
        data = _load_all(store_path)
        data[tale_id] = record
        tmp_path = store_path.with_name(f"{store_path.name}.{secrets.token_hex(4)}.tmp")
        tmp_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp_path, store_path)
    return tale_id


def get_fairytale(
    tale_id: str,
    store_path: Path = DEFAULT_STORE_PATH,
) -> dict | None:
    """Berilgan ID bo'yicha saqlangan ertakni qaytaradi."""
    cleaned = (tale_id or "").strip()
    if not cleaned:
        return None
    with _STORE_LOCK:
        data = _load_all(store_path)
        record = data.get(cleaned)
        return dict(record) if isinstance(record, dict) else None
