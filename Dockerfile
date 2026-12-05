FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src \
    MM_DATABASE__PATH=/app/data/marketmaker.db \
    MM_SECURITY__ENVIRONMENT=production

WORKDIR /app

# Create unprivileged runtime user and writable state directories
RUN groupadd --system appgroup && useradd --system --gid appgroup --create-home appuser

COPY requirements-prod.txt ./
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements-prod.txt

COPY pyproject.toml ./
COPY config/ ./config/
COPY src/marketmaker/ ./src/marketmaker/

RUN mkdir -p /app/data /app/logs && \
    chown -R appuser:appgroup /app/data /app/logs /app/config /app/src

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)" || exit 1

# Single Uvicorn worker preserves coherent in-memory active SimulationService state and SQLite write lock
CMD ["uvicorn", "marketmaker.api.routes:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
