FROM node:22-alpine AS web
WORKDIR /app/web
COPY web/package*.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/app/services/api/src:/app/services/retrieval/src:/app/services/workers/src
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1
COPY services/api/pyproject.toml services/api/
COPY services/workers/pyproject.toml services/workers/
COPY services/retrieval/pyproject.toml services/retrieval/
RUN mkdir -p services/api/src services/workers/src services/retrieval/src && pip install --no-cache-dir ./services/api ./services/retrieval ./services/workers
COPY services /app/services
COPY engine/proto /app/engine/proto
COPY scripts /app/scripts
COPY --from=web /app/services/api/src/devsupport_api/static /app/services/api/src/devsupport_api/static
USER 10001
CMD ["uvicorn","devsupport_api.main:app","--host","0.0.0.0","--port","8000","--no-access-log"]
