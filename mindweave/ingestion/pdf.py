"""PDF document text extractor (PyMuPDF).

Each page becomes one row with a 1-based page number, extracted text and a
character count. Pages are kept separately so citations can reference page
numbers later. Scanned PDFs without a text layer are detected and flagged for
review; OCR is intentionally not performed in Phase 02.
"""

from __future__ import annotations

from pathlib import Path

import pymupdf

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


def parse_pdf(path: Path, *, limits: ParseLimits) -> ParseResult:
    try:
        document = pymupdf.open(path)
    except Exception as exc:  # PyMuPDF raises runtime errors for malformed files
        raise IngestError("Unable to open PDF: the file is not a valid PDF") from exc

    try:
        if not document.is_pdf:
            raise IngestError("Unable to open PDF: the file is not a valid PDF")
        if document.needs_pass:
            raise IngestError("Password-protected PDFs are not supported")
        page_count = int(document.page_count)
        if page_count <= 0:
            raise IngestError("PDF has no pages")
        if page_count > limits.max_pdf_pages:
            raise LimitExceededError(
                f"PDF has {page_count} pages; the limit is {limits.max_pdf_pages}"
            )

        pages: list[str] = []
        empty_pages = 0
        for page_index in range(page_count):
            text = document.load_page(page_index).get_text("text") or ""
            normalised = text.replace("\r\n", "\n").replace("\r", "\n").strip()
            if not normalised:
                empty_pages += 1
            pages.append(normalised)
    finally:
        document.close()

    warnings: list[str] = []
    if empty_pages == page_count:
        warnings.append(
            "No extractable text found (scanned PDF?); OCR is required before retrieval"
        )
    elif empty_pages:
        warnings.append(f"{empty_pages} of {page_count} page(s) have no extractable text")

    raw_columns: list[list[CellValue]] = [
        [page_number for page_number in range(1, page_count + 1)],
        list(pages),
        [len(text) for text in pages],
    ]
    headers = ["page_number", "text", "char_count"]
    columns: list[ParsedColumn] = [
        build_column(header, index, raw_columns[index], parse_strings=False)
        for index, header in enumerate(headers)
    ]

    table = ParsedTable(
        name="pages",
        kind=TableKind.DOCUMENT,
        columns=columns,
        row_count=page_count,
        rejected_rows=[],
        warnings=warnings,
    )
    return ParseResult(tables=[table], warnings=list(warnings), page_count=page_count)
