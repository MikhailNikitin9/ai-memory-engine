"""Context builder: turns ranked hits into a short answer that stays inside the token budget."""

from __future__ import annotations

import re
import time
from collections.abc import Mapping, Sequence

from memory_engine.domain.config import SHORT, QueryConfig
from memory_engine.domain.models import HISTORY, MEANING, NO_SYMBOL, NOTHING, Answer, Fragment, FusedHit, Hit
from memory_engine.pipeline import calls
from memory_engine.pipeline.tokens import estimate_tokens

LEAD_FRAGMENTS = 3
LEAD_QUOTE_CHARS = 480
TAIL_QUOTE_CHARS = 200
WEAK_FRAGMENTS = 5
WEAK_QUOTE_CHARS = 120
NEAREST_FRAGMENTS = 3  # named, never quoted, when nothing was found
# The short layout: the first two fragments are quoted far enough to make reading the file unnecessary,
# the rest are addresses. Plain layout constants, not fitted to any question set.
SHORT_QUOTE_CHARS = (1200, 800)
SHORT_FRAGMENTS = 7

_WORD = re.compile(r"\w+", re.UNICODE)
_SPACE = re.compile(r"\s+")
_HEADING_LINE = re.compile(r"^#{1,6}\s")


def _terms(query: str) -> list[str]:
    # A crude stem (first five letters) is enough to find the lines worth quoting, in any language.
    return list({w.lower()[:5] for w in _WORD.findall(query) if len(w) >= 3})


def quote(hit: Hit, query: str, limit: int) -> tuple[str, bool]:
    """The lines of the hit worth quoting, in at most `limit` characters, and whether they were cut short.

    A cut quote ends with a mark that says so and where the rest is; the file is named on the fragment's own
    line. The mark is part of the `limit`, so marking costs the answer no tokens; a limit with no room for
    it keeps the bare "…".
    """
    if limit <= 0:
        return "", False
    lines = hit.text.split("\n")
    terms = _terms(query)
    best, best_score = 0, -1
    for i, line in enumerate(lines):
        low = line.lower()
        score = sum(1 for t in terms if t in low)
        if not line.strip():
            score = -1
        if score > best_score:
            best, best_score = i, score
    out = _SPACE.sub(" ", " ".join(lines[best:])).strip()
    if len(out) <= limit:
        return out, False
    last = hit.line_end
    # Only a text that is its lines, one for one, can say at which line it was cut.
    by_line = len(lines) == last - hit.line_start + 1
    if by_line:
        room = limit - len(f" … [cut at line {last}; rest to line {last}]")
    else:
        where = f"lines {hit.line_start}-{last}" if last > hit.line_start else f"line {last}"
        room = limit - len(f" … [cut, about 99 % shown; all in {where}]")
    # A mark may take at most half of a quote: below that the words matter more than the mark.
    if room < limit // 2:
        return out[: limit - 1].rstrip() + "…", True
    kept = out[:room].rstrip()
    if not by_line:
        whole = len(_SPACE.sub(" ", hit.text).strip())
        share = min(max(round(100 * len(kept) / whole), 1), 99)
        return f"{kept} … [cut, about {share} % shown; all in {where}]", True
    at, used = len(lines) - 1, 0
    for i in range(best, len(lines)):
        words = lines[i].split()
        used += sum(len(w) for w in words) + len(words)
        if used - 1 > room:
            at = i
            break
    return f"{kept} … [cut at line {hit.line_start + at}; rest to line {last}]", True


def _graph(answer: Answer) -> str:
    if not answer.graph:
        return ""
    said = f" · graph of {answer.graph}"
    if not answer.graph_commit:
        return said + ", built at an unknown commit"
    if answer.graph_stale is False:
        return said
    built = f"{said}, built at commit {answer.graph_commit[:8]}"
    if answer.graph_stale is None:
        return built + " — the checkout has no HEAD to compare it with"
    return built + f" — not the current HEAD {answer.head[:8]}: code links may be outdated"


def _header(answer: Answer, found: int) -> tuple[list[str], list[str]]:
    """The lines that open the answer, and the line that grades the match (it stands right before the fragments).

    The short layout says the routine facts in one line and leaves the rest to the JSON; every warning keeps
    its own line in both layouts.
    """
    left_out = dict(answer.left_out)
    if answer.detail == SHORT:
        said = ("candidate" if answer.weak else "match") + ("" if found == 1 else "s" if answer.weak else "es")
        lines = [f"# project {answer.project} · HEAD {answer.head[:8] or 'none'} · {found} {said}"]
        if answer.files_reindexed:
            lines.append(f"# index: {answer.files_reindexed} of {answer.files_seen} files re-indexed just now")
        # The warning is about code links: an answer that carries none of them has nothing outdated to warn of.
        from_graph = bool(answer.related_found) or any("graph" in f.legs for f in answer.fragments)
        if from_graph and answer.graph and (not answer.graph_commit or answer.graph_stale is not False):
            lines.append("# " + _graph(answer).removeprefix(" · "))
        left_out = {leg: why for leg, why in left_out.items() if why != NO_SYMBOL}
    else:
        legs = ", ".join(f"{leg} {ms:.0f} ms" for leg, ms in answer.leg_ms.items()) or "none"
        lines = [
            f"# project {answer.project} · checkout {answer.checkout} · HEAD {answer.head or 'none'}"
            f" · preset {answer.preset}",
            f"# index: {answer.files_reindexed} of {answer.files_seen} files re-indexed"
            f" ({answer.index_ms:.0f} ms) · legs: {legs}" + _graph(answer),
        ]
        if answer.reranked:
            lines.append(f"# reranked: the first {answer.reranked} candidates, by {answer.reranker}"
                         f" ({answer.rerank_ms:.0f} ms)")  # fmt: skip
    if answer.missing:
        lines.append("# not available: " + "; ".join(f"{k} ({v})" for k, v in answer.missing.items()))
    if left_out:
        lines.append("# left out of the ranking: " + "; ".join(f"{k} ({v})" for k, v in left_out.items()))
    lines.extend(f"# {leg}: " + "; ".join(notes) for leg, notes in answer.leg_notes.items())
    head, lines = lines, []
    if not found:
        if not answer.related_found:
            lines.append("# no match in this checkout")
    elif not answer.fragments:
        lines.append(f"# {found} matches, but the token budget is too small to show any")
    elif answer.match == NOTHING:
        lines.append("# nothing found: neither the question's words nor the second model match any section — most"
                     " likely not in the project's documents. Nearest, not an answer:")  # fmt: skip
    elif answer.weak and answer.reranked:
        # With the second model in the answer, only its low rating leaves a match weak: the words did fit.
        lines.append("# weak match: the second model rates the best candidate low — treat as guesses")
    elif answer.weak:
        lines.append("# weak match: no section covers the key words of the question — treat as guesses")
    elif answer.match == MEANING:
        lines.append("# matched by meaning, not by the question's words — check the passage before relying on it")
    return head, lines


def _span(f: Fragment) -> str:
    if f.call_lines and f.call_lines[0] == f.line_start and f.call_path == f.path:
        return calls.span(f.call_lines)
    return f"{f.line_start}-{f.line_end}" if f.line_end > f.line_start else f"{f.line_start}"


def _address(f: Fragment) -> str:
    # Only where to look: the last heading, not the whole trail.
    last = f.heading_trail.rsplit(" > ", 1)[-1][:60]
    flag = " (history)" if f.status == HISTORY else ""
    return f"{f.path}:{_span(f)}{' · ' + last if last else ''}{flag}"


def _fragments(answer: Answer) -> list[str]:
    lines: list[str] = []
    # A weak answer is short already and keeps its form; only a normal one is two quotes and addresses.
    quoted = len(SHORT_QUOTE_CHARS) if answer.detail == SHORT and not answer.weak else len(answer.fragments)
    for n, f in enumerate(answer.fragments, start=1):
        if answer.match == NOTHING:
            lines.append(f"- {_address(f)}")
            continue
        note = f" · {f.note}" if f.note else ""
        if n > quoted:
            lines.append(f"{n}. {_address(f)}{note}")
            continue
        trail = f" · {f.heading_trail}" if f.heading_trail else ""
        flag = " (history)" if f.status == HISTORY else ""
        lines.append(f"{n}. {f.path}:{_span(f)}{trail} [{'+'.join(f.legs)}]{flag}{note}")
        if f.quote:
            lines.append(f"   {f.quote}")
    if answer.detail != SHORT or answer.weak or not answer.fragments:
        return lines
    near = [f"{side}: {_address(f)}" for side, f in (("before", answer.before), ("after", answer.after)) if f]
    if near:
        lines.append("# next to 1 — " + "; ".join(near))
    first = answer.fragments[0].path
    narrow = f" · narrow with in={first.rsplit('/', 1)[0]}/" if "/" in first else ""
    lines.append(f"# more: read path:lines for the full text{narrow} · all quotes with detail=full")
    return lines


def _related(answer: Answer, via: str) -> list[str]:
    lines: list[str] = []
    if answer.related_found:
        shown = len(answer.related)
        cut = "" if shown == answer.related_found else f", {shown} of them fit the token budget"
        lines.append(f"# {answer.related_found} linked to what the question names, one step away"
                     f"{' (' + via + ')' if via else ''}, not ranked against the fragments{cut}")  # fmt: skip
        for f in answer.related:
            # A code location says what it is in its one line of text; the heading would repeat it.
            heading = _SPACE.sub(" ", f.heading_trail).strip()
            trail = f" · {heading}" if heading and heading not in f.quote else ""
            flag = " (history)" if f.status == HISTORY else ""
            lines.append(f"- {f.path}:{_span(f)}{trail}{flag} · {f.quote}" if f.quote else
                         f"- {f.path}:{_span(f)}{trail}{flag}")  # fmt: skip
    return lines


def _render(answer: Answer, found: int, via: str = "") -> str:
    lines, grade = _header(answer, found)
    if answer.detail == SHORT:
        # What the question names in the code is the answer to "who calls it": it leads, the documents follow.
        lines += _related(answer, via) + grade + _fragments(answer)
    else:
        lines += grade + _fragments(answer) + _related(answer, via)
    if answer.notes_found:
        shown = len(answer.notes)
        cut = "" if shown == answer.notes_found else f", {shown} of them shown"
        if not shown:
            cut = ", none shown (token budget)"
        lines.append(f"# notes written by agents in earlier sessions, {answer.notes_found} match — not project "
                     f"documents, not ranked; check them against the code{cut}")  # fmt: skip
        for kept in answer.notes:
            branch = f"branch {kept.branch}" if kept.branch else "no branch"
            parts = [time.strftime("%Y-%m-%d", time.localtime(kept.created_at)),
                     branch + (" (another branch)" if kept.other_branch else ""),
                     kept.commit[:9] or "no commit"]  # fmt: skip
            if kept.task:
                parts.append(f"task {kept.task}")
            if kept.outdated:
                parts.append(f"possibly outdated: {kept.outdated}")
            lines.append(f"- {' · '.join(parts)} · {_SPACE.sub(' ', kept.text).strip()}")
    return "\n".join(lines)


def build(
    answer: Answer,
    hits: Sequence[FusedHit],
    config: QueryConfig,
    notes: Mapping[int, str] | None = None,
    related: Sequence[Hit] = (),
    around: tuple[Hit | None, Hit | None] = (None, None),
) -> Answer:
    """Fills `fragments`, `text` and `tokens`; drops fragments, then shrinks quotes, to fit the budget.

    `related` hits take no place among the fragments: one line each, after them. The lines are kept and the
    fragments give way; only with the fragments at their minimum are lines dropped, from the end, and the
    answer says how many of them it lists.

    The notes on the answer (`answer.notes`, at most `max_notes`) come last and take only what the answer
    leaves: it is built without them first, and with notes it keeps every fragment and linked line it had.
    Notes are dropped from the end down to one; for that one the quotes may shrink. If it still does not
    fit, the answer is the one without notes, plus one line saying that notes match when there is room.

    The layout is `config.detail`. Short: the first two fragments quoted at length, the rest as addresses,
    then the sections `around` the first fragment; that line gives way before any quote is shortened.
    """
    answer.detail = config.detail
    short = config.detail == SHORT and not answer.weak
    # One line each: a hit that is one line of text keeps it, a section is named by its heading alone.
    lines = {
        (h.path, h.chunk_id): Fragment(h.path, h.line_start, h.line_end, h.heading_trail,
                                       "" if "\n" in h.text else _SPACE.sub(" ", h.text).strip(), h.status,
                                       (h.leg,), 0.0,
                                       call_path=h.call.path if h.call and h.call_lines else "",
                                       call_lines=h.call_lines)
        for h in related
    }  # fmt: skip
    count = min(len(hits), WEAK_FRAGMENTS if answer.weak else config.max_fragments)
    lead, tail = (WEAK_QUOTE_CHARS, WEAK_QUOTE_CHARS) if answer.weak else (LEAD_QUOTE_CHARS, TAIL_QUOTE_CHARS)
    leading = LEAD_FRAGMENTS
    # A weak answer may still be right (a question answered by meaning only): its first fragment is quoted
    # as in any other answer, the rest stay short.
    first = LEAD_QUOTE_CHARS
    if answer.match == NOTHING:
        # Nothing found: a quote would read as an answer, so the nearest sections are only named.
        count, first, lead, tail = min(len(hits), NEAREST_FRAGMENTS), 0, 0, 0
    elif short:
        count, leading, tail = min(count, SHORT_FRAGMENTS), len(SHORT_QUOTE_CHARS), 0
        first, lead = SHORT_QUOTE_CHARS
    near = short and any(around)
    keep = len(lines)
    kept, answer.notes = answer.notes, []
    found, answer.notes_found = answer.notes_found, 0

    def fill() -> bool:
        answer.fragments = []
        for i, f in enumerate(hits[:count]):
            said, cut = quote(f.hit, answer.query, first if i == 0 else lead if i < leading else tail)
            answer.fragments.append(
                Fragment(
                    path=f.hit.path,
                    line_start=f.hit.line_start,
                    line_end=f.hit.line_end,
                    heading_trail=f.hit.heading_trail,
                    quote=said,
                    status=f.hit.status,
                    legs=f.legs,
                    score=f.score,
                    note=(notes or {}).get(f.hit.chunk_id, ""),
                    truncated=cut,
                )
            )
        # A section already among the fragments is not listed a second time.
        shown = {(f.hit.path, f.hit.chunk_id) for f in hits[:count]}
        answer.before, answer.after = (
            Fragment(h.path, h.line_start, h.line_end, h.heading_trail, "", h.status, (), 0.0)
            if h and near and count and (h.path, h.chunk_id) not in shown else None
            for h in around
        )  # fmt: skip
        rest = [fragment for key, fragment in lines.items() if key not in shown]
        answer.related_found = len(rest)
        via = "+".join(dict.fromkeys(leg for fragment in rest for leg in fragment.legs))
        answer.related = rest[:keep]
        answer.text = _render(answer, len(hits), via)
        answer.tokens = estimate_tokens(answer.text)
        return answer.tokens <= config.token_budget

    while not fill() and (count or answer.related):
        if count > config.min_fragments:
            count -= 1
        elif near:
            near = False
        elif first > 0 or lead > 0 or tail > 0:
            first, lead, tail = (n * 2 // 3 if n > 40 else 0 for n in (first, lead, tail))
        elif answer.related:
            keep = len(answer.related) - 1
        else:
            count -= 1
    if not found:
        return answer

    answer.notes_found = found
    sizes = first, lead, tail
    for shown in range(len(kept), 0, -1):
        answer.notes = list(kept[:shown])
        if fill():
            return answer
    while first > 0 or lead > 0 or tail > 0:
        first, lead, tail = (n * 2 // 3 if n > 40 else 0 for n in (first, lead, tail))
        if fill():
            return answer
    # No note fits: the answer without notes, and the line that says notes match only if it has room.
    (first, lead, tail), answer.notes = sizes, []
    if not fill():
        answer.notes_found = 0
        fill()
        answer.notes_found = found
    return answer
