FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN groupadd --system --gid 10001 balaganshik \
    && useradd --system --uid 10001 --gid 10001 --create-home --shell /usr/sbin/nologin balaganshik
WORKDIR /app
COPY pyproject.toml README.md /app/
COPY src /app/src
COPY alembic.ini /app/alembic.ini
COPY migrations /app/migrations
RUN python -m pip install --no-cache-dir .

USER balaganshik
EXPOSE 8080
CMD ["uvicorn", "control_plane.main:app", "--host", "127.0.0.1", "--port", "8080", "--proxy-headers", "--no-access-log"]
