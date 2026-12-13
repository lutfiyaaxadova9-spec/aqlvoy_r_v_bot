FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY bot.py config.py ./
COPY assets ./assets
COPY handlers ./handlers
COPY services ./services

RUN mkdir -p /app/data /app/logs \
    && useradd --create-home appuser \
    && chown -R appuser:appuser /app

USER appuser

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import os, urllib.request; port = os.getenv('PORT'); port and urllib.request.urlopen(f'http://127.0.0.1:{port}/', timeout=3).read()"

CMD ["python", "-u", "bot.py"]
