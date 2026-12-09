# Stage 1: Build Vue 3 + Vite + Tailwind frontend (aligned with Usagi-org/ai-goofish-monitor)
FROM node:22-slim AS frontend-builder

WORKDIR /web-ui
COPY web-ui/package.json web-ui/package-lock.json* ./
RUN npm ci --no-audit --no-fund || npm install --no-audit --no-fund

COPY web-ui/ ./
RUN npm run build

# Stage 2: FastAPI + Saltfish Python runtime + Headless Chromium
FROM python:3.13-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Shanghai \
    SALTFISH_CHROME_BIN=/usr/bin/chromium \
    SALTFISH_HEADLESS=1

RUN apt-get update && apt-get install -y --no-install-recommends \
    chromium \
    fonts-noto-cjk \
    ca-certificates \
    curl \
    tzdata \
    && rm -rf /var/lib/apt/lists/*

RUN apt-get update && apt-get install -y --no-install-recommends \
    libgomp1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY pyproject.toml requirements.txt ./
COPY src ./src
RUN pip install --no-cache-dir -r requirements.txt \
    && pip install --no-cache-dir --no-deps -e .

COPY --from=frontend-builder /web-ui/dist ./web-ui/dist
COPY config.yaml ./
COPY watchlist.example.yaml ./watchlist.yaml

RUN mkdir -p /app/data/accounts /app/data/candidates /app/data/alerts /app/data/decisions

EXPOSE 8765

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8765/api/auth/status || exit 1

CMD ["python", "-m", "saltfish", "web", "--host", "0.0.0.0", "--port", "8765"]
