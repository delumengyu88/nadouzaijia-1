"""协议文本解析：把上传的 .docx / .txt / .md 转成统一的 Markdown 正文，再切成小程序用的段落。

只用标准库（zipfile + xml.etree），不引入新依赖。

正文格式（存库的 ``body``）：

* 以 ``## `` 开头的行是章节标题（例如 ``## 第一条　定义``）。
* 其余非空行是正文段落，段落之间用空行隔开。
* 第一个标题之前的文字归入「前言」。
"""

from __future__ import annotations

import io
import re
import zipfile
from xml.etree import ElementTree as ET

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
MAX_UPLOAD = 5 * 1024 * 1024
MAX_UNZIPPED = 20 * 1024 * 1024
MAX_BODY = 200_000
PREFACE = "前言"
_HEADING = re.compile(r"^\s*第[一二三四五六七八九十百零〇\d]+[条章节]")
_APPENDIX = re.compile(r"^\s*附[件录]\s*[一二三四五六七八九十\d]*[：:　 ]")


class AgreementParseError(ValueError):
    pass


def _clean(text: str) -> str:
    text = text.replace("\u00a0", " ").replace("\r", "")
    return re.sub(r"[ \t]+\n", "\n", text).strip()


def _para_text(p: ET.Element) -> str:
    out: list[str] = []
    for node in p.iter():
        if node.tag == f"{W}t" and node.text:
            out.append(node.text)
        elif node.tag == f"{W}tab":
            out.append("　")
        elif node.tag in (f"{W}br", f"{W}cr"):
            out.append("\n")
    return _clean("".join(out))


def _style_is_heading(p: ET.Element) -> bool:
    style = p.find(f"{W}pPr/{W}pStyle")
    value = (style.get(f"{W}val") if style is not None else "") or ""
    return value.lower().startswith(("heading", "标题"))


def docx_paragraphs(data: bytes) -> list[tuple[str, bool]]:
    """(text, styled_heading) for every non-empty paragraph, tables flattened in order."""
    if len(data) > MAX_UPLOAD:
        raise AgreementParseError("文件超过 5MB")
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
        info = archive.getinfo("word/document.xml")
    except (zipfile.BadZipFile, KeyError):
        raise AgreementParseError("不是有效的 .docx 文件") from None
    if info.file_size > MAX_UNZIPPED:
        raise AgreementParseError("文档内容过大")
    xml = archive.read(info)
    head = xml[:4096].lower()
    if b"<!doctype" in head or b"<!entity" in xml[:65536].lower():
        raise AgreementParseError("文档包含不支持的内容")
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        raise AgreementParseError("文档内容无法解析") from None
    body = root.find(f"{W}body")
    if body is None:
        raise AgreementParseError("文档里没有正文")
    rows: list[tuple[str, bool]] = []
    for p in body.iter(f"{W}p"):
        text = _para_text(p)
        if text:
            rows.append((text, _style_is_heading(p)))
    return rows


def _decode(data: bytes) -> str:
    if len(data) > MAX_UPLOAD:
        raise AgreementParseError("文件超过 5MB")
    for enc in ("utf-8-sig", "gb18030"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    raise AgreementParseError("无法识别文本编码，请另存为 UTF-8")


def _to_body(rows: list[tuple[str, bool]]) -> tuple[str, str | None]:
    """Turn paragraphs into the stored body. The first short, non-heading line is the title."""
    title = None
    if rows and not _HEADING.match(rows[0][0]) and len(rows[0][0]) <= 40 and "\n" not in rows[0][0]:
        title = rows[0][0]
        rows = rows[1:]
    lines: list[str] = []
    for text, styled in rows:
        if styled or _HEADING.match(text) or _APPENDIX.match(text):
            if len(text) <= 60 and "\n" not in text:
                lines.append(f"## {text}")
                continue
        lines.append(text)
    return "\n\n".join(lines), title


def parse_upload(filename: str, data: bytes) -> dict:
    """→ {"title": str | None, "body": str, "sections": [...], "format": "docx" | "txt" | "md"}"""
    name = (filename or "").lower()
    if name.endswith(".docx"):
        body, title = _to_body(docx_paragraphs(data))
        fmt = "docx"
    elif name.endswith((".txt", ".md", ".markdown")):
        text = _decode(data)
        fmt = "md" if name.endswith((".md", ".markdown")) else "txt"
        if fmt == "md":
            body, title = _from_markdown(text)
        else:
            rows = [(_clean(x), False) for x in re.split(r"\n\s*\n|\n", text) if _clean(x)]
            body, title = _to_body(rows)
    else:
        raise AgreementParseError("只支持 .docx、.txt、.md 文件")
    body = normalize(body)
    if not body:
        raise AgreementParseError("没有读到正文")
    return {"title": title, "body": body, "sections": sections(body), "format": fmt}


def _from_markdown(text: str) -> tuple[str, str | None]:
    title = None
    out: list[str] = []
    for raw in text.replace("\r", "").split("\n"):
        line = raw.rstrip()
        m = re.match(r"^(#{1,6})\s+(.*\S)\s*$", line)
        if m:
            level, head = len(m.group(1)), m.group(2).strip()
            if level == 1 and title is None and not out:
                title = head
                continue
            out.append(f"## {head}")
        elif line.strip():
            out.append(line.strip())
    return "\n\n".join(out), title


def normalize(body: str) -> str:
    """Canonical form: ``\\n\\n`` between blocks, no trailing spaces."""
    blocks = [b.strip() for b in re.split(r"\n\s*\n", (body or "").replace("\r", ""))]
    lines: list[str] = []
    for block in blocks:
        for line in block.split("\n"):
            line = line.strip()
            if line:
                lines.append(line)
    return "\n\n".join(lines)


def sections(body: str) -> list[dict]:
    """→ [{"h": 标题, "ps": [段落…]}]；标题前的文字归入「前言」。"""
    result: list[dict] = []
    current: dict | None = None
    for block in normalize(body).split("\n\n") if body.strip() else []:
        if block.startswith("## "):
            current = {"h": block[3:].strip(), "ps": []}
            result.append(current)
            continue
        if current is None:
            current = {"h": PREFACE, "ps": []}
            result.append(current)
        current["ps"].append(block)
    return [s for s in result if s["h"] or s["ps"]]


def check_body(body: str) -> str:
    body = normalize(body)
    if not body:
        raise AgreementParseError("正文不能为空")
    if len(body) > MAX_BODY:
        raise AgreementParseError("正文过长")
    if not any(s["ps"] for s in sections(body)):
        raise AgreementParseError("正文里没有段落")
    return body
