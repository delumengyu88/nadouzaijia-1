"""Synthetic W3 source in the real field format from 大刀, for tests and local runs
before cross-account read access exists. Values are made up; the shape is not.

w2-index-export/片名平台矩阵.csv (UTF-8 BOM): 节目名称,平台,出现帧数,task_id列表,覆盖平台数
task_id列表 is a comma-separated list (csv-quoted when it contains commas).

frames_manifest.json: {"entries":[{"task_id","program_name","ts","frame","path"}, ...]}

日期不在矩阵里，由 ``w2-index-export/任务列表.csv``（task_id, filename,
completed_at, 网络类型, status）补上；文件名形如
``<公网|专网>_<平台>_<片名>_<YYYYMMDD>.mp4``。旧格式无前缀时按文件名规则推断五分类。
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
    ("示例未知平台", "公网"),  # no type keyword: 待分类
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


def _tid(n: int) -> str:
    return f"{n:08x}"


def build(
    now: datetime,
    *,
    programs=PROGRAMS,
    platforms=PLATFORMS,
    start_task: int = 1,
    days_back: int = 40,
) -> tuple[bytes, bytes, dict[str, bytes], bytes]:
    """(matrix_csv, manifest_json, {object_key: jpeg}, tasks_csv)."""
    groups: dict[tuple[str, str], list] = {}
    entries, frames = [], {}
    tasks_rows = []
    task = start_task
    for pi, program in enumerate(programs):
        for qi, (platform, network) in enumerate(platforms):
            if (pi + qi) % 3 == 2:
                continue
            day = now - timedelta(days=days_back - pi * 3 - qi)
            tid = _tid(task)
            task += 1
            ts = f"00:{(pi * 7 + qi) % 60:02d}:{(qi * 13) % 60:02d}"
            frame = ts.replace(":", "-") + ".jpg"
            key = f"w2-index-export/frames/{tid}/{frame}"
            fname = f"{network}_{platform}_{program.replace(' ', '')}_{day:%Y%m%d}.mp4"
            done = day + timedelta(hours=6)
            groups.setdefault((program, platform), []).append((tid, day, done, ts, key, fname))
            entries.append(
                {
                    "task_id": tid,
                    "program_name": program,
                    "ts": ts,
                    "frame": frame,
                    "path": key,
                }
            )
            frames[key] = frame_jpeg(f"{program} @ {platform} {ts}")
            tasks_rows.append((tid, fname, done.isoformat(), network, "done"))
            # A second, earlier sighting on the first platform of 狂飙, to exercise
            # comma-separated task_id列表 and first/last seen.
            if program == "狂飙" and qi == 0:
                earlier = day - timedelta(days=20)
                tid2 = _tid(task)
                task += 1
                ts2, frame2 = "00:00:10", "00-00-10.jpg"
                key2 = f"w2-index-export/frames/{tid2}/{frame2}"
                fname2 = f"{network}_{platform}_{program}_{earlier:%Y%m%d}.mp4"
                groups[(program, platform)].append(
                    (tid2, earlier, earlier + timedelta(hours=6), ts2, key2, fname2)
                )
                entries.append(
                    {
                        "task_id": tid2,
                        "program_name": program,
                        "ts": ts2,
                        "frame": frame2,
                        "path": key2,
                    }
                )
                frames[key2] = frame_jpeg(f"{program} @ {platform} {ts2}")
                tasks_rows.append(
                    (tid2, fname2, (earlier + timedelta(hours=6)).isoformat(), network, "done")
                )

    # Real-catalog extras: cancelled / duplicate / test files / old no-prefix
    # names / OCR platform titles. These exercise import rules without changing
    # the main program×platform coverage used by search tests.
    def _extra_task(
        fname, network, status, day_offset, program=None, platform=None, with_frame=False
    ):
        nonlocal task
        day = now - timedelta(days=day_offset)
        done = day + timedelta(hours=6)
        tid = _tid(task)
        task += 1
        tasks_rows.append((tid, fname, done.isoformat(), network, status))
        if program and platform:
            ts, frame = "00:01:00", "00-01-00.jpg"
            key = f"w2-index-export/frames/{tid}/{frame}"
            groups.setdefault((program, platform), []).append((tid, day, done, ts, key, fname))
            if with_frame:
                entries.append(
                    {
                        "task_id": tid,
                        "program_name": program,
                        "ts": ts,
                        "frame": frame,
                        "path": key,
                    }
                )
                frames[key] = frame_jpeg(f"{program} @ {platform} {ts}")
        return tid

    _extra_task("专网_广东移动IPTV_作废片_20260101.mp4", "专网", "cancelled", 10)
    _extra_task("专网_广东移动IPTV_重复片_20260102.mp4", "专网", "duplicate", 9)
    _extra_task("test_10mb.mp4", "其他", "done", 8, program="测试大文件", platform="广东移动IPTV")
    _extra_task("quick_test.mp4", "其他", "done", 7, program="快速测试", platform="广东移动IPTV")
    _extra_task(
        "电信IPTV-理想之城.mp4",
        "其他",
        "done",
        5,
        program="理想之城",
        platform="江苏电信",
        with_frame=True,
    )
    _extra_task(
        "北京移动IPTV-视嘉影视.mp4",
        "",
        "done",
        4,
        program="新闻联播",
        platform="北京移动",
        with_frame=True,
    )
    _extra_task(
        "专网_广东移动IPTV_未来电视_20260301.mp4",
        "专网",
        "done",
        6,
        program="未来电视",
        platform="广东移动IPTV",
        with_frame=True,
    )
    _extra_task(
        "公网_腾讯视频APP_腾讯视频_20260302.mp4",
        "公网",
        "done",
        6,
        program="腾讯视频",
        platform="腾讯视频APP",
        with_frame=True,
    )
    cancelled_only = _extra_task("专网_广东移动IPTV_作废入库_20260103.mp4", "专网", "cancelled", 11)
    # A matrix row whose only task is cancelled should be excluded.
    groups.setdefault(("作废入库", "广东移动IPTV"), []).append(
        (
            cancelled_only,
            now - timedelta(days=11),
            now - timedelta(days=11),
            "00:00:00",
            "",
            "专网_广东移动IPTV_作废入库_20260103.mp4",
        )
    )

    coverage = {}
    for program, platform in groups:
        coverage[program] = coverage.get(program, 0) + 1
    buf = io.StringIO()
    buf.write("\ufeff")
    w = csv.writer(buf)
    w.writerow(["节目名称", "平台", "出现帧数", "task_id列表", "覆盖平台数"])
    for (program, platform), sightings in groups.items():
        ids = ",".join(s[0] for s in sightings)
        frames_n = 1000 * len(sightings) + 17
        w.writerow([program, platform, frames_n, ids, coverage[program]])

    tbuf = io.StringIO()
    tbuf.write("\ufeff")
    tw = csv.writer(tbuf)
    tw.writerow(["task_id", "filename", "completed_at", "网络类型", "status"])
    tw.writerows(tasks_rows)
    manifest = json.dumps({"entries": entries}, ensure_ascii=False).encode()
    return buf.getvalue().encode("utf-8"), manifest, frames, tbuf.getvalue().encode("utf-8")


def frames_index(now: datetime, **kwargs) -> bytes:
    """对照表 for the sample matrix. Also includes two orphan OCR tasks (待确认)."""
    matrix, manifest, _frames, _tasks = build(now, **kwargs)
    import json as _json

    entries = _json.loads(manifest)["entries"]
    # program -> platforms from the matrix
    text = matrix.decode("utf-8-sig")
    reader = csv.reader(io.StringIO(text))
    next(reader)
    platforms_of: dict[str, list[str]] = {}
    tasks_of: dict[tuple[str, str], list[str]] = {}
    for row in reader:
        if len(row) < 4:
            continue
        program, platform, _n, ids = row[0], row[1], row[2], row[3]
        platforms_of.setdefault(program, [])
        if platform not in platforms_of[program]:
            platforms_of[program].append(platform)
        tasks_of[(program, platform)] = [x for x in ids.replace("，", ",").split(",") if x]

    buf = io.StringIO()
    buf.write("﻿")
    writer = csv.writer(buf)
    writer.writerow(["节目名称", "平台", "task_id", "时间点", "帧路径", "帧URL"])
    used = set()
    for entry in entries:
        program = entry["program_name"]
        tid = entry["task_id"]
        platform = None
        for plat in platforms_of.get(program, []):
            if tid in tasks_of.get((program, plat), []):
                platform = plat
                break
        if platform is None:
            continue
        path = entry["path"]
        # Fake CDN URL — tests assert this never appears in API payloads.
        url = f"https://xiaoxiaole.youroem.cn/{path}"
        writer.writerow([program, platform, tid, entry["ts"], path, url])
        used.add((program, platform, tid))
    # Orphan frames: not in the task catalog, platform from first-frame OCR.
    writer.writerow(
        [
            "三国演义",
            "NewTV",
            "3e72ff66",
            "00:01:00",
            "w2-index-export/frames/3e72ff66/00-01-00.jpg",
            "https://xiaoxiaole.youroem.cn/w2-index-export/frames/3e72ff66/00-01-00.jpg",
        ]
    )
    writer.writerow(
        [
            "我们这一家",
            "广东IPTV",
            "ea1e8102",
            "00:02:00",
            "w2-index-export/frames/ea1e8102/00-02-00.jpg",
            "https://xiaoxiaole.youroem.cn/w2-index-export/frames/ea1e8102/00-02-00.jpg",
        ]
    )
    return buf.getvalue().encode("utf-8")


def write_dir(target: Path, now: datetime) -> Path:
    matrix, manifest, frames, tasks = build(now)
    target.mkdir(parents=True, exist_ok=True)
    export = target / "w2-index-export"
    export.mkdir(parents=True, exist_ok=True)
    (export / "片名平台矩阵.csv").write_bytes(matrix)
    (target / "frames_manifest.json").write_bytes(manifest)
    (export / "任务列表.csv").write_bytes(tasks)
    (export / "节目_平台_帧路径对照.csv").write_bytes(frames_index(now))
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
