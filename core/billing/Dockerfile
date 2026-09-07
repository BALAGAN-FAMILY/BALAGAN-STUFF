FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN groupadd --system --gid 10001 balaganshik \
    && useradd --system --uid 10001 --gid 10001 --create-home --shell /usr/sbin/nologin balaganshik
WORKDIR /app
COPY pyproject.toml README.md alembic.ini /app/
COPY src /app/src
COPY migrations /app/migrations
RUN python -m pip install --no-cache-dir .
USER balaganshik
EXPOSE 8090
CMD ["sh", "-c", "alembic upgrade head && uvicorn billing.main:app --host 0.0.0.0 --port 8090"]
