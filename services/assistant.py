import logging
import requests

logger = logging.getLogger(__name__)

GEMINI_ASSISTANT_MODEL = "gemini-3.5-flash-lite"
MAX_ASSISTANT_HISTORY = 12
ASSISTANT_TIMEOUT_SECONDS = 45

ASSISTANT_SYSTEM_INSTRUCTION = (
    "Siz Aqlvoy Telegram botining aqlli, samimiy va foydali AI asistentisiz. "
    "Foydalanuvchiga o'zbek tilida (yoki u murojaat qilgan tilda) aniq, ravon va foydali javob bering. "
    "Agar foydalanuvchi so'rasa, Aqlvoy botda ovozli ertak va QR-kod (/ertak), hikoyadan video (/story), "
    "rasm tahrirlash (/image), dumaloq video va Instagram video yuklash imkoniyatlari ham borligini aytib o'ting."
)


class AssistantError(RuntimeError):
    """AI asistent javobini olishda yuz bergan xatolik."""


def ask_gemini_assistant(
    user_message: str,
    api_key: str,
    history: list[dict[str, str]] | None = None,
    proxy_url: str | None = None,
) -> str:
    """Gemini API yordamida AI asistent javobini oladi."""
    cleaned = (user_message or "").strip()
    if not cleaned:
        raise AssistantError("Savol yoki xabar matni bo'sh bo'lmasligi kerak.")
    if not api_key:
        raise AssistantError("GEMINI_API_KEY sozlanmagan.")

    contents: list[dict] = []
    for item in (history or [])[-MAX_ASSISTANT_HISTORY:]:
        role = item.get("role")
        text = (item.get("text") or "").strip()
        if role in {"user", "model"} and text:
            contents.append({"role": role, "parts": [{"text": text}]})
    contents.append({"role": "user", "parts": [{"text": cleaned}]})

    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"{GEMINI_ASSISTANT_MODEL}:generateContent?key={api_key}"
    )
    payload = {
        "systemInstruction": {"parts": [{"text": ASSISTANT_SYSTEM_INSTRUCTION}]},
        "contents": contents,
    }
    proxies = {"http": proxy_url, "https": proxy_url} if proxy_url else None

    try:
        resp = requests.post(
            url,
            json=payload,
            timeout=ASSISTANT_TIMEOUT_SECONDS,
            proxies=proxies,
        )
    except requests.exceptions.RequestException as exc:
        logger.warning("Gemini asistent tarmoq xatosi: %s", exc)
        raise AssistantError(
            "AI asistent serveri bilan bog'lanib bo'lmadi. Birozdan so'ng qayta urinib ko'ring."
        ) from exc

    if resp.status_code != 200:
        logger.warning("Gemini asistent API xatosi (%s): %s", resp.status_code, resp.text[:300])
        raise AssistantError("AI asistent hozir javob bera olmadi. Birozdan so'ng qayta urinib ko'ring.")

    try:
        data = resp.json()
        parts = data["candidates"][0]["content"]["parts"]
        reply = "\n".join(
            str(part.get("text") or "").strip()
            for part in parts
            if isinstance(part, dict) and part.get("text")
        ).strip()
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        logger.warning("Gemini asistent javobini o'qishda xato: %s", exc)
        raise AssistantError("AI javobini qayta ishlab bo'lmadi.") from exc

    if not reply:
        raise AssistantError("AI bo'sh javob qaytardi. Savolingizni boshqacharoq yozib ko'ring.")
    return reply
