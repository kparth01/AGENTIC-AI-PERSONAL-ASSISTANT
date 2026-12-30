# Personal assistant API: FastAPI + Claude/OpenAI + headless Chromium (Playwright)
FROM python:3.12-slim

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

WORKDIR /srv

COPY requirements.txt .
# Headless-shell Chromium only (smaller than full Chrome) plus its system libraries.
# libatomic1: needed by the Node runtime bundled with Playwright (missing from slim images).
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 \
    && pip install -r requirements.txt \
    && playwright install --with-deps --only-shell chromium \
    && rm -rf /var/lib/apt/lists/* /root/.cache

COPY app ./app

RUN useradd --create-home --uid 10001 assistant \
    && mkdir -p /srv/data && chown -R assistant /srv/data
USER assistant

ENV PORT=8000 WORKSPACE_DIR=/srv/data/workspace
EXPOSE 8000
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --proxy-headers --forwarded-allow-ips='*'"]
