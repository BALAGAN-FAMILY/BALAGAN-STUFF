FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN groupadd --system --gid 10002 familybot \
    && useradd --system --uid 10002 --gid 10002 --create-home --shell /usr/sbin/nologin familybot \
    && mkdir -p /var/lib/family-bot \
    && chown familybot:familybot /var/lib/family-bot
WORKDIR /app
COPY pyproject.toml README.md /app/
COPY src /app/src
RUN python -m pip install --no-cache-dir .
USER familybot
CMD ["balagan-family-bot"]
