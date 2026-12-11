# Leadger: API + web app in one container.
#
#   docker build -t leadger .
#   docker run --env-file .env -p 8080:8080 leadger      # then open http://localhost:8080
#
# Needs about 4 GB of RAM at runtime (the bge-m3 embedding model and Docling run in-process).
# Runs ONE worker on purpose: rate limits and the upload queue live in memory (app/rate_limit.py).
# See docs/DEPLOYMENT.md.

# ---------- 1. Frontend build ----------
FROM node:22-slim AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
# The browser calls the API on the same origin, under /api (see serve.py).
ENV VITE_API_BASE_URL=/api
RUN npm run build

# ---------- 2. Python dependencies ----------
FROM python:3.11-slim AS deps
RUN apt-get update \
 && apt-get install -y --no-install-recommends gcc libpq-dev \
 && rm -rf /var/lib/apt/lists/*
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
COPY requirements.txt .
# CPU-only PyTorch first (the default wheel bundles CUDA and is several GB larger), then the rest;
# pip keeps the CPU build because it already satisfies torch==<version>.
RUN TORCH_VERSION=$(grep -E '^torch==' requirements.txt | cut -d= -f3) \
 && pip install --prefix=/install --index-url https://download.pytorch.org/whl/cpu "torch==${TORCH_VERSION}" \
 && pip install --prefix=/install -r requirements.txt

# ---------- 3. Runtime ----------
FROM python:3.11-slim
# libpq: psycopg2. libgl1 + libglib2.0-0: OpenCV, used by Docling for PDFs. curl: health check.
RUN apt-get update \
 && apt-get install -y --no-install-recommends libpq5 libgl1 libglib2.0-0 curl \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --create-home --uid 10001 leadger

COPY --from=deps /install /usr/local

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HF_HOME=/opt/models \
    TOKENIZERS_PARALLELISM=false \
    PORT=8080

WORKDIR /app
COPY scripts/prefetch_models.py scripts/prefetch_models.py
# Baked into the image so containers start without a ~2.5 GB download.
RUN mkdir -p /opt/models && python scripts/prefetch_models.py && chown -R leadger:leadger /opt/models

COPY app app
COPY main.py main_services.py serve.py ./
COPY scripts scripts
COPY --from=web /web/dist frontend/dist

USER leadger
EXPOSE 8080
# Loading the models takes a while on a cold start.
HEALTHCHECK --interval=30s --timeout=5s --start-period=180s --retries=3 \
  CMD curl -fsS "http://127.0.0.1:${PORT}/api/" || exit 1

# --proxy-headers: behind the host's load balancer, rate limits must see the client's IP, not the proxy's.
CMD ["sh", "-c", "exec uvicorn serve:app --host 0.0.0.0 --port ${PORT} --workers 1 --proxy-headers --forwarded-allow-ips='*' --timeout-keep-alive 30"]
