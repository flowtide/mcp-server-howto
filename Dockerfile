FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app

WORKDIR /app

# uv 설치
RUN pip install --no-cache-dir uv

# 의존성 파일 복사 및 설치 (캐시 레이어 최적화)
COPY pyproject.toml ./
# uv.lock 이 없을 경우 자동 생성
RUN uv pip install --system \
    "mcp[cli]>=1.9.0" \
    "starlette>=0.46.0" \
    "uvicorn>=0.34.0" \
    "gunicorn>=23.0.0" \
    "pydantic-settings>=2.9.0" \
    "prometheus-client>=0.21.0" \
    "structlog>=25.1.0" \
    "asyncpg>=0.30.0" \
    "redis>=5.3.0" \
    "httpx>=0.28.0" \
    "python-jose[cryptography]>=3.4.0" \
    "python-json-logger>=3.2,<4" \
    "opentelemetry-api==1.41.1" \
    "opentelemetry-sdk==1.41.1" \
    "opentelemetry-exporter-otlp-proto-grpc==1.41.1" \
    "opentelemetry-instrumentation-starlette==0.62b1" \
    "opentelemetry-instrumentation-asyncpg==0.62b1" \
    "opentelemetry-instrumentation-redis==0.62b1"

# 애플리케이션 코드 복사
COPY app ./app

EXPOSE 8000

# Gunicorn + UvicornWorker
# 주의: multiprocess Prometheus metric이 필요하면 workers를 1로 유지하거나
#       PROMETHEUS_MULTIPROC_DIR 환경변수를 별도 설정한다.
CMD ["gunicorn", "app.main:app", \
     "-k", "uvicorn.workers.UvicornWorker", \
     "--bind", "0.0.0.0:8000", \
     "--workers", "1", \
     "--timeout", "60", \
     "--graceful-timeout", "30", \
     "--access-logfile", "-", \
     "--error-logfile", "-", \
     "--logger-class", "app.gunicorn_logger.JsonAccessLogger"]
