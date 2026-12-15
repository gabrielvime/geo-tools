# Lightweight Docker container exclusively for the geo-tools AI Assistant sidecar.
# geo-tools itself runs natively on the host; this container communicates with
# the host Studio Hub via HTTP tool-bridge (`GEOTOOLS_STUDIO_URL`).
FROM python:3.12-slim-bookworm

WORKDIR /app

ENV PYTHONUNBUFFERED=1 \
    ASSISTANT_HOST=127.0.0.1 \
    ASSISTANT_PORT=8769 \
    ASSISTANT_RUNTIME_LABEL=docker \
    GEOTOOLS_STUDIO_URL=http://127.0.0.1:8760 \
    GEOTOOLS_ASSISTANT_CREDENTIALS=/data/config/assistant_credentials.json

RUN pip install --no-cache-dir "requests>=2.32.0" "pyyaml>=6.0.2"

COPY assistant /app/assistant

CMD ["python", "-m", "assistant.server"]
