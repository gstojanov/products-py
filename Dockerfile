# syntax=docker/dockerfile:1

# --- Build stage: compilers and MariaDB headers, needed only to build mysqlclient ---
FROM python:3.13-slim-trixie AS build

RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential pkg-config libmariadb-dev \
    && rm -rf /var/lib/apt/lists/*

RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt


# --- Runtime stage: Python, the MariaDB client library and the installed packages ---
FROM python:3.13-slim-trixie

RUN apt-get update \
    && apt-get install -y --no-install-recommends libmariadb3 \
    && rm -rf /var/lib/apt/lists/*

ENV PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    STATIC_ROOT=/app/staticfiles \
    MEDIA_ROOT=/data/media

RUN useradd --system --no-create-home --uid 10001 app

WORKDIR /app
COPY --from=build /opt/venv /opt/venv
COPY . .

# Static files (admin, DRF, Swagger UI) into the image. Settings need DB_USER / DB_PASSWORD
# to load; no database is contacted here.
RUN DB_USER=build DB_PASSWORD=build python manage.py collectstatic --noinput

# Upload directory owned by the app user; a new named volume mounted here copies the ownership
RUN mkdir -p /data/media && chown app:app /data/media

USER app
EXPOSE 8000

# Default role: web. Compose overrides the command for migrate, worker and beat.
# Settings (port, workers, timeouts, JSON logging) in gunicorn.conf.py
CMD ["gunicorn", "config.wsgi"]
