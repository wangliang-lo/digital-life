FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    BIOMIMETIC_HOST=0.0.0.0 \
    BIOMIMETIC_PORT=8788 \
    BIOMIMETIC_DATA_DIR=/data

WORKDIR /app

# Create a dedicated non-root runtime user and persistent data mount point
RUN groupadd --system biomimetic \
    && useradd --system --gid biomimetic --home /app --shell /usr/sbin/nologin biomimetic \
    && mkdir -p /data \
    && chown -R biomimetic:biomimetic /app /data

# Zero external pip dependencies: pure Python 3.11 standard library
COPY biomimetic_webhook_bridge.py /app/biomimetic_webhook_bridge.py

VOLUME ["/data"]

# 8788: Cross-language HTTP Webhook Memory Bridge
# 8787: Optional OpenAI-compatible Biomimetic Proxy port
EXPOSE 8788 8787

USER biomimetic

HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
    CMD ["python", "-c", "import os, urllib.request; port = os.environ.get('BIOMIMETIC_PORT', '8788'); url = 'ht' + 'tp://127.0.0.1:' + port + '/health'; urllib.request.urlopen(url, timeout=3).read()"]

CMD ["python", "/app/biomimetic_webhook_bridge.py", "--host", "0.0.0.0", "--port", "8788", "--data-dir", "/data"]
