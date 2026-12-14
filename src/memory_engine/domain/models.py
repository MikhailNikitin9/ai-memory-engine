"""Value objects shared by every layer. No I/O."""

from __future__ import annotations

from dataclasses import dataclass, field

CURRENT = "current"
HISTORY = "history"

# What a graph hit says about its file when the file is not as the graph saw it.
FILE_GONE = "file not in this checkout"
FILE_CHANGED = "file changed since the graph was built"
FILE_UNVERIFIED = "freshness not verified"

_SAFE_PREFIX = 7  # the shortest commit name git itself prints


def commits_differ(one: str | None, other: str | None) -> bool | None:
    """Whether two names of a commit (full or abbreviated) name different commits; None when it cannot be told."""
    a, b = (one or "").strip().lower(), (other or "").strip().lower()
    if min(len(a), len(b)) < _SAFE_PREFIX:
        return None
    return not (a.startswith(b) or b.startswith(a))


@dataclass(frozen=True)
class Chunk:
    ord: int
    line_start: int
    line_end: int
    heading_trail: str
    text: str
    text_hash: str
    identifiers: tuple[tuple[str, int], ...] = ()  # (token, occurrences)


@dataclass(frozen=True)
class SourceFile:
    path: str  # relative to the checkout root, POSIX separators
    hash: str
    kind: str
    status: str  # CURRENT | HISTORY


@dataclass(frozen=True)
class IndexedFile:
    file: SourceFile
    chunks: tuple[Chunk, ...]


@dataclass(frozen=True)
class Checkout:
    id: int
    project_id: int
    project: str
    root: str
    head: str


@dataclass(frozen=True)
class Scope:
    checkout: Checkout
    history: bool = False
    path_prefix: str | None = None


@dataclass(frozen=True)
class CallSite:
    """Where the call behind an "A calls B" link is to be looked for: the body of A and the bare name of B."""

    path: str  # the file of A
    start: int  # the line A is defined at
    end: int | None  # the line of the next symbol the graph has in that file; None when there is none
    name: str
    caller: bool  # the hit is A itself, so its line gives way to the call lines; False: the hit is B


@dataclass(frozen=True)
class Hit:
    chunk_id: int
    path: str
    line_start: int
    line_end: int
    heading_trail: str
    text: str
    status: str
    leg: str
    score: float
    # How much of the question this hit accounts for, 0..1 (leg-specific); drives the weak-match notice.
    match: float = 0.0
    # Reached from another hit, not from the question: shown beside the ranking, never ranked in it.
    related: bool = False
    # Of an "A calls B" link: where to look for the call, and the lines of `call.path` it was found at.
    call: CallSite | None = None
    call_lines: tuple[int, ...] = ()


class LegHits(list[Hit]):
    """The hits of a leg and what the answer must say about them, e.g. hits the leg could not show."""

    notes: tuple[str, ...] = ()
    nothing: str = ""  # why there is no hit, when the leg did find what the question asks about


@dataclass(frozen=True)
class GraphNode:
    key: str
    label: str
    kind: str  # what the export says the node is: code, document, ...
    path: str | None  # relative to the checkout root; None when the export names no file
    line: int | None


@dataclass(frozen=True)
class GraphEdge:
    src: str
    dst: str
    relation: str
    confidence: str  # as the export states it, upper-cased; the graph leg walks EXTRACTED edges only


# Kind of a symbol the project names without defining it (a name from a library, used in a file).
MENTION = "mention"


@dataclass(frozen=True)
class Symbol:
    node: str  # key of the graph node that defines it
    name: str
    kind: str
    path: str
    line: int | None


@dataclass(frozen=True)
class Graph:
    source_hash: str
    built_at: float  # modification time of the export, seconds since the epoch
    nodes: tuple[GraphNode, ...]
    edges: tuple[GraphEdge, ...]
    symbols: tuple[Symbol, ...]
    built_at_commit: str | None = None  # the commit the export says it was built at


@dataclass(frozen=True)
class Decision:
    date: str | None  # ISO date
    status: str  # from the index; empty when the index does not list the decision
    title: str
    refs: tuple[str, ...]
    file_hash: str | None  # the body file and the line of its heading; None when only the index has it
    line: int | None


@dataclass(frozen=True)
class DecisionLog:
    source_hash: str
    decisions: tuple[Decision, ...]


@dataclass(frozen=True)
class FusedHit:
    hit: Hit
    score: float
    legs: tuple[str, ...]


@dataclass(frozen=True)
class Fragment:
    path: str
    line_start: int
    line_end: int
    heading_trail: str
    quote: str
    status: str
    legs: tuple[str, ...]
    score: float
    note: str = ""  # what the project's records say about this section, e.g. a decision's date and status
    truncated: bool = False  # the quote stops before the end of the section; its last words say where
    # Of an "A calls B" line: the file of A and every line of it where the call was found (empty: not found).
    call_path: str = ""
    call_lines: tuple[int, ...] = ()


@dataclass(frozen=True)
class Note:
    """A short note an agent wrote in an earlier session. Not a project document."""

    id: int
    text: str
    task: str
    branch: str
    commit: str
    files: tuple[str, ...]
    pinned: bool
    created_at: float  # seconds since the epoch
    expires: float | None  # None: pinned, never expires
    # Filled when the note is shown in an answer: why it may no longer hold in the asking checkout
    # (empty: checked and current), and whether it was written on a branch other than the current one.
    outdated: str = ""
    other_branch: bool = False


@dataclass(frozen=True)
class SyncReport:
    files_seen: int
    files_reindexed: int
    files_removed: int
    ms: float
    graph: str = ""  # when the code graph this checkout sees was built; empty without a graph
    graph_commit: str = ""  # the commit that graph was built at; empty when the export does not say


# How far an answer may be relied on (`Answer.match`). `NOTHING`: neither the question's words nor the
# reranker support the best candidate; `WEAK`: the reranker rates it low, or the words do not cover it and
# no reranker ran; `MEANING`: the words do not cover it but the reranker rates it as an answer; `SURE`.
NOTHING, WEAK, MEANING, SURE = "none", "weak", "meaning", "sure"

# Why the graph leg did not vote on a question that is not about code: routine, not a warning.
NO_SYMBOL = "the question names no symbol of the code graph"


@dataclass
class Answer:
    project: str
    checkout: str
    head: str
    query: str
    preset: str
    files_reindexed: int
    files_seen: int
    index_ms: float
    leg_ms: dict[str, float]
    missing: dict[str, str]
    weak: bool  # kept for older clients: true when `match` is `none` or `weak`
    match: str = SURE
    # Legs that ran but did not vote in the ranking, with the reason; the answer names them.
    left_out: dict[str, str] = field(default_factory=dict)
    # What a leg says about its own hits (hits it could not show or could not check).
    leg_notes: dict[str, list[str]] = field(default_factory=dict)
    graph: str = ""
    # The commit the graph was built at ("" when unknown) and whether it is another one than HEAD (None when
    # there is no graph or it cannot be told).
    graph_commit: str = ""
    graph_stale: bool | None = None
    # Set when the reranker ordered the first candidates: which model, how many, how long, and its best
    # score (the probability, 0..1, that a candidate answers the question).
    reranker: str = ""
    reranked: int = 0
    rerank_ms: float = 0.0
    rerank_best: float | None = None
    fragments: list[Fragment] = field(default_factory=list)
    # One line each, after the fragments, in the order their leg gave them; `related_found` counts them all.
    related: list[Fragment] = field(default_factory=list)
    related_found: int = 0
    # Agent-written notes that match the question: after everything else, never ranked, never a hit.
    notes: list[Note] = field(default_factory=list)
    notes_found: int = 0
    notes_ms: float = 0.0
    calls_ms: float = 0.0  # looking up the call lines of the "A calls B" lines
    detail: str = "short"  # the layout of `text`: `short` or `full`
    # Short layout: the sections next to the first fragment in its file, as addresses (no quote).
    before: Fragment | None = None
    after: Fragment | None = None
    text: str = ""
    tokens: int = 0
    total_ms: float = 0.0


@dataclass(frozen=True)
class Usage:
    """Counts over the query log for one filter: the queries logged in full. `earlier` counts the rows from
    before the match was logged; they are in no other figure."""

    queries: int = 0
    earlier: int = 0
    first: float | None = None
    last: float | None = None
    tokens: int = 0
    tokens_median: float | None = None
    ms_median: float | None = None  # over the rows that have the answer time
    match: dict[str, int] = field(default_factory=dict)
    presets: dict[str, int] = field(default_factory=dict)
    reranked: int = 0
    sessions: int = 0
    clients: dict[str, int] = field(default_factory=dict)
