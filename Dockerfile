# 后台新版界面（admin-web）在镜像里构建，宿主机不需要装 Node
FROM node:22-slim AS admin-web
WORKDIR /web
COPY admin-web/package.json admin-web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY admin-web/ ./
RUN npx vite build --outDir dist

FROM python:3.12-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

COPY pyproject.toml README.md ./
COPY src ./src
COPY --from=admin-web /web/dist/ ./src/nadou/static/admin/next/
COPY alembic.ini ./
COPY alembic ./alembic
COPY docker/entrypoint.sh ./docker/entrypoint.sh

RUN pip install --no-cache-dir .

EXPOSE 8000
ENTRYPOINT ["sh", "docker/entrypoint.sh"]
