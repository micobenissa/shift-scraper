# Playwright-bundled Python base image: ships Chromium + matching browser deps.
FROM mcr.microsoft.com/playwright/python:v1.48.0-jammy

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app/      ./app/
COPY scraper/  ./scraper/
COPY templates/ ./templates/
COPY static/   ./static/
COPY config.py ./

# Drop privileges. Playwright base image ships pwuser (uid 1001).
USER pwuser

ENV PORT=10000
EXPOSE 10000

CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-10000} --workers 1"]
