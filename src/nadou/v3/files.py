"""Title-list parsing for 批量检索 and xlsx reports for 整单下载."""

import csv
import io
import re
from datetime import datetime
from zoneinfo import ZoneInfo

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font

# 与小程序 utils/titles.js 同一套：空白、逗号、顿号、分号都切开；去掉行首序号和书名号。
# 序号里的顿号（2、片名）要先剥掉，再把剩下的顿号当分隔。不把「第二季」拼回上一题。
_SPLIT = re.compile(r"[ \t\n\r\f\v\u00a0\u3000,，、;；]+")
_NUM_PAREN = re.compile(r"(^|[\s,，;；])[（(]\s*\d+\s*[）)]\s*")
_NUM_MARK = re.compile(r"(^|[\s,，;；])\d+\s*[.、)）]\s*")
_EDGE_MARKS = "《》\"'“”"
MAX_UPLOAD = 5 * 1024 * 1024
_HEADERS = {"片名", "节目名", "节目名称", "节目", "title", "name", "program"}


def normalize_numbers(text: str) -> str:
    text = _NUM_PAREN.sub(r"\1", text or "")
    return _NUM_MARK.sub(r"\1", text)


def clean_title(raw: str) -> str:
    text = normalize_numbers(raw or "").strip()
    return text.strip(_EDGE_MARKS).strip()


def parse_titles(body: bytes, content_type: str) -> dict:
    """Return {titles, invalid_rows}. xlsx/csv: first column; a header row is skipped."""
    if len(body) > MAX_UPLOAD:
        raise ValueError("文件超过 5MB")
    cells: list[str] = []
    if body[:2] == b"PK":
        wb = load_workbook(io.BytesIO(body), read_only=True, data_only=True)
        for row in wb.worksheets[0].iter_rows(values_only=True):
            cells.append("" if not row or row[0] is None else str(row[0]))
    elif "csv" in content_type:
        for row in csv.reader(io.StringIO(body.decode("utf-8-sig", errors="replace"))):
            cells.append(row[0] if row else "")
    else:
        cells = [body.decode("utf-8-sig", errors="replace")]
    titles, invalid = [], []
    header_checked = False
    for i, raw in enumerate(cells, start=1):
        for part in _SPLIT.split(normalize_numbers(raw or "")):
            text = clean_title(part)
            if not text:
                continue
            if not header_checked:
                header_checked = True
                if text.lower() in _HEADERS:
                    continue
            if len(text) > 100 or not re.search(r"[\w\u4e00-\u9fff]", text):
                invalid.append({"row": i, "text": part.strip()[:100]})
                continue
            if text not in titles:
                titles.append(text)
    return {"titles": titles[:200], "invalid_rows": invalid, "truncated": len(titles) > 200}


BEIJING = ZoneInfo("Asia/Shanghai")
DISCLAIMER = "线索仅供参考，以平台实际为准"
_BAD_NAME = re.compile(r'[\\/:*?"<>|\x00-\x1f\x7f]+')


def report_meta(exported_at: datetime, updated_to: datetime | None) -> str:
    """The line above the header: export time, data date and the disclaimer."""
    stamp = exported_at.astimezone(BEIJING).strftime("%Y-%m-%d %H:%M")
    parts = [f"导出时间：{stamp}（北京时间）"]
    if updated_to is not None:
        day = updated_to.astimezone(BEIJING)
        parts.append(f"数据更新至：{day.month}月{day.day}日")
    parts.append(DISCLAIMER)
    return "　｜　".join(parts)


def safe_filename_part(text: str, limit: int = 40) -> str:
    """Strip characters that break file names on Windows/macOS/WeChat."""
    cleaned = _BAD_NAME.sub("_", text or "").strip(" ._")
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned[:limit].strip(" ._") or "节目"


def report_stamp(when: datetime) -> str:
    return when.astimezone(BEIJING).strftime("%Y%m%d%H%M")


def download_name(kind: str, ext: str, when: datetime) -> str:
    """下载文件统一命名：飞刀帮-YYYYMMDD-HHMM-类型.扩展名（下载那一刻，北京时间）。"""
    return f"飞刀帮-{when.astimezone(BEIJING).strftime('%Y%m%d-%H%M')}-{kind}.{ext}"


def _meta_row(ws, meta: str | None, ncols: int) -> None:
    if not meta:
        return
    ws.append([meta] + [""] * (ncols - 1))
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=ncols)
    cell = ws.cell(1, 1)
    cell.font = Font(size=10, color="666666")
    cell.alignment = Alignment(vertical="center", wrap_text=True)
    ws.row_dimensions[1].height = 30


def search_report(result: dict, meta: str | None = None) -> bytes:
    """One row per exact listing. Fuzzy programs are left out of the file.

    A query whose snapshot has only fuzzy programs, or none, is one 未命中 row.
    Locked rows stay masked in the file too: no 首次上架, 最近上架 is the coarse period.
    ``meta`` (see report_meta) goes in a merged first row above the header.
    """
    wb = Workbook()
    ws = wb.active
    ws.title = "检索结果"
    header = ["检索词", "节目", "匹配", "是否解锁", "平台", "平台类型", "首次上架", "最近上架"]
    _meta_row(ws, meta, len(header))
    ws.append(header)
    for q in result["results"]:
        programs = [p for p in q.get("programs") or [] if p.get("match") == "exact"]
        if not programs:
            ws.append([q["query"], "", "未命中", "", "", "", "", ""])
            continue
        for p in programs:
            for x in p["listings"]:
                row_open = x.get("unlocked")
                if row_open is None:
                    row_open = bool(p.get("unlocked"))
                if row_open:
                    ws.append(
                        [
                            q["query"],
                            p["program_name"],
                            "精准",
                            "是",
                            x["platform_name"],
                            x["platform_type"],
                            x.get("first_seen_on") or "",
                            x.get("last_seen_on") or "",
                        ]
                    )
                else:
                    ws.append(
                        [
                            q["query"],
                            p["program_name"],
                            "精准",
                            "否",
                            x["platform_label"],
                            x["platform_type"],
                            "",
                            "",
                        ]
                    )
    for col, width in zip("ABCDEFGH", (22, 22, 8, 10, 22, 10, 14, 14), strict=True):
        ws.column_dimensions[col].width = width
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()



def _detected_at(listing) -> datetime:
    return listing.last_seen_on or listing.first_seen_on or datetime.min.replace(tzinfo=BEIJING)


def latest_shot_per_program(items: list[dict], listed: dict) -> dict[str, str]:
    """program_name -> listing_id：该节目里检测日期（最近上架）最新、且有截图的那条命中。

    日期相同按 listing_id 取大的，保证每次导出选到同一张。
    """
    best: dict[str, tuple] = {}
    for item in items:
        lid = item.get("listing_id") or ""
        row = listed.get(lid)
        if row is None or not (row.shot_key or row.source_frame_key):
            continue
        program = item.get("program_name") or ""
        key = (_detected_at(row), lid)
        if program not in best or key > best[program][0]:
            best[program] = (key, lid)
    return {program: lid for program, (_, lid) in best.items()}

def clue_report(items: list[dict], thumbs: dict | None = None, meta: str | None = None) -> bytes:
    """线索记录 export: one row per unlocked platform, grouped by program.

    ``thumbs`` maps listing_id -> clue_shots.Thumb. A thumb with data is embedded in
    the 截图 column; otherwise the cell says why (无截图 / 截图获取失败 / ...).
    No image links are written.
    """
    from openpyxl.drawing.image import Image as XlImage

    thumbs = thumbs or {}
    rows = sorted(items, key=lambda i: i.get("program_name") or "")
    # 每个节目选中的那张图（thumbs 里只有这些 listing），放到该节目第一行。
    program_thumb: dict[str, object] = {}
    for i in rows:
        program = i.get("program_name") or ""
        t = thumbs.get(i.get("listing_id") or "")
        if t is not None and t.data and program not in program_thumb:
            program_thumb[program] = t
    wb = Workbook()
    ws = wb.active
    ws.title = "线索记录"
    header = ["节目", "匹配", "平台", "平台类型", "首次上架", "最近上架", "截图"]
    _meta_row(ws, meta, len(header))
    ws.append(header)
    seen: set[tuple[str, str]] = set()
    programs_seen: set[str] = set()
    for i in rows:
        key = (i.get("program_name") or "", i.get("listing_id") or "")
        if key in seen:
            continue
        seen.add(key)
        program = i.get("program_name") or ""
        first_of_program = program not in programs_seen
        programs_seen.add(program)
        thumb = program_thumb.get(program) if first_of_program else None
        has_image = bool(thumb is not None and thumb.data)
        # 4.0.7：截图只放在该节目第一行；其他行截图列留空，不写提示语。
        note = ""
        ws.append(
            [
                i.get("program_name") or "",
                "模糊" if i.get("match") == "fuzzy" else "精准",
                i.get("platform_name") or "",
                i.get("platform_type") or "",
                i.get("first_seen_on") or "",
                i.get("last_seen_on") or "",
                note,
            ]
        )
        r = ws.max_row
        if has_image:
            pic = XlImage(io.BytesIO(thumb.data))
            pic.width, pic.height = thumb.width, thumb.height
            ws.add_image(pic, f"G{r}")
            # row height is in points (1px = 0.75pt) plus a little padding
            ws.row_dimensions[r].height = round((thumb.height + 6) * 0.75, 1)
    if len(seen) == 0:
        ws.append(["暂无已解锁的节目", "", "", "", "", "", ""])
    for col, width in zip("ABCDEFG", (24, 8, 22, 10, 14, 14, 35), strict=True):
        ws.column_dimensions[col].width = width
    for row in ws.iter_rows(min_row=3 if meta else 2):
        for cell in row:
            cell.alignment = Alignment(vertical="center")
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
