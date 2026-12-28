FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY backend ./backend
COPY frontend ./frontend

# One process does everything: Slack bot (cards, buttons, RAG drafts)
# + news watcher (RSS -> AI -> Supabase -> Slack every POLL_MINUTES).
CMD ["python", "-m", "frontend.slack.server"]
