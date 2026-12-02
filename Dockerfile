FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DATABASE_PATH=/app/data/bot_state.db \
    ITEMS_JSON_PATH=/app/data/stardew_database.json \
    HEALTH_PORT=8080

WORKDIR /app

# Create non-root user for production safety
RUN useradd --create-home --shell /bin/bash botuser

COPY pyproject.toml requirements.txt README.md ./
COPY src ./src
COPY data/stardew_database.json ./data/stardew_database.json

RUN pip install --no-cache-dir . && chown -R botuser:botuser /app

USER botuser

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=3)" || exit 1

CMD ["python", "-m", "stardew_bot"]
