#!/bin/sh
# 在仓库根目录起本地验收环境。需要 Docker Desktop。不需要本机 Node 或 Postgres。
set -eu
cd "$(dirname "$0")/.."
if [ ! -f .env.acceptance ]; then
  cp .env.acceptance.example .env.acceptance
  echo "已生成本地 .env.acceptance（测试口令，仅本机）。"
fi
docker compose -f docker/acceptance/docker-compose.yml --env-file .env.acceptance up --build -d
i=0
while [ "$i" -lt 60 ]; do
  if curl -fsS http://127.0.0.1:8000/healthz >/dev/null 2>&1; then
    echo "验收后端已就绪。管理后台在本机 8000 端口的 /admin/ 。"
    echo "小程序指向本机：sh scripts/acceptance-miniprogram.sh"
    exit 0
  fi
  i=$((i + 1))
  sleep 3
done
docker compose -f docker/acceptance/docker-compose.yml --env-file .env.acceptance logs --tail 80
echo "验收后端没有在预期时间内就绪。" >&2
exit 1
