"""The graph leg, the symbol index and the decision log against the engine's own Postgres."""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from conftest import GRAPH, git
from test_db_acceptance import ask

pytestmark = pytest.mark.db


def lines(answer: dict[str, Any]) -> list[tuple[str, int, str, tuple[str, ...]]]:
    return [(f["path"], f["line_start"], f["heading_trail"], tuple(f["legs"])) for f in answer["fragments"]]


def graph_only(answer: dict[str, Any]) -> list[tuple[str, int, str]]:
    """The ranked fragments only the graph found, then the neighbours listed after the fragments."""
    ranked = [f for f in answer["fragments"] if f["legs"] == ["graph"]]
    return [(f["path"], f["line_start"], f["heading_trail"]) for f in [*ranked, *answer["related"]]]


def test_symbol_search_returns_the_definition_and_its_direct_neighbours(
    client: Any, make_graph_checkout: Callable[..., Path], db: Any
) -> None:
    root = make_graph_checkout()
    answer = ask(client, root, "LoanScheduler", detail="full")
    assert "graph" in answer["leg_ms"] and "graph" not in answer["missing"] and not answer["left_out"]
    assert not answer["weak"] and " · graph of 20" in answer["text"].splitlines()[1]
    found = lines(answer)
    # The section that names the symbol is found by the word legs. In the graph it is a neighbour (an extracted
    # reference): a neighbour has no vote in the ranking, and a section already shown is not listed twice.
    assert found[0] == ("docs/architecture.md", 10, "Architecture > Background jobs", ("fulltext", "exact"))
    assert found[1] == ("src/library/scheduler.py", 11, "LoanScheduler", ("graph",))
    # Only the definition is ranked; its neighbours follow the fragments, one line each, in the leg's order.
    assert [f for f in found if f[3] == ("graph",)] == [found[1]]
    assert (len(answer["related"]), answer["related_found"]) == (3, 3)
    assert answer["text"].splitlines()[-4:] == [
        "# 3 linked to what the question names, one step away (graph), not ranked against the fragments",
        "- src/library/gone.py:3 · purge_sessions() calls LoanScheduler (file not in this checkout) (definition line; "
        "call not located)",
        "- src/library/scheduler.py:1 · scheduler.py contains LoanScheduler",
        "- src/library/scheduler.py:12 · LoanScheduler method .run()",
    ]
    assert "symbol LoanScheduler, defined here" in answer["text"]
    # One hop, extracted edges only: the method and the containing file, not what the method calls
    # (two hops), not the inferred `uses` edge, not a node without a file.
    code = graph_only(answer)
    assert code == [
        ("src/library/scheduler.py", 11, "LoanScheduler"),
        ("src/library/gone.py", 3, "purge_sessions()"),
        ("src/library/scheduler.py", 1, "scheduler.py"),
        ("src/library/scheduler.py", 12, ".run()"),
    ]
    assert "renew_loan" not in answer["text"] and "send_reminder" not in answer["text"]
    assert "loans.py" not in answer["text"]  # the ambiguous `uses` edge is not walked either
    assert "# graph:" not in answer["text"]  # every file is as the graph saw it: nothing to say
    assert "BaseJob" not in answer["text"]
    assert "scheduler.py contains LoanScheduler" in answer["text"]
    assert "purge_sessions() calls LoanScheduler (file not in this checkout)" in answer["text"]
    # A neighbour in a history file stays hidden unless history is asked for.
    assert not any(f["path"].startswith("docs/archive/") for f in answer["fragments"] + answer["related"])
    shown = ask(client, root, "LoanScheduler", history=True)
    assert any(f["path"] == "docs/archive/old-lending.md" for f in shown["fragments"] + shown["related"])
    assert "- docs/archive/old-lending.md:1-6 · Lending rules before the reform > Loan period (history)" in (
        shown["text"].splitlines())
    assert graph_only(ask(client, root, "LoanScheduler", **{"in": "docs/"})) == []
    # Under a prefix that holds neither the symbol nor a neighbour the answer does not claim the name is unknown.
    outside = ask(client, root, "LoanScheduler", **{"in": "docs/guides/"})
    assert outside["left_out"]["graph"] == (
        "`LoanScheduler` is in the code graph, but it and what it is linked to are outside docs/guides/")
    assert "names no symbol" not in outside["text"] and not outside["related"]

    assert graph_only(ask(client, root, "renew_loan")) == [
        ("src/library/loans.py", 1, "renew_loan()"), ("src/library/scheduler.py", 13, ".run()"),
        ("src/library/loans.py", 1, "loans.py")]  # fmt: skip
    # "A calls B" points at the call, not at the definition of A (line 12); asked from A, B keeps its own line.
    callers = ask(client, root, "renew_loan")
    assert "- src/library/scheduler.py:13 · .run() calls renew_loan()" in callers["text"].splitlines()
    assert [(f["call_path"], f["call_lines"]) for f in callers["related"] if f["call_lines"]] == [
        ("src/library/scheduler.py", [13])]  # fmt: skip
    called = ask(client, root, "run")
    assert "- src/library/loans.py:1 · .run() calls renew_loan() (called at src/library/scheduler.py:13)" in (
        called["text"].splitlines())
    (root / "src" / "library" / "scheduler.py").write_text("class LoanScheduler:\n    def run(self): ...\n")
    gone = ask(client, root, "renew_loan")["text"]
    assert ".run() calls renew_loan() (file changed since the graph was built) (definition line; call not" in gone
    counts = db.one("SELECT (SELECT count(*) FROM graph_nodes) AS nodes, (SELECT count(*) FROM graph_edges) AS edges, "
                    "(SELECT count(*) FROM symbols) AS symbols, (SELECT count(*) FROM graph_builds) AS builds")
    assert counts == {"nodes": 17, "edges": 17, "symbols": 13, "builds": 1}  # the copy is stored, shown once


def test_graph_leg_is_left_out_when_the_question_names_no_symbol(
    client: Any, make_graph_checkout: Callable[..., Path]
) -> None:
    root = make_graph_checkout()
    plain = ask(client, root, "How long can a reader keep a borrowed book?")
    assert plain["left_out"] == {"graph": "the question names no symbol of the code graph"}
    assert "graph" in plain["leg_ms"] and all("graph" not in f["legs"] for f in plain["fragments"])
    assert plain["fragments"][0]["heading_trail"] == "Lending rules > Loan period"
    # A symbol inside a longer question: the definition is shown, the weak-match rule stays with the words.
    mixed = ask(client, root, "which kubernetes ingress restarts LoanScheduler")
    assert ("src/library/scheduler.py", 11, "LoanScheduler") in graph_only(mixed)
    # An identifier far from every name, and a plain word that is part of one, start nothing.
    assert "graph" in ask(client, root, "LoanDispatcher")["left_out"]
    assert "graph" in ask(client, root, "which job calls renew_membership")["left_out"]
    assert "graph" in ask(client, root, "loansched")["left_out"]
    assert "graph" not in ask(client, root, "loan period", preset="fast")["leg_ms"]


def test_a_name_that_is_no_symbol_as_written_is_matched_inexactly_and_the_answer_says_so(
    client: Any, make_graph_checkout: Callable[..., Path]
) -> None:
    root = make_graph_checkout()
    scheduler = ("src/library/scheduler.py", 11, "LoanScheduler")
    exact = ask(client, root, "LoanScheduler")
    assert scheduler in graph_only(exact) and not exact["leg_notes"] and "nearest" not in exact["text"]
    for asked in ("LoanSchedular", "LoanSchedler", "LoanSched"):  # a wrong letter, a missing one, a part
        answer = ask(client, root, asked)
        assert scheduler in graph_only(answer), asked
        assert answer["leg_notes"]["graph"] == [f"`{asked}` not found; nearest symbol `LoanScheduler`"]
        assert f"symbol LoanScheduler, defined here; nearest symbol to `{asked}`, which was not found" in (
            answer["text"])
    # A qualified name is looked up by its last segment, and is still not the name that was asked.
    qualified = ask(client, root, "where is loans.renew_loan() called")
    assert ("src/library/loans.py", 1, "renew_loan()") in graph_only(qualified)
    assert qualified["leg_notes"]["graph"] == ["`loans.renew_loan` not found; nearest symbol `renew_loan`"]
    # The exact name wins: beside it nothing is guessed for the other identifier.
    both = ask(client, root, "LoanScheduler renew_lone")
    assert both["leg_notes"]["graph"] == ["`renew_lone` not found; nearest symbol `renew_loan`"]
    assert scheduler in graph_only(both)
    assert "symbol LoanScheduler, defined here\n" in both["text"] + "\n"
    # Too far for a typo, although the names share most of their trigrams.
    far = ask(client, root, "renew_loans_now")
    assert "graph" in far["left_out"] and "nearest" not in far["text"]
    # A guess is never what makes an answer confident: no document names these, the exact name does.
    export = root / "graph" / "graph.json"
    data = json.loads(export.read_text())
    data["nodes"] += [definition("return_desk", "ReturnDesk", "src/library/loans.py", 2),
                      definition("return_deck", "ReturnDeck", "src/library/loans.py", 4),
                      definition("desk", "desk", "src/library/loans.py", 6)]  # fmt: skip
    save(export, data)
    assert not ask(client, root, "ReturnDesk")["weak"]
    guess = ask(client, root, "ReturnDesc")
    assert graph_only(guess) == [("src/library/loans.py", 2, "ReturnDesk")]
    assert guess["weak"] and "# weak match" in guess["text"]
    # Two edits are a typo of a long name, not of a four-letter one.
    assert "graph" in ask(client, root, "DeskUI")["left_out"]
    # Names equally near are all taken and all said.
    two = ask(client, root, "ReturnDe")
    assert two["leg_notes"]["graph"] == ["`ReturnDe` not found; nearest symbols `ReturnDeck`, `ReturnDesk`"]
    assert graph_only(two) == [("src/library/loans.py", 4, "ReturnDeck"), ("src/library/loans.py", 2, "ReturnDesk")]



def test_missing_or_broken_graph_is_named_and_the_rest_still_answers(
    client: Any, make_graph_checkout: Callable[..., Path], make_checkout: Callable[..., Path], db: Any
) -> None:
    plain = ask(client, make_checkout("plain"), "LoanScheduler")
    assert plain["missing"]["graph"] == "no [graph] in memory.toml"

    root = make_graph_checkout()
    export = root / "graph" / "graph.json"
    assert graph_only(ask(client, root, "LoanScheduler"))
    good = export.read_bytes()

    export.write_text("{ not a graph")
    broken = ask(client, root, "LoanScheduler")
    assert broken["missing"]["graph"].startswith("graph/graph.json: not valid JSON")
    assert "not available: " in broken["text"] and "graph/graph.json: not valid JSON" in broken["text"]
    assert broken["fragments"][0]["heading_trail"] == "Architecture > Background jobs"
    assert graph_only(broken) == [] and "graph of" not in broken["text"]
    assert db.one("SELECT count(*) AS n FROM graph_nodes")["n"] == 0  # no stale graph is kept behind it

    export.unlink()
    gone = ask(client, root, "LoanScheduler")
    assert gone["missing"]["graph"] == "graph/graph.json: not found in this checkout"
    assert gone["fragments"][0]["heading_trail"] == "Architecture > Background jobs"

    export.write_bytes(good)
    assert graph_only(ask(client, root, "LoanScheduler"))


def test_graph_is_imported_again_when_the_export_changes(
    client: Any, make_graph_checkout: Callable[..., Path], db: Any
) -> None:
    root = make_graph_checkout()
    export = root / "graph" / "graph.json"
    assert graph_only(ask(client, root, "ReturnDesk")) == []
    first = db.one("SELECT id FROM graph_builds")["id"]
    assert graph_only(ask(client, root, "LoanScheduler")) and db.one("SELECT id FROM graph_builds")["id"] == first

    data = json.loads(export.read_text())
    data["nodes"].append({"id": "return_desk", "label": "ReturnDesk", "file_type": "code",
                          "source_file": "src/library/loans.py", "source_location": "L2"})  # fmt: skip
    data["links"].append({"source": "return_desk", "target": "renew_loan", "relation": "calls",
                          "confidence": "EXTRACTED"})  # fmt: skip
    save(export, data)
    assert graph_only(ask(client, root, "ReturnDesk")) == [
        ("src/library/loans.py", 2, "ReturnDesk"), ("src/library/loans.py", 1, "renew_loan()")]  # fmt: skip
    builds = db.fetch("SELECT id FROM graph_builds")
    assert len(builds) == 1 and builds[0]["id"] != first  # the old build went away with its nodes
    assert db.one("SELECT count(*) AS n FROM graph_nodes")["n"] == 19  # the new one and the tree that holds it



def test_code_hit_says_when_its_file_is_not_as_the_graph_saw_it(
    client: Any, make_graph_checkout: Callable[..., Path]
) -> None:
    root = make_graph_checkout()
    export = root / "graph" / "graph.json"
    loans = root / "src" / "library" / "loans.py"
    changed = "renew_loan(), defined here (file changed since the graph was built)"
    # A new modification time alone (a checkout, a touch) is not a change.
    os.utime(loans, (2_000_000_000, 2_000_000_000))
    assert "renew_loan(), defined here\n" in ask(client, root, "renew_loan")["text"] + "\n"
    # An edit is one, however new the export looks (a pull gives a tracked export a fresh time).
    loans.write_text("# moved down\n" + loans.read_text())
    os.utime(loans, (1_000_000_000, 1_000_000_000))
    os.utime(export, (2_000_000_000, 2_000_000_000))
    assert changed in ask(client, root, "renew_loan")["text"]
    git(root, "commit", "-qam", "edit")  # committed or not, the file differs from the commit of the graph
    answer = ask(client, root, "renew_loan", detail="full")
    assert changed in answer["text"] and "# graph:" not in answer["text"]
    assert answer["text"].endswith("loans.py contains renew_loan() (file changed since the graph was built)")

    # A file the commit of the graph does not have cannot be compared.
    data = json.loads(export.read_text())
    (root / "src" / "library" / "desk.py").write_text("class ReturnDesk: ...\n")
    data["nodes"].append({"id": "return_desk", "label": "ReturnDesk", "file_type": "code",
                          "source_file": "src/library/desk.py", "source_location": "L1"})  # fmt: skip
    save(export, data)
    commit = data["built_at_commit"][:12]
    note = f"ReturnDesk, defined here (freshness not verified: the file is not in commit {commit} the graph"
    assert note in ask(client, root, "ReturnDesk")["text"]

    # A commit this repository does not have: nothing can be compared, and the answer says so.
    data["built_at_commit"] = "0123456789abcdef0123456789abcdef01234567"
    save(export, data)
    answer = ask(client, root, "renew_loan")
    assert "renew_loan(), defined here (freshness not verified)" in answer["text"]
    assert answer["leg_notes"]["graph"] == [
        "freshness of graph hits cannot be verified: commit 0123456789ab the graph was built at is not in this "
        "repository"]  # fmt: skip
    assert "# graph: freshness of graph hits cannot be verified: commit 0123456789ab" in answer["text"]


def test_export_without_a_commit_cannot_claim_fresh_hits(client: Any, make_graph_checkout: Callable[..., Path]) -> None:
    root = make_graph_checkout(built_at_commit=False)
    answer = ask(client, root, "LoanScheduler")
    said = "freshness of graph hits cannot be verified: the graph export does not name the commit it was built at"
    assert answer["leg_notes"] == {"graph": [said]} and f"# graph: {said}" in answer["text"].splitlines()
    assert "symbol LoanScheduler, defined here (freshness not verified)" in answer["text"]
    assert "purge_sessions() calls LoanScheduler (file not in this checkout)" in answer["text"]
    # The section of a document is still shown: its text comes from the index, which is fresh.
    assert lines(answer)[0][:2] == ("docs/architecture.md", 10)
    # No code hit, nothing to warn about.
    assert "# graph:" not in ask(client, root, "How long can a reader keep a borrowed book?")["text"]


def test_graph_hit_into_a_changed_document_is_named_not_dropped_silently(
    client: Any, make_graph_checkout: Callable[..., Path]
) -> None:
    root = make_graph_checkout()
    assert not ask(client, root, "LoanScheduler")["leg_notes"]
    document = root / "docs" / "architecture.md"
    document.write_text("New first line.\n\n" + document.read_text())
    answer = ask(client, root, "LoanScheduler")
    said = ("graph hits not shown (1): they point into documents changed since the graph was built — "
            "docs/architecture.md")  # fmt: skip
    assert answer["leg_notes"]["graph"] == [said] and f"# graph: {said}" in answer["text"].splitlines()
    # The section itself is still found by the word legs, at its new line.
    assert lines(answer)[0] == ("docs/architecture.md", 12, "Architecture > Background jobs", ("fulltext", "exact"))
    # A document the scope hides is not named: the hit would not be shown anyway.
    assert not ask(client, root, "LoanScheduler", **{"in": "src/"})["leg_notes"]


def definition(key: str, label: str, path: str, line: int) -> dict[str, str]:
    return {"id": key, "label": label, "file_type": "code", "source_file": path, "source_location": f"L{line}"}


BASE = {n["id"] for n in json.loads((GRAPH / "graph" / "graph.json").read_text())["nodes"]}


def save(export: Path, data: dict[str, Any], mentions: tuple[str, ...] = ()) -> None:
    """Writes the export with every node a test added held by the tree (a node with no file, so never listed),
    as a definition is; the nodes in `mentions` are left as the export leaves a name a file only uses."""
    added = [n["id"] for n in data["nodes"] if n["id"] not in BASE and n["id"] not in mentions and n["id"] != "tree"]
    tree = [{"id": "tree", "label": "tree", "file_type": "code"}] if added else []
    links = [{"source": "tree", "target": key, "relation": "defines", "confidence": "EXTRACTED"} for key in added]
    export.write_text(json.dumps({**data, "nodes": data["nodes"] + tree, "links": data["links"] + links}))


def test_a_common_name_is_collapsed_per_file_and_counted(
    client: Any, make_graph_checkout: Callable[..., Path], db: Any
) -> None:
    root = make_graph_checkout()
    export = root / "graph" / "graph.json"
    data = json.loads(export.read_text())
    # Three definitions of `routes` in one file (one of them exported twice), with one neighbour.
    data["nodes"] += [definition(f"routes_{n}", "routes", "src/library/loans.py", n) for n in (3, 5, 9)]
    data["nodes"].append(definition("routes_9_again", "routes", "src/library/loans.py", 9))
    data["links"].append({"source": "loans_py", "target": "routes_5", "relation": "contains",
                          "confidence": "EXTRACTED"})  # fmt: skip
    save(export, data)
    answer = ask(client, root, "routes")
    assert graph_only(answer) == [("src/library/loans.py", 3, "routes"), ("src/library/loans.py", 1, "loans.py")]
    assert "symbol routes, 3 definitions in this file, the first here\n" in answer["text"]
    assert "loans.py contains routes" in answer["text"] and not answer["leg_notes"]  # all three are shown

    # More files define the name than the leg returns: the answer says how many definitions there are.
    k = db.one("SELECT (config->'legs'->'graph'->>'k')::int AS k FROM query_log ORDER BY id DESC LIMIT 1")["k"]
    for n in range(k + 2):
        (root / "src" / "library" / f"area_{n:02}.py").write_text("routes = []\n")
        data["nodes"].append(definition(f"area_{n}", "routes", f"src/library/area_{n:02}.py", 1))
    save(export, data)
    answer = ask(client, root, "routes")
    said = f"`routes` has {k + 5} definitions in the code graph, at most {k} shown — narrow with a path prefix"
    # The definition in loans.py is past the limit; the place it is linked to is counted all the same.
    linked = "`routes` has 1 linked place in the code graph, 0 listed — narrow with a path prefix (`--in PREFIX`)"
    assert answer["leg_notes"]["graph"] == [f"{said} (`--in PREFIX`)", linked]
    assert f"# graph: {said} (`--in PREFIX`)" in answer["text"]
    assert len(graph_only(answer)) <= k and all(label == "routes" for _, _, label in graph_only(answer))
    # Narrowed, the definitions under the prefix come first and all of them fit.
    narrow = ask(client, root, "routes", **{"in": "src/library/loans"})
    assert graph_only(narrow) == [("src/library/loans.py", 3, "routes"), ("src/library/loans.py", 1, "loans.py")]
    assert not narrow["leg_notes"]


def test_a_name_the_project_only_mentions_is_not_shown_as_defined(
    client: Any, make_graph_checkout: Callable[..., Path], db: Any
) -> None:
    root = make_graph_checkout()
    answer = ask(client, root, "DueClock")
    # The export has a `DueClock` node in each file that uses the name; nothing holds them, so none is a definition.
    assert "defined here" not in answer["text"] and not [f for f in answer["fragments"] if "graph" in f["legs"]]
    assert answer["leg_notes"]["graph"] == ["`DueClock` is not defined in this project; used in 3 places in 3 files"]
    assert graph_only(answer) == [
        ("src/library/gone.py", 3, "purge_sessions()"), ("src/library/notify.py", 1, "send_reminder()"),
        ("src/library/scheduler.py", 12, ".run()")]  # fmt: skip
    assert "- src/library/notify.py:1 · send_reminder() references DueClock" in answer["text"].splitlines()
    assert "BaseJob" not in answer["text"]  # the inferred edge of a mention is not walked either
    narrow = ask(client, root, "DueClock", **{"in": "src/library/notify"})
    assert graph_only(narrow) == [("src/library/notify.py", 1, "send_reminder()")]
    assert narrow["leg_notes"]["graph"] == [
        "`DueClock` is not defined in this project; used in 1 place in 1 file under src/library/notify"]
    nowhere = ask(client, root, "DueClock", **{"in": "docs/guides/"})
    assert nowhere["left_out"]["graph"] == (
        "`DueClock` is in the code graph, but it and what it is linked to are outside docs/guides/")
    assert nowhere["leg_notes"]["graph"] == [
        "`DueClock` is not defined in this project; no place that uses it is under docs/guides/"]
    # A typo of an outside name finds it, and it is still not a definition.
    typo = ask(client, root, "DueClok")
    assert typo["leg_notes"]["graph"] == [
        "`DueClok` not found; nearest symbol `DueClock`",
        "`DueClock` is not defined in this project; used in 3 places in 3 files"]  # fmt: skip

    k = db.one("SELECT (config->'legs'->'graph'->>'k')::int AS k FROM query_log ORDER BY id DESC LIMIT 1")["k"]
    export = root / "graph" / "graph.json"
    data = json.loads(export.read_text())
    # More files use the name than the leg lists, one of them with nothing that refers to the mention.
    used = [f"used_{n}" for n in range(k + 2)] + ["bare"]
    for n in range(k + 2):
        data["nodes"] += [definition(f"used_{n}", "DueClock", f"src/desk/use_{n:02}.py", 4),
                          definition(f"user_{n}", f"user_{n}()", f"src/desk/use_{n:02}.py", 3)]  # fmt: skip
        data["links"].append({"source": f"user_{n}", "target": f"used_{n}", "relation": "references",
                              "confidence": "EXTRACTED"})  # fmt: skip
    data["nodes"].append(definition("bare", "DueClock", "src/desk/bare.py", 7))
    save(export, data, mentions=tuple(used))
    answer = ask(client, root, "DueClock")
    listed = len(answer["related"])
    assert 0 < listed <= k and "defined here" not in answer["text"]
    assert answer["leg_notes"]["graph"] == [
        f"`DueClock` is not defined in this project; used in {k + 6} places in {k + 6} files, {listed} listed"
        " — narrow with a path prefix (`--in PREFIX`)"]
    bare = ask(client, root, "DueClock", **{"in": "src/desk/bare"})
    assert graph_only(bare) == [("src/desk/bare.py", 7, "DueClock")] and "DueClock is used here" in bare["text"]

    # Defined here and used elsewhere: only the definition is one, the mentions are its linked places.
    data["nodes"].append(definition("clock_class", "DueClock", "src/library/loans.py", 2))
    save(export, data, mentions=tuple(used))
    mixed = ask(client, root, "DueClock")
    assert graph_only(mixed)[0] == ("src/library/loans.py", 2, "DueClock")
    assert mixed["text"].count("defined here") == 1 and "symbol DueClock, defined here" in mixed["text"]
    assert mixed["leg_notes"]["graph"] == [
        f"`dueclock` has {k + 6} linked places in the code graph, {len(mixed['related'])} listed"
        " — narrow with a path prefix (`--in PREFIX`)"]
    one = ask(client, root, "DueClock", **{"in": "src/library/notify"})
    assert graph_only(one) == [("src/library/notify.py", 1, "send_reminder()")] and not one["leg_notes"]


def test_a_cut_list_of_neighbours_says_how_many_there_are(
    client: Any, make_graph_checkout: Callable[..., Path], db: Any
) -> None:
    root = make_graph_checkout()
    assert not ask(client, root, "renew_loan")["leg_notes"]  # both linked places are listed
    k = db.one("SELECT (config->'legs'->'graph'->>'k')::int AS k FROM query_log ORDER BY id DESC LIMIT 1")["k"]
    export = root / "graph" / "graph.json"
    data = json.loads(export.read_text())
    for n in range(k + 3):
        (root / "src" / "library" / f"caller_{n:02}.py").write_text("renew_loan()\n")
        data["nodes"].append(definition(f"caller_{n}", f"caller_{n}()", f"src/library/caller_{n:02}.py", 1))
        data["links"] += [{"source": f"caller_{n}", "target": "renew_loan", "relation": "calls",
                           "confidence": "EXTRACTED"}] * 2  # fmt: skip
    save(export, data)
    answer = ask(client, root, "renew_loan")
    # k + 5 distinct places are linked (an edge held twice is one place); fewer are listed, and the answer says so.
    listed = len(answer["related"])
    assert 0 < listed < k and listed == answer["related_found"] == len(graph_only(answer)) - 1
    said = f"`renew_loan` has {k + 5} linked places in the code graph, {listed} listed — narrow with a path prefix"
    assert answer["leg_notes"]["graph"] == [f"{said} (`--in PREFIX`)"]
    assert f"# graph: {said} (`--in PREFIX`)" in answer["text"].splitlines()
    assert f"# {listed} linked to what the question names" in answer["text"]
    # Narrowed to places that all fit, nothing is cut and nothing is said.
    narrow = ask(client, root, "renew_loan", **{"in": "src/library/caller_0"})
    assert len(narrow["related"]) == 10 and not narrow["leg_notes"]


def test_linked_places_are_counted_over_every_definition_of_the_name(
    client: Any, make_graph_checkout: Callable[..., Path], db: Any
) -> None:
    root = make_graph_checkout()
    ask(client, root, "routes")
    k = db.one("SELECT (config->'legs'->'graph'->>'k')::int AS k FROM query_log ORDER BY id DESC LIMIT 1")["k"]
    export = root / "graph" / "graph.json"
    data = json.loads(export.read_text())
    # More files define `routes` than the leg returns; each definition has a caller of its own.
    for n in range(k + 4):
        data["nodes"].append(definition(f"area_{n}", "routes", f"src/library/area_{n:02}.py", 1))
        data["nodes"].append(definition(f"user_{n}", f"user_{n}()", f"src/library/user_{n:02}.py", 1))
        data["links"].append({"source": f"user_{n}", "target": f"area_{n}", "relation": "calls",
                              "confidence": "EXTRACTED"})  # fmt: skip
    # Two places outside src/library/ are linked to the last definition, which is past the limit.
    data["nodes"] += [definition(f"desk_{n}", f"desk_{n}()", "src/desk/desk.py", n) for n in (1, 2)]
    data["links"] += [{"source": f"desk_{n}", "target": f"area_{k + 3}", "relation": "calls",
                       "confidence": "EXTRACTED"} for n in (1, 2)]  # fmt: skip
    save(export, data)
    answer = ask(client, root, "routes")
    advice = "narrow with a path prefix (`--in PREFIX`)"
    assert answer["leg_notes"]["graph"] == [
        f"`routes` has {k + 4} definitions in the code graph, at most {k} shown — {advice}",
        f"`routes` has {k + 6} linked places in the code graph, 0 listed — {advice}"]  # fmt: skip

    # A prefix that holds no definition: the places inside it take the slots, whichever definition they link to.
    narrow = ask(client, root, "routes", **{"in": "src/desk/"})
    assert graph_only(narrow) == [("src/desk/desk.py", 1, "desk_1()"), ("src/desk/desk.py", 2, "desk_2()")]
    assert not narrow["leg_notes"] and "graph" not in narrow["left_out"]
    # Under a prefix the advice is to lengthen it; the definitions still come first and take the slots.
    library = ask(client, root, "routes", **{"in": "src/library/"})
    longer = "narrow with a longer path prefix (`--in PREFIX`)"
    assert library["leg_notes"]["graph"] == [
        f"`routes` has {k + 4} definitions under src/library/, at most {k} shown — {longer}",
        f"`routes` has {k + 4} linked places under src/library/, 0 listed — {longer}"]  # fmt: skip


def test_a_cut_list_under_a_prefix_that_cannot_be_narrowed_gives_no_advice(
    client: Any, make_graph_checkout: Callable[..., Path], db: Any
) -> None:
    root = make_graph_checkout()
    ask(client, root, "renew_loan")
    k = db.one("SELECT (config->'legs'->'graph'->>'k')::int AS k FROM query_log ORDER BY id DESC LIMIT 1")["k"]
    export = root / "graph" / "graph.json"
    data = json.loads(export.read_text())
    # One file holds more callers than the leg lists; a document is linked at no line, so it cannot be listed.
    data["nodes"] += [definition(f"many_{n}", f"many_{n}()", "src/desk/many.py", n) for n in range(1, k + 4)]
    data["nodes"].append({"id": "guide", "label": "guide", "file_type": "document", "source_file": "docs/lending.md"})
    data["links"] += [{"source": key, "target": "renew_loan", "relation": "calls", "confidence": "EXTRACTED"}
                      for key in [f"many_{n}" for n in range(1, k + 4)] + ["guide"]]  # fmt: skip
    save(export, data)
    one_file = ask(client, root, "renew_loan", **{"in": "src/desk/many.py"})
    assert len(one_file["related"]) == k
    said = f"`renew_loan` has {k + 3} linked places under src/desk/many.py, {k} listed"
    assert one_file["leg_notes"]["graph"] == [said]
    document = ask(client, root, "renew_loan", **{"in": "docs/lending.md"})
    assert document["leg_notes"]["graph"] == ["`renew_loan` has 1 linked place under docs/lending.md, 0 listed"]


def test_a_checkout_sees_its_own_graph(client: Any, make_graph_checkout: Callable[..., Path], db: Any) -> None:
    first = make_graph_checkout("first")
    second = first.parent / "second"
    git(first, "worktree", "add", "-q", str(second), "-b", "other")
    assert graph_only(ask(client, first, "LoanScheduler"))
    assert graph_only(ask(client, second, "LoanScheduler"))
    assert db.one("SELECT count(*) AS n FROM graph_builds")["n"] == 1  # the same export is imported once

    # One imported graph, two exports: each checkout shows when its own export was built.
    os.utime(first / "graph" / "graph.json", (1_600_000_000, 1_600_000_000))
    os.utime(second / "graph" / "graph.json", (1_700_000_000, 1_700_000_000))
    for root, built in ((second, 1_700_000_000), (first, 1_600_000_000)):
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(built))
        second_line = ask(client, root, "LoanScheduler", detail="full")["text"].splitlines()[1]
        assert second_line.count(f" · graph of {when}, built at") == 1
        status = client.post("/status", json={"checkout": str(root)}).json()
        assert status["checkout"]["graph"]["built_at"] == when
    assert db.one("SELECT count(*) AS n FROM graph_builds")["n"] == 1

    export = second / "graph" / "graph.json"
    export.write_text(export.read_text().replace('"label": "LoanScheduler"', '"label": "DueDateScheduler"'))
    renamed = ("src/library/scheduler.py", 11, "DueDateScheduler")
    assert graph_only(ask(client, second, "DueDateScheduler"))[0] == renamed
    assert graph_only(ask(client, second, "LoanScheduler")) == []
    assert graph_only(ask(client, first, "DueDateScheduler")) == []
    assert graph_only(ask(client, first, "LoanScheduler"))[0] == ("src/library/scheduler.py", 11, "LoanScheduler")
    assert db.one("SELECT count(*) AS n FROM graph_builds")["n"] == 2

    export.unlink()
    assert ask(client, second, "LoanScheduler")["missing"]["graph"].endswith("not found in this checkout")
    assert graph_only(ask(client, first, "LoanScheduler"))
    assert db.one("SELECT count(*) AS n FROM graph_builds")["n"] == 1


def test_decisions_are_imported_and_named_in_the_answer(
    client: Any, make_graph_checkout: Callable[..., Path], db: Any
) -> None:
    root = make_graph_checkout()
    answer = ask(client, root, "loans renewed by e-mail request")
    top = answer["fragments"][0]
    assert top["path"] == "docs/decisions/2026-01.md" and top["note"] == "decision 2026-01-12, superseded"
    assert "· decision 2026-01-12, superseded" in answer["text"]
    rows = db.fetch("SELECT date::text AS date, status, title, refs, chunk_id IS NOT NULL AS linked FROM decisions "
                    "ORDER BY date DESC")
    assert [(r["date"], r["status"], r["linked"]) for r in rows] == [
        ("2026-01-20", "active", True), ("2026-01-12", "superseded", True), ("2026-01-05", "", True),
        ("2025-12-03", "active", False)]  # fmt: skip
    assert rows[1]["refs"] == ["lib-7"]
    assert ask(client, root, "walrus shelving trial colour")["fragments"][0]["note"] == "decision 2026-01-05"

    # The status lives in the index: changing it there changes the answer at the next question.
    index = root / "docs" / "DECISIONS.md"
    index.write_text(index.read_text().replace("2026-01-20 · active", "2026-01-20 · partly superseded"))
    answer = ask(client, root, "reminders queued by the worker")
    assert answer["fragments"][0]["note"] == "decision 2026-01-20, partly superseded"
    assert db.one("SELECT count(*) AS n FROM decisions")["n"] == 4


def test_status_shows_graph_symbols_and_decisions(client: Any, make_graph_checkout: Callable[..., Path]) -> None:
    root = make_graph_checkout()
    before = client.post("/status", json={"checkout": str(root)}).json()
    assert "graph" in before["legs"]["not_available"]
    ask(client, root, "LoanScheduler")
    status = client.post("/status", json={"checkout": str(root)}).json()
    assert "graph" in status["legs"]["available"] and "graph" not in status["legs"]["not_available"]
    graph = status["checkout"]["graph"]
    assert (graph["nodes"], graph["edges"], graph["extracted_edges"], graph["symbols"]) == (17, 17, 14, 13)
    assert graph["built_at"].startswith("20") and graph["built_at_commit"] == git(root, "rev-parse", "HEAD~1")
    assert (status["checkout"]["decisions"], status["checkout"]["decisions_with_section"]) == (4, 3)


def test_answer_and_status_say_when_the_graph_is_not_at_head(
    client: Any, make_graph_checkout: Callable[..., Path]
) -> None:
    # The export names the commit before the one that added it: the graph is one commit behind HEAD.
    root = make_graph_checkout()
    built, head = git(root, "rev-parse", "HEAD~1"), git(root, "rev-parse", "HEAD")
    answer = ask(client, root, "LoanScheduler", detail="full")
    short = git(root, "rev-parse", "--short", "HEAD")[:8]
    said = f", built at commit {built[:8]} — not the current HEAD {short}: code links may be outdated"
    assert answer["text"].splitlines()[1].endswith(said)
    assert (answer["graph_commit"], answer["graph_stale"]) == (built, True)
    assert all(f["truncated"] == f["quote"].endswith("]") for f in answer["fragments"])
    graph = client.post("/status", json={"checkout": str(root)}).json()["checkout"]["graph"]
    assert (graph["built_at_commit"], graph["head"], graph["stale"]) == (built, head, True)

    # The same graph, exported at HEAD: no warning, the header as before.
    export = root / "graph" / "graph.json"
    data = json.loads(export.read_text())
    data["built_at_commit"] = head[:12]
    export.write_text(json.dumps(data))
    answer = ask(client, root, "LoanScheduler", detail="full")
    assert "built at" not in answer["text"] and " · graph of 20" in answer["text"].splitlines()[1]
    assert (answer["graph_commit"], answer["graph_stale"]) == (head[:12], False)
    assert client.post("/status", json={"checkout": str(root)}).json()["checkout"]["graph"]["stale"] is False

    # An export that does not name its commit: the answer says the commit is unknown.
    del data["built_at_commit"]
    export.write_text(json.dumps(data))
    answer = ask(client, root, "LoanScheduler", detail="full")
    assert answer["text"].splitlines()[1].endswith(", built at an unknown commit")
    assert (answer["graph_commit"], answer["graph_stale"]) == ("", None)
    graph = client.post("/status", json={"checkout": str(root)}).json()["checkout"]["graph"]
    assert graph["built_at_commit"] is None and graph["stale"] is None
