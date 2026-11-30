FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    WP_DB=/data/triage.sqlite3 \
    WP_HOST=0.0.0.0 \
    WP_PORT=8080 \
    WP_WORKER_ENABLED=1

RUN groupadd --gid 10001 triage \
    && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin triage \
    && mkdir -p /app/wp_public_triage /data \
    && chown 10001:10001 /data

WORKDIR /app
COPY requirements-web.txt /app/requirements-web.txt
RUN python3 -m pip install --no-cache-dir --requirement /app/requirements-web.txt

# Explicit copies keep corpus, credentials, caches and operational scripts out
# of the image, independently of the build-context allowlist.
COPY wp_public_triage/*.py /app/wp_public_triage/
COPY wp_public_triage/schema.sql /app/wp_public_triage/schema.sql
COPY wp_public_triage/web/ /app/wp_public_triage/web/

USER 10001:10001
VOLUME ["/data"]
EXPOSE 8080
STOPSIGNAL SIGTERM
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD ["python3", "-c", "import json,urllib.request; r=urllib.request.urlopen('http://127.0.0.1:8080/healthz',timeout=3); assert r.status==200 and json.load(r).get('ok') is True"]

CMD ["python3", "-m", "wp_public_triage.web_service", "--with-worker"]
