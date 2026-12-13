"""Call lines of the "A calls B" links: where in the body of A the name of B is used."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import replace

from memory_engine.domain.models import Hit
from memory_engine.ports import CodeReader

MAX_FILES = 8  # read per answer
MAX_LINES = 400  # of a body searched, and all of it when the graph does not say where it stops
SHOWN = 3
NOT_LOCATED = "definition line; call not located"


def span(lines: Sequence[int]) -> str:
    more = f" +{len(lines) - SHOWN} more" if len(lines) > SHOWN else ""
    return ",".join(str(n) for n in lines[:SHOWN]) + more


def find(text: str, name: str, start: int, end: int | None) -> tuple[int, ...]:
    """The lines after `start` and before `end` that use `name` as a whole word; the definition line is not one."""
    body = text.split("\n")
    stop = min(len(body), start + MAX_LINES, end - 1 if end else len(body))
    used = re.compile(rf"(?<![\w$]){re.escape(name)}(?![\w$])")
    return tuple(n for n in range(start + 1, stop + 1) if used.search(body[n - 1]))


def locate(hits: Sequence[Hit], root: str, reader: CodeReader) -> list[Hit]:
    """Each "A calls B" hit with the lines of the call, or with the words that say its line is a definition.

    A line is only ever one where the name stands in the file as it is now; nothing is guessed.
    """
    paths = list(dict.fromkeys(h.call.path for h in hits if h.call))
    texts = reader.read(root, paths[:MAX_FILES])
    out: list[Hit] = []
    for h in hits:
        site = h.call
        if site is None:
            out.append(h)
            continue
        text = texts.get(site.path, "")
        lines = find(text, site.name, site.start, site.end) if text and site.name else ()
        if lines and site.caller:
            out.append(replace(h, line_start=lines[0], line_end=lines[0], call_lines=lines))
        elif lines:
            where = f"{site.path}:" if site.path != h.path else "lines " if len(lines) > 1 else "line "
            out.append(replace(h, text=f"{h.text} (called at {where}{span(lines)})", call_lines=lines))
        elif site.path in paths[MAX_FILES:]:
            out.append(replace(h, text=f"{h.text} ({NOT_LOCATED}: over {MAX_FILES} files to read)"))
        elif site.path in texts and text is None:
            out.append(replace(h, text=f"{h.text} ({NOT_LOCATED}: file too large to read)"))
        else:
            out.append(replace(h, text=f"{h.text} ({NOT_LOCATED})"))
    return out
