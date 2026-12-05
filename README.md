# Aqlvoy Bot

Rasm ishlash va hikoyalar asosida videolar yaratish uchun Python (`pyTelegramBotAPI`) da yozilgan Telegram bot.

## Tuzilish
- `AGENTS.md` — Antigravity uchun loyiha qoidalari
- `.agents/skills/telegram-bot-dev/SKILL.md` — bot rivojlantirish bo‘yicha Antigravity skill’i
- `bot.py` — botni ishga tushiruvchi asosiy fayl
- `config.py` — `.env` sozlamalarini yuklovchi modul
- `services/image_processor.py` — Pillow yordamida rasm filtrlari, formatlash, matn yozish va hikoya slaydlari chizish
- `services/story_ai.py` — hikoyani sahnalarga ajratish (mahalliy + ixtiyoriy Gemini API)
- `services/tts.py` — `edge-tts` yordamida o‘zbekcha/ruscha/inglizcha ovozlashtirish
- `services/story_video.py` — FFmpeg yordamida hikoyadan zoom effektli, ovozli va subtitrli MP4 video yaratish
- `services/fairytale.py` — ertak matnidan qahramonlarni aniqlash, har bir qahramonga alohida ovoz berish va MP3 ovozli ertak yig‘ish
- `services/fairytale_store.py` va `services/qr_code.py` — ovozli ertakni saqlash va deep-link QR-kod tasvirini yaratish
- `services/media.py` — Instagram video yuklash (`yt-dlp`) va dumaloq videoga o‘tkazish (`ffmpeg`) xizmatlari
- `handlers/` — buyruqlar va handlerlar papkasi (`start.py`, `fairytale.py`, `image_tools.py`, `story_video.py`, `instagram.py`, `video_note.py`, `session.py`)
- `tests/` — `pytest` testlari

## Imkoniyatlar
- **Ovozli ertak va QR-kod (`/ertak`):** Ertak matnidagi qahramonlarni aniqlaydi, har bir qahramonga alohida ovoz beradi, MP3 ovozli ertak tayyorlaydi va skanerlanganda ertakni ochib beruvchi QR-kod yaratadi.
- **Rasm ishlash:** Qora-oq, Sepia, Vintage, Xiralashtirish, Tiniqlashtirish, Yorqin, Ko‘zgu, 90° aylantirish, Ramka, 9:16 / 1:1 / 16:9 formatlash, rasmga matn yozish.
- **Hikoyadan video yaratish (`/story`):** Hikoya matnini sahnalarga bo‘lib, foydalanuvchi rasmlari (yoki badiiy fonlar / ixtiyoriy AI rasmlar), o‘zbekcha ovoz (`edge-tts`) va subtitrlar bilan MP4 video yaratadi.
- **Qo‘shimcha:** Oddiy videoni dumaloq video (1:1, 60 soniya) formatiga o‘tkazish va Instagram havolalaridan video yuklash.

## Ishga tushirish
1. `.env` faylidagi `BOT_TOKEN=` qatoriga Telegram `@BotFather` dan olingan tokeningizni yozing.
2. Ixtiyoriy: AI yordamida sahna rasmlari va ssenariy boyitish uchun `.env` fayliga `GEMINI_API_KEY=` qo‘shishingiz mumkin (kalitsiz ham barcha asosiy funksiyalar mahalliy tarzda to‘liq ishlaydi).
3. Agar tarmog'ingizda Telegram API cheklangan bo'lsa, `.env` fayliga `PROXY_URL=` qo'shing (masalan, `http://127.0.0.1:8080` yoki `socks5://127.0.0.1:1080`).
4. Botni ishga tushiring:
   ```powershell
   .venv\Scripts\python.exe bot.py
   ```
5. Testlarni tekshirish uchun:
   ```powershell
   .venv\Scripts\python.exe -m pytest
   ```
