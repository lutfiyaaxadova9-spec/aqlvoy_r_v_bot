# Aqlvoy Bot — Antigravity Loyiha Qoidalari

Ushbu loyiha Python (`pyTelegramBotAPI`) yordamida Telegram bot (**Aqlvoy**) yaratish uchun sozlangan.

## Muhit va buyruqlar
- Loyihaning virtual muhiti: `.venv`
- Python, pip va test buyruqlarini har doim virtual muhit orqali ishga tushiring:
  - `.venv\Scripts\python.exe bot.py`
  - `.venv\Scripts\python.exe -m pytest`
  - `.venv\Scripts\pip.exe install <paket>`

## Xavfsizlik
- `BOT_TOKEN` va boshqa maxfiy API kalitlarni hech qachon kod ichiga yozmang.
- Barcha maxfiy sozlamalarni `.env` faylida saqlang va `config.py` orqali o‘qing.
- `.env` fayli tarkibini chatga chiqarmang.

## Kod tuzilishi
- `bot.py` — ilovani ishga tushirish nuqtasi (`logging`, `TeleBot` yaratish, `infinity_polling`).
- `config.py` — `.env` sozlamalarini yuklash va tekshirish.
- `handlers/` — har bir buyruq yoki mantiqiy bo‘lim uchun alohida modul (`register_*_handlers(bot)` funksiyasi bilan) va `handlers/__init__.py` orqali ulash.
- `tests/` — handlerlar va sozlamalar uchun `pytest` testlari.

## Tekshiruv
- Kodga o‘zgartirish kiritgandan so‘ng `.venv\Scripts\python.exe -m pytest` va sintaksis tekshiruvini ishga tushiring.
