FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN groupadd --system --gid 10001 balaganshik \
    && useradd --system --uid 10001 --gid 10001 --create-home --shell /usr/sbin/nologin balaganshik
WORKDIR /app
COPY pyproject.toml README.md /app/
COPY src /app/src
RUN python -m pip install --no-cache-dir .
USER balaganshik
CMD ["balagan-node-agent", "--config", "/etc/balagan/node-agent/config.yml", "run"]
