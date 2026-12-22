FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app.py database.py supabase_schema.sql ./
COPY frontend_app ./frontend_app
COPY backend ./backend
COPY knowledge ./knowledge

# The Supabase-backed backend is the production entry point.
CMD ["python", "app.py"]
