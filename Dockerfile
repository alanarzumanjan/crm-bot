FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY alembic.ini .
COPY migrations migrations
COPY crm_bot crm_bot

RUN useradd --create-home --uid 1000 bot
USER bot

CMD ["sh", "-c", "alembic upgrade head && python -m crm_bot"]
