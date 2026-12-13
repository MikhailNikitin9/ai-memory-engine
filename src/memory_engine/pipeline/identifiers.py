"""Identifier-like tokens (names, paths, ticket keys) for the exact / fuzzy leg."""

from __future__ import annotations

import re
from collections import Counter

_TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:[-./:][A-Za-z0-9_]+)*")
_CAMEL = re.compile(r"[a-z][A-Z]")
_SEPARATOR = re.compile(r"[./:]")
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
MIN_LEN = 3
MAX_LEN = 120
MAX_QUERY_TOKENS = 8


def is_identifier(token: str) -> bool:
    if not MIN_LEN <= len(token) <= MAX_LEN:
        return False
    if "_" in token or any(ch.isdigit() for ch in token):
        return True
    if _CAMEL.search(token) or _SEPARATOR.search(token):
        return True
    return "-" in token and any(ch.isupper() for ch in token)


def extract(text: str) -> list[tuple[str, int]]:
    """Lower-cased identifiers of a text with their number of occurrences."""
    counts = Counter(m.group(0).lower() for m in _TOKEN.finditer(text) if is_identifier(m.group(0)))
    return sorted(counts.items())


def query_tokens(query: str) -> list[str]:
    words = query.split()
    if len(words) == 1 and _TOKEN.fullmatch(words[0]) and MIN_LEN <= len(words[0]) <= MAX_LEN:
        # A one-word question is a name being looked up, even when it is a plain or partial word.
        return [words[0].lower()]
    seen: dict[str, None] = {}
    for m in _TOKEN.finditer(query):
        if is_identifier(m.group(0)):
            seen.setdefault(m.group(0).lower())
    return list(seen)[:MAX_QUERY_TOKENS]


def asked_names(query: str) -> list[tuple[str, str]]:
    """Identifiers of the question that may name a symbol: (as written, the name itself).

    The name of a qualified identifier (`module.name`, `Class:name`) is its last segment. A path or a
    hyphenated key names no symbol and is left out.
    """
    seen: dict[str, str] = {}
    for m in _TOKEN.finditer(query):
        written = m.group(0)
        name = re.split(r"[.:]", written)[-1]
        if is_identifier(written) and "/" not in written and len(name) >= MIN_LEN and _NAME.fullmatch(name):
            seen.setdefault(written, name)
    return list(seen.items())[:MAX_QUERY_TOKENS]


def max_edits(length: int) -> int:
    """How many edits a mistyped name may be away: none under 3 letters, one up to 5, two above.

    The usual bound of fuzzy term search (Lucene's automatic fuzziness), not one measured on any project.
    """
    return 0 if length < 3 else 1 if length <= 5 else 2


def edit_distance(a: str, b: str) -> int:
    """Insertions, deletions, substitutions and swaps of two neighbouring letters, each counted once."""
    before: list[int] = []
    last = list(range(len(b) + 1))
    for i, x in enumerate(a, start=1):
        row = [i]
        for j, y in enumerate(b, start=1):
            d = min(last[j] + 1, row[j - 1] + 1, last[j - 1] + (x != y))
            if i > 1 and j > 1 and x == b[j - 2] and a[i - 2] == y:
                d = min(d, before[j - 2] + 1)
            row.append(d)
        before, last = last, row
    return last[-1]
