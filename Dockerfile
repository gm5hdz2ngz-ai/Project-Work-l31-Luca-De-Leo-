# syntax=docker/dockerfile:1
# Compila la UI senza includere Node.js, dipendenze di sviluppo o browser nell'immagine finale.
FROM node:22-bookworm-slim AS web-build
WORKDIR /web
COPY apps/web/package.json apps/web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY apps/web/index.html apps/web/tsconfig.json apps/web/vite.config.mjs ./
COPY apps/web/src ./src
RUN npm run build

# L'app importa i sorgenti dalla stessa struttura del repository; ROOT resta /app.
FROM python:3.14-slim-bookworm AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    VENA_PW_DATA_DIR=/data \
    VENA_PW_LOCAL_BASE_URL=http://host.docker.internal:11434/v1
WORKDIR /app
COPY pyproject.toml requirements.lock ./
COPY apps/api ./apps/api
RUN python -m pip install --no-cache-dir -r requirements.lock \
    && groupadd --gid 10001 vena \
    && useradd --uid 10001 --gid vena --create-home vena \
    && mkdir -p /data \
    && chown vena:vena /data
COPY --from=web-build /web/dist ./apps/web/dist
USER 10001:10001
EXPOSE 8016
HEALTHCHECK --interval=20s --timeout=5s --start-period=15s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8016/api/health', timeout=3).close()"]
# Un solo processo API; i server MCP stdio sono figli temporanei del medesimo container.
CMD ["python", "-m", "uvicorn", "vena_pw.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8016"]
