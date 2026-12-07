#!/bin/sh
set -eu
echo "等待数据库可以连接"
python - <<'PY'
import os
import sys
import time

from sqlalchemy import create_engine, text

url = os.environ.get("DATABASE_URL", "")
if not url:
    print("没有数据库连接配置，启动停止。", file=sys.stderr)
    sys.exit(1)
last = "未知原因"
for attempt in range(1, 31):
    try:
        engine = create_engine(url)
        with engine.connect() as conn:
            conn.execute(text("select 1"))
        engine.dispose()
        print("数据库已就绪")
        sys.exit(0)
    except Exception as exc:
        last = exc.__class__.__name__
        print(f"数据库还没就绪（{attempt}/30）：{last}", file=sys.stderr)
        time.sleep(2)
print(f"数据库一直没有就绪（{last}），没有开始迁移。", file=sys.stderr)
sys.exit(1)
PY
echo "开始迁移"
if ! alembic upgrade head; then
  echo "迁移失败。上面是数据库报出的原因。服务没有启动。" >&2
  exit 1
fi
echo "迁移完成"
if [ "${NADOU_ALLOW_DEV_SEED:-0}" = "1" ]; then
  python -m nadou seed-demo
fi
if [ "${NADOU_ACCEPTANCE:-0}" = "1" ]; then
  if ! python -m nadou seed-acceptance; then
    echo "验收数据没有写入。请看上面的原因。服务没有启动。" >&2
    exit 1
  fi
fi
exec uvicorn nadou.main:app --host 0.0.0.0 --port 8000 \
  --workers "${NADOU_WEB_CONCURRENCY:-2}"
