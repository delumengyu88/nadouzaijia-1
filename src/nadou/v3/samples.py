"""Synthetic W3 source in the expected field format, for tests and local runs before the
cross-account read access to 大刀's bucket exists. Every value is made up.

Matrix columns (待大刀确认): task_id, filename, 片名, 平台, completed_at, status, hit_type,
timestamps. Filename: ``<公网|专网>_<平台>_<片名>_<YYYYMMDD>.mp4`` (date taken from here).
"""

import csv
import io
import json
from datetime import datetime, timedelta
from pathlib import Path

from PIL import Image, ImageDraw

PLATFORMS = [
    ("广东移动IPTV", "专网"),
    ("北京歌华有线", "公网"),
    ("江苏电信IPTV", "专网"),
    ("腾讯视频APP", "公网"),
    ("银河奇异果OTT", "公网"),
    ("某某短剧小程序", "公网"),
    ("四川移动", "公网"),  # no type keyword: 待分类
]
PROGRAMS = ["狂飙", "繁花", "漫长的季节", "三体", "庆余年 第二季", "Friends", "test_样例"]


def frame_jpeg(text: str, size=(640, 360)) -> bytes:
    image = Image.new("RGB", size, (30, 60, 120))
    draw = ImageDraw.Draw(image)
    for i in range(0, size[0], 40):
        draw.line([(i, 0), (i, size[1])], fill=(60, 90, 160))
    draw.rectangle([40, 40, 600, 320], outline=(240, 240, 240), width=4)
    draw.text((60, 160), text, fill=(255, 255, 0))
    out = io.BytesIO()
    image.save(out, "JPEG", quality=85)
    return out.getvalue()


def build(
    now: datetime,
    *,
    programs=PROGRAMS,
    platforms=PLATFORMS,
    start_task: int = 1,
    days_back: int = 40,
    unfinished: int = 1,
) -> tuple[bytes, bytes, dict[str, bytes]]:
    """(matrix_csv, manifest_json, {object_key: jpeg}) under prefix w2-index-export/."""
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(
        ["task_id", "filename", "片名", "平台", "completed_at", "status", "hit_type", "timestamps"]
    )
    entries, frames = [], {}
    task = start_task
    for pi, program in enumerate(programs):
        for qi, (platform, network) in enumerate(platforms):
            if (pi + qi) % 3 == 2:
                continue
            day = now - timedelta(days=days_back - pi * 3 - qi)
            tid = f"T{task:06d}"
            task += 1
            fname = f"{network}_{platform}_{program.replace(' ', '')}_{day:%Y%m%d}.mp4"
            done = day + timedelta(hours=6)
            ts = f"00:{(pi * 7 + qi) % 60:02d}:{(qi * 13) % 60:02d}"
            status = "done" if task % 17 else "running"
            w.writerow([tid, fname, program, platform, done.isoformat(), status, "consensus", ts])
            key = f"w2-index-export/frames/{tid}/{ts.replace(':', '-')}.jpg"
            entries.append({"task_id": tid, "program_name": program, "path": key})
            frames[key] = frame_jpeg(f"{program} @ {platform} {ts}")
    for i in range(unfinished):
        w.writerow(
            [
                f"T9{i:05d}",
                f"公网_腾讯视频APP_三体_{now:%Y%m%d}.mp4",
                "三体",
                "腾讯视频APP",
                "",
                "running",
                "consensus",
                "00:00:01",
            ]
        )
    manifest = json.dumps({"entries": entries}, ensure_ascii=False).encode()
    return buf.getvalue().encode("utf-8-sig"), manifest, frames


def write_dir(target: Path, now: datetime) -> Path:
    matrix, manifest, frames = build(now)
    target.mkdir(parents=True, exist_ok=True)
    (target / "片名平台矩阵.csv").write_bytes(matrix)
    (target / "frames_manifest.json").write_bytes(manifest)
    for key, data in frames.items():
        path = target / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    rights = "正名,别名,又名,英文名\n繁花,,,Blossoms Shanghai\n"
    (target / "维权片单.csv").write_text(rights, encoding="utf-8")
    return target


if __name__ == "__main__":
    import sys

    from nadou.text import RecordAge

    out = write_dir(
        Path(sys.argv[1] if len(sys.argv) > 1 else "w3-sample"), datetime.now(RecordAge.TZ)
    )
    print(f"样例数据已写到 {out}")
