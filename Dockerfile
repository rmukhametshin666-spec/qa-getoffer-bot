FROM python:3.11-slim

WORKDIR /app
RUN mkdir -p /app/data

COPY bot.py db.py scrapers.py matcher.py config.json ./

ENV PYTHONUNBUFFERED=1
ENV DB_PATH=/app/data/bot.db

CMD ["python3", "bot.py"]
