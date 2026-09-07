FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN groupadd --system --gid 10001 balaganshik \
    && useradd --system --uid 10001 --gid 10001 --create-home --shell /usr/sbin/nologin balaganshik
WORKDIR /app
COPY pyproject.toml README.md /app/
COPY src /app/src
RUN python -m pip install --no-cache-dir .
USER balaganshik
CMD ["vpn-agent", "--type", "vless", "--base-dir", "/etc/vpn-agents", "--xui-config", "/opt/xui_api_config.json"]
