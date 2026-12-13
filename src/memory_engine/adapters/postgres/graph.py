"""The graph leg and the decision notes. Both read what the checkout's own imports hold."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from typing import Any, NamedTuple

from memory_engine.adapters.postgres.db import Database, Row
from memory_engine.adapters.postgres.retrievers import _SCOPE, _params
from memory_engine.domain.models import CURRENT, FILE_CHANGED, HISTORY, MENTION, CallSite, Hit, LegHits, Scope
from memory_engine.errors import LegUnavailable
from memory_engine.pipeline import identifiers

EXTRACTED = "EXTRACTED"


class _Found(NamedTuple):
    id: int
    path: str
    line: int | None
    label: str
    text: str
    match: float
    name: str = ""  # of a definition: the symbol's name, and how many definitions this one hit stands for
    definitions: int = 0
    call: CallSite | None = None  # of a `calls` edge: the calling side and the name called


class GraphRetriever:
    """Symbols named in the question, then their direct neighbours in the code graph.

    The leg starts from a symbol whose name is, letter for letter, an identifier of the question (a
    one-word question is a name being looked up); a question that names no symbol gets no hit, so the leg has
    nothing to vote with. From each such symbol it walks one hop, over edges the graph export marks as
    extracted from the files — never over inferred ones. `match` of a definition is the share of the
    question's words that are symbol names; a neighbour accounts for none of the question and is marked
    `related`: the answer lists it beside the ranking.

    An identifier that is no symbol as written is looked up inexactly: a qualified name by its last segment,
    then the nearest name that contains it or is a typo away (`identifiers.max_edits`). Such a hit is a guess:
    the answer says which name was not found and which was taken, and its `match` is 0, so that a guess never
    makes an answer look confident.

    The definitions of one name in one file are one hit that says how many they are. A name with more definitions
    than the leg returns is named, with their number, in the notes of the result; so is a name linked to more
    places than the leg lists — counted over all its definitions, shown or not.

    A symbol of kind `mention` is a name used in a file, not defined there. It is never shown as a definition:
    it is walked, and the places that refer to it are linked places of the name. A name with mentions only is
    not of this project; the answer says so and how many places use it.

    A hit in an indexed document is returned as that document's section, so it fuses with the other legs;
    a hit in code points at the file and line the graph recorded.
    """

    name = "graph"
    _NEAREST = 3  # names equally near that are all taken; more than that are counted in the note

    _BUILD = """
    SELECT b.id, b.built_at_commit
    FROM checkouts c JOIN graph_builds b ON b.id = c.graph_build_id WHERE c.id = %s
    """

    # One row per name and file, the mentions of a name apart from its definitions. Under a path prefix the
    # definitions inside it come first: the others cannot be shown. `total` counts the definitions of the name
    # (inside the prefix, when there is one).
    # No limit: the first `k` rows are shown, every row is walked, so that the linked places are all counted.
    _SEEDS = """
    SELECT lower(s.name) AS name, s.kind, s.kind = %(mention)s AS mention, s.path, n.label, min(s.line) AS line,
           array_agg(n.id ORDER BY n.id) AS ids,
           count(DISTINCT coalesce(s.line, 0)) AS definitions,
           sum(count(DISTINCT coalesce(s.line, 0))
               FILTER (WHERE s.kind <> %(mention)s
                              AND (%(prefix)s::text IS NULL OR starts_with(s.path, %(prefix)s::text))))
               OVER (PARTITION BY lower(s.name)) AS total
    FROM symbols s JOIN graph_nodes n ON n.id = s.node_id
    WHERE s.build_id = %(build)s AND lower(s.name) = ANY(%(tokens)s::text[])
    GROUP BY lower(s.name), s.kind, s.path, n.label
    ORDER BY array_position(%(tokens)s::text[], lower(s.name)),
             %(prefix)s::text IS NOT NULL AND NOT starts_with(s.path, %(prefix)s::text),
             s.path, min(s.line) NULLS FIRST, min(n.id)
    """

    # Names that hold the asked one or resemble it (pg_trgm's own threshold); which of them is near enough
    # is decided on the letters, in `_nearest`.
    _NEAR = """
    SELECT lower(s.name) AS key, min(s.name) AS name FROM symbols s
    WHERE s.build_id = %(build)s AND (s.name ILIKE %(like)s OR s.name %% %(name)s)
    GROUP BY lower(s.name)
    """
    _SAME = """
    SELECT lower(s.name) AS key, min(s.name) AS name FROM symbols s
    WHERE s.build_id = %(build)s AND lower(s.name) = %(name)s
    GROUP BY lower(s.name)
    """

    # Round-robin over the seeds, so that one symbol with many neighbours does not hide the others; the
    # neighbours of the definitions shown (`ord` up to `head`) come first. All of them are read and the first
    # `k` used: the rest are counted, so that a cut list says it is cut. Under a path prefix only the places
    # inside it are read: the others cannot be shown and must not take the slots.
    _NEIGHBOURS = """
    WITH s AS (SELECT id, ord FROM unnest(%(ids)s::bigint[], %(ords)s::int[]) AS s(id, ord)),
    e AS (
        SELECT s.ord, s.id AS seed, e.relation, true AS outgoing, e.dst AS other
        FROM s JOIN graph_edges e ON e.src = s.id WHERE e.confidence = %(extracted)s
        UNION ALL
        SELECT s.ord, s.id, e.relation, false, e.src
        FROM s JOIN graph_edges e ON e.dst = s.id WHERE e.confidence = %(extracted)s
    ),
    ranked AS (
        SELECT e.*, n.id, n.label, n.kind, n.path, n.line,
               row_number() OVER (PARTITION BY e.ord ORDER BY e.relation, n.path, n.line NULLS FIRST, n.id) AS r
        FROM e JOIN graph_nodes n ON n.id = e.other
        WHERE n.path IS NOT NULL AND NOT EXISTS (SELECT 1 FROM s WHERE s.id = n.id)
          AND (%(prefix)s::text IS NULL OR starts_with(n.path, %(prefix)s::text))
    )
    SELECT r.seed, r.relation, r.outgoing, r.id, r.label, r.kind, r.path, r.line,
           sn.path AS seed_path, sn.line AS seed_line
    FROM ranked r JOIN graph_nodes sn ON sn.id = r.seed ORDER BY r.ord > %(head)s, r.r, r.ord
    """

    # Where the body of a caller stops, as far as the graph can tell: at the next symbol defined in its file.
    _ENDS = """
    SELECT w.path, w.line, (SELECT min(s.line) FROM symbols s
                            WHERE s.build_id = %(build)s AND s.path = w.path AND s.line > w.line
                              AND s.kind <> %(mention)s) AS next
    FROM (SELECT DISTINCT path, line FROM unnest(%(paths)s::text[], %(lines)s::int[]) AS w(path, line)) w
    """

    _SECTIONS = f"""
    WITH want AS (SELECT DISTINCT path, line FROM unnest(%(paths)s::text[], %(lines)s::int[]) AS w(path, line)),
    scope AS ({_SCOPE} AND cf.path = ANY(%(paths)s::text[]))
    SELECT DISTINCT ON (w.path, w.line) w.path AS want_path, w.line AS want_line,
           s.status, s.id, s.line_start, s.line_end, s.heading_trail, s.text
    FROM want w JOIN scope s ON s.path = w.path AND w.line BETWEEN s.line_start AND s.line_end
    ORDER BY w.path, w.line, s.line_start
    """

    def __init__(
        self, db: Database, file_notes: Callable[[str, Sequence[str], str | None], tuple[dict[str, str], str]]
    ) -> None:
        self.db = db
        self.file_notes = file_notes

    def search(self, query: str, scope: Scope, k: int) -> list[Hit]:
        builds = self.db.fetch(self._BUILD, (scope.checkout.id,))
        if not builds:
            raise LegUnavailable("no graph imported for this checkout")
        build, commit = builds[0]["id"], builds[0]["built_at_commit"]
        tokens = identifiers.query_tokens(query)
        if not tokens:
            return []
        prefix = scope.path_prefix or None
        every = self._named(build, tokens, prefix)
        # An exact name always wins; only an identifier that is no symbol as written is looked up inexactly.
        exact = {s["name"] for s in every}
        guessed: dict[str, str] = {}  # the name taken -> the identifier of the question it stands for
        said: list[str] = []
        near: dict[str, list[str]] = {}
        for written, asked in identifiers.asked_names(query):
            if written.lower() in exact or written.lower() not in tokens:
                continue
            nearest, more = self._nearest(build, asked, inexact=identifiers.is_identifier(asked))
            nearest = [(key, name) for key, name in nearest if key not in exact]
            if not nearest:
                continue
            near[written.lower()] = [key for key, _ in nearest]
            guessed.update({key: written for key, _ in nearest})
            names_said = ", ".join(f"`{name}`" for _, name in nearest)
            said.append(f"`{written}` not found; nearest symbol{'s' if len(nearest) > 1 else ''} {names_said}"
                        + (f" ({more} more as near)" if more else ""))  # fmt: skip
        if near:
            tokens = [name for t in tokens for name in near.get(t, [t])]
            every = self._named(build, tokens, prefix)
        if not every:
            return []
        seeds = [s for s in every if not s["mention"]][:k]
        defined = {s["name"] for s in every if not s["mention"]}
        # A name the project only mentions, as the files write it: nothing of it to show, all of it walked.
        outside: dict[str, str] = {}
        for s in every:
            if s["name"] not in defined:
                outside.setdefault(s["name"], s["label"])
        shown_names = {s["name"] for s in seeds} | outside.keys()
        # The definitions first (those shown are `seeds`), then the mentions.
        walked = sorted((s for s in every if s["name"] in shown_names), key=lambda s: s["mention"])
        mentions = [s for s in walked if s["mention"]]
        share = min(1.0, len(shown_names - guessed.keys()) / max(1, len(query.split())))
        labels: dict[int, str] = {}
        names: dict[int, str] = {}
        ords: list[int] = []
        found: list[_Found] = []
        seen: set[tuple[str, int | None, str]] = set()
        for ord_, s in enumerate(walked, start=1):
            # An export may hold the same thing twice (one node per way its file was named): all of them are
            # walked, the place is shown once.
            labels.update(dict.fromkeys(s["ids"], s["label"]))
            names.update(dict.fromkeys(s["ids"], s["name"]))
            ords.extend([ord_] * len(s["ids"]))
            if ord_ > len(seeds):
                continue  # a mention, or a definition past the limit: walked, so that what it is linked to is counted
            if prefix and not s["path"].startswith(prefix):
                continue  # walked for its neighbours inside the prefix; itself outside what may be shown
            seen.add((s["path"], s["line"], s["label"]))
            text = f"{s['kind']} {s['label']}, defined here"
            if s["definitions"] > 1:
                text = f"{s['kind']} {s['label']}, {s['definitions']} definitions in this file, the first here"
            if s["name"] in guessed:
                text += f"; nearest symbol to `{guessed[s['name']]}`, which was not found"
            found.append(_Found(s["ids"][0], s["path"], s["line"], s["label"], text,
                                0.0 if s["name"] in guessed else share, s["name"], s["definitions"]))  # fmt: skip
        params = {"ids": list(labels), "ords": ords, "extracted": EXTRACTED, "prefix": prefix, "head": len(seeds)}
        definitions = frozenset(seen)
        linked: dict[str, set[tuple[str, int | None, str]]] = {}
        reached: set[int] = set()
        for i, n in enumerate(self.db.fetch(self._NEIGHBOURS, params)):
            reached.add(n["seed"])
            place = (n["path"], n["line"], n["label"])
            if place not in definitions:
                linked.setdefault(names[n["seed"]], set()).add(place)
            if i >= k or place in seen:
                continue
            seen.add(place)
            relation = n["relation"].replace("_", " ")
            pair = (labels[n["seed"]], n["label"]) if n["outgoing"] else (n["label"], labels[n["seed"]])
            call = None
            at = (n["seed_path"], n["seed_line"]) if n["outgoing"] else (n["path"], n["line"])
            if n["relation"] == "calls" and at[0] and at[1]:
                call = CallSite(at[0], at[1], None, pair[1].strip().removesuffix("()").lstrip("."), not n["outgoing"])
            found.append(_Found(n["id"], n["path"], n["line"], n["label"], f"{pair[0]} {relation} {pair[1]}", 0.0,
                                call=call))  # fmt: skip
        # A mention nothing in the graph refers to is itself the place that uses the name.
        for s in mentions:
            place = (s["path"], s["line"], s["label"])
            if not reached.isdisjoint(s["ids"]) or not s["path"].startswith(prefix or "") or place in definitions:
                continue
            linked.setdefault(s["name"], set()).add(place)
            if place not in seen:
                seen.add(place)
                found.append(_Found(s["ids"][0], s["path"], s["line"], s["label"], f"{s['label']} is used here", 0.0))
        hits, shown, listed, held = self._hits(self._bounded(build, found[:k]), scope, commit)
        hits.notes = (*said, *hits.notes)
        if prefix and not hits and not any(f.path.startswith(prefix) for f in found[:k]):
            names_said = ", ".join(f"`{label}`" for label in dict.fromkeys(s["label"] for s in seeds or walked))
            hits.nothing = f"{names_said} is in the code graph, but it and what it is linked to are outside {prefix}"
        # Never a silently partial list: a name with more definitions than are returned says how many.
        where = f" under {prefix}" if prefix else " in the code graph"

        def advice(paths: set[str]) -> str:
            # A prefix that is already the one file left cannot be narrowed: no advice then.
            if not prefix:
                return " — narrow with a path prefix (`--in PREFIX`)"
            return " — narrow with a longer path prefix (`--in PREFIX`)" if len(paths) > 1 else ""

        for name, total in {s["name"]: int(s["total"]) for s in seeds}.items():
            if shown.get(name, 0) < total:
                paths = {s["path"] for s in every
                         if s["name"] == name and not s["mention"] and s["path"].startswith(prefix or "")}
                hits.notes += (f"`{name}` has {total} definitions{where}, at most {shown.get(name, 0)} shown"
                               f"{advice(paths)}",)  # fmt: skip
        # The same for what a name is linked to: distinct places (file, line, label), its own definitions apart.
        # What the scope hides (history) or another note names (changed documents) is not counted as cut.
        status = self._indexed(scope, sorted({path for places in linked.values() for path, _, _ in places}))
        for name in dict.fromkeys((*linked, *outside)):
            places = {p for p in linked.get(name, ())
                      if p not in held and (scope.history or status.get(p[0]) != HISTORY)}  # fmt: skip
            paths = {path for path, _, _ in places}
            noun = "place" if len(places) == 1 else "places"
            cut = f", {len(places & listed)} listed{advice(paths)}" if len(places & listed) < len(places) else ""
            if name in outside:
                # Never a mention passed off as a definition: the name is said to come from outside.
                files = f"{len(paths)} file{'' if len(paths) == 1 else 's'}"
                used = f"used in {len(places)} {noun} in {files}" if places else "no place that uses it is"
                hits.notes += (f"`{outside[name]}` is not defined in this project; {used}"
                               f"{where if prefix or not places else ''}{cut}",)  # fmt: skip
            elif cut:
                hits.notes += (f"`{name}` has {len(places)} linked {noun}{where}{cut}",)
        return hits

    def _bounded(self, build: int, found: Sequence[_Found]) -> list[_Found]:
        sites = [f.call for f in found if f.call is not None and f.call.name]
        if not sites:
            return list(found)
        params = {"build": build, "mention": MENTION, "paths": [c.path for c in sites],
                  "lines": [c.start for c in sites]}  # fmt: skip
        ends = {(r["path"], r["line"]): r["next"] for r in self.db.fetch(self._ENDS, params)}
        return [f if f.call is None else f._replace(call=replace(f.call, end=ends.get((f.call.path, f.call.start))))
                for f in found]  # fmt: skip

    def _named(self, build: int, tokens: Sequence[str], prefix: str | None) -> list[Row]:
        params = {"build": build, "tokens": list(tokens), "prefix": prefix, "mention": MENTION}
        return self.db.fetch(self._SEEDS, params)

    def _nearest(self, build: int, asked: str, inexact: bool) -> tuple[list[tuple[str, str]], int]:
        """The nearest names to one that is no symbol, as (lower-cased, as defined), and how many more are as near.

        A name that holds the asked one is as far as the letters it adds; any other must be within the edits a
        typo makes. `inexact` off (the last segment of a qualified name that is a plain word): that name only.
        """
        low = asked.lower()
        like = "%" + low.replace("_", r"\_") + "%"
        rows = (self.db.fetch(self._NEAR, {"build": build, "name": low, "like": like}) if inexact
                else self.db.fetch(self._SAME, {"build": build, "name": low}))  # fmt: skip
        ranked: list[tuple[int, str, str]] = []
        for r in rows:
            key = r["key"]
            if low in key:
                ranked.append((len(key) - len(low), key, r["name"]))
            elif abs(len(key) - len(low)) <= (edits := identifiers.max_edits(min(len(key), len(low)))):
                # The shorter of the two names sets the bound: two edits of a four-letter name are half of it.
                distance = identifiers.edit_distance(low, key)
                if distance <= edits:
                    ranked.append((distance, key, r["name"]))
        ranked.sort()
        nearest = [(key, name) for distance, key, name in ranked if distance == ranked[0][0]]
        return nearest[: self._NEAREST], max(0, len(nearest) - self._NEAREST)

    def _indexed(self, scope: Scope, paths: Sequence[str]) -> dict[str, str]:
        return {
            r["path"]: r["status"]
            for r in self.db.fetch(
                "SELECT cf.path, f.status FROM checkout_files cf "
                "JOIN files f ON f.project_id = cf.project_id AND f.hash = cf.hash "
                "WHERE cf.checkout_id = %s AND cf.path = ANY(%s::text[])",
                (scope.checkout.id, list(paths)),
            )
        }

    def _hits(
        self, found: Sequence[_Found], scope: Scope, commit: str | None
    ) -> tuple[LegHits, dict[str, int], set[tuple[str, int | None, str]], set[tuple[str, int | None, str]]]:
        paths = sorted({f.path for f in found})
        indexed = self._indexed(scope, paths)
        wanted = [(f.path, f.line) for f in found if f.path in indexed and f.line is not None]
        sections: dict[tuple[str, int], Row] = {}
        if wanted:
            params: dict[str, Any] = {**_params(scope), "paths": [p for p, _ in wanted],
                                      "lines": [n for _, n in wanted]}  # fmt: skip
            sections = {(r["want_path"], r["want_line"]): r for r in self.db.fetch(self._SECTIONS, params)}
        notes, unverified = self.file_notes(scope.checkout.root, paths, commit)
        hits = LegHits()
        shown: dict[str, int] = {}
        listed: set[tuple[str, int | None, str]] = set()
        held: set[tuple[str, int | None, str]] = set()
        moved: list[str] = []
        for f in found:
            note = notes[f.path]
            score = 1.0 / (len(hits) + 1)
            if f.path in indexed:
                # A document hidden by the scope (history, `in`) stays hidden. The line of a changed document
                # may now belong to another section: the hit is not shown, and the answer names the document.
                if scope.path_prefix and not f.path.startswith(scope.path_prefix):
                    continue
                if indexed[f.path] == HISTORY and not scope.history:
                    continue
                if note == FILE_CHANGED:
                    moved.append(f.path)
                    held.add((f.path, f.line, f.label))
                    continue
                section = sections.get((f.path, f.line)) if f.line is not None else None
                if section is None:
                    continue
                hits.append(Hit(section["id"], f.path, section["line_start"], section["line_end"],
                                section["heading_trail"], section["text"], section["status"], self.name,
                                score, f.match, not f.name))  # fmt: skip
            elif scope.path_prefix and not f.path.startswith(scope.path_prefix):
                continue
            else:
                # A code location is not a section: the negative node id keeps it apart from every section.
                text = f"{f.text} ({note})" if note else f.text
                hits.append(Hit(-f.id, f.path, f.line or 1, f.line or 1, f.label, text, CURRENT, self.name,
                                score, f.match, not f.name, f.call))  # fmt: skip
            listed.add((f.path, f.line, f.label))
            if f.name:
                shown[f.name] = shown.get(f.name, 0) + f.definitions
        if moved:
            hits.notes += (f"graph hits not shown ({len(moved)}): they point into documents changed since the "
                           f"graph was built — {', '.join(sorted(set(moved)))}",)  # fmt: skip
        if unverified:
            hits.notes += (unverified,)
        return hits, shown, listed, held


class DecisionNotes:
    """Date and status of the decision a section belongs to, from the checkout's own decision log."""

    _SQL = """
    SELECT DISTINCT ON (c.id) c.id, d.date::text AS date, d.status
    FROM chunks c
    JOIN chunks head ON head.project_id = c.project_id AND head.file_hash = c.file_hash
                    AND head.heading_trail = c.heading_trail
    JOIN decisions d ON d.chunk_id = head.id
    JOIN checkouts k ON k.project_id = d.project_id AND k.decisions_hash = d.source_hash
    WHERE k.id = %(checkout)s AND c.id = ANY(%(ids)s::bigint[])
    ORDER BY c.id, d.date DESC NULLS LAST, d.id
    """

    def __init__(self, db: Database) -> None:
        self.db = db

    def notes(self, scope: Scope, chunk_ids: Sequence[int]) -> Mapping[int, str]:
        ids = [i for i in chunk_ids if i > 0]
        if not ids:
            return {}
        rows = self.db.fetch(self._SQL, {"checkout": scope.checkout.id, "ids": ids})
        return {r["id"]: "decision " + ", ".join(x for x in (r["date"], r["status"]) if x) for r in rows}
