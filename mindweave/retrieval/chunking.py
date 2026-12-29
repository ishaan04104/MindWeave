"""Document-aware chunking strategies preserving exact character offsets.

Every chunker yields ``TextSegment(start, end, text, heading)`` where
``source[start:end]`` matches the original Parquet text so citations can
re-slice and re-verify sensitivity policy live at view time.
"""

from __future__ import annotations

import enum
import re
from dataclasses import dataclass

_DEFAULT_SECTION_RE = re.compile(
    r"^(?:"
    r"#{1,6}\s+.+"
    r"|(?:section|chapter|article|policy)\s+\d+(?:\.\d+)*[:.\s-].*"
    r"|\d+(?:\.\d+){0,3}[.)]\s+[A-Z][^\n]{2,100}"
    r"|[A-Z][A-Z0-9 &/,:-]{3,60}"
    r")$",
    re.MULTILINE,
)

_TOKEN_EST_RE = re.compile(r"\S+")
_PAGE_SAFETY_CAP = 8_192


class ChunkingStrategy(enum.StrEnum):
    FIXED = "fixed"
    SECTION = "section"
    PAGE = "page"
    DELIMITER = "delimiter"


@dataclass(frozen=True, slots=True)
class ChunkingConfig:
    strategy: ChunkingStrategy = ChunkingStrategy.SECTION
    chunk_size: int = 1200
    chunk_overlap: int = 160
    delimiter: str = "\n\n"
    section_pattern: str | None = None


@dataclass(frozen=True, slots=True)
class TextSegment:
    start: int
    end: int
    text: str
    heading: str | None = None


def estimate_tokens(text: str) -> int:
    """Fast deterministic token estimate without loading a tokenizer."""
    return len(_TOKEN_EST_RE.findall(text))


def decode_delimiter(raw: str) -> str:
    """Interpret common escaped delimiter literals entered in forms/JSON."""
    if not raw:
        return "\n\n"
    return raw.replace("\\n", "\n").replace("\\r", "\r").replace("\\t", "\t")


def _trim_segment(
    source: str, raw_start: int, raw_end: int, heading: str | None
) -> TextSegment | None:
    slice_text = source[raw_start:raw_end]
    stripped = slice_text.strip()
    if not stripped:
        return None
    leading = len(slice_text) - len(slice_text.lstrip())
    trailing = len(slice_text) - len(slice_text.rstrip())
    start = raw_start + leading
    end = raw_end - trailing
    return TextSegment(start=start, end=end, text=source[start:end], heading=heading)


def _split_fixed(
    source: str,
    base_start: int,
    base_end: int,
    chunk_size: int,
    chunk_overlap: int,
    heading: str | None = None,
) -> list[TextSegment]:
    size = max(64, chunk_size)
    overlap = max(0, min(chunk_overlap, size - 1))
    step = max(1, size - overlap)
    segments: list[TextSegment] = []
    cursor = base_start
    while cursor < base_end:
        target_end = min(base_end, cursor + size)
        end = target_end
        # Prefer breaking on whitespace near the end of the window so words stay intact.
        if target_end < base_end:
            search_floor = cursor + max(32, size // 2)
            window = source[search_floor:target_end]
            break_pos = max(window.rfind("\n"), window.rfind(". "), window.rfind(" "))
            if break_pos > 0:
                end = search_floor + break_pos + (1 if window[break_pos] != "\n" else 0)
        segment = _trim_segment(source, cursor, end, heading)
        if segment is not None:
            segments.append(segment)
        if end >= base_end:
            break
        next_cursor = max(cursor + 1, end - overlap)
        # Fallback if snapping moved backwards too far.
        if next_cursor <= cursor:
            next_cursor = cursor + step
        cursor = next_cursor
    return segments


def _split_section(
    source: str,
    chunk_size: int,
    chunk_overlap: int,
    section_pattern: str | None,
) -> list[TextSegment]:
    if section_pattern:
        try:
            pattern = re.compile(section_pattern, re.MULTILINE)
        except re.error as exc:
            raise ValueError(f"Invalid section_pattern regex: {exc}") from exc
    else:
        pattern = _DEFAULT_SECTION_RE

    matches = list(pattern.finditer(source))
    if not matches:
        return _split_fixed(source, 0, len(source), chunk_size, chunk_overlap, heading=None)

    segments: list[TextSegment] = []
    # Keep any preamble text before the first heading.
    if matches[0].start() > 0:
        preamble = _trim_segment(source, 0, matches[0].start(), None)
        if preamble is not None:
            if len(preamble.text) > chunk_size:
                segments.extend(
                    _split_fixed(source, preamble.start, preamble.end, chunk_size, chunk_overlap)
                )
            else:
                segments.append(preamble)

    for index, match in enumerate(matches):
        section_start = match.start()
        section_end = matches[index + 1].start() if index + 1 < len(matches) else len(source)
        heading_line = match.group(0).strip()[:300]
        section_seg = _trim_segment(source, section_start, section_end, heading_line)
        if section_seg is None:
            continue
        if len(section_seg.text) > chunk_size:
            segments.extend(
                _split_fixed(
                    source,
                    section_seg.start,
                    section_seg.end,
                    chunk_size,
                    chunk_overlap,
                    heading=heading_line,
                )
            )
        else:
            segments.append(section_seg)
    return segments


def _split_page(source: str, chunk_size: int, chunk_overlap: int) -> list[TextSegment]:
    seg = _trim_segment(source, 0, len(source), None)
    if seg is None:
        return []
    cap = max(_PAGE_SAFETY_CAP, chunk_size)
    if len(seg.text) <= cap:
        return [seg]
    return _split_fixed(source, seg.start, seg.end, cap, chunk_overlap, heading=None)


def _split_delimiter(
    source: str,
    delimiter: str,
    chunk_size: int,
    chunk_overlap: int,
) -> list[TextSegment]:
    sep = decode_delimiter(delimiter)
    if not sep:
        sep = "\n\n"
    raw_spans: list[tuple[int, int]] = []
    pos = 0
    while pos < len(source):
        found = source.find(sep, pos)
        if found == -1:
            raw_spans.append((pos, len(source)))
            break
        raw_spans.append((pos, found))
        pos = found + len(sep)

    # Filter blank spans and merge small adjacent units up to chunk_size.
    non_empty = [(s, e) for s, e in raw_spans if source[s:e].strip()]
    if not non_empty:
        return []

    segments: list[TextSegment] = []
    buf_start: int | None = None
    buf_end: int = 0
    for s, e in non_empty:
        if buf_start is None:
            buf_start, buf_end = s, e
            continue
        if (e - buf_start) <= chunk_size:
            buf_end = e
        else:
            seg = _trim_segment(source, buf_start, buf_end, None)
            if seg is not None:
                if len(seg.text) > chunk_size:
                    segments.extend(
                        _split_fixed(source, seg.start, seg.end, chunk_size, chunk_overlap)
                    )
                else:
                    segments.append(seg)
            buf_start, buf_end = s, e

    if buf_start is not None:
        seg = _trim_segment(source, buf_start, buf_end, None)
        if seg is not None:
            if len(seg.text) > chunk_size:
                segments.extend(_split_fixed(source, seg.start, seg.end, chunk_size, chunk_overlap))
            else:
                segments.append(seg)
    return segments


def chunk_text(source: str, config: ChunkingConfig) -> list[TextSegment]:
    """Split ``source`` according to the selected chunking strategy."""
    if not source or not source.strip():
        return []
    if config.strategy is ChunkingStrategy.FIXED:
        return _split_fixed(source, 0, len(source), config.chunk_size, config.chunk_overlap)
    if config.strategy is ChunkingStrategy.SECTION:
        return _split_section(
            source, config.chunk_size, config.chunk_overlap, config.section_pattern
        )
    if config.strategy is ChunkingStrategy.PAGE:
        return _split_page(source, config.chunk_size, config.chunk_overlap)
    return _split_delimiter(source, config.delimiter, config.chunk_size, config.chunk_overlap)
