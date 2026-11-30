"""Title-list parsing for 批量检索 and xlsx reports for 整单下载."""

import csv
import io
import re

from openpyxl import Workbook, load_workbook

_SPLIT = re.compile(r"[\n\r,，、;；\t]+")
MAX_UPLOAD = 5 * 1024 * 1024
_HEADERS = {"片名", "节目名", "节目名称", "节目", "title", "name", "program"}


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
        cells = _SPLIT.split(body.decode("utf-8-sig", errors="replace"))
    titles, invalid = [], []
    for i, raw in enumerate(cells, start=1):
        text = raw.strip().strip("《》\"'“”")
        if i == 1 and text.lower() in _HEADERS:
            continue
        if not text:
            continue
        if len(text) > 100 or not re.search(r"[\w\u4e00-\u9fff]", text):
            invalid.append({"row": i, "text": raw[:100]})
            continue
        if text not in titles:
            titles.append(text)
    return {"titles": titles[:200], "invalid_rows": invalid, "truncated": len(titles) > 200}


def search_report(result: dict) -> bytes:
    """One row per exact listing. Fuzzy programs are left out of the file.

    A query whose snapshot has only fuzzy programs, or none, is one 未命中 row.
    Locked rows stay masked in the file too.
    """
    wb = Workbook()
    ws = wb.active
    ws.title = "检索结果"
    ws.append(["检索词", "节目", "匹配", "是否解锁", "平台", "平台类型", "上架日期/时间"])
    for q in result["results"]:
        programs = [p for p in q.get("programs") or [] if p.get("match") == "exact"]
        if not programs:
            ws.append([q["query"], "", "未命中", "", "", "", ""])
            continue
        for p in programs:
            for x in p["listings"]:
                if p["unlocked"]:
                    ws.append(
                        [
                            q["query"],
                            p["program_name"],
                            "精准",
                            "是",
                            x["platform_name"],
                            x["platform_type"],
                            x["first_seen_on"] or "",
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
                            x["period"],
                        ]
                    )
    for col, width in zip("ABCDEFG", (18, 22, 8, 8, 22, 10, 14), strict=True):
        ws.column_dimensions[col].width = width
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
