"""Upload one backup file to COS: ``python -m nadou backup-upload FILE``.

Uses NADOU_BACKUP_COS_* (a key that can only write the backup prefix). Streams the file,
then checks the object size with HEAD. Prints the object key; exit 1 on any failure.
"""

import os
import sys
from pathlib import Path
from urllib.parse import quote

import httpx

from nadou.v3.storage import CosStorage


def run(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: python -m nadou backup-upload FILE")
        return 2
    path = Path(argv[0])
    env = os.environ
    need = (
        "NADOU_BACKUP_COS_SECRET_ID",
        "NADOU_BACKUP_COS_SECRET_KEY",
        "NADOU_BACKUP_COS_BUCKET",
        "NADOU_BACKUP_COS_REGION",
    )
    if not path.is_file() or not all(env.get(k) for k in need):
        print("备份文件不存在或 NADOU_BACKUP_COS_* 未配置")
        return 1
    cos = CosStorage(*(env[k] for k in need))
    prefix = env.get("NADOU_BACKUP_COS_PREFIX", "db-backup").strip("/")
    key = f"/{prefix}/{path.name}"
    size = path.stat().st_size
    try:
        with path.open("rb") as f:
            headers = {
                "Host": cos.host,
                "Authorization": cos._sign("put", key, 3600),
                "Content-Type": "application/octet-stream",
                "Content-Length": str(size),
            }
            r = httpx.put(
                f"https://{cos.host}{quote(key)}",
                content=f,
                headers=headers,
                timeout=httpx.Timeout(600.0, connect=10.0),
            )
        if r.status_code != 200:
            print(f"上传失败：HTTP {r.status_code}")
            return 1
        head = httpx.head(
            f"https://{cos.host}{quote(key)}",
            headers={"Host": cos.host, "Authorization": cos._sign("head", key, 600)},
            timeout=30,
        )
        if head.status_code == 200 and int(head.headers.get("content-length", -1)) != size:
            print("上传后大小不一致")
            return 1
    except httpx.HTTPError as exc:
        print(f"上传失败：{type(exc).__name__}")
        return 1
    print(key)
    return 0


if __name__ == "__main__":
    raise SystemExit(run(sys.argv[1:]))
