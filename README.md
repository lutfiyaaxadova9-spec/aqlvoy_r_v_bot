# Aqlvoy Bot

Antigravity yordamida Telegram bot ishlab chiqish uchun tayyorlangan loyiha muhiti.

## Tuzilish
- `AGENTS.md` — Antigravity uchun loyiha qoidalari
- `.agents/skills/telegram-bot-dev/SKILL.md` — bot rivojlantirish bo‘yicha Antigravity skill’i
- `bot.py` — botni ishga tushiruvchi asosiy fayl
- `config.py` — `.env` sozlamalarini yuklovchi modul
- `services/media.py` — Instagram video yuklash (`yt-dlp`) va dumaloq videoga o‘tkazish (`ffmpeg`) xizmatlari
- `handlers/` — buyruqlar va handlerlar papkasi (`start.py`, `instagram.py`, `video_note.py`)
- `tests/` — `pytest` testlari

## Imkoniyatlar
- Instagram havolasi (Reels, Post, IGTV) yuborilganda videoni yuklab beradi.
- Yuklangan yoki foydalanuvchi yuborgan oddiy videoni Telegram dumaloq video (1:1, maksimal 60 soniya) formatiga aylantiradi.

## Ishga tushirish
1. `.env` faylidagi `BOT_TOKEN=` qatoriga Telegram `@BotFather` dan olingan tokeningizni yozing.
2. Agar tarmog'ingizda Telegram API cheklangan bo'lsa, `.env` fayliga `PROXY_URL=` qo'shing (masalan, `http://127.0.0.1:8080` yoki `socks5://127.0.0.1:1080`).
3. Botni ishga tushiring:
   ```powershell
   .venv\Scripts\python.exe bot.py
   ```
4. Testlarni tekshirish uchun:
   ```powershell
   .venv\Scripts\python.exe -m pytest
   ```

## Doimiy ishlatish (Deploy)
- **Windows:** `start_bot.bat` faylini ishga tushiring yoki uni Windows Task Scheduler'ga qo'shing.
- **Render / Koyeb (Docker + `PORT` healthcheck):** `PORT` muhit o'zgaruvchisi berilganda bot avtomatik `/` manzilida `200 OK` qaytaruvchi healthcheck HTTP serverini ham ko'taradi. Render uchun tayyor `render.yaml` mavjud; `BOT_TOKEN` ni platformaning Environment Variables bo'limiga kiriting.
- **Docker:**
  ```bash
  docker build -t aqlvoy-bot .
  docker run -d --name aqlvoy-bot --restart unless-stopped --env-file .env aqlvoy-bot
  ```
- **Linux VPS (`systemd`):** `deploy/aqlvoy-bot.service` namunasini `/etc/systemd/system/aqlvoy-bot.service` ga nusxalab, yo'llarni moslang va ishga tushiring:
  ```bash
  sudo systemctl daemon-reload
  sudo systemctl enable --now aqlvoy-bot
  ```
