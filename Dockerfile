FROM node:22-alpine AS frontend
WORKDIR /src/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim AS dependencies
COPY --from=ghcr.io/astral-sh/uv:0.11.19 /uv /bin/uv
WORKDIR /app/backend
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --locked --no-dev --no-install-project --no-cache --no-python-downloads

FROM python:3.12-slim AS app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/backend/.venv/bin:$PATH" \
    STUDY_ENV=production \
    STUDY_DATA_DIR=/data \
    PORT=8000
WORKDIR /app/backend
RUN groupadd --system study \
    && useradd --system --gid study --home-dir /app study \
    && install -d -m 0700 -o study -g study /data
COPY --from=dependencies /app/backend/.venv ./.venv
COPY backend/server.py ./
COPY backend/study ./study
COPY --from=frontend /src/frontend/webui /app/frontend/webui
USER study
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "server.py", "--healthcheck"]
CMD ["python", "server.py"]
