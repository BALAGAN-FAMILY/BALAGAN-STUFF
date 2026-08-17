FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN useradd --system --no-create-home --shell /usr/sbin/nologin balagan
WORKDIR /app
COPY pyproject.toml README.md /app/
COPY src /app/src
COPY alembic.ini /app/alembic.ini
COPY migrations /app/migrations
RUN python -m pip install --no-cache-dir .

USER balagan
EXPOSE 8080
CMD ["uvicorn", "control_plane.main:app", "--host", "127.0.0.1", "--port", "8080", "--proxy-headers"]
