FROM python:3.11-slim

RUN useradd -m -u 1000 botuser && mkdir -p /app/data && chown -R botuser:botuser /app

WORKDIR /app
COPY --chown=botuser:botuser bot.py db.py scrapers.py matcher.py config.json ./

USER botuser

ENV PYTHONUNBUFFERED=1
ENV DB_PATH=/app/data/bot.db

VOLUME ["/app/data"]

CMD ["python3", "bot.py"]
