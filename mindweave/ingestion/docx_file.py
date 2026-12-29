"""Word document (.docx) extractor using Python stdlib ZIP + XML parsing.

Preserves heading styles as Markdown ``#`` prefixes so section-based RAG
chunking splits Word documents naturally along their real section boundaries.
"""

from __future__ import annotations

import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from mindweave.ingestion.profile import build_column
from mindweave.ingestion.types import (
    CellValue,
    IngestError,
    LimitExceededError,
    ParsedColumn,
    ParsedTable,
    ParseLimits,
    ParseResult,
    TableKind,
)

_W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_MAX_XML_BYTES = 25 * 1024 * 1024


def _paragraph_text(elem: ET.Element) -> str:
    parts: list[str] = []
    for node in elem.iter():
        if node.tag == f"{_W_NS}t" and node.text:
            parts.append(node.text)
        elif node.tag == f"{_W_NS}tab":
            parts.append("\t")
        elif node.tag == f"{_W_NS}br":
            parts.append("\n")
    return "".join(parts).strip()


def _heading_level(elem: ET.Element) -> int | None:
    ppr = elem.find(f"{_W_NS}pPr")
    if ppr is None:
        return None
    pstyle = ppr.find(f"{_W_NS}pStyle")
    if pstyle is None:
        return None
    val = pstyle.attrib.get(f"{_W_NS}val", "")
    lowered = val.lower()
    if lowered == "title":
        return 1
    if lowered.startswith("heading"):
        suffix = lowered.removeprefix("heading").strip()
        if suffix.isdigit():
            return max(1, min(6, int(suffix)))
    return None


def _table_lines(tbl: ET.Element) -> list[str]:
    rows: list[str] = []
    for tr in tbl.findall(f"{_W_NS}tr"):
        cells: list[str] = []
        for tc in tr.findall(f"{_W_NS}tc"):
            cell_text = " ".join(
                text for p in tc.findall(f"{_W_NS}p") if (text := _paragraph_text(p))
            )
            cells.append(cell_text.strip())
        if any(cells):
            rows.append(" | ".join(cells))
    return rows


def parse_docx(path: Path, *, limits: ParseLimits) -> ParseResult:
    """Extract headings, paragraphs and tables from a .docx file into sections."""
    try:
        with zipfile.ZipFile(path, "r") as archive:
            if "word/document.xml" not in archive.namelist():
                raise IngestError("Invalid .docx file: missing word/document.xml")
            info = archive.getinfo("word/document.xml")
            if info.file_size > _MAX_XML_BYTES:
                raise LimitExceededError("Word document XML exceeds safe decompression limit")
            xml_bytes = archive.read("word/document.xml")
    except zipfile.BadZipFile as exc:
        raise IngestError("Unable to open .docx file: not a valid Word document") from exc
    except IngestError:
        raise
    except Exception as exc:
        raise IngestError("Unable to read .docx document") from exc

    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as exc:
        raise IngestError("Malformed XML inside .docx document") from exc

    body = root.find(f"{_W_NS}body")
    if body is None:
        raise IngestError("Word document has no body element")

    sections: list[tuple[str, str]] = []
    current_heading = "Overview"
    current_lines: list[str] = []

    def _flush() -> None:
        nonlocal current_lines
        content = "\n\n".join(line for line in current_lines if line.strip()).strip()
        if content:
            sections.append((current_heading, content))
        current_lines = []

    for child in body:
        if child.tag == f"{_W_NS}p":
            text = _paragraph_text(child)
            if not text:
                continue
            level = _heading_level(child)
            if level is not None:
                _flush()
                current_heading = text[:120]
                prefix = "#" * level
                current_lines.append(f"{prefix} {text}")
            else:
                current_lines.append(text)
        elif child.tag == f"{_W_NS}tbl":
            lines = _table_lines(child)
            if lines:
                current_lines.append("\n".join(lines))

    _flush()
    if not sections:
        raise IngestError("Word document contains no extractable text")
    if len(sections) > limits.max_pdf_pages:
        raise LimitExceededError(
            f"Word document has {len(sections)} sections; the limit is {limits.max_pdf_pages}"
        )

    raw_columns: list[list[CellValue]] = [
        [idx for idx in range(1, len(sections) + 1)],
        [heading for heading, _ in sections],
        [text for _, text in sections],
        [len(text) for _, text in sections],
    ]
    headers = ["page_number", "section", "text", "char_count"]
    columns: list[ParsedColumn] = [
        build_column(header, idx, raw_columns[idx], parse_strings=False)
        for idx, header in enumerate(headers)
    ]
    table = ParsedTable(
        name="pages",
        kind=TableKind.DOCUMENT,
        columns=columns,
        row_count=len(sections),
        rejected_rows=[],
        warnings=[],
    )
    return ParseResult(tables=[table], warnings=[], page_count=len(sections))
