"""Usage statistics as text and as an anonymous report: counts of what the engine did, nothing else.

One session cannot tell what it spared: that needs a run without the engine to compare with. So nothing
here states a gain; only the last line of the text says why.
"""

from __future__ import annotations

import re
import time
import urllib.parse
from collections.abc import Mapping, Sequence
from typing import Any

from memory_engine.domain.models import Usage

PERIODS = {"today": "today", "week": "last 7 days", "month": "last 30 days", "all": "all time"}
MATCH_WORDS = {"sure": "sure", "meaning": "by meaning", "weak": "weak", "none": "nothing found"}
NOT_RECORDED = "not recorded"
# Queries of `mem eval` are not real use: statistics leave them out.
EVAL_CLIENT = "eval"
# A client names itself, and the name could be a project or a person: only these go into a shared report.
SHARED_CLIENTS = ("cli", "claude-code", NOT_RECORDED)
OTHER_CLIENT = "other"
WHY = (
    "# counts of what the engine did. What a session saved is not measured here: "
    "that needs a run without the engine to compare with."
)
SHARE_URL = "https://t.me/share/url"
LINK_LIMIT = 2000

_LABEL = re.compile(r"[A-Za-z0-9._\- ]{1,64}")


def label(value: object) -> str | None:
    """A session id or client name as given, or None when it is not one (it is then ignored, not refused)."""
    return value if isinstance(value, str) and _LABEL.fullmatch(value) and value.strip() else None


def since(period: str, now: float) -> float | None:
    """Where the period starts; None for all time. `today` starts at local midnight."""
    if period == "today":
        t = time.localtime(now)
        return time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 0, 0, 0, 0, 0, -1))
    days = {"week": 7, "month": 30}.get(period)
    return now - days * 86400 if days else None


def _n(n: float) -> str:
    return f"{round(n):,}".replace(",", " ")


def _seconds(ms: float) -> str:
    # Word search alone answers in tens of milliseconds: "0.0 s" would read as "not measured".
    return f"{ms / 1000:.1f} s" if ms >= 950 else f"{max(round(ms), 1)} ms"


def _counts(counts: Mapping[str, int], sep: str) -> str:
    return sep.join(f"{name} {_n(n)}" for name, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))


def _matches(match: Mapping[str, int], sep: str) -> str:
    return sep.join(f"{MATCH_WORDS[state]} {_n(match.get(state, 0))}" for state in MATCH_WORDS)


def _recorded(match: Mapping[str, int]) -> int:
    return sum(n for state, n in match.items() if state != NOT_RECORDED)


def _sessions(n: int) -> str:
    return f"{_n(n)} session{'' if n == 1 else 's'}"


def _times(n: int) -> str:
    return "once" if n == 1 else f"{_n(n)} times"


def render(usage: Usage, where: str, period: str, session: bool = False) -> str:
    """The answer of `mem stats` and `memory_stats`. `where` names the project or says "all projects"."""
    span = PERIODS[period]
    if session:
        start = f" (since {time.strftime('%H:%M', time.localtime(usage.first))})" if usage.first else ""
        span = f"this session{start}" + ("" if period == "all" else f" · {span}")
    head = " · ".join(part for part in ("# memory engine", where, span) if part)
    if not usage.queries:
        return f"{head}: no queries recorded"
    facts = [f"queries {_n(usage.queries)}"]
    if not session and usage.sessions:
        facts.append(_sessions(usage.sessions))
    facts.append(f"tokens returned {_n(usage.tokens)} (median {_n(usage.tokens_median or 0)})")
    if usage.ms_median is not None:
        facts.append(f"answer time median {_seconds(usage.ms_median)}")
    lines = [head, " · ".join(facts)]
    recorded = _recorded(usage.match)
    if recorded:
        lines.append(f"match: {_matches(usage.match, ' · ')}")
    lines.append(f"modes: {_counts(usage.presets, ' · ')} · second model ran {_times(usage.reranked)}")
    if recorded < usage.queries:
        # Rows written before the match was logged carry no time, second-model run or client either.
        lines.append(f"match, time and second model are known for {_n(recorded)} of {_n(usage.queries)} queries; "
                     "the older ones may include control runs")  # fmt: skip
    return "\n".join([*lines, WHY])


def _shared_clients(clients: Mapping[str, int]) -> dict[str, int]:
    out: dict[str, int] = {}
    for name, n in clients.items():
        key = name if name in SHARED_CLIENTS else OTHER_CLIENT
        out[key] = out.get(key, 0) + int(n)
    return out


def _stamp(at: float | None) -> str | None:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(at)) if at is not None else None


def anonymous(projects: Sequence[Mapping[str, Any]], period: str, version: str, system: str,
              machine: str) -> dict[str, Any]:  # fmt: skip
    """The report a user may send to the maintainer: per-project counts under `project-N`, in the order
    given (first use). Built field by field, so nothing else of a project can come along."""
    return {
        "engine": version,
        "platform": {"system": system, "machine": machine},
        "period": period,
        "projects": [
            {
                "project": f"project-{n}",
                "queries": int(p["queries"]),
                "first": _stamp(p["first"]),
                "last": _stamp(p["last"]),
                "tokens": int(p["tokens"]),
                "tokens_median": p["tokens_median"],
                "answer_ms_median": p["ms_median"],
                "match": {str(k): int(v) for k, v in p["match"].items()},
                "presets": {str(k): int(v) for k, v in p["presets"].items()},
                "reranked": int(p["reranked"]),
                "sessions": int(p["sessions"]),
                "clients": _shared_clients(p["clients"]),
            }
            for n, p in enumerate(projects, start=1)
        ],
    }


def _share_line(p: Mapping[str, Any]) -> str:
    sessions = f"{_sessions(p['sessions'])}, " if p["sessions"] else ""
    parts = [f"{_n(p['queries'])} queries, {sessions}"
             f"{_n(p['tokens'])} tokens returned (median {_n(p['tokens_median'] or 0)})"]  # fmt: skip
    if p["answer_ms_median"] is not None:
        parts[0] += f", answer time median {_seconds(p['answer_ms_median'])}"
    recorded = _recorded(p["match"])
    if recorded:
        partial = f" (recorded for {_n(recorded)})" if recorded < p["queries"] else ""
        parts.append(f"match: {_matches(p['match'], ', ')}{partial}")
    parts.append(f"modes: {_counts(p['presets'], ', ')}")
    if recorded:  # logged together with the match: no count for rows from before
        parts.append(f"second model ran {_times(p['reranked'])}")
    parts.append(f"clients: {_counts(p['clients'], ', ')}")
    return f"{p['project']}: " + "; ".join(parts)


def share(report: Mapping[str, Any], repository: str | None) -> tuple[str, str | None]:
    """The anonymous report as a few lines and a link that opens the user's own Telegram with them filled
    in. Nothing is sent from here. Projects that would make the link too long are counted, not listed."""
    machine = " ".join(report["platform"].values())
    head = f"memory engine {report['engine']} on {machine}, {PERIODS[report['period']]}"
    projects = [_share_line(p) for p in report["projects"]] or ["no queries recorded"]
    for shown in range(len(projects), 0, -1):
        rest = len(projects) - shown
        more = [f"and {rest} more project{'' if rest == 1 else 's'}"] if rest else []
        text = "\n".join([head, *projects[:shown], *more])
        if not repository:
            return text, None
        quoted = urllib.parse.quote(text, safe="")
        link = f"{SHARE_URL}?url={urllib.parse.quote(repository, safe='')}&text={quoted}"
        if len(link) < LINK_LIMIT:
            return text, link
    return text, None
