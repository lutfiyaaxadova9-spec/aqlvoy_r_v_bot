import pytest


@pytest.fixture(autouse=True)
def _isolate_bot_log_file(monkeypatch):
    """Prevent test runs from writing mock errors into logs/bot.log."""
    monkeypatch.setattr("bot.DEFAULT_LOG_FILE", None)
