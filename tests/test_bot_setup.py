import urllib.request

import pytest
import requests
from telebot import apihelper

from bot import create_bot, main, mask_proxy_url, start_healthcheck_server
from config import load_settings


def test_load_settings_missing_token(monkeypatch, tmp_path):
    empty_env = tmp_path / ".env"
    empty_env.write_text("BOT_TOKEN=\n", encoding="utf-8")
    monkeypatch.delenv("BOT_TOKEN", raising=False)

    with pytest.raises(ValueError, match="BOT_TOKEN"):
        load_settings(env_path=str(empty_env))


def test_load_settings_valid_token(monkeypatch):
    monkeypatch.setenv("BOT_TOKEN", "123456:TEST_TOKEN")
    monkeypatch.setenv("LOG_LEVEL", "debug")

    settings = load_settings()
    assert settings.bot_token == "123456:TEST_TOKEN"
    assert settings.log_level == "DEBUG"


def test_create_bot_registers_start_and_help():
    bot = create_bot("123456:TEST_TOKEN")
    commands = set()
    for handler in bot.message_handlers:
        cmds = handler.get("filters", {}).get("commands") or []
        commands.update(cmds)

    assert {"start", "help"}.issubset(commands)


def test_load_settings_valid_proxy(monkeypatch):
    monkeypatch.setenv("BOT_TOKEN", "123456:TEST_TOKEN")
    monkeypatch.setenv("PROXY_URL", "  socks5://127.0.0.1:1080  ")

    settings = load_settings()
    assert settings.proxy_url == "socks5://127.0.0.1:1080"


def test_load_settings_invalid_proxy(monkeypatch):
    monkeypatch.setenv("BOT_TOKEN", "123456:TEST_TOKEN")
    monkeypatch.setenv("PROXY_URL", "127.0.0.1:1080")

    with pytest.raises(ValueError, match="PROXY_URL"):
        load_settings()


def test_create_bot_configures_and_resets_proxy():
    create_bot("123456:TEST_TOKEN", proxy_url="socks5://127.0.0.1:1080")
    assert apihelper.proxy == {
        "http": "socks5://127.0.0.1:1080",
        "https": "socks5://127.0.0.1:1080",
    }
    assert apihelper.SESSION_TIME_TO_LIVE == 300
    assert apihelper.CONNECT_TIMEOUT == 30
    assert apihelper.READ_TIMEOUT == 180

    create_bot("123456:TEST_TOKEN", proxy_url=None)
    assert apihelper.proxy is None


def test_mask_proxy_url_hides_credentials():
    assert (
        mask_proxy_url("socks5://user:secret@127.0.0.1:1080")
        == "socks5://***@127.0.0.1:1080"
    )
    assert mask_proxy_url("http://127.0.0.1:8080") == "http://127.0.0.1:8080"


def test_main_handles_connection_error_gracefully(monkeypatch, caplog):
    monkeypatch.setenv("BOT_TOKEN", "123456:TEST_TOKEN")
    monkeypatch.delenv("PROXY_URL", raising=False)

    def fail_polling(self, *args, **kwargs):
        raise requests.exceptions.ConnectionError("WinError 10054")

    monkeypatch.setattr("telebot.TeleBot.infinity_polling", fail_polling)

    exit_code = main()
    assert exit_code == 1
    assert "api.telegram.org" in caplog.text
    assert "PROXY_URL" in caplog.text


def test_load_settings_valid_and_invalid_port(monkeypatch):
    monkeypatch.setenv("BOT_TOKEN", "123456:TEST_TOKEN")
    monkeypatch.setenv("PORT", "10000")
    assert load_settings().healthcheck_port == 10000

    monkeypatch.setenv("PORT", "not-a-number")
    with pytest.raises(ValueError, match="PORT"):
        load_settings()

    monkeypatch.setenv("PORT", "70000")
    with pytest.raises(ValueError, match="PORT"):
        load_settings()


def test_start_healthcheck_server_responds_ok():
    server = start_healthcheck_server(0)
    try:
        port = server.server_address[1]
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5) as resp:
            assert resp.status == 200
            assert resp.read() == b"OK"
    finally:
        server.shutdown()
        server.server_close()
