from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import requests

from bot import create_bot
from handlers.session import get_session, reset_all_sessions
from handlers.start import MENU_AI
from services.assistant import AssistantError, ask_gemini_assistant


@pytest.fixture(autouse=True)
def _clean_sessions():
    reset_all_sessions()
    yield
    reset_all_sessions()


def test_ask_gemini_assistant_sends_history_and_returns_reply(monkeypatch):
    captured = {}

    def fake_post(url, json, timeout, proxies):
        captured["url"] = url
        captured["json"] = json
        captured["proxies"] = proxies
        return SimpleNamespace(
            status_code=200,
            json=lambda: {
                "candidates": [
                    {"content": {"parts": [{"text": "Albatta, yordam beraman!"}]}}
                ]
            },
        )

    monkeypatch.setattr("services.assistant.requests.post", fake_post)

    reply = ask_gemini_assistant(
        "Menga reja tuzib ber",
        api_key="test-key",
        history=[
            {"role": "user", "text": "Salom"},
            {"role": "model", "text": "Salom!"},
        ],
        proxy_url="http://127.0.0.1:8080",
    )

    assert reply == "Albatta, yordam beraman!"
    assert "gemini-3.5-flash-lite:generateContent" in captured["url"]
    assert captured["proxies"] == {
        "http": "http://127.0.0.1:8080",
        "https": "http://127.0.0.1:8080",
    }
    assert "systemInstruction" in captured["json"]
    assert len(captured["json"]["contents"]) == 3
    assert captured["json"]["contents"][-1]["parts"][0]["text"] == "Menga reja tuzib ber"


def test_ask_gemini_assistant_raises_on_network_or_api_error(monkeypatch):
    def fail_post(*args, **kwargs):
        raise requests.exceptions.ConnectionError("timeout")

    monkeypatch.setattr("services.assistant.requests.post", fail_post)
    with pytest.raises(AssistantError, match="bog'lanib bo'lmadi"):
        ask_gemini_assistant("Salom", api_key="test-key")

    monkeypatch.setattr(
        "services.assistant.requests.post",
        lambda *args, **kwargs: SimpleNamespace(status_code=500, text="internal error"),
    )
    with pytest.raises(AssistantError, match="javob bera olmadi"):
        ask_gemini_assistant("Salom", api_key="test-key")


def test_ai_command_menu_and_chat_flow(monkeypatch):
    bot = create_bot("123456:TEST_TOKEN", gemini_api_key="test-key")
    bot.send_message = MagicMock()
    bot.reply_to = MagicMock()
    bot.send_chat_action = MagicMock()
    bot.answer_callback_query = MagicMock()

    monkeypatch.setattr(
        "handlers.assistant.ask_gemini_assistant",
        lambda msg, api_key, history=None, proxy_url=None: f"AI javob: {msg}",
    )

    ai_cmd = next(
        h["function"]
        for h in bot.message_handlers
        if "ai" in (h.get("filters", {}).get("commands") or [])
    )
    ai_cmd(SimpleNamespace(chat=SimpleNamespace(id=501), message_id=1, text="/ai"))
    assert get_session(501).mode == "assistant"
    assert bot.send_message.called

    assistant_msg_handler = next(
        h["function"]
        for h in bot.message_handlers
        if h.get("filters", {}).get("func") is not None
        and "text" in (h.get("filters", {}).get("content_types") or [])
        and h["filters"]["func"](SimpleNamespace(chat=SimpleNamespace(id=501), text="Python nima?"))
    )
    assistant_msg_handler(
        SimpleNamespace(chat=SimpleNamespace(id=501), message_id=2, text="Python nima?")
    )

    bot.reply_to.assert_called_once()
    assert bot.reply_to.call_args.args[1] == "AI javob: Python nima?"
    assert len(get_session(501).assistant_history) == 2

    clear_cb = next(
        h["function"]
        for h in bot.callback_query_handlers
        if h["filters"]["func"](SimpleNamespace(data="ai:clear"))
    )
    clear_cb(
        SimpleNamespace(
            id="cb-1",
            data="ai:clear",
            message=SimpleNamespace(chat=SimpleNamespace(id=501)),
        )
    )
    assert get_session(501).assistant_history == []


def test_bottom_menu_ai_button_and_fallback_with_key(monkeypatch):
    bot = create_bot("123456:TEST_TOKEN", gemini_api_key="test-key")
    bot.send_message = MagicMock()
    bot.reply_to = MagicMock()
    bot.send_chat_action = MagicMock()

    monkeypatch.setattr(
        "handlers.assistant.ask_gemini_assistant",
        lambda msg, api_key, history=None, proxy_url=None: "Mana javob",
    )

    fallback_handler = bot.message_handlers[-1]["function"]
    fallback_handler(
        SimpleNamespace(chat=SimpleNamespace(id=777), message_id=10, text="Bugun nima qilamiz?")
    )
    assert bot.reply_to.call_args.args[1] == "Mana javob"

    menu_handler = next(
        h["function"]
        for h in bot.message_handlers
        if h.get("filters", {}).get("func") is not None
        and "text" in (h.get("filters", {}).get("content_types") or [])
        and h["filters"]["func"](SimpleNamespace(chat=SimpleNamespace(id=778), text=MENU_AI))
    )
    menu_handler(SimpleNamespace(chat=SimpleNamespace(id=778), message_id=11, text=MENU_AI))
    assert get_session(778).mode == "assistant"


def test_fallback_without_gemini_key_keeps_quick_story_prompt():
    bot = create_bot("123456:TEST_TOKEN", gemini_api_key=None)
    bot.reply_to = MagicMock()

    fallback_handler = bot.message_handlers[-1]["function"]
    fallback_handler(
        SimpleNamespace(
            chat=SimpleNamespace(id=779),
            message_id=12,
            text="Bir bor ekan, bir yo'q ekan, aqlli tulki yashar ekan.",
        )
    )
    assert "nima yaratmoqchisiz" in bot.reply_to.call_args.args[1]
