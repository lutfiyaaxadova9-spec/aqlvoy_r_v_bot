@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [XATO] .venv topilmadi. Avval virtual muhit yaratib, requirements.txt ni o'rnating.
    pause
    exit /b 1
)

if not exist ".env" (
    echo [XATO] .env fayli topilmadi. .env.example dan nusxa olib BOT_TOKEN ni kiriting.
    pause
    exit /b 1
)

set "BOT_DIR=%~dp0"
powershell -NoProfile -Command "$d = $env:BOT_DIR; if (Get-CimInstance Win32_Process | Where-Object { $_.Name -like 'python*' -and $_.CommandLine -like '*bot.py*' -and ($_.ExecutablePath -like ($d + '*')) }) { exit 10 }"
if errorlevel 10 (
    echo [OGOHLANTIRISH] Aqlvoy bot allaqachon ishlab turibdi.
    pause
    exit /b 1
)

:loop
echo [%DATE% %TIME%] Aqlvoy bot ishga tushirilmoqda...
".venv\Scripts\python.exe" -u bot.py
set "EXIT_CODE=%ERRORLEVEL%"

if "%EXIT_CODE%"=="0" (
    echo [%DATE% %TIME%] Bot to'xtatildi.
    exit /b 0
)

echo [%DATE% %TIME%] Bot xatolik bilan to'xtadi (kod: %EXIT_CODE%). 5 soniyadan keyin qayta ishga tushiriladi...
timeout /t 5 /nobreak > nul
goto loop
