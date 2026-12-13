"""Path patterns of `memory.toml`: `*` stays inside a path segment, `**` crosses segments.

A pattern without a slash is matched against every path segment (so `.env*` also hides a directory).
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from functools import lru_cache


@lru_cache(maxsize=512)
def _compile(pattern: str) -> re.Pattern[str]:
    out = []
    i = 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("".join(out) + r"\Z")


def matches(path: str, patterns: Iterable[str]) -> bool:
    segments = path.split("/")
    for pattern in patterns:
        pattern = pattern.strip("/") if pattern != "/" else pattern
        regex = _compile(pattern)
        if "/" in pattern:
            if regex.match(path):
                return True
        elif any(regex.match(segment) for segment in segments):
            return True
    return False
