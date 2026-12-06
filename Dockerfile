# Build React SPA and serve full-stack app (FastAPI + static SPA)
FROM node:20-alpine AS frontend_builder

WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci

COPY frontend/ ./
ARG VITE_API_BASE_URL=""
ENV VITE_API_BASE_URL=${VITE_API_BASE_URL}
RUN npm run build

FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src \
    MM_DATABASE__PATH=/app/data/marketmaker.db \
    MM_SECURITY__ENVIRONMENT=production \
    MM_STATIC_DIR=/app/static

WORKDIR /app

# Create unprivileged runtime user and writable state directories
RUN groupadd --system appgroup && useradd --system --gid appgroup --create-home appuser

COPY requirements-prod.txt ./
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements-prod.txt

COPY pyproject.toml ./
COPY config/ ./config/
COPY src/marketmaker/ ./src/marketmaker/
COPY data/benchmark_results/benchmark_summary.json ./data/benchmark_results/benchmark_summary.json
COPY --from=frontend_builder /frontend/dist /app/static

RUN mkdir -p /app/data /app/logs && \
    chown -R appuser:appgroup /app/data /app/logs /app/config /app/src /app/static

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import os, urllib.request; port = os.environ.get('PORT', '8000'); urllib.request.urlopen(f'http://127.0.0.1:{port}/health', timeout=3)" || exit 1

# Single Uvicorn worker preserves coherent in-memory active SimulationService state and SQLite write lock
CMD ["sh", "-c", "exec uvicorn marketmaker.api.routes:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1"]
