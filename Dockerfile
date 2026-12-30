FROM --platform=$BUILDPLATFORM node:22-alpine AS web-builder

WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates tzdata curl \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir pyyaml lxml pillow urllib3 pysocks

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Shanghai \
    CM_HOST=0.0.0.0 \
    CM_PORT=11040 \
    CM_DATA_DIR=/data \
    CM_WEB_DIR=/app/web \
    CM_DOWNLOADS_DIR=/DOWNLOADS \
    CM_LIBRARY_DIR=/LIBRARY

WORKDIR /app

COPY app/ /app/app/
COPY --from=web-builder /web/ /app/web/

RUN mkdir -p /data /DOWNLOADS /LIBRARY \
    && chmod -R a+rX /app \
    && chmod 777 /data

EXPOSE 11040

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD curl -fsS http://127.0.0.1:11040/api/health >/dev/null || exit 1

CMD ["python3", "-u", "/app/app/main.py"]
