"""Markdown chunker.

Split at headings `#`–`###`; a section over MAX_CHARS splits at `####`, then at blank lines; a piece under
MIN_CHARS merges into the next one.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from memory_engine.domain.models import Chunk
from memory_engine.pipeline import identifiers
from memory_engine.pipeline.hashing import text_hash

MAX_CHARS = 2000
MIN_CHARS = 150
TRAIL_SEPARATOR = " > "

_HEADING = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$")
_FENCE = re.compile(r"^\s{0,3}(```|~~~)")


@dataclass
class _Piece:
    start: int  # 0-based, inclusive
    end: int  # exclusive
    trail: tuple[str, ...]


def _size(lines: list[str], start: int, end: int) -> int:
    return sum(len(line) + 1 for line in lines[start:end])


def _scan(lines: list[str]) -> tuple[dict[int, tuple[int, str]], list[bool]]:
    """Headings outside code fences, and which lines are inside a fence."""
    headings: dict[int, tuple[int, str]] = {}
    fenced = [False] * len(lines)
    fence: str | None = None
    for i, line in enumerate(lines):
        m = _FENCE.match(line)
        if fence is not None:
            fenced[i] = True
            if m and m.group(1) == fence:
                fence = None
            continue
        if m:
            fence = m.group(1)
            fenced[i] = True
            continue
        h = _HEADING.match(line)
        if h:
            headings[i] = (len(h.group(1)), h.group(2).strip())
    return headings, fenced


def _sections(lines: list[str], headings: dict[int, tuple[int, str]]) -> list[_Piece]:
    pieces: list[_Piece] = []
    stack: list[tuple[int, str]] = []
    start = 0
    trail: tuple[str, ...] = ()
    for i in sorted(headings):
        level, title = headings[i]
        if level > 3:
            continue
        if i > start:
            pieces.append(_Piece(start, i, trail))
        while stack and stack[-1][0] >= level:
            stack.pop()
        stack.append((level, title))
        trail = tuple(t for _, t in stack)
        start = i
    if len(lines) > start:
        pieces.append(_Piece(start, len(lines), trail))
    return pieces


def _split_at_h4(piece: _Piece, headings: dict[int, tuple[int, str]]) -> list[_Piece]:
    cuts = [i for i in range(piece.start + 1, piece.end) if headings.get(i, (0, ""))[0] == 4]
    if not cuts:
        return [piece]
    out: list[_Piece] = []
    bounds = [piece.start, *cuts, piece.end]
    for a, b in zip(bounds, bounds[1:], strict=False):
        level, title = headings.get(a, (0, ""))
        out.append(_Piece(a, b, (*piece.trail, title) if level == 4 else piece.trail))
    return out


def _pack(lines: list[str], units: list[tuple[int, int]], trail: tuple[str, ...]) -> list[_Piece]:
    out: list[_Piece] = []
    start, end = units[0]
    for a, b in units[1:]:
        if _size(lines, start, b) > MAX_CHARS:
            out.append(_Piece(start, end, trail))
            start = a
        end = b
    out.append(_Piece(start, end, trail))
    return out


def _split_at_blank_lines(lines: list[str], piece: _Piece, fenced: list[bool]) -> list[_Piece]:
    paragraphs: list[tuple[int, int]] = []
    start = piece.start
    for i in range(piece.start, piece.end):
        if not lines[i].strip() and not fenced[i] and i + 1 < piece.end:
            paragraphs.append((start, i + 1))
            start = i + 1
    paragraphs.append((start, piece.end))
    out: list[_Piece] = []
    for packed in _pack(lines, paragraphs, piece.trail):
        if _size(lines, packed.start, packed.end) > MAX_CHARS:
            # One paragraph over the limit (a long table or code block): fall back to line boundaries.
            single = [(i, i + 1) for i in range(packed.start, packed.end)]
            out.extend(_pack(lines, single, piece.trail))
        else:
            out.append(packed)
    return out


def _merge_small(lines: list[str], pieces: list[_Piece]) -> list[_Piece]:
    out: list[_Piece] = []
    carry: int | None = None
    for piece in pieces:
        start = piece.start if carry is None else carry
        merged = _Piece(start, piece.end, piece.trail)
        if len("\n".join(lines[merged.start:merged.end]).strip()) < MIN_CHARS:
            carry = merged.start
            continue
        carry = None
        out.append(merged)
    if carry is not None:
        if out:
            out[-1] = _Piece(out[-1].start, pieces[-1].end, out[-1].trail)
        else:
            out.append(_Piece(carry, pieces[-1].end, pieces[-1].trail))
    return out


def chunk_markdown(text: str) -> list[Chunk]:
    lines = text.splitlines()
    if not text.strip():
        return []
    headings, fenced = _scan(lines)
    pieces: list[_Piece] = []
    for section in _sections(lines, headings):
        if _size(lines, section.start, section.end) <= MAX_CHARS:
            pieces.append(section)
            continue
        for sub in _split_at_h4(section, headings):
            if _size(lines, sub.start, sub.end) <= MAX_CHARS:
                pieces.append(sub)
            else:
                pieces.extend(_split_at_blank_lines(lines, sub, fenced))
    pieces = [p for p in pieces if any(line.strip() for line in lines[p.start:p.end])]
    chunks: list[Chunk] = []
    for piece in _merge_small(lines, pieces):
        start, end = piece.start, piece.end
        while start < end and not lines[start].strip():
            start += 1
        while end > start and not lines[end - 1].strip():
            end -= 1
        body = "\n".join(lines[start:end])
        chunks.append(
            Chunk(
                ord=len(chunks),
                line_start=start + 1,
                line_end=end,
                heading_trail=TRAIL_SEPARATOR.join(piece.trail),
                text=body,
                text_hash=text_hash(body),
                identifiers=tuple(identifiers.extract(body)),
            )
        )
    return chunks
