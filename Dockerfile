FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PORT=8080

WORKDIR /app

# Create non-root runtime user for hardened container execution
RUN groupadd --system appuser && useradd --system --gid appuser appuser

COPY pyproject.toml README.md LICENSE ./
COPY travel_concierge ./travel_concierge
COPY deployment ./deployment

RUN pip install --upgrade pip && \
    pip install ".[gcp]" && \
    mkdir -p /app/data && \
    chown -R appuser:appuser /app

USER appuser

EXPOSE 8080

# Runs the ADK API / Web server in Cloud Run with OpenTelemetry & structured JSON logging
CMD ["sh", "-c", "adk api_server --host 0.0.0.0 --port ${PORT} ."]
