# One image for everything: the API, the Streamlit pages, the migrations and the ingest scripts.
# docker-compose.yml starts it four times with a different command each time.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Dependencies first. This layer is rebuilt only when requirements.txt changes,
# so editing code does not reinstall pandas and FastF1 every time.
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY alembic.ini ./
COPY alembic ./alembic
COPY backend ./backend
COPY frontend ./frontend
COPY images ./images

# Run as a normal user, not root. FastF1 keeps its download cache in /app/fastf1_cache
# (the ingest scripts use the path relative to the working directory).
RUN useradd --create-home --uid 1000 app \
    && mkdir -p /app/fastf1_cache \
    && chown -R app:app /app
USER app

EXPOSE 8000 8501

# The default is the API. docker-compose.yml overrides this for the other services.
CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000"]
