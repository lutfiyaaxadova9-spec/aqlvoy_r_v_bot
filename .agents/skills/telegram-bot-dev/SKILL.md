---
name: telegram-bot-dev
description: >-
  Use this skill when developing, extending, testing, or debugging the Aqlvoy
  Telegram bot in this workspace (adding commands, inline keyboards, message
  handlers, or running tests).
---

# Telegram Bot Development Workflow

Follow this workflow when adding features or fixing bugs in the Aqlvoy bot.

## Project Layout
- `bot.py`: Entry point that configures logging, loads settings, registers handlers, and starts polling.
- `config.py`: Loads `BOT_TOKEN` and `LOG_LEVEL` from `.env`.
- `handlers/`: Modular handler files. Each module exposes a `register_<name>_handlers(bot: TeleBot)` function and is registered inside `handlers/__init__.py`.
- `tests/`: Unit tests using `pytest`.

## Adding a New Handler Module
1. Create `handlers/<feature>.py` with `def register_<feature>_handlers(bot: TeleBot) -> None:`.
2. Decorate handler functions inside `register_<feature>_handlers` using `@bot.message_handler(...)` or `@bot.callback_query_handler(...)`.
3. Import and call `register_<feature>_handlers(bot)` in `handlers/__init__.py`.
4. Add unit tests in `tests/` verifying handler registration and core logic without hitting the live Telegram API.

## Verification
Run the test suite and syntax check using the workspace virtual environment:
```powershell
.venv\Scripts\python.exe -m py_compile bot.py config.py handlers\__init__.py handlers\start.py
.venv\Scripts\python.exe -m pytest
```
