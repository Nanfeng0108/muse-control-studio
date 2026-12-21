# Stage 1: Build Frontend
FROM node:22-alpine AS frontend-builder

WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# Stage 2: FastAPI Runtime + Static Frontend
FROM python:3.11-slim

ARG PIP_INDEX_URL=https://pypi.org/simple

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Shanghai \
    MUSE_DATA_DIR=/data \
    MUSE_DB_PATH=/data/muse_cp.db \
    MUSE_UPLOADS_DIR=/data/uploads \
    MUSE_PUBLIC_URL=http://localhost:18300

RUN pip install --no-cache-dir -i "${PIP_INDEX_URL}" \
    "fastapi>=0.115.0" \
    "uvicorn[standard]>=0.30.0" \
    "pydantic>=2.9.0" \
    "httpx[socks]>=0.27.0"

COPY backend/ /app/backend/
COPY --from=frontend-builder /build/frontend/dist/ /app/frontend/dist/

RUN mkdir -p /data/uploads

EXPOSE 18300

CMD ["python3", "-m", "uvicorn", "app.main:app", "--app-dir", "/app/backend", "--host", "0.0.0.0", "--port", "18300"]
