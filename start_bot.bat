@echo off
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [XATO] .venv topilmadi. Avval virtual muhit yaratib, requirements.txt ni o'rnating.
    pause
    exit /b 1
)

".venv\Scripts\python.exe" -u bot.py
